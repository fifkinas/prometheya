"""A person's day drawn as a strip («КЯ-15», owner 28.10.2026).

The owner asked to open any person's tempo for any day and see the whole day
drawn. Before this a person's day was one number and a flat list of
scans: the drawing needs what the list never carried -- which pile a scan is
in (a run's untimed first pile included), the table's own name, the plant's
breaks of that day, the article's norm per stage family, the day's percent
and Δ, the attendance mark -- and a light read of the days that have scans,
so the picker's arrows never land on an empty day.

A hidden person is answered as a missing card below the stealth gate, on both
reads, exactly as a pack's timeline masks the same people («КЯ-10»).
"""

import uuid
from datetime import date, datetime, time, timedelta

import pytest
from sqlalchemy import text

from core.permissions import Permission
from core.role_registry import SUPERVISOR_RANK, role_rank
from core.security import permissions_for
from core.serials import mint_serial
from core.timeutils import start_of_day_kyiv
from database.models import (
    Attendance,
    BatteryConfig,
    BatteryUnit,
    PresenceDay,
    StageEvent,
    WorkBreak,
    Workplace,
)
from services import production_reads

pytestmark = pytest.mark.db

DAY = date(2026, 9, 7)
BASE = "/api/v1/production"
OWN = "/api/v1/auth/profile/production"


def at(day: date, minute: float) -> datetime:
    return start_of_day_kyiv(day) + timedelta(hours=8, minutes=minute)


@pytest.fixture
def card(db):
    async def _make() -> BatteryConfig:
        made = BatteryConfig(name=f"PRO-DAY-{uuid.uuid4().hex[:8]}", norm=20, norm_weld=40)
        db.add(made)
        await db.flush()
        return made

    return _make


@pytest.fixture
def table(db):
    async def _make(kind: str, label: str) -> Workplace:
        made = Workplace(code=f"t{uuid.uuid4().hex[:8]}", station_kind=kind, label_uk=label)
        db.add(made)
        await db.flush()
        return made

    return _make


@pytest.fixture
def scans(db):
    """One pack per scan of `stage` by `person` at `table`, minutes after 08:00 of `day`."""

    async def _make(battery, person, minutes, stage, workplace=None, day=DAY) -> list[StageEvent]:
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
                workplace_id=workplace.id if workplace else None,
                scanned_at=at(day, minute),
                source="station",
            )
            db.add(event)
            events.append(event)
        await db.flush()
        return events

    return _make


async def test_the_day_carries_what_its_strip_is_drawn_against(
    client, db, make_worker, make_shift, auth_cookie, card, table, scans
):
    welder = await make_worker("worker", specialization="welder")
    battery = await card()
    weld = await table("welding", "Зварка 1_0")
    solder = await table("soldering", "Пайка 1_0")
    welds = await scans(battery, welder, [0, 2, 4, 6], "welded", weld)
    # A pile of three soldered and scanned in one go: a run's first pile, untimed.
    pile = await scans(battery, welder, [30, 30.1, 30.2], "soldered", solder)
    db.add(
        WorkBreak(
            name="Обід КЯ-15",
            starts=time(12, 0),
            ends=time(12, 30),
            days_mask=127,
            deducted=True,
            valid_from=DAY - timedelta(days=1),
        )
    )
    foreman = await make_worker(role="sub_admin")
    shift = await make_shift(foreman, status="closed", date=DAY)
    db.add(Attendance(shift_id=shift.id, worker_id=welder.id, is_present=True, hours=9))
    db.add(
        PresenceDay(
            worker_id=welder.id,
            day=DAY,
            first_in=at(DAY, -10),
            events_count=1,
            status="closed",
        )
    )
    await db.flush()

    resp = await client.get(
        f"{BASE}/worker/{welder.id}?date={DAY.isoformat()}", headers=auth_cookie(foreman)
    )

    assert resp.status_code == 200
    data = resp.json()["data"]
    by_id = {event["id"]: event for event in data["events"]}
    assert {by_id[e.id]["batch_head"] for e in pile} == {pile[0].id}
    assert all(by_id[e.id]["batch_head"] is None for e in welds)
    assert all(by_id[e.id]["batch_size"] is None for e in pile)
    assert by_id[welds[1].id]["interval_seconds"] == 120
    assert by_id[welds[0].id]["workplace_label"] == "Зварка 1_0"
    assert all(event["counted"] for event in data["events"])
    assert by_id[welds[0].id]["battery_id"] == battery.id
    assert {
        "name": "Обід КЯ-15",
        "start": "12:00",
        "end": "12:30",
        "deducted": True,
    } in data["breaks_schedule"]
    assert data["family_norms"] == {"welded": 40, "soldered": 20}
    assert {a["family"]: a["norm"] for a in data["norm_articles"]} == {
        "welded": 40,
        "soldered": 20,
    }
    # 4 / 40 + 3 / 20 = 25 %, a quarter of the day's norm: Δ −75.
    assert data["day_norm"]["percent"] == 25.0
    assert data["day_norm"]["delta_percent"] == -75.0
    assert data["attendance"]["hours"] == 9
    assert data["attendance"]["is_present"] is True
    # A rank-3 reader: the door's time is a supervisor's read.
    assert data["attendance"]["start"] is None


