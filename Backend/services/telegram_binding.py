"""Who may move a Telegram binding, and what the chat that had it may still say («СК-32»).

A bound chat is an account's second factor, so moving it is the takeover worth
stopping. Three short-lived facts live in Redis, read by the bot and written by
both processes:

- a **rebind request**: a password typed in a new chat moved `tg_chat_id` on its
  own until 02.11.2026 (scan finding F2). Now the bound chat gets a single-use
  «Так», and without it nothing moves;
- the **previous chat**: `set_promotion_password` clears the binding, because a
  chat bound under the worker credential is never a management second factor.
  But the same chat opened the tablet door on the number alone, so whoever stood
  there may have been somebody else. The cleared chat keeps its say for a week:
  the same chat binds again with the new password, a different one needs its «Так»;
- an **undo**: the «Це не я» under the message that told that chat;
- a **bind ticket** («СК-53», P-187.3): the site's door mints one for an account
  whose password was just checked and that has no chat. The chat that opens
  `t.me/{bot}?start=bind_{ticket}` is sent a four-digit code and nothing more
  (P-197.1, D1); the binding is written only when that code is typed on the
  site (`services/bind_code.py`). The password is typed on the site and nowhere
  else; the chat only presses «Start» and reads the code.

A keeper's clear in the dossier forgets the previous chat, which is the repair
for a lost phone, and with it every «Це не я» that chat still holds: the undo asks
`previous_chat` before it does anything («СК-37»).

`write_binding` is the one write that gives an account its chat: the bot's
`_bind_chat` (the cabinet's phone link, the old chat's «Так») and the site's
code (`bind_code.redeem_bind_code`) both call it.
"""

import json
import secrets
from typing import NamedTuple

from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from core.redis_client import redis_client, redis_get_str
from core.role_registry import password_2fa_roles
from core.timeutils import now_kyiv
from database.models import AdminActionLog, Worker
from services import power_watch, worker_journal

REBIND_TTL_SECONDS = 600
PREVIOUS_CHAT_TTL_SECONDS = 7 * 24 * 3600

_REBIND_PREFIX = "tg:rebind:"
_PREVIOUS_CHAT_PREFIX = "tg:prev_chat:"
_UNDO_PREFIX = "tg:undo:"
BIND_PREFIX = "tg:bind:"
BIND_TTL_SECONDS = 600
# 32 random bytes are 43 characters; with «bind_» the deep link's payload is 48,
# inside Telegram's 64 for `?start=`.
_BIND_TOKEN_BYTES = 32
BIND_START_PREFIX = "bind_"

# The bot's public handle, the same constant as Frontend/src/features/auth/telegram.ts.
BOT_USERNAME = "prometeya_auth_Bot"

# Telegram caps callback data at 64 bytes; 16 random bytes are 22 characters.
_TOKEN_BYTES = 16

REBIND_CALLBACK = "tgrebind_"
UNDO_CALLBACK = "tgundo_"

REBIND_QUESTION = "Хтось прив'язує ваш акаунт до іншого Telegram. Дозволити?"
# The whole message the chat with the say reads above its «Так», from the bot
# (a cabinet link) and from the site's code alike.
REBIND_QUESTION_TEXT = (
    f"⚠️ <b>{REBIND_QUESTION}</b>\n\n"
    "Запит діє 10 хвилин. Якщо це не ви, нічого не натискайте, змініть пароль "
    "і повідомте керівництво."
)
ASK_A_KEEPER = (
    "Немає доступу до того Telegram? Попросіть керівника зміни або директора очистити "
    "прив'язку у вашій картці - і підключіться знову."
)

# «СК-53» (P-187.3, P-197.1): what a binding by the site's ticket says, shared
# by the bot and the site's code route because both finish such a binding.
BIND_FOREIGN_CHAT = (
    "Цей Telegram уже підключено до іншого облікового запису. Перенести його сюди може "
    "керівник зміни або директор: він відключить Telegram у тому записі."
)
BIND_DONE = "✅ Telegram підключено до Prometheya. Вхід підтверджено."
# The sign-in the ticket was minted for is gone (the code and the old chat's
# «Так» both have to fit in its ten minutes); the binding stands and the site asks again.
BIND_DONE_SIGN_IN_GONE = "✅ Telegram підключено до Prometheya. Увійдіть на сайті ще раз."

