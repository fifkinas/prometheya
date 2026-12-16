"""A corrected past day keeps the post it was worked under («Х-12», P-228 D5).

A day is priced by `attendances.spec_code`, and every writer stamped the LIVE
`workers.specialization`, whatever date the shift had. So a director who
corrected the hours of a September day of somebody promoted in November
re-priced that day at the new post's rate, and a past trainee day stopped
counting toward the trial. Checked on the plant 16.12.2026: three days had
been marked late, none of a person whose post had changed.

`services/day_post.posts_on` is the rule now, and every writer asks it.
"""

import uuid
from datetime import timedelta
from decimal import Decimal

import pytest
from sqlalchemy import event, select

from core.timeutils import now_kyiv, today_kyiv
from database.config import engine
from database.models import Attendance, Shift, Specialization
from services import payments
from services.day_post import posts_on
from services.pay_rates import load_pricing
from services.trainee_stage import progress_of
from services.worked_days import hours_amount

pytestmark = [pytest.mark.asyncio, pytest.mark.db]

OVERRIDE_DAY = "/api/v1/director/attendance/override-day"
SYNC = "/api/v1/foreman/sync-shift"


def days_ago(n: int):
    return today_kyiv() - timedelta(days=n)


@pytest.fixture
def make_post(db, pay_rate):
    """A row in «Довідник посад» with a code no other test can be holding."""

    async def _make(stem: str, *, high: bool = False, **kwargs) -> Specialization:
        code = f"x12_{stem}_{uuid.uuid4().hex[:6]}"
        spec = Specialization(
            code=code,
            label_uk=kwargs.pop("label_uk", f"Посада {code}"),
            display_order=kwargs.pop("display_order", 900),
            pay_rate_id=await pay_rate(high=high),
            **kwargs,
        )
        db.add(spec)
        await db.flush()
        return spec

    return _make


@pytest.fixture
def mark(db):
    """One stamped mark of a person on a date, in `foreman`'s shift of that date.

    The stamp is passed in, because what each test is about is a post the card
    no longer says. One shift per foreman per date (`uq_shifts_foreman_date`).
    """

    async def _mark(foreman, person, day, post: str, *, status="closed", hours=9):
        shift = (
            await db.execute(select(Shift).where(Shift.foreman_id == foreman.id, Shift.date == day))
        ).scalar_one_or_none()
        if shift is None:
            shift = Shift(
                foreman_id=foreman.id,
                date=day,
                status=status,
                submitted_at=None if status == "draft" else now_kyiv(),
            )
            db.add(shift)
            await db.flush()
        db.add(
            Attendance(
                shift_id=shift.id,
                worker_id=person.id,
                is_present=True,
                hours=hours,
                minutes=0,
                spec_code=post,
            )
        )
        await db.flush()
        return shift

    return _mark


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


async def _stamps(db, person_id, day) -> set[str | None]:
    rows = await db.execute(
        select(Attendance.spec_code)
        .join(Shift, Shift.id == Attendance.shift_id)
        .where(Attendance.worker_id == person_id, Shift.date == day)
        .execution_options(populate_existing=True)
    )
    return set(rows.scalars().all())


async def _override(client, headers, person_id, day, **extra):
    return await client.put(
        OVERRIDE_DAY,
        headers=headers,
        json={
            "worker_id": person_id,
            "target_date": day.isoformat(),
            "is_present": True,
            "hours": 6,
            "minutes": 0,
            **extra,
        },
    )


# --- (a) the director corrects an old day of somebody promoted since --------


async def test_a_corrected_old_day_keeps_its_post_and_the_preview_is_what_is_paid(
    db, client, make_worker, make_post, mark, auth_cookie, started
):
    low = await make_post("low", high=False)
    high = await make_post("high", high=True)
    foreman = await make_worker("sub_admin")
    director = await make_worker("super_admin")
    person = await make_worker("worker", specialization=low.code)
    day = days_ago(10)
    shift = await mark(foreman, person, day, low.code)
    shift.status = "exported"
    # Promoted today: the card says the better-paid post from now on.
    person.specialization = high.code
    await db.flush()

    pricing = await load_pricing(db, [person.id])
    low_rate = pricing.rate_on(person.id, low.code, day).amount
    high_rate = pricing.rate_on(person.id, high.code, day).amount
    assert low_rate != high_rate, "the two seeded rates must differ for this test to mean anything"

    preview = await _override(client, auth_cookie(director), person.id, day)
    assert preview.status_code == 409, preview.text
    body = preview.json()
    assert body["code"] == "day_exported"
    assert Decimal(str(body["pay_before"])) == hours_amount(Decimal(9), low_rate)
    assert Decimal(str(body["pay_after"])) == hours_amount(Decimal(6), low_rate)

    done = await _override(
        client,
        auth_cookie(director),
        person.id,
        day,
        confirm_correction=True,
        reason="переплутано години",
    )
    assert done.status_code == 200, done.text

    assert await _stamps(db, person.id, day) == {low.code}, "the old day took the new post"
    data = await payments.worker_payments(db, person.id, day)
    [cell] = [d for d in data["days"] if d["date"] == day.isoformat()]
    assert cell["spec_code"] == low.code
    assert Decimal(str(cell["amount"])) == Decimal(str(body["pay_after"]))
    assert len(started) == 1


