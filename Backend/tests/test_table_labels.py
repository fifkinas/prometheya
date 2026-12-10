"""«ДР-6» (P-169): the «Передрукувати» pane reads the server, not the page's memory.

`GET /production/table-labels` and its phone twin answer the labels a table
printed first: the paper nobody scanned, grouped by run, in sight; how many
were scanned, and the newest of those when asked; and the search by the
number a person can read, across the whole plant, this table's first.

The rows are written straight into the tables -- the run's printing is
test_label_runs.py's subject, and what is pinned here is the read.
"""

import secrets
import uuid
from datetime import timedelta

import pytest

from core.serials import mint_serial
from core.timeutils import now_kyiv
from database.models import (
    BatteryConfig,
    BatteryUnit,
    LabelRun,
    LabelRunItem,
    ProductionOrder,
    StageEvent,
    Workplace,
)
from database.models import WorkplaceBinding as Binding
from services import production_reads

pytestmark = pytest.mark.db

API = "/api/v1/production"
TABLE_LABELS = f"{API}/table-labels"
MY_TABLE_LABELS = f"{API}/my-table/table-labels"


class Mint:
    """Serials no other test mints: a random six-digit stem and a three-digit counter.

    The stem is the search's needle too -- no label outside this test holds it.
    It has no zero digit: a stem ending in 0 put «000» inside the serial
    (360340 + 001), and the leading-zeros search case failed on dev CI 679 and
    680, one run in ten.
    """

    def __init__(self) -> None:
        self.stem = "".join(str(1 + secrets.randbelow(9)) for _ in range(6))
        self.n = 0

    def next(self) -> str:
        self.n += 1
        return mint_serial(int(f"{self.stem}{self.n:03d}"))


@pytest.fixture
def mint() -> Mint:
    return Mint()


async def a_table(db, label: str = "Збирання 1") -> Workplace:
    table = Workplace(code=f"t_{uuid.uuid4().hex[:10]}", station_kind="assembly", label_uk=label)
    db.add(table)
    await db.flush()
    return table


async def a_card(db) -> BatteryConfig:
    card = BatteryConfig(name=f"PRO-TL-{uuid.uuid4().hex[:8]}", norm=1)
    db.add(card)
    await db.flush()
    return card


async def a_run(
    db,
    table: Workplace,
    card: BatteryConfig,
    serials: list[str],
    *,
    minutes_ago: int = 0,
    stages: dict[str, str] | None = None,
    item_states: dict[str, str] | None = None,
    order: ProductionOrder | None = None,
) -> LabelRun:
    """A done run of `serials` at `table`, in that print order, with their units."""
    at = now_kyiv() - timedelta(minutes=minutes_ago)
    stages = stages or {}
    for serial in serials:
        stage = stages.get(serial, "printed")
        db.add(
            BatteryUnit(
                serial=serial,
                battery_id=card.id,
                current_stage=stage,
                created_at=at,
                discarded_at=at if stage == "discarded" else None,
                discarded_by_name="Тест" if stage == "discarded" else None,
            )
        )
    run = LabelRun(
        workplace_id=table.id,
        printer_code="spec",
        label_kind="unit_qr",
        requested=len(serials),
        printed=len(serials),
        source="station",
        created_at=at,
        state="done",
        battery_id=card.id,
        order_id=order.id if order is not None else None,
    )
    db.add(run)
    await db.flush()
    item_states = item_states or {}
    for position, serial in enumerate(serials, start=1):
        state = item_states.get(serial, "printed")
        db.add(
            LabelRunItem(
                run_id=run.id,
                position=position,
                serial=serial,
                state=state,
                confirmed_by="ack" if state == "printed" else None,
            )
        )
    await db.flush()
    return run


async def scan(db, serial: str, table: Workplace, stage: str, minutes_ago: int = 0) -> None:
    unit = (
        await db.execute(BatteryUnit.__table__.select().where(BatteryUnit.serial == serial))
    ).first()
    assert unit is not None
    db.add(
        StageEvent(
            unit_id=unit.id,
            stage=stage,
            pass_no=1,
            workplace_id=table.id,
            scanned_at=now_kyiv() - timedelta(minutes=minutes_ago),
            source="station",
        )
    )
    await db.flush()


def station() -> dict[str, str]:
    from core.security import create_kiosk_token

    return {"Cookie": f"kiosk_token={create_kiosk_token()}"}


async def read(client, table: Workplace, **params) -> dict:
    resp = await client.get(
        TABLE_LABELS, params={"workplace_code": table.code, **params}, headers=station()
    )
    assert resp.status_code == 200, resp.text
    return resp.json()["data"]


def open_serials(data: dict) -> list[str]:
    return [serial for run in data["open"]["runs"] for serial in run["serials"]]


