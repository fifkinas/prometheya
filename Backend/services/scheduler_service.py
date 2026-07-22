import asyncio
import os
import io
import httpx
from typing import Optional
from datetime import datetime, timedelta, date
from collections import Counter
from zoneinfo import ZoneInfo
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger

from database.config import SessionLocal
from database.models import Worker, Shift, Attendance, WorkLog, ProductionOrder, TaskType
from core.logger import logger
from services.excel_service import generate_shift_report_buffer
from services.gdrive_service import upload_excel_to_drive

BOT_TOKEN = os.getenv("AUTH_BOT_TOKEN")
GDRIVE_FOLDER_ID = os.getenv("GOOGLE_DRIVE_FOLDER_ID")
KYIV_TZ = ZoneInfo("Europe/Kyiv")

scheduler = AsyncIOScheduler(timezone=KYIV_TZ)

# ==========================================
# ДОПОМІЖНІ ФУНКЦІЇ
# ==========================================
async def _notify_foremen(chat_ids: set, text: str, document: Optional[tuple] = None):
    """Універсальна функція для розсилки повідомлень у Telegram."""
    if not BOT_TOKEN or not chat_ids:
        return

    async with httpx.AsyncClient(timeout=15.0) as client:
        for chat_id in chat_ids:
            try:
                if document:
                    url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendDocument"
                    res = await client.post(url, data={"chat_id": chat_id, "caption": text, "parse_mode": "HTML"}, files={"document": document})
                else:
                    url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage"
                    res = await client.post(url, json={"chat_id": chat_id, "text": text, "parse_mode": "HTML"})
                res.raise_for_status()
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
            target_date = date.today()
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

async def check_and_spam_conflicts():
    """ТОЧКОВИЙ Детектор розбіжностей. Показує хто і що поставив."""
    now = datetime.now(KYIV_TZ)

    # Динамічний інтервал спаму: кожні 20 хв до 22:00
    if now.hour < 22 and now.minute not in [0, 20, 40]:
        return

    with SessionLocal() as db:
        try:
            target_date = now.date()
            closed_shifts = db.query(Shift).filter(Shift.date == target_date, Shift.status == "closed").all()
            if len(closed_shifts) < 2:
                return

            shift_ids = [s.id for s in closed_shifts]

            # Отримуємо імена бригадирів для красивого виводу
            foreman_ids = [s.foreman_id for s in closed_shifts]
            foremen = db.query(Worker).filter(Worker.id.in_(foreman_ids)).all()
            foreman_dict = {f.id: f.full_name for f in foremen}

            attendances = db.query(Attendance, Worker).join(Worker, Attendance.worker_id == Worker.id).filter(Attendance.shift_id.in_(shift_ids)).all()

            worker_records = {}
            for att, worker in attendances:
                shift = next((s for s in closed_shifts if s.id == att.shift_id), None)
                if not shift: continue

                if worker.id not in worker_records:
                    worker_records[worker.id] = {'name': worker.full_name, 'marks': {}}

                minutes = getattr(att, "minutes", 0)
                worker_records[worker.id]['marks'][shift.foreman_id] = {
                    'is_present': att.is_present,
                    'hours': att.hours,
                    'minutes': minutes,
                    'foreman_name': foreman_dict.get(shift.foreman_id, "Невідомий бригадир")
                }

            conflict_messages = []
            involved_foreman_ids = set()

            for wid, data in worker_records.items():
                marks = list(data['marks'].values())

                if len(marks) > 1:
                    # Групуємо відповіді: (True, 9, 0) -> ["Бражник", "Квич"]
                    variants = {}
                    for mark in marks:
                        val = (mark['is_present'], mark['hours'], mark['minutes'])
                        if val not in variants:
                            variants[val] = []
                        variants[val].append(mark['foreman_name'])

                    # Якщо є різні варіанти відповідей — це конфлікт
                    if len(variants) > 1:
                        details = f"👷 <b>{data['name']}</b>:\n"
                        for val, f_names in variants.items():
                            status_str = f"Присутній ({val[1]}г {val[2]}хв)" if val[0] else "Відсутній"
                            details += f"  ➖ {status_str} → {', '.join(f_names)}\n"

                        conflict_messages.append(details)
                        involved_foreman_ids.update(data['marks'].keys())

            if conflict_messages:
                logger.warning(f"[КОНФЛІКТ] Знайдено розбіжності у {len(conflict_messages)} робітників.")
                foremen_to_notify = db.query(Worker).filter(Worker.id.in_(involved_foreman_ids)).all()
                chat_ids = {f.tg_chat_id for f in foremen_to_notify if f.tg_chat_id}

                # Розбиваємо повідомлення на блоки по 15 людей, щоб Telegram не заблокував довгий текст
                chunk_size = 15
                for i in range(0, len(conflict_messages), chunk_size):
                    chunk = conflict_messages[i:i + chunk_size]
                    msg = "🚨 <b>КРИТИЧНА УВАГА! РОЗБІЖНОСТІ У ЗВІТАХ!</b>\n\nВиявлено конфлікт даних. Ось хто і як проголосував:\n\n"
                    msg += "\n".join(chunk)
                    msg += "\n\n❗️ <b>НЕГАЙНО узгодьте дані та перезапишіть табель!</b>"
                    await _notify_foremen(chat_ids, msg)

        except Exception as e:
            logger.error(f"[ПЛАНУВАЛЬНИК] Помилка детектора конфліктів: {e}")

