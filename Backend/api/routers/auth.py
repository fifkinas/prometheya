import logging
from datetime import timedelta
from typing import cast

from fastapi import APIRouter, Cookie, Depends, HTTPException, Request, Response
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select

from core.netpolicy import (
    WORKER_LOGIN_LAN_ONLY_DETAIL,
    WORKERS_LAN_ONLY_DETAIL,
    connection_on_factory_lan,
)
from core.ratelimit import RateLimit
from core.role_registry import password_2fa_roles, role_label
from core.schemas import WorkerRegistration
from core.security import (
    COOKIE_PARAMS,
    KIOSK_COOKIE_PARAMS,
    KIOSK_SESSION_EXPIRE_MINUTES,
    create_kiosk_token,
    create_session_token,
    get_current_user,
    kiosk_password_matches,
    permissions_for,
    session_expire_minutes,
    session_matches,
    verify_token_safe,
)
from database.config import get_db
from database.models import Worker
from services.auth_service import get_today_prints, process_login, process_registration
from services.ws_manager import manager

# A child of "prometheya": a bare name propagates to the handler-less root
# and every INFO line silently vanishes from app.log.
logger = logging.getLogger("prometheya.auth_router")
router = APIRouter(prefix="/api/v1/auth", tags=["auth"])

# The only way for a worker to get a session is by scanning the QR on the tablet.
# /login used to hand a token to anyone who knew someone else's phone number:
# session_id was accepted but never checked anywhere.
#
# Two strings, because the two cases call for two different actions. A phone
# opened from its home-screen icon or from browser history carries no session
# id at all: that person never scanned anything, and telling them their code
# «застарів» sent them looking for a code they never had — round in circles,
# unable to log in or register (owner report, 19.08.2026).
QR_MISSING_DETAIL = "Щоб увійти, відскануйте QR-код на планшеті в цеху."
QR_REQUIRED_DETAIL = "QR-код недійсний або застарів. Відскануйте код на планшеті ще раз."


def require_qr_session(session_id: str | None) -> None:
    if not session_id:
        raise HTTPException(status_code=401, detail=QR_MISSING_DETAIL)
    if not manager.get_valid_session(session_id):
        raise HTTPException(status_code=401, detail=QR_REQUIRED_DETAIL)


def require_factory_lan(request: Request) -> None:
    """
    Worker login is LAN-only. Checked BEFORE the QR session: an internet
    client must not even learn whether a QR session id is valid. Management
    logs in through /foreman/request-auth (password + Telegram 2FA), which
    deliberately stays reachable from anywhere.
    """
    if not connection_on_factory_lan(request):
        raise HTTPException(status_code=403, detail=WORKER_LOGIN_LAN_ONLY_DETAIL)


class LoginRequest(BaseModel):
    session_id: str
    contact_info: str
    pin_code: str | None = None


# The flags come from core.security (driven by COOKIE_SECURE), so secure can be
# turned on with a single switch once the plant is on HTTPS. max_age is set
# per login via session_expire_minutes(): a foreman scanning the tablet QR
# must not get a shorter session than the same foreman on a password login.

# To delete a cookie the flags must match the ones it was set with, otherwise the
# browser does not consider it the same cookie and leaves it in place.
COOKIE_DELETE_PARAMS = {k: v for k, v in COOKIE_PARAMS.items() if k != "key"}


