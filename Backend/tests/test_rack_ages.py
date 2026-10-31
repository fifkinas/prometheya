"""The racks by age and one pack's history («П-2» with «Знайти виріб» of «О-8», 26.09.2026).

A rack is a stage: racks carry no code, and a pack moves one way, so what it
waits for is where it stands. Its age is the time since its latest event —
the move onto the rack — and a rack that holds a pack past the owner's week
says how many. A pack's history is every event, oldest first, with the time
each step took.
"""

import uuid
from datetime import datetime, timedelta
from urllib.parse import quote

import pytest
from sqlalchemy import text

from core.serials import BAD_CHECK_DIGIT, mint_serial, serial_for_people
from core.timeutils import now_kyiv
from database.models import BatteryConfig, BatteryUnit, ErasedLabel, StageEvent, Workplace
from services import production_reads
from services.production_reads import NOT_A_SERIAL, RACK_AGE_WARN_DAYS, UNIT_NOT_FOUND

pytestmark = pytest.mark.db

BASE = "/api/v1/production"


@pytest.fixture
def make_card(db):
    async def _make() -> BatteryConfig:
        card = BatteryConfig(name=f"PRO-RACK-{uuid.uuid4().hex[:8]}", norm=1)
        db.add(card)
        await db.flush()
        return card

    return _make


@pytest.fixture
def make_unit(db):
    async def _make(card, stage: str = "assembled", created_at=None, **kw) -> BatteryUnit:
        n = (await db.execute(text("SELECT nextval('battery_unit_serial_seq')"))).scalar_one()
        unit = BatteryUnit(
            serial=mint_serial(n),
            battery_id=card.id,
            current_stage=stage,
            created_at=created_at or now_kyiv() - timedelta(days=30),
            **kw,
        )
        db.add(unit)
        await db.flush()
        return unit

    return _make


@pytest.fixture
def make_event(db):
    async def _make(unit, stage: str, when, worker=None, workplace=None, **kw) -> StageEvent:
        event = StageEvent(
            unit_id=unit.id,
            stage=stage,
            worker_id=worker.id if worker is not None else None,
            workplace_id=workplace.id if workplace is not None else None,
            scanned_at=when,
            source=kw.pop("source", "station"),
            **kw,
        )
        db.add(event)
        await db.flush()
        return event

    return _make


async def make_table(db, kind: str) -> Workplace:
    table = Workplace(code=f"r_{uuid.uuid4().hex[:10]}", station_kind=kind, label_uk=f"Стіл {kind}")
    db.add(table)
    await db.flush()
    return table


async def test_a_racks_age_is_its_oldest_packs_latest_event(db, make_card, make_unit, make_event):
    card = await make_card()
    now = now_kyiv()
    old = await make_unit(card, "welded")
    await make_event(old, "assembled", now - timedelta(days=9))
    await make_event(old, "welded", now - timedelta(days=3))
    young = await make_unit(card, "welded")
    await make_event(young, "welded", now - timedelta(hours=2))
    # A reprint is paper, not a move: it does not make the pack younger.
    await make_event(old, "reprint", now - timedelta(minutes=5))

    ages = await production_reads.rack_ages(db, now)

    oldest = ages[(card.id, "welded")]
    assert oldest["over_week"] == 0
    assert datetime.fromisoformat(oldest["oldest_at"]) == now - timedelta(days=3)


async def test_a_pack_with_no_event_is_as_old_as_its_label(db, make_card, make_unit):
    card = await make_card()
    now = now_kyiv()
    await make_unit(card, "assembled", created_at=now - timedelta(days=10))

    ages = await production_reads.rack_ages(db, now)

    assert ages[(card.id, "assembled")]["over_week"] == 1


