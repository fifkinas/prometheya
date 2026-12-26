import asyncio
from datetime import date, timedelta
from decimal import Decimal
from typing import Any, Literal

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    File,
    HTTPException,
    Query,
    Request,
    Response,
    UploadFile,
)
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from core.home_session import read_auth_settings
from core.permissions import Permission
from core.post_groups import PICKER_HEADINGS, POST_GROUP_LABELS, picker_heading
from core.ratelimit import RateLimit, client_ip
from core.role_registry import (
    FULL_AUTHORITY_RANK,
    SUPERVISOR_RANK,
    password_2fa_roles,
    refresh_roles,
    role_rank,
)
from core.schemas import EmploymentKind
from core.security import (
    COOKIE_PARAMS,
    RequireAnyPermission,
    RequirePermission,
    create_session_token,
    get_current_user,
    permissions_for,
    session_expire_minutes,
    session_id_of,
)
from core.stealth import authors_for, stealth_mask
from core.timeutils import content_disposition, today_kyiv
from database.config import get_db
from database.models import PayRate, Worker
from services import (
    admin_incomplete,
    admin_posts,
    admin_rights,
    admin_service,
    device_admin,
    employment_history,
    hik_sync,
    home_login,
    kiosk_service,
    label_layout_admin,
    pay_rates,
    people_journal,
    photo_only,
    photo_service,
    post_requests,
    printer_admin_service,
    printer_service,
    production_service,
    role_service,
    seat_notice,
    sign_in_standing,
    similar_people,
    station_pin,
    trainee_promotions,
    worker_badges,
    worker_duplicates,
    worker_journal,
    worker_merge,
)
from services.admin_archive import PEOPLE_ARE_NOT_DELETED
from services.admin_authority import (
    OFFICE_PICKER_NOTE,
    PRESENT_POST_NOTE,
    assert_can_manage,
    assignable_post,
    can_manage,
    employment_guard,
    grantable_rights,
    holds_office_key,
    is_office_post,
    refresh_post_facts,
)
from services.director_attendance import DAY_AHEAD_REFUSAL
from services.excel_service import create_excel_response, generate_shift_report_buffer
from services.spec_order import spec_priority_map
from services.ws_manager import manager

router = APIRouter(prefix="/api/v1/admin", tags=["admin"])


class SpecUpdate(BaseModel):
    unique_code: str | None = None
    specialization: str | None = None
    # Editable since 27.08.2026, and only because the «До заповнення» worklist
    # names «ПІБ повністю» as something to go and fix: an item nobody can act
    # on is worse than no item. Omitted is «не чіпати» — there is no null here,
    # because a person with no name is not a state the plant has.
    full_name: str | None = Field(default=None, min_length=3, max_length=120)
    # Contacts break the "None means unchanged" rule the flags below follow,
    # because null is a real value here: it is how the worker card asks for
    # «стерти контакт». The service reads model_fields_set to tell the two
    # apart, the same way it does for the stealth pair.
    phone: str | None = Field(default=None, max_length=32)
    email: str | None = Field(default=None, max_length=120)
    # No pay rates here any more. `hourly_rate` and the three piece rates were
    # editable on three screens, stored, and read by no calculation anywhere --
    # payroll prices hours against the two rates typed into its own modal and
    # the post's «Висока ставка» flag, and has never looked at a person's own
    # numbers (audit 26.08.2026, M-6). Four boxes a director fills in carefully
    # that change nothing are worse than four boxes that are not there.
    #
    # The columns stay in `workers` with what was typed into them: deleting a
    # figure somebody entered on purpose is not this change's business. If the
    # plant wants personal rates for real, the piece rates have data waiting
    # for them (`work_logs.task_type` is exactly «Паяння/Зварювання/Збірка») and
    # it is a feature to design -- starting with whether a defective piece is
    # paid, which is a question only the owner can answer.
    # None means "leave unchanged" -- the old `= False` default silently
    # un-hid a worker on any partial payload that omitted the field.
    is_hidden: bool | None = None
    is_hidden_from_status: bool | None = None
    # Stealth level 2: is_hidden plus this — visible ONLY on «Статуси бригадирів».
    show_in_status_when_hidden: bool | None = None
    # Whether this person appears in their OWN attendance list. None means
    # «leave unchanged», like the flags around it.
    can_mark_self: bool | None = None
    # These two cannot use None for "leave unchanged" — null is a meaningful
    # value here («безстроково», «без причини»). The service reads
    # model_fields_set to tell an omitted field from one sent as null.
    stealth_until: date | None = None
    stealth_reason: str | None = Field(default=None, max_length=300)
    # Same contract again: null is «вже працює», and it is the only way to
    # cancel a start date that was pushed in by mistake.
    starts_on: date | None = None
    # «Офіційно/неофіційно» and «Працює з». model_fields_set again, and for the
    # sharper reason: null is «не вказано» and «не знаю», which is a state HR
    # reaches deliberately when a card was filled in wrongly. A save from the
    # posts-only form must not clear either of them by omission.
    employment_kind: EmploymentKind | None = None
    employed_since: date | None = None
    # «Ж-9b»: the day the kind counts from, named by the kind on the card
    # since «Ж-11» («Офіційно з» and its two siblings). Sent beside a changed
    # kind (omitted = today), or alone to correct the current kind's date;
    # the rules are `admin_people._employment_change`.
    employment_kind_since: date | None = None
    # «ДЛ-1a» (P-159 D4): «Це інша людина» for a rename that resembles another
    # card. Read only when `full_name` moves; it lifts the similar-name check
    # and nothing else.
    allow_duplicate_name: bool = False
    # «К-N6», the owner's question 11 (11.09.2026): the answer to
    # «Змінити посаду?». False — the default, and what every older client
    # sends by omission — applies the new post's base and wipes the personal
    # exceptions; True repoints the bundle and keeps both arrays. Read only
    # when the post actually changes.
    keep_overrides: bool = False


class WorkerCreate(BaseModel):
    full_name: str = Field(min_length=3, max_length=120)
    # Optional since 21.08.2026, the owner: «можно без посады».
    # The person gets a payroll number and no post; both export paths
    # already price a postless worker as «Різноробочий».
    specialization: str | None = Field(default=None, max_length=60)
    # Optional on purpose: a foreman adding a new hire to today's crew rarely
    # has their phone or email, and demanding them blocked the whole flow.
    phone: str | None = Field(default=None, max_length=32)
    email: str | None = Field(default=None, max_length=120)
    # Manual «табельний номер»; empty/None means "assign the next free number".
    # Digits only — it doubles as the JWT `sub` (validated in the service).
    unique_code: str | None = Field(default=None, max_length=10)
    # The day the person appears on the foremen's rosters.
    # Omitted means «вже працює» — the shape every registration had before this
    # field existed, and still the common one: a foreman adding somebody to
    # today's crew is adding somebody who is standing in front of him.
    starts_on: date | None = None
    # Asked for at registration and not required, deliberately. A foreman
    # adding somebody to today's crew does not know how the office will employ
    # them, and refusing the registration over it would put the answer in the
    # hands of the person least likely to have it. HR sees the blank on the
    # «До заповнення» worklist the same evening.
    employment_kind: EmploymentKind | None = None
    # «Ж-11» (P-233 D4): since when that kind counts, from the order or the
    # contract. Not later than today; omitted is the old rule, the planned
    # first day or today. Read only beside a kind (`create_worker_manually`).
    # Either of the two, non-null, needs EXPORT_SALARY, as on the card: a
    # foreman's registration sends both null or a 403 comes back.
    employment_kind_since: date | None = None
    # The first working day, when it is already known — a rehire, or somebody
    # entered a week late. Omitted is the ordinary case: `employed_since` is
    # then stamped by the first attendance mark, which is the evidence rather
    # than a guess.
    employed_since: date | None = None
    # «Це інша людина» — sent only after the panel showed who the namesake is
    # and the person answered. Default false so the question is always asked
    # once: a name typed twice by accident is the commoner mistake, and the
    # plant genuinely does have two people of one name. It lifts the name check
    # and nothing else — the payroll number, the phone and the email stay
    # unique.
    allow_duplicate_name: bool = False


class SpecializationCreate(BaseModel):
    name: str = Field(min_length=2, max_length=60)
    # «Р-20»: the post's group, and «Права як у» — another post by its code or
    # a person by id, never both. Neither given: a clone of «Працівник», as
    # every post was created before. The service bounds the source by its
    # creator's rank and rights.
    group_code: str | None = Field(default=None, max_length=16)
    rights_from_post: str | None = Field(default=None, max_length=64)
    rights_from_worker: int | None = None
    # «Щ»: the rate of the list the post is paid at; none given — the default.
    pay_rate_id: int | None = None


class SpecializationUpdate(BaseModel):
    # None = leave unchanged, same partial-payload contract as SpecUpdate:
    # a retire-only payload must not reset the rate, and vice versa.
    is_retired: bool | None = None
    # «Щ»: the rate of the list, replacing the high-rate flag.
    pay_rate_id: int | None = None
    # «Р-20». The group is the one three-way field here: absent leaves it,
    # null clears it — read off `model_fields_set`, like the section list.
    group_code: str | None = Field(default=None, max_length=16)
    is_group_default: bool | None = None
    # «Э-1»: a trainee post's stage length in marked days. The bounds are the
    # service's (and the CHECK's), so a wrong number is a Ukrainian sentence.
    trainee_days: int | None = None


class PostRightsUpdate(BaseModel):
    # The same shape RoleEdit sends, minus identity: the bundle's name is the
    # post's name and its code is machinery, so neither is editable here.
    rank: int | None = Field(default=None, ge=0, le=6)
    permissions: list[str] | None = None
    is_management: bool | None = None
    long_session: bool | None = None
    # «Р-16»: absent leaves the list alone, an explicit null means «every
    # section the rights allow», a list names the sections and no others.
    control_panel_sections: list[str] | None = Field(default=None, max_length=20)


class WorkerPermissionUpdate(BaseModel):
    # One checkbox, not the whole list: two open dossiers must not silently
    # undo each other, and the journal names the single right that changed.
    permission: str = Field(min_length=2, max_length=40)
    enabled: bool


class RoleUpdate(BaseModel):
    # No longer a Literal: bundles are rows now, so the closed set lives in
    # `roles` and the checks are known_role() in the service (422) plus
    # fk_workers_system_role in the schema (invariant 9). A Literal here
    # would have made every new bundle unassignable until the next deploy.
    system_role: str = Field(min_length=2, max_length=40)


