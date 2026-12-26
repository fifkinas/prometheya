"""The door from home: setting the password, the login, the press, the reads («СК-45»).

P-125 D5-D7 with P-151 A1. The cookie, the session rows and the one test of
«open» live in `core/home_session.py`; this module is everything that moves.

Redis keys, all under `home:`:
- `home:poll:{t}`     the browser's half of a login (JSON, 300 s): the account,
                      the password's date, the SHA-256 of the browser's nonce;
- `home:confirm:{t}`  the chat's half, naming the poll token (300 s, single use);
                      every right password gets its own pair and its own prompt;
- `home:prompts:{id}` prompts sent to the chat this hour (at most six);
- `home:day:{id}`     wrong passwords today from every address, to 00:00 Kyiv;
- `home:off:{t}`      the «Вимкнути» button under the switch-on notice (24 h).
The per-address budget is `core/door_budget.py` under the subject
`home:{id}` (or `home:` + `number_subject` for a contact that opens nothing).

The door FAILS CLOSED (D6): the house limiter and the door budget let a
request through when Redis is down, which is right for the plant and wrong
for a password door on the internet. Nobody's shift depends on this door.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import re
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Literal, NamedTuple

from fastapi import HTTPException, Request
from redis.exceptions import RedisError
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from core import door_budget, e2e_two_factor
from core.home_session import (
    HOME_SESSION_DAYS,
    HomeUser,
    OpenedHomeSession,
    home_door_open,
    live_home_sessions,
    open_home_session,
    read_auth_settings,
    revoke_home_sessions,
    verify_home_token,
)
from core.logger import logger
from core.passwords import (
    MAX_SECRET_BYTES,
    burn_verification_time,
    hash_secret,
    password_too_short,
    verify_secret,
)
from core.ratelimit import client_ip
from core.redis_client import redis_client, redis_get_str
from core.role_registry import password_2fa_roles
from core.schemas import post_label
from core.security import promotion_step
from core.sessions import device_label_from
from core.timeutils import as_aware, now_kyiv
from database.models import AdminActionLog, AuthSettings, HomeSession, Worker
from services import payments, self_production, self_profile, telegram_service, worker_requests
from services.auth_service import _find_by_contact, normalise_contact

# --- Sentences a person reads -------------------------------------------------

REFUSED = "Невірний номер або пароль"
UNAVAILABLE = "Вхід з дому тимчасово недоступний"
SEND_FAILED = (
    "Не вдалося надіслати повідомлення в Telegram. Відкрийте чат з ботом, натисніть /start "
    "і спробуйте ввійти ще раз."
)
TOO_MANY_PROMPTS = "Забагато запитів на вхід за годину. Спробуйте пізніше."
DENIED = "Вхід відхилено в Telegram."
EXPIRED = "Час підтвердження минув. Введіть пароль ще раз."

NEEDS_TELEGRAM = "Спочатку підключіть Telegram"
NEEDS_TELEGRAM_PUT = "Спочатку підключіть Telegram - без нього вхід з дому не працює"
NEEDS_FLOOR_PROOF = "Відскануйте код зі столу"
CHAT_CHANGED = "Telegram змінився - задайте пароль ще раз"
SWITCH_OFF = "Вхід з дому зараз вимкнено на заводі"
MANAGEMENT_DOOR = "Для керівників вхід з дому - це звичайний вхід за паролем і Telegram"
# Also read by a long-standing manager who unlinked the bot (`promotion_step`
# answers "telegram" for them too), so it names the unfinished sign-in, not a
# promotion.
PROMOTION_FIRST = (
    "Спершу завершіть налаштування входу керівника: пароль і Telegram. Після цього "
    "входитимете з дому звичайним входом керівника."
)
ARCHIVED = "Обліковий запис переведено в архів"
PROBATION_HOME = (
    "Цей телефон довірений лише сьогодні - увімкнути вхід з дому можна через 2 години після входу"
)
PASSWORD_TOO_LONG = "Пароль задовгий - скоротіть його."  # noqa: S105 — a sentence
PASSWORD_IS_YOURS = (
    "Пароль не може бути вашим номером телефону, табельним номером чи іменем - придумайте інший."  # noqa: S105 — a sentence
)
NOT_ENABLED = "Вхід з дому не увімкнено"
SESSION_NOT_FOUND = "Такого входу з дому немає"

LOGIN_PROMPT = (
    "Хтось входить у ваш кабінет з дому: {device}, {time}. Це ви? Якщо ні - натисніть "
    "«Ні, це не я», і пароль буде скинуто."
)
ENABLED_NOTICE = (
    "Вхід з дому увімкнено з телефону {label}. Цей телефон пам'ятає вхід 90 днів. "
    "Якщо це були не ви - натисніть «Вимкнути»."
)
BURNED_NOTICE = (
    "Пароль для входу з дому скинуто: його знав хтось інший. Задайте новий у «Мій профіль» → "
    "«Вхід з дому», коли будете на заводі."
)
SWITCHED_OFF_NOTICE = "Вхід з дому вимкнено. Усі входи з дому завершено."
DAY_CLOSED_NOTICE = (
    "Вхід з дому закрито до півночі: сьогодні {count} разів ввели неправильний пароль. "
    "Якщо це були не ви - задайте новий пароль у «Мій профіль» → «Вхід з дому», коли "
    "будете на заводі."
)

JOURNAL = "Паролі"
REASON_NEW_PASSWORD = "Задано новий пароль для входу з дому"  # noqa: S105 — a reason
REASON_SWITCHED_OFF = "Вхід з дому вимкнено"
REASON_BURNED = "Пароль скинуто з Telegram"
REASON_ENDED_BY_PHONE = "Завершено з телефону"
REASON_LOGGED_OUT = "Вихід"

# --- Numbers ------------------------------------------------------------------

TOKEN_TTL_SECONDS = 300
OFF_TTL_SECONDS = 24 * 3600
MAX_PROMPTS_PER_HOUR = 6
PROMPT_WINDOW_SECONDS = 3600
MAX_MISSES_PER_DAY = 10

CALLBACK_OK = "home_ok_"
CALLBACK_NO = "home_no_"
CALLBACK_OFF = "homeoff_"

_TOKEN_BYTES = 32


def _subject(worker_id: int) -> str:
    return f"home:{worker_id}"


def _nobody(contact: str) -> str:
    return "home:" + door_budget.number_subject(contact)


def _seconds_to_midnight(at: datetime) -> int:
    tomorrow = (at + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    return max(int((tomorrow - at).total_seconds()), 1)


def _unavailable() -> HTTPException:
    return HTTPException(status_code=503, detail=UNAVAILABLE)


def _journal(db: AsyncSession, worker: Worker, line: str) -> None:
    db.add(
        AdminActionLog(
            admin_name=worker.full_name,
            action_type=JOURNAL,
            description=f"{line} (№{worker.unique_code})",
            subject_worker_id=worker.id,
        )
    )


def _clear_columns(worker: Worker) -> None:
    worker.home_password_hash = None
    worker.home_password_set_at = None
    worker.home_password_chat_id = None


async def clear_home_counters(worker_id: int) -> None:
    """Lift the home door's budget of one account from every address, and its day."""
    subject = _subject(worker_id)
    keys = [f"home:day:{worker_id}", f"home:day:{worker_id}:told"]
    for kind in ("lockout", "fails", "rate"):
        keys += [k async for k in redis_client.scan_iter(match=f"{kind}:{subject}:*", count=500)]
    await redis_client.delete(*keys)


