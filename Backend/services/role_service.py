"""Editing the permission bundles («набори прав»).

Every guard in this module exists to answer one question: can the director
holding this endpoint lock the plant out of its own system? The rights are data
now, and data can be deleted at four in the afternoon by somebody exploring the
panel. So:

- **«Директор» (`super_admin`) keeps a floor, not a wall.** It is the
  break-glass account, so it cannot be deleted and cannot lose the two rights
  that let it repair the system — but everything else about it is editable,
  because a director who cannot correct the recovery account is a director
  waiting on somebody with a database client.
- **You cannot hand out a right you do not hold**, so nobody assembles a bundle
  more powerful than themselves and then wears it.
- **You cannot create or edit a bundle above your own rank** — and at your own
  rank only if you hold full authority. That is the same ladder
  `canManageRank` applies to people, applied one level up to their bundles.
- **A bundle somebody wears cannot be deleted** — move the people first. The FK
  is RESTRICT, so this holds even against a hand-written UPDATE.
- **Revoking a right kills the holders' live sessions** by bumping
  `token_version`, exactly as a role change already does. A right taken away at
  16:00 that keeps working until the cookie expires is not taken away. Since a
  director may now edit the bundle they are wearing, that bump can reach the
  actor — so the answer says `session_refreshed` and the route mints them a
  replacement, the same repair a self role change already does.

Every write ends with `refresh_roles`, so the very next request reads the new
map. The registry is also reloaded on a timer (see scheduler_service) — that is
for `auth_bot.py`, which is a different process and sees none of these writes.
"""

import enum
import re
from collections.abc import Iterable
from typing import Any, Final, Literal, Protocol, cast

from sqlalchemy import ColumnElement, CursorResult, and_, any_, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from core.errors import ConflictError, ForbiddenError, NotFoundError, ValidationError
from core.logger import logger
from core.permissions import PERMISSION_LABELS, Permission, ordered_permissions
from core.post_groups import OFFICE_GROUP
from core.role_registry import (
    BUILTIN_ROLES,
    DEFAULT_ROLE_CODE,
    EXTERNAL_ONLY_PERMISSIONS,
    EXTERNAL_ONLY_REFUSAL,
    FULL_AUTHORITY_RANK,
    PANEL_SECTIONS,
    SUPERVISOR_RANK,
    get_role,
    management_roles,
    permissions_for_role,
    refresh_roles,
    role_rank,
    roles_snapshot,
    roles_with,
)
from core.sessions import revoke_for_role
from core.spec_registry import refresh_specs
from database.config import AsyncSessionLocal
from database.models import AdminActionLog, Role, RolePermission, Specialization, Worker
from services.admin_authority import (
    EXTERNAL_POST_REFUSAL,
    OFFICE_POST_REFUSAL,
    PROGRAMMER_ROLE_CODE,
    grantable_rights,
    holds_external_key,
    holds_office_key,
    wears_programmer,
)

PROGRAMMER_RANK_REFUSAL = "Рівень набору «Програміст» змінює лише програміст"

# The one bundle no deletion may reach. `super_admin` is the «Творець»
# (id = 1) account the plant is recovered with.
PROTECTED_ROLE_CODE = "super_admin"

# What that bundle may never be stripped of. Everything else on it is now a
# normal checkbox: the owner, 21.08.2026, on «Директор» and «Керівник» —
# «я не могу поставить галочки». The wall is gone, this pair is the floor.
# Without ACCESS_CONTROL_PANEL the recovery account cannot reach the screen
# that would put the rights back; without MANAGE_SYSTEM it cannot use it.
PROTECTED_PERMISSIONS: tuple[Permission, ...] = (
    Permission.ACCESS_CONTROL_PANEL,
    Permission.MANAGE_SYSTEM,
)

# Rights that may sit only on a bundle at the top of the ladder, wherever that
# bundle came from. «К-N15b», owner 12.09.2026, in his own words:
# «только у программиста и у директора»; «Х-2», 07.10.2026, moved the floor to
# SUPERVISOR_RANK — «Керівник зміни» holds what the director holds.
# Rank is not a superset relation over rights — two bundles on
# neighbouring steps can each hold something the other does not — so a view-as
# holder below the top could wear a screen carrying rights his own bundle
# refuses him. Bounding the rank the key may sit on is what turns the subset
# check in `view_as_service` into a bound rather than a formality.
#
# ERASE_LABELS joined it with «П-8» (owner, 19.09.2026) on a different
# argument: that key deletes a row and no screen anywhere takes it back, so
# the tick that opens it is held to the tier the owner named rather than left
# where a director could hand it to a brigade.
TOP_TIER_ONLY_PERMISSIONS: tuple[Permission, ...] = (
    Permission.VIEW_AS_OTHER,
    Permission.ERASE_LABELS,
)

