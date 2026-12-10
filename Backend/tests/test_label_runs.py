"""«ДР-1» (P-166): a unit run is numbered labels, each with its own state.

The printer is a test double throughout -- what a label looks like is
test_unit_label.py's subject, and the agent's transport test_print_agent.py's.
What is pinned here is the run's book-keeping: minted and committed before it
prints, one state per label, one run per printer, stop / continue / close, the
restart and the night.
"""

import uuid

import pytest
from fastapi import HTTPException
from sqlalchemy import select

import services.production_service as production
from core.errors import ConflictError
from core.security import create_kiosk_token
from database.models import (
    BatteryConfig,
    BatteryUnit,
    LabelRun,
    LabelRunItem,
    ProductionOrder,
    ProductionOrderItem,
    StageEvent,
    Workplace,
)
from services import label_run, order_made, unit_labels
from services.unit_labels import LabelRun as PrintedRun
from services.ws_manager import manager

pytestmark = pytest.mark.db

API = "/api/v1/production"
PRINTER_LABEL = "Принтер специфікацій"


def station() -> dict[str, str]:
    return {"Cookie": f"kiosk_token={create_kiosk_token()}"}


@pytest.fixture(autouse=True)
def quiet_topics(monkeypatch):
    async def swallow(topic: str, reason: str) -> None:
        return None

    monkeypatch.setattr(manager, "notify_topic", swallow)


class Printer:
    """A station PC that acks label by label, through the run's observer.

    `script` maps a call's position (0, 1, …) to what each of its labels does:
    "ok", "maybe" (in the printer when the fault came), "no" (the transport
    refused it) or "aborted" (never sent). A call with no script prints all.
    """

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
        return PrintedRun("spec", PRINTER_LABEL, printed, unprinted, detail, cause)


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
    card = BatteryConfig(name=f"PRO-RUN-{uuid.uuid4().hex[:8]}", norm=1)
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


async def run_row(db, run_id: int) -> LabelRun:
    row = await db.get(LabelRun, run_id, populate_existing=True)
    assert row is not None
    return row


async def runs_at(db, table: Workplace) -> list[LabelRun]:
    return list(
        (
            await db.execute(
                select(LabelRun)
                .where(LabelRun.workplace_id == table.id)
                .execution_options(populate_existing=True)
            )
        ).scalars()
    )


async def live_serials(db, serials: list[str]) -> set[str]:
    return set(
        (
            await db.execute(select(BatteryUnit.serial).where(BatteryUnit.serial.in_(serials)))
        ).scalars()
    )


# --------------------------------------------------------------------------
# Per-label states
# --------------------------------------------------------------------------


async def test_every_label_of_a_partial_run_keeps_its_own_state(db, printer):
    table = await a_table(db)
    card = await a_card(db)
    printer.script[0] = ["ok", "ok", "maybe", "aborted"]

    answer = await production.create_units(db, table.code, card.id, 4)

    serials = [unit["serial"] for unit in answer["units"]]
    items = await items_of(db, answer["run_id"])
    assert [(i.position, i.serial) for i in items] == list(enumerate(serials, start=1))
    assert [(i.state, i.confirmed_by) for i in items] == [
        ("printed", "ack"),
        ("printed", "ack"),
        ("unconfirmed", None),
        ("queued", None),
    ]
    assert items[2].sent_at is not None and items[3].sent_at is None
    row = await run_row(db, answer["run_id"])
    assert (row.state, row.confirm_mode, row.printed) == ("stopped", "ack", 2)
    assert row.unprinted == serials[2:]
    assert row.stop_detail == "Принтер зупинився."
    # The old screen's answer is unchanged: the printed, the owed, the advice.
    assert answer["printed"] == serials[:2]
    assert answer["unprinted"] == serials[2:]
    # Every unit stays -- a stopped run is the table's to decide.
    assert await live_serials(db, serials) == set(serials)


async def test_a_whole_run_is_done_and_says_what_its_printed_rests_on(db, printer):
    table = await a_table(db)
    card = await a_card(db)

    answer = await production.create_units(db, table.code, card.id, 3)

    row = await run_row(db, answer["run_id"])
    assert (row.state, row.confirm_mode, row.printed, row.unprinted) == ("done", "ack", 3, None)
    assert row.finished_at is not None
    assert {i.state for i in await items_of(db, row.id)} == {"printed"}


