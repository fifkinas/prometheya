"""The post carries the base rights; the person carries the deviations.

Batch D1, the owner's words of 29.08.2026:
«Не нужно никакие пресеты… к специализациям сделать базовые права…»
«в досье огромнейший список прав, поиск, галочки».

The machinery underneath did not change — `roles`, `role_permissions` and
`workers.system_role` are still what every guard, rank comparison and session
length reads. What changed is who owns the rows:

- every post in «Довідник посад» owns one auto-managed bundle
  (`post_{spec.id}`, `roles.is_post_base`) — its «базові права». Editing it
  is editing the post, so the route lives under /admin/specializations and
  the direct roles CRUD refuses these rows.
- a person's dossier holds two arrays of deviations from that base
  (`granted_permissions` / `revoked_permissions`); the effective set is
  computed in `core/security.permissions_for` and nowhere else.
- changing somebody's post RESETS the deviations to the new post's base
  (owner's decision, 29.08.2026: «сбрасываются на базовые») — that is
  `apply_post_rights`, and a guard refusing it aborts the whole card save,
  which is what keeps REGISTER_WORKERS from being a road to rank.

The rank ladder is untouched on purpose: a personal checkbox never moves
`roles.rank`, so a solderer handed the control panel is still rank 0 and may
still edit nobody's card.
"""

from typing import Protocol

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from core.errors import ForbiddenError, NotFoundError, ValidationError
from core.logger import logger
from core.permissions import PERMISSION_LABELS, Permission, ordered_permissions
from core.role_registry import (
    BUILTIN_ROLES,
    DEFAULT_ROLE_CODE,
    get_role,
    post_role_code,
    role_label,
)
from core.schemas import post_label
from core.security import permissions_for
from core.sessions import revoke_others
from core.timeutils import as_aware, now_kyiv
from database.models import AdminActionLog, Role, RolePermission, Specialization, Worker
from services import worker_journal
from services.admin_authority import (
    assert_can_manage,
    can_manage,
    role_grant_refusal,
    self_role_change_refusal,
)

# From admin_roles and not the other way round: that module owns the credential
# — «what they hold the key with» — and a post change is one of the four events
# that leaves somebody without one. It imports nothing from here, so the arrow
# only ever points one way.
from services.admin_roles import open_first_password_window
from services.role_service import (
    PROTECTED_PERMISSIONS,
    PROTECTED_ROLE_CODE,
    default_role_for_specialization,
    update_role,
)

# The first «Творець» account, recoverable by nobody above it — the same id
# every deletion guard already spares. Its repair pair is locked like the
# protected bundle's, whatever bundle the row happens to wear.
FIRST_CREATOR_ID = 1


def _known(codes: list[str] | None) -> list[Permission]:
    """Array values as enum members, unknown codes skipped.

    Reading is not writing (same rule as role_service._safe_permissions): a
    right removed from the code leaves values behind, and the dossier must
    still open.
    """
    decoded = []
    for code in codes or []:
        try:
            decoded.append(Permission(code))
        except ValueError:
            logger.warning(f"[ПРАВА] Право «{code}» більше не існує в коді")
    return list(ordered_permissions(decoded))


def _ordered_codes(codes: set[str]) -> list[str]:
    """Deterministic storage order: known rights first in enum order, then
    whatever unknown strings were already there, untouched — rewriting an
    array must not silently launder a code some other release still reads."""
    known = [p.value for p in ordered_permissions(_known(sorted(codes)))]
    unknown = sorted(codes - set(known))
    return known + unknown


def _locked_for(worker: Worker) -> tuple[Permission, ...]:
    """The rights this person may not be stripped of, whoever asks.

    The wearer of the break-glass bundle and the first «Творець» keep the
    repair pair for the same reason the bundle itself does in role_service:
    an emergency account that cannot reach «Системні ролі» cannot put any of
    this back.
    """
    if worker.id == FIRST_CREATOR_ID or worker.system_role == PROTECTED_ROLE_CODE:
        return PROTECTED_PERMISSIONS
    return ()


