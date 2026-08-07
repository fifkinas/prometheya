from datetime import timedelta

from fastapi import APIRouter, Depends, HTTPException, BackgroundTasks, Response, Cookie, Header
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select
from typing import List, Optional
from pydantic import BaseModel, Field

from database.config import get_db
from database.models import Worker, Shift, Attendance, WorkLog, ProductionOrder, TaskType, BatteryConfig
from core.schemas import AttendanceUpdate, WorkLogCreate, SyncShiftRequest
from services import foreman_service
from services.ws_manager import manager
from core.passwords import hash_secret, verify_and_upgrade_secret
from core.ratelimit import RateLimit
from core.security import (
    RequirePermission, Permission, MANAGEMENT_ROLES, get_current_user,
    create_access_token, verify_token_safe,
    ACCESS_TOKEN_EXPIRE_MINUTES, COOKIE_PARAMS,
)

router = APIRouter(prefix="/api/v1/foreman", tags=["foreman"])

class AuthRequest(BaseModel):
    foreman_code: str
    pin_code: str

class ChangePinRequest(BaseModel):
    current_pin: str
    # Мінімум 4 символи: PIN на планшеті лишається чотиризначним, але поле
    # приймає й довший пароль для тих, хто заходить із комп'ютера.
    new_pin: str = Field(min_length=4, max_length=72)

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

@router.post("/request-auth", dependencies=[Depends(RateLimit("auth_request", limit=15, window=600))])
async def request_foreman_auth(payload: AuthRequest, background_tasks: BackgroundTasks, db: AsyncSession = Depends(get_db)):
    # Повертається poll_token — тільки для опитування статусу. Токен, яким
    # вхід підтверджують, іде виключно в Telegram і клієнту не показується.
    poll_token = await foreman_service.process_auth_request(payload.foreman_code, payload.pin_code, db, background_tasks)
    return {"status": "pending", "poll_token": poll_token}

@router.get("/auth-status/{poll_token}", dependencies=[Depends(RateLimit("auth_status", limit=400, window=600))])
async def check_auth_status(poll_token: str, response: Response, db: AsyncSession = Depends(get_db)):
    status, worker = await foreman_service.check_auth_session_status(poll_token, db)
    if worker:
        secure_token = create_access_token(
            data={"sub": worker.unique_code},
            expires_delta=timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES)
        )
        response.set_cookie(value=secure_token, max_age=ACCESS_TOKEN_EXPIRE_MINUTES * 60, **COOKIE_PARAMS)
    return {"status": status}

@router.get("/check-session")
async def check_session(worker_code: Optional[str] = Cookie(None), db: AsyncSession = Depends(get_db)):
    if not worker_code: return {"status": "error", "detail": "Немає токена (Cookie)"}
    target_code = verify_token_safe(worker_code)
    if not target_code: return {"status": "error", "detail": "Підроблений або недійсний токен"}

    res = await db.execute(select(Worker).where(Worker.unique_code == target_code))
    worker = res.scalar_one_or_none()
    if not worker or worker.system_role not in MANAGEMENT_ROLES: return {"status": "error", "detail": "Недостатньо прав"}
    if not worker.tg_chat_id: return {"status": "error", "detail": "Telegram не прив'язано"}

    return {"status": "success", "worker_id": worker.unique_code, "role": worker.system_role}

@router.post("/confirm-auth/{confirm_token}", dependencies=[Depends(RateLimit("auth_confirm", limit=30, window=600))])
async def confirm_foreman_auth(confirm_token: str):
    # Аргумент — секрет із особистого повідомлення Telegram, а не той
    # ідентифікатор, що є у клієнта. Раніше сюди приймався саме клієнтський
    # session_id, тому обидва кроки 2FA робилися з однієї машини.
    await foreman_service.confirm_session(confirm_token)
    return {"status": "success"}

@router.post("/change-pin", dependencies=[Depends(RateLimit("change_pin", limit=10, window=600))])
async def change_pin(
        payload: ChangePinRequest,
        db: AsyncSession = Depends(get_db),
        current_user: Worker = Depends(get_current_user),
):
    """
    Зміна власного пароля. Досі PIN-коди правилися лише руками в базі —
    штатного способу видати чи змінити пароль у системі не існувало.
    """
    if current_user.system_role not in MANAGEMENT_ROLES:
        raise HTTPException(status_code=403, detail="Пароль мають лише облікові записи керівництва")

    # Той самий шлях перевірки, що й при вході: приймає bcrypt, а застаріле
    # значення — один раз, із негайним перехешуванням.
    if not await verify_and_upgrade_secret(db, current_user, payload.current_pin):
        raise HTTPException(status_code=403, detail="Поточний пароль невірний")

    if payload.new_pin == payload.current_pin:
        raise HTTPException(status_code=400, detail="Новий пароль має відрізнятися від поточного")

    current_user.password_hash = hash_secret(payload.new_pin)
    current_user.pin_code = None
    try:
        await db.commit()
    except Exception:
        await db.rollback()
        raise

    return {"status": "success", "message": "Пароль змінено"}

@router.get("/workers", response_model=List[WorkerResponse])
async def get_foreman_workers(
        db: AsyncSession = Depends(get_db),
        current_user: Worker = Depends(RequirePermission(Permission.SUBMIT_REPORTS))
):
    # Раніше сюди приймався сирий табельний номер у заголовку admin-code
    # і взагалі не перевірялася роль — будь-хто отримував весь список
    # працівників разом з їхніми unique_code (а це й був «пароль»).
    return await foreman_service.get_allowed_workers(db, current_user)

