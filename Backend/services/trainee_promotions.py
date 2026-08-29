"""Trial periods that have run their course, and the one question they raise.

The plant hires people onto trainee posts and, until 27.08.2026, took them off
one by name and by memory. Nobody's job was to notice, so the noticing happened
when payroll did — a trainee is paid the low rate, and the post is what prices
the day (H-2). «Стажер зварник» is the clearest case: after five days there is
nothing left to decide, and the plant went on paying trainee money because no
screen ever said so.

Three parts, in the order they run:

- `open_promotions` — the nightly pass. Counts the qualifying days
  (`core/trainee_policy.py` holds the rule), opens a row per person whose trial
  is over, closes by itself the ones with a single answer, and tells the
  foremen about the rest over Telegram.
- `list_open_promotions` — what the tablet asks for. Every open row, to every
  foreman: whoever answers first answers for all of them.
- `resolve_promotion` — the answer. Changes the post through the same kind of
  journal line an ordinary post change writes, and stamps the row closed.

Since D1 a promotion moves the rights along with the post: every post owns
its base bundle, and `apply_post_rights` resets the person to the new post's
base exactly as a dossier post change would. That cannot smuggle authority
through a tablet — `_choices_for` filters every offer through
`promotion_refusal`, which refuses any post whose base outranks «Працівник».
"""

from typing import Any

from sqlalchemy import Row, Select, and_, func, or_, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from core.errors import ConflictError, NotFoundError, ValidationError
from core.logger import logger
from core.permissions import Permission
from core.schemas import ROLE_TRANSLATIONS
from core.timeutils import now_kyiv
from core.trainee_policy import MIN_MINUTES_PER_DAY, QUALIFYING_DAYS, promotion_refusal
from database.config import AsyncSessionLocal
from database.models import (
    AdminActionLog,
    Attendance,
    Shift,
    Specialization,
    TraineePromotion,
    Worker,
)
from services.admin_rights import apply_post_rights
from services.role_service import workers_with_permission
from services.telegram_service import notify_chats


def _finished_trials_query() -> Select[Any]:
    """Whose trial period has ended, and on which day it ended.

    Two CTEs. The first is every qualifying day for every trainee; the second
    numbers them oldest-first, and the answer is the row where the number
    reaches five. Taking the FIFTH day rather than the latest one is what makes
    `ended_on` mean «the period ended then» — somebody with twenty qualifying
    days finished their trial fifteen days ago, and a row written tonight has
    to say so, because that is how long the plant has been paying the low rate
    to somebody who stopped being a trainee.

    Four conditions decide whether a day counts, and each of them is a way of
    getting this wrong:

    - **the post is a trial post**, by `specializations.is_trainee` rather than
      by the look of its name.
    - **the day was worked IN that post.** Attendance stamps the post held on
      the day (H-2), so a packer of two years moved onto a trial post does not
      finish it the same night on the strength of days worked as a packer. A
      NULL stamp is history from before that column and falls back to the live
      post — the same fallback the salary report makes.
    - **an hour, at least.** Present-with-zero-hours is what a foreman leaves
      behind after ticking the roster and filling the times in later; nobody
      watched anybody work on such a day.
    - **only days since the previous trial period**, if there was one.
      Somebody rehired onto a trial post a year later gets a fresh five days,
      not an instant promotion off the old ones.

    DISTINCT because two foremen may both mark the same person on the same
    date, in two shift rows: that is one day the person was looked at, and the
    owner's rule counts days.
    """
    last_trial = (
        select(func.max(TraineePromotion.ended_on))
        .where(TraineePromotion.worker_id == Worker.id)
        .correlate(Worker)
        .scalar_subquery()
    )
    qualifying = (
        select(Worker.id.label("worker_id"), Shift.date.label("day"))
        .distinct()
        .select_from(Worker)
        .join(
            Specialization,
            and_(
                Specialization.code == Worker.specialization,
                Specialization.is_trainee.is_(True),
            ),
        )
        .join(
            Attendance,
            and_(
                Attendance.worker_id == Worker.id,
                Attendance.is_present.is_(True),
                Attendance.hours * 60 + Attendance.minutes >= MIN_MINUTES_PER_DAY,
                func.coalesce(Attendance.spec_code, Worker.specialization) == Worker.specialization,
            ),
        )
        .join(Shift, Shift.id == Attendance.shift_id)
        .where(
            Worker.archived_at.is_(None),
            # `IS NULL OR >` rather than a COALESCE against a floor date: there
            # is no honest floor to invent, and invariant 2 keeps `date.min`
            # out of this codebase for the same reason.
            or_(last_trial.is_(None), Shift.date > last_trial),
        )
        .cte("qualifying")
    )
    ranked = select(
        qualifying.c.worker_id,
        qualifying.c.day,
        func.row_number()
        .over(partition_by=qualifying.c.worker_id, order_by=qualifying.c.day)
        .label("n"),
    ).cte("ranked")

    return (
        select(
            ranked.c.worker_id,
            ranked.c.day.label("ended_on"),
            Worker.full_name,
            Worker.specialization,
        )
        .join(Worker, Worker.id == ranked.c.worker_id)
        .where(ranked.c.n == QUALIFYING_DAYS)
        .order_by(ranked.c.day, Worker.full_name)
    )