def _same_rights(current_code: str | None, target_code: str) -> bool:
    """Would this bundle move change anything a guard or a cookie cares about?

    Permission set, rank, session length and the management flag — the four
    things a bundle decides about its wearer. Compared through the registry
    (post codes floor to «Працівник» there), so on the fallback map two post
    clones read as equals, which is exactly the honest answer: neither can
    grant what the snapshot cannot see.
    """
    current, target = get_role(current_code), get_role(target_code)
    if current is None or target is None:
        return False
    return (
        current.permissions == target.permissions
        and current.rank == target.rank
        and current.long_session == target.long_session
        and current.is_management == target.is_management
    )


async def _load_worker(db: AsyncSession, worker_id: int) -> Worker:
    worker = (await db.execute(select(Worker).where(Worker.id == worker_id))).scalar_one_or_none()
    if worker is None:
        raise NotFoundError("Співробітника не знайдено")
    return worker


async def worker_rights_payload(db: AsyncSession, worker_id: int, viewer: Worker) -> dict:
    """The dossier's «Права» tab: base, deviations, and what this viewer may touch.

    Readable for anyone holding ASSIGN_ROLES — the greying-out is data
    (`editable`, `refusal`, `locked`, `viewer_permissions`), so the panel can
    disable a checkbox instead of letting the save come back 403.
    """
    worker = await _load_worker(db, worker_id)

    role = get_role(worker.system_role)
    base = list(role.permissions) if role else []
    granted = _known(worker.granted_permissions)
    revoked = _known(worker.revoked_permissions)
    locked = _locked_for(worker)

    refusal: str | None = None
    if worker.id == viewer.id:
        refusal = "Власні права може змінити лише інший керівник"
    elif not can_manage(viewer, worker):
        refusal = "Недостатньо прав: не можна редагувати права рівного або вищого за посадою"

    return {
        "worker_id": worker.id,
        "full_name": worker.full_name,
        "role_label": role_label(worker.system_role),
        # Whether this person signs in with a password — the dossier decides
        # from THIS payload whether to draw the password tools, because post
        # bundles are filtered out of GET /admin/roles and the panel cannot
        # look the flag up there.
        "long_session": bool(role.long_session) if role else False,
        # Whether this person still has a password at all, and until when they
        # may set one. The dossier draws «Відкрити вікно для пароля» from these
        # two: the button is pointless for somebody who has a password, and
        # misleading if it does not say that an hour is already running.
        "has_password": bool(worker.password_hash or worker.pin_code),
        "first_password_open_until": (
            worker.first_password_open_until.isoformat()
            if worker.first_password_open_until
            else None
        ),
        # Whether that hour is still running — decided here, not by comparing
        # the date in the browser. The same reason a device row carries
        # `is_live` beside its dates: the server is the one holding the clock,
        # and a dossier tab left open since the morning would otherwise go on
        # offering an hour that shut before lunch. The date beside it is for
        # the sentence «до 14:35», nothing else.
        "first_password_open": (
            worker.first_password_open_until is not None
            and as_aware(worker.first_password_open_until) > now_kyiv()
        ),
        "base": [p.value for p in base],
        "granted": [p.value for p in granted],
        "revoked": [p.value for p in revoked],
        "effective": [p.value for p in permissions_for(worker)],
        "locked": [p.value for p in locked],
        "editable": refusal is None,
        "refusal": refusal,
        "all_permissions": [
            {"code": p.value, "label": PERMISSION_LABELS.get(p, p.value)} for p in Permission
        ],
        "viewer_permissions": [p.value for p in permissions_for(viewer)],
    }


