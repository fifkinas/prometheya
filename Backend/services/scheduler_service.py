import asyncio
import os
import io
import httpx
import pandas as pd
from typing import List, Dict, Any, Optional
from datetime import datetime, timedelta, date
from zoneinfo import ZoneInfo
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger

from database.config import SessionLocal
from database.models import Worker, Shift, Attendance
from services.gdrive_service import upload_excel_to_drive
from core.logger import logger

BOT_TOKEN = os.getenv("AUTH_BOT_TOKEN")
GDRIVE_FOLDER_ID = os.getenv("GOOGLE_DRIVE_FOLDER_ID")
KYIV_TZ = ZoneInfo("Europe/Kyiv")

scheduler = AsyncIOScheduler(timezone=KYIV_TZ)

# ==========================================
# ДОПОМІЖНІ ФУНКЦІЇ (Clean Architecture)
# ==========================================

def _generate_attendance_excel(data: List[Dict[str, Any]]) -> io.BytesIO:
    """Генерує та стилізує Excel файл у пам'яті."""
    df = pd.DataFrame(data if data else [{"Info": "Немає даних про явку"}])
    output_buffer = io.BytesIO()

    with pd.ExcelWriter(output_buffer, engine='xlsxwriter') as writer:
        df.to_excel(writer, sheet_name="Табель_Явки", index=False)

        workbook = writer.book
        worksheet = writer.sheets['Табель_Явки']

        # --- Стилі ---
        header_format = workbook.add_format({
            'bold': True, 'text_wrap': True, 'valign': 'vcenter',
            'align': 'center', 'fg_color': '#FFC000', 'border': 1
        })
        cell_center = workbook.add_format({'valign': 'vcenter', 'align': 'center', 'border': 1})
        cell_left = workbook.add_format({'valign': 'vcenter', 'align': 'left', 'border': 1})

        format_yes = workbook.add_format({'bg_color': '#D4EDDA', 'border': 1, 'align': 'center', 'valign': 'vcenter'})
        format_no = workbook.add_format({'bg_color': '#F8D7DA', 'border': 1, 'align': 'center', 'valign': 'vcenter'})

        # --- Застосування стилів ---
        for col_num, value in enumerate(df.columns.values):
            worksheet.write(0, col_num, value, header_format)

        worksheet.set_column('A:A', 35, cell_left)
        worksheet.set_column('B:B', 20, cell_center)
        worksheet.set_column('C:C', 12, cell_center)
        worksheet.set_column('D:D', 22, cell_center)

        # --- Умовне форматування ---
        max_row = len(df)
        worksheet.conditional_format(f'C2:C{max_row + 1}',
                                     {'type': 'cell', 'criteria': '==', 'value': '"Так"', 'format': format_yes})
        worksheet.conditional_format(f'C2:C{max_row + 1}',
                                     {'type': 'cell', 'criteria': '==', 'value': '"Ні"', 'format': format_no})

    output_buffer.seek(0)
    return output_buffer

async def _notify_foremen(chat_ids: set, text: str, document: Optional[tuple] = None):
    """Універсальна функція для розсилки повідомлень у Telegram."""
    if not BOT_TOKEN or not chat_ids:
        return

    async with httpx.AsyncClient() as client:
        for chat_id in chat_ids:
            try:
                if document:
                    url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendDocument"
                    await client.post(url, data={"chat_id": chat_id, "caption": text, "parse_mode": "HTML"}, files={"document": document})
                else:
                    url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage"
                    await client.post(url, json={"chat_id": chat_id, "text": text, "parse_mode": "HTML"})
            except Exception as e:
                logger.error(f"[TG ERROR] Помилка відправки Telegram ({chat_id}): {e}")


# ==========================================
# ОСНОВНІ ЗАДАЧІ ПЛАНУВАЛЬНИКА
# ==========================================

async def send_reminders_to_foremen():
    """18:00 - Нагадування про закриття зміни"""
    with SessionLocal() as db:
        try:
            foremen = db.query(Worker).filter(
                Worker.system_role.in_(["sub_admin", "super_admin"]),
                Worker.tg_chat_id.isnot(None)
            ).all()

            if not foremen: return

            chat_ids = {f.tg_chat_id for f in foremen}
            msg = "⏰ <b>Увага! Кінець робочої зміни!</b>\n\nЧас зафіксувати явку та зберегти табель у Панелі Бригадира."
            await _notify_foremen(chat_ids, msg)

        except Exception as e:
            logger.error(f"[ПЛАНУВАЛЬНИК] Помилка БД у send_reminders_to_foremen: {e}")

