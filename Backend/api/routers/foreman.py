import os
import uuid
import httpx
import pandas as pd
import hashlib
from fastapi import APIRouter, Depends, HTTPException, BackgroundTasks, Response, Cookie
from sqlalchemy.orm import Session
from typing import List, Optional, Dict
from pydantic import BaseModel
from datetime import datetime, timedelta, date
from dotenv import load_dotenv
import io

from database.config import get_db
from database.models import Worker, Shift, Attendance, WorkLog, ProductionOrder, TaskType

# Переконайся, що AttendanceUpdate та WorkLogCreate є у файлі schemas.py!
from core.schemas import SyncShiftRequest, AttendanceUpdate, WorkLogCreate

from services.excel_service import _generate_excel_response
from services.gdrive_service import upload_excel_to_drive

load_dotenv()
BOT_TOKEN = os.getenv("AUTH_BOT_TOKEN")
FRONTEND_URL = os.getenv("FRONTEND_URL", "http://localhost:3000")
GDRIVE_FOLDER_ID = os.getenv("GOOGLE_DRIVE_FOLDER_ID")

router = APIRouter(prefix="/api/v1/foreman", tags=["foreman"])

# ==========================================
# 2FA И ЗАЩИТА ОТ СПАМА (In-Memory)
# ==========================================
auth_sessions: Dict[str, dict] = {}
rate_limits: Dict[int, List[datetime]] = {}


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
# ФУНКЦИИ ТЕЛЕГРАМ БОТА ТА ЕКСПОРТУ
# ==========================================

async def send_tg_confirmation(chat_id: str, session_id: str, bot_token: str):
    """Фонова задача для отправки сообщения через Telegram API"""
    if not chat_id:
        return

    safe_url = FRONTEND_URL.replace("localhost", "192.168.0.208")
    confirm_url = f"{safe_url}/foreman-confirm?session={session_id}"
    message = f"🔒 Запит на вхід у панель бригадира!\n\nНатисніть кнопку нижче для підтвердження:"

    reply_markup = {
        "inline_keyboard": [[
            {"text": "✅ Підтвердити вхід", "url": confirm_url}
        ]]
    }

    tg_api_url = f"https://api.telegram.org/bot{bot_token}/sendMessage"
    async with httpx.AsyncClient() as client:
        try:
            await client.post(tg_api_url, json={
                "chat_id": chat_id,
                "text": message,
                "reply_markup": reply_markup
            })
        except Exception as e:
            print(f"[TG ERROR] Помилка відправки: {e}")

def get_shift_df(db: Session, shift_id: int) -> pd.DataFrame:
    """Збирає дані про виробіток за конкретну зміну у pandas DataFrame"""
    logs = db.query(WorkLog, Worker, ProductionOrder) \
        .join(Worker, WorkLog.worker_id == Worker.id) \
        .join(ProductionOrder, WorkLog.order_id == ProductionOrder.id) \
        .filter(WorkLog.shift_id == shift_id).all()

    data = []
    for log, worker, order in logs:
        data.append({
            "Працівник": worker.full_name,
            "Роль": worker.system_role.value if hasattr(worker.system_role, "value") else worker.system_role,
            "Замовлення": order.order_number,
            "Тип роботи": log.task_type.value if hasattr(log.task_type, "value") else log.task_type,
            "Кількість (шт)": log.amount
        })

    return pd.DataFrame(data)


