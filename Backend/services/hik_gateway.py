"""The ERP's door to the Hik-Connect portal: what may be asked of it, and how («ХК-1»).

`HikGateway` is the whole vocabulary the reconciler (`services/hik_sync.py`) is
allowed to speak to the portal, and it is deliberately short: list the
departments, the access levels and the persons; add a person, rename them, grant
their access and take it away -- by the effective period, by a move to another
department, or by unassigning their own level (amendment D) -- send and read
their face. **There is no delete** -- not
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
    refused at once. `refuse_in_quarantine("Hik-Connect")` runs before anything
    else: the standby holds the plant's `.env`, keys included. **No request or
    answer body is ever logged** -- the token call carries the secret key, and an
    answer names people; the log gets the status code and the portal's sentence.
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
from typing import Any, Protocol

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
    HikPerson,
    HikRef,
    HikRefused,
)

__all__ = [
    "HikAuthError",
    "HikCatalogItem",
    "HikContractPending",
    "HikError",
    "HikGateway",
    "HikOutage",
    "HikPerson",
    "HikRef",
    "HikRefused",
    "HttpHikGateway",
]

TOKEN_KEY = "hik:token"  # noqa: S105 — a Redis key name, not a secret

# Three attempts, as `TG_MAX_ATTEMPTS`: the portal is reached over the same
# plant uplink that blinks.
MAX_ATTEMPTS = 3
FIRST_BACKOFF_SECONDS = 1.0
# At most three requests a second.
MIN_INTERVAL_SECONDS = 1 / 3

QUARANTINE_WHAT = "Hik-Connect"

# The clock and the wait, by module-level name so the suite can replace them:
# patching `time.monotonic` itself would stop the event loop's own clock.
_monotonic = time.monotonic
_sleep = asyncio.sleep


class HikGateway(Protocol):
    """Everything the ERP may ask of the portal. No delete, no apply, by design."""

    async def list_departments(self) -> list[HikCatalogItem]: ...

    async def list_access_levels(self) -> list[HikCatalogItem]: ...

    async def list_persons(self) -> list[HikPerson]: ...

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

    async def grant_access(self, ref: HikRef, level_id: str) -> None: ...

    async def set_validity(self, ref: HikRef, ends_on: date | None) -> bool:
        """End the person's effective period on `ends_on`, or reopen it with None.

        False, with nothing sent, when the API has no period for a person.
        """
        ...

    async def move_person(self, ref: HikRef, department_id: str | None) -> None:
        """Move the person to a department; None is the team's root."""
        ...

    async def revoke_access(self, ref: HikRef) -> None:
        """Unassign the person's own levels, leaving the person and the face."""
        ...

    async def upload_face(self, ref: HikRef, jpeg: bytes) -> None: ...

    async def face_state(self, ref: HikRef) -> bool | None: ...


