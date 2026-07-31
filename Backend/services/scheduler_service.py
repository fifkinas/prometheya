import asyncio
import os
import io
import httpx
from typing import Optional
from datetime import datetime, timedelta, date
from zoneinfo import ZoneInfo
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger

from database.config import SessionLocal
from database.models import Worker, Shift, Attendance, WorkLog, ProductionOrder, TaskType
from core.logger import logger
from core.schemas import ROLE_TRANSLATIONS
from services.excel_service import generate_shift_report_buffer, generate_corporate_worklog_buffer
from services.gdrive_service import upload_excel_to_drive
from sqlalchemy import func, case

BOT_TOKEN = os.getenv("AUTH_BOT_TOKEN")
GDRIVE_FOLDER_ID = os.getenv("GOOGLE_DRIVE_FOLDER_ID")
GDRIVE_WORKLOG_FOLDER_ID = os.getenv("GDRIVE_WORKLOG_FOLDER_ID")
KYIV_TZ = ZoneInfo("Europe/Kyiv")

scheduler = AsyncIOScheduler(timezone=KYIV_TZ)

async def _notify_foremen(chat_ids: set, text: str, document: Optional[tuple] = None):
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

# 🔥 ТІЛЬКИ ОДНЕ НАГАДУВАННЯ (17:30) ТИМ, У КОГО ЧЕРНЕТКА
async def draft_reminder_to_foremen():
    """17:30 - Нагадування ТІЛЬКИ для тих, у кого є активна чернетка (draft)"""
    with SessionLocal() as db:
        try:
            target_date = date.today()

            draft_shifts = db.query(Shift).filter(
                Shift.date == target_date,
                Shift.status == "draft"
            ).all()

            if not draft_shifts:
                return # Нікого не турбуємо, якщо чернеток немає

            foreman_ids = [s.foreman_id for s in draft_shifts]

            draft_foremen = db.query(Worker).filter(
                Worker.id.in_(foreman_ids),
                Worker.tg_chat_id.isnot(None)
            ).all()

            if not draft_foremen:
                return

            chat_ids = {f.tg_chat_id for f in draft_foremen}
            msg = "⏰ <b>Скоро кінець зміни, не забудьте здати звіти!</b>"
            await _notify_foremen(chat_ids, msg)

        except Exception as e:
            logger.error(f"[ПЛАНУВАЛЬНИК] Помилка у draft_reminder: {e}")

async def check_and_spam_conflicts():
    """Детектор розбіжностей. Працює жорстко з 17:00 до 18:00."""
    now = datetime.now(KYIV_TZ)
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
                unique_marks = set()
                for mark in marks:
                    if mark['is_present']:
                        unique_marks.add((True, mark['hours'], mark['minutes'], None))
                    else:
                        unique_marks.add((False, 0, 0, mark.get('absence_reason')))

                if len(unique_marks) > 1:
                    variants = {}
                    for mark in marks:
                        val = (mark['is_present'], mark['hours'], mark['minutes'], mark.get('absence_reason'))
                        if val not in variants:
                            variants[val] = []
                        variants[val].append(mark['foreman_name'])

                    if len(variants) > 1:
                        details = f"👷 <b>{data['name']}</b>:\n"
                        for val, f_names in variants.items():
                            if val[0]: # is_present == True
                                status_str = f"Присутній ({val[1]}г {val[2]}хв)"
                            else:
                                reason_map = {'sick': '🏥 Лікарняний', 'vacation': '🌴 Відпустка', 'personal': '🏠 Відгул', 'truancy': '🚫 Прогул'}
                                status_str = f"Відсутній ({reason_map.get(val[3], 'Невідомо')})"
                            details += f"  ➖ {status_str} → {', '.join(f_names)}\n"

                        conflict_messages.append(details)
                        involved_foreman_ids.update(data['marks'].keys())

            if conflict_messages:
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

