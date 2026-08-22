"""Named permission bundles («набори прав»), as data — with the code as the floor.

A role used to be a key in a dictionary in this repository. Adding one meant a
deploy, and the plant could not describe a job the seven hardcoded roles did
not already describe. Since batch 10 a role is a row in `roles` plus its rights
in `role_permissions`, both editable from the control panel.

That trade is the dangerous half of the batch: rights that are data are rights
that can be switched off with a click, including the click that locks the last
director out of the plant. Three things hold the floor up:

1.  **`BUILTIN_ROLES` below is a complete, working access map.** It is what
    ships in the image, what the migration seeds the table from, and what every
    lookup falls back to when `roles` is empty or unreadable. A wiped table is a
    factory that still runs on this morning's rules — not a factory nobody can
    log into.
2.  **`super_admin` is `is_builtin` and cannot be edited or deleted** (enforced
    in `services/role_service.py`). It is the break-glass account.
3.  The cache **never empties itself on a failed read**: `refresh_roles` keeps
    the last good snapshot when the query raises, because a database hiccup at
    03:00 must not silently demote everyone to the fallback map.

`permissions_for()` stays synchronous, so this cache is a module-level dict
rather than a lookup: six call sites (`RequirePermission`, `/session`, the
websocket subscribe check, `printer_service`, `stats_service`, `foreman.py`)
read permissions from places that have no database session to hand.

**One backend replica.** The cache is per-process: the API refreshes it after
every write and on a 60 s timer, and `auth_bot.py` — a separate process —
catches up through `ensure_roles_fresh`. A second API replica would need a
version key in Redis to invalidate the other process; today there is one.
"""

import time
from collections.abc import Iterable

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from core.logger import logger
from core.permissions import Permission, ordered_permissions


class RoleRecord:
    """One bundle: its identity, where it sits on the ladder, and its rights.

    Immutable by convention — the cache hands the same object to every request,
    and a request that edited it would edit everyone's access.
    """

    __slots__ = (
        "code",
        "display_order",
        "is_builtin",
        "is_management",
        "label_uk",
        "long_session",
        "permissions",
        "rank",
    )

    def __init__(
        self,
        code: str,
        label_uk: str,
        rank: int,
        display_order: int,
        permissions: Iterable[Permission],
        is_builtin: bool = True,
        is_management: bool = False,
        long_session: bool = False,
    ) -> None:
        self.code = code
        self.label_uk = label_uk
        self.rank = rank
        self.display_order = display_order
        self.is_builtin = is_builtin
        self.is_management = is_management
        self.long_session = long_session
        self.permissions = ordered_permissions(permissions)


# The rank ladder. Below the top tier you may only edit someone STRICTLY below
# you; `director` and `super_admin` share rank 6 on purpose — that equality IS
# the owner's «вровень» decision, so neither outranks the other. Ranks are
# comparative-only and never persisted in a token, so renumbering is safe.
FULL_AUTHORITY_RANK = 6

# From here up a role is a shift supervisor: it hears about a shift submitted,
# recalled or disputed. Derived from the ladder rather than from a permission
# because no right separates «Керівник зміни» from «Бригадир» in that
# direction — a foreman holds strictly MORE rights (DELETE_WORKERS) and still
# must not be told about every brigade's paperwork. Rank is the thing that
# actually distinguishes them, and a new bundle sitting at or above this step
# starts receiving the alerts without anyone editing this file.
SUPERVISOR_RANK = 4

# A role nobody ordered sorts to the BOTTOM. Defaulting to 0 would park an
# unknown role above the director, which is the one place it must not be.
UNORDERED_ROLE = 999

