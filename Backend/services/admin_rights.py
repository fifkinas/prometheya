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
- since «К-N6» (owner, 11.09.2026) the reset is the DEFAULT of a choice
  rather than the only answer: the panel names every exception that would
  go, and «Залишити персональні винятки» repoints the bundle with the two
  arrays untouched (`keep_overrides`). The wipe without a post change —
  «Повернути права посади» — is `apply_post_base`.

The rank ladder is untouched on purpose: a personal checkbox never moves
`roles.rank`, so a solderer handed the control panel is still rank 0 and may
still edit nobody's card.
"""

from collections.abc import Iterable
from typing import NamedTuple, Protocol

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from core.errors import ForbiddenError, NotFoundError, ValidationError
from core.logger import logger
from core.permissions import (
    CARD_FLAGS,
    PERMISSION_CONDITIONS,
    PERMISSION_GROUPS,
    PERMISSION_LABELS,
    PERMISSION_REQUIRES,
    PERMISSION_REQUIRES_FOR,
    Permission,
    ordered_permissions,
)
from core.role_registry import (
    BUILTIN_ROLES,
    DEFAULT_ROLE_CODE,
    EXTERNAL_ONLY_PERMISSIONS,
    EXTERNAL_ONLY_REFUSAL,
    PROGRAMMER_ONLY_PERMISSIONS,
    SUPERVISOR_RANK,
    get_role,
    panel_sections_for_role,
    post_role_code,
    role_label,
    role_rank,
)
from core.schemas import post_label
from core.security import held_back_by_hard_pairs, permissions_for
from core.sessions import revoke_others, revoke_table_sessions
from core.spec_registry import ensure_specs_fresh
from core.stealth import is_unknown_to
from core.timeutils import as_aware, now_kyiv
from database.models import AdminActionLog, Role, RolePermission, Specialization, Worker
from services import sign_in_standing, telegram_binding, worker_journal
from services.admin_authority import (
    PLAIN_RIGHTS,
    assert_can_manage,
    assert_may_change_post,
    can_manage,
    grantable_rights,
    post_grant_refusal,
    refresh_post_facts,
    role_grant_refusal,
    self_role_change_refusal,
    ungrantable_sentence,
    wears_programmer,
    who_gives_post,
)

# From admin_roles and not the other way round: that module owns the credential
# — «what they hold the key with» — and a post change is one of the four events
# that leaves somebody without one. It imports nothing from here, so the arrow
# only ever points one way.
from services.admin_roles import FirstPasswordHour, move_facts, promotion_hour
from services.role_service import (
    KEEP_SECTIONS,
    PROTECTED_PERMISSIONS,
    PROTECTED_ROLE_CODE,
    TOP_TIER_ONLY_PERMISSIONS,
    PanelSectionsEdit,
    default_role_for_specialization,
    update_role,
)
from services.self_attendance import follow_post_default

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


def _unknown(codes: list[str] | None) -> list[str]:
    """`_known`'s leftovers: stored codes this release has no right for.

    The panel needs them by name («К-N6»): `granted`/`revoked` below carry the
    known codes only, because that is what the matrix draws its badges from,
    but a wipe takes a retired code away just as surely and `_override_count`
    counts it. A dialog that named only the known ones would promise to remove
    two things and be told by the journal that it removed three.
    """
    leftovers = []
    for code in codes or []:
        try:
            Permission(code)
        except ValueError:
            leftovers.append(code)
    return leftovers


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


def top_tier_refusal(label: str) -> str:
    """The sentence a grant of a rank-5 key below rank 5 is refused with.

    One sentence for the refusal and for the greyed row of the «Права» tab
    («Ч-2»), so the reason drawn before the click is the reason the server
    would give after it.
    """
    return (
        f"«{label}» - ключ обслуговування: його тримає лише людина з набором прав рівня "
        f"{SUPERVISOR_RANK} і вище. Спершу переведіть її на «Керівник зміни», «Директор» "
        "або «Програміст»."
    )


PROGRAMMER_ONLY_REASON = "Це право тримає лише «Програміст»; іншим його не видають."


def permission_catalog() -> dict:
    """Every right with where the «Права» tab draws it, and the groups.

    «Ч-2» / «Ч-3»: the server owns the grouping and the prerequisites, so the
    three screens that draw the matrix (a person's card, a bundle in
    «Системні ролі», a post's «Права посади») cannot each keep a list that
    drifts.
    `all_permissions` is in group order, each row naming its `group`, its
    `order`, what it `requires`, a partial requirement's part
    (`requires_partial`), the post condition in words (`condition_uk`), the
    rank floor (`min_rank`) and whether only «Програміст» holds it.
    """
    rows: list[dict] = []
    for group in PERMISSION_GROUPS:
        for permission in group.members:
            requires = PERMISSION_REQUIRES.get(permission, ())
            rows.append(
                {
                    "code": permission.value,
                    "label": PERMISSION_LABELS.get(permission, permission.value),
                    "group": group.code,
                    "order": len(rows),
                    "requires": [r.value for r in requires],
                    "requires_partial": {
                        r.value: PERMISSION_REQUIRES_FOR[(permission, r)]
                        for r in requires
                        if (permission, r) in PERMISSION_REQUIRES_FOR
                    },
                    "condition_uk": PERMISSION_CONDITIONS.get(permission),
                    "min_rank": (
                        SUPERVISOR_RANK if permission in TOP_TIER_ONLY_PERMISSIONS else None
                    ),
                    "programmer_only": permission in PROGRAMMER_ONLY_PERMISSIONS,
                    # «ЗВ-4»: saved on an outside partner's bundle only; the
                    # editors grey it everywhere else with `external_only_refusal`.
                    "external_only": permission in EXTERNAL_ONLY_PERMISSIONS,
                }
            )
    groups = [
        {
            "code": group.code,
            "label": group.label_uk,
            "description": group.opens_uk,
            "flags": [
                {"code": code, "label": CARD_FLAGS[code][0], "condition_uk": CARD_FLAGS[code][1]}
                for code in group.flags
            ],
            "notes": [{"label": label, "description": text} for label, text in group.notes],
        }
        for group in PERMISSION_GROUPS
    ]
    return {
        "all_permissions": rows,
        "permission_groups": groups,
        "external_only_refusal": EXTERNAL_ONLY_REFUSAL,
    }


def _person_blocks(worker: Worker) -> dict[str, str]:
    """The grants this person's card refuses whoever asks, with the reason.

    A rank-5 key on somebody below rank 5 is refused by `set_worker_permission`;
    a programmer's right on anybody but a programmer is a key nobody else
    holds. A right already held is left out: taking it away stays open, the
    asymmetry that lets a key come off without moving the person first.
    """
    held = set(permissions_for(worker))
    blocked: dict[str, str] = {}
    if role_rank(worker.system_role) < SUPERVISOR_RANK:
        for permission in TOP_TIER_ONLY_PERMISSIONS:
            if permission not in held:
                blocked[permission.value] = top_tier_refusal(
                    PERMISSION_LABELS.get(permission, permission.value)
                )
    if not wears_programmer(worker):
        for permission in PROGRAMMER_ONLY_PERMISSIONS:
            if permission not in held:
                blocked[permission.value] = PROGRAMMER_ONLY_REASON
    # «ЗВ-4»: never a person's deviation -- on a staff card it would open
    # nothing, on the partner's card it comes with his bundle.
    for permission in EXTERNAL_ONLY_PERMISSIONS:
        if permission not in held:
            blocked[permission.value] = EXTERNAL_ONLY_REFUSAL
    return blocked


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


def _base_permissions(code: str) -> set[Permission]:
    """What a bundle alone grants, or nothing when the snapshot cannot name it.

    A registry miss answers «grants nothing», which makes the caller below
    over-warn about sessions rather than under-warn — the safe way round for a
    sentence that promises somebody will not be logged off.
    """
    role = get_role(code)
    return set(role.permissions) if role else set()


def _override_count(worker: Worker) -> int:
    """How many personal deviations the row carries, known codes or not.

    Raw arrays on purpose: a wipe removes a code some release dropped just as
    surely as a live one, so the count a journal line reports has to include it.
    """
    return len(worker.granted_permissions or []) + len(worker.revoked_permissions or [])


class PostBasePlan(NamedTuple):
    """What «Повернути права посади» would do to this row, worked out once.

    The dossier draws the button and both of its sentences from this, and
    `apply_post_base` acts on it — one set of predicates, so the question a
    director is asked and the act that follows cannot drift apart. That is the
    «К-N8» review's lesson (11.09.2026): the flag said «there is something to
    give back» while the panel's copy described the two arrays and nothing
    else, so for the one person the button was built for — whose deviation IS
    the bundle — every word on the screen was about somebody else.
    """

    target: str
    """The post's own base bundle: where the press lands."""

    overrides: int
    """Personal deviations that would go, retired codes counted (`_override_count`)."""

    moves_bundle: bool
    """`system_role` would be repointed."""

    quiet: bool
    """…and the rights, rank, session length and management flag are the same
    on both sides, so nobody's access moves with it."""

    ends_sessions: bool
    """The person would be logged out of everything - only when the press takes
    something away: a right, the rank, the password login («Х-4»)."""

    losing: tuple[Permission, ...]
    """Every right held today that the target base lacks, in matrix order -
    the bundle's own and the hand-granted ones alike («Л-0», 12.09.2026)."""

    loses_password_login: bool
    """The current bundle signs in with a password and the target does not, so
    the press ends the password login and leaves the person the QR («Л-0»)."""

    post_in_dictionary: bool
    """Whether `worker.specialization` has a row in «Довідник посад». Without
    one the target is «Працівник» by fallback, and the dialog has to say why
    - the foreman's case, since `c9d5e7f3a8b2` left `sub_admin` out."""

    @property
    def anything_to_give_back(self) -> bool:
        """`has_custom_rights`: whether this row differs from its post's base."""
        return self.overrides > 0 or self.moves_bundle


async def post_base_plan(db: AsyncSession, worker: Worker) -> PostBasePlan:
    """Read the row against its post's base. Decides, writes nothing.

    There are two ways to differ and the second is why this reads the database
    (the «К-N8» review): the two arrays, and the BUNDLE itself. A senior
    appointed before D1 wears `sub_admin` with no override on his row at all —
    the one case the button exists for — and a flag that counted only the
    arrays hid it from exactly him. The census of 14.09.2026 found none left on
    the plant, which is why «c7e3a1d9b620» moves no senior: this button is the
    repair for one that turns up, and the dialog below is what it says first.

    «Л-0» (12.09.2026) made the plan carry what the press takes. The dialog
    used to name a move between two bundles and nothing else, and for a
    foreman on free-text `sub_admin` — a post with no dictionary row, so «the
    post's base» is «Працівник» by fallback — that read as «Бригадир» →
    «Бригадир» while meaning the plant, the roster tools, the export and the
    password login gone. So the row is read here rather than through
    `default_role_for_specialization`: the same fallback, plus the fact of
    whether the row exists, which is the sentence the dialog opens with.
    """
    default_code: str | None = None
    if worker.specialization:
        default_code = (
            await db.execute(
                select(Specialization.default_role_code).where(
                    Specialization.code == worker.specialization
                )
            )
        ).scalar_one_or_none()
    target = default_code or DEFAULT_ROLE_CODE
    overrides = _override_count(worker)
    moves = target != worker.system_role
    # Two clones of one bundle differ by name only. `_same_rights` is the same
    # test `apply_post_rights` makes before its silent repoint, and it is what
    # keeps a bundle's NAME from ending a shift's tablet session.
    quiet = not overrides and _same_rights(worker.system_role, target)
    # Emptying the arrays leaves the target's base standing, so what is taken
    # away is whatever was held on top of it — a hand-REVOKED right coming back
    # takes nothing, the same line `set_worker_permission` draws. A bundle move
    # ends them too when it lowers the rank or takes the password login away;
    # since «Х-4» (08.10.2026) one that only adds keeps them, the same rule
    # `admin_roles.move_facts` applies when the press lands.
    lost = set(permissions_for(worker)) - _base_permissions(target)
    # A registry miss on either side reads as «no password login» — the
    # over-warning direction, as in `_base_permissions`.
    current_role = get_role(worker.system_role)
    target_role = get_role(target)
    demotes = (
        current_role is None
        or target_role is None
        or target_role.rank < current_role.rank
        or (current_role.long_session and not target_role.long_session)
    )
    return PostBasePlan(
        target=target,
        overrides=overrides,
        moves_bundle=moves,
        quiet=quiet,
        ends_sessions=(moves and not quiet and demotes) or bool(lost),
        losing=ordered_permissions(lost),
        loses_password_login=bool(current_role and current_role.long_session)
        and not bool(target_role and target_role.long_session),
        post_in_dictionary=default_code is not None,
    )


async def has_custom_rights(db: AsyncSession, worker: Worker) -> bool:
    """Whether this person differs from their post's base at all.

    «К-N6»: the dossier offers «Повернути права посади» only when there is
    something to give back — the arrays, or a bundle that is not the post's
    own. A bundle that differs by name alone still counts, because the press
    does put it right; what the press does NOT do there is log anybody off,
    and the payload's `post_base` is what tells the panel so.
    """
    return (await post_base_plan(db, worker)).anything_to_give_back


async def _load_worker(db: AsyncSession, worker_id: int, viewer: Worker) -> Worker:
    """The person, or the refusal: a hidden card is nobody below the stealth gate («Ж-15c»)."""
    worker = (await db.execute(select(Worker).where(Worker.id == worker_id))).scalar_one_or_none()
    if worker is None or is_unknown_to(viewer, worker):
        raise NotFoundError("Співробітника не знайдено")
    return worker


async def worker_rights_payload(db: AsyncSession, worker_id: int, viewer: Worker) -> dict:
    """The dossier's «Права» tab: base, deviations, and what this viewer may touch.

    Readable for anyone holding ASSIGN_ROLES — the greying-out is data
    (`editable`, `refusal`, `locked`, `viewer_permissions`), so the panel can
    disable a checkbox instead of letting the save come back 403.
    """
    worker = await _load_worker(db, worker_id, viewer)

    role = get_role(worker.system_role)
    base = list(role.permissions) if role else []
    granted = _known(worker.granted_permissions)
    revoked = _known(worker.revoked_permissions)
    locked = _locked_for(worker)
    plan = await post_base_plan(db, worker)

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
        # The partner's bundle («У-1»). Since «СК-54» it no longer changes the
        # road to a password: the dossier draws one set of tools for both.
        "is_external": bool(role.is_external) if role else False,
        # Whether this person still has a password at all, and until when they
        # may set one. The dossier draws «Відкрити вікно для пароля» from these
        # two: the button is pointless for somebody who has a password, and
        # misleading if it does not say that an hour is already running.
        "has_password": bool(worker.password_hash or worker.pin_code),
        # Whether a chat is bound: the fact, never the chat id.
        "has_telegram": bool(worker.tg_chat_id),
        # «СК-53»: a chat a new password or a promotion took off the card still
        # has its say for seven days, and a bind from another chat waits on it.
        # The card draws «Відключити Telegram» on this too, the one repair when
        # that old phone is gone.
        "old_telegram_has_say": await telegram_binding.previous_chat(worker.id) is not None,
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
        # «БХ-2c»: rights the stored state switches on that a hard pair holds
        # back (`manage_pay_rates` beside a revoked `export_salary`). The row
        # is drawn on, with the hint saying what it waits for; `effective`
        # stays what acts.
        "not_acting": [p.value for p in held_back_by_hard_pairs(worker)],
        # The two arrays above are the KNOWN codes only — the matrix draws its
        # badges from them and cannot draw a right it has no row for — so the
        # leftovers travel beside them. Without these the dialog would name two
        # exceptions while the journal reported three, and the second answer
        # «Залишити персональні винятки» would not be offered at all to
        # somebody whose only exception is a retired code.
        "unknown_overrides": {
            "granted": _unknown(worker.granted_permissions),
            "revoked": _unknown(worker.revoked_permissions),
        },
        # Decided here and not by counting the two arrays in the browser: a
        # leftover unknown one is still something «Повернути права посади»
        # would remove, and a bundle that is not the post's own counts too.
        "has_custom_rights": plan.anything_to_give_back,
        # What that button would actually do, in the words the panel needs to
        # write its two sentences («К-N8» review, 11.09.2026). The browser
        # cannot work any of it out: it never sees the bundle CODES, and
        # whether a repoint ends sessions is a comparison of two bundles'
        # rights. Naming the move matters most for the very person the widened
        # flag is for, who has no marked checkbox to point at.
        "post_base": {
            "label": role_label(plan.target),
            "moves_bundle": plan.moves_bundle,
            "ends_sessions": plan.ends_sessions,
            # «Л-0»: what the press takes, named — every right the person holds
            # that the target base lacks, whether the password login goes with
            # it, and whether the post has a dictionary row at all. The last
            # one is why the first two can surprise: a foreman on free-text
            # `sub_admin` has no row, so his «post's base» is «Працівник», and
            # a dialog that only named the move read as «Бригадир» →
            # «Бригадир» while meaning eight rights and the password gone.
            "post_label": post_label(worker.specialization),
            "post_in_dictionary": plan.post_in_dictionary,
            "losing": [
                {"code": p.value, "label_uk": PERMISSION_LABELS.get(p, p.value)}
                for p in plan.losing
            ],
            "loses_password_login": plan.loses_password_login,
        },
        # The sections this person's bundle is narrowed to («Р-16»), or null.
        # The panel row names what the right would open for THIS person, and a
        # list of every section the rights allow would overstate it for a
        # bundle the director cut down.
        "panel_sections": panel_sections_for_role(worker.system_role),
        "locked": [p.value for p in locked],
        "editable": refusal is None,
        "refusal": refusal,
        # «Ч-2» / «Ч-3»: the rows in group order with their prerequisites,
        # and the groups the tab draws them under.
        **permission_catalog(),
        # The person's own step and the grants their card refuses, so the
        # rank-5 and programmer rows are grey with the server's reason before
        # the click rather than refused after it.
        "rank": role_rank(worker.system_role),
        "blocked": _person_blocks(worker),
        "viewer_permissions": [p.value for p in ordered_permissions(grantable_rights(viewer))],
        # «СК-52»: who can sign in and whose step is next, finished sentences
        # for this reader; None for an account that does not sign in by a password.
        "sign_in": await sign_in_standing.card(db, worker, viewer),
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

    worker = await _load_worker(db, worker_id, current_user)

    # The same order as update_worker_role: the self rule first, then the
    # ladder. Your own rights are the one thing the ladder must never answer
    # «так» about — the road from there is a solderer's account granting
    # itself the panel one checkbox at a time.
    if worker.id == current_user.id:
        raise ForbiddenError("Власні права може змінити лише інший керівник")
    assert_can_manage(current_user, worker)

    label = PERMISSION_LABELS.get(permission, permission.value)
    # «ЗВ-4»: an external-only right is never a person's deviation -- on a
    # staff card it would open nothing (`permissions_for` drops it), and on the
    # partner's card it belongs on his bundle, where the programmer ticks it.
    if enabled and permission in EXTERNAL_ONLY_PERMISSIONS:
        raise ValidationError(EXTERNAL_ONLY_REFUSAL)
    # `grantable_rights` and not the actor's own set: «Ж-16b»'s photo right is
    # given with the office key and never by a person who only holds it.
    if enabled and permission not in grantable_rights(current_user):
        raise ForbiddenError(ungrantable_sentence([permission]))
    if (
        enabled
        and permission in TOP_TIER_ONLY_PERMISSIONS
        and role_rank(worker.system_role) < SUPERVISOR_RANK
    ):
        # «К-N15b»: the bound `role_service` puts on a bundle, applied to the
        # person. Only the grant is guarded — a revocation stays open on
        # purpose, and that asymmetry is exactly what lets a director take the
        # key off somebody without first having to move them up the ladder.
        # The floor was rank 6 until «Х-2» (07.10.2026) put «Керівник зміни»
        # beside the director.
        raise ForbiddenError(top_tier_refusal(label))
    if not enabled and permission in _locked_for(worker):
        raise ForbiddenError(f"«Директор» - аварійний доступ, це право незнімне: {label}")

    effective_before = set(permissions_for(worker))
    role = get_role(worker.system_role)
    base = set(role.permissions) if role else set()
    granted = set(worker.granted_permissions or [])
    revoked = set(worker.revoked_permissions or [])

    # Nothing to do when the STORED switch already stands as asked: a double
    # click, or a second panel that got there first. Read from the stored
    # state and not from `effective`, because a right a hard pair holds back
    # («БХ-2c») is stored on and does not act: pressing it «on» found it in
    # the base, rewrote nothing, and journalled a grant over nothing.
    stored_before = (
        permission in base or permission.value in granted
    ) and permission.value not in revoked
    if stored_before == enabled:
        return {"changed": False, "sessions_ended": 0}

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
            subject_worker_id=worker.id,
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
        "[ПРАВА] %s: %s «%s» - %s",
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
        "not_acting": [p.value for p in held_back_by_hard_pairs(worker)],
    }


