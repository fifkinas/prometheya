import html
import secrets
import string
from datetime import date, timedelta
from zoneinfo import ZoneInfo

import pandas as pd
from fastapi import BackgroundTasks, HTTPException
from sqlalchemy import desc, func, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select
from sqlalchemy.orm import aliased

from core.errors import ConflictError, ForbiddenError, NotFoundError, ValidationError
from core.logger import logger
from core.passwords import hash_secret
from core.permissions import Permission
from core.redis_client import redis_client
from core.role_registry import (
    DEFAULT_ROLE_CODE,
    FULL_AUTHORITY_RANK,
    get_role,
    known_role,
    management_roles,
    password_2fa_roles,
    role_label,
    role_rank,
)
from core.schemas import ROLE_TRANSLATIONS
from core.timesheet import consolidate_attendance
from core.timeutils import EPOCH, as_aware, now_kyiv, start_of_day_kyiv, to_kyiv, today_kyiv
from database.models import (
    AdminActionLog,
    Attendance,
    PrintLog,
    Shift,
    Specialization,
    Worker,
)

# Shared with the QR registration path: the same Postgres advisory lock, so two
# people being registered at the same time can never get the same number. The
# key is taken directly for the manual-number branch, which must serialize
# against the auto-assignment scan without running it.
from services.auth_service import _WORKER_CODE_LOCK_KEY, get_next_worker_code_async
from services.director_service import worker_output_totals
from services.role_service import (
    default_role_for_specialization,
    is_management_worker,
    workers_with_permission,
)
from services.spec_order import spec_priority_map, spec_rank, worker_sort_key

# Imported as a module, not by name: the autouse test fixture stubs
# `telegram_service.send_message`, and a `from … import send_message` here would
# bind the real function before the stub is installed — the suite would reach
# api.telegram.org with the factory's live bot token (invariant 26).
from services import telegram_service  # isort: skip

KYIV_TZ = ZoneInfo("Europe/Kyiv")


async def get_public_leaderboard(db: AsyncSession) -> list[dict]:
    """
    A reduced leaderboard for the shop-floor screen (route /api/v1/public/leaderboard).

    The TV hangs in a public place, so we return only the name and today's counter --
    no payroll numbers and no hourly rates.

    This is the only reader of is_hidden_from_rating, and that is the whole
    point of the column: «поза рейтингом» is not a fourth stealth level but a
    separate axis. The person stays in every roster, timesheet and export --
    they are merely not on the board the entire shop can see from the floor.

    Two counts of the same day leave here, and they are meant to disagree
    (owner decision, 22.08.2026: «оба числа рядом»). `today_total` is labels
    PRINTED — the live figure, because the label is printed before the work.
    `today_output` is work RECORDED, which is what payroll is computed from and
    what arrives only when a foreman writes the shift up. The board draws both
    with their names on them; one number that quietly meant the first while
    everybody read it as the second is what this replaces.

    The order is still the printed figure. The shop watches this all day, and
    for most of the day the recorded column is honestly empty — ranking by it
    would leave the board looking broken until the evening.
    """
    today_start = start_of_day_kyiv()

    res = await db.execute(
        select(
            Worker.id,
            Worker.full_name,
            func.coalesce(func.sum(PrintLog.amount), 0).label("today_total"),
        )
        .outerjoin(
            PrintLog, (PrintLog.worker_id == Worker.id) & (PrintLog.timestamp >= today_start)
        )
        .where(
            Worker.is_hidden.isnot(True),
            Worker.is_hidden_from_rating.isnot(True),
            # Somebody who no longer works here cannot be on today's board.
            Worker.archived_at.is_(None),
        )
        .group_by(Worker.id, Worker.full_name)
    )
    # The id is used to look the output up and then dropped: the row that leaves
    # this function carries a name and two counts and nothing else, which is the
    # rule for the one payload a screen in a public place can read.
    made = await worker_output_totals(db, today_kyiv())
    rows = [
        {
            "full_name": name,
            "today_total": int(total or 0),
            "today_output": made.get(wid, {}).get("good", 0),
        }
        for wid, name, total in res.all()
    ]
    rows.sort(key=lambda x: (-x["today_total"], x["full_name"]))
    return rows


