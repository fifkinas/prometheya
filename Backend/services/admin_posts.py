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
from core.role_registry import (
    DEFAULT_ROLE_CODE,
    get_role,
    role_label,
    role_rank,
)
from database.models import (
    AdminActionLog,
    Specialization,
    Worker,
)
from services.role_service import (
    workers_with_permission,
)

# Imported as a module, not by name: the autouse test fixture stubs
# `telegram_service.send_message`, and a `from … import send_message` here would
# bind the real function before the stub is installed — the suite would reach
# api.telegram.org with the factory's live bot token (invariant 26).
from services import telegram_service  # isort: skip


# Management roles may never enter the specializations dictionary: creating a
# post named like one of these would be a privilege ladder, since
# specialization == 'shift_supervisor' is treated as management elsewhere
# (director_service). The assignable posts themselves live in the
# `specializations` table (owner decision D-5), seeded by c9d5e7f3a8b2.
#
# 'shift_supervisor' and 'director' stay on this list although e5b2c8a41f36
# deleted both bundles. They are still management POSTS for the four people who
# carry them (core.role_registry.LEGACY_MANAGEMENT_SPECIALIZATIONS), so a
# dictionary entry with either code would collide with a live value and hand
# its holders management by the back door -- exactly the ladder above.
MANAGEMENT_SPECIALIZATIONS = ("sub_admin", "shift_supervisor", "director", "super_admin", "hr")


async def get_specializations(
    db: AsyncSession, include_retired: bool = False
) -> list[Specialization]:
    """The dictionary of posts in the director's drag-order (display_order)."""
    stmt = select(Specialization).order_by(Specialization.display_order, Specialization.id)
    if not include_retired:
        stmt = stmt.where(Specialization.is_retired.isnot(True))
    return list((await db.execute(stmt)).scalars().all())


def assert_usable_as_post_default(actor: Worker, code: str) -> None:
    """May this bundle stand as a post's default?

    Two refusals, and both of them are about the people the default will be
    applied to rather than about the person setting it:

    - a **long-session** bundle signs in with a password and a linked Telegram
      account. A new hire has neither, so registering them onto such a post
      would produce an account that cannot log in at all (get_current_user
      answers 403 for a password role with no Telegram). Those bundles are
      granted person by person, after the Telegram link exists.
    - a bundle **at or above the setter's own rank** would let a supervisor
      build a post that hands out more than they hold and then register people
      onto it — the ladder rule from `assert_can_manage`, one level up.
    """
    role = get_role(code)
    if role is None:
        raise ValidationError("Невідомий набір прав")
    if role.long_session:
        raise ValidationError(
            f"«{role.label_uk}» входить за паролем — такий набір призначають персонально, "
            "а не посадою за замовчуванням"
        )
    if role.rank >= role_rank(actor.system_role):
        raise ForbiddenError("Не можна поставити посаді набір прав, рівний вашому або вищий")