@router.get("/specializations")
async def list_specializations(
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.REGISTER_WORKERS)),
):
    """Posts that may be assigned from the dashboard, already translated.

    No «набір прав» label any more: since D1 the post's bundle IS the post —
    its name is the post's name — so the old line under the dropdown would
    only say every post's name twice.

    The bundle's CODE and RANK ride along all the same, and neither is for
    display. «Ж-1b» (05.09.2026) put «Директор» and «Керівник зміни» into the
    dictionary, so every post dropdown in the plant now offers two posts that
    hand out authority — and picking one is refused on save, by the ladder in
    `assert_registrable_bundle` on the registration form and by
    `role_grant_refusal` on the two people screens. A refusal after the click is
    the worst way to say «не для вас»: the dropdown greys the option out
    instead, and to do that it needs both ranks — the post's and the reader's —
    before it draws the list.
    """
    rows = await admin_service.get_specializations(db)
    # «БХ-1»: whether a post is one of «Інше» is the door's own question
    # (`admin_authority.is_office_post`), asked off the same snapshot.
    # «Ж-13»: and whether it is plain, off the bundles read afresh.
    await refresh_post_facts(db)
    return {
        "status": "success",
        "data": [
            {
                "value": row.code,
                # Straight off the row, not through the spec-registry cache: a
                # post created a moment ago is already in this query's result
                # while the cache may not have refreshed yet.
                "label": row.label_uk,
                # Read-only, for the greying-out above. The code alone cannot
                # answer the question: since D1 it is always `post_{id}`, and
                # GET /admin/roles filters post bundles out server-side
                # (role_service.list_roles), so no screen can look this rank up
                # for itself. It is sent from here or it is not available.
                "default_role_code": row.default_role_code,
                "default_role_rank": role_rank(row.default_role_code),
                # The three people forms suggest «Стажер» for «Оформлення» when a
                # trainee post is picked (owner, 11.09.2026, N2). They only
                # suggest: the two columns stay independent.
                "is_trainee": bool(row.is_trainee),
                # «БХ-1»: the two grouped pickers file the post under one of
                # `headings` below, and grey an office post out for a reader
                # without the key (`assigns_office`).
                "group_code": row.group_code,
                "heading": picker_heading(row.group_code, is_trainee=bool(row.is_trainee)),
                "office": is_office_post(row.code),
                # «Ж-13» rule 5: whether THIS reader may give the post. Every
                # post is still named (rosters and filters draw their labels
                # from here); an assignment picker drops the rows that say
                # false for a reader without the key, and the server refuses
                # them regardless (`admin_authority.post_grant_refusal`).
                "assignable": assignable_post(current_user, row.code),
            }
            for row in rows
        ],
        # «Ж-13»: the words beside the person's present post when the reader
        # cannot move them off it -- «{посада} ({present_post_note})».
        "present_post_note": PRESENT_POST_NOTE,
        # The grouped pickers' headings in their order, names included, so the
        # client keeps no copy of a group's name (`core.post_groups`).
        "headings": [{"key": key, "label": label} for key, label in PICKER_HEADINGS],
        # Whether the reader holds «Призначає посади з правами», and the reason
        # printed beside an office post when he does not. Sent from here
        # because /admin/specializations/manage, which ships the groups, is
        # behind MANAGE_POSTS -- a right the group leader does not hold.
        "assigns_office": holds_office_key(current_user),
        "office_note": OFFICE_PICKER_NOTE,
        # The reader's own step on the ladder — the same number, computed the
        # same way, that GET /admin/roles sends under this name.
        #
        # It has to be sent from HERE and not read off that route, which is the
        # bug this fixes: /admin/roles is behind ASSIGN_ROLES, while the four
        # screens that draw a «Посада» dropdown open on ACCESS_CONTROL_PANEL or
        # on REGISTER_WORKERS. Everybody holding both rights stands at rank 6,
        # for whom no post is ever out of reach — so a greying fed from there
        # greyed a row for nobody, and the readers it was written for (the new
        # «Керівник зміни», a foreman handed the panel by name) kept getting
        # the 403 after the click.
        #
        # Computed rather than named: a director appointed BY POST wears
        # `post_17`, a code no map compiled into the client knows, and asking
        # the client to guess its rank would answer 0 — every post greyed out on
        # the one screen that exists to hand posts out.
        "viewer_rank": role_rank(current_user.system_role),
    }


@router.get("/specializations/manage")
async def list_specializations_for_management(
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.MANAGE_POSTS)),
):
    """The whole dictionary, retired entries included — the director's view."""
    rows = await admin_service.get_specializations(db, include_retired=True)
    # `may_edit` below reads each post's rank from the registry, which answers
    # «Працівник» for a post bundle it has not refreshed yet.
    await refresh_roles(db)
    # Holders per post for the info modal: how many people would be affected
    # by retiring or re-pricing it.
    holders_res = await db.execute(
        select(Worker.specialization, func.count(Worker.id))
        .where(Worker.specialization.isnot(None))
        .group_by(Worker.specialization)
    )
    holders = dict(holders_res.tuples().all())
    # «Щ»: the live rates for the post's Select, with their amount today. Sent
    # here because MANAGE_POSTS does not open the rates list (EXPORT_SALARY).
    rate_options = await pay_rates.live_rate_options(db)
    rate_names = dict((await db.execute(select(PayRate.id, PayRate.label_uk))).tuples().all())
    amounts = {row["id"]: row["amount"] for row in rate_options}
    return {
        "status": "success",
        "data": [
            {
                "id": row.id,
                "value": row.code,
                "label": row.label_uk,
                "is_retired": row.is_retired,
                "pay_rate_id": row.pay_rate_id,
                "pay_rate_label": rate_names.get(row.pay_rate_id),
                "pay_rate_amount": amounts.get(row.pay_rate_id),
                "display_order": row.display_order,
                "holders": holders.get(row.code, 0),
                # «Р-20»: the post's group and whether the trainee picker
                # falls back to it when only the group is chosen.
                "group_code": row.group_code,
                "is_group_default": bool(row.is_group_default),
                # «Э-1»: the field «Днів стажування» shows on a trainee post only.
                "is_trainee": bool(row.is_trainee),
                "trainee_days": row.trainee_days,
                # «Р-16»: whether THIS viewer may change the row at all -- the
                # ladder, answered by the server so the client never keeps a
                # second copy of it.
                "may_edit": admin_posts.may_edit_post(current_user, row),
            }
            for row in rows
        ],
        # The group names in the order the card offers them — sent rather
        # than copied into the client, so the two cannot drift.
        "groups": [{"code": code, "label": label} for code, label in POST_GROUP_LABELS.items()],
        "pay_rates": rate_options,
        # «Р-16»: rank 5 and above retire a post and answer the requests;
        # everybody else asks. One flag for both, because it is one rule.
        "may_retire": admin_posts.may_retire_posts(current_user),
    }


class SpecializationReorder(BaseModel):
    # Every dictionary id in the new order, retired included — a partial list
    # is refused (see reorder_specializations).
    ordered_ids: list[int] = Field(min_length=1)


@router.put("/specializations/reorder")
async def reorder_specializations(
    data: SpecializationReorder,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.MANAGE_POSTS)),
):
    """Persist the director's drag-order; it drives every roster and report."""
    await admin_service.reorder_specializations(db, data.ordered_ids, current_user)
    return {"status": "success"}


class RoleCreate(BaseModel):
    # Latin lowercase; the human-readable name is `label`. Validated again in
    # the service against CODE_PATTERN — this bound only stops the absurd.
    code: str = Field(min_length=2, max_length=40)
    label: str = Field(min_length=2, max_length=60)
    # 0..6 is the whole ladder (ck_roles_rank); the service additionally refuses
    # anything at or above the caller's own rank.
    rank: int = Field(ge=0, le=6)
    permissions: list[str] = Field(default_factory=list)
    is_management: bool = False
    long_session: bool = False


class RoleEdit(BaseModel):
    # None = leave unchanged, the same partial-payload contract as everywhere
    # else in this router. `permissions` is the exception in spirit only: the
    # matrix sends the whole row, so a present list replaces the lot.
    label: str | None = Field(default=None, max_length=60)
    rank: int | None = Field(default=None, ge=0, le=6)
    permissions: list[str] | None = None
    is_management: bool | None = None
    long_session: bool | None = None
    # «Р-16», the same three-way contract as on «Права посади».
    control_panel_sections: list[str] | None = Field(default=None, max_length=20)


def _sections_edit(data: RoleEdit | PostRightsUpdate) -> role_service.PanelSectionsEdit:
    """The one field in this router where absent and null differ: absent is
    «не чіпати», null is «усі розділи», so it is read off `model_fields_set`."""
    if "control_panel_sections" not in data.model_fields_set:
        return role_service.KEEP_SECTIONS
    return data.control_panel_sections


@router.get("/roles")
async def list_system_roles(
    include_posts: bool = False,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.ASSIGN_ROLES)),
):
    """The rights matrix: every permission bundle with what it grants.

    Read behind ASSIGN_ROLES rather than MANAGE_SYSTEM since 27.08.2026: the
    dossier needs this list to fill its «набір прав» Select, and whoever may
    put a bundle on a person has to be able to see which bundles exist. Every
    bundle that held MANAGE_SYSTEM was seeded ASSIGN_ROLES in c8f3d1a7b264, so
    nobody who could read this lost it. The three write routes below did NOT
    move: editing what a bundle CONTAINS is a different act from choosing one.

    Read from `roles`/`role_permissions` rather than from the registry cache —
    this is the screen the director edits, and it must show what was just
    saved. `all_permissions` ships the columns of the matrix so the client
    never has to keep its own copy of the right codes, and `viewer_rank` plus
    `viewer_permissions` tell it which rows and which columns this particular
    director may touch — the same two guards `role_service` enforces, so the
    panel can grey a checkbox out instead of letting the save come back 403.

    `?include_posts=true` adds the posts' own bundles as read-only rows
    («Л-2d», fix 2) — most of the plant wears one, and a rights screen that
    lists only the seven builtins hides that. It needs MANAGE_SYSTEM, the right
    that already reads and writes «Права посади», because these rows are that
    screen's subject and this list is not where they are edited.
    """
    viewer_permissions = permissions_for(current_user)
    if include_posts and Permission.MANAGE_SYSTEM not in viewer_permissions:
        raise HTTPException(
            status_code=403,
            detail="Набори посад бачить той, хто має право «Керує системою».",
        )
    data = await role_service.list_roles(db, include_post_bases=include_posts)
    grantable = grantable_rights(current_user)
    return {
        "status": "success",
        "data": data,
        # «Ч-2»: the rows in group order with their prerequisites, and the
        # groups — one builder for the card and both bundle editors.
        **admin_rights.permission_catalog(),
        "viewer_rank": role_rank(current_user.system_role),
        # «ЗВ-4»: what he may tick, not only what he holds -- the key holder
        # gives the partner's floor read without holding it (`grantable_rights`).
        "viewer_permissions": [p.value for p in Permission if p in grantable],
        "full_authority_rank": FULL_AUTHORITY_RANK,
    }


@router.post("/roles", status_code=201)
async def create_system_role(
    data: RoleCreate,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.MANAGE_SYSTEM)),
):
    return {"status": "success", "data": await role_service.create_role(db, data, current_user)}


@router.put("/roles/{code}")
async def update_system_role(
    code: str,
    data: RoleEdit,
    request: Request,
    response: Response,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.MANAGE_SYSTEM)),
):
    """Rename a bundle, move it on the ladder, or re-tick its rights.

    A director may edit the bundle they are wearing (full authority manages its
    own step), and revoking a right bumps `token_version` for every holder —
    the actor included. `session_refreshed` says that happened, and the cookie
    below is the replacement: the alternative is a director who ticks a box and
    finds every panel empty, which is exactly the report a self role change was
    already fixed for.
    """
    result = await role_service.update_role(
        db,
        code,
        data,
        current_user,
        keep_session=session_id_of(request),
        panel_sections=_sections_edit(data),
    )
    if result.get("session_refreshed"):
        minutes = session_expire_minutes(current_user.system_role)
        # Carrying the SAME `sid` through. The device did not change -- the
        # rights on it did -- and minting a fresh id here would leave a dead
        # row in the person's «Пристрої» list and a phantom beside it.
        token = create_session_token(
            current_user,
            expires_delta=timedelta(minutes=minutes),
            session_id=session_id_of(request),
        )
        response.set_cookie(value=token, max_age=minutes * 60, **COOKIE_PARAMS)
    return {"status": "success", "data": result}


@router.delete("/roles/{code}")
async def delete_system_role(
    code: str,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.MANAGE_SYSTEM)),
):
    await role_service.delete_role(db, code, current_user)
    return {"status": "success"}


class PrinterCreate(BaseModel):
    # Latin lowercase, checked again in the service: this code is what
    # `label_kinds.printer_code` points at and what four call sites pass by
    # literal. The name a person reads is `label_uk`.
    code: str = Field(min_length=2, max_length=40)
    label_uk: str = Field(min_length=2, max_length=60)
    # Read off the printer's own self-test page, or by scripts/list_printers.py
    # on the server. `device_fallback` is where to write when the USB probe
    # finds nothing — a udev symlink, or «MOCK», which is also the switch that
    # makes printing an emulation off-hardware.
    usb_serial: str = Field(min_length=1, max_length=40, pattern=r"^[A-Za-z0-9_-]+$")
    device_fallback: str = Field(default="MOCK", max_length=120, pattern=r"^[A-Za-z0-9_/.-]*$")
    width_mm: int = Field(ge=10, le=200)
    height_mm: int = Field(ge=10, le=200)
    gap_mm: int = Field(ge=0, le=20)
    darkness: int = Field(ge=0, le=20)
    speed: int = Field(ge=1, le=10)
    is_active: bool = True
    # Whether this machine reads a set bit in a `Q` picture as white. One
    # checkbox, so a first test print that comes out a black rectangle costs a
    # label rather than a deploy.
    graphic_invert: bool = False
    # «НЛ-1a»: «Вид наклейок» — resident fonts, or the sticker drawn by the
    # server and sent as one picture (services/label_draw.py).
    print_mode: Literal["text", "picture"] = "text"


