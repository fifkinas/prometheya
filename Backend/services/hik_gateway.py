"""The ERP's door to the Hik-Connect portal: what may be asked of it, and how («ХК-1»).

`HikGateway` is the whole vocabulary the reconciler (`services/hik_sync.py`) is
allowed to speak to the portal, and it is deliberately short: list the
departments, the access levels and the persons; add a person, rename them, take
their door away and give it back -- by the effective period, or by a move to
another department (amendments D and I) -- send and read their face. Access is
membership of the department that carries the level: the reconciler never
grants a person a level of their own (amendment I, H-1). `grant_access` and
`revoke_access` stay in the vocabulary for one job only, «ХК-2b»'s belt and
braces -- unassigning a personal level the read-back shows on a leaver.
**There is no delete** -- not
of a person (the owner's fork of 17.10.2026: an archived person keeps their
record and face, only the access goes), and not of a department or a level (the
portal deletes a department's persons with it). Nothing here applies settings to
the devices either: the portal's «Apply (Initial)» wipes every person on a
terminal, and the ERP has no business near it.

Three implementations:

  * `HttpHikGateway` -- the real one, over `core/http.get_client()` (one shared
    client, never a private AsyncClient). It owns the token -- cached in Redis
    `hik:token` until ten minutes before it expires, fetched again once on a
    401 -- the domain every later call goes to (the `areaDomain` the token
    answered with), the `Token:` header, a spacing of at most three requests a
    second (the census's «5 req/s» is unverified, so half of it, rounded down),
    and the retry loop `telegram_service.send_message` taught the house: three
    attempts with backoff and jitter on a network failure, a 5xx or a 429, a 4xx
    refused at once. A **write** is retried only when it provably never left
    (a failed connect) or was turned away unprocessed (a 429); a lost answer is
    `HikUncertain` at once, never a resend (amendment I, M-2).
    `refuse_in_quarantine("Hik-Connect")` runs before anything else: the
    standby holds the plant's `.env`, keys included. **No request or answer
    body is ever logged** -- the token call carries the secret key, and an
    answer names people; the log gets the status code and the portal's
    sentence, and that sentence is scrubbed of both keys and every token
    before it goes anywhere (`_scrub`, amendment I, M-4).
  * `PreviewGateway` (in `hik_sync`) -- the dry run: reads go through, writes
    are written down instead of sent.
  * `FakeHikGateway` (`tests/hik_fake.py`) -- an in-memory portal for the suite,
    which must never reach the Hik cloud (`conftest.no_outbound_hik`).

Every path and field name lives in `services/hik_api.py`, which «ХК-2» fills in
from the developer guide; until then every call but the token raises
`HikContractPending` before a token is even fetched.
"""

import asyncio
import functools
import json
import random
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from typing import Any, Protocol, TypeVar

import httpx

from core import http
from core.logger import logger
from core.quarantine import refuse_in_quarantine
from core.redis_client import redis_client, redis_get_str
from services import hik_api
from services.hik_types import (
    HikAuthError,
    HikCatalogItem,
    HikContractPending,
    HikError,
    HikOutage,
    HikRef,
    HikRefused,
    HikUncertain,
    PortalDepartment,
    PortalPerson,
)

__all__ = [
    "HikAuthError",
    "HikCatalogItem",
    "HikContractPending",
    "HikError",
    "HikGateway",
    "HikOutage",
    "HikRef",
    "HikRefused",
    "HikUncertain",
    "HttpHikGateway",
    "KeyCheck",
    "PortalDepartment",
    "PortalPerson",
]

TOKEN_KEY = "hik:token"  # noqa: S105 — a Redis key name, not a secret

T = TypeVar("T")

# Three attempts, as `TG_MAX_ATTEMPTS`: the portal is reached over the same
# plant uplink that blinks.
MAX_ATTEMPTS = 3
FIRST_BACKOFF_SECONDS = 1.0
# At most three requests a second.
MIN_INTERVAL_SECONDS = 1 / 3

# What a scrubbed secret reads as in a portal sentence.
SCRUBBED = "***"

# The transport failures that prove the request never reached the portal: the
# connection was never made. Anything later -- a timeout waiting for the answer,
# a dropped connection mid-answer -- may have left the write done.
_NEVER_SENT = (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout)

QUARANTINE_WHAT = "Hik-Connect"

