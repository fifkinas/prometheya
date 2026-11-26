"""
The phone's own table («М-5», 17.09.2026): printing from the cabinet.

The whole authority on this path is the binding. A person scans the sticker on
the table they are standing at, and from that moment the cabinet can mint,
reprint and finish a run — at that table, on that table's printer, and nowhere
else. No table code travels in any body, so no request can name a table its
sender is not standing at, and a right cannot stand in for standing there: a
shift lead who holds MANAGE_PRODUCTION and no binding is refused exactly like
anybody else.

The printer is a recorder here, as in `test_production_units.py`; what a label
looks like is `test_unit_label.py`'s subject.
"""

import uuid

import pytest
from sqlalchemy import select

import services.production_service as production
from core.security import FLOOR_PROOF_REFUSAL
from core.timeutils import now_kyiv
from database.models import (
    BatteryConfig,
    BatteryUnit,
    LabelRun,
    LabelRunItem,
    StageEvent,
    Workplace,
)
from database.models import WorkplaceBinding as Binding
from services import unit_labels
from services.unit_labels import LabelRun as Run
from services.ws_manager import manager

pytestmark = pytest.mark.db

API = "/api/v1/production"
UNITS = f"{API}/my-table/units"
BATTERIES = f"{API}/my-table/batteries"
PRINTER_LABEL = "Принтер столу «Складання 1»"
WAN = {"X-Forwarded-For": "203.0.113.7"}


@pytest.fixture(autouse=True)
def quiet_topics(monkeypatch):
    async def swallow(topic: str, reason: str) -> None:
        return None

    monkeypatch.setattr(manager, "notify_topic", swallow)


class Recorder(list):
    """Every run the service would have printed, in order.

    `answer` overrides what the station is said to have printed, so a test can
    make one run stop half-way and the next press print the remainder.
    """

    answer: Run | None = None


@pytest.fixture
def printer(monkeypatch) -> Recorder:
    recorder = Recorder()

    async def queue(db, serials, battery, made_on, printer=None):
        recorder.append(
            {
                "serials": list(serials),
                "battery": battery.name,
                "made_on": made_on,
                "printer": printer,
            }
        )
        return recorder.answer or Run("st_asm", PRINTER_LABEL, list(serials), [], None)

    monkeypatch.setattr(unit_labels, "queue_unit_labels", queue)
    return recorder


async def make_workplace(db, kind: str | None = "assembly") -> Workplace:
    workplace = Workplace(
        code=f"m_{uuid.uuid4().hex[:10]}",
        station_kind=kind,
        label_uk=f"Стіл {uuid.uuid4().hex[:4]}",
    )
    db.add(workplace)
    await db.flush()
    return workplace


async def make_battery(db) -> BatteryConfig:
    battery = BatteryConfig(name=f"PRO-MT-{uuid.uuid4().hex[:8]}", norm=1, is_active=True)
    db.add(battery)
    await db.flush()
    return battery


async def bind(db, worker, workplace) -> Binding:
    binding = Binding(workplace_id=workplace.id, worker_id=worker.id, bound_at=now_kyiv())
    db.add(binding)
    await db.flush()
    return binding


async def runs_at(db, workplace) -> list[LabelRun]:
    return list(
        (
            await db.execute(
                select(LabelRun)
                .where(LabelRun.workplace_id == workplace.id)
                .order_by(LabelRun.id)
                .execution_options(populate_existing=True)
            )
        )
        .scalars()
        .all()
    )


# --------------------------------------------------------------------------
# Printing at the table one holds
# --------------------------------------------------------------------------


