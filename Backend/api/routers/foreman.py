from datetime import timedelta
from typing import Literal

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Cookie,
    Depends,
    HTTPException,
    Request,
    Response,
)
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select

from core.battery_colors import color_of
from core.defects import DEFECT_STAGES
from core.ratelimit import RateLimit, client_ip
from core.role_registry import (
    SUPERVISOR_RANK,
    is_external_role,
    panel_sections_for_role,
    password_2fa_roles,
    role_label,
    role_rank,
)
from core.schemas import AttendanceUpdate, SyncShiftRequest, WorkLogCreate
from core.security import (
    COOKIE_PARAMS,
    Permission,
    RequirePermission,
    cookie_session_subject,
    create_session_token,
    get_current_user,
    payroll_number,
    permissions_for,
    promotion_pending_detail,
    promotion_post_label,
    promotion_step,
    resolved_session_id,
    session_expire_minutes,
    session_id_of,
    session_matches,
    verify_token_safe,
    view_as_target,
)
from core.sessions import device_label_from, open_session, session_still_open
from core.timeutils import now_kyiv
from database.config import get_db
from database.models import (
    BatteryCell,
    BatteryConfig,
    CellManufacturer,
    ProductionOrder,
    Worker,
)
from services import (
    auth_service,
    bind_code,
    changes,
    conflict_watch,
    defect_service,
    forecast,
    foreman_service,
    trainee_promotions,
    trainee_stage,
    ui_settings,
    warehouse_ledger,
    worker_devices,
)
from services.admin_authority import employment_floor, has_supervisor_authority
from services.admin_people import STEALTH_REFUSAL
from services.admin_posts import trade_line_posts
from services.photo_service import photo_versions
from services.post_roles import post_trades, print_role_of
from services.role_service import is_management_worker
from services.spec_order import spec_priority_map, spec_rank
from services.ws_manager import manager

router = APIRouter(prefix="/api/v1/foreman", tags=["foreman"])


class AuthRequest(BaseModel):
    # Two ways to say who is signing in, and only one of them is typed by a
    # person. The wall tablet still asks a foreman for their payroll number;
    # the phone asks for a phone number, and /auth/identify turns that into a
    # `ticket` so the browser never learns the number behind it.
    foreman_code: str | None = None
    ticket: str | None = None
    pin_code: str


class ChangePinRequest(BaseModel):
    current_pin: str
    # The length floor is the service's (`core.passwords.password_too_short`,
    # «M2-20k»: eight at the next change), so the refusal is a sentence.
    new_pin: str = Field(min_length=1, max_length=72)


class ComplainRequest(BaseModel):
    # Bounded like BroadcastRequest: the text is forwarded verbatim into a
    # manager's private Telegram chat on the plant's live bot token, so an
    # unbounded field is a free megaphone (and Telegram would refuse the
    # message anyway — its own limit is 4096 characters).
    text: str = Field(min_length=1, max_length=1000)


class WorkerResponse(BaseModel):
    id: int
    unique_code: str
    full_name: str
    system_role: str
    specialization: str | None = None
    is_hidden: bool = False
    # Roster sort rank from the director's drag-order of «Довідник посад»
    # (services/spec_order.py) — the tablet sorts by it instead of keeping
    # its own priority dictionary. 9999 = unknown post, sinks to the end.
    spec_order: int = 9999
    # Whether an empty attendance row is a warning or the normal state. Nobody
    # ticks the director in, so the tablet must not paint him as a problem —
    # and it must not decide that from a list of its own (services/role_service).
    is_management: bool = False
    # None means «no photograph» — the row draws initials. A number is the
    # cache key the avatar's URL carries, so replacing a photo replaces the URL.
    photo_version: int | None = None
    # Which of the two sticker series this person's post suggests («Л-1»), so
    # the print picker starts on it instead of blank. None means the post says
    # nothing and whoever prints chooses — core/print_roles.py says why this is
    # a suggestion and never a rule the route enforces.
    print_role: str | None = None
    # The post's group on its dictionary card, and the trade it is part of —
    # the same as the group for a trade post, the trade of the posts it ends in
    # for a trainee post («Л-2a», 07.10.2026). The client's trade headings read
    # these before their own post lists, so a post a director creates in the
    # welders' group lands under «Зварники» without a deploy.
    group_code: str | None = None
    trade_group: str | None = None
    # Whether THIS caller may print for this person («Р-2», owner 20.09.2026).
    # The row is on the roster because the roster is the attendance list, which
    # carries management so the director's day can be marked; printing under
    # his payroll number is a different act and a narrower list. The picker
    # drops a row flagged false; a row with no flag at all is an older server
    # and is left where it is.
    can_print_for: bool | None = None
    # «Э-4»: «3 з 5» beside a trainee's name — the counted days of the current
    # stage and its length, by the night's own count. None off a trainee post.
    trial_days: int | None = None
    trial_required: int | None = None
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
    payload: AuthRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    # Returns poll_token -- for status polling only. The token that actually confirms
    # the login goes to Telegram and is never shown to the client. An account
    # with no chat gets the bind link instead, and only after its right
    # password («СК-53»): `foreman_service.start_telegram_binding`.
    #
    # A ticket that has expired or never existed says so and costs nothing
    # («СК-51»). It used to resolve to an empty number and earn
    # «Невірний номер або пароль», so a person who had stayed ten minutes on the
    # password screen was told her right password was wrong and spent the
    # address's budget retyping it. The new answer tells nobody anything about an
    # account: an expired ticket and one that never existed are the same
    # missing key, and the identify step that mints a ticket already said what
    # kind of contact it was to whoever holds it.
    code = payload.foreman_code or ""
    if payload.ticket:
        resolved = await auth_service.resolve_login_ticket(payload.ticket)
        if not resolved:
            raise HTTPException(status_code=410, detail=auth_service.PAGE_OUTLIVED_ITS_TICKET)
        code = resolved

    return await foreman_service.process_auth_request(
        code,
        payload.pin_code,
        db,
        source_address=client_ip(request),
        device=device_label_from(request.headers.get("user-agent")),
    )