async def test_the_week_is_counted_from_seven_days_exactly(db, make_card, make_unit, make_event):
    card = await make_card()
    now = now_kyiv()
    on_the_day = await make_unit(card, "soldered")
    await make_event(on_the_day, "soldered", now - timedelta(days=RACK_AGE_WARN_DAYS))
    a_minute_short = await make_unit(card, "soldered")
    await make_event(
        a_minute_short, "soldered", now - timedelta(days=RACK_AGE_WARN_DAYS) + timedelta(minutes=1)
    )

    ages = await production_reads.rack_ages(db, now)

    assert ages[(card.id, "soldered")]["over_week"] == 1


async def test_only_the_three_racks_are_aged(db, make_card, make_unit):
    card = await make_card()
    for stage in ("printed", "ready", "scrapped"):
        await make_unit(card, stage, **({"defect_reason": "x"} if stage == "scrapped" else {}))
    await make_unit(card, "defect", defect_reason="Обрив", defect_stage="ВТК")

    ages = await production_reads.rack_ages(db)

    assert not [key for key in ages if key[0] == card.id]


async def test_the_board_carries_the_ages_beside_the_counts(
    client, make_worker, auth_cookie, make_card, make_unit, make_event
):
    card = await make_card()
    unit = await make_unit(card, "assembled")
    await make_event(unit, "assembled", now_kyiv() - timedelta(days=8))

    resp = await client.get(
        f"{BASE}/dashboard", headers=auth_cookie(await make_worker(role="sub_admin"))
    )

    [row] = [r for r in resp.json()["data"]["wip"] if r["battery_id"] == card.id]
    assert row["assembled"] == 1
    assert set(row["ages"]) == {"assembled", "welded", "soldered"}
    assert row["ages"]["assembled"]["over_week"] == 1
    assert row["ages"]["welded"] == {"oldest_at": None, "over_week": 0}


async def test_a_rack_lists_its_packs_oldest_first_with_who_moved_them(
    db, client, make_worker, auth_cookie, make_card, make_unit, make_event
):
    card = await make_card()
    welder = await make_worker("worker")
    table = await make_table(db, "welding")
    now = now_kyiv()
    newer = await make_unit(card, "welded")
    await make_event(newer, "welded", now - timedelta(hours=1), welder, table)
    older = await make_unit(card, "welded")
    await make_event(older, "welded", now - timedelta(days=2), welder, table)
    await make_unit(card, "assembled")

    resp = await client.get(
        f"{BASE}/rack?stage=welded&battery_id={card.id}",
        headers=auth_cookie(await make_worker(role="sub_admin")),
    )

    data = resp.json()["data"]
    assert data["total"] == 2
    assert data["battery_name"] == card.name
    assert [u["serial"] for u in data["units"]] == [older.serial, newer.serial]
    assert data["units"][0]["last_by_name"] == welder.full_name
    assert data["units"][0]["last_workplace_code"] == table.code


async def test_a_rack_that_is_not_a_rack_is_refused(client, make_worker, auth_cookie):
    resp = await client.get(
        f"{BASE}/rack?stage=ready&battery_id=1",
        headers=auth_cookie(await make_worker(role="sub_admin")),
    )
    assert resp.status_code == 422
    assert "чекає на ВТК" in resp.json()["detail"]


async def test_a_pack_history_is_every_event_with_the_time_each_step_took(
    db, client, make_worker, auth_cookie, make_card, make_unit, make_event
):
    card = await make_card()
    welder = await make_worker("worker")
    table = await make_table(db, "welding")
    printed = now_kyiv() - timedelta(hours=5)
    unit = await make_unit(card, "welded", created_at=printed)
    await make_event(unit, "assembled", printed + timedelta(minutes=30))
    await make_event(unit, "welded", printed + timedelta(minutes=50), welder, table)

    resp = await client.get(
        f"{BASE}/units/{unit.serial}/timeline",
        headers=auth_cookie(await make_worker(role="sub_admin")),
    )

    data = resp.json()["data"]
    assert data["erased"] is None
    assert data["unit"]["serial"] == unit.serial
    assert data["unit"]["current_stage"] == "welded"
    assert [e["stage"] for e in data["events"]] == ["assembled", "welded"]
    assert [e["delta_seconds"] for e in data["events"]] == [1800, 1200]
    assert data["events"][1]["worker_name"] == welder.full_name
    assert data["events"][1]["workplace_code"] == table.code


