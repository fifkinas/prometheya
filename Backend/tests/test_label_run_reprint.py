"""«ДР-4» (P-166 D7): «Вийшли не всі» -- one label or a range of a run, printed again.

The printer is the same test double as test_label_runs.py's: a station PC that
acks label by label through the run's observer. What is pinned here: a range
is a range of ONE run; it takes only the labels that may be missing paper
(never a scanned one, never one the run itself still owes); the reprint is a
run of its own tied to its parent; a `reprint` event is written only for a
label that was counted; closing a reprint run erases nothing; the panel acts
on the run's own table; and the «Передрукувати» pane of «ДР-6» still lists a
label once, under the run that minted it.
"""

import uuid

import pytest
from sqlalchemy import func, select

import services.production_service as production
from core.errors import ConflictError
from core.security import create_kiosk_token
from database.models import (
    BatteryConfig,
    BatteryUnit,
    LabelRun,
    LabelRunItem,
    StageEvent,
    Workplace,
)
from services import label_run, production_reads, unit_labels
from services.unit_labels import LabelRun as PrintedRun
from services.ws_manager import manager

pytestmark = pytest.mark.db

API = "/api/v1/production"


def station() -> dict[str, str]:
    return {"Cookie": f"kiosk_token={create_kiosk_token()}"}


@pytest.fixture(autouse=True)
def background_on_the_test_connection(client):
    """A reprint run prints in the background; `client` puts its session on ours."""
    return client


@pytest.fixture(autouse=True)
def quiet_topics(monkeypatch):
    async def swallow(topic: str, reason: str) -> None:
        return None

    monkeypatch.setattr(manager, "notify_topic", swallow)


class Printer:
    """A station PC acking label by label; `script[i]` says what call i's labels do."""

    def __init__(self) -> None:
        self.calls: list[list[str]] = []
        self.script: dict[int, list[str]] = {}

    async def __call__(self, db, serials, battery, made_on, printer=None) -> PrintedRun:
        index = len(self.calls)
        self.calls.append(list(serials))
        plan = self.script.get(index, ["ok"] * len(serials))
        observer = unit_labels.RUN_OBSERVER.get()
        if observer is not None:
            await observer.begin(f"token-{index}")
        printed: list[str] = []
        unprinted: list[str] = []
        for serial, outcome in zip(serials, plan, strict=True):
            if outcome != "aborted" and observer is not None:
                await observer.label(serial, unit_labels.LABEL_SENT)
            state = {
                "ok": unit_labels.LABEL_PRINTED,
                "maybe": unit_labels.LABEL_UNCONFIRMED,
                "no": unit_labels.LABEL_FAILED,
                "aborted": unit_labels.LABEL_NOT_SENT,
            }[outcome]
            (printed if outcome == "ok" else unprinted).append(serial)
            if observer is not None:
                await observer.label(serial, state, None if outcome == "ok" else "Збій")
        detail = None if not unprinted else f"Надруковано {len(printed)} із {len(serials)}."
        cause = None if not unprinted else "Принтер зупинився."
        return PrintedRun("spec", "Принтер специфікацій", printed, unprinted, detail, cause)


@pytest.fixture
def printer(monkeypatch) -> Printer:
    double = Printer()
    monkeypatch.setattr(unit_labels, "queue_unit_labels", double)
    return double


async def a_table(db, label: str = "Збирання") -> Workplace:
    table = Workplace(code=f"r_{uuid.uuid4().hex[:10]}", station_kind="assembly", label_uk=label)
    db.add(table)
    await db.flush()
    return table


async def a_card(db) -> BatteryConfig:
    card = BatteryConfig(name=f"PRO-RPR-{uuid.uuid4().hex[:8]}", norm=1)
    db.add(card)
    await db.flush()
    return card


async def items_of(db, run_id: int) -> list[LabelRunItem]:
    return list(
        (
            await db.execute(
                select(LabelRunItem)
                .where(LabelRunItem.run_id == run_id)
                .order_by(LabelRunItem.position)
                .execution_options(populate_existing=True)
            )
        ).scalars()
    )


async def reprint_events(db, serials: list[str]) -> dict[str, int]:
    rows = await db.execute(
        select(BatteryUnit.serial, func.count())
        .join(StageEvent, StageEvent.unit_id == BatteryUnit.id)
        .where(BatteryUnit.serial.in_(serials), StageEvent.stage == "reprint")
        .group_by(BatteryUnit.serial)
    )
    return {serial: int(n) for serial, n in rows.tuples()}


