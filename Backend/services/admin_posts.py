"""The dictionary of posts the director drag-orders («Довідник посад»).

The assignable list used to live in code, so adding a post for the plant meant
a deploy, and the update path validated nothing at all. Three rules make the
dictionary safe and they are all here: management role codes may never enter
it, retirement blocks NEW assignment and never touches holders (owner decision
D-5), and the drag-order it keeps is what every report ranks people by.
"""

import enum
import html
from dataclasses import dataclass
from typing import Final, Literal

from sqlalchemy import func, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select

from core.errors import ConflictError, ForbiddenError, NotFoundError, ValidationError
from core.permissions import PERMISSION_LABELS, Permission, ordered_permissions
from core.post_groups import MANAGEMENT_GROUP, OFFICE_GROUP, POST_GROUP_LABELS, group_label
from core.role_registry import (
    DEFAULT_ROLE_CODE,
    EXTERNAL_ONLY_PERMISSIONS,
    FULL_AUTHORITY_RANK,
    OFFICE_KEY_PERMISSIONS,
    SUPERVISOR_RANK,
    get_role,
    permissions_for_role,
    refresh_roles,
    role_rank,
)
from core.security import permissions_for
from core.spec_registry import refresh_specs, slugify_post_code
from core.stealth import is_unknown_to
from core.trainee_policy import TRAINEE_DAYS_MAX, TRAINEE_DAYS_MIN
from database.models import (
    AdminActionLog,
    PayRate,
    Role,
    Specialization,
    Worker,
)
from services import pay_rates
from services.admin_authority import (
    SIGN_IN_FIRST_REFUSAL,
    external_refusal,
    grantable_rights,
    office_reach,
    office_refusal,
    post_group_refusal,
    ungrantable_sentence,
)
from services.foreman_service import print_reach_of, reaches
from services.notification_prefs import filter_chats
from services.post_roles import post_trade, post_trades
from services.role_service import (
    TOP_TIER_ONLY_PERMISSIONS,
    workers_with_permission,
)

# Imported as a module, not by name: the autouse test fixture stubs
# `telegram_service.send_message`, and a `from … import send_message` here would
# bind the real function before the stub is installed — the suite would reach
# api.telegram.org with the factory's live bot token (invariant 26).
from services import telegram_service  # isort: skip


# The three bundle codes that `spec_order._MANAGEMENT_HEAD` pins and that have
# no dictionary row of their own. That map is one namespace holding both post
# codes and bundle codes — `spec_rank` reads the post first and falls back to
# the bundle, because a management account may carry its identity in either
# column — so a dictionary row created with one of these codes would inherit
# the pinned rank of the bundle it is spelled like, and «Бригадир» typed in as
# free text would sort among the real foremen. The assignable posts themselves
# live in the `specializations` table (owner decision D-5), seeded by
# c9d5e7f3a8b2. Mirrored in `Frontend/src/lib/roles.ts`, which uses it to say
# WHY such a post cannot be picked.
#
# This is NOT «every live bundle code», and it never was. `programmer` is both
# a bundle code and an ordinary dictionary post, pinned in that same head as a
# POST; `shift_lead`, `senior` and `worker` are live bundle codes nobody has
# ever needed to keep out of the dictionary. The rule is the pin, not the
# spelling: a code that is pinned as a bundle may not also arrive as a post,
# because the map would then have two answers for one key.
#
# 'shift_supervisor' and 'director' came OFF this list in «Ж-1b» (05.09.2026):
# they are neither bundle codes nor free text any more but ordinary dictionary
# rows with their own `post_{id}` bundles, pinned in the head as posts beside
# «Програміст» — which is how the plant's two top job titles finally became
# posts a director can edit. They were on the list because the application used
# to read management out of the post STRING; it does not any more
# (`role_service.is_management_worker`), so there is no back door for the name
# to open.
MANAGEMENT_SPECIALIZATIONS = ("sub_admin", "super_admin", "hr")

# «БХ-2c» (P-194.1, 11.12.2026): a post's rate link is a pay rule. Moving it
# reprices every unpaid day of everybody on the post, so the dictionary's own
# right (MANAGE_POSTS) no longer opens it alone: the actor's effective rights
# must hold MANAGE_PAY_RATES too. Appointing a person to a post on another
# rate is not this write and stays with the assign rights.
POST_RATE_REFUSAL = (
    "Ставку посади змінює лише той, хто має право «Ставки та правила оплати». "
    "Збережіть інші зміни без ставки або попросіть директора чи керівника зміни."
)