async def _land_on_bundle(
    db: AsyncSession,
    worker: Worker,
    target: str,
    *,
    actor: Worker | None,
    keep_session: str | None,
    reason: str,
    rights_before: Iterable[Permission],
) -> tuple[str, int, FirstPasswordHour | None]:
    """Move the person onto `target` the way a role change does. No commit.

    Split out of `apply_post_rights` for «К-N6», so a post change (either
    answer of the dialog) and «Повернути права посади» land on a bundle
    through one set of steps: the version bump, the first-password hour, the
    other sessions ended, the notice. Returns the bundle worn before, how
    many sessions ended, and the hour with its code a keeper's move opened
    («СК-54», `admin_roles.promotion_hour`), or None.

    `rights_before` is what the person held before the caller touched the two
    arrays — the wipe happens first, and the loss has to be measured against
    the morning, not against the wiped row.
    """
    old_role = worker.system_role
    # The bundle's facts read from the table, not from `get_role`, and
    # deliberately: the bundle's CODE came out of the database three lines up,
    # so its flags have to come from the same place or the two can disagree.
    # The registry is a cache — a post created in this same request is not in
    # it yet, and after a database blip it falls back to BUILTIN_ROLES, which
    # holds no post bundles at all. Either way `get_role` would answer None
    # here and the person would be handled as moving onto nothing, which is a
    # manager who cannot get into the account they were just given.
    facts = await move_facts(db, worker, old_role, target, rights_before)
    worker.system_role = target
    is_self = actor is not None and worker.id == actor.id
    ended = 0
    if facts.takes_away:
        # The rank, the password login or a right goes: every cookie minted
        # before dies on its next request, as it always did.
        worker.token_version = (worker.token_version or 0) + 1
        ended = await revoke_others(db, worker.id, keep_session if is_self else None, reason)
    elif facts.target_long_session:
        # «Х-4» (08.10.2026): a gain keeps the person's phone signed in — the
        # owner's «не выкидывать». A table session does not ride along: a
        # shared screen is never signed in as a password post.
        ended = await revoke_table_sessions(db, worker.id, reason)
    # The one road («СК-54», P-187.4): a keeper's move onto a password post
    # opens the hour with its code; anybody else's, and the nightly pass
    # (`actor is None`), open nothing. Written through the caller's
    # transaction like everything else here: `update_worker_profile` still has
    # guards to run after this returns, and a save it refuses rolls the stamp
    # back with the rest of the row. The code it minted then dies unread: it
    # has no hour to be typed in.
    if actor is not None:
        first_password = await promotion_hour(worker, facts, actor)
    else:
        first_password = None
        if not facts.target_long_session:
            worker.first_password_open_until = None
    if not is_self:
        worker.role_notice_from = old_role
        worker.role_notice_at = now_kyiv()
    return old_role, ended, first_password