# --- The cabinet's block: state, set, switch off --------------------------------


def closed_sentence(reason: str | None) -> str | None:
    return {
        "switch_off": SWITCH_OFF,
        "archived": ARCHIVED,
        "management": MANAGEMENT_DOOR,
        "promotion": PROMOTION_FIRST,
        "no_chat": NEEDS_TELEGRAM,
        "chat_changed": CHAT_CHANGED,
    }.get(reason or "")


async def home_login_state(db: AsyncSession, worker: Worker, floor_proved: bool) -> dict[str, Any]:
    """`GET /auth/profile/home-login`: what the block in «Мій профіль» draws.

    `available` says whether the PUT would be taken now; `reason` is the
    sentence drawn instead of a button that would fail; `switch_on` is the
    plant's switch, read by the cabinet's card («СК-50»). Never the hash,
    never the chat id.
    """
    settings = await read_auth_settings(db)
    reason = home_door_open(worker, settings)
    enabled = reason is None
    sentence: str | None
    if reason in (None, "no_password"):
        if not worker.tg_chat_id:
            sentence = NEEDS_TELEGRAM
        elif not floor_proved:
            sentence = NEEDS_FLOOR_PROOF
        else:
            sentence = None
    else:
        sentence = closed_sentence(reason)
    sessions = await live_home_sessions(db, worker.id) if worker.home_password_hash else []
    return {
        "available": sentence is None,
        "enabled": enabled,
        # «СК-50»: the cabinet's card about the road home is not drawn while
        # the plant's switch is off — the fact, not a sentence to compare.
        "switch_on": bool(settings is not None and settings.home_login_enabled),
        "set_at": worker.home_password_set_at.isoformat() if worker.home_password_set_at else None,
        "reason": sentence,
        "sessions": [
            {
                "id": row.id,
                "device_label": row.device_label,
                "created_at": row.created_at.isoformat(),
                "last_seen_at": row.last_seen_at.isoformat(),
                "expires_at": row.expires_at.isoformat(),
            }
            for row in sessions
        ],
    }