def assert_may_link_rate(actor: Worker) -> None:
    """Refuse a post's rate link to anybody without the pay rules («БХ-2c»)."""
    if Permission.MANAGE_PAY_RATES not in permissions_for(actor):
        raise ForbiddenError(POST_RATE_REFUSAL)


async def get_specializations(
    db: AsyncSession, include_retired: bool = False
) -> list[Specialization]:
    """The dictionary of posts in the director's drag-order (display_order)."""
    stmt = select(Specialization).order_by(Specialization.display_order, Specialization.id)
    if not include_retired:
        stmt = stmt.where(Specialization.is_retired.isnot(True))
    return list((await db.execute(stmt)).scalars().all())


def assert_registrable_bundle(actor: Worker, code: str, *, has_contact: bool) -> None:
    """May this registrar mint an account carrying this post's bundle?

    Two refusals, both about the account being created rather than the post:

    - a bundle **at or above the registrar's own rank** would let a foreman
      register somebody straight above himself — the ladder rule from
      `assert_can_manage`, applied at the door. Re-checked here rather than
      trusted from the dictionary, because REGISTER_WORKERS is held by people
      the post's own editor outranks.
    - a **long-session** bundle signs in with a password, and the login is
      found by phone or e-mail — an account with neither is an account nobody
      can ever sign into. This used to refuse such bundles as post defaults
      outright; since D1 the two senior posts carry their `senior` clones
      honestly, so the wall moved to the one place it was ever about: the
      registration form, which simply has to fill in a contact.
    """
    role = get_role(code)
    if role is None:
        raise ValidationError("Невідомий набір прав")
    # The partner's post is rank 0, so the ladder below waves every foreman
    # through; the key is asked first («У-1»).
    refusal = external_refusal(actor, code)
    if refusal:
        raise ForbiddenError(refusal)
    # «БХ-1»: an office post's bundle asks the office key -- the HR manager
    # registers everybody else. The key lifts nothing at the registrar's own
    # rank here: a person being registered cannot sign in yet, and M2-19-1
    # lets an equal grant land only on somebody who can. So an equal-rank
    # office post is two steps -- register onto a floor post, then the post on
    # the card once the person has signed in -- and the refusal says the first.
    refusal = office_refusal(actor, code)
    if refusal:
        raise ForbiddenError(refusal)
    if role.rank >= role_rank(actor.system_role):
        if office_reach(actor, code):
            raise ForbiddenError(SIGN_IN_FIRST_REFUSAL)
        raise ForbiddenError("Не можна зареєструвати людину з правами, рівними вашим або вищими")
    if role.long_session and not has_contact:
        raise ValidationError(
            f"Посада «{role.label_uk}» входить за паролем - вкажіть телефон або пошту"
        )


class _KeepGroup(enum.Enum):
    KEEP = "keep"


# «Не чіпати» for a post's group. None already means «no group», so an absent
# field needs a value of its own — the section list's three-way contract.
KEEP_GROUP: Final = _KeepGroup.KEEP
GroupEdit = str | None | Literal[_KeepGroup.KEEP]


def _clean_group(code: str | None) -> str | None:
    if code is None or code in POST_GROUP_LABELS:
        return code
    names = ", ".join(POST_GROUP_LABELS.values())
    raise ValidationError(f"Невідома група посади: {code}. Оберіть одну з: {names}")


@dataclass(frozen=True)
class _RightsSource:
    """Where a new post's rights are copied from («Права як у», «Р-20»)."""

    # Read out in the journal, the Telegram notice and every refusal.
    label: str
    # The bundle the rank, the two flags and the section list come from.
    role_code: str
    permissions: tuple[Permission, ...]