@router.api_route(
    "/auth-status/{poll_token}",
    methods=["POST", "GET"],
    dependencies=[Depends(RateLimit("auth_status", limit=400, window=600))],
)
async def check_auth_status(
    poll_token: str,
    request: Request,
    response: Response,
    db: AsyncSession = Depends(get_db),
):
    """The tablet's poll — and the request that actually mints the cookie.

    A GET that changes state, which is what M2-19-3 named: reaching this URL
    burns the session and sets a login cookie, and a GET is the one verb the
    web treats as safe to repeat on its own. A prefetcher, a link scanner, an
    address-bar autocomplete or a «відкрити в новій вкладці» spends somebody's
    login without anybody clicking anything.

    **Both verbs for one release, and the GET leg is not dead weight.** Every
    wall tablet in the shop is running the bundle it was last given, polling
    this URL every two seconds; a 405 is neither the 404 that ends the wait
    nor a network blink, so `useForemanLogin` would log a warning and spin
    until somebody walked over. The GET goes in a later release, once the
    tablets have taken the new bundle.

    `/auth/check` is deliberately NOT part of this. Making that one a POST
    would reverse the 19.08.2026 autologin decision and close nothing —
    `/?session=<id>` is the same top-level link either way.
    """
    status, worker, telegram_name, expires_at = await foreman_service.check_auth_session_status(
        poll_token, db
    )
    if worker:
        # Long-lived by role (session_expire_minutes): this endpoint only ever
        # completes a password + Telegram login, so the daily re-login the
        # foremen and the director suffered came exactly from here.
        minutes = session_expire_minutes(worker.system_role)
        # The second login path, and it records a device exactly like the QR
        # one. The panel is where somebody would actually go looking — a
        # manager's cookie lives for a week, so a laptop signed in once in the
        # office is the device that most needs to be endable from elsewhere.
        device = await open_session(db, worker, request, timedelta(minutes=minutes))
        await db.commit()
        secure_token = create_session_token(
            worker, expires_delta=timedelta(minutes=minutes), session_id=device
        )
        response.set_cookie(value=secure_token, max_age=minutes * 60, **COOKIE_PARAMS)
    answer = {"status": status}
    if telegram_name is not None:
        # «СК-53»: the chat the code went to (`enter_code`), or the chat bound
        # on the way in (`approved`). The screen names it, so a stranger's
        # Telegram does not go unnoticed.
        answer["telegram"] = telegram_name
    if expires_at is not None:
        # The minute the code lives to, for «Код діє до {t}».
        answer["expires_at"] = expires_at
    return answer


class BindCodeRequest(BaseModel):
    poll: str = Field(max_length=128)
    code: str = Field(max_length=16)


# The door's own bucket by name, so the code's tries and the password's share
# one address budget: a person spends one request on the password and at most
# five on the code.
@router.post("/bind-code", dependencies=[Depends(RateLimit("auth_request", limit=15, window=600))])
async def submit_bind_code(payload: BindCodeRequest, db: AsyncSession = Depends(get_db)):
    """The four digits the bot sent, typed on the sign-in screen («СК-53», P-197.1, D1).

    The bot's link binds nothing; this is where the chat is bound and the
    waiting sign-in approved, or the old chat asked. Plain JSON, no
    `response_model`: `bind_code.redeem_bind_code` says every answer.
    """
    return await bind_code.redeem_bind_code(db, payload.poll, payload.code)


# The session check reads the database on every call and answers name, role
# and permissions, so an unthrottled loop is both an oracle and a load
# generator; the panel polls it legitimately, so the ceiling is high.
#
# «СК-46» (the night smoke of 14.11.2026): it used to count per client address,
# and the plant reaches the server as ONE address — every phone, tablet and
# office screen shared 240 checks per ten minutes, and the 429 landed on
# whoever asked next. So the working limit is per device (`sid:<jti>`, then
# `worker:<code>`), and a request with no valid cookie — none at all or a
# forged one — still counts against the address, where the route refuses it
# before any database read. Module-level so a test can override either one.
check_session_rate = RateLimit(
    "check_session", limit=240, window=600, key_by=cookie_session_subject
)
# The address ceiling underneath, sized for the whole plant behind one address:
# it bounds the key space above (a fresh session per request), it is not the
# working limit.
check_session_ip_rate = RateLimit("check_session_ip", limit=3000, window=600)