async def test_paper_and_scanned_are_split_by_stage(client, db, mint):
    table, card = await a_table(db), await a_card(db)
    s = [mint.next() for _ in range(4)]
    await a_run(db, table, card, s, stages={s[1]: "assembled", s[3]: "welded"})

    data = await read(client, table)

    assert open_serials(data) == [s[0], s[2]]
    assert data["scanned"] == 2
    head = data["open"]["runs"][0]
    assert (head["open"], head["paper"], head["product"]) == (2, 4, card.name)
    assert data["history"] is None


async def test_a_binned_and_an_erased_label_are_in_neither_list(client, db, mint):
    table, card = await a_table(db), await a_card(db)
    s = [mint.next() for _ in range(4)]
    await a_run(db, table, card, s, stages={s[1]: "discarded", s[2]: "assembled"})
    # Erased for good: the unit is gone, its label row stays (the bin's delete).
    await db.execute(BatteryUnit.__table__.delete().where(BatteryUnit.serial == s[3]))
    await db.flush()

    data = await read(client, table, history=50)

    assert open_serials(data) == [s[0]]
    assert data["scanned"] == 1
    assert [row["serial"] for row in data["history"]["rows"]] == [s[2]]


async def test_a_label_that_never_reached_paper_is_not_offered(client, db, mint):
    table, card = await a_table(db), await a_card(db)
    s = [mint.next() for _ in range(3)]
    await a_run(db, table, card, s, item_states={s[1]: "failed", s[2]: "unconfirmed"})

    data = await read(client, table)

    assert open_serials(data) == [s[0], s[2]]
    assert data["open"]["runs"][0]["paper"] == 2


async def test_a_label_nobody_said_came_out_is_offered_and_marked(client, db, mint):
    """«ДР-4»: the panel's «Продовжити» leaves the uncertain label for the
    table; the pane lists it beside the paper and names it, so the person
    there reprints it with the row's one press."""
    table, card = await a_table(db), await a_card(db)
    s = [mint.next() for _ in range(3)]
    await a_run(db, table, card, s, item_states={s[1]: "unconfirmed"})

    data = await read(client, table)

    assert open_serials(data) == s
    (head,) = data["open"]["runs"]
    assert head["uncertain"] == [s[1]]


async def test_a_label_scanned_elsewhere_moves_and_stays_this_tables(client, db, mint):
    here, there, card = await a_table(db), await a_table(db, "Збирання 2"), await a_card(db)
    s = [mint.next() for _ in range(2)]
    await a_run(db, here, card, s, minutes_ago=30, stages={s[0]: "assembled"})
    await scan(db, s[0], there, "assembled", minutes_ago=5)
    # A reprint at the other table is a run with no labels of its own.
    db.add(
        LabelRun(
            workplace_id=there.id,
            printer_code="spec",
            label_kind="unit_qr",
            requested=1,
            source="station",
            created_at=now_kyiv(),
        )
    )
    await db.flush()

    mine = await read(client, here, history=50)
    theirs = await read(client, there, history=50)

    assert open_serials(mine) == [s[1]]
    row = mine["history"]["rows"][0]
    assert row["serial"] == s[0]
    assert row["here"] is True
    assert row["printed_table"] == here.label_uk
    assert [(step["stage"], step["table"]) for step in row["steps"]] == [
        ("assembled", there.label_uk)
    ]
    assert row["assembled_at"] is not None
    assert open_serials(theirs) == [] and theirs["scanned"] == 0


async def test_runs_come_newest_first_and_each_in_print_order(client, db, mint):
    table, card = await a_table(db), await a_card(db)
    old = [mint.next() for _ in range(2)]
    new = [mint.next() for _ in range(3)]
    await a_run(db, table, card, old, minutes_ago=120)
    # Print order is the run's positions, not the numbers.
    await a_run(db, table, card, [new[2], new[0], new[1]], minutes_ago=5)

    data = await read(client, table)

    assert [run["serials"] for run in data["open"]["runs"]] == [[new[2], new[0], new[1]], old]


async def test_a_run_head_names_its_order_or_none(client, db, mint):
    table, card = await a_table(db), await a_card(db)
    order = ProductionOrder(customer="Замовник А", placed_by_name="Партнер")
    db.add(order)
    await db.flush()
    await a_run(db, table, card, [mint.next()], minutes_ago=5, order=order)
    await a_run(db, table, card, [mint.next()], minutes_ago=60)

    data = await read(client, table)

    assert [run["order_id"] for run in data["open"]["runs"]] == [order.id, None]