async def _rights_source(
    db: AsyncSession,
    actor: Worker,
    from_post: str | None,
    from_worker: int | None,
) -> _RightsSource | None:
    """The source a new post clones, bounded by the person creating it.

    Until «Р-20» a new post always started on «Працівник», and the reason is
    still the rule: MANAGE_POSTS on its own must not assemble authority. The
    copy keeps it by the two checks every other door that hands out rights
    already makes — the source stands no higher on the ladder than its creator
    (strictly below, unless the creator has full authority) and holds nothing
    the creator does not hold — plus the maintenance-key bound, so a post below
    rank 6 never carries one. «Працівник»'s own rights are the floor of that
    subset rule: every post created without a source receives them anyway, and
    the HR manager, who keeps the dictionary, does not hold `print_labels`
    herself — without the floor she could create a post «як у Працівник» and
    be refused one «як у Зварник» that grants the very same two rights.
    """
    if from_post is not None and from_worker is not None:
        raise ValidationError("Оберіть одне джерело прав - посаду або людину, не обидва")
    if from_post is None and from_worker is None:
        return None

    # The registry is refreshed on a 60 s timer and answers «Працівник» for a
    # post bundle it has not seen yet (`get_role`), so a copy read from it
    # could quietly be a copy of the floor. The copy is of the bundle as it
    # stands now; `seed_post_bundle` reads the same registry right after.
    await refresh_roles(db)

    if from_post is not None:
        spec = (
            await db.execute(select(Specialization).where(Specialization.code == from_post))
        ).scalar_one_or_none()
        role = get_role(spec.default_role_code) if spec and spec.default_role_code else None
        if spec is None or role is None:
            raise NotFoundError("Такої посади немає в довіднику - оновіть сторінку")
        source = _RightsSource(
            label=f"посади «{spec.label_uk}»",
            role_code=role.code,
            permissions=tuple(role.permissions),
        )
    else:
        person = (
            await db.execute(select(Worker).where(Worker.id == from_worker))
        ).scalar_one_or_none()
        role = get_role(person.system_role) if person is not None else None
        # A hidden person is nobody here before the rank test below, whose words name them.
        if (
            person is None
            or is_unknown_to(actor, person)
            or person.archived_at is not None
            or role is None
        ):
            raise NotFoundError("Цієї людини немає серед тих, хто працює - оновіть сторінку")
        source = _RightsSource(
            label=f"«{person.full_name}»",
            role_code=role.code,
            permissions=ordered_permissions(permissions_for(person)),
        )

    actor_rank = role_rank(actor.system_role)
    if role.rank > actor_rank or (role.rank == actor_rank and actor_rank < FULL_AUTHORITY_RANK):
        raise ForbiddenError(
            f"Права {source.label} стоять на рівні {role.rank} - не нижче за ваш. "
            "Оберіть інше джерело прав або попросіть того, хто стоїть вище."
        )
    # `grantable_rights`: a copied bundle gives its rights as surely as a tick
    # does, so «Ж-16b»'s photo right asks for the office key here too. The
    # partner's own read stays out as before: the clone never carries it.
    held = grantable_rights(actor) - set(EXTERNAL_ONLY_PERMISSIONS)
    held |= set(permissions_for_role(DEFAULT_ROLE_CODE))
    missing = [p for p in source.permissions if p not in held]
    if any(p in OFFICE_KEY_PERMISSIONS for p in missing):
        raise ForbiddenError(ungrantable_sentence(missing))
    if missing:
        names = ", ".join(PERMISSION_LABELS.get(p, p.value) for p in missing)
        raise ForbiddenError(
            f"У {source.label} є права, яких немає у вас: {names}. "
            "Оберіть інше джерело прав або попросіть того, хто їх має."
        )
    keys = [p for p in source.permissions if p in TOP_TIER_ONLY_PERMISSIONS]
    if keys and role.rank < SUPERVISOR_RANK:
        names = ", ".join(PERMISSION_LABELS.get(p, p.value) for p in keys)
        raise ForbiddenError(
            f"«{names}» - ключ обслуговування, і посада нижче рівня {SUPERVISOR_RANK} "
            "його не отримає. Оберіть інше джерело прав."
        )
    return source


