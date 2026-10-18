"""Where somebody's trial stands: the one count behind the night and three screens.

Batch «Э» (owner, 17.10.2026). The nightly pass (`trainee_promotions.open_promotions`)
and «день N з M» on the person's card, in the «Стажування» list and on the
tablet's roster read the SAME count, built here once: a second copy of the rule
on a screen would one day say «день 5 з 5» about somebody the night does not
think has finished, and the plant would be told two things.

A stage, for one person on a trainee post:

- **starts after the latest CLOSED `trainee_promotions` row** (its `ended_on`),
  or at the beginning of time when there is none. After an extension it starts
  on the ANSWER day instead, when that is later: «продовжити на N днів» means N
  marked days from the answer, so the days marked while the question waited
  are not counted twice (the «Э» review; today, if marked, is day 1). Somebody rehired onto a trial
  post a year later counts fresh days; somebody whose trial was extended counts
  the days after the stage the extension answered.
- **ends at the open row's `ended_on`** when a question is waiting -- the stage
  is over, and the days the person goes on working while nobody answers are
  not days of it.
- **is `required` days long**: the extension's `extended_days` when the latest
  closed row is `extended` and the person has not started a new internship
  since, else the post's own `specializations.trainee_days` (owner's fork 1 of
  17.10.2026, «Продление + дни по посаде»).

A day counts by the rules that have always held (`core/trainee_policy.py`):
present for at least the hour, stamped with the trainee post the person holds
(a NULL stamp is history and falls back to the live post), a DISTINCT shift
date -- two foremen marking one date is one day. Marks, never the calendar: a
weekend mark counts like any other, and an unmarked weekend never ends a stage
(decision 5 -- no weekday logic anywhere).

Nothing here is stored. Changing a post's number, or the post itself, moves
everybody on it from the next read on (owner rule B2: the days belong to the
person, so no counter exists to reset).
"""

from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

from sqlalchemy import CTE, Date, Select, and_, case, cast, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from core.timeutils import to_kyiv
from core.trainee_policy import qualifying_mark
from database.models import Attendance, Shift, Specialization, TraineePromotion, Worker

# `trainee_promotions.outcome` for the third answer, as the CHECK spells it.
OUTCOME_EXTENDED = "extended"
# The plant's calendar: an answer given at 00:30 Kyiv time is that day's answer.
KYIV = "Europe/Kyiv"


def stage_frame(worker_ids: list[int] | None = None) -> CTE:
    """One row per active person on a trainee post: where their stage runs, and how long.

    `since` is the exclusive start (the latest closed row's `ended_on`, or the
    day before an extension's answer when that is later), `until`
    the inclusive end (the open row's `ended_on`), `required` the length. The
    extension columns ride along only when the extension is what sets the
    length, so a screen never prints «продовжено» about a stage it does not
    govern.
    """
    basis = (
        select(
            TraineePromotion.worker_id,
            TraineePromotion.ended_on,
            TraineePromotion.outcome,
            TraineePromotion.extended_days,
            TraineePromotion.extension_reason,
            TraineePromotion.resolved_at,
        )
        .where(
            TraineePromotion.worker_id.isnot(None),
            TraineePromotion.resolved_at.isnot(None),
        )
        .distinct(TraineePromotion.worker_id)
        .order_by(
            TraineePromotion.worker_id,
            TraineePromotion.ended_on.desc(),
            TraineePromotion.id.desc(),
        )
        .subquery("basis")
    )
    waiting = aliased(TraineePromotion, name="waiting")
    # An internship started after the extended stage ended is a new stage on
    # the post's own number: the extension answered a question about the old one.
    extended = and_(
        basis.c.outcome == OUTCOME_EXTENDED,
        basis.c.extended_days.isnot(None),
        or_(
            Worker.internship_started_on.is_(None),
            Worker.internship_started_on <= basis.c.ended_on,
        ),
    )
    query = (
        select(
            Worker.id.label("worker_id"),
            Worker.full_name.label("full_name"),
            Worker.specialization.label("specialization"),
            case((extended, basis.c.extended_days), else_=Specialization.trainee_days).label(
                "required"
            ),
            case(
                (
                    extended,
                    func.greatest(
                        basis.c.ended_on,
                        cast(func.timezone(KYIV, basis.c.resolved_at), Date) - 1,
                    ),
                ),
                else_=basis.c.ended_on,
            ).label("since"),
            case((extended, basis.c.resolved_at)).label("extended_at"),
            case((extended, basis.c.extension_reason)).label("extension_reason"),
            waiting.id.label("open_id"),
            waiting.ended_on.label("until"),
        )
        .select_from(Worker)
        .join(
            Specialization,
            and_(
                Specialization.code == Worker.specialization,
                Specialization.is_trainee.is_(True),
            ),
        )
        .outerjoin(basis, basis.c.worker_id == Worker.id)
        .outerjoin(
            waiting,
            and_(waiting.worker_id == Worker.id, waiting.resolved_at.is_(None)),
        )
        .where(Worker.archived_at.is_(None))
    )
    if worker_ids is not None:
        query = query.where(Worker.id.in_(worker_ids))
    return query.cte("stage")