async def apply_post_rights(
    db: AsyncSession,
    worker: Worker,
    *,
    new_spec: str | None,
    old_spec_label: str,
    new_spec_label: str,
    actor: Worker | None,
    keep_session: str | None = None,
    keep_overrides: bool = False,
    office_post_only: bool = False,
) -> dict | None:
    """A post change resets the rights to the new post's base. No commit.

    `office_post_only` («БХ-1») says the caller's request changes the post
    alone and touches an office post: the office key then opens this one act
    on a card the ladder keeps shut (`admin_authority.may_change_office_post`).

    The owner's decision (29.08.2026): manual deviations do not survive a
    move — «сбрасываются на базовые». So this repoints `system_role` to the
    new post's bundle, wipes both arrays, and — when that takes anything away
    — ends the person's sessions, exactly as an ordinary role change would.
    A move that only adds keeps them since 08.10.2026 («Х-4»).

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

    `keep_overrides` is the dialog's other answer since «К-N6» (the owner's
    question 11, 11.09.2026): the bundle is repointed exactly as above —
    guards, bump, sessions — but the two arrays stay, so the person lands on
    the new base plus the same personal deviations. The wipe stays the
    default, which is why the parameter defaults to False and the nightly
    pass never passes it.

    Returns a summary for the route's answer, or None when the move lands on
    the bundle already worn with nothing personal to wipe (or with the
    deviations kept).
    """
    target = await default_role_for_specialization(db, new_spec)
    # «Ж-13» (P-239): the one rule of who gives which post, asked before every
    # early return below -- a move between two bundles of equal rights skips
    # the other guards, and a post that is not plain must not slip through it.
    # The nightly pass (`actor is None`) holds no key: plain moves only.
    await refresh_post_facts(db)
    refusal = post_grant_refusal(actor, worker, new_post=new_spec, new_role=target)
    if refusal:
        raise ForbiddenError(refusal)
    overrides = _override_count(worker)
    if target == worker.system_role and (not overrides or keep_overrides):
        # Nothing to repoint, and either nothing to wipe or the answer was to
        # keep it: no rights event, whatever the post's name did.
        return None
    # Kept only when there is something to keep: with no deviations the two
    # answers are one act, and the journal should say the ordinary one.
    kept = keep_overrides and overrides > 0

    # A kept overlay over an equal base is the same no-op as an empty one:
    # the effective set does not move, so there is nothing to refuse or bump.
    if (not overrides or kept) and _same_rights(worker.system_role, target):
        # Solderer to welder: two worker-clone bundles, nothing personal to
        # wipe. The reset the owner asked for is a no-op here, and honouring
        # it loudly would log the person off the tablet mid-shift over a
        # renamed post. The pointer still moves — the same silent repoint
        # the D1 migration performed — but no guard, no bump, no journal:
        # nobody's access changed, so there is nothing to refuse or record.
        worker.system_role = target
        return None

    if actor is not None:
        # «БХ-1»: the office key's guards read the post dictionary snapshot.
        await ensure_specs_fresh(db)
        refusal = self_role_change_refusal(actor, worker, target)
        if refusal:
            raise ForbiddenError(refusal)
        assert_may_change_post(actor, worker, post_only=office_post_only)
        # `target` is a role CODE here, not a person — the worker is `worker`.
        # The three-argument form is (actor, subject, role); getting it wrong
        # would pass a string where a Worker is read and blow up only on the
        # one branch that reads it.
        refusal = role_grant_refusal(actor, worker, target)
        if refusal:
            raise ForbiddenError(refusal)

    # Read before the wipe: what the move takes away is measured against this.
    rights_before = set(permissions_for(worker))
    if not kept:
        worker.granted_permissions = []
        worker.revoked_permissions = []
    old_role, _ended, first_password = await _land_on_bundle(
        db,
        worker,
        target,
        actor=actor,
        keep_session=keep_session,
        reason="Змінено посаду",
        rights_before=rights_before,
    )

    actor_name = actor.full_name if actor is not None else "Система"
    if kept:
        # The owner's sentence for the per-person journal, word for word; the
        # plant-wide log adds who and where, because there it is one row among
        # everybody's.
        reset = f"Посада змінена: персональні винятки збережено ({overrides})"
        plant_line = f"{reset} - '{worker.full_name}': {old_spec_label} → {new_spec_label}"
    else:
        wiped = f", знято винятків: {overrides}" if overrides else ""
        reset = plant_line = (
            f"Змінено посаду '{worker.full_name}': {old_spec_label} → {new_spec_label} - "
            f"застосовано права посади{wiped}"
        )
    db.add(
        AdminActionLog(
            admin_name=actor_name,
            action_type="Ролі",
            description=plant_line,
            subject_worker_id=worker.id,
        )
    )
    # A second line beside the caller's own «Профіль»/«Посади» one, and not a
    # duplicate of it: the post moved AND the person's rights were wiped back
    # to a base (or deliberately not), which is the half somebody reads this
    # tab to find.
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
        "removed_overrides": 0 if kept else overrides,
        # How many deviations rode across the move — the panel says
        # «Посада змінена: персональні винятки збережено ({n})» from this.
        "kept_overrides": overrides if kept else 0,
        # «СК-54»: the hour and the code a keeper's promotion opened, shown
        # once on the card; None for anybody else's move.
        "first_password": first_password.as_payload() if first_password else None,
    }