# Latin lowercase, because the code is compared against string literals in
# fourteen places in this repository and shipped inside a JWT-adjacent session
# answer. The Ukrainian name lives in `label_uk`, which is what anyone reads.
CODE_PATTERN = re.compile(r"^[a-z][a-z0-9_]{1,39}$")


class RoleDraft(Protocol):
    """What `create_role` reads off the request model.

    A Protocol rather than the Pydantic class from `api/routers/admin.py`:
    routers import services, so a service importing a router would close the
    circle. This states the shape without owning it.
    """

    code: str
    label: str
    rank: int
    permissions: list[str]
    is_management: bool
    long_session: bool


class RoleEditDraft(Protocol):
    """The same shape for an edit, where every field may be absent.

    `None` means «не чіпати» throughout — an omitted rights list leaves the
    rights alone, it does not clear them.
    """

    label: str | None
    rank: int | None
    permissions: list[str] | None
    is_management: bool | None
    long_session: bool | None


def _decode_permissions(codes: Iterable[str] | None) -> tuple[Permission, ...]:
    """Validate the panel's list of right codes into enum members."""
    result = []
    for code in codes or []:
        try:
            result.append(Permission(code))
        except ValueError:
            raise ValidationError(f"Невідоме право: {code}")
    return ordered_permissions(result)


def _assert_rank_within_actor(actor: Worker, rank: int) -> None:
    """The same ladder people are moved on, applied to their bundles.

    Full authority (rank 6) manages its own step, everyone below manages
    strictly downwards — `canManageRank` in `core/role_registry` and in
    `Frontend/src/lib/roles.ts` say exactly this about people. Bundles used to
    be stricter by one step, which is why a director could not tick a box on
    the «Директор» bundle: rank 6 is not below rank 6.
    """
    actor_rank = role_rank(actor.system_role)
    if actor_rank >= FULL_AUTHORITY_RANK:
        if rank <= actor_rank:
            return
        raise ForbiddenError("Не можна редагувати набір прав, вищий за ваш рівень")
    if rank >= actor_rank:
        raise ForbiddenError(
            "Не можна створювати або редагувати набір прав, рівний вашому рівню або вищий"
        )


def assert_external_only(is_external: bool, permissions: Iterable[Permission]) -> None:
    """«ЗВ-4»: an external-only right is saved on an outside partner's bundle only."""
    if not is_external and any(p in EXTERNAL_ONLY_PERMISSIONS for p in permissions):
        raise ValidationError(EXTERNAL_ONLY_REFUSAL)


def _assert_grants_own_rights(actor: Worker, permissions: Iterable[Permission]) -> None:
    held = grantable_rights(actor)
    missing = [p for p in permissions if p not in held]
    if missing:
        names = ", ".join(PERMISSION_LABELS.get(p, p.value) for p in missing)
        raise ForbiddenError(f"Не можна видати право, якого немає у вас: {names}")


class _KeepSections(enum.Enum):
    KEEP = "keep"


# «Не чіпати» for a bundle's section list. None already means «every section
# the rights allow», so an absent field needs a value of its own.
KEEP_SECTIONS: Final = _KeepSections.KEEP
PanelSectionsEdit = list[str] | None | Literal[_KeepSections.KEEP]

EMPTY_SECTIONS_REFUSAL = (
    "Позначте хоча б один розділ панелі — або увімкніть «Усі, які відкривають права». "
    "Якщо панель цьому набору не потрібна, зніміть право "
    f"«{PERMISSION_LABELS[Permission.ACCESS_CONTROL_PANEL]}»."
)


def _clean_panel_sections(sections: list[str]) -> list[str]:
    """Nav order, no repeats, nothing unknown and never empty («Р-16»).

    An empty list would read «жодного розділу», and keeping a bundle out of the
    panel is the panel right's job: the migration repairs that shape to NULL
    for the same reason, so it is not spellable here either.
    """
    unknown = sorted({s for s in sections if s not in PANEL_SECTIONS})
    if unknown:
        raise ValidationError(f"Невідомий розділ панелі: {', '.join(unknown)}")
    wanted = set(sections)
    ordered = [s for s in PANEL_SECTIONS if s in wanted]
    if not ordered:
        raise ValidationError(EMPTY_SECTIONS_REFUSAL)
    return ordered


def _assert_sections_below_supervisor(rank: int, sections: list[str] | None) -> None:
    """«Керівник зміни» and up see every section their rights open, now and
    later («Р-16», 24.09.2026). Asked about the END state like the maintenance
    key below: narrowing a rank-5 bundle and walking a narrowed rank-4 one up to
    5 leave the same row in the same place."""
    if sections is not None and rank >= SUPERVISOR_RANK:
        raise ValidationError(
            f"Набір рівня {SUPERVISOR_RANK} і вище бачить усі розділи, які відкривають його "
            "права. Увімкніть «Усі, які відкривають права» або знизьте рівень набору."
        )


