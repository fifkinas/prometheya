import os
import uuid
import httpx
import pandas as pd
import hashlib
import io
import asyncio
from fastapi import APIRouter, Depends, HTTPException, BackgroundTasks, Response, Cookie
from sqlalchemy.orm import Session
from sqlalchemy import or_
from typing import List, Optional, Dict
from pydantic import BaseModel
from datetime import datetime, timedelta, date
from dotenv import load_dotenv

from database.config import get_db
from database.models import Worker, Shift, Attendance, WorkLog, ProductionOrder, TaskType
from core.schemas import AttendanceUpdate, WorkLogCreate
from services.excel_service import _generate_excel_response
from services.gdrive_service import upload_excel_to_drive

from zoneinfo import ZoneInfo

class ComplainRequest(BaseModel):
    text: str

KYIV_TZ = ZoneInfo("Europe/Kyiv")

load_dotenv()
BOT_TOKEN = os.getenv("AUTH_BOT_TOKEN")
FRONTEND_URL = os.getenv("FRONTEND_URL", "http://localhost:3000")
GDRIVE_FOLDER_ID = os.getenv("GOOGLE_DRIVE_FOLDER_ID")

router = APIRouter(prefix="/api/v1/foreman", tags=["foreman"])

# Словники для сесій та анти-спаму
auth_sessions: Dict[str, dict] = {}
rate_limits: Dict[int, List[datetime]] = {}

# Словники для захисту від злому (блокування після 3 невірних PIN)
failed_attempts: Dict[int, int] = {}
lockouts: Dict[int, datetime] = {}

class AuthRequest(BaseModel):
    foreman_code: str
    pin_code: str

class WorkerResponse(BaseModel):
    id: int
    full_name: str
    system_role: str
    specialization: Optional[str] = None
    model_config = {"from_attributes": True}

class OrderResponse(BaseModel):
    id: int
    order_number: str
    description: Optional[str] = None
    model_config = {"from_attributes": True}

# ==========================================
# ТЕЛЕГРАМ-СЕРВІСИ (БЕЗПЕКА ТА ЗВІТИ)
# ==========================================

async def send_tg_alert(chat_id: str, bot_token: str):
    """Сповіщення про спробу підбору PIN-коду на планшеті"""
    if not chat_id: return
    message = "⚠️ <b>КРИТИЧНА УВАГА!</b>\n\nХтось щойно тричі ввів невірний PIN-код для вашого акаунту на планшеті!\n\nВхід тимчасово <b>заблоковано на 15 хвилин</b>. <i>Якщо це були не ви, повідомте адміністратора!</i>"
    tg_api_url = f"https://api.telegram.org/bot{bot_token}/sendMessage"
    async with httpx.AsyncClient() as client:
        try: await client.post(tg_api_url, json={"chat_id": chat_id, "text": message, "parse_mode": "HTML"})
        except Exception as e: print(f"[TG ERROR] Помилка відправки тривоги: {e}")

async def send_tg_confirmation(chat_id: str, session_id: str, bot_token: str):
    """Надсилання кнопки 2FA-підтвердження"""
    if not chat_id: return
    safe_url = FRONTEND_URL.replace("localhost", "192.168.0.208")
    confirm_url = f"{safe_url}/foreman-confirm?session={session_id}"
    message = "🔒 Запит на вхід у панель бригадира!\n\nНатисніть кнопку нижче для підтвердження:"
    reply_markup = {"inline_keyboard": [[{"text": "✅ Підтвердити вхід", "url": confirm_url}]]}
    tg_api_url = f"https://api.telegram.org/bot{bot_token}/sendMessage"
    async with httpx.AsyncClient() as client:
        try: await client.post(tg_api_url, json={"chat_id": chat_id, "text": message, "reply_markup": reply_markup})
        except Exception as e: print(f"[TG ERROR] Помилка відправки 2FA: {e}")

