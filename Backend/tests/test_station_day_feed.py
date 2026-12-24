"""«Мій день» on the assembly table's screen («Р-27w-1», P-217 W7, W8).

The route answers for the person seated at the asking table now and nobody
else: their whole Kyiv day at every table, newest first, a row from another
table marked so, paged by `before` and `limit`. The screen's big figure,
`day.assembled`, is the people board's «Зібрано» for the same person and day:
two screens that disagree on one person's count is the defect P-217 W7 names.
Names are made up.
"""

from __future__ import annotations

import uuid
from datetime import datetime, time, timedelta

import pytest
from sqlalchemy import select

import services.production_service as production
from core.security import create_kiosk_token
from core.timeutils import KYIV_TZ, now_kyiv, start_of_day_kyiv, today_kyiv
from database.models import (
    BatteryConfig,
    BatteryUnit,
    DefectReason,
    StageEvent,
    Workplace,
    WorkplaceBinding,
)
from services import presence, production_reads, station_day_feed, unit_labels
from services.presence import BreakRule
from services.station_day_feed import FeedRow
from services.unit_labels import LabelRun
from services.ws_manager import manager

pytestmark = pytest.mark.db

KIOSK_PASSWORD = "день-тест"


@pytest.fixture(autouse=True)
def quiet_topics(monkeypatch):
    async def swallow(topic: str, reason: str) -> None:
        return None

    monkeypatch.setattr(manager, "notify_topic", swallow)


@pytest.fixture(autouse=True)
def kiosk_password(monkeypatch):
    monkeypatch.setenv("TABLET_KIOSK_PASSWORD", KIOSK_PASSWORD)


@pytest.fixture(autouse=True)
def printer(monkeypatch) -> None:
    async def queue(db, serials, battery, made_on, printer=None):
        return LabelRun("spec", "Принтер специфікацій", None, [], None)

    monkeypatch.setattr(unit_labels, "queue_unit_labels", queue)


@pytest.fixture(autouse=True)
def no_breaks(monkeypatch):
    """The plant's breaks are the database's; a test that wants one passes its own."""

    async def none(db) -> list[BreakRule]:
        return []

    monkeypatch.setattr(presence, "load_breaks", none)


async def make_table(db) -> Workplace:
    workplace = Workplace(
        code=f"m_{uuid.uuid4().hex[:10]}",
        station_kind="assembly",
        label_uk=f"Стіл {uuid.uuid4().hex[:4]}",
        is_active=True,
    )
    db.add(workplace)
    await db.flush()
    return workplace


async def make_battery(db, display: str | None = None) -> BatteryConfig:
    battery = BatteryConfig(
        name=f"PRO-MY-{uuid.uuid4().hex[:8]}", norm=1, is_active=True, display_name=display
    )
    db.add(battery)
    await db.flush()
    return battery


async def mint(db, table: Workplace, battery: BatteryConfig, quantity: int) -> list[str]:
    units = (await production.create_units(db, table.code, battery.id, quantity))["units"]
    return [unit["serial"] for unit in units]


def station(table: Workplace | None = None) -> dict:
    token = create_kiosk_token(table=table.code if table else None)
    return {"Cookie": f"kiosk_token={token}"}


def day_url(table: Workplace) -> str:
    return f"/api/v1/production/station/{table.code}/day"


async def read_day(client, table: Workplace, **params) -> dict:
    answer = await client.get(day_url(table), params=params, headers=station(table))
    assert answer.status_code == 200, answer.text
    return answer.json()["data"]


# --------------------------------------------------------------------------
# Who the day belongs to
# --------------------------------------------------------------------------


async def test_nobody_seated_is_an_empty_day(client, db):
    table = await make_table(db)

    assert await read_day(client, table) == {
        "seat_id": None,
        "person_id": None,
        "rows": [],
        "has_more": False,
    }