def _sections_text(sections: Iterable[str] | None) -> str:
    if sections is None:
        return "усі, які відкривають права"
    return ", ".join(PANEL_SECTIONS.get(s, s) for s in sections)


def _assert_top_tier_only(rank: int, permissions: Iterable[Permission]) -> None:
    """Where a maintenance key may end up, asked about the END state.

    Rank and rights are one question here, not two: ticking the key onto a
    rank-3 bundle and walking a rank-6 bundle that holds it down to 4 leave the
    same row in the same forbidden place, and a guard on the checkbox alone
    would catch only the first.

    The floor is SUPERVISOR_RANK since «Х-2» (07.10.2026): «Керівник зміни»
    holds what the director holds, one rung lower. It was rank 6 before.
    """
    if rank >= SUPERVISOR_RANK:
        return
    offenders = [p for p in permissions if p in TOP_TIER_ONLY_PERMISSIONS]
    if offenders:
        names = ", ".join(PERMISSION_LABELS.get(p, p.value) for p in offenders)
        raise ForbiddenError(
            f"«{names}» — ключ обслуговування: він може стояти лише на наборі прав рівня "
            f"{SUPERVISOR_RANK} і вище. Зніміть це право або підніміть рівень набору до "
            f"{SUPERVISOR_RANK}."
        )


def _assert_deletable(code: str) -> None:
    """Editing the recovery bundle is allowed now; removing it is not."""
    if code == PROTECTED_ROLE_CODE:
        raise ForbiddenError("«Директор» — аварійний доступ до системи, його не можна видалити")


def _assert_protected_floor_rank(code: str, current: int, wanted: int) -> None:
    if code == PROTECTED_ROLE_CODE and wanted < current:
        raise ForbiddenError("«Директор» — аварійний доступ, його рівень не можна знижувати")


def _assert_programmer_rank_keeper(actor: Worker, code: str) -> None:
    """The programmer bundle's rank moves only under the programmer's own hand (F17).

    `can_manage` answers from the bundle's rank before it reaches the «Х-3» rule,
    so a director who walked the bundle to 5 could reset, archive and edit the
    programmers, and walk it back. The walk is the door, so it is shut here.
    """
    if code == PROGRAMMER_ROLE_CODE and not wears_programmer(actor):
        raise ForbiddenError(PROGRAMMER_RANK_REFUSAL)


def _assert_protected_floor_rights(code: str, wanted: Iterable[Permission]) -> None:
    if code != PROTECTED_ROLE_CODE:
        return
    kept = set(wanted)
    missing = [p for p in PROTECTED_PERMISSIONS if p not in kept]
    if missing:
        names = ", ".join(PERMISSION_LABELS.get(p, p.value) for p in missing)
        raise ForbiddenError(f"«Директор» — аварійний доступ, ці права незнімні: {names}")


async def _load_role(db: AsyncSession, code: str, *, lock: bool = False) -> Role:
    """The row itself, because the callers below edit it.

    `lock` takes it FOR UPDATE and reads it as committed after the wait.
    """
    stmt = select(Role).where(Role.code == code)
    if lock:
        stmt = stmt.with_for_update().execution_options(populate_existing=True)
    row = (await db.execute(stmt)).scalar_one_or_none()
    if row is None:
        raise NotFoundError("Набір прав не знайдено")
    return row


async def _bump_holders(db: AsyncSession, code: str, keep_session: str | None) -> int:
    """Kill every live session wearing this bundle. Returns how many.

    Two revocations, and both are needed. The counter is what actually locks
    the cookies out. The device rows are what the person reads afterwards, and
    a list still calling four dead phones «активний» is a list that lies.

    `keep_session` is the actor's own device, spared for the same reason the
    route mints them a replacement cookie: they are the party that changed the
    rules, and logging them out of the panel mid-edit protects nobody.
    """
    await revoke_for_role(db, code, keep_session, "Змінено набір прав")
    result = await db.execute(
        update(Worker)
        .where(Worker.system_role == code)
        .values(token_version=Worker.token_version + 1)
        .execution_options(synchronize_session=False)
    )
    # An UPDATE always comes back as a CursorResult; the base `Result` the
    # session is declared to return is the one that has no rowcount.
    return cast("CursorResult[Any]", result).rowcount or 0


async def _usage(db: AsyncSession, code: str) -> tuple[int, int]:
    """How many people wear the bundle, and how many posts default to it."""
    holders = (
        await db.execute(select(func.count(Worker.id)).where(Worker.system_role == code))
    ).scalar_one()
    posts = (
        await db.execute(
            select(func.count(Specialization.id)).where(Specialization.default_role_code == code)
        )
    ).scalar_one()
    return int(holders or 0), int(posts or 0)