@router.get("/orders/active", response_model=List[OrderResponse])
async def get_active_orders(
        db: AsyncSession = Depends(get_db),
        current_user: Worker = Depends(RequirePermission(Permission.SUBMIT_REPORTS))
):
    res = await db.execute(select(ProductionOrder).where(ProductionOrder.status == "active"))
    return res.scalars().all()

@router.get("/shift/current")
async def get_current_shift(
        db: AsyncSession = Depends(get_db),
        current_user: Worker = Depends(RequirePermission(Permission.SUBMIT_REPORTS))
):
    return await foreman_service.get_or_create_shift(current_user.unique_code, db)

@router.put("/shift/{shift_id}/attendance/{worker_id}")
async def update_attendance(
        shift_id: int, worker_id: int, data: AttendanceUpdate,
        db: AsyncSession = Depends(get_db), current_user: Worker = Depends(RequirePermission(Permission.SUBMIT_REPORTS))
):
    await foreman_service.assert_can_edit_shift(db, shift_id, current_user)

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
    # Відкриті панелі керівництва дізнаються про правку одразу, замість того
    # щоб перезапитувати весь дашборд по колу кожні 15 секунд.
    await manager.notify_dashboard("attendance")
    return {"status": "success"}

@router.post("/shift/{shift_id}/log")
async def add_work_log(
        shift_id: int, data: WorkLogCreate,
        db: AsyncSession = Depends(get_db),
        current_user: Worker = Depends(RequirePermission(Permission.SUBMIT_REPORTS))
):
    await foreman_service.assert_can_edit_shift(db, shift_id, current_user)

    # .value, а не сам енум: колонка має тип String, і без цього в базу
    # потрапляли два несумісні формати запису однієї й тієї ж фази.
    new_log = WorkLog(shift_id=shift_id, worker_id=data.worker_id, battery_name=data.battery_name,
                      order_id=data.order_id, task_type=data.task_type.value, amount=data.amount,
                      time_period=data.time_period, is_defect=data.is_defect)
    db.add(new_log)
    try:
        await db.commit()
        await db.refresh(new_log)
    except Exception:
        await db.rollback()
        raise
    await manager.notify_dashboard("work_log")
    return {"status": "success", "log_id": new_log.id}

@router.delete("/shift/log/{log_id}")
async def delete_work_log(
        log_id: int,
        db: AsyncSession = Depends(get_db),
        current_user: Worker = Depends(RequirePermission(Permission.SUBMIT_REPORTS))
):
    res = await db.execute(select(WorkLog).where(WorkLog.id == log_id))
    log = res.scalar_one_or_none()
    if not log:
        raise HTTPException(status_code=404, detail="Запис виробітку не знайдено")

    # Право на видалення визначає власник ЗМІНИ, до якої належить запис:
    # раніше будь-хто міг стерти чужий виробіток, просто перебираючи log_id.
    await foreman_service.assert_can_edit_shift(db, log.shift_id, current_user)

    await db.delete(log)
    try:
        await db.commit()
    except Exception:
        await db.rollback()
        raise
    await manager.notify_dashboard("work_log")
    return {"status": "success"}

@router.post("/shift/{shift_id}/close")
async def close_shift(
        shift_id: int, background_tasks: BackgroundTasks,
        db: AsyncSession = Depends(get_db),
        current_user: Worker = Depends(RequirePermission(Permission.SUBMIT_REPORTS))
):
    await foreman_service.assert_can_edit_shift(db, shift_id, current_user)
    await foreman_service.close_shift_and_notify(shift_id, db, background_tasks)
    await manager.notify_dashboard("shift_closed")
    return {"status": "success"}

@router.get("/shift/{shift_id}/readonly")
async def get_readonly_shift(
        shift_id: int,
        db: AsyncSession = Depends(get_db),
        current_user: Worker = Depends(RequirePermission(Permission.VIEW_ALL_LOGS))
):
    # Раніше маршрут був відкритий: перебором цілого числа будь-хто читав
    # поіменні дані про лікарняні, відгули та прогули працівників.
    return await foreman_service.get_readonly_shift_data(shift_id, db)

@router.post("/shift/{shift_id}/complain")
async def submit_complaint(
        shift_id: int, payload: ComplainRequest, background_tasks: BackgroundTasks,
        db: AsyncSession = Depends(get_db),
        current_user: Worker = Depends(RequirePermission(Permission.SUBMIT_REPORTS))
):
    await foreman_service.process_complaint(shift_id, current_user.unique_code, payload.text, db, background_tasks)
    return {"status": "success"}

@router.post("/sync-shift")
async def sync_offline_shift(
        payload: SyncShiftRequest, background_tasks: BackgroundTasks,
        db: AsyncSession = Depends(get_db),
        current_user: Worker = Depends(RequirePermission(Permission.SUBMIT_REPORTS))
):
    # Особу беремо з підписаної cookie, а НЕ з тіла запиту.
    # Раніше foreman_code приходив у payload, тому будь-хто без авторизації
    # міг переписати табель, стерти виробіток зміни й обнулити склад.
    await foreman_service.process_offline_sync(payload, db, background_tasks, current_user)
    await manager.notify_dashboard("shift_synced")
    return {"status": "success"}

@router.get("/batteries/active")
async def get_active_batteries(
        db: AsyncSession = Depends(get_db),
        current_user: Worker = Depends(RequirePermission(Permission.SUBMIT_REPORTS))
):
    res = await db.execute(select(BatteryConfig).where(BatteryConfig.is_active == True).order_by(BatteryConfig.name))
    bats = res.scalars().all()
    return [{"id": str(b.id), "name": b.name, "norm": b.norm, "weight": b.weight} for b in bats]