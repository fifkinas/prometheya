"""
What a person reads about their own day on the scanned floor («М-5», 17.09.2026).

Two routes under `/auth/profile`, both self-scoped the way «Оплата» is: no
worker id in the path, no worker id in a query, the cookie is the identity.
The point of the batch is that the person who fills cell holders was invisible
to every read path until now — `printed` is the count that fixes it, and it
is split by article because the owner asked which models.

The key is `printed`, not `assembled`: `create_units` stamps a unit at the mint,
so the figure counts LABELS that came off a printer, not packs anybody built.
It was called `assembled` until 19.09.2026 («П-0»); the stage literal in the
database keeps that name, the count does not.
"""

import uuid

import pytest
from sqlalchemy import select

import services.production_service as production
from core.netpolicy import BIND_OFF_LAN_DETAIL, WORKERS_LAN_ONLY_DETAIL
from core.timeutils import now_kyiv, today_kyiv
from database.models import (
    BatteryConfig,
    BatteryUnit,
    StageEvent,
    Workplace,
    WorkplaceBinding,
)
from services import production_reads, unit_labels
from services.unit_labels import LabelRun as Run
from services.ws_manager import manager

pytestmark = pytest.mark.db

TABLE = "/api/v1/auth/profile/table"
PRODUCTION = "/api/v1/auth/profile/production"


@pytest.fixture(autouse=True)
def quiet_topics(monkeypatch):
    async def swallow(topic: str, reason: str) -> None:
        return None

    monkeypatch.setattr(manager, "notify_topic", swallow)


@pytest.fixture(autouse=True)
def printer(monkeypatch):
    async def queue(db, serials, battery, made_on, printer=None):
        return Run("spec", "Принтер специфікацій", None, [], None)

    monkeypatch.setattr(unit_labels, "queue_unit_labels", queue)


async def make_workplace(db, kind: str | None = "assembly") -> Workplace:
    workplace = Workplace(
        code=f"s_{uuid.uuid4().hex[:10]}",
        station_kind=kind,
        label_uk=f"Стіл {uuid.uuid4().hex[:4]}",
    )
    db.add(workplace)
    await db.flush()
    return workplace


async def make_battery(db, name: str | None = None) -> BatteryConfig:
    battery = BatteryConfig(name=name or f"PRO-SP-{uuid.uuid4().hex[:8]}", norm=1, is_active=True)
    db.add(battery)
    await db.flush()
    return battery


async def bind(db, worker, workplace) -> WorkplaceBinding:
    binding = WorkplaceBinding(workplace_id=workplace.id, worker_id=worker.id, bound_at=now_kyiv())
    db.add(binding)
    await db.flush()
    return binding


# --------------------------------------------------------------------------
# «Стіл»
# --------------------------------------------------------------------------


async def test_a_person_at_no_table_is_told_so_and_not_refused(client, make_worker, auth_cookie):
    """The cabinet asks this on every load; «you hold no table» is an answer."""
    worker = await make_worker("worker")

    resp = await client.get(TABLE, headers=auth_cookie(worker))

    assert resp.status_code == 200, resp.text
    assert resp.json()["data"] == {
        "binding": None,
        "printer": None,
        "current_battery": None,
        "orders_only": False,
    }


async def test_the_tab_names_the_table_its_printer_and_the_current_pack(
    client, db, make_worker, auth_cookie
):
    lead = await make_worker("shift_lead")
    worker = await make_worker("worker", specialization="assembler")
    table = await make_workplace(db)
    battery = await make_battery(db)
    await production.set_current_battery(db, battery.id, lead)
    await bind(db, worker, table)

    resp = await client.get(TABLE, headers=auth_cookie(worker))

    data = resp.json()["data"]
    assert data["binding"]["workplace"]["code"] == table.code
    assert data["binding"]["bound_at"] is not None
    assert data["binding"]["moved_from"] is None
    assert data["current_battery"]["id"] == battery.id
    # No printer of its own: the plant's machine prints, and the tab says whose.
    assert data["printer"]["own"] is False
    assert data["printer"]["state"] in {production.PRINTER_READY, production.PRINTER_NONE}