async def test_the_bound_assembler_prints_and_is_the_one_credited(
    client, db, make_worker, device_cookie, printer
):
    worker = await make_worker("worker", specialization="assembler")
    table = await make_workplace(db)
    battery = await make_battery(db)
    await bind(db, worker, table)

    resp = await client.post(
        UNITS, json={"battery_id": battery.id, "quantity": 2}, headers=await device_cookie(worker)
    )

    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    serials = [unit["serial"] for unit in data["units"]]
    assert len(serials) == 2
    assert data["printer_label"] == PRINTER_LABEL
    assert printer[0]["serials"] == serials
    made = (
        (await db.execute(select(BatteryUnit).where(BatteryUnit.serial.in_(serials))))
        .scalars()
        .all()
    )
    assert {unit.created_by_id for unit in made} == {worker.id}
    row = (await runs_at(db, table))[-1]
    # The audit row says a phone did it, and whose hands were on it.
    assert (row.source, row.actor_worker_id, row.requested) == ("phone", worker.id, 2)


async def test_a_table_that_does_not_assemble_refuses_and_says_which_table(
    client, db, make_worker, device_cookie, printer
):
    welder = await make_worker("worker", specialization="welder")
    table = await make_workplace(db, "welding")
    battery = await make_battery(db)
    await bind(db, welder, table)

    resp = await client.post(
        UNITS, json={"battery_id": battery.id, "quantity": 1}, headers=await device_cookie(welder)
    )

    assert resp.status_code == 409
    assert resp.json()["detail"] == production.PHONE_NOT_ASSEMBLY.format(label=table.label_uk)
    assert printer == []


async def test_a_person_at_no_table_is_sent_to_scan_one(
    client, db, make_worker, device_cookie, printer
):
    worker = await make_worker("worker", specialization="assembler")
    battery = await make_battery(db)

    resp = await client.post(
        UNITS, json={"battery_id": battery.id, "quantity": 1}, headers=await device_cookie(worker)
    )

    assert resp.status_code == 409
    assert resp.json()["detail"] == production.NOT_BOUND
    assert printer == []


async def test_a_shift_lead_without_a_binding_is_refused_like_anybody_else(
    client, db, make_worker, device_cookie, printer
):
    """The binding is the authorisation, and MANAGE_PRODUCTION is not a substitute.

    Owner decision, 17.09.2026: only the person bound to an assembly table
    prints from a phone. A foreman printing for the floor does it at the wall
    station, where the paper comes out beside the person it is for.
    """
    lead = await make_worker("shift_lead")
    await make_workplace(db)
    battery = await make_battery(db)

    resp = await client.post(
        UNITS, json={"battery_id": battery.id, "quantity": 1}, headers=await device_cookie(lead)
    )

    assert resp.status_code == 409
    assert resp.json()["detail"] == production.NOT_BOUND
    assert printer == []


async def test_the_phone_prints_only_after_a_fresh_table_code(
    client, db, make_worker, unproved_cookie, printer
):
    worker = await make_worker("worker", specialization="assembler")
    table = await make_workplace(db)
    battery = await make_battery(db)
    await bind(db, worker, table)

    resp = await client.post(
        UNITS,
        json={"battery_id": battery.id, "quantity": 1},
        headers={**await unproved_cookie(worker), **WAN},
    )

    assert resp.status_code == 403
    assert resp.json()["detail"] == FLOOR_PROOF_REFUSAL
    assert printer == []


async def test_without_a_session_there_is_no_table_at_all(client, printer):
    resp = await client.post(UNITS, json={"quantity": 1})

    assert resp.status_code == 401
    assert printer == []


# --------------------------------------------------------------------------
# Reprinting
# --------------------------------------------------------------------------


async def test_a_person_reprints_the_label_of_a_pack_they_made(
    client, db, make_worker, device_cookie, printer
):
    worker = await make_worker("worker", specialization="assembler")
    table = await make_workplace(db)
    battery = await make_battery(db)
    await bind(db, worker, table)
    minted = await production.create_units(db, table.code, battery.id, 1, actor=worker)
    serial = minted["units"][0]["serial"]

    resp = await client.post(f"{UNITS}/{serial}/reprint", headers=await device_cookie(worker))

    assert resp.status_code == 200, resp.text
    assert resp.json()["data"]["serial"] == serial
    event = (
        (
            await db.execute(
                select(StageEvent)
                .join(BatteryUnit, BatteryUnit.id == StageEvent.unit_id)
                .where(BatteryUnit.serial == serial, StageEvent.stage == "reprint")
            )
        )
        .scalars()
        .one()
    )
    assert (event.worker_id, event.workplace_id) == (worker.id, table.id)
    # The run is the phone's; the scan event stays a station fact, because the
    # CHECK admits three sources and «phone» is not one of them.
    assert (await runs_at(db, table))[-1].source == "phone"
    assert event.source == "station"


