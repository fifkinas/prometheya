"""The dictionary of posts the director drag-orders («Довідник посад»).

The assignable list used to live in code, so adding a post for the plant meant
a deploy, and the update path validated nothing at all. Three rules make the
dictionary safe and they are all here: management role codes may never enter
it, retirement blocks NEW assignment and never touches holders (owner decision
D-5), and the drag-order it keeps is what every report ranks people by.
"""

import html

from sqlalchemy import func, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select

from core.errors import ConflictError, ForbiddenError, NotFoundError, ValidationError
from core.permissions import Permission
from core.print_roles import print_role_for
from core.role_registry import (
    get_role,
    refresh_roles,
    role_rank,
)
from core.spec_registry import refresh_specs, slugify_post_code
from database.models import (
    AdminActionLog,
    Role,
    Specialization,
    Worker,
)
from services.foreman_service import print_reach_of, reaches
from services.notification_prefs import filter_chats
from services.role_service import (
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
    if role.rank >= role_rank(actor.system_role):
        raise ForbiddenError("Не можна зареєструвати людину з правами, рівними вашим або вищими")
    if role.long_session and not has_contact:
        raise ValidationError(
            f"Посада «{role.label_uk}» входить за паролем — вкажіть телефон або пошту"
        )


async def create_specialization(
    db: AsyncSession,
    name: str,
    current_user: Worker,
    background_tasks=None,
):
    """A new assignable post. The director types it in Ukrainian; that becomes
    `label_uk`, and the stored code is its transliterated slug — the database
    holds English identifiers only (owner rule 03.09.2026, f3b8d2c6a917).

    Since D1 every post owns its bundle, seeded here as a clone of
    «Працівник» (rank 0): MANAGE_POSTS on its own must not assemble
    authority, so a fresh post grants exactly what no post granted — whoever
    holds MANAGE_SYSTEM raises it afterwards from «Права посади».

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
                f"Посада «{existing.label_uk}» вже існує, але виведена з ужитку — поверніть її"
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
    spec = Specialization(code=slug, label_uk=label, display_order=max_order + 1)
    db.add(spec)
    # Flushed for its id: the bundle's code is `post_{id}`, so the row has to
    # exist before its bundle can be named after it.
    await db.flush()
    await seed_post_bundle(db, spec)
    db.add(
        AdminActionLog(
            admin_name=current_user.full_name,
            action_type="Посади",
            description=f"Додано посаду «{label}» — базові права як у «Працівник»",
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
                f"Права нових призначень: базові, як у «Працівник»",
            )

    return spec


async def update_specialization_flags(
    db: AsyncSession,
    spec_id: int,
    retired: bool | None,
    high_rate: bool | None,
    current_user: Worker,
):
    """Retire/restore a post, or flip its pay tier. Never touches holders (D-5).

    None means "leave unchanged" — the same partial-payload contract as the
    worker profile: an is_retired-only payload must not silently reset the
    rate flag, and vice versa.

    The rights the post grants are no longer a field here: since D1 the post
    owns its bundle, edited in «Права посади» through role_service.update_role
    — which, unlike the old default swap, also revokes the sessions of
    everybody already wearing it.
    """
    res = await db.execute(select(Specialization).where(Specialization.id == spec_id))
    spec = res.scalar_one_or_none()
    if not spec:
        raise NotFoundError("Посаду не знайдено")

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

    if high_rate is not None and bool(spec.is_high_rate) != high_rate:
        spec.is_high_rate = high_rate
        tier = "висока" if high_rate else "звичайна"
        db.add(
            AdminActionLog(
                admin_name=current_user.full_name,
                action_type="Посади",
                description=f"Ставка: посада «{spec.label_uk}» → {tier}",
            )
        )
        changed = True

    if changed:
        await db.commit()
    return spec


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
        raise ValidationError("Список посад застарів — оновіть сторінку і спробуйте ще раз")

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
RETIRED_POST = "Посаду «{label}» виведено з ужитку — призначати її не можна"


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

TRADE_DOOR_ONLY_POST = "Ви змінюєте лише посаду. Решту картки редагує бригадир або відділ кадрів."
TRADE_DOOR_NO_TRADE = (
    "Ваша посада не веде жодної ділянки, тому призначати посади вона не може. "
    "Посаду змінює бригадир або відділ кадрів."
)
TRADE_DOOR_OFF_SECTION = (
    "{name} не з вашої ділянки — посаду йому змінює бригадир або відділ кадрів."
)
TRADE_DOOR_OTHER_POST = (
    "Ви призначаєте лише посади своєї ділянки: {labels}. "
    "Іншу посаду призначає бригадир або відділ кадрів."
)
TRADE_DOOR_SENIOR_POST = (
    "Посаду «{label}» призначає бригадир або відділ кадрів — вона старша за робітничу."
)


async def trade_line_posts(db: AsyncSession, actor: Worker) -> dict[str, str]:
    """The posts this person may assign: his own trade, worked by a line worker.

    Two filters, and each one is a different refusal. The trade comes from
    `core/print_roles.py`, the map that already decides which series a post's
    label is printed in -- a senior welder leads welders because welders weld,
    and a second list saying so is how `SENIOR_TRADES` and the client's
    `TRADE_GROUPS` came to disagree about who is a solderer. The rank comes
    from the post's own base bundle: rank 0 is a line worker, so a senior can
    make somebody a welder and cannot make him a senior welder -- the post
    above his own is the foreman's to hand out, and the ladder in
    `admin_authority` would refuse it anyway on the day it were tried.

    Ordered by the director's own «Довідник посад» order, because the refusal
    below reads the labels out and a list in row-id order reads as a dump.
    """
    mine = print_role_for(str(actor.specialization or ""))
    if mine is None:
        return {}
    rows = (
        await db.execute(
            select(
                Specialization.code,
                Specialization.label_uk,
                Specialization.is_trainee,
                Specialization.trainee_next_posts,
                Role.rank,
            )
            .join(Role, Role.code == Specialization.default_role_code)
            .where(Specialization.is_retired.is_(False))
            .order_by(Specialization.display_order, Specialization.id)
        )
    ).all()
    return {
        code: label
        for code, label, is_trainee, next_posts, rank in rows
        if rank == 0
        and print_role_for(code, is_trainee=is_trainee, trainee_next_posts=next_posts) == mine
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
    if spec is not None and print_role_for(
        spec.code, is_trainee=spec.is_trainee, trainee_next_posts=spec.trainee_next_posts
    ) == print_role_for(str(actor.specialization or "")):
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