@router.get(
    "/check-session",
    dependencies=[Depends(check_session_rate), Depends(check_session_ip_rate)],
)
async def check_session(
    worker_code: str | None = Cookie(None),
    # The second cookie of «К-N15», ignored unless it names this very person
    # and this very device.
    view_as: str | None = Cookie(None),
    db: AsyncSession = Depends(get_db),
):
    if not worker_code:
        return {"status": "error", "detail": "Немає токена (Cookie)"}
    decoded = verify_token_safe(worker_code)
    if not decoded:
        return {"status": "error", "detail": "Підроблений або недійсний токен"}

    res = await db.execute(select(Worker).where(Worker.unique_code == decoded.code))
    worker = res.scalar_one_or_none()
    # A bumped token_version means the role changed after this cookie was
    # minted — the frontend uses this endpoint to validate a persisted role,
    # so a stale session must read as invalid, not as the old role.
    if worker and not session_matches(worker, decoded.version):
        return {"status": "error", "detail": "Сесія недійсна"}
    # The per-device half of the same question. This route does not go through
    # get_current_user, and the panel treats its answer as proof of a live
    # login — an ended device answering «success» here would keep a dashboard
    # on screen after somebody signed it out.
    if worker and not await session_still_open(db, decoded.session_id, worker.id):
        return {"status": "error", "detail": "Сесія недійсна"}
    if not worker or worker.system_role not in password_2fa_roles():
        return {"status": "error", "detail": "Недостатньо прав"}
    # «Х-4»: a person promoted onto this bundle who has not yet set the
    # password, or not yet linked the bot, holds none of its rights. The panel
    # reads this answer before anything else, so it is where the screen that
    # finishes the promotion is opened — with a chat already bound and no
    # password, the line below would otherwise answer «success».
    if (step := promotion_step(worker)) is not None:
        return {
            "status": "error",
            "detail": promotion_pending_detail(worker, step),
            "code": "promotion_pending",
            "step": step,
            "post": promotion_post_label(worker),
            "reset": bool(worker.password_reset_required),
        }
    if not worker.tg_chat_id:
        return {"status": "error", "detail": "Telegram не прив'язано"}

    # «Дивитися сайт очима іншого» («К-N15»). Everything from here down is
    # about the person being LOOKED AT — their bundle, their tabs, their
    # print reach — because a panel that kept answering with the actor's own
    # rights would show the actor's own menu, which is the one thing the mode
    # exists to get away from. Every check above stays on the real worker: it
    # is their password, their Telegram and their device that opened this
    # session, and none of that is transferred.
    viewing_as: dict[str, str] | None = None
    # Read off the REAL person, before the substitution below can rebind
    # `worker`. The flag is about a credential, and a credential is the one
    # thing this mode never transfers — the same line that keeps
    # `send_auth_success` on the actor's side in `/auth/check`. Answering with
    # the target's flag would raise `PasswordChangeGate` over the actor's whole
    # panel, and that curtain's only button is a POST the mode itself refuses:
    # a dead end for the full thirty minutes.
    must_change_password = bool(worker.must_change_password)
    seen = await view_as_target(
        db,
        view_as,
        worker,
        # See `/auth/check`: the adopted id, not the raw claim, or an actor on a
        # legacy cookie is in the mode everywhere except in this answer.
        resolved_session_id(decoded.session_id, worker.system_role, worker_code),
    )
    if seen is not None:
        worker, view_claims = seen
        viewing_as = {
            "name": worker.full_name,
            # Not the raw column: it is nullable, and the banner's own schema
            # refuses a null here. The refusal inside cannot fire on this path
            # — `view_as_target` found this row BY its number, so the card
            # provably has one.
            "code": payroll_number(worker),
            "expires_at": view_claims.expires_at.isoformat(),
        }

    allowed = permissions_for(worker)
    # How far this person may print for somebody else, decided once here («Л-1»).
    # Two screens print for others — the panel's «Друк» tab and the worker
    # cabinet's — and each used to work the answer out from a role code, so the
    # same person could be offered a list of names on one screen and nothing at
    # all on the other. `WorkerResponse.is_management` ships for the same
    # reason: a question with one answer is answered where the data is.
    reach = foreman_service.reach_of(worker)
    print_for = (
        reach.kind
        if Permission.PRINT_FOR_OTHERS in allowed and reach.kind != "no_trade"
        else "nobody"
    )
    # Whether this person may answer «Не пройшов стажування» when a tablet asks
    # about a trainee («К-N16b», owner 12.09.2026: «бригадир и выше»). The rule
    # is the service's, not this route's, because the office door to the same
    # question is a different route behind a different right, and the two
    # answering differently is how one screen ends up offering a button the
    # other refuses. Read off `worker` like `permissions_for` above it: in the
    # view-as mode this is the screen being worn, and that mode refuses every
    # POST anyway.
    may_end_trial = trainee_promotions.may_end_a_trial(worker)
    # And whether the question is put to this person at all («Р-17», owner
    # 20.09.2026: «Груп лідер» and «Керівник зміни» only). The tablet opens
    # the dialog on this and not on the right that opens the list, which a
    # senior, a foreman and the director all hold.
    asked_about_trials = trainee_promotions.asked_about_trials(worker)

    # The posts this person may put on somebody else's card, «Р-15»
    # (24.09.2026). Answered here for the same reason `print_for` is: the
    # cabinet's person list is the only screen that draws the control, and a
    # list it worked out for itself from a post code would be the fourth copy
    # of «which trade is this» in the codebase. Empty for a REGISTER_WORKERS
    # holder on purpose -- that person edits the whole card from the panel,
    # and a control offering four posts would understate what he may do.
    assignable_posts = (
        [
            {"code": code, "label_uk": label}
            for code, label in (await trade_line_posts(db, worker)).items()
        ]
        if Permission.ASSIGN_TRADE_POSTS in allowed
        and Permission.REGISTER_WORKERS not in allowed
        and reach.kind == "trade"
        else []
    )

    # The rank of the bundle this person wears, and the screen the phone opens
    # on («Л-2d», fix 7i and fix 8). Both used to be worked out on the client
    # from the role CODE — `SYSTEM_ROLE_RANK` has no row for a post bundle, and
    # `MobileAuth` branched on the literal 'sub_admin' — so the day a person is
    # moved onto their post's own base («Л-2c»), a foreman's phone would open
    # the desktop control panel and every rank comparison would read them as a
    # line worker. The rank is a fact about a bundle, and the bundle lives here.
    #
    # The landing ladder is the one the literal used to approximate: the panel
    # is for somebody who both runs shifts (SUPERVISOR_RANK) and may open it,
    # which is «Керівник зміни» and above; the HR calendar is for somebody who
    # sees every log and files no shift of their own; everybody else lands in
    # their cabinet, foremen included — a foreman's panel right (ticked by hand,
    # per decision 26) opens a BUTTON in the cabinet, never a redirect off the
    # phone. That is exactly what `role !== 'sub_admin'` bought, said by rank.
    rank = role_rank(worker.system_role)
    # Whether the dossier's stealth switches are live for this viewer, decided
    # by the same call the save route makes.
    stealth_editable = has_supervisor_authority(worker)
    # The order partner («У-1», 02.10.2026) sits at rank 0 and runs no shift,
    # yet the panel is the only screen he has -- there is no cabinet for
    # somebody who is not staff. A flag of its own, not a rank: rank 5 would
    # have pulled him into the shift alerts nobody can mute.
    is_external = is_external_role(worker.system_role)
    if Permission.ACCESS_CONTROL_PANEL in allowed and (rank >= SUPERVISOR_RANK or is_external):
        landing = "control_panel"
    elif Permission.VIEW_ALL_LOGS in allowed and Permission.SUBMIT_REPORTS not in allowed:
        landing = "hr"
    else:
        landing = "cabinet"

    return {
        "status": "success",
        "worker_id": worker.unique_code,
        # The card's own id («И-6h»), for the auth store after a password login:
        # the phone recognises its own seat at a table by it.
        "worker_pk": worker.id,
        # The root page fills its auth store from this answer after a password
        # login — without the name it cannot render the greeting dashboards.
        "full_name": worker.full_name,
        # The sticker series the person's own post suggests («Ч-4»): the «Друк»
        # tab draws its «Я — …» row from this answer, not from the roster, and
        # prefills «Роль» from here exactly as `print_role` on a roster row does.
        "print_role": await print_role_of(db, worker.specialization),
        "role": worker.system_role,
        # What that bundle is called. For the seven builtins the client has the
        # name already; for a post bundle it has nothing, and its caption for
        # «post_12» is the empty string — a header that reads as a broken build
        # to the very people «Л-2c» is about to move onto such a code. The name
        # of a post clone IS the post's name, which is what `seed_post_bundle`
        # copies into `roles.label_uk`.
        "role_label": role_label(worker.system_role),
        # The rank of that bundle, so no screen has to guess it from the code.
        # The client's own table has a row for the seven builtins and none for a
        # post bundle, which every foreman and senior on the plant wears.
        "rank": rank,
        # An outside partner, not staff («У-1»): the panel offers him no
        # «Кабінет працівника» link and fires none of the director's reads.
        "is_external": is_external,
        "permissions": [p.value for p in allowed],
        # Which control-panel sections this bundle opens («Р-16», 24.09.2026):
        # null for «every one its rights allow», the rule before the column
        # existed; a list narrows that and never widens it — the nav still
        # draws a section only for the right that section's routes check.
        # The group leader's base is the one bundle seeded a list.
        "sections": panel_sections_for_role(worker.system_role),
        # «plant» | «trade» | «nobody» — see above.
        "print_for": print_for,
        # The posts the «Посада» control on the cabinet's person list offers,
        # empty for everybody the control is not drawn for. The route the
        # control saves through refuses anything outside this list anyway
        # («Р-15»); shipping it is what keeps a senior from being offered a
        # post the save will answer with a sentence.
        "assignable_posts": assignable_posts,
        # «control_panel» | «hr» | «cabinet» — which screen the phone opens on.
        "landing": landing,
        # Whether the cabinet draws the whole-plant roster («Панель бригадира»
        # with a card per person) instead of the one-person dashboard. The same
        # reach that decides printing decides this: a person who may print for
        # anybody on the plant is the person the plant list is for.
        "admin_view": print_for == "plant",
        # Rights this session does NOT hold, each with the sentence to show
        # instead of a control that would 403. Stealth is the director's alone
        # («Л-2d», fix 4); the switches read this rather than a role code, and
        # the same sentence is what the save route refuses with.
        "guards": {
            "stealth": {
                "editable": stealth_editable,
                # The save route's own sentence, imported rather than retyped,
                # and null when there is nothing to refuse.
                "refusal": None if stealth_editable else STEALTH_REFUSAL,
            },
            # «Ж-11b»: the earliest day this session may date «Оформлення» to,
            # by the server's clock, for the registration form's `min` and
            # its line; null at full authority, which has no floor. The card
            # reads the same day off its own block (`employment_guard`).
            "employment": {
                "earliest_since": (
                    floor.isoformat() if (floor := employment_floor(worker)) else None
                ),
            },
        },
        # True for «Груп лідер» and above («Р-17»). The panel's «Стажування»
        # list draws «Не пройшов стажування» from this, so the button is never
        # offered to somebody the service would refuse.
        "may_end_trial": may_end_trial,
        # True for «Груп лідер» and «Керівник зміни». The tablet's dialog and
        # the badge on «Люди» are drawn from this.
        "asked_about_trials": asked_about_trials,
        # The password was issued by a director and is known to two people. The
        # frontend holds every panel shut behind a change form until this goes
        # false; the flag rides the session answer rather than a route of its
        # own because every panel already reads this one on mount.
        "must_change_password": must_change_password,
        # And so do the person's own screen settings, for that same reason: the
        # employment wash is drawn on the first paint of the roster, and a
        # second request racing that paint is a screen that flashes green and
        # then goes plain. A primary-key lookup on a table nothing else reads.
        "ui_settings": await ui_settings.read(db, worker.id),
        # The newest «Нововведення» entry this person has read («Р-24»); null
        # shows every entry once. On the session answer for the same reason
        # as the settings above: the card is drawn on the panel's first paint.
        "seen_changes_at": (
            read_up_to.isoformat()
            if (read_up_to := await ui_settings.seen_changes_at(db, worker.id))
            else None
        ),
        # «Ю»: the release this server runs (`1.02.07`, or `dev` on a local
        # build) and when it was built; the panel's bottom line and the
        # «сайт оновлено» banner compare it with the bundle's own.
        "version": changes.app_version(),
        "built_at": (stamp.isoformat() if (stamp := changes.built_at()) else None),
        # Null on every ordinary session; «К-N15» fills it, and the banner in
        # App.tsx is drawn from it.
        "viewing_as": viewing_as,
    }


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