async def test_only_the_seated_person_and_other_tables_are_named(client, db, make_worker):
    """P works at A, moves to B; Q takes A. B's screen reads P's day, A's reads Q's."""
    person = await make_worker("worker")
    other = await make_worker("worker")
    here, there = await make_table(db), await make_table(db)
    battery = await make_battery(db, "Батарея тестова")

    await production.bind_worker(db, person, there.code)
    at_there = await mint(db, there, battery, 3)
    for serial in at_there[:2]:
        await production.record_scan(db, serial, there.code)
    await production.bind_worker(db, person, here.code)
    await production.bind_worker(db, other, there.code)
    for serial in await mint(db, there, battery, 2):
        await production.record_scan(db, serial, there.code)
    await production.record_scan(db, at_there[2], here.code)

    day = await read_day(client, here)

    assert day["person_id"] == person.id
    assert day["has_more"] is False
    rows = day["rows"]
    assert [row["kind"] for row in rows if row["kind"] == "run"] == ["run"]
    assert sum(row["count"] for row in rows if row["kind"] == "scans") == 3
    for row in rows:
        expected = there.code if row["other_table"] else here.code
        assert row["table_code"] == expected, row
    run = next(row for row in rows if row["kind"] == "run")
    assert (run["table_code"], run["other_table"], run["count"]) == (there.code, True, 3)
    seats = [(row["kind"], row["table_code"]) for row in rows if row["kind"].startswith("seat")]
    # The move closes one seat and opens the next at one instant: the new
    # seat stands above the one left, the first seat of the day at the bottom.
    assert seats == [("seat_in", here.code), ("seat_out", there.code), ("seat_in", there.code)]
    assert {row["other_table"] for row in rows if row["kind"] == "scans"} == {True, False}
    for row in rows:
        assert set(row) == {
            "at",
            "until",
            "kind",
            "table_code",
            "other_table",
            "count",
            "article",
            "battery_name",
            "first_number",
            "last_number",
            "reason",
        }

    theirs = await read_day(client, there)
    assert theirs["person_id"] == other.id
    assert sum(row["count"] for row in theirs["rows"] if row["kind"] == "scans") == 2


async def test_a_run_names_its_count_article_and_numbers(client, db, make_worker):
    person = await make_worker("worker")
    table = await make_table(db)
    battery = await make_battery(db, "Батарея з назвою")
    await production.bind_worker(db, person, table.code)
    serials = await mint(db, table, battery, 3)

    [run] = [row for row in (await read_day(client, table))["rows"] if row["kind"] == "run"]

    assert run["count"] == 3
    assert (run["article"], run["battery_name"]) == (battery.name, "Батарея з назвою")
    assert (run["first_number"], run["last_number"]) == (serials[0], serials[-1])
    assert run["other_table"] is False
    assert run["reason"] is None


async def test_a_defect_carries_its_reason_and_the_pack(client, db, make_worker):
    person = await make_worker("worker")
    table = await make_table(db)
    battery = await make_battery(db)
    reason = DefectReason(code=f"Не та комірка {uuid.uuid4().hex[:4]}")
    db.add(reason)
    await db.flush()
    await production.bind_worker(db, person, table.code)
    [serial] = await mint(db, table, battery, 1)
    await production.record_scan(db, serial, table.code)
    await production.record_floor_defect(db, serial, table.code, reason.code)

    [defect] = [row for row in (await read_day(client, table))["rows"] if row["kind"] == "defect"]

    assert defect["reason"] == reason.code
    assert defect["first_number"] == serial
    assert defect["article"] == battery.name
    assert defect["count"] is None


async def test_only_today_is_read(client, db, make_worker):
    person = await make_worker("worker")
    table = await make_table(db)
    battery = await make_battery(db)
    [old, new] = await mint(db, table, battery, 2)
    unit_id = (
        await db.execute(select(BatteryUnit.id).where(BatteryUnit.serial == old))
    ).scalar_one()
    yesterday = start_of_day_kyiv() - timedelta(hours=3)
    db.add_all(
        [
            StageEvent(
                unit_id=unit_id,
                stage="assembled",
                worker_id=person.id,
                workplace_id=table.id,
                scanned_at=yesterday,
                source="station",
            ),
            WorkplaceBinding(
                workplace_id=table.id,
                worker_id=person.id,
                bound_at=yesterday - timedelta(hours=1),
                released_at=yesterday,
                release_reason="shift_end",
            ),
        ]
    )
    await db.flush()
    await production.bind_worker(db, person, table.code)
    await production.record_scan(db, new, table.code)

    rows = (await read_day(client, table))["rows"]

    assert sorted(row["kind"] for row in rows) == ["scans", "seat_in"]
    assert rows[0]["count"] == 1
    for row in rows:
        assert datetime.fromisoformat(row["at"]) >= start_of_day_kyiv()


# --------------------------------------------------------------------------
# Newest first, and the pages
# --------------------------------------------------------------------------