# display_order ascending, in tens, so a new bundle slots between two without
# renumbering. The owner reads this list as the hierarchy, and «Директор»
# belongs at its head — which is why order is explicit and not inferred from
# `rank`, where director and super_admin tie.
BUILTIN_ROLES: dict[str, RoleRecord] = {
    "director": RoleRecord(
        code="director",
        label_uk="Директор",
        rank=FULL_AUTHORITY_RANK,
        display_order=10,
        is_management=True,
        long_session=True,
        # The director and hr roles appeared in the data and in query filters but
        # had no entry in the permission map. `.get(role, [])` silently returned
        # an empty list, so those users got a 403 on every protected route.
        permissions=[
            Permission.PRINT_LABELS,
            Permission.PRINT_TRAINEE_LABELS,
            Permission.VIEW_OWN_LOGS,
            Permission.VIEW_ALL_LOGS,
            Permission.OVERRIDE_ATTENDANCE,
            Permission.DOWNLOAD_EXCEL,
            Permission.REGISTER_WORKERS,
            Permission.DELETE_WORKERS,
            Permission.SUBMIT_REPORTS,
            Permission.VIEW_WAREHOUSE,
            Permission.MANAGE_WAREHOUSE,
            Permission.MANAGE_POSTS,
            Permission.MANAGE_SYSTEM,
            Permission.ACCESS_CONTROL_PANEL,
        ],
    ),
    "super_admin": RoleRecord(
        code="super_admin",
        label_uk="Керівник",
        rank=FULL_AUTHORITY_RANK,
        display_order=20,
        is_management=True,
        long_session=True,
        permissions=[
            Permission.PRINT_LABELS,
            Permission.PRINT_TRAINEE_LABELS,
            Permission.VIEW_OWN_LOGS,
            Permission.VIEW_ALL_LOGS,
            Permission.OVERRIDE_ATTENDANCE,
            Permission.DOWNLOAD_EXCEL,
            Permission.REGISTER_WORKERS,
            Permission.DELETE_WORKERS,
            Permission.SUBMIT_REPORTS,
            Permission.VIEW_WAREHOUSE,
            Permission.MANAGE_WAREHOUSE,
            Permission.MANAGE_POSTS,
            Permission.MANAGE_SYSTEM,
            Permission.ACCESS_CONTROL_PANEL,
        ],
    ),
    # REGISTER_WORKERS is deliberate: a shift supervisor already edits any
    # shift's attendance, so denying them the ability to add the person they
    # are marking present made no sense — it forced every new hire through the
    # tablet QR flow, which needs the worker's own phone to be present.
    "shift_supervisor": RoleRecord(
        code="shift_supervisor",
        label_uk="Керівник зміни",
        rank=SUPERVISOR_RANK,
        display_order=30,
        is_management=True,
        long_session=True,
        permissions=[
            Permission.PRINT_LABELS,
            Permission.PRINT_TRAINEE_LABELS,
            Permission.VIEW_OWN_LOGS,
            Permission.VIEW_ALL_LOGS,
            Permission.OVERRIDE_ATTENDANCE,
            Permission.DOWNLOAD_EXCEL,
            Permission.SUBMIT_REPORTS,
            Permission.REGISTER_WORKERS,
            Permission.VIEW_WAREHOUSE,
        ],
    ),
    "sub_admin": RoleRecord(
        code="sub_admin",
        label_uk="Бригадир",
        rank=3,
        display_order=40,
        is_management=True,
        long_session=True,
        permissions=[
            Permission.PRINT_LABELS,
            Permission.PRINT_TRAINEE_LABELS,
            Permission.VIEW_OWN_LOGS,
            Permission.VIEW_ALL_LOGS,
            Permission.DOWNLOAD_EXCEL,
            Permission.REGISTER_WORKERS,
            Permission.DELETE_WORKERS,
            Permission.SUBMIT_REPORTS,
            Permission.VIEW_WAREHOUSE,
        ],
    ),
    # The one bundle that deliberately does NOT get VIEW_WAREHOUSE. The owner's
    # instruction of 19.08.2026 is that an HR manager sees the attendance
    # calendar and nothing else — that, the Excel export, and adding people.
    # VIEW_ALL_LOGS stays, because the calendar itself is built on it.
    #
    # MANAGE_POSTS joined on 21.08.2026. She registers everybody, so she is the
    # one who finds out a post is missing — and the alternative was handing her
    # MANAGE_SYSTEM, which is the audit log and the printer registry too.
    #
    # OVERRIDE_ATTENDANCE joined on 22.08.2026 for the same reason it left
    # «Бригадир»: correcting the calendar IS the HR manager's work, and it was
    # never a capability she had to be given — she has been doing it all along
    # through VIEW_ALL_LOGS, which is exactly the problem the split solves.
    "hr": RoleRecord(
        code="hr",
        label_uk="HR-Менеджер",
        rank=2,
        display_order=50,
        is_management=True,
        long_session=True,
        permissions=[
            Permission.VIEW_OWN_LOGS,
            Permission.VIEW_ALL_LOGS,
            Permission.OVERRIDE_ATTENDANCE,
            Permission.DOWNLOAD_EXCEL,
            Permission.REGISTER_WORKERS,
            Permission.MANAGE_POSTS,
        ],
    ),
    # A senior's rights are a worker's rights plus the trainee series — the
    # bundle exists to carry the password login (long_session). It is
    # deliberately NOT management: seniors stay line workers everywhere else —
    # «авто-явка» default rows, no elite/control-panel, and absent both from
    # «Статуси бригадирів» and from broadcasts. The trainee labels are here
    # because the senior solderer is who a trainee is handed to on day one.
    "senior": RoleRecord(
        code="senior",
        label_uk="Старший (вхід без QR)",
        rank=1,
        display_order=60,
        long_session=True,
        permissions=[
            Permission.PRINT_LABELS,
            Permission.PRINT_TRAINEE_LABELS,
            Permission.VIEW_OWN_LOGS,
        ],
    ),
    "worker": RoleRecord(
        code="worker",
        label_uk="Працівник",
        rank=0,
        display_order=70,
        permissions=[Permission.PRINT_LABELS, Permission.VIEW_OWN_LOGS],
    ),
}

