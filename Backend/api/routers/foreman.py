from fastapi import APIRouter, Depends, HTTPException, BackgroundTasks, Response, Cookie, Header
from sqlalchemy.orm import Session
from typing import List, Optional
from pydantic import BaseModel

from database.config import get_db
from database.models import Worker, Shift, Attendance, WorkLog, ProductionOrder, TaskType
from core.schemas import AttendanceUpdate, WorkLogCreate, SyncShiftRequest
from services import foreman_service
from core.security import RequirePermission, Permission, create_secure_token, verify_secure_token # 🔥 ІМПОРТ КРИПТОГРАФІЇ
from database.models import BatteryConfig

from datetime import datetime
from zoneinfo import ZoneInfo

KYIV_TZ = ZoneInfo("Europe/Kyiv")

router = APIRouter(prefix="/api/v1/foreman", tags=["foreman"])

class AuthRequest(BaseModel):
    foreman_code: str
    pin_code: str

class ComplainRequest(BaseModel):
    text: str

class WorkerResponse(BaseModel):
    id: int
    unique_code: str
    full_name: str
    system_role: str
    specialization: Optional[str] = None
    is_hidden: bool = False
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
        secure_token = create_secure_token(worker.unique_code)
        # 🔥 ФІКС: path="/" додано сюди теж
        response.set_cookie(key="worker_code", value=secure_token, path="/", httponly=True, secure=False, samesite="lax", max_age=21 * 24 * 60 * 60)
    return {"status": status}

@router.get("/check-session")
def check_session(worker_code: Optional[str] = Cookie(None), db: Session = Depends(get_db)):
    if not worker_code: return {"status": "error", "detail": "Немає токена (Cookie)"}

    # 🔥 РОЗШИФРОВУЄМО КУКУ
    target_code = verify_secure_token(worker_code)
    if not target_code: return {"status": "error", "detail": "Підроблений або недійсний токен"}

    worker = db.query(Worker).filter(Worker.unique_code == target_code).first()
    if not worker or worker.system_role not in ["sub_admin", "super_admin"]: return {"status": "error", "detail": "Недостатньо прав"}

    if not worker.tg_chat_id: return {"status": "error", "detail": "Telegram не прив'язано"}

    return {"status": "success", "worker_id": worker.unique_code, "role": worker.system_role}

@router.post("/confirm-auth/{session_id}")
def confirm_foreman_auth(session_id: str):
    foreman_service.confirm_session(session_id)
    return {"status": "success"}

@router.get("/workers", response_model=List[WorkerResponse])
def get_foreman_workers(admin_code: Optional[str] = Header(None), worker_code: Optional[str] = Cookie(None), db: Session = Depends(get_db)):
    target_code = admin_code
    if not target_code and worker_code:
        target_code = verify_secure_token(worker_code) # 🔥 РОЗШИФРОВУЄМО КУКУ

    if not target_code: return []
    foreman = db.query(Worker).filter(Worker.unique_code == target_code).first()
    if not foreman: return []
    return foreman_service.get_allowed_workers(db, foreman)

@router.get("/orders/active", response_model=List[OrderResponse])
def get_active_orders(db: Session = Depends(get_db)):
    return db.query(ProductionOrder).filter(ProductionOrder.status == "active").all()

@router.get("/shift/current")
def get_current_shift(admin_code: Optional[str] = Header(None), worker_code: Optional[str] = Cookie(None), db: Session = Depends(get_db)):
    target_code = admin_code
    if not target_code and worker_code:
        target_code = verify_secure_token(worker_code) # 🔥 РОЗШИФРОВУЄМО КУКУ

    return foreman_service.get_or_create_shift(target_code, db)

@router.put("/shift/{shift_id}/attendance/{worker_id}")
def update_attendance(
        shift_id: int, worker_id: int, data: AttendanceUpdate,
        db: Session = Depends(get_db), current_user: Worker = Depends(RequirePermission(Permission.SUBMIT_REPORTS))
):
    final_hours = data.hours if data.is_present else 0
    final_minutes = data.minutes if data.is_present else 0
    final_reason = data.absence_reason if not data.is_present else None

    # 🔥 РОЗУМНЕ ВИРІШЕННЯ КОНФЛІКТІВ:
    # Оновлюємо табель цього працівника у ВСІХ відкритих змінах за сьогодні!
    today = datetime.now(KYIV_TZ).date()
    shifts_today = db.query(Shift).filter(Shift.date == today).all()
    shift_ids = [s.id for s in shifts_today]

    attendances = db.query(Attendance).filter(Attendance.worker_id == worker_id, Attendance.shift_id.in_(shift_ids)).all()

    # Якщо запису в поточній зміні ще немає, створюємо його
    current_att = next((a for a in attendances if a.shift_id == shift_id), None)
    if not current_att:
        new_att = Attendance(shift_id=shift_id, worker_id=worker_id, is_present=data.is_present, hours=final_hours, minutes=final_minutes, absence_reason=final_reason)
        db.add(new_att)

    # Оновлюємо всі існуючі записи (синхронізуємо завод)
    for att in attendances:
        att.is_present = data.is_present
        att.hours = final_hours
        att.minutes = final_minutes
        att.absence_reason = final_reason

    db.commit()
    return {"status": "success"}

@router.post("/shift/{shift_id}/log")
def add_work_log(shift_id: int, data: WorkLogCreate, db: Session = Depends(get_db)):
    new_log = WorkLog(shift_id=shift_id, worker_id=data.worker_id, battery_name=data.battery_name, task_type=TaskType(data.task_type), amount=data.amount, time_period=data.time_period, is_defect=data.is_defect)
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
    target_code = verify_secure_token(worker_code) if worker_code else None
    foreman_service.process_complaint(shift_id, target_code, payload.text, db, background_tasks)
    return {"status": "success"}

@router.post("/sync-shift")
async def sync_offline_shift(payload: SyncShiftRequest, background_tasks: BackgroundTasks, db: Session = Depends(get_db)):
    foreman_service.process_offline_sync(payload, db, background_tasks)
    return {"status": "success"}

@router.get("/batteries/active")
def get_active_batteries(db: Session = Depends(get_db)):
    bats = db.query(BatteryConfig).filter(BatteryConfig.is_active == True).order_by(BatteryConfig.name).all()
    return [{"id": str(b.id), "name": b.name, "norm": b.norm, "weight": b.weight} for b in bats]