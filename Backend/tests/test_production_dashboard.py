"""The production board and the per-person reads answer in the contract's shape (batch «З», «З-4»).

The board counts units by where they stand now and events by the chosen Kyiv
day; the two per-person reads sit behind VIEW_ALL_LOGS and the board behind
VIEW_PRODUCTION. A senior holds the board's right since «КЯ-4» (25.10.2026,
the one section he corrects the book in) and still not the per-person one.
Events land on a fixed past day unless the subject is «today».
"""

import uuid
from datetime import date, datetime, timedelta

import pytest
from sqlalchemy import text

from api.routers.production_reads import WORKER_NOT_FOUND
from core.schemas import post_label
from core.serials import mint_serial
from core.timeutils import start_of_day_kyiv, today_kyiv
from database.models import BatteryConfig, BatteryUnit, StageEvent, Workplace, WorkplaceBinding

pytestmark = pytest.mark.db

DAY = date(2026, 9, 3)
BASE = "/api/v1/production"


def at(minute: int, day: date = DAY) -> datetime:
    return start_of_day_kyiv(day) + timedelta(hours=8, minutes=minute)


@pytest.fixture
def make_card(db):
    async def _make(norm: int = 1, norm_weld: int | None = None) -> BatteryConfig:
        card = BatteryConfig(
            name=f"PRO-BOARD-{uuid.uuid4().hex[:8]}", norm=norm, norm_weld=norm_weld
        )
        db.add(card)
        await db.flush()
        return card

    return _make


@pytest.fixture
def make_unit(db):
    async def _make(card, stage: str = "assembled", **kw) -> BatteryUnit:
        n = (await db.execute(text("SELECT nextval('battery_unit_serial_seq')"))).scalar_one()
        unit = BatteryUnit(serial=mint_serial(n), battery_id=card.id, current_stage=stage, **kw)
        db.add(unit)
        await db.flush()
        return unit

    return _make


@pytest.fixture
def make_event(db):
    async def _make(unit, stage: str, worker=None, when=None, **kw) -> StageEvent:
        event = StageEvent(
            unit_id=unit.id,
            stage=stage,
            worker_id=worker.id if worker is not None else None,
            specialization_code=worker.specialization if worker is not None else None,
            scanned_at=when or at(0),
            source=kw.pop("source", "station"),
            **kw,
        )
        db.add(event)
        await db.flush()
        return event

    return _make


async def read(client, headers, path: str, day: date | None = DAY):
    query = f"?date={day.isoformat()}" if day else ""
    return await client.get(f"{BASE}{path}{query}", headers=headers)


async def test_a_senior_reads_the_board_and_not_a_named_persons_day(
    client, make_worker, auth_cookie
):
    senior = await make_worker(role="senior")
    for path in ("/dashboard", "/reconcile"):
        resp = await read(client, auth_cookie(senior), path)
        assert resp.status_code == 200, path
    for path in (f"/worker/{senior.id}", f"/norms/{senior.id}"):
        resp = await read(client, auth_cookie(senior), path)
        assert resp.status_code == 403, path


async def test_the_board_needs_view_production_and_a_persons_day_view_all_logs(
    client, make_worker, auth_cookie
):
    """HR reads everybody's logs and was not given the floor: the two gates are two rights."""
    hr = await make_worker(role="hr")
    foreman = await make_worker(role="sub_admin")

    assert (await read(client, auth_cookie(hr), "/dashboard")).status_code == 403
    assert (await read(client, auth_cookie(hr), f"/worker/{hr.id}")).status_code == 200
    for path in ("/dashboard", "/reconcile", f"/worker/{hr.id}", f"/norms/{hr.id}"):
        resp = await read(client, auth_cookie(foreman), path)
        assert resp.status_code == 200, path
        assert resp.json()["status"] == "success"