async def list_roles(db: AsyncSession, *, include_post_bases: bool = False) -> list[dict]:
    """Every bundle with its rights and how many people and posts rely on it.

    Read from the database, not from the cache: this is the screen the director
    edits, and it must show what was just saved rather than what the registry
    happened to have loaded.

    Post bundles are filtered out by default: their screen is «Права посади» on
    the dictionary row they belong to, and listing them beside the others would
    offer every post twice under two names.

    `include_post_bases` asks for them anyway, and the caller that does
    («Л-2d», fix 2) draws them in a separate read-only group. The reason is
    that most of the plant wears one: a director who opens «Системні ролі» and
    finds «Бригадир» with nobody in it, while every foreman is on a bundle the
    screen does not list, is looking at a map missing the roads people drive
    on. Each row says which kind it is, so the two groups cannot be confused.
    """
    # Columns rather than the entity, here and everywhere else this module
    # reads a role it does not intend to edit — see `_load_role` for why.
    query = select(
        Role.code,
        Role.label_uk,
        Role.rank,
        Role.display_order,
        Role.is_builtin,
        Role.is_management,
        Role.long_session,
        Role.is_post_base,
        Role.control_panel_sections,
        Role.is_external,
    )
    if not include_post_bases:
        query = query.where(Role.is_post_base.isnot(True))
    rows = (await db.execute(query)).tuples().all()
    granted: dict[str, list[str]] = {}
    for role_code, permission_code in (
        await db.execute(select(RolePermission.role_code, RolePermission.permission_code))
    ).all():
        granted.setdefault(role_code, []).append(permission_code)

    holder_counts = dict(
        (
            await db.execute(
                select(Worker.system_role, func.count(Worker.id)).group_by(Worker.system_role)
            )
        )
        .tuples()
        .all()
    )
    post_counts = dict(
        (
            await db.execute(
                select(Specialization.default_role_code, func.count(Specialization.id)).group_by(
                    Specialization.default_role_code
                )
            )
        )
        .tuples()
        .all()
    )

    # Anything the code no longer defines is dropped rather than shown: the
    # registry skips it too, so listing it would offer a checkbox that grants
    # nothing.
    def visible(code: str) -> list[Permission]:
        return list(_safe_permissions(granted.get(code, [])))

    data: list[dict] = [
        {
            "role": code,
            "label": label_uk,
            "rank": rank,
            "display_order": display_order,
            "is_builtin": is_builtin,
            "is_management": is_management,
            "long_session": long_session,
            # A post's own bundle, editable only through «Права посади» on the
            # dictionary row that owns it. Always shipped, so a client that
            # asked for these rows can tell the two kinds apart, and one that
            # did not sees the field constantly false.
            "is_post_base": bool(is_post_base),
            # «ЗВ-4»: an outside partner's bundle -- the one place an
            # external-only right may be ticked (`assert_external_only`).
            "is_external": bool(is_external),
            # The sections the bundle is narrowed to, or null for «every one
            # its rights allow» («Р-16»). Shipped so the editor starts from
            # what is stored, not from a guess.
            "control_panel_sections": (
                None if control_panel_sections is None else list(control_panel_sections)
            ),
            "is_protected": code == PROTECTED_ROLE_CODE,
            # The rights this bundle may not be stripped of. Sent rather than
            # hardcoded in the panel, so the two lists cannot drift apart.
            "locked_permissions": (
                [p.value for p in PROTECTED_PERMISSIONS] if code == PROTECTED_ROLE_CODE else []
            ),
            "holders": holder_counts.get(code, 0),
            "posts": post_counts.get(code, 0),
            "permissions": [
                {"code": p.value, "label": PERMISSION_LABELS.get(p, p.value)} for p in visible(code)
            ],
        }
        for (
            code,
            label_uk,
            rank,
            display_order,
            is_builtin,
            is_management,
            long_session,
            is_post_base,
            control_panel_sections,
            is_external,
        ) in rows
    ]
    data.sort(key=lambda item: (item["display_order"], item["role"]))
    return data


def _safe_permissions(codes: Iterable[str]) -> tuple[Permission, ...]:
    """Like _decode_permissions, but skips the unknown instead of refusing.

    Reading is not writing: a right removed from the code leaves rows behind,
    and the rights screen must still open.
    """
    known = []
    for code in codes:
        try:
            known.append(Permission(code))
        except ValueError:
            logger.warning(f"[РОЛІ] Право «{code}» більше не існує в коді")
    return ordered_permissions(known)


