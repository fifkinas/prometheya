"""The four digits that bind a password account's Telegram («СК-53», plan P-197.1, D1).

The site's door mints a bind ticket only after the right password of an
account with no chat (`foreman_service.start_telegram_binding`). Until
P-197.1 the chat that opened `t.me/{bot}?start=bind_{ticket}` was bound on the
spot, so a photographed or forwarded link handed the chat's own powers
(`/shout`, `confirm_tx_`, device answers, the account's notifications) to
whoever opened it first, and with a watched password it was the whole account.
The only guard was a person reading a name the attacker chooses.

Now the link binds nothing. The bot spends the ticket, keeps its refusals and
then calls `offer_bind_code`: four digits, their digest, the chat's id and name
beside the waiting sign-in (`code_sent`, inside the sign-in's own remaining
life), and the code message to the chat. The person types the code on the
sign-in screen; `redeem_bind_code` checks it and only then does what the bot
used to do after the ticket. The ticket proves the password; the code proves
that the chat's holder sits at that browser. The proof flows from the chat to
the browser, which only the person at the browser can carry.

The tries are counted by an atomic `INCR` beside the sign-in, five in all; the
compare is constant-time; the right code is spent by `GETDEL`, so two right
posts bind once.
"""

import hashlib
import hmac
import json
import secrets
from datetime import timedelta
from typing import NamedTuple

from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select

from core import e2e_two_factor
from core.logger import logger
from core.redis_client import redis_client
from core.role_registry import password_2fa_roles
from core.timeutils import now_kyiv, to_kyiv
from database.models import Worker

# The module, not its names: the suite's autouse Telegram stub patches the
# attribute on the module (docs/testing.md).
from services import telegram_binding, telegram_service
from services.foreman_service import approve_bound_sign_in

BIND_CODE_TRIES = 5
_CODE_PREFIX = "tg:bind_code:"
_TRIES_PREFIX = "tg:bind_tries:"
_SESSION_PREFIX = "auth_session:"

# The one expiry sentence the binding screen already says when its poll dies;
# an unknown poll, an expired one and one that is no binding read alike.
CODE_EXPIRED = "Час підтвердження минув. Спробуйте ще раз."
CODE_MISS = "Код не збігається. Залишилось спроб: {n}."
CODE_BURNT = "Код введено неправильно п'ять разів. Почніть вхід ще раз."
# The question never reached the chat with the say (blocked bot, deleted chat):
# nothing can be confirmed, so the sign-in ends and the keeper is named.
OLD_CHAT_SILENT = (
    "Старий Telegram цього запису не відповідає. Керівник зміни або директор відключить "
    "його, тоді почніть вхід ще раз."
)


class BindCodeOffer(NamedTuple):
    """The code the bot sends, and the minute it lives to, Kyiv time («15:47»)."""

    code: str
    until: str


def code_message(offer: BindCodeOffer) -> str:
    """What the chat reads, HTML, as written in the plan."""
    return (
        f"🔒 <b>Код для сайту: {offer.code}</b>\n\n"
        "Введіть його на сторінці входу, де ви щойно вводили пароль. "
        f"Код діє до {offer.until}.\n\n"
        "Нікому не кажіть цей код. Якщо ви зараз не входите на сайт, нічого не робіть."
    )


def _digest(poll: str, code: str) -> str:
    """HMAC of the code keyed by its sign-in: the four digits are never stored as typed,
    and a code is worth nothing under another poll."""
    return hmac.new(poll.encode(), code.encode(), hashlib.sha256).hexdigest()


