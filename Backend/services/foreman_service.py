import uuid
import hashlib
import traceback
from datetime import datetime, timedelta, date
from zoneinfo import ZoneInfo
from sqlalchemy.orm import Session
from fastapi import HTTPException
from typing import List, Dict, Optional

from database.models import Worker, Shift, Attendance, WorkLog, ProductionOrder
from services.telegram_service import send_tg_alert, send_tg_confirmation, notify_admins_about_shift, send_complaint_to_tg
from core.logger import logger

KYIV_TZ = ZoneInfo("Europe/Kyiv")

# ==========================================
# IN-MEMORY СХОВИЩА (Сесії та Анти-спам)
# ==========================================
auth_sessions: Dict[str, dict] = {}
rate_limits: Dict[int, List[datetime]] = {}
failed_attempts: Dict[int, int] = {}
lockouts: Dict[int, datetime] = {}


# ==========================================
# ДОПОМІЖНІ ФУНКЦІЇ
# ==========================================
def get_allowed_workers(db: Session, foreman: Worker) -> List[Worker]:
    """
    Ізоляція бригад: Старший пайщик бачить тільки пайщиків, Старший сварщик - тільки сварщиків.
    Керівництво (sub_admin, super_admin) бачить усіх.
    """
    base_query = db.query(Worker).filter(Worker.system_role != 'super_admin')

    spec = foreman.specialization
    if spec == "senior_welder":
        return base_query.filter(Worker.specialization == "welder").all()
    if spec == "senior_solderer":
        return base_query.filter(Worker.specialization == "solderer").all()

    return base_query.all()


def get_worker_default_attendance(db: Session, worker_id: int) -> bool:
    """Визначає, чи був працівник присутній останні 2 зміни. Якщо ні — ставимо 'Відсутній' за замовчуванням."""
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
    except Exception as e:
        logger.error(f"Помилка визначення дефолтної явки для {worker_id}: {e}")
        return True


# ==========================================
# АВТОРИЗАЦІЯ БРИГАДИРА
# ==========================================
def process_auth_request(foreman_code: str, pin_code: str, db: Session, background_tasks) -> str:
    foreman = db.query(Worker).filter(Worker.unique_code == foreman_code).first()
    if not foreman:
        raise HTTPException(status_code=404, detail="Невірний номер")

    if foreman.system_role not in ["sub_admin", "super_admin"]:
        raise HTTPException(status_code=403, detail="Доступ заборонено. Тільки для керівництва.")

    if not foreman.tg_chat_id:
        raise HTTPException(status_code=403, detail="Telegram не прив'язано!")

    # Перевірка на блокування (Анти-брутфорс)
    if foreman.id in lockouts:
        if datetime.now() < lockouts[foreman.id]:
            raise HTTPException(status_code=403, detail="Акаунт заблоковано на 15 хвилин через підбір пароля!")
        del lockouts[foreman.id]
        failed_attempts[foreman.id] = 0

    # Анти-спам запитів (не більше 5 за 30 хвилин)
    now = datetime.now()
    rate_limits.setdefault(foreman.id, [])
    rate_limits[foreman.id] = [t for t in rate_limits[foreman.id] if now - t < timedelta(minutes=30)]

    if len(rate_limits[foreman.id]) >= 5:
        raise HTTPException(status_code=429, detail="Забагато спроб! Зачекайте.")
    rate_limits[foreman.id].append(now)

    # Перевірка PIN-коду
    hashed_input_pin = hashlib.sha256(pin_code.encode()).hexdigest()
    if foreman.pin_code not in (hashed_input_pin, pin_code):
        failed_attempts[foreman.id] = failed_attempts.get(foreman.id, 0) + 1

        if failed_attempts[foreman.id] >= 3:
            lockouts[foreman.id] = datetime.now() + timedelta(minutes=15)
            background_tasks.add_task(send_tg_alert, foreman.tg_chat_id)
            raise HTTPException(status_code=403, detail="Акаунт заблоковано на 15 хвилин!")

        raise HTTPException(status_code=403, detail=f"Невірний PIN-код! Залишилось спроб: {3 - failed_attempts[foreman.id]}")

    failed_attempts[foreman.id] = 0
    session_id = str(uuid.uuid4())
    auth_sessions[session_id] = {"foreman_id": foreman.id, "status": "pending"}

    background_tasks.add_task(send_tg_confirmation, foreman.tg_chat_id, session_id)
    return session_id


def check_auth_session_status(session_id: str, db: Session) -> tuple[str, Optional[Worker]]:
    session = auth_sessions.get(session_id)
    if not session:
        raise HTTPException(status_code=404, detail="Сесія закінчилась")

    worker = None
    if session["status"] == "approved":
        worker = db.query(Worker).filter(Worker.id == session["foreman_id"]).first()

    return session["status"], worker


def confirm_session(session_id: str):
    if session_id not in auth_sessions:
        raise HTTPException(status_code=404, detail="Сесія не знайдена")
    auth_sessions[session_id]["status"] = "approved"
    return True