async def test_somebody_elses_pack_is_not_this_persons_to_reprint(
    client, db, make_worker, device_cookie, printer
):
    maker = await make_worker("worker", specialization="assembler")
    other = await make_worker("worker", specialization="assembler")
    their_table = await make_workplace(db)
    my_table = await make_workplace(db)
    battery = await make_battery(db)
    await bind(db, maker, their_table)
    minted = await production.create_units(db, their_table.code, battery.id, 1, actor=maker)
    serial = minted["units"][0]["serial"]
    printer.clear()
    await bind(db, other, my_table)

    resp = await client.post(f"{UNITS}/{serial}/reprint", headers=await device_cookie(other))

    assert resp.status_code == 404
    assert resp.json()["detail"] == production.NOT_YOUR_UNIT
    assert printer == []


async def test_a_serial_that_exists_nowhere_keeps_the_stations_own_sentence(
    client, db, make_worker, device_cookie, printer
):
    """One number, one sentence: «не знайдено» is `reprint_unit`'s to say.

    A second owner of that message on this route would tell a person their
    number is wrong in a different way than the wall station does.
    """
    worker = await make_worker("worker", specialization="assembler")
    table = await make_workplace(db)
    await bind(db, worker, table)

    resp = await client.post(f"{UNITS}/0000000018/reprint", headers=await device_cookie(worker))

    assert resp.status_code == 404
    assert resp.json()["detail"] == production.UNKNOWN_SERIAL.format(serial="0000000018")
    assert printer == []


# --------------------------------------------------------------------------
# «Надрукувати решту»
# --------------------------------------------------------------------------


async def test_a_run_that_stopped_half_way_is_finished_by_its_own_author(
    client, db, make_worker, device_cookie, printer
):
    worker = await make_worker("worker", specialization="assembler")
    table = await make_workplace(db)
    battery = await make_battery(db)
    await bind(db, worker, table)

    minted = await production.create_units(
        db, table.code, battery.id, 2, actor=worker, source="phone"
    )
    serials = [unit["serial"] for unit in minted["units"]]
    row = (await runs_at(db, table))[-1]
    # The id the phone presses «Надрукувати решту» with is the one the mint
    # answered — the screen holds a number, not a search through the table.
    assert minted["run_id"] == row.id
    # The second label's transport refused it: the run stopped owing it.
    second = (
        await db.execute(
            select(LabelRunItem).where(
                LabelRunItem.run_id == row.id, LabelRunItem.serial == serials[1]
            )
        )
    ).scalar_one()
    second.state, second.confirmed_by = "failed", None
    row.state, row.unprinted = "stopped", [serials[1]]
    await db.flush()
    printer.clear()

    resp = await client.post(
        f"{API}/my-table/runs/{minted['run_id']}/finish", headers=await device_cookie(worker)
    )

    assert resp.status_code == 200, resp.text
    assert resp.json()["data"]["printed"] == [serials[1]]
    assert printer[0]["serials"] == [serials[1]]
    rows = await runs_at(db, table)
    # «ДР-1» (P-166 D6): «Надрукувати решту» is «Продовжити друк» -- the SAME
    # run goes on, no second row (before «ДР-1» the retry was a run of its own).
    assert len(rows) == 1
    assert resp.json()["data"]["run_id"] == row.id
    await db.refresh(rows[0])
    assert (rows[0].state, rows[0].unprinted, rows[0].printed) == ("done", None, 2)
    # A first print is not a reprint: no scan event was invented for it.
    assert (
        await db.execute(
            select(StageEvent)
            .join(BatteryUnit, BatteryUnit.id == StageEvent.unit_id)
            .where(BatteryUnit.serial.in_(serials))
        )
    ).scalars().all() == []