async def test_a_table_that_does_not_assemble_shows_no_printer_line(
    client, db, make_worker, auth_cookie
):
    """A welder has no «Друкувати» button, so naming a printer would name a
    thing they cannot use."""
    welder = await make_worker("worker", specialization="welder")
    table = await make_workplace(db, "welding")
    await bind(db, welder, table)

    resp = await client.get(TABLE, headers=auth_cookie(welder))

    data = resp.json()["data"]
    assert data["binding"]["workplace"]["code"] == table.code
    assert data["printer"] is None
    assert data["current_battery"] is None


@pytest.fixture
async def pick_mode(db):
    """The settings row is the plant's one row: put it back whatever a test does."""
    before = (await production.ensure_settings(db)).assembly_pick_mode
    yield
    settings = await production.ensure_settings(db)
    settings.assembly_pick_mode = before
    await db.commit()


async def test_orders_only_tells_the_assembler_the_phone_cannot_print_the_run(
    client, db, make_worker, auth_cookie, pick_mode
):
    """In «order» mode `create_units` refuses a run without an order, and the
    phone's run form sends none — the tab must know before the button
    (E1 (c), 05.10.2026). Only an assembly table prints a run, so a welder's
    tab never carries the flag, and in «both» mode nobody's does."""
    lead = await make_worker("shift_lead")
    assembler = await make_worker("worker", specialization="assembler")
    welder = await make_worker("worker", specialization="welder")
    await bind(db, assembler, await make_workplace(db))
    await bind(db, welder, await make_workplace(db, "welding"))

    both = await client.get(TABLE, headers=auth_cookie(assembler))
    assert both.json()["data"]["orders_only"] is False

    await production.set_pick_mode(db, "order", lead)

    assembly = await client.get(TABLE, headers=auth_cookie(assembler))
    welding = await client.get(TABLE, headers=auth_cookie(welder))
    assert assembly.json()["data"]["orders_only"] is True
    assert welding.json()["data"]["orders_only"] is False


async def test_the_move_that_seated_the_person_here_is_named(client, db, make_worker, auth_cookie):
    """The bind screen now hands the person to their cabinet, so the notice
    has to survive the trip."""
    worker = await make_worker("worker", specialization="welder")
    first = await make_workplace(db, "welding")
    second = await make_workplace(db, "soldering")
    await production.bind_worker(db, worker, first.code)
    await production.bind_worker(db, worker, second.code)

    resp = await client.get(TABLE, headers=auth_cookie(worker))

    data = resp.json()["data"]
    assert data["binding"]["workplace"]["code"] == second.code
    assert data["binding"]["moved_from"] == {"code": first.code, "label_uk": first.label_uk}


async def test_a_table_left_earlier_is_not_reported_as_a_move(client, db, make_worker, auth_cookie):
    """«Звільнити стіл» and «пересісти» are different facts; only the second
    one is a move, and it is keyed by the instant both rows share."""
    worker = await make_worker("worker", specialization="welder")
    first = await make_workplace(db, "welding")
    second = await make_workplace(db, "soldering")
    await production.bind_worker(db, worker, first.code)
    await production.release_binding(db, worker)
    await production.bind_worker(db, worker, second.code)

    resp = await client.get(TABLE, headers=auth_cookie(worker))

    assert resp.json()["data"]["binding"]["moved_from"] is None


async def test_off_the_plant_these_reads_answer_what_every_worker_route_answers(
    client, db, make_worker, auth_cookie
):
    """No gate of their own: a worker's cookie is honoured on the LAN and
    nowhere else, and `get_current_user` says so in one sentence for the pay
    tab, the stats and these two alike. What matters is which sentence: the
    bind gate's «scan the code again» is a repair for somebody standing at a
    table, and it would be nonsense on a read from a bus."""
    worker = await make_worker("worker", specialization="assembler")
    table = await make_workplace(db)
    await bind(db, worker, table)
    off_the_plant = {**auth_cookie(worker), "X-Forwarded-For": "203.0.113.7"}

    for route in (TABLE, PRODUCTION):
        resp = await client.get(route, headers=off_the_plant)
        assert resp.status_code == 403, resp.text
        assert resp.json()["detail"] == WORKERS_LAN_ONLY_DETAIL
        assert resp.json()["detail"] != BIND_OFF_LAN_DETAIL