async def finished_trials(db: AsyncSession) -> list[Row[Any]]:
    """Everyone whose trial period is over, whether or not a row exists yet."""
    return list((await db.execute(_finished_trials_query())).all())


def spec_label(code: str) -> str:
    """The post as a person reads it, falling back to whatever was typed in.

    Half this dictionary is seeded English codes and half is Ukrainian typed
    straight into «Довідник посад» — «Стажер паяльщик» is its own label. The
    fallback is not a placeholder; for those rows it is the answer.
    """
    return ROLE_TRANSLATIONS.get(code, code)


async def _choices_for(db: AsyncSession, trial_code: str) -> list[dict[str, str]]:
    """What this trial period may end in, as the tablet will offer it.

    The dictionary's `trainee_next_posts` narrows the list and never widens it:

    - **one post** — that one, and the caller promotes without asking.
    - **several** — exactly those, in dictionary order.
    - **NULL or empty** — every ordinary post.

    Everything then goes through the same `promotion_refusal` the request path
    uses, so a code that has since been retired, renamed or turned into a trial
    post of its own drops out of the list instead of reaching a screen. That is
    the whole answer to the array carrying no foreign key on its elements: the
    dictionary is read at the moment of asking, not at the moment of writing.
    """
    posts = list(
        (
            await db.execute(
                select(Specialization).order_by(Specialization.display_order, Specialization.id)
            )
        )
        .scalars()
        .all()
    )

    trial = next((p for p in posts if p.code == trial_code), None)
    named = set(trial.trainee_next_posts or []) if trial else set()
    # In the order the director drag-ordered the dictionary into, not the order
    # somebody typed into the array — the tablet lists posts one way everywhere.
    candidates = [p for p in posts if p.code in named] if named else posts

    return [
        {"code": p.code, "label": spec_label(p.code)}
        for p in candidates
        if promotion_refusal(
            p.code,
            is_trainee_post=bool(p.is_trainee),
            is_retired=bool(p.is_retired),
            default_role_code=p.default_role_code,
        )
        is None
    ]


async def _apply_promotion(
    db: AsyncSession,
    promotion: TraineePromotion,
    chosen: str,
    *,
    actor: Worker | None,
    actor_name: str,
) -> None:
    """Move the person onto the new post and close the row. No commit.

    Both writers land here — the nightly job for the automatic ones (`actor
    is None`) and a foreman for the rest — so «стажування закінчилось» means
    one thing in the database and reads as one line in the journal whoever
    caused it.

    The rights move with the post (D1): `apply_post_rights` repoints the
    bundle and wipes any personal deviations, in this same transaction. For
    the foreman path its guards run against the foreman; the offers were
    already filtered through `promotion_refusal`, so a refusal here means the
    dictionary changed between the screen and the press — aborting is right.
    """
    worker = None
    if promotion.worker_id is not None:
        worker = (
            await db.execute(select(Worker).where(Worker.id == promotion.worker_id))
        ).scalar_one_or_none()
    if worker is None:
        # The card was deleted between the night and the morning. There is
        # nobody to promote, and the caller decides what to do with the row —
        # a question about a person who no longer exists blocks a tablet.
        raise NotFoundError("Картку працівника видалено — підвищувати нікого")

    old = worker.specialization or "Без посади"
    # Rights first, post second: the reset's guards decide the whole move,
    # and a refusal must leave the row untouched (see apply_post_rights).
    await apply_post_rights(
        db,
        worker,
        new_spec=chosen,
        old_spec_label=spec_label(old),
        new_spec_label=spec_label(chosen),
        actor=actor,
    )
    worker.specialization = chosen

    promotion.resolved_at = now_kyiv()
    promotion.resolved_by_id = actor.id if actor is not None else None
    promotion.resolved_by_name = actor_name
    promotion.chosen_spec = chosen

    db.add(
        AdminActionLog(
            admin_name=actor_name,
            action_type="Посади",
            description=(
                f"Стажування закінчено: '{worker.full_name}' — посада з "
                f"'{spec_label(old)}' на '{spec_label(chosen)}' "
                f"({promotion.qualifying_days} робочих днів, "
                f"з {promotion.ended_on.strftime('%d.%m.%Y')})"
            ),
        )
    )


