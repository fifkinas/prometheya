import asyncio
import html
import ipaddress
import os
import random
from collections.abc import Coroutine
from datetime import datetime
from decimal import Decimal
from typing import Any
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

import httpx
from dotenv import load_dotenv
from sqlalchemy.future import select

from core import door_budget, e2e_two_factor, http
from core.logger import logger
from core.plural import plural
from core.quarantine import is_quarantined
from core.timeutils import now_kyiv
from database.config import AsyncSessionLocal
from database.models import Worker
from services.order_stock import quantity_words

load_dotenv()
BOT_TOKEN = os.getenv("AUTH_BOT_TOKEN")
FRONTEND_URL = os.getenv("FRONTEND_URL", "http://192.168.0.109:3000")
KYIV_TZ = ZoneInfo("Europe/Kyiv")

# Never mutable, so `management_chat_ids` filters nobody out of it.
LOGIN_ALARM = "login_alarm"


def escape_html(value: object) -> str:
    """Anything a person typed, made safe to interpolate into an HTML message.

    `send_message` defaults to parse_mode="HTML", so a fragment somebody typed
    is parsed as markup. A bare «<» in a worker's own words is not an attempt
    at anything — «відпрацював < 8 год» — but Telegram answers 400
    can't-parse-entities and a 4xx is never retried: the notification is
    simply lost, and the log line is all that is left of it. The injection is
    the other half — a message composed with our own <b> tags will honour
    somebody else's <a href> just as happily.

    Everything worker- or operator-typed goes through here; our own tags are
    written outside it.
    """
    return html.escape(str(value))


def public_button_url(path: str = "") -> str | None:
    """`FRONTEND_URL + path` if Telegram will accept it in a button, else None.

    Telegram validates every inline-button URL and answers BUTTON_URL_INVALID
    for a private or loopback host — and it rejects the WHOLE message, taking
    any other button on the keyboard down with it. That is how every
    shift-saved notification was lost: `notify_admins_about_shift` pairs a
    report link with the «Відхилити» callback, and the refused link killed
    both. Callers must build their keyboard from the result and put the link
    in the message text when it is None.

    A hostname that is not an IP literal counts as public: svarog.net.ua
    resolves wherever Telegram happens to resolve it, and second-guessing DNS
    here would only break the production case.
    """
    if not FRONTEND_URL:
        return None

    parsed = urlparse(FRONTEND_URL)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        return None

    host = parsed.hostname.lower()
    if host == "localhost" or host.endswith(".localhost"):
        return None

    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return f"{FRONTEND_URL.rstrip('/')}{path}"

    # is_global covers the whole family in one go: RFC1918, loopback,
    # link-local, carrier-grade NAT and the documentation ranges. Listing them
    # by hand is how one gets missed.
    if not address.is_global:
        return None
    return f"{FRONTEND_URL.rstrip('/')}{path}"


# How many times we try to reach Telegram. Every message used to be sent exactly
# once: the plant's connection blinked and the notification about a submitted
# report, a complaint or a login request simply vanished, leaving a log line.
TG_MAX_ATTEMPTS = int(os.getenv("TG_MAX_ATTEMPTS", 3))


async def handle_tg_error(e: httpx.HTTPStatusError, chat_id: str):
    if e.response.status_code == 403:
        logger.warning(f"[TG] Користувач {chat_id} заблокував бота. Видаляємо прив'язку.")
        async with AsyncSessionLocal() as db:
            try:
                res = await db.execute(select(Worker).where(Worker.tg_chat_id == str(chat_id)))
                worker = res.scalar_one_or_none()
                if worker:
                    worker.tg_chat_id = None
                    worker.tg_bound_device_id = None
                    await db.commit()
            except Exception as db_e:
                await db.rollback()
                logger.error(f"[TG] Не вдалося зняти прив'язку для {chat_id}: {db_e}")