async def execute_export_for_date(target_date: date, is_catchup: bool = False):
    with SessionLocal() as db:
        try:
            closed_shifts = db.query(Shift).filter(Shift.date == target_date, Shift.status == "closed").all()
            if not closed_shifts:
                return

            shift_ids = [s.id for s in closed_shifts]
            attendances = db.query(Attendance, Worker).join(Worker, Attendance.worker_id == Worker.id).filter(Attendance.shift_id.in_(shift_ids)).all()
            shift_time_map = {s.id: s.submitted_at or datetime.min for s in closed_shifts}

            worker_attendances = {}
            for att, worker in attendances:
                if worker.id not in worker_attendances:
                    worker_attendances[worker.id] = {"Працівник": worker.full_name, "Спеціалізація": worker.specialization or worker.system_role, "worker_obj": worker, "records": []}
                worker_attendances[worker.id]["records"].append({
                    "is_present": att.is_present,
                    "hours": att.hours,
                    "minutes": getattr(att, "minutes", 0),
                    "absence_reason": getattr(att, "absence_reason", None), # 🔥 ДОДАНО
                    "submitted_at": shift_time_map.get(att.shift_id, datetime.min)
                })

            consolidated_att = {}
            conflict_flag = False

            for wid, w_data in worker_attendances.items():
                records = w_data["records"]

                unique_records = set()
                for r in records:
                    if r["is_present"]:
                        unique_records.add((True, r["hours"], r["minutes"], None))
                    else:
                        # 🔥 ФІКС АВТОЗЛИТТЯ: Враховуємо причину
                        unique_records.add((False, 0, 0, r.get("absence_reason")))

                if len(unique_records) > 1: conflict_flag = True

                records.sort(key=lambda x: x["submitted_at"], reverse=True)
                latest_record = records[0]
                final_is_present = latest_record["is_present"]
                final_absence_reason = latest_record.get("absence_reason") # 🔥 ДОДАНО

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

                consolidated_att[wid] = {"Працівник": w_data["Працівник"], "Спеціалізація": w_data["Спеціалізація"], "worker_obj": w_data["worker_obj"], "is_present": final_is_present, "hours": final_hours, "minutes": final_minutes, "absence_reason": final_absence_reason} # 🔥 ДОДАНО

            work_logs = db.query(WorkLog, Worker, ProductionOrder).join(Worker, WorkLog.worker_id == Worker.id).join(ProductionOrder, WorkLog.order_id == ProductionOrder.id).filter(WorkLog.shift_id.in_(shift_ids)).all()
            consolidated_logs = {}
            for log, worker, order in work_logs:
                task_name = log.task_type.value if hasattr(log.task_type, "value") else log.task_type
                key = (worker.id, order.id, task_name)
                if key not in consolidated_logs:
                    consolidated_logs[key] = {"Працівник": worker.full_name, "Замовлення": order.order_number, "Тип роботи": task_name, "Кількість (шт)": log.amount}
                else:
                    consolidated_logs[key]["Кількість (шт)"] += log.amount

            log_data = list(consolidated_logs.values())

            att_data = []
            reason_map = {'sick': 'Лікарняний', 'vacation': 'Відпустка', 'personal': 'Відгул / За свій рахунок', 'truancy': 'Прогул'}
            for wid, data in consolidated_att.items():
                time_str = f"{data['hours']} год"
                if data['minutes'] > 0: time_str += f" {data['minutes']} хв"
                if not data["is_present"]: time_str = "-"

                if data["is_present"]:
                    presence_status = "Так"
                else:
                    db_reason = data.get("absence_reason")
                    presence_status = reason_map.get(db_reason, "Прогул")

                att_data.append({
                    "Працівник": data["Працівник"],
                    "Спеціалізація": ROLE_TRANSLATIONS.get(data["Спеціалізація"], data["Спеціалізація"]),
                    "Явка": presence_status, # 🔥 ТУТ
                    "Відпрацьований час": time_str
                })

            output_buffer = generate_shift_report_buffer(att_data, log_data, target_date=target_date)
            file_name = f"Глобальний_Звіт_{target_date}.xlsx"

            if not is_catchup:
                try:
                    WINDOWS_AGENT_URL = "http://192.168.0.208:8001/print_excel"
                    output_buffer.seek(0)
                    async with httpx.AsyncClient() as client:
                        files = {'file': (file_name, output_buffer.read(), 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')}
                        await client.post(WINDOWS_AGENT_URL, files=files, timeout=20.0)
                    logger.info(f"[АВТО-ДРУК] Звіт успішно відправлено на Windows комп'ютер (192.168.0.208)!")
                except Exception as e:
                    logger.error(f"[АВТО-ДРУК ERROR] Не вдалося відправити звіт на Windows: {e}")

            drive_link = None
            if GDRIVE_FOLDER_ID:
                drive_link = await asyncio.to_thread(upload_excel_to_drive, io.BytesIO(output_buffer.getvalue()), file_name, GDRIVE_FOLDER_ID)

            # 2. 🔥 Завантажуємо КОРПОРАТИВНИЙ ЗВІТ ВИРОБІТКУ (нова папка)
            worklog_drive_link = None
            # Генеруємо звіт виробітку тільки якщо є реальні дані (log_data не порожній)
            if log_data and GDRIVE_WORKLOG_FOLDER_ID:
                worklog_buffer = generate_corporate_worklog_buffer(log_data, target_date=target_date, foreman_name="Об'єднаний звіт")
                worklog_filename = f"Виробіток_Цеху_{target_date}.xlsx"
                worklog_drive_link = await asyncio.to_thread(upload_excel_to_drive, io.BytesIO(worklog_buffer.getvalue()), worklog_filename, GDRIVE_WORKLOG_FOLDER_ID)

            admins = db.query(Worker).filter(Worker.system_role.in_(["sub_admin", "super_admin"]), Worker.tg_chat_id.isnot(None)).all()
            chat_ids = {a.tg_chat_id for a in admins}

            conflict_warn = "\n\n⚠️ <b>Увага:</b> Під час злиття були зафіксовані нерозв'язані конфлікти! Система автоматично обрала статус із <b>найсвіжішого звіту</b>, застосувавши мінімальні відмічені години." if conflict_flag else ""
            catchup_warn = "🔄 <b>ВІДНОВЛЕННЯ ДАНИХ:</b> Це пропущений звіт, який не був вивантажений раніше.\n\n" if is_catchup else ""

            for s in closed_shifts: s.status = "exported"
            db.commit()

            # 3. 🔥 Відправляємо красиве повідомлення в Telegram з двома посиланнями
            if drive_link or worklog_drive_link:
                msg = f"{catchup_warn}🟢 <b>ЗЛИТТЯ УСПІШНЕ!</b>\n\nФінальні звіти за {target_date} вивантажено на Google Drive:{conflict_warn}\n"

                if drive_link:
                    msg += f"\n📊 <a href='{drive_link}'>Глобальний звіт (Явка + Друк)</a>"
                if worklog_drive_link:
                    msg += f"\n⚙️ <a href='{worklog_drive_link}'>Звіт Виробництва (Строгий)</a>"

                await _notify_foremen(chat_ids, msg)
            else:
                output_buffer.seek(0)
                await _notify_foremen(chat_ids, f"{catchup_warn}⚠️ <b>Помилка Google Drive!</b>\n\nЗвіт за {target_date} сформовано, але не вдалося завантажити на диск. Тримай файл ⬇️{conflict_warn}", document=(file_name, output_buffer.getvalue(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"))

        except Exception as e:
            logger.error(f"[ЕКСПОРТ] Помилка злиття за {target_date}: {e}")

async def scheduled_daily_export():
    await execute_export_for_date(datetime.now(KYIV_TZ).date(), is_catchup=False)

async def catch_up_missed_exports():
    await asyncio.sleep(15)
    with SessionLocal() as db:
        unexported_dates = db.query(Shift.date).filter(Shift.status == "closed").distinct().all()
        now = datetime.now(KYIV_TZ)
        for (d,) in unexported_dates:
            if d == now.date() and now.hour < 18: continue
            await execute_export_for_date(d, is_catchup=True)

async def cleanup_old_shifts():
    with SessionLocal() as db:
        cutoff_date = date.today() - timedelta(days=60)
        db.query(Shift).filter(Shift.date <= cutoff_date).delete()
        db.commit()

async def analyze_stock_and_predict():
    """🤖 AI-Аналітика: Рахує, на скільки днів вистачить матеріалів, і попереджає Директора."""
    from database.models import Material, MaterialTransaction
    from sqlalchemy import func

    with SessionLocal() as db:
        try:
            materials = db.query(Material).all()
            if not materials: return

            alerts = []
            for mat in materials:
                # Рахуємо витрати за останні 7 днів
                seven_days_ago = datetime.now(KYIV_TZ) - timedelta(days=7)
                usage = db.query(func.sum(MaterialTransaction.amount)).filter(
                    MaterialTransaction.material_id == mat.id,
                    MaterialTransaction.amount < 0, # Беремо тільки витрати (від'ємні значення)
                    MaterialTransaction.timestamp >= seven_days_ago
                ).scalar() or 0

                usage = abs(usage)
                avg_daily_usage = usage / 7.0 # Швидкість спалювання матеріалу в день

                if avg_daily_usage > 0:
                    days_left = mat.current_stock / avg_daily_usage
                    # Якщо матеріалу вистачить менше ніж на 3 дні — б'ємо на сполох
                    if days_left <= 3.0:
                        alerts.append(
                            f"⚠️ <b>{mat.name}</b>: Залишок {mat.current_stock:.1f} {mat.unit}.\n"
                            f"📉 Вистачить на <b>{days_left:.1f} днів</b> (Витрата: {avg_daily_usage:.1f} {mat.unit}/день)."
                        )
                elif mat.current_stock <= 0:
                    alerts.append(f"🚨 <b>{mat.name}</b>: ПОВНІСТЮ ЗАКІНЧИВСЯ НА СКЛАДІ!")

            if alerts:
                # Знаходимо директорів (super_admin)
                directors = db.query(Worker).filter(Worker.system_role == "super_admin", Worker.tg_chat_id.isnot(None)).all()
                chat_ids = {d.tg_chat_id for d in directors}

                msg = "🤖 <b>AI ПРОГНОЗ СКЛАДУ</b> 🤖\n\nЧас робити закупівлі! Наступні матеріали критично закінчуються:\n\n"
                msg += "\n\n".join(alerts)
                msg += "\n\n<i>Згенеровано автоматично на основі аналізу витрат за останні 7 днів.</i>"

                await _notify_foremen(chat_ids, msg)

        except Exception as e:
            logger.error(f"[AI ПРЕДИКТОР] Помилка аналітики складу: {e}")

import subprocess

async def auto_backup_database():
    """Автоматичний бекап PostgreSQL о 04:00"""
    logger.info("[BACKUP] Запуск автоматичного резервного копіювання БД...")
    try:
        db_url = os.getenv("DATABASE_URL")
        if not db_url:
            logger.error("[BACKUP] DATABASE_URL не знайдено, бекап скасовано!")
            return

        # 1. Формуємо імена та шляхи
        date_str = datetime.now(KYIV_TZ).strftime("%Y-%m-%d_%H-%M")
        file_name = f"prometheya_db_backup_{date_str}.sql"
        dump_path = f"/tmp/{file_name}"

        # 2. Робимо дамп через системний виклик pg_dump
        # Прапорець -c додає команди очищення таблиць перед їхнім створенням при відновленні
        process = await asyncio.create_subprocess_shell(
            f"pg_dump {db_url} -c -f {dump_path}",
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE
        )
        _, stderr = await process.communicate()

        if process.returncode != 0:
            logger.error(f"[BACKUP ERROR] Помилка pg_dump: {stderr.decode()}")
            return

        # 3. Читаємо створений файл у буфер
        with open(dump_path, 'rb') as f:
            file_buffer = io.BytesIO(f.read())

        # 4. Відправляємо на Google Drive
        from services.gdrive_service import upload_backup_to_drive
        link = await asyncio.to_thread(upload_backup_to_drive, file_buffer, file_name, GDRIVE_FOLDER_ID)

        # 5. Прибираємо локальний файл, щоб не забивати диск сервера
        if os.path.exists(dump_path):
            os.remove(dump_path)

        # 6. Сповіщаємо Директора (тільки супер-адмінів)
        if link:
            with SessionLocal() as db:
                admins = db.query(Worker).filter(
                    Worker.system_role == "super_admin",
                    Worker.tg_chat_id.isnot(None)
                ).all()
                chat_ids = {a.tg_chat_id for a in admins}

                await _notify_foremen(
                    chat_ids,
                    f"💾 <b>БЕКАП СИСТЕМИ УСПІШНИЙ!</b>\n\nБаза даних збережена о 04:00.\n🔗 <a href='{link}'>Завантажити дамп (.sql)</a>"
                )

    except Exception as e:
        logger.error(f"[BACKUP CRITICAL] КРИТИЧНА ПОМИЛКА: {e}")

async def weekly_defect_report():
    """Аналітика браку: відправляється щоп'ятниці о 18:30"""
    logger.info("[АНАЛІТИКА] Запуск щотижневого аналізу браку...")
    with SessionLocal() as db:
        try:
            # Беремо всі зміни за останні 7 днів
            seven_days_ago = date.today() - timedelta(days=7)

            # Рахуємо хороші деталі та брак по кожному працівнику
            stats = db.query(
                Worker.full_name,
                func.sum(case((WorkLog.is_defect == False, WorkLog.amount), else_=0)).label('good'),
                func.sum(case((WorkLog.is_defect == True, WorkLog.amount), else_=0)).label('bad')
            ).join(
                WorkLog, Worker.id == WorkLog.worker_id
            ).join(
                Shift, WorkLog.shift_id == Shift.id
            ).filter(
                Shift.date >= seven_days_ago
            ).group_by(Worker.id).all()

            alerts = []
            for full_name, good, bad in stats:
                good = good or 0
                bad = bad or 0
                total = good + bad

                if total > 0:
                    defect_rate = (bad / total) * 100
                    # Якщо браку більше 5% — додаємо у "чорний список"
                    if defect_rate >= 5.0 and bad > 0:
                        alerts.append(f"⚠️ <b>{full_name}</b>: {defect_rate:.1f}% браку ({bad} шт. зіпсовано)")

            # Якщо є порушники, відправляємо звіт
            if alerts:
                msg = "📉 <b>ЩОТИЖНЕВА АНАЛІТИКА БРАКУ</b>\n\nСпівробітники з найвищим відсотком браку за тиждень:\n\n"
                msg += "\n".join(alerts)
                msg += "\n\n<i>Зверніть увагу на ці показники при нарахуванні премій.</i>"

                # Відправляємо тільки Директору (super_admin)
                admins = db.query(Worker).filter(Worker.system_role == "super_admin", Worker.tg_chat_id.isnot(None)).all()
                chat_ids = {a.tg_chat_id for a in admins}
                await _notify_foremen(chat_ids, msg)

        except Exception as e:
            logger.error(f"[АНАЛІТИКА CRITICAL] Помилка аналізу браку: {e}")

def start_scheduler():
    # 🔥 ОСЬ ВАШ ПЛАНУВАЛЬНИК: тільки 17:30, спам про конфлікти та експорт о 18:00
    scheduler.add_job(draft_reminder_to_foremen, CronTrigger(hour=17, minute=30))
    scheduler.add_job(check_and_spam_conflicts, CronTrigger(minute="*/10"))
    scheduler.add_job(scheduled_daily_export, CronTrigger(hour=17, minute=40))
    scheduler.add_job(cleanup_old_shifts, CronTrigger(hour=3, minute=0))
    scheduler.add_job(catch_up_missed_exports, trigger='date', run_date=datetime.now(KYIV_TZ) + timedelta(seconds=5))
    scheduler.add_job(analyze_stock_and_predict, CronTrigger(hour=8, minute=45))
    scheduler.add_job(auto_backup_database, CronTrigger(hour=4, minute=0))
    scheduler.add_job(weekly_defect_report, CronTrigger(day_of_week='fri', hour=18, minute=30))

    scheduler.start()
    logger.info("[СИСТЕМА] APScheduler успішно запущено. Таймзона: Europe/Kyiv")