async def test_another_persons_run_is_not_there_to_finish(
    client, db, make_worker, device_cookie, printer
):
    maker = await make_worker("worker", specialization="assembler")
    other = await make_worker("worker", specialization="assembler")
    table = await make_workplace(db)
    battery = await make_battery(db)
    await bind(db, maker, table)
    await production.create_units(db, table.code, battery.id, 1, actor=maker)
    row = (await runs_at(db, table))[-1]
    row.unprinted = ["0000000018"]
    await db.flush()
    other_table = await make_workplace(db)
    await bind(db, other, other_table)
    printer.clear()

    resp = await client.post(
        f"{API}/my-table/runs/{row.id}/finish", headers=await device_cookie(other)
    )

    assert resp.status_code == 404
    assert resp.json()["detail"] == production.NO_SUCH_RUN
    assert printer == []


# --------------------------------------------------------------------------
# The picker
# --------------------------------------------------------------------------


async def test_the_phone_and_the_wall_offer_one_catalogue(client, db, make_worker, device_cookie):
    worker = await make_worker("worker", specialization="assembler")
    table = await make_workplace(db)
    await make_battery(db)
    await bind(db, worker, table)

    resp = await client.get(BATTERIES, headers=await device_cookie(worker))

    assert resp.status_code == 200, resp.text
    assert resp.json()["data"] == await production.station_batteries(db)


async def test_the_picker_needs_a_table_too(client, db, make_worker, device_cookie):
    worker = await make_worker("worker", specialization="assembler")
    await make_battery(db)

    resp = await client.get(BATTERIES, headers=await device_cookie(worker))

    assert resp.status_code == 409
    assert resp.json()["detail"] == production.NOT_BOUND


# --------------------------------------------------------------------------
# Reading the run back
# --------------------------------------------------------------------------


async def test_the_phone_reads_back_which_of_its_labels_became_packs(
    client, db, make_worker, device_cookie, printer
):
    """«П-1» D7 on the phone: the same read, behind the binding's own gate.

    The cabinet shows a run printed minutes ago, and a reload leaves it with
    nothing but the serials. It asks the database which of them a bench has
    read, and gets the answer in the order it asked — the order the labels
    came off the printer.
    """
    worker = await make_worker("worker", specialization="assembler")
    table = await make_workplace(db)
    battery = await make_battery(db)
    await bind(db, worker, table)
    minted = await production.create_units(db, table.code, battery.id, 2, actor=worker)
    blank, pack = (unit["serial"] for unit in minted["units"])
    await production.record_scan(db, pack, table.code)

    resp = await client.get(
        UNITS, params={"serials": f"{pack},{blank}"}, headers=await device_cookie(worker)
    )

    assert resp.status_code == 200, resp.text
    rows = resp.json()["data"]
    assert [row["serial"] for row in rows] == [pack, blank]
    assert [row["current_stage"] for row in rows] == ["assembled", "printed"]
    assert rows[0]["assembled_at"] is not None
    assert rows[1]["assembled_at"] is None


async def test_the_run_is_read_back_only_after_a_fresh_table_code(
    client, db, make_worker, unproved_cookie
):
    """The read stands behind the print path's own gate, not a weaker one.

    A serial names the article somebody is building and the minute they built
    it; the phone that asks is a phone a table's code proved today, signed in.
    """
    worker = await make_worker("worker", specialization="assembler")

    off_lan = await client.get(
        UNITS, params={"serials": "0000000018"}, headers={**await unproved_cookie(worker), **WAN}
    )
    signed_out = await client.get(UNITS, params={"serials": "0000000018"})

    assert off_lan.status_code == 403
    assert off_lan.json()["detail"] == FLOOR_PROOF_REFUSAL
    assert signed_out.status_code == 401