async def send_message(
    chat_id: str,
    text: str,
    *,
    reply_markup: dict | None = None,
    parse_mode: str | None = "HTML",
    context: str = "TG",
    document: tuple | None = None,
) -> bool:
    """
    The single point where anything is sent to Telegram, with retries.

    Only what stands a chance of passing on its own is retried: network failures,
    5xx and 429. On a 4xx (bot blocked, wrong chat_id) we give up at once --
    persistence changes nothing there.

    `document` is an httpx file tuple, `(filename, content, mime_type)`, and turns
    the call into sendDocument with `text` as the caption. It exists so the one
    caller that ships a file -- the evening export, when Google Drive is
    unreachable and Telegram is the only copy of the report -- goes through this
    retry logic like everything else. It had its own single-attempt httpx call in
    scheduler_service, so the delivery that mattered most was the one with no
    second chance. `content` must be bytes, not a stream: a retry has to be able
    to send the same body twice.

    Returns True if the message went out.

    Under `QUARANTINE=1` («И-2a», core/quarantine.py) nothing goes out: the
    standby and a laptop with the plant's `.env` hold the real token and the
    real chat ids. The line says to whom and what, so a rehearsal's log shows
    what the plant would have been told.
    """
    if is_quarantined():
        logger.warning(
            "[КАРАНТИН] [%s] Telegram не надіслано (чат %s): %s", context, chat_id, text[:60]
        )
        return False
    if not chat_id or not BOT_TOKEN:
        return False

    form: dict | None = None
    body: dict | None = None
    if document:
        url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendDocument"
        form = {"chat_id": chat_id, "caption": text}
        if parse_mode:
            form["parse_mode"] = parse_mode
    else:
        url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage"
        body = {"chat_id": chat_id, "text": text}
        if parse_mode:
            body["parse_mode"] = parse_mode
        if reply_markup:
            body["reply_markup"] = reply_markup

    delay = 1.0
    for attempt in range(1, TG_MAX_ATTEMPTS + 1):
        try:
            client = http.get_client()
            if document:
                res = await client.post(url, data=form, files={"document": document}, timeout=30.0)
            else:
                res = await client.post(url, json=body)
            res.raise_for_status()
            return True

        except httpx.HTTPStatusError as e:
            code = e.response.status_code
            # The response body carries Telegram's actual reason ("chat not
            # found", "bot was blocked by the user", "BUTTON_URL_INVALID") —
            # without it the log said only "400" and the cause was guesswork.
            reason = e.response.text[:200]
            await handle_tg_error(e, chat_id)
            if code != 429 and code < 500:
                logger.error(
                    f"[{context}] Telegram відмовив ({code}: {reason}), повтор не допоможе."
                )
                return False
            logger.warning(
                f"[{context}] Telegram відповів {code} ({reason}), "
                f"спроба {attempt}/{TG_MAX_ATTEMPTS}"
            )

        except Exception as e:
            logger.warning(
                f"[{context}] Збій зв'язку з Telegram ({e}), спроба {attempt}/{TG_MAX_ATTEMPTS}"
            )

        if attempt < TG_MAX_ATTEMPTS:
            # Jitter, so several notifications in a row do not hit the API in lockstep.
            await asyncio.sleep(delay + random.uniform(0, 0.3))  # noqa: S311 — retry jitter, not cryptography
            delay *= 2

    logger.error(
        f"[{context}] Не вдалося надіслати повідомлення в чат {chat_id} за {TG_MAX_ATTEMPTS} спроб."
    )
    return False


# Held so a running send cannot be collected half way through.
_detached_sends: set[asyncio.Task] = set()


def send_detached(message: Coroutine[Any, Any, Any]) -> None:
    """Send from a path that is about to raise an HTTPException.

    FastAPI hands `BackgroundTasks` to the response the route returns, and a
    route that raises returns none: a task queued before the raise is dropped
    without a word. That is how the login's lockout alarm went unsent for as long
    as it was queued that way. Detached rather than awaited, so a slow Telegram
    never holds a refusal, and so the refusal that closes a real account's door
    takes as long as the one that closes the door on a number nobody holds.
    """

    async def send() -> None:
        try:
            await message
        except Exception:
            logger.exception("[TG] a detached message was not sent")

    task = asyncio.create_task(send())
    _detached_sends.add(task)
    task.add_done_callback(_detached_sends.discard)


async def wait_for_detached_sends() -> None:
    """For tests: let the detached sends finish."""
    while _detached_sends:
        await asyncio.gather(*list(_detached_sends), return_exceptions=True)


async def send_tg_alert(chat_id: str):
    await send_message(
        chat_id,
        "⚠️ <b>КРИТИЧНА УВАГА!</b>\n\nХтось щойно тричі ввів невірний пароль до вашого акаунта.\n"
        "З тієї адреси вхід закрито на 15 хвилин, ваш власний вхід працює як звичайно.\n\n"
        "Якщо це були не ви — негайно змініть пароль і повідомте керівництво.",
        context="TG ALERT",
    )


