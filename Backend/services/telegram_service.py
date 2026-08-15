import asyncio
import html
import os
import random
from datetime import datetime
from zoneinfo import ZoneInfo

import httpx
from dotenv import load_dotenv
from sqlalchemy.future import select

from core import http
from core.logger import logger
from database.config import AsyncSessionLocal
from database.models import Worker

load_dotenv()
BOT_TOKEN = os.getenv("AUTH_BOT_TOKEN")
FRONTEND_URL = os.getenv("FRONTEND_URL", "http://192.168.0.109:3000")
KYIV_TZ = ZoneInfo("Europe/Kyiv")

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
    """
    if not chat_id or not BOT_TOKEN:
        return False

    if document:
        url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendDocument"
        form: dict = {"chat_id": chat_id, "caption": text}
        if parse_mode:
            form["parse_mode"] = parse_mode
        body = None
    else:
        url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage"
        form = None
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


async def send_tg_alert(chat_id: str):
    await send_message(
        chat_id,
        "⚠️ <b>КРИТИЧНА УВАГА!</b>\n\nХтось щойно тричі ввів невірний PIN-код на планшеті!\n"
        "Вхід <b>заблоковано на 15 хвилин</b>.",
        context="TG ALERT",
    )


async def send_tg_confirmation(chat_id: str, confirm_token: str) -> bool:
    """
    Sends the second factor. confirm_token exists ONLY in this message -- the
    client that started the login never sees it and cannot confirm itself.

    Returns whether Telegram accepted the message: the login flow refuses to
    tell the person «натисніть кнопку в Telegram» over a chat that stayed empty.
    """
    confirm_url = f"{FRONTEND_URL}/foreman-confirm?session={confirm_token}"
    warning = (
        "🔒 Запит на вхід у панель бригадира!\n\n"
        "Якщо це не ви — просто проігноруйте це повідомлення й нікому не пересилайте посилання.\n\n"
    )
    sent = await send_message(
        chat_id,
        warning + "Натисніть кнопку нижче для підтвердження:",
        reply_markup={"inline_keyboard": [[{"text": "✅ Підтвердити вхід", "url": confirm_url}]]},
        parse_mode=None,
        context="TG 2FA",
    )
    if sent:
        return True
    # Telegram validates inline-button URLs and refuses non-public hosts
    # (BUTTON_URL_INVALID when FRONTEND_URL is a LAN address). An explicit
    # <a> entity is not validated AND carries the whole URL — the auto-linker
    # applied to a bare IP URL stopped at the port, so tapping the visible
    # link opened the site root instead of the confirm page.
    sent = await send_message(
        chat_id,
        warning + f'<a href="{confirm_url}">✅ Підтвердити вхід</a>',
        parse_mode="HTML",
        context="TG 2FA",
    )
    if sent:
        return True
    # Belt and braces: if even the HTML entity is refused, a bare URL the
    # person can copy into a browser is still better than a burnt login.
    return await send_message(
        chat_id,
        warning + f"Відкрийте посилання для підтвердження:\n{confirm_url}",
        parse_mode=None,
        context="TG 2FA",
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


async def send_conflict_spam(chat_id: str, conflicting_workers: list):
    workers_list_str = "\n".join([f"❌ <b>{html.escape(str(w))}</b>" for w in conflicting_workers])
    await send_message(
        chat_id,
        f"🚨 <b>КРИТИЧНА УВАГА! РОЗБІЖНОСТІ У ЗВІТАХ!</b> 🚨\n\n"
        f"У системі виявлено конфлікт даних. Ви та інші бригадири по-різному відмітили цих працівників:\n\n{workers_list_str}\n\n"
        f"⚠️ <b>НЕГАЙНО узгодьте дані та перезапишіть табель!</b>",
        context="TG КОНФЛІКТ",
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

    report_link = f"{FRONTEND_URL}/read-only-shift/{shift_id}"

    # Plain text only, no Excel generators!
    message = (
        f"📝 <b>Бригадир {html.escape(foreman_name)} зберіг звіт!</b> (о {time_str})\n\n"
        f"Переглянути відмітки або відхилити звіт:"
    )

    reply_markup = {
        "inline_keyboard": [
            [{"text": "👀 Переглянути звіт", "url": report_link}],
            [{"text": "❌ Відхилити (В чернетку)", "callback_data": f"reject_shift_{shift_id}"}],
        ]
    }

    sent_chats = set()
    for admin in other_admins:
        if admin.tg_chat_id and admin.tg_chat_id not in sent_chats:
            sent_chats.add(admin.tg_chat_id)
            await send_message(
                admin.tg_chat_id, message, reply_markup=reply_markup, context="TG ЗВІТ"
            )


async def send_warehouse_confirmation(chat_id: str, tx_id: int, material_name: str, amount: float):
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


async def notify_chats(chat_ids: set, text: str, document: tuple | None = None):
    """
    Fan a scheduled notification out to a set of chats.

    Lives here (it used to be scheduler_service._notify_foremen) so every job
    module shares the one retrying sender. It used to be its own single-attempt
    POST: no retry, no backoff, and a bare `except Exception` -- so every
    scheduled notification, including the evening export sent as a file when
    Google Drive is down, had exactly one chance and a log line if it missed.
    """
    if not chat_ids:
        return

    for chat_id in chat_ids:
        await send_message(chat_id, text, document=document, context="ПЛАНУВАЛЬНИК")