async def set_worker_permission(
    db: AsyncSession,
    worker_id: int,
    permission_code: str,
    enabled: bool,
    current_user: Worker,
) -> dict:
    """One checkbox of one person's rights — the dossier's only write.

    A single cell rather than the whole list, deliberately: two open panels
    saving whole lists would silently undo each other, and the journal should
    say which right changed, not «список змінився».

    Shrinking the effective set bumps `token_version` and ends the person's
    sessions — a right taken away at 16:00 that keeps working until the cookie
    expires is not taken away. A pure grant ends nothing.
    """
    try:
        permission = Permission(permission_code)
    except ValueError:
        raise ValidationError(f"Невідоме право: {permission_code}")

    worker = await _load_worker(db, worker_id)

    # The same order as update_worker_role: the self rule first, then the
    # ladder. Your own rights are the one thing the ladder must never answer
    # «так» about — the road from there is a solderer's account granting
    # itself the panel one checkbox at a time.
    if worker.id == current_user.id:
        raise ForbiddenError("Власні права може змінити лише інший керівник")
    assert_can_manage(current_user, worker)

    label = PERMISSION_LABELS.get(permission, permission.value)
    if enabled and permission not in permissions_for(current_user):
        raise ForbiddenError(f"Не можна видати право, якого немає у вас: {label}")
    if not enabled and permission in _locked_for(worker):
        raise ForbiddenError(f"«Директор» — аварійний доступ, це право незнімне: {label}")

    effective_before = set(permissions_for(worker))
    role = get_role(worker.system_role)
    base = set(role.permissions) if role else set()
    granted = set(worker.granted_permissions or [])
    revoked = set(worker.revoked_permissions or [])

    if enabled:
        revoked.discard(permission.value)
        if permission in base:
            # Back to the base state, not «granted on top of it»: a row in
            # `granted` that the bundle already covers would badge the person
            # «змінено вручну» over nothing.
            granted.discard(permission.value)
        else:
            granted.add(permission.value)
    else:
        granted.discard(permission.value)
        if permission in base:
            revoked.add(permission.value)
        else:
            revoked.discard(permission.value)

    # Assigned, never mutated: ARRAY change detection watches the attribute.
    worker.granted_permissions = _ordered_codes(granted)
    worker.revoked_permissions = _ordered_codes(revoked)

    effective_after = set(permissions_for(worker))
    if effective_after == effective_before and (permission in effective_before) == enabled:
        # Already in the asked-for state — a double click, or a second panel
        # that got there first. Nothing to journal and nobody to log out.
        return {"changed": False, "sessions_ended": 0}

    ended = 0
    if effective_before - effective_after:
        worker.token_version = (worker.token_version or 0) + 1
        ended = await revoke_others(db, worker.id, None, "Змінено набір прав")

    verb = "Надано" if enabled else "Знято"
    decided = f"{verb} право «{label}»: {worker.full_name} (окремо від посади)"
    db.add(
        AdminActionLog(
            admin_name=current_user.full_name,
            action_type="Доступ",
            description=decided,
        )
    )
    worker_journal.record(
        db,
        worker_id=worker.id,
        actor_name=current_user.full_name,
        action_type="rights",
        details=decided,
    )
    await db.commit()

    logger.info(
        "[ПРАВА] %s: %s «%s» — %s",
        worker.full_name,
        "надано" if enabled else "знято",
        permission.value,
        current_user.full_name,
    )
    return {
        "changed": True,
        "sessions_ended": ended,
        "granted": worker.granted_permissions,
        "revoked": worker.revoked_permissions,
        "effective": [p.value for p in permissions_for(worker)],
    }


