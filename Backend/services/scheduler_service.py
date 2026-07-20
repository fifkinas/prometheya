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
from services.telegram_service import send_conflict_spam
from services.gdrive_service import upload_excel_to_drive
from core.logger import logger

BOT_TOKEN = os.getenv("AUTH_BOT_TOKEN")
GDRIVE_FOLDER_ID = os.getenv("GOOGLE_DRIVE_FOLDER_ID")
KYIV_TZ = ZoneInfo("Europe/Kyiv")

scheduler = AsyncIOScheduler(timezone=KYIV_TZ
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
    """00:00 - Глобальне злиття всіх звітів за минулий день в один Excel + Очищення"""
    logger.info("[ПЛАНУВАЛЬНИК] Запуск фінального злиття (00:00)...")

    with SessionLocal() as db:
        try:
            # Оскільки скрипт запускається о 00:00, цільовий день - це ВЧОРА
            target_date = date.today() - timedelta(days=1)

            closed_shifts = db.query(Shift).filter(Shift.date == target_date, Shift.status == "closed").all()
            if not closed_shifts:
                logger.info(f"[ПЛАНУВАЛЬНИК] Немає закритих звітів за {target_date}.")
                return

            shift_ids = [s.id for s in closed_shifts]

            # ==========================================
            # 1. КОНСОЛІДАЦІЯ ЯВКИ (Злиття дублікатів)
            # ==========================================
            attendances = db.query(Attendance, Worker).join(Worker, Attendance.worker_id == Worker.id).filter(Attendance.shift_id.in_(shift_ids)).all()

            consolidated_att = {}
            conflict_flag = False

            for att, worker in attendances:
                if worker.id not in consolidated_att:
                    consolidated_att[worker.id] = {
                        "Працівник": worker.full_name,
                        "Спеціалізація": worker.specialization or worker.system_role,
                        "is_present": att.is_present,
                        "hours": att.hours
                    }
                else:
                    existing = consolidated_att[worker.id]
                    # Якщо дані різняться - це конфлікт, який бригадири так і не вирішили
                    if existing["is_present"] != att.is_present or existing["hours"] != att.hours:
                        conflict_flag = True

                    # Пріоритет: якщо хоч хтось поставив "Присутній", вважаємо присутнім. Беремо максимум годин.
                    existing["is_present"] = existing["is_present"] or att.is_present
                    existing["hours"] = max(existing["hours"], att.hours)

            att_data = [
                {
                    "Працівник": data["Працівник"],
                    "Спеціалізація": data["Спеціалізація"],
                    "Явка": "Так" if data["is_present"] else "Ні",
                    "Відпрацьовані години": data["hours"] if data["is_present"] else "-"
                }
                for data in consolidated_att.values()
            ]

            # ==========================================
            # 2. АГРЕГАЦІЯ ВИРОБІТКУ (Сумування кількості)
            # ==========================================
            work_logs = db.query(WorkLog, Worker, ProductionOrder).join(Worker, WorkLog.worker_id == Worker.id).join(ProductionOrder, WorkLog.order_id == ProductionOrder.id).filter(WorkLog.shift_id.in_(shift_ids)).all()

            from database.models import TaskType # Безпечний імпорт всередині функції

            consolidated_logs = {}
            for log, worker, order in work_logs:
                # Унікальний ключ для агрегації
                task_name = log.task_type.value if isinstance(log.task_type, TaskType) else log.task_type
                key = (worker.id, order.id, task_name)

                if key not in consolidated_logs:
                    consolidated_logs[key] = {
                        "Працівник": worker.full_name,
                        "Замовлення": order.order_number,
                        "Тип роботи": task_name,
                        "Кількість (шт)": log.amount
                    }
                else:
                    # Якщо 2 бригадири вписали роботу для однієї людини - сумуємо її!
                    consolidated_logs[key]["Кількість (шт)"] += log.amount

            log_data = list(consolidated_logs.values())

            # ==========================================
            # 3. ГЕНЕРАЦІЯ БАГАТОСТОРІНКОВОГО EXCEL
            # ==========================================
            output_buffer = io.BytesIO()
            with pd.ExcelWriter(output_buffer, engine='xlsxwriter') as writer:
                pd.DataFrame(att_data if att_data else [{"Info": "Немає даних"}]).to_excel(writer, sheet_name="Табель_Явки", index=False)
                pd.DataFrame(log_data if log_data else [{"Info": "Немає даних"}]).to_excel(writer, sheet_name="Виробіток", index=False)

                # Стилізація ширини колонок
                for sheet in writer.sheets.values():
                    sheet.set_column('A:E', 22)

            output_buffer.seek(0)
            file_name = f"Глобальний_Звіт_{target_date}.xlsx"

            # ==========================================
            # 4. ЗАВАНТАЖЕННЯ НА ДИСК ТА РОЗСИЛКА
            # ==========================================
            drive_link = None
            if GDRIVE_FOLDER_ID:
                drive_buffer = io.BytesIO(output_buffer.getvalue())
                drive_link = await asyncio.to_thread(upload_excel_to_drive, drive_buffer, file_name, GDRIVE_FOLDER_ID)

            admins = db.query(Worker).filter(Worker.system_role.in_(["sub_admin", "super_admin"]), Worker.tg_chat_id.isnot(None)).all()
            chat_ids = {a.tg_chat_id for a in admins}

            conflict_warn = "\n\n⚠️ <b>Увага:</b> Під час злиття були зафіксовані нерозв'язані конфлікти! Перевірте фінальний файл." if conflict_flag else ""

            if drive_link:
                msg = f"🟢 <b>ЗЛИТТЯ УСПІШНЕ!</b>\n\nФінальний звіт за {target_date} вивантажено на Google Drive:{conflict_warn}\n🔗 <a href='{drive_link}'>Відкрити таблицю</a>"
                await _notify_foremen(chat_ids, msg)
            else:
                msg = f"⚠️ <b>Помилка Google Drive!</b>\n\nЗвіт за {target_date} сформовано, але не вдалося завантажити на диск. Тримай файл ⬇️{conflict_warn}"
                output_buffer.seek(0)
                await _notify_foremen(chat_ids, msg, document=(file_name, output_buffer.getvalue(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"))

            # ==========================================
            # 5. ОЧИЩЕННЯ БАЗИ ДАНИХ (Retention - 3 дні)
            # ==========================================
            # Видаляємо всі зміни, які старіші за 3 дні, щоб база не пухла
            cutoff_date = date.today() - timedelta(days=3)
            db.query(Shift).filter(Shift.date <= cutoff_date).delete()
            db.commit()
            logger.info("[ПЛАНУВАЛЬНИК] Глобальне злиття та очищення бази успішно завершено.")

        except Exception as e:
            logger.error(f"[ПЛАНУВАЛЬНИК] Помилка фінального злиття: {e}")

def start_scheduler():
    scheduler.add_job(send_reminders_to_foremen, CronTrigger(hour=18, minute=0))
    scheduler.add_job(evening_pre_check, CronTrigger(hour=20, minute=0))

    # scheduler.add_job(daily_midnight_export, CronTrigger(minute="*")) # [ТЕСТОВИЙ РЕЖИМ] Кожну хвилину
    scheduler.add_job(daily_midnight_export, CronTrigger(hour=0, minute=0)) # [ПРОДАКШЕН]

    scheduler.start()
    logger.info("[СИСТЕМА] APScheduler успішно запущено. Таймзона: Europe/Kyiv")


# 🔥 ДОДАЄМО НОВИЙ БЛОК КОНФЛІКТОЛОГІЇ
async def check_and_spam_conflicts():
    """Детектор розбіжностей. Порівнює звіти та спамить бригадирам."""
    now = datetime.now(KYIV_TZ)

    # Динамічний інтервал спаму:
    # До 22:00 -> кожні 20 хвилин (на 0, 20, 40 хвилині)
    # З 22:00 до 00:00 -> кожні 10 хвилин (проходить перевірку завжди)
    if now.hour < 22 and now.minute not in [0, 20, 40]:
        return

    with SessionLocal() as db:
        try:
            target_date = date.today()
            # Шукаємо всі ВЖЕ здані звіти за сьогодні
            closed_shifts = db.query(Shift).filter(Shift.date == target_date, Shift.status == "closed").all()
            if len(closed_shifts) < 2:
                return # Немає що порівнювати (здав 1 бригадир або ніхто)

            shift_ids = [s.id for s in closed_shifts]

            # Витягуємо всі явки для цих звітів
            attendances = db.query(Attendance, Worker).join(Worker, Attendance.worker_id == Worker.id).filter(Attendance.shift_id.in_(shift_ids)).all()

            # Збираємо карту: worker_id -> { foreman_id: is_present }
            worker_records = {}
            for att, worker in attendances:
                # Знаходимо чий це звіт
                shift = next((s for s in closed_shifts if s.id == att.shift_id), None)
                if not shift: continue

                if worker.id not in worker_records:
                    worker_records[worker.id] = {'name': worker.full_name, 'marks': {}}

                worker_records[worker.id]['marks'][shift.foreman_id] = att.is_present

            # Шукаємо конфлікти
            conflict_workers = []
            involved_foreman_ids = set()

            for wid, data in worker_records.items():
                marks = list(data['marks'].values())
                # Якщо робітника відмітили більше 1 бригадира І їхні відмітки різні (є і True, і False)
                if len(marks) > 1 and len(set(marks)) > 1:
                    conflict_workers.append(data['name'])
                    involved_foreman_ids.update(data['marks'].keys())

            # Якщо знайшли конфлікти - починаємо розсилку
            if conflict_workers:
                logger.warning(f"[КОНФЛІКТ] Знайдено розбіжності у {len(conflict_workers)} робітників. Спамимо бригадирів.")
                foremen = db.query(Worker).filter(Worker.id.in_(involved_foreman_ids)).all()
                for foreman in foremen:
                    if foreman.tg_chat_id:
                        asyncio.create_task(send_conflict_spam(foreman.tg_chat_id, conflict_workers))

        except Exception as e:
            logger.error(f"[ПЛАНУВАЛЬНИК] Помилка детектора конфліктів: {e}")

# 🔥 ОНОВЛЮЄМО ЗАПУСК ПЛАНУВАЛЬНИКА
def start_scheduler():
    scheduler.add_job(send_reminders_to_foremen, CronTrigger(hour=18, minute=0))
    scheduler.add_job(evening_pre_check, CronTrigger(hour=20, minute=0))

    # Детектор конфліктів прокидається кожні 10 хвилин, а логіка всередині вирішує чи спамити
    scheduler.add_job(check_and_spam_conflicts, CronTrigger(minute="*/10"))

    scheduler.add_job(daily_midnight_export, CronTrigger(hour=0, minute=0)) # [ПРОДАКШЕН]

    scheduler.start()
    logger.info("[СИСТЕМА] APScheduler успішно запущено. Таймзона: Europe/Kyiv")