def _digits(text: str) -> str:
    return re.sub(r"\D", "", text)


def password_is_the_persons_own(worker: Worker, password: str) -> bool:
    """The phone, the payroll number or the name — the three things a colleague knows."""
    folded = re.sub(r"\s+", "", password).casefold()
    if not folded:
        return False
    if worker.unique_code and folded == worker.unique_code.strip().casefold():
        return True
    name = (worker.full_name or "").casefold()
    if folded == re.sub(r"\s+", "", name) or folded in {part for part in name.split() if part}:
        return True
    phone = _digits(worker.phone or "")
    typed = _digits(password)
    # Only a password that is a phone number and nothing else: digits and the
    # separators a phone keyboard adds.
    if phone and typed and re.fullmatch(r"[\d\s+()\-]+", password):
        tails = {phone, phone[-10:], phone[-9:]}
        if typed in tails or typed[-9:] == phone[-9:]:
            return True
    return False


def refuse_unsettable(worker: Worker, settings: AuthSettings | None, password: str) -> None:
    """The PUT's gates after the device: the switch, the bundle, a chat, the password rules."""
    reason = home_door_open(worker, settings)
    if reason == "switch_off":
        raise HTTPException(status_code=403, detail=SWITCH_OFF)
    if reason == "archived":
        raise HTTPException(status_code=403, detail=ARCHIVED)
    if reason == "management":
        raise HTTPException(status_code=403, detail=MANAGEMENT_DOOR)
    if reason == "promotion":
        raise HTTPException(status_code=403, detail=PROMOTION_FIRST)
    if not worker.tg_chat_id:
        raise HTTPException(status_code=409, detail=NEEDS_TELEGRAM_PUT)
    too_short = password_too_short(password)
    if too_short:
        raise HTTPException(status_code=422, detail=too_short)
    if len(password.encode("utf-8")) > MAX_SECRET_BYTES:
        raise HTTPException(status_code=422, detail=PASSWORD_TOO_LONG)
    if password_is_the_persons_own(worker, password):
        raise HTTPException(status_code=422, detail=PASSWORD_IS_YOURS)


