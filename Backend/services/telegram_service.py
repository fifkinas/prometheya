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

import os
from datetime import datetime
from services.excel_service import generate_shift_report_buffer, generate_corporate_worklog_buffer
from services.drive_service import upload_to_drive
from database.database import SessionLocal
from database.models import Shift, Worker, Attendance, WorkLog

# 🔥 ТВІЙ FOLDER ID
WORKLOGS_DRIVE_FOLDER_ID = "1fy1buFw2BJmz8hb_rUqMZX3Ng48Z1_dm"

def notify_admins_about_shift(foreman_name: str, shift_id: int, submitted_at: datetime, admins: list):
    db = SessionLocal()
    try:
        # Збираємо дані для звітів (так само, як раніше)
        attendances = db.query(Attendance).filter(Attendance.shift_id == shift_id).all()
        work_logs = db.query(WorkLog).filter(WorkLog.shift_id == shift_id).all()

        worker_ids = {a.worker_id for a in attendances} | {wl.worker_id for wl in work_logs}
        workers = db.query(Worker).filter(Worker.id.in_(worker_ids)).all()
        worker_map = {w.id: {"name": w.full_name, "role": w.specialization or w.system_role} for w in workers}

        att_data = []
        for a in attendances:
            w_info = worker_map.get(a.worker_id, {})
            att_data.append({
                "Працівник": w_info.get("name", "Невідомо"),
                "Спеціалізація": w_info.get("role", "Невідомо"),
                "Явка": "Так" if a.is_present else "Ні",
                "Години": a.hours,
                "Хвилини": getattr(a, "minutes", 0)
            })

        log_data = []
        for wl in work_logs:
            w_info = worker_map.get(wl.worker_id, {})
            log_data.append({
                "Працівник": w_info.get("name", "Невідомо"),
                "Батарея": getattr(wl, "battery_name", "Невідомо"),
                "Фаза": getattr(wl, "time_period", "MORNING"),
                "Тип роботи": wl.task_type.value if hasattr(wl.task_type, "value") else wl.task_type,
                "Кількість": wl.amount,
                "Брак": getattr(wl, "is_defect", False)
            })

        date_str = submitted_at.strftime('%Y-%m-%d')

        # 1. Формуємо буфер для Telegram
        tg_buffer = generate_shift_report_buffer(att_data, log_data, submitted_at.date())

        # 2. Формуємо буфер КОРПОРАТИВНОГО звіту
        corp_buffer = generate_corporate_worklog_buffer(log_data, submitted_at.date(), foreman_name)

        # 3. Зберігаємо корпоративний звіт тимчасово на диск, щоб відправити в Google Drive
        corp_file_name = f"Виробіток | {foreman_name} | {date_str}.xlsx"
        corp_file_path = f"/tmp/{corp_file_name}"

        with open(corp_file_path, "wb") as f:
            f.write(corp_buffer.getbuffer())

        # Відправляємо на Google Drive
        drive_success = upload_to_drive(corp_file_path, corp_file_name, WORKLOGS_DRIVE_FOLDER_ID)

        # Видаляємо тимчасовий файл
        if os.path.exists(corp_file_path):
            os.remove(corp_file_path)

        # 4. Відправляємо сповіщення в Телеграм
        for admin in admins:
            try:
                caption = f"📝 Бригадир <b>{foreman_name}</b> щойно здав звіт!\n"
                if not drive_success:
                    caption += "\n⚠️ <i>Помилка завантаження виробітку на Google Drive. Перевірте логі.</i>"

                # Надсилаємо загальний звіт (з буфера)
                tg_buffer.seek(0)
                bot.send_document(
                    admin.tg_chat_id,
                    document=(f"Звіт_{foreman_name}_{date_str}.xlsx", tg_buffer),
                    caption=caption,
                    parse_mode='HTML'
                )
            except Exception as e:
                logger.error(f"Помилка відправки звіту адміну {admin.tg_chat_id}: {e}")

    finally:
        db.close()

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