async def create_specialization(
    db: AsyncSession,
    name: str,
    current_user: Worker,
    default_role_code: str | None = None,
    background_tasks=None,
):
    """A new assignable post. The director types it in Ukrainian; the code IS
    the display string (reports already show unknown codes as-is).

    `default_role_code` is «набір прав за замовчуванням» — what a person gets
    when they are registered onto this post. It defaults to «Працівник», which
    is what every post granted before posts carried rights at all.

    Whoever keeps the dictionary is told it changed. The owner, 21.08.2026:
    «когда бригадир добавит специальность hr, а не только в права доступа» —
    a post appearing out of nowhere is something the person who registers
    everybody onto posts has to find out about, and until now the only trace
    was a line in the audit log nobody opens hourly.

    `background_tasks` is optional so the service stays callable from a test
    or a script; without it the post is still created and nobody is told.
    """
    code = " ".join((name or "").split())
    if len(code) < 2:
        raise ValidationError("Вкажіть назву посади")
    if code in MANAGEMENT_SPECIALIZATIONS:
        raise ValidationError("Керівні посади призначаються не через довідник")

    role_code = (default_role_code or DEFAULT_ROLE_CODE).strip()
    assert_usable_as_post_default(current_user, role_code)

    dup = await db.execute(
        select(Specialization).where(func.lower(Specialization.code) == code.lower())
    )
    existing = dup.scalar_one_or_none()
    if existing:
        if existing.is_retired:
            raise ConflictError(
                f"Посада «{existing.code}» вже існує, але виведена з ужитку — поверніть її"
            )
        raise ConflictError(f"Посада «{existing.code}» вже існує")

    # New posts append to the end of the drag-order (owner decision). A race
    # between two directors can duplicate the position — harmless, id breaks
    # the tie and the next drag rewrites 1..N anyway.
    max_order = (
        await db.execute(select(func.coalesce(func.max(Specialization.display_order), 0)))
    ).scalar_one()
    spec = Specialization(code=code, display_order=max_order + 1, default_role_code=role_code)
    db.add(spec)
    db.add(
        AdminActionLog(
            admin_name=current_user.full_name,
            action_type="Посади",
            description=f"Додано посаду «{code}», права: «{role_label(role_code)}»",
        )
    )
    # A race between two directors lands on uq_specializations_code and the
    # central IntegrityError handler answers in Ukrainian (invariant 9).
    await db.commit()
    await db.refresh(spec)

    if background_tasks is not None:
        # After the commit, never before: a notice about a post that failed to
        # save is worse than no notice. Everyone who keeps the dictionary,
        # except the person who just typed it in.
        keepers = await workers_with_permission(
            db, Permission.MANAGE_POSTS, exclude_id=current_user.id
        )
        if keepers:
            background_tasks.add_task(
                telegram_service.notify_chats,
                {w.tg_chat_id for w in keepers},
                f"🗂 <b>Нова посада:</b> «{html.escape(code)}»\n"
                f"Додав: {html.escape(current_user.full_name)}\n"
                f"Права нових призначень: «{html.escape(role_label(role_code))}»",
            )

    return spec


async def update_specialization_flags(
    db: AsyncSession,
    spec_id: int,
    retired: bool | None,
    high_rate: bool | None,
    current_user: Worker,
    default_role_code: str | None = None,
):
    """Retire/restore a post, flip its pay tier, or change the rights it grants.
    Never touches holders (D-5).

    None means "leave unchanged" — the same partial-payload contract as the
    worker profile: an is_retired-only payload must not silently reset the
    rate flag, and vice versa.

    Changing the bundle changes what the NEXT person registered onto the post
    gets, and nothing else: people already holding the post keep the role they
    were given. Re-permissioning a whole trade in one click is exactly the
    silent, unreviewable change this batch exists to prevent.
    """
    res = await db.execute(select(Specialization).where(Specialization.id == spec_id))
    spec = res.scalar_one_or_none()
    if not spec:
        raise NotFoundError("Посаду не знайдено")

    changed = False
    if default_role_code is not None and spec.default_role_code != default_role_code:
        assert_usable_as_post_default(current_user, default_role_code)
        old_label = role_label(spec.default_role_code)
        spec.default_role_code = default_role_code
        db.add(
            AdminActionLog(
                admin_name=current_user.full_name,
                action_type="Посади",
                description=(
                    f"Права посади «{spec.code}»: «{old_label}» → "
                    f"«{role_label(default_role_code)}» (для нових призначень)"
                ),
            )
        )
        changed = True

    if retired is not None and bool(spec.is_retired) != retired:
        spec.is_retired = retired
        action = "Виведено з ужитку" if retired else "Повернуто в ужиток"
        db.add(
            AdminActionLog(
                admin_name=current_user.full_name,
                action_type="Посади",
                description=f"{action}: посада «{spec.code}»",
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
                description=f"Ставка: посада «{spec.code}» → {tier}",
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


async def assert_assignable_specialization(db: AsyncSession, code: str) -> None:
    """422 unless `code` is an active dictionary entry."""
    res = await db.execute(select(Specialization).where(Specialization.code == code))
    spec = res.scalar_one_or_none()
    if spec is None:
        raise ValidationError("Невідома посада")
    if spec.is_retired:
        raise ValidationError(f"Посаду «{spec.code}» виведено з ужитку — призначати її не можна")