@router.post(
    "/deny-auth/{confirm_token}",
    dependencies=[Depends(RateLimit("auth_deny", limit=30, window=600))],
)
async def deny_foreman_auth(confirm_token: str, db: AsyncSession = Depends(get_db)):
    # Denial takes the same Telegram-only secret as confirmation: whoever may
    # press «Ні» is exactly whoever could have pressed «Так».
    await foreman_service.deny_session(confirm_token)
    return {"status": "denied"}


@router.post("/change-pin", dependencies=[Depends(RateLimit("change_pin", limit=10, window=600))])
async def change_pin(
    payload: ChangePinRequest,
    request: Request,
    response: Response,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(get_current_user),
):
    """Changing your own password, from the curtain or from «Мій профіль».

    Until now PINs were edited by hand in the database -- the system had no
    supported way to issue or change a password at all. Since «Р-10» this is
    also the card in «Налаштування»: one route, because the operation is one.

    The cookie is re-minted here rather than in the service, for the reason
    `POST /auth/sessions/others` states about the same pair: the service ends
    the other devices and bumps `token_version`, and only a route holds the
    response that can hand this device a cookie at the new version. Without
    that line the person would change their password and be signed out of the
    screen they changed it on -- by their own act, with no explanation.
    """
    keep = session_id_of(request)
    ended = await foreman_service.change_own_pin(
        db, current_user, payload.current_pin, payload.new_pin, keep
    )

    minutes = session_expire_minutes(current_user.system_role)
    token = create_session_token(
        current_user, expires_delta=timedelta(minutes=minutes), session_id=keep
    )
    response.set_cookie(value=token, max_age=minutes * 60, **COOKIE_PARAMS)
    return {"status": "success", "message": "Пароль змінено", "ended": ended}