async def daily_midnight_export():
    """00:00 - Глобальне злиття всіх звітів (АЛГОРИТМ БІЛЬШОСТІ)"""
    logger.info("[ПЛАНУВАЛЬНИК] Запуск фінального злиття...")

    with SessionLocal() as db:
        try:
            now = datetime.now(KYIV_TZ)
            if now.hour < 2:
                target_date = now.date() - timedelta(days=1)
            else:
                target_date = now.date()

            closed_shifts = db.query(Shift).filter(Shift.date == target_date, Shift.status == "closed").all()

            if not closed_shifts:
                logger.info(f"[ПЛАНУВАЛЬНИК] Немає закритих звітів за {target_date}.")
                return

            shift_ids = [s.id for s in closed_shifts]

            # 1. КОНСОЛІДАЦІЯ ЯВКИ (Алгоритм Більшості)
            attendances = db.query(Attendance, Worker).join(Worker, Attendance.worker_id == Worker.id).filter(Attendance.shift_id.in_(shift_ids)).all()

            worker_attendances = {}
            for att, worker in attendances:
                if worker.id not in worker_attendances:
                    worker_attendances[worker.id] = {
                        "Працівник": worker.full_name,
                        "Спеціалізація": worker.specialization or worker.system_role,
                        "records": []
                    }
                minutes = getattr(att, "minutes", 0)
                worker_attendances[worker.id]["records"].append((att.is_present, att.hours, minutes))

            consolidated_att = {}
            conflict_flag = False

            for wid, w_data in worker_attendances.items():
                records = w_data["records"]

                # Перевіряємо чи була розбіжність
                if len(set(records)) > 1:
                    conflict_flag = True

                # 🔥 ПРАВИЛО БІЛЬШОСТІ (Majority Rule)
                counts = Counter(records)
                max_count = max(counts.values())

                # Знаходимо всі варіанти, які набрали максимальну кількість голосів
                candidates = [k for k, v in counts.items() if v == max_count]

                # Якщо нічия (напр. 1 каже Присутній, 1 каже Відсутній) - сортуємо на користь робітника
                # True завжди буде вище за False, а більші години вище за менші.
                if len(candidates) > 1:
                    candidates.sort(key=lambda x: (x[0], x[1], x[2]), reverse=True)

                final_record = candidates[0]

                consolidated_att[wid] = {
                    "Працівник": w_data["Працівник"],
                    "Спеціалізація": w_data["Спеціалізація"],
                    "is_present": final_record[0],
                    "hours": final_record[1],
                    "minutes": final_record[2]
                }

            att_data = [
                {
                    "Працівник": data["Працівник"],
                    "Спеціалізація": data["Спеціалізація"],
                    "Явка": "Так" if data["is_present"] else "Ні",
                    "Відпрацьовані години": f"{data['hours']} год {data['minutes']} хв" if data["is_present"] else "-"
                }
                for data in consolidated_att.values()
            ]

            # 2. АГРЕГАЦІЯ ВИРОБІТКУ
            work_logs = db.query(WorkLog, Worker, ProductionOrder).join(Worker, WorkLog.worker_id == Worker.id).join(ProductionOrder, WorkLog.order_id == ProductionOrder.id).filter(WorkLog.shift_id.in_(shift_ids)).all()

            consolidated_logs = {}
            for log, worker, order in work_logs:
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
                    consolidated_logs[key]["Кількість (шт)"] += log.amount

            log_data = list(consolidated_logs.values())

            # 3. ГЕНЕРАЦІЯ EXCEL
            output_buffer = generate_shift_report_buffer(att_data, log_data)
            file_name = f"Глобальний_Звіт_{target_date}.xlsx"

            # 4. ЗАВАНТАЖЕННЯ ТА РОЗСИЛКА
            drive_link = None
            if GDRIVE_FOLDER_ID:
                drive_buffer = io.BytesIO(output_buffer.getvalue())
                drive_link = await asyncio.to_thread(upload_excel_to_drive, drive_buffer, file_name, GDRIVE_FOLDER_ID)

            admins = db.query(Worker).filter(Worker.system_role.in_(["sub_admin", "super_admin"]), Worker.tg_chat_id.isnot(None)).all()
            chat_ids = {a.tg_chat_id for a in admins}

            conflict_warn = "\n\n⚠️ <b>Увага:</b> Під час злиття були зафіксовані нерозв'язані конфлікти! Система автоматично обрала варіант, за який <b>проголосувала БІЛЬШІСТЬ бригадирів</b>." if conflict_flag else ""

            if drive_link:
                msg = f"🟢 <b>ЗЛИТТЯ УСПІШНЕ!</b>\n\nФінальний звіт за {target_date} вивантажено на Google Drive:{conflict_warn}\n🔗 <a href='{drive_link}'>Відкрити таблицю</a>"
                await _notify_foremen(chat_ids, msg)
            else:
                msg = f"⚠️ <b>Помилка Google Drive!</b>\n\nЗвіт за {target_date} сформовано, але не вдалося завантажити на диск. Тримай файл ⬇️{conflict_warn}"
                output_buffer.seek(0)
                await _notify_foremen(chat_ids, msg, document=(file_name, output_buffer.getvalue(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"))

            # 5. ОЧИЩЕННЯ БД
            cutoff_date = date.today() - timedelta(days=3)
            db.query(Shift).filter(Shift.date <= cutoff_date).delete()
            db.commit()
            logger.info("[ПЛАНУВАЛЬНИК] Глобальне злиття та очищення бази успішно завершено.")

        except Exception as e:
            logger.error(f"[ПЛАНУВАЛЬНИК] Помилка фінального злиття: {e}")

# ==========================================
# ІНІЦІАЛІЗАЦІЯ ПЛАНУВАЛЬНИКА (ОДНА ФУНКЦІЯ)
# ==========================================
def start_scheduler():
    scheduler.add_job(send_reminders_to_foremen, CronTrigger(hour=18, minute=0))
    scheduler.add_job(evening_pre_check, CronTrigger(hour=20, minute=0))
    scheduler.add_job(check_and_spam_conflicts, CronTrigger(minute="*/10"))
    scheduler.add_job(daily_midnight_export, CronTrigger(hour=0, minute=0))

    scheduler.start()
    logger.info("[СИСТЕМА] APScheduler успішно запущено. Таймзона: Europe/Kyiv")