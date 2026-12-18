"""«Х-11»: an override that finds the person only in drafts still reaches the timesheet.

Found on the plant 29.10.2026: the owner confirmed a correction of an exported
28.10. The person's only row sat in the owner's own draft, never handed in;
the override locked that row and nothing else, correction №2 went out, and
the calendar, the payroll and the next confirmation all still said
«не відмічено» — every read counts handed-in shifts only (`worked_days.CLOSED`).

The fix applies the «Х-10» rule (`own_shift.target_shift_for`) to that case:
when no held row is in a handed-in shift, the mark also lands where the rule
puts it. These pin the three ways a draft can be the only holder, and that a
person already held in a handed-in shift gets nothing extra.
"""

from decimal import Decimal

import pytest
from sqlalchemy import select

from core.timeutils import today_kyiv
from database.models import AdminActionLog, Attendance, Shift
from services.exported_day import Mark, merged_mark
from services.worked_days import load_worked_days

pytestmark = pytest.mark.asyncio

REASON = "відмітка лишилась у чернетці"


@pytest.fixture
def started(monkeypatch):
    """The background re-export, recorded instead of run: it opens its own
    session, which cannot see this test's transaction."""
    from services import exported_day

    calls: list[tuple] = []
    monkeypatch.setattr(
        exported_day,
        "start_correction_export",
        lambda work_date, actor_name, revision: calls.append((work_date, actor_name, revision)),
    )
    return calls


async def _exported_day(db, make_worker, make_shift) -> Shift:
    """Another foreman's shift of today, already on Drive, holding somebody else."""
    foreman = await make_worker("sub_admin")
    bystander = await make_worker("worker")
    shift = await make_shift(foreman, "exported")
    db.add(Attendance(shift_id=shift.id, worker_id=bystander.id, is_present=True, hours=9))
    await db.flush()
    return shift


def _prefill(shift_id: int, worker_id: int) -> Attendance:
    """The nine-hour row the panel writes on a look: nobody decided it."""
    return Attendance(shift_id=shift_id, worker_id=worker_id, is_present=True, hours=9, minutes=0)


async def _confirmed_override(client, headers, worker_id: int, hours: int = 8):
    resp = await client.put(
        "/api/v1/director/attendance/override-day",
        headers=headers,
        json={
            "worker_id": worker_id,
            "target_date": today_kyiv().isoformat(),
            "is_present": True,
            "hours": hours,
            "minutes": 0,
            "confirm_correction": True,
            "reason": REASON,
        },
    )
    assert resp.status_code == 200, resp.text
    return resp


async def _rows_for(db, worker_id: int) -> list[Attendance]:
    res = await db.execute(
        select(Attendance)
        .where(Attendance.worker_id == worker_id)
        .order_by(Attendance.shift_id)
        .execution_options(populate_existing=True)
    )
    return list(res.scalars().all())


async def _shift(db, shift_id: int) -> Shift:
    res = await db.execute(
        select(Shift).where(Shift.id == shift_id).execution_options(populate_existing=True)
    )
    return res.scalar_one()


async def _assert_the_read_sees(db, worker_id: int, hours: int) -> None:
    """The pay day / calendar read, and the confirmation's «було»."""
    days = await load_worked_days(db, today_kyiv(), today_kyiv(), worker_ids=[worker_id])
    assert [d.hours for d in days] == [Decimal(hours)], "the timesheet still cannot see the mark"
    assert await merged_mark(db, worker_id, today_kyiv()) == Mark(True, hours, 0), (
        "the next confirmation would offer «не відмічено» again"
    )


async def _journal(db, actor) -> str:
    res = await db.execute(
        select(AdminActionLog.description).where(
            AdminActionLog.admin_name == actor.full_name, AdminActionLog.action_type == "Явка"
        )
    )
    return res.scalar_one()


