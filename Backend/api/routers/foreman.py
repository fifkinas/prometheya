from datetime import timedelta

from fastapi import APIRouter, Depends, HTTPException, BackgroundTasks, Response, Cookie, Header
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select
from typing import List, Optional
from pydantic import BaseModel

from database.config import get_db
from database.models import Worker, Shift, Attendance, WorkLog, ProductionOrder, TaskType, BatteryConfig
from core.schemas import AttendanceUpdate, WorkLogCreate, SyncShiftRequest
from services import foreman_service
from core.security import RequirePermission, Permission, create_access_token, verify_token_safe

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
async def request_foreman_auth(payload: AuthRequest, background_tasks: BackgroundTasks, db: AsyncSession = Depends(get_db)):
    session_id = await foreman_service.process_auth_request(payload.foreman_code, payload.pin_code, db, background_tasks)
    return {"status": "pending", "session_id": session_id}

@router.get("/auth-status/{session_id}")
async def check_auth_status(session_id: str, response: Response, db: AsyncSession = Depends(get_db)):
    status, worker = await foreman_service.check_auth_session_status(session_id, db)
    if worker:
        secure_token = create_access_token(
            data={"sub": worker.unique_code},
            expires_delta=timedelta(days=21)
        )
        response.set_cookie(key="worker_code", value=secure_token, path="/", httponly=True, secure=False, samesite="lax", max_age=21 * 24 * 60 * 60)
    return {"status": status}

@router.get("/check-session")
async def check_session(worker_code: Optional[str] = Cookie(None), db: AsyncSession = Depends(get_db)):
    if not worker_code: return {"status": "error", "detail": "Немає токена (Cookie)"}
    target_code = verify_token_safe(worker_code)
    if not target_code: return {"status": "error", "detail": "Підроблений або недійсний токен"}

    res = await db.execute(select(Worker).where(Worker.unique_code == target_code))
    worker = res.scalar_one_or_none()
    if not worker or worker.system_role not in ["sub_admin", "super_admin"]: return {"status": "error", "detail": "Недостатньо прав"}
    if not worker.tg_chat_id: return {"status": "error", "detail": "Telegram не прив'язано"}

    return {"status": "success", "worker_id": worker.unique_code, "role": worker.system_role}

@router.post("/confirm-auth/{session_id}")
async def confirm_foreman_auth(session_id: str):
    await foreman_service.confirm_session(session_id)
    return {"status": "success"}

@router.get("/workers", response_model=List[WorkerResponse])
async def get_foreman_workers(admin_code: Optional[str] = Header(None), worker_code: Optional[str] = Cookie(None), db: AsyncSession = Depends(get_db)):
    target_code = admin_code
    if not target_code and worker_code:
        target_code = verify_token_safe(worker_code)
    if not target_code: return []

    res = await db.execute(select(Worker).where(Worker.unique_code == target_code))
    foreman = res.scalar_one_or_none()
    if not foreman: return []
    return await foreman_service.get_allowed_workers(db, foreman)

@router.get("/orders/active", response_model=List[OrderResponse])
async def get_active_orders(db: AsyncSession = Depends(get_db)):
    res = await db.execute(select(ProductionOrder).where(ProductionOrder.status == "active"))
    return res.scalars().all()

@router.get("/shift/current")
async def get_current_shift(admin_code: Optional[str] = Header(None), worker_code: Optional[str] = Cookie(None), db: AsyncSession = Depends(get_db)):
    target_code = admin_code
    if not target_code and worker_code: target_code = verify_token_safe(worker_code)
    return await foreman_service.get_or_create_shift(target_code, db)

@router.put("/shift/{shift_id}/attendance/{worker_id}")
async def update_attendance(
        shift_id: int, worker_id: int, data: AttendanceUpdate,
        db: AsyncSession = Depends(get_db), current_user: Worker = Depends(RequirePermission(Permission.SUBMIT_REPORTS))
):
    final_hours = data.hours if data.is_present else 0
    final_minutes = data.minutes if data.is_present else 0
    final_reason = data.absence_reason if not data.is_present else None

    res = await db.execute(select(Attendance).where(Attendance.worker_id == worker_id, Attendance.shift_id == shift_id))
    current_att = res.scalar_one_or_none()

    if not current_att:
        new_att = Attendance(shift_id=shift_id, worker_id=worker_id, is_present=data.is_present, hours=final_hours, minutes=final_minutes, absence_reason=final_reason)
        db.add(new_att)
    else:
        current_att.is_present = data.is_present
        current_att.hours = final_hours
        current_att.minutes = final_minutes
        current_att.absence_reason = final_reason

    await db.commit()
    return {"status": "success"}

@router.post("/shift/{shift_id}/log")
async def add_work_log(shift_id: int, data: WorkLogCreate, db: AsyncSession = Depends(get_db)):
    # .value, а не сам енум: колонка має тип String, і без цього в базу
    # потрапляли два несумісні формати запису однієї й тієї ж фази.
    new_log = WorkLog(shift_id=shift_id, worker_id=data.worker_id, battery_name=data.battery_name,
                      order_id=data.order_id, task_type=data.task_type.value, amount=data.amount,
                      time_period=data.time_period, is_defect=data.is_defect)
    db.add(new_log)
    await db.commit()
    await db.refresh(new_log)
    return {"status": "success", "log_id": new_log.id}

@router.delete("/shift/log/{log_id}")
async def delete_work_log(log_id: int, db: AsyncSession = Depends(get_db)):
    res = await db.execute(select(WorkLog).where(WorkLog.id == log_id))
    log = res.scalar_one_or_none()
    if log:
        await db.delete(log)
        await db.commit()
    return {"status": "success"}

@router.post("/shift/{shift_id}/close")
async def close_shift(shift_id: int, background_tasks: BackgroundTasks, db: AsyncSession = Depends(get_db)):
    await foreman_service.close_shift_and_notify(shift_id, db, background_tasks)
    return {"status": "success"}

@router.get("/shift/{shift_id}/readonly")
async def get_readonly_shift(shift_id: int, db: AsyncSession = Depends(get_db)):
    return await foreman_service.get_readonly_shift_data(shift_id, db)

@router.post("/shift/{shift_id}/complain")
async def submit_complaint(
        shift_id: int, payload: ComplainRequest, background_tasks: BackgroundTasks,
        worker_code: Optional[str] = Cookie(None), db: AsyncSession = Depends(get_db)
):
    target_code = verify_token_safe(worker_code) if worker_code else None
    await foreman_service.process_complaint(shift_id, target_code, payload.text, db, background_tasks)
    return {"status": "success"}

@router.post("/sync-shift")
async def sync_offline_shift(payload: SyncShiftRequest, background_tasks: BackgroundTasks, db: AsyncSession = Depends(get_db)):
    await foreman_service.process_offline_sync(payload, db, background_tasks)
    return {"status": "success"}

@router.get("/batteries/active")
async def get_active_batteries(db: AsyncSession = Depends(get_db)):
    res = await db.execute(select(BatteryConfig).where(BatteryConfig.is_active == True).order_by(BatteryConfig.name))
    bats = res.scalars().all()
    return [{"id": str(b.id), "name": b.name, "norm": b.norm, "weight": b.weight} for b in bats]