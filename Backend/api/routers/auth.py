import logging
from datetime import timedelta

from fastapi import APIRouter, Cookie, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select

from core.netpolicy import (
    WORKER_LOGIN_LAN_ONLY_DETAIL,
    WORKERS_LAN_ONLY_DETAIL,
    connection_on_factory_lan,
)
from core.ratelimit import RateLimit, client_ip
from core.role_registry import password_2fa_roles, role_label
from core.security import (
    COOKIE_DELETE_PARAMS,
    COOKIE_PARAMS,
    KIOSK_COOKIE_PARAMS,
    KIOSK_SESSION_EXPIRE_MINUTES,
    create_kiosk_token,
    create_session_token,
    get_current_user,
    kiosk_device_id,
    kiosk_password_matches,
    payroll_number,
    permissions_for,
    session_expire_minutes,
    session_matches,
    verify_token_safe,
)
from database.config import get_db
from database.models import AdminActionLog, Worker
from services.auth_service import (
    get_today_prints,
    identify_contact,
    issue_login_ticket,
    issue_telegram_ticket,
    process_login,
)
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


async def require_qr_session(session_id: str | None) -> None:
    if not session_id:
        raise HTTPException(status_code=401, detail=QR_MISSING_DETAIL)
    if not await manager.get_valid_session(session_id):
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