@router.post("/register", dependencies=[Depends(RateLimit("auth_register", limit=20, window=3600))])
async def register_worker(
    data: WorkerRegistration,
    response: Response,
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    require_factory_lan(request)
    # Check the QR BEFORE creating the record: otherwise a failed attempt left a
    # half-created worker in the database holding a payroll number.
    require_qr_session(data.session_id)

    worker = await process_registration(data, db)

    minutes = session_expire_minutes(worker.system_role)
    access_token = create_session_token(worker, expires_delta=timedelta(minutes=minutes))
    response.set_cookie(value=access_token, max_age=minutes * 60, **COOKIE_PARAMS)

    return {
        "status": "success",
        "worker_name": worker.full_name,
        "worker_id": worker.unique_code,
        "role": worker.system_role,
    }


@router.post("/login", dependencies=[Depends(RateLimit("auth_login", limit=30, window=600))])
async def login_worker(
    data: LoginRequest,
    response: Response,
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    require_factory_lan(request)
    require_qr_session(data.session_id)

    worker = await process_login(data.contact_info, db, data.session_id)

    minutes = session_expire_minutes(worker.system_role)
    access_token = create_session_token(worker, expires_delta=timedelta(minutes=minutes))
    response.set_cookie(value=access_token, max_age=minutes * 60, **COOKIE_PARAMS)

    return {
        "status": "success",
        "worker_name": worker.full_name,
        "worker_id": worker.unique_code,
        "role": worker.system_role,
    }


class KioskUnlockRequest(BaseModel):
    password: str


@router.post(
    "/kiosk-unlock", dependencies=[Depends(RateLimit("kiosk_unlock", limit=10, window=600))]
)
async def unlock_kiosk(data: KioskUnlockRequest, response: Response, request: Request):
    """
    Turn the kiosk password into the cookie that lets a device show a QR.

    LAN-only for the same reason worker login is: the whole point is to bind
    the kiosk role to a device standing in the plant, so there is no case where
    this should answer the internet. Rate-limited because a shared password
    that never locks out is a password someone eventually guesses.
    """
    require_factory_lan(request)

    if not kiosk_password_matches(data.password):
        raise HTTPException(status_code=401, detail="Невірний пароль планшета")

    response.set_cookie(
        value=create_kiosk_token(),
        max_age=KIOSK_SESSION_EXPIRE_MINUTES * 60,
        **KIOSK_COOKIE_PARAMS,
    )
    return {"status": "success"}


@router.get("/check", dependencies=[Depends(RateLimit("auth_check", limit=240, window=600))])
async def check_session(
    request: Request,
    response: Response,
    session_id: str | None = None,
    worker_code: str | None = Cookie(default=None),
    db: AsyncSession = Depends(get_db),
):
    # The phone opened the page from the QR link. Mark the session as scanned: filling
    # in the registration form can take someone a few minutes, and the 120-second
    # window the code is displayed for is not enough for that.
    if session_id:
        manager.claim_session(session_id)

    if not worker_code:
        return {"status": "not_authorized"}

    # Soft check: an expired or forged cookie must not raise 401. Otherwise the frontend
    # shows the error screen forever instead of the registration form, and the only way
    # out is clearing the cookie by hand in the browser.
    decoded = verify_token_safe(worker_code)

    if not decoded:
        response.delete_cookie(key="worker_code", **COOKIE_DELETE_PARAMS)
        return {"status": "not_authorized"}
    target_code, token_version = decoded

    stmt = select(Worker).where(Worker.unique_code == target_code)
    result = await db.execute(stmt)
    worker = result.scalar_one_or_none()

    # A revoked session is treated exactly like a forged one: clear the cookie
    # so the phone falls back to the login form instead of an error screen.
    if worker and not session_matches(worker, token_version):
        worker = None

    # The fourth place the LAN policy has to hold, and the one it was missing:
    # get_current_user, the QR login routes and /ws all check it, but this
    # route answered a worker cookie from anywhere — confirming it valid and
    # returning name, payroll number, role and the full permission list, and
    # with a session_id it unlocked the tablet and issued a print token.
    # A worker's whole credential is a QR scan, so it is honoured on the plant
    # LAN only; management (password + Telegram 2FA) works from anywhere.
    # The cookie is NOT cleared: the same worker walking back into the plant
    # must find their session intact, exactly as get_current_user leaves it.
    if (
        worker
        and worker.system_role not in password_2fa_roles()
        and not connection_on_factory_lan(request)
    ):
        raise HTTPException(status_code=403, detail=WORKERS_LAN_ONLY_DETAIL)

    if worker:
        if session_id:
            try:
                today_prints = await get_today_prints(db, worker.id)
                await manager.send_auth_success(
                    session_id, worker.unique_code, worker.full_name, today_prints
                )
            except Exception as e:
                logger.warning(f"WS Error: {e}")

        return {
            "status": "success",
            "worker_name": worker.full_name,
            "worker_id": worker.unique_code,
            "role": worker.system_role,
            "has_tg": bool(worker.tg_chat_id),
            "permissions": [p.value for p in permissions_for(worker)],
        }
    else:
        response.delete_cookie(key="worker_code", **COOKIE_DELETE_PARAMS)
        return {"status": "not_authorized"}


@router.get("/role-notice", dependencies=[Depends(RateLimit("role_notice", limit=120, window=600))])
async def get_role_notice(current_user: Worker = Depends(get_current_user)):
    """
    «Вашу роль змінено: X → Y», if anything is waiting for this person.

    Why it is a route and not a field on the two session answers: a promotion
    is read through /foreman/check-session and a demotion through /auth/check,
    the person's role having moved them from one door to the other. One
    endpoint behind get_current_user answers for both, so the frontend needs a
    single component instead of two readers of two different caches.

    Under /api/v1/auth/, which the frontend exempts from its global 401 handler
    — and that is the right home for it. A cosmetic poll that has outlived its
    cookie must not be what signs somebody out mid-shift.
    """
    if not current_user.role_notice_from:
        return {"notice": None}

    old_role = cast(str, current_user.role_notice_from)
    new_role = cast(str, current_user.system_role)
    return {
        "notice": {
            "from": old_role,
            "from_label": role_label(old_role),
            "to": new_role,
            "to_label": role_label(new_role),
            "at": current_user.role_notice_at.isoformat() if current_user.role_notice_at else None,
        }
    }


@router.post(
    "/role-notice/ack", dependencies=[Depends(RateLimit("role_notice_ack", limit=60, window=600))]
)
async def ack_role_notice(
    db: AsyncSession = Depends(get_db), current_user: Worker = Depends(get_current_user)
):
    """The person has read the notice. Both columns clear together — a date
    with no role behind it would render as «... → HR-Менеджер» forever."""
    current_user.role_notice_from = None
    current_user.role_notice_at = None
    await db.commit()
    return {"status": "success"}


@router.post("/logout")
async def logout(response: Response):
    response.delete_cookie(key="worker_code", **COOKIE_DELETE_PARAMS)
    return {"status": "success", "message": "Вихід виконано"}