async def send_excel_report(chat_id: str, shift_id: int, bot_token: str, db: Session) -> dict:
    """Генерація та відправка Excel-звіту бригадиру та на Google Drive"""
    try:
        df = get_shift_df(db, shift_id)
        if df.empty: return {"status": "empty"}

        today_str = date.today().strftime("%d_%m_%Y")
        output_buffer, file_name = _generate_excel_response(df, f"Звіт_{today_str}")

        drive_link = None
        if GDRIVE_FOLDER_ID:
            drive_buffer = io.BytesIO(output_buffer.getvalue())
            drive_link = await asyncio.to_thread(upload_excel_to_drive, drive_buffer, file_name, GDRIVE_FOLDER_ID)
            if not drive_link: return {"error": "Не вдалося зберегти на Google Диск."}

        caption = f"📊 Звіт за зміну #{shift_id} успішно збережено!"
        if drive_link: caption += f"\n\n📁 <b>Збережено на Google Диск:</b>\n<a href='{drive_link}'>Відкрити таблицю</a>"

        tg_api_url = f"https://api.telegram.org/bot{bot_token}/sendDocument"
        async with httpx.AsyncClient() as client:
            resp = await client.post(
                tg_api_url, data={"chat_id": chat_id, "caption": caption, "parse_mode": "HTML"},
                files={"document": (file_name, output_buffer.getvalue(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")}
            )
            if resp.status_code != 200: return {"error": f"Помилка відправки в Telegram: {resp.text}"}
        return {"status": "success", "drive_link": drive_link}
    except Exception as e:
        return {"error": f"Критична помилка: {str(e)}"}


# ==========================================
# ДОПОМІЖНІ ФУНКЦІЇ БІЗНЕС-ЛОГІКИ
# ==========================================

def get_shift_df(db: Session, shift_id: int) -> pd.DataFrame:
    """Вивантаження даних зміни для Excel"""
    logs = db.query(WorkLog, Worker, ProductionOrder) \
        .join(Worker, WorkLog.worker_id == Worker.id) \
        .join(ProductionOrder, WorkLog.order_id == ProductionOrder.id) \
        .filter(WorkLog.shift_id == shift_id).all()
    data = [{
        "Працівник": worker.full_name,
        "Роль": worker.system_role.value if hasattr(worker.system_role, "value") else worker.system_role,
        "Замовлення": order.order_number,
        "Тип роботи": log.task_type.value if hasattr(log.task_type, "value") else log.task_type,
        "Кількість (шт)": log.amount
    } for log, worker, order in logs]
    return pd.DataFrame(data)

def get_worker_default_attendance(db: Session, worker_id: int) -> bool:
    """Якщо працівник був відсутній 2 останні дні підряд — ставимо відсутність за замовчуванням"""
    try:
        recent_atts = db.query(Attendance.is_present).join(
            Shift, Attendance.shift_id == Shift.id
        ).filter(
            Attendance.worker_id == worker_id,
            Shift.date < date.today()
        ).order_by(Shift.date.desc()).limit(2).all()

        if len(recent_atts) == 2 and not recent_atts[0][0] and not recent_atts[1][0]:
            return False
        return True
    except Exception:
        return True

def get_allowed_workers(db: Session, foreman: Worker) -> List[Worker]:
    base_query = db.query(Worker).filter(Worker.system_role != 'super_admin')
    spec = (foreman.specialization or "").lower()

    if "старший пайщик" in spec:
        return base_query.filter(or_(Worker.specialization == "solderer", Worker.specialization == "Пайщик")).all()
    if "старший сварщик" in spec:
        return base_query.filter(or_(Worker.specialization == "welder", Worker.specialization == "Сварщик")).all()

    # Керівник зміни, Груп лідер, Директор або звичайний адмін бачать усіх
    return base_query.all()

# ==========================================
# МАРШРУТИ (ENDPOINTS)
# ==========================================

@router.post("/request-auth")
async def request_foreman_auth(payload: AuthRequest, background_tasks: BackgroundTasks, db: Session = Depends(get_db)):
    foreman = db.query(Worker).filter(Worker.unique_code == payload.foreman_code).first()
    if not foreman: raise HTTPException(status_code=404, detail="Невірний номер")
    if foreman.system_role not in ["sub_admin", "super_admin"]: raise HTTPException(status_code=403, detail="Доступ заборонено")
    if not foreman.tg_chat_id: raise HTTPException(status_code=403, detail="Telegram не прив'язано!")

    # Анти-брутфорс: Перевірка на блокування
    if foreman.id in lockouts:
        if datetime.now() < lockouts[foreman.id]:
            raise HTTPException(status_code=403, detail="Акаунт заблоковано на 15 хвилин через підбір пароля!")
        else:
            del lockouts[foreman.id]
            failed_attempts[foreman.id] = 0

    # Анти-спам: Захист від постійних запитів
    now = datetime.now()
    rate_limits.setdefault(foreman.id, [])
    rate_limits[foreman.id] = [t for t in rate_limits[foreman.id] if now - t < timedelta(minutes=30)]
    if len(rate_limits[foreman.id]) >= 5: raise HTTPException(status_code=429, detail="Забагато спроб! Зачекайте.")
    rate_limits[foreman.id].append(now)

    hashed_input_pin = hashlib.sha256(payload.pin_code.encode()).hexdigest()

    # Перевірка PIN-коду
    if foreman.pin_code != hashed_input_pin and foreman.pin_code != payload.pin_code:
        failed_attempts.setdefault(foreman.id, 0)
        failed_attempts[foreman.id] += 1
        if failed_attempts[foreman.id] >= 3:
            lockouts[foreman.id] = datetime.now() + timedelta(minutes=15)
            background_tasks.add_task(send_tg_alert, foreman.tg_chat_id, BOT_TOKEN)
            raise HTTPException(status_code=403, detail="Акаунт заблоковано на 15 хвилин!")
        raise HTTPException(status_code=403, detail=f"Невірний PIN-код! Залишилось спроб: {3 - failed_attempts[foreman.id]}")

    # Успішний ввід — скидаємо помилки
    failed_attempts[foreman.id] = 0

    session_id = str(uuid.uuid4())
    auth_sessions[session_id] = {"foreman_id": foreman.id, "status": "pending"}
    background_tasks.add_task(send_tg_confirmation, foreman.tg_chat_id, session_id, BOT_TOKEN)
    return {"status": "pending", "session_id": session_id}

@router.get("/auth-status/{session_id}")
def check_auth_status(session_id: str, response: Response, db: Session = Depends(get_db)):
    session = auth_sessions.get(session_id)
    if not session: raise HTTPException(status_code=404, detail="Сесія закінчилась")
    if session["status"] == "approved":
        foreman = db.query(Worker).filter(Worker.id == session["foreman_id"]).first()
        if foreman: response.set_cookie(key="worker_code", value=foreman.unique_code, httponly=True, secure=False, samesite="lax", max_age=21 * 24 * 60 * 60)
    return {"status": session["status"]}

@router.get("/check-session")
def check_session(worker_code: Optional[str] = Cookie(None), db: Session = Depends(get_db)):
    if not worker_code: return {"status": "error"}
    worker = db.query(Worker).filter(Worker.unique_code == worker_code).first()
    if not worker or worker.system_role not in ["sub_admin", "super_admin"]: return {"status": "error"}
    return {"status": "success", "worker_id": worker.unique_code, "role": worker.system_role}

@router.post("/confirm-auth/{session_id}")
def confirm_foreman_auth(session_id: str):
    if session_id in auth_sessions:
        auth_sessions[session_id]["status"] = "approved"
        return {"status": "success"}
    raise HTTPException(status_code=404, detail="Сесія не знайдена")

@router.get("/workers", response_model=List[WorkerResponse])
def get_foreman_workers(worker_code: Optional[str] = Cookie(None), db: Session = Depends(get_db)):
    if not worker_code: return []
    foreman = db.query(Worker).filter(Worker.unique_code == worker_code).first()
    if not foreman: return []
    return get_allowed_workers(db, foreman)

@router.get("/orders/active", response_model=List[OrderResponse])
def get_active_orders(db: Session = Depends(get_db)):
    return db.query(ProductionOrder).filter(ProductionOrder.status == "active").all()

@router.get("/shift/current")
def get_current_shift(worker_code: Optional[str] = Cookie(None), db: Session = Depends(get_db)):
    foreman = db.query(Worker).filter(Worker.unique_code == worker_code).first()
    if not foreman: raise HTTPException(status_code=403, detail="Не авторизовано")

    today = date.today()
    allowed_workers = get_allowed_workers(db, foreman)

    try:
        shift = db.query(Shift).filter(Shift.date == today, Shift.foreman_id == foreman.id).first()
        if not shift:
            # Створюємо нову зміну (чернетку)
            shift = Shift(date=today, foreman_id=foreman.id, status="draft")
            db.add(shift)
            db.flush()
            # Додаємо явку ТІЛЬКИ для дозволених робітників
            for w in allowed_workers:
                is_pres = get_worker_default_attendance(db, w.id)
                db.add(Attendance(shift_id=shift.id, worker_id=w.id, is_present=is_pres, hours=8 if is_pres else 1))
            db.commit()
            db.refresh(shift)
        else:
            # Якщо зміна є, перевіряємо, чи не з'явилися нові робітники
            existing_atts = db.query(Attendance.worker_id).filter(Attendance.shift_id == shift.id).all()
            existing_ids = {a[0] for a in existing_atts}
            missing_workers = [w for w in allowed_workers if w.id not in existing_ids]

            if missing_workers:
                for w in missing_workers:
                    is_pres = get_worker_default_attendance(db, w.id)
                    db.add(Attendance(shift_id=shift.id, worker_id=w.id, is_present=is_pres, hours=8 if is_pres else 1))
                db.commit()
    except Exception:
        db.rollback()
        raise HTTPException(status_code=500, detail="КРИТИЧНА ПОМИЛКА БАЗИ ДАНИХ")

    attendances = db.query(Attendance).filter(Attendance.shift_id == shift.id).all()
    work_logs = db.query(WorkLog).filter(WorkLog.shift_id == shift.id).all()

    return {
        "status": "success", "shift_id": shift.id, "shift_status": shift.status,
        "attendances": [{"id": a.id, "worker_id": a.worker_id, "is_present": a.is_present, "hours": a.hours} for a in attendances],
        "work_logs": [{"id": l.id, "worker_id": l.worker_id, "order_id": l.order_id, "task_type": l.task_type.value if hasattr(l.task_type, "value") else l.task_type, "amount": l.amount} for l in work_logs]
    }

@router.put("/shift/{shift_id}/attendance/{worker_id}")
def update_attendance(shift_id: int, worker_id: int, data: AttendanceUpdate, db: Session = Depends(get_db)):
    att = db.query(Attendance).filter(Attendance.shift_id == shift_id, Attendance.worker_id == worker_id).first()
    if not att: db.add(Attendance(shift_id=shift_id, worker_id=worker_id, is_present=data.is_present, hours=data.hours))
    else: att.is_present, att.hours = data.is_present, data.hours
    db.commit()
    return {"status": "success"}

@router.post("/shift/{shift_id}/log")
def add_work_log(shift_id: int, data: WorkLogCreate, db: Session = Depends(get_db)):
    new_log = WorkLog(shift_id=shift_id, worker_id=data.worker_id, order_id=data.order_id, task_type=TaskType(data.task_type), amount=data.amount)
    db.add(new_log)
    db.commit()
    db.refresh(new_log)
    return {"status": "success", "log_id": new_log.id}

@router.delete("/shift/log/{log_id}")
def delete_work_log(log_id: int, db: Session = Depends(get_db)):
    log = db.query(WorkLog).filter(WorkLog.id == log_id).first()
    if log:
        db.delete(log)
        db.commit()
    return {"status": "success"}

@router.post("/shift/{shift_id}/close")
async def close_shift(shift_id: int, background_tasks: BackgroundTasks, db: Session = Depends(get_db)):
    shift = db.query(Shift).filter(Shift.id == shift_id).first()
    if not shift: raise HTTPException(status_code=404, detail="Зміну не знайдено")

    # 1. Закриваємо зміну та фіксуємо точний час
    shift.status = "closed"
    shift.submitted_at = datetime.now(KYIV_TZ)
    db.commit()

    foreman = db.query(Worker).filter(Worker.id == shift.foreman_id).first()

    # 2. Шукаємо всіх ІНШИХ бригадирів (щоб не відправляти повідомлення самому собі)
    other_sub_admins = db.query(Worker).filter(
        Worker.system_role == "sub_admin",
        Worker.id != foreman.id,
        Worker.tg_chat_id.isnot(None)
    ).all()

    # 3. Розсилка в Telegram
    if other_sub_admins and foreman:
        safe_url = FRONTEND_URL.replace("localhost", "192.168.0.208")
        # Унікальне посилання на звіт (ми зробимо цю сторінку на фронті далі)
        report_link = f"{safe_url}/read-only-shift/{shift.id}"
        time_str = shift.submitted_at.strftime("%H:%M")

        message = (
            f"📝 <b>Бригадир {foreman.full_name} щойно здав звіт!</b> (о {time_str})\n\n"
            f"Переглянути його відмітки в режимі читання можна за посиланням нижче:"
        )
        reply_markup = {"inline_keyboard": [[{"text": "👀 Переглянути звіт", "url": report_link}]]}

        tg_api_url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage"

        # Асинхронна функція для масової розсилки
        async def notify_admins():
            async with httpx.AsyncClient() as client:
                for admin in other_sub_admins:
                    try:
                        await client.post(tg_api_url, json={"chat_id": admin.tg_chat_id, "text": message, "parse_mode": "HTML", "reply_markup": reply_markup})
                    except Exception as e:
                        print(f"Помилка відправки бригадиру {admin.full_name}: {e}")

        # Запускаємо розсилку у фоні, щоб фронтенд не чекав
        background_tasks.add_task(notify_admins)

    return {"status": "success"}

@router.get("/shift/{shift_id}/readonly")
def get_readonly_shift(shift_id: int, db: Session = Depends(get_db)):
    shift = db.query(Shift).filter(Shift.id == shift_id).first()
    if not shift:
        raise HTTPException(status_code=404, detail="Зміна не знайдена")

    foreman = db.query(Worker).filter(Worker.id == shift.foreman_id).first()

    attendances = db.query(Attendance).filter(Attendance.shift_id == shift.id).all()
    work_logs = db.query(WorkLog).filter(WorkLog.shift_id == shift.id).all()

    # Собираем данные работников для красивого отображения (чтобы не отдавать голые ID)
    worker_ids = {a.worker_id for a in attendances} | {wl.worker_id for wl in work_logs}
    workers = db.query(Worker).filter(Worker.id.in_(worker_ids)).all()
    worker_map = {w.id: {"name": w.full_name, "role": w.specialization or w.system_role} for w in workers}

    # Собираем номера заказов
    order_ids = {wl.order_id for wl in work_logs}
    orders = db.query(ProductionOrder).filter(ProductionOrder.id.in_(order_ids)).all()
    order_map = {o.id: o.order_number for o in orders}

    return {
        "status": "success",
        "foreman_name": foreman.full_name if foreman else "Невідомо",
        "submitted_at": shift.submitted_at.isoformat() if shift.submitted_at else None,
        "attendances": [
            {
                "worker_name": worker_map.get(a.worker_id, {}).get("name", "Невідомо"),
                "role": worker_map.get(a.worker_id, {}).get("role", ""),
                "is_present": a.is_present,
                "hours": a.hours
            } for a in attendances
        ],
        "work_logs": [
            {
                "worker_name": worker_map.get(wl.worker_id, {}).get("name", "Невідомо"),
                "order_number": order_map.get(wl.order_id, "Невідомо"),
                "task_type": wl.task_type.value if hasattr(wl.task_type, "value") else wl.task_type,
                "amount": wl.amount
            } for wl in work_logs
        ]
    }

@router.post("/shift/{shift_id}/complain")
async def submit_complaint(
        shift_id: int,
        payload: ComplainRequest,
        background_tasks: BackgroundTasks,
        worker_code: Optional[str] = Cookie(None),
        db: Session = Depends(get_db)
):
    # 1. Шукаємо того, ХТО скаржиться (ініціатор)
    if not worker_code:
        raise HTTPException(status_code=403, detail="Ви не авторизовані")
    complainer = db.query(Worker).filter(Worker.unique_code == worker_code).first()
    if not complainer:
        raise HTTPException(status_code=403, detail="Ініціатора не знайдено")

    # 2. Шукаємо звіт і його АВТОРА
    shift = db.query(Shift).filter(Shift.id == shift_id).first()
    if not shift:
        raise HTTPException(status_code=404, detail="Зміну не знайдено")

    author = db.query(Worker).filter(Worker.id == shift.foreman_id).first()
    if not author or not author.tg_chat_id:
        raise HTTPException(status_code=400, detail="Автор звіту не має прив'язки до Telegram")

    # 3. Відправка грізного повідомлення АВТОРУ в Telegram
    async def send_complaint_to_tg():
        message = (
            f"⚠️ <b>СКАРГА НА ВАШ ЗВІТ!</b>\n\n"
            f"Бригадир <b>{complainer.full_name}</b> знайшов розбіжності у вашому звіті №{shift.id}.\n\n"
            f"💬 <b>Причина:</b>\n<i>{payload.text}</i>\n\n"
            f"Натисніть кнопку нижче, щоб подати апеляцію."
        )
        # Кнопка для старту апеляції в боті
        reply_markup = {
            "inline_keyboard": [[{"text": "✍️ Подати апеляцію", "url": f"https://t.me/prometeya_auth_Bot?start=appeal_{shift.id}"}]]
        }
        tg_api_url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage"

        async with httpx.AsyncClient() as client:
            try:
                await client.post(tg_api_url, json={"chat_id": author.tg_chat_id, "text": message, "parse_mode": "HTML", "reply_markup": reply_markup})
            except Exception as e:
                print(f"Помилка відправки скарги: {e}")

    background_tasks.add_task(send_complaint_to_tg)
    return {"status": "success"}