async def apply_post_base(db: AsyncSession, worker_id: int, actor: Worker) -> dict:
    """«Повернути права посади»: the wipe, without a post change. Commits.

    «К-N6» (owner, 11.09.2026). Once «Залишити персональні винятки» exists,
    a person can carry deviations across a move, and the dossier needs a way
    to drop them later that is not «change the post to something else and
    back». This is that: the person is put on their CURRENT post's bundle and
    both arrays are emptied — the end state a post change's default answer
    reaches.

    ASSIGN_ROLES at the route and the ladder here, in the order
    `set_worker_permission` uses: your own rights never, then
    `assert_can_manage` on the person, then `role_grant_refusal` on the
    bundle. A pre-D1 row can still wear a named bundle while its post's own
    stands at or above the actor, and emptying two arrays must not become the
    road onto it.

    Sessions end only when something was taken away, and `post_base_plan`
    decides that for the panel's warning and for this act in one place. A
    moved bundle counts — it is a role change like any other — and so does a
    hand-granted right; dropping only hand-REVOKED rights gives back and ends
    nothing, the same line `set_worker_permission` draws.
    """
    worker = await _load_worker(db, worker_id, actor)
    if worker.id == actor.id:
        raise ForbiddenError("Власні права може змінити лише інший керівник")
    assert_can_manage(actor, worker)

    plan = await post_base_plan(db, worker)
    target = plan.target
    if not plan.anything_to_give_back:
        # `has_custom_rights` inverted, deliberately: the button is drawn on
        # that flag, so this is a double click or a second panel that got here
        # first — never somebody the dossier offered the button to in vain.
        # The switch is not part of that flag: the dossier shows its deviation
        # beside it («За посадою: …») and the card's own save moves it.
        return {"changed": False, "removed_overrides": 0, "sessions_ended": 0}

    # «Ж-13» (P-239): the post's base is a write of the person's bundle, so the
    # one rule is asked here too, before the quiet repoint below skips the rest.
    await refresh_post_facts(db)
    refusal = post_grant_refusal(actor, worker, new_post=worker.specialization, new_role=target)
    if refusal:
        raise ForbiddenError(refusal)

    if plan.quiet:
        # The sibling's branch, for the same reason (`apply_post_rights`): the
        # named bundle this row was appointed onto before D1 and the post's own
        # clone carry the same rights, rank, session length and management
        # flag, so the press changes nothing anybody can do. The pointer still
        # moves — the same silent repoint the D1 migration performed — but no
        # guard, no bump, no journal and nobody logged off: honouring it loudly
        # would end a tablet session mid-shift over a bundle's name.
        worker.system_role = target
        # «Ч-1»: the post's base includes where the self-mark switch starts.
        # Nobody's access moved, so the repoint stays silent — but a switch
        # that did move is a change somebody reads the card's journal for.
        quiet_note = follow_post_default(worker, worker.specialization)
        if quiet_note:
            quiet_line = f"Повернуто права посади '{worker.full_name}': {quiet_note}"
            db.add(
                AdminActionLog(
                    admin_name=actor.full_name,
                    action_type="Доступ",
                    description=quiet_line,
                    subject_worker_id=worker.id,
                )
            )
            worker_journal.record(
                db,
                worker_id=worker.id,
                actor_name=actor.full_name,
                action_type="rights",
                details=quiet_line,
            )
        await db.commit()
        return {
            "changed": True,
            "removed_overrides": 0,
            "sessions_ended": 0,
            "new_role_label": role_label(target),
            "effective": [p.value for p in permissions_for(worker)],
        }

    await ensure_specs_fresh(db)
    refusal = role_grant_refusal(actor, worker, target)
    if refusal:
        raise ForbiddenError(refusal)

    rights_before = set(permissions_for(worker))
    worker.granted_permissions = []
    worker.revoked_permissions = []
    # «Ч-1»: the post's base includes where the self-mark switch starts. After
    # the refusal above, so a refused press leaves the row untouched.
    self_mark_note = follow_post_default(worker, worker.specialization)
    ended = 0
    first_password = None
    if plan.moves_bundle:
        _old_role, ended, first_password = await _land_on_bundle(
            db,
            worker,
            target,
            actor=actor,
            keep_session=None,
            reason="Змінено набір прав",
            rights_before=rights_before,
        )
    elif plan.ends_sessions:
        worker.token_version = (worker.token_version or 0) + 1
        ended = await revoke_others(db, worker.id, None, "Змінено набір прав")

    post = post_label(worker.specialization) if worker.specialization else "Без посади"
    overrides = plan.overrides
    removed = f" - знято винятків: {overrides}" if overrides else ""
    self_mark = f"; {self_mark_note}" if self_mark_note else ""
    line = f"Повернуто права посади '{worker.full_name}' ({post}){removed}{self_mark}"
    db.add(
        AdminActionLog(
            admin_name=actor.full_name,
            action_type="Ролі" if plan.moves_bundle else "Доступ",
            description=line,
            subject_worker_id=worker.id,
        )
    )
    worker_journal.record(
        db,
        worker_id=worker.id,
        actor_name=actor.full_name,
        action_type="rights",
        details=line,
    )
    await db.commit()

    logger.info(
        "[ПРАВА] %s: права посади повернуто, знято винятків %d - %s",
        worker.full_name,
        overrides,
        actor.full_name,
    )
    return {
        "changed": True,
        "removed_overrides": overrides,
        "sessions_ended": ended,
        "new_role_label": role_label(target),
        "effective": [p.value for p in permissions_for(worker)],
        "first_password": first_password.as_payload() if first_password else None,
    }