class DeviceRequestAnswer(BaseModel):
    """«Замінити телефон», «Додати другий» or «Відхилити»."""

    answer: Literal["replace", "add", "deny"]


@router.get(
    "/device-requests",
    dependencies=[Depends(RateLimit("foreman_device_requests", limit=240, window=600))],
)
async def foreman_device_requests(
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.SUBMIT_REPORTS)),
):
    """«Нові телефони» on the panel («СК-30»): the holder's own people, within `reaches()`."""
    return {
        "status": "success",
        "requests": await worker_devices.foreman_requests(db, current_user),
    }


@router.post(
    "/device-requests/{request_id}",
    dependencies=[Depends(RateLimit("foreman_device_answer", limit=60, window=600))],
)
async def foreman_answer_device_request(
    request_id: str,
    data: DeviceRequestAnswer,
    request: Request,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.SUBMIT_REPORTS)),
):
    """«Це він/вона» or «Відхилити» for one of the holder's own people."""
    pending, _ = await worker_devices.load_for_foreman(
        db, current_user, request_id, worker_devices.cookie_of(request)
    )
    done = await worker_devices.answer_request(
        db,
        pending,
        data.answer,
        by=f"chief:{current_user.id}",
        actor_name=current_user.full_name,
        actor_id=current_user.id,
    )
    return {"status": "success", "result": done.result, "replaced": done.replaced}