async def scan_assembled(db, serial: str, table: Workplace) -> None:
    """The label was stuck on a pack and scanned: it provably exists."""
    unit = (await db.execute(select(BatteryUnit).where(BatteryUnit.serial == serial))).scalar_one()
    unit.current_stage = "assembled"
    db.add(
        StageEvent(
            unit_id=unit.id,
            stage="assembled",
            pass_no=unit.rework_pass,
            workplace_id=table.id,
            scanned_at=production.now_kyiv(),
            source="station",
        )
    )
    await db.flush()


async def reprint(db, run_id: int, table: Workplace, first: str, last: str) -> dict:
    view = await production.reprint_label_run(db, run_id, first, last, workplace_code=table.code)
    await label_run.wait(view["run_id"])
    return view


# --------------------------------------------------------------------------
# The range: one run, the labels that may be missing, in the run's order
# --------------------------------------------------------------------------


async def test_a_range_reprints_every_pickable_label_between_two_numbers_as_its_own_run(
    db, printer
):
    table = await a_table(db)
    card = await a_card(db)
    parent = await production.create_units(db, table.code, card.id, 6)
    serials = [unit["serial"] for unit in parent["units"]]
    await scan_assembled(db, serials[2], table)

    # Picked from the far end first: the range is the same.
    view = await reprint(db, parent["run_id"], table, serials[4], serials[1])

    assert view["parent_run_id"] == parent["run_id"]
    assert view["state"] == "printing"
    child = await db.get(LabelRun, view["run_id"], populate_existing=True)
    assert child is not None
    assert (child.parent_run_id, child.state, child.requested) == (parent["run_id"], "done", 3)
    assert (child.workplace_id, child.battery_id) == (table.id, card.id)
    # The scanned label in the middle is a pack already -- not printed again.
    assert [item.serial for item in await items_of(db, child.id)] == [
        serials[1],
        serials[3],
        serials[4],
    ]
    assert printer.calls[-1] == [serials[1], serials[3], serials[4]]
    # The parent run is untouched: its labels and its state stand.
    parent_row = await db.get(LabelRun, parent["run_id"], populate_existing=True)
    assert parent_row is not None and parent_row.state == "done"
    assert {i.state for i in await items_of(db, parent["run_id"])} == {"printed"}


async def test_one_label_is_a_range_of_one(db, printer):
    table = await a_table(db)
    card = await a_card(db)
    parent = await production.create_units(db, table.code, card.id, 3)
    serial = parent["units"][1]["serial"]

    view = await reprint(db, parent["run_id"], table, serial, serial)

    assert [item.serial for item in await items_of(db, view["run_id"])] == [serial]


async def test_a_range_is_a_range_of_one_run_only(db, printer):
    table = await a_table(db)
    card = await a_card(db)
    first = await production.create_units(db, table.code, card.id, 2)
    second = await production.create_units(db, table.code, card.id, 2)

    with pytest.raises(ConflictError) as refused:
        await production.reprint_label_run(
            db,
            first["run_id"],
            first["units"][0]["serial"],
            second["units"][1]["serial"],
            workplace_code=table.code,
        )

    assert refused.value.code == label_run.REPRINT_NOT_IN_RUN_CODE
    assert "немає в цьому запуску" in refused.value.detail
    assert (
        await db.scalar(
            select(func.count())
            .select_from(LabelRun)
            .where(LabelRun.parent_run_id == first["run_id"])
        )
    ) == 0


async def test_a_range_of_scanned_labels_only_is_refused_with_the_reason(db, printer):
    table = await a_table(db)
    card = await a_card(db)
    parent = await production.create_units(db, table.code, card.id, 2)
    for unit in parent["units"]:
        await scan_assembled(db, unit["serial"], table)

    with pytest.raises(ConflictError) as refused:
        await production.reprint_label_run(
            db,
            parent["run_id"],
            parent["units"][0]["serial"],
            parent["units"][1]["serial"],
            workplace_code=table.code,
        )

    assert refused.value.code == label_run.REPRINT_NOTHING_CODE