async def test_newest_first_and_paged_by_before_and_limit(client, db, make_worker):
    """Five hours of scans and the seat: six rows, two a page, nothing lost or repeated."""
    person = await make_worker("worker")
    table = await make_table(db)
    battery = await make_battery(db)
    serials = await mint(db, table, battery, 5)
    found = await db.execute(
        select(BatteryUnit.serial, BatteryUnit.id).where(BatteryUnit.serial.in_(serials))
    )
    # `dict(result)` would read the result as a mapping through its `keys()`.
    units = dict(list(found.tuples()))
    morning = start_of_day_kyiv()
    db.add(
        WorkplaceBinding(
            workplace_id=table.id, worker_id=person.id, bound_at=morning + timedelta(minutes=30)
        )
    )
    for hour, serial in enumerate(serials, start=1):
        db.add(
            StageEvent(
                unit_id=units[serial],
                stage="assembled",
                worker_id=person.id,
                workplace_id=table.id,
                scanned_at=morning + timedelta(hours=hour, minutes=5),
                source="station",
            )
        )
    await db.flush()

    seen: list[tuple[str, str]] = []
    before: str | None = None
    pages = 0
    while True:
        params = {"limit": 2} if before is None else {"limit": 2, "before": before}
        page = await read_day(client, table, **params)
        pages += 1
        assert len(page["rows"]) <= 2
        seen += [(row["kind"], row["at"]) for row in page["rows"]]
        if not page["has_more"]:
            break
        before = page["rows"][-1]["at"]
        assert pages < 10

    assert pages == 3
    assert [kind for kind, _ in seen] == ["scans"] * 5 + ["seat_in"]
    moments = [datetime.fromisoformat(at) for _, at in seen]
    assert moments == sorted(moments, reverse=True)
    assert len(set(seen)) == 6
    assert moments[0] == morning + timedelta(hours=5, minutes=5)

    whole = await read_day(client, table, limit=50)
    assert (len(whole["rows"]), whole["has_more"]) == (6, False)
    one = await read_day(client, table, limit=0)
    assert (len(one["rows"]), one["has_more"]) == (1, True)
    default = await read_day(client, table)
    assert len(default["rows"]) == 6


def _row(at: datetime, kind: str, workplace_id: int = 1) -> FeedRow:
    return FeedRow(at=at, kind=kind, workplace_id=workplace_id)  # type: ignore[arg-type]


def test_a_page_never_splits_one_moment():
    """A move closes one seat and opens the next at one instant; neither may be lost."""
    t1 = datetime(2026, 12, 17, 9, 0, tzinfo=KYIV_TZ)
    t2 = t1 + timedelta(hours=1)
    t3 = t2 + timedelta(hours=1)
    rows = [
        _row(t1, "run"),
        _row(t2, "seat_out", 1),
        _row(t2, "seat_in", 2),
        _row(t3, "scans"),
    ]

    page, more = station_day_feed.page_of(rows, None, 2)
    assert ([row.kind for row in page], more) == (["scans"], True)

    page, more = station_day_feed.page_of(rows, t3, 2)
    assert ([row.kind for row in page], more) == (["seat_in", "seat_out"], True)

    page, more = station_day_feed.page_of(rows, t3, 1)
    assert ([row.kind for row in page], more) == (["seat_in", "seat_out"], True)

    page, more = station_day_feed.page_of(rows, t2, 8)
    assert ([row.kind for row in page], more) == (["run"], False)


def test_before_is_read_with_or_without_its_zone():
    aware = station_day_feed.parse_before("2026-12-17T10:00:00.123456+02:00")
    spaced = station_day_feed.parse_before("2026-12-17T10:00:00.123456 02:00")
    naive = station_day_feed.parse_before("2026-12-17T10:00:00.123456")
    assert aware == spaced == naive
    assert station_day_feed.parse_before(None) is None
    assert station_day_feed.clamp_limit(None) == station_day_feed.FEED_LIMIT_DEFAULT
    assert (station_day_feed.clamp_limit(0), station_day_feed.clamp_limit(99)) == (1, 20)


async def test_an_unreadable_before_is_refused_in_words(client, db, make_worker):
    person = await make_worker("worker")
    table = await make_table(db)
    await production.bind_worker(db, person, table.code)

    answer = await client.get(day_url(table), params={"before": "учора"}, headers=station(table))

    assert answer.status_code == 422
    assert answer.json()["detail"] == station_day_feed.BEFORE_UNREADABLE


