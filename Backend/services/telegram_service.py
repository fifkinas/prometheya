import asyncio
import os
import html
import random
import httpx
from datetime import datetime
from zoneinfo import ZoneInfo
from dotenv import load_dotenv
from core.logger import logger
from database.config import AsyncSessionLocal
from database.models import Worker
from sqlalchemy.future import select

load_dotenv()
BOT_TOKEN = os.getenv("AUTH_BOT_TOKEN")
FRONTEND_URL = os.getenv("FRONTEND_URL", "http://192.168.0.109:3000")
KYIV_TZ = ZoneInfo("Europe/Kyiv")

# Скільки разів пробуємо достукатися до Telegram. Раніше кожне повідомлення
# надсилалося рівно один раз: моргнув інтернет на заводі — і сповіщення про
# зданий звіт, скаргу чи запит на вхід просто зникало, лишивши рядок у лозі.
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


async def send_message(chat_id: str, text: str, *, reply_markup: dict | None = None,
                       parse_mode: str | None = "HTML", context: str = "TG") -> bool:
    """
    Єдина точка відправки в Telegram, з повторними спробами.

    Повторюємо лише те, що має шанс минути саме собою: мережеві збої,
    5xx і 429. На 4xx (заблокований бот, невірний chat_id) здаємося одразу —
    наполегливість тут нічого не змінить.

    Повертає True, якщо повідомлення пішло.
    """
    if not chat_id or not BOT_TOKEN:
        return False

    url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage"
    body: dict = {"chat_id": chat_id, "text": text}
    if parse_mode:
        body["parse_mode"] = parse_mode
    if reply_markup:
        body["reply_markup"] = reply_markup

    delay = 1.0
    for attempt in range(1, TG_MAX_ATTEMPTS + 1):
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                res = await client.post(url, json=body)
            res.raise_for_status()
            return True

        except httpx.HTTPStatusError as e:
            code = e.response.status_code
            await handle_tg_error(e, chat_id)
            if code != 429 and code < 500:
                logger.error(f"[{context}] Telegram відмовив ({code}), повтор не допоможе.")
                return False
            logger.warning(f"[{context}] Telegram відповів {code}, спроба {attempt}/{TG_MAX_ATTEMPTS}")

        except Exception as e:
            logger.warning(f"[{context}] Збій зв'язку з Telegram ({e}), спроба {attempt}/{TG_MAX_ATTEMPTS}")

        if attempt < TG_MAX_ATTEMPTS:
            # Джитер, щоб кілька сповіщень поспіль не били по API синхронно.
            await asyncio.sleep(delay + random.uniform(0, 0.3))
            delay *= 2

    logger.error(f"[{context}] Не вдалося надіслати повідомлення в чат {chat_id} за {TG_MAX_ATTEMPTS} спроб.")
    return False


async def send_tg_alert(chat_id: str):
    await send_message(
        chat_id,
        "⚠️ <b>КРИТИЧНА УВАГА!</b>\n\nХтось щойно тричі ввів невірний PIN-код на планшеті!\n"
        "Вхід <b>заблоковано на 15 хвилин</b>.",
        context="TG ALERT",
    )

async def send_tg_confirmation(chat_id: str, confirm_token: str):
    """
    Надсилає другий фактор. confirm_token існує ЛИШЕ в цьому повідомленні —
    клієнт, який ініціював вхід, його не бачить і підтвердити себе сам не може.
    """
    confirm_url = f"{FRONTEND_URL}/foreman-confirm?session={confirm_token}"
    await send_message(
        chat_id,
        "🔒 Запит на вхід у панель бригадира!\n\n"
        "Якщо це не ви — просто проігноруйте це повідомлення й нікому не пересилайте посилання.\n\n"
        "Натисніть кнопку нижче для підтвердження:",
        reply_markup={"inline_keyboard": [[{"text": "✅ Підтвердити вхід", "url": confirm_url}]]},
        parse_mode=None,
        context="TG 2FA",
    )

async def send_complaint_to_tg(author_chat_id: str, complainer_name: str, shift_id: int, text: str):
    # Екрануємо все, що прийшло від користувача: повідомлення надсилається
    # з parse_mode="HTML", тому без escape текст скарги міг вставити
    # довільну розмітку й підроблені посилання в особисте листування керівництва.
    await send_message(
        author_chat_id,
        f"⚠️ <b>СКАРГА НА ВАШ ЗВІТ!</b>\n\nБригадир <b>{html.escape(complainer_name)}</b> знайшов розбіжності у звіті №{shift_id}.\n\n"
        f"💬 <b>Причина:</b>\n<i>{html.escape(text)}</i>\n\nНатисніть кнопку нижче, щоб подати апеляцію.",
        reply_markup={"inline_keyboard": [[{"text": "✍️ Подати апеляцію", "callback_data": f"appeal_{shift_id}"}]]},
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
    """🔥 ОЧИЩЕНА ФУНКЦІЯ БЕЗ EXCEL І БЕЗ ПОМИЛОК GOOGLE DRIVE"""
    if not BOT_TOKEN: return

    if submitted_at:
        local_time = submitted_at.astimezone(KYIV_TZ) if submitted_at.tzinfo else submitted_at.replace(tzinfo=ZoneInfo("UTC")).astimezone(KYIV_TZ)
        time_str = local_time.strftime("%H:%M")
    else:
        time_str = datetime.now(KYIV_TZ).strftime("%H:%M")

    report_link = f"{FRONTEND_URL}/read-only-shift/{shift_id}"

    # Тільки чистий текст, ніяких генераторів Excel!
    message = (
        f"📝 <b>Бригадир {html.escape(foreman_name)} зберіг звіт!</b> (о {time_str})\n\n"
        f"Переглянути відмітки або відхилити звіт:"
    )

    reply_markup = {
        "inline_keyboard": [
            [{"text": "👀 Переглянути звіт", "url": report_link}],
            [{"text": "❌ Відхилити (В чернетку)", "callback_data": f"reject_shift_{shift_id}"}]
        ]
    }

    sent_chats = set()
    for admin in other_admins:
        if admin.tg_chat_id and admin.tg_chat_id not in sent_chats:
            sent_chats.add(admin.tg_chat_id)
            await send_message(admin.tg_chat_id, message, reply_markup=reply_markup,
                               context="TG ЗВІТ")

async def send_warehouse_confirmation(chat_id: str, tx_id: int, material_name: str, amount: float):
    await send_message(
        chat_id,
        f"📦 <b>ЗАПИТ ЗІ СКЛАДУ</b>\n\n"
        f"Комірник щойно видав вам:\n"
        f"<b>{amount} {html.escape(str(material_name))}</b>\n\n"
        f"Будь ласка, натисніть кнопку нижче, щоб підтвердити отримання.",
        reply_markup={"inline_keyboard": [[{"text": "✅ Я отримав матеріал", "callback_data": f"confirm_tx_{tx_id}"}]]},
        context="TG СКЛАД",
    )