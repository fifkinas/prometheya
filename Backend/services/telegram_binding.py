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
- an **undo**: the «Це не я» under the message that told that chat.

A keeper's clear in the dossier forgets the previous chat, which is the repair
for a lost phone, and with it every «Це не я» that chat still holds: the undo asks
`previous_chat` before it does anything («СК-37»).
"""

import json
import secrets
from typing import NamedTuple

from core.redis_client import redis_client, redis_get_str

REBIND_TTL_SECONDS = 600
PREVIOUS_CHAT_TTL_SECONDS = 7 * 24 * 3600

_REBIND_PREFIX = "tg:rebind:"
_PREVIOUS_CHAT_PREFIX = "tg:prev_chat:"
_UNDO_PREFIX = "tg:undo:"

# Telegram caps callback data at 64 bytes; 16 random bytes are 22 characters.
_TOKEN_BYTES = 16

REBIND_CALLBACK = "tgrebind_"
UNDO_CALLBACK = "tgundo_"

REBIND_QUESTION = "Хтось прив'язує ваш акаунт до іншого Telegram. Дозволити?"
ASK_A_KEEPER = (
    "Немає доступу до того Telegram? Попросіть керівника зміни або директора очистити "
    "прив'язку у вашій картці — і підключіться знову."
)


class RebindRequest(NamedTuple):
    worker_id: int
    new_chat: str
    old_chat: str
    # The phone whose cabinet link asked («СК-35»); None when a password did.
    device_id: int | None = None


class UndoRequest(NamedTuple):
    worker_id: int
    chat: str


async def open_rebind_request(
    worker_id: int, new_chat: str, old_chat: str, device_id: int | None = None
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
    return RebindRequest(
        int(data["worker_id"]),
        str(data["new_chat"]),
        str(data["old_chat"]),
        int(device_id) if device_id is not None else None,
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