@router.get("/workers", response_model=list[WorkerResponse])
async def get_foreman_workers(
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.SUBMIT_REPORTS)),
):
    # This used to accept a raw payroll number in the admin-code header and did not
    # check the role at all -- anyone could retrieve the entire list of workers along
    # with their unique_code (which was the "password").
    workers = await foreman_service.get_allowed_workers(db, current_user)
    spec_priority = await spec_priority_map(db)
    # One query for the whole list rather than one per person: this route is
    # the foreman tablet's roster and it is read on every screen it opens.
    photos = await photo_versions(db, [w.id for w in workers])
    # And one query for the dictionary, for that same reason: the print role
    # and the trade group are read from the post's group, and a trainee post's
    # from the groups of the posts it ends in («Л-2a»). Nothing else the loop
    # already has carries any of it.
    trades = await post_trades(db)
    # And one answer for the whole list: how far this caller may print, and
    # which posts that covers («Р-2»). Resolved once here rather than per row —
    # the print route asks the same pair of questions of the same function.
    print_reach, print_posts = await foreman_service.print_reach_of(db, current_user)
    # And one count for every trainee on it («Э-4»), not one per row.
    stages = await trainee_stage.progress_of(db, [w.id for w in workers])
    out = []
    for w in workers:
        item = WorkerResponse.model_validate(w)
        item.spec_order = spec_rank(spec_priority, w)
        item.is_management = is_management_worker(w)
        item.photo_version = photos.get(w.id)
        trade = trades.get(str(w.specialization or ""))
        if trade is not None:
            item.print_role = trade.print_role
            item.group_code = trade.group_code
            item.trade_group = trade.trade_group
        item.can_print_for = foreman_service.may_print_for(
            current_user, w, print_reach, print_posts
        )
        stage = stages.get(w.id)
        if stage is not None:
            item.trial_days = stage.days
            item.trial_required = stage.required
        out.append(item)
    return out


@router.get("/orders/active", response_model=list[OrderResponse])
async def get_active_orders(
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.SUBMIT_REPORTS)),
):
    # «placed» since «У-2» (02.10.2026): the stub's «active» was backfilled by
    # «У-M», and the orders in work are the ones the partner has placed.
    res = await db.execute(
        select(ProductionOrder)
        .where(ProductionOrder.status == "placed")
        .order_by(ProductionOrder.due_date.asc().nulls_last(), ProductionOrder.id)
        .limit(200)
    )
    return res.scalars().all()


@router.get("/shift/current")
async def get_current_shift(
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.SUBMIT_REPORTS)),
):
    return await foreman_service.get_or_create_shift(payroll_number(current_user), db)


@router.get("/shift/current/day")
async def get_current_shift_day(
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.SUBMIT_REPORTS)),
):
    """The roster's day under each name on «Явка»: output, the forecast, the table, the mark.

    A sibling of `/shift/current` rather than two more fields on `/workers`:
    the roster is cached for five minutes and read by the print picker too,
    while this is today's data, refetched every minute and on every
    attendance push. Keyed by worker id, the roster's own ids.
    """
    workers = await foreman_service.get_allowed_workers(db, current_user)
    return await forecast.roster_day(db, [w.id for w in workers], now_kyiv())


@router.put("/shift/{shift_id}/attendance/{worker_id}")
async def update_attendance(
    shift_id: int,
    worker_id: int,
    data: AttendanceUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.SUBMIT_REPORTS)),
):
    await foreman_service.assert_can_edit_shift(db, shift_id, current_user)
    await foreman_service.assert_worker_on_roster(db, current_user, worker_id)
    await foreman_service.upsert_attendance(
        db, shift_id, worker_id, data, edited_by_id=current_user.id, actor=current_user
    )
    # Management panels already open learn about the edit immediately, instead of
    # re-fetching the whole dashboard on a 15-second loop.
    await manager.notify_dashboard("attendance")
    return {"status": "success"}


@router.post("/shift/{shift_id}/attendance/all-present")
async def mark_everybody_present(
    shift_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.SUBMIT_REPORTS)),
):
    """«Скинути явку»: the whole roster present, nine hours («Р-6»).

    A reset and not an «all present» toggle — it overwrites whatever is on each
    row, which is what makes it the repair for a morning marked in the wrong
    direction as well as the one tap for the ordinary full brigade.
    """
    await foreman_service.assert_can_edit_shift(db, shift_id, current_user)
    written = await foreman_service.mark_everybody_present(db, shift_id, current_user)
    await manager.notify_dashboard("attendance")
    return {"status": "success", "marked": written}