async def _send_enabled_notice(worker: Worker, chat: str, label: str) -> None:
    token = secrets.token_urlsafe(16)
    await redis_client.set(
        f"home:off:{token}", json.dumps({"worker_id": worker.id, "chat": chat}), ex=OFF_TTL_SECONDS
    )
    sent = await telegram_service.send_message(
        chat,
        ENABLED_NOTICE.format(label=label),
        reply_markup={
            "inline_keyboard": [[{"text": "Вимкнути", "callback_data": f"{CALLBACK_OFF}{token}"}]]
        },
        parse_mode=None,
        context="HOME ON",
    )
    if not sent:
        await redis_client.delete(f"home:off:{token}")


async def set_home_password(
    db: AsyncSession, worker: Worker, password: str, request: Request
) -> OpenedHomeSession:
    """`PUT /auth/profile/home-login`'s effects, one transaction, the phone signed in (A1).

    The caller has run every gate. One clock value stamps the password and the
    row it opens, so «the row is not older than the password» holds by
    equality. Every older home session ends; the new one stays.
    """
    assert worker.tg_chat_id  # noqa: S101 — refuse_unsettable asked for it a line before
    first = worker.home_password_hash is None
    hashed = await asyncio.to_thread(hash_secret, password)
    at = now_kyiv()
    worker.home_password_hash = hashed
    worker.home_password_set_at = at
    worker.home_password_chat_id = worker.tg_chat_id
    await revoke_home_sessions(db, worker.id, REASON_NEW_PASSWORD)
    opened = await open_home_session(db, worker, request, at=at)
    label = opened.row.device_label
    _journal(
        db,
        worker,
        ("Увімкнув вхід з дому" if first else "Змінив пароль для входу з дому")
        + f" з телефону {label}",
    )
    await db.commit()
    try:
        await clear_home_counters(worker.id)
        await _send_enabled_notice(worker, worker.tg_chat_id, label)
    except RedisError as e:
        # The password is set and the phone signed in; only the notice's button
        # and the counters' lift are lost, and both say so in the log.
        logger.error("[HOME] notice or counters skipped for #%s: %s", worker.id, e)
    return opened


async def switch_off(db: AsyncSession, worker: Worker, line: str, reason: str) -> int:
    """The three columns NULL, every home session revoked, a journal line. The caller commits."""
    _clear_columns(worker)
    ended = await revoke_home_sessions(db, worker.id, reason)
    _journal(db, worker, line)
    return ended


async def end_one_session(db: AsyncSession, worker: Worker, session_id: int) -> None:
    """`DELETE /auth/profile/home-login/sessions/{id}`: one phone off the list."""
    rows = await live_home_sessions(db, worker.id)
    row = next((r for r in rows if r.id == session_id), None)
    if row is None:
        raise HTTPException(status_code=404, detail=SESSION_NOT_FOUND)
    row.revoked_at = now_kyiv()
    row.revoked_reason = REASON_ENDED_BY_PHONE
    await db.commit()


# --- The door: login, poll, press ------------------------------------------------


async def _close_for_the_day(worker: Worker) -> None:
    """Count one wrong password against the account from every address (D6)."""
    key = f"home:day:{worker.id}"
    async with redis_client.pipeline(transaction=True) as pipe:
        pipe.set(key, 0, nx=True, ex=_seconds_to_midnight(now_kyiv()))
        pipe.incr(key)
        _, misses = await pipe.execute()
    if misses < MAX_MISSES_PER_DAY or not worker.tg_chat_id:
        return
    told = await redis_client.set(f"{key}:told", "1", nx=True, ex=_seconds_to_midnight(now_kyiv()))
    if told:
        telegram_service.send_detached(
            telegram_service.send_message(
                worker.tg_chat_id,
                DAY_CLOSED_NOTICE.format(count=misses),
                parse_mode=None,
                context="HOME DAY",
            )
        )