async def test_without_a_session_there_is_no_profile(client):
    assert (await client.get(TABLE)).status_code == 401
    assert (await client.get(PRODUCTION)).status_code == 401


# --------------------------------------------------------------------------
# «Виробництво за сканами»
# --------------------------------------------------------------------------


async def test_the_labels_a_person_printed_are_counted_and_split_by_article(
    client, db, make_worker, auth_cookie
):
    worker = await make_worker("worker", specialization="assembler")
    table = await make_workplace(db)
    one = await make_battery(db, f"PRO-AAA-{uuid.uuid4().hex[:6]}")
    two = await make_battery(db, f"PRO-BBB-{uuid.uuid4().hex[:6]}")
    await bind(db, worker, table)
    await production.create_units(db, table.code, one.id, 3, actor=worker)
    await production.create_units(db, table.code, two.id, 1, actor=worker)

    resp = await client.get(PRODUCTION, headers=auth_cookie(worker))

    data = resp.json()["data"]
    assert data["date"] == today_kyiv().isoformat()
    assert data["counts"]["printed"] == 4
    assert data["printed_by_battery"] == [
        {"battery_id": one.id, "battery_name": one.name, "count": 3},
        {"battery_id": two.id, "battery_name": two.name, "count": 1},
    ]
    # Assembly is not welding: no norm is claimed for it anywhere.
    assert data["norm"]["percent"] is None


async def test_the_same_count_reaches_the_peoples_board(db, make_worker):
    """One number, two screens: the assembler is on the board for the same
    reason he is in his own cabinet."""
    worker = await make_worker("worker", specialization="assembler")
    table = await make_workplace(db)
    battery = await make_battery(db)
    await bind(db, worker, table)
    await production.create_units(db, table.code, battery.id, 2, actor=worker)

    board = await production_reads.dashboard(db, today_kyiv())

    row = next(person for person in board["people"] if person["worker_id"] == worker.id)
    assert row["counts"]["printed"] == 2


async def test_a_pack_nobody_was_bound_for_is_credited_to_nobody(
    client, db, make_worker, auth_cookie
):
    worker = await make_worker("worker", specialization="assembler")
    table = await make_workplace(db)
    battery = await make_battery(db)
    await production.create_units(db, table.code, battery.id, 2)

    resp = await client.get(PRODUCTION, headers=auth_cookie(worker))

    data = resp.json()["data"]
    assert data["counts"]["printed"] == 0
    assert data["printed_by_battery"] == []


async def test_an_assembly_scan_credits_the_scanner_not_the_printer(
    client, db, make_worker, auth_cookie
):
    """«Надруковано» and «зібрано» are two people's facts more often than one.

    The mint credits whoever pressed «Друкувати»; the scan credits whoever
    holds the table when the filled holder is read. A shift that prints in the
    morning and assembles after lunch would put both figures on the morning's
    person if the scan followed the label instead of the binding.
    """
    printed_by = await make_worker("worker", specialization="assembler")
    scanned_by = await make_worker("worker", specialization="assembler")
    table = await make_workplace(db)
    battery = await make_battery(db)
    binding = await bind(db, printed_by, table)
    minted = await production.create_units(db, table.code, battery.id, 2, actor=printed_by)
    binding.released_at = now_kyiv()
    binding.release_reason = "left"
    await bind(db, scanned_by, table)
    await production.record_scan(db, minted["units"][0]["serial"], table.code)

    mint_day = (await client.get(PRODUCTION, headers=auth_cookie(printed_by))).json()["data"]
    scan_day = (await client.get(PRODUCTION, headers=auth_cookie(scanned_by))).json()["data"]

    assert mint_day["counts"]["printed"] == 2
    assert mint_day["counts"]["assembled"] == 0
    assert scan_day["counts"]["printed"] == 0
    assert scan_day["counts"]["assembled"] == 1
    # The pack the second person scanned is in his own list, under its stage.
    assert [event["stage"] for event in scan_day["events"]] == ["assembled"]


