import os
import json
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

async def send_tg_alert(chat_id: str):
    if not chat_id or not BOT_TOKEN: return
    message = "⚠️ <b>КРИТИЧНА УВАГА!</b>\n\nХтось щойно тричі ввів невірний PIN-код на планшеті!\nВхід <b>заблоковано на 15 хвилин</b>."
    tg_api_url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage"

    async with httpx.AsyncClient(timeout=10.0) as client:
        try:
            res = await client.post(tg_api_url, json={"chat_id": chat_id, "text": message, "parse_mode": "HTML"})
            res.raise_for_status()
        except httpx.HTTPStatusError as e: await handle_tg_error(e, chat_id)
        except Exception as e: logger.error(f"[TG ERROR] {e}")

async def send_tg_confirmation(chat_id: str, session_id: str):
    if not chat_id or not BOT_TOKEN: return
    confirm_url = f"{FRONTEND_URL}/foreman-confirm?session={session_id}"
    message = "🔒 Запит на вхід у панель бригадира!\n\nНатисніть кнопку нижче для підтвердження:"
    reply_markup = {"inline_keyboard": [[{"text": "✅ Підтвердити вхід", "url": confirm_url}]]}
    tg_api_url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage"

    async with httpx.AsyncClient(timeout=10.0) as client:
        try:
            res = await client.post(tg_api_url, json={"chat_id": chat_id, "text": message, "reply_markup": reply_markup})
            res.raise_for_status()
        except httpx.HTTPStatusError as e: await handle_tg_error(e, chat_id)
        except Exception as e: logger.error(f"[TG ERROR] {e}")

async def send_complaint_to_tg(author_chat_id: str, complainer_name: str, shift_id: int, text: str):
    if not BOT_TOKEN: return
    message = (
        f"⚠️ <b>СКАРГА НА ВАШ ЗВІТ!</b>\n\nБригадир <b>{complainer_name}</b> знайшов розбіжності у звіті №{shift_id}.\n\n"
        f"💬 <b>Причина:</b>\n<i>{text}</i>\n\nНатисніть кнопку нижче, щоб подати апеляцію."
    )
    reply_markup = {"inline_keyboard": [[{"text": "✍️ Подати апеляцію", "callback_data": f"appeal_{shift_id}"}]]}
    tg_api_url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage"

    async with httpx.AsyncClient(timeout=10.0) as client:
        try:
            res = await client.post(tg_api_url, json={"chat_id": author_chat_id, "text": message, "parse_mode": "HTML", "reply_markup": reply_markup})
            res.raise_for_status()
        except httpx.HTTPStatusError as e: await handle_tg_error(e, author_chat_id)
        except: pass

async def send_conflict_spam(chat_id: str, conflicting_workers: list):
    if not BOT_TOKEN or not chat_id: return
    workers_list_str = "\n".join([f"❌ <b>{w}</b>" for w in conflicting_workers])
    message = (
        f"🚨 <b>КРИТИЧНА УВАГА! РОЗБІЖНОСТІ У ЗВІТАХ!</b> 🚨\n\n"
        f"У системі виявлено конфлікт даних. Ви та інші бригадири по-різному відмітили цих працівників:\n\n{workers_list_str}\n\n"
        f"⚠️ <b>НЕГАЙНО узгодьте дані та перезапишіть табель!</b>"
    )
    tg_api_url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage"

    async with httpx.AsyncClient(timeout=10.0) as client:
        try:
            res = await client.post(tg_api_url, json={"chat_id": chat_id, "text": message, "parse_mode": "HTML"})
            res.raise_for_status()
        except httpx.HTTPStatusError as e: await handle_tg_error(e, chat_id)
        except: pass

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
        f"📝 <b>Бригадир {foreman_name} зберіг звіт!</b> (о {time_str})\n\n"
        f"Переглянути відмітки або відхилити звіт:"
    )

    reply_markup = {
        "inline_keyboard": [
            [{"text": "👀 Переглянути звіт", "url": report_link}],
            [{"text": "❌ Відхилити (В чернетку)", "callback_data": f"reject_shift_{shift_id}"}]
        ]
    }

    tg_api_url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage"
    sent_chats = set()

    async with httpx.AsyncClient(timeout=10.0) as client:
        for admin in other_admins:
            if admin.tg_chat_id and admin.tg_chat_id not in sent_chats:
                sent_chats.add(admin.tg_chat_id)
                try:
                    await client.post(tg_api_url, json={"chat_id": admin.tg_chat_id, "text": message, "parse_mode": "HTML", "reply_markup": reply_markup})
                except Exception as e:
                    logger.error(f"[TG ERROR] {e}")

async def send_warehouse_confirmation(chat_id: str, tx_id: int, material_name: str, amount: float):
    if not BOT_TOKEN or not chat_id: return

    message = (
        f"📦 <b>ЗАПИТ ЗІ СКЛАДУ</b>\n\n"
        f"Комірник щойно видав вам:\n"
        f"<b>{amount} {material_name}</b>\n\n"
        f"Будь ласка, натисніть кнопку нижче, щоб підтвердити отримання."
    )

    reply_markup = {
        "inline_keyboard": [[{"text": "✅ Я отримав матеріал", "callback_data": f"confirm_tx_{tx_id}"}]]
    }

    tg_api_url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage"

    async with httpx.AsyncClient(timeout=10.0) as client:
        try:
            res = await client.post(tg_api_url, json={"chat_id": chat_id, "text": message, "parse_mode": "HTML", "reply_markup": reply_markup})
            res.raise_for_status()
        except httpx.HTTPStatusError as e: await handle_tg_error(e, chat_id)
        except Exception as e: logger.error(f"[TG ERROR] Помилка відправки складського запиту: {e}")