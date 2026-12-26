"""A worker signs in from a known phone («СК-30», P-58, M2-21 F1, CWE-1390).

After «СК-24» a worker's identity rested on a phone number and a live code, and
the code proves a screen, not a person: anybody in the hall who knew a
colleague's number could be that colleague from their own pocket. The root is
closed with a known phone rather than a daily PIN, so the owner's «one scan»
stays.

The phone holds a long-lived random cookie (`worker_device`, never read by a
page) and `worker_devices` holds one row per person per phone. `POST /auth/login`
asks `admit` after the person is resolved and before anything is spent:

  (i)   a trusted, unrevoked row of this person -- the login as before;
  (ii)  the person has no trusted phone at all -- trust on first use, a journal
        line, the login as before. `uq_worker_devices_one_first` makes that one
        phone however many logins race for it;
  (iii) otherwise no session: a pending row, the cookie, the code and the
        contact held in Redis (`dev:confirm:{request}`, 10 min), and the phone
        polls `GET /auth/device-status/{request}`.

**Who can vouch.** The person's bound chat (`answer_from_chat`), any trusted
phone of theirs past its probation (`trusted_by='device'`, the cabinet's
«Пристрої»), or the chief on «Пристрої» and the foreman's panel for people within
`reaches()` (`chief:<id>`), unless the waiting phone is the chief's own browser
(`_refuse_own_hand`). The row is the truth about the answer; Redis only holds the
code and the contact while they live, so a yes can never be lost to a Redis blink
once it is committed, and the next scan logs in at once.

**Trust on first use is probation, not trust** (P-59, principle 5). A phone trusted
on the number and a live code alone, or on a chief's word, may do nothing in its
first 2 h that outlives its session or widens the account's circle: no contacts, no
PIN, no vouching for another phone, no Telegram binding. `belt_refuses` is the one
predicate; a phone the person vouched for themselves passes at once.

**A chat stands on a live trusted phone, or on nothing** («СК-35», «СК-39»).
`workers.tg_bound_device_id` names the phone the chat stands on, or is NULL: the
password door, a chat from before the column, a chat the promotion undo bound back.
Every revoke of a phone row settles the chat (`_settle_chat`): the chat's own
«Замінити» and the anchor's own move it to the new phone; anything else drops it and
keeps its say over the next binding for a week, because otherwise the chat answers
«Так» for the next phone of whoever bound it.

**One phone per person by default.** Every confirming screen offers «Замінити телефон»
(trust the new one, forget the rest and end their sessions: the primary
button) and «Додати другий». So a phone that slipped in under first use while
the person was away is forgotten at the person's first confirmation. That is the
accepted residual of a night deploy, named in the design: somebody signs in as X
before X does that morning, the list and the journal show it.

**The hash names the person.** `token_hash` is the sha256 of
`<worker_id>:<cookie>`. A phone has one cookie however many people sign in on it,
so a worker who borrows a colleague's phone costs the colleague nothing, and the
design's unique `token_hash` still holds for one person's one phone. It is unique
among live rows: a forgotten phone that asks again writes a new row and the old
one stays as the record.

The position is never a gate here («В-63»): it is only written down, for the people
asked to vouch and for the «СК-33» list.
"""

from __future__ import annotations

import hashlib
import json
import re
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Literal, cast

from fastapi import HTTPException, Request, Response
from sqlalchemy import CursorResult, func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from core.geo_signal import DENIED, Geo, distance_words, far_metres, place_line, plant_point
from core.logger import logger
from core.permissions import Permission
from core.redis_client import redis_client
from core.security import DEVICE_COOKIE_MAX_AGE, DEVICE_COOKIE_PARAMS, floor_proof_required
from core.sessions import device_label_from, revoke_for_device
from core.stealth import is_masked_for, sees_hidden
from core.timeutils import now_kyiv
from database.models import AdminActionLog, Worker, WorkerDevice, WorkerSession, Workplace
from services import (
    foreman_service,
    power_watch,
    telegram_binding,
    telegram_service,
    worker_journal,
)
from services.admin_authority import assert_can_manage, can_manage
from services.notification_prefs import filter_chats
from services.role_service import workers_with_permission
from services.spec_order import spec_priority_map, spec_rank

# The request's life in Redis. The code it holds has its own (СК-31's 11 min).
CONFIRM_TTL = 600
_CONFIRM_KEY = "dev:confirm:{request}"
# The other direction, so a list of waiting rows can find their requests.
_DEVICE_KEY = "dev:req:{device}"
# New requests per person per ten minutes. Every one of them is a message to
# somebody's chat, and a live code in the hall is all it takes to ask.
FLOOD_LIMIT = 10
_FLOOD_KEY = "dev:flood:{worker}"

# The belt: F1's minimum, kept behind the known phone (see `belt_refuses`).
BELT_WINDOW = timedelta(hours=2)

TRUSTED = "trusted"
PENDING = "pending"
REVOKED = "revoked"

VIA_TELEGRAM = "telegram"
VIA_DEVICE = "device"
BY_FIRST = "first"
BY_CHIEF_PREFIX = "chief:"

Answer = Literal["replace", "add", "deny"]
REPLACE: Answer = "replace"
ADD: Answer = "add"
DENY: Answer = "deny"

CONFIRM_TITLE = "Новий телефон - потрібне підтвердження"
# «СК-55» E5: the old phone may be the lost one, so its line names the road
# that needs no phone at all: the foreman's panel («Нові телефони»,
# `foreman_requests`) answers for his own people.
VIA_LINES = {
    VIA_TELEGRAM: "Підтвердіть у Telegram: бот надіслав вам запит. "
    "Немає доступу - попросіть бригадира.",
    VIA_DEVICE: "Підтвердіть на своєму старому телефоні: «Мій профіль» → «Пристрої». "
    "Немає старого телефону? Підтвердити може бригадир зі свого екрана.",
}
RESCAN = "Відскануйте код ще раз"
DENIED_DETAIL = "Вхід з цього телефону відхилено. Якщо це помилка - зверніться до бригадира."
REQUEST_GONE = "Запит застарів - людина має відсканувати код ще раз"
REQUEST_DECIDED = "На цей запит уже відповіли"
OWN_REQUEST = "Власний новий телефон підтверджують у Telegram або на старому телефоні"
NOT_A_KNOWN_PHONE = "Це можна зробити лише зі знайомого телефону"
DEVICE_NOT_FOUND = "Пристрій не знайдено"
BELT_REFUSAL = (
    "Цей вхід ще свіжий, а телефон новий - змінити контакти чи PIN-код "
    "можна через 2 години після входу"
)
PROBATION_ANSWER = (
    "Цей телефон довірений лише сьогодні - підтвердити інший можна через 2 години "
    "після входу або через керівника"
)
PROBATION_LINK = (
    "Цей телефон довірений лише сьогодні - підключити Telegram можна через 2 години після входу"
)
PROBATION_FORGET = (
    "Цей телефон довірений лише сьогодні - забути інший можна через 2 години "
    "після входу або через керівника"
)
OWN_HAND = "Цей телефон у ваших руках - підтвердити його має сама людина або інший керівник"
CHAT_GONE_WITH_PHONE = "Telegram відв'язано разом із телефоном"
CHAT_MOVED_TO_PHONE = "Telegram тепер за телефоном"
CHAT_NOT_REMEMBERED = (
    "Зараз не вдалося відв'язати Telegram разом із телефоном - спробуйте за хвилину"
)
FLOOD_REFUSAL = "Забагато запитів на новий телефон - спробуйте за 10 хвилин"
NO_CONFIRMATION = "Підтвердження нового телефону зараз недоступне - спробуйте за хвилину"