async def watch_the_day_of_wrong_passwords(
    worker_id: int, full_name: str, owner_chat: str | None, source_address: str
) -> None:
    """Count one wrong password at the web door, and warn past the day's line (M2-21c).

    Nothing here may touch the refusal it sits behind: it raises nothing, and the
    message is detached. Plain values rather than the row, because the detached
    half outlives the request's session.
    """
    try:
        tally = await door_budget.count_wrong_password_today(worker_id, source_address)
    except Exception:
        logger.exception("[AUTH] the day's count of wrong passwords was not taken")
        return
    if tally is not None:
        send_detached(_tell_of_a_day_of_wrong_passwords(full_name, owner_chat, tally))


def _wrong_passwords_phrase(tally: door_budget.DayOfMisses, whose: str) -> str:
    wrong = tally.wrong_passwords
    seen = tally.addresses
    return (
        f"За добу {wrong} {plural(wrong, 'невірний пароль', 'невірні паролі', 'невірних паролів')} "
        f"до {whose} з {seen} {plural(seen, 'адреси', 'адрес', 'адрес')}"
    )


async def _tell_of_a_day_of_wrong_passwords(
    full_name: str, owner_chat: str | None, tally: door_budget.DayOfMisses
) -> None:
    """The owner's sentence says «вашого»; a keeper has to read whose it is instead."""
    if owner_chat:
        await send_message(
            owner_chat,
            f"{_wrong_passwords_phrase(tally, 'вашого акаунта')}; "
            "вхід працює, змініть пароль, якщо він простий.",
            context="TG ALERT",
        )
    named = _wrong_passwords_phrase(tally, f"акаунта {html.escape(full_name)}")
    for chat in await management_chat_ids(LOGIN_ALARM) - {owner_chat}:
        await send_message(
            chat,
            f"{named}; вхід працює, людині варто змінити пароль, якщо він простий.",
            context="TG ALERT",
        )


def confirmation_text(device: str | None) -> str:
    """The one confirmation sentence every role reads («СК-53», P-187.3).

    It names the minute and the device, so a request the person did not make
    reads as foreign at once, and it names the button's five minutes
    (`AUTH_SESSION_TTL`), the life of the waiting sign-in.
    """
    label = device or "невідомий пристрій"
    # `device_label_from`'s «Невідомий пристрій» opens a sentence of its own;
    # here it stands mid-sentence. «Chrome на Android» keeps its capital.
    if label.startswith("Невідомий"):
        label = "н" + label[1:]
    return (
        f"🔒 Запит на вхід у Prometheya о {now_kyiv():%H:%M}, {label}. Кнопка діє 5 хвилин. "
        "Якщо це не ви - натисніть «Це не я»."
    )


async def send_tg_confirmation(
    chat_id: str, confirm_token: str, *, device: str | None = None
) -> bool:
    """
    Sends the second factor. confirm_token exists ONLY in this message -- the
    client that started the login never sees it and cannot confirm itself.

    The confirmation happens INSIDE Telegram, via callback buttons handled by
    auth_bot.py. It used to be a URL button pointing at /foreman-confirm, and
    that made a working login depend on FRONTEND_URL being a public address:
    Telegram validates inline-button URLs and answers BUTTON_URL_INVALID for a
    LAN host, so the whole login 502'd. Text fallbacks did not save it either
    -- Telegram strips <a href> entities to private hosts, and its auto-linker
    on a bare IP URL stops at the port, so the visible link opened the site
    root. callback_data is never validated and never leaves Telegram.

    The payload must fit Telegram's 64-byte callback_data limit: the prefixes
    are 10 and 10 bytes, the token is 43 (token_urlsafe(32)).

    Returns whether Telegram accepted the message: the login flow refuses to
    tell the person «натисніть кнопку в Telegram» over a chat that stayed empty.

    On the e2e stack alone (`E2E_2FA_TO_LOG`, core/e2e_two_factor.py) the
    token goes to the backend's log instead: that stack has no bot, and the
    switch refuses to exist wherever one could be.
    """
    if e2e_two_factor.enabled():
        return e2e_two_factor.deliver(chat_id, confirm_token)
    return await send_message(
        chat_id,
        confirmation_text(device),
        reply_markup={
            "inline_keyboard": [
                [{"text": "✅ Підтвердити вхід", "callback_data": f"tg2fa_ok_{confirm_token}"}],
                [{"text": "🚫 Це не я", "callback_data": f"tg2fa_no_{confirm_token}"}],
            ]
        },
        parse_mode=None,
        context="TG 2FA",
    )