async def _closed_for_the_day(worker_id: int) -> bool:
    misses = await redis_get_str(f"home:day:{worker_id}")
    return misses is not None and int(misses) >= MAX_MISSES_PER_DAY


async def _refuse(subject: str, password: str, address: str, *, burn: bool) -> HTTPException:
    if burn:
        await asyncio.to_thread(burn_verification_time, password)
    fails, closed = await door_budget.charge_failure(subject, address)
    logger.warning(
        "[HOME] refused %s from %s: %d of %d%s",
        subject,
        address,
        fails,
        door_budget.MAX_DOOR_FAILS,
        ", door closed for this address" if closed else "",
    )
    return HTTPException(status_code=404, detail=REFUSED)


async def _send_prompt(chat: str, confirm_token: str, device: str, asked_at: datetime) -> bool:
    if e2e_two_factor.enabled():
        return e2e_two_factor.deliver(chat, confirm_token)
    return await telegram_service.send_message(
        chat,
        # To the second: two prompts in a row read as two attempts, not one.
        LOGIN_PROMPT.format(device=device, time=asked_at.strftime("%H:%M:%S")),
        reply_markup={
            "inline_keyboard": [
                [{"text": "Так, це я", "callback_data": f"{CALLBACK_OK}{confirm_token}"}],
                [{"text": "Ні, це не я", "callback_data": f"{CALLBACK_NO}{confirm_token}"}],
            ]
        },
        parse_mode=None,
        context="HOME 2FA",
    )


def nonce_hash(nonce: str | None) -> str | None:
    """What the request record keeps of the browser's nonce: its SHA-256, never the value."""
    if not nonce:
        return None
    return hashlib.sha256(nonce.encode("utf-8")).hexdigest()


class StartedLogin(NamedTuple):
    poll_token: str
    nonce: str


async def _start_confirmation(worker: Worker, request: Request) -> StartedLogin:
    """One right password, one request: its own poll token, its own prompt, its own nonce.

    Never an existing request handed back: a second caller who knows the
    password would get the first caller's poll, and the owner's «Так» would
    admit both (the security review of 16.11.2026, amending P-125). The nonce
    binds the poll to the browser that typed the password; the router sets it
    as a cookie and the poll is refused without it.
    """
    chat = worker.tg_chat_id
    assert chat  # noqa: S101 — home_door_open asked for the chat
    prompts_key = f"home:prompts:{worker.id}"
    prompts = await redis_client.incr(prompts_key)
    if prompts == 1:
        await redis_client.expire(prompts_key, PROMPT_WINDOW_SECONDS)
    if prompts > MAX_PROMPTS_PER_HOUR:
        raise HTTPException(status_code=429, detail=TOO_MANY_PROMPTS)

    poll_token = secrets.token_urlsafe(_TOKEN_BYTES)
    confirm_token = secrets.token_urlsafe(_TOKEN_BYTES)
    nonce = secrets.token_urlsafe(_TOKEN_BYTES)
    device = device_label_from(request.headers.get("user-agent"))
    asked_at = now_kyiv()
    set_at = worker.home_password_set_at
    data = {
        "worker_id": worker.id,
        "status": "pending",
        "set_at": set_at.isoformat() if set_at else None,
        "nonce": nonce_hash(nonce),
        "asked_at": asked_at.isoformat(),
    }
    await redis_client.set(f"home:poll:{poll_token}", json.dumps(data), ex=TOKEN_TTL_SECONDS)
    await redis_client.set(f"home:confirm:{confirm_token}", poll_token, ex=TOKEN_TTL_SECONDS)

    # Awaited: the browser is not told «натисніть у Telegram» over an empty chat.
    if not await _send_prompt(chat, confirm_token, device, asked_at):
        await redis_client.delete(f"home:poll:{poll_token}", f"home:confirm:{confirm_token}")
        raise HTTPException(status_code=502, detail=SEND_FAILED)
    return StartedLogin(poll_token, nonce)