async def _stored_permission_codes(db: AsyncSession, code: str) -> list[str]:
    """The right codes this bundle holds right now, as rows rather than as enum.

    Read twice by `update_role` — once by the guard that has to know the state
    an edit would end on before anything is written, once by the diff that does
    the writing — and it must be the same read both times.
    """
    rows = await db.execute(
        select(RolePermission.permission_code).where(RolePermission.role_code == code)
    )
    return list(rows.scalars().all())


async def create_role(db: AsyncSession, data: RoleDraft, current_user: Worker) -> dict:
    code = (data.code or "").strip().lower()
    label = " ".join((data.label or "").split())
    if not CODE_PATTERN.match(code):
        raise ValidationError(
            "Код набору — лише малі латинські літери, цифри та підкреслення, від 2 символів"
        )
    if len(label) < 2:
        raise ValidationError("Вкажіть назву набору прав")
    if code in roles_snapshot() or code in BUILTIN_ROLES:
        raise ConflictError(f"Набір прав «{code}» уже існує")

    permissions = _decode_permissions(data.permissions)
    _assert_rank_within_actor(current_user, data.rank)
    _assert_grants_own_rights(current_user, permissions)
    _assert_top_tier_only(data.rank, permissions)
    # A bundle made here is never an outside partner's (`is_external` is set
    # by the migration that seeds his post alone).
    assert_external_only(False, permissions)

    # Appended to the end of the list. The builtin bundles sit at 10..70, so a
    # new one lands below «Працівник» until somebody reorders it — which is the
    # honest place for a bundle nobody has explained yet.
    max_order = (
        await db.execute(select(func.coalesce(func.max(Role.display_order), 0)))
    ).scalar_one()
    db.add(
        Role(
            code=code,
            label_uk=label,
            rank=data.rank,
            display_order=int(max_order) + 10,
            is_builtin=False,
            is_management=bool(data.is_management),
            long_session=bool(data.long_session),
        )
    )
    for permission in permissions:
        db.add(RolePermission(role_code=code, permission_code=permission.value))
    db.add(
        AdminActionLog(
            admin_name=current_user.full_name,
            action_type="Ролі",
            description=f"Створено набір прав «{label}» ({code}), прав: {len(permissions)}",
        )
    )
    await db.commit()
    await refresh_roles(db)
    logger.info("[РОЛІ] %s створив набір %s", current_user.full_name, code)
    return {"code": code, "label": label}


async def _is_office_bundle(db: AsyncSession, row: Role) -> bool:
    """Whether only posts of «Інше» point at this bundle (`office_role_codes`,
    read from the table). The partner's and «Працівник» never are."""
    if row.is_external or row.code == DEFAULT_ROLE_CODE:
        return False
    groups = set(
        (
            await db.execute(
                select(Specialization.group_code).where(
                    Specialization.default_role_code == row.code
                )
            )
        ).scalars()
    )
    return groups == {OFFICE_GROUP}