async def test_wip_counts_units_where_they_stand_and_leaves_scrapped_out(
    client, make_worker, auth_cookie, make_card, make_unit
):
    """Three stages are missing from the row, and all three absences are the contract.

    `scrapped`, because a written-off pack is not work in progress. `printed`
    and `discarded` since «П-1» (20.09.2026): a minted serial is paper until
    somebody scans it on a filled holder, and a label thrown away is paper that
    will never carry one — neither is a pack standing on a rack. `assembled` is
    back in the row and honest now: it counts packs that were scanned at the
    assembly bench and wait for welding, which is what the owner read the
    column as in the first place when it still counted stickers.
    """
    card = await make_card()
    for stage in ("assembled", "assembled", "welded"):
        await make_unit(card, stage)
    await make_unit(card, "printed")
    await make_unit(card, "discarded", discarded_at=at(0), discarded_by_name="Дев Бригадир")
    await make_unit(card, "defect", defect_reason="Обрив", defect_stage="ВТК")
    await make_unit(card, "scrapped", defect_reason="Обрив", defect_stage="ВТК")

    resp = await read(client, auth_cookie(await make_worker(role="sub_admin")), "/dashboard")

    [row] = [r for r in resp.json()["data"]["wip"] if r["battery_id"] == card.id]
    # The racks' ages ride beside the counts since «П-2»; `test_rack_ages.py` reads them.
    assert set(row.pop("ages")) == {"assembled", "welded", "soldered"}
    assert row == {
        "battery_id": card.id,
        "battery_name": card.name,
        "assembled": 2,
        "welded": 1,
        "soldered": 0,
        "ready": 0,
        "defect": 1,
    }


async def test_ready_today_and_unattributed_read_the_chosen_day(
    client, make_worker, auth_cookie, make_card, make_unit, make_event
):
    """A reprint is a label and a panel defect is a desk decision: neither is unattributed work."""
    tester = await make_worker()
    card = await make_card()
    for minute in (0, 1):
        await make_event(await make_unit(card, "ready"), "tested_ok", tester, at(minute))
    await make_event(await make_unit(card, "ready"), "tested_ok", tester, at(0, DAY - timedelta(1)))
    await make_event(await make_unit(card, "welded"), "welded", None, at(5))
    await make_event(await make_unit(card), "reprint", None, at(6))
    await make_event(
        await make_unit(card, "defect", defect_reason="Обрив", defect_stage="ВТК"),
        "tested_defect",
        None,
        at(7),
        source="manual",
        defect_reason="Обрив",
        defect_stage="ВТК",
    )

    data = (
        await read(client, auth_cookie(await make_worker(role="sub_admin")), "/dashboard")
    ).json()["data"]

    assert data["date"] == DAY.isoformat()
    assert [r for r in data["ready_today"] if r["battery_id"] == card.id] == [
        {"battery_id": card.id, "battery_name": card.name, "count": 2}
    ]
    assert data["unattributed"] == 1


async def test_a_person_carries_counts_the_whole_day_norm_and_the_last_scan(
    client, make_worker, auth_cookie, make_card, make_unit, make_event
):
    """Counts are every pass; the bar is the net credit across both tasks — 2/4 + 1/2 is 100 %.

    The pass-2 weld is a pass-through («КЯ-3»): its pack was welded on pass 1
    by somebody else the day before and no defect named welding, so it shows
    in `counts.welded` and is worth nothing.
    """
    worker, earlier = await make_worker(), await make_worker()
    weld_card = await make_card(norm_weld=4)
    solder_card = await make_card(norm=2)
    for minute in (0, 1):
        await make_event(await make_unit(weld_card, "welded"), "welded", worker, at(minute))
    await make_event(await make_unit(solder_card, "soldered"), "soldered", worker, at(30))
    reworked = await make_unit(weld_card, "welded", rework_pass=2)
    await make_event(reworked, "welded", earlier, at(0, DAY - timedelta(days=1)))
    await make_event(reworked, "welded", worker, at(40), pass_no=2)

    data = (
        await read(client, auth_cookie(await make_worker(role="sub_admin")), "/dashboard")
    ).json()["data"]

    [person] = [p for p in data["people"] if p["worker_id"] == worker.id]
    assert person["full_name"] == worker.full_name
    assert person["post_label"] == post_label(worker.specialization)
    assert person["photo_version"] is None
    assert person["workplace_code"] is None
    assert person["counts"] == {
        "printed": 0,
        "assembled": 0,
        "welded": 3,
        "soldered": 1,
        "tested_ok": 0,
        "tested_defect": 0,
    }
    assert {k: person["norm"][k] for k in ("percent", "without_norm")} == {
        "percent": 100.0,
        "without_norm": 0,
    }
    assert person["credit"]["welding"] == 2
    assert person["credit"]["soldering"] == 1
    # «У-5»: the clock rides the row and follows the last counted unit — the
    # solder at minute 30 (the pass-2 weld is not counted): one of two is left.
    assert person["norm"]["clock"]["task"] == "soldering"
    assert person["norm"]["clock"]["packs_left"] == 1
    # A shared screen draws no hryvnia, and a senior reads the board since «КЯ-4».
    assert "bonus_kopecks" not in person["norm"]["clock"]
    assert "rate_missing" not in person["norm"]["clock"]
    assert datetime.fromisoformat(person["last_scan_at"]) == at(40)