REASON_REPLACED = "Замінено новим телефоном"
REASON_DENIED = "Вхід відхилено"
REASON_STALE = "Запит застарів"
REASON_FORGOTTEN_SELF = "Ви забули цей пристрій"
REASON_FORGOTTEN_BY_CHIEF = "Забуто керівництвом"
# What a chief's forget stored until «Ж-15c»: his full name followed it. Such
# rows stay as they are and are read as the sentence above (`_phone`).
_FORGOTTEN_BY_NAME = "Забуто: "
SESSION_ENDED_REPLACED = "Телефон замінено новим"
SESSION_ENDED_FORGOTTEN = "Пристрій забуто"

_TRUSTED_WORDS = {
    BY_FIRST: "перший вхід",
    VIA_TELEGRAM: "через Telegram",
    VIA_DEVICE: "зі старого телефону",
}
_CHIEF_WORD = "керівником"

# `secrets.token_urlsafe(16)`: 128 random bits. Anything else is not a cookie of
# ours and is replaced rather than hashed.
_TOKEN_SHAPE = re.compile(r"^[A-Za-z0-9_-]{22}$")


def new_token() -> str:
    return secrets.token_urlsafe(16)


def readable_token(raw: str | None) -> str | None:
    return raw if raw and _TOKEN_SHAPE.match(raw) else None


def token_hash(worker_id: int, token: str) -> str:
    return hashlib.sha256(f"{worker_id}:{token}".encode()).hexdigest()


def cookie_of(request: Request) -> str | None:
    """The device cookie this browser holds, as it came. Its path is `/`, so it
    reaches a chief's route as well as the login."""
    return request.cookies.get(DEVICE_COOKIE_PARAMS["key"])


def set_device_cookie(response: Response, token: str) -> None:
    """Hand the phone its cookie, or give the one it holds another 400 days."""
    response.set_cookie(value=token, max_age=DEVICE_COOKIE_MAX_AGE, **DEVICE_COOKIE_PARAMS)


def place_of(workplace_code: str | None, geo: Geo | None) -> str:
    """Where a phone stood, as the people asked to vouch for it read it."""
    where = f"стіл {workplace_code}" if workplace_code else "екран у цеху"
    line = place_line(geo.state, geo.lat, geo.lon, geo.accuracy_m) if geo is not None else None
    return f"{where}, {line}"[:200] if line else where[:200]


def where_of(label: str, place: str | None) -> str:
    return f"{label}, {place}" if place else label


def trusted_word(trusted_by: str | None) -> str | None:
    if trusted_by is None:
        return None
    return _TRUSTED_WORDS.get(trusted_by, _CHIEF_WORD)


def _journal(db: AsyncSession, worker: Worker, actor_name: str, sentence: str) -> None:
    """The plant's journal and the person's, in the caller's transaction."""
    db.add(
        AdminActionLog(
            admin_name=actor_name,
            action_type="Пристрої",
            description=f"{worker.full_name}: {sentence}",
            subject_worker_id=worker.id,
        )
    )
    worker_journal.record(
        db,
        worker_id=worker.id,
        actor_name=actor_name,
        action_type="other",
        details=sentence,
    )


# --------------------------------------------------------------------------
# The login's branch
# --------------------------------------------------------------------------
@dataclass(slots=True)
class Admission:
    """What the login may do on this phone. `state` is `trusted` or `pending`."""

    state: str
    device: WorkerDevice
    token: str


async def _live_row(db: AsyncSession, digest: str) -> WorkerDevice | None:
    return (
        await db.execute(
            select(WorkerDevice).where(
                WorkerDevice.token_hash == digest, WorkerDevice.revoked_at.is_(None)
            )
        )
    ).scalar_one_or_none()


async def _has_trusted(db: AsyncSession, worker_id: int) -> bool:
    found = await db.execute(
        select(WorkerDevice.id)
        .where(
            WorkerDevice.worker_id == worker_id,
            WorkerDevice.trusted_at.is_not(None),
            WorkerDevice.revoked_at.is_(None),
        )
        .limit(1)
    )
    return found.first() is not None


async def _trust_on_first_use(
    db: AsyncSession, worker: Worker, digest: str, row: WorkerDevice | None, label: str, place: str
) -> WorkerDevice | None:
    """The person's first phone, or None when another login got there first."""
    now = now_kyiv()
    if row is not None:
        # This phone was already waiting and the person's other phones have
        # since been forgotten. The savepoint keeps a lost race from killing
        # the transaction the pending branch goes on with.
        try:
            async with db.begin_nested():
                row.trusted_at = now
                row.trusted_by = BY_FIRST
                row.last_seen_at = now
                row.place = place
        except IntegrityError:
            await db.refresh(row)
            return None
        return row
    new_id = (
        await db.execute(
            pg_insert(WorkerDevice)
            .values(
                worker_id=worker.id,
                token_hash=digest,
                label=label,
                place=place,
                trusted_at=now,
                trusted_by=BY_FIRST,
            )
            .on_conflict_do_nothing()
            .returning(WorkerDevice.id)
        )
    ).scalar_one_or_none()
    return await db.get(WorkerDevice, new_id) if new_id is not None else None


