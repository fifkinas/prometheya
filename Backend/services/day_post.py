"""The post a person held on a date: what every attendance writer stamps («Х-12»).

A day is priced by `attendances.spec_code` (audit H-2), and every writer used
to stamp the LIVE `workers.specialization`, whatever date the shift had. So a
director who corrected the hours of a September day of somebody promoted in
November re-priced that day at the new post's rate, and a past trainee day
stopped counting toward the trial (`trainee_stage.stage_days` compares the
stamp). Checked on the plant 16.12.2026: three days had been marked late,
none of them of a person whose post had changed, so no row needs repair.

The rule lives here, once, and every writer of a mark asks it (P-228 D5):

1. Today or later: the live post. Nobody can have held another one yet.
2. A past day that already holds a stamped mark of the person, in any shift
   of the date: that stamp. Several different stamps: the one the pay merge
   takes the day's identity from (`worked_days.days_from_marks`), so the
   write and the payments read agree about the day.
3. A past day with no stamped mark: the post of the last stamped mark before
   it. Unless the card's internship began or ended after that mark and not
   after the day: the post had already changed by then, so the first stamped
   mark after the day says what it changed to, else the live post.
4. No earlier mark at all: the first stamped mark after the day, else the
   live post.

The evidence is the marks themselves, because the card keeps no history of
its post: the two internship dates are the only moves it records.
"""

from collections.abc import Iterable
from datetime import date
from typing import Any

from sqlalchemy import Select, and_, case, select
from sqlalchemy.ext.asyncio import AsyncSession

from core.timeutils import today_kyiv
from database.models import Attendance, Shift, Worker
from services.worked_days import CLOSED


def _stamped() -> Any:
    """A mark that names a post. An empty code is no evidence, as in the merge."""
    return and_(Attendance.spec_code.isnot(None), Attendance.spec_code != "")


def _winner_first() -> tuple[Any, ...]:
    """The order `days_from_marks` takes a day's identity in, best first.

    The merge reads handed-in shifts only, drops the submitter's automatic row
    once anybody marked him by hand (`core.timesheet.manual_records`), then
    takes the latest `submitted_at`. A draft still holds evidence of the post,
    so it is read here too, after every handed-in shift. The latest
    `marked_at`, then the id, settle the ties the merge leaves to row order.
    """
    return (
        case((Shift.status.in_(CLOSED), 0), else_=1),
        Attendance.is_auto_self.asc(),
        Shift.submitted_at.desc().nulls_last(),
        Attendance.marked_at.desc().nulls_last(),
        Attendance.id.desc(),
    )


def _one_mark_each(worker_ids: list[int], *where: Any, by_date: Any = None) -> Select[Any]:
    """One stamped mark per person (`DISTINCT ON`), the first by `by_date`, then the merge's order."""
    order = (by_date,) if by_date is not None else ()
    return (
        select(Attendance.worker_id, Attendance.spec_code, Shift.date)
        .join(Shift, Shift.id == Attendance.shift_id)
        .where(Attendance.worker_id.in_(worker_ids), _stamped(), *where)
        .distinct(Attendance.worker_id)
        .order_by(Attendance.worker_id, *order, *_winner_first())
    )


async def posts_on(db: AsyncSession, worker_ids: Iterable[int], day: date) -> dict[int, str | None]:
    """The post each person held on `day`, by the rule above. Every id is a key.

    One query for today. A past day costs at most four for the whole list,
    however long it is: the day's own marks, the cards, the last mark before
    and the first mark after, each `DISTINCT ON (worker_id)`. A list whose
    every member is marked on the day stops after the first.
    """
    ids = list(dict.fromkeys(worker_ids))
    if not ids:
        return {}
    posts: dict[int, str | None] = dict.fromkeys(ids)

    if day >= today_kyiv():
        rows = await db.execute(select(Worker.id, Worker.specialization).where(Worker.id.in_(ids)))
        posts.update({row.id: row.specialization for row in rows})
        return posts

    # Rule 2: the day's own evidence.
    on_day = await db.execute(_one_mark_each(ids, Shift.date == day))
    found = {row.worker_id: row.spec_code for row in on_day}
    posts.update(found)
    rest = [wid for wid in ids if wid not in found]
    if not rest:
        return posts

    cards = {
        row.id: row
        for row in await db.execute(
            select(
                Worker.id,
                Worker.specialization,
                Worker.internship_started_on,
                Worker.internship_ended_on,
            ).where(Worker.id.in_(rest))
        )
    }
    # Rule 3: the last mark before the day.
    before = {
        row.worker_id: row
        for row in await db.execute(
            _one_mark_each(rest, Shift.date < day, by_date=Shift.date.desc())
        )
    }

    later: list[int] = []
    for wid in rest:
        card = cards.get(wid)
        mark = before.get(wid)
        if mark is None:
            # Rule 4: nothing before the day.
            later.append(wid)
            continue
        moved = card is not None and any(
            on is not None and mark.date < on <= day
            for on in (card.internship_started_on, card.internship_ended_on)
        )
        if moved:
            later.append(wid)
        else:
            posts[wid] = mark.spec_code
    if not later:
        return posts

    after = {
        row.worker_id: row.spec_code
        for row in await db.execute(
            _one_mark_each(later, Shift.date > day, by_date=Shift.date.asc())
        )
    }
    for wid in later:
        card = cards.get(wid)
        posts[wid] = after.get(wid, card.specialization if card else None)
    return posts