async def create_specialization(
    db: AsyncSession,
    name: str,
    current_user: Worker,
    background_tasks=None,
    *,
    group_code: str | None = None,
    rights_from_post: str | None = None,
    rights_from_worker: int | None = None,
    pay_rate_id: int | None = None,
):
    """A new assignable post. The director types it in Ukrainian; that becomes
    `label_uk`, and the stored code is its transliterated slug — the database
    holds English identifiers only (owner rule 03.09.2026, f3b8d2c6a917).

    Since D1 every post owns its bundle, seeded here as a clone of
    «Працівник» (rank 0) — or, since «Р-20», of the source the form named in
    «Права як у»: another post, or a person, whose effective set is copied.
    MANAGE_POSTS on its own still must not assemble authority, so the source
    is bounded by its creator (`_rights_source`); whoever holds MANAGE_SYSTEM
    adjusts the copy afterwards from «Права посади».

    Whoever keeps the dictionary is told it changed. The owner, 21.08.2026:
    «когда бригадир добавит специальность hr, а не только в права доступа» —
    a post appearing out of nowhere is something the person who registers
    everybody onto posts has to find out about, and until now the only trace
    was a line in the audit log nobody opens hourly.

    `background_tasks` is optional so the service stays callable from a test
    or a script; without it the post is still created and nobody is told.
    """
    # Imported here rather than at module scope: admin_rights imports
    # role_service, which sits beside this module in admin_service's façade —
    # a top-level import would make the two service layers a cycle.
    from services.admin_rights import seed_post_bundle

    label = " ".join((name or "").split())
    if len(label) < 2:
        raise ValidationError("Вкажіть назву посади")
    group = _clean_group(group_code)
    # «Ж-13» rule 9: a post of «Керівництво» or «Інше» is the key's to create,
    # or MANAGE_POSTS alone would mint a post that the key gives.
    group_refusal = post_group_refusal(current_user, group)
    if group_refusal:
        raise ForbiddenError(group_refusal)
    # Resolved before anything is written: a refused source must leave no
    # half-made post behind.
    source = await _rights_source(db, current_user, rights_from_post, rights_from_worker)
    # «Щ»: the rate the form picked, or the plant's default one. «БХ-2c»: a
    # rate other than the default is a price written for everybody who will
    # wear the post, so it asks for the pay rules, before anything is written.
    settings = await pay_rates.payroll_settings(db)
    if pay_rate_id is not None and pay_rate_id != settings.default_pay_rate_id:
        assert_may_link_rate(current_user)
    rate = await pay_rates.assert_live_rate(
        db, pay_rate_id if pay_rate_id is not None else settings.default_pay_rate_id
    )

    slug = slugify_post_code(label)
    if not slug:
        # Only punctuation or symbols survive to here — nothing to identify
        # the post by.
        raise ValidationError("Назва посади має містити літери або цифри")
    if slug in MANAGEMENT_SPECIALIZATIONS:
        raise ValidationError("Керівні посади призначаються не через довідник")

    # The friendly refusal is about what the director SEES — the label. Slug
    # collisions from different spellings are resolved silently with a suffix
    # below; two posts reading identically is the thing to refuse.
    dup = await db.execute(
        select(Specialization).where(func.lower(Specialization.label_uk) == label.lower())
    )
    existing = dup.scalar_one_or_none()
    if existing:
        if existing.is_retired:
            raise ConflictError(
                f"Посада «{existing.label_uk}» вже існує, але виведена з ужитку - поверніть її"
            )
        raise ConflictError(f"Посада «{existing.label_uk}» вже існує")

    taken = set(
        (await db.execute(select(Specialization.code).where(Specialization.code.like(f"{slug}%"))))
        .scalars()
        .all()
    )
    if slug in taken:
        n = 2
        while f"{slug}_{n}" in taken:
            n += 1
        slug = f"{slug}_{n}"

    # New posts append to the end of the drag-order (owner decision). A race
    # between two directors can duplicate the position — harmless, id breaks
    # the tie and the next drag rewrites 1..N anyway.
    max_order = (
        await db.execute(select(func.coalesce(func.max(Specialization.display_order), 0)))
    ).scalar_one()
    spec = Specialization(
        code=slug,
        label_uk=label,
        display_order=max_order + 1,
        group_code=group,
        pay_rate_id=rate.id,
    )
    db.add(spec)
    # Flushed for its id: the bundle's code is `post_{id}`, so the row has to
    # exist before its bundle can be named after it.
    await db.flush()
    if source is None:
        await seed_post_bundle(db, spec)
        rights_text = "базові права як у «Працівник»"
    else:
        await seed_post_bundle(db, spec, source.role_code, source.permissions)
        rights_text = f"права як у {source.label}"
    db.add(
        AdminActionLog(
            admin_name=current_user.full_name,
            action_type="Посади",
            description=(
                f"Додано посаду «{label}» - {rights_text}; група: {group_label(group)}; "
                f"ставка: {rate.label_uk}"
            ),
        )
    )
    # A race between two directors lands on uq_specializations_code and the
    # central IntegrityError handler answers in Ukrainian (invariant 9).
    await db.commit()
    await db.refresh(spec)
    # The very next registration onto this post reads the registry, and the
    # registry must already know the bundle — and the label cache must know
    # the label, or the roster renders the slug until the next timer tick.
    await refresh_roles(db)
    await refresh_specs(db)

    if background_tasks is not None:
        # After the commit, never before: a notice about a post that failed to
        # save is worse than no notice. Everyone who keeps the dictionary,
        # except the person who just typed it in.
        keepers = await workers_with_permission(
            db, Permission.MANAGE_POSTS, exclude_id=current_user.id
        )
        chat_ids = await filter_chats(db, "post_added", keepers)
        if chat_ids:
            background_tasks.add_task(
                telegram_service.notify_chats,
                chat_ids,
                f"🗂 <b>Нова посада:</b> «{html.escape(label)}»\n"
                f"Додав: {html.escape(current_user.full_name)}\n"
                f"Права нових призначень: {html.escape(rights_text)}",
            )

    return spec