async def seed_post_bundle(
    db: AsyncSession,
    spec: Specialization,
    source_code: str = DEFAULT_ROLE_CODE,
    permissions: Iterable[Permission] | None = None,
) -> str:
    """Create the post's own bundle as a clone of `source_code`. No commit.

    New posts clone «Працівник» (rank 0) unless the form named another source
    in «Права як у» («Р-20», 24.09.2026) — which `admin_posts._rights_source`
    has already bounded by the creator's own rank and rights. `permissions`
    replaces the source's list when the source is a PERSON: their effective
    set, overlays included, is what «як у цієї людини» means, while the rank,
    the two flags and the section list still come from the bundle they wear.
    The caller must have flushed `spec` — the bundle's code is named after its
    id.
    """
    source = get_role(source_code) or BUILTIN_ROLES[DEFAULT_ROLE_CODE]
    granted = tuple(source.permissions) if permissions is None else tuple(permissions)
    # «ЗВ-4»: the clone is never an outside partner's bundle (`is_external`
    # stays false), so «Права як у» the partner does not carry his floor read.
    granted = tuple(p for p in granted if p not in EXTERNAL_ONLY_PERMISSIONS)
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
            # What the source's panel draws comes with its rights («Р-16»);
            # NULL on «Працівник», which opens no panel at all.
            control_panel_sections=(
                None
                if source.control_panel_sections is None
                else list(source.control_panel_sections)
            ),
        )
    )
    for permission in granted:
        db.add(RolePermission(role_code=code, permission_code=permission.value))
    spec.default_role_code = code
    return code