# The clock and the wait, by module-level name so the suite can replace them:
# patching `time.monotonic` itself would stop the event loop's own clock.
_monotonic = time.monotonic
_sleep = asyncio.sleep


class HikGateway(Protocol):
    """Everything the ERP may ask of the portal. No delete, no apply, by design."""

    async def list_departments(self) -> list[PortalDepartment]:
        """Every department, each with the access level the portal shows on it."""
        ...

    async def list_access_levels(self) -> list[HikCatalogItem]: ...

    async def list_persons(self) -> list[PortalPerson]:
        """Every person, each with their department and effective period."""
        ...

    async def add_person(
        self,
        code: str,
        first_name: str,
        last_name: str,
        full_name: str,
        department_id: str | None,
    ) -> HikRef:
        """Create the person; answers them as the portal stored them -- the
        platform's id, and the code it keeps (the one sent, its own, or None)."""
        ...

    async def rename_person(
        self, ref: HikRef, first_name: str, last_name: str, full_name: str
    ) -> None: ...

    async def grant_access(self, ref: HikRef, level_id: str) -> None:
        """A personal level on the person. Never called by the reconciler
        (amendment I, H-1): the door is the department's."""
        ...

    async def set_validity(self, ref: HikRef, ends_on: date | None) -> bool:
        """End the person's effective period on `ends_on`, or reopen it with None.

        False, with nothing sent, when the API has no period for a person.
        """
        ...

    async def move_person(self, ref: HikRef, department_id: str | None) -> None:
        """Move the person to a department; None is the team's root."""
        ...

    async def revoke_access(self, ref: HikRef) -> None:
        """Unassign the person's own levels, leaving the person and the face.

        Not a way of taking a door (amendment I): «ХК-2b» calls it as the extra
        step after either way, when the read-back shows a personal level."""
        ...

    async def upload_face(self, ref: HikRef, jpeg: bytes) -> None: ...

    async def face_state(self, ref: HikRef) -> bool | None: ...


@dataclass(frozen=True)
class _Token:
    access_token: str
    domain: str


@dataclass(frozen=True)
class KeyCheck:
    """What a fresh token says that is safe to print: where later calls go and
    how long the token lives (None when `expireTime` is unreadable)."""

    domain: str
    expires_in: int | None