@router.delete("/shift/{shift_id}/attendance/{worker_id}")
async def clear_attendance(
    shift_id: int,
    worker_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.SUBMIT_REPORTS)),
):
    """Take a mark off the shift, returning the person to «Не відмічено» («Р-5»).

    The twin of the PUT above and gated identically. Before 20.09.2026 there was
    no way back from a mark: the switch flips present against absent, and «marked
    by mistake» could only be recorded as an absence, which payroll then pays out
    as one.
    """
    await foreman_service.assert_can_edit_shift(db, shift_id, current_user)
    await foreman_service.assert_worker_on_roster(db, current_user, worker_id)
    await foreman_service.clear_attendance(db, shift_id, worker_id, current_user)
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
    await foreman_service.assert_worker_on_roster(db, current_user, data.worker_id)
    log_id = await foreman_service.create_work_log(db, shift_id, data)
    await manager.notify_dashboard("work_log")
    return {"status": "success", "log_id": log_id}


@router.delete("/shift/log/{log_id}")
async def delete_work_log(
    log_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.SUBMIT_REPORTS)),
):
    await foreman_service.remove_work_log(db, log_id, current_user)
    await manager.notify_dashboard("work_log")
    return {"status": "success"}


@router.post("/shift/{shift_id}/close")
async def close_shift(
    shift_id: int,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.SUBMIT_REPORTS)),
):
    """
    Hands the shift in. Normally the foreman's own tablet; a supervisor passes
    assert_can_edit_shift for anybody's shift, and does so deliberately -- the
    control panel offers «Здати за бригадира» for a tablet that died mid-shift.
    current_user travels on so that case can be told apart from the ordinary
    one in the journal and in Telegram.
    """
    shift = await foreman_service.assert_can_edit_shift(db, shift_id, current_user)
    # Handing in somebody else's day is writing into their timesheet, and that
    # is what OVERRIDE_ATTENDANCE names. assert_can_edit_shift waves every
    # supervisor through by rank alone, and a bundle built at runtime can sit
    # at supervisor rank without holding the right -- the panel offers the
    # button to exactly the people who do, so the two must agree.
    if (
        shift.foreman_id != current_user.id
        and Permission.OVERRIDE_ATTENDANCE not in permissions_for(current_user)
    ):
        raise HTTPException(status_code=403, detail="Немає права здавати зміну за іншого бригадира")
    summary = await foreman_service.close_shift_and_notify(
        shift_id, db, background_tasks, actor=current_user
    )
    await manager.notify_dashboard("shift_closed")
    # «ДФ-3» C2: `handed_in` / `left_out` for a book under D9 only; every
    # other answer is the bare status it always was.
    return {"status": "success", **(summary or {})}


@router.post("/shift/{shift_id}/reopen")
async def reopen_shift(
    shift_id: int,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.SUBMIT_REPORTS)),
):
    """«Відкликати звіти»: closed → draft, so the day can be corrected and resubmitted."""
    await foreman_service.reopen_shift(db, shift_id, current_user, background_tasks)
    await manager.notify_dashboard("shift_reopened")
    return {"status": "success"}


@router.get("/shift/{shift_id}/readonly")
async def get_readonly_shift(
    shift_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.VIEW_ALL_LOGS)),
):
    # This route used to be open: by trying consecutive integers anyone could read
    # named data about sick leave, time off and absenteeism.
    return await foreman_service.get_readonly_shift_data(shift_id, db, current_user)


@router.post(
    "/shift/{shift_id}/complain",
    # Every complaint is a Telegram message into a manager's private chat, so
    # the route is rate limited like the other senders. Disagreements about a
    # day's marks arrive a handful at a time, not in a stream.
    dependencies=[Depends(RateLimit("complain", limit=10, window=600))],
)
async def submit_complaint(
    shift_id: int,
    payload: ComplainRequest,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.SUBMIT_REPORTS)),
):
    await foreman_service.process_complaint(
        shift_id, payroll_number(current_user), payload.text, db, background_tasks
    )
    return {"status": "success"}


class ConflictNoticeRequest(BaseModel):
    """The sender's own unsaved mark for one person («Р-23»)."""

    worker_id: int
    is_present: bool
    hours: int = Field(default=0, ge=0, le=24)
    minutes: int = Field(default=0, ge=0, le=59)
    absence_reason: Literal["sick", "vacation", "personal", "truancy"] | None = None


@router.post("/shift/{shift_id}/conflict-notice")
async def send_conflict_notice(
    shift_id: int,
    payload: ConflictNoticeRequest,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.SUBMIT_REPORTS)),
):
    """«Повідомити про розбіжність»: tell the other foremen now («Р-23»).

    Own shift only; one notice per person per shift in ten minutes (429 with
    how long ago); the journal keeps both versions.
    """
    message = await conflict_watch.send_conflict_notice(
        db,
        shift_id,
        payload.worker_id,
        payload.model_dump(exclude={"worker_id"}),
        current_user,
        background_tasks,
    )
    return {"status": "success", "message": message}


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
    result = await foreman_service.process_offline_sync(payload, db, background_tasks, current_user)
    await manager.notify_dashboard("shift_synced")
    # «Ж-4a»: the book's write-off moved a shelf — an open «Склад» refetches.
    await warehouse_ledger.announce(db)
    # «ДФ-3» C2: a book under D9 answers what went in and what did not, so the
    # tablet's success line can say it; every other answer stays bare.
    answer: dict[str, object] = {"status": "success"}
    for key in ("handed_in", "left_out"):
        if key in result:
            answer[key] = result[key]
    return answer