async def send_device_request(chat_id: str, where: str, request_id: str) -> bool:
    """«СК-30»: ask the person's own chat about a phone that wants their cabinet.

    Plain text, so a label or a table code needs no escaping. Returns whether
    Telegram took it: the phone must not be told to look at a chat that stayed
    empty. `auth_bot.callback_device_request` answers the buttons; the payload
    fits the 64 bytes (`devc:yes:` is 9, the request id 22).
    """
    return await send_message(
        chat_id,
        f"Хтось входить у ваш кабінет з нового телефону ({where}). Це ви?",
        reply_markup={
            "inline_keyboard": [
                [
                    {"text": "Так, це я", "callback_data": f"devc:yes:{request_id}"},
                    {"text": "Ні", "callback_data": f"devc:no:{request_id}"},
                ]
            ]
        },
        parse_mode=None,
        context="TG ТЕЛЕФОН",
    )


async def send_phone_vouched(
    chat_id: str, chief_name: str | None, where: str, *, replaced: bool, chat_gone: bool
) -> bool:
    """«СК-36»: a chief trusted a phone of this person; the person hears it.

    Plain text and no button: the devices list is where a phone is forgotten. A
    chief hidden from this person is «Керівник» with no name. `chat_gone`: the same
    answer dropped this chat, and this is the last thing it hears.
    """
    head = f"Керівник {chief_name}" if chief_name else "Керівник"
    lines = [f"{head} підтвердив ваш новий телефон: {where}."]
    if replaced:
        lines.append("Попередній телефон забуто.")
    if chat_gone:
        lines.append("Цей Telegram відв'язано разом із ним.")
    lines.append(
        "Якщо це не ви — відкрийте «Мій профіль» → «Пристрої» і натисніть "
        "«Забути пристрій» або негайно повідомте директора."
    )
    return await send_message(chat_id, " ".join(lines), parse_mode=None, context="TG ТЕЛЕФОН")


async def send_chat_unbound_with_phone(
    chat_id: str, where: str, *, by_itself: bool = False
) -> bool:
    """«СК-35»: the chat went with the phone it stood on. When somebody else ended
    that phone, this may be the only alarm the real owner of the chat gets.

    `by_itself`: that phone forgot itself («СК-39»), so the person is told what they
    did and how to link again, not asked whether it was them.
    """
    text = (
        f"Ви забули телефон {where} — Telegram відв'язано разом із ним. "
        "Підключити знову: «Мій профіль» → «Підключити Telegram» з телефону, якому система "
        "довіряє."
        if by_itself
        else f"Цей Telegram відв'язано від вашого кабінету разом із телефоном: {where}. "
        "Якщо це ви — підключіть знову: «Мій профіль» → «Підключити Telegram». "
        "Якщо ні — негайно повідомте керівництво."
    )
    return await send_message(
        chat_id,
        text,
        parse_mode=None,
        context="TG ТЕЛЕФОН",
    )


async def send_complaint_to_tg(author_chat_id: str, complainer_name: str, shift_id: int, text: str):
    # Escape everything that came from a user: the message is sent with
    # parse_mode="HTML", so without escaping the text of a complaint could inject
    # arbitrary markup and forged links into management's private chats.
    await send_message(
        author_chat_id,
        f"⚠️ <b>СКАРГА НА ВАШ ЗВІТ!</b>\n\nБригадир <b>{html.escape(complainer_name)}</b> знайшов розбіжності у звіті №{shift_id}.\n\n"
        f"💬 <b>Причина:</b>\n<i>{html.escape(text)}</i>\n\nНатисніть кнопку нижче, щоб подати апеляцію.",
        reply_markup={
            "inline_keyboard": [
                [{"text": "✍️ Подати апеляцію", "callback_data": f"appeal_{shift_id}"}]
            ]
        },
        context="TG СКАРГА",
    )