# --------------------------------------------------------------------------
# Zero printed, and the order's «made»
# --------------------------------------------------------------------------


async def test_a_run_that_printed_nothing_closes_and_leaves_no_unit(db, printer):
    table = await a_table(db)
    card = await a_card(db)
    printer.script[0] = ["no", "aborted", "aborted"]

    with pytest.raises(HTTPException) as refused:
        await production.create_units(db, table.code, card.id, 3)

    assert refused.value.status_code == 503
    assert refused.value.detail.startswith("Жодної етикетки не надруковано.")
    (row,) = await runs_at(db, table)
    assert row.state == "closed"
    items = await items_of(db, row.id)
    assert {i.state for i in items} == {"dropped"}
    assert await live_serials(db, [i.serial for i in items]) == set()


async def test_a_run_whose_only_label_may_have_paper_is_not_erased(db, printer):
    table = await a_table(db)
    card = await a_card(db)
    printer.script[0] = ["maybe", "aborted"]

    answer = await production.create_units(db, table.code, card.id, 2)

    # Not «Номери не створено»: one label may be on the table.
    assert answer["printed"] == []
    row = await run_row(db, answer["run_id"])
    assert row.state == "stopped"
    assert await live_serials(db, row.unprinted or []) == set(row.unprinted or [])


async def test_closing_a_run_takes_its_unprinted_units_out_of_the_orders_made(client, db, printer):
    table = await a_table(db)
    card = await a_card(db)
    order = ProductionOrder(customer="Замовник А", placed_by_name="Партнер")
    db.add(order)
    await db.flush()
    db.add(ProductionOrderItem(order_id=order.id, battery_id=card.id, quantity=5, position=0))
    await db.flush()
    printer.script[0] = ["ok", "ok", "no", "aborted", "aborted"]

    answer = await production.create_units(db, table.code, card.id, 5, order_id=order.id)
    assert await order_made.made_of(db, order.id, card.id) == 5

    resp = await client.post(
        f"{API}/runs/{answer['run_id']}/close",
        json={"workplace_code": table.code},
        headers=station(),
    )

    assert resp.status_code == 200, resp.text
    body = resp.json()["data"]
    assert (body["state"], body["printed"], body["dropped"], body["erased"]) == (
        "closed",
        2,
        3,
        3,
    )
    assert await order_made.made_of(db, order.id, card.id) == 2
    serials = [unit["serial"] for unit in answer["units"]]
    assert await live_serials(db, serials) == set(serials[:2])


async def test_a_close_never_erases_a_label_that_may_have_paper(client, db, printer):
    table = await a_table(db)
    card = await a_card(db)
    printer.script[0] = ["ok", "maybe", "aborted"]
    answer = await production.create_units(db, table.code, card.id, 3)
    serials = [unit["serial"] for unit in answer["units"]]

    resp = await client.post(
        f"{API}/runs/{answer['run_id']}/close",
        json={"workplace_code": table.code},
        headers=station(),
    )

    assert resp.status_code == 200, resp.text
    assert await live_serials(db, serials) == set(serials[:2])
    states = [i.state for i in await items_of(db, answer["run_id"])]
    assert states == ["printed", "unconfirmed", "dropped"]


# --------------------------------------------------------------------------
# Continue: the same run goes on
# --------------------------------------------------------------------------


async def test_the_walls_finish_route_continues_the_same_run(client, db, printer):
    table = await a_table(db)
    card = await a_card(db)
    printer.script[0] = ["ok", "no", "aborted"]
    answer = await production.create_units(db, table.code, card.id, 3)
    serials = [unit["serial"] for unit in answer["units"]]

    resp = await client.post(
        f"{API}/runs/{answer['run_id']}/finish",
        json={"workplace_code": table.code},
        headers=station(),
    )

    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["run_id"] == answer["run_id"]
    assert (data["printed"], data["unprinted"]) == (serials[1:], [])
    assert printer.calls[1] == serials[1:]
    (row,) = await runs_at(db, table)
    assert (row.state, row.printed, row.unprinted) == ("done", 3, None)
    # A first print is not a reprint: no scan event was invented for it.
    events = await db.execute(
        select(StageEvent)
        .join(BatteryUnit, BatteryUnit.id == StageEvent.unit_id)
        .where(BatteryUnit.serial.in_(serials))
    )
    assert events.scalars().all() == []