async def update_role(
    db: AsyncSession,
    code: str,
    data: RoleEditDraft,
    current_user: Worker,
    keep_session: str | None = None,
    allow_post_base: bool = False,
    panel_sections: PanelSectionsEdit = KEEP_SECTIONS,
) -> dict:
    """Rename a bundle, move it on the ladder, or re-tick its rights.

    The permission list is sent whole — the matrix in the panel has no notion of
    a partial row — so an omitted list means "leave the rights alone" and a
    present one replaces them.

    `allow_post_base` is set only by the «Права посади» route, which owns the
    auto-managed post bundles. The direct roles CRUD refuses them: one row
    edited from two screens is one change under two names in the journal.

    The bundle's row is locked first («СК-48a»): `entry_without_qr.set_switch`
    takes it FOR SHARE before it turns a switch on, so a flip off a password
    post and that press are serialised, and the holders' clear below sees
    every switch committed before it — bundle first, then people, on both paths.
    """
    row = await _load_role(db, code, lock=True)
    if row.is_post_base and not allow_post_base:
        raise ForbiddenError("Це базові права посади — їх редагують у «Довіднику посад»")
    # Read off the row, not the cache: a director ticking VIEW_ALL_LOGS onto
    # the partner's bundle would hand Dnipro the plant's floor («У-1»).
    if row.is_external and not holds_external_key(current_user):
        raise ForbiddenError(EXTERNAL_POST_REFUSAL)
    # «БХ-1»: the bundle of an office post is the office key's, read off the
    # table for the same reason -- re-ticking the accountant's rights is
    # making an accountant.
    if not holds_office_key(current_user) and await _is_office_bundle(db, row):
        raise ForbiddenError(OFFICE_POST_REFUSAL)
    _assert_rank_within_actor(current_user, row.rank)

    # «К-N15b», bound 1: asked about the state this edit would END on, and asked
    # BEFORE the first write. Every other guard in this function refuses before
    # anything is issued; one placed after the DELETE/INSERT below would be
    # leaning on the rollback to undo a change it had already made. Both halves
    # have to be resolved here — an omitted rank means the current one, an
    # omitted rights list means the rows already stored.
    _assert_top_tier_only(
        row.rank if data.rank is None else data.rank,
        (
            _decode_permissions(data.permissions)
            if data.permissions is not None
            else _safe_permissions(await _stored_permission_codes(db, code))
        ),
    )

    # The section list («Р-16») is resolved and refused here too, before any
    # write, and against the rank the edit ends on. It is not a right: a
    # changed list ends nobody's session, and the next check-session reads it.
    stored_sections = (
        None if row.control_panel_sections is None else list(row.control_panel_sections)
    )
    if isinstance(panel_sections, _KeepSections):
        wanted_sections = stored_sections
    else:
        wanted_sections = None if panel_sections is None else _clean_panel_sections(panel_sections)
    _assert_sections_below_supervisor(row.rank if data.rank is None else data.rank, wanted_sections)

    changes: list[str] = []
    revoked = False
    # «СК-48a»: the same test `entry_without_qr.password_post` asks, read off
    # the row before the edit, so the clear below knows the bundle left.
    was_password_post = bool(row.long_session) and not row.is_external

    if data.label is not None:
        label = " ".join(data.label.split())
        if len(label) < 2:
            raise ValidationError("Вкажіть назву набору прав")
        if label != row.label_uk:
            changes.append(f"назву: «{row.label_uk}» → «{label}»")
            row.label_uk = label

    if data.rank is not None and data.rank != row.rank:
        # Both the old and the new position must be within the actor's reach:
        # otherwise a foreman could walk a bundle up to full authority in two
        # steps, each of which looks legal on its own.
        _assert_rank_within_actor(current_user, data.rank)
        _assert_protected_floor_rank(code, row.rank, data.rank)
        _assert_programmer_rank_keeper(current_user, code)
        changes.append(f"рівень: {row.rank} → {data.rank}")
        row.rank = data.rank
        revoked = True

    for field, verb in (("is_management", "керівний"), ("long_session", "довга сесія")):
        value = getattr(data, field)
        if value is not None and bool(getattr(row, field)) != bool(value):
            changes.append(f"{verb}: {'так' if value else 'ні'}")
            setattr(row, field, bool(value))
            # Both flags decide how a person signs in and how long the cookie
            # lives, so a live session minted under the old rule is wrong now.
            revoked = True

    if wanted_sections != stored_sections:
        changes.append(
            f"розділи панелі: {_sections_text(stored_sections)} → {_sections_text(wanted_sections)}"
        )
        row.control_panel_sections = wanted_sections

    if data.permissions is not None:
        wanted = _decode_permissions(data.permissions)
        assert_external_only(bool(row.is_external), wanted)
        _assert_grants_own_rights(current_user, wanted)
        _assert_protected_floor_rights(code, wanted)
        current = set(await _stored_permission_codes(db, code))
        wanted_codes = {p.value for p in wanted}
        added = wanted_codes - current
        removed = current - wanted_codes
        for permission_code in sorted(removed):
            await db.execute(
                RolePermission.__table__.delete().where(
                    RolePermission.role_code == code,
                    RolePermission.permission_code == permission_code,
                )
            )
        for permission_code in sorted(added):
            db.add(RolePermission(role_code=code, permission_code=permission_code))
        if added or removed:
            changes.append(f"права: +{len(added)}, −{len(removed)}")
        if removed:
            revoked = True

    if not changes:
        return {"code": code, "changed": False, "sessions_ended": 0, "session_refreshed": False}

    # Here, after every guard and before the commit: a refusal above leaves
    # the switches alone, and the flip and the clear land together.
    cleared = 0
    if was_password_post and not (bool(row.long_session) and not row.is_external):
        # Imported here: entry_without_qr reaches back into this module
        # through auth_service.
        from services import entry_without_qr

        cleared = await entry_without_qr.clear_for_bundle(db, code, row.label_uk, current_user)
    ended = await _bump_holders(db, code, keep_session) if revoked else 0
    # Editing the bundle on your own back is legal now, and `_bump_holders`
    # does not know to spare you. Nothing is being protected by logging the
    # actor out: this request arrived signed by a live cookie a moment ago and
    # the server is the party that changed the rules. Same answer as a self
    # role change, so the route can mint a replacement.
    actor_refreshed = revoked and current_user.system_role == code
    db.add(
        AdminActionLog(
            admin_name=current_user.full_name,
            action_type="Ролі",
            description=f"Змінено набір прав «{row.label_uk}» ({code}): " + "; ".join(changes),
        )
    )
    await db.commit()
    await refresh_roles(db)
    if actor_refreshed:
        # The bump landed on this row too; the route needs the new counter to
        # mint a cookie the very next request will accept.
        await db.refresh(current_user)
    if cleared:
        from services import entry_without_qr

        await entry_without_qr.announce_bundle_clear(db, current_user, row.label_uk, cleared)
    logger.info("[РОЛІ] %s змінив набір %s (%s)", current_user.full_name, code, "; ".join(changes))
    return {
        "code": code,
        "changed": True,
        "sessions_ended": ended,
        "session_refreshed": actor_refreshed,
    }