def stage_days(frame: CTE) -> Select[Any]:
    """Every counted day of every stage in `frame`: (worker_id, day), DISTINCT.

    THE count. The nightly pass ranks these rows and the progress read lists
    them; neither has a second copy of the four conditions.
    """
    return (
        select(frame.c.worker_id.label("worker_id"), Shift.date.label("day"))
        .distinct()
        .select_from(frame)
        .join(
            Attendance,
            and_(
                Attendance.worker_id == frame.c.worker_id,
                qualifying_mark(Attendance),
                func.coalesce(Attendance.spec_code, frame.c.specialization)
                == frame.c.specialization,
            ),
        )
        .join(Shift, Shift.id == Attendance.shift_id)
        .where(
            # `IS NULL OR >` rather than a COALESCE against a floor date: there
            # is no honest floor to invent (invariant 2 keeps `date.min` out).
            or_(frame.c.since.is_(None), Shift.date > frame.c.since),
            or_(frame.c.until.is_(None), Shift.date <= frame.c.until),
        )
    )


def finished_stages_query() -> Select[Any]:
    """Whose stage ended, on which day, after how many days -- the night's question.

    The stage ends on its `required`-th counted day, not the latest one:
    somebody with twenty days on a five-day post finished fifteen days ago, and
    the row written tonight has to say so. A person with an open question is
    skipped -- the question is already on the tablets.
    """
    frame = stage_frame()
    days = stage_days(frame).cte("qualifying")
    ranked = select(
        days.c.worker_id,
        days.c.day,
        func.row_number().over(partition_by=days.c.worker_id, order_by=days.c.day).label("n"),
    ).cte("ranked")
    return (
        select(
            ranked.c.worker_id,
            ranked.c.day.label("ended_on"),
            frame.c.full_name,
            frame.c.specialization,
            frame.c.required,
        )
        .join(frame, frame.c.worker_id == ranked.c.worker_id)
        .where(ranked.c.n == frame.c.required, frame.c.open_id.is_(None))
        .order_by(ranked.c.day, frame.c.full_name)
    )


@dataclass(frozen=True)
class StageProgress:
    """«День N з M» for one person, and what the screens print beside it."""

    days: int
    required: int
    dates: list[date]
    since: date | None
    extended_on: date | None
    reason: str | None
    waiting: bool

    def as_dict(self) -> dict[str, Any]:
        return {
            "days": self.days,
            "required": self.required,
            "dates": [d.isoformat() for d in self.dates],
            "since": self.since.isoformat() if self.since else None,
            "extended_on": self.extended_on.isoformat() if self.extended_on else None,
            "reason": self.reason,
            "waiting": self.waiting,
        }


def _kyiv_date(moment: datetime | None) -> date | None:
    """The plant's calendar day of a moment -- «продовжено 20.10.2026»."""
    return to_kyiv(moment).date() if moment is not None else None


async def progress_of(
    db: AsyncSession, worker_ids: list[int] | None = None
) -> dict[int, StageProgress]:
    """The stage of every active trainee (or of `worker_ids`), by the night's own count.

    Two queries for the whole list -- the frames and the days -- so a roster
    of a hundred people refetched every two minutes pays for the trainees on
    it and nothing per row. Somebody not on a trainee post has no entry.
    """
    if worker_ids is not None and not worker_ids:
        return {}
    frame = stage_frame(worker_ids)
    frames = (await db.execute(select(frame))).all()
    if not frames:
        return {}
    counted = stage_days(frame).subquery("counted")
    dates: dict[int, list[date]] = {}
    for worker_id, day in (
        await db.execute(
            select(counted.c.worker_id, counted.c.day).order_by(counted.c.worker_id, counted.c.day)
        )
    ).all():
        dates.setdefault(worker_id, []).append(day)

    result: dict[int, StageProgress] = {}
    for row in frames:
        days = dates.get(row.worker_id, [])
        result[row.worker_id] = StageProgress(
            days=len(days),
            required=int(row.required),
            dates=days,
            since=row.since,
            extended_on=_kyiv_date(row.extended_at),
            reason=row.extension_reason,
            waiting=row.open_id is not None,
        )
    return result


async def trial_progress(db: AsyncSession, worker_id: int) -> StageProgress | None:
    """«День N з M» for one person; None when they are not on a trainee post."""
    return (await progress_of(db, [worker_id])).get(worker_id)