async def admit(
    db: AsyncSession, worker: Worker, raw_cookie: str | None, request: Request, place: str
) -> Admission:
    """Which of the three a login is. Flushes, never commits: a login refused
    further on (a code some other device took) must leave no first phone behind.
    """
    token = readable_token(raw_cookie) or new_token()
    digest = token_hash(worker.id, token)
    label = device_label_from(request.headers.get("user-agent"))
    row = await _live_row(db, digest)

    if row is not None and row.trusted_at is not None:
        row.last_seen_at = now_kyiv()
        row.place = place
        return Admission(TRUSTED, row, token)

    if not await _has_trusted(db, worker.id):
        first = await _trust_on_first_use(db, worker, digest, row, label, place)
        if first is not None:
            _journal(
                db, worker, worker.full_name, f"Перший телефон прив'язано: {where_of(label, place)}"
            )
            await db.flush()
            return Admission(TRUSTED, first, token)
        # The race was lost, possibly to this same phone in a second tab.
        row = await _live_row(db, digest)
        if row is not None and row.trusted_at is not None:
            return Admission(TRUSTED, row, token)

    new_id = (
        await db.execute(
            pg_insert(WorkerDevice)
            .values(worker_id=worker.id, token_hash=digest, label=label, place=place)
            .on_conflict_do_update(
                index_elements=[WorkerDevice.token_hash],
                index_where=WorkerDevice.revoked_at.is_(None),
                set_={"last_seen_at": func.now(), "place": place},
            )
            .returning(WorkerDevice.id)
        )
    ).scalar_one()
    pending = (
        await db.execute(
            select(WorkerDevice)
            .where(WorkerDevice.id == new_id)
            .execution_options(populate_existing=True)
        )
    ).scalar_one()
    await _sweep_stale(db, worker.id, keep_id=pending.id)
    return Admission(PENDING, pending, token)


async def _sweep_stale(db: AsyncSession, worker_id: int, keep_id: int) -> None:
    """Close the person's waiting rows nobody answered. Their requests are gone."""
    await db.execute(
        update(WorkerDevice)
        .where(
            WorkerDevice.worker_id == worker_id,
            WorkerDevice.id != keep_id,
            WorkerDevice.trusted_at.is_(None),
            WorkerDevice.revoked_at.is_(None),
            WorkerDevice.last_seen_at < now_kyiv() - timedelta(seconds=CONFIRM_TTL),
        )
        .values(revoked_at=now_kyiv(), revoked_reason=REASON_STALE)
        .execution_options(synchronize_session=False)
    )


# --------------------------------------------------------------------------
# The request: the code and the contact, held while they live
# --------------------------------------------------------------------------
@dataclass(slots=True)
class DeviceRequest:
    request_id: str
    worker_id: int
    device_id: int
    session_id: str
    contact: str
    via: str
    geo: dict[str, Any] | None = None

    def to_json(self) -> str:
        return json.dumps(
            {
                "w": self.worker_id,
                "d": self.device_id,
                "s": self.session_id,
                "c": self.contact,
                "v": self.via,
                "g": self.geo,
            }
        )


def _decode_request(request_id: str, raw: str | bytes) -> DeviceRequest:
    data = json.loads(raw)
    return DeviceRequest(
        request_id=request_id,
        worker_id=data["w"],
        device_id=data["d"],
        session_id=data["s"],
        contact=data["c"],
        via=data["v"],
        geo=data.get("g"),
    )


def _geo_body(geo: Geo | None) -> dict[str, Any] | None:
    """A reading as `geo_signal.parse` reads it back when the login completes."""
    if geo is None:
        return None
    if geo.lat is None or geo.lon is None:
        return {"state": geo.state}
    return {"lat": geo.lat, "lon": geo.lon, "accuracy_m": geo.accuracy_m}


async def load_request(request_id: str) -> DeviceRequest | None:
    """The live request, or None. A malformed id is simply no request."""
    if not request_id or not _TOKEN_SHAPE.match(request_id):
        return None
    try:
        raw = await redis_client.get(_CONFIRM_KEY.format(request=request_id))
    except Exception as e:
        logger.warning("[ТЕЛЕФОН] Запит не прочитано: %s", e)
        return None
    return _decode_request(request_id, raw) if raw else None


async def take_request(request_id: str) -> DeviceRequest | None:
    """Spend a request: of two polls at once, one completes the login."""
    raw = await redis_client.getdel(_CONFIRM_KEY.format(request=request_id))
    return _decode_request(request_id, raw) if raw else None


async def open_request(
    worker: Worker, device: WorkerDevice, session_id: str, contact: str, geo: Geo | None
) -> tuple[DeviceRequest, bool]:
    """Hold the code and the contact for this phone. `(request, is_new)`.

    A phone that scans again while its request lives keeps the same request with
    the fresh code in it: one question to the chat, however many scans.
    """
    via = VIA_TELEGRAM if worker.tg_chat_id else VIA_DEVICE
    try:
        known = await redis_client.get(_DEVICE_KEY.format(device=device.id))
        if known:
            request_id = known.decode() if isinstance(known, bytes) else str(known)
            live = await load_request(request_id)
            if live is not None:
                live.session_id = session_id
                live.contact = contact
                live.geo = _geo_body(geo)
                await redis_client.set(
                    _CONFIRM_KEY.format(request=request_id), live.to_json(), keepttl=True
                )
                return live, False
        flood_key = _FLOOD_KEY.format(worker=worker.id)
        count = await redis_client.incr(flood_key)
        if count == 1:
            await redis_client.expire(flood_key, CONFIRM_TTL)
        if count > FLOOD_LIMIT:
            raise HTTPException(status_code=429, detail=FLOOD_REFUSAL)
        request_id = secrets.token_urlsafe(16)
        fresh = DeviceRequest(
            request_id, worker.id, device.id, session_id, contact, via, _geo_body(geo)
        )
        await redis_client.set(
            _CONFIRM_KEY.format(request=request_id), fresh.to_json(), ex=CONFIRM_TTL
        )
        await redis_client.set(_DEVICE_KEY.format(device=device.id), request_id, ex=CONFIRM_TTL)
    except HTTPException:
        raise
    except Exception as e:
        # Holding nothing means nobody could ever complete this login, so it is
        # said now rather than after a question nobody can answer.
        logger.warning("[ТЕЛЕФОН] Redis не прийняв запит: %s", e)
        raise HTTPException(status_code=503, detail=NO_CONFIRMATION) from e
    return fresh, True


async def ask_the_chat(worker: Worker, device: WorkerDevice, pending: DeviceRequest) -> None:
    """The question to the bound chat, after the row is committed: the answer can
    arrive at once. A chat that stayed empty is not named to the phone."""
    if pending.via != VIA_TELEGRAM or not worker.tg_chat_id:
        return
    where = where_of(device.label, device.place)
    if await telegram_service.send_device_request(worker.tg_chat_id, where, pending.request_id):
        return
    pending.via = VIA_DEVICE
    try:
        await redis_client.set(
            _CONFIRM_KEY.format(request=pending.request_id), pending.to_json(), keepttl=True
        )
    except Exception as e:
        logger.warning("[ТЕЛЕФОН] Запит не оновлено: %s", e)