async def delete_role(db: AsyncSession, code: str, current_user: Worker) -> None:
    row = await _load_role(db, code)
    _assert_deletable(code)
    if row.is_post_base:
        # No route sends this today — the panel never lists post bundles —
        # but the refusal is the rule, not the screen: a post's bundle lives
        # and dies with the post, and posts are never deleted, only retired.
        raise ForbiddenError("Це базові права посади — окремо від посади їх видалити не можна")
    if row.is_builtin:
        raise ForbiddenError(
            "Вбудований набір прав видалити не можна — його коди зашиті в перевірки"
        )
    _assert_rank_within_actor(current_user, row.rank)

    # Checked here so the answer names the obstacle. The FK is RESTRICT and
    # would refuse anyway, but «Дані не відповідають правилам системи» tells a
    # director nothing about which people to move first.
    holders, posts = await _usage(db, code)
    if holders:
        raise ConflictError(
            f"Набір прав носять {holders} осіб — спочатку переведіть їх на інший набір"
        )
    if posts:
        raise ConflictError(
            f"Набір прав стоїть за замовчуванням у {posts} посад — спочатку змініть їх"
        )

    await db.execute(RolePermission.__table__.delete().where(RolePermission.role_code == code))
    await db.delete(row)
    db.add(
        AdminActionLog(
            admin_name=current_user.full_name,
            action_type="Ролі",
            description=f"Видалено набір прав «{row.label_uk}» ({code})",
        )
    )
    await db.commit()
    await refresh_roles(db)
    logger.info("[РОЛІ] %s видалив набір %s", current_user.full_name, code)


def permission_predicate(permission: Permission) -> ColumnElement[bool]:
    """The SQL for «this Worker row holds the right», overlays included.

    One reading of the rights question, shared by every query that filters
    PEOPLE by a permission — the Telegram audiences below, and the
    «Статуси бригадирів» board, which used to keep its own hand-written role
    list and silently lost every post bundle (`post_{id}`) the moment posts
    became data. A bundle grant counts unless the person's `revoked_permissions`
    takes it back; a `granted_permissions` entry counts on its own.

    The caller still owns the other filters (archived, hidden, chat id): who
    holds a right and who should be shown or messaged are different questions.
    """
    codes = roles_with(permission)
    by_bundle = and_(
        Worker.system_role.in_(codes),
        ~(any_(Worker.revoked_permissions) == permission.value),
    )
    by_grant = any_(Worker.granted_permissions) == permission.value
    return or_(by_bundle, by_grant) if codes else by_grant


async def workers_with_permission(
    db: AsyncSession,
    permission: Permission,
    exclude_id: int | None = None,
    *,
    skip_hidden: bool = True,
) -> list[Worker]:
    """Everyone who may be told about something, chosen by what they may see.

    The two shift-submitted notices used to name their audience:
    `system_role.in_(["sub_admin", "super_admin"])`. Two things were wrong with
    that. The list has to be maintained by hand, so a bundle a director builds
    at runtime is invisible to it — and it left the DIRECTOR out of a notice
    about the plant's own paperwork, which nobody noticed for months because
    the wrong answer looks exactly like the right one from outside.

    The three filters below are the same three both call sites already carried:

    - `tg_chat_id` — there is nowhere to send it otherwise.
    - `is_hidden` — stealth promises «розсилки» among what it hides, and this
      notice ignored it until 19.08.2026: a hidden foreman's phone buzzed on
      every submitted shift. `.isnot(True)` because of the legacy NULLs.
    - `archived_at` — somebody who left in March is not on this year's list.

    `skip_hidden=False` is for the ALARMS rather than the notices. Stealth
    promises to keep somebody out of the plant's mailing lists; it does not
    promise to keep them from being told that a scheduler job crashed or that a
    stealth they ordered has just expired. A hidden director is still the
    director. The other two filters hold in both modes — there is nowhere to
    send to without a chat id, and somebody who has left is not on call.

    Overlay-aware since D1, and it has to be: this function and
    `permissions_for` are two readings of the same question, and an audience
    that ignored the per-person arrays would tell a director whose right was
    revoked yesterday and skip the solderer it was granted to. In SQL rather
    than loading everybody: a bundle grant counts unless the person revoked
    it, and a personal grant counts on its own.
    """
    stmt = select(Worker).where(
        permission_predicate(permission),
        Worker.tg_chat_id.isnot(None),
        Worker.archived_at.is_(None),
    )
    if skip_hidden:
        stmt = stmt.where(Worker.is_hidden.isnot(True))
    if exclude_id is not None:
        stmt = stmt.where(Worker.id != exclude_id)
    return list((await db.execute(stmt)).scalars().all())