class PrinterEdit(BaseModel):
    # None = leave unchanged, the partial-payload contract of this whole router.
    # `code` is absent on purpose: renaming it would silently reassign every
    # label kind pointing at the old one.
    label_uk: str | None = Field(default=None, min_length=2, max_length=60)
    # `*`, not `+`: a station printer is created with an empty serial on
    # purpose -- its device is chosen by the table's own PC -- and the card
    # sends every field back as it stands, so `+` refused the whole save with
    # a regex the person cannot act on (owner, 19.09.2026).
    usb_serial: str | None = Field(default=None, max_length=40, pattern=r"^[A-Za-z0-9_-]*$")
    device_fallback: str | None = Field(default=None, max_length=120, pattern=r"^[A-Za-z0-9_/.-]*$")
    # A network printer's IPv4 address («Т-3»); the service decides which
    # addresses a card may carry, with a sentence.
    address: str | None = Field(default=None, max_length=45)
    width_mm: int | None = Field(default=None, ge=10, le=200)
    height_mm: int | None = Field(default=None, ge=10, le=200)
    gap_mm: int | None = Field(default=None, ge=0, le=20)
    darkness: int | None = Field(default=None, ge=0, le=20)
    speed: int | None = Field(default=None, ge=1, le=10)
    is_active: bool | None = None
    graphic_invert: bool | None = None
    print_mode: Literal["text", "picture"] | None = None


class NetworkPrinterCreate(BaseModel):
    # «Т-3»: a label, the address off the printer's self-test page, the roll.
    # The service checks the address against the plant's own ranges.
    label_uk: str = Field(default="", max_length=60)
    # No minimum lengths: a short or empty value reaches the service and is
    # refused with the sentence that names the plant's ranges, not a 422.
    address: str = Field(max_length=45)
    roll: str = Field(max_length=8)


class LabelKindAssign(BaseModel):
    printer_code: str = Field(min_length=2, max_length=40)


# «Принтери» — the server-room machines, the table printers and their agents,
# the test prints and which kind of sticker goes where — open on MANAGE_PRINTERS
# since 24.09.2026 («Р-16»), split off MANAGE_SYSTEM so a group leader can run
# the machines without the settings MANAGE_SYSTEM also opens. The tablet
# password further down stays on MANAGE_SYSTEM: rotating it relocks every
# station on the floor, which is not a printer question.
@router.get("/printers")
async def list_printers(
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.MANAGE_PRINTERS)),
):
    """«Принтери та формати»: the machines, and what prints on each.

    Read from the tables rather than from the registry cache — this is the
    screen somebody just saved on, and it has to show what was saved.
    """
    return {"status": "success", **await printer_admin_service.list_printers(db)}


@router.get("/printers/name-fit")
async def printers_name_fit(
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.MANAGE_PRINTERS)),
):
    """«Назви, що не влазять: N» per printer («НЛ-3b»): the active cards, by that printer's engine.

    A route of its own rather than a field of `/printers`: that list is polled
    every fifteen seconds, and this lays out the whole catalogue.

    `cure` («НЛ-4», F2): per printer, `draw` when a name kind that a card
    overflows prints by the printer's font and «Друкувати малюнком» switches
    it, `layout` when a saved «П-9» layout holds every such kind. A field
    beside `data`, so an older panel reads the answer it always read.
    """
    found, cures = await printer_admin_service.name_fit_report(db)
    return {"status": "success", "data": found, "cure": cures}


@router.post("/printers/{code}/draw-names")
async def printer_draw_names(
    code: str,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.MANAGE_PRINTERS)),
):
    """«Друкувати малюнком» («НЛ-4», F2): the printer's mode and its name kinds' switch in one go.

    One request and one transaction, journalled as the two panel changes it
    stands for; refused with the reason when a saved layout holds every name
    kind printed by the font, or there is none.
    """
    return {
        "status": "success",
        "data": await printer_admin_service.draw_names(db, code, current_user),
    }


class LabelRunDefaultBody(BaseModel):
    # No bounds here: an out-of-range number reaches the service and is
    # refused with the CHECK's Ukrainian sentence, not a 422 in English.
    quantity: int


@router.get("/label-run-default")
async def get_label_run_default(
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.MANAGE_PRINTERS)),
):
    """«Скільки етикеток пропонувати спочатку» («ДР-7»), read on «Принтери та формати»."""
    return {"status": "success", "data": await production_service.label_run_default(db)}


@router.put("/label-run-default")
async def put_label_run_default(
    body: LabelRunDefaultBody,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.MANAGE_SYSTEM)),
):
    """Change it: MANAGE_SYSTEM, the right the plant-wide settings sit under (P-176 D5)."""
    return {
        "status": "success",
        "data": await production_service.set_label_run_default(db, body.quantity, current_user),
    }


@router.get("/printers/discover")
async def discover_printers(
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.MANAGE_PRINTERS)),
):
    """The serials plugged in that no card names — for «Знайти новий принтер».

    The one field on the creation form nobody in the office could answer was
    the USB serial: it lived on the printer's self-test page or in
    `scripts/list_printers.py` on the server, so adding a fourth machine meant
    logging into the server after all (owner, 28.08.2026). The kernel already
    knows it. Known serials are filtered out — the answer is what is NEW.
    """
    return {
        "status": "success",
        "data": await printer_admin_service.discover_new_printers(db),
    }


@router.post("/printers", status_code=201)
async def create_printer(
    data: PrinterCreate,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.MANAGE_PRINTERS)),
):
    return {
        "status": "success",
        "data": await printer_admin_service.create_printer(db, data, current_user),
    }


@router.post(
    "/printers/network",
    status_code=201,
    dependencies=[Depends(RateLimit("printer_admin", limit=60, window=600))],
)
async def create_network_printer(
    data: NetworkPrinterCreate,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.MANAGE_PRINTERS)),
):
    """«Додати мережевий принтер» («Т-3», 03.10.2026): a Godex on port 9100."""
    return {
        "status": "success",
        "data": await printer_admin_service.create_network_printer(
            db, data.label_uk, data.address, data.roll, current_user
        ),
    }


@router.put("/printers/{code}")
async def update_printer(
    code: str,
    data: PrinterEdit,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.MANAGE_PRINTERS)),
):
    return {
        "status": "success",
        "data": await printer_admin_service.update_printer(db, code, data, current_user),
    }


@router.delete("/printers/{code}")
async def delete_printer(
    code: str,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.MANAGE_PRINTERS)),
):
    await printer_admin_service.delete_printer(db, code, current_user)
    return {"status": "success"}


# The three station routes below share one bucket. It is a ceiling on a
# screen a director opens by hand, not a pace: minting codes in a loop is the
# one thing here worth rate-limiting at all, and the enrol route has its own
# bucket on the agent's side of the wire.
_printer_admin_rate = Depends(RateLimit("printer_admin", limit=60, window=600))


@router.get("/printers/agents", dependencies=[_printer_admin_rate])
async def list_station_printers(
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.MANAGE_PRINTERS)),
) -> dict:
    """The «Принтери столів» card: every PC, its printers, and the Godex on it
    that no card holds yet («С-3», 27.09.2026).

    The printers' half of «Пристрої», for a holder of MANAGE_PRINTERS who does
    not hold MANAGE_DEVICES: a PC is added and a new printer attached here
    (`POST /admin/devices/agents`, `POST /admin/devices/{id}/attach`), the
    keyboards and monitors are not shown. «Додати принтер столу», the one-press
    card and PC of «М-6», is gone: a printer is attached when it is plugged in.
    """
    return {"status": "success", "data": await device_admin.list_station_pcs(db)}


@router.post("/printers/agents/{agent_id}/revoke", dependencies=[_printer_admin_rate])
async def revoke_print_agent(
    agent_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.MANAGE_PRINTERS)),
):
    """Stop that station printing. Undone by «Повернути ПК» (`/restore`) or a new code."""
    return {
        "status": "success",
        "data": await printer_admin_service.revoke_agent(db, agent_id, current_user),
    }


@router.post("/printers/agents/{agent_id}/restore", dependencies=[_printer_admin_rate])
async def restore_print_agent(
    agent_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.MANAGE_PRINTERS)),
):
    """«Повернути ПК» («ПГ-2»): undo a revoke, the key unchanged; the revoke's own right."""
    return {
        "status": "success",
        "data": await printer_admin_service.restore_agent(db, agent_id, current_user),
    }


@router.post("/printers/agents/{agent_id}/enrollment-code", dependencies=[_printer_admin_rate])
async def new_print_agent_code(
    agent_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.MANAGE_PRINTERS)),
):
    """A fresh enrolment code for the same printer -- after a revoke, or a lost key."""
    return {
        "status": "success",
        "data": await printer_admin_service.new_enrollment_code(db, agent_id, current_user),
    }


@router.post("/printers/{code}/test")
async def test_print(
    code: str,
    unit_qr_mode: Literal["native", "bitmap"] | None = None,
    ruler: bool = False,
    picture: bool = False,
    kind: str | None = Query(None, max_length=40),
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.MANAGE_PRINTERS)),
):
    """One label at one machine, and the truth about what happened.

    The panel could already say «Готово» while nothing came out — the card's
    device may hold MOCK, which is emulation, or name a path no udev rule ever
    created. Both are invisible from a print form. This waits for the outcome
    instead of reporting the queue.

    `unit_qr_mode` is the printer-day diagnostic («З-0», 11.09.2026): the unit QR
    label in one render mode on this machine, so the verdict in
    docs/printing.md is read off paper and not off a job file.

    `ruler` is the «лінійка шрифтів» («Ж-1f»): one label of the faces B, C and
    D on a 58 x 40 or 65 x 20 roll, photographed to measure the narrower two.

    `picture` («НЛ-1a») is one sticker drawn by the server and sent as a `Q`
    picture — what this machine will print once «Вид наклейок» is «Малюнок».
    With `kind` («НЛ-1b») it is that kind's own sticker drawn: the proof
    beside the kind's «Малюнком» switch.
    """
    return {
        "status": "success",
        **await printer_service.queue_test_print(
            db, code, unit_qr_mode, ruler, current_user, picture=picture, kind=kind
        ),
    }


@router.put("/label-kinds/{code}")
async def assign_label_kind(
    code: str,
    data: LabelKindAssign,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.MANAGE_PRINTERS)),
):
    """Send one kind of sticker to a different machine — no deploy involved."""
    return {
        "status": "success",
        "data": await printer_admin_service.assign_label_kind(
            db, code, data.printer_code, current_user
        ),
    }


class LabelKindDrawn(BaseModel):
    drawn: bool


@router.put("/label-kinds/{code}/drawn")
async def set_label_kind_drawn(
    code: str,
    data: LabelKindDrawn,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.MANAGE_PRINTERS)),
):
    """Turn one kind's «Малюнком» on or off («НЛ-1b»); journalled, refused with its reason.

    On MANAGE_PRINTERS with its neighbours on «Принтери та формати» — the
    printer card and the kind's assignment above — not MANAGE_SYSTEM.
    """
    return {
        "status": "success",
        "data": await printer_admin_service.set_label_kind_drawn(
            db, code, data.drawn, current_user
        ),
    }


# «Макети наклейок» («П-9», 10.10.2026): the unit label and both battery
# stickers laid out by hand, per kind and roll, every saved version kept. On
# MANAGE_PRINTERS with the rest of «Принтери»: the person who points a kind at
# a machine is the person who arranges what it prints. The roll is two query
# or body numbers rather than a printer code, because a layout belongs to the
# roll -- every station printer holding it prints the same version.
class LabelLayoutDraft(BaseModel):
    w: int = Field(ge=10, le=300)
    h: int = Field(ge=10, le=300)
    # Typed loosely on purpose: `label_layouts.clean_items` says what is wrong
    # with an element in a sentence, which a schema error here would not.
    items: list[Any] = Field(max_length=64)


class LabelLayoutSave(LabelLayoutDraft):
    note: str | None = Field(default=None, max_length=400)
    over_version: int = Field(ge=0)


class LabelLayoutRestore(BaseModel):
    w: int = Field(ge=10, le=300)
    h: int = Field(ge=10, le=300)
    # 0 is «Як у коді»: the saved versions stop printing and the code's own
    # builder lays the label out again.
    version: int = Field(ge=0)


class LabelLayoutTestPrint(LabelLayoutDraft):
    printer_code: str = Field(min_length=2, max_length=40)


