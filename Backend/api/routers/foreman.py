from fastapi import APIRouter, Depends, HTTPException, BackgroundTasks, Response, Cookie, Header
from sqlalchemy.orm import Session
from typing import List, Optional
from pydantic import BaseModel

from database.config import get_db
from database.models import Worker, Attendance, WorkLog, ProductionOrder, TaskType
from core.schemas import AttendanceUpdate, WorkLogCreate
from services import foreman_service
from core.schemas import AttendanceUpdate, WorkLogCreate, SyncShiftRequest
from core.security import RequirePermission, Permission

router = APIRouter(prefix="/api/v1/foreman", tags=["foreman"])

class AuthRequest(BaseModel):
    foreman_code: str
    pin_code: str

class ComplainRequest(BaseModel):
    text: str

class WorkerResponse(BaseModel):
    id: int
    unique_code: str  # 🔥 ДОДАНО: Тепер фронтенд отримуватиме ID
    full_name: str
    system_role: str
    specialization: Optional[str] = None
    model_config = {"from_attributes": True}

class OrderResponse(BaseModel):
    id: int
    order_number: str
    description: Optional[str] = None
    model_config = {"from_attributes": True}


@router.post("/request-auth")
async def request_foreman_auth(payload: AuthRequest, background_tasks: BackgroundTasks, db: Session = Depends(get_db)):
    session_id = await foreman_service.process_auth_request(payload.foreman_code, payload.pin_code, db, background_tasks)
    return {"status": "pending", "session_id": session_id}

@router.get("/auth-status/{session_id}")
def check_auth_status(session_id: str, response: Response, db: Session = Depends(get_db)):
    status, worker = foreman_service.check_auth_session_status(session_id, db)
    if worker:
        response.set_cookie(key="worker_code", value=worker.unique_code, httponly=True, secure=False, samesite="lax", max_age=21 * 24 * 60 * 60)
    return {"status": status}

@router.get("/check-session")
def check_session(worker_code: Optional[str] = Cookie(None), db: Session = Depends(get_db)):
    if not worker_code: return {"status": "error"}
    worker = db.query(Worker).filter(Worker.unique_code == worker_code).first()
    if not worker or worker.system_role not in ["sub_admin", "super_admin"]: return {"status": "error"}

    # 🔥 ЖОРСТКА ПЕРЕВІРКА TELEGRAM: Якщо видалив чат, відмовляємо у вході!
    if not worker.tg_chat_id: return {"status": "error", "detail": "Telegram не прив'язано"}

    return {"status": "success", "worker_id": worker.unique_code, "role": worker.system_role}

@router.post("/confirm-auth/{session_id}")
def confirm_foreman_auth(session_id: str):
    foreman_service.confirm_session(session_id)
    return {"status": "success"}

@router.get("/workers", response_model=List[WorkerResponse])
def get_foreman_workers(admin_code: Optional[str] = Header(None), worker_code: Optional[str] = Cookie(None), db: Session = Depends(get_db)):
    # 🔥 БЕРЕМО КОД З ХЕДЕРА, ЩОБ ПЛАНШЕТИ НЕ ПЛУТАЛИ БРИГАДИРІВ ЧЕРЕЗ COOKIE
    target_code = admin_code or worker_code
    if not target_code: return []
    foreman = db.query(Worker).filter(Worker.unique_code == target_code).first()
    if not foreman: return []
    return foreman_service.get_allowed_workers(db, foreman)

@router.get("/orders/active", response_model=List[OrderResponse])
def get_active_orders(db: Session = Depends(get_db)):
    return db.query(ProductionOrder).filter(ProductionOrder.status == "active").all()

@router.get("/shift/current")
def get_current_shift(admin_code: Optional[str] = Header(None), worker_code: Optional[str] = Cookie(None), db: Session = Depends(get_db)):
    # 🔥 ІЗОЛЯЦІЯ ЧЕРНОВИКІВ: Беремо конкретного бригадира
    target_code = admin_code or worker_code
    return foreman_service.get_or_create_shift(target_code, db)

@router.put("/shift/{shift_id}/attendance/{worker_id}")
def update_attendance(
        shift_id: int, worker_id: int, data: AttendanceUpdate,
        db: Session = Depends(get_db), current_user: Worker = Depends(RequirePermission(Permission.SUBMIT_REPORTS))
):
    # Дістаємо поточну відмітку з бази
    attendance = db.query(Attendance).filter(
        Attendance.shift_id == shift_id,
        Attendance.worker_id == worker_id
    ).first()

    # 🔥 ЖОРСТКИЙ ФІКС ДЛЯ БУХГАЛТЕРІЇ:
    # Якщо відсутній - примусово ставимо 0 годин і записуємо причину!
    final_hours = data.hours if data.is_present else 0
    final_minutes = data.minutes if data.is_present else 0
    final_reason = data.absence_reason if not data.is_present else None

    if attendance:
        attendance.is_present = data.is_present
        attendance.hours = final_hours
        attendance.minutes = final_minutes
        attendance.absence_reason = final_reason # 🔥 Зберігаємо причину
    else:
        new_att = Attendance(
            shift_id=shift_id, worker_id=worker_id,
            is_present=data.is_present, hours=final_hours, minutes=final_minutes,
            absence_reason=final_reason # 🔥 Зберігаємо причину
        )
        db.add(new_att)

    db.commit()
    return {"status": "success"}

@router.post("/shift/{shift_id}/log")
def add_work_log(shift_id: int, data: WorkLogCreate, db: Session = Depends(get_db)):
    new_log = WorkLog(
        shift_id=shift_id,
        worker_id=data.worker_id,
        battery_name=data.battery_name, # 🔥 ТУТ
        task_type=TaskType(data.task_type),
        amount=data.amount,
        time_period=data.time_period,
        is_defect=data.is_defect
    )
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
    foreman_service.close_shift_and_notify(shift_id, db, background_tasks)
    return {"status": "success"}

@router.get("/shift/{shift_id}/readonly")
def get_readonly_shift(shift_id: int, db: Session = Depends(get_db)):
    return foreman_service.get_readonly_shift_data(shift_id, db)

@router.post("/shift/{shift_id}/complain")
async def submit_complaint(
        shift_id: int, payload: ComplainRequest, background_tasks: BackgroundTasks,
        worker_code: Optional[str] = Cookie(None), db: Session = Depends(get_db)
):
    foreman_service.process_complaint(shift_id, worker_code, payload.text, db, background_tasks)
    return {"status": "success"}

@router.post("/sync-shift")
async def sync_offline_shift(
        payload: SyncShiftRequest,
        background_tasks: BackgroundTasks,
        db: Session = Depends(get_db)
):
    """Ендпоінт для масового злиття офлайн-даних з планшета."""
    foreman_service.process_offline_sync(payload, db, background_tasks)
    return {"status": "success"}