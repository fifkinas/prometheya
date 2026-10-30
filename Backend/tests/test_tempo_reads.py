"""The tempo on the board, on a person's day and in the cabinet («П-6»).

`core.tempo` is pinned in `test_tempo.py`; this file pins where its figures
land: `people[i].tempo`, `tempo_by_article`, the interval and the break mark
on every row of a person's day, and `own_production.tempo`. Events land on a
fixed past day, one article per test, so nothing else in the database joins in.
"""

import uuid
from datetime import date, datetime, time, timedelta

import pytest
from sqlalchemy import text

from core.serials import mint_serial
from core.timeutils import start_of_day_kyiv
from database.models import BatteryConfig, BatteryUnit, StageEvent, WorkBreak
from services import productivity, self_production

pytestmark = pytest.mark.db

DAY = date(2026, 9, 5)
BASE = "/api/v1/production"


def at(minute: float) -> datetime:
    return start_of_day_kyiv(DAY) + timedelta(hours=8, minutes=minute)


@pytest.fixture
def card(db):
    async def _make() -> BatteryConfig:
        made = BatteryConfig(name=f"PRO-TEMPO-{uuid.uuid4().hex[:8]}", norm=1)
        db.add(made)
        await db.flush()
        return made

    return _make


@pytest.fixture
def scans(db):
    """One pack per scan, each `welded` by `person` at the given minutes after 08:00."""

    async def _make(battery, person, minutes, stage="welded") -> list[StageEvent]:
        events = []
        for minute in minutes:
            n = (await db.execute(text("SELECT nextval('battery_unit_serial_seq')"))).scalar_one()
            pack = BatteryUnit(serial=mint_serial(n), battery_id=battery.id, current_stage=stage)
            db.add(pack)
            await db.flush()
            event = StageEvent(
                unit_id=pack.id,
                stage=stage,
                worker_id=person.id,
                scanned_at=at(minute),
                source="station",
            )
            db.add(event)
            events.append(event)
        await db.flush()
        return events

    return _make


async def board(client, headers) -> dict:
    resp = await client.get(f"{BASE}/dashboard?date={DAY.isoformat()}", headers=headers)
    assert resp.status_code == 200
    return resp.json()["data"]


async def test_the_board_reads_each_persons_median_and_counts_the_break(
    client, make_worker, auth_cookie, card, scans
):
    welder = await make_worker("worker")
    battery = await card()
    # Four two-minute packs, an hour away, one more.
    await scans(battery, welder, [0, 2, 4, 6, 66])

    data = await board(client, auth_cookie(await make_worker(role="sub_admin")))

    [row] = [p for p in data["people"] if p["worker_id"] == welder.id]
    assert row["tempo"]["stage"] == "welded"
    assert row["tempo"]["median_seconds"] == 120
    assert row["tempo"]["n"] == 4
    assert row["tempo"]["breaks"] == 1
    assert row["tempo"]["active_seconds"] == 3 * 120


async def test_a_person_under_two_intervals_has_no_tempo(
    client, make_worker, auth_cookie, card, scans
):
    welder = await make_worker("worker")
    await scans(await card(), welder, [0, 5])

    data = await board(client, auth_cookie(await make_worker(role="sub_admin")))

    [row] = [p for p in data["people"] if p["worker_id"] == welder.id]
    assert row["tempo"] is None


async def test_the_article_is_timed_over_everybody_without_their_breaks(
    client, make_worker, auth_cookie, card, scans
):
    first, second = await make_worker("worker"), await make_worker("worker")
    battery = await card()
    await scans(battery, first, [0, 2, 4, 64])
    await scans(battery, second, [10, 14, 18])

    data = await board(client, auth_cookie(await make_worker(role="sub_admin")))

    [row] = [r for r in data["tempo_by_article"] if r["battery_id"] == battery.id]
    # 2, 2 from the first (the hour is theirs to take), 4, 4 from the second.
    assert row == {
        "battery_id": battery.id,
        "battery_name": battery.name,
        "stage": "welded",
        "median_seconds": 180,
        "n": 4,
        "people": 2,
    }


async def test_a_persons_day_marks_each_interval_and_the_break(
    client, make_worker, auth_cookie, card, scans
):
    welder = await make_worker("worker")
    events = await scans(await card(), welder, [0, 2, 4, 6, 66])

    resp = await client.get(
        f"{BASE}/worker/{welder.id}?date={DAY.isoformat()}",
        headers=auth_cookie(await make_worker(role="sub_admin")),
    )

    data = resp.json()["data"]
    marks = {e["id"]: (e["interval_seconds"], e["is_break"]) for e in data["events"]}
    assert marks[events[0].id] == (None, False)
    assert marks[events[1].id] == (120, False)
    assert marks[events[4].id] == (3600, True)
    assert data["tempo"]["median_seconds"] == 120


async def test_the_cabinet_carries_the_persons_own_tempo(db, make_worker, card, scans):
    welder = await make_worker("worker")
    await scans(await card(), welder, [0, 3, 6, 9])

    own = await self_production.own_production(db, welder, DAY)

    assert own["tempo"]["median_seconds"] == 180
    assert own["tempo"]["n"] == 3


# --- «КЯ-11»: piles scanned in one go -------------------------------------

# Seven scans six seconds apart: a pile walked by the scanner.
PILE = [round(0.1 * i, 1) for i in range(7)]


async def test_a_persons_day_marks_a_pile_once_and_names_its_size(
    client, make_worker, auth_cookie, card, scans
):
    solderer = await make_worker("worker")
    events = await scans(await card(), solderer, [0, *(35 + m for m in PILE)], stage="soldered")

    resp = await client.get(
        f"{BASE}/worker/{solderer.id}?date={DAY.isoformat()}",
        headers=auth_cookie(await make_worker(role="sub_admin")),
    )

    data = resp.json()["data"]
    rows = {
        e["id"]: (e["interval_seconds"], e["is_break"], e["batch_size"]) for e in data["events"]
    }
    assert rows[events[0].id] == (None, False, None)
    assert rows[events[1].id] == (300, False, 7)
    assert all(rows[e.id] == (300, False, None) for e in events[2:])
    assert data["batch_sizes"] == [7]
    assert data["tempo"]["median_seconds"] == 300
    assert data["tempo"]["n"] == 7
    assert data["tempo"]["breaks"] == 0


async def test_the_plants_break_comes_off_before_a_pile_shares_the_gap(
    db, client, make_worker, auth_cookie, card, scans
):
    db.add(
        WorkBreak(
            name="Тест",
            starts=time(8, 15),
            ends=time(8, 45),
            days_mask=127,
            deducted=True,
            valid_from=DAY - timedelta(days=1),
        )
    )
    solderer = await make_worker("worker")
    battery = await card()
    await scans(battery, solderer, [0, *(60 + m for m in PILE)], stage="soldered")

    data = await board(client, auth_cookie(await make_worker(role="sub_admin")))
    card_view = await productivity.person(db, solderer.id, DAY, DAY)

    [row] = [p for p in data["people"] if p["worker_id"] == solderer.id]
    # An hour, less the half-hour break, shared by seven packs.
    assert round(row["tempo"]["median_seconds"]) == 257
    assert row["tempo"]["breaks"] == 0
    # «Продуктивність» reads the same day the same way.
    [stage] = card_view["stages"]
    assert stage["tempo"]["median_seconds"] == row["tempo"]["median_seconds"]