async def notify_admins_about_shift(foreman_name: str, shift_id: int, submitted_at, other_admins):
    """🔥 CLEANED-UP FUNCTION: NO EXCEL, NO GOOGLE DRIVE ERRORS"""
    if not BOT_TOKEN:
        return

    if submitted_at:
        local_time = (
            submitted_at.astimezone(KYIV_TZ)
            if submitted_at.tzinfo
            else submitted_at.replace(tzinfo=ZoneInfo("UTC")).astimezone(KYIV_TZ)
        )
        time_str = local_time.strftime("%H:%M")
    else:
        time_str = datetime.now(KYIV_TZ).strftime("%H:%M")

    # Plain text only, no Excel generators!
    message = (
        f"📝 <b>Бригадир {html.escape(foreman_name)} зберіг звіт!</b> (о {time_str})\n\n"
        f"Переглянути відмітки або відхилити звіт:"
    )

    reject_row = [
        {"text": "❌ Відхилити (В чернетку)", "callback_data": f"reject_shift_{shift_id}"}
    ]
    report_link = public_button_url(f"/read-only-shift/{shift_id}")
    if report_link:
        keyboard = [[{"text": "👀 Переглянути звіт", "url": report_link}], reject_row]
    else:
        # A refused URL kills the ENTIRE message, so the «Відхилити» button
        # went down with it and this notification was silently lost on every
        # closed shift. Without a public FRONTEND_URL the reject button ships
        # alone and the link goes in the text, where Telegram does not
        # validate it.
        keyboard = [reject_row]
        message += f"\n\n<code>{html.escape(FRONTEND_URL)}/read-only-shift/{shift_id}</code>"

    reply_markup = {"inline_keyboard": keyboard}

    sent_chats = set()
    for admin in other_admins:
        if admin.tg_chat_id and admin.tg_chat_id not in sent_chats:
            sent_chats.add(admin.tg_chat_id)
            await send_message(
                admin.tg_chat_id, message, reply_markup=reply_markup, context="TG ЗВІТ"
            )


async def send_warehouse_confirmation(
    chat_id: str,
    tx_id: int,
    material_name: str,
    amount: Decimal,
    *,
    unit: str = "",
    recorded_by: str | None = None,
    tx_type: str = "OUT",
    warehouse_name: str | None = None,
    note: str | None = None,
):
    """«warehouse_confirm»: somebody is asked to confirm a movement in one tap.

    Two directions, one button. The storekeeper's issue asks the person who
    took the material (`recorded_by` None — the original message, unchanged).
    Since «Ж-4b» a foreman records his own take or return from the phone, and
    then the storekeepers are asked (`recorded_by` = who, worded per type).
    Either way the button is `confirm_tx_{id}`, and the bot's answer to it is
    the «[ПІДТВЕРДЖЕНО]» stamp on that ledger row.
    """
    if recorded_by is not None:
        await _send_phone_move_confirmation(
            chat_id,
            tx_id,
            material_name,
            amount,
            unit=unit,
            recorded_by=recorded_by,
            tx_type=tx_type,
            warehouse_name=warehouse_name or "",
            note=note,
        )
        return
    # Decimal, not float: warehouse quantities never become floats (invariant 5),
    # and this only ever formats the number into a message.
    await send_message(
        chat_id,
        f"📦 <b>ЗАПИТ ЗІ СКЛАДУ</b>\n\n"
        f"Комірник щойно видав вам:\n"
        f"<b>{amount} {html.escape(str(material_name))}</b>\n\n"
        f"Будь ласка, натисніть кнопку нижче, щоб підтвердити отримання.",
        reply_markup={
            "inline_keyboard": [
                [{"text": "✅ Я отримав матеріал", "callback_data": f"confirm_tx_{tx_id}"}]
            ]
        },
        context="TG СКЛАД",
    )


# What the storekeeper reads for each direction the phone records («Ж-4b»).
# Nouns, not «взяв»/«повернув»: the verb would have to guess a gender.
_PHONE_MOVE_WORDS = {
    "OUT": "видачу зі складу",
    "RETURN": "повернення на склад",
}


async def _send_phone_move_confirmation(
    chat_id: str,
    tx_id: int,
    material_name: str,
    amount: Decimal,
    *,
    unit: str,
    recorded_by: str,
    tx_type: str,
    warehouse_name: str,
    note: str | None,
) -> None:
    """A foreman's own take or return, put to a storekeeper to confirm («Ж-4b»).

    Who, what, how much, which warehouse and which way — the five things the
    storekeeper checks against the shelf before pressing the button.
    """
    what = _PHONE_MOVE_WORDS.get(tx_type, "рух на складі")
    how_much = f"{quantity_words(Decimal(amount))} {unit}".strip()
    lines = [
        "📦 <b>ЗАПИТ ЗІ СКЛАДУ</b>",
        "",
        f"{html.escape(recorded_by)} записує з телефону {what} «{html.escape(warehouse_name)}»:",
        f"<b>{html.escape(how_much)} {html.escape(str(material_name))}</b>",
    ]
    if note:
        lines.append(f"Примітка: {html.escape(note)}")
    lines += ["", "Перевірте й натисніть кнопку нижче, щоб підтвердити."]
    await send_message(
        chat_id,
        "\n".join(lines),
        reply_markup={
            "inline_keyboard": [
                [{"text": "✅ Підтверджую", "callback_data": f"confirm_tx_{tx_id}"}]
            ]
        },
        context="TG СКЛАД",
    )


