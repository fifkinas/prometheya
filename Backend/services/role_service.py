"""Editing the permission bundles («набори прав»).

Every guard in this module exists to answer one question: can the director
holding this endpoint lock the plant out of its own system? The rights are data
now, and data can be deleted at four in the afternoon by somebody exploring the
panel. So:

- **«Керівник» (`super_admin`) is untouchable.** It is the break-glass account.
- **You cannot hand out a right you do not hold**, so nobody assembles a bundle
  more powerful than themselves and then wears it.
- **You cannot create or edit a bundle at or above your own rank**, which is the
  same rule as the one on assigning roles to people, applied one level up.
- **A bundle somebody wears cannot be deleted** — move the people first. The FK
  is RESTRICT, so this holds even against a hand-written UPDATE.
- **Revoking a right kills the holders' live sessions** by bumping
  `token_version`, exactly as a role change already does. A right taken away at
  16:00 that keeps working until the cookie expires is not taken away.

Every write ends with `refresh_roles`, so the very next request reads the new
map. The registry is also reloaded on a timer (see scheduler_service) — that is
for `auth_bot.py`, which is a different process and sees none of these writes.
"""

import re
from collections.abc import Iterable
from typing import Any, Protocol, cast

from sqlalchemy import CursorResult, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from core.errors import ConflictError, ForbiddenError, NotFoundError, ValidationError
from core.logger import logger
from core.permissions import PERMISSION_LABELS, Permission, ordered_permissions
from core.role_registry import (
    BUILTIN_ROLES,
    DEFAULT_ROLE_CODE,
    refresh_roles,
    role_rank,
    roles_snapshot,
)
from core.security import permissions_for
from database.config import AsyncSessionLocal
from database.models import AdminActionLog, Role, RolePermission, Specialization, Worker

# The one bundle no edit and no deletion may reach. `super_admin` is the
# «Творець» (id = 1) account the plant is recovered with; a director who
# accidentally strips its rights has locked out the only person who could put
# them back.
PROTECTED_ROLE_CODE = "super_admin"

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


def _assert_rank_below_actor(actor: Worker, rank: int) -> None:
    actor_rank = role_rank(cast(str, actor.system_role))
    if rank >= actor_rank:
        raise ForbiddenError(
            "Не можна створювати або редагувати набір прав, рівний вашому рівню або вищий"
        )


def _assert_grants_own_rights(actor: Worker, permissions: Iterable[Permission]) -> None:
    held = set(permissions_for(actor))
    missing = [p for p in permissions if p not in held]
    if missing:
        names = ", ".join(PERMISSION_LABELS.get(p, p.value) for p in missing)
        raise ForbiddenError(f"Не можна видати право, якого немає у вас: {names}")


def _assert_editable(code: str) -> None:
    if code == PROTECTED_ROLE_CODE:
        raise ForbiddenError("«Керівник» — аварійний доступ до системи, його права не змінюються")


async def _load_role(db: AsyncSession, code: str) -> Any:
    """The row itself, because the callers below edit it.

    Typed `Any` on purpose: `database/models.py` still declares plain `Column()`
    without `Mapped[]`, so a type checker reads every attribute of a loaded row
    as the column descriptor rather than its value, and each field access here
    would be a false error. Reverting this to `-> Role` is part of the SQLAlchemy
    2.0 `Mapped[]` conversion, not of this module.
    """
    row = (await db.execute(select(Role).where(Role.code == code))).scalar_one_or_none()
    if row is None:
        raise NotFoundError("Набір прав не знайдено")
    return row


async def _bump_holders(db: AsyncSession, code: str) -> int:
    """Kill every live session wearing this bundle. Returns how many."""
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


async def list_roles(db: AsyncSession) -> list[dict]:
    """Every bundle with its rights and how many people and posts rely on it.

    Read from the database, not from the cache: this is the screen the director
    edits, and it must show what was just saved rather than what the registry
    happened to have loaded.
    """
    # Columns rather than the entity, here and everywhere else this module
    # reads a role it does not intend to edit — see `_load_role` for why.
    rows = (
        (
            await db.execute(
                select(
                    Role.code,
                    Role.label_uk,
                    Role.rank,
                    Role.display_order,
                    Role.is_builtin,
                    Role.is_management,
                    Role.long_session,
                )
            )
        )
        .tuples()
        .all()
    )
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
            "is_protected": code == PROTECTED_ROLE_CODE,
            "holders": holder_counts.get(code, 0),
            "posts": post_counts.get(code, 0),
            "permissions": [
                {"code": p.value, "label": PERMISSION_LABELS.get(p, p.value)} for p in visible(code)
            ],
        }
        for code, label_uk, rank, display_order, is_builtin, is_management, long_session in rows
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
    _assert_rank_below_actor(current_user, data.rank)
    _assert_grants_own_rights(current_user, permissions)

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


async def update_role(
    db: AsyncSession, code: str, data: RoleEditDraft, current_user: Worker
) -> dict:
    """Rename a bundle, move it on the ladder, or re-tick its rights.

    The permission list is sent whole — the matrix in the panel has no notion of
    a partial row — so an omitted list means "leave the rights alone" and a
    present one replaces them.
    """
    row = await _load_role(db, code)
    _assert_editable(code)
    _assert_rank_below_actor(current_user, row.rank)

    changes: list[str] = []
    revoked = False

    if data.label is not None:
        label = " ".join(data.label.split())
        if len(label) < 2:
            raise ValidationError("Вкажіть назву набору прав")
        if label != row.label_uk:
            changes.append(f"назву: «{row.label_uk}» → «{label}»")
            row.label_uk = label

    if data.rank is not None and data.rank != row.rank:
        # Both the old and the new position must be below the actor: otherwise
        # a shift supervisor could walk a bundle up to director level in two
        # steps, each of which looks legal on its own.
        _assert_rank_below_actor(current_user, data.rank)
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

    if data.permissions is not None:
        wanted = _decode_permissions(data.permissions)
        _assert_grants_own_rights(current_user, wanted)
        current = set(
            (
                await db.execute(
                    select(RolePermission.permission_code).where(RolePermission.role_code == code)
                )
            )
            .scalars()
            .all()
        )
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
        return {"code": code, "changed": False, "sessions_ended": 0}

    ended = await _bump_holders(db, code) if revoked else 0
    db.add(
        AdminActionLog(
            admin_name=current_user.full_name,
            action_type="Ролі",
            description=f"Змінено набір прав «{row.label_uk}» ({code}): " + "; ".join(changes),
        )
    )
    await db.commit()
    await refresh_roles(db)
    logger.info("[РОЛІ] %s змінив набір %s (%s)", current_user.full_name, code, "; ".join(changes))
    return {"code": code, "changed": True, "sessions_ended": ended}


async def delete_role(db: AsyncSession, code: str, current_user: Worker) -> None:
    row = await _load_role(db, code)
    _assert_editable(code)
    if row.is_builtin:
        raise ForbiddenError(
            "Вбудований набір прав видалити не можна — його коди зашиті в перевірки"
        )
    _assert_rank_below_actor(current_user, row.rank)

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