async def test_a_serial_nobody_printed_is_named_in_the_refusal(client, make_worker, auth_cookie):
    headers = auth_cookie(await make_worker(role="sub_admin"))

    resp = await client.get(f"{BASE}/units/0000000000/timeline", headers=headers)
    assert resp.status_code == 404
    assert resp.json()["detail"] == UNIT_NOT_FOUND.format(serial="0000000000")

    resp = await client.get(f"{BASE}/units/12ab/timeline", headers=headers)
    assert resp.status_code == 422
    assert resp.json()["detail"] == NOT_A_SERIAL


async def test_find_a_pack_takes_the_short_number_a_person_reads(
    client, make_worker, auth_cookie, make_card, make_unit
):
    """«З-12»: «2808» and «№ 2808» find `0000002808`; a wrong check digit is refused by name."""
    unit = await make_unit(await make_card(), "assembled")
    short = unit.serial.lstrip("0")
    headers = auth_cookie(await make_worker(role="sub_admin"))

    for typed in (short, f"№ {short}", unit.serial):
        resp = await client.get(f"{BASE}/units/{quote(typed)}/timeline", headers=headers)
        assert resp.status_code == 200, (typed, resp.text)
        assert resp.json()["data"]["unit"]["serial"] == unit.serial

    wrong = short[:-1] + str((int(short[-1]) + 1) % 10)
    resp = await client.get(f"{BASE}/units/{wrong}/timeline", headers=headers)
    assert resp.status_code == 422
    assert resp.json()["detail"] == BAD_CHECK_DIGIT.format(serial=wrong)

    resp = await client.get(f"{BASE}/units/{'1' * 11}/timeline", headers=headers)
    assert resp.status_code == 422
    assert resp.json()["detail"] == NOT_A_SERIAL

    # A well-formed number nobody printed is named in the form a person reads.
    nobody = mint_serial(999_999_998)
    resp = await client.get(f"{BASE}/units/{nobody.lstrip('0')}/timeline", headers=headers)
    assert resp.status_code == 404
    assert resp.json()["detail"] == UNIT_NOT_FOUND.format(serial=serial_for_people(nobody))


async def test_an_erased_label_answers_with_its_tombstone(
    db, client, make_worker, auth_cookie, make_card
):
    card = await make_card()
    n = (await db.execute(text("SELECT nextval('battery_unit_serial_seq')"))).scalar_one()
    moment = now_kyiv() - timedelta(days=1)
    db.add(
        ErasedLabel(
            serial=mint_serial(n),
            battery_id=card.id,
            battery_name=card.name,
            printed_at=moment,
            printed_by_name="Дев Збирач",
            discarded_at=moment,
            discarded_by_name="Дев Збирач",
            erased_at=moment,
            erased_by_name="Дев Директор",
        )
    )
    await db.flush()

    resp = await client.get(
        f"{BASE}/units/{mint_serial(n)}/timeline",
        headers=auth_cookie(await make_worker(role="sub_admin")),
    )

    data = resp.json()["data"]
    assert data["unit"] is None
    assert data["erased"]["erased_by_name"] == "Дев Директор"
    assert data["events"] == []


async def test_a_line_worker_opens_neither_the_rack_nor_a_pack(client, make_worker, auth_cookie):
    # Not «Старший» since 25.10.2026 («КЯ-4»): he reads the floor, and a pack's
    # timeline is where he credits a scan to the person who did the work.
    worker = auth_cookie(await make_worker(role="worker"))
    for path in ("/rack?stage=welded&battery_id=1", "/units/0000000000/timeline"):
        assert (await client.get(f"{BASE}{path}", headers=worker)).status_code == 403, path