async def apply_post_rights(
    db: AsyncSession,
    worker: Worker,
    *,
    new_spec: str | None,
    old_spec_label: str,
    new_spec_label: str,
    actor: Worker | None,
    keep_session: str | None = None,
) -> dict | None:
    """A post change resets the rights to the new post's base. No commit.

    The owner's decision (29.08.2026): manual deviations do not survive a
    move — «сбрасываются на базовые». So this repoints `system_role` to the
    new post's bundle, wipes both arrays, and ends the person's sessions,
    exactly as an ordinary role change would.

    `new_spec` comes as a parameter rather than being read off the row so
    the caller can run this — guards first — BEFORE writing anything to the
    worker, `specialization` included: a refusal here must abort the whole
    save with the row untouched, not count on a session rollback to unwind
    half-written edits.

    `actor is None` is the nightly promotion pass: its choices were already
    filtered through `promotion_refusal`, which refuses any post whose base
    outranks «Працівник», so there is no rank to check and nobody to check it
    against. Every human path runs the same three guards as
    `update_worker_role`, in the same order.

    Returns a summary for the route's answer, or None when the move lands on
    the bundle already worn with nothing personal to wipe.
    """
    target = await default_role_for_specialization(db, new_spec)
    overrides = len(worker.granted_permissions or []) + len(worker.revoked_permissions or [])
    if target == worker.system_role and not overrides:
        return None

    if not overrides and _same_rights(worker.system_role, target):
        # Solderer to welder: two worker-clone bundles, nothing personal to
        # wipe. The reset the owner asked for is a no-op here, and honouring
        # it loudly would log the person off the tablet mid-shift over a
        # renamed post. The pointer still moves — the same silent repoint
        # the D1 migration performed — but no guard, no bump, no journal:
        # nobody's access changed, so there is nothing to refuse or record.
        worker.system_role = target
        return None

    if actor is not None:
        refusal = self_role_change_refusal(actor, worker, target)
        if refusal:
            raise ForbiddenError(refusal)
        assert_can_manage(actor, worker)
        # `target` is a role CODE here, not a person — the worker is `worker`.
        # The three-argument form is (actor, subject, role); getting it wrong
        # would pass a string where a Worker is read and blow up only on the
        # one branch that reads it.
        refusal = role_grant_refusal(actor, worker, target)
        if refusal:
            raise ForbiddenError(refusal)

    old_role = worker.system_role
    worker.system_role = target
    worker.granted_permissions = []
    worker.revoked_permissions = []
    worker.token_version = (worker.token_version or 0) + 1
    # A post that signs in with a password leaves the person without one, the
    # same as an ordinary promotion does — so it opens the same hour. Written
    # through the caller's transaction like everything else here, which is what
    # makes it right: `update_worker_profile` still has four guards to run
    # after this returns, and a save it refuses rolls the stamp back with the
    # rest of the row rather than leaving a window standing open on a card
    # nobody saved.
    # Read from the table, not from `get_role`, and deliberately: the bundle's
    # CODE came out of the database three lines up, so its flag has to come
    # from the same place or the two can disagree. The registry is a cache — a
    # post created in this same request is not in it yet, and after a database
    # blip it falls back to BUILTIN_ROLES, which holds no post bundles at all.
    # Either way `get_role` would answer None here and the stamp would silently
    # not happen, which is a manager who cannot get into the account they were
    # just given.
    target_long_session = (
        await db.execute(select(Role.long_session).where(Role.code == target))
    ).scalar_one_or_none()
    if target_long_session:
        open_first_password_window(worker)
    else:
        # The mirror of `update_worker_role`: a move onto a QR-only post takes
        # the password door away, and an hour left standing on the row would be
        # about a screen this person can no longer reach.
        worker.first_password_open_until = None
    is_self = actor is not None and worker.id == actor.id
    await revoke_others(db, worker.id, keep_session if is_self else None, "Змінено посаду")
    if not is_self:
        worker.role_notice_from = old_role
        worker.role_notice_at = now_kyiv()

    actor_name = actor.full_name if actor is not None else "Система"
    wiped = f" (знято {overrides} особистих змін)" if overrides else ""
    reset = (
        f"Змінено посаду '{worker.full_name}': {old_spec_label} → {new_spec_label} — "
        f"права скинуто до базових посади{wiped}"
    )
    db.add(
        AdminActionLog(
            admin_name=actor_name,
            action_type="Ролі",
            description=reset,
        )
    )
    # A second line beside the caller's own «Профіль»/«Посади» one, and not a
    # duplicate of it: the post moved AND the person's rights were wiped back
    # to a base, which is the half somebody reads this tab to find.
    worker_journal.record(
        db,
        worker_id=worker.id,
        actor_name=actor_name,
        action_type="rights",
        details=reset,
    )
    logger.info(
        "[ПРАВА] %s: пост-набір %s -> %s (%s)",
        worker.full_name,
        old_role,
        target,
        actor_name,
    )
    return {
        "old_role": old_role,
        "new_role": target,
        "new_role_label": role_label(target),
        "removed_overrides": overrides,
    }