# «Р-16» as amended 25.09.2026: the owner's «управляющие смены, директоры».
RETIRE_REFUSAL = (
    "Вивести посаду з ужитку може керівник зміни або директор. "
    "Надішліть запит - вони отримають сповіщення."
)


def post_rank(spec: Specialization) -> int:
    """The rank of the bundle a post dresses its wearer in; 0 without one."""
    role = get_role(spec.default_role_code) if spec.default_role_code else None
    return role.rank if role is not None else 0


def may_edit_post(actor: Worker, spec: Specialization) -> bool:
    """Whether this person may change this post's flags at all.

    The predicate `_rights_source` bounds a new post by: strictly below the
    actor's own rank, level with it only at full authority. A group leader
    (rank 4) edits the posts of ranks 0–3 and never her own post, the HR
    manager's or management's -- the owner's «лише ті, до яких має доступ».
    """
    rank = post_rank(spec)
    actor_rank = role_rank(actor.system_role)
    return not (rank > actor_rank or (rank == actor_rank and actor_rank < FULL_AUTHORITY_RANK))


def may_retire_posts(actor: Worker) -> bool:
    """Rank 5 and above retire a post directly; everybody else asks."""
    return role_rank(actor.system_role) >= SUPERVISOR_RANK


def assert_post_below(actor: Worker, spec: Specialization) -> None:
    if not may_edit_post(actor, spec):
        raise ForbiddenError(
            f"Посада «{spec.label_uk}» стоїть на рівні {post_rank(spec)} - не нижче за ваш. "
            "Її змінює той, хто стоїть вище."
        )