# --- (b), (c) a past day nobody marked ---------------------------------------


async def test_a_past_day_nobody_marked_takes_the_last_post_before_it(
    db, client, make_worker, make_post, mark, auth_cookie
):
    first = await make_post("first")
    second = await make_post("second")
    now = await make_post("now")
    foreman = await make_worker("sub_admin")
    director = await make_worker("super_admin")
    person = await make_worker("worker", specialization=now.code)
    await mark(foreman, person, days_ago(12), first.code)
    await mark(foreman, person, days_ago(5), second.code)

    resp = await _override(client, auth_cookie(director), person.id, days_ago(10))
    assert resp.status_code == 200, resp.text

    assert await _stamps(db, person.id, days_ago(10)) == {first.code}


async def test_an_internship_move_between_the_mark_and_the_day_takes_the_next_post(
    db, client, make_worker, make_post, mark, auth_cookie
):
    """The card says the post changed on the 11th: the 12th's mark no longer holds."""
    first = await make_post("first")
    second = await make_post("second")
    now = await make_post("now")
    foreman = await make_worker("sub_admin")
    director = await make_worker("super_admin")
    person = await make_worker(
        "worker",
        specialization=now.code,
        internship_started_on=days_ago(20),
        internship_ended_on=days_ago(11),
    )
    await mark(foreman, person, days_ago(12), first.code)
    await mark(foreman, person, days_ago(5), second.code)

    resp = await _override(client, auth_cookie(director), person.id, days_ago(10))
    assert resp.status_code == 200, resp.text

    assert await _stamps(db, person.id, days_ago(10)) == {second.code}


# --- (d) the foreman's own writers on yesterday's shift ----------------------


async def test_a_replay_into_yesterday_keeps_yesterdays_post(
    db, client, make_worker, make_post, mark, make_shift, auth_cookie
):
    """`_upsert_attendance`, and the auto row the same hand-in writes for him."""
    before = await make_post("before")
    after = await make_post("after")
    other = await make_worker("sub_admin")
    foreman = await make_worker("sub_admin", specialization=before.code)
    person = await make_worker("worker", specialization=before.code)
    await mark(other, person, days_ago(3), before.code)
    await mark(other, foreman, days_ago(3), before.code)
    yesterday = await make_shift(foreman, status="draft", date=days_ago(1))
    # Both promoted this morning, before yesterday's book is handed in.
    person.specialization = after.code
    foreman.specialization = after.code
    await db.flush()

    resp = await client.post(
        SYNC,
        headers=auth_cookie(foreman),
        json={
            "shift_date": yesterday.date.isoformat(),
            "foreman_code": "ignored",
            "attendances": [{"worker_id": person.id, "is_present": True, "hours": 8, "minutes": 0}],
            "work_logs": [],
        },
    )
    assert resp.status_code == 200, resp.text

    assert await _stamps(db, person.id, days_ago(1)) == {before.code}
    assert await _stamps(db, foreman.id, days_ago(1)) == {before.code}, "the auto row"


async def test_a_live_mark_into_yesterdays_shift_keeps_yesterdays_post(
    db, client, make_worker, make_post, mark, make_shift, auth_cookie
):
    before = await make_post("before")
    after = await make_post("after")
    other = await make_worker("sub_admin")
    foreman = await make_worker("sub_admin")
    person = await make_worker("worker", specialization=after.code)
    await mark(other, person, days_ago(3), before.code)
    yesterday = await make_shift(foreman, status="draft", date=days_ago(1))

    resp = await client.put(
        f"/api/v1/foreman/shift/{yesterday.id}/attendance/{person.id}",
        headers=auth_cookie(foreman),
        json={"is_present": True, "hours": 7, "minutes": 0},
    )
    assert resp.status_code == 200, resp.text

    assert await _stamps(db, person.id, days_ago(1)) == {before.code}