async def post_rights_payload(db: AsyncSession, spec_id: int, viewer: Worker) -> dict:
    """«Права посади» for one post: its bundle, read fresh from the tables.

    From the database and not the registry cache, like list_roles: this is
    the screen somebody edits, and it must show what was just saved.

    The payload says whether this viewer may SAVE it, and refuses in a
    sentence if not («Л-2d», fix 1). Reading a post's rights is now
    `MANAGE_POSTS` and writing them is still `MANAGE_SYSTEM`, so for the first
    time the screen has a reader who is not a writer — and a read-only screen
    that looks editable is how somebody fills a form and meets a 403 at the end
    of it. The honest pattern is the one `worker_rights_payload` already uses
    for a person's own rights: the server says `editable`, the client greys the
    controls and prints the reason beside them.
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

    viewer_permissions = ordered_permissions(grantable_rights(viewer))
    editable = Permission.MANAGE_SYSTEM in viewer_permissions
    # Rule 10 («Ж-14», P-239): who may give the post, by the doors' own test,
    # read after the snapshot catches up with the tables this screen saves to.
    await refresh_post_facts(db)
    on_post = (
        await db.execute(
            select(func.count(Worker.id)).where(
                Worker.specialization == spec.code, Worker.archived_at.is_(None)
            )
        )
    ).scalar_one()

    return {
        "spec_id": spec.id,
        "spec_code": spec.code,
        "role_code": row.code,
        "rank": row.rank,
        "is_management": bool(row.is_management),
        "long_session": bool(row.long_session),
        # «ЗВ-4»: the partner's post -- where an external-only right may be ticked.
        "is_external": bool(row.is_external),
        "holders": int(holders or 0),
        "control_panel_sections": (
            None if row.control_panel_sections is None else list(row.control_panel_sections)
        ),
        "permissions": [p.value for p in _known(list(permission_codes))],
        **permission_catalog(),
        "viewer_permissions": [p.value for p in viewer_permissions],
        # Whether the PUT behind this screen would be accepted, and the
        # sentence to print instead of the save button when it would not.
        "editable": editable,
        "refusal": (
            None if editable else "Права посади змінює «Директор». Ви бачите їх лише для перегляду."
        ),
        # Rule 10: «Призначає кадровик» or «Призначають лише керівники: ...»,
        # the people on the post now (archived ones aside), and the plain
        # worker's ceiling, so the screen can say before a save that the post
        # is about to leave the HR manager's list.
        "appointed_by": who_gives_post(spec.code),
        "on_post": int(on_post or 0),
        "plain_rights": [p.value for p in ordered_permissions(PLAIN_RIGHTS)],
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
    panel_sections: PanelSectionsEdit = KEEP_SECTIONS,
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
        panel_sections=panel_sections,
    )