async def update_specialization_flags(
    db: AsyncSession,
    spec_id: int,
    retired: bool | None,
    pay_rate_id: int | None,
    current_user: Worker,
    group: GroupEdit = KEEP_GROUP,
    group_default: bool | None = None,
    trainee_days: int | None = None,
):
    """Retire/restore a post, or move it to another rate. Never touches holders (D-5).

    `trainee_days` («Э-1») is the length of a trainee post's stage in marked
    days; refused on any other post, since nothing reads it there. A change
    moves everybody already on the post from the next read on -- nothing is
    stored per person to reset (owner rule B2).

    None means "leave unchanged" — the same partial-payload contract as the
    worker profile: an is_retired-only payload must not silently reset the
    rate, and vice versa. The rate link is live («Щ»): the post's unpaid days
    reprice, its paid ones are frozen on their receipt lines.

    The rights the post grants are no longer a field here: since D1 the post
    owns its bundle, edited in «Права посади» through role_service.update_role
    — which, unlike the old default swap, also revokes the sessions of
    everybody already wearing it.
    """
    res = await db.execute(select(Specialization).where(Specialization.id == spec_id))
    spec = res.scalar_one_or_none()
    if not spec:
        raise NotFoundError("Посаду не знайдено")

    # «Р-16» as amended 25.09.2026. The ladder first, for every edit: a post at
    # or above the actor's rank is not theirs to touch, whatever the field.
    # Then retirement, which below rank 5 is a request (`post_requests`).
    wants_edit = (
        retired is not None
        or pay_rate_id is not None
        or not isinstance(group, _KeepGroup)
        or group_default is not None
        or trainee_days is not None
    )
    if wants_edit:
        # The post's rank is its bundle's, read from the registry -- which
        # answers «Працівник» for a post bundle it has not refreshed yet, and
        # a stale 0 here would open «Директор» to a group leader.
        await refresh_roles(db)
        assert_post_below(current_user, spec)
    # «БХ-2c»: a moved rate asks for the pay rules, here, before any write of
    # this call, so a refused payload saves nothing of what it carried (not
    # the retirement, not the group). A null or equal id is «unchanged».
    if pay_rate_id is not None and spec.pay_rate_id != pay_rate_id:
        assert_may_link_rate(current_user)
    if (
        retired is not None
        and bool(spec.is_retired) != retired
        and not may_retire_posts(current_user)
    ):
        raise ForbiddenError(RETIRE_REFUSAL)

    changed = False
    if retired is not None and bool(spec.is_retired) != retired:
        spec.is_retired = retired
        action = "Виведено з ужитку" if retired else "Повернуто в ужиток"
        db.add(
            AdminActionLog(
                admin_name=current_user.full_name,
                action_type="Посади",
                description=f"{action}: посада «{spec.label_uk}»",
            )
        )
        changed = True

    if pay_rate_id is not None and spec.pay_rate_id != pay_rate_id:
        rate = await pay_rates.assert_live_rate(db, pay_rate_id)
        was = await db.get(PayRate, spec.pay_rate_id)
        spec.pay_rate_id = rate.id
        db.add(
            AdminActionLog(
                admin_name=current_user.full_name,
                action_type="Посади",
                description=(
                    f"Ставка: посада «{spec.label_uk}»: "
                    f"{was.label_uk if was is not None else '-'} → {rate.label_uk}"
                ),
            )
        )
        changed = True

    if await _apply_group_edits(db, spec, group, group_default, current_user):
        changed = True

    if trainee_days is not None and spec.trainee_days != trainee_days:
        if not spec.is_trainee:
            raise ValidationError(
                f"Посада «{spec.label_uk}» не стажерська - днів стажування в неї немає"
            )
        if not TRAINEE_DAYS_MIN <= trainee_days <= TRAINEE_DAYS_MAX:
            raise ValidationError(f"Днів стажування - від {TRAINEE_DAYS_MIN} до {TRAINEE_DAYS_MAX}")
        db.add(
            AdminActionLog(
                admin_name=current_user.full_name,
                action_type="Посади",
                description=(
                    f"Днів стажування: посада «{spec.label_uk}»: "
                    f"{spec.trainee_days} → {trainee_days}"
                ),
            )
        )
        spec.trainee_days = trainee_days
        changed = True

    if changed:
        await db.commit()
        # Since «Л-2a» the group is the senior's section, read by `reach_of`
        # from the post cache: a regroup reaches this replica at once rather
        # than on the 60 s timer.
        await refresh_specs(db)
    return spec


async def _apply_group_edits(
    db: AsyncSession,
    spec: Specialization,
    group: GroupEdit,
    group_default: bool | None,
    current_user: Worker,
) -> bool:
    """The group and the «типова посада групи» mark («Р-20»). No commit.

    The mark is what the trainee picker falls back to when somebody picks a
    group and no post inside it, so a post that could never be handed out
    loses it: retiring the post, moving it to another group, or asking for it
    on a post with no group. Management has no default at all — nobody leaves
    an internship into management, and the picker never offers that group.
    """

    def journal(text: str) -> None:
        db.add(
            AdminActionLog(
                admin_name=current_user.full_name, action_type="Посади", description=text
            )
        )

    changed = False
    if spec.is_retired and spec.is_group_default:
        spec.is_group_default = False
        journal(f"Посада «{spec.label_uk}» виведена з ужитку і більше не типова для групи")
        changed = True

    if not isinstance(group, _KeepGroup):
        wanted = _clean_group(group)
        if wanted != spec.group_code:
            # «Ж-13» rule 9: into «Керівництво» or «Інше», or out of them, is
            # the key's as well as MANAGE_POSTS's.
            group_refusal = post_group_refusal(current_user, wanted, spec.group_code)
            if group_refusal:
                raise ForbiddenError(group_refusal)
            journal(
                f"Посада «{spec.label_uk}»: група «{group_label(spec.group_code)}» → "
                f"«{group_label(wanted)}»"
            )
            if spec.is_group_default:
                spec.is_group_default = False
                journal(f"Посада «{spec.label_uk}» більше не типова для групи - її перенесено")
            spec.group_code = wanted
            changed = True

    if group_default is True and not spec.is_group_default:
        if spec.group_code is None:
            raise ValidationError(
                "Спершу оберіть групу посади - типовою буває лише посада з групою"
            )
        if spec.group_code == MANAGEMENT_GROUP:
            raise ValidationError(
                "У керівництва немає типової посади: стажування завершується посадою з ділянки"
            )
        if spec.group_code == OFFICE_GROUP:
            raise ValidationError(
                "У групи «Інше» немає типової посади: стажування завершується посадою з ділянки"
            )
        if spec.is_retired:
            raise ValidationError(
                "Виведену з ужитку посаду не можна зробити типовою - спершу поверніть її в ужиток"
            )
        previous = (
            await db.execute(
                select(Specialization).where(
                    Specialization.group_code == spec.group_code,
                    Specialization.is_group_default.is_(True),
                    Specialization.id != spec.id,
                )
            )
        ).scalar_one_or_none()
        if previous is not None:
            previous.is_group_default = False
            # Flushed before the new mark is set: one default per group is a
            # partial unique index, and the unit of work is free to issue the
            # two UPDATEs in either order.
            await db.flush()
        spec.is_group_default = True
        was = f"«{previous.label_uk}»" if previous is not None else "не було"
        journal(f"Типова посада групи «{group_label(spec.group_code)}»: {was} → «{spec.label_uk}»")
        changed = True
    elif group_default is False and spec.is_group_default:
        spec.is_group_default = False
        journal(
            f"Посада «{spec.label_uk}» більше не типова для групи «{group_label(spec.group_code)}»"
        )
        changed = True

    return changed