# The states of a sign-in a bind ticket was minted for (`auth_session:{poll}`,
# `binding: true`), past the `pending` it is born in: the bot sent the chat its
# code; the right code was typed and the chat with the say was asked.
SIGN_IN_CODE_SENT = "code_sent"
SIGN_IN_OLD_CHAT_ASKED = "old_chat_asked"


class RebindRequest(NamedTuple):
    worker_id: int
    new_chat: str
    old_chat: str
    # The phone whose cabinet link asked («СК-35»); None when a password did.
    device_id: int | None = None
    # «СК-53»: the sign-in a bind ticket was minted for, confirmed when the old
    # chat says «Так», and the new chat's name for the announcement.
    poll: str | None = None
    new_chat_name: str | None = None


class BindTicket(NamedTuple):
    """What a spent `tg:bind:` ticket says: whose account, and which sign-in waits on it."""

    worker_id: int
    poll: str


class UndoRequest(NamedTuple):
    worker_id: int
    chat: str


async def open_rebind_request(
    worker_id: int,
    new_chat: str,
    old_chat: str,
    device_id: int | None = None,
    *,
    poll: str | None = None,
    new_chat_name: str | None = None,
) -> str:
    """The token behind the old chat's «Так». Ten minutes, single-use."""
    token = secrets.token_urlsafe(_TOKEN_BYTES)
    await redis_client.setex(
        f"{_REBIND_PREFIX}{token}",
        REBIND_TTL_SECONDS,
        json.dumps(
            {
                "worker_id": worker_id,
                "new_chat": new_chat,
                "old_chat": old_chat,
                "device_id": device_id,
                "poll": poll,
                "new_chat_name": new_chat_name,
            }
        ),
    )
    return token


async def read_rebind_request(token: str) -> RebindRequest | None:
    """Read and leave: a press from the wrong chat must not spend the owner's button."""
    raw = await redis_get_str(f"{_REBIND_PREFIX}{token}")
    if raw is None:
        return None
    data = json.loads(raw)
    device_id = data.get("device_id")
    poll = data.get("poll")
    name = data.get("new_chat_name")
    return RebindRequest(
        int(data["worker_id"]),
        str(data["new_chat"]),
        str(data["old_chat"]),
        int(device_id) if device_id is not None else None,
        str(poll) if poll else None,
        str(name) if name else None,
    )


async def spend_rebind_request(token: str) -> bool:
    """GETDEL, so two presses of one button move the binding once."""
    return bool(await redis_client.getdel(f"{_REBIND_PREFIX}{token}"))


async def remember_previous_chat(worker_id: int, chat: str) -> None:
    await redis_client.setex(f"{_PREVIOUS_CHAT_PREFIX}{worker_id}", PREVIOUS_CHAT_TTL_SECONDS, chat)


async def previous_chat(worker_id: int) -> str | None:
    return await redis_get_str(f"{_PREVIOUS_CHAT_PREFIX}{worker_id}")


async def forget_previous_chat(worker_id: int) -> None:
    await redis_client.delete(f"{_PREVIOUS_CHAT_PREFIX}{worker_id}")


async def open_undo(worker_id: int, chat: str) -> str:
    """The token behind «Це не я». It lives as long as the chat keeps its say."""
    token = secrets.token_urlsafe(_TOKEN_BYTES)
    await redis_client.setex(
        f"{_UNDO_PREFIX}{token}",
        PREVIOUS_CHAT_TTL_SECONDS,
        json.dumps({"worker_id": worker_id, "chat": chat}),
    )
    return token


async def read_undo(token: str) -> UndoRequest | None:
    raw = await redis_get_str(f"{_UNDO_PREFIX}{token}")
    if raw is None:
        return None
    data = json.loads(raw)
    return UndoRequest(int(data["worker_id"]), str(data["chat"]))


async def spend_undo(token: str) -> bool:
    return bool(await redis_client.getdel(f"{_UNDO_PREFIX}{token}"))


async def drop_undo(token: str) -> None:
    """Burn an undo whose message never reached the chat."""
    await redis_client.delete(f"{_UNDO_PREFIX}{token}")


