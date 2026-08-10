from datetime import timedelta

from fastapi import APIRouter, BackgroundTasks, Cookie, Depends, HTTPException, Response
from pydantic import BaseModel, Field
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select

from core.passwords import hash_secret, verify_and_upgrade_secret
from core.ratelimit import RateLimit
from core.schemas import AttendanceUpdate, SyncShiftRequest, WorkLogCreate
from core.security import (
    ACCESS_TOKEN_EXPIRE_MINUTES,
    COOKIE_PARAMS,
    MANAGEMENT_ROLES,
    Permission,
    RequirePermission,
    create_access_token,
    get_current_user,
    verify_token_safe,
)
from database.config import get_db
from database.models import (
    Attendance,
    BatteryConfig,
    ProductionOrder,
    Worker,
    WorkLog,
)
from services import foreman_service
from services.ws_manager import manager

router = APIRouter(prefix="/api/v1/foreman", tags=["foreman"])


class AuthRequest(BaseModel):
    foreman_code: str
    pin_code: str


class ChangePinRequest(BaseModel):
    current_pin: str
    # Minimum 4 characters: the tablet PIN stays four digits, but the field also accepts
    # a longer password for people signing in from a computer.
    new_pin: str = Field(min_length=4, max_length=72)


class ComplainRequest(BaseModel):
    text: str


class WorkerResponse(BaseModel):
    id: int
    unique_code: str
    full_name: str
    system_role: str
    specialization: str | None = None
    is_hidden: bool = False
    model_config = {"from_attributes": True}


class OrderResponse(BaseModel):
    id: int
    order_number: str
    description: str | None = None
    model_config = {"from_attributes": True}


@router.post(
    "/request-auth", dependencies=[Depends(RateLimit("auth_request", limit=15, window=600))]
)
async def request_foreman_auth(
    payload: AuthRequest, background_tasks: BackgroundTasks, db: AsyncSession = Depends(get_db)
):
    # Returns poll_token -- for status polling only. The token that actually confirms
    # the login goes to Telegram and is never shown to the client.
    poll_token = await foreman_service.process_auth_request(
        payload.foreman_code, payload.pin_code, db, background_tasks
    )
    return {"status": "pending", "poll_token": poll_token}


@router.get(
    "/auth-status/{poll_token}",
    dependencies=[Depends(RateLimit("auth_status", limit=400, window=600))],
)
async def check_auth_status(
    poll_token: str, response: Response, db: AsyncSession = Depends(get_db)
):
    status, worker = await foreman_service.check_auth_session_status(poll_token, db)
    if worker:
        secure_token = create_access_token(
            data={"sub": worker.unique_code},
            expires_delta=timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES),
        )
        response.set_cookie(
            value=secure_token, max_age=ACCESS_TOKEN_EXPIRE_MINUTES * 60, **COOKIE_PARAMS
        )
    return {"status": status}


@router.get("/check-session")
async def check_session(worker_code: str | None = Cookie(None), db: AsyncSession = Depends(get_db)):
    if not worker_code:
        return {"status": "error", "detail": "Немає токена (Cookie)"}
    target_code = verify_token_safe(worker_code)
    if not target_code:
        return {"status": "error", "detail": "Підроблений або недійсний токен"}

    res = await db.execute(select(Worker).where(Worker.unique_code == target_code))
    worker = res.scalar_one_or_none()
    if not worker or worker.system_role not in MANAGEMENT_ROLES:
        return {"status": "error", "detail": "Недостатньо прав"}
    if not worker.tg_chat_id:
        return {"status": "error", "detail": "Telegram не прив'язано"}

    return {"status": "success", "worker_id": worker.unique_code, "role": worker.system_role}


@router.post(
    "/confirm-auth/{confirm_token}",
    dependencies=[Depends(RateLimit("auth_confirm", limit=30, window=600))],
)
async def confirm_foreman_auth(confirm_token: str):
    # The argument is the secret from the Telegram direct message, not the identifier
    # the client holds. This used to accept the client's own session_id, which meant
    # both 2FA steps could be performed from one machine.
    await foreman_service.confirm_session(confirm_token)
    return {"status": "success"}


@router.post("/change-pin", dependencies=[Depends(RateLimit("change_pin", limit=10, window=600))])
async def change_pin(
    payload: ChangePinRequest,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(get_current_user),
):
    """
    Changing your own password. Until now PINs were edited by hand in the database --
    the system had no supported way to issue or change a password at all.
    """
    if current_user.system_role not in MANAGEMENT_ROLES:
        raise HTTPException(status_code=403, detail="Пароль мають лише облікові записи керівництва")

    # The same verification path as login: accepts bcrypt, and a legacy value once,
    # rehashing it immediately.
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


@router.get("/workers", response_model=list[WorkerResponse])
async def get_foreman_workers(
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.SUBMIT_REPORTS)),
):
    # This used to accept a raw payroll number in the admin-code header and did not
    # check the role at all -- anyone could retrieve the entire list of workers along
    # with their unique_code (which was the "password").
    return await foreman_service.get_allowed_workers(db, current_user)