@router.get("/label-layouts")
async def list_label_layouts(
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.MANAGE_PRINTERS)),
):
    """«Макети наклейок»: one row per kind and roll, the printing version beside it.

    `rolls` is every roll the plant's cards hold, named by its machines: the
    choices of «Додати макет для іншого рулону» («П-9b»), beside the list so the
    band needs no second request.
    """
    return {
        "status": "success",
        "data": await label_layout_admin.list_layouts(db),
        "rolls": label_layout_admin.plant_rolls(),
    }


@router.get("/label-layouts/{kind}")
async def label_layout_detail(
    kind: str,
    w: int = Query(ge=10, le=300),
    h: int = Query(ge=10, le=300),
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.MANAGE_PRINTERS)),
):
    """The editor's start: the fields, the roll's rules, the code's layout and the versions.

    Any roll 10-300 mm opens, held by a card or not: a layout can be made ahead
    for a roll no machine holds yet. A roll the kind cannot be laid out on at
    all is a 422 in the builder's own sentence.
    """
    return {"status": "success", "data": await label_layout_admin.layout_detail(db, kind, w, h)}


@router.post(
    "/label-layouts/{kind}/preview",
    dependencies=[Depends(RateLimit("label_layout_preview", limit=600, window=600))],
)
async def preview_label_layout(
    kind: str,
    data: LabelLayoutDraft,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.MANAGE_PRINTERS)),
):
    """The server's picture of a draft, with the warnings; a refusal is the save's own 422.

    JSON rather than a bare PNG, so the warnings travel with the picture they
    are about. One request per drag released, debounced on the page.
    """
    return {
        "status": "success",
        "data": await label_layout_admin.preview_layout(db, kind, data.w, data.h, data.items),
    }


@router.post("/label-layouts/{kind}")
async def save_label_layout(
    kind: str,
    data: LabelLayoutSave,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.MANAGE_PRINTERS)),
):
    """Save the draft as the next version; the next label off the queue prints it.

    `over_version` is the newest version the editor opened on (0 for none): a
    save drawn over an older one is a 409 naming who saved the newer one.
    """
    return {
        "status": "success",
        "data": await label_layout_admin.save_layout(
            db, current_user, kind, data.w, data.h, data.items, data.note, data.over_version
        ),
    }


@router.post("/label-layouts/{kind}/restore")
async def restore_label_layout(
    kind: str,
    data: LabelLayoutRestore,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.MANAGE_PRINTERS)),
):
    """«Повернути цю версію»: a copy of it becomes the newest. Version 0 is «Як у коді»."""
    return {
        "status": "success",
        "data": await label_layout_admin.restore_layout(
            db, current_user, kind, data.w, data.h, data.version
        ),
    }


@router.post(
    "/label-layouts/{kind}/test-print",
    dependencies=[Depends(RateLimit("label_layout_test", limit=20, window=600))],
)
async def test_print_label_layout(
    kind: str,
    data: LabelLayoutTestPrint,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.MANAGE_PRINTERS)),
):
    """One label of the unsaved draft on a machine with that roll, and what happened.

    The sample values, with the diagnostic serial that is never on a real pack,
    so a test label that strays onto the floor credits nobody.
    """
    return {
        "status": "success",
        **await label_layout_admin.test_print_layout(
            db, current_user, kind, data.w, data.h, data.items, data.printer_code
        ),
    }


@router.post("/specializations", status_code=201)
async def create_specialization(
    data: SpecializationCreate,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.MANAGE_POSTS)),
):
    spec = await admin_service.create_specialization(
        db,
        data.name,
        current_user,
        background_tasks,
        group_code=data.group_code,
        rights_from_post=data.rights_from_post,
        rights_from_worker=data.rights_from_worker,
        pay_rate_id=data.pay_rate_id,
    )
    return {
        "status": "success",
        "data": {"id": spec.id, "value": spec.code, "label": spec.label_uk},
    }


@router.put("/specializations/{spec_id}")
async def update_specialization(
    spec_id: int,
    data: SpecializationUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.MANAGE_POSTS)),
):
    await admin_service.update_specialization_flags(
        db,
        spec_id,
        data.is_retired,
        data.pay_rate_id,
        current_user,
        group=(
            data.group_code if "group_code" in data.model_fields_set else admin_posts.KEEP_GROUP
        ),
        group_default=data.is_group_default,
        trainee_days=data.trainee_days,
    )
    return {"status": "success"}


class PostDeletionRequestCreate(BaseModel):
    reason: str = Field(min_length=1, max_length=300)


class PostDeletionDecision(BaseModel):
    accept: bool
    # Required on a decline -- the service says so in words; optional on an
    # accept.
    note: str | None = Field(default=None, max_length=300)


@router.get("/post-requests")
async def list_post_requests(
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.MANAGE_POSTS)),
):
    """«Запросити видалення» («Р-16»): what is open, and what was answered lately."""
    data = await post_requests.list_requests(db)
    return {"status": "success", "data": await authors_for(db, current_user, data)}


@router.post("/specializations/{spec_id}/deletion-request", status_code=201)
async def request_post_deletion(
    spec_id: int,
    data: PostDeletionRequestCreate,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.MANAGE_POSTS)),
):
    """Ask for a post to be retired. Whoever sees the dictionary may ask."""
    row = await post_requests.open_request(
        db, spec_id, reason=data.reason, actor=current_user, background_tasks=background_tasks
    )
    await manager.notify_dashboard("post_requests")
    return {"status": "success", "data": await authors_for(db, current_user, row)}


@router.post("/post-requests/{request_id}/decide")
async def decide_post_request(
    request_id: int,
    data: PostDeletionDecision,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.MANAGE_POSTS)),
):
    """Accept (the post is retired) or decline with a line. Rank 5 and above."""
    row = await post_requests.decide_request(
        db,
        request_id,
        accept=data.accept,
        note=data.note,
        actor=current_user,
        background_tasks=background_tasks,
    )
    await manager.notify_dashboard("post_requests")
    return {"status": "success", "data": await authors_for(db, current_user, row)}


@router.get("/specializations/{spec_id}/permissions")
async def get_specialization_permissions(
    spec_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(get_current_user),
):
    """«Права посади»: the post's own bundle, read fresh from the tables.

    Reading is MANAGE_POSTS since «Л-2d» (fix 1); writing stays MANAGE_SYSTEM
    on the PUT below. Naming a post is HR's work and deciding what it may do is
    not — that split stands — but it was enforced by hiding the answer, so
    whoever names posts could not see what the one they were naming actually
    grants, and «this post does nothing» / «this post opens the panel» is
    exactly what they need before they put somebody on it.

    Either right opens the read, not MANAGE_POSTS alone: MANAGE_SYSTEM does not
    imply MANAGE_POSTS (see `core/permissions.py`), so a bundle a director
    builds could otherwise hold the key to the save and not to the screen.

    The payload carries `editable` and, when false, the sentence to print
    instead of the save controls: a reader who is not a writer must not be
    handed a form that 403s at the end.
    """
    held = permissions_for(current_user)
    if Permission.MANAGE_POSTS not in held and Permission.MANAGE_SYSTEM not in held:
        raise HTTPException(
            status_code=403,
            detail=(
                "Права посади бачить той, хто має право «Керує довідником посад» "
                "або «Керує системою»."
            ),
        )
    return {
        "status": "success",
        "data": await admin_rights.post_rights_payload(db, spec_id, current_user),
    }


@router.put("/specializations/{spec_id}/permissions")
async def update_specialization_permissions(
    spec_id: int,
    data: PostRightsUpdate,
    request: Request,
    response: Response,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.MANAGE_SYSTEM)),
):
    """Edit what the post grants — role_service.update_role under a post's
    address, so the ladder guards, the protected floor, the holders' session
    bump and the journal are all the same rules as «Системні ролі».

    The cookie dance below is the same repair update_system_role makes: the
    actor may be wearing the very bundle they narrowed, and `session_refreshed`
    says the bump reached them too.
    """
    result = await admin_rights.update_post_rights(
        db,
        spec_id,
        data,
        current_user,
        keep_session=session_id_of(request),
        panel_sections=_sections_edit(data),
    )
    if result.get("session_refreshed"):
        minutes = session_expire_minutes(current_user.system_role)
        token = create_session_token(
            current_user,
            expires_delta=timedelta(minutes=minutes),
            session_id=session_id_of(request),
        )
        response.set_cookie(value=token, max_age=minutes * 60, **COOKIE_PARAMS)
    return {"status": "success", "data": result}


@router.get("/workers/similar")
async def find_similar_workers(
    name: str = Query(default="", max_length=120),
    exclude_id: int | None = Query(default=None),
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.REGISTER_WORKERS)),
):
    """«ДЛ-1a» (P-159 D3): the cards a name being typed already resembles.

    The form asks while the name is typed, so the warning is on the screen
    before «Додати», not in a dialog after it. The SAME gate as the create
    route below, and a structural test holds the two equal: whoever may add a
    person may ask who is already there, and nobody else may read the roster
    through this door. `exclude_id` is the card being renamed.

    A name of fewer than two words answers an empty list — the form does not
    ask yet, and one word matches half the plant. A hidden card is never
    listed; `any` still says a similar card exists, with the sentence that
    names nobody.
    """
    people = await similar_people.find_similar(db, name, viewer=current_user, exclude_id=exclude_id)
    return {
        "status": "success",
        "data": {
            "any": bool(people),
            "detail": similar_people.similar_sentence(people) if people else None,
            "matches": similar_people.matches_payload(people),
        },
    }


@router.get("/workers/duplicates")
async def list_possible_duplicates(
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.MERGE_WORKERS)),
):
    """«ДЛ-1c» S1: the open pairs and the pairs marked as two people.

    The open pairs are every pair the matcher finds on the roster minus the
    marked ones, plus each card archived as «Дубль реєстрації» with its best
    match. A pair with a hidden card is not shown to a reader below the
    stealth gate.
    """
    return {
        "status": "success",
        "data": {
            "open": await worker_duplicates.open_pairs(db, current_user),
            "distinct": await worker_duplicates.distinct_pairs(db, current_user),
        },
    }


@router.get("/workers/removals")
async def list_worker_removals(
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.MERGE_WORKERS)),
):
    """«ДЛ-1c» S1 block 3: the merged and removed cards, newest first (P-159 D8, A7)."""
    return {"status": "success", "data": await worker_duplicates.removals(db, current_user)}


class DistinctPairRequest(BaseModel):
    """«Це різні люди»: two cards, either order."""

    a: int
    b: int


@router.post("/workers/distinct-pairs")
async def mark_distinct_pair(
    body: DistinctPairRequest,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.MERGE_WORKERS)),
):
    """«ДЛ-1c» S1: the pair leaves the open list. Reversible, so no confirmation."""
    await worker_duplicates.mark_distinct(db, body.a, body.b, current_user)
    await db.commit()
    return {"status": "success", "data": {"a": min(body.a, body.b), "b": max(body.a, body.b)}}


@router.delete("/workers/distinct-pairs")
async def unmark_distinct_pair(
    a: int = Query(...),
    b: int = Query(...),
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.MERGE_WORKERS)),
):
    """«ДЛ-1c» S1 «Зняти позначку»: the pair may be raised again."""
    removed = await worker_duplicates.unmark_distinct(db, a, b, current_user)
    await db.commit()
    return {"status": "success", "data": {"removed": removed}}


@router.get("/workers/{worker_id}/remove-empty-preview")
async def preview_remove_empty_worker(
    worker_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.MERGE_WORKERS)),
):
    """«ДЛ-1c» S3: what the card holds, read before «Видалити порожню картку». Reads only."""
    return {
        "status": "success",
        "data": await worker_merge.empty_preview(db, worker_id, current_user),
    }


class WorkerMergeRequest(BaseModel):
    """«ДЛ-1b»: the card that stays, and the digest of the plan the person read."""

    into: int
    digest: str = Field(min_length=1, max_length=128)


@router.get("/workers/{worker_id}/merge-preview")
async def preview_worker_merge(
    worker_id: int,
    into: int = Query(...),
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.MERGE_WORKERS)),
):
    """«ДЛ-1b» (P-159 D7): what merging card `worker_id` into card `into` would do.

    Both cards side by side, a line per table, the blockers as sentences with
    their repair, and the digest the merge must be sent back with. Reads only.
    """
    data = await worker_merge.preview(db, worker_id, into, current_user)
    return {"status": "success", "data": data}