async def test_a_range_across_a_stopped_run_leaves_its_owed_labels_to_its_own_continue(db, printer):
    table = await a_table(db)
    card = await a_card(db)
    # Labels 1-3 acked (the stack shows only the first), 4 in the printer
    # when it stopped, 5-6 never sent.
    printer.script[0] = ["ok", "ok", "ok", "maybe", "aborted", "aborted"]
    parent = await production.create_units(db, table.code, card.id, 6)
    serials = [unit["serial"] for unit in parent["units"]]

    # «Відсканувати останню цілу» = № 1: everything after it, to the end.
    view = await reprint(db, parent["run_id"], table, serials[1], serials[5])

    # Only the acked labels after the whole one go into the reprint; the one
    # in question and the never-sent are the parent's.
    assert [item.serial for item in await items_of(db, view["run_id"])] == serials[1:3]
    parent_row = await db.get(LabelRun, parent["run_id"], populate_existing=True)
    assert parent_row is not None and parent_row.state == "stopped"

    # The parent then continues from the right serial: the answered label and
    # the never-sent ones, nothing printed twice.
    await production.continue_label_run(db, parent["run_id"], False, workplace_code=table.code)
    await label_run.wait(parent["run_id"])
    assert printer.calls[-1] == serials[3:]
    parent_row = await db.get(LabelRun, parent["run_id"], populate_existing=True)
    assert parent_row is not None and parent_row.state == "done"


async def test_a_run_still_printing_cannot_be_picked_from(db, printer):
    table = await a_table(db)
    card = await a_card(db)
    parent = await production.create_units(db, table.code, card.id, 2)
    row = await db.get(LabelRun, parent["run_id"])
    assert row is not None
    row.state = "printing"
    await db.flush()

    with pytest.raises(ConflictError) as refused:
        await production.reprint_label_run(
            db,
            parent["run_id"],
            parent["units"][0]["serial"],
            parent["units"][0]["serial"],
            workplace_code=table.code,
        )

    assert refused.value.detail == label_run.REPRINT_WHILE_PRINTING


# --------------------------------------------------------------------------
# The `reprint` event: only for a label that was counted
# --------------------------------------------------------------------------


async def test_a_reprint_event_is_written_only_for_a_label_that_was_counted(db, printer):
    table = await a_table(db)
    card = await a_card(db)
    parent = await production.create_units(db, table.code, card.id, 3)
    serials = [unit["serial"] for unit in parent["units"]]
    # The reprint: the first label prints, the second is in the printer when
    # it faults, the third never leaves the queue.
    printer.script[1] = ["ok", "maybe", "aborted"]

    view = await reprint(db, parent["run_id"], table, serials[0], serials[2])

    child = await db.get(LabelRun, view["run_id"], populate_existing=True)
    assert child is not None and child.state == "stopped"
    assert await reprint_events(db, serials) == {serials[0]: 1}

    # «Ні» about the one in question writes nothing either.
    printer.script[2] = ["no", "no"]
    await production.continue_label_run(db, child.id, False, workplace_code=table.code)
    await label_run.wait(child.id)
    assert await reprint_events(db, serials) == {serials[0]: 1}

    # A person's «Так, ціла» counts it -- and that writes its event.
    printer.script[3] = ["maybe", "aborted"]
    await production.continue_label_run(db, child.id, None, workplace_code=table.code)
    await label_run.wait(child.id)
    printer.script[4] = ["ok"]
    await production.continue_label_run(db, child.id, True, workplace_code=table.code)
    await label_run.wait(child.id)
    assert await reprint_events(db, serials) == {serials[0]: 1, serials[1]: 1, serials[2]: 1}


async def test_a_reprint_run_that_printed_nothing_writes_no_event_and_its_close_erases_nothing(
    db, printer
):
    table = await a_table(db)
    card = await a_card(db)
    parent = await production.create_units(db, table.code, card.id, 2)
    serials = [unit["serial"] for unit in parent["units"]]
    printer.script[1] = ["no", "aborted"]

    view = await reprint(db, parent["run_id"], table, serials[0], serials[1])

    assert await reprint_events(db, serials) == {}
    closed = await production.close_label_run(db, view["run_id"], None, workplace_code=table.code)
    assert (closed["state"], closed["erased"], closed["dropped"]) == ("closed", 0, 2)
    # The units are the parent's: still there, still paper.
    live = set(
        (
            await db.execute(select(BatteryUnit.serial).where(BatteryUnit.serial.in_(serials)))
        ).scalars()
    )
    assert live == set(serials)
    assert await reprint_events(db, serials) == {}


# --------------------------------------------------------------------------
# What the list shows, and the table's one run at a time
# --------------------------------------------------------------------------