@router.get("/orders/active", response_model=list[OrderResponse])
async def get_active_orders(
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.SUBMIT_REPORTS)),
):
    res = await db.execute(select(ProductionOrder).where(ProductionOrder.status == "active"))
    return res.scalars().all()


@router.get("/shift/current")
async def get_current_shift(
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.SUBMIT_REPORTS)),
):
    return await foreman_service.get_or_create_shift(current_user.unique_code, db)


@router.put("/shift/{shift_id}/attendance/{worker_id}")
async def update_attendance(
    shift_id: int,
    worker_id: int,
    data: AttendanceUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.SUBMIT_REPORTS)),
):
    await foreman_service.assert_can_edit_shift(db, shift_id, current_user)

    final_hours = data.hours if data.is_present else 0
    final_minutes = data.minutes if data.is_present else 0
    final_reason = data.absence_reason if not data.is_present else None

    # One statement, so two foremen marking the same worker at the same moment
    # cannot both find no row and both insert one. A duplicate here is not a
    # cosmetic problem: the payroll merge reads two rows for one worker as two
    # foremen disagreeing, and pays the lower of the two.
    stmt = pg_insert(Attendance).values(
        shift_id=shift_id,
        worker_id=worker_id,
        is_present=data.is_present,
        hours=final_hours,
        minutes=final_minutes,
        absence_reason=final_reason,
    )
    await db.execute(
        stmt.on_conflict_do_update(
            constraint="uq_attendances_shift_worker",
            set_={
                "is_present": stmt.excluded.is_present,
                "hours": stmt.excluded.hours,
                "minutes": stmt.excluded.minutes,
                "absence_reason": stmt.excluded.absence_reason,
            },
        )
    )
    await db.commit()
    # Management panels already open learn about the edit immediately, instead of
    # re-fetching the whole dashboard on a 15-second loop.
    await manager.notify_dashboard("attendance")
    return {"status": "success"}


@router.post("/shift/{shift_id}/log")
async def add_work_log(
    shift_id: int,
    data: WorkLogCreate,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.SUBMIT_REPORTS)),
):
    await foreman_service.assert_can_edit_shift(db, shift_id, current_user)

    # .value, not the enum itself: the column is typed String, and without this two
    # incompatible formats for the same phase ended up in the database.
    new_log = WorkLog(
        shift_id=shift_id,
        worker_id=data.worker_id,
        battery_name=data.battery_name,
        order_id=data.order_id,
        task_type=data.task_type.value,
        amount=data.amount,
        time_period=data.time_period,
        is_defect=data.is_defect,
    )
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
    current_user: Worker = Depends(RequirePermission(Permission.SUBMIT_REPORTS)),
):
    res = await db.execute(select(WorkLog).where(WorkLog.id == log_id))
    log = res.scalar_one_or_none()
    if not log:
        raise HTTPException(status_code=404, detail="Запис виробітку не знайдено")

    # Permission to delete is decided by the owner of the SHIFT the row belongs to:
    # previously anyone could erase someone else's output by guessing log_id.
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
    shift_id: int,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.SUBMIT_REPORTS)),
):
    await foreman_service.assert_can_edit_shift(db, shift_id, current_user)
    await foreman_service.close_shift_and_notify(shift_id, db, background_tasks)
    await manager.notify_dashboard("shift_closed")
    return {"status": "success"}


@router.get("/shift/{shift_id}/readonly")
async def get_readonly_shift(
    shift_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.VIEW_ALL_LOGS)),
):
    # This route used to be open: by trying consecutive integers anyone could read
    # named data about sick leave, time off and absenteeism.
    return await foreman_service.get_readonly_shift_data(shift_id, db)


@router.post("/shift/{shift_id}/complain")
async def submit_complaint(
    shift_id: int,
    payload: ComplainRequest,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.SUBMIT_REPORTS)),
):
    await foreman_service.process_complaint(
        shift_id, current_user.unique_code, payload.text, db, background_tasks
    )
    return {"status": "success"}


@router.post("/sync-shift")
async def sync_offline_shift(
    payload: SyncShiftRequest,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.SUBMIT_REPORTS)),
):
    # Identity comes from the signed cookie, NOT from the request body.
    # foreman_code used to arrive in the payload, so anyone unauthenticated could
    # rewrite the timesheet, erase a shift's output and zero out the warehouse.
    await foreman_service.process_offline_sync(payload, db, background_tasks, current_user)
    await manager.notify_dashboard("shift_synced")
    return {"status": "success"}


@router.get("/batteries/active")
async def get_active_batteries(
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.SUBMIT_REPORTS)),
):
    res = await db.execute(
        select(BatteryConfig).where(BatteryConfig.is_active.is_(True)).order_by(BatteryConfig.name)
    )
    bats = res.scalars().all()
    return [{"id": str(b.id), "name": b.name, "norm": b.norm, "weight": b.weight} for b in bats]