async def test_held_only_in_the_actors_crew_draft_lands_in_management_too(
    db, client, make_worker, make_shift, auth_cookie, started
):
    """The plant's 28.10: the row in the actor's own draft, which has a crew."""
    await _exported_day(db, make_worker, make_shift)
    director = await make_worker("super_admin")
    crew = await make_worker("worker")
    person = await make_worker("worker")
    draft = await make_shift(director, "draft")
    db.add(
        Attendance(
            shift_id=draft.id, worker_id=crew.id, is_present=True, hours=8, edited_by_id=director.id
        )
    )
    db.add(_prefill(draft.id, person.id))
    await db.flush()
    assert await merged_mark(db, person.id, today_kyiv()) is None

    await _confirmed_override(client, auth_cookie(director), person.id)

    await _assert_the_read_sees(db, person.id, 8)
    rows = await _rows_for(db, person.id)
    assert len(rows) == 2
    in_draft = next(r for r in rows if r.shift_id == draft.id)
    assert (in_draft.hours, in_draft.locked_by_id) == (8, director.id), (
        "the draft's copy was left unlocked, and its «Зберегти зміну» would disagree"
    )
    other = next(r for r in rows if r.shift_id != draft.id)
    management = await _shift(db, other.shift_id)
    assert management.is_management is True and management.status == "closed"
    assert other.locked_by_id == director.id
    assert (await _shift(db, draft.id)).status == "draft"
    assert "зміни не здані, також у корекції керівництва; змін: 2" in await _journal(db, director)
    assert started == [(today_kyiv(), director.full_name, 1)]


async def test_held_only_in_another_foremans_draft_lands_in_the_actors_shift_too(
    db, client, make_worker, make_shift, auth_cookie, started
):
    """The senior solderer's case: present only in somebody else's unsubmitted draft."""
    await _exported_day(db, make_worker, make_shift)
    director = await make_worker("super_admin")
    foreman = await make_worker("sub_admin", full_name="Бригадир Чернетки")
    person = await make_worker("worker")
    draft = await make_shift(foreman, "draft")
    db.add(_prefill(draft.id, person.id))
    await db.flush()

    await _confirmed_override(client, auth_cookie(director), person.id, hours=7)

    await _assert_the_read_sees(db, person.id, 7)
    rows = await _rows_for(db, person.id)
    assert len(rows) == 2
    assert next(r for r in rows if r.shift_id == draft.id).locked_at is not None
    own = await _shift(db, next(r.shift_id for r in rows if r.shift_id != draft.id))
    assert own.foreman_id == director.id and own.status == "closed"
    assert (await _shift(db, draft.id)).status == "draft"
    assert (
        "у бригадирів: Бригадир Чернетки - зміни не здані, також у своїй зміні; змін: 2"
        in await _journal(db, director)
    )


async def test_held_only_in_the_actors_look_draft_collapses_into_one_visible_shift(
    db, client, make_worker, make_shift, auth_cookie, started
):
    """No crew, no output: the draft is closed with the person's row, not duplicated."""
    await _exported_day(db, make_worker, make_shift)
    director = await make_worker("super_admin")
    looked_at = await make_worker("worker")
    person = await make_worker("worker")
    draft = await make_shift(director, "draft")
    db.add(_prefill(draft.id, person.id))
    db.add(_prefill(draft.id, looked_at.id))
    await db.flush()

    resp = await _confirmed_override(client, auth_cookie(director), person.id)
    assert "корекція №1" in resp.json()["message"]

    await _assert_the_read_sees(db, person.id, 8)
    rows = await _rows_for(db, person.id)
    assert [r.shift_id for r in rows] == [draft.id]
    assert rows[0].locked_by_id == director.id
    assert (await _shift(db, draft.id)).status == "closed"
    assert await _rows_for(db, looked_at.id) == [], "the untouched prefill survived the collapse"
    management = await db.execute(select(Shift.id).where(Shift.is_management.is_(True)))
    assert management.scalars().all() == []
    assert "зміни не здані, свою чернетку закрито; змін: 1" in await _journal(db, director)


async def test_held_in_a_handed_in_shift_gets_nothing_extra(
    db, client, make_worker, make_shift, auth_cookie, started
):
    """Regression: a visible holder is enough, even next to a draft and a crew."""
    exported = await _exported_day(db, make_worker, make_shift)
    director = await make_worker("super_admin")
    crew = await make_worker("worker")
    person = await make_worker("worker")
    own_draft = await make_shift(director, "draft")
    db.add(
        Attendance(
            shift_id=own_draft.id,
            worker_id=crew.id,
            is_present=True,
            hours=8,
            edited_by_id=director.id,
        )
    )
    db.add(_prefill(exported.id, person.id))
    await db.flush()

    await _confirmed_override(client, auth_cookie(director), person.id, hours=6)

    await _assert_the_read_sees(db, person.id, 6)
    rows = await _rows_for(db, person.id)
    assert [r.shift_id for r in rows] == [exported.id]
    assert rows[0].locked_by_id == director.id
    management = await db.execute(select(Shift.id).where(Shift.is_management.is_(True)))
    assert management.scalars().all() == [], "a visible holder still opened a management row"
    assert (await _shift(db, own_draft.id)).status == "draft"
    journal = await _journal(db, director)
    assert "зміни не здані" not in journal and "змін: 1" in journal
