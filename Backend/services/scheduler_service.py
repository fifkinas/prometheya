import asyncio
import os
import io
import httpx
import pandas as pd
from collections import defaultdict
from datetime import datetime, timedelta, date
from zoneinfo import ZoneInfo
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger

from database.config import SessionLocal
from database.models import Worker, Shift, WorkLog, ProductionOrder
from services.excel_service import _generate_excel_response
from services.gdrive_service import upload_excel_to_drive
from core.logger import logger

BOT_TOKEN = os.getenv("AUTH_BOT_TOKEN")
GDRIVE_FOLDER_ID = os.getenv("GOOGLE_DRIVE_FOLDER_ID")
KYIV_TZ = ZoneInfo("Europe/Kyiv")

scheduler = AsyncIOScheduler(timezone=KYIV_TZ)

# ==========================================
# 1. НАГАДУВАННЯ (18:00)
# ==========================================
async def send_reminders_to_foremen():
    """Розсилка о 18:00: Нагадування про закриття зміни"""
    if not BOT_TOKEN: return
    db = SessionLocal()
    try:
        foremen = db.query(Worker).filter(
            Worker.system_role.in_(["sub_admin", "super_admin"]),
            Worker.tg_chat_id.isnot(None)
        ).all()
        if not foremen: return

        message = "⏰ <b>Увага! Кінець робочої зміни!</b>\n\nЧас зафіксувати виробіток та зберегти зміну в Панелі Бригадира."
        tg_api_url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage"
        async with httpx.AsyncClient() as client:
            for foreman in foremen:
                try: await client.post(tg_api_url, json={"chat_id": foreman.tg_chat_id, "text": message, "parse_mode": "HTML"})
                except: pass
    finally:
        db.close()


# ==========================================
# 2. ПОПЕРЕДНЯ ПЕРЕВІРКА ТА ТЕКСТОВИЙ ЗВІТ (20:00)
# ==========================================
async def evening_pre_check():
    """Спрацьовує о 20:00: Шукає конфлікти або надсилає текстовий прев'ю-звіт"""
    logger.info("[ПЛАНУВАЛЬНИК] Запуск попередньої перевірки (20:00)...")
    if not BOT_TOKEN: return

    db = SessionLocal()
    try:
        target_date = date.today() # О 20:00 це все ще поточний день
        closed_shifts = db.query(Shift).filter(Shift.date == target_date, Shift.status == "closed").all()

        if not closed_shifts:
            logger.info("[ПЛАНУВАЛЬНИК] О 20:00 ще немає закритих звітів.")
            return

        shift_ids = [s.id for s in closed_shifts]
        work_logs = db.query(WorkLog, Worker, ProductionOrder) \
            .join(Worker, WorkLog.worker_id == Worker.id) \
            .join(ProductionOrder, WorkLog.order_id == ProductionOrder.id) \
            .filter(WorkLog.shift_id.in_(shift_ids)).all()

        log_map = defaultdict(dict)
        for log, worker, order in work_logs:
            foreman_id = next(s.foreman_id for s in closed_shifts if s.id == log.shift_id)
            key = f"{worker.full_name} | {order.order_number} | {log.task_type.value if hasattr(log.task_type, 'value') else log.task_type}"
            log_map[key][foreman_id] = log.amount

        conflicts = []
        for key, records in log_map.items():
            if len(records) > 1:
                vals = list(records.values())
                if not all(v == vals[0] for v in vals):
                    conflicts.append(key)

        admins = db.query(Worker).filter(
            Worker.system_role.in_(["sub_admin", "super_admin"]),
            Worker.tg_chat_id.isnot(None)
        ).all()
        tg_api_url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage"

        if conflicts:
            conflict_text = "\n".join([f"• {c}" for c in conflicts])
            message = (
                f"⚠️ <b>ПОПЕРЕДНЯ ПЕРЕВІРКА (20:00): ЗНАЙДЕНО РОЗБІЖНОСТІ!</b>\n\n"
                f"У звітах за сьогодні є конфлікти:\n{conflict_text}\n\n"
                f"У вас є час до 00:00, щоб узгоджити дані та перезаписати звіти!"
            )
        else:
            # Будуємо красивий текстовий звіт по кожному працівнику
            merged_data = {}
            seen_keys = set()
            for log, worker, order in work_logs:
                task_name = log.task_type.value if hasattr(log.task_type, 'value') else log.task_type
                key = f"{worker.id}_{order.id}_{task_name}"
                if key not in seen_keys:
                    seen_keys.add(key)
                    if worker.full_name not in merged_data:
                        merged_data[worker.full_name] = []
                    merged_data[worker.full_name].append(f"  - {order.order_number} ({task_name}): {log.amount} шт.")

            text_lines = [f"📊 <b>ПОПЕРЕДНІЙ ЗВІТ (20:00)</b>\nКонфліктів не знайдено. Дані, які підуть у фінальний Excel о 00:00:\n"]
            for worker_name, tasks in merged_data.items():
                text_lines.append(f"👷 <b>{worker_name}</b>:")
                text_lines.extend(tasks)
                text_lines.append("") # Пустий рядок для відступу

            message = "\n".join(text_lines)

            # Захист від перевищення ліміту Telegram (4096 символів)
            if len(message) > 4000:
                message = message[:4000] + "\n\n... (Дані обрізано через ліміт. Повний звіт буде в Excel о 00:00)"

        async with httpx.AsyncClient() as client:
            for admin in admins:
                try: await client.post(tg_api_url, json={"chat_id": admin.tg_chat_id, "text": message, "parse_mode": "HTML"})
                except: pass

    except Exception as e:
        logger.error(f"[ПЛАНУВАЛЬНИК] Помилка попередньої перевірки: {e}")
    finally:
        db.close()