async def send_excel_report(chat_id: str, shift_id: int, bot_token: str, db: Session):
    """Фонова задача для генерації, збереження на Google Drive та відправки в TG"""
    if not chat_id:
        return

    try:
        df = get_shift_df(db, shift_id)

        if df.empty:
            print(f"[TG EXCEL] Зміна #{shift_id} порожня, немає даних для Excel")
            tg_api_url = f"https://api.telegram.org/bot{bot_token}/sendMessage"
            async with httpx.AsyncClient() as client:
                await client.post(tg_api_url,
                                  json={"chat_id": chat_id, "text": f"✅ Зміну #{shift_id} закрито. Виробітку немає."})
            return

        # Генеруємо файл у пам'яті
        today_str = date.today().strftime("%d_%m_%Y")
        file_name_without_ext = f"Звіт_{today_str}"
        output_buffer, file_name = _generate_excel_response(df, file_name_without_ext)

        # ☁️ ЕТАП 4: ЗАВАНТАЖЕННЯ НА GOOGLE DRIVE
        drive_link = None
        if GDRIVE_FOLDER_ID:
            print("[GDRIVE] Починаю завантаження на Google Диск...")
            # Робимо копію буфера для Диска, щоб Телеграм теж зміг його прочитати
            drive_buffer = io.BytesIO(output_buffer.getvalue())
            drive_link = upload_excel_to_drive(drive_buffer, file_name, GDRIVE_FOLDER_ID)

        # Формуємо красивий підпис з посиланням
        caption = f"📊 Звіт за зміну #{shift_id} успішно збережено!"
        if drive_link:
            caption += f"\n\n📁 <b>Збережено на Google Диск:</b>\n<a href='{drive_link}'>Відкрити таблицю</a>"

        # Відправляємо документ у Telegram
        tg_api_url = f"https://api.telegram.org/bot{bot_token}/sendDocument"

        async with httpx.AsyncClient() as client:
            response = await client.post(
                tg_api_url,
                data={"chat_id": chat_id, "caption": caption, "parse_mode": "HTML"},
                files={"document": (file_name, output_buffer.getvalue(),
                                    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")}
            )

            if response.status_code == 200:
                print(f"[TG EXCEL] Звіт успішно відправлено у чат {chat_id}")
            else:
                print(f"[TG EXCEL ERROR] Помилка API Telegram: {response.text}")

    except Exception as e:
        print(f"[TG EXCEL CRITICAL ERROR] Не вдалося згенерувати/відправити звіт: {e}")

# ==========================================
# ЭНДПОИНТЫ АВТОРИЗАЦИИ (2FA)
# ==========================================

@router.post("/request-auth")
async def request_foreman_auth(payload: AuthRequest, background_tasks: BackgroundTasks, db: Session = Depends(get_db)):
    foreman = db.query(Worker).filter(Worker.unique_code == payload.foreman_code).first()
    if not foreman:
        raise HTTPException(status_code=404, detail="Невірний табельний номер")

    if foreman.system_role not in ["sub_admin", "super_admin"]:
        raise HTTPException(status_code=403, detail="Доступ заборонено: потрібні права адміністратора")

    hashed_input_pin = hashlib.sha256(payload.pin_code.encode()).hexdigest()
    if foreman.pin_code != hashed_input_pin and foreman.pin_code != payload.pin_code:
        raise HTTPException(status_code=403, detail="Невірний PIN-код")

    if not foreman.tg_chat_id:
        raise HTTPException(status_code=403, detail="Telegram не прив'язано! Зайдіть у бота та відправте /start ВАШ_КОД")

    now = datetime.now()
    if foreman.id in rate_limits:
        rate_limits[foreman.id] = [t for t in rate_limits[foreman.id] if now - t < timedelta(minutes=30)]
    else:
        rate_limits[foreman.id] = []

    if len(rate_limits[foreman.id]) >= 5:
        raise HTTPException(status_code=429, detail="Забагато спроб! Зачекайте 30 хвилин.")

    rate_limits[foreman.id].append(now)

    session_id = str(uuid.uuid4())
    auth_sessions[session_id] = {"foreman_id": foreman.id, "status": "pending"}

    background_tasks.add_task(send_tg_confirmation, foreman.tg_chat_id, session_id, BOT_TOKEN)

    return {"status": "pending", "session_id": session_id}

@router.get("/auth-status/{session_id}")
def check_auth_status(session_id: str, response: Response, db: Session = Depends(get_db)):
    session = auth_sessions.get(session_id)
    if not session:
        raise HTTPException(status_code=404, detail="Сесія закінчилась або не знайдена")

    if session["status"] == "approved":
        foreman_id = session["foreman_id"]
        foreman = db.query(Worker).filter(Worker.id == foreman_id).first()
        if foreman:
            response.set_cookie(
                key="worker_code",
                value=foreman.unique_code,
                httponly=True,
                secure=False,
                samesite="lax",
                max_age=21 * 24 * 60 * 60
            )

    return {"status": session["status"]}

@router.get("/check-session")
def check_session(worker_code: Optional[str] = Cookie(None), db: Session = Depends(get_db)):
    if not worker_code:
        return {"status": "error", "detail": "Немає збереженої сесії"}

    worker = db.query(Worker).filter(Worker.unique_code == worker_code).first()
    if not worker or worker.system_role not in ["sub_admin", "super_admin"]:
        return {"status": "error", "detail": "Сесія недійсна або немає прав"}

    return {
        "status": "success",
        "worker_id": worker.unique_code,
        "role": worker.system_role
    }

@router.post("/confirm-auth/{session_id}")
def confirm_foreman_auth(session_id: str):
    if session_id in auth_sessions:
        auth_sessions[session_id]["status"] = "approved"
        return {"status": "success"}
    raise HTTPException(status_code=404, detail="Сесія не знайдена")

@router.get("/workers", response_model=List[WorkerResponse])
def get_foreman_workers(db: Session = Depends(get_db)):
    return db.query(Worker).all()

@router.get("/orders/active", response_model=List[OrderResponse])
def get_active_orders(db: Session = Depends(get_db)):
    return db.query(ProductionOrder).filter(ProductionOrder.status == "active").all()

# =======================================================
# ОБЛАЧНАЯ ЧЕРНОВИК СМЕНЫ (STAGE 2)
# =======================================================

@router.get("/shift/current")
def get_current_shift(worker_code: Optional[str] = Cookie(None), db: Session = Depends(get_db)):
    """Отримує або створює чернетку зміни на сьогодні ДЛЯ ЦЬОГО БРИГАДИРА"""
    foreman = db.query(Worker).filter(Worker.unique_code == worker_code).first()
    if not foreman:
        raise HTTPException(status_code=403, detail="Не авторизовано")

    today = date.today()

    # 1. Шукаємо існуючу зміну на сьогодні САМЕ ДЛЯ ЦЬОГО БРИГАДИРА
    shift = db.query(Shift).filter(Shift.date == today, Shift.foreman_id == foreman.id).first()

    # 2. Якщо зміни ще немає - СТВОРЮЄМО ЧЕРНЕТКУ (Draft)
    if not shift:
        shift = Shift(date=today, foreman_id=foreman.id, status="draft")
        db.add(shift)
        db.flush()

        # 🔥 ФІКС 1: Беремо ВСІХ робітників, крім керівництва
        all_workers = db.query(Worker).filter(Worker.system_role.notin_(['super_admin', 'sub_admin'])).all()
        for w in all_workers:
            db.add(Attendance(shift_id=shift.id, worker_id=w.id, is_present=True, hours=8))

        db.commit()
        db.refresh(shift)

    # 3. Збираємо дані для віддачі на фронтенд
    attendances = db.query(Attendance).filter(Attendance.shift_id == shift.id).all()
    work_logs = db.query(WorkLog).filter(WorkLog.shift_id == shift.id).all()

    return {
        "status": "success",
        "shift_id": shift.id,
        "shift_status": shift.status, # "draft" або "closed"
        "attendances": [{"id": a.id, "worker_id": a.worker_id, "is_present": a.is_present, "hours": a.hours} for a in attendances],
        "work_logs": [{"id": l.id, "worker_id": l.worker_id, "order_id": l.order_id, "task_type": l.task_type.value if hasattr(l.task_type, "value") else l.task_type, "amount": l.amount} for l in work_logs]
    }

@router.put("/shift/{shift_id}/attendance/{worker_id}")
def update_attendance(shift_id: int, worker_id: int, data: AttendanceUpdate, db: Session = Depends(get_db)):
    """Миттєве оновлення явки в базі"""
    att = db.query(Attendance).filter(Attendance.shift_id == shift_id, Attendance.worker_id == worker_id).first()

    # 🔥 ФІКС 2 (UPSERT): Якщо цього робітника не було в БД - СТВОРЮЄМО ЙОГО!
    if not att:
        att = Attendance(shift_id=shift_id, worker_id=worker_id, is_present=data.is_present, hours=data.hours)
        db.add(att)
    else:
        att.is_present = data.is_present
        att.hours = data.hours

    db.commit()
    return {"status": "success"}

@router.post("/shift/{shift_id}/log")
def add_work_log(shift_id: int, data: WorkLogCreate, db: Session = Depends(get_db)):
    """Миттєве додавання виробітку в базу"""
    new_log = WorkLog(
        shift_id=shift_id,
        worker_id=data.worker_id,
        order_id=data.order_id,
        task_type=TaskType(data.task_type),
        amount=data.amount
    )
    db.add(new_log)
    db.commit()
    db.refresh(new_log)
    return {"status": "success", "log_id": new_log.id}

@router.delete("/shift/log/{log_id}")
def delete_work_log(log_id: int, db: Session = Depends(get_db)):
    """Миттєве видалення виробітку з бази"""
    log = db.query(WorkLog).filter(WorkLog.id == log_id).first()
    if log:
        db.delete(log)
        db.commit()
    return {"status": "success"}

@router.post("/shift/{shift_id}/close")
def close_shift(shift_id: int, background_tasks: BackgroundTasks, db: Session = Depends(get_db)):
    """Закриває зміну і відправляє звіт у Telegram"""
    shift = db.query(Shift).filter(Shift.id == shift_id).first()
    if not shift:
        raise HTTPException(status_code=404, detail="Зміну не знайдено")

    shift.status = "closed"
    db.commit()

    foreman = db.query(Worker).filter(Worker.id == shift.foreman_id).first()
    if foreman and foreman.tg_chat_id:
        background_tasks.add_task(send_excel_report, foreman.tg_chat_id, shift.id, BOT_TOKEN, db)

    return {"status": "success", "message": "Зміну закрито, звіт відправлено"}

# СТАРИЙ СИНХРОНІЗАТОР (залишаємо для зворотної сумісності фронтенду)
@router.post("/sync-shift")
def sync_shift_data(payload: SyncShiftRequest, background_tasks: BackgroundTasks, db: Session = Depends(get_db)):
    foreman = db.query(Worker).filter(Worker.unique_code == payload.foreman_code).first()
    if not foreman:
        raise HTTPException(status_code=404, detail="Бригадир не знайдений")

    try:
        new_shift = Shift(date=payload.shift_date, foreman_id=foreman.id, status="closed")
        db.add(new_shift)
        db.flush()

        for att in payload.attendances:
            db.add(Attendance(
                shift_id=new_shift.id,
                worker_id=att.worker_id,
                is_present=att.is_present,
                hours=att.hours
            ))

        for log in payload.work_logs:
            db.add(WorkLog(
                shift_id=new_shift.id,
                worker_id=log.worker_id,
                order_id=log.order_id,
                task_type=TaskType(log.task_type),
                amount=log.amount
            ))

        db.commit()

        if foreman.tg_chat_id:
            background_tasks.add_task(send_excel_report, foreman.tg_chat_id, new_shift.id, BOT_TOKEN, db)

        return {"status": "success", "message": "Дані зміни успішно синхронізовані", "shift_id": new_shift.id}

    except ValueError as ve:
        db.rollback()
        raise HTTPException(status_code=400, detail="Помилка данных: невідомий тип роботи. Оновіть сторінку.")
    except Exception as e:
        db.rollback()
        raise HTTPException(status_code=500, detail=f"Помилка синхронізації: {str(e)}")