async def test_the_door_time_is_drawn_for_a_supervisor_and_for_oneself_only(
    client, db, make_worker, make_shift, auth_cookie, card, table, scans
):
    """The door's time follows the door reads' own rank rule (`_door_rank`).

    A rank-3 reader of another person's day gets the mark without the door;
    a supervisor gets the door's first entry; the person reads their own.
    """
    welder = await make_worker("worker", specialization="welder")
    battery = await card()
    weld = await table("welding", "Зварка 3_0")
    await scans(battery, welder, [0, 2], "welded", weld)
    foreman = await make_worker(role="sub_admin")
    shift = await make_shift(foreman, status="closed", date=DAY)
    db.add(Attendance(shift_id=shift.id, worker_id=welder.id, is_present=True, hours=9))
    db.add(
        PresenceDay(
            worker_id=welder.id,
            day=DAY,
            first_in=at(DAY, -10),
            events_count=1,
            status="closed",
        )
    )
    await db.flush()
    url = f"{BASE}/worker/{welder.id}?date={DAY.isoformat()}"

    below = await client.get(url, headers=auth_cookie(foreman))
    above = await client.get(url, headers=auth_cookie(await make_worker(role="shift_lead")))
    own = await client.get(f"{OWN}?date={DAY.isoformat()}", headers=auth_cookie(welder))

    assert below.status_code == above.status_code == own.status_code == 200
    assert below.json()["data"]["attendance"]["hours"] == 9
    assert below.json()["data"]["attendance"]["start"] is None
    for resp in (above, own):
        start = resp.json()["data"]["attendance"]["start"]
        assert datetime.fromisoformat(start) == at(DAY, -10)


async def test_the_door_time_takes_the_door_routes_two_gates(
    db, make_worker, make_shift, card, table, scans
):
    """Rank AND VIEW_ALL_LOGS, as `door_events` asks (the «КЯ-15» review).

    Rights are per post («Ч»): a post at the supervisor's rank without
    VIEW_ALL_LOGS is refused by the door routes, so the strip leaves the door
    out for it too; with both it is drawn; one's own day always has it.
    """
    welder = await make_worker("worker", specialization="welder")
    battery = await card()
    weld = await table("welding", "Зварка 4_0")
    await scans(battery, welder, [0, 2], "welded", weld)
    shift = await make_shift(await make_worker(role="sub_admin"), status="closed", date=DAY)
    db.add(Attendance(shift_id=shift.id, worker_id=welder.id, is_present=True, hours=9))
    db.add(
        PresenceDay(
            worker_id=welder.id,
            day=DAY,
            first_in=at(DAY, -10),
            events_count=1,
            status="closed",
        )
    )
    no_logs = await make_worker(
        role="shift_lead", revoked_permissions=[Permission.VIEW_ALL_LOGS.value]
    )
    lead = await make_worker(role="shift_lead")
    await db.flush()
    assert role_rank(no_logs.system_role) >= SUPERVISOR_RANK
    assert Permission.VIEW_ALL_LOGS not in permissions_for(no_logs)
    assert Permission.VIEW_ALL_LOGS in permissions_for(lead)

    refused = await production_reads.worker_day(db, welder.id, DAY, viewer=no_logs)
    drawn = await production_reads.worker_day(db, welder.id, DAY, viewer=lead)
    own = await production_reads.worker_day(db, welder.id, DAY, viewer=welder)

    assert refused is not None and drawn is not None and own is not None
    assert refused["attendance"]["hours"] == 9
    assert refused["attendance"]["start"] is None
    for data in (drawn, own):
        assert datetime.fromisoformat(data["attendance"]["start"]) == at(DAY, -10)


def test_no_viewer_is_never_a_door_grant():
    assert production_reads._sees_door(None, 1) is False