def state_of(row: WorkerDevice) -> str:
    if row.revoked_at is not None:
        return REVOKED
    return TRUSTED if row.trusted_at is not None else PENDING


async def phone_of_request(
    db: AsyncSession, pending: DeviceRequest, raw_cookie: str | None
) -> WorkerDevice | None:
    """The request's row, only for the phone that asked: the id alone completes nothing."""
    token = readable_token(raw_cookie)
    if token is None:
        return None
    row = await db.get(WorkerDevice, pending.device_id, populate_existing=True)
    if row is None or row.token_hash != token_hash(pending.worker_id, token):
        return None
    return row


# --------------------------------------------------------------------------
# The answer, by any of the three channels
# --------------------------------------------------------------------------
@dataclass(slots=True)
class Answered:
    result: str  # "trusted" or "denied"
    replaced: int
    replaced_ids: list[int]
    # The answer took the person's chat with the phone it stood on («СК-39»).
    chat_gone: bool = False


async def tell_the_chief(db: AsyncSession, worker: Worker, *, actor_id: int | None = None) -> None:
    """The refusal, to whoever can forget a device. Never in the way of the answer."""
    try:
        recipients = await workers_with_permission(
            db, Permission.MANAGE_DEVICES, exclude_id=actor_id, skip_hidden=False
        )
        if worker.is_hidden:
            recipients = [person for person in recipients if sees_hidden(person)]
        chats = await filter_chats(db, "new_phone_refused", recipients)
        name = telegram_service.escape_html(worker.full_name)
        await telegram_service.notify_chats(
            chats, f"Хтось намагався увійти як {name} з нового телефону - відхилено"
        )
    except Exception as e:
        logger.error("[ТЕЛЕФОН] Керівника не повідомлено: %s", e)


@dataclass(slots=True)
class DroppedChat:
    """A chat that went with the phone it stood on: the last place to tell."""

    chat: str
    where: str
    # That phone forgot itself: the person did this, and hears it in those words.
    by_itself: bool = False


def _chat_gone_act(worker: Worker, where: str) -> str:
    """The sentence after a chief's name, for the keepers and the «Безпека» journal."""
    return (
        f"відв'язав Telegram «{worker.full_name}» (№{worker.unique_code}) "
        f"разом із телефоном {where}"
    )


async def _settle_chat(
    db: AsyncSession,
    worker: Worker,
    revoked: list[WorkerDevice],
    *,
    acting_device_id: int | None,
    actor_name: str,
    chat_answered: bool = False,
    trusted: WorkerDevice | None = None,
    replacing: bool = False,
    by_chief: bool = False,
) -> DroppedChat | None:
    """Keep the rule at a revoke: a chat stands on a live trusted phone, or on nothing
    («СК-39»); in the caller's transaction, before its commit. `docs/auth.md` has the
    table.

    `trusted` is the phone this answer just trusted, None on a forget. A chat with no
    phone on record, a password's or an older one, never goes this way and is never
    moved. With a live anchor there is nothing to settle. Otherwise the anchor was just
    revoked (`revoked`), or died before this fix:

    - the chat's own answer or the anchor's own moves the chat to `trusted`;
    - «Додати другий» by anybody else changes nothing, the residual `docs/auth.md` names;
    - everything else drops the chat, the phone that forgets itself included.

    A dropped chat keeps its say over the next binding for a week. Redis failing there
    fails the whole answer, the order `clear_telegram_binding` uses for its forget: a
    drop without its memory lets a stolen phone put its own chat in.

    The device rows are flushed first and the worker locked second, the order
    `auth_bot._bind_chat` takes them in, so a bind racing this forget is either seen
    here or sees a revoked phone. `tg_bound_device_id` stays filled on a drop: that is
    what the cabinet reads to say so.
    """
    await db.flush()
    await db.refresh(worker, ["tg_chat_id", "tg_bound_device_id"], with_for_update=True)
    chat = worker.tg_chat_id
    bound_id = worker.tg_bound_device_id
    if not chat or bound_id is None:
        return None
    anchor = next((phone for phone in revoked if phone.id == bound_id), None)
    just_revoked = anchor is not None
    if anchor is None:
        anchor = await db.get(WorkerDevice, bound_id, populate_existing=True)
    if anchor is None or state_of(anchor) == TRUSTED:
        return None

    own_hand = chat_answered or acting_device_id == bound_id
    if trusted is not None and own_hand:
        worker.tg_bound_device_id = trusted.id
        where = where_of(trusted.label, trusted.place)
        _journal(db, worker, actor_name, f"{CHAT_MOVED_TO_PHONE}: {where}")
        return None
    if trusted is not None and not replacing:
        return None

    try:
        await telegram_binding.remember_previous_chat(worker.id, chat)
    except Exception as e:
        logger.error("[ТЕЛЕФОН] The dropped chat was not remembered: %s", e)
        await db.rollback()
        raise HTTPException(status_code=503, detail=CHAT_NOT_REMEMBERED) from e
    where = where_of(anchor.label, anchor.place)
    worker.tg_chat_id = None
    _journal(db, worker, actor_name, f"{CHAT_GONE_WITH_PHONE}: {where}")
    if by_chief:
        db.add(
            AdminActionLog(
                admin_name=actor_name,
                action_type=power_watch.JOURNAL_ACTION,
                description=f"{actor_name} {_chat_gone_act(worker, where)}",
                subject_worker_id=worker.id,
            )
        )
    return DroppedChat(chat, where, by_itself=just_revoked and acting_device_id == bound_id)


async def _tell_the_chat_it_went(dropped: DroppedChat) -> None:
    """After the commit, and never in the way of the answer."""
    try:
        await telegram_service.send_chat_unbound_with_phone(
            dropped.chat, dropped.where, by_itself=dropped.by_itself
        )
    except Exception as e:
        logger.error("[ТЕЛЕФОН] The dropped chat was not told: %s", e)


async def _tell_the_keepers(
    db: AsyncSession, worker: Worker, dropped: DroppedChat, actor_id: int | None
) -> None:
    """A chief's hand took the chat («СК-39», F3): the road a keeper's clear takes.
    After the commit, and never in the way of the answer."""
    try:
        actor = await db.get(Worker, actor_id) if actor_id is not None else None
        if actor is not None:
            await power_watch.announce(db, actor, _chat_gone_act(worker, dropped.where))
    except Exception as e:
        logger.error("[ТЕЛЕФОН] The keepers were not told about a dropped chat: %s", e)