async def login(db: AsyncSession, contact: str, password: str, request: Request) -> StartedLogin:
    """`POST /home/login`: the poll token and the browser's nonce, or one refusal for
    every closed reason (D6)."""
    address = client_ip(request)
    try:
        # Before the account is read: without the counters a right password
        # would be told from a wrong one for free.
        await redis_client.ping()
    except (RedisError, OSError) as e:
        logger.error("[HOME] Redis unreachable, the home door is shut: %s", e)
        raise _unavailable() from e
    try:
        worker = await _find_by_contact(contact, db)
        subject = _subject(worker.id) if worker else _nobody(normalise_contact(contact))
        if await door_budget.is_locked(subject, address) or await door_budget.attempts_spent(
            subject, address
        ):
            raise HTTPException(status_code=429, detail=door_budget.BUDGET_SPENT_DETAIL)

        if worker is None:
            raise await _refuse(subject, password, address, burn=True)
        settings = await read_auth_settings(db)
        if home_door_open(worker, settings) is not None or await _closed_for_the_day(worker.id):
            raise await _refuse(subject, password, address, burn=True)

        if not await asyncio.to_thread(verify_secret, password, worker.home_password_hash):
            await _close_for_the_day(worker)
            raise await _refuse(subject, password, address, burn=False)

        await door_budget.reset_after_success(subject, address)
        return await _start_confirmation(worker, request)
    except (RedisError, OSError) as e:
        logger.error("[HOME] Redis failed mid-login, the home door is shut: %s", e)
        raise _unavailable() from e


@dataclass
class PollAnswer:
    status: Literal["pending", "denied", "expired", "success"]
    opened: OpenedHomeSession | None = None


def _same_browser(data: dict[str, Any], nonce: str | None) -> bool:
    kept, shown = data.get("nonce"), nonce_hash(nonce)
    return bool(kept and shown and hmac.compare_digest(str(kept), shown))


async def login_status(
    db: AsyncSession, poll_token: str, request: Request, nonce: str | None
) -> PollAnswer:
    """`POST /home/login-status/{t}`; success is one GETDEL, the row before the cookie.

    The poll answers only the browser whose nonce cookie the request was
    started with; any other reads exactly like an unknown token («expired»).
    The GETDEL spends the record, so the nonce cannot be replayed after the
    session cookie is issued.
    """
    try:
        raw = await redis_get_str(f"home:poll:{poll_token}")
        if raw is None or not _same_browser(json.loads(raw), nonce):
            return PollAnswer("expired")
        status = json.loads(raw).get("status")
        if status in ("pending", "denied"):
            return PollAnswer(status)
        claimed = await redis_client.getdel(f"home:poll:{poll_token}")
    except (RedisError, OSError) as e:
        raise _unavailable() from e
    if not claimed:
        return PollAnswer("expired")
    data = json.loads(claimed)
    if data.get("status") != "approved" or not _same_browser(data, nonce):
        return PollAnswer("expired")
    worker = await db.get(Worker, int(data["worker_id"]))
    if worker is None:
        return PollAnswer("expired")
    set_at = worker.home_password_set_at
    # The password the press was about is the one in force, and the door is
    # still open: a «Ні» on another prompt, a new password or a lost chat in
    # those few seconds wins over the press.
    # Compared as instants: the row may come back in another offset than the
    # one the record was written from.
    recorded = data.get("set_at")
    if set_at is None or not recorded or as_aware(set_at) != datetime.fromisoformat(recorded):
        return PollAnswer("expired")
    if home_door_open(worker, await read_auth_settings(db)) is not None:
        return PollAnswer("expired")
    opened = await open_home_session(db, worker, request)
    await db.commit()
    return PollAnswer("success", opened)


PressOutcome = Literal["stale", "not_yours", "approved", "denied"]