def test_only_breaks_that_passed_since_the_first_row_are_listed():
    day = today_kyiv()
    rules = [
        BreakRule(starts=time(10, 0), ends=time(10, 15), name="Чай"),
        BreakRule(starts=time(12, 0), ends=time(12, 40), name="Обід"),
        BreakRule(starts=time(15, 0), ends=time(15, 10), name="Чай"),
    ]

    def at(hour: int, minute: int = 0) -> datetime:
        return datetime.combine(day, time(hour, minute), tzinfo=KYIV_TZ)

    rows = station_day_feed.passed_breaks(rules, at(13), at(9), 7)
    assert [(row.at, row.until, row.kind, row.workplace_id) for row in rows] == [
        (at(10), at(10, 15), "break", 7),
        (at(12), at(12, 40), "break", 7),
    ]
    # Came after the first break: it is not his.
    assert [row.at for row in station_day_feed.passed_breaks(rules, at(13), at(11), 7)] == [at(12)]
    # A break still running has not passed.
    assert [row.at for row in station_day_feed.passed_breaks(rules, at(12, 20), at(9), 7)] == [
        at(10)
    ]


async def test_a_passed_break_is_a_row_of_this_table(client, db, make_worker, monkeypatch):
    person = await make_worker("worker")
    table = await make_table(db)
    morning = start_of_day_kyiv()
    db.add(WorkplaceBinding(workplace_id=table.id, worker_id=person.id, bound_at=morning))
    await db.flush()
    passed = now_kyiv() - timedelta(minutes=1)
    # A break that ended a minute ago; skipped in the first minutes of a day.
    if passed.date() != morning.date() or passed.time() < time(0, 2):
        pytest.skip("too close to midnight for a break that has passed today")
    rule = BreakRule(starts=time(0, 0), ends=passed.time().replace(second=0, microsecond=0))

    async def one(db) -> list[BreakRule]:
        return [rule]

    monkeypatch.setattr(presence, "load_breaks", one)

    rows = (await read_day(client, table))["rows"]

    [pause] = [row for row in rows if row["kind"] == "break"]
    assert (pause["table_code"], pause["other_table"]) == (table.code, False)
    assert pause["until"] is not None


# --------------------------------------------------------------------------
# The door
# --------------------------------------------------------------------------


async def test_a_foreign_kiosk_cookie_is_refused_like_the_photo(client, db, make_worker):
    person = await make_worker("worker")
    table, elsewhere = await make_table(db), await make_table(db)
    await production.bind_worker(db, person, table.code)

    foreign = await client.get(day_url(table), headers=station(elsewhere))
    claimless = await client.get(day_url(table), headers=station())
    none = await client.get(day_url(table))
    own = await client.get(day_url(table), headers=station(table))

    assert foreign.status_code == 404
    assert foreign.json()["detail"] == station_day_feed.STATION_DAY_REFUSAL
    assert claimless.status_code == 404
    assert claimless.json()["detail"] == station_day_feed.STATION_DAY_REFUSAL
    assert none.status_code in (401, 403)
    assert own.status_code == 200, own.text
    assert own.json()["data"]["person_id"] == person.id


# --------------------------------------------------------------------------
# The big figure
# --------------------------------------------------------------------------


async def test_assembled_is_the_panel_s_count_for_the_same_person(client, db, make_worker):
    """Two at one table, one at the next, a stranger's scans beside: 3 on both screens."""
    person = await make_worker("worker")
    stranger = await make_worker("worker")
    first, second, third = await make_table(db), await make_table(db), await make_table(db)
    battery = await make_battery(db)

    await production.bind_worker(db, person, first.code)
    serials = await mint(db, first, battery, 3)
    for serial in serials[:2]:
        await production.record_scan(db, serial, first.code)
    await production.bind_worker(db, person, second.code)
    await production.record_scan(db, serials[2], second.code)
    await production.bind_worker(db, stranger, third.code)
    for serial in await mint(db, third, battery, 2):
        await production.record_scan(db, serial, third.code)

    view = await production.station_view(db, second.code)
    board = await production_reads.dashboard(db, today_kyiv())
    [row] = [p for p in board["people"] if p["worker_id"] == person.id]

    assert view["day"]["assembled"] == row["counts"]["assembled"] == 3
    assert await production_reads.assembled_on(db, person.id, today_kyiv()) == 3
    feed = await read_day(client, second)
    assert sum(r["count"] for r in feed["rows"] if r["kind"] == "scans") == 3
    stranger_view = await production.station_view(db, third.code)
    assert stranger_view["day"]["assembled"] == 2


async def test_a_seated_person_with_nothing_assembled_reads_zero(db, make_worker):
    person = await make_worker("worker")
    table = await make_table(db)
    await production.bind_worker(db, person, table.code)

    view = await production.station_view(db, table.code)

    assert view["day"]["assembled"] == 0