async def test_the_defect_shelf_names_whoever_found_it_last(
    client, make_worker, auth_cookie, make_card, make_unit, make_event
):
    first, last = await make_worker(), await make_worker()
    card = await make_card()
    unit = await make_unit(card, "defect", defect_reason="Обрив", defect_stage="ВТК")
    for who, minute in ((first, 0), (last, 30)):
        await make_event(
            unit, "tested_defect", who, at(minute), defect_reason="Обрив", defect_stage="ВТК"
        )

    data = (
        await read(client, auth_cookie(await make_worker(role="sub_admin")), "/dashboard")
    ).json()["data"]

    [shelved] = [u for u in data["defect_shelf"] if u["id"] == unit.id]
    assert shelved["serial"] == unit.serial
    assert shelved["battery_name"] == card.name
    assert shelved["current_stage"] == "defect"
    assert (shelved["defect_reason"], shelved["defect_stage"]) == ("Обрив", "ВТК")
    assert shelved["found_by_name"] == last.full_name
    assert datetime.fromisoformat(shelved["defect_at"]) == at(30)


async def test_a_defect_marked_at_the_panel_names_its_finder_but_puts_him_on_no_board(
    client, make_worker, auth_cookie, make_card, make_unit, make_event
):
    """`mark_defect` writes `tested_defect` under the desk user's name, source `manual`.

    The shelf says who found it; the people board and his day's counts do not
    treat a decision at a desk as a scan at a table.
    """
    manager = await make_worker(role="sub_admin")
    card = await make_card()
    unit = await make_unit(card, "defect", defect_reason="Обрив", defect_stage="ВТК")
    event = await make_event(
        unit,
        "tested_defect",
        manager,
        at(10),
        source="manual",
        defect_reason="Обрив",
        defect_stage="ВТК",
    )
    headers = auth_cookie(manager)

    board = (await read(client, headers, "/dashboard")).json()["data"]
    day = (await read(client, headers, f"/worker/{manager.id}")).json()["data"]

    [shelved] = [u for u in board["defect_shelf"] if u["id"] == unit.id]
    assert shelved["found_by_name"] == manager.full_name
    assert all(p["worker_id"] != manager.id for p in board["people"])
    assert [e["id"] for e in day["events"]] == [event.id]
    assert day["events"][0]["source"] == "manual"
    assert day["counts"] == {
        "printed": 0,
        "assembled": 0,
        "welded": 0,
        "soldered": 0,
        "tested_ok": 0,
        "tested_defect": 0,
    }