async def answer_home_press(
    db: AsyncSession, confirm_token: str, presser_chat: str | None, approve: bool
) -> PressOutcome:
    """The bound chat pressed «Так» or «Ні» under a login prompt.

    `presser_chat` is the chat that holds the message when the presser is that
    same chat, else None. A press from any chat but `tg_chat_id` changes
    nothing and the button stays live. «Ні» burns the password.
    """
    poll_token = await redis_get_str(f"home:confirm:{confirm_token}")
    if poll_token is None:
        return "stale"
    raw = await redis_get_str(f"home:poll:{poll_token}")
    if raw is None:
        await redis_client.delete(f"home:confirm:{confirm_token}")
        return "stale"
    data = json.loads(raw)
    worker = await db.get(Worker, int(data["worker_id"]))
    if worker is None:
        return "stale"
    if presser_chat is None or not worker.tg_chat_id or worker.tg_chat_id != presser_chat:
        return "not_yours"
    if not await redis_client.getdel(f"home:confirm:{confirm_token}"):
        return "stale"

    data["status"] = "approved" if approve else "denied"
    ttl = await redis_client.ttl(f"home:poll:{poll_token}")
    await redis_client.set(f"home:poll:{poll_token}", json.dumps(data), ex=max(int(ttl or 0), 30))
    if approve:
        return "approved"

    if worker.home_password_hash is not None:
        await switch_off(
            db,
            worker,
            "Пароль для входу з дому скинуто з Telegram: «Ні, це не я»",
            REASON_BURNED,
        )
        await db.commit()
    return "denied"


OffOutcome = Literal["stale", "not_yours", "done"]


async def switch_off_from_chat(
    db: AsyncSession, token: str, presser_chat: str | None
) -> OffOutcome:
    """«Вимкнути» under the switch-on notice: single use, 24 h, that chat only."""
    raw = await redis_get_str(f"home:off:{token}")
    if raw is None:
        return "stale"
    data = json.loads(raw)
    if presser_chat is None or presser_chat != data.get("chat"):
        return "not_yours"
    worker = await db.get(Worker, int(data["worker_id"]))
    if worker is None or worker.tg_chat_id != presser_chat:
        return "not_yours"
    if not await redis_client.getdel(f"home:off:{token}"):
        return "stale"
    if worker.home_password_hash is not None:
        await switch_off(db, worker, "Вимкнув вхід з дому з Telegram", REASON_SWITCHED_OFF)
        await db.commit()
    return "done"


# --- What a home session reads (D7) -----------------------------------------------

# Fields that name another person, dropped from every home read wherever they
# sit: who marked the day (`days[].marked_by`, the calendar's too), who voided
# a receipt (nested in a day's `voided_receipts`), who found the defect.
_OTHER_PEOPLE_FIELDS = frozenset({"marked_by", "voided_by_name", "found_by_name"})


def _without_other_people(data: Any) -> Any:
    if isinstance(data, dict):
        return {
            key: _without_other_people(value)
            for key, value in data.items()
            if key not in _OTHER_PEOPLE_FIELDS
        }
    if isinstance(data, list):
        return [_without_other_people(item) for item in data]
    return data


def home_check(user: HomeUser) -> dict[str, Any]:
    return {
        "full_name": user.worker.full_name,
        "specialization_label": post_label(user.worker.specialization),
        "home": True,
        "expires_at": as_aware(user.session.expires_at).isoformat(),
        "days": HOME_SESSION_DAYS,
    }


async def home_profile(db: AsyncSession, user: HomeUser) -> dict[str, Any]:
    profile = await self_profile.own_profile_with_photo(db, user.worker)
    # Nothing is edited from home and no badge is shown there.
    return {**profile, "editable": [], "phone_badge": False}