# ==========================================
# УПРАВЛІННЯ ЗМІНОЮ
# ==========================================
def get_or_create_shift(worker_code: str, db: Session) -> dict:
    foreman = db.query(Worker).filter(Worker.unique_code == worker_code).first()
    if not foreman:
        raise HTTPException(status_code=403, detail="Не авторизовано")

    today = date.today()
    allowed_workers = get_allowed_workers(db, foreman)

    try:
        # 1. Знаходимо або створюємо зміну
        shift = db.query(Shift).filter(Shift.date == today, Shift.foreman_id == foreman.id).first()
        if not shift:
            shift = Shift(date=today, foreman_id=foreman.id, status="draft")
            db.add(shift)
            db.flush()

        # 2. Знаходимо існуючі відмітки, щоб не створити дублікатів
        existing_atts = db.query(Attendance.worker_id).filter(Attendance.shift_id == shift.id).all()
        existing_ids = {a[0] for a in existing_atts}

        # 3. Додаємо ТІЛЬКИ тих робітників, яких ще немає у списку
        new_attendances = []
        for w in allowed_workers:
            if w.id not in existing_ids:
                is_pres = get_worker_default_attendance(db, w.id)
                new_attendances.append(Attendance(
                    shift_id=shift.id,
                    worker_id=w.id,
                    is_present=is_pres,
                    hours=8 if is_pres else 1,
                    minutes=0  # 🔥 Логіка хвилин працює!
                ))

        if new_attendances:
            db.add_all(new_attendances)
            db.commit()

    except Exception as e:
        db.rollback()
        logger.error(f"[БД] Помилка створення зміни: {e}\n{traceback.format_exc()}")
        raise HTTPException(status_code=500, detail="КРИТИЧНА ПОМИЛКА БАЗИ ДАНИХ")

    # Збираємо дані для фронтенду
    attendances = db.query(Attendance).filter(Attendance.shift_id == shift.id).all()
    work_logs = db.query(WorkLog).filter(WorkLog.shift_id == shift.id).all()

    return {
        "status": "success",
        "shift_id": shift.id,
        "shift_status": shift.status,
        "attendances": [
            {
                "id": a.id,
                "worker_id": a.worker_id,
                "is_present": a.is_present,
                "hours": a.hours,
                "minutes": getattr(a, "minutes", 0) # Безпечно забираємо хвилини
            } for a in attendances
        ],
        "work_logs": [
            {
                "id": l.id,
                "worker_id": l.worker_id,
                "order_id": l.order_id,
                "task_type": l.task_type.value if hasattr(l.task_type, "value") else l.task_type,
                "amount": l.amount
            } for l in work_logs
        ]
    }


def close_shift_and_notify(shift_id: int, db: Session, background_tasks):
    shift = db.query(Shift).filter(Shift.id == shift_id).first()
    if not shift:
        raise HTTPException(status_code=404, detail="Зміну не знайдено")

    shift.status = "closed"
    shift.submitted_at = datetime.now(KYIV_TZ)
    db.commit()

    foreman = db.query(Worker).filter(Worker.id == shift.foreman_id).first()

    # Шукаємо інших керівників для сповіщення
    other_admins = db.query(Worker).filter(
        Worker.system_role.in_(["sub_admin", "super_admin"]),
        Worker.id != foreman.id,
        Worker.tg_chat_id.isnot(None)
    ).all()

    if other_admins and foreman:
        background_tasks.add_task(notify_admins_about_shift, foreman.full_name, shift.id, shift.submitted_at, other_admins)


def get_readonly_shift_data(shift_id: int, db: Session) -> dict:
    shift = db.query(Shift).filter(Shift.id == shift_id).first()
    if not shift:
        raise HTTPException(status_code=404, detail="Зміна не знайдена")

    foreman = db.query(Worker).filter(Worker.id == shift.foreman_id).first()
    attendances = db.query(Attendance).filter(Attendance.shift_id == shift.id).all()
    work_logs = db.query(WorkLog).filter(WorkLog.shift_id == shift.id).all()

    # Оптимізований запит для отримання всіх робітників за один раз (N+1 safe)
    worker_ids = {a.worker_id for a in attendances} | {wl.worker_id for wl in work_logs}
    workers = db.query(Worker).filter(Worker.id.in_(worker_ids)).all()
    worker_map = {w.id: {"name": w.full_name, "role": w.specialization or w.system_role} for w in workers}

    # Оптимізований запит для замовлень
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
                "hours": a.hours,
                "minutes": getattr(a, "minutes", 0)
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


def process_complaint(shift_id: int, worker_code: str, text: str, db: Session, background_tasks):
    complainer = db.query(Worker).filter(Worker.unique_code == worker_code).first()
    if not complainer:
        raise HTTPException(status_code=403, detail="Ініціатора не знайдено")

    shift = db.query(Shift).filter(Shift.id == shift_id).first()
    if not shift:
        raise HTTPException(status_code=404, detail="Зміну не знайдено")

    author = db.query(Worker).filter(Worker.id == shift.foreman_id).first()
    if not author or not author.tg_chat_id:
        raise HTTPException(status_code=400, detail="Автор звіту не має прив'язки до Telegram")

    background_tasks.add_task(send_complaint_to_tg, author.tg_chat_id, complainer.full_name, shift.id, text)