@dataclass(frozen=True)
class _Token:
    access_token: str
    domain: str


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

    # ---- the plumbing -----------------------------------------------------

    async def _space(self) -> None:
        async with self._spacing:
            wait = self._last_start + MIN_INTERVAL_SECONDS - _monotonic()
            if wait > 0:
                await _sleep(wait)
            self._last_start = _monotonic()

    async def _send(self, url: str, call: hik_api.ApiCall, headers: dict[str, str]) -> Any:
        """One call with the house retry loop. Answers the decoded JSON body.

        A 4xx is `HikRefused` at once -- persistence changes nothing there. A
        network failure, a 5xx or a 429 is tried three times; then `HikOutage`.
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
                    "[HIK] Збій зв'язку з порталом (%s), спроба %s/%s",
                    type(e).__name__,
                    attempt,
                    MAX_ATTEMPTS,
                )
            else:
                status = response.status_code
                if status < 400:
                    return _decoded(response)
                message = hik_api.portal_message(_decoded(response)) or response.reason_phrase
                if status != 429 and status < 500:
                    logger.error("[HIK] Портал відмовив (%s: %s)", status, message)
                    raise HikRefused(status, message)
                logger.warning(
                    "[HIK] Портал відповів %s (%s), спроба %s/%s",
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

    async def _fresh_token(self) -> _Token:
        call = hik_api.token_call(self._app_key, self._secret_key)
        try:
            body = await self._send(self._base, call, {})
        except HikRefused as e:
            if e.code in (401, 403):
                raise HikAuthError(e.message) from e
            raise
        answer = hik_api.parse_token(body)
        token = _Token(
            access_token=answer.access_token,
            domain=hik_api.domain_url(answer.area_domain, self._base),
        )
        ttl = hik_api.token_ttl(answer.expire_time, time.time())
        await redis_client.set(
            TOKEN_KEY,
            json.dumps({"token": token.access_token, "domain": token.domain}),
            ex=ttl,
        )
        return token

    async def _token(self) -> _Token:
        cached = await redis_get_str(TOKEN_KEY)
        if cached:
            try:
                stored = json.loads(cached)
                return _Token(access_token=stored["token"], domain=stored["domain"])
            except (ValueError, KeyError, TypeError):
                await redis_client.delete(TOKEN_KEY)
        return await self._fresh_token()

    async def _call(self, build: Callable[[], hik_api.ApiCall]) -> Any:
        """Quarantine, the contract, the token, the call; a 401 re-fetches once."""
        refuse_in_quarantine(QUARANTINE_WHAT)
        # Built before the token: a call still `HikContractPending` costs nothing.
        call = build()
        token = await self._token()
        try:
            return await self._send(token.domain, call, {hik_api.TOKEN_HEADER: token.access_token})
        except HikRefused as e:
            if e.code != 401:
                raise
        await redis_client.delete(TOKEN_KEY)
        token = await self._fresh_token()
        try:
            return await self._send(token.domain, call, {hik_api.TOKEN_HEADER: token.access_token})
        except HikRefused as e:
            if e.code == 401:
                raise HikAuthError(e.message) from e
            raise

    # ---- the vocabulary -----------------------------------------------------

    async def list_departments(self) -> list[HikCatalogItem]:
        return hik_api.parse_departments(await self._call(hik_api.list_departments_call))

    async def list_access_levels(self) -> list[HikCatalogItem]:
        return hik_api.parse_access_levels(await self._call(hik_api.list_access_levels_call))

    async def list_persons(self) -> list[HikPerson]:
        """Every page, in one list: the reconciler diffs the whole set at once."""
        persons: list[HikPerson] = []
        page: int | None = 1
        while page is not None:
            current = page
            body = await self._call(functools.partial(hik_api.list_persons_call, current))
            persons.extend(hik_api.parse_persons(body))
            page = hik_api.next_page(body, current)
        return persons

    async def add_person(
        self,
        code: str,
        first_name: str,
        last_name: str,
        full_name: str,
        department_id: str | None,
    ) -> HikRef:
        body = await self._call(
            lambda: hik_api.add_person_call(code, first_name, last_name, full_name, department_id)
        )
        return hik_api.parse_added_person(body, code)

    async def rename_person(
        self, ref: HikRef, first_name: str, last_name: str, full_name: str
    ) -> None:
        await self._call(
            lambda: hik_api.rename_person_call(
                ref.code, ref.person_id, first_name, last_name, full_name
            )
        )

    async def grant_access(self, ref: HikRef, level_id: str) -> None:
        await self._call(lambda: hik_api.grant_access_call(ref.code, ref.person_id, level_id))

    async def set_validity(self, ref: HikRef, ends_on: date | None) -> bool:
        refuse_in_quarantine(QUARANTINE_WHAT)
        maybe = hik_api.set_validity_call(ref.code, ref.person_id, ends_on)
        if maybe is None:
            return False
        call: hik_api.ApiCall = maybe
        await self._call(lambda: call)
        return True

    async def move_person(self, ref: HikRef, department_id: str | None) -> None:
        await self._call(lambda: hik_api.move_person_call(ref.code, ref.person_id, department_id))

    async def revoke_access(self, ref: HikRef) -> None:
        await self._call(lambda: hik_api.revoke_access_call(ref.code, ref.person_id))

    async def upload_face(self, ref: HikRef, jpeg: bytes) -> None:
        await self._call(lambda: hik_api.upload_face_call(ref.code, ref.person_id, jpeg))

    async def face_state(self, ref: HikRef) -> bool | None:
        body = await self._call(lambda: hik_api.face_state_call(ref.code, ref.person_id))
        return hik_api.parse_face_state(body)

    async def check_keys(self) -> None:
        """Fetch a token and nothing else: whether the keys are accepted.

        The one call that is real today, for the card's «Перевірити ключ» and for
        «ХК-2»'s probe. Quarantine refuses it like any other.
        """
        refuse_in_quarantine(QUARANTINE_WHAT)
        await redis_client.delete(TOKEN_KEY)
        await self._fresh_token()


def _decoded(response: httpx.Response) -> Any:
    """The JSON body, or None -- never raised over, never logged."""
    try:
        return response.json()
    except ValueError:
        return None