async def test_a_serial_typed_in_at_a_table_counts_like_a_scan(
    db, client, make_worker, auth_cookie, make_card, make_unit, make_event
):
    """The station's «Ввести серійний номер вручну» is `manual` too, but a table did the work.

    Only a desk decision — manual with no table — stays off the board. A serial
    typed in at a table is credited, counted and in the bind rate like the scan
    it replaces; wave 3's review found it credited and then missing.
    """
    welder = await make_worker()
    table = Workplace(code=f"t_{uuid.uuid4().hex[:8]}", station_kind="welding", label_uk="Зварка")
    db.add(table)
    await db.flush()
    card = await make_card(norm_weld=2)
    for worker, minute in ((welder, 3), (None, 4)):
        await make_event(
            await make_unit(card, "welded"),
            "welded",
            worker,
            at(minute),
            source="manual",
            workplace_id=table.id,
        )
    headers = auth_cookie(await make_worker(role="sub_admin"))

    board = (await read(client, headers, "/dashboard")).json()["data"]
    day = (await read(client, headers, f"/worker/{welder.id}")).json()["data"]
    totals = (await read(client, headers, "/reconcile")).json()["data"]["totals"]

    [person] = [p for p in board["people"] if p["worker_id"] == welder.id]
    assert person["counts"]["welded"] == 1
    assert day["counts"]["welded"] == 1
    assert board["unattributed"] == 1
    assert totals["bind_rate"] == 0.5


async def test_a_person_holding_a_table_is_on_todays_board_only(
    db, client, make_worker, auth_cookie
):
    worker = await make_worker()
    table = Workplace(code=f"t_{uuid.uuid4().hex[:8]}", station_kind="welding", label_uk="Зварка")
    db.add(table)
    await db.flush()
    db.add(WorkplaceBinding(workplace_id=table.id, worker_id=worker.id))
    await db.flush()
    headers = auth_cookie(await make_worker(role="sub_admin"))

    today = (await read(client, headers, "/dashboard", today_kyiv())).json()["data"]
    past = (await read(client, headers, "/dashboard")).json()["data"]

    [person] = [p for p in today["people"] if p["worker_id"] == worker.id]
    assert person["workplace_code"] == table.code
    assert person["last_scan_at"] is None
    assert person["norm"] == {"percent": None, "without_norm": 0, "clock": None}
    assert all(p["worker_id"] != worker.id for p in past["people"])


async def test_a_persons_day_lists_the_events_newest_first(
    client, make_worker, auth_cookie, make_card, make_unit, make_event
):
    worker = await make_worker()
    card = await make_card()
    older = await make_event(await make_unit(card, "welded"), "welded", worker, at(0))
    newer = await make_event(await make_unit(card, "ready"), "tested_ok", worker, at(20))
    await make_event(await make_unit(card, "welded"), "welded", worker, at(0, DAY - timedelta(1)))

    resp = await read(
        client, auth_cookie(await make_worker(role="sub_admin")), f"/worker/{worker.id}"
    )

    data = resp.json()["data"]
    assert data["worker"] == {"id": worker.id, "full_name": worker.full_name}
    assert [e["id"] for e in data["events"]] == [newer.id, older.id]
    assert data["events"][0]["worker_name"] == worker.full_name
    assert data["events"][0]["battery_name"] == card.name
    assert data["counts"] == {
        "printed": 0,
        "assembled": 0,
        "welded": 1,
        "soldered": 0,
        "tested_ok": 1,
        "tested_defect": 0,
    }


async def test_the_norms_route_answers_the_persons_norm_day(
    client, make_worker, auth_cookie, make_card, make_unit, make_event
):
    worker = await make_worker()
    card = await make_card(norm_weld=2)
    await make_event(await make_unit(card, "welded"), "welded", worker, at(0))

    resp = await read(
        client, auth_cookie(await make_worker(role="sub_admin")), f"/norms/{worker.id}"
    )

    data = resp.json()["data"]
    assert data["worker_id"] == worker.id
    assert data["date"] == DAY.isoformat()
    assert data["source"] == "scans"
    assert data["tasks"][0]["percent"] == 50.0


async def test_an_unknown_card_is_refused_with_a_sentence(client, make_worker, auth_cookie):
    headers = auth_cookie(await make_worker(role="sub_admin"))
    for path in ("/worker/2147483000", "/norms/2147483000"):
        resp = await read(client, headers, path)
        assert resp.status_code == 404, path
        assert resp.json()["detail"] == WORKER_NOT_FOUND