async def open_promotions() -> int:
    """The nightly pass. Returns how many rows it opened.

    Runs at 00:15, after the archive release and the «Працює з» stamp, and for
    the same reason those run at night: the answer changes with the calendar,
    and the sixth day should already be the sixth day when the first foreman
    unlocks a tablet.

    Re-raises after logging (invariant 22).
    """
    async with AsyncSessionLocal() as db:
        try:
            finished = await finished_trials(db)
            if not finished:
                return 0

            # ON CONFLICT DO NOTHING against the partial unique index rather
            # than select-then-insert (invariant 8). The index says «one OPEN
            # row per person», so a night this job runs twice — a restart, an
            # overlapping catch-up — cannot put the same question on a tablet
            # twice, and what comes back is the rows it really opened.
            opened = (
                await db.execute(
                    pg_insert(TraineePromotion)
                    .values(
                        [
                            {
                                "worker_id": row.worker_id,
                                "worker_name": row.full_name,
                                "spec_code": row.specialization,
                                "qualifying_days": QUALIFYING_DAYS,
                                "ended_on": row.ended_on,
                            }
                            for row in finished
                        ]
                    )
                    .on_conflict_do_nothing(
                        index_elements=["worker_id"],
                        index_where=TraineePromotion.resolved_at.is_(None),
                    )
                    .returning(TraineePromotion.id)
                )
            ).scalars()
            new_ids = list(opened)
            if not new_ids:
                return 0

            rows = list(
                (await db.execute(select(TraineePromotion).where(TraineePromotion.id.in_(new_ids))))
                .scalars()
                .all()
            )

            promoted: list[tuple[TraineePromotion, str]] = []
            to_ask: list[TraineePromotion] = []
            for promotion in rows:
                choices = await _choices_for(db, promotion.spec_code)
                # One answer means there is nothing to ask. Zero means the
                # dictionary named posts that no longer qualify, and that goes
                # to a person too — the alternative is a silent nothing.
                if len(choices) != 1:
                    to_ask.append(promotion)
                    continue
                try:
                    await _apply_promotion(
                        db, promotion, choices[0]["code"], actor=None, actor_name="Система"
                    )
                except NotFoundError:
                    # A deleted card. Nothing to promote and nothing to ask, so
                    # the row goes with it rather than sitting open forever —
                    # and nothing about it is announced, because nothing
                    # happened to anybody.
                    await db.delete(promotion)
                else:
                    promoted.append((promotion, choices[0]["code"]))

            await db.commit()
            logger.info(
                "[СТАЖУВАННЯ] Opened %d promotion(s), %d applied automatically",
                len(new_ids),
                len(promoted),
            )

            await _tell_the_foremen(db, promoted, to_ask)
            return len(new_ids)
        except Exception:
            await db.rollback()
            logger.exception("[СТАЖУВАННЯ] Nightly promotion pass failed")
            raise