async def _tell_the_person(
    db: AsyncSession,
    worker: Worker,
    where: str,
    *,
    actor_id: int | None,
    actor_name: str,
    replaced: bool,
    dropped: DroppedChat | None,
) -> None:
    """A chief trusted a phone in this person's name («СК-36»): their chat hears it,
    the chat as it stood before this answer. After the commit, and never in the way
    of the vouch."""
    try:
        chat = dropped.chat if dropped is not None else worker.tg_chat_id
        if not chat:
            return
        actor = await db.get(Worker, actor_id) if actor_id is not None else None
        named = actor is not None and not is_masked_for(worker, actor)
        await telegram_service.send_phone_vouched(
            chat,
            actor_name if named else None,
            where,
            replaced=replaced,
            chat_gone=dropped is not None,
        )
    except Exception as e:
        logger.error("[ТЕЛЕФОН] The person was not told about a chief's vouch: %s", e)


async def answer_request(
    db: AsyncSession,
    pending: DeviceRequest,
    answer: Answer,
    *,
    by: str,
    actor_name: str,
    actor_id: int | None = None,
    acting_device_id: int | None = None,
) -> Answered:
    """Trust or refuse the waiting phone; commits. The guard is the UPDATE's WHERE,
    so of two people pressing at once exactly one answer lands.

    `acting_device_id` is the phone answering on the old-phone channel: `_settle_chat`
    reads it, and whether the chat itself answered, to decide what the person's chat
    stands on after this.
    """
    worker = await db.get(Worker, pending.worker_id)
    row = await db.get(WorkerDevice, pending.device_id, populate_existing=True)
    if worker is None or row is None:
        raise HTTPException(status_code=404, detail=REQUEST_GONE)
    where = where_of(row.label, row.place)
    now = now_kyiv()
    values: dict[str, object] = (
        {"revoked_at": now, "revoked_reason": REASON_DENIED}
        if answer == DENY
        else {"trusted_at": now, "trusted_by": by, "last_seen_at": now}
    )
    moved = await db.execute(
        update(WorkerDevice)
        .where(
            WorkerDevice.id == row.id,
            WorkerDevice.trusted_at.is_(None),
            WorkerDevice.revoked_at.is_(None),
        )
        .values(**values)
        .execution_options(synchronize_session=False)
    )
    if not cast("CursorResult[Any]", moved).rowcount:
        raise HTTPException(status_code=409, detail=REQUEST_DECIDED)

    if answer == DENY:
        _journal(db, worker, actor_name, f"Вхід з нового телефону відхилено: {where}")
        await db.commit()
        await tell_the_chief(db, worker, actor_id=actor_id)
        return Answered("denied", 0, [])

    replaced: list[WorkerDevice] = []
    if answer == REPLACE:
        others = (
            (
                await db.execute(
                    select(WorkerDevice).where(
                        WorkerDevice.worker_id == worker.id,
                        WorkerDevice.id != row.id,
                        WorkerDevice.trusted_at.is_not(None),
                        WorkerDevice.revoked_at.is_(None),
                    )
                )
            )
            .scalars()
            .all()
        )
        for other in others:
            other.revoked_at = now
            other.revoked_reason = REASON_REPLACED
            await revoke_for_device(db, other.id, SESSION_ENDED_REPLACED)
            replaced.append(other)
    tail = "; попередній забуто" if replaced else ""
    _journal(
        db,
        worker,
        actor_name,
        f"Новий телефон підтверджено ({trusted_word(by)}): {where}{tail}",
    )
    by_chief = by.startswith(BY_CHIEF_PREFIX)
    dropped = await _settle_chat(
        db,
        worker,
        replaced,
        acting_device_id=acting_device_id,
        actor_name=actor_name,
        chat_answered=by == VIA_TELEGRAM,
        trusted=row,
        replacing=answer == REPLACE,
        by_chief=by_chief,
    )
    await db.commit()
    if by_chief:
        await _tell_the_person(
            db,
            worker,
            where,
            actor_id=actor_id,
            actor_name=actor_name,
            replaced=bool(replaced),
            dropped=dropped,
        )
        if dropped is not None:
            await _tell_the_keepers(db, worker, dropped, actor_id)
    elif dropped is not None:
        await _tell_the_chat_it_went(dropped)
    replaced_ids = [phone.id for phone in replaced]
    return Answered("trusted", len(replaced_ids), replaced_ids, chat_gone=dropped is not None)


@dataclass(slots=True)
class ChatAnswer:
    """What the bot does with a press, in words it does not have to compose."""

    toast: str
    alert: bool = False
    # (text, callback_data) rows when the press asks a further question.
    keyboard: list[list[tuple[str, str]]] | None = None
    # A line for the end of the message when the press settled it.
    stamp: str | None = None


CHAT_ACTIONS = ("yes", "no", "rep", "add")


async def answer_from_chat(
    db: AsyncSession, request_id: str, action: str, chat_id: str
) -> ChatAnswer:
    """A press in the person's own chat. A forwarded message changes nothing: the
    question went to exactly one chat, and a press from any other is refused.

    «Так, це я» trusts nothing yet: it opens the two ways of saying yes, because
    one phone per person is the default and a yes that left two phones behind
    would be the wrong default.
    """
    pending = await load_request(request_id)
    if pending is None:
        return ChatAnswer(REQUEST_GONE, alert=True, stamp=REQUEST_GONE)
    worker = await db.get(Worker, pending.worker_id)
    if worker is None or worker.tg_chat_id != chat_id:
        logger.warning("[ТЕЛЕФОН] Чужий дотик до кнопки з чату %s", chat_id)
        return ChatAnswer("Цей запит належить іншому акаунту.", alert=True)
    if action == "yes":
        return ChatAnswer(
            "Оберіть, що зробити зі старим телефоном.",
            keyboard=[
                [("Замінити телефон", f"devc:rep:{request_id}")],
                [("Додати другий", f"devc:add:{request_id}")],
                [("Ні", f"devc:no:{request_id}")],
            ],
        )
    answer: Answer = DENY if action == "no" else REPLACE if action == "rep" else ADD
    try:
        await answer_request(db, pending, answer, by=VIA_TELEGRAM, actor_name=worker.full_name)
    except HTTPException as refusal:
        return ChatAnswer(str(refusal.detail), alert=True, stamp=str(refusal.detail))
    if answer == DENY:
        return ChatAnswer("Вхід відхилено.", stamp="Вхід відхилено, керівника повідомлено.")
    if answer == REPLACE:
        return ChatAnswer("Телефон замінено.", stamp="Телефон замінено, старий забуто.")
    return ChatAnswer("Другий телефон додано.", stamp="Другий телефон додано.")