async def test_more_than_two_hundred_open_labels_shows_the_newest_two_hundred(client, db, mint):
    table, card = await a_table(db), await a_card(db)
    old = [mint.next() for _ in range(100)]
    new = [mint.next() for _ in range(99)] + [mint.next() for _ in range(6)]
    await a_run(db, table, card, old, minutes_ago=60)
    await a_run(db, table, card, new, minutes_ago=1)

    data = await read(client, table)

    assert data["open"]["total"] == 205
    assert data["open"]["shown"] == 200
    assert data["open"]["limit"] == production_reads.TABLE_OPEN_LIMIT
    runs = data["open"]["runs"]
    assert runs[0]["serials"] == new
    assert runs[1]["serials"] == old[:95]
    # The head counts the whole run, not the rows the cap kept.
    assert (runs[1]["open"], runs[1]["paper"]) == (100, 100)


async def test_the_history_pages_by_fifty_newest_first(client, db, mint):
    table, card = await a_table(db), await a_card(db)
    s = [mint.next() for _ in range(60)]
    await a_run(db, table, card, s, stages=dict.fromkeys(s, "assembled"))

    first = await read(client, table, history=50)
    second = await read(client, table, history=100)

    assert first["scanned"] == 60
    assert [row["serial"] for row in first["history"]["rows"]] == list(reversed(s))[:50]
    assert first["history"]["more"] is True
    assert len(second["history"]["rows"]) == 60
    assert second["history"]["more"] is False


async def test_the_search_finds_the_whole_plant_this_tables_first_in_number_order(client, db, mint):
    here, there, card = await a_table(db), await a_table(db, "Збирання 2"), await a_card(db)
    theirs = [mint.next() for _ in range(3)]
    mine = [mint.next() for _ in range(2)]
    await a_run(db, there, card, theirs, stages={theirs[0]: "welded"})
    await a_run(db, here, card, mine)

    data = await read(client, here, q=mint.stem)

    rows = data["search"]["rows"]
    assert [row["serial"] for row in rows] == mine + theirs
    assert [row["here"] for row in rows] == [True, True, False, False, False]
    assert rows[2]["printed_table"] == there.label_uk
    assert rows[2]["current_stage"] == "welded"


async def test_the_search_answers_twenty_at_most_and_never_a_binned_label(client, db, mint):
    table, card = await a_table(db), await a_card(db)
    s = [mint.next() for _ in range(25)]
    await a_run(db, table, card, s, stages={s[0]: "discarded"})

    data = await read(client, table, q=mint.stem)

    serials = [row["serial"] for row in data["search"]["rows"]]
    assert len(serials) == production_reads.LABEL_SEARCH_LIMIT
    assert serials == s[1:21]


async def test_the_search_reads_the_short_number_not_its_leading_zeros(client, db, mint):
    table, card = await a_table(db), await a_card(db)
    serial = mint.next()
    await a_run(db, table, card, [serial])

    data = await read(client, table, q="000")

    assert serial not in [row["serial"] for row in data["search"]["rows"]]


@pytest.mark.parametrize("typed", ["12", "12a4", "12345678901"])
async def test_the_search_wants_three_to_ten_digits(client, db, typed):
    table = await a_table(db)

    resp = await client.get(
        TABLE_LABELS, params={"workplace_code": table.code, "q": typed}, headers=station()
    )

    assert resp.status_code == 422
    assert resp.json()["detail"] == production_reads.SEARCH_DIGITS_REFUSAL


async def test_an_unknown_table_has_no_labels_to_read(client):
    resp = await client.get(
        TABLE_LABELS, params={"workplace_code": "no_such_table"}, headers=station()
    )

    assert resp.status_code == 404


async def test_the_phone_twin_answers_the_same_for_the_table_it_holds(
    client, db, mint, make_worker, device_cookie
):
    table, card = await a_table(db), await a_card(db)
    s = [mint.next() for _ in range(3)]
    await a_run(db, table, card, s, stages={s[1]: "assembled"})
    worker = await make_worker()
    db.add(Binding(workplace_id=table.id, worker_id=worker.id, bound_at=now_kyiv()))
    await db.flush()
    wall = await read(client, table, history=50)

    resp = await client.get(
        MY_TABLE_LABELS, params={"history": 50}, headers=await device_cookie(worker)
    )
    found = await client.get(
        MY_TABLE_LABELS, params={"q": mint.stem}, headers=await device_cookie(worker)
    )

    assert resp.status_code == 200, resp.text
    assert resp.json()["data"] == wall
    assert [row["serial"] for row in found.json()["data"]["search"]["rows"]] == s


async def test_the_phone_twin_needs_a_table(client, make_worker, device_cookie):
    worker = await make_worker()

    resp = await client.get(MY_TABLE_LABELS, headers=await device_cookie(worker))

    assert resp.status_code == 409
