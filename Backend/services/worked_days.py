"""One row per person per day worked, priced by the post held THAT day.

Two features ask the same question and must not answer it twice. Payroll
(`services/director_salary.py`) aggregates the days into a workbook; payments
(`services/payments.py`) marks them off one by one as settled. If the two
counted hours differently, the plant would print one figure and pay another,
and nothing in either would say which was wrong.

So the counting lives here, once. The merge rule itself is older still and
lives in `core/timesheet.py` — the lowest figure on the table wins across
foremen, an absence is zero, a director's override is final — and is not
re-derived anywhere.

What this module adds on top of that rule is the DAY as a unit: which post the
person held on it (`attendances.spec_code`, not the live `workers.specialization`,
because a promotion is not retroactive), and how much that day is worth at a
given pair of rates.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import Row, Select, select
from sqlalchemy.ext.asyncio import AsyncSession

from core.schemas import post_label
from core.timesheet import DEFAULT_RULE, MergeRule, consolidate_attendance, manual_records
from database.models import Attendance, Shift, Specialization, Worker
from services import merge_settings

# Sort floor for shifts not yet submitted: an aware value, so a naive
# datetime.min is never mixed with a timestamptz from the database (otherwise
# sorted() crashes with a TypeError the moment one shift has no submitted_at).
EPOCH = datetime.min.replace(tzinfo=ZoneInfo("UTC"))

# The pooled bucket for marks whose worker row is gone: worker_id goes SET NULL
# on deletion (D-3), so every one of them would otherwise merge into a single
# person. Payroll prints them as «Видалений працівник»; payments never sees
# them, because it is always asked about a worker that still exists.
DELETED = "deleted"

KOPIYKA = Decimal("0.01")

# One row of the marks query: an Attendance and the Worker it belongs to, the
# second of which is None when the card has been deleted — the outer join is
# deliberate (invariant 3). A Row rather than the tuple it unpacks into,
# because that is what db.execute() hands back.
_Mark = Row[Any]

# A day is payable once the shift it belongs to has been handed in. An open
# shift is a foreman still typing.
CLOSED = ("closed", "exported")


@dataclass(frozen=True)
class WorkedDay:
    """One person, one date, one settled figure."""

    worker_id: int | str
    work_date: date
    hours: Decimal
    # The dictionary code as it was stamped on the mark, and its Ukrainian
    # label. Empty code means the mark predates the stamp and the person had no
    # post on their card either: priced LOW, printed «Різноробочий».
    spec_code: str
    spec_label: str
    worker_name: str
    # Who put this mark on the day, and when («Р-12», the owner, 20.09.2026,
    # item #20). The id rather than the name: this function is pure and reads
    # no database, and payroll — the other caller — has no use for either, so
    # resolving a name here would be a query nobody but «Оплати» asked for.
    #
    # `edited_by_id` when somebody corrected the row, the shift's foreman
    # otherwise, because the foreman who handed the shift in is who marked
    # everybody on it. None on a mark older than the column.
    marked_by_id: int | None = None
    marked_at: datetime | None = None


@dataclass(frozen=True)
class AbsentDay:
    """One person, one date the merge settled as «not here», and why.

    Not a payable unit and never priced — the payments calendar shows these so
    a month reads as a story («хворів тиждень, тому і боргу немає») instead of
    a row of blanks that could equally mean nobody handed a shift in.
    """

    worker_id: int | str
    work_date: date
    # The reason code («sick», «vacation», …) as the mark carries it; the
    # panel owns the labels. No reason recorded means «truancy», which is the
    # same default the foreman tablet applies.
    reason: str


def _daily_records(shifts: Sequence[Shift], attendances: Sequence[_Mark]) -> dict:
    """Group attendance by (worker, day), each entry carrying its report time."""
    # Look a shift up by id through a dict rather than scanning linearly in a loop.
    # Keyed by `int | None` only to satisfy Attendance.shift_id's declared
    # type; a shift always has an id by the time it is read back.
    shift_by_id: dict[int | None, Shift] = {s.id: s for s in shifts}
    shift_time_map: dict[int | None, datetime] = {s.id: s.submitted_at or EPOCH for s in shifts}
    daily_records: dict = {}

    for att, w in attendances:
        shift = shift_by_id.get(att.shift_id)
        if not shift:
            continue

        # Deleted workers pool per day under one id (D-3): SET NULL erases
        # which worker it was. «Різноробочий» prices them at the LOW rate —
        # under-guessing pay is recoverable, over-guessing is not.
        wid = w.id if w else DELETED
        # The post stamped on the mark itself, when there is one: the live
        # workers.specialization moves on promotion, and a raise given on the
        # 15th must not reprice the 1st (H-2). The live post is the fallback,
        # for rows older than the stamp.
        day_code = att.spec_code or (w.specialization if w and w.specialization else "")
        key = (wid, shift.date)
        daily_records.setdefault(key, []).append(
            {
                "worker_id": wid,
                "hours": att.hours,
                "minutes": getattr(att, "minutes", 0),
                "is_present": att.is_present,
                # The submitting foreman's own auto row: discarded by
                # manual_records() the moment anyone marked him by hand.
                "is_auto": att.is_auto_self,
                # The director's override stamp. Every reader runs the same
                # merge, so a settled day is settled for all of them.
                "locked_at": att.locked_at,
                "absence_reason": getattr(att, "absence_reason", None),
                "submitted_at": shift_time_map.get(att.shift_id, EPOCH),
                "spec": post_label(day_code) if day_code else "Різноробочий",
                # The RAW dictionary code, kept alongside the translated label:
                # the pay rate is decided against specializations.is_high_rate,
                # which stores codes, not labels. Deleted workers price LOW.
                "spec_code": day_code,
                "name": w.full_name if w else "Видалений працівник",
                # «Р-12». The corrector outranks the submitter: a director who
                # reopened the day is the one who answers for what it says now.
                "marked_by_id": att.edited_by_id or shift.foreman_id,
                "marked_at": att.marked_at,
            }
        )

    return daily_records


def days_from_marks(
    shifts: Sequence[Shift], attendances: Sequence[_Mark], rule: MergeRule = DEFAULT_RULE
) -> list[WorkedDay]:
    """Settle every (person, day) down to the one figure that is paid.

    Days come back oldest first per person, which is the order both callers
    want: payroll prints «Стажер паяльщик → Паяльщик» left to right, and the
    payments calendar reads down the month. `rule` is the director's setting
    («Р-22»), loaded once by `load_worked_days`.
    """
    grouped = _daily_records(shifts, attendances)
    days: list[WorkedDay] = []

    # The worker id is str()-ed only for sorting: it is an int for everybody
    # except the pooled DELETED bucket, and int and str do not compare.
    for key in sorted(grouped, key=lambda k: (str(k[0]), k[1])):
        records = grouped[key]
        pool = manual_records(records)
        if not pool:
            continue
        paid = consolidate_attendance(records, rule)
        if not paid or not paid["is_present"]:
            continue
        # Identity from the most recent record OF THAT DAY, which is a
        # different question from how much is paid: a person's name and post
        # are not minimised. Two foremen marking the same person on the same
        # day is what the max() settles; a post change between two days is not
        # its business.
        latest = max(pool, key=lambda x: x["submitted_at"])
        days.append(
            WorkedDay(
                worker_id=latest["worker_id"],
                work_date=key[1],
                # Money math in Decimal end-to-end: float accumulation drifted
                # at the kopiyka level, and pay is the one figure where that
                # difference is a person's money.
                hours=Decimal(paid["hours"]) + Decimal(paid["minutes"]) / 60,
                spec_code=latest["spec_code"],
                spec_label=latest["spec"],
                worker_name=latest["name"],
                # From the same record identity comes from, and for the same
                # reason: «хто відмітив» is a fact about the mark that won, not
                # about the smallest figure the merge chose.
                marked_by_id=latest["marked_by_id"],
                marked_at=latest["marked_at"],
            )
        )

    return days


def absences_from_marks(
    shifts: Sequence[Shift], attendances: Sequence[_Mark], rule: MergeRule = DEFAULT_RULE
) -> list[AbsentDay]:
    """The days the merge settled as absent, with the reason that won.

    The exact mirror of `days_from_marks`, run through the SAME
    `consolidate_attendance`: an absence here is a day that pays nothing there,
    by construction. A separate walk rather than a flag on `WorkedDay`, so the
    payroll path — which shares `days_from_marks` and has no use for absences —
    is not touched (the merge it reads is the merge it has always read).
    """
    grouped = _daily_records(shifts, attendances)
    absences: list[AbsentDay] = []

    for key in sorted(grouped, key=lambda k: (str(k[0]), k[1])):
        records = grouped[key]
        pool = manual_records(records)
        if not pool:
            continue
        settled = consolidate_attendance(records, rule)
        if settled is None or settled["is_present"]:
            continue
        latest = max(pool, key=lambda x: x["submitted_at"])
        absences.append(
            AbsentDay(
                worker_id=latest["worker_id"],
                work_date=key[1],
                reason=settled.get("absence_reason") or "truancy",
            )
        )

    return absences


def _marks_query(
    start_date: date | None, end_date: date | None, worker_ids: list[int] | None
) -> Select:
    query = (
        select(Attendance, Worker)
        # Outer join (invariant 3): worker_id goes SET NULL on deletion (D-3).
        # Pay is the one figure where a dropped row is somebody's money.
        # All marks, not only present ones: an absent mark must be able to
        # outrank a foreman's auto-self presence in the merge — with a SQL
        # pre-filter it never reaches the pool, and a foreman everyone marked
        # absent was still paid his submit-generated 9 hours.
        .outerjoin(Worker, Attendance.worker_id == Worker.id)
        .join(Shift, Shift.id == Attendance.shift_id)
        .where(Shift.status.in_(CLOSED))
    )
    if start_date is not None:
        query = query.where(Shift.date >= start_date)
    if end_date is not None:
        query = query.where(Shift.date <= end_date)
    if worker_ids is not None:
        query = query.where(Attendance.worker_id.in_(worker_ids))
    return query


async def load_worked_days(
    db: AsyncSession,
    start_date: date | None = None,
    end_date: date | None = None,
    *,
    worker_ids: list[int] | None = None,
) -> list[WorkedDay]:
    """Every day worked in the window, settled.

    Both bounds are inclusive and both are optional: payments asks «what does
    this person still have coming, ever» with neither.
    """
    shifts_query = select(Shift).where(Shift.status.in_(CLOSED))
    if start_date is not None:
        shifts_query = shifts_query.where(Shift.date >= start_date)
    if end_date is not None:
        shifts_query = shifts_query.where(Shift.date <= end_date)
    if worker_ids is not None:
        # Only the shifts these people were actually marked in. Asked about one
        # person over their whole history — which is what the payments panel
        # does — the unfiltered version reads every shift the plant has ever
        # closed to build a lookup table with two rows in it.
        shifts_query = shifts_query.where(
            Shift.id.in_(select(Attendance.shift_id).where(Attendance.worker_id.in_(worker_ids)))
        )

    shifts = (await db.execute(shifts_query)).scalars().all()
    if not shifts:
        return []

    attendances = (await db.execute(_marks_query(start_date, end_date, worker_ids))).all()
    return days_from_marks(shifts, attendances, await merge_settings.load_rule(db))


async def load_absent_days(
    db: AsyncSession,
    start_date: date | None = None,
    end_date: date | None = None,
    *,
    worker_ids: list[int] | None = None,
) -> list[AbsentDay]:
    """Every day the window settled as absent, with its reason.

    The same shift and mark queries as `load_worked_days`, walked the other
    way. Only the payments calendar asks; the queries stay cheap for the same
    reason they do there — filtered to the shifts these people were marked in.
    """
    shifts_query = select(Shift).where(Shift.status.in_(CLOSED))
    if start_date is not None:
        shifts_query = shifts_query.where(Shift.date >= start_date)
    if end_date is not None:
        shifts_query = shifts_query.where(Shift.date <= end_date)
    if worker_ids is not None:
        shifts_query = shifts_query.where(
            Shift.id.in_(select(Attendance.shift_id).where(Attendance.worker_id.in_(worker_ids)))
        )

    shifts = (await db.execute(shifts_query)).scalars().all()
    if not shifts:
        return []

    attendances = (await db.execute(_marks_query(start_date, end_date, worker_ids))).all()
    return absences_from_marks(shifts, attendances, await merge_settings.load_rule(db))


async def closed_shift_exists(db: AsyncSession, start_date: date, end_date: date) -> bool:
    """Whether the period holds any handed-in shift at all.

    Its own question, because «nobody was marked present» and «the period is
    empty» are two different answers and payroll has a different sentence for
    each.
    """
    found = await db.execute(
        select(Shift.id)
        .where(Shift.date >= start_date, Shift.date <= end_date, Shift.status.in_(CLOSED))
        .limit(1)
    )
    return found.scalar_one_or_none() is not None


async def load_high_rate_codes(db: AsyncSession) -> set[str]:
    """The posts on the high rate, as the dictionary holds them right now.

    Codes, never labels: «Стажер паяльщик» contains «паяльщик» and is paid LOW,
    which is exactly the substring match this avoids. Flipping «Висока ставка»
    on a post in the panel is all it takes to change how it is priced.
    """
    res = await db.execute(select(Specialization.code).where(Specialization.is_high_rate.is_(True)))
    return set(res.scalars().all())


def day_amount(
    day: WorkedDay,
    rate_high: Decimal,
    rate_low: Decimal,
    high_codes: set[str],
) -> Decimal:
    """What one day is worth, rounded to the kopiyka.

    Rounded PER DAY, unlike the payroll workbook, which quantizes once over a
    person's whole period. The two can differ by a kopiyka or two over a month,
    and that is the honest answer rather than a bug: a payment is made day by
    day, each one a figure somebody was handed, and re-rounding the total
    afterwards would produce a sum that matches none of them.

    Unknown and legacy codes price LOW: under-guessing pay is recoverable,
    over-guessing is not.
    """
    rate = rate_high if day.spec_code in high_codes else rate_low
    return (day.hours * rate).quantize(KOPIYKA, rounding=ROUND_HALF_UP)