async def evening_pre_check():
    """20:00 - Перевірка статусу здачі табелів"""
    logger.info("[ПЛАНУВАЛЬНИК] Запуск попередньої перевірки (20:00)...")

    with SessionLocal() as db:
        try:
            # target_date = date.today()  # [ТЕСТОВИЙ РЕЖИМ]
            target_date = date.today() - timedelta(days=1)  # [ПРОДАКШЕН]
            all_shifts = db.query(Shift).filter(Shift.date == target_date).all()
            closed_shifts = [s for s in all_shifts if s.status == "closed"]

            admins = db.query(Worker).filter(
                Worker.system_role.in_(["sub_admin", "super_admin"]),
                Worker.tg_chat_id.isnot(None)
            ).all()

            chat_ids = {a.tg_chat_id for a in admins}

            if not closed_shifts:
                msg = f"⚠️ <b>ПОПЕРЕДНЯ ПЕРЕВІРКА (20:00)</b>\n\nЖоден бригадир ще не здав табель за {target_date}!"
            else:
                msg = f"📊 <b>ПОПЕРЕДНІЙ ЗВІТ (20:00)</b>\n\nТабелі здали: {len(closed_shifts)} з {len(all_shifts)} бригадирів.\nУ вас є час до 00:00, щоб перевірити і закрити всі зміни!"

            await _notify_foremen(chat_ids, msg)

        except Exception as e:
            logger.error(f"[ПЛАНУВАЛЬНИК] Помилка попередньої перевірки: {e}")

async def daily_midnight_export():
    """00:00 - Експорт Табелю Явки (Excel) та відправка на GDrive/Telegram"""
    logger.info("[ПЛАНУВАЛЬНИК] Запуск генерації табелю...")

    with SessionLocal() as db:
        try:
            target_date = date.today() # Для продакшену замінити на: date.today() - timedelta(days=1)

            closed_shifts = db.query(Shift).filter(Shift.date == target_date, Shift.status == "closed").all()
            if not closed_shifts:
                logger.info(f"[ПЛАНУВАЛЬНИК] Немає закритих звітів за {target_date}.")
                return

            # 1. ЗБІР ДАНИХ
            shift_ids = [s.id for s in closed_shifts]
            attendances = db.query(Attendance, Worker) \
                .join(Worker, Attendance.worker_id == Worker.id) \
                .filter(Attendance.shift_id.in_(shift_ids)) \
                .order_by(Worker.id).all()

            att_data = []
            for att, worker in attendances:
                att_data.append({
                    "Працівник": worker.full_name,
                    "Спеціалізація": worker.specialization if worker.specialization else "Не вказана",
                    "Явка": "Так" if att.is_present else "Ні",
                    "Відпрацьовані години": "-" if not att.is_present else att.hours
                })

            # 2. ГЕНЕРАЦІЯ EXCEL
            output_buffer = _generate_attendance_excel(att_data)
            file_name = f"Табель_Явки_{target_date}.xlsx"

            # 3. ВІДПРАВКА НА GOOGLE DRIVE
            drive_link = None
            if GDRIVE_FOLDER_ID:
                drive_buffer = io.BytesIO(output_buffer.getvalue())
                drive_link = await asyncio.to_thread(upload_excel_to_drive, drive_buffer, file_name, GDRIVE_FOLDER_ID)

            # 4. РОЗСИЛКА В TELEGRAM (Smart Routing)
            notified_chats = set()
            for s in closed_shifts:
                foreman = db.query(Worker).filter(Worker.id == s.foreman_id).first()
                if foreman and foreman.tg_chat_id:
                    notified_chats.add(foreman.tg_chat_id)

            if drive_link:
                msg = f"🟢 <b>ТАБЕЛЬ ЯВКИ УСПІШНО СФОРМОВАНО!</b>\n\nФінальний звіт за {target_date} вивантажено на Google Drive:\n🔗 <a href='{drive_link}'>Відкрити таблицю</a>"
                await _notify_foremen(notified_chats, msg)
            else:
                msg = f"⚠️ <b>Помилка Google Drive!</b>\n\nТабель за {target_date} сформовано, але не вдалося завантажити на диск. Тримай файл ⬇️"
                output_buffer.seek(0)
                file_tuple = (file_name, output_buffer.getvalue(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
                await _notify_foremen(notified_chats, msg, document=file_tuple)

            # 5. ОЧИЩЕННЯ БАЗИ ДАНИХ
            cutoff_date = date.today() - timedelta(days=3)
            db.query(Shift).filter(Shift.date <= cutoff_date).delete()
            db.commit()
            logger.info("[ПЛАНУВАЛЬНИК] Злиття табелів успішно завершено.")

        except Exception as e:
            logger.error(f"[ПЛАНУВАЛЬНИК] Помилка під час злиття: {e}")


def start_scheduler():
    scheduler.add_job(send_reminders_to_foremen, CronTrigger(hour=18, minute=0))
    scheduler.add_job(evening_pre_check, CronTrigger(hour=20, minute=0))

    # scheduler.add_job(daily_midnight_export, CronTrigger(minute="*")) # [ТЕСТОВИЙ РЕЖИМ] Кожну хвилину
    scheduler.add_job(daily_midnight_export, CronTrigger(hour=0, minute=0)) # [ПРОДАКШЕН]

    scheduler.start()
    logger.info("[СИСТЕМА] APScheduler успішно запущено. Таймзона: Europe/Kyiv")