# ==========================================
# 3. ФІНАЛЬНЕ НІЧНЕ ЗЛИТТЯ ТА ЕКСПОРТ (00:00)
# ==========================================
async def daily_midnight_export():
    """Злиття звітів (Merge Test), відправка на Диск та очищення о 00:00"""
    logger.info("[ПЛАНУВАЛЬНИК] Запуск нічного злиття звітів (00:00)...")
    if not BOT_TOKEN or not GDRIVE_FOLDER_ID:
        return

    db = SessionLocal()
    try:
        # О 00:00 зміна, яку ми маємо закрити, була "вчора"
        # target_date = date.today() - timedelta(days=1)
        target_date = date.today()  # ДЛЯ ТЕСТА: Ищем за сегодня!
        closed_shifts = db.query(Shift).filter(Shift.date == target_date, Shift.status == "closed").all()

        if not closed_shifts:
            return

        shift_ids = [s.id for s in closed_shifts]
        work_logs = db.query(WorkLog, Worker, ProductionOrder) \
            .join(Worker, WorkLog.worker_id == Worker.id) \
            .join(ProductionOrder, WorkLog.order_id == ProductionOrder.id) \
            .filter(WorkLog.shift_id.in_(shift_ids)).all()

        log_map = defaultdict(dict)
        for log, worker, order in work_logs:
            foreman_id = next(s.foreman_id for s in closed_shifts if s.id == log.shift_id)
            key = f"{worker.full_name} | {order.order_number} | {log.task_type.value if hasattr(log.task_type, 'value') else log.task_type}"
            log_map[key][foreman_id] = log.amount

        conflicts = []
        for key, records in log_map.items():
            if len(records) > 1:
                vals = list(records.values())
                if not all(v == vals[0] for v in vals):
                    conflicts.append(key)

        tg_api_url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage"

        # ❌ ЯКЩО Є КОНФЛІКТИ
        if conflicts:
            conflict_text = "\n".join([f"• {c}" for c in conflicts])
            message = (
                f"❗ <b>РОЗБІЖНОСТІ У ЗВІТАХ ЗА ВЧОРА! Злиття зупинено!</b>\n\n"
                f"Знайдено конфлікти у даних:\n{conflict_text}\n\n"
                f"Будь ласка, терміново узгодьте дані та перезапишіть звіти!"
            )
            async with httpx.AsyncClient() as client:
                for s in closed_shifts:
                    f = db.query(Worker).filter(Worker.id == s.foreman_id).first()
                    if f and f.tg_chat_id:
                        try: await client.post(tg_api_url, json={"chat_id": f.tg_chat_id, "text": message, "parse_mode": "HTML"})
                        except: pass
            return

        # ✅ БУДУЄМО ФІНАЛЬНИЙ EXCEL
        merged_data = []
        seen_keys = set()

        for log, worker, order in work_logs:
            task_name = log.task_type.value if hasattr(log.task_type, 'value') else log.task_type
            key = f"{worker.id}_{order.id}_{task_name}"

            if key not in seen_keys:
                seen_keys.add(key)
                merged_data.append({
                    "Працівник": worker.full_name,
                    "Роль": worker.system_role,
                    "Замовлення": order.order_number,
                    "Тип роботи": task_name,
                    "Кількість (шт)": log.amount
                })

        df = pd.DataFrame(merged_data if merged_data else [{"Info": "Немає даних про виробіток"}])
        output_buffer, file_name = _generate_excel_response(df, f"Merged_Factory_Report_{target_date}")
        drive_buffer = io.BytesIO(output_buffer.getvalue())

        drive_link = await asyncio.to_thread(upload_excel_to_drive, drive_buffer, file_name, GDRIVE_FOLDER_ID)

        if drive_link:
            success_msg = f"🟢 <b>ЗВІТИ УСПІШНО ЗЛИТО!</b>\n\nКонфліктів не знайдено. Фінальний звіт за {target_date} вивантажено на Google Drive:\n<a href='{drive_link}'>Відкрити таблицю</a>"
            async with httpx.AsyncClient() as client:
                for s in closed_shifts:
                    f = db.query(Worker).filter(Worker.id == s.foreman_id).first()
                    if f and f.tg_chat_id:
                        try: await client.post(tg_api_url, json={"chat_id": f.tg_chat_id, "text": success_msg, "parse_mode": "HTML"})
                        except: pass

        # 🧹 ОЧИЩЕННЯ
        cutoff_date = date.today() - timedelta(days=3)
        db.query(Shift).filter(Shift.date <= cutoff_date).delete()
        db.commit()

    except Exception as e:
        logger.error(f"[ПЛАНУВАЛЬНИК] Помилка під час нічного злиття: {e}")
    finally:
        db.close()


def start_scheduler():
    scheduler.add_job(send_reminders_to_foremen, CronTrigger(hour=18, minute=0))
    scheduler.add_job(evening_pre_check, CronTrigger(hour=20, minute=0))
    #scheduler.add_job(daily_midnight_export, CronTrigger(hour=0, minute=0))
    scheduler.add_job(daily_midnight_export, CronTrigger(minute="*")) # ДЛЯ ТЕСТА: Каждую минуту!

    scheduler.start()
    logger.info("[СИСТЕМА] APScheduler успішно запущено. Таймзона: Europe/Kyiv")