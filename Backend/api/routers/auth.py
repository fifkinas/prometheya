import logging
from datetime import date, timedelta
from typing import Any, Literal

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Cookie,
    Depends,
    Header,
    HTTPException,
    Query,
    Request,
    Response,
)
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select

from api.routers.production import bind_gate, count_refusals, station_gate
from core import door_budget, geo_signal
from core.home_session import home_login_enabled, read_auth_settings, set_home_cookie
from core.netpolicy import KIOSK_UNSET_DETAIL, require_factory_lan
from core.passwords import password_too_short, store_password
from core.ratelimit import RateLimit, client_ip
from core.role_registry import is_external_role, password_2fa_roles, role_label, role_rank
from core.schemas import AttendanceUpdate
from core.security import (
    ACCESS_TOKEN_EXPIRE_MINUTES,
    COOKIE_DELETE_PARAMS,
    COOKIE_PARAMS,
    DEVICE_COOKIE_PARAMS,
    FLOOR_PROOF_REFUSAL,
    KIOSK_COOKIE_PARAMS,
    KIOSK_SESSION_EXPIRE_MINUTES,
    VIEW_AS_COOKIE_DELETE_PARAMS,
    VIEW_AS_COOKIE_PARAMS,
    cookie_session_subject,
    create_kiosk_token,
    create_session_token,
    floor_proof_required,
    get_current_user,
    is_table_session,
    kiosk_device_id,
    kiosk_password_is_set,
    kiosk_password_matches,
    payroll_number,
    permissions_for,
    promotion_post_label,
    promotion_step,
    refuse_table_session,
    refuse_table_session_profile,
    require_floor_proof,
    resolved_session_id,
    session_expire_minutes,
    session_id_of,
    session_matches,
    verify_token_safe,
    view_as_target,
    viewing_as_of,
)
from core.sessions import (
    device_proved_today,
    extend_session,
    list_for_worker,
    live_session,
    open_session,
    prove_device,
    proved_today,
    revoke_by_jti,
    revoke_one,
    revoke_others,
    session_still_open,
)
from core.stealth import authors_for
from core.timeutils import as_aware, now_kyiv, today_kyiv
from database.config import get_db
from database.models import AdminActionLog, Worker, WorkerDevice, Workplace
from services import (
    canvas_service,
    home_login,
    notification_prefs,
    payments,
    phone_badges,
    production_service,
    productivity,
    request_files,
    self_attendance,
    self_production,
    self_profile,
    station_pin,
    table_login,
    telegram_binding,
    telegram_service,
    ui_settings,
    worker_badges,
    worker_devices,
    worker_journal,
    worker_requests,
)
from services.auth_service import (
    FIRST_WINDOW_CODE_REFUSAL,
    PERSON_SET_A_PASSWORD,
    PROMOTION_WINDOW_SHUT,
    first_password_code_matches,
    identify_contact,
    issue_login_ticket,
    issue_telegram_ticket,
    resolve_login_worker,
    set_first_password,
    spend_first_password_code,
    spend_login_code,
    tell_the_keepers_of_a_password,
)
from services.ws_manager import QrSession, manager

# A child of "prometheya": a bare name propagates to the handler-less root
# and every INFO line silently vanishes from app.log.
logger = logging.getLogger("prometheya.auth_router")
router = APIRouter(prefix="/api/v1/auth", tags=["auth"])

# The only way for a worker to get a session is by scanning the QR code on a
# table's screen in the hall. /login used to hand a token to anyone who knew
# someone else's phone number: session_id was accepted but never checked
# anywhere.
#
# Two strings, because the two cases call for two different actions. A phone
# opened from its home-screen icon or from browser history carries no session
# id at all: that person never scanned anything, and telling them their code
# «застарів» sent them looking for a code they never had — round in circles,
# unable to log in or register (owner report, 19.08.2026).
QR_MISSING_DETAIL = "Щоб увійти, відскануйте QR-код з екрана будь-якого столу в цеху."
QR_REQUIRED_DETAIL = "QR-код недійсний або застарів. Відскануйте новий код з екрана столу."


async def require_qr_session(session_id: str | None) -> None:
    if not session_id:
        raise HTTPException(status_code=401, detail=QR_MISSING_DETAIL)
    if not await manager.get_valid_session(session_id):
        raise HTTPException(status_code=401, detail=QR_REQUIRED_DETAIL)


class LoginRequest(BaseModel):
    session_id: str
    contact_info: str
    pin_code: str | None = None
    # «СК-25»: the position the phone read when the page opened -- `{lat, lon,
    # accuracy_m}` or `{state: "denied" | "unavailable" | "timeout"}`. A
    # recorded signal, never a gate: anything unreadable is simply no reading.
    geo: dict | None = None


async def body_session_subject(request: Request) -> str:
    """Count a login against the QR session it names, and only then the address.

    The body twin of `qr_session_subject` below, and it exists for the same
    reason: the plant reaches the network through one NAT hairpin, so an
    address counter is one counter for the whole factory. Thirty logins in ten
    minutes is an ordinary shift change, and the person who trips it is never
    the person who filled it (audit 26.08.2026, finding M-5).

    A session is the right unit here rather than a consolation prize. A
    table's screen draws a fresh `session_id` after every scan, so at shift
    change fifty workers are fifty counters of one or two — while somebody
    standing at a screen guessing phone numbers stays on the single counter
    they arrived on.

    Reading the body in a dependency is safe and not a trick: Starlette caches
    it on the Request, and the endpoint's own pydantic parsing reads that same
    cache. Anything unreadable falls back to the address — a malformed body is
    the caller's problem to hear about from the route, not a 500 from the
    limiter.

    Inventing session ids to spread the load is bounded by the per-address
    ceiling stacked underneath, exactly as it is for /auth/check.
    """
    try:
        body = await request.json()
    except Exception:
        return client_ip(request)
    session_id = body.get("session_id") if isinstance(body, dict) else None
    return f"qr:{session_id}" if isinstance(session_id, str) and session_id else client_ip(request)