async def management_chat_ids(code: str) -> set[str]:
    """
    Who hears about the machine being unwell.

    One definition, because there are now two callers — a scheduler job that
    crashed, and a component that went down between jobs — and two copies of
    a recipient list is how one of them quietly stops including somebody.

    Opens its own session on purpose: every caller is a background job with no
    request session of its own, and one of them is reporting that the database
    might be the problem, so it must not borrow a session from anywhere.

    `code` is the notification kind («К-N17»), and it is a parameter rather
    than a constant precisely because the two callers are not the same message:
    «job_failed» is never mutable and «component_down» is. The session stays
    this function's own — the kind travels in, nothing else changes for either
    caller.
    """
    async with AsyncSessionLocal() as db:
        # By the right, not by the role code. `system_role == "super_admin"`
        # was a list somebody had to maintain, and this system lets a director
        # build a bundle at runtime — one holding every right «Директор» holds
        # would have been told about nothing (audit 26.08.2026, finding M-7).
        # MANAGE_SYSTEM is who can act on a broken job, and «Ж-1b» did not widen
        # it: «Керівник зміни» settles the day and does not repair the server,
        # so the audience of this alarm is where it was.
        #
        # `skip_hidden=False`: this is an alarm, not a mailing. Stealth hides
        # somebody from the plant; it does not excuse them from being told the
        # export failed. `archived_at` is still filtered, inside the helper.
        # Imported here rather than at module scope: `role_service` imports
        # `core.security`, which imports plenty, and this module is imported
        # by half the services -- a top-level import would make the graph
        # depend on load order for no gain, since this is one background call.
        from core.permissions import Permission
        from services.notification_prefs import filter_chats
        from services.role_service import workers_with_permission

        recipients = await workers_with_permission(db, Permission.MANAGE_SYSTEM, skip_hidden=False)
        # The audience is still the right; what each of those people asked to
        # hear is applied on top of it («К-N17»).
        return await filter_chats(db, code, recipients)


async def notify_chats(
    chat_ids: set,
    text: str,
    document: tuple | None = None,
    *,
    reply_markup: dict | None = None,
):
    """
    Fan a scheduled notification out to a set of chats.

    Lives here (it used to be scheduler_service._notify_foremen) so every job
    module shares the one retrying sender. It used to be its own single-attempt
    POST: no retry, no backoff, and a bare `except Exception` -- so every
    scheduled notification, including the evening export sent as a file when
    Google Drive is down, had exactly one chance and a log line if it missed.

    `reply_markup` is one keyboard every chat gets alike -- «Відкрити панель»
    from `with_panel_button` («АВ-1», «АВ-3»).
    """
    if not chat_ids:
        return

    for chat_id in chat_ids:
        if reply_markup is None:
            await send_message(chat_id, text, document=document, context="ПЛАНУВАЛЬНИК")
        else:
            await send_message(
                chat_id, text, reply_markup=reply_markup, document=document, context="ПЛАНУВАЛЬНИК"
            )


# «АВ-1», «АВ-3»: the quality signals and the digest end on the panel.
PANEL_PATH = "/control-panel"
PANEL_BUTTON = "Відкрити панель"


def with_panel_button(text: str) -> tuple[str, dict | None]:
    """The message and its «Відкрити панель» keyboard, or the link in the text.

    `public_button_url`'s rule: a URL Telegram would refuse in a button takes
    the whole message down, so without a public FRONTEND_URL the address goes
    into the text, where Telegram does not validate it; with no FRONTEND_URL at
    all the message goes alone.
    """
    link = public_button_url(PANEL_PATH)
    if link:
        return text, {"inline_keyboard": [[{"text": PANEL_BUTTON, "url": link}]]}
    if FRONTEND_URL:
        address = html.escape(f"{FRONTEND_URL.rstrip('/')}{PANEL_PATH}")
        return f"{text}\n\n<code>{address}</code>", None
    return text, None