async def test_another_tables_finish_is_not_found(client, db, printer):
    table = await a_table(db)
    other = await a_table(db)
    card = await a_card(db)
    printer.script[0] = ["ok", "no"]
    answer = await production.create_units(db, table.code, card.id, 2)

    resp = await client.post(
        f"{API}/runs/{answer['run_id']}/finish",
        json={"workplace_code": other.code},
        headers=station(),
    )

    assert resp.status_code == 404
    assert resp.json()["detail"] == production.NO_SUCH_RUN
    assert len(printer.calls) == 1


async def test_continue_asks_about_the_uncertain_label_first_and_writes_no_second_row(
    client, db, printer
):
    table = await a_table(db)
    card = await a_card(db)
    printer.script[0] = ["ok", "maybe", "aborted", "aborted"]
    answer = await production.create_units(db, table.code, card.id, 4)
    serials = [unit["serial"] for unit in answer["units"]]
    url = f"{API}/runs/{answer['run_id']}/continue"

    asked = await client.post(url, json={"workplace_code": table.code}, headers=station())

    assert asked.status_code == 409
    assert asked.json()["code"] == label_run.ANSWER_FIRST_CODE
    assert asked.json()["detail"] == label_run.ANSWER_FIRST.format(
        number=label_run.serial_for_people(serials[1])
    )
    assert len(printer.calls) == 1

    resp = await client.post(
        url, json={"workplace_code": table.code, "uncertain_printed": True}, headers=station()
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["data"]["state"] == "printing"
    await label_run.wait(answer["run_id"])

    assert printer.calls[1] == serials[2:]
    rows = await runs_at(db, table)
    assert len(rows) == 1
    items = await items_of(db, answer["run_id"])
    assert [(i.state, i.confirmed_by) for i in items] == [
        ("printed", "ack"),
        ("printed", "person"),
        ("printed", "ack"),
        ("printed", "ack"),
    ]
    assert (await run_row(db, answer["run_id"])).state == "done"


async def test_a_no_for_the_uncertain_label_prints_it_again(client, db, printer):
    table = await a_table(db)
    card = await a_card(db)
    printer.script[0] = ["ok", "maybe"]
    answer = await production.create_units(db, table.code, card.id, 2)
    serials = [unit["serial"] for unit in answer["units"]]

    resp = await client.post(
        f"{API}/runs/{answer['run_id']}/continue",
        json={"workplace_code": table.code, "uncertain_printed": False},
        headers=station(),
    )

    assert resp.status_code == 200, resp.text
    await label_run.wait(answer["run_id"])
    assert printer.calls[1] == [serials[1]]
    assert (await run_row(db, answer["run_id"])).state == "done"


async def test_the_panels_continue_never_guesses_about_the_uncertain_label(
    client, db, printer, make_worker, auth_cookie
):
    """«ДР-4»: the office cannot see the paper. «Продовжити» from the panel
    prints only the labels after the uncertain one -- whatever an older page
    sends -- and leaves that one `unconfirmed`; the run is whole, and the label
    waits in the table's «Передрукувати» for the person who can look."""
    table = await a_table(db)
    card = await a_card(db)
    printer.script[0] = ["ok", "maybe", "aborted", "aborted"]
    answer = await production.create_units(db, table.code, card.id, 4)
    serials = [unit["serial"] for unit in answer["units"]]
    lead = await make_worker("shift_lead")

    resp = await client.post(
        f"{API}/label-runs/{answer['run_id']}/continue",
        json={"uncertain_printed": False},
        headers=auth_cookie(lead),
    )

    assert resp.status_code == 200, resp.text
    await label_run.wait(answer["run_id"])
    assert printer.calls[1] == serials[2:]
    items = await items_of(db, answer["run_id"])
    assert [(i.state, i.confirmed_by) for i in items] == [
        ("printed", "ack"),
        ("unconfirmed", None),
        ("printed", "ack"),
        ("printed", "ack"),
    ]
    row = await run_row(db, answer["run_id"])
    assert (row.state, row.unprinted) == ("done", None)

    labels = await client.get(
        f"{API}/table-labels", params={"workplace_code": table.code}, headers=station()
    )
    assert labels.status_code == 200, labels.text
    (head,) = [r for r in labels.json()["data"]["open"]["runs"] if r["run_id"] == row.id]
    assert head["uncertain"] == [serials[1]]
    assert serials[1] in head["serials"]


async def test_the_panels_continue_with_only_the_uncertain_label_left_finishes_the_run(
    client, db, printer, make_worker, auth_cookie
):
    table = await a_table(db)
    card = await a_card(db)
    printer.script[0] = ["ok", "maybe"]
    answer = await production.create_units(db, table.code, card.id, 2)
    lead = await make_worker("shift_lead")

    resp = await client.post(
        f"{API}/label-runs/{answer['run_id']}/continue", json={}, headers=auth_cookie(lead)
    )

    assert resp.status_code == 200, resp.text
    assert len(printer.calls) == 1
    row = await run_row(db, answer["run_id"])
    assert row.state == "done"
    states = [i.state for i in await items_of(db, answer["run_id"])]
    assert states == ["printed", "unconfirmed"]


async def test_a_reprint_at_the_table_takes_the_uncertain_mark_away(
    client, db, printer, make_worker, auth_cookie
):
    """«ДР-4»: the label the panel left uncertain loses «Невідомо, чи вийшла»
    the moment the person at the table reprints it and the new label is
    counted -- not before: a reprint that printed nothing leaves the mark."""
    table = await a_table(db)
    card = await a_card(db)
    printer.script[0] = ["ok", "maybe"]
    answer = await production.create_units(db, table.code, card.id, 2)
    serials = [unit["serial"] for unit in answer["units"]]
    lead = await make_worker("shift_lead")
    resp = await client.post(
        f"{API}/label-runs/{answer['run_id']}/continue", json={}, headers=auth_cookie(lead)
    )
    assert resp.status_code == 200, resp.text
    before = (await run_row(db, answer["run_id"])).printed

    printer.script[1] = ["no"]
    await production.reprint_unit(db, serials[1], table.code)
    items = await items_of(db, answer["run_id"])
    assert [i.state for i in items] == ["printed", "unconfirmed"]

    printer.script[2] = ["ok"]
    await production.reprint_unit(db, serials[1], table.code)

    items = await items_of(db, answer["run_id"])
    assert [(i.state, i.confirmed_by) for i in items] == [
        ("printed", "ack"),
        ("printed", "person"),
    ]
    row = await run_row(db, answer["run_id"])
    assert (row.state, row.printed, row.unprinted) == ("done", before + 1, None)
    labels = await client.get(
        f"{API}/table-labels", params={"workplace_code": table.code}, headers=station()
    )
    assert labels.status_code == 200, labels.text
    (head,) = [r for r in labels.json()["data"]["open"]["runs"] if r["run_id"] == row.id]
    assert head["uncertain"] == []
    assert serials[1] in head["serials"]


# --------------------------------------------------------------------------
# One run per printer (D8)
# --------------------------------------------------------------------------


async def test_a_second_table_on_a_printing_printer_is_refused_with_the_sentence(db, printer):
    first = await a_table(db, "Збирання 1")
    second = await a_table(db, "Збирання 2")
    card = await a_card(db)
    serials = ["0000009018", "0000009026", "0000009034"]
    busy = await label_run.open_run(
        db,
        workplace_id=first.id,
        printer_code=label_run.printer_code_of(None),
        serials=serials,
        actor_id=None,
        source="station",
        battery_id=card.id,
        order_id=None,
        created_at=production.now_kyiv(),
    )
    item = (await items_of(db, busy.id))[0]
    item.state, item.confirmed_by = "printed", "ack"
    await db.flush()

    with pytest.raises(ConflictError) as refused:
        await production.create_units(db, second.code, card.id, 2)

    assert refused.value.detail == "На цьому принтері зараз друкує стіл «Збирання 1»: 1 із 3"
    assert refused.value.code == label_run.PRINTER_BUSY_CODE
    assert printer.calls == []
    assert await runs_at(db, second) == []


# --------------------------------------------------------------------------
# The opt-in path, the table's run, stop
# --------------------------------------------------------------------------


async def test_follow_answers_at_once_with_the_run_and_prints_in_the_background(
    client, db, printer
):
    table = await a_table(db)
    card = await a_card(db)

    resp = await client.post(
        f"{API}/units",
        json={"workplace_code": table.code, "battery_id": card.id, "quantity": 3, "follow": True},
        headers=station(),
    )

    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["run"]["state"] == "printing"
    assert data["run"]["requested"] == 3
    assert "printed" not in data
    await label_run.wait(data["run_id"])

    card_view = await client.get(
        f"{API}/runs/{data['run_id']}", params={"workplace_code": table.code}, headers=station()
    )
    assert card_view.status_code == 200, card_view.text
    view = card_view.json()["data"]
    assert (view["state"], view["printed"], view["left"]) == ("done", 3, 0)
    assert [label["state"] for label in view["labels"]] == ["printed"] * 3

    open_run = await client.get(
        f"{API}/table-run", params={"workplace_code": table.code}, headers=station()
    )
    assert open_run.json()["data"]["run"] is None


async def test_follow_refuses_a_table_with_an_undecided_run(client, db, printer):
    table = await a_table(db)
    card = await a_card(db)
    printer.script[0] = ["ok", "no"]
    stopped = await production.create_units(db, table.code, card.id, 2)

    shown = await client.get(
        f"{API}/table-run", params={"workplace_code": table.code}, headers=station()
    )
    assert shown.json()["data"]["run"]["run_id"] == stopped["run_id"]

    resp = await client.post(
        f"{API}/units",
        json={"workplace_code": table.code, "battery_id": card.id, "quantity": 1, "follow": True},
        headers=station(),
    )

    assert resp.status_code == 409
    assert resp.json()["detail"] == label_run.RUN_UNDECIDED.format(done=1, total=2)
    assert len(printer.calls) == 1


async def test_stopping_a_run_no_process_is_printing_stops_it_here(client, db, printer):
    table = await a_table(db)
    card = await a_card(db)
    row = await label_run.open_run(
        db,
        workplace_id=table.id,
        printer_code="spec",
        serials=["0000009042", "0000009059"],
        actor_id=None,
        source="station",
        battery_id=card.id,
        order_id=None,
        created_at=production.now_kyiv(),
    )
    (await items_of(db, row.id))[0].state = "sent"
    await db.flush()

    resp = await client.post(
        f"{API}/runs/{row.id}/stop", json={"workplace_code": table.code}, headers=station()
    )

    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert (data["state"], data["uncertain"]) == ("stopped", "0000009042")


# --------------------------------------------------------------------------
# A reprint that printed nothing
# --------------------------------------------------------------------------


async def test_a_reprint_that_printed_nothing_writes_no_reprint_event(db, printer):
    table = await a_table(db)
    card = await a_card(db)
    answer = await production.create_units(db, table.code, card.id, 1)
    serial = answer["units"][0]["serial"]
    printer.script[1] = ["no"]

    reprinted = await production.reprint_unit(db, serial, table.code)

    assert (reprinted["printed"], reprinted["unprinted"]) == ([], [serial])
    events = await db.execute(
        select(StageEvent)
        .join(BatteryUnit, BatteryUnit.id == StageEvent.unit_id)
        .where(BatteryUnit.serial == serial, StageEvent.stage == "reprint")
    )
    assert events.scalars().all() == []

    printer.script[2] = ["ok"]
    await production.reprint_unit(db, serial, table.code)
    events = await db.execute(
        select(StageEvent)
        .join(BatteryUnit, BatteryUnit.id == StageEvent.unit_id)
        .where(BatteryUnit.serial == serial, StageEvent.stage == "reprint")
    )
    assert len(events.scalars().all()) == 1


# --------------------------------------------------------------------------
# The restart (D9) and the night
# --------------------------------------------------------------------------


async def test_a_restart_mid_run_stops_it_with_its_label_in_hand_unconfirmed(db):
    table = await a_table(db)
    card = await a_card(db)
    row = await label_run.open_run(
        db,
        workplace_id=table.id,
        printer_code="spec",
        serials=["0000009067", "0000009075", "0000009083"],
        actor_id=None,
        source="station",
        battery_id=card.id,
        order_id=None,
        created_at=production.now_kyiv(),
    )
    items = await items_of(db, row.id)
    items[0].state, items[0].confirmed_by = "printed", "ack"
    items[1].state = "sent"
    await db.flush()

    assert await label_run.recover_after_restart(db) >= 1

    row = await run_row(db, row.id)
    assert (row.state, row.stop_detail) == ("stopped", "Сервер перезапустився під час друку")
    assert row.unprinted == ["0000009075", "0000009083"]
    assert [i.state for i in await items_of(db, row.id)] == ["printed", "unconfirmed", "queued"]


async def test_the_night_closes_a_stopped_run_and_reports_it(db, printer, monkeypatch):
    table = await a_table(db, "Збирання нічне")
    card = await a_card(db)
    printer.script[0] = ["ok", "maybe", "aborted"]
    answer = await production.create_units(db, table.code, card.id, 3)
    serials = [unit["serial"] for unit in answer["units"]]
    reported: list[list[str]] = []

    async def report(_db, lines: list[str]) -> None:
        reported.append(lines)

    monkeypatch.setattr(label_run, "_report", report)

    assert await label_run.close_undecided(db) >= 1

    row = await run_row(db, answer["run_id"])
    assert (row.state, row.stop_detail) == ("closed", label_run.CLOSED_AT_NIGHT)
    assert await live_serials(db, serials) == set(serials[:2])
    (lines,) = reported
    mine = [line for line in lines if "Збирання нічне" in line]
    assert len(mine) == 1
    assert "надруковано 1 із 3" in mine[0]
    assert "стерто 1" in mine[0]
    assert "невідомо, чи вийшли: 1" in mine[0]


# --------------------------------------------------------------------------
# The panel's «Запуски друку» («ДР-2»): read-only, MANAGE_PRODUCTION
# --------------------------------------------------------------------------


async def test_the_panels_list_names_a_state_per_run_and_puts_a_stopped_one_first(
    client, db, printer, make_worker, auth_cookie
):
    table = await a_table(db, "Збирання панелі")
    card = await a_card(db)
    whole = await production.create_units(db, table.code, card.id, 2)
    printer.script[1] = ["ok", "maybe", "aborted"]
    halted = await production.create_units(db, table.code, card.id, 3)
    lead = await make_worker(role="sub_admin")

    resp = await client.get(f"{API}/label-runs", headers=auth_cookie(lead))

    assert resp.status_code == 200, resp.text
    runs = resp.json()["data"]
    mine = [run for run in runs if run["workplace_code"] == table.code]
    assert [(run["run_id"], run["state"]) for run in mine] == [
        (halted["run_id"], "stopped"),
        (whole["run_id"], "done"),
    ]
    assert runs[0]["state"] == "stopped"
    stopped = mine[0]
    counts = (stopped["requested"], stopped["printed"], stopped["uncertain"], stopped["owed"])
    assert counts == (3, 1, 1, 1)
    assert stopped["workplace_label"] == "Збирання панелі"
    assert stopped["battery_name"] == card.name


async def test_the_panels_opened_run_lists_its_labels_and_a_stranger_is_refused(
    client, db, printer, make_worker, auth_cookie
):
    table = await a_table(db)
    card = await a_card(db)
    printer.script[0] = ["ok", "no"]
    answer = await production.create_units(db, table.code, card.id, 2)
    lead = await make_worker(role="sub_admin")
    hand = await make_worker(role="worker")

    resp = await client.get(f"{API}/label-runs/{answer['run_id']}", headers=auth_cookie(lead))
    refused = await client.get(f"{API}/label-runs", headers=auth_cookie(hand))
    missing = await client.get(f"{API}/label-runs/987654321", headers=auth_cookie(lead))

    assert resp.status_code == 200, resp.text
    view = resp.json()["data"]
    assert [label["state"] for label in view["labels"]] == ["printed", "failed"]
    assert (view["workplace_label"], view["battery_name"]) == ("Збирання", card.name)
    assert refused.status_code == 403
    assert missing.status_code == 404