async def reorder_specializations(
    db: AsyncSession, ordered_ids: list[int], current_user: Worker
) -> None:
    """Rewrite display_order to match the dragged list, positions 1..N.

    The payload must name EVERY dictionary row (retired included): a partial
    list would silently shuffle the rows it omitted, and the most likely cause
    is a stale panel — so the answer is "refresh", not a guess.
    """
    all_ids = set((await db.execute(select(Specialization.id))).scalars().all())
    if len(ordered_ids) != len(set(ordered_ids)) or set(ordered_ids) != all_ids:
        raise ValidationError("Список посад застарів - оновіть сторінку і спробуйте ще раз")

    for position, spec_id in enumerate(ordered_ids, start=1):
        await db.execute(
            update(Specialization)
            .where(Specialization.id == spec_id)
            .values(display_order=position)
        )
    db.add(
        AdminActionLog(
            admin_name=current_user.full_name,
            action_type="Посади",
            description="Змінено порядок посад у довіднику",
        )
    )
    await db.commit()


# One wording for «this post is out of use», wherever a post is being handed
# to somebody or to something. `production_service` formats the same sentence
# when a foreman narrows a table to a post the dictionary has retired since
# («О-4», 19.09.2026), and two screens saying it two ways would read as two
# different rules.
RETIRED_POST = "Посаду «{label}» виведено з ужитку - призначати її не можна"


# --------------------------------------------------------------------------
# «Р-15» (owner, 20.09.2026): the narrow door onto one field of the card.
#
# Until this, a senior could change nobody's post. PUT /worker/{id}/specialization
# asked for REGISTER_WORKERS, which opens the whole plant -- registering, the
# dossier, every post in the dictionary -- and which a senior rightly does not
# hold, so making a welder a welder was a walk to the foreman.
#
# The right that opens this door is deliberately not that one cut smaller: it
# opens ONE field, for the people already inside `foreman_service.reaches`, and
# only onto the posts his own section of the floor is worked under. The route
# admits either right; everything the wide one would have allowed and this one
# does not is refused here, by name, with the repair in the same sentence.
# --------------------------------------------------------------------------

# The only two keys a payload through this door may carry. `keep_overrides` is
# «К-N6»'s answer to «Змінити посаду?» and travels with the post itself, so it
# is part of the same act rather than a second edit.
_TRADE_DOOR_FIELDS = frozenset({"specialization", "keep_overrides"})
# The office key's door («БХ-1») opens the same two fields.
TRADE_DOOR_FIELDS = _TRADE_DOOR_FIELDS

TRADE_DOOR_ONLY_POST = "Ви змінюєте лише посаду. Решту картки редагує бригадир або відділ кадрів."
TRADE_DOOR_NO_TRADE = (
    "Ваша посада не веде жодної ділянки, тому призначати посади вона не може. "
    "Посаду змінює бригадир або відділ кадрів."
)
TRADE_DOOR_OFF_SECTION = (
    "{name} не з вашої ділянки - посаду йому змінює бригадир або відділ кадрів."
)
TRADE_DOOR_OTHER_POST = (
    "Ви призначаєте лише посади своєї ділянки: {labels}. "
    "Іншу посаду призначає бригадир або відділ кадрів."
)
# «БХ-1»: the office key alone, on a post change that touches no office post.
OFFICE_DOOR_ONLY_OFFICE = (
    "Ви призначаєте лише посади групи «Інше». Іншу посаду призначає бригадир або відділ кадрів."
)
# «БХ-1»: the office key alone, moving a person off an office post onto a post
# outside «Інше» -- that move is the register right's as well as the key's.
OFFICE_DOOR_OFF_OFFICE = (
    "Ви призначаєте лише посади групи «Інше». "
    "Перевести людину з посади цієї групи на іншу може керівник зміни, груп-лідер, директор або програміст."
)
TRADE_DOOR_SENIOR_POST = (
    "Посаду «{label}» призначає керівник зміни, груп-лідер, директор або програміст - "
    "вона старша за робітничу."
)