def undo_keyboard(token: str) -> dict:
    """The inline keyboard `telegram_service.send_message` takes."""
    return {"inline_keyboard": [[{"text": "Це не я", "callback_data": f"{UNDO_CALLBACK}{token}"}]]}


def rebind_keyboard(token: str) -> dict:
    """The old chat's «Так» as `telegram_service.send_message` takes it (the site's code path)."""
    return {"inline_keyboard": [[{"text": "Так", "callback_data": f"{REBIND_CALLBACK}{token}"}]]}


async def write_binding(
    db: AsyncSession,
    worker: Worker,
    chat_id: int | str,
    *,
    device_id: int | None = None,
    tg_name: str | None = None,
) -> None:
    """Give the account this chat, commit, and write down a password account's new binding.

    The one write behind every binding, imported by both processes: the bot's
    `_bind_chat` and the site's code route (`bind_code.redeem_bind_code`,
    P-197.1). A password account's new binding is written three times
    («СК-53», P-187.3): the «Паролі» line of `AdminActionLog`, the person's
    journal, and `power_watch.announce` to the keepers,
    «До запису {ПІБ} підключено Telegram {name}». A worker's cabinet binding
    writes none of these.

    Whatever a caller must hold first (the cabinet's phone, locked before the
    worker's row in `_bind_chat`, «СК-35») it takes before calling this, so its
    lock order stays its own.
    """
    # One chat backs exactly one account: every handler that resolves the
    # sender does it by tg_chat_id with scalar_one_or_none, so leaving the
    # same chat on a second row would crash them all. A re-link moves the
    # chat onto the account being linked.
    await db.execute(
        update(Worker)
        .where(Worker.tg_chat_id == str(chat_id), Worker.id != worker.id)
        .values(tg_chat_id=None, tg_bound_device_id=None)
    )
    newly_bound = worker.tg_chat_id != str(chat_id)
    if newly_bound:
        # A chat that becomes this account's ends every older home password
        # and session, even when the same id comes back after a clear.
        worker.tg_bound_at = now_kyiv()
    worker.tg_chat_id = str(chat_id)
    worker.tg_bound_device_id = device_id
    bound_line = None
    if newly_bound and worker.system_role in password_2fa_roles():
        bound_line = f"До запису {worker.full_name} підключено Telegram {tg_name or 'без імені'}"
        db.add(
            AdminActionLog(
                admin_name=worker.full_name,
                action_type="Паролі",
                description=f"{bound_line} (№{worker.unique_code})",
                subject_worker_id=worker.id,
            )
        )
        worker_journal.record(
            db,
            worker_id=worker.id,
            actor_name=worker.full_name,
            action_type="rights",
            details=f"Підключено Telegram {tg_name or 'без імені'}",
        )
    await db.commit()
    await forget_previous_chat(worker.id)
    if bound_line is not None:
        await power_watch.announce(db, None, bound_line)


async def open_bind_ticket(worker_id: int, poll: str) -> str:
    """The ticket behind `?start=bind_…` («СК-53»): ten minutes, single use, 32 random bytes.

    Minted by the site's door only after the password was checked, for an
    account with no chat; `poll` is the sign-in waiting on it.
    """
    ticket = secrets.token_urlsafe(_BIND_TOKEN_BYTES)
    await redis_client.setex(
        f"{BIND_PREFIX}{ticket}",
        BIND_TTL_SECONDS,
        json.dumps({"worker_id": worker_id, "poll": poll}),
    )
    return ticket


async def spend_bind_ticket(ticket: str) -> BindTicket | None:
    """GETDEL: the first chat that opens the link spends it, and nobody after."""
    if not ticket:
        return None
    raw = await redis_client.getdel(f"{BIND_PREFIX}{ticket}")
    if raw is None:
        return None
    data = json.loads(raw.decode() if isinstance(raw, bytes) else str(raw))
    return BindTicket(int(data["worker_id"]), str(data["poll"]))


def bind_link(ticket: str) -> str:
    """The deep link the site draws as a QR and as «Відкрити Telegram»."""
    return f"https://t.me/{BOT_USERNAME}?start={BIND_START_PREFIX}{ticket}"