# --------------------------------------------------------------------------
# The chief's two gates and the foreman's third
# --------------------------------------------------------------------------
async def _refuse_own_hand(
    db: AsyncSession, pending: DeviceRequest, target: Worker, actor_cookie: str | None
) -> None:
    """403 when the waiting phone is the browser asking to confirm it («СК-36», F5).

    A chief scanned a code as a subordinate and said yes from the same browser. The
    hash names the person and the cookie the browser, so the actor's cookie under the
    target's id is that row's hash exactly when the two are one browser. A browser
    with no readable cookie is not the asking browser: a password session never held
    one. A cleared cookie or a second handset is the residual `docs/auth.md` names.
    """
    row = await db.get(WorkerDevice, pending.device_id, populate_existing=True)
    if row is None or row.worker_id != target.id:
        raise HTTPException(status_code=404, detail=REQUEST_GONE)
    token = readable_token(actor_cookie)
    if token is not None and secrets.compare_digest(token_hash(target.id, token), row.token_hash):
        raise HTTPException(status_code=403, detail=OWN_HAND)


async def load_for_chief(
    db: AsyncSession, actor: Worker, request_id: str, actor_cookie: str | None
) -> tuple[DeviceRequest, Worker]:
    """A request a chief may answer, with both gates of the sibling write.

    The sibling is the dossier's card write (`update_worker_profile`): the rank
    ladder and the stealth rule on top of the route's right. An id the reader may
    not see answers exactly what a dead id answers. Your own new phone is not
    yours to vouch for, whatever your right says, and neither is a phone in your
    own hand under somebody else's name (`_refuse_own_hand`).
    """
    pending = await load_request(request_id)
    target = await db.get(Worker, pending.worker_id) if pending is not None else None
    if pending is None or target is None or is_masked_for(actor, target):
        raise HTTPException(status_code=404, detail=REQUEST_GONE)
    if target.id == actor.id:
        raise HTTPException(status_code=403, detail=OWN_REQUEST)
    assert_can_manage(actor, target)
    await _refuse_own_hand(db, pending, target, actor_cookie)
    return pending, target


async def load_for_foreman(
    db: AsyncSession, actor: Worker, request_id: str, actor_cookie: str | None
) -> tuple[DeviceRequest, Worker]:
    """`load_for_chief` narrowed to the actor's own people (`reaches`)."""
    pending, target = await load_for_chief(db, actor, request_id, actor_cookie)
    reach, posts = await foreman_service.print_reach_of(db, actor)
    if not foreman_service.reaches(actor, target, reach, posts):
        raise HTTPException(status_code=404, detail=REQUEST_GONE)
    return pending, target


# --------------------------------------------------------------------------
# The lists
# --------------------------------------------------------------------------
async def _requests_of(
    db: AsyncSession, rows: list[tuple[WorkerDevice, Worker]]
) -> list[dict[str, object]]:
    """The waiting rows whose request still lives, in the words the screens draw."""
    if not rows:
        return []
    try:
        known = await redis_client.mget([_DEVICE_KEY.format(device=row.id) for row, _ in rows])
    except Exception as e:
        logger.warning("[ТЕЛЕФОН] Запити не прочитано: %s", e)
        return []
    ranks = await spec_priority_map(db)
    listed: list[dict[str, object]] = []
    for (row, worker), raw in zip(rows, known, strict=True):
        if not raw:
            continue
        listed.append(
            {
                "request_id": raw.decode() if isinstance(raw, bytes) else str(raw),
                "worker_id": worker.id,
                "worker_name": worker.full_name,
                "spec_order": spec_rank(ranks, worker),
                "label": row.label,
                "place": row.place,
                "asked_at": row.last_seen_at.isoformat(),
            }
        )
    return listed


async def _waiting_rows(
    db: AsyncSession, worker_id: int | None = None
) -> list[tuple[WorkerDevice, Worker]]:
    stmt = (
        select(WorkerDevice, Worker)
        .join(Worker, Worker.id == WorkerDevice.worker_id)
        .where(
            WorkerDevice.trusted_at.is_(None),
            WorkerDevice.revoked_at.is_(None),
            WorkerDevice.last_seen_at > now_kyiv() - timedelta(seconds=CONFIRM_TTL),
            Worker.archived_at.is_(None),
        )
        .order_by(WorkerDevice.last_seen_at.desc())
        .limit(200)
    )
    if worker_id is not None:
        stmt = stmt.where(WorkerDevice.worker_id == worker_id)
    return [(row, worker) for row, worker in (await db.execute(stmt)).all()]


async def own_requests(db: AsyncSession, worker_id: int) -> list[dict[str, object]]:
    return await _requests_of(db, await _waiting_rows(db, worker_id))


async def chief_requests(db: AsyncSession, actor: Worker) -> list[dict[str, object]]:
    """«Нові телефони» on «Пристрої»: both gates of `load_for_chief`, as a filter."""
    return await _requests_of(
        db,
        [
            (row, worker)
            for row, worker in await _waiting_rows(db)
            if worker.id != actor.id
            and not is_masked_for(actor, worker)
            and can_manage(actor, worker)
        ],
    )


async def foreman_requests(db: AsyncSession, actor: Worker) -> list[dict[str, object]]:
    """The same on the foreman's panel, for the actor's own people."""
    reach, posts = await foreman_service.print_reach_of(db, actor)
    return await _requests_of(
        db,
        [
            (row, worker)
            for row, worker in await _waiting_rows(db)
            if worker.id != actor.id
            and not is_masked_for(actor, worker)
            and can_manage(actor, worker)
            and foreman_service.reaches(actor, worker, reach, posts)
        ],
    )


def _seen_subquery() -> Any:
    """The latest a session on each phone was used: fresher than the row's login stamp."""
    return (
        select(
            WorkerSession.device_id.label("device_id"),
            func.max(WorkerSession.last_seen_at).label("seen"),
        )
        .where(WorkerSession.device_id.is_not(None))
        .group_by(WorkerSession.device_id)
        .subquery()
    )


def _phone(row: WorkerDevice, seen: datetime | None) -> dict[str, object]:
    last_seen = max(row.last_seen_at, seen) if seen is not None else row.last_seen_at
    ended = row.revoked_reason
    if ended is not None and ended.startswith(_FORGOTTEN_BY_NAME):
        ended = REASON_FORGOTTEN_BY_CHIEF
    return {
        "id": row.id,
        "label": row.label,
        "place": row.place,
        "first_seen_at": row.created_at.isoformat(),
        "last_seen_at": last_seen.isoformat(),
        "state": state_of(row),
        "trusted_at": row.trusted_at.isoformat() if row.trusted_at else None,
        "trusted_word": trusted_word(row.trusted_by),
        "revoked_at": row.revoked_at.isoformat() if row.revoked_at else None,
        "revoked_reason": ended,
    }