# There is no /register here any more, and that is the point.
#
# Self-registration from a phone was the only path that spent a QR code without
# anybody signing in, and it spent it in the most common case of all: a phone
# that already holds a session opens the QR link, /auth/check recognises the
# cookie, unlocks the tablet and burns the code — and the «Реєстрація» button
# still on screen then answered «QR-код недійсний» (owner report, 19.08.2026).
#
# It was also redundant. A new hire is entered by whoever is standing next to
# them — the foreman's «Штат» tab or the control panel, both on
# admin_service.create_worker_manually — where the payroll number is assigned by
# the system and REGISTER_WORKERS says who may do it. A worker's phone needs one
# thing from the QR: to be let in, automatically (owner's decision, 19.08.2026).
@router.post("/login", dependencies=[Depends(RateLimit("auth_login", limit=30, window=600))])
async def login_worker(
    data: LoginRequest,
    response: Response,
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    require_factory_lan(request)
    await require_qr_session(data.session_id)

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


class IdentifyRequest(BaseModel):
    # Phone or email; the service decides which by looking for an «@».
    contact: str = Field(min_length=3, max_length=120)
    # The scanned QR code, when the browser has one. It is not a credential
    # here — /auth/login still checks it properly — it is what tells this route
    # the person is standing at a tablet in the plant, which is the only place
    # a worker's Telegram link may be handed out. See below.
    session_id: str | None = None


@router.post("/identify", dependencies=[Depends(RateLimit("auth_identify", limit=20, window=600))])
async def identify(data: IdentifyRequest, request: Request, db: AsyncSession = Depends(get_db)):
    """Which door this contact opens — the whole of the new login screen.

    Three answers leave here, not four. `management` and `promoted` are told
    apart because phone numbers do not run in sequence, so knowing that a
    number belongs to a manager is not the directory that sequential payroll
    numbers would be — and because a promoted person who is told nothing has
    no screen left that can help them.

    A worker and a stranger get one answer with identical fields, and that is
    the point: otherwise the login form becomes a way to ask «does this person
    work here», answered for any phone number in the country.

    The one thing a worker gets that a stranger does not is the bot link, and
    only with a live QR code on the plant LAN — because redeeming that link
    binds a Telegram chat to the account and greets it by name and payroll
    number. Off the LAN that would be a lookup service for anybody holding
    somebody else's phone number; at the tablet it is the person themselves,
    already proving it the way every worker proves it here.
    """
    outcome, worker = await identify_contact(data.contact, db)

    if worker is not None and outcome in ("management", "promoted"):
        # A promoted account has no password yet, so the bot has nothing to
        # check and must not be handed a pre-filled number. Its screen says so
        # in words instead.
        ticket = await issue_login_ticket(worker) if outcome == "management" else None
        return {
            "status": "success",
            "outcome": outcome,
            "login_ticket": ticket,
            "telegram_ticket": (
                await issue_telegram_ticket(worker) if outcome == "management" else None
            ),
            "role_label": role_label(worker.system_role),
        }

    telegram_ticket = None
    if (
        worker is not None
        and connection_on_factory_lan(request)
        and await manager.get_valid_session(data.session_id)
    ):
        telegram_ticket = await issue_telegram_ticket(worker)

    return {
        "status": "success",
        "outcome": "telegram",
        "login_ticket": None,
        "telegram_ticket": telegram_ticket,
        "role_label": None,
    }


class KioskUnlockRequest(BaseModel):
    password: str


@router.post(
    "/kiosk-unlock", dependencies=[Depends(RateLimit("kiosk_unlock", limit=10, window=600))]
)
async def unlock_kiosk(
    data: KioskUnlockRequest,
    response: Response,
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    """
    Turn the kiosk password into the cookie that lets a device show a QR.

    LAN-only for the same reason worker login is: the whole point is to bind
    the kiosk role to a device standing in the plant, so there is no case where
    this should answer the internet. Rate-limited because a shared password
    that never locks out is a password someone eventually guesses.

    Both outcomes reach the journal. One password is shared by every tablet in
    the plant, so «who unlocked a kiosk» has no answer beyond an address and a
    time — and without those written down, a password that has been passed
    around leaves no trace at all. The failures matter more than the successes:
    a run of them from one address is somebody trying passwords, and the rate
    limiter alone would only slow that down quietly.
    """
    require_factory_lan(request)
    address = client_ip(request)

    if not kiosk_password_matches(data.password):
        db.add(
            AdminActionLog(
                admin_name=f"Планшет {address}",
                action_type="Планшет",
                description="Невдала спроба розблокувати екран QR — невірний пароль.",
            )
        )
        await db.commit()
        raise HTTPException(status_code=401, detail="Невірний пароль планшета")

    token = create_kiosk_token()
    db.add(
        AdminActionLog(
            admin_name=f"Планшет {address}",
            action_type="Планшет",
            description=f"Екран QR розблоковано (пристрій {kiosk_device_id(token)}).",
        )
    )
    await db.commit()

    response.set_cookie(
        value=token,
        max_age=KIOSK_SESSION_EXPIRE_MINUTES * 60,
        **KIOSK_COOKIE_PARAMS,
    )
    return {"status": "success"}


def qr_session_subject(request: Request) -> str:
    """
    Count /auth/check against the QR session, and only then against the address.

    The plant reaches the internet through one NAT hairpin, so every phone in
    every shop arrives from the same address: an address counter is one counter
    for the whole factory, and the person who trips it is never the person who
    filled it. Since this route is also what keeps a scanned code alive, a 429
    here does not merely delay somebody — it lets their code die.

    Session ids are server-minted and unguessable, so nobody can hide behind a
    stranger's counter. Inventing ids to spread the load is bounded by the
    per-address ceiling stacked underneath.
    """
    session_id = request.query_params.get("session_id")
    return f"qr:{session_id}" if session_id else client_ip(request)


@router.get(
    "/check",
    dependencies=[
        Depends(RateLimit("auth_check", limit=240, window=600, key_by=qr_session_subject)),
        # The flood ceiling, sized for the whole plant behind one address rather
        # than for one phone. It exists to bound the key space above, not to
        # police normal use.
        Depends(RateLimit("auth_check_ip", limit=3000, window=600)),
    ],
)
async def check_session(
    request: Request,
    response: Response,
    session_id: str | None = None,
    worker_code: str | None = Cookie(default=None),
    db: AsyncSession = Depends(get_db),
):
    # The phone opened the page from the QR link. Push the expiry out on every
    # poll, not just the first: walking from the tablet to a quiet corner, being
    # stopped on the way, or simply reading the screen slowly all used to run out
    # a window that started counting down the moment the code was scanned.
    #
    # The answer is reported as `qr_valid`, and that is the point of returning
    # it: a code stays in the address bar long after it has died, so a browser
    # reopened from history — the next person on a shared laptop, days later —
    # showed a login form wired to a code the server would refuse. They typed a
    # phone number, pressed «Продовжити» and got «QR-код застарів» thrown at
    # them for something they had never done (owner report, 26.08.2026). The
    # screen can now know that before anybody types.
    #
    # None, not False, when nothing was scanned: a phone opened from its
    # home-screen icon carries no code, so «the code is dead» is not an answer
    # about it -- there is no code to be dead, and nothing to apologise for.
    qr_valid: bool | None = None
    if session_id:
        qr_valid = await manager.claim_session(session_id)

    if not worker_code:
        return {"status": "not_authorized", "qr_valid": qr_valid}

    # Soft check: an expired or forged cookie must not raise 401. Otherwise the frontend
    # shows the error screen forever instead of the registration form, and the only way
    # out is clearing the cookie by hand in the browser.
    decoded = verify_token_safe(worker_code)

    if not decoded:
        response.delete_cookie(key="worker_code", **COOKIE_DELETE_PARAMS)
        return {"status": "not_authorized", "qr_valid": qr_valid}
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
                    session_id, payroll_number(worker), worker.full_name, today_prints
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
            "qr_valid": qr_valid,
        }
    else:
        response.delete_cookie(key="worker_code", **COOKIE_DELETE_PARAMS)
        return {"status": "not_authorized", "qr_valid": qr_valid}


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

    old_role = current_user.role_notice_from
    new_role = current_user.system_role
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