# The bundle a person falls back to. It must exist, must be builtin, and must
# be the least privileged thing in the system: the migration parks orphaned
# `workers.system_role` values here, and so does a role deletion racing a
# registration.
DEFAULT_ROLE_CODE = "worker"

# How long a cached snapshot is trusted without asking the database again.
# The API also refreshes after every write, so this only bounds how stale
# `auth_bot.py` — a separate process that never sees those writes — can be.
ROLE_CACHE_TTL_SECONDS = 60

# Empty means "never successfully loaded", and every lookup then reads
# BUILTIN_ROLES. That is the fallback the whole module exists to guarantee.
_ROLES: dict[str, RoleRecord] = {}
_LOADED_AT: float = 0.0


def roles_snapshot() -> dict[str, RoleRecord]:
    """The bundles in force right now, keyed by code. Never empty."""
    return _ROLES or BUILTIN_ROLES


def loaded_from_database() -> bool:
    """False while the process is still running on the shipped fallback map."""
    return bool(_ROLES)


def reset_roles() -> None:
    """Drop back to the fallback map. Tests only — nothing in the app calls it."""
    global _ROLES, _LOADED_AT
    _ROLES = {}
    _LOADED_AT = 0.0


async def _read_roles(db: AsyncSession) -> dict[str, RoleRecord]:
    # Imported here rather than at module scope: database.models is a heavy
    # import and this module is pulled in by core.security, which the Telegram
    # bot loads too.
    from database.models import Role, RolePermission

    granted: dict[str, list[Permission]] = {}
    for role_code, permission_code in (
        await db.execute(select(RolePermission.role_code, RolePermission.permission_code))
    ).all():
        try:
            permission = Permission(permission_code)
        except ValueError:
            # A right that was removed from the code but still has rows. Skipping
            # it is the safe direction: the holder loses a right that no longer
            # guards anything, instead of the whole registry failing to load.
            logger.warning(f"[РОЛІ] Невідоме право «{permission_code}» у наборі «{role_code}»")
            continue
        granted.setdefault(role_code, []).append(permission)

    # Columns, not the entity: `database.models` still declares plain `Column()`
    # without `Mapped[]`, so a loaded instance reads as `Column[str]` to the type
    # checker. Selecting the columns gives the row proper Python types, and this
    # module is not on the mypy carve-out list.
    rows = (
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
    ).all()
    return {
        code: RoleRecord(
            code=code,
            label_uk=label_uk,
            rank=rank,
            display_order=display_order,
            is_builtin=bool(is_builtin),
            is_management=bool(is_management),
            long_session=bool(long_session),
            permissions=granted.get(code, []),
        )
        for code, label_uk, rank, display_order, is_builtin, is_management, long_session in rows
    }


