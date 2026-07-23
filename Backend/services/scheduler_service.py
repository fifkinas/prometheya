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
from core.schemas import ROLE_TRANSLATIONS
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
    """16:50 - Нагадування про закриття зміни"""
    with SessionLocal() as db:
        try:
            foremen = db.query(Worker).filter(
                Worker.system_role.in_(["sub_admin", "super_admin"]),
                Worker.tg_chat_id.isnot(None)
            ).all()

            if not foremen: return

            chat_ids = {f.tg_chat_id for f in foremen}
            msg = "⏰ <b>Увага! Кінець робочої зміни!</b>\n\nЧас зафіксувати явку та зберегти табель у Панелі Бригадира. <b>О 18:00 система автоматично зведе звіт!</b>"
            await _notify_foremen(chat_ids, msg)
        except Exception as e:
            logger.error(f"[ПЛАНУВАЛЬНИК] Помилка БД у send_reminders_to_foremen: {e}")

async def evening_pre_check():
    """17:00 - Перевірка статусу здачі табелів"""
    logger.info("[ПЛАНУВАЛЬНИК] Запуск попередньої перевірки (17:00)...")
    with SessionLocal() as db:
        try:
            target_date = date.today()
            all_shifts = db.query(Shift).filter(Shift.date == target_date).all()
            closed_shifts = [s for s in all_shifts if s.status in ["closed", "exported"]]

            admins = db.query(Worker).filter(
                Worker.system_role.in_(["sub_admin", "super_admin"]),
                Worker.tg_chat_id.isnot(None)
            ).all()

            chat_ids = {a.tg_chat_id for a in admins}

            if not closed_shifts:
                msg = f"⚠️ <b>ПОПЕРЕДНЯ ПЕРЕВІРКА (17:00)</b>\n\nЖоден бригадир ще не здав табель за {target_date}!"
            else:
                msg = f"📊 <b>ПОПЕРЕДНІЙ ЗВІТ (17:00)</b>\n\nТабелі здали: {len(closed_shifts)} з {len(all_shifts)} бригадирів.\nУ вас є час до 18:00, щоб перевірити і закрити всі зміни!"

            await _notify_foremen(chat_ids, msg)
        except Exception as e:
            logger.error(f"[ПЛАНУВАЛЬНИК] Помилка попередньої перевірки: {e}")

async def check_and_spam_conflicts():
    """ТОЧКОВИЙ Детектор розбіжностей. Працює жорстко з 17:00 до 18:00."""
    now = datetime.now(KYIV_TZ)

    # 🔥 Блокуємо виконання в будь-який час, окрім проміжку 17:00 - 17:59
    if now.hour != 17:
        return

    with SessionLocal() as db:
        try:
            target_date = now.date()
            closed_shifts = db.query(Shift).filter(Shift.date == target_date, Shift.status == "closed").all()
            if len(closed_shifts) < 2:
                return

            shift_ids = [s.id for s in closed_shifts]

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
                    variants = {}
                    for mark in marks:
                        val = (mark['is_present'], mark['hours'], mark['minutes'])
                        if val not in variants:
                            variants[val] = []
                        variants[val].append(mark['foreman_name'])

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

                chunk_size = 15
                for i in range(0, len(conflict_messages), chunk_size):
                    chunk = conflict_messages[i:i + chunk_size]
                    msg = "🚨 <b>КРИТИЧНА УВАГА! РОЗБІЖНОСТІ У ЗВІТАХ!</b>\n\nОсь хто і як проголосував:\n\n"
                    msg += "\n".join(chunk)
                    msg += "\n\n❗️ <b>ЧАС ВИЧЕРПУЄТЬСЯ! НЕГАЙНО узгодьте дані до 18:00!</b>"
                    await _notify_foremen(chat_ids, msg)

        except Exception as e:
            logger.error(f"[ПЛАНУВАЛЬНИК] Помилка детектора конфліктів: {e}")

async def aggressive_reminder_to_foremen():
    """17:45 - Агресивне нагадування виключно для тих, хто ЩЕ НЕ здав звіт"""
    with SessionLocal() as db:
        try:
            target_date = date.today()

            closed_shifts = db.query(Shift).filter(
                Shift.date == target_date,
                Shift.status.in_(["closed", "exported"])
            ).all()
            closed_foreman_ids = [s.foreman_id for s in closed_shifts]

            slacking_foremen = db.query(Worker).filter(
                Worker.system_role.in_(["sub_admin", "super_admin"]),
                Worker.id.notin_(closed_foreman_ids),
                Worker.tg_chat_id.isnot(None)
            ).all()

            if not slacking_foremen:
                return # Усі здали, розсилати нікому

            chat_ids = {f.tg_chat_id for f in slacking_foremen}
            msg = "🤬 <b>Скоро кінець зміни, не забудьте сдати звіти!</b>\n\nУ вас залишилося рівно 15 хвилин до автоматичного злиття бази."
            await _notify_foremen(chat_ids, msg)

        except Exception as e:
            logger.error(f"[ПЛАНУВАЛЬНИК] Помилка у aggressive_reminder: {e}")