async def _tell_the_foremen(
    db: AsyncSession,
    automatic: list[tuple[TraineePromotion, str]],
    to_ask: list[TraineePromotion],
) -> None:
    """One message per night, to whoever hands in shifts.

    By the right and not by the role code, like every audience since the audit
    of 26.08.2026: whoever may submit a report is whoever stands in front of a
    tablet, and that is who the blocking question will be waiting for.
    """
    if not automatic and not to_ask:
        return
    recipients = await workers_with_permission(db, Permission.SUBMIT_REPORTS)
    chat_ids = {a.tg_chat_id for a in recipients}
    if not chat_ids:
        return

    parts = ["🎓 <b>ЗАКІНЧИЛОСЬ СТАЖУВАННЯ</b>"]
    if automatic:
        listed = "\n".join(
            f"• {p.worker_name} — тепер «{spec_label(chosen)}»" for p, chosen in automatic
        )
        parts.append(f"Посаду змінено автоматично:\n{listed}")
    if to_ask:
        listed = "\n".join(f"• {p.worker_name} («{spec_label(p.spec_code)}»)" for p in to_ask)
        parts.append(
            f"Треба обрати посаду — питання чекає на планшеті:\n{listed}\n\n"
            "Хто відповість першим, той відповість за всіх."
        )
    await notify_chats(chat_ids, "\n\n".join(parts))


async def list_open_promotions(db: AsyncSession) -> list[dict[str, Any]]:
    """Every unanswered question, oldest first — the tablet's blocking list.

    Not filtered to the asking foreman's own roster, and that is the point: a
    trainee is watched by whoever is on the floor, brigades swap, and a
    question only one tablet could answer would wait for that tablet. The first
    foreman to answer closes it for everybody, which is why the tablet's
    existing poll is enough to clear the modal on the others.
    """
    rows = list(
        (
            await db.execute(
                select(TraineePromotion)
                .where(TraineePromotion.resolved_at.is_(None))
                .order_by(TraineePromotion.ended_on, TraineePromotion.id)
            )
        )
        .scalars()
        .all()
    )
    return [
        {
            "id": promotion.id,
            "worker_id": promotion.worker_id,
            "worker_name": promotion.worker_name,
            "spec_code": promotion.spec_code,
            "spec_label": spec_label(promotion.spec_code),
            "qualifying_days": promotion.qualifying_days,
            "ended_on": promotion.ended_on.isoformat(),
            "choices": await _choices_for(db, promotion.spec_code),
        }
        for promotion in rows
    ]


async def resolve_promotion(
    db: AsyncSession, promotion_id: int, chosen_spec: str, actor: Worker
) -> dict[str, Any]:
    """A foreman's answer: this trainee is now that."""
    promotion = (
        await db.execute(
            select(TraineePromotion).where(TraineePromotion.id == promotion_id).with_for_update()
        )
    ).scalar_one_or_none()
    if promotion is None:
        raise NotFoundError("Запис про стажування не знайдено")
    # Locked above, so the second of two foremen pressing at the same moment
    # waits here and then reads the first one's answer instead of both writing.
    if promotion.resolved_at is not None:
        raise ConflictError(
            f"Це вже вирішив(ла) {promotion.resolved_by_name}: "
            f"«{spec_label(promotion.chosen_spec or '')}»"
        )

    allowed = {c["code"] for c in await _choices_for(db, promotion.spec_code)}
    if chosen_spec not in allowed:
        # The list on the screen is the list that may be chosen. A code outside
        # it is either a stale tablet or a hand-made request, and the refusal
        # names the rule it broke rather than saying «невідома посада» to
        # somebody who picked a real one.
        spec = (
            await db.execute(select(Specialization).where(Specialization.code == chosen_spec))
        ).scalar_one_or_none()
        if spec is None:
            raise ValidationError("Невідома посада")
        raise ValidationError(
            promotion_refusal(
                spec.code,
                is_trainee_post=bool(spec.is_trainee),
                is_retired=bool(spec.is_retired),
                default_role_code=spec.default_role_code,
            )
            or "Ця посада не входить до переліку для цього стажування"
        )

    try:
        await _apply_promotion(db, promotion, chosen_spec, actor=actor, actor_name=actor.full_name)
        await db.commit()
    except Exception:
        await db.rollback()
        raise

    logger.info(
        "[СТАЖУВАННЯ] %s promoted %s to %s",
        actor.full_name,
        promotion.worker_name,
        chosen_spec,
    )
    return {
        "status": "success",
        "worker_name": promotion.worker_name,
        "chosen_spec": chosen_spec,
        "chosen_label": spec_label(chosen_spec),
    }