async def test_a_persons_scans_are_their_own_and_carry_no_bookkeeping(
    client, db, make_worker, auth_cookie
):
    worker = await make_worker("worker", specialization="welder")
    other = await make_worker("worker", specialization="welder")
    table = await make_workplace(db, "welding")
    battery = await make_battery(db)
    # One pack each: the same stage on one pack twice is refused by the index
    # that stops a second scan, which is another test's subject.
    units = {}
    for person in (worker, other):
        unit = BatteryUnit(
            serial=f"{uuid.uuid4().int % 10**10:010d}",
            battery_id=battery.id,
            current_stage="welded",
            rework_pass=1,
        )
        db.add(unit)
        await db.flush()
        units[person.id] = unit
    db.add_all(
        [
            StageEvent(
                unit_id=units[person.id].id,
                stage="welded",
                pass_no=1,
                worker_id=person.id,
                workplace_id=table.id,
                scanned_at=now_kyiv(),
                source="station",
            )
            for person in (worker, other)
        ]
    )
    await db.flush()

    resp = await client.get(PRODUCTION, headers=auth_cookie(worker))

    data = resp.json()["data"]
    assert data["counts"]["welded"] == 1
    assert len(data["events"]) == 1
    event = data["events"][0]
    assert event["serial"] == units[worker.id].serial
    assert event["workplace_code"] == table.code
    # The floor's own bookkeeping stays on the floor; «КЯ-15» added what
    # «Мій день» draws, and still no pass number, source or name.
    assert set(event) == {
        "serial",
        "battery_name",
        "stage",
        "workplace_code",
        "scanned_at",
        "defect_reason",
        "defect_stage",
        "id",
        "family",
        "workplace_label",
        "battery_id",
        "battery_color",
        "interval_seconds",
        "is_break",
        "batch_size",
        "batch_head",
        "counted",
    }


async def test_the_premium_the_plant_does_not_pay_is_not_on_the_phone(
    client, db, make_worker, auth_cookie
):
    """`piece_bonus_enabled` is off and «З-7» ships the payroll line last; a
    figure on a phone is read as a promise. The one premium figure on the phone
    is the clock's display line («У-5»), and with no scan there is no clock."""
    worker = await make_worker("worker", specialization="welder")

    resp = await client.get(PRODUCTION, headers=auth_cookie(worker))

    norm = resp.json()["data"]["norm"]
    assert set(norm) == {"percent", "without_norm", "source", "tasks", "clock"}
    assert norm["clock"] is None
    assert "bonus_kopecks" not in resp.text
    assert "threshold" not in resp.text


async def test_the_day_asked_for_is_the_day_answered(client, db, make_worker, auth_cookie):
    worker = await make_worker("worker", specialization="assembler")
    table = await make_workplace(db)
    battery = await make_battery(db)
    await bind(db, worker, table)
    await production.create_units(db, table.code, battery.id, 1, actor=worker)

    resp = await client.get(f"{PRODUCTION}?date=2026-01-05", headers=auth_cookie(worker))

    data = resp.json()["data"]
    assert data["date"] == "2026-01-05"
    assert data["counts"]["printed"] == 0
    assert data["events"] == []


async def test_nobody_reads_anybody_elses_day_through_this_route(
    client, db, make_worker, auth_cookie
):
    """There is no worker id to pass, and a query that looks like one is not
    a parameter this route has."""
    worker = await make_worker("worker", specialization="assembler")
    other = await make_worker("worker", specialization="assembler")
    table = await make_workplace(db)
    battery = await make_battery(db)
    await bind(db, other, table)
    await production.create_units(db, table.code, battery.id, 2, actor=other)

    resp = await client.get(f"{PRODUCTION}?worker_id={other.id}", headers=auth_cookie(worker))

    assert resp.status_code == 200, resp.text
    assert resp.json()["data"]["counts"]["printed"] == 0
    mine = (
        (await db.execute(select(BatteryUnit).where(BatteryUnit.created_by_id == worker.id)))
        .scalars()
        .all()
    )
    assert mine == []
