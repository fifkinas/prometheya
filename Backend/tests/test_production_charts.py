"""«Графіки» — the scanned floor over a period, one read for six charts («КЯ-6», 25.10.2026).

Pinned on a seeded week: every series holds what the scans say; a person in
stealth is counted in the totals and named in no series; the eight lines go to
the eight with the most scans; the refusals come from the seven-day counters;
an empty period answers zeros by day and empty lists, never an error; the
period is bounded by the panel's sentence and the read needs the production
right.
"""

import contextlib
import uuid
from datetime import timedelta

import pytest
import pytest_asyncio
from sqlalchemy import text

from core.serials import mint_serial
from core.timeutils import start_of_day_kyiv, today_kyiv
from database.models import BatteryConfig, BatteryUnit, StageEvent, TaskType, Workplace
from services import scan_refusals

pytestmark = pytest.mark.db

CHARTS = "/api/v1/production/charts"


@pytest_asyncio.fixture(autouse=True)
async def charts_budget():
    """The charts share one rate bucket with the balance; each test starts it afresh."""
    from core.redis_client import redis_client

    with contextlib.suppress(RuntimeError):
        await redis_client.connection_pool.disconnect()
    async for key in redis_client.scan_iter("rl:production_charts:*"):
        await redis_client.delete(key)
    yield
    with contextlib.suppress(RuntimeError):
        await redis_client.connection_pool.disconnect()


def ago(days: int) -> str:
    return (today_kyiv() - timedelta(days=days)).isoformat()


def monday(iso: str) -> str:
    day = today_kyiv().fromisoformat(iso)
    return (day - timedelta(days=day.weekday())).isoformat()


async def a_unit(db, card) -> BatteryUnit:
    n = (await db.execute(text("SELECT nextval('battery_unit_serial_seq')"))).scalar_one()
    unit = BatteryUnit(serial=mint_serial(n), battery_id=card.id, current_stage="welded")
    db.add(unit)
    await db.flush()
    return unit


async def scan(db, unit, stage, person, days_ago, minute, pass_no=1, **defect):
    """One event on the day `days_ago` back, `minute` minutes after 10:00 Kyiv."""
    at = start_of_day_kyiv(today_kyiv() - timedelta(days=days_ago)) + timedelta(
        hours=10, minutes=minute
    )
    db.add(
        StageEvent(
            unit_id=unit.id,
            stage=stage,
            pass_no=pass_no,
            worker_id=person.id,
            scanned_at=at,
            source="station",
            **defect,
        )
    )
    await db.flush()


async def a_week(db, make_worker):
    """Day D two days back: six welds, four solders, two passes and two defects; a rework on D+1."""
    card = BatteryConfig(name=f"CH-{uuid.uuid4().hex[:6]}", norm=8, norm_weld=4)
    db.add(card)
    await db.flush()
    welder = await make_worker("worker", full_name="Графік Зварник")
    second = await make_worker("worker", full_name="Графік Другий")
    solderer = await make_worker("worker", full_name="Графік Паяльник")
    tester = await make_worker("worker", full_name="Графік Тестер")
    hidden = await make_worker("worker", full_name="Графік Схований", is_hidden=True)
    units = [await a_unit(db, card) for _ in range(6)]
    for minute, unit in zip((0, 4, 8, 12), (units[0], units[1], units[3], units[4]), strict=True):
        await scan(db, unit, "welded", welder, 2, minute)
    await scan(db, units[2], "welded", second, 2, 20)
    await scan(db, units[5], "welded", hidden, 2, 30)
    for minute, unit in zip((60, 64, 68, 72), units[:4], strict=True):
        await scan(db, unit, "soldered", solderer, 2, minute)
    await scan(db, units[0], "tested_ok", tester, 2, 120)
    await scan(db, units[1], "tested_ok", tester, 2, 125)
    await scan(
        db,
        units[2],
        "tested_defect",
        tester,
        2,
        130,
        defect_reason="Обрив",
        defect_stage=TaskType.WELDING.value,
    )
    await scan(db, units[3], "tested_defect", tester, 2, 135)
    await scan(db, units[2], "welded", second, 1, 0, pass_no=2)
    return card, {"welder": welder, "second": second, "solderer": solderer, "hidden": hidden}