async def trade_line_posts(db: AsyncSession, actor: Worker) -> dict[str, str]:
    """The posts this person may assign: his own trade, worked by a line worker.

    Two filters, and each one is a different refusal. The trade is the post's
    group on its dictionary card («Л-2a», 07.10.2026; until then the five-post
    map of `core/print_roles.py`) -- a senior welder leads welders because both
    posts stand in the welders' group, and the same group is what `reach_of`
    reads, so the people he may open and the posts he may hand them cannot
    disagree. The rank comes from the post's own base bundle: rank 0 is a line
    worker, so a senior can make somebody a welder and cannot make him a senior
    welder -- the post above his own is the foreman's to hand out, and the
    ladder in `admin_authority` would refuse it anyway on the day it were tried.

    Ordered by the director's own «Довідник посад» order, because the refusal
    below reads the labels out and a list in row-id order reads as a dump.
    """
    trades = await post_trades(db)
    own = trades.get(str(actor.specialization or ""))
    mine = own.trade_group if own is not None else None
    if mine is None:
        return {}
    rows = (
        await db.execute(
            select(Specialization.code, Specialization.label_uk, Role.rank)
            .join(Role, Role.code == Specialization.default_role_code)
            .where(Specialization.is_retired.is_(False))
            .order_by(Specialization.display_order, Specialization.id)
        )
    ).all()
    return {
        code: label
        for code, label, rank in rows
        if rank == 0 and code in trades and trades[code].trade_group == mine
    }


async def assert_may_assign_trade_post(
    db: AsyncSession,
    actor: Worker,
    target: Worker,
    new_code: str | None,
    changed_fields: set[str],
) -> None:
    """The four questions the narrow door asks, in the order a person meets them.

    Ordered so that the refusal names the nearest thing the caller can act on:
    what he sent, then whether he leads a section at all, then whether this
    person is on it, then whether this post is worked on it. Asking about the
    post first would tell a senior welder that «Пакувальник» is not his to
    assign, when the real answer is that the person he opened is not his either.
    """
    if changed_fields - _TRADE_DOOR_FIELDS or not new_code:
        raise ForbiddenError(TRADE_DOOR_ONLY_POST)

    reach, own_posts = await print_reach_of(db, actor)
    if reach.kind != "trade":
        raise ForbiddenError(TRADE_DOOR_NO_TRADE)
    if not reaches(actor, target, reach, own_posts):
        raise ForbiddenError(TRADE_DOOR_OFF_SECTION.format(name=target.full_name))

    assignable = await trade_line_posts(db, actor)
    if new_code in assignable:
        return

    # The one case worth its own sentence: the post IS on his section and is
    # simply above him. «Не ваша ділянка» would be a lie, and he would read the
    # list of what he may assign looking for a post that is on it.
    spec = (
        await db.execute(select(Specialization).where(Specialization.code == new_code))
    ).scalar_one_or_none()
    if spec is not None:
        theirs = await post_trade(db, str(spec.code))
        mine = await post_trade(db, str(actor.specialization or ""))
        if (
            theirs is not None
            and mine is not None
            and theirs.trade_group is not None
            and theirs.trade_group == mine.trade_group
        ):
            raise ForbiddenError(TRADE_DOOR_SENIOR_POST.format(label=spec.label_uk))

    raise ForbiddenError(
        TRADE_DOOR_OTHER_POST.format(labels=", ".join(assignable.values()) or "жодної")
    )


async def assert_assignable_specialization(db: AsyncSession, code: str) -> None:
    """422 unless `code` is an active dictionary entry."""
    res = await db.execute(select(Specialization).where(Specialization.code == code))
    spec = res.scalar_one_or_none()
    if spec is None:
        raise ValidationError("Невідома посада")
    if spec.is_retired:
        raise ValidationError(RETIRED_POST.format(label=spec.label_uk))
