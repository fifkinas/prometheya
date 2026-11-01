"""
A person who is on the books before they are on the floor.

The owner, 21.08.2026: «выбрать дату когда человек появится у бригадиров».

Until `starts_on` existed there were two states, «в штаті» and «в архіві», so
somebody hired on the 25th for the 1st had to be entered on the 1st — with the
foreman waiting. Entering them early put them on every roster instead, where
they could be marked present for days they did not work.

NULL means «вже працює». That is every row written before the column existed,
so the last test here is the one that matters most: nothing changed for the
plant that already works.
"""

from datetime import timedelta

import pytest
from fastapi import HTTPException

from core.timeutils import today_kyiv
from services.admin_service import create_worker_manually, get_leaderboard_data
from services.foreman_service import assert_worker_on_roster, get_allowed_workers

pytestmark = [pytest.mark.asyncio, pytest.mark.db]


@pytest.fixture
def future_day():
    """A start still ahead, read when the test runs, two days out.

    It was a constant read at import: a suite that crossed midnight turned
    «tomorrow» into today and put the future hire on the roster. Two days keep
    a midnight inside one test from doing the same.
    """
    return today_kyiv() + timedelta(days=2)


@pytest.fixture
def past_day():
    """A day already behind us, read when the test runs."""
    return today_kyiv() - timedelta(days=1)


class NewWorker:
    """What the router's payload looks like to `create_worker_manually`."""

    def __init__(self, full_name="Новий Микола", starts_on=None):
        self.full_name = full_name
        self.specialization = "solderer"
        self.phone = None
        self.email = None
        self.unique_code = None
        self.starts_on = starts_on


async def test_a_future_hire_is_off_the_foremans_roster(db, future_day, make_worker):
    foreman = await make_worker(role="sub_admin")
    working = await make_worker(role="worker", full_name="Працює Петро")
    future = await make_worker(role="worker", full_name="Вийде Василь", starts_on=future_day)

    crew = await get_allowed_workers(db, foreman)

    names = [w.full_name for w in crew]
    assert working.full_name in names
    assert future.full_name not in names


async def test_marking_a_future_hire_is_refused(db, future_day, make_worker):
    """Not just the button. The write routes take `worker_id` from the URL, and
    the roster filter is the only thing between that and a forged id."""
    foreman = await make_worker(role="sub_admin")
    future = await make_worker(role="worker", starts_on=future_day)

    with pytest.raises(HTTPException) as exc:
        await assert_worker_on_roster(db, foreman, future.id)

    assert exc.value.status_code == 403


async def test_the_day_arrives_and_so_does_the_person(db, make_worker):
    foreman = await make_worker(role="sub_admin")
    starting = await make_worker(role="worker", full_name="Сьогодні Степан", starts_on=today_kyiv())

    crew = await get_allowed_workers(db, foreman)

    assert starting.full_name in [w.full_name for w in crew]
    # And the guard agrees with the list it is built on.
    await assert_worker_on_roster(db, foreman, starting.id)


async def test_hr_sees_the_future_hire_with_the_date(db, future_day, make_worker):
    """«Скрыт у бригадиров, виден у HR» — the staff list is the half where the
    person is visible, and it carries the day so the reader knows why."""
    await make_worker(role="worker", full_name="Вийде Василь", starts_on=future_day)

    roster = await get_leaderboard_data(db)

    row = next(r for r in roster if r["full_name"] == "Вийде Василь")
    assert row["starts_on"] == future_day.isoformat(), "an ISO string, not a date object"


async def test_registration_stores_the_chosen_day(db, future_day, make_worker):
    hr = await make_worker(role="hr")
    foreman = await make_worker(role="sub_admin")

    worker = await create_worker_manually(
        db, NewWorker(full_name="Оформлений Олег", starts_on=future_day), hr
    )

    assert worker.starts_on == future_day
    crew = await get_allowed_workers(db, foreman)
    assert "Оформлений Олег" not in [w.full_name for w in crew]


async def test_a_day_already_past_is_stored_as_nothing(db, past_day, make_worker):
    """A date behind us is not a future start, it is somebody who works here.
    Storing it would leave every roster comparing a column that can only ever
    answer the same way."""
    hr = await make_worker(role="hr")

    worker = await create_worker_manually(
        db, NewWorker(full_name="Вчорашній Ярослав", starts_on=past_day), hr
    )

    assert worker.starts_on is None


async def test_hr_moves_a_start_that_slipped(db, future_day, client, make_worker, auth_cookie):
    """A start pushed by a week is not a reason to enter the person again."""
    hr = await make_worker("hr")
    worker = await make_worker("worker", starts_on=future_day)
    later = today_kyiv() + timedelta(days=8)

    response = await client.put(
        f"/api/v1/admin/worker/{worker.id}/specialization",
        headers=auth_cookie(hr),
        json={"specialization": "solderer", "starts_on": later.isoformat()},
    )

    assert response.status_code == 200, response.text
    await db.refresh(worker)
    assert worker.starts_on == later


async def test_clearing_the_date_puts_the_person_on_the_floor(
    db, future_day, client, make_worker, auth_cookie
):
    hr = await make_worker("hr")
    foreman = await make_worker("sub_admin")
    worker = await make_worker("worker", full_name="Вийшов Раніше", starts_on=future_day)

    response = await client.put(
        f"/api/v1/admin/worker/{worker.id}/specialization",
        headers=auth_cookie(hr),
        json={"specialization": "solderer", "starts_on": None},
    )

    assert response.status_code == 200, response.text
    await db.refresh(worker)
    assert worker.starts_on is None
    crew = await get_allowed_workers(db, foreman)
    assert "Вийшов Раніше" in [w.full_name for w in crew]


async def test_a_save_that_omits_the_date_leaves_it_alone(
    db, future_day, client, make_worker, auth_cookie
):
    """The same absent-versus-null contract the contacts and the stealth pair
    keep: a post-only save must not put a new hire on the floor a week early."""
    hr = await make_worker("hr")
    worker = await make_worker("worker", starts_on=future_day)

    response = await client.put(
        f"/api/v1/admin/worker/{worker.id}/specialization",
        headers=auth_cookie(hr),
        json={"specialization": "welder"},
    )

    assert response.status_code == 200, response.text
    await db.refresh(worker)
    assert worker.starts_on == future_day


async def test_the_plant_that_already_works_is_untouched(db, make_worker):
    """No backfill invented a start date for anybody, so NULL has to keep
    meaning «вже працює» on every path that reads the column."""
    foreman = await make_worker(role="sub_admin")
    old_hand = await make_worker(role="worker", full_name="Давно Тут")

    assert old_hand.starts_on is None
    crew = await get_allowed_workers(db, foreman)
    assert "Давно Тут" in [w.full_name for w in crew]
    await assert_worker_on_roster(db, foreman, old_hand.id)

    roster = await get_leaderboard_data(db)
    assert next(r for r in roster if r["full_name"] == "Давно Тут")["starts_on"] is None