# --- (e) today is today -------------------------------------------------------


async def test_todays_mark_takes_todays_post(
    db, client, make_worker, make_post, mark, make_shift, auth_cookie
):
    """Rule 1 is the old behaviour, kept: a mark of yesterday says nothing about today."""
    before = await make_post("before")
    after = await make_post("after")
    other = await make_worker("sub_admin")
    foreman = await make_worker("sub_admin")
    person = await make_worker("worker", specialization=after.code)
    await mark(other, person, days_ago(1), before.code)
    today = await make_shift(foreman, status="draft")

    resp = await client.put(
        f"/api/v1/foreman/shift/{today.id}/attendance/{person.id}",
        headers=auth_cookie(foreman),
        json={"is_present": True, "hours": 7, "minutes": 0},
    )
    assert resp.status_code == 200, resp.text

    assert await _stamps(db, person.id, today_kyiv()) == {after.code}


# --- (f) a corrected trainee day still counts toward the trial ----------------


async def test_a_corrected_trainee_day_still_counts_in_the_stage(
    db, client, make_worker, make_post, mark, auth_cookie
):
    """A mistaken promotion, a correction made meanwhile, the post put back.

    The day corrected while the card named the other post was stamped with
    it, and `trainee_stage.stage_days` stopped counting a day the person
    worked as a trainee.
    """
    trainee = await make_post("trainee", is_trainee=True, trainee_days=5)
    real = await make_post("real")
    foreman = await make_worker("sub_admin")
    director = await make_worker("super_admin")
    person = await make_worker("worker", specialization=trainee.code)
    await mark(foreman, person, days_ago(4), trainee.code)
    await mark(foreman, person, days_ago(3), trainee.code)
    assert (await progress_of(db, [person.id]))[person.id].days == 2

    person.specialization = real.code
    await db.flush()
    resp = await _override(client, auth_cookie(director), person.id, days_ago(4), hours=7)
    assert resp.status_code == 200, resp.text
    person.specialization = trainee.code
    await db.flush()

    assert await _stamps(db, person.id, days_ago(4)) == {trainee.code}
    assert (await progress_of(db, [person.id]))[person.id].days == 2


# --- rule 2: the stamp the pay merge takes its identity from -----------------


async def test_several_stamps_on_the_day_give_the_handed_in_one(db, make_worker, make_post, mark):
    in_draft = await make_post("draft")
    handed_in = await make_post("handed")
    early = await make_worker("sub_admin")
    late = await make_worker("sub_admin")
    person = await make_worker("worker")
    await mark(late, person, days_ago(2), in_draft.code, status="draft")
    await mark(early, person, days_ago(2), handed_in.code)

    assert await posts_on(db, [person.id], days_ago(2)) == {person.id: handed_in.code}


# --- (g) a whole list costs a fixed number of queries ------------------------


async def test_a_list_of_twenty_on_a_past_date_costs_four_queries(db, make_worker, make_post, mark):
    before = await make_post("before")
    on_day = await make_post("onday")
    after = await make_post("after")
    live = await make_post("live")
    foreman = await make_worker("sub_admin")
    day = days_ago(10)
    expected: dict[int, str] = {}
    for n in range(20):
        kind = n % 4
        if kind == 2:
            person = await make_worker(
                "worker",
                specialization=live.code,
                internship_started_on=days_ago(30),
                internship_ended_on=days_ago(11),
            )
        else:
            person = await make_worker("worker", specialization=live.code)
        if kind == 0:
            await mark(foreman, person, day, on_day.code)
            expected[person.id] = on_day.code
        elif kind == 1:
            await mark(foreman, person, days_ago(12), before.code)
            expected[person.id] = before.code
        elif kind == 2:
            await mark(foreman, person, days_ago(12), before.code)
            await mark(foreman, person, days_ago(5), after.code)
            expected[person.id] = after.code
        else:
            expected[person.id] = live.code

    statements: list[str] = []

    def record(conn, cursor, statement, parameters, context, executemany):
        statements.append(statement)

    event.listen(engine.sync_engine, "before_cursor_execute", record)
    try:
        past = await posts_on(db, list(expected), day)
        past_count = len(statements)
        today = await posts_on(db, list(expected), today_kyiv())
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", record)

    assert past == expected
    assert past_count == 4, statements
    assert len(statements) - past_count == 1, "today's path is one query"
    assert set(today.values()) == {live.code}