@router.get("/batteries/active")
async def get_active_batteries(
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.SUBMIT_REPORTS)),
):
    """What a foreman may record output against, as a bare array.

    A bare array and not `{"status": ..., "data": ...}`, which is the one thing
    about this route that may not change: `foreman.api.ts` hands the body
    straight to `validateList`, and the tablet has read it that way since it
    existed. «Ж-1» adds two nullable fields inside the rows and nothing around
    them — the maker of the cell the card is built on, and the cell's own code.

    The maker is why they are here. `BatteryPicker` filtered this list with
    three string literals compiled into the frontend, one of which matched no
    card at all, so a chip that looked like a filter emptied the picker instead;
    the chips are now derived from the cards the plant actually has. Null is a
    real value in both fields — a card named by hand has no cell, and a cell can
    have no maker (the three prismatic cards, whose factory nobody here has
    written down, and every code the migration captured out of a legacy
    article) — and the tablet draws «Інші» for exactly that group rather than
    inventing a name for it.

    **`outerjoin`, never `join`** — invariant 3, in a smaller table. An inner
    join would silently drop every card whose article the constructor cannot
    take apart and every card whose cell has no maker, which is to say it would
    take those batteries off the picker and out of the shift being recorded.
    """
    res = await db.execute(
        select(BatteryConfig, CellManufacturer.name)
        .outerjoin(BatteryCell, BatteryCell.code == BatteryConfig.cell_code)
        .outerjoin(CellManufacturer, CellManufacturer.code == BatteryCell.manufacturer_code)
        .where(BatteryConfig.is_active.is_(True))
        .order_by(BatteryConfig.name)
    )
    return [
        {
            "id": str(bat.id),
            "name": bat.name,
            # «КЯ-18»: today -- the picker shows the norm in force now (the column).
            "norm": bat.norm,
            "weight": bat.weight,
            "manufacturer": manufacturer,
            "cell_code": bat.cell_code,
            # «Ж-8»: the picker draws each card in its colour; None is neutral.
            "color": color_of(bat),
        }
        for bat, manufacturer in res.all()
    ]


@router.get("/defect-reasons")
async def get_defect_reasons(
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.SUBMIT_REPORTS)),
):
    """What the foreman may pick when recording scrap.

    Retired reasons are left out: they are what the plant used to say, and a
    dropdown is the one place that distinction matters. The stage list rides
    along in the same call — it is derived from the phases, so the tablet
    cannot hold a stale copy of it after a phase is renamed.
    """
    reasons = await defect_service.get_defect_reasons(db)
    return {
        "reasons": [{"id": r.id, "code": r.code} for r in reasons],
        "stages": list(DEFECT_STAGES),
    }


class ResolvePromotionRequest(BaseModel):
    # None when the tablet's answer is «Не пройшов стажування» — that ending
    # names no post and archives the person instead («К-N16»).
    chosen_spec: str | None = Field(default=None, min_length=1)
    # «Р-20»: the group picked first. Alone, it ends the trial on the group's
    # «типова посада»; beside a post, the post must be one of the group's.
    chosen_group: str | None = Field(default=None, min_length=1)
    # «Э-2»: «Продовжити стажування», by how many marked days and why.
    outcome: Literal["promoted", "failed", "extended"] = "promoted"
    extended_days: int | None = None
    extension_reason: str | None = Field(default=None, max_length=400)


@router.get("/trainee-promotions")
async def get_trainee_promotions(
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.SUBMIT_REPORTS)),
):
    """Trial periods that have ended and nobody has answered for yet.

    Every open row, not only the ones on this foreman's roster: the question is
    the plant's, brigades swap, and one that only a single tablet could answer
    would wait for that tablet. Behind SUBMIT_REPORTS because it is the tablet
    right, and because the answer is a post change the shop floor makes.
    «Ж-13»: a reader without the key is offered the plain posts alone.
    """
    return await trainee_promotions.list_open_promotions(db, current_user)


@router.post("/trainee-promotions/{promotion_id}/resolve")
async def resolve_trainee_promotion(
    promotion_id: int,
    data: ResolvePromotionRequest,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.SUBMIT_REPORTS)),
):
    """«Тепер він зварник» — the post changes and the question is closed.

    Or «Не пройшов стажування», which closes the same question the other way:
    the person is archived with that reason and leaves every roster («К-N16»).
    Or «Продовжити стажування» («Э-2»), which the tablet offers only to the
    people its question is put to — refused here for anybody below them.
    """
    if data.outcome == "extended" and not trainee_promotions.may_extend_on_tablet(current_user):
        raise HTTPException(status_code=403, detail=trainee_promotions.EXTENSION_TABLET_REFUSAL)
    result = await trainee_promotions.resolve_promotion(
        db,
        promotion_id,
        data.chosen_spec,
        current_user,
        outcome=data.outcome,
        chosen_group=data.chosen_group,
        extended_days=data.extended_days,
        extension_reason=data.extension_reason,
    )
    # The panels learn immediately, like an attendance edit does: a post change
    # moves the person in every roster that orders by «посада» (invariant 28).
    await manager.notify_dashboard("worker_updated")
    return result