async def home_pay(db: AsyncSession, user: HomeUser, month: Any) -> Any:
    # «БХ-5»: the same narrowing as `/auth/profile/pay` — `owed` days only.
    return _without_other_people(await payments.own_payments(db, user.worker.id, month))


async def home_requests(db: AsyncSession, user: HomeUser) -> list[dict[str, Any]]:
    """«ЗК-2» D3: the person's own asks from home — read only, by decision.

    Statuses and answers, and the COUNT of files only: a file opens at the
    plant («— відкриваються на заводі»), so no file id or name leaves for an
    internet-facing session. Who answered is another person, dropped like the
    other home reads drop names.
    """
    rows = await worker_requests.own_requests(db, user.worker)
    out = []
    for row in rows:
        files = row.pop("files", [])
        row.pop("resolved_by_name", None)
        out.append({**row, "file_count": len(files)})
    return out


async def home_production(db: AsyncSession, user: HomeUser, day: Any) -> Any:
    # `at_table=False`: the person's own phone at home is not a shared screen.
    data = await self_production.own_production(db, user.worker, day, at_table=False)
    return _without_other_people(data)


async def home_scan_days(db: AsyncSession, user: HomeUser, first: Any, last: Any) -> Any:
    return await self_production.own_scan_days(db, user.worker, first, last)


async def logout(db: AsyncSession, home_code: str | None) -> None:
    """End the session the cookie names, if it names one. Nothing else is touched."""
    claims = verify_home_token(home_code)
    if claims is None:
        return
    row = (
        await db.execute(select(HomeSession).where(HomeSession.jti == claims.session_id))
    ).scalar_one_or_none()
    if row is None or row.worker_id != claims.worker_id or row.revoked_at is not None:
        return
    row.revoked_at = now_kyiv()
    row.revoked_reason = REASON_LOGGED_OUT
    await db.commit()


def management_bundle(worker: Worker) -> bool:
    return worker.system_role in password_2fa_roles()


def bundle_refusal(worker: Worker) -> str | None:
    """The PUT's first refusal for a password post: a pending promotion before the bundle.

    The order of `home_door_open` (P-154 A3): somebody promoted a moment ago
    has no password yet, so «use the ordinary login» would send them nowhere.
    """
    if promotion_step(worker) is not None:
        return PROMOTION_FIRST
    if management_bundle(worker):
        return MANAGEMENT_DOOR
    return None


# --- The plant's switch on «Система» (D4) -----------------------------------------

SWITCH_JOURNAL = "Доступ"


def switch_view(settings: AuthSettings | None) -> dict[str, Any]:
    return {
        "enabled": bool(settings is not None and settings.home_login_enabled),
        "updated_at": settings.updated_at.isoformat()
        if settings is not None and settings.updated_at
        else None,
        "updated_by": settings.updated_by if settings is not None else None,
    }


async def set_switch(db: AsyncSession, enabled: bool, actor: Worker) -> dict[str, Any]:
    """Turn the home door on or off for the whole plant, journalled.

    Off ends every home session at its next request (D3); the passwords stay,
    so switching back on asks nobody to start over. The row is upserted on its
    natural key (invariant 8).
    """
    at = now_kyiv()
    stmt = pg_insert(AuthSettings).values(
        id=1, home_login_enabled=enabled, updated_at=at, updated_by=actor.full_name[:200]
    )
    await db.execute(
        stmt.on_conflict_do_update(
            index_elements=[AuthSettings.id],
            set_={
                "home_login_enabled": stmt.excluded.home_login_enabled,
                "updated_at": stmt.excluded.updated_at,
                "updated_by": stmt.excluded.updated_by,
            },
        )
    )
    db.add(
        AdminActionLog(
            admin_name=actor.full_name,
            action_type=SWITCH_JOURNAL,
            description=(
                "Увімкнув вхід з дому для працівників"
                if enabled
                else "Вимкнув вхід з дому для працівників"
            ),
        )
    )
    await db.commit()
    return switch_view(await read_auth_settings(db))