async def test_a_day_without_a_mark_or_a_door_has_no_attendance(
    client, make_worker, auth_cookie, card, scans
):
    welder = await make_worker("worker")
    await scans(await card(), welder, [0, 2], "welded")

    resp = await client.get(
        f"{BASE}/worker/{welder.id}?date={DAY.isoformat()}",
        headers=auth_cookie(await make_worker(role="sub_admin")),
    )

    assert resp.json()["data"]["attendance"] is None


async def test_the_days_read_lists_the_days_with_scans_and_skips_the_empty_one(
    client, make_worker, auth_cookie, card, scans
):
    welder = await make_worker("worker")
    battery = await card()
    await scans(battery, welder, [0, 2, 4], "welded")
    await scans(battery, welder, [0], "welded", day=DAY + timedelta(days=2))

    resp = await client.get(
        f"{BASE}/worker/{welder.id}/days"
        f"?from={(DAY - timedelta(days=1)).isoformat()}&to={(DAY + timedelta(days=3)).isoformat()}",
        headers=auth_cookie(await make_worker(role="sub_admin")),
    )

    assert resp.status_code == 200
    assert resp.json()["data"] == [
        {"day": DAY.isoformat(), "count": 3},
        {"day": (DAY + timedelta(days=2)).isoformat(), "count": 1},
    ]


async def test_the_days_read_refuses_a_range_over_the_limit(client, make_worker, auth_cookie):
    welder = await make_worker("worker")

    resp = await client.get(
        f"{BASE}/worker/{welder.id}/days?from=2026-01-01&to=2026-09-01",
        headers=auth_cookie(await make_worker(role="sub_admin")),
    )

    assert resp.status_code in (400, 422)


async def test_a_hidden_person_is_missing_below_the_gate_and_drawn_for_a_director(
    client, make_worker, auth_cookie, card, scans
):
    hidden = await make_worker("worker", specialization="welder", is_hidden=True)
    await scans(await card(), hidden, [0, 2], "welded")
    senior = await make_worker(role="sub_admin")
    director = await make_worker(role="super_admin")
    day = f"{BASE}/worker/{hidden.id}?date={DAY.isoformat()}"
    days = f"{BASE}/worker/{hidden.id}/days?from={DAY.isoformat()}&to={DAY.isoformat()}"
    missing = await client.get(f"{BASE}/worker/999999999", headers=auth_cookie(senior))

    below = await client.get(day, headers=auth_cookie(senior))
    below_days = await client.get(days, headers=auth_cookie(senior))
    above = await client.get(day, headers=auth_cookie(director))
    above_days = await client.get(days, headers=auth_cookie(director))

    # The board's answer: the same 404 and the same sentence as a card that does not exist.
    assert below.status_code == 404
    assert below.json() == missing.json()
    assert below_days.status_code == 404
    assert above.status_code == 200
    assert len(above.json()["data"]["events"]) == 2
    assert above_days.json()["data"] == [{"day": DAY.isoformat(), "count": 2}]


async def test_the_phone_draws_its_own_day_with_the_same_fields(
    client, make_worker, auth_cookie, card, table, scans
):
    welder = await make_worker("worker", specialization="welder")
    battery = await card()
    weld = await table("welding", "Зварка 2_0")
    events = await scans(battery, welder, [0, 2, 4, 4.5], "welded", weld)

    own = await client.get(f"{OWN}?date={DAY.isoformat()}", headers=auth_cookie(welder))
    own_days = await client.get(
        f"{OWN}/days?from={DAY.isoformat()}&to={DAY.isoformat()}", headers=auth_cookie(welder)
    )

    assert own.status_code == 200
    data = own.json()["data"]
    by_id = {event["id"]: event for event in data["events"]}
    # 08:04 and 08:04:30 are one pile of two, timed over the gap before it.
    assert by_id[events[2].id]["batch_size"] == 2
    assert by_id[events[3].id]["batch_head"] == events[2].id
    assert by_id[events[2].id]["interval_seconds"] == 60
    assert by_id[events[0].id]["workplace_label"] == "Зварка 2_0"
    assert data["family_norms"] == {"welded": 40}
    assert data["batch_sizes"] == [2]
    for field in ("breaks_schedule", "norm_articles", "day_norm", "attendance"):
        assert field in data
    # Self-scoped: no pass number, no source, no other person's name.
    assert "pass_no" not in by_id[events[0].id]
    assert "worker_name" not in by_id[events[0].id]
    assert own_days.json()["data"] == [{"day": DAY.isoformat(), "count": 4}]