async def refresh_roles(db: AsyncSession) -> dict[str, RoleRecord]:
    """Reload the cache from the database. Safe to call from anywhere.

    Two failure modes, both deliberate:

    - the query raises — keep the previous snapshot. A momentary database
      problem must not demote every logged-in manager to the fallback map for
      the length of one request.
    - the table comes back empty — fall back, and say so loudly. An empty
      `roles` table is a broken deploy, not "nobody has any rights".
    """
    global _ROLES, _LOADED_AT
    try:
        loaded = await _read_roles(db)
    except Exception as e:
        logger.error(f"[РОЛІ] Не вдалося прочитати набори прав: {e}", exc_info=True)
        return roles_snapshot()

    if not loaded:
        logger.error("[РОЛІ] Таблиця roles порожня — працюємо на зашитій карті прав")
        _ROLES = {}
    else:
        _ROLES = loaded
    _LOADED_AT = time.monotonic()
    return roles_snapshot()


async def ensure_roles_fresh(
    db: AsyncSession, ttl_seconds: float = ROLE_CACHE_TTL_SECONDS
) -> dict[str, RoleRecord]:
    """Reload only if the snapshot is older than `ttl_seconds`.

    For processes with no scheduler of their own — `auth_bot.py` asks this
    before deciding whether an account signs in with a password.
    """
    if _ROLES and (time.monotonic() - _LOADED_AT) < ttl_seconds:
        return _ROLES
    return await refresh_roles(db)


# --------------------------------------------------------------------------
# Lookups. Every one of these answers from the snapshot, so they are cheap and
# synchronous, and they all degrade to the shipped map rather than to nothing.
# --------------------------------------------------------------------------


def get_role(code: str | None) -> RoleRecord | None:
    return roles_snapshot().get(code or "")


def known_role(code: str | None) -> bool:
    return (code or "") in roles_snapshot()


def permissions_for_role(code: str | None) -> tuple[Permission, ...]:
    role = get_role(code)
    return role.permissions if role else ()


def role_rank(code: str | None) -> int:
    role = get_role(code)
    return role.rank if role else 0


def role_label(code: str | None) -> str:
    role = get_role(code)
    return role.label_uk if role else (code or "")


def role_display_order(code: str | None) -> int:
    role = get_role(code)
    return role.display_order if role else UNORDERED_ROLE


def ordered_roles() -> list[RoleRecord]:
    """Every bundle, in the order the panel lists them."""
    return sorted(roles_snapshot().values(), key=lambda r: (r.display_order, r.code))


def management_roles() -> tuple[str, ...]:
    """Bundles whose holders are management: no «авто-явка» row, no broadcasts
    aimed at the line, and off the foreman's worker list."""
    return tuple(r.code for r in ordered_roles() if r.is_management)


def password_2fa_roles() -> tuple[str, ...]:
    """Bundles that sign in with a password + Telegram instead of a QR scan.

    Gates three separate things: the password login, the mandatory Telegram
    link, and the exemption from the factory-LAN restriction. A superset of
    `management_roles()` — `senior` logs in this way and is not management.
    """
    return tuple(r.code for r in ordered_roles() if r.long_session)


def supervisor_roles() -> tuple[str, ...]:
    """Who hears about shift paperwork (see SUPERVISOR_RANK)."""
    return tuple(r.code for r in ordered_roles() if r.rank >= SUPERVISOR_RANK)


def roles_with(permission: Permission) -> tuple[str, ...]:
    """Every bundle holding a given right — used to pick notification targets
    by what a person may see rather than by a list somebody has to maintain."""
    return tuple(r.code for r in ordered_roles() if permission in r.permissions)