async def reload_role_registry() -> None:
    """Scheduler job: pull the bundles into this process's registry.

    A safety net, not the path — every edit above refreshes the registry
    itself. This catches a row changed straight in the database and bounds how
    long a freshly restarted process runs on the shipped fallback map.
    `refresh_roles` already tolerates a failed read by keeping the last good
    snapshot, so anything reaching the `raise` here is unexpected and belongs
    in Telegram (invariant 22).
    """
    try:
        async with AsyncSessionLocal() as db:
            await refresh_roles(db)
            # The post-label cache rides the same timer: same staleness bound,
            # same reasons, not worth a second scheduler entry.
            await refresh_specs(db)
    except Exception as e:
        logger.error(f"[РОЛІ] Планове оновлення реєстру впало: {e}", exc_info=True)
        raise


async def default_role_for_specialization(db: AsyncSession, spec_code: str | None) -> str:
    """The bundle a person gets when they are registered onto a post.

    Falls back to «Працівник» for a post that is not in the dictionary — the
    QR registration accepts free text, and an unknown post must not become an
    unknown, therefore rightless, role.
    """
    if not spec_code:
        return DEFAULT_ROLE_CODE
    code = (
        await db.execute(
            select(Specialization.default_role_code).where(Specialization.code == spec_code)
        )
    ).scalar_one_or_none()
    return code or DEFAULT_ROLE_CODE


def is_management_worker(worker: Worker) -> bool:
    """Is this person management? The bundle answers, and nothing else does.

    It used to read the post column too, because the post could not answer:
    «director» and «shift_supervisor» were job titles «Довідник посад» had no
    row for, so the only trace of four people's authority was the string in
    `workers.specialization`. «Ж-1b» (05.09.2026) gave both codes a dictionary
    row with a real `post_{id}` bundle behind it, and since D1 every post hands
    its holder a bundle — so the second column has stopped being a second
    source of truth and gone back to being what it says it is, a job title.

    Dropping it also closes the shape of bug the post arm always carried: a
    post is free text a director types, and any check that reads authority out
    of a name is one rename away from being wrong in both directions.

    Shipped to the client so no screen has to keep its own list. The tablet
    used to carry one, which meant a management post a director invented from
    «Системні ролі» this morning was not management to it — and being management
    is what decides whether an empty attendance row is «Не відмічено» in
    warning colours or simply «Не потребує відмітки». It is the normal state
    for these people, every day, and a warning that is always on is one nobody
    reads any more.
    """
    return str(worker.system_role or "") in management_roles()


def runs_a_brigade(role_code: str | None) -> bool:
    """Does this bundle put somebody in charge of a brigade's materials?

    The warehouse's «кому видаємо матеріал» list, and the answer to owner
    decision 28 (12.09.2026, amended 14.09.2026): whoever files shifts for
    other people but does not hold the control panel — foremen and seniors,
    who receive solder, nickel strip and connectors for their own people and
    hand them out. Shift leads and the director hold the panel in their bundle
    and draw material through a foreman, not in person.

    The client used to answer this with `FOREMAN_ROLES = new Set(['sub_admin'])`
    — one literal role code, so a senior on his post's own bundle was invisible
    to the warehouse, and the day the plant's one foreman moves onto hers
    («Л-2c») the list would have emptied completely.

    **The BUNDLE decides, never the person's effective set.** The control panel
    is ticked per person (decision 26, 12.09.2026), and the plant's one foreman
    carries exactly such a hand tick — reading `permissions_for(worker)` here
    would drop her off the warehouse list because of a right that has nothing
    to do with materials. A right ticked onto somebody's card changes what they
    may open; it does not change whose brigade they run.

    **The panel counts only on a management bundle** since 25.10.2026
    («КЯ-4»): «Старший» holds the door for the one section his corrections
    are drawn in, and he still receives his trade's material in person — he
    is a line worker with a login, not management (`is_management` off), and
    owner decision 28 names him. Every other bundle answers as it did.
    """
    held = set(permissions_for_role(role_code))
    record = get_role(role_code)
    manages = record is not None and record.is_management
    return Permission.SUBMIT_REPORTS in held and not (
        Permission.ACCESS_CONTROL_PANEL in held and manages
    )