# ==========================================
# ЯДРО ЕКСПОРТУ (ДЛЯ РОЗКЛАДУ І CATCH-UP)
# ==========================================
async def execute_export_for_date(target_date: date, is_catchup: bool = False):
    """Генерує Excel за конкретну дату і міняє статус на exported."""
    with SessionLocal() as db:
        try:
            closed_shifts = db.query(Shift).filter(Shift.date == target_date, Shift.status == "closed").all()
            if not closed_shifts:
                return

            shift_ids = [s.id for s in closed_shifts]

            # 1. КОНСОЛІДАЦІЯ ЯВКИ
            attendances = db.query(Attendance, Worker).join(Worker, Attendance.worker_id == Worker.id).filter(Attendance.shift_id.in_(shift_ids)).all()

            shift_time_map = {s.id: s.submitted_at or datetime.min for s in closed_shifts}

            worker_attendances = {}
            for att, worker in attendances:
                if worker.id not in worker_attendances:
                    worker_attendances[worker.id] = {
                        "Працівник": worker.full_name,
                        "Спеціалізація": worker.specialization or worker.system_role,
                        "worker_obj": worker,
                        "records": []
                    }
                minutes = getattr(att, "minutes", 0)
                worker_attendances[worker.id]["records"].append({
                    "is_present": att.is_present,
                    "hours": att.hours,
                    "minutes": minutes,
                    "submitted_at": shift_time_map.get(att.shift_id, datetime.min)
                })

            consolidated_att = {}
            conflict_flag = False

            for wid, w_data in worker_attendances.items():
                records = w_data["records"]

                if len(set((r["is_present"], r["hours"], r["minutes"]) for r in records)) > 1:
                    conflict_flag = True

                # 🔥 СОРТУЄМО ЗА ЧАСОМ ЗДАЧІ (Свіжі - перші)
                records.sort(key=lambda x: x["submitted_at"], reverse=True)

                # 🔥 ПРАВИЛО 1: Беремо присутність з ОСТАННЬОГО звіту
                latest_record = records[0]
                final_is_present = latest_record["is_present"]

                # 🔥 ПРАВИЛО 2: Якщо людина є, беремо МІНІМАЛЬНІ години з тих, хто відмітив її присутньою
                if final_is_present:
                    present_records = [r for r in records if r["is_present"]]
                    if present_records:
                        min_record = min(present_records, key=lambda x: (x["hours"], x["minutes"]))
                        final_hours = min_record["hours"]
                        final_minutes = min_record["minutes"]
                    else:
                        final_hours = 0
                        final_minutes = 0
                else:
                    final_hours = 0
                    final_minutes = 0

                consolidated_att[wid] = {
                    "Працівник": w_data["Працівник"],
                    "Спеціалізація": w_data["Спеціалізація"],
                    "worker_obj": w_data["worker_obj"],
                    "is_present": final_is_present,
                    "hours": final_hours,
                    "minutes": final_minutes
                }

            # 2. АГРЕГАЦІЯ ВИРОБІТКУ ТА ПІДРАХУНОК ФІНАНСІВ
            work_logs = db.query(WorkLog, Worker, ProductionOrder).join(Worker, WorkLog.worker_id == Worker.id).join(ProductionOrder, WorkLog.order_id == ProductionOrder.id).filter(WorkLog.shift_id.in_(shift_ids)).all()

            consolidated_logs = {}
            salary_map = {wid: 0.0 for wid in consolidated_att.keys()}

            for log, worker, order in work_logs:
                task_name = log.task_type.value if hasattr(log.task_type, "value") else log.task_type
                key = (worker.id, order.id, task_name)

                if task_name == 'Пайка':
                    salary_map[worker.id] = salary_map.get(worker.id, 0.0) + (log.amount * worker.rate_solder)
                elif task_name == 'Сварка':
                    salary_map[worker.id] = salary_map.get(worker.id, 0.0) + (log.amount * worker.rate_weld)
                elif task_name == 'Збірка':
                    salary_map[worker.id] = salary_map.get(worker.id, 0.0) + (log.amount * worker.rate_assemble)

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

            # 3. ФІНАЛЬНА ГЕНЕРАЦІЯ СПИСКУ (Години + Деталі) ДЛЯ EXCEL
            att_data = []
            for wid, data in consolidated_att.items():
                w_obj = data["worker_obj"]

                hours_worked = data["hours"] + (data["minutes"] / 60.0) if data["is_present"] else 0
                hourly_pay = hours_worked * w_obj.hourly_rate
                total_salary = round(salary_map.get(wid, 0.0) + hourly_pay, 2)

                att_data.append({
                    "Працівник": data["Працівник"],
                    "Спеціалізація": ROLE_TRANSLATIONS.get(data["Спеціалізація"], data["Спеціалізація"]),
                    "Явка": "Так" if data["is_present"] else "Ні",
                    "Відпрацьовані години": (f"{data['hours']} год" + (f" {data['minutes']} хв" if data['minutes'] > 0 else "")) if data["is_present"] else "-",
                    "Сума до виплати (грн)": total_salary if data["is_present"] or total_salary > 0 else 0.0
                })

            # 4. ГЕНЕРАЦІЯ EXCEL
            output_buffer = generate_shift_report_buffer(att_data, log_data, target_date=target_date)
            file_name = f"Глобальний_Звіт_{target_date}.xlsx"

            # 5. ЗАВАНТАЖЕННЯ НА ДИСК
            drive_link = None
            if GDRIVE_FOLDER_ID:
                drive_buffer = io.BytesIO(output_buffer.getvalue())
                drive_link = await asyncio.to_thread(upload_excel_to_drive, drive_buffer, file_name, GDRIVE_FOLDER_ID)

            admins = db.query(Worker).filter(Worker.system_role.in_(["sub_admin", "super_admin"]), Worker.tg_chat_id.isnot(None)).all()
            chat_ids = {a.tg_chat_id for a in admins}

            # 🔥 Оновлений текст попередження про конфлікти
            conflict_warn = "\n\n⚠️ <b>Увага:</b> Під час злиття були зафіксовані нерозв'язані конфлікти! Система автоматично обрала статус із <b>найсвіжішого звіту</b>, застосувавши мінімальні відмічені години." if conflict_flag else ""
            catchup_warn = "🔄 <b>ВІДНОВЛЕННЯ ДАНИХ:</b> Це пропущений звіт, який не був вивантажений раніше.\n\n" if is_catchup else ""

            # 6. ОНОВЛЕННЯ СТАТУСУ ТА СПОВІЩЕННЯ
            if drive_link:
                for s in closed_shifts:
                    s.status = "exported"
                db.commit()

                msg = f"{catchup_warn}🟢 <b>ЗЛИТТЯ УСПІШНЕ!</b>\n\nФінальний звіт за {target_date} вивантажено на Google Drive:{conflict_warn}\n🔗 <a href='{drive_link}'>Відкрити таблицю</a>"
                await _notify_foremen(chat_ids, msg)
            else:
                for s in closed_shifts:
                    s.status = "exported"
                db.commit()

                msg = f"{catchup_warn}⚠️ <b>Помилка Google Drive!</b>\n\nЗвіт за {target_date} сформовано, але не вдалося завантажити на диск. Тримай файл ⬇️{conflict_warn}"
                output_buffer.seek(0)
                await _notify_foremen(chat_ids, msg, document=(file_name, output_buffer.getvalue(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"))

        except Exception as e:
            logger.error(f"[ЕКСПОРТ] Помилка злиття за {target_date}: {e}")

async def scheduled_daily_export():
    """Викликається о 18:00 щодня."""
    logger.info("[ПЛАНУВАЛЬНИК] Запуск щоденного злиття (18:00)...")
    await execute_export_for_date(datetime.now(KYIV_TZ).date(), is_catchup=False)

async def catch_up_missed_exports():
    """ЗАХИСТ: Шукає і вивантажує завислі зміни після падіння або перезавантаження сервера."""
    await asyncio.sleep(15)
    logger.info("[СИСТЕМА] Перевірка пропущених звітів...")

    with SessionLocal() as db:
        unexported_dates = db.query(Shift.date).filter(Shift.status == "closed").distinct().all()

        now = datetime.now(KYIV_TZ)
        for (d,) in unexported_dates:
            # Якщо дата сьогоднішня, і ще немає 18:00 — ігноруємо, чекаємо планового вивантаження
            if d == now.date() and now.hour < 18:
                continue

            logger.warning(f"[CATCH-UP] Знайдено пропущений звіт за {d}! Запускаю експорт...")
            await execute_export_for_date(d, is_catchup=True)

async def cleanup_old_shifts():
    """03:00 - Очищення бази від старих змін (понад 3 дні)."""
    with SessionLocal() as db:
        cutoff_date = date.today() - timedelta(days=3)
        db.query(Shift).filter(Shift.date <= cutoff_date).delete()
        db.commit()
        logger.info(f"[СИСТЕМА] База очищена від змін до {cutoff_date}.")

# ==========================================
# ІНІЦІАЛІЗАЦІЯ ПЛАНУВАЛЬНИКА
# ==========================================
def start_scheduler():
    scheduler.add_job(send_reminders_to_foremen, CronTrigger(hour=16, minute=50))
    scheduler.add_job(evening_pre_check, CronTrigger(hour=17, minute=0))
    scheduler.add_job(check_and_spam_conflicts, CronTrigger(minute="*/10"))
    scheduler.add_job(aggressive_reminder_to_foremen, CronTrigger(hour=17, minute=45)) # 🔥 АГРЕСИВНЕ НАГАДУВАННЯ
    scheduler.add_job(scheduled_daily_export, CronTrigger(hour=18, minute=0))
    scheduler.add_job(cleanup_old_shifts, CronTrigger(hour=3, minute=0))
    scheduler.add_job(catch_up_missed_exports, trigger='date', run_date=datetime.now(KYIV_TZ) + timedelta(seconds=5))

    scheduler.start()
    logger.info("[СИСТЕМА] APScheduler успішно запущено. Таймзона: Europe/Kyiv")