async def own_phones(
    db: AsyncSession, worker_id: int, current_device_id: int | None
) -> list[dict[str, object]]:
    """The person's phones, the one in hand first, then the live ones, the newest first.

    A forgotten or refused phone stays on the list, as an ended session does:
    «забуто вчора» is what somebody asking about a strange phone needs to read.

    `binds_telegram` marks the chat's anchor, so the screen can warn before a press
    that takes the chat with it. A dropped chat's column stays filled, and nothing is
    left to warn about then.
    """
    chat = (
        await db.execute(
            select(Worker.tg_chat_id, Worker.tg_bound_device_id).where(Worker.id == worker_id)
        )
    ).first()
    anchor_id = chat.tg_bound_device_id if chat is not None and chat.tg_chat_id else None
    seen = _seen_subquery()
    rows = (
        await db.execute(
            select(WorkerDevice, seen.c.seen)
            .outerjoin(seen, seen.c.device_id == WorkerDevice.id)
            .where(WorkerDevice.worker_id == worker_id)
            .order_by(WorkerDevice.last_seen_at.desc())
            .limit(30)
        )
    ).all()
    listed = [
        {
            **_phone(row, last),
            "is_current": row.id == current_device_id,
            "binds_telegram": row.id == anchor_id,
        }
        for row, last in rows
    ]
    listed.sort(key=lambda item: (not item["is_current"], item["state"] == REVOKED))
    return listed


async def plant_phones(
    db: AsyncSession, actor: Worker, worker_id: int | None = None
) -> list[dict[str, object]]:
    """The live trusted phones for «Пристрої», with the two gates as a filter."""
    seen = _seen_subquery()
    stmt = (
        select(WorkerDevice, Worker, seen.c.seen)
        .join(Worker, Worker.id == WorkerDevice.worker_id)
        .outerjoin(seen, seen.c.device_id == WorkerDevice.id)
        .where(
            WorkerDevice.trusted_at.is_not(None),
            WorkerDevice.revoked_at.is_(None),
            Worker.archived_at.is_(None),
        )
        .order_by(WorkerDevice.last_seen_at.desc())
        .limit(500)
    )
    if worker_id is not None:
        stmt = stmt.where(WorkerDevice.worker_id == worker_id)
    ranks = await spec_priority_map(db)
    return [
        {
            **_phone(row, last),
            "worker_id": worker.id,
            "worker_name": worker.full_name,
            "spec_order": spec_rank(ranks, worker),
        }
        for row, worker, last in (await db.execute(stmt)).all()
        if not is_masked_for(actor, worker) and can_manage(actor, worker)
    ]


# --------------------------------------------------------------------------
# «Не з заводу» («СК-33»)
# --------------------------------------------------------------------------
NOT_FROM_PLANT_DAYS = 14
# What the screen draws, and what is read to find it. The far test is Python
# (the one haversine in `geo_signal`), so the read has to be wider than the list:
# a fortnight is about 200 people × 14 days of 12 h cookies, nearly all near.
NOT_FROM_PLANT_SHOWN = 300
NOT_FROM_PLANT_READ = 5000
# A proof this close to the session's opening is the login itself: `open_session`
# stamps both in one request. Later, a live cookie scanned a code (`prove_device`).
SAME_LOGIN = timedelta(seconds=30)

KIND_FIRST = "first"
KIND_NEW_DEVICE = "new_device"
KIND_LOGIN = "login"
KIND_SEAT = "seat"

PLACE_DENIED = "відмовлено"
PLACE_NONE = "немає"


def _login_kind(
    opened: datetime,
    proved: datetime,
    trusted_at: datetime | None,
    trusted_by: str | None,
    first_on_phone: bool,
    window_start: datetime,
) -> str:
    """What the reading on a session row came with.

    A row keeps the latest reading only (`record_geo`), so a later scan is what
    the row says. A phone trusted before the window may have had its first
    session pruned, which would make an ordinary login look like its first.
    """
    if proved - opened > SAME_LOGIN:
        return KIND_SEAT
    if trusted_at is not None and trusted_at >= window_start and first_on_phone:
        return KIND_FIRST if trusted_by == BY_FIRST else KIND_NEW_DEVICE
    return KIND_LOGIN


async def logins_not_from_plant(db: AsyncSession, actor: Worker) -> dict[str, object]:
    """The code-proved logins of the last fortnight the position does not place at the plant.

    A far point, a refused permission, or no reading at all. A password login
    proves nothing about the plant and is never asked for a position, and a PIN
    or a badge is at its table by definition: neither is on this list. A point
    with no plant point set cannot be called far, so the screen says so.
    The coordinates stay here: the chief reads a distance, not somebody's address.
    A person archived since stays on the list, marked: the login happened either way.
    """
    window_start = now_kyiv() - timedelta(days=NOT_FROM_PLANT_DAYS)
    first_on_phone = func.min(WorkerSession.id).over(partition_by=WorkerSession.device_id)
    rows = (
        await db.execute(
            select(
                WorkerSession,
                Worker,
                WorkerDevice.trusted_at,
                WorkerDevice.trusted_by,
                first_on_phone.label("first_on_phone"),
            )
            .join(Worker, Worker.id == WorkerSession.worker_id)
            .outerjoin(WorkerDevice, WorkerDevice.id == WorkerSession.device_id)
            .where(WorkerSession.proved_at >= window_start, WorkerSession.station_code.is_(None))
            .order_by(WorkerSession.proved_at.desc(), WorkerSession.id.desc())
            .limit(NOT_FROM_PLANT_READ)
        )
    ).all()

    plant_known = plant_point() is not None
    table_labels = dict(
        (await db.execute(select(Workplace.code, Workplace.label_uk))).tuples().all()
    )
    logins: list[dict[str, object]] = []
    truncated = len(rows) == NOT_FROM_PLANT_READ
    for session, worker, trusted_at, trusted_by, first_id in rows:
        far = far_metres(
            session.geo_state, session.geo_lat, session.geo_lon, session.geo_accuracy_m
        )
        if far is None and session.geo_lat is not None:
            continue
        if is_masked_for(actor, worker) or not can_manage(actor, worker):
            continue
        if len(logins) == NOT_FROM_PLANT_SHOWN:
            truncated = True
            break
        if far is not None:
            place = distance_words(far)
        else:
            place = PLACE_DENIED if session.geo_state == DENIED else PLACE_NONE
        logins.append(
            {
                "session_id": session.id,
                "worker_id": worker.id,
                "worker_name": worker.full_name,
                "archived": worker.archived_at is not None,
                "at": session.proved_at.isoformat(),
                "far_m": far,
                "place": place,
                "device": session.device_label,
                "kind": _login_kind(
                    session.created_at,
                    session.proved_at,
                    trusted_at,
                    trusted_by,
                    first_id == session.id,
                    window_start,
                ),
                "table": (
                    table_labels.get(session.proved_station_code, session.proved_station_code)
                    if session.proved_station_code
                    else None
                ),
            }
        )
    return {
        "days": NOT_FROM_PLANT_DAYS,
        "plant_known": plant_known,
        "truncated": truncated,
        "logins": logins,
    }