# The flags come from core.security (driven by COOKIE_SECURE), so secure can be
# turned on with a single switch once the plant is on HTTPS. max_age is set
# per login via session_expire_minutes(): a foreman scanning a screen's QR code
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
@router.post(
    "/login",
    dependencies=[
        Depends(RateLimit("auth_login", limit=30, window=600, key_by=body_session_subject)),
        # The flood ceiling, sized for the whole plant behind one address
        # rather than for one phone. It bounds the key space above; it is not
        # there to police a shift change.
        Depends(RateLimit("auth_login_ip", limit=600, window=600)),
    ],
)
async def login_worker(
    data: LoginRequest,
    response: Response,
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    # «СК-24» (P-10/P-11, the owner on «В-63»): no LAN test here any more --
    # worker phones are off the plant's network by design. The code is the
    # proof: minted only to a kiosk on the LAN with a kiosk cookie, and spent
    # (or, for a table's code, taken) at a screen that is on its socket now.
    await require_qr_session(data.session_id)
    code = await manager.sessions.get(data.session_id)
    geo = geo_signal.parse(data.geo)
    if code is not None and code.is_table_code:
        await table_login.refuse_a_taken_code(code)

    worker = await resolve_login_worker(data.contact_info, db, data.session_id)

    # «СК-30»: the code proves a screen, the phone proves the person. A phone
    # this person has no trusted row for spends nothing and gets no session.
    admission = await worker_devices.admit(
        db,
        worker,
        request.cookies.get(DEVICE_COOKIE_PARAMS["key"]),
        request,
        worker_devices.place_of(code.workplace_code if code is not None else None, geo),
    )
    worker_devices.set_device_cookie(response, admission.token)
    if admission.state == worker_devices.PENDING:
        pending, is_new = await worker_devices.open_request(
            worker, admission.device, data.session_id, data.contact_info, geo
        )
        await db.commit()
        if is_new:
            await worker_devices.ask_the_chat(worker, admission.device, pending)
        return _confirm_device_answer(pending)

    return await _finish_login(
        db, request, response, worker, data.session_id, code, geo, admission.device.id
    )


def _confirm_device_answer(pending: worker_devices.DeviceRequest) -> dict[str, object]:
    return {
        "status": "confirm_device",
        "via": pending.via,
        "request_id": pending.request_id,
        "title": worker_devices.CONFIRM_TITLE,
        "line": worker_devices.VIA_LINES[pending.via],
    }


async def _finish_login(
    db: AsyncSession,
    request: Request,
    response: Response,
    worker: Worker,
    session_id: str,
    code: QrSession | None,
    geo: geo_signal.Geo | None,
    device_id: int,
) -> dict[str, object]:
    """The session and the seat of a login whose phone is known.

    Shared by `POST /auth/login` and the poll that completes a confirmed phone.
    """
    table_code = code is not None and code.is_table_code
    # A table's code is not spent by the login: it has to stay this device's
    # until the seat lands («СК-23»), so `seat_at_code` spends it below.
    await spend_login_code(worker, db, session_id, spend=not table_code)

    # A promoted person let in by a screen's code without a password («Х-4»; since
    # «Х-4b» only behind a bound chat or a keeper's stamp) gets a worker's
    # twelve hours, not the post's month: the cookie is a pending one until the
    # promotion screen re-mints it behind the new password.
    minutes = (
        ACCESS_TOKEN_EXPIRE_MINUTES
        if promotion_step(worker) is not None
        else session_expire_minutes(worker.system_role)
    )
    # The device row first, because the cookie has to carry its id: a token
    # naming a session that was never written is a token get_current_user
    # refuses, and the person would be handed a login that does not work.
    # Committed here rather than left to the caller — the spend has already
    # written to this session, and get_db does not commit on the way out.
    #
    # «СК-24»: born proved -- the code above was spent or taken at a live
    # screen -- and with the position the phone sent («СК-25»).
    device = await open_session(
        db,
        worker,
        request,
        timedelta(minutes=minutes),
        proved=True,
        proved_station_code=code.workplace_code if code is not None else None,
        geo=geo,
        device_id=device_id,
    )
    seat: dict | None = None
    if table_code and code is not None:
        # One transaction for the cookie's row and the seat: a code another
        # device took first is refused before anything lands (`CODE_USED`).
        await table_login.take_table_code(session_id, device)
        table_login.note_place(db, worker, code.workplace_code or "", geo)
        seat = await table_login.seat_at_code(db, worker, code)
    else:
        await db.commit()
    access_token = create_session_token(
        worker, expires_delta=timedelta(minutes=minutes), session_id=device
    )
    response.set_cookie(value=access_token, max_age=minutes * 60, **COOKIE_PARAMS)

    return {
        "status": "success",
        "worker_name": worker.full_name,
        "worker_id": worker.unique_code,
        # The card's own id («И-6h»): what a phone compares a table's occupant
        # against, now that no table view carries the payroll number.
        "worker_pk": worker.id,
        "role": worker.system_role,
        # «СК-23»: what the table's code did -- None for the wall kiosk's code
        # and for a promoted person on the way to a password.
        "seated": bool(seat and seat["result"] == table_login.BOUND),
        "seat": seat,
    }


def _device_request_subject(request: Request) -> str:
    """Count a poll against its request: the plant is one address behind its NAT."""
    return f"req:{request.path_params.get('request_id', '')}"


@router.get(
    "/device-status/{request_id}",
    dependencies=[
        Depends(RateLimit("device_status", limit=240, window=600, key_by=_device_request_subject)),
        # The flood ceiling for invented ids, sized like /auth/check's.
        Depends(RateLimit("device_status_ip", limit=3000, window=600)),
    ],
)
async def device_status(
    request_id: str,
    request: Request,
    response: Response,
    db: AsyncSession = Depends(get_db),
):
    """The waiting phone asks whether somebody has vouched for it («СК-30»).

    Public, because the phone has no session yet; the phone's own cookie is the
    gate, so a request id alone completes nothing. Anything but the phone that
    asked hears what a dead id hears. On a yes the login completes here with the
    held code while it lives, and otherwise the next scan logs in at once.

    `trusted` on an expired answer says which of the two a rescan will meet.
    """
    expired = {"status": "expired", "detail": worker_devices.RESCAN, "trusted": False}
    pending = await worker_devices.load_request(request_id)
    if pending is None:
        return expired
    device_cookie = request.cookies.get(DEVICE_COOKIE_PARAMS["key"])
    row = await worker_devices.phone_of_request(db, pending, device_cookie)
    if row is None:
        return expired

    state = worker_devices.state_of(row)
    if state == worker_devices.REVOKED:
        return {"status": "denied", "detail": worker_devices.DENIED_DETAIL}
    if state == worker_devices.PENDING:
        # Waiting is the phone's page being open: the code stays alive for as
        # long as a claim may keep it, and the «СК-31» cap holds over that.
        await manager.claim_session(pending.session_id)
        return {
            "status": "pending",
            "via": pending.via,
            "title": worker_devices.CONFIRM_TITLE,
            "line": worker_devices.VIA_LINES[pending.via],
        }

    expired_trusted = {**expired, "trusted": True}
    # One poll completes the login; a second one at the same instant lost.
    if await worker_devices.take_request(request_id) is None:
        return expired_trusted
    code = await manager.sessions.get(pending.session_id)
    if code is None:
        return expired_trusted
    try:
        if code.is_table_code:
            await table_login.refuse_a_taken_code(code)
        worker = await resolve_login_worker(pending.contact, db, pending.session_id)
        if worker.id != pending.worker_id:
            return expired_trusted
        row.last_seen_at = now_kyiv()
        answer = await _finish_login(
            db,
            request,
            response,
            worker,
            pending.session_id,
            code,
            geo_signal.parse(pending.geo),
            row.id,
        )
    except HTTPException as refusal:
        # The person is vouched for and the row says so; only this code is lost.
        await db.rollback()
        logger.info("Confirmed phone needs a new code: %s", refusal.status_code)
        return expired_trusted
    if device_cookie:
        worker_devices.set_device_cookie(response, device_cookie)
    return answer


class IdentifyRequest(BaseModel):
    # Phone or email; the service decides which by looking for an «@».
    contact: str = Field(min_length=3, max_length=120)
    # The scanned QR code, when the browser has one. Since «СК-54» it changes
    # no answer here (the hall road is gone); it stays the rate limit's key,
    # so a browser with a code is counted by its code, not its address.
    session_id: str | None = None


@router.post(
    "/identify",
    dependencies=[
        # `session_id` is optional on this route, so a browser with no scanned
        # code falls back to the address — which is the shape worth limiting
        # there anyway: probing contacts with no code in hand is the abuse case.
        Depends(RateLimit("auth_identify", limit=20, window=600, key_by=body_session_subject)),
        Depends(RateLimit("auth_identify_ip", limit=400, window=600)),
    ],
)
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

    The bot link is not handed out here to either of them any more («СК-32»,
    F5). Redeeming it binds a chat to the account, and a phone number plus a
    photo of a screen is not somebody's second factor: a worker asks for the link
    in the cabinet, on a session proved today (`POST /auth/profile/telegram-link`).

    A password account with no password hears «вас підвищено» only inside the
    hour a keeper opened with the code («СК-54», P-187.4), a partner and a
    plant account alike; a table's code no longer changes the answer.
    """
    outcome, worker = await identify_contact(data.contact, db)
    # «СК-45», D4: a fact about the plant, never about a person — the same
    # value on all three answers, so it tells nobody what the contact is.
    home_flag = home_login_enabled(await read_auth_settings(db))

    if worker is not None and outcome in ("management", "promoted"):
        # `promoted` gets a login ticket too, since 28.08.2026: it is what
        # /auth/set-first-password takes, and the screen behind it is now a
        # password form rather than a page of instructions ending in
        # «зверніться до керівника». The ticket is still an opaque ten-minute
        # stand-in for the payroll number, so what the browser learns is
        # unchanged.
        #
        # No Telegram ticket, though — and since 04.09.2026 not from
        # set-first-password either, which used to mint one once the password
        # existed. That link binds a chat to an account, and everything this
        # side of it knows about the caller is that they typed a phone number.
        # Handing it over would give whoever that is the second factor as well
        # as the first; the bot's own door asks for a payroll number instead.
        return {
            "status": "success",
            "outcome": outcome,
            "login_ticket": await issue_login_ticket(worker),
            "telegram_ticket": (
                await issue_telegram_ticket(worker) if outcome == "management" else None
            ),
            "role_label": role_label(worker.system_role),
            # Which of the two ways to have no password this is. Both look
            # identical from here — no hash, no pin — and the screen has to
            # say «вас підвищено» to one and «ваш пароль скинуло керівництво»
            # to the other.
            "password_reset": outcome == "promoted" and bool(worker.password_reset_required),
            "home_login": home_flag,
        }

    return {
        "status": "success",
        "outcome": "telegram",
        "login_ticket": None,
        "telegram_ticket": None,
        "role_label": None,
        "password_reset": False,
        "home_login": home_flag,
    }


class FirstPasswordRequest(BaseModel):
    ticket: str = Field(min_length=1, max_length=200)
    # The length floor is the service's (`core.passwords.password_too_short`,
    # «M2-20k»): it answers with a sentence the screen can show, where a
    # Field floor would answer with a 422 nobody reads.
    password: str = Field(min_length=1, max_length=72)
    # The keeper's one-time code («СК-32»). Empty is a refusal, said by the service.
    code: str = Field(default="", max_length=16)


@router.post(
    "/set-first-password",
    dependencies=[
        # Tighter than /identify, because this one writes a credential. The
        # ticket is already a ten-minute secret; the limit is what stops a
        # stolen one being used to hammer the route.
        Depends(RateLimit("set_first_password", limit=10, window=600)),
    ],
)
async def set_first_password_route(
    data: FirstPasswordRequest,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
):
    """A newly promoted manager, or one whose password was reset, chooses one.

    No cookie leaves here, and that is deliberate rather than an omission: the
    account is not signed in until Telegram is bound, which is a rule
    `get_current_user` enforces on every request.

    Nor does the binding link, any more. It used to: the answer carried a
    `telegram_ticket`, so the person went password → Telegram → in without ever
    being told to find their director. The trouble is who «the person» is. The
    only thing this route knows about the caller is that they held a ticket
    minted for a phone number, and if that was not its owner then handing back
    the binding link gives the same stranger the second factor in the same
    breath — the one thing standing behind the password they just set. So the
    screen sends them to the bot the ordinary way, with their payroll number,
    which is a thing the account's owner knows and a stranger does not.
    """
    await set_first_password(
        data.ticket, data.password, db, background_tasks, one_time_code=data.code
    )
    return {"status": "success"}


class KioskUnlockRequest(BaseModel):
    password: str
    # «СК-28»: the station's table, when the lock card stands at one. The
    # cookie is then bound to it; a station page with no table yet sends none.
    code: str | None = Field(default=None, max_length=64)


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

    «СК-28»: a station's lock card sends its table's code, and the cookie is
    bound to that table (`tbl`) -- the server's own record of where the
    password was typed, which is what a backdated bench time is believed by
    (`api/routers/production.bench_tid`). An unknown table is refused before
    any cookie is minted. Without a code the cookie is unbound, as before.
    """
    require_factory_lan(request)
    address = client_ip(request)

    if not kiosk_password_matches(data.password):
        db.add(
            AdminActionLog(
                admin_name=f"Планшет {address}",
                action_type="Планшет",
                description="Невдала спроба розблокувати екран QR - невірний пароль.",
            )
        )
        await db.commit()
        # M2-21a: with none in force every gate is locked and no typed word can
        # open it, so the lock screen asks for the password to be set instead.
        raise HTTPException(
            status_code=401,
            detail="Невірний пароль планшета" if kiosk_password_is_set() else KIOSK_UNSET_DETAIL,
        )

    table: Workplace | None = None
    if data.code is not None:
        wanted = data.code.strip().lower()
        table = (
            await db.execute(select(Workplace).where(Workplace.code == wanted))
        ).scalar_one_or_none()
        if table is None:
            raise HTTPException(
                status_code=404,
                detail=production_service.UNKNOWN_WORKPLACE.format(code=data.code.strip()),
            )

    token = create_kiosk_token(table=table.code if table is not None else None)
    where = f" на столі «{table.label_uk}»" if table is not None else ""
    db.add(
        AdminActionLog(
            admin_name=f"Планшет {address}",
            action_type="Планшет",
            description=f"Екран QR розблоковано{where} (пристрій {kiosk_device_id(token)}).",
        )
    )
    await db.commit()

    response.set_cookie(
        value=token,
        max_age=KIOSK_SESSION_EXPIRE_MINUTES * 60,
        **KIOSK_COOKIE_PARAMS,
    )
    return {"status": "success"}


async def station_number_subject(request: Request) -> str:
    """Count a table-PIN attempt against the payroll number it names («З-5b»).

    The address counter alone is per station PC, and there are sixteen of
    them. Sixteen addresses at ten tries each cover every four-digit PIN
    of one person in an evening; a counter on the number caps that person's
    guesses however many machines type them (review of 11.09.2026).

    Every number counts, the unknown ones too, so a 429 says nothing about
    which numbers exist. Anything that cannot be a payroll number shares one
    key: it cannot name anybody, and the address counter already bounds how
    many such keys one machine can mint. Read from the body the way
    `body_session_subject` reads it.
    """
    try:
        body = await request.json()
    except Exception:
        return "number:?"
    number = body.get("payroll_number") if isinstance(body, dict) else None
    if not isinstance(number, str):
        return "number:?"
    number = number.strip()
    if not number or len(number) > station_pin.NUMBER_MAX:
        return "number:?"
    return f"number:{number}"


# «СК-55» E2: the per-number counter counts misses only. The hit is taken at
# the door, as every bucket's is, and `station_login` hands it back once the
# digits proved right, so a person who typed them right is never refused by
# their own earlier entries and nine misses still leave the right one in.
STATION_NUMBER_LIMIT = RateLimit(
    "station_login_number", limit=10, window=3600, key_by=station_number_subject
)


class StationLoginRequest(BaseModel):
    # Loose on purpose, like the production bodies: a missing or empty field is
    # a wrong number or a wrong PIN, answered with the one refusal, not a
    # pydantic list in English on the station's screen.
    payroll_number: str = ""
    pin: str = ""
    workplace_code: str
    displace: bool = False
    # The sitting the station showed before «Пересісти сюди», as on the phone's
    # /production/bind; the person's id is what a page from before «Ж-15c» sends.
    expected_seat_id: int | None = None
    expected_occupant_id: int | None = None


@router.post(
    "/station-login",
    dependencies=[
        # The STATION gate first, then the counter: a request from outside the
        # plant or from a device that is not a station never reaches a guess.
        Depends(station_gate),
        Depends(RateLimit("station_login", limit=10, window=600)),
        # Per person, whichever machine types the digits; see the key. Misses
        # only: a right entry is handed back below.
        Depends(STATION_NUMBER_LIMIT),
    ],
)
async def station_login(
    data: StationLoginRequest,
    response: Response,
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    """Take a table at the station itself: payroll number plus the table PIN («З-5b»).

    Gated as a station is (factory LAN, then the kiosk cookie), so once a kiosk
    password is set a phone on the plant Wi-Fi cannot type digits into this
    route; while none is set the gate is open to every LAN device, as it is for
    the rest of the station routes. Ten attempts per ten minutes per address,
    ten misses per hour per payroll number (a right entry is handed back,
    «СК-55»), and every failure is the one sentence.

    Success is `production_service.bind_worker` with the phone's semantics
    exactly -- a free table is taken, an occupied one is answered `occupied`
    with who, and `displace` with the occupant the station showed takes it.
    The answer is the bind result, unchanged.

    Only a `bound` answer signs anybody in: a `worker_sessions` row labelled
    «Стіл {code}» and the worker cookie for twelve hours. An `occupied` answer
    leaves nothing behind, so «Скасувати» on the station leaves no session on a
    shared PC; the station sends the digits again with `displace`. A post that
    signs in with a password and Telegram is seated and not signed in -- see
    `station_pin.may_hold_station_cookie`.
    """
    worker = await station_pin.authenticate(db, data.payroll_number, data.pin)
    # The digits were right: this entry was no guess («СК-55», E2).
    await STATION_NUMBER_LIMIT.refund(request)
    result = await production_service.bind_worker(
        db,
        worker,
        data.workplace_code,
        data.displace,
        data.expected_occupant_id,
        expected_seat_id=data.expected_seat_id,
    )
    if result["result"] == "bound" and station_pin.may_hold_station_cookie(worker):
        lifetime = station_pin.STATION_SESSION_LIFETIME
        device = await station_pin.open_station_session(
            db, worker, request, result["workplace"]["code"]
        )
        await db.commit()
        token = create_session_token(worker, expires_delta=lifetime, session_id=device)
        response.set_cookie(value=token, max_age=int(lifetime.total_seconds()), **COOKIE_PARAMS)
    return {"status": "success", "data": result}


class StationBadgeRequest(BaseModel):
    # The scanned text as the wedge typed it; the service decides whether it
    # is a badge at all, and every miss is the one sentence.
    code: str = ""
    workplace_code: str
    displace: bool = False
    expected_seat_id: int | None = None
    expected_occupant_id: int | None = None
    # «КЯ-7»: the second scan of the holder's own badge at the table they hold,
    # 2–15 s after the first one was answered `held`. Frees the table.
    release: bool = False


@router.post(
    "/station-badge",
    dependencies=[
        Depends(station_gate),
        # A dead badge is counted for the table it was shown at («СК-2»).
        Depends(count_refusals),
        # A seat change is a scan, not a guess: 83 random bits leave nothing to
        # count per badge, so the one counter is per address, wide enough for a
        # table that changes hands at every break.
        Depends(RateLimit("station_badge", limit=30, window=600)),
    ],
)
async def station_badge(
    data: StationBadgeRequest,
    response: Response,
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    """Take a table by scanning one's badge at it («Т-1», 03.10.2026).

    The table PIN's route without the typing: the same gate, the same
    `bind_worker` (free → taken, occupied → `occupied` with who, `displace`
    with the occupant the screen showed → taken), and on `bound` the same
    twelve-hour «Стіл {code}» session -- or none, for a post that signs in
    with a password and Telegram. A revoked, unknown or archived badge is the
    one sentence, `worker_badges.BADGE_REFUSED`.

    «КЯ-7» (25.10.2026): the holder's own badge at the table they hold is
    answered `held` with the sentence that a second scan frees it, and is
    otherwise the `bound` it was before: the seat stays, the station session
    and the journal line are written as for any badge sign-in. The second
    scan comes with `release` and frees the table (reason `badge`, the station
    session ended, a journal line); a `release` from somebody who no longer
    holds this table is an ordinary badge scan. Another person's badge is the
    take-over it always was.

    «Т-9» (06.11.2026): a phone's code is claimed at the read
    (`phone_badges.claim`). A new seat and a release spend it; `occupied` and
    `held` keep it, so «Пересісти сюди» and the release send the same digits
    again; a seat `bind_worker` refused hands it back, so the person can scan
    the right table with the same card.

    «Т-10» (06.11.2026, plan P-74): the claim is held by the KIOSK that first
    read the code (`phone_badges.claim_holder`: the cookie's device id), not by
    the table the body names, which is any kiosk's word. A second step from
    another kiosk is refused before anything is seated, freed, journalled or
    signed in. Only a stack whose gate admits requests without a cookie falls
    back to the table code.
    """
    claimer = phone_badges.claim_holder(request.cookies.get("kiosk_token"), data.workplace_code)
    holder = await worker_badges.authenticate_badge(db, data.code, claimer)
    worker, phone_code = holder.worker, holder.phone_code
    released: dict[str, Any] | None = None
    try:
        if data.release:
            released = await production_service.release_by_badge(db, worker, data.workplace_code)
        if released is None:
            held = await production_service.holds_table(db, worker, data.workplace_code)
            result = await production_service.bind_worker(
                db,
                worker,
                data.workplace_code,
                data.displace,
                data.expected_occupant_id,
                expected_seat_id=data.expected_seat_id,
            )
    except Exception:
        # Nothing was seated or freed: the code is the person's again.
        if phone_code is not None:
            await phone_badges.unclaim(phone_code, claimer)
        raise
    if released is not None:
        if phone_code is not None:
            await phone_badges.spend(phone_code)
        return {"status": "success", "data": released}
    if result["result"] != "bound":
        return {"status": "success", "data": result}
    # A new seat spends the code; `held` keeps it for the scan that frees the table.
    if phone_code is not None and not held:
        await phone_badges.spend(phone_code)
    if held:
        result = {
            **result,
            "result": "held",
            "release_hint": True,
            "message": production_service.BADGE_HELD,
        }
    workplace = result["workplace"]
    worker_journal.record(
        db,
        worker_id=worker.id,
        actor_name=worker.full_name,
        action_type="other",
        details=(
            f"Увійшов бейджем{' з телефону' if holder.from_phone else ''} на столі "
            f"«{workplace.get('label_uk') or workplace['code']}»"
        ),
    )
    if station_pin.may_hold_station_cookie(worker):
        lifetime = station_pin.STATION_SESSION_LIFETIME
        device = await station_pin.open_station_session(db, worker, request, workplace["code"])
        await db.commit()
        token = create_session_token(worker, expires_delta=lifetime, session_id=device)
        response.set_cookie(value=token, max_age=int(lifetime.total_seconds()), **COOKIE_PARAMS)
    else:
        await db.commit()
    return {"status": "success", "data": result}


@router.get(
    "/my-badge",
    dependencies=[
        # By session, not by the default address: the whole hall leaves through
        # one, and a badge open on one phone asks every 90 s by itself.
        Depends(
            RateLimit(
                "my_badge",
                limit=12,
                window=600,
                key_by=cookie_session_subject,
                message=phone_badges.RATE_LIMITED,
            )
        ),
    ],
)
async def my_badge(
    request: Request,
    response: Response,
    current_user: Worker = Depends(refuse_table_session_profile),
):
    """A one-time badge code for the phone that asks («Т-7»): one read or 90 seconds.

    A GET that mints, so `no-store`, and the route refuses a table session: a
    badge at a shared screen must not buy a code that seats its finder again.
    `get_current_user` answers a view-as session with the person being viewed,
    and a director must not hold a code that seats somebody else.
    """
    response.headers["Cache-Control"] = "no-store"
    if getattr(request.state, "viewing_as", None) is not None:
        raise HTTPException(status_code=403, detail=phone_badges.VIEW_AS_REFUSED)
    if not phone_badges.offered_to(current_user):
        raise HTTPException(status_code=403, detail=phone_badges.NOT_OFFERED)
    return {"status": "success", "data": await phone_badges.mint(current_user)}


class StationPinRequest(BaseModel):
    # None clears the PIN. A string is checked by the service, which refuses
    # in Ukrainian what pydantic would refuse in English.
    pin: str | None = None


@router.get(
    "/station-pin", dependencies=[Depends(RateLimit("my_station_pin", limit=240, window=600))]
)
async def my_station_pin(current_user: Worker = Depends(get_current_user)):
    """Whether this account has a table PIN, and since when. Never the digits."""
    return {"status": "success", "data": station_pin.pin_state(current_user)}


@router.put(
    "/station-pin",
    dependencies=[Depends(RateLimit("my_station_pin_write", limit=20, window=600))],
)
async def set_my_station_pin(
    data: StationPinRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(refuse_table_session_profile),
):
    """Set or clear one's own table PIN («Мій профіль» → «Налаштування»).

    The current session is the whole of the authority, as for the profile's
    two contacts: it is the caller's own account. No permission, and the old
    PIN is not asked for -- somebody who forgot it must be able to set a new
    one from the phone they are already signed in on.

    Never from a table session («Т-1»): that session is a badge or a PIN at a
    shared screen, and a badge picked up off the floor must not buy the
    finder a PIN of their own that outlives the badge's revocation. Nor from a
    fresh session that did not come from a trusted phone («СК-30», F1's minimum).
    """
    await worker_devices.refuse_fresh_session(db, session_id_of(request), current_user)
    state = await station_pin.set_pin(db, current_user, data.pin, actor=current_user)
    return {"status": "success", "data": state}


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
    # The second cookie of «К-N15». Absent on every ordinary request, and
    # ignored here unless it names this very person and this very device.
    view_as: str | None = Cookie(default=None),
    # «СК-25»: the position the phone read when the page opened, sent with the
    # claim -- a point, or the reason there is none. Never a gate, so the header
    # carries no length limit here: `from_header` reads an overlong one as no
    # reading rather than answering 422.
    # «СК-33»: it rides `X-Geo`, which no access log writes. The four query
    # parameters stay for the tabs left open from the last deploy and go in the
    # next one.
    x_geo: str | None = Header(default=None, alias="X-Geo"),
    geo_lat: str | None = Query(default=None, max_length=32),
    geo_lon: str | None = Query(default=None, max_length=32),
    geo_accuracy_m: str | None = Query(default=None, max_length=32),
    geo_state: str | None = Query(default=None, max_length=16),
    db: AsyncSession = Depends(get_db),
):
    # The phone opened the page from the QR link. Push the expiry out on every
    # poll, not just the first: walking from the screen to a quiet corner, being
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
    # «СК-31»: the claim slides the code's expiry only up to its absolute life,
    # so polling this route without a cookie can no longer keep a code alive.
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

    stmt = select(Worker).where(Worker.unique_code == decoded.code)
    result = await db.execute(stmt)
    worker = result.scalar_one_or_none()

    # A revoked session is treated exactly like a forged one: clear the cookie
    # so the phone falls back to the login form instead of an error screen.
    if worker and not session_matches(worker, decoded.version):
        worker = None
    # And the same for a device that was signed out from the «Пристрої» list.
    # This route does not go through get_current_user, so the per-device check
    # has to be repeated here — it answers name, payroll number, role and the
    # whole permission list, and with a session_id it signs in at a screen.
    if worker and not await session_still_open(db, decoded.session_id, worker.id):
        worker = None

    # The LAN rule that stood here -- a worker's cookie answered only on the
    # plant network -- left with «СК-24» (P-10/P-11, the owner on «В-63»):
    # worker phones are off the LAN by design, and this route answers the
    # person's own name and rights from anywhere for the cookie's 12 h, like
    # every cabinet read. What it can DO with a scanned code is held by the
    # code itself: a table's code is taken by this device at a live screen
    # before anything is seated, and a plain code (drawn before «СК-9b», or
    # by a test) is spent at one.
    pending = promotion_step(worker) if worker else None
    device_sid = decoded.session_id if worker else None
    geo = geo_signal.from_header(x_geo) or geo_signal.from_query(
        geo_lat, geo_lon, geo_accuracy_m, geo_state
    )
    table: QrSession | None = None
    seat: dict | None = None
    proved_now = False
    if worker and device_sid and session_id and qr_valid and not view_as:
        code = await manager.sessions.get(session_id)
        if code is not None and code.is_table_code:
            try:
                table = await table_login.take_table_code(session_id, device_sid)
            except HTTPException as refusal:
                used = refusal.detail == table_login.CODE_USED
                seat = table_login.refused_answer("used" if used else "gone", str(refusal.detail))
            else:
                await prove_device(db, device_sid, table.workplace_code, geo)
                table_login.note_place(db, worker, table.workplace_code or "", geo)
                proved_now = True

    # A promoted person with no password yet is still held («Х-4»): the
    # password screen needs a device proved at the plant today -- by the code
    # in this very request, or by an earlier one. The cookie is NOT cleared:
    # the same person at a table finds the session intact.
    if (
        worker
        and pending == "password"
        and not proved_now
        and not await device_proved_today(db, device_sid)
    ):
        raise HTTPException(status_code=403, detail=FLOOR_PROOF_REFUSAL)

    if worker:
        # «Дивитися сайт очима іншого» («К-N15»). The same substitution
        # `get_current_user` makes, and made here too because this route reads
        # the cookie itself: the phone's own session answer must not say
        # «Іваненко» while every other route on the screen answers about
        # somebody else. The checks above stay on the REAL worker — it is
        # their cookie, their device and their network that opened this.
        seen = await view_as_target(
            db,
            view_as,
            worker,
            # Not `decoded.session_id`: an actor still on a pre-26.08 cookie has
            # that adopted to a derived id by `get_current_user`, and the mode
            # was minted with the adopted one. Comparing the raw claim here
            # would put every route in the mode while this route reported none.
            resolved_session_id(decoded.session_id, worker.system_role, worker_code),
        )
        if seen is not None:
            target, view_claims = seen
            # Deliberately NOT signing in at a screen on the way out, even with
            # a scanned code in hand: `send_auth_success` tells the screen a
            # name and spends the code, and a read-only mode must not be a way
            # to sign in at a screen as somebody else.
            return {
                "status": "success",
                "worker_name": target.full_name,
                "worker_id": target.unique_code,
                "worker_pk": target.id,
                "role": target.system_role,
                "has_tg": bool(target.tg_chat_id),
                "permissions": [p.value for p in permissions_for(target)],
                "qr_valid": qr_valid,
                # What the banner in App.tsx draws itself from.
                "viewing_as": {
                    "name": target.full_name,
                    # The string `view_as_target` matched the row on, so the
                    # refusal cannot fire here either. Both session routes
                    # answer this field with one type, which is what the
                    # banner validates before it draws.
                    "code": payroll_number(target),
                    "expires_at": view_claims.expires_at.isoformat(),
                },
            }

        if table is not None:
            # «СК-23»: the table's code seats the person in the same call when
            # the table is free; `occupied` keeps the code this device's for
            # «Пересісти сюди» (`POST /production/bind` with `session_id`).
            seat = await table_login.seat_at_code(db, worker, table)
        # Not while a promotion is pending: the screen would greet somebody
        # whose phone is about to ask for a password.
        elif session_id and pending is None and seat is None:
            try:
                unlocked = await manager.send_auth_success(
                    session_id,
                    payroll_number(worker),
                    worker.full_name,
                    is_hidden=worker.is_hidden,
                )
                if unlocked:
                    # «СК-24»: a plain code, spent at a live screen, proves
                    # this device at the plant too.
                    await prove_device(db, device_sid, None, geo)
                    await db.commit()
            except Exception as e:
                logger.warning(f"WS Error: {e}")

        return {
            "status": "success",
            "worker_name": worker.full_name,
            "worker_id": worker.unique_code,
            "worker_pk": worker.id,
            "role": worker.system_role,
            "has_tg": bool(worker.tg_chat_id),
            "permissions": [p.value for p in permissions_for(worker)],
            "qr_valid": qr_valid,
            # «СК-23»: what a table's code did with this scan -- None when the
            # code was a plain one or there was none.
            "seated": bool(seat and seat["result"] == table_login.BOUND),
            "seat": seat,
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
async def logout(
    response: Response,
    worker_code: str | None = Cookie(None),
    db: AsyncSession = Depends(get_db),
):
    """Delete the cookie, and end the device row behind it.

    Deleting the cookie was enough while the only revocation was global: a copy
    of the token went on working, but nothing recorded that the device had ever
    existed either. Now the list says «вийшов о 14:20», and it would be lying
    if signing out only cleared the browser.

    No `get_current_user` here, on purpose. Signing out has to work from an
    expired or half-broken session too — that is often the very reason somebody
    presses it — so the cookie is read softly and a token that decodes to
    nothing simply clears the browser and reports success.
    """
    decoded = verify_token_safe(worker_code)
    if decoded is not None and await revoke_by_jti(
        db, decoded.session_id, "Ви вийшли з цього пристрою"
    ):
        await db.commit()
    response.delete_cookie(key="worker_code", **COOKIE_DELETE_PARAMS)
    # «К-N15»: the second cookie leaves with the first, and this is the only
    # route that can make it leave. It is httponly and lasts half an hour, so a
    # browser signed out mid-mode would otherwise carry it into the next
    # person's session — where it is ignored by every HTTP route, but where
    # nothing on a kiosk path can clear it. Unconditional: the cookie either
    # was not there, and deleting it costs a header, or it was.
    response.delete_cookie(key=VIEW_AS_COOKIE_PARAMS["key"], **VIEW_AS_COOKIE_DELETE_PARAMS)
    return {"status": "success", "message": "Вихід виконано"}


# --------------------------------------------------------------------------
# «Мій профіль»: what a person may change about their own account
# --------------------------------------------------------------------------


class ProfileEdit(BaseModel):
    """The two fields a person owns.

    Name, surname and payroll number are absent by design, not guarded away:
    a guard can be forgotten the next time this model grows a field, and a
    field that does not exist cannot be sent at all. Those three are changed
    by whoever holds `register_workers`, in the dossier, where the payroll
    number takes an advisory lock and the change lands in the journal.

    Null clears; an omitted field is unchanged. The service reads
    `model_fields_set` to tell them apart -- the same contract the dossier
    uses, and for the same reason: clearing a phone that turns out to be
    somebody else's is a thing to do deliberately.
    """

    phone: str | None = Field(default=None, max_length=32)
    email: str | None = Field(default=None, max_length=120)


@router.get("/profile", dependencies=[Depends(RateLimit("my_profile", limit=240, window=600))])
async def my_profile(
    request: Request,
    current_user: Worker = Depends(refuse_table_session_profile),
    db: AsyncSession = Depends(get_db),
):
    """Name, payroll number, post, phone, email -- and which of those are yours.

    Refused on a session a table PIN or a badge opened («Т-1»): the contacts
    stay off a shared screen.
    """
    profile = await self_profile.own_profile_with_photo(db, current_user)
    # The person being viewed is not the person holding the phone: `/my-badge`
    # refuses this session, so its button is not offered («Т-7»).
    if getattr(request.state, "viewing_as", None) is not None:
        profile["phone_badge"] = False
    return {"status": "success", "profile": profile}


@router.patch("/profile", dependencies=[Depends(RateLimit("my_profile", limit=240, window=600))])
async def edit_my_profile(
    data: ProfileEdit,
    request: Request,
    current_user: Worker = Depends(refuse_table_session_profile),
    db: AsyncSession = Depends(get_db),
):
    """Change your own phone or email. Nothing else is on this route.

    A contact outlives the session that changed it, so a fresh session that did
    not come from a trusted phone may not («СК-30», F1's minimum).
    """
    await worker_devices.refuse_fresh_session(db, session_id_of(request), current_user)
    return {
        "status": "success",
        "profile": await self_profile.update_own_contacts(db, current_user, data),
    }


@router.get(
    "/profile/attendance",
    dependencies=[
        Depends(RateLimit("my_attendance", limit=240, window=600, key_by=cookie_session_subject))
    ],
)
async def my_attendance(
    current_user: Worker = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Today's own mark: what it says, and whether it is yours to change."""
    return {
        "status": "success",
        "attendance": await self_attendance.own_attendance(db, current_user),
    }


@router.put(
    "/profile/attendance",
    dependencies=[
        Depends(RateLimit("my_attendance", limit=240, window=600, key_by=cookie_session_subject))
    ],
)
async def mark_my_attendance(
    data: AttendanceUpdate,
    # «СК-24»: the self-mark ACTS on the floor -- it is the hand mark «present
    # today» reads -- so it needs this device proved at a table today.
    current_user: Worker = Depends(require_floor_proof),
    db: AsyncSession = Depends(get_db),
):
    """Record how long you were here today. Yourself, today, and nothing else.

    No worker id and no date on this route, and that is the guard: the two
    things a self-mark must not be able to say are «about somebody else» and
    «about another day», so neither is expressible. Marking another person is
    the foreman's PUT; correcting an older day is the director's override.
    """
    state = await self_attendance.mark_own_attendance(db, current_user, data)
    # The boards already open learn about it the way any attendance edit is
    # announced, instead of waiting out the 15-second refetch.
    await manager.notify_dashboard("attendance")
    return {"status": "success", "attendance": state}


def cookie_worker_subject(request: Request) -> str:
    """Count an ask against the person asking, and only then against the address.

    The third of the `key_by` hooks, and the plainest: this route is
    cookie-authenticated, so the person is named in the request itself and no
    QR session has to stand in for them. `verify_token_safe` rather than
    `verify_token` — the limiter runs before `get_current_user`, and a limiter
    is not the place a bad cookie should first be answered; the route's own
    401 says that better.

    It matters because of the NAT. Every phone in every shop leaves through
    one address, so thirty asks per ten minutes counted per address is thirty
    asks for the whole plant: the first 429 lands on whoever taps next, never
    on whoever spent the quota (the same M-5 shape as /auth/login). Counted
    per payroll number it is what it was always meant to be — a bound on one
    impatient thumb.

    The number is signed into the cookie and the account behind it is
    unguessable without the key, so nobody can hide behind somebody else's
    counter. An unauthenticated probe has no `sub` at all and falls back to
    the address, which is also what bounds the key space above.
    """
    claims = verify_token_safe(request.cookies.get("worker_code"))
    return f"worker:{claims.code}" if claims else client_ip(request)


# --------------------------------------------------------------------------
# «Вас підвищено»: the promotion that keeps the session («Х-4», 08.10.2026)
# --------------------------------------------------------------------------
# The owner, 07.10.2026: «не выкидывать». A promotion into a password +
# Telegram post leaves the phone signed in, and `get_current_user` holds that
# session to these two routes until the password and the bot are in place.
# Both are on `PROMOTION_PATHS`; both answer for anybody, pending or not, so the
# screen can read «done» off the same route it polled.


class PromotionPasswordRequest(BaseModel):
    # The floor is `password_too_short`'s, for the reason FirstPasswordRequest
    # gives: a sentence the screen can show, not a 422 nobody reads.
    new_password: str = Field(min_length=1, max_length=72)
    # The six digits a keeper read out when the hour opened («СК-54», D20).
    code: str = Field(default="", max_length=12)


def _promotion_state(worker: Worker) -> dict[str, object]:
    return {
        "step": promotion_step(worker),
        "post": promotion_post_label(worker),
        "reset": bool(worker.password_reset_required),
    }


@router.get(
    "/profile/promotion",
    dependencies=[
        # The screen polls this every five seconds while it waits for the bot;
        # counted per person, because the plant is one address.
        Depends(RateLimit("promotion_state", limit=240, window=600, key_by=cookie_worker_subject))
    ],
)
async def promotion_state(current_user: Worker = Depends(get_current_user)):
    """What the promotion screen still has to ask for — `step: null` when nothing."""
    return {"status": "success", **_promotion_state(current_user)}


TELEGRAM_LINK_MANAGEMENT_ACCOUNT = (
    "Telegram для входу за паролем підключається на сайті: увійдіть зі своїм номером "
    "і паролем, сайт дасть кнопку."
)


async def device_may_bind_telegram(
    request: Request, db: AsyncSession, worker: Worker
) -> WorkerDevice:
    """The phone that may ask for the bot link beyond the floor proof, or a 403.

    The trusted device of «СК-30»: a chat bound from a phone nobody has vouched
    for would hand the bound-chat confirmation to whoever holds that phone. A first
    use counts once it is 2 h old, and so does a chief's word («СК-35», «СК-36»); a
    session with no known phone behind it does not, and a new scan does not make one
    until that session ends. The chat remembers the phone returned here.
    """
    jti = session_id_of(request)
    device = await worker_devices.trusted_device_of(db, jti, worker.id)
    if device is None:
        raise HTTPException(status_code=403, detail=worker_devices.NOT_A_KNOWN_PHONE)
    await worker_devices.refuse_on_probation(db, jti, worker_devices.PROBATION_LINK)
    return device


@router.post(
    "/profile/telegram-link",
    dependencies=[
        Depends(RateLimit("telegram_link", limit=20, window=600, key_by=cookie_worker_subject)),
        # Never from a shared screen: the proof a table PIN carries is the table's.
        Depends(refuse_table_session_profile),
    ],
)
async def telegram_link(
    request: Request,
    current_user: Worker = Depends(require_floor_proof),
    db: AsyncSession = Depends(get_db),
):
    """«Підключити Telegram»: the bot link, for the person this session proves («СК-32»).

    The only place a plain worker's binding ticket is minted. A signed-in session
    on a device proved at a table today says who is asking, which is what
    `/auth/identify` could never say. A chat already bound still has to agree
    in the bot. A password account binds at the bot's own door, payroll number
    and password, because a link would prove nothing the password does not.
    """
    if current_user.system_role in password_2fa_roles():
        raise HTTPException(status_code=403, detail=TELEGRAM_LINK_MANAGEMENT_ACCOUNT)
    device = await device_may_bind_telegram(request, db, current_user)
    return {
        "status": "success",
        "ticket": await issue_telegram_ticket(current_user, from_cabinet=True, device_id=device.id),
    }


# «СК-45», D5: the block «Вхід з дому» in «Мій профіль». The door itself and
# what a home session reads live in api/routers/home.py.
class HomePasswordBody(BaseModel):
    # The rules are the service's, said in a sentence; a Field floor would
    # answer with a 422 nobody reads.
    password: str = Field(min_length=1, max_length=200)


@router.get(
    "/profile/home-login",
    dependencies=[
        Depends(RateLimit("home_login_state", limit=240, window=600, key_by=cookie_session_subject))
    ],
)
async def home_login_state(
    request: Request,
    current_user: Worker = Depends(refuse_table_session_profile),
    db: AsyncSession = Depends(get_db),
):
    """Whether the home door is on for this person, what to draw instead, and its phones.

    `belt_lifts_at` («СК-50»): when this phone, a known phone of this person
    still under the 2 h belt, may bind Telegram and set the home password --
    the moment `GET /auth/devices` names as `can_answer_at`, from the same
    predicate. Null past the belt and on a phone the plant does not know. The
    cabinet's card says «Можна буде о …» from it instead of offering two
    presses whose routes would refuse.
    """
    floor_proved = not floor_proof_required(current_user) or proved_today(
        getattr(request.state, "proved_at", None)
    )
    data = await home_login.home_login_state(db, current_user, floor_proved)
    jti = session_id_of(request)
    session, _device = await worker_devices.device_of_session(db, jti)
    trusted = await worker_devices.trusted_device_of(db, jti, current_user.id)
    lifts_at = worker_devices.belt_lifts_at(session, trusted) if trusted is not None else None
    return {
        "status": "success",
        **data,
        "belt_lifts_at": lifts_at.isoformat() if lifts_at is not None else None,
    }


@router.put(
    "/profile/home-login",
    dependencies=[
        Depends(RateLimit("home_login_set", limit=5, window=600, key_by=cookie_session_subject)),
        # Never from a shared screen, exactly as «Підключити Telegram».
        Depends(refuse_table_session_profile),
    ],
)
async def set_home_login(
    body: HomePasswordBody,
    request: Request,
    response: Response,
    current_user: Worker = Depends(require_floor_proof),
    db: AsyncSession = Depends(get_db),
):
    """Set or replace the home password, and sign THIS phone in from home (P-151 A1).

    The gates of `POST /profile/telegram-link`, in its order: not a table
    session, a table code today, a trusted phone past the 2 h belt; then the
    plant's switch, the bundle, a bound chat and the password rules. The old
    password is not asked: a proved trusted phone at the plant is the stronger
    credential, and this is the forgot-password road. No Telegram press for
    this device; the chat hears of it with a «Вимкнути» button.
    """
    refused = home_login.bundle_refusal(current_user)
    if refused is not None:
        raise HTTPException(status_code=403, detail=refused)
    jti = session_id_of(request)
    if await worker_devices.trusted_device_of(db, jti, current_user.id) is None:
        raise HTTPException(status_code=403, detail=worker_devices.NOT_A_KNOWN_PHONE)
    await worker_devices.refuse_on_probation(db, jti, home_login.PROBATION_HOME)
    home_login.refuse_unsettable(current_user, await read_auth_settings(db), body.password)
    opened = await home_login.set_home_password(db, current_user, body.password, request)
    set_home_cookie(response, opened.token)
    data = await home_login.home_login_state(db, current_user, True)
    return {"status": "success", **data, "expires_at": opened.row.expires_at.isoformat()}


@router.delete(
    "/profile/home-login",
    dependencies=[
        Depends(RateLimit("home_login_set", limit=5, window=600, key_by=cookie_session_subject))
    ],
)
async def switch_off_home_login(
    current_user: Worker = Depends(refuse_table_session_profile),
    db: AsyncSession = Depends(get_db),
):
    """Switch the home door off: protective, so it asks no proof beyond «not a shared screen»."""
    if current_user.home_password_hash is None:
        raise HTTPException(status_code=409, detail=home_login.NOT_ENABLED)
    await home_login.switch_off(
        db, current_user, "Вимкнув вхід з дому", home_login.REASON_SWITCHED_OFF
    )
    await db.commit()
    return {"status": "success", **await home_login.home_login_state(db, current_user, True)}


@router.delete(
    "/profile/home-login/sessions/{session_id}",
    dependencies=[
        Depends(RateLimit("home_login_set", limit=5, window=600, key_by=cookie_session_subject))
    ],
)
async def end_home_session(
    session_id: int,
    current_user: Worker = Depends(refuse_table_session_profile),
    db: AsyncSession = Depends(get_db),
):
    """End one home session from the phone's list."""
    await home_login.end_one_session(db, current_user, session_id)
    return {"status": "success"}


@router.post(
    "/profile/promotion/password",
    dependencies=[
        Depends(RateLimit("promotion_password", limit=5, window=600, key_by=cookie_worker_subject))
    ],
)
async def set_promotion_password(
    data: PromotionPasswordRequest,
    request: Request,
    response: Response,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(get_current_user),
):
    """The promoted person chooses their password on the phone they are signed in on.

    The cookie is the identity, and that is the whole difference from
    /auth/set-first-password: nobody types a phone number here, so knowing one
    opens nothing. `get_current_user` has already refused this off the plant
    network while the password is missing — the cookie is still the worker's,
    whose only credential was the floor — and refused a table session outright.

    Every other session ends — they were all the worker's — and this one is
    re-minted for the post's own lifetime, the `/foreman/change-pin` way. The
    pending state then holds it to the screen's second step until the bot writes
    the chat id, and no password + Telegram session opens without the bound chat.

    The chat goes («СК-32», F4): a binding made under the worker credential is
    never a management second factor, so the person binds again at the bot's door,
    payroll number + the new password, once. But that chat is also what opened
    the QR door on the number alone («Х-4b»), so it keeps its say: it hears
    about the password with a «Це не я» that takes it off and binds the chat back,
    and for a week a different chat binds only with its «Так» (`telegram_binding`).
    If Telegram does not take that message, nothing is saved.

    Either way every MANAGE_SYSTEM holder is told, as for a first password.
    """
    if current_user.system_role not in password_2fa_roles():
        raise HTTPException(status_code=403, detail="Ваш вхід - за QR-кодом, пароля у вас немає")
    if current_user.password_hash or current_user.pin_code:
        raise HTTPException(status_code=409, detail="Пароль уже є - увійдіть з ним")
    if too_short := password_too_short(data.new_password):
        raise HTTPException(status_code=400, detail=too_short)
    # «СК-54» (P-187.4, D20): the one road holds here too. The session the
    # person kept was minted by the worker's credential, the floor, so it
    # proves no more than a phone number does; the keeper's hour and the six
    # digits read out with it are what stand behind the password.
    until = current_user.first_password_open_until
    if until is None or as_aware(until) <= now_kyiv():
        raise HTTPException(status_code=403, detail=PROMOTION_WINDOW_SHUT)
    # Peek, send, spend: a Telegram refusal below answers «спробуйте ще раз»,
    # so the code the keeper read must survive it. The peek counts a miss and
    # kills the code at five exactly as the spend does.
    if not await first_password_code_matches(current_user.id, data.code):
        raise HTTPException(status_code=403, detail=FIRST_WINDOW_CODE_REFUSAL)

    # Before anything touches the row: a refused message unbinds the chat from a
    # session of its own (`telegram_service.handle_tg_error`), and that UPDATE
    # would wait on this transaction's lock for as long as the send waited on it.
    previous_chat = current_user.tg_chat_id
    undo = None
    if previous_chat:
        undo = await telegram_binding.open_undo(current_user.id, previous_chat)
        told = await telegram_service.send_message(
            previous_chat,
            "🔑 <b>На вашому акаунті придумали пароль</b>\n\n"
            "Тепер вхід за паролем, тому цей Telegram відв'язано. Щоб підключити його знову, "
            "увійдіть на сайті з новим паролем - сайт дасть кнопку Telegram.\n\n"
            "Якщо пароль придумали не ви, натисніть «Це не я»: пароль буде знято, а Telegram "
            "прив'язано назад.",
            reply_markup=telegram_binding.undo_keyboard(undo),
            context="TG PASSWORD",
        )
        if not told:
            await telegram_binding.drop_undo(undo)
            raise HTTPException(
                status_code=502,
                detail="Не вдалося надіслати повідомлення в Telegram. Відкрийте чат з ботом, "
                "натисніть /start і спробуйте ще раз.",
            )
        await telegram_binding.remember_previous_chat(current_user.id, previous_chat)

    # The spend, right before the password lands. False here is a race (a
    # re-mint by the keeper, a second tab): the «Це не я» just sent leads nowhere.
    if not await spend_first_password_code(current_user.id, data.code):
        if undo is not None:
            await telegram_binding.drop_undo(undo)
            await telegram_binding.forget_previous_chat(current_user.id)
        raise HTTPException(status_code=403, detail=FIRST_WINDOW_CODE_REFUSAL)

    current_user.tg_chat_id = None
    current_user.tg_bound_device_id = None
    store_password(current_user, data.new_password)
    # Nothing of the old doors may stand open beside the new password: the
    # partner's hour, the reset flag and the temporary-password gate.
    current_user.first_password_open_until = None
    current_user.password_reset_required = False
    current_user.must_change_password = False

    keep = session_id_of(request)
    post = promotion_post_label(current_user)
    reason = f"Придумано пароль після підвищення до «{post}»"
    db.add(
        AdminActionLog(
            admin_name=current_user.full_name,
            action_type="Паролі",
            description=f"Придумав пароль після підвищення до «{post}»",
            subject_worker_id=current_user.id,
        )
    )
    # The person's own journal («СК-52»): the card's «Журнал» shows the chain.
    worker_journal.record(
        db,
        worker_id=current_user.id,
        actor_name=current_user.full_name,
        action_type="rights",
        details=PERSON_SET_A_PASSWORD,
    )

    ended = await revoke_others(db, current_user.id, keep, reason)
    minutes = session_expire_minutes(current_user.system_role)
    if keep is not None and (device := await live_session(db, keep)) is not None:
        # The row has to move with the cookie, for the reason `get_current_user`
        # gives about a renewal: a twelve-hour row behind a month-long cookie
        # is pruned out from under a live login.
        extend_session(device, timedelta(minutes=minutes))
    await db.commit()
    token = create_session_token(
        current_user, expires_delta=timedelta(minutes=minutes), session_id=keep
    )
    response.set_cookie(value=token, max_age=minutes * 60, **COOKIE_PARAMS)

    # The way somebody arrives here may have tried a password they never had
    # at the management door first; a new password behind that lockout is
    # not a repair.
    try:
        await door_budget.clear_door_counters(current_user.id, current_user.unique_code)
    except Exception as e:
        logger.warning(
            "[PASSWORDS] door counters of %s not lifted: %s", current_user.unique_code, e
        )

    await tell_the_keepers_of_a_password(
        db,
        current_user,
        background_tasks,
        heading="Придумано пароль після підвищення",
        how=f"Людина сама придумала пароль на екрані підвищення до «{post}».",
    )
    logger.info("[ПАРОЛІ] %s придумав пароль після підвищення", current_user.unique_code)
    return {"status": "success", "ended": ended, **_promotion_state(current_user)}


# --------------------------------------------------------------------------
# «Стіл» and «Виробництво за сканами»: the floor, from the person's own phone
# --------------------------------------------------------------------------
# «М-5», 17.09.2026. Reads, and self-scoped like the rest of /profile — no
# worker id, no table code, the cookie is the identity. On `get_current_user`
# alone rather than the BIND gate: a person at home may read what their day
# came to, the way «Оплата» has been readable off the plant since 03.09.2026.
# The writes are the other half, behind the LAN gate in the production router,
# and it is the «Друкувати» button that refuses off the factory network.
#
# `/profile/table` is counted per person since 26.09.2026 (owner): every open
# cabinet polls it every 30 s, and behind the hairpin a per-address bucket is
# the whole plant's — twelve cabinets would fill it.


@router.get(
    "/profile/table",
    dependencies=[
        Depends(RateLimit("my_table", limit=240, window=600, key_by=cookie_worker_subject))
    ],
)
async def my_table(
    current_user: Worker = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """The table this person holds, its printer and the pack it is building.

    `binding: null` is an ordinary answer, not a refusal: the cabinet asks on
    every load and simply leaves the «Стіл» tab out when nobody holds a table.
    """
    return {"status": "success", "data": await production_service.my_table(db, current_user)}


@router.get(
    "/profile/tables",
    dependencies=[
        Depends(RateLimit("my_tables", limit=240, window=600, key_by=cookie_worker_subject))
    ],
)
async def my_tables(
    current_user: Worker = Depends(bind_gate),
    db: AsyncSession = Depends(get_db),
):
    """Every table as this person may take it, and the hall plan they stand on («П-10»).

    The list under the cabinet's three doors -- the camera, the code field, the
    plan -- while nobody holds a table for this person. Behind the BIND gate,
    not `get_current_user` alone: the list is useful only where the bind is
    allowed, and who sits at which bench does not leave the plant for nothing.
    Counted per person, because behind the router's hairpin every phone in the
    plant is one address and a thirty-second poll from each would drain a
    per-address bucket by mid-morning.
    """
    plan = await canvas_service.hall_for_phone(db)
    return {
        "status": "success",
        "data": await production_service.tables_for(db, current_user, plan),
    }


@router.get(
    "/profile/production",
    dependencies=[Depends(RateLimit("my_production", limit=240, window=600))],
)
async def my_production(
    request: Request,
    day: date | None = Query(None, alias="date"),
    current_user: Worker = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Your own day by the scans, and beside it the paper your labels became.

    Two books on one screen, and they count different things. `counts` are
    scans -- the fifth of them, «зібрано», is the assembly bench reading a
    filled holder, not a printer. `labels` is paper: how many serials your
    printing put on the roll that day, how many of them a bench has since
    read, how many went in the bin. Neither book carries a norm -- assembly
    has none, and paper was never output.

    On a session a table PIN or a badge opened («Т-1») the norm clock comes
    without its premium: the tablet's cabinet reads this, and a shared screen
    shows no hryvnia.
    """
    data = await self_production.own_production(
        db, current_user, day or today_kyiv(), at_table=is_table_session(request)
    )
    return {"status": "success", "data": data}


@router.get(
    "/profile/production/days",
    dependencies=[Depends(RateLimit("my_production", limit=240, window=600))],
)
async def my_scan_days(
    first: date | None = Query(None, alias="from"),
    last: date | None = Query(None, alias="to"),
    current_user: Worker = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Your own days with scans in a range («КЯ-15»): where «Мій день»'s ‹ and › go.

    Self-scoped like `/profile/production` -- no worker id in the signature.
    Absent bounds are the 92 days ending today.
    """
    end = last or today_kyiv()
    start, end = productivity.bounded(first or end - timedelta(days=91), end)
    data = await self_production.own_scan_days(db, current_user, start, end)
    return {"status": "success", "data": data}


class LabelDiscardBody(BaseModel):
    """The day, and every serial the phone had on screen when the thumb fell."""

    day: date
    serials: list[str] = Field(min_length=1, max_length=200)


@router.post(
    "/profile/labels/discard",
    dependencies=[
        Depends(
            RateLimit(
                "labels_discard",
                limit=30,
                window=600,
                key_by=cookie_worker_subject,
                message=(
                    "Ви щойно викидали етикетки. Зачекайте {seconds} с - номери "
                    "нікуди не дінуться, вони лишаються у вас у «не відскановано»."
                ),
            )
        ),
        # The flood ceiling, sized for the whole plant behind one address. It
        # bounds the key space above the per-person bucket; it is not there to
        # police an end of shift, when every bench empties its bin at once.
        Depends(
            RateLimit(
                "labels_discard_ip",
                limit=300,
                window=600,
                message=(
                    "Забагато запитів із заводської мережі за останні хвилини - це "
                    "не ваш телефон. Зачекайте {seconds} с і спробуйте ще раз."
                ),
            )
        ),
    ],
)
async def discard_my_labels(
    data: LabelDiscardBody,
    current_user: Worker = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Bin your own labels of a day that no bench has read.

    Reversible on purpose: the number stays in the database, wearing the day
    and the name of whoever binned it, and the panel hands it back with one
    tap. What it stops is a bench accepting it, so paper in a skip cannot walk
    back onto the floor as a pack.

    The body carries the serials the screen listed rather than a count, so the
    confirm list and the write list are one list. A label scanned between the
    look and the tap is no longer `printed`, the two lists disagree, and the
    service writes nothing at all -- the phone then says so and reloads.
    """
    return {
        "status": "success",
        "data": await production_service.discard_my_labels(
            db, current_user, data.day, data.serials
        ),
    }


# --------------------------------------------------------------------------
# «Оплата»: the worker's own money, and the three asks
# --------------------------------------------------------------------------
# Self-scoped like everything under /profile: no worker id in any path, the
# cookie is the identity. The 25.08.2026 decision that kept money off the
# phone was reversed by the owner on 03.09.2026 — the cabinet now reads its
# own pay from the same module the office panel reads, so the two screens
# cannot disagree about a day.


class WorkerRequestCreate(BaseModel):
    kind: str = Field(pattern="^(payout|raise|dispute|pay|other|bug)$")
    work_date: date | None = None
    # 2 000 for the written kinds of «Звернення» («ЗК-1» D1); the old three
    # keep their 500, enforced in `create_request` with its own sentence.
    message: str | None = Field(default=None, max_length=2000)
    # D10: a bug's own description of where it was written. Whitelisted and
    # cut short in the service; ignored for every other kind.
    context: dict[str, Any] | None = None
    # What the form is about to upload — the programmer's Telegram line counts
    # them («· 2 фото, 1 відео») before the files themselves arrive.
    photos: int = Field(default=0, ge=0, le=5)
    videos: int = Field(default=0, ge=0, le=5)


async def refuse_shared_or_partner(
    request: Request, current_user: Worker = Depends(refuse_table_session)
) -> Worker:
    """«ЗК-1» D2: a request is written from a personal session only.

    A table's session is refused by `refuse_table_session` (the screen is
    shared); a partner account is not the plant's staff and has no office to
    write to.
    """
    if is_external_role(current_user.system_role):
        raise HTTPException(
            status_code=403,
            detail="Звернення пишуть працівники заводу зі свого входу.",
        )
    return current_user


@router.get("/profile/pay", dependencies=[Depends(RateLimit("my_pay", limit=240, window=600))])
async def my_pay(
    month: date | None = None,
    current_user: Worker = Depends(refuse_table_session),
    db: AsyncSession = Depends(get_db),
):
    """Your own «Оплата» tab: the month's days, the totals, the whole debt.

    The same `worker_payments` the office reads. Since «Щ» it carries no
    plant-wide figure at all — the pair it used to strip is gone — only your
    own rate (`rate_now`, each day's `rate`): the M-6 lesson, a number about
    other people has no business in this payload. Your own day amounts are
    yours to see — that is the tab — on your own phone: a session a table PIN
    or a badge opened is refused («Т-1»).
    """
    # «БХ-5»: `unpaid` narrowed to the days the plant counts as owed.
    data = await payments.own_payments(db, current_user.id, month or today_kyiv())
    # «Ж-15b»: a hidden person who marked the day reads «приховано» here too.
    return {"status": "success", "data": await authors_for(db, current_user, data)}


@router.get(
    "/profile/requests",
    dependencies=[Depends(RateLimit("my_requests", limit=240, window=600))],
)
async def my_requests(
    request: Request,
    current_user: Worker = Depends(refuse_table_session),
    db: AsyncSession = Depends(get_db),
):
    """Your own asks, newest first, each with the office's answer on it.

    A payout and a raise are money: refused on a table session («Т-1»).
    `readers` is «ЗК-1» D2a: for each written kind, the posts that will read
    it — the true audience, from who holds the right now. Under view-as the
    bug reports are left out: they are the programmer's to read
    (`ANSWER_BUG_REPORTS`), and the mode would otherwise hand them to whoever
    looks through the author's screen (docs/auth.md, «The programmer's door»).
    """
    own = await worker_requests.own_requests(
        db, current_user, without_bugs=viewing_as_of(request) is not None
    )
    return {
        "status": "success",
        # Whoever answered may be hidden from the one who asked.
        "requests": await authors_for(db, current_user, own),
        "readers": await worker_requests.readers_of(db),
    }


@router.post(
    "/profile/requests",
    dependencies=[
        Depends(RateLimit("new_request", limit=30, window=600, key_by=cookie_worker_subject)),
        # The flood ceiling, sized for the whole plant behind one address
        # rather than for one phone. It bounds the key space above; it is not
        # there to police a shift change (see the RateLimit docstring).
        Depends(RateLimit("new_request_ip", limit=600, window=600)),
    ],
)
async def make_request(
    data: WorkerRequestCreate,
    current_user: Worker = Depends(refuse_shared_or_partner),
    db: AsyncSession = Depends(get_db),
):
    """Ask the office: a payout, a raise, or that a day is wrong.

    The tight limit is deliberate — thirty asks in ten minutes is not a
    person — and it is keyed by the person, not by the address they share with
    everybody else. The duplicate guards below it are the schema's (one open
    ask per kind, one open dispute per day, refused by name), and the bound on
    how far back a dispute may reach is in `create_request`.
    """
    created = await worker_requests.create_request(
        db,
        current_user,
        kind=data.kind,
        work_date=data.work_date,
        message=data.message,
        context=data.context,
        photos=data.photos,
        videos=data.videos,
    )
    # An office panel already open learns about the new ask now, not at its
    # next refetch.
    await manager.notify_dashboard("worker_requests")
    return {"status": "success", "request": created}


# The buckets of the two file routes are spent only by a signed-in person: each
# is a parameter of its route AFTER the gate, which FastAPI resolves in order,
# so a call without a cookie — or anybody's refused one — is answered 401 or
# 403 without touching them (docs/auth.md, «The programmer's door»). Counted by
# the person behind the cookie, never by the address the whole plant shares.
_request_file_limit = RateLimit("request_file", limit=40, window=600, key_by=cookie_worker_subject)
# The flood ceiling for the whole plant behind one address. After the gate it
# no longer bounds the key space (the roster does); it bounds how many bodies
# the server takes in ten minutes, whoever sends them.
_request_file_flood_limit = RateLimit("request_file_ip", limit=600, window=600)
_my_request_file_limit = RateLimit(
    "my_request_file", limit=240, window=600, key_by=cookie_worker_subject
)


@router.post("/profile/requests/{request_id}/files")
async def add_request_file(
    request_id: int,
    request: Request,
    name: str | None = Query(default=None, max_length=255),
    current_user: Worker = Depends(refuse_shared_or_partner),
    _rate: None = Depends(_request_file_limit),
    _flood: None = Depends(_request_file_flood_limit),
    db: AsyncSession = Depends(get_db),
):
    """«ЗК-1» D6: one photo or video onto one of your own open written asks.

    The raw body is the file (the API layer's `xhrUpload`, with progress);
    `name` is the label the phone gave it, never a path. Own row, still open,
    within 30 minutes of sending, fewer than five files, twenty a day — each
    refusal its own sentence, and a refused file leaves the words and the other
    files alone. nginx admits 60 MB on exactly this path.

    The order is the one `services/request_files.py` describes: the refusals
    that need no byte of the file before the body is read; the person's turn
    (one upload of theirs at a time); the body into a private temporary file;
    Pillow and ffprobe with no connection held, two at a time; one short
    locked transaction to store it.
    """
    await request_files.admit(db, current_user, request_id)
    async with (
        request_files.person_turn(current_user.id),
        request_files.incoming() as path,
    ):
        await request_files.spool(request.stream(), request.headers.get("content-length"), path)
        prepared = await request_files.prepare_in_turn(path, current_user.id)
        stored = await request_files.add_file(db, current_user, request_id, prepared, filename=name)
    await manager.notify_dashboard("worker_requests")
    return {"status": "success", "file": stored}


@router.get("/profile/requests/files/{file_id}")
async def my_request_file(
    file_id: int,
    request: Request,
    current_user: Worker = Depends(refuse_table_session),
    _rate: None = Depends(_my_request_file_limit),
    db: AsyncSession = Depends(get_db),
):
    """D7: a file of one of your own asks — anybody else's answers the same 404.

    Under view-as a bug report's file answers that same 404: it is the
    programmer's to read, as `my_requests` leaves the row out.
    """
    row = await request_files.own_file(
        db, current_user, file_id, without_bugs=viewing_as_of(request) is not None
    )
    return request_files.file_response(row)


# --------------------------------------------------------------------------
# «Пристрої»: the devices this account is signed in on
# --------------------------------------------------------------------------
# Under /auth rather than /admin because these are the caller's OWN sessions.
# Every route below reads `current_user` and nothing else — there is no worker
# id in any path for anyone to change — so no permission gate is needed or
# wanted: a worker with no rights at all must still be able to see that their
# number was used from a phone they do not own, and end it.


# The ceilings are generous and the reason is the NAT: the whole plant leaves
# through one address, so "one address" here means "everybody at once" and a
# tight limit would land its first 429 on somebody who did nothing. These are
# authenticated, self-scoped routes -- the limiter is here to bound a runaway
# polling loop, not to gate access.
@router.get("/sessions", dependencies=[Depends(RateLimit("my_sessions", limit=240, window=600))])
async def my_sessions(
    request: Request,
    current_user: Worker = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Every device this account has signed in on, the current one first."""
    return {
        "status": "success",
        "sessions": await list_for_worker(db, current_user.id, session_id_of(request)),
    }


@router.delete(
    "/sessions/{session_row_id}",
    dependencies=[Depends(RateLimit("end_session", limit=60, window=600))],
)
async def end_my_session(
    session_row_id: int,
    request: Request,
    response: Response,
    current_user: Worker = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Sign one device out — possibly the one asking.

    Ending your own device is allowed, and on a shared tablet it is the
    ordinary case. The cookie is cleared in the same response so the browser
    does not spend its next request discovering it has been signed out, and
    `ended_self` tells the screen to go back to the login form rather than
    re-render a list it can no longer read.
    """
    row = await revoke_one(db, current_user.id, session_row_id, "Ви завершили цей сеанс")
    if row is None:
        raise HTTPException(status_code=404, detail="Сеанс не знайдено")
    ended_self = row.jti == session_id_of(request)
    await db.commit()

    if ended_self:
        response.delete_cookie(key="worker_code", **COOKIE_DELETE_PARAMS)
    return {"status": "success", "ended_self": ended_self}


@router.delete("/sessions", dependencies=[Depends(RateLimit("end_session", limit=60, window=600))])
async def end_my_other_sessions(
    request: Request,
    response: Response,
    current_user: Worker = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """«Вийти з усіх інших пристроїв».

    Both revocations fire, and they are not interchangeable. The rows are what
    make the list say what happened; the `token_version` bump is the only thing
    that reaches a cookie minted before the device list existed — which is
    exactly the cookie somebody pressing this is worried about, since it is
    invisible in the list they are reading. The current device is then
    re-minted at the new version in the same response, so the person who signed
    everything else out is not signed out themselves.
    """
    keep = session_id_of(request)
    ended = await revoke_others(db, current_user.id, keep, "Завершено з іншого пристрою")
    current_user.token_version = (current_user.token_version or 0) + 1
    await db.commit()

    minutes = session_expire_minutes(current_user.system_role)
    token = create_session_token(
        current_user, expires_delta=timedelta(minutes=minutes), session_id=keep
    )
    response.set_cookie(value=token, max_age=minutes * 60, **COOKIE_PARAMS)
    return {"status": "success", "ended": ended}


# --------------------------------------------------------------------------
# «Пристрої»: the known phones («СК-30»)
# --------------------------------------------------------------------------
class DeviceAnswer(BaseModel):
    """«Замінити телефон», «Додати другий» or «Ні» / «Відхилити»."""

    answer: Literal["replace", "add", "deny"]


@router.get("/devices", dependencies=[Depends(RateLimit("my_devices", limit=240, window=600))])
async def my_devices(
    request: Request,
    current_user: Worker = Depends(refuse_table_session_profile),
    db: AsyncSession = Depends(get_db),
):
    """The person's phones; and on a trusted one, the new phones asking for access.

    `requests` is empty on any other session: the question is for a phone that
    can vouch, and a session that cannot must not be shown it. A trusted phone on
    probation sees the question and `can_answer: false` with `can_answer_at`, so the
    cabinet draws the wait instead of buttons that would fail («СК-35»).
    """
    jti = session_id_of(request)
    session, device = await worker_devices.device_of_session(db, jti)
    trusted = await worker_devices.trusted_device_of(db, jti, current_user.id)
    lifts_at = worker_devices.belt_lifts_at(session, trusted) if trusted is not None else None
    return {
        "status": "success",
        "devices": await worker_devices.own_phones(
            db, current_user.id, device.id if device is not None else None
        ),
        "requests": (
            await worker_devices.own_requests(db, current_user.id) if trusted is not None else []
        ),
        "can_answer": trusted is not None and lifts_at is None,
        "can_answer_at": lifts_at.isoformat() if lifts_at is not None else None,
    }


@router.post(
    "/devices/requests/{request_id}",
    dependencies=[Depends(RateLimit("my_device_answer", limit=60, window=600))],
)
async def answer_my_device_request(
    request_id: str,
    data: DeviceAnswer,
    request: Request,
    response: Response,
    current_user: Worker = Depends(refuse_table_session_profile),
    db: AsyncSession = Depends(get_db),
):
    """The old phone answers «Новий телефон просить доступ».

    The caller's own request on the caller's own trusted phone, and nothing else.
    A phone on probation vouches for nobody, whichever way it would answer («СК-35»).
    «Замінити телефон» pressed on the old phone ends that phone's session too:
    `ended_self` tells the screen, and the cookie goes in the same response. `chat_gone`
    says the person's chat went with the phone it stood on («СК-39»).
    """
    jti = session_id_of(request)
    trusted = await worker_devices.trusted_device_of(db, jti, current_user.id)
    if trusted is None:
        raise HTTPException(status_code=403, detail=worker_devices.NOT_A_KNOWN_PHONE)
    await worker_devices.refuse_on_probation(db, jti, worker_devices.PROBATION_ANSWER)
    pending = await worker_devices.load_request(request_id)
    if pending is None or pending.worker_id != current_user.id:
        raise HTTPException(status_code=404, detail=worker_devices.REQUEST_GONE)
    done = await worker_devices.answer_request(
        db,
        pending,
        data.answer,
        by=worker_devices.VIA_DEVICE,
        actor_name=current_user.full_name,
        acting_device_id=trusted.id,
    )
    ended_self = trusted.id in done.replaced_ids
    if ended_self:
        response.delete_cookie(key="worker_code", **COOKIE_DELETE_PARAMS)
    return {
        "status": "success",
        "result": done.result,
        "replaced": done.replaced,
        "ended_self": ended_self,
        "chat_gone": done.chat_gone,
    }


@router.delete(
    "/devices/{device_id}",
    dependencies=[Depends(RateLimit("my_device_forget", limit=60, window=600))],
)
async def forget_my_device(
    device_id: int,
    request: Request,
    response: Response,
    current_user: Worker = Depends(refuse_table_session_profile),
    db: AsyncSession = Depends(get_db),
):
    """«Забути пристрій»: the phone and every session opened from it.

    Always allowed on the phone in hand. Another phone may be forgotten only from
    a trusted one past its probation: a session with no known phone behind it must
    not be able to throw the person's real phone off the account, and with it the
    chat that phone bound («СК-35»).
    """
    jti = session_id_of(request)
    row = await worker_devices.own_device(db, current_user.id, device_id)
    if row is None:
        raise HTTPException(status_code=404, detail=worker_devices.DEVICE_NOT_FOUND)
    trusted = await worker_devices.trusted_device_of(db, jti, current_user.id)
    _, current = await worker_devices.device_of_session(db, jti)
    ended_self = current is not None and current.id == row.id
    if trusted is None and not ended_self:
        raise HTTPException(status_code=403, detail=worker_devices.NOT_A_KNOWN_PHONE)
    if not ended_self:
        await worker_devices.refuse_on_probation(db, jti, worker_devices.PROBATION_FORGET)
    chat_gone = await worker_devices.forget_device(
        db,
        row,
        current_user,
        reason=worker_devices.REASON_FORGOTTEN_SELF,
        actor_name=current_user.full_name,
        acting_device_id=current.id if current is not None else None,
    )
    if ended_self:
        response.delete_cookie(key="worker_code", **COOKIE_DELETE_PARAMS)
    return {"status": "success", "ended_self": ended_self, "chat_gone": chat_gone}


# --------------------------------------------------------------------------
# «Налаштування»: how this account wants its own screens to look
# --------------------------------------------------------------------------
class UiSettingsEdit(BaseModel):
    """Only the switches this request means to move.

    Every field is optional and `None` means «не чіпати», the same contract
    «Мій профіль» uses for a phone and an email: a screen that saves one switch
    must not reset the ones it never drew.

    The two roster lists («К-N11») are saved by the foreman's attendance tab
    rather than by the settings dialog: the switch a person wants is the one
    they are looking at, and sending them to «Мій профіль» to keep it would be
    a setting nobody finds.
    """

    show_employment_tint: bool | None = None
    show_present: bool | None = None
    show_absent: bool | None = None


@router.put(
    "/ui-settings",
    # Self-scoped like the device list above, so no permission gate: a person's
    # own screen is nobody else's business, including the director's. The
    # ceiling is a runaway toggle, not a gate — the whole plant leaves through
    # one NAT address.
    dependencies=[Depends(RateLimit("ui_settings", limit=60, window=600))],
)
async def save_my_ui_settings(
    payload: UiSettingsEdit,
    current_user: Worker = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Save a setting for the account that is asking, and answer with all of them.

    No journal line. The journal records what somebody did to the plant or to
    another person's account; whether this director likes the green wash is
    neither, and a page of «змінив підсвічування» would bury what the journal
    is read for.
    """
    saved = await ui_settings.save(
        db,
        current_user.id,
        show_employment_tint=payload.show_employment_tint,
        show_present=payload.show_present,
        show_absent=payload.show_absent,
    )
    await db.commit()
    return {"status": "success", "ui_settings": saved}


# «Прочитано» under «Нововведення» moved to api/routers/changes.py («Ю»), the old
# path with it for one release.


# --------------------------------------------------------------------------
# «Сповіщення»: what this account has asked to be told about («К-N17»)
# --------------------------------------------------------------------------
class NotificationPrefsEdit(BaseModel):
    """The mode, the muted list, or one of them without the other.

    All-optional, and `None` means «не чіпати» exactly as above: the segmented
    choice saves the mode and a switch saves the list, and neither may reset
    the other on the way past.
    """

    mode: str | None = None
    muted_kinds: list[str] | None = None


def _notification_answer(current_user: Worker, prefs: dict) -> dict:
    """The preference, plus the switches this person's rights make theirs.

    Both routes answer with the same envelope so the screen can redraw from
    what the server stored rather than from the click it sent — which is the
    only way a refused mute can leave the switch where it was.

    The rank travels beside the rights because one kind is answered by the
    ladder: a senior may not switch off an announcement from management and a
    foreman may (owner, 12.09.2026), so «чи можна вимкнути» is a question about
    this person and not only about the kind.
    """
    return {
        "status": "success",
        "prefs": prefs,
        "kinds": notification_prefs.catalogue(
            set(permissions_for(current_user)),
            role_rank(current_user.system_role),
        ),
    }


@router.get(
    "/notification-prefs",
    # Self-scoped like the device list and the screen settings above, so no
    # permission gate: what somebody wants their own phone to do is nobody
    # else's business. The catalogue that comes back is cut to the caller's own
    # rights inside `catalogue`, so this route cannot describe anybody else.
    dependencies=[Depends(RateLimit("notification_prefs", limit=60, window=600))],
)
async def my_notification_prefs(
    current_user: Worker = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """What this account is told about, and what it may switch off.

    A route of its own rather than a passenger on the session check, unlike
    `ui_settings`: this is twenty-odd rows read by one tab of one modal, and
    nothing on any other screen changes shape when it arrives.
    """
    return _notification_answer(current_user, await notification_prefs.read(db, current_user.id))


@router.put(
    "/notification-prefs",
    dependencies=[Depends(RateLimit("notification_prefs", limit=60, window=600))],
)
async def save_my_notification_prefs(
    payload: NotificationPrefsEdit,
    current_user: Worker = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Save the mode, the muted list, or either alone, and answer with both.

    A mute this server will not honour is REFUSED rather than stored, and the
    refusal names the kind and what to do about it. Storing it quietly would
    leave somebody believing in a silence they do not have, which is the whole
    failure this item exists to prevent — and the screen that sent it is
    usually one that has been open since before a rights change.

    No journal line, for the reason «Налаштування» above gives: the journal
    records what one person did to another person's account.
    """
    if payload.mode is not None and payload.mode not in notification_prefs.MODES:
        raise HTTPException(
            status_code=400,
            detail="Режим сповіщень - «усі», «лише важливі» або «вимкнено»",
        )

    if payload.muted_kinds is not None:
        held = set(permissions_for(current_user))
        rank = role_rank(current_user.system_role)
        for code in payload.muted_kinds:
            problem = notification_prefs.refusal(code, held, rank)
            if problem:
                raise HTTPException(status_code=400, detail=problem)

    saved = await notification_prefs.save(
        db, current_user.id, mode=payload.mode, muted_kinds=payload.muted_kinds
    )
    await db.commit()
    return _notification_answer(current_user, saved)