async def test_the_opened_run_says_what_became_of_each_label(db, printer):
    table = await a_table(db)
    card = await a_card(db)
    parent = await production.create_units(db, table.code, card.id, 3)
    serials = [unit["serial"] for unit in parent["units"]]
    await scan_assembled(db, serials[0], table)
    await reprint(db, parent["run_id"], table, serials[2], serials[2])

    view = await production.label_run_card(db, parent["run_id"], workplace_code=table.code)

    labels = {label["serial"]: label for label in view["labels"]}
    assert labels[serials[0]]["scanned"] is True
    assert labels[serials[0]]["scanned_at"] is not None
    assert labels[serials[0]]["pickable"] is False
    assert (labels[serials[1]]["pickable"], labels[serials[1]]["reprinted"]) == (True, False)
    assert (labels[serials[2]]["pickable"], labels[serials[2]]["reprinted"]) == (True, True)
    assert view["parent_run_id"] is None


async def test_a_table_with_another_run_undecided_is_refused(db, printer):
    table = await a_table(db)
    card = await a_card(db)
    whole = await production.create_units(db, table.code, card.id, 2)
    printer.script[1] = ["ok", "no"]
    await production.create_units(db, table.code, card.id, 2)

    with pytest.raises(ConflictError) as refused:
        await production.reprint_label_run(
            db,
            whole["run_id"],
            whole["units"][0]["serial"],
            whole["units"][0]["serial"],
            workplace_code=table.code,
        )

    assert refused.value.code == label_run.RUN_UNDECIDED_CODE


async def test_the_passerby_pane_still_lists_a_reprinted_label_once_under_its_own_run(db, printer):
    table = await a_table(db)
    card = await a_card(db)
    parent = await production.create_units(db, table.code, card.id, 2)
    serials = [unit["serial"] for unit in parent["units"]]
    await reprint(db, parent["run_id"], table, serials[0], serials[1])

    pane = await production_reads.table_labels(db, table)

    runs = pane["open"]["runs"]
    assert [run["run_id"] for run in runs] == [parent["run_id"]]
    assert runs[0]["serials"] == serials


# --------------------------------------------------------------------------
# The routes: the wall, and the panel on the run's own table
# --------------------------------------------------------------------------


async def test_the_wall_route_reprints_and_another_table_gets_a_404(client, db, printer):
    table = await a_table(db)
    other = await a_table(db, "Інший стіл")
    card = await a_card(db)
    parent = await production.create_units(db, table.code, card.id, 2)
    serial = parent["units"][0]["serial"]

    stranger = await client.post(
        f"{API}/runs/{parent['run_id']}/reprint",
        json={"workplace_code": other.code, "first": serial, "last": serial},
        headers=station(),
    )
    resp = await client.post(
        f"{API}/runs/{parent['run_id']}/reprint",
        json={"workplace_code": table.code, "first": serial, "last": serial},
        headers=station(),
    )

    assert stranger.status_code == 404
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert (data["parent_run_id"], data["requested"]) == (parent["run_id"], 1)
    await label_run.wait(data["run_id"])


async def test_the_panel_reprints_continues_and_closes_on_the_runs_own_table(
    client, db, printer, make_worker, auth_cookie
):
    table = await a_table(db)
    card = await a_card(db)
    printer.script[0] = ["ok", "ok", "no"]
    parent = await production.create_units(db, table.code, card.id, 3)
    serials = [unit["serial"] for unit in parent["units"]]
    lead = await make_worker(role="sub_admin")
    hand = await make_worker(role="worker")

    refused = await client.post(
        f"{API}/label-runs/{parent['run_id']}/reprint",
        json={"first": serials[0], "last": serials[1]},
        headers=auth_cookie(hand),
    )
    resp = await client.post(
        f"{API}/label-runs/{parent['run_id']}/reprint",
        json={"first": serials[0], "last": serials[1]},
        headers=auth_cookie(lead),
    )

    assert refused.status_code == 403
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    await label_run.wait(data["run_id"])
    child = await db.get(LabelRun, data["run_id"], populate_existing=True)
    assert child is not None
    assert (child.workplace_id, child.source, child.actor_worker_id) == (table.id, "panel", lead.id)
    # A panel's reprint names nobody on the floor in the scan list.
    worker_ids = (
        await db.execute(
            select(StageEvent.worker_id)
            .join(BatteryUnit, BatteryUnit.id == StageEvent.unit_id)
            .where(BatteryUnit.serial.in_(serials[:2]), StageEvent.stage == "reprint")
        )
    ).scalars()
    assert list(worker_ids) == [None, None]

    closed = await client.post(
        f"{API}/label-runs/{parent['run_id']}/close",
        json={"uncertain_printed": None},
        headers=auth_cookie(lead),
    )
    assert closed.status_code == 200, closed.text
    assert closed.json()["data"]["state"] == "closed"