class HttpHikGateway:
    """The portal over HTTPS. One instance per reconcile; nothing is kept between them
    but the token in Redis."""

    def __init__(self, app_key: str, secret_key: str, base: str) -> None:
        self._app_key = app_key
        self._secret_key = secret_key
        self._base = base.rstrip("/")
        # Per instance on purpose: an asyncio.Lock binds to the loop that first
        # waits on it, and a module-level one would outlive its loop in the
        # suite. The reconcile is single-flight (`hik:lock`), so one instance is
        # all the traffic there is.
        self._spacing = asyncio.Lock()
        self._last_start = 0.0
        # Every token this instance has held, for `_scrub`.
        self._tokens: set[str] = set()
        self._expires_in: int | None = None
        # The key sets of each list's first page, for the probe's paste.
        self.keys_seen: dict[str, dict[str, list[str]]] = {}

    # ---- the plumbing -----------------------------------------------------

    async def _space(self) -> None:
        async with self._spacing:
            wait = self._last_start + MIN_INTERVAL_SECONDS - _monotonic()
            if wait > 0:
                await _sleep(wait)
            self._last_start = _monotonic()

    def _scrub(self, text: str) -> str:
        """The sentence with both keys and every token this gateway held cut out.

        The one door every portal sentence passes before it is stored, logged,
        shown on the card or sent to Telegram (amendment I, M-4): a refusal that
        echoes «appKey … does not exist» must not carry the key into four sinks.
        Longest first, so a key that contains a token is cut whole.
        """
        secrets = sorted(
            {value for value in (self._app_key, self._secret_key, *self._tokens) if value},
            key=len,
            reverse=True,
        )
        for secret in secrets:
            text = text.replace(secret, SCRUBBED)
        return text[: hik_api.MESSAGE_WIDTH]

    async def _send(
        self,
        url: str,
        call: hik_api.ApiCall,
        headers: dict[str, str],
        *,
        write: bool = False,
    ) -> Any:
        """One call with the house retry loop. Answers the decoded JSON body.

        A 4xx is `HikRefused` at once -- persistence changes nothing there. A
        read is tried three times on a network failure, a 5xx or a 429; then
        `HikOutage`. A write (`write=True`) is tried again only when it never
        left -- a failed connect -- or was turned away unprocessed (a 429): a
        lost answer or a 5xx may mean it was done, so it is `HikUncertain` at
        once (amendment I, M-2).
        """
        delay = FIRST_BACKOFF_SECONDS
        for attempt in range(1, MAX_ATTEMPTS + 1):
            await self._space()
            try:
                response = await http.get_client().request(
                    call.method,
                    f"{url}{call.path}",
                    json=call.json,
                    params=call.params,
                    headers=headers,
                )
            except httpx.TransportError as e:
                logger.warning(
                    "[HIK] The portal could not be reached (%s), attempt %s/%s",
                    type(e).__name__,
                    attempt,
                    MAX_ATTEMPTS,
                )
                if write and not isinstance(e, _NEVER_SENT):
                    raise HikUncertain() from e
            else:
                status = response.status_code
                if status < 400:
                    return _decoded(response)
                message = self._scrub(
                    hik_api.portal_message(_decoded(response)) or response.reason_phrase
                )
                if write and status >= 500:
                    logger.warning("[HIK] The portal answered %s to a write (%s)", status, message)
                    raise HikUncertain()
                if status != 429 and status < 500:
                    logger.error("[HIK] The portal refused (%s: %s)", status, message)
                    raise HikRefused(status, message)
                logger.warning(
                    "[HIK] The portal answered %s (%s), attempt %s/%s",
                    status,
                    message,
                    attempt,
                    MAX_ATTEMPTS,
                )
            if attempt < MAX_ATTEMPTS:
                # Jitter, so a burst of persons does not retry in lockstep.
                await _sleep(delay + random.uniform(0, 0.3))  # noqa: S311 — retry jitter, not cryptography
                delay *= 2
        raise HikOutage(f"портал не відповів за {MAX_ATTEMPTS} спроби")

    async def _fresh_token(self, *, replace: bool = True) -> _Token:
        """A new token from the portal, cached for every caller.

        `replace=False` caches it only where no token is cached yet (`SET NX`):
        a token a run is using is never overwritten."""
        call = hik_api.token_call(self._app_key, self._secret_key)
        try:
            body = await self._send(self._base, call, {})
        except HikRefused as e:
            if e.code in (401, 403):
                raise HikAuthError(e.message) from e
            raise
        try:
            answer = hik_api.parse_token(body)
        except HikAuthError as e:
            raise HikAuthError(self._scrub(str(e))) from None
        self._tokens.add(answer.access_token)
        token = _Token(
            access_token=answer.access_token,
            domain=hik_api.domain_url(answer.area_domain, self._base),
        )
        self._expires_in = hik_api.seconds_left(answer.expire_time, time.time())
        ttl = hik_api.token_ttl(answer.expire_time, time.time())
        await redis_client.set(
            TOKEN_KEY,
            json.dumps({"token": token.access_token, "domain": token.domain}),
            ex=ttl,
            nx=not replace,
        )
        return token

    async def _token(self) -> _Token:
        cached = await redis_get_str(TOKEN_KEY)
        if cached:
            try:
                stored = json.loads(cached)
                token = _Token(access_token=stored["token"], domain=stored["domain"])
                self._tokens.add(token.access_token)
                return token
            except (ValueError, KeyError, TypeError):
                await redis_client.delete(TOKEN_KEY)
        return await self._fresh_token()

    async def _call(self, build: Callable[[], hik_api.ApiCall], *, write: bool = False) -> Any:
        """Quarantine, the contract, the token, the call; a 401 re-fetches once.

        A 401 is the portal turning the request away before doing anything, so
        a write goes again on the fresh token like a read.
        """
        refuse_in_quarantine(QUARANTINE_WHAT)
        # Built before the token: a call still `HikContractPending` costs nothing.
        call = build()
        token = await self._token()
        headers = {hik_api.TOKEN_HEADER: token.access_token}
        try:
            return await self._send(token.domain, call, headers, write=write)
        except HikRefused as e:
            if e.code != 401 or isinstance(e, HikUncertain):
                raise
        await redis_client.delete(TOKEN_KEY)
        token = await self._fresh_token()
        headers = {hik_api.TOKEN_HEADER: token.access_token}
        try:
            return await self._send(token.domain, call, headers, write=write)
        except HikRefused as e:
            if e.code == 401:
                raise HikAuthError(e.message) from e
            raise

    # ---- the vocabulary -----------------------------------------------------

    async def _pages(
        self,
        operation: str,
        build: Callable[[int], hik_api.ApiCall],
        parse: Callable[[Any], list[T]],
    ) -> list[T]:
        """Every page of one list, read in order: the reconciler diffs the whole set.

        A refusal the contract reads out of a 200 (`errorCode`) carries the
        portal's sentence too, so it is scrubbed like one out of a 4xx.
        """
        rows: list[T] = []
        page: int | None = 1
        while page is not None:
            current = page
            body = await self._call(functools.partial(build, current))
            if current == 1:
                self.keys_seen[operation] = hik_api.key_sets(body)
            try:
                rows.extend(parse(body))
                page = hik_api.next_page(body, current, operation=operation)
            except HikRefused as e:
                raise HikRefused(e.code, self._scrub(e.message)) from None
        return rows

    async def list_departments(self) -> list[PortalDepartment]:
        return await self._pages(
            "list_departments", hik_api.list_departments_call, hik_api.parse_departments
        )

    async def list_access_levels(self) -> list[HikCatalogItem]:
        return await self._pages(
            "list_access_levels", hik_api.list_access_levels_call, hik_api.parse_access_levels
        )

    async def list_persons(self) -> list[PortalPerson]:
        return await self._pages("list_persons", hik_api.list_persons_call, hik_api.parse_persons)

    async def add_person(
        self,
        code: str,
        first_name: str,
        last_name: str,
        full_name: str,
        department_id: str | None,
    ) -> HikRef:
        body = await self._call(
            lambda: hik_api.add_person_call(code, first_name, last_name, full_name, department_id),
            write=True,
        )
        return hik_api.parse_added_person(body, code)

    async def rename_person(
        self, ref: HikRef, first_name: str, last_name: str, full_name: str
    ) -> None:
        await self._call(
            lambda: hik_api.rename_person_call(
                ref.code, ref.person_id, first_name, last_name, full_name
            ),
            write=True,
        )

    async def grant_access(self, ref: HikRef, level_id: str) -> None:
        await self._call(
            lambda: hik_api.grant_access_call(ref.code, ref.person_id, level_id), write=True
        )

    async def set_validity(self, ref: HikRef, ends_on: date | None) -> bool:
        refuse_in_quarantine(QUARANTINE_WHAT)
        maybe = hik_api.set_validity_call(ref.code, ref.person_id, ends_on)
        if maybe is None:
            return False
        call: hik_api.ApiCall = maybe
        await self._call(lambda: call, write=True)
        return True

    async def move_person(self, ref: HikRef, department_id: str | None) -> None:
        await self._call(
            lambda: hik_api.move_person_call(ref.code, ref.person_id, department_id), write=True
        )

    async def revoke_access(self, ref: HikRef) -> None:
        await self._call(lambda: hik_api.revoke_access_call(ref.code, ref.person_id), write=True)

    async def upload_face(self, ref: HikRef, jpeg: bytes) -> None:
        await self._call(
            lambda: hik_api.upload_face_call(ref.code, ref.person_id, jpeg), write=True
        )

    async def face_state(self, ref: HikRef) -> bool | None:
        body = await self._call(lambda: hik_api.face_state_call(ref.code, ref.person_id))
        return hik_api.parse_face_state(body)

    async def check_keys(self) -> KeyCheck:
        """Fetch a token and nothing else: whether the keys are accepted.

        For the card's «Перевірити ключ» and the probe's first line: the domain
        and the lifetime, never the token. Quarantine refuses it like any other.
        The shared cached token is left alone -- neither deleted nor replaced --
        so a run holding it is not cut off mid-walk (the «ХК-1b» review).
        """
        refuse_in_quarantine(QUARANTINE_WHAT)
        token = await self._fresh_token(replace=False)
        return KeyCheck(domain=token.domain, expires_in=self._expires_in)


def _decoded(response: httpx.Response) -> Any:
    """The JSON body, or None -- never raised over, never logged."""
    try:
        return response.json()
    except ValueError:
        return None