@router.post("/workers/{worker_id}/merge")
async def merge_worker(
    worker_id: int,
    body: WorkerMergeRequest,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.MERGE_WORKERS)),
):
    """«ДЛ-1b» (P-159 D7): card `worker_id` is merged into `body.into` and deleted.

    One transaction: refused with «Дані змінилися — перегляньте ще раз» when
    the plan moved since the preview, refused while a blocker stands.
    """
    data = await worker_merge.merge(db, worker_id, body.into, body.digest, current_user)
    await db.commit()
    return {"status": "success", "data": data}


@router.post("/workers/{worker_id}/remove-empty")
async def remove_empty_worker(
    worker_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.MERGE_WORKERS)),
):
    """«ДЛ-1b» (P-159 D11): a card typed by mistake, holding nothing a person did, is removed.

    Otherwise refused with the list of what the card holds and the way out —
    the merge or the archive.
    """
    data = await worker_merge.remove_empty(db, worker_id, current_user)
    await db.commit()
    return {"status": "success", "data": data}


@router.post("/workers", status_code=201)
async def create_worker(
    data: WorkerCreate,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.REGISTER_WORKERS)),
):
    """
    Add a person without the tablet QR dance.

    Until now the only way into the staff list was for the new hire to scan the
    tablet with their own phone inside a two-minute window — awkward with one
    tablet and two foremen, and impossible for anyone without a smartphone.
    """
    worker = await admin_service.create_worker_manually(db, data, current_user)
    # After the service's commit: a new hire reaches the door within the minute
    # rather than at the next ten-minute pass («ХК-1»).
    hik_sync.wake(background_tasks)
    return {
        "status": "success",
        "worker": {
            "id": worker.id,
            "unique_code": worker.unique_code,
            "full_name": worker.full_name,
            "specialization": worker.specialization,
        },
    }


@router.get("/leaderboard")
async def get_leaderboard(
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.VIEW_ALL_LOGS)),
):
    # This route used to be open and anonymously returned each worker's
    # unique_code, every hourly rate and the is_hidden flag. This is where the codes
    # came from that were then passed in the admin-code header.
    #
    # The rates went on leaving with it for everyone holding VIEW_ALL_LOGS —
    # HR reads this roster too, and her screen never drew them, so nobody
    # noticed they were in the payload. The stealth paperwork went with them
    # for the same reason and was found the same way (audit 26.08.2026, H-3),
    # and it is what `full_authority` still gates: the rates themselves are off
    # the payload entirely since M-6, because nothing was reading them.
    # Rank 5 since «Х-2» (07.10.2026): the stealth switches open at
    # «Керівник зміни», and the papers follow the switches.
    full_authority = role_rank(current_user.system_role) >= SUPERVISOR_RANK
    # «Офіційно/неофіційно» and «Працює з» ride on EXPORT_SALARY, which is the
    # right that already separates the office from the shop floor — see the
    # docstring of get_leaderboard_data. Read off the person's EFFECTIVE
    # rights (bundle plus the per-person overlay), so a right handed out in
    # the dossier opens the same columns a bundle row would.
    office = Permission.EXPORT_SALARY in permissions_for(current_user)
    data = await admin_service.get_leaderboard_data(
        db, full_authority=full_authority, office=office, viewer=current_user
    )
    return {"status": "success", "data": data}


@router.put("/worker/{worker_id}/specialization")
async def update_worker_specialization(
    worker_id: int,
    data: SpecUpdate,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(
        # Two doors since «Р-15» (24.09.2026). REGISTER_WORKERS opens the whole
        # card for the whole plant, as it always has; ASSIGN_TRADE_POSTS opens
        # the post field alone, for the people on the caller's own section of
        # the floor. Which one this was is decided again in the service, where
        # the narrow door's four refusals live -- a gate can only say yes or no,
        # and a refusal with no repair in it is the thing this plant does not
        # ship.
        # «БХ-1» (13.11.2026) adds the third: ASSIGN_OFFICE_POSTS opens the
        # post field alone, onto or off a post of «Інше».
        RequireAnyPermission(
            Permission.REGISTER_WORKERS,
            Permission.ASSIGN_TRADE_POSTS,
            Permission.ASSIGN_OFFICE_POSTS,
        )
    ),
):
    rights_reset = await admin_service.update_worker_profile(db, worker_id, data, current_user)
    # Every save, not only a rename: the reconcile is idempotent and cheap,
    # and guessing which fields matter to the door is how one gets missed.
    hik_sync.wake(background_tasks)
    # `rights_reset` is a report, not a question: the question was asked
    # BEFORE sending, and since «К-N6» its answer travels as `keep_overrides`
    # — the new post's base with the exceptions wiped (the default), or the
    # new base with them kept (`kept_overrides` counts those). None when the
    # post did not change or the move landed on the bundle already worn.
    answer: dict = {"rights_reset": rights_reset}
    # «Ж-9» (P-154 B3): the office's block as the base now holds it — the card
    # redraws «до того …» and «Скасувати останню зміну» from it. Only for a
    # holder of EXPORT_SALARY, the right every screen reads the column behind.
    if Permission.EXPORT_SALARY in permissions_for(current_user):
        saved = await db.get(Worker, worker_id, populate_existing=True)
        if saved is not None:
            answer["employment"] = {
                **await employment_history.card_block(db, saved),
                **employment_guard(current_user, saved.id),
            }
    return {"status": "success", "data": answer}


@router.post(
    "/workers/{worker_id}/employment-kind/undo",
    dependencies=[Depends(RateLimit("employment_undo", limit=30, window=600))],
)
async def undo_worker_employment_change(
    worker_id: int,
    db: AsyncSession = Depends(get_db),
    # The card's save gate (REGISTER_WORKERS); the service then asks for
    # EXPORT_SALARY exactly as the save does for these two fields. A POST, so
    # the view-as mode refuses it before it gets here (`VIEW_AS_WRITE_REFUSAL`).
    current_user: Worker = Depends(RequirePermission(Permission.REGISTER_WORKERS)),
):
    """«Скасувати останню зміну» (P-154 B2, act 3): the current run takes the previous kind.

    Answers the card's «Оформлення» block as the save returns it; 409 with the
    plan's sentence when this is the first kind in the history.
    """
    data = await admin_service.undo_employment_change(db, worker_id, current_user)
    return {"status": "success", "data": data}


class PersonalPayRate(BaseModel):
    """A person's own hourly amount from a date («Щ»); null returns him to the post's."""

    amount: Decimal | None = Field(default=None, gt=0, le=100_000, decimal_places=2)
    valid_from: date
    note: str | None = Field(default=None, max_length=200)


@router.get("/worker/{worker_id}/pay-rate")
async def get_worker_pay_rate(
    worker_id: int,
    db: AsyncSession = Depends(get_db),
    # EXPORT_SALARY, not the post-change right: a brigadier who may re-post a
    # person must not re-price him (decision 4 of «Щ»).
    current_user: Worker = Depends(RequirePermission(Permission.EXPORT_SALARY)),
):
    """The «Ставка» block of the person's «Оплати» tab: now, the post's, the history."""
    data = await pay_rates.worker_rate(db, worker_id)
    await db.commit()
    return {"status": "success", "data": await authors_for(db, current_user, data)}


@router.post(
    "/worker/{worker_id}/pay-rate",
    dependencies=[Depends(RateLimit("payroll_rates", limit=30, window=600))],
)
async def set_worker_pay_rate(
    worker_id: int,
    payload: PersonalPayRate,
    db: AsyncSession = Depends(get_db),
    # «БХ-2a»: re-pricing a person is a rule of how he is paid -- MANAGE_PAY_RATES;
    # EXPORT_SALARY reads the block above, and «Бухгалтер» holds only that.
    current_user: Worker = Depends(RequirePermission(Permission.MANAGE_PAY_RATES)),
):
    data = await pay_rates.set_personal(
        db, worker_id, payload.amount, payload.valid_from, payload.note, current_user
    )
    await db.commit()
    return {"status": "success", "data": await authors_for(db, current_user, data)}


@router.delete(
    "/worker/{worker_id}/pay-rate/{valid_from}",
    dependencies=[Depends(RateLimit("payroll_rates", limit=30, window=600))],
)
async def withdraw_worker_pay_rate(
    worker_id: int,
    valid_from: date,
    db: AsyncSession = Depends(get_db),
    # «БХ-2a»: the same right as setting the entry.
    current_user: Worker = Depends(RequirePermission(Permission.MANAGE_PAY_RATES)),
):
    """«Скасувати запис» — a personal entry that has not started yet; a started one is 409."""
    data = await pay_rates.withdraw_personal(db, worker_id, valid_from, current_user)
    await db.commit()
    return {"status": "success", "data": await authors_for(db, current_user, data)}


@router.post("/worker/{worker_id}/rights/apply-post-base")
async def apply_worker_post_base(
    worker_id: int,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.ASSIGN_ROLES)),
):
    """«Повернути права посади» — the post-change wipe without a post change.

    «К-N6» (owner, 11.09.2026): once a post change may keep the personal
    exceptions, the dossier needs a way to drop them later. ASSIGN_ROLES, the
    right the «Права» tab is behind, plus the rank ladder in the service —
    see `admin_rights.apply_post_base`.
    """
    data = await admin_rights.apply_post_base(db, worker_id, current_user)
    # After the service's commit: the bundle can decide whether the person is
    # an outside partner, and so whether they keep the door («ХК-1b»).
    hik_sync.wake(background_tasks)
    return {"status": "success", "data": data}


@router.get("/worker/{worker_id}/contacts")
async def get_worker_contacts(
    worker_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.REGISTER_WORKERS)),
):
    """Phone and email for one person, read by the card that is about to edit them.

    Not part of /admin/leaderboard on purpose: that payload is refetched every
    two minutes on every management screen, and personal contacts have no
    business sitting in a browser that never draws them.
    """
    data = await admin_service.get_worker_contacts(db, worker_id, current_user)
    return {"status": "success", "data": data}


@router.get("/worker/{worker_id}/permissions")
async def get_worker_permissions(
    worker_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.ASSIGN_ROLES)),
):
    """The dossier's «Права» tab: the post's base, the person's deviations,
    the effective set, and what THIS viewer may touch — sent as data
    (`editable`, `locked`, `viewer_permissions`) so the panel greys a checkbox
    out instead of letting the save come back 403."""
    return {
        "status": "success",
        "data": await admin_rights.worker_rights_payload(db, worker_id, current_user),
    }


@router.put("/worker/{worker_id}/permissions")
async def set_worker_permission(
    worker_id: int,
    data: WorkerPermissionUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.ASSIGN_ROLES)),
):
    """One checkbox of one person's rights («окремо від посади»).

    Replaced PUT /worker/{id}/elite in D1: the per-person Control Panel
    switch became an ordinary ACCESS_CONTROL_PANEL row in the granted array.
    Taking a right away ends the person's sessions; handing one out does not.
    """
    result = await admin_rights.set_worker_permission(
        db, worker_id, data.permission, data.enabled, current_user
    )
    return {"status": "success", "data": result}


@router.put("/worker/{worker_id}/role")
async def update_worker_role(
    worker_id: int,
    data: RoleUpdate,
    request: Request,
    response: Response,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.ASSIGN_ROLES)),
):
    """
    Change a person's SYSTEM role — access rights, not their trade.

    Somebody else's live session dies with the old role when the move takes
    something away (token_version bump); their next request answers 401 and
    the login lands them in whatever the new role allows. That revocation is
    the whole point of the counter: a cookie's lifetime is fixed when it is
    minted, so a demoted foreman would otherwise carry a 30-day session into a
    role entitled to twelve hours and only from the factory LAN. A move that
    only adds keeps the session since «Х-4» (08.10.2026) — a promotion into a
    password post meets the person on that same phone with «Вас підвищено».

    Changing your OWN role used to go the same way, and there it protects
    nothing: this request arrived signed by a live cookie a moment ago, and
    the server is the party that changed the role. The owner moved himself
    «Керівник» to «Директор» — two separate bundles at rank 6 in August, one
    of them since retired and the other now wearing the surviving name — and
    watched every panel empty out, because the open page kept sending a cookie
    the bump had just killed (owner report, 19.08.2026). So the actor gets a
    replacement in the same response.

    The other revocation path, a permission-bundle edit, could not reach the
    actor at all until 21.08.2026, because a bundle at your own rank was not
    editable. Full authority manages its own step now, so that path grew the
    same repair: see `update_system_role` below.

    `needs_password` is the half of the promotion the person still has to
    finish. A role that signs in with a password is useless to somebody who
    has none, and a shop-floor worker never had one, so the answer says so.
    Since «СК-54» (P-187.4) a keeper's move also answers `first_password`:
    the hour it opened and the six digits, once, for the keeper to read out;
    anybody else's move opens nothing and the field is null.
    """
    worker, first_password = await admin_service.update_worker_role(
        db,
        worker_id,
        data.system_role,
        current_user,
        background_tasks,
        keep_session=session_id_of(request),
    )
    # After the service's commit: a card moved onto the outside-partner bundle
    # loses the door at once rather than at the next ten-minute pass («ХК-1b»).
    hik_sync.wake(background_tasks)

    session_refreshed = worker.id == current_user.id
    if session_refreshed:
        # Minted from the NEW role: bundles are editable data, and one that
        # drops `long_session` has to shorten the cookie along with the
        # rights rather than leave the old lifetime standing.
        minutes = session_expire_minutes(worker.system_role)
        # Same device, same `sid` -- see `update_system_role`.
        token = create_session_token(
            worker,
            expires_delta=timedelta(minutes=minutes),
            session_id=session_id_of(request),
        )
        response.set_cookie(value=token, max_age=minutes * 60, **COOKIE_PARAMS)

    return {
        "status": "success",
        "system_role": worker.system_role,
        "session_refreshed": session_refreshed,
        "needs_password": worker.system_role in password_2fa_roles()
        and not worker.password_hash
        and not worker.pin_code,
        "first_password": first_password.as_payload() if first_password else None,
    }