async def get_leaderboard_data(db: AsyncSession, include_rates: bool = True):
    """The roster every management screen is built from.

    `include_rates` is not a display preference — it decides whether four
    money columns leave the server at all. Everyone holding VIEW_ALL_LOGS
    reads this route, HR included, and a field the screen does not draw is
    still a field in the browser. The route passes _has_full_authority().
    """
    try:
        # Archived people are gone from every roster this feeds: the director's
        # panel, the HR calendar, the mobile admin panel. They are NOT gone
        # from reports or payroll — those read work_logs with an outer join
        # (invariant 3), which is what keeps a March leaver on March's payslip.
        w_res = await db.execute(select(Worker).where(Worker.archived_at.is_(None)))
        workers = w_res.scalars().all()
        # Aware midnight in Kyiv: a naive value was compared against timestamptz as if it
        # were UTC, which shifted the leaderboard window by 2-3 hours.
        today_start = start_of_day_kyiv()

        logs_res = await db.execute(
            select(PrintLog.worker_id, func.sum(PrintLog.amount).label("total"))
            .where(PrintLog.timestamp >= today_start)
            .group_by(PrintLog.worker_id)
        )
        today_logs = logs_res.all()
        logs_dict = {row.worker_id: row.total for row in today_logs}

        # The other count of the same day. One extra query per roster refresh,
        # deliberately reusing the reports' merge rather than adding a third
        # way to sum work_logs (see worker_output_totals).
        made = await worker_output_totals(db, today_kyiv())

        # Roster sort rank shipped with each worker: the frontend used to keep
        # its own ROLE_PRIORITY copy, which drifted from the report order.
        spec_priority = await spec_priority_map(db)

        # «Посада → прізвище → id», before the dicts are built. This list was
        # ordered by full_name alone, with Python's code-point comparison — so
        # posts were ignored entirely and every «Іваненко» sorted below every
        # «Яременко». worker_sort_key reuses the map already fetched above.
        workers = sorted(workers, key=lambda w: worker_sort_key(spec_priority, w))

        leaderboard = [
            {
                "id": w.id,
                "unique_code": w.unique_code,
                "full_name": w.full_name,
                "specialization": w.specialization if w.specialization else "",
                "system_role": w.system_role,
                "is_hidden": getattr(w, "is_hidden", False),
                "is_hidden_from_status": getattr(w, "is_hidden_from_status", False),
                "show_in_status_when_hidden": getattr(w, "show_in_status_when_hidden", False),
                "is_hidden_from_rating": getattr(w, "is_hidden_from_rating", False),
                "can_mark_self": getattr(w, "can_mark_self", False),
                # Dates as ISO strings, not objects: this dict is serialised by
                # FastAPI's plain JSON encoder and read by a zod schema.
                "stealth_until": w.stealth_until.isoformat() if w.stealth_until else None,
                "starts_on": w.starts_on.isoformat() if w.starts_on else None,
                "stealth_reason": w.stealth_reason,
                # The author is shipped as an id, not a name — they are in this
                # very list, so the card resolves them without a join here.
                "stealth_set_by_id": w.stealth_set_by_id,
                "stealth_set_at": w.stealth_set_at.isoformat() if w.stealth_set_at else None,
                "is_elite": getattr(w, "is_elite", False),
                # Labels PRINTED today. Kept under its old name because every
                # roster in the panel reads it, and renamed nowhere on purpose:
                # what it needed was not a better name but a companion.
                "today_total": logs_dict.get(w.id, 0),
                # Work RECORDED today — the figure payroll is computed from,
                # merged by core/output.py exactly as the export merges it.
                # The two disagree during a shift by design (owner decision,
                # 22.08.2026), and every screen that shows one now shows both.
                "today_output": made.get(w.id, {}).get("good", 0),
                "spec_order": spec_rank(spec_priority, w),
                # Not a display preference: it decides whether a missing
                # attendance row reads as a warning or as the normal state
                # («Не потребує відмітки»), and every screen must agree.
                "is_management": is_management_worker(w),
                # Omitted entirely rather than zeroed: a zero rate is a lie the
                # frontend would draw as a rate, and the zod schema now reads
                # these four as optional for exactly this case.
                **(
                    {
                        "hourly_rate": getattr(w, "hourly_rate", 0),
                        "rate_solder": getattr(w, "rate_solder", 0),
                        "rate_weld": getattr(w, "rate_weld", 0),
                        "rate_assemble": getattr(w, "rate_assemble", 0),
                    }
                    if include_rates
                    else {}
                ),
            }
            for w in workers
        ]
        return leaderboard
    except Exception as e:
        # detail=str(e) handed the client raw SQLAlchemy/driver messages (table names,
        # fragments of queries), bypassing the global handler in main.py.
        logger.error(f"[РЕЙТИНГ] Помилка формування лідерборда: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail="Не вдалося сформувати рейтинг")


# The rank ladder, the listing order and the labels all moved into
# core/role_registry.py in batch 10, because they became rows a director edits
# rather than dictionaries a deploy edits. Read them through the registry —
# role_rank(), ordered_roles() — so a bundle created this morning is on the
# ladder too. FULL_AUTHORITY_RANK is what it always was: directors and above
# manage peers as well as subordinates and may hand out any role up to their
# own, while below that line the strictly-below rule still stands, which is
# what stops one foreman from rewriting another's post and walking himself up.


def _has_full_authority(actor: Worker) -> bool:
    return role_rank(actor.system_role) >= FULL_AUTHORITY_RANK


def _assert_can_manage(actor: Worker, target: Worker) -> None:
    """
    Forbids editing superiors, and peers for everyone below the top tier.

    Without this check a foreman (sub_admin) could rewrite anyone's specialization,
    including the director's. And since specialization == 'shift_supervisor' is
    treated as a management role, that was a direct route to self-promotion.

    The top tier is exempt by owner decision: a director could not touch another
    director at all — not the post, not the role, not deletion — so a plant with
    two directors had no one able to correct either of them. Full-authority
    actors therefore manage equals too; the guards against editing your OWN role
    and deleting yourself stay, and so does the first «Творець» (id=1).
    """
    if actor.id == target.id:
        return
    actor_rank = role_rank(actor.system_role)
    target_rank = role_rank(target.system_role)
    if actor_rank > target_rank or (_has_full_authority(actor) and actor_rank == target_rank):
        return
    raise HTTPException(
        status_code=403,
        detail="Недостатньо прав: не можна редагувати профіль рівного або вищого за посадою",
    )


# Management roles may never enter the specializations dictionary: creating a
# post named like one of these would be a privilege ladder, since
# specialization == 'shift_supervisor' is treated as management elsewhere
# (director_service). The assignable posts themselves live in the
# `specializations` table (owner decision D-5), seeded by c9d5e7f3a8b2.
MANAGEMENT_SPECIALIZATIONS = ("sub_admin", "shift_supervisor", "director", "super_admin", "hr")


async def get_specializations(
    db: AsyncSession, include_retired: bool = False
) -> list[Specialization]:
    """The dictionary of posts in the director's drag-order (display_order)."""
    stmt = select(Specialization).order_by(Specialization.display_order, Specialization.id)
    if not include_retired:
        stmt = stmt.where(Specialization.is_retired.isnot(True))
    return list((await db.execute(stmt)).scalars().all())


def _assert_usable_as_post_default(actor: Worker, code: str) -> None:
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
      onto it — the ladder rule from `_assert_can_manage`, one level up.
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
    _assert_usable_as_post_default(current_user, role_code)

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
        _assert_usable_as_post_default(current_user, default_role_code)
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


async def _assert_assignable_specialization(db: AsyncSession, code: str) -> None:
    """422 unless `code` is an active dictionary entry."""
    res = await db.execute(select(Specialization).where(Specialization.code == code))
    spec = res.scalar_one_or_none()
    if spec is None:
        raise ValidationError("Невідома посада")
    if spec.is_retired:
        raise ValidationError(f"Посаду «{spec.code}» виведено з ужитку — призначати її не можна")


def normalized_worker_code(raw: str) -> str:
    """A typed payroll number as the database stores it.

    `unique_code` is the JWT `sub` as well as the number on somebody's locker,
    so it is digits only and zero-padded to three. Both writers share this:
    registration used to normalize and the dossier did not, so «7» typed into
    a card that already held «007» produced a second row the unique index was
    happy with and no person in the plant could tell apart.
    """
    code = (raw or "").strip()
    if not code.isdigit():
        raise ValidationError("Табельний номер має складатися лише з цифр")
    if int(code) == 0:
        raise ValidationError("Табельний номер має бути більшим за нуль")
    return f"{int(code):03d}"


# What a taken contact reads as. Two sentences rather than one with a shared
# tail: «номер» and «пошта» take different endings in Ukrainian, and a message
# built by concatenation gets one of the two wrong.
_CONTACT_TAKEN = {
    "phone": "Цей номер телефону вже використовує: {name}",
    "email": "Цю пошту вже використовує: {name}",
}
_CONTACT_ARCHIVED = {
    "phone": "Цей номер телефону закріплений за працівником з архіву: {name}",
    "email": "Цю пошту закріплено за працівником з архіву: {name}",
}


async def contact_conflict_detail(
    db: AsyncSession, field: str, value: str, exclude_id: int
) -> str | None:
    """Who already signs in with this phone or email -- or None if nobody does.

    Both columns are UNIQUE, so a clash is refused either way and
    CONSTRAINT_MESSAGES holds the fallback sentence. This one names the person,
    which is the half that makes the refusal actionable: a contact is almost
    always typed onto the wrong card rather than invented.
    """
    column = Worker.phone if field == "phone" else Worker.email
    res = await db.execute(select(Worker).where(column == value, Worker.id != exclude_id))
    holder = res.scalar_one_or_none()
    if not holder:
        return None
    template = _CONTACT_ARCHIVED if holder.archived_at is not None else _CONTACT_TAKEN
    return template[field].format(name=holder.full_name)


async def get_worker_contacts(db: AsyncSession, worker_id: int, current_user: Worker) -> dict:
    """The two fields the roster deliberately does not carry.

    /admin/leaderboard is refetched every two minutes on every management
    screen, and it already once shipped four pay rates to people whose screens
    never drew them. Contacts are read one card at a time instead, by whoever
    is about to edit that card -- and the same rank ladder decides who that is.
    """
    res = await db.execute(select(Worker).where(Worker.id == worker_id))
    worker = res.scalar_one_or_none()
    if not worker:
        raise NotFoundError("Співробітника не знайдено")

    _assert_can_manage(current_user, worker)
    return {"phone": worker.phone, "email": worker.email}


def normalized_full_name(raw: str | None) -> str:
    """A typed name as the plant stores it, or a refusal saying what is missing.

    One rule in one place. The form asked for two words and this service asked
    for three characters, so «Іван» was refused on the screen and accepted
    through the API — and the row it created has no surname on any timesheet
    the plant prints. The panel still checks before sending, because a message
    that appears while you type is better than one that arrives after a round
    trip; it repeats this rule rather than standing in for it.

    Inner whitespace is collapsed too: «Іван  Петренко» and «Іван Петренко»
    must not be two people, and the duplicate check below compares strings.
    """
    full_name = " ".join((raw or "").split())
    if len(full_name) < 3 or len(full_name.split(" ")) < 2:
        raise ValidationError("Вкажіть прізвище та ім'я працівника")
    return full_name


async def create_worker_manually(db: AsyncSession, data, current_user: Worker) -> Worker:
    """
    Register a person straight from the foreman/director dashboard.

    The QR flow (services/auth_service.process_registration) needs the new
    hire's own phone in hand: the tablet shows a code, the phone opens the
    form, and the session dies in two minutes. That is unusable when a foreman
    is simply adding someone to today's crew, so this path skips the QR
    entirely and is gated by REGISTER_WORKERS instead.

    The worker gets no password and no contact details are required — those are
    filled in later if the person ever signs in from their own phone. Neither
    is a post: «просто ввёл имя и добавил в штат» (owner, 21.08.2026). A
    postless person still gets a payroll number, and `default_role_for_specialization`
    already answers «Працівник» for no post at all.
    """
    full_name = normalized_full_name(data.full_name)

    # Empty string and None are the same intention — «без посади» — and the
    # column is nullable, so only one of the two shapes is ever stored.
    specialization = (getattr(data, "specialization", None) or "").strip() or None
    if specialization is not None:
        await _assert_assignable_specialization(db, specialization)

    phone = (data.phone or "").strip() or None
    email = (data.email or "").strip().lower() or None

    # Two people called «Петренко» on one floor is ordinary, and
    # ix_workers_full_name_lower is deliberately not unique. So the clash is a
    # question, not a verdict: it names the person and their payroll number so
    # the foreman can simply use the existing card.
    #
    # `allow_duplicate_name` is the answer «це інша людина», and it is sent
    # only by a panel that asked out loud. Without it the screen was a dead
    # end — the message appeared and there was no way past it.
    if not getattr(data, "allow_duplicate_name", False):
        dup = await db.execute(
            select(Worker).where(func.lower(Worker.full_name) == full_name.lower())
        )
        existing = dup.scalar_one_or_none()
        if existing:
            raise ConflictError(
                f"«{existing.full_name}» вже є в системі — табельний номер {existing.unique_code}",
                code="duplicate_name",
            )

    # The number and the contacts stay unique whatever the answer was: a
    # namesake is a second person, not a second card for the same phone.
    for field, value in (("phone", phone), ("email", email)):
        if not value:
            continue
        # exclude_id=0 because nobody is being edited — there is no row yet to
        # exclude, and no worker has id 0.
        conflict = await contact_conflict_detail(db, field, value, 0)
        if conflict:
            raise ConflictError(conflict)

    manual_code = (getattr(data, "unique_code", None) or "").strip()
    if manual_code:
        new_code = normalized_worker_code(manual_code)
        # The SAME advisory lock the auto scan takes (held to transaction
        # end): without it a concurrent QR registration could scan the table
        # before this insert lands and pick the very same number.
        await db.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": _WORKER_CODE_LOCK_KEY})
        conflict = await code_conflict_detail(db, new_code)
        if conflict:
            raise HTTPException(status_code=409, detail=conflict)
        # A high manual number simply becomes an occupied slot: the auto scan
        # fills the gaps below it first, then continues past it.
    else:
        # Same advisory lock as the QR path — two foremen registering at once
        # must receive different payroll numbers.
        new_code = await get_next_worker_code_async(db)

    # The post decides the rights (batch 10). Re-checked against the registrar's
    # own rank rather than trusted from the dictionary: REGISTER_WORKERS is held
    # by the shift supervisor and HR too, and a post whose default outranks them
    # would otherwise be a way to mint an account above themselves.
    granted_role = await default_role_for_specialization(db, specialization)
    _assert_usable_as_post_default(current_user, granted_role)

    # A date already gone by is not a future start, it is somebody who works
    # here: stored as NULL so no roster has to compare it every time it is read.
    starts_on = getattr(data, "starts_on", None)
    if starts_on is not None and starts_on <= today_kyiv():
        starts_on = None

    worker = Worker(
        full_name=full_name,
        unique_code=new_code,
        phone=phone,
        email=email,
        specialization=specialization,
        system_role=granted_role,
        pin_code=None,
        password_hash=None,
        is_hidden=False,
        starts_on=starts_on,
    )
    db.add(worker)
    db.add(
        AdminActionLog(
            admin_name=current_user.full_name,
            action_type="Реєстрація",
            description=f"Додано працівника '{full_name}' (№{new_code}), посада: "
            f"{ROLE_TRANSLATIONS.get(specialization, specialization) or 'Без посади'}, "
            f"права: «{role_label(granted_role)}»"
            + (f", вихід: {starts_on.strftime('%d.%m.%Y')}" if starts_on else ""),
        )
    )

    try:
        await db.commit()
        await db.refresh(worker)
    except IntegrityError:
        # The advisory lock covers the code, but phone/email can still collide
        # with a row inserted between our check and this commit.
        await db.rollback()
        raise HTTPException(status_code=409, detail="Такий працівник уже існує")
    except Exception:
        await db.rollback()
        raise

    logger.info("[ШТАТ] %s додав працівника %s (№%s)", current_user.full_name, full_name, new_code)
    return worker


async def update_worker_profile(db: AsyncSession, worker_id: int, data, current_user: Worker):
    res = await db.execute(select(Worker).where(Worker.id == worker_id))
    worker = res.scalar_one_or_none()
    if not worker:
        raise HTTPException(status_code=404, detail="Співробітника не знайдено")

    _assert_can_manage(current_user, worker)

    old_spec = worker.specialization
    new_spec = data.specialization if data.specialization else None
    changes = []

    if old_spec != new_spec:
        # Only a CHANGE is checked against the dictionary: a rates-only edit
        # carries the current value back, and a worker holding a retired post
        # keeps it (D-5 — retirement never mutates holders). Clearing is free.
        if new_spec is not None:
            await _assert_assignable_specialization(db, new_spec)
        changes.append(f"посаду з '{old_spec or 'Без посади'}' на '{new_spec or 'Без посади'}'")
    worker.specialization = new_spec

    # The payroll number is a REGISTER_WORKERS edit, not a director-only one.
    # It used to sit in the full-authority branch below, beside the pay rates,
    # which left the HR manager unable to correct a number she had typed
    # herself a minute earlier -- and she is the person who now enters
    # everybody: «теперь у нас HR всех регистрирует» (owner, 21.08.2026).
    # What keeps her off a foreman's card is _assert_can_manage above: the
    # rank ladder, not the list of fields.
    if data.unique_code:
        new_code = normalized_worker_code(data.unique_code)
        if new_code != worker.unique_code:
            # The same advisory lock create_worker_manually takes, for the same
            # reason: the unique index would catch a concurrent registration
            # landing on this number, but only as a 409 nobody can explain.
            await db.execute(
                text("SELECT pg_advisory_xact_lock(:key)"), {"key": _WORKER_CODE_LOCK_KEY}
            )
            conflict = await code_conflict_detail(db, new_code)
            if conflict:
                raise HTTPException(status_code=409, detail=conflict)
            changes.append(f"ID-код з '{worker.unique_code}' на '{new_code}'")
            worker.unique_code = new_code

    # The start date, on the same authority again -- if a start slipped by a
    # week that is not a reason to enter the person a second time. A date in
    # the past is stored as NULL: they are here now, and every roster reads
    # this column, so the cheapest thing it can hold is nothing.
    if "starts_on" in data.model_fields_set:
        new_start = data.starts_on
        if new_start is not None and new_start <= today_kyiv():
            new_start = None
        if new_start != worker.starts_on:
            old = worker.starts_on.strftime("%d.%m.%Y") if worker.starts_on else "вже працює"
            now = new_start.strftime("%d.%m.%Y") if new_start else "вже працює"
            changes.append(f"дата виходу: '{old}' на '{now}'")
            worker.starts_on = new_start

    # Contacts, on the same authority as the number. Omitted means "leave
    # alone" and null means "clear it" -- the model_fields_set contract the
    # stealth pair below uses, and for the same reason: an empty phone is a
    # state to reach deliberately when a number turns out to be somebody
    # else's, not something a posts-only save should do by omission.
    for field, label in (("phone", "телефон"), ("email", "пошту")):
        if field not in data.model_fields_set:
            continue
        raw = (getattr(data, field) or "").strip()
        value = (raw.lower() if field == "email" else raw) or None
        if value == getattr(worker, field):
            continue
        if value is not None:
            conflict = await contact_conflict_detail(db, field, value, worker.id)
            if conflict:
                raise HTTPException(status_code=409, detail=conflict)
        changes.append(f"{label}: '{getattr(worker, field) or '—'}' на '{value or '—'}'")
        setattr(worker, field, value)

    if _has_full_authority(current_user):
        if worker.hourly_rate != data.hourly_rate or worker.rate_solder != data.rate_solder:
            changes.append("фінансові ставки")
        worker.hourly_rate = data.hourly_rate
        worker.rate_solder = data.rate_solder
        worker.rate_weld = data.rate_weld
        worker.rate_assemble = data.rate_assemble

    # «Може відмічати себе» is a workflow switch, not a stealth level, so it is
    # deliberately NOT behind the director-only gate below: whoever may edit
    # this profile at all may decide it, and that ladder was already applied by
    # _assert_can_manage at the top of this function.
    if data.can_mark_self is not None:
        if bool(worker.can_mark_self) != data.can_mark_self:
            changes.append(f"може відмічати себе: {'Так' if data.can_mark_self else 'Ні'}")
        worker.can_mark_self = data.can_mark_self

    # Stealth is the DIRECTOR'S switch: it used to sit inside a super_admin-only
    # branch, so a director toggling it in the dossier had the change silently
    # dropped. Codes and rates above used to be super_admin-only for the same
    # bad reason and now share this one boundary. None means "not in this
    # payload" -- only fields the caller actually sent are judged or written.
    # The level NUMBERS were swapped in batch 10, on the owner's instruction:
    # they now climb with how much is hidden, so 3 is the most thorough. The
    # columns did not move -- a number is a label on a combination of flags,
    # and `is_hidden` alone is still what hides a person everywhere.
    stealth_labels = {
        "is_hidden": "рівень 3, повний",
        "is_hidden_from_status": "рівень 1, статуси бригадирів",
        "show_in_status_when_hidden": "рівень 2, видимий лише у статусах",
        # Not a level at all -- a separate axis, judged by the same authority
        # and written in the same breath. See get_public_leaderboard.
        "is_hidden_from_rating": "поза рейтингом",
    }
    requested_stealth = {
        field: value for field in stealth_labels if (value := getattr(data, field)) is not None
    }
    # For the flags above, None means "not in this payload". For a date and a
    # free-text reason it cannot: None is also how the dossier says «безстроково»
    # and «без причини». model_fields_set is the only thing that separates
    # "sent as null" from "not sent at all".
    sent_until = "stealth_until" in data.model_fields_set
    sent_reason = "stealth_reason" in data.model_fields_set

    if requested_stealth or sent_until or sent_reason:
        if not _has_full_authority(current_user):
            raise HTTPException(status_code=403, detail="Стелс-режим може змінювати лише директор")

        new_reason = (
            (data.stealth_reason or "").strip() if sent_reason else (worker.stealth_reason or "")
        )
        new_until = data.stealth_until if sent_until else worker.stealth_until
        # The state this payload ASKS for, computed before anything is written.
        # Judging the worker object after mutating it would leave a rejected
        # edit sitting dirty in the session, to fail at some later flush -- far
        # from here and unable to explain itself.
        #
        # Rating exclusion is deliberately not part of the test: it keeps a
        # name off one board, it does not hide a person from the plant.
        is_stealthed = bool(
            requested_stealth.get("is_hidden", worker.is_hidden)
            or requested_stealth.get("is_hidden_from_status", worker.is_hidden_from_status)
        )

        # The reason used to be mandatory here and in ck_workers_stealth_reason
        # under it. The owner dropped that in batch 13: hiding somebody is
        # usually urgent and always logged -- AdminActionLog names who did it
        # and when either way -- and a required field only bought a second
        # attempt with the word «треба» typed into it.
        if new_until and new_until < today_kyiv():
            # A deadline already in the past would hide the person until the
            # 03:00 job runs and then quietly un-hide them — a state nobody asked
            # for and nobody would understand while looking at it.
            raise HTTPException(status_code=422, detail="Термін стелсу вже минув")

        stealth_changes = []
        for field, value in requested_stealth.items():
            if getattr(worker, field) != value:
                stealth_changes.append(
                    f"стелс-режим ({stealth_labels[field]}): {'Увімкнено' if value else 'Вимкнено'}"
                )
            setattr(worker, field, value)

        if is_stealthed:
            if new_reason != (worker.stealth_reason or ""):
                stealth_changes.append(
                    f"причина стелсу: «{new_reason}»" if new_reason else "прибрано причину стелсу"
                )
            if new_until != worker.stealth_until:
                stealth_changes.append(
                    f"термін стелсу: до {new_until.isoformat()}"
                    if new_until
                    else "стелс безстроково"
                )
            # NULL, never "": the column is nullable and every reader treats
            # absence as "no reason given". An empty string would print as an
            # empty quote on the roster card.
            worker.stealth_reason = new_reason or None
            worker.stealth_until = new_until
            if stealth_changes:
                # Author and timestamp describe the stealth that is in force
                # NOW, so they are re-stamped every time it is reconfigured --
                # the person who last narrowed a hidden worker's exposure is
                # who the card should name.
                worker.stealth_set_by_id = current_user.id
                worker.stealth_set_at = now_kyiv()
        else:
            # Every stealth flag is off, so the reason, the deadline and the
            # author describe nothing. Cleared rather than kept: the card reads
            # them as "why this person is hidden", and they are not. The history
            # survives in AdminActionLog.
            if worker.stealth_reason or worker.stealth_until:
                stealth_changes.append("знято причину та термін стелсу")
            worker.stealth_reason = None
            worker.stealth_until = None
            worker.stealth_set_by_id = None
            worker.stealth_set_at = None

        changes.extend(stealth_changes)

    if changes:
        db.add(
            AdminActionLog(
                admin_name=current_user.full_name,
                action_type="Профіль",
                description=f"Змінено профіль '{worker.full_name}': " + ", ".join(changes),
            )
        )
    await db.commit()


async def update_worker_role(
    db: AsyncSession,
    worker_id: int,
    new_role: str,
    current_user: Worker,
    background_tasks: BackgroundTasks | None = None,
) -> Worker:
    """
    The ONLY writer of workers.system_role.

    Until now no endpoint ever wrote the column, so "demoting" a director in
    the dossier changed their specialization label while the director access
    stayed — the frontend then trusted a stale localStorage role on top of it.
    The rules: you assign only roles below your own and only to people below
    you — but a full-authority actor (director and up) counts their own tier as
    reachable, so one director may demote another and hand out «Директор»
    itself. Every change bumps token_version, so the person's live cookie dies
    with the old role.

    A promotion into a password role used to be refused outright until the
    person's Telegram was linked. It was the wrong wall: linking Telegram means
    proving yourself to the bot with a password, and a shop-floor worker has
    none — so the refusal guarded a door whose far side was a fifteen-minute
    lockout, and the plant could not appoint an HR manager at all (owner
    report, 19.08.2026). The second factor is still mandatory to *use* the
    account — get_current_user and process_auth_request both refuse without it
    — but it is now something the person completes on their way in, with a
    password issue_temp_password gave them, rather than a precondition their
    director cannot satisfy.

    Your OWN role is the one exception, and it is narrow: a full-authority
    actor may move sideways within their own rank and nowhere else. «Директор»
    and «Керівник» share rank 6, so that swap gains nothing and costs nothing —
    yet it was refused outright, leaving the only «Керівник» on the plant with
    no way to become «Директор» at all (owner report, 19.08.2026). Downward is
    still forbidden, and that is the point of the rule: nobody may strip their
    own authority and leave the plant with no one able to give it back.
    """
    res = await db.execute(select(Worker).where(Worker.id == worker_id))
    worker = res.scalar_one_or_none()
    if not worker:
        raise HTTPException(status_code=404, detail="Співробітника не знайдено")

    if not known_role(new_role):
        raise HTTPException(status_code=422, detail="Невідома роль")
    actor_rank = role_rank(current_user.system_role)

    # Before _assert_can_manage: its self-edit allowance is for profile fields,
    # and the rank ladder below reads "may I hand this out", not "to whom".
    # Sideways within your own rank is the whole of what is allowed here.
    if worker.id == current_user.id and not (
        _has_full_authority(current_user) and role_rank(new_role) == actor_rank
    ):
        raise HTTPException(
            status_code=403,
            detail="Власну роль можна змінити лише на рівну за рівнем — "
            "знизити чи підвищити її може лише інший керівник",
        )
    _assert_can_manage(current_user, worker)

    if _has_full_authority(current_user):
        if role_rank(new_role) > actor_rank:
            raise HTTPException(status_code=403, detail="Не можна призначити роль, вищу за вашу")
    elif role_rank(new_role) >= actor_rank:
        raise HTTPException(
            status_code=403, detail="Не можна призначити роль, рівну вашій або вищу"
        )

    if new_role == worker.system_role:
        return worker

    old_role = worker.system_role
    worker.system_role = new_role
    # Revocation: the victim's cookie carries the old version and 401s on its
    # next request — a demoted director does not coast on a 12 h cookie.
    worker.token_version = (worker.token_version or 0) + 1

    # The notice the person will see when they next sign in. Not for the actor:
    # they are the one who just did it. It has to be a column rather than a
    # toast because the bump on the line above has already killed the session
    # any toast would have been drawn in.
    if worker.id != current_user.id:
        worker.role_notice_from = old_role
        worker.role_notice_at = now_kyiv()

    db.add(
        AdminActionLog(
            admin_name=current_user.full_name,
            action_type="Ролі",
            # role_label, not ROLE_TRANSLATIONS: a bundle the director invented
            # last week has no entry in the trade dictionary, and the log line
            # is the only place the change is written down.
            description=(
                f"Змінено роль '{worker.full_name}': "
                f"{role_label(old_role)} → {role_label(new_role)}"
            ),
        )
    )
    await db.commit()
    await db.refresh(worker)

    # Queued after the commit: the role change is decided, and a Telegram that
    # is down must not undo it. Only reaches the people who already have a chat
    # — everyone else is told by role_notice_from when they next sign in.
    if background_tasks is not None and worker.tg_chat_id:
        background_tasks.add_task(
            telegram_service.send_message,
            worker.tg_chat_id,
            f"🔔 <b>Вашу роль змінено</b>\n\n"
            f"{html.escape(role_label(old_role))} → "
            f"<b>{html.escape(role_label(new_role))}</b>\n\n"
            f"Змінив: {html.escape(current_user.full_name)}\n"
            f"Щоб продовжити роботу, увійдіть у систему заново.",
            context="TG ROLE",
        )

    logger.info(
        "[РОЛІ] %s: %s -> %s (%s)",
        worker.full_name,
        old_role,
        new_role,
        current_user.full_name,
    )
    return worker


# Digits, not letters: this code is read aloud across a shop floor and typed on
# a tablet keyboard, and its whole life is one login — must_change_password
# forces it out on first use. Six of them still cost an attacker more than the
# three guesses the Redis lockout allows.
_TEMP_PASSWORD_DIGITS = 6


async def issue_temp_password(
    db: AsyncSession,
    worker_id: int,
    current_user: Worker,
    background_tasks: BackgroundTasks | None = None,
) -> str:
    """
    Give somebody the first password of their management life. Returns it once.

    Nothing in the system could do this before: `change_own_pin` needs the
    current password, and `create_worker` writes `password_hash=None`. Every
    manager on the plant got theirs typed straight into the database, which is
    why a newly promoted HR manager had no way in at all — the bot asks for a
    password to prove who you are before it will link your Telegram.

    The plaintext is returned to the caller and NOWHERE else: not to the log,
    not to AdminActionLog, not to Telegram. What is written down is that a
    password was issued, by whom, for whom.
    """
    res = await db.execute(select(Worker).where(Worker.id == worker_id))
    worker = res.scalar_one_or_none()
    if not worker:
        raise HTTPException(status_code=404, detail="Співробітника не знайдено")

    # Yourself is not a special case to be handled, it is a different action:
    # POST /foreman/change-pin, which asks for the password you already have.
    # Allowing it here would let anyone holding MANAGE_SYSTEM mint themselves a
    # fresh credential without proving they hold the old one.
    if worker.id == current_user.id:
        raise HTTPException(
            status_code=400,
            detail="Власний пароль змінюють у своєму кабінеті, а не через видачу тимчасового",
        )
    _assert_can_manage(current_user, worker)

    # A plain worker signs in by scanning the tablet's QR code and has no
    # password login to hand a password to. Issuing one would write a
    # credential nothing ever checks.
    if worker.system_role not in password_2fa_roles():
        raise HTTPException(
            status_code=409,
            detail="Пароль потрібен лише тим, хто входить із паролем — "
            "спочатку призначте керівну роль",
        )

    code = "".join(secrets.choice(string.digits) for _ in range(_TEMP_PASSWORD_DIGITS))
    worker.password_hash = hash_secret(code)
    # The legacy column is where an unsalted SHA-256 or an outright plaintext
    # password may still be sitting. A fresh credential must not leave the old
    # one usable beside it.
    worker.pin_code = None
    worker.must_change_password = True
    # Issuing a password is a credential reset, so it revokes like one: whoever
    # is holding a live cookie for this account loses it, which is the point if
    # the reason for the reset was that somebody else had got in.
    worker.token_version = (worker.token_version or 0) + 1

    db.add(
        AdminActionLog(
            admin_name=current_user.full_name,
            action_type="Паролі",
            description=f"Видано тимчасовий пароль для '{worker.full_name}' (№{worker.unique_code})",
        )
    )
    await db.commit()
    await db.refresh(worker)

    # The account almost certainly IS locked: the usual way somebody ends up
    # needing this is three failed guesses in the bot with a password they were
    # never given. A new password behind a fifteen-minute wall is not a repair.
    # Both keys, and both are the account's, not the chat's — see the note on
    # _register_pin_failure in auth_bot.py.
    try:
        await redis_client.delete(f"lockout:{worker.id}", f"fails:{worker.id}")
    except Exception as e:
        # Redis being down must not lose the password that has already been
        # committed. The person waits out the lockout instead, which is the
        # behaviour they had before this function existed.
        logger.warning("[ПАРОЛІ] Не вдалося зняти блокування %s: %s", worker.unique_code, e)

    if background_tasks is not None and worker.tg_chat_id:
        background_tasks.add_task(
            telegram_service.send_message,
            worker.tg_chat_id,
            "🔑 <b>Вам видано тимчасовий пароль</b>\n\n"
            f"Його повідомить особисто {html.escape(current_user.full_name)}.\n"
            "Під час першого входу система попросить придумати власний.\n\n"
            "Якщо ви не очікували цього — негайно повідомте керівництво.",
            context="TG PASSWORD",
        )

    logger.info(
        "[ПАРОЛІ] %s видав тимчасовий пароль %s",
        current_user.full_name,
        worker.unique_code,
    )
    return code


async def code_conflict_detail(db: AsyncSession, code: str) -> str | None:
    """Who holds a payroll number — or None if nobody does.

    Both places that refuse a number used to stop at «вже зайнятий», which is
    unanswerable: the number is not on any roster, because the person holding
    it may well have left. The owner asked for the other half, 20.08.2026:
    «выдает ошибку: у того-то этот номер зарезервирован» — and where they went.
    """
    res = await db.execute(select(Worker).where(Worker.unique_code == code))
    holder = res.scalar_one_or_none()
    if not holder:
        return None
    if holder.archived_at is not None:
        when = to_kyiv(holder.archived_at)
        stamp = when.strftime("%d.%m.%Y") if when else ""
        return (
            f"Табельний номер {code} закріплений за: {holder.full_name} — "
            f"працівника переведено в архів {stamp}. Номер не звільняється."
        )
    return f"Табельний номер {code} вже зайнятий: {holder.full_name}"


async def remove_worker(
    db: AsyncSession, worker_id: int, current_user: Worker, mode: str = "delete"
) -> dict:
    """Take a person off the roster — into the archive, or out of the database.

    The owner, 20.08.2026: «или удалить человека полностью, или в архив».
    The two are genuinely different, and the difference is the payroll number.

    `archive` keeps the row. Every roster stops showing them, reports and
    payroll do not (invariant 3 — a person who left in March is still owed for
    March), and `unique_code` stays theirs for good: the unique index on that
    column reserves it, and `get_next_worker_code_async` reads the table
    unfiltered, so the gap is never offered to a new hire.

    `delete` is what this function always did. The number goes back into
    circulation with the row — the code allocator fills gaps from below — so
    the confirmation on the screen has to say so.
    """
    if mode not in ("archive", "delete"):
        raise HTTPException(status_code=422, detail="Невідома дія над працівником")

    res = await db.execute(select(Worker).where(Worker.id == worker_id))
    worker = res.scalar_one_or_none()
    if not worker:
        raise HTTPException(status_code=404, detail="Співробітника не знайдено")
    if worker.id == current_user.id:
        raise HTTPException(status_code=400, detail="Не можна видалити самого себе")
    _assert_can_manage(current_user, worker)

    # Management is deleted only from the top tier. _assert_can_manage stops
    # peers and superiors, but `hr` ranks BELOW a foreman — without this line a
    # foreman could delete the HR manager's account outright. The old message
    # said «Бригадирам…» while the check also fired on the shift supervisor.
    if worker.system_role in management_roles() and not _has_full_authority(current_user):
        raise HTTPException(
            status_code=403, detail="Відмова: видаляти керівництво може лише директор!"
        )
    if worker.system_role == "super_admin" and worker.id == 1:
        raise HTTPException(status_code=403, detail="Неможливо видалити найпершого Творця!")

    # No manual child deletes, and no except-everything (A-30: the old handler
    # turned every failure into an anonymous 500 with nothing in the log). The
    # schema owns what deletion means now: attendances and work_logs keep their
    # rows with worker_id = NULL (D-3), shifts they ran are orphaned with the
    # whole crew's data intact (D-4), print_logs cascade. An IntegrityError
    # reaches the central CONSTRAINT_MESSAGES handler; anything else reaches
    # the log as itself, with its traceback, and get_db rolls the session back.
    name = str(worker.full_name)
    code = str(worker.unique_code)

    if mode == "archive":
        if worker.archived_at is not None:
            raise HTTPException(status_code=409, detail=f"{name} вже в архіві")
        worker.archived_at = now_kyiv()
        worker.archived_by_id = current_user.id
        db.add(
            AdminActionLog(
                admin_name=current_user.full_name,
                action_type="Архів",
                description=f"Переведено в архів '{name}' (№{code}). "
                f"Табельний номер {code} закріплено за ним назавжди.",
            )
        )
        await db.commit()
        return {"mode": "archive", "full_name": name, "unique_code": code}

    db.add(
        AdminActionLog(
            admin_name=current_user.full_name,
            action_type="Видалення",
            description=f"Видалено співробітника '{name}' (№{code}). "
            f"Табельний номер {code} звільнено.",
        )
    )
    await db.delete(worker)
    await db.commit()
    return {"mode": "delete", "full_name": name, "unique_code": code}


async def restore_worker(db: AsyncSession, worker_id: int, current_user: Worker) -> dict:
    """Bring somebody back out of the archive.

    Without this the archive is a trap: a seasonal hand who comes back in
    spring could not be re-employed under their own number, because the number
    is reserved by the very row that has to be revived to release it.

    Only `archived_at` and its author are cleared. Stealth flags are a separate
    decision and stay exactly as they were — that is the whole reason the
    archive is not another stealth level.
    """
    res = await db.execute(select(Worker).where(Worker.id == worker_id))
    worker = res.scalar_one_or_none()
    if not worker:
        raise HTTPException(status_code=404, detail="Співробітника не знайдено")
    _assert_can_manage(current_user, worker)
    if worker.archived_at is None:
        raise HTTPException(status_code=409, detail=f"{worker.full_name} не в архіві")

    worker.archived_at = None
    worker.archived_by_id = None
    db.add(
        AdminActionLog(
            admin_name=current_user.full_name,
            action_type="Архів",
            description=f"Повернено з архіву '{worker.full_name}' (№{worker.unique_code})",
        )
    )
    await db.commit()
    return {"full_name": str(worker.full_name), "unique_code": str(worker.unique_code)}


async def list_archived_workers(db: AsyncSession) -> list[dict]:
    """Everyone the plant has parted with, newest first.

    The author is resolved here rather than shipped as an id: unlike the
    stealth card, this list is not rendered next to the roster it could look
    the name up in — archived people are exactly the ones the roster omits.
    """
    author = aliased(Worker)
    res = await db.execute(
        select(Worker, author.full_name)
        .outerjoin(author, Worker.archived_by_id == author.id)
        .where(Worker.archived_at.isnot(None))
        .order_by(desc(Worker.archived_at))
    )
    return [
        {
            "id": w.id,
            "unique_code": w.unique_code,
            "full_name": w.full_name,
            "specialization": w.specialization or "",
            "system_role": w.system_role,
            "archived_at": w.archived_at.isoformat() if w.archived_at else None,
            "archived_by": archived_by or "",
        }
        for w, archived_by in res.all()
    ]


async def set_worker_elite(
    db: AsyncSession, worker_id: int, is_elite: bool, current_user: Worker
) -> None:
    res = await db.execute(select(Worker).where(Worker.id == worker_id))
    worker = res.scalar_one_or_none()
    if not worker:
        raise NotFoundError("Співробітника не знайдено")
    # The one write to a worker that skipped the ladder. It changes nothing
    # today -- MANAGE_SYSTEM is held only by director and super_admin, both at
    # the top rank, and full authority covers peers anyway. It stops mattering
    # the moment a role carrying MANAGE_SYSTEM can be created at a lower rank,
    # because handing a peer the control panel is exactly the sideways
    # promotion this guard exists to refuse.
    _assert_can_manage(current_user, worker)
    if worker.system_role not in management_roles():
        # A plain worker has no management session to carry the permission —
        # the switch is only offered for management roles in the UI, and the
        # backend refuses it outright rather than storing a dead flag.
        raise ValidationError("Доступ до Панелі керування можна надати лише керівному складу")
    if worker.is_elite == is_elite:
        return

    worker.is_elite = is_elite
    verb = "Надав" if is_elite else "Відкликав"
    db.add(
        AdminActionLog(
            admin_name=current_user.full_name,
            action_type="Доступ",
            description=f"{verb} доступ до Панелі керування: {worker.full_name}",
        )
    )
    await db.commit()


# How many log rows are returned at once. print_logs is the fastest-growing table
# (a row per printed label), and it used to be read IN FULL, with no date filter
# and no limit, straight into pandas.
# At the plant that would sooner or later have ended in an OOM during a routine export.
MAX_EXPORT_ROWS = 200_000

# How many days are taken when no period is given explicitly.
DEFAULT_EXPORT_DAYS = 90


async def get_logs_dataframe(db: AsyncSession, start_date=None, end_date=None) -> pd.DataFrame:
    """
    Print operation log over a period.

    The period is effectively mandatory: if none is passed we take the last
    DEFAULT_EXPORT_DAYS days rather than all history.
    """
    if end_date is None:
        end_date = today_kyiv()
    if start_date is None:
        start_date = end_date - timedelta(days=DEFAULT_EXPORT_DAYS)

    period_start = start_of_day_kyiv(start_date)
    period_end = start_of_day_kyiv(end_date + timedelta(days=1))

    total = (
        await db.execute(
            select(func.count())
            .select_from(PrintLog)
            .where(PrintLog.timestamp >= period_start, PrintLog.timestamp < period_end)
        )
    ).scalar_one()

    if total > MAX_EXPORT_ROWS:
        raise HTTPException(
            status_code=413,
            detail=(
                f"За вибраний період {total:,} записів — це забагато для одного файлу. "
                f"Звузьте діапазон дат (ліміт — {MAX_EXPORT_ROWS:,})."
            ).replace(",", " "),
        )

    res = await db.execute(
        select(PrintLog, Worker)
        .outerjoin(Worker, PrintLog.worker_id == Worker.id)
        .where(PrintLog.timestamp >= period_start, PrintLog.timestamp < period_end)
        .order_by(PrintLog.timestamp)
    )
    data = []
    for log, worker in res.all():
        local_time = ""
        if log.timestamp:
            dt = (
                log.timestamp.replace(tzinfo=ZoneInfo("UTC"))
                if not log.timestamp.tzinfo
                else log.timestamp
            )
            local_time = dt.astimezone(KYIV_TZ).strftime("%Y-%m-%d %H:%M:%S")
        data.append(
            {
                "ID Операції": log.id,
                # A print with no worker is not always a hole in the data: a
                # trainee has no worker card at all, so the number typed at the
                # printer is the only name this row will ever have. Reading
                # «Видалений/Невідомий» there would send the director looking
                # for a worker who never existed.
                "Код співробітника": worker.unique_code if worker else (log.trainee_code or "???"),
                "Співробітник": worker.full_name
                if worker
                else (f"Стажер {log.trainee_code}" if log.trainee_code else "Видалений/Невідомий"),
                "Час": local_time,
                "Роль": ROLE_TRANSLATIONS.get(log.role, log.role),
                "Кількість етикеток": log.amount,
            }
        )
    return pd.DataFrame(data)


async def get_workers_dataframe(db: AsyncSession) -> pd.DataFrame:
    res = await db.execute(select(Worker))
    data = [
        {
            "Унікальний код": w.unique_code,
            "ПІБ": w.full_name,
            "Email": w.email,
            "Телефон": w.phone,
            "Роль в системі": ROLE_TRANSLATIONS.get(w.system_role, w.system_role),
            "Спеціалізація": ROLE_TRANSLATIONS.get(w.specialization, w.specialization)
            if w.specialization
            else "-",
        }
        for w in res.scalars().all()
    ]
    return pd.DataFrame(data)


async def get_stats_dataframe(db: AsyncSession) -> pd.DataFrame:
    """
    Print totals by person and role.

    Aggregated in SQL, not in pandas. This used to read ALL of print_logs --
    a row per label for the plant's entire history -- and only then run a
    groupby. Now the database returns as many rows as there are
    worker+role pairs, regardless of how big the log is.
    """
    # Grouping by the column itself rather than by coalesce(...): Postgres matches the
    # GROUP BY expression against the SELECT expression character by character, and
    # SQLAlchemy substitutes DIFFERENT parameters for two identical coalesce calls --
    # so the database refuses with a GroupingError. NULLs group together without
    # coalesce anyway, so the label for deleted workers is applied on the Python side.
    res = await db.execute(
        select(
            Worker.full_name,
            PrintLog.role,
            func.sum(PrintLog.amount).label("amount"),
        )
        .outerjoin(Worker, PrintLog.worker_id == Worker.id)
        .group_by(Worker.full_name, PrintLog.role)
        .order_by(func.sum(PrintLog.amount).desc())
    )
    rows = res.all()
    if not rows:
        return pd.DataFrame(columns=["Співробітник", "Роль", "Всього надруковано (шт)"])

    return pd.DataFrame(
        [
            {
                "Співробітник": full_name or "Видалений/Невідомий",
                "Роль": ROLE_TRANSLATIONS.get(role, role),
                "Всього надруковано (шт)": int(amount or 0),
            }
            for full_name, role, amount in rows
        ]
    )


async def _gather_consolidated_attendance(db: AsyncSession, shifts) -> dict:
    """One merged attendance record per worker across the day's shifts."""
    shift_ids = [s.id for s in shifts]
    a_res = await db.execute(
        select(Attendance, Worker)
        # Outer join (invariant 3): worker_id goes SET NULL on deletion (D-3),
        # and an inner join dropped a deleted person's hours from the export.
        .outerjoin(Worker, Attendance.worker_id == Worker.id)
        .where(Attendance.shift_id.in_(shift_ids))
    )
    attendances = a_res.all()
    # as_aware/EPOCH instead of datetime.min: a naive bound next to a timestamptz
    # crashed sorted() with a TypeError as soon as one shift had no submitted_at.
    # A draft (preview mode) has no submitted_at yet -- its freshest autosave
    # stands in, so its marks still order against closed statements sensibly.
    shift_time_map = {s.id: as_aware(s.submitted_at or s.last_activity_at) for s in shifts}

    # Foreman names for the «Коментарі» column: every note is prefixed with
    # who wrote it, since several foremen may comment on the same person.
    f_res = await db.execute(
        select(Worker.id, Worker.full_name).where(
            Worker.id.in_({s.foreman_id for s in shifts if s.foreman_id})
        )
    )
    foreman_names = dict(f_res.all())
    shift_foreman_map = {s.id: foreman_names.get(s.foreman_id, "Невідомо") for s in shifts}

    worker_attendances = {}
    for att, worker in attendances:
        # Deleted workers pool into one row: SET NULL erases which worker it
        # was, the same convention the output sheet uses for work_logs.
        wid = worker.id if worker else f"deleted:{att.worker_id}"
        if wid not in worker_attendances:
            worker_attendances[wid] = {
                "Працівник": worker.full_name if worker else "Видалений працівник",
                "Спеціалізація": (worker.specialization or worker.system_role) if worker else "-",
                "records": [],
                "comments": [],
            }
        comment = getattr(att, "comment", None)
        if comment:
            worker_attendances[wid]["comments"].append(
                f"{shift_foreman_map.get(att.shift_id, 'Невідомо')}: {comment}"
            )
        worker_attendances[wid]["records"].append(
            {
                "is_present": att.is_present,
                "hours": att.hours,
                "minutes": getattr(att, "minutes", 0),
                "absence_reason": getattr(att, "absence_reason", None),
                "submitted_at": shift_time_map.get(att.shift_id, EPOCH),
                # The submitting foreman's own auto row -- outranked by any
                # manual mark inside core.timesheet, not here.
                "is_auto": att.is_auto_self,
                # The director's override stamp, carried for core.timesheet to
                # act on. Missing it here would make this export disagree with
                # the 17:40 one about a day the director had already settled --
                # the exact divergence this shared rule exists to prevent.
                "locked_at": getattr(att, "locked_at", None),
            }
        )

    # core.timesheet, not a local copy: this export and the automated 17:40 one are
    # the same day's payroll figures in two documents, and they each used to
    # implement the rule themselves.
    consolidated_att = {}
    for wid, w_data in worker_attendances.items():
        paid = consolidate_attendance(w_data["records"])
        if paid:
            consolidated_att[wid] = {**w_data, **paid}
    return consolidated_att


async def _consolidated_output_rows(db: AsyncSession, shift_ids: list) -> list[dict]:
    """The «Виробіток» rows for a set of shifts.

    This used to be a third private copy of the merge — the same `+=` across
    every foreman's rows, with no is_defect filter, as the evening export and
    the phase chart carried. Three copies is how a doubled figure survives:
    every screen agreed with every other, because all three were wrong in the
    same direction. It now calls the one implementation, so the director's
    manual «Виробіток» download cannot drift from the file the plant is sent.
    """
    # Imported inside the function, not at module level: export_job pulls in the
    # Drive and Telegram clients, and admin_service is imported by routers that
    # have no business waking those up to answer a roster request.
    from services.export_job import consolidate_shift_logs

    return await consolidate_shift_logs(db, shift_ids)


def _attendance_sheet_rows(consolidated_att: dict) -> list[dict]:
    """The «Явка» rows a director reads: status and hours in Ukrainian."""
    att_data = []
    reason_map = {
        "sick": "Лікарняний",
        "vacation": "Відпустка",
        "personal": "Відгул",
        "truancy": "Прогул",
    }
    for data in consolidated_att.values():
        att_data.append(
            {
                "Працівник": data["Працівник"],
                "Спеціалізація": ROLE_TRANSLATIONS.get(
                    data["Спеціалізація"], data["Спеціалізація"]
                ),
                "Явка": "Так"
                if data["is_present"]
                else reason_map.get(data["absence_reason"], "Прогул"),
                "Відпрацьовані години": (
                    f"{data['hours']} год"
                    + (f" {data['minutes']} хв" if data["minutes"] > 0 else "")
                )
                if data["is_present"]
                else "-",
                # Every foreman's note, each prefixed with its author. Appended
                # last so the sheet's positional styling (status colours on C,
                # hours warning on D) keeps pointing at the same columns.
                "Коментарі": "; ".join(data.get("comments", [])),
            }
        )
    return att_data


async def _day_shifts(db: AsyncSession, target_date: date, include_drafts: bool) -> list:
    """The day's shifts feeding a merge; 404 when the day has nothing to merge.

    Final mode reads submitted statements only. Preview mode (include_drafts)
    also pulls shifts still in draft -- the director's intermediate merge shows
    the day as it stands, clearly labelled, before anyone pressed submit.
    """
    statuses = ["draft", "closed", "exported"] if include_drafts else ["closed", "exported"]
    s_res = await db.execute(
        select(Shift).where(Shift.date == target_date, Shift.status.in_(statuses))
    )
    shifts = list(s_res.scalars().all())
    if not shifts:
        detail = (
            "Змін за цю дату не знайдено"
            if include_drafts
            else "Закритих змін за цю дату не знайдено"
        )
        raise HTTPException(status_code=404, detail=detail)
    return shifts


async def get_attendance_rows(
    db: AsyncSession, target_date: date, include_drafts: bool = False
) -> list[dict]:
    """The merged «Явка» sheet rows for one day (the same merge as the exports)."""
    shifts = await _day_shifts(db, target_date, include_drafts)
    consolidated_att = await _gather_consolidated_attendance(db, shifts)
    return _attendance_sheet_rows(consolidated_att)


async def get_output_rows(
    db: AsyncSession, target_date: date, include_drafts: bool = False
) -> list[dict]:
    """The merged «Виробіток» sheet rows for one day."""
    shifts = await _day_shifts(db, target_date, include_drafts)
    return await _consolidated_output_rows(db, [s.id for s in shifts])


async def get_daily_shift_data(db: AsyncSession, target_date: date) -> tuple[list, list]:
    shifts = await _day_shifts(db, target_date, include_drafts=False)

    consolidated_att = await _gather_consolidated_attendance(db, shifts)
    output_rows = await _consolidated_output_rows(db, [s.id for s in shifts])
    return _attendance_sheet_rows(consolidated_att), output_rows