# --------------------------------------------------------------------------
# Forgetting, and what a session's phone is worth
# --------------------------------------------------------------------------
async def forget_device(
    db: AsyncSession,
    row: WorkerDevice,
    worker: Worker,
    *,
    reason: str,
    actor_name: str,
    acting_device_id: int | None,
    actor_id: int | None = None,
) -> bool:
    """End a phone and every session opened from it (`jti` revoke); commits. Whether
    the person's chat went with it.

    `acting_device_id` is the phone in the forgetter's hand, None for a chief, and
    `actor_id` is that chief, whose hand the keepers hear of. The chat goes with the
    phone it stands on, whoever forgets it, that phone itself included («СК-39»).
    """
    dropped = None
    if row.revoked_at is None:
        row.revoked_at = now_kyiv()
        row.revoked_reason = reason
        await revoke_for_device(db, row.id, SESSION_ENDED_FORGOTTEN)
        _journal(db, worker, actor_name, f"Пристрій забуто: {where_of(row.label, row.place)}")
        dropped = await _settle_chat(
            db,
            worker,
            [row],
            acting_device_id=acting_device_id,
            actor_name=actor_name,
            by_chief=actor_id is not None,
        )
    await db.commit()
    if dropped is None:
        return False
    await _tell_the_chat_it_went(dropped)
    if actor_id is not None:
        await _tell_the_keepers(db, worker, dropped, actor_id)
    return True


async def own_device(db: AsyncSession, worker_id: int, device_id: int) -> WorkerDevice | None:
    """Scoped in the WHERE: the id comes off a URL, and somebody else's phone is
    the same answer as one that never existed."""
    return (
        await db.execute(
            select(WorkerDevice).where(
                WorkerDevice.id == device_id, WorkerDevice.worker_id == worker_id
            )
        )
    ).scalar_one_or_none()


async def device_of_session(
    db: AsyncSession, jti: str | None
) -> tuple[WorkerSession | None, WorkerDevice | None]:
    if not jti:
        return None, None
    found = (
        await db.execute(
            select(WorkerSession, WorkerDevice)
            .outerjoin(WorkerDevice, WorkerDevice.id == WorkerSession.device_id)
            .where(WorkerSession.jti == jti)
        )
    ).first()
    return (found[0], found[1]) if found is not None else (None, None)


async def trusted_device_of(
    db: AsyncSession, jti: str | None, worker_id: int
) -> WorkerDevice | None:
    """This session's phone, if it is a trusted, unrevoked phone of this person.

    The owner check matters in the view-as mode: the session is the actor's and
    the person on the screen is somebody else.
    """
    _, device = await device_of_session(db, jti)
    if device is None or device.worker_id != worker_id or state_of(device) != TRUSTED:
        return None
    return device


async def hold_live_phone(db: AsyncSession, worker_id: int, device_id: int) -> bool:
    """Lock the phone a chat is about to be bound from; whether it still stands.

    The lock is held to the caller's commit: `_settle_chat` flushes the revoke of
    this row before it reads the chat, so the two cannot pass each other.
    """
    row = (
        await db.execute(
            select(WorkerDevice)
            .where(WorkerDevice.id == device_id, WorkerDevice.worker_id == worker_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()
    return row is not None and state_of(row) == TRUSTED


def belt_refuses(
    session: WorkerSession | None, device: WorkerDevice | None, now: datetime | None = None
) -> bool:
    """Probation: F1's minimum, kept as a belt behind the known phone (P-59, principle 5).

    A session younger than 2 h that did not come from a trusted phone may do nothing
    that outlives it or widens the account's circle: the contacts, the PIN, a vouch
    for another phone, a Telegram binding. Trust on first use counts only once it is
    2 h old: every worker's session now has a row behind it, and the case this belt
    exists for is the phone number alone, which is exactly what first use is on the
    morning somebody got in before X. A chief's word counts on the same terms
    («СК-36»): a keeper's yes opens the cabinet for the morning and leaves the
    account's credentials alone. A phone the person vouched for passes at once.

    A cookie naming no session row is not refused: nothing mints one for a worker
    today, so it is older than the belt by construction, and `token_version`
    still governs it. The gates a session must prove itself for say so themselves
    (`refuse_on_probation`).
    """
    if session is None:
        return False
    moment = now or now_kyiv()
    if moment - session.created_at >= BELT_WINDOW:
        return False
    if device is None or state_of(device) != TRUSTED:
        return True
    by = device.trusted_by or ""
    return (
        (by == BY_FIRST or by.startswith(BY_CHIEF_PREFIX))
        and device.trusted_at is not None
        and moment - device.trusted_at < BELT_WINDOW
    )


def belt_lifts_at(
    session: WorkerSession | None, device: WorkerDevice | None, now: datetime | None = None
) -> datetime | None:
    """When `belt_refuses` lets this pair go, for the cabinet's waiting row; None
    when it does not refuse now. Whichever of its two clocks reaches 2 h first."""
    if session is None or not belt_refuses(session, device, now):
        return None
    started = session.created_at
    if device is not None and state_of(device) == TRUSTED and device.trusted_at is not None:
        started = min(started, device.trusted_at)
    return started + BELT_WINDOW


async def refuse_on_probation(db: AsyncSession, jti: str | None, refusal: str) -> None:
    """403 with the route's own sentence while the belt holds this session's phone.

    Beside the routes' known-phone gate, not instead of it. A session that cannot be
    found is refused too: it is not `belt_refuses`' cookie from before the rows, it
    is a phone asking to vouch that nothing can vouch for.
    """
    session, device = await device_of_session(db, jti)
    if session is None or belt_refuses(session, device):
        raise HTTPException(status_code=403, detail=refusal)


async def refuse_fresh_session(db: AsyncSession, jti: str | None, user: Worker) -> None:
    """403 when the belt refuses this person's session. Management's credential
    never was the phone, so a password post is not asked (`floor_proof_required`).
    """
    if not floor_proof_required(user):
        return
    session, device = await device_of_session(db, jti)
    if belt_refuses(session, device):
        raise HTTPException(status_code=403, detail=BELT_REFUSAL)