class ChangePasswordRequest(BaseModel):
    current_password: str = Field(min_length=1, max_length=72)
    # The floor is the service's (`core.passwords.password_too_short`, «M2-20k»).
    new_password: str = Field(min_length=1, max_length=72)


@router.post(
    "/worker/{worker_id}/change-password",
    dependencies=[Depends(RateLimit("worker_password", limit=20, window=600))],
)
async def change_worker_password(
    worker_id: int,
    payload: ChangePasswordRequest,
    request: Request,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.MANAGE_SYSTEM)),
):
    """Change somebody's password with them, using the one they have now.

    Nothing comes back but a status: the manager typed the new password, so
    there is nothing here they do not already know, and a plaintext password
    in a JSON response is a plaintext password in a browser cache.

    Rate-limited despite MANAGE_SYSTEM, because the route takes a guess at a
    password on every call — twenty in ten minutes is a manager who mistyped,
    not somebody working through a list.
    """
    await admin_service.change_worker_password(
        db,
        worker_id,
        payload.current_password,
        payload.new_password,
        current_user,
        background_tasks,
        source_address=client_ip(request),
    )
    return {"status": "success"}


@router.post(
    "/worker/{worker_id}/reset-password",
    dependencies=[Depends(RateLimit("worker_password", limit=20, window=600))],
)
async def reset_worker_password(
    worker_id: int,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.MANAGE_SYSTEM)),
):
    """Take the password off an account so its owner can set a new one.

    MANAGE_SYSTEM opens the door and the service narrows it to rank 5 and up
    («Керівник зміни», «Директор», «Програміст», since «Х-2»), then the ladder
    over a strictly lower person: the permission is editable data, and the
    rank is who the owner named. Never your own password, and since «СК-52» an
    account with no password is refused 409, whatever its chat: there is
    nothing to take, and its road is «Відкрити вікно для пароля». A reset ends
    every session the account has, so it is the one operation on a card that
    the rank ladder alone is not enough to guard.

    Since «СК-54» (P-187.4) the same press opens the hour and answers its six
    digits in `data` (`open_until`, `code`), once: the keeper reads them to
    the person, who sets the new password on the site.

    Rate-limited for the same reason the old temporary-password route was: it
    revokes every session on every call, which makes a loop against it a
    denial of service aimed at the accounts that run the plant.
    """
    hour = await admin_service.reset_worker_password(db, worker_id, current_user, background_tasks)
    return {"status": "success", "data": hour.as_payload()}


async def _keeps_table_sign_in(
    user: Worker = Depends(RequirePermission(Permission.REGISTER_WORKERS)),
    _door: Worker = Depends(RequirePermission(Permission.ACCESS_CONTROL_PANEL)),
) -> Worker:
    """Who hands a person their way into a table: both rights at once («Ж-16c»).

    HR registers people and does not give out table passwords or badges
    (owner, 19.12.2026), and `register_workers` alone is exactly her bundle.
    The panel draws the cards and «Бейджі на A4…» by the same pair
    (`mayHandOutTableSignIn`); until this gate it only hid them.
    """
    return user


class StationPinBody(BaseModel):
    # None clears the PIN; a string is checked by the service, in Ukrainian.
    pin: str | None = None


@router.get("/worker/{worker_id}/station-pin")
async def get_worker_station_pin(
    worker_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(_keeps_table_sign_in),
):
    """The dossier's «Пароль для входу за столом»: whether one is set, since when.

    `editable` is the rank ladder answered in advance, the way «Права» ships
    `refusal`: a card the save would answer 403 is drawn without its buttons
    instead of refusing after the click.
    """
    target = await station_pin.load_target(db, worker_id, current_user)
    return {
        "status": "success",
        "data": {**station_pin.pin_state(target), "editable": can_manage(current_user, target)},
    }


@router.put(
    "/worker/{worker_id}/station-pin",
    dependencies=[Depends(RateLimit("worker_station_pin", limit=60, window=600))],
)
async def set_worker_station_pin(
    worker_id: int,
    body: StationPinBody,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(_keeps_table_sign_in),
):
    """Set or clear somebody's table PIN from the dossier («З-5b»).

    `register_workers` and the panel's door (`_keeps_table_sign_in`): a way
    into a table is handed out by whoever runs the floor, not by everybody who
    registers people. The rank ladder decides whose card: a shift lead cannot
    put a PIN on the director's, and a PIN there would be a way to seat
    somebody at a table under a superior's name.

    Unlike the password reset, nothing is revoked. A PIN opens a table, a
    table session lasts twelve hours at most, and the person keeps whatever
    they are signed in on.
    """
    target = await station_pin.load_target(db, worker_id, current_user)
    assert_can_manage(current_user, target)
    state = await station_pin.set_pin(db, target, body.pin, actor=current_user)
    return {"status": "success", "data": {**state, "editable": True}}


@router.get("/worker/{worker_id}/badge")
async def get_worker_badge(
    worker_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(_keeps_table_sign_in),
):
    """The dossier's «Бейдж»: whether one is in force, since when, from whom («Т-1»).

    Never the code: it exists on paper and as a hash. `editable` is the rank
    ladder answered in advance, as on the table PIN's card.
    """
    target = await station_pin.load_target(db, worker_id, current_user)
    badge = await worker_badges.open_badge(db, target.id)
    return {
        "status": "success",
        "data": {
            **worker_badges.badge_state(badge),
            "editable": can_manage(current_user, target) and target.archived_at is None,
        },
    }


@router.post(
    "/worker/{worker_id}/badge",
    dependencies=[Depends(RateLimit("worker_badge", limit=20, window=600))],
)
async def issue_worker_badge(
    worker_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(_keeps_table_sign_in),
):
    """Print a badge for this person; a badge already in force stops working («Т-1»).

    The same two rights and the same ladder as the table PIN: it is a way into
    a table. The request waits for the printer the
    `badge` label kind points at, and nothing is written unless the sticker
    came out.
    """
    target = await station_pin.load_target(db, worker_id, current_user)
    assert_can_manage(current_user, target)
    state = await worker_badges.issue_badge(db, target, current_user)
    return {"status": "success", "data": {**state, "editable": True}}


@router.delete(
    "/worker/{worker_id}/badge",
    dependencies=[Depends(RateLimit("worker_badge", limit=20, window=600))],
)
async def revoke_worker_badge(
    worker_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(_keeps_table_sign_in),
):
    """«Бейдж загублено»: the badge in force stops working, no new one is printed («Т-1»).

    A person who has none is answered with the state as it is -- nothing to
    switch off is not an error.
    """
    target = await station_pin.load_target(db, worker_id, current_user)
    assert_can_manage(current_user, target)
    await worker_badges.revoke_badge(db, target, current_user, worker_badges.REASON_LOST)
    await db.commit()
    return {
        "status": "success",
        "data": {**worker_badges.badge_state(None), "editable": target.archived_at is None},
    }


class BadgeSheetBody(BaseModel):
    # 1-300: the sheet route's own bound, so a list the service would refuse
    # is a 422 before any row is read. Duplicates are dropped by the service.
    worker_ids: list[int] = Field(min_length=1, max_length=worker_badges.SHEET_MAX)


@router.get("/badges/sheet/people")
async def badge_sheet_people(
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(_keeps_table_sign_in),
):
    """«Бейджі на A4…»: whom the picker offers -- not archived, within the ladder («Т-8»).

    Never a code; `has_badge` is whether one is in force.
    """
    return {"status": "success", "data": await worker_badges.sheet_people(db, current_user)}


@router.post(
    "/badges/sheet",
    dependencies=[Depends(RateLimit("badge_sheet", limit=10, window=600))],
)
async def issue_badge_sheet(
    body: BadgeSheetBody,
    response: Response,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(_keeps_table_sign_in),
):
    """A new badge for each person on the list, for the office printer on A4 («Т-8»).

    The dossier's gates exactly -- `_keeps_table_sign_in`, then `assert_can_manage`
    for every id -- and failing closed: one id that is unknown, above the
    actor or archived refuses the whole sheet and nothing is issued. The
    answer is the only place the plain codes ever exist, so it is never cached.
    """
    sheet = await worker_badges.issue_sheet(db, current_user, body.worker_ids)
    response.headers["Cache-Control"] = "no-store"
    return {"status": "success", "data": sheet}


@router.post(
    "/worker/{worker_id}/reopen-first-password",
    dependencies=[Depends(RateLimit("worker_password", limit=20, window=600))],
)
async def reopen_first_password(
    worker_id: int,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.MANAGE_SYSTEM)),
):
    """«Відкрити вікно для пароля»: the hour and its code, for an account with no password.

    Since «СК-54» (P-187.4) the reset's gate: MANAGE_SYSTEM here, then rank 5
    and up, the ladder and never yourself in the service, for a partner and a
    plant account alike; refused while a code still works. Answers
    `open_until` and `code`, once. It shares the reset's rate-limit bucket: a
    loop against it is a machine handing out codes.

    Until «СК-54» it stood on ASSIGN_ROLES so HR could finish a partner's
    promotion, and on a plant account it opened the tablet for fifteen
    minutes. There is no hour without a code now, and the code is read out by
    a keeper who knows the person, so the button is the keeper's.
    """
    return {
        "status": "success",
        "data": await admin_service.reopen_first_password_window(
            db, worker_id, current_user, background_tasks
        ),
    }


@router.post(
    "/worker/{worker_id}/clear-telegram",
    dependencies=[Depends(RateLimit("worker_password", limit=20, window=600))],
)
async def clear_telegram(
    worker_id: int,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.MANAGE_SYSTEM)),
):
    """A lost phone: the chat comes off the card («СК-32»).

    Sibling of `reset-password` and behind the same gates: MANAGE_SYSTEM here,
    rank 5, the ladder and never yourself in the service. Journaled, and told to
    the plant's keepers as a `security_admin_change`.
    """
    await admin_service.clear_telegram_binding(db, worker_id, current_user, background_tasks)
    return {"status": "success"}


@router.post(
    "/worker/{worker_id}/lift-locks",
    dependencies=[Depends(RateLimit("worker_password", limit=20, window=600))],
)
async def lift_locks(
    worker_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.MANAGE_SYSTEM)),
):
    """«Зняти блокування» on the card («СК-52», P-187.2).

    The gate of `clear-telegram`: MANAGE_SYSTEM here, then in the service rank
    5 and up, never yourself, the ladder, a password account, a live lock
    (409) and three lifts a day per person (409). Journalled, the bound chat
    told, announced through `power_watch`. Answers the fresh `sign_in` for
    this reader. See `services/sign_in_standing.py`.
    """
    return {
        "status": "success",
        "data": await sign_in_standing.lift_locks(db, worker_id, current_user),
    }


class ShiftScheduleBody(BaseModel):
    # Text and not `time`: the service answers a wrong format in a sentence a
    # person can act on, where pydantic would answer in English.
    shift_start: str
    seat_notice_minutes: int


@router.get("/shift-schedule")
async def get_shift_schedule(
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.MANAGE_SYSTEM)),
):
    """«Початок зміни» and the minutes before it the table is told («ТГ-1»)."""
    return {"status": "success", "data": await seat_notice.read_schedule(db)}


