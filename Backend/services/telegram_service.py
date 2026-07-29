import os
import json
import httpx
from datetime import datetime
from zoneinfo import ZoneInfo
from dotenv import load_dotenv
from core.logger import logger
from database.config import SessionLocal
from database.models import Worker, Shift, Attendance, WorkLog

# 🔥 ПРАВИЛЬНІ ІМПОРТИ
from services.excel_service import generate_shift_report_buffer, generate_corporate_worklog_buffer
from services.gdrive_service import upload_excel_to_drive

load_dotenv()
BOT_TOKEN = os.getenv("AUTH_BOT_TOKEN")
FRONTEND_URL = os.getenv("FRONTEND_URL", "http://192.168.0.109:3000")
KYIV_TZ = ZoneInfo("Europe/Kyiv")

# 🔥 ТВОЯ ПАПКА ВИРОБІТКУ НА ГУГЛ ДИСКУ
WORKLOGS_DRIVE_FOLDER_ID = "1fy1buFw2BJmz8hb_rUqMZX3Ng48Z1_dm"

def handle_tg_error(e: httpx.HTTPStatusError, chat_id: str):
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

async def notify_admins_about_shift(foreman_name: str, shift_id: int, submitted_at, other_admins):
    db = SessionLocal()
    try:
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

        if submitted_at:
            local_time = submitted_at.astimezone(KYIV_TZ) if submitted_at.tzinfo else submitted_at.replace(tzinfo=ZoneInfo("UTC")).astimezone(KYIV_TZ)
        else:
            local_time = datetime.now(KYIV_TZ)

        date_str = local_time.strftime('%Y-%m-%d')
        time_str = local_time.strftime("%H:%M")

        # 1. Формуємо буфер для Telegram (Загальний звіт)
        tg_buffer = generate_shift_report_buffer(att_data, log_data, local_time.date())

        # 2. Формуємо буфер КОРПОРАТИВНОГО звіту і завантажуємо на Диск
        corp_buffer = generate_corporate_worklog_buffer(log_data, local_time.date(), foreman_name)
        corp_file_name = f"Виробіток | {foreman_name} | {date_str}.xlsx"

        # Завантажуємо прямо з пам'яті (БЕЗ збереження у /tmp/)[cite: 1]
        corp_buffer.seek(0)
        drive_link = upload_excel_to_drive(corp_buffer, corp_file_name, WORKLOGS_DRIVE_FOLDER_ID)

        report_link = f"{FRONTEND_URL}/read-only-shift/{shift_id}"
        reply_markup = {
            "inline_keyboard": [
                [{"text": "👀 Переглянути звіт", "url": report_link}],
                [{"text": "❌ Відхилити (В чернетку)", "callback_data": f"reject_shift_{shift_id}"}]
            ]
        }

        tg_api_url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendDocument"
        sent_chats = set()

        async with httpx.AsyncClient(timeout=20.0) as client:
            for admin in other_admins:
                if admin.tg_chat_id and admin.tg_chat_id not in sent_chats:
                    sent_chats.add(admin.tg_chat_id)
                    try:
                        caption = f"📝 <b>Бригадир {foreman_name} щойно здав звіт!</b> (о {time_str})\n\n"
                        if drive_link:
                            caption += f"📁 <a href='{drive_link}'>Відкрити виробіток на Google Диску</a>\n\n"
                        else:
                            caption += "⚠️ <i>Помилка завантаження виробітку на Google Drive. Перевірте логі.</i>\n\n"

                        caption += "Переглянути відмітки або відхилити звіт можна нижче:"

                        tg_buffer.seek(0)
                        files = {"document": (f"Звіт_{foreman_name}_{date_str}.xlsx", tg_buffer.read(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")}
                        data = {"chat_id": admin.tg_chat_id, "caption": caption, "parse_mode": "HTML", "reply_markup": json.dumps(reply_markup)}

                        res = await client.post(tg_api_url, data=data, files=files)
                        res.raise_for_status()
                    except httpx.HTTPStatusError as e:
                        handle_tg_error(e, admin.tg_chat_id)
                    except Exception as e:
                        logger.error(f"Помилка відправки Telegram ({admin.tg_chat_id}): {e}")

    finally:
        db.close()