async def test_every_series_holds_what_the_scans_say(db, client, auth_cookie, make_worker):
    director = await make_worker("super_admin", tg_chat_id="5530001")
    card, people = await a_week(db, make_worker)
    workplace = Workplace(code=f"ch_{uuid.uuid4().hex[:8]}", label_uk="Стіл графіків")
    db.add(workplace)
    await db.flush()
    await scan_refusals.count(workplace.code, scan_refusals.DUPLICATE)
    await scan_refusals.count(workplace.code, scan_refusals.DUPLICATE)
    await scan_refusals.count(workplace.code, scan_refusals.LABEL)

    answer = await client.get(
        CHARTS, params={"start": ago(6), "end": ago(0)}, headers=auth_cookie(director)
    )
    assert answer.status_code == 200, answer.text
    data = answer.json()["data"]

    output = {row["date"]: row for row in data["output_by_day"]}
    assert len(output) == 7, "every day of the range is on the axis"
    # The hidden person's weld is still a weld the plant made.
    assert output[ago(2)] == {
        "date": ago(2),
        "assembled": 0,
        "welded": 6,
        "soldered": 4,
        "tested_ok": 2,
    }
    assert output[ago(1)]["welded"] == 1
    assert output[ago(3)]["welded"] == 0

    norms = {row["worker_id"]: row for row in data["norm_by_person_by_day"]}
    assert norms[people["welder"].id]["days"] == [{"date": ago(2), "percent": 100.0}]
    assert norms[people["solderer"].id]["days"] == [{"date": ago(2), "percent": 50.0}]
    assert people["hidden"].id not in norms
    assert all(row["top"] for row in norms.values())

    reasons = {row["reason"]: row["count"] for row in data["defects_by_reason"]}
    assert reasons == {"Обрив": 1, None: 1}
    producers = data["defects_by_producer"]
    assert producers["people"] == [
        {"worker_id": people["second"].id, "full_name": "Графік Другий", "count": 1}
    ]
    assert producers["unattributed"] == 1

    refusals = data["refusals_by_day"]
    assert refusals["available"] is True
    assert len(refusals["days"]) == 7
    assert refusals["days"][-1] == {
        "date": ago(0),
        "total": 3,
        "by_reason": {"duplicate": 2, "label": 1},
    }

    tempo = {(s["battery_id"], s["stage"]): s for s in data["tempo_by_article_by_week"]}
    welds = tempo[(card.id, "welded")]
    assert welds["points"] == [{"week": monday(ago(2)), "median_seconds": 240.0, "n": 3}]
    assert tempo[(card.id, "soldered")]["points"][0]["median_seconds"] == 240.0

    reworks = {row["week"]: row["count"] for row in data["reworks_by_week"]}
    assert reworks[monday(ago(1))] == 1
    assert sum(reworks.values()) == 1


async def test_the_lines_go_to_the_eight_with_the_most_scans(db, client, auth_cookie, make_worker):
    director = await make_worker("super_admin", tg_chat_id="5530002")
    card = BatteryConfig(name=f"CH-{uuid.uuid4().hex[:6]}", norm=8, norm_weld=4)
    db.add(card)
    await db.flush()
    nine = [await make_worker("worker") for _ in range(9)]
    for index, person in enumerate(nine):
        for minute in range(index + 1):
            await scan(db, await a_unit(db, card), "welded", person, 1, minute * 3)

    answer = await client.get(
        CHARTS, params={"start": ago(2), "end": ago(0)}, headers=auth_cookie(director)
    )
    top = {row["worker_id"]: row["top"] for row in answer.json()["data"]["norm_by_person_by_day"]}
    assert top[nine[0].id] is False
    assert all(top[person.id] for person in nine[1:])


async def test_an_empty_period_is_zeros_by_day_and_empty_lists(client, auth_cookie, make_worker):
    director = await make_worker("super_admin", tg_chat_id="5530003")
    answer = await client.get(
        CHARTS, params={"start": "2019-03-04", "end": "2019-03-10"}, headers=auth_cookie(director)
    )
    assert answer.status_code == 200
    data = answer.json()["data"]
    assert len(data["output_by_day"]) == 7
    assert all(row["welded"] == 0 for row in data["output_by_day"])
    assert data["norm_by_person_by_day"] == []
    assert data["defects_by_reason"] == []
    assert data["defects_by_producer"] == {"people": [], "unattributed": 0}
    assert data["tempo_by_article_by_week"] == []
    assert [row["count"] for row in data["reworks_by_week"]] == [0]


async def test_the_period_is_bounded_and_the_read_needs_the_right(client, auth_cookie, make_worker):
    director = await make_worker("super_admin", tg_chat_id="5530004")
    worker = await make_worker("worker")
    too_long = await client.get(
        CHARTS, params={"start": ago(92), "end": ago(0)}, headers=auth_cookie(director)
    )
    assert too_long.status_code == 422
    assert "92 днів" in too_long.json()["detail"]
    refused = await client.get(CHARTS, headers=auth_cookie(worker))
    assert refused.status_code == 403
    default = await client.get(CHARTS, headers=auth_cookie(director))
    assert default.status_code == 200
    assert default.json()["data"]["start"] == ago(29)