@router.put(
    "/shift-schedule",
    dependencies=[Depends(RateLimit("shift_schedule", limit=30, window=600))],
)
async def put_shift_schedule(
    payload: ShiftScheduleBody,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.MANAGE_SYSTEM)),
):
    """Save both settings; a pair that does not fit is refused in one sentence."""
    return {
        "status": "success",
        "data": await seat_notice.set_schedule(
            db, payload.shift_start, payload.seat_notice_minutes, current_user
        ),
    }


class HomeLoginSwitchBody(BaseModel):
    enabled: bool


@router.get("/home-login")
async def get_home_login_switch(
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.MANAGE_SYSTEM)),
):
    """«Вхід з дому для працівників» on «Система» («СК-45», D4): on or off, and who moved it."""
    return {"status": "success", "data": home_login.switch_view(await read_auth_settings(db))}


@router.put(
    "/home-login",
    dependencies=[Depends(RateLimit("home_login_switch", limit=30, window=600))],
)
async def put_home_login_switch(
    payload: HomeLoginSwitchBody,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.MANAGE_SYSTEM)),
):
    """Turn the door from home on or off for the whole plant; journalled under «Доступ»."""
    data = await home_login.set_switch(db, payload.enabled, current_user)
    return {"status": "success", "data": data}


class KioskPasswordChange(BaseModel):
    # Empty is the legal value for the first setting — there is no current
    # password to know when the kiosk is still open. The service is what
    # decides whether one is required.
    current_password: str = Field(default="", max_length=72)
    new_password: str = Field(min_length=4, max_length=72)


class KioskPasswordReset(BaseModel):
    new_password: str = Field(min_length=4, max_length=72)


@router.get("/kiosk-password")
async def kiosk_password_status(
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.MANAGE_SYSTEM)),
):
    """Whether the tablets have a password, and when it last moved.

    Never the password or its hash: the card only needs to say «встановлено»
    or «кіоск відкритий», and a hash in a JSON response is a hash in every
    browser cache on the management floor.
    """
    return {"status": "success", "data": await kiosk_service.kiosk_status(db)}


@router.post(
    "/kiosk-password/change",
    dependencies=[Depends(RateLimit("kiosk_password", limit=10, window=600))],
)
async def change_kiosk_password(
    payload: KioskPasswordChange,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.MANAGE_SYSTEM)),
):
    """Change the password every wall tablet unlocks with.

    Same trust shape as a worker's password change above: the current
    password goes in the form, so a stolen management session alone cannot
    re-key the plant's tablets. Rate-limited for the same reason too — the
    route takes a guess at a password on every call.
    """
    await kiosk_service.change_kiosk_password(
        db, payload.current_password, payload.new_password, current_user
    )
    return {"status": "success"}


@router.post(
    "/kiosk-password/reset",
    dependencies=[Depends(RateLimit("kiosk_password", limit=10, window=600))],
)
async def reset_kiosk_password(
    payload: KioskPasswordReset,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.MANAGE_SYSTEM)),
):
    """Re-key the tablets when nobody remembers the current password.

    MANAGE_SYSTEM opens the door and the service narrows it to rank 6, like a
    worker's password reset and for the same reason. Unlike that reset this
    one takes a NEW password in the same motion: with no password in force
    every kiosk and station is locked (M2-21a).
    """
    await kiosk_service.reset_kiosk_password(db, payload.new_password, current_user)
    return {"status": "success"}


@router.delete("/worker/{worker_id}")
async def delete_worker(
    worker_id: int,
    background_tasks: BackgroundTasks,
    mode: Literal["archive", "delete"] = "archive",
    reason: Literal["dismissed", "duplicate"] = "dismissed",
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(get_current_user),
):
    """Take a person off the roster: into the archive, with a reason.

    «Ш-3» (the owner, 16.10.2026: «ничего не удаляется»): a person is archived,
    never deleted. `mode=delete` — the hard delete the owner had asked for on
    20.08.2026, which cascaded the print journal, the photographs and the
    badges — answers 422 with the rule and the repair, before any right is
    read, so a stale tab learns why rather than which right it lacks. The
    default is the archive now; `mode` stays in the signature only so that the
    old word is answered by name. `reason` is «Звільнений» (`dismissed`) or
    «Дубль реєстрації» (`duplicate`).

    ARCHIVE_WORKERS is the only right this route reads. DELETE_WORKERS stays in
    the enum and in the seeded bundles (no migration) and opens nothing.
    """
    if mode == "delete":
        raise HTTPException(status_code=422, detail=PEOPLE_ARE_NOT_DELETED)
    if Permission.ARCHIVE_WORKERS not in permissions_for(current_user):
        # Word for word what RequirePermission answers, so the two refusals
        # are indistinguishable to a client.
        raise HTTPException(
            status_code=403,
            detail=f"Відмова в доступі. Потрібне право: {Permission.ARCHIVE_WORKERS.value}",
        )
    data = await admin_service.remove_worker(db, worker_id, current_user, mode, reason=reason)
    # The door closes the minute the card goes to the archive («ХК-1»).
    hik_sync.wake(background_tasks)
    return {"status": "success", "data": data}


@router.post("/worker/{worker_id}/restore")
async def restore_worker(
    worker_id: int,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.ARCHIVE_WORKERS)),
):
    """Bring somebody back out of the archive.

    Same permission as archiving them: without a way back the archive is a
    trap, since the payroll number is reserved by the row that has to be
    revived to release it.
    """
    data = await admin_service.restore_worker(db, worker_id, current_user)
    hik_sync.wake(background_tasks)
    return {"status": "success", "data": data}


@router.get("/workers/archived")
async def list_archived_workers(
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.ARCHIVE_WORKERS)),
):
    """Everyone the plant has parted with, and the number still held by each.

    Failed trainees are not on this list since «К-N16b» — they have their own,
    below.
    """
    return {
        "status": "success",
        "data": await admin_service.list_archived_workers(db, current_user),
    }


@router.get("/workers/failed-trainees")
async def list_failed_trainees(
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.ARCHIVE_WORKERS)),
):
    """Everyone whose trial period ended badly, and the number each still holds.

    A list of its own rather than a filter over «Архів» (owner, 12.09.2026):
    these people did not leave the plant the way a dismissed person did, and
    the two lists are opened by different people asking different questions.
    The same right as the archive — whoever may see who left may see who did
    not pass — and the same row shape, so one panel draws both.
    """
    return {"status": "success", "data": await admin_service.list_failed_trainees(db, current_user)}


@router.get("/worker/{worker_id}/archived-card")
async def archived_worker_card(
    worker_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.REGISTER_WORKERS)),
):
    """The whole card of somebody in the archive, read one person at a time.

    REGISTER_WORKERS rather than the ARCHIVE_WORKERS that opens the list, and
    deliberately the weaker-looking of the two: the answer carries a phone
    number and an email, and REGISTER_WORKERS is the right that gates contacts
    everywhere else. Nobody is locked out by the difference — every bundle
    holding ARCHIVE_WORKERS holds REGISTER_WORKERS as well, so anybody who can
    see the list can open a row on it.

    404 for anybody not archived: this is not a second way to read the live
    roster.
    """
    data = await admin_service.archived_worker_card(db, worker_id, current_user)
    return {"status": "success", "data": data}


# «Ж-14» (P-239): the second half of both journal gates. VIEW_ALL_LOGS stands on
# each route beside it; `worker_journal.journal_reach` then says which kinds of
# line each of the two rights reads.
_JOURNAL_READERS = RequireAnyPermission(Permission.VIEW_ACTION_LOGS, Permission.VIEW_PEOPLE_LOGS)
JOURNAL_REFUSAL = (
    "Журнал дій з людьми відкривають права «Читає журнал дій з людьми» або «Читає журнал дій»."
)


@router.get("/worker/{worker_id}/journal", dependencies=[Depends(_JOURNAL_READERS)])
async def get_worker_journal(
    worker_id: int,
    day: date | None = Query(None),
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.VIEW_ALL_LOGS)),
):
    """The dossier's «Журнал» tab: one person's history, newest first.

    One merged list from two tables — the per-worker journal and the
    attendance-change history — because the reader asks «що з ним робили»,
    not «у якій таблиці це лежить». What a journal reader must NOT see at all
    (the stealth paperwork, H-3) is never written here in the first place —
    see services/worker_journal.

    The gate matches the screen that draws it («Ж-14», P-239, 18.12.2026).
    Until then VIEW_ALL_LOGS alone opened this route, «Права» lines included,
    while the panel drew the tab behind VIEW_ACTION_LOGS: every foreman held a
    read no screen of his showed. Now it needs VIEW_ALL_LOGS and one of the two
    journal rights, exactly what the card asks before drawing the tab, and
    `worker_journal.journal_reach` names the kinds: VIEW_ACTION_LOGS reads all
    of them, VIEW_PEOPLE_LOGS everything but «Права»; money, employment kind
    and contact history need EXPORT_SALARY and the «Доступи» lines
    MANAGE_ACCESSES either way, the rights that gate each of them everywhere
    else. Read off the caller's EFFECTIVE rights, so a right handed out in the
    dossier opens the same lines a bundle row would.

    Works for archived people (their id survives, so their lines answer).
    A DELETED person's lines still exist but with worker_id NULL — no id
    reaches them any more; «Люди › Журнал» (`/admin/people-journal`) and the
    plant-wide journal are where their story remains readable. No 404 for an
    unknown id on purpose: an empty journal and a nonexistent worker look the
    same here, and the tab only ever opens from a card that exists.

    `day` («Р-27m»): the lines written within that Kyiv day; a day still
    ahead is refused in words, as the card's attendance history refuses it.

    «Ж-15» D1: `worker_journal.JournalSubjects`, the helper «Люди › Журнал»
    asks too. A hidden person's journal is empty for a reader who does not see
    hidden people in the roster, the same answer as an id nobody wears; a
    contact value the reader may not read on the card is «приховано».
    """
    if day is not None and day > today_kyiv():
        raise HTTPException(status_code=422, detail=DAY_AHEAD_REFUSAL)
    reach = worker_journal.journal_reach(permissions_for(current_user))
    if reach is None:  # The two gates above already refused; this is the type's answer.
        raise HTTPException(status_code=403, detail=JOURNAL_REFUSAL)
    data = await worker_journal.worker_journal(
        db,
        worker_id,
        reach=reach,
        subjects=worker_journal.JournalSubjects.of(current_user),
        day=day,
    )
    return {"status": "success", "data": data}


@router.get("/people-journal", dependencies=[Depends(_JOURNAL_READERS)])
async def get_people_journal(
    date_from: str | None = Query(None, max_length=10),
    date_to: str | None = Query(None, max_length=10),
    kind: str | None = Query(None, max_length=20),
    worker_id: int | None = Query(None),
    actor: str | None = Query(None, max_length=100),
    cursor: str | None = Query(None, max_length=64),
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.VIEW_ALL_LOGS)),
):
    """«Люди › Журнал» («Ж-14», P-239): the acts with people over a period, newest first.

    The same gate as the card's tab above, and the same `journal_reach`, so a
    line this list shows is a line the person's card shows and the other way
    round. The period is inclusive Kyiv days, the last 30 by default and at
    most 366; `kind` is one code of the journal's vocabulary inside the
    reader's reach; `worker_id` is the person the lines are about, `actor`
    part of the name of whoever did it; `cursor` is the `next` of the page
    before. 200 lines a page. «Ж-15» D1: whose lines and which contact
    values, by `worker_journal.JournalSubjects`, as the card's tab. See
    `services/people_journal.py`.
    """
    reach = worker_journal.journal_reach(permissions_for(current_user))
    if reach is None:  # The two gates above already refused; this is the type's answer.
        raise HTTPException(status_code=403, detail=JOURNAL_REFUSAL)
    first, last = people_journal.period(date_from, date_to)
    result = await people_journal.read(
        db,
        reach,
        subjects=worker_journal.JournalSubjects.of(current_user),
        first=first,
        last=last,
        kind=kind,
        worker_id=worker_id,
        actor=actor,
        cursor=cursor,
    )
    return {"status": "success", **result}