async def offer_bind_code(
    poll: str, worker_id: int, chat_id: int | str, chat_name: str
) -> BindCodeOffer | None:
    """Mint the four digits for the sign-in a spent bind ticket names; None means the dead link.

    Called by the bot after the ticket's refusals. A sign-in that is gone, not
    pending, no binding one or another account's gets nothing. The digest, the
    chat's id and its name live beside the sign-in for exactly the sign-in's
    remaining life, and the sign-in itself is rewritten with `KEEPTTL` and
    `XX`: its life is never extended, and a sign-in that expired a moment ago
    is not brought back without one.
    """
    key = f"{_SESSION_PREFIX}{poll}"
    raw = await redis_client.get(key)
    if raw is None:
        return None
    session = json.loads(raw)
    if (
        not session.get("binding")
        or session.get("status") != "pending"
        or session.get("foreman_id") != worker_id
    ):
        return None
    left_ms = int(await redis_client.pttl(key) or 0)
    if left_ms <= 0:
        return None

    code = f"{secrets.randbelow(10_000):04d}"
    until = to_kyiv(now_kyiv() + timedelta(milliseconds=left_ms))
    code_key = f"{_CODE_PREFIX}{poll}"
    await redis_client.set(
        code_key,
        json.dumps(
            {"digest": _digest(poll, code), "chat_id": str(chat_id), "chat_name": chat_name}
        ),
        px=left_ms,
    )
    session["status"] = telegram_binding.SIGN_IN_CODE_SENT
    session["telegram_name"] = chat_name
    session["code_until"] = until.isoformat()
    if not await redis_client.set(key, json.dumps(session), xx=True, keepttl=True):
        await redis_client.delete(code_key)
        return None
    if e2e_two_factor.enabled():
        e2e_two_factor.deliver_bind_code(worker_id, code)
    logger.info("[AUTH] bind code sent to a chat for worker %s", worker_id)
    return BindCodeOffer(code, until.strftime("%H:%M"))


def _expired() -> HTTPException:
    return HTTPException(status_code=404, detail=CODE_EXPIRED)


async def _burn(poll: str) -> None:
    """The sign-in ends with everything beside it: the person starts again at the door."""
    await redis_client.delete(
        f"{_SESSION_PREFIX}{poll}", f"{_CODE_PREFIX}{poll}", f"{_TRIES_PREFIX}{poll}"
    )


async def redeem_bind_code(db: AsyncSession, poll: str, code: str) -> dict[str, str]:
    """`POST /foreman/bind-code`: the code typed on the site; the binding happens here or not at all.

    Answers `{status: "approved"}` (bound, the sign-in approved, the next poll
    sets the cookie), `{status: "old_chat_asked"}` (the chat with the say got
    its «Так») or, for a twin post that lost the `GETDEL` to its pair,
    `{status: "accepted"}`. Refuses with 400 and the tries left for a miss,
    410 when the fifth miss burnt the sign-in, 404 with the expiry sentence for
    a poll that is unknown, expired or no binding, 409 for a chat bound to
    another account meanwhile or a chat with the say that cannot be reached.
    """
    key = f"{_SESSION_PREFIX}{poll}"
    raw = await redis_client.get(key)
    if raw is None:
        raise _expired()
    session = json.loads(raw)
    if not session.get("binding"):
        # A plain 2FA sign-in's poll: nothing to count, nothing to say.
        raise _expired()
    status = session.get("status")
    if status in ("approved", telegram_binding.SIGN_IN_OLD_CHAT_ASKED):
        # The code was right a moment ago and is spent: a second post binds nothing.
        return {"status": status}

    tries_key = f"{_TRIES_PREFIX}{poll}"
    tries = int(await redis_client.incr(tries_key))
    if tries == 1:
        await redis_client.pexpire(tries_key, max(int(await redis_client.pttl(key) or 0), 1000))
    if tries > BIND_CODE_TRIES:
        await _burn(poll)
        raise HTTPException(status_code=410, detail=CODE_BURNT)

    stored_raw = await redis_client.get(f"{_CODE_PREFIX}{poll}")
    stored = json.loads(stored_raw) if stored_raw else None
    typed = (code or "").strip()
    # Compared whether or not a code exists yet, so the answer's timing says nothing.
    expected = stored["digest"] if stored else _digest(poll, secrets.token_hex(8))
    right = hmac.compare_digest(_digest(poll, typed), expected)
    if not right or stored is None:
        left = BIND_CODE_TRIES - tries
        if left <= 0:
            await _burn(poll)
            raise HTTPException(status_code=410, detail=CODE_BURNT)
        raise HTTPException(status_code=400, detail=CODE_MISS.format(n=left))

    if await redis_client.getdel(f"{_CODE_PREFIX}{poll}") is None:
        # Its twin took the code first and is binding; this one does nothing.
        return {"status": "accepted"}
    return await _finish(db, poll, session, stored)


