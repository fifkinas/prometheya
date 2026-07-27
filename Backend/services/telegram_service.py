import os
import httpx
from datetime import datetime
from zoneinfo import ZoneInfo
from dotenv import load_dotenv
from core.logger import logger
from database.config import SessionLocal
from database.models import Worker

load_dotenv()
BOT_TOKEN = os.getenv("AUTH_BOT_TOKEN")
FRONTEND_URL = os.getenv("FRONTEND_URL", "http://192.168.0.109:3000")
KYIV_TZ = ZoneInfo("Europe/Kyiv")

def handle_tg_error(e: httpx.HTTPStatusError, chat_id: str):
    """Якщо користувач видалив бота (403), автоматично відв'язуємо його в БД"""
    if e.response.status_code == 403:
        logger.warning(f"[TG] Користувач {chat_id} заблокував бота. Видаляємо прив'язку.")
        with SessionLocal() as db:
            worker = db.query(Worker).filter(Worker.tg_chat_id == str(chat_id)).first()
            if worker:
                worker.tg_chat_id = None
                db.commit()

async def send_tg_alert(chat_id: str):
    if not chat_id or not BOT_TOKEN: return
    message = "⚠️ <b>КРИТИЧНА УВАГА!</b>\n\nХтось щойно тричі ввів невірний PIN-код на планшеті!\nВхід <b>заблоковано на 15 хвилин</b>."
    tg_api_url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage"

    async with httpx.AsyncClient(timeout=10.0) as client:
        try:
            res = await client.post(tg_api_url, json={"chat_id": chat_id, "text": message, "parse_mode": "HTML"})
            res.raise_for_status()
        except httpx.HTTPStatusError as e: handle_tg_error(e, chat_id)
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
        except httpx.HTTPStatusError as e: handle_tg_error(e, chat_id)
        except Exception as e: logger.error(f"[TG ERROR] {e}")

async def notify_admins_about_shift(foreman_name: str, shift_id: int, submitted_at, other_admins):
    if not BOT_TOKEN: return
    report_link = f"{FRONTEND_URL}/read-only-shift/{shift_id}"

    if submitted_at:
        local_time = submitted_at.astimezone(KYIV_TZ) if submitted_at.tzinfo else submitted_at.replace(tzinfo=ZoneInfo("UTC")).astimezone(KYIV_TZ)
        time_str = local_time.strftime("%H:%M")
    else:
        time_str = datetime.now(KYIV_TZ).strftime("%H:%M")

    message = f"📝 <b>Бригадир {foreman_name} щойно здав звіт!</b> (о {time_str})\n\nПереглянути відмітки або відхилити звіт можна нижче:"

    reply_markup = {
        "inline_keyboard": [
            [{"text": "👀 Переглянути звіт", "url": report_link}],
            [{"text": "❌ Відхилити (В чернетку)", "callback_data": f"reject_shift_{shift_id}"}]
        ]
    }

    tg_api_url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage"

    # 🔥 ФИЛЬТР ДУБЛИКАТОВ: Запоминаем, кому уже отправили
    sent_chats = set()

    async with httpx.AsyncClient(timeout=10.0) as client:
        for admin in other_admins:
            if admin.tg_chat_id and admin.tg_chat_id not in sent_chats:
                sent_chats.add(admin.tg_chat_id) # Отмечаем, что этому ID уже ушло
                try:
                    res = await client.post(tg_api_url, json={"chat_id": admin.tg_chat_id, "text": message, "parse_mode": "HTML", "reply_markup": reply_markup})
                    res.raise_for_status()
                except httpx.HTTPStatusError as e: handle_tg_error(e, admin.tg_chat_id)
                except: pass

async def send_complaint_to_tg(author_chat_id: str, complainer_name: str, shift_id: int, text: str):
    if not BOT_TOKEN: return
    message = (
        f"⚠️ <b>СКАРГА НА ВАШ ЗВІТ!</b>\n\nБригадир <b>{complainer_name}</b> знайшов розбіжності у звіті №{shift_id}.\n\n"
        f"💬 <b>Причина:</b>\n<i>{text}</i>\n\nНатисніть кнопку нижче, щоб подати апеляцію."
    )

    # 🔥 НОВИЙ ІНТЕРАКТИВ: Замість URL тепер красивий внутрішній callback
    reply_markup = {"inline_keyboard": [[{"text": "✍️ Подати апеляцію", "callback_data": f"appeal_{shift_id}"}]]}
    tg_api_url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage"

    async with httpx.AsyncClient(timeout=10.0) as client:
        try:
            res = await client.post(tg_api_url, json={"chat_id": author_chat_id, "text": message, "parse_mode": "HTML", "reply_markup": reply_markup})
            res.raise_for_status()
        except httpx.HTTPStatusError as e: handle_tg_error(e, author_chat_id)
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
        except httpx.HTTPStatusError as e: handle_tg_error(e, chat_id)
        except: pass