class AdminResolvePromotion(BaseModel):
    # None when the answer is «Не пройшов стажування»: that ending names no
    # post, and `ck_trainee_promotions_resolved` is written so a failed row
    # carries none («К-N16»). `min_length` still holds for the post itself, so
    # an empty string is refused exactly as it was.
    chosen_spec: str | None = Field(default=None, min_length=1)
    # «Р-20»: the group picked first — the tablet's rule, one list, two doors.
    chosen_group: str | None = Field(default=None, min_length=1)
    # «Э-2»: the third answer, «Продовжити стажування» — by how many marked
    # days and why. Bounds and the required reason are the service's, so the
    # refusal is a Ukrainian sentence rather than a 422 about a field.
    outcome: Literal["promoted", "failed", "extended"] = "promoted"
    extended_days: int | None = None
    extension_reason: str | None = Field(default=None, max_length=400)


class AdminEndStage(BaseModel):
    # «Э-3»: the one line «Завершити стажування зараз» requires; the service
    # trims it and holds it to the column's 120.
    reason: str | None = Field(default=None, max_length=400)


@router.get("/trainee-promotions")
async def admin_trainee_promotions(
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.REGISTER_WORKERS)),
):
    """The same open questions the tablets see, for the People tab.

    Behind REGISTER_WORKERS rather than the tablets' SUBMIT_REPORTS: this is
    the office door to the same list, and the office right that already covers
    putting somebody onto a post is the right that covers finishing their
    internship. The payload is shared with the foreman route on purpose —
    one list, two doors, no way for them to disagree. «Ж-13»: «Нова посада»
    offers a reader without the key the plain posts alone.
    """
    return await trainee_promotions.list_open_promotions(db, current_user)


@router.post("/trainee-promotions/{promotion_id}/resolve")
async def admin_resolve_trainee_promotion(
    promotion_id: int,
    data: AdminResolvePromotion,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.REGISTER_WORKERS)),
):
    """The office answers instead of a tablet — same rules, same journal line.

    Deliberately the same service call as the foreman route, refusal rules
    included: HR choosing from this list is answering the tablet's question,
    not making a dossier post change, so a management post is refused here
    exactly as it is on the shop floor. The dossier remains the door for
    anything the list may not offer.
    """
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
    # Same signal the foreman route sends: a post change moves the person in
    # every roster ordered by «посада» (invariant 28). A failed trial moves
    # them further still — out of every roster, into the archive.
    await manager.notify_dashboard("worker_updated")
    return result


@router.post("/trainees/{worker_id}/end-stage")
async def admin_end_trainee_stage(
    worker_id: int,
    data: AdminEndStage,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.REGISTER_WORKERS)),
):
    """«Завершити стажування зараз» («Э-3») — the office opens the question today.

    Office only, behind the right that answers the question here: the owner's
    «extreme case» is HR's. The tablets get the question exactly as they get
    the night's, and the roster's «день N з M» becomes «чекає на рішення».
    """
    result = await trainee_promotions.end_stage_now(db, worker_id, data.reason, current_user)
    await manager.notify_dashboard("worker_updated")
    return result


@router.get("/workers/incomplete")
async def list_incomplete_workers(
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.REGISTER_WORKERS)),
):
    """«До заповнення»: the cards that are still short of something.

    Behind REGISTER_WORKERS rather than a right of its own, because the list is
    a worklist: it is only useful to somebody who can go and fill the blanks
    in, and that is exactly who holds this right.

    The two office columns are checked only for a caller who may see them —
    the same EXPORT_SALARY gate the roster payload uses. A foreman opening
    this is told about photographs and telephone numbers and is not told, by
    omission, how his colleagues are employed.
    """
    office = Permission.EXPORT_SALARY in permissions_for(current_user)
    data = await admin_incomplete.list_incomplete_workers(db, current_user, office=office)
    return {"status": "success", "data": data}


@router.get("/workers/trainee-employment")
async def list_finished_paper_trainees(
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.EXPORT_SALARY)),
):
    """«Стажування закінчено»: whose paperwork still says «стажер».

    Behind EXPORT_SALARY, the right that gates `employment_kind` everywhere
    else — a list that exists only to name paper trainees would otherwise tell
    every foreman how people are employed. The reminder is computed, never
    stored: the row disappears the moment HR re-files the person.
    """
    data = await admin_incomplete.finished_paper_trainees(db, current_user)
    return {"status": "success", "data": data}


@router.get("/export/logs")
async def export_logs(
    start_date: date | None = None,
    end_date: date | None = None,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.DOWNLOAD_EXCEL)),
):
    # The period is optional, but defaults to the last 90 days rather than all
    # history: the print log grows by a row per label.
    if start_date and end_date and start_date > end_date:
        raise HTTPException(status_code=422, detail="Початкова дата пізніша за кінцеву")

    df = await admin_service.get_logs_dataframe(
        db, start_date, end_date, mask=await stealth_mask(db, current_user)
    )
    return await create_excel_response(df, "factory_logs")


@router.get("/export/workers")
async def export_workers(
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.DOWNLOAD_EXCEL)),
):
    """«Працівники» as a workbook — with contacts only for the office.

    The route stays on DOWNLOAD_EXCEL, which is right: a foreman downloading
    the roster is an ordinary thing to do. What was wrong was what came down
    with it. «Бригадир» holds this right, and until 04.09.2026 the sheet
    carried every telephone number and e-mail address in the plant, the
    director's among them — a directory that no screen would have shown him,
    in a file (M2-19-5). Narrowing the route instead would have taken the
    roster away from the people who print it; narrowing the sheet takes away
    only the two columns that were never theirs.

    The same EXPORT_SALARY line «До заповнення» draws two hundred lines above.
    """
    office = Permission.EXPORT_SALARY in permissions_for(current_user)
    df = await admin_service.get_workers_dataframe(
        db, office=office, mask=await stealth_mask(db, current_user)
    )
    return await create_excel_response(df, "all_staff")


@router.get("/export/stats")
async def export_stats(
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.DOWNLOAD_EXCEL)),
):
    df = await admin_service.get_stats_dataframe(db, await stealth_mask(db, current_user))
    return await create_excel_response(df, "factory_stats")


@router.get("/export/daily_shift")
async def export_daily_shift(
    target_date: date,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.DOWNLOAD_EXCEL)),
):
    att_data, log_data = await admin_service.get_daily_shift_data(
        db, target_date, mask=await stealth_mask(db, current_user)
    )
    spec_priority = await spec_priority_map(db)
    output_buffer = await asyncio.to_thread(
        generate_shift_report_buffer, att_data, log_data, target_date, spec_priority
    )
    output_buffer.seek(0)
    headers = content_disposition(f"Звіт_виробництва_{target_date}.xlsx")
    return StreamingResponse(
        output_buffer,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers=headers,
    )


# One number, in one place, and the two other limits are built around it:
# nginx allows 15 MB of request body so a 10 MB file plus its multipart
# envelope fits, and the browser refuses the file before the upload starts so
# the person on a tablet learns about it in a second rather than a minute.
MAX_PHOTO_BYTES = 10 * 1024 * 1024


@router.post(
    "/workers/{worker_id}/photo",
    dependencies=[Depends(RateLimit("worker_photo", limit=80, window=600))],
)
async def upload_worker_photo(
    worker_id: int,
    background_tasks: BackgroundTasks,
    photo: UploadFile = File(...),
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.REGISTER_WORKERS)),
):
    """Put a face on somebody's card, replacing whatever was there.

    Rate-limited because of what happens behind it: every accepted upload runs
    a segmentation model for a couple of seconds, and a burst of those arriving
    together would be the whole backend doing nothing else.

    The ceiling was thirty per ten minutes, and that was measured against
    nobody. What HR actually does is sit down with a stack of photographs and
    work through the roster: twenty in five minutes on 26.08.2026, which is
    two thirds of the budget spent by somebody doing their job normally, and
    the punishment for finishing the stack would have been a 429 in the middle
    of it. Eighty is still a ceiling — one segmentation every seven seconds
    sustained — but it is above the way the plant works rather than through it.

    The right itself is
    `register_workers` — the same one that gates the contacts and the payroll
    number — and the rank ladder inside the service decides whose card, so a
    foreman cannot put a photograph on the director's. `edit_any_photo`
    («Ж-16b») lifts the ladder there for the photograph alone.

    The body is read with a cap rather than in full. `UploadFile` spools to
    disk past a megabyte, so an unbounded read is not a memory problem — it is
    a way to fill the server's disk with one long request.
    """
    raw = await photo.read(MAX_PHOTO_BYTES + 1)
    if len(raw) > MAX_PHOTO_BYTES:
        raise HTTPException(status_code=413, detail="Файл завеликий - оберіть фото до 10 МБ")
    if not raw:
        raise HTTPException(status_code=422, detail="Файл порожній")

    data = await photo_service.save_worker_photo(db, worker_id, raw, current_user)
    # A new photograph is a new face for the terminal (the face rule, «ХК-1»).
    hik_sync.wake(background_tasks)
    return {"status": "success", "data": data}


# Both rights: the photo routes themselves stay behind `register_workers`, so the
# photo right alone has nothing to do with the list and is not told the names.
@router.get(
    "/people/photo-only",
    dependencies=[Depends(RequirePermission(Permission.REGISTER_WORKERS))],
)
async def get_photo_only_people(
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.EDIT_ANY_PHOTO)),
):
    """The people «Люди» does not show this reader, for the photograph alone («Ж-16b»).

    Four keys a row and never a fifth (`services/photo_only.py`): the roster,
    the pickers, the hall, attendance and pay do not read this route, and a
    reader who sees hidden people in the roster gets an empty list.
    """
    return {"status": "success", "data": await photo_only.photo_only_people(db, current_user)}


class PhotoCropIn(BaseModel):
    """A square window into the stored source frame, in that frame's pixels.

    Only the lower bounds are declared. The upper ones depend on the picture
    this crop belongs to — which this schema cannot see — so the service
    clamps against the real dimensions instead of guessing at a maximum here.
    """

    x: int = Field(ge=0)
    y: int = Field(ge=0)
    size: int = Field(ge=1)
    # The photograph the window was drawn on («Ж-16d»). Optional for the pages
    # loaded before it was sent; required not before 08.01.2027.
    version: int | None = Field(default=None, ge=1)


@router.patch("/workers/{worker_id}/photo/crop")
async def recrop_worker_photo(
    worker_id: int,
    body: PhotoCropIn,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.REGISTER_WORKERS)),
):
    """Re-cut a stored photograph at the window HR dragged out.

    Not rate-limited the way the upload is, and the difference is the work:
    this reads a JPEG that is already 1600px at most and resamples two squares
    out of it — milliseconds, no model, no thread pool. What it shares with the
    upload is the ladder, applied inside the service on the same rule.
    """
    data = await photo_service.set_photo_crop(
        db,
        worker_id,
        photo_service.CropBox(x=body.x, y=body.y, size=body.size),
        current_user,
        version=body.version,
    )
    hik_sync.wake(background_tasks)
    return {"status": "success", "data": data}


@router.get("/workers/{worker_id}/photo/source")
async def get_worker_photo_source(
    worker_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.REGISTER_WORKERS)),
):
    """The uncropped frame, for the editor to draw a box on.

    Behind `register_workers` rather than open to everyone signed in, unlike
    the thumbnail: the squares are how the plant recognises each other, and
    this is the picture before anybody chose what part of it to show. There is
    no reason for a roster to fetch it and no reason for a foreman to have it.

    The right alone was the whole guard here, and it should never have been:
    the caller was bound and then not used, so this route skipped the rank
    ladder its three siblings — upload, re-crop and delete — all apply inside
    the service. `current_user` now travels down to `_load_target` with them,
    so a foreman is refused the director's frame the same way he is refused
    the director's crop.

    The crop window rides in a header rather than the body because the body is
    the JPEG. `X-Photo-Crop: x,y,size` — three integers, so the editor opens
    where the last crop left off; absent when nothing has been cropped yet.
    """
    data, box = await photo_service.get_photo_source(db, worker_id, current_user)
    headers = {"Cache-Control": "private, no-store"}
    if box is not None:
        headers["X-Photo-Crop"] = f"{box.x},{box.y},{box.size}"
    return Response(content=data, media_type="image/jpeg", headers=headers)


@router.delete("/workers/{worker_id}/photo")
async def delete_worker_photo(
    worker_id: int,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.REGISTER_WORKERS)),
):
    """Take the photograph off a card. The initials come back in its place."""
    await photo_service.delete_worker_photo(db, worker_id, current_user)
    hik_sync.wake(background_tasks)
    return {"status": "success"}