async def _finish(db: AsyncSession, poll: str, session: dict, stored: dict) -> dict[str, str]:
    """What the bot did after the ticket until P-197.1, in the same order."""
    chat = str(stored["chat_id"])
    name = str(stored.get("chat_name") or "без імені")
    worker = (
        await db.execute(select(Worker).where(Worker.id == session.get("foreman_id")))
    ).scalar_one_or_none()
    if (
        worker is None
        or worker.archived_at is not None
        or worker.system_role not in password_2fa_roles()
        or not (worker.password_hash or worker.pin_code)
    ):
        await _burn(poll)
        raise _expired()

    # 1. A chat bound to another account since the bot sent the code: a keeper
    # moves it, never a binding.
    foreign = (
        (
            await db.execute(
                select(Worker.id).where(Worker.tg_chat_id == chat, Worker.id != worker.id)
            )
        )
        .scalars()
        .first()
    )
    if foreign is not None:
        await _burn(poll)
        raise HTTPException(status_code=409, detail=telegram_binding.BIND_FOREIGN_CHAT)

    # 2. Another chat has the say: its «Так» binds and approves, in the bot's
    # existing handler (`auth_bot.callback_allow_rebind`).
    holder = worker.tg_chat_id or await telegram_binding.previous_chat(worker.id)
    if holder and holder != chat:
        return await _ask_the_chat_with_the_say(poll, session, worker.id, holder, chat, name)

    # 3. The binding, its three records, the chat's «✅» and the approval.
    await telegram_binding.write_binding(db, worker, chat, tg_name=name)
    approved = await approve_bound_sign_in(
        poll, worker.id, name, from_status=telegram_binding.SIGN_IN_CODE_SENT
    )
    await telegram_service.send_message(
        chat,
        telegram_binding.BIND_DONE if approved else telegram_binding.BIND_DONE_SIGN_IN_GONE,
        parse_mode=None,
        context="BIND",
    )
    if not approved:
        raise _expired()
    return {"status": "approved"}


async def _ask_the_chat_with_the_say(
    poll: str, session: dict, worker_id: int, holder: str, chat: str, name: str
) -> dict[str, str]:
    """The old chat's «Так», sent by the backend; the sign-in waits for it.

    The sign-in moves to `old_chat_asked` BEFORE the question goes out, so a
    press quicker than this function still finds it ready to approve.
    """
    token = await telegram_binding.open_rebind_request(
        worker_id, chat, holder, None, poll=poll, new_chat_name=name
    )
    session["status"] = telegram_binding.SIGN_IN_OLD_CHAT_ASKED
    if not await redis_client.set(
        f"{_SESSION_PREFIX}{poll}", json.dumps(session), xx=True, keepttl=True
    ):
        await telegram_binding.spend_rebind_request(token)
        raise _expired()
    sent = await telegram_service.send_message(
        holder,
        telegram_binding.REBIND_QUESTION_TEXT,
        reply_markup=telegram_binding.rebind_keyboard(token),
        context="BIND",
    )
    if not sent:
        await telegram_binding.spend_rebind_request(token)
        await _burn(poll)
        raise HTTPException(status_code=409, detail=OLD_CHAT_SILENT)
    return {"status": telegram_binding.SIGN_IN_OLD_CHAT_ASKED}