async def seed_post_bundle(
    db: AsyncSession, spec: Specialization, source_code: str = DEFAULT_ROLE_CODE
) -> str:
    """Create the post's own bundle as a clone of `source_code`. No commit.

    New posts clone «Працівник» (rank 0): MANAGE_POSTS on its own must not
    assemble authority, and whoever holds MANAGE_SYSTEM raises the bundle
    afterwards from «Права посади». The caller must have flushed `spec` —
    the bundle's code is named after its id.
    """
    source = get_role(source_code) or BUILTIN_ROLES[DEFAULT_ROLE_CODE]
    code = post_role_code(spec.id)
    db.add(
        Role(
            code=code,
            # The post's own name — what every screen shows for the bundle.
            # The row's label first: for a post created THIS request the spec
            # registry has not refreshed yet, and `post_label` would fall back
            # to the bare slug — the column read out loud on the login answer,
            # in «Права доступу» and in the Telegram notice about a changed
            # post would then say `stazher_pakuvalnyk`.
            label_uk=(spec.label_uk or post_label(spec.code))[:60],
            rank=source.rank,
            # Parked far below the builtins: the list in «Системні ролі»
            # filters these rows out anyway, and 900+ keeps any raw read of
            # the table sorting them last rather than above «Директор».
            display_order=900 + (spec.display_order or 0),
            is_builtin=False,
            is_management=source.is_management,
            long_session=source.long_session,
            is_post_base=True,
        )
    )
    for permission in source.permissions:
        db.add(RolePermission(role_code=code, permission_code=permission.value))
    spec.default_role_code = code
    return code


async def post_rights_payload(db: AsyncSession, spec_id: int, viewer: Worker) -> dict:
    """«Права посади» for one post: its bundle, read fresh from the tables.

    From the database and not the registry cache, like list_roles: this is
    the screen somebody edits, and it must show what was just saved.
    """
    spec = (
        await db.execute(select(Specialization).where(Specialization.id == spec_id))
    ).scalar_one_or_none()
    if spec is None:
        raise NotFoundError("Посаду не знайдено")

    row = (
        await db.execute(select(Role).where(Role.code == spec.default_role_code))
    ).scalar_one_or_none()
    if row is None:
        raise NotFoundError("Набір прав посади не знайдено")

    permission_codes = (
        (
            await db.execute(
                select(RolePermission.permission_code).where(RolePermission.role_code == row.code)
            )
        )
        .scalars()
        .all()
    )
    holders = (
        await db.execute(select(func.count(Worker.id)).where(Worker.system_role == row.code))
    ).scalar_one()

    return {
        "spec_id": spec.id,
        "spec_code": spec.code,
        "role_code": row.code,
        "rank": row.rank,
        "is_management": bool(row.is_management),
        "long_session": bool(row.long_session),
        "holders": int(holders or 0),
        "permissions": [p.value for p in _known(list(permission_codes))],
        "all_permissions": [
            {"code": p.value, "label": PERMISSION_LABELS.get(p, p.value)} for p in Permission
        ],
        "viewer_permissions": [p.value for p in permissions_for(viewer)],
    }


class PostRightsDraft(Protocol):
    """What the «Права посади» payload may change. No label on purpose —
    the bundle's name IS the post's name."""

    rank: int | None
    permissions: list[str] | None
    is_management: bool | None
    long_session: bool | None


class _PostRightsDraft:
    """RoleEditDraft with the identity pinned: the bundle's name is the post's
    name and stays that way whatever the payload says."""

    label: str | None = None

    def __init__(self, data: PostRightsDraft) -> None:
        self.rank = data.rank
        self.permissions = data.permissions
        self.is_management = data.is_management
        self.long_session = data.long_session


async def update_post_rights(
    db: AsyncSession,
    spec_id: int,
    data: PostRightsDraft,
    current_user: Worker,
    keep_session: str | None = None,
) -> dict:
    """«Права посади»: edit the post's own bundle.

    Delegates to role_service.update_role wholesale — the five guards, the
    protected floor, the holder session bump and the journal line are the
    same rules whichever screen the bundle is edited from. What this wrapper
    adds is the addressing (post → its bundle) and the refusal to edit
    anything that is NOT a post bundle through the post's door.
    """
    spec = (
        await db.execute(select(Specialization).where(Specialization.id == spec_id))
    ).scalar_one_or_none()
    if spec is None:
        raise NotFoundError("Посаду не знайдено")
    row = (
        await db.execute(select(Role).where(Role.code == spec.default_role_code))
    ).scalar_one_or_none()
    if row is None or not row.is_post_base:
        # Reachable only if the database was edited around the application —
        # the migration and create_specialization both seed the bundle.
        raise NotFoundError("У цієї посади немає власного набору прав")

    return await update_role(
        db,
        row.code,
        _PostRightsDraft(data),
        current_user,
        keep_session=keep_session,
        allow_post_base=True,
    )
