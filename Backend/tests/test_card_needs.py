"""A card's needs and the cells line nobody types («Ж-10», P-184 E1–E5).

«Комплектуючі» was empty on every active card, so the order form could not say
whether the shelf held enough. The owner's answer «a»: once the cell model is
linked to a warehouse material, the cells line (S × P of the article) counts by
itself — derived at read, never stored, and a line the warehouse typed for the
same material wins.

Pinned here: the helper's cases (no cell, a cell with no material, a card with
no S and P, a stored line winning, the cells line beside other lines); each of
the three readers through it (the order form's answer with `partial`, the
write-off by scan, the foreman book's charge); the writer of the link, which
moves no stock by itself; and that nothing else reads `battery_specs` for a
need.
"""

import re
import uuid
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import func, select
from stock_helpers import shelve

from api.routers.director import BatteryCellPayload
from core.errors import ValidationError
from database.models import (
    BatteryCell,
    BatteryConfig,
    BatterySpec,
    BatteryUnit,
    Material,
    MaterialTransaction,
    Workplace,
)
from services import (
    card_needs,
    director_cells,
    foreman_service,
    order_stock,
    scan_write_off,
    unit_labels,
)
from services import production_service as production
from services.unit_labels import LabelRun
from services.ws_manager import manager

pytestmark = [pytest.mark.asyncio, pytest.mark.db]

CELLS = "/api/v1/director/cells"


@pytest.fixture(autouse=True)
def quiet(monkeypatch):
    async def swallow(*args, **kwargs) -> None:
        return None

    async def queue(db, serials, battery, made_on, printer=None):
        return LabelRun("spec", "Принтер", None, [], None)

    monkeypatch.setattr(manager, "notify_topic", swallow)
    monkeypatch.setattr(manager, "notify_dashboard", swallow)
    monkeypatch.setattr(unit_labels, "queue_unit_labels", queue)


async def a_material(db, name: str, stock: str = "1000", unit: str = "шт") -> Material:
    material = Material(
        name=f"{name}-{uuid.uuid4().hex[:4]}", unit=unit, current_stock=Decimal(stock)
    )
    db.add(material)
    await db.flush()
    await shelve(db, material)
    return material


async def a_cell(db, material: Material | None = None) -> BatteryCell:
    cell = BatteryCell(
        code=f"Z{uuid.uuid4().hex[:6].upper()}",
        form_factor="21700",
        material_id=material.id if material else None,
    )
    db.add(cell)
    await db.flush()
    return cell


async def a_card(
    db,
    cell: BatteryCell | None = None,
    *,
    series: int = 6,
    parallel: int = 3,
    bom: list[tuple[Material, str]] | None = None,
) -> BatteryConfig:
    parts = (
        {
            "cells_series": series,
            "cells_parallel": parallel,
            "form_factor": cell.form_factor,
            "cell_code": cell.code,
            "revision": 1,
        }
        if cell is not None
        else {}
    )
    card = BatteryConfig(name=f"PRO-{uuid.uuid4().hex[:8]}", norm=1, **parts)
    db.add(card)
    await db.flush()
    for material, per_unit in bom or []:
        db.add(
            BatterySpec(
                battery_id=card.id, material_id=material.id, quantity_per_unit=Decimal(per_unit)
            )
        )
    await db.flush()
    return card


# --- the helper ------------------------------------------------------------


async def test_a_card_with_no_cell_counts_its_typed_lines_alone(db):
    wire = await a_material(db, "Провід")
    typed = await a_card(db, bom=[(wire, "2")])
    bare = await a_card(db)

    found = await card_needs.needs_for(db, [typed.id, bare.id])

    assert found[typed.id].lines == [(wire.id, Decimal("2"))]
    assert found[typed.id].derived_only is False
    assert bare.id not in found, "a card with nothing to count has no needs"


async def test_a_cell_with_no_material_adds_nothing(db):
    cell = await a_cell(db)
    card = await a_card(db, cell)

    assert await card_needs.needs_for(db, [card.id]) == {}


async def test_the_cells_line_is_the_material_times_s_by_p(db):
    cells = await a_material(db, "Елементи EVE50E")
    card = await a_card(db, await a_cell(db, cells), series=6, parallel=3)

    needs = (await card_needs.needs_for(db, [card.id]))[card.id]

    assert needs.lines == [(cells.id, Decimal(18))]
    assert isinstance(needs.lines[0][1], Decimal)
    assert needs.derived_material_id == cells.id
    assert needs.derived_only is True
    stored = await db.scalar(
        select(func.count()).select_from(BatterySpec).where(BatterySpec.battery_id == card.id)
    )
    assert stored == 0, "the cells line is derived at read, never stored"


async def test_no_s_and_p_means_no_cells_line():
    # The schema holds the five parts together (`ck_battery_configs_parts_together`),
    # so «S or P missing» on a stored card is a card with no article parts at all;
    # the rule itself refuses either one missing.
    assert card_needs.cells_line(None, 3, 7) is None
    assert card_needs.cells_line(6, None, 7) is None
    assert card_needs.cells_line(6, 3, None) is None
    assert card_needs.cells_line(6, 3, 7) == (7, Decimal(18))


async def test_a_typed_line_for_the_cell_material_wins(db):
    cells = await a_material(db, "Елементи")
    card = await a_card(db, await a_cell(db, cells), bom=[(cells, "20")])

    needs = (await card_needs.needs_for(db, [card.id]))[card.id]

    assert needs.lines == [(cells.id, Decimal("20"))]
    assert needs.derived_material_id is None
    assert needs.derived_only is False


async def test_the_cells_line_stands_beside_the_typed_ones(db):
    cells = await a_material(db, "Елементи")
    wire = await a_material(db, "Провід")
    card = await a_card(db, await a_cell(db, cells), series=4, parallel=2, bom=[(wire, "1.5")])

    needs = (await card_needs.needs_for(db, [card.id]))[card.id]

    assert needs.lines == [(wire.id, Decimal("1.5")), (cells.id, Decimal(8))]
    assert needs.derived_only is False


# --- the three readers -----------------------------------------------------


async def test_the_order_answer_counts_the_cells_and_says_it_is_partial(db):
    cells = await a_material(db, "Елементи", stock="100")
    card = await a_card(db, await a_cell(db, cells), series=6, parallel=3)

    answer = await order_stock.check(db, [(card.id, 10, card.name)])

    assert answer["status"] == "short"
    assert answer["missing"] == []
    assert answer["partial"] is True
    [line] = answer["lines"]
    assert (line["material_id"], line["needed"], line["short"]) == (cells.id, 180, 80)


async def test_the_order_answer_is_whole_when_anything_was_typed(db):
    cells = await a_material(db, "Елементи")
    wire = await a_material(db, "Провід")
    card = await a_card(db, await a_cell(db, cells), bom=[(wire, "2")])

    answer = await order_stock.check(db, [(card.id, 10, card.name)])

    assert answer["status"] == "ok"
    assert answer["partial"] is False
    assert {line["material_id"]: line["needed"] for line in answer["lines"]} == {
        wire.id: 20,
        cells.id: 180,
    }


async def test_a_card_with_nothing_is_still_unknown_and_not_partial(db):
    card = await a_card(db, await a_cell(db))

    answer = await order_stock.check(db, [(card.id, 5, card.name)])

    assert answer["status"] == "unknown"
    assert answer["missing"] == [card.name]
    assert answer["partial"] is False


async def test_the_scan_writes_off_the_cells_line(db, make_worker):
    director = await make_worker("super_admin")
    await scan_write_off.set_auto_spend(db, True, director)
    cells = await a_material(db, "Елементи", stock="100")
    card = await a_card(db, await a_cell(db, cells), series=4, parallel=2)
    table = Workplace(
        code=f"w_{uuid.uuid4().hex[:10]}", station_kind="assembly", label_uk="Стіл збирання"
    )
    db.add(table)
    await db.flush()
    serial = (await production.create_units(db, table.code, card.id, 1))["units"][0]["serial"]

    await production.record_scan(db, serial, table.code)

    await db.refresh(cells)
    assert cells.current_stock == Decimal("92")
    unit = (await db.execute(select(BatteryUnit).where(BatteryUnit.serial == serial))).scalar_one()
    rows = (
        (
            await db.execute(
                select(MaterialTransaction).where(MaterialTransaction.material_id == cells.id)
            )
        )
        .scalars()
        .all()
    )
    assert [(row.tx_type, row.unit_id, row.amount) for row in rows] == [
        ("AUTO_SPEND", unit.id, Decimal("-8"))
    ]


async def test_the_book_charges_the_cells_line(db):
    cells = await a_material(db, "Елементи")
    wire = await a_material(db, "Провід")
    card = await a_card(db, await a_cell(db, cells), series=6, parallel=3, bom=[(wire, "2")])

    consumption = await foreman_service._consumption_for_output(
        db, [SimpleNamespace(battery_name=card.name, amount=5)]
    )

    assert consumption == {wire.id: Decimal("10"), cells.id: Decimal("90")}


# --- the writer of the link ------------------------------------------------


async def test_linking_a_cell_moves_no_stock_and_unlinking_takes_the_line_away(db, make_worker):
    director = await make_worker("super_admin")
    cells = await a_material(db, "Елементи", stock="50")
    created = await director_cells.create_cell(
        db,
        BatteryCellPayload(code=f"Y{uuid.uuid4().hex[:5].upper()}", form_factor="21700"),
        director,
    )
    assert created["material_id"] is None
    cell = await db.get(BatteryCell, created["id"])
    assert cell is not None
    card = await a_card(db, cell)
    form = BatteryCellPayload(code=created["code"], form_factor="21700")

    linked = await director_cells.update_cell(db, created["id"], form, director, (cells.id,))

    assert (linked["material_id"], linked["material_name"], linked["material_unit"]) == (
        cells.id,
        cells.name,
        "шт",
    )
    await db.refresh(cells)
    assert cells.current_stock == Decimal("50"), "the link itself spends nothing (E3)"
    moved = await db.scalar(
        select(func.count())
        .select_from(MaterialTransaction)
        .where(MaterialTransaction.material_id == cells.id)
    )
    assert moved == 0
    assert (await card_needs.needs_for(db, [card.id]))[card.id].lines == [(cells.id, Decimal(18))]
    listed = {row["id"]: row for row in await director_cells.list_cells(db)}
    assert listed[created["id"]]["material_name"] == cells.name

    kept = await director_cells.update_cell(db, created["id"], form, director)
    assert kept["material_id"] == cells.id, "an edit that names no shelf leaves the link"

    unlinked = await director_cells.update_cell(db, created["id"], form, director, (None,))
    assert unlinked["material_id"] is None
    assert await card_needs.needs_for(db, [card.id]) == {}


async def test_an_unknown_material_is_refused(db, make_worker):
    director = await make_worker("super_admin")
    created = await director_cells.create_cell(
        db,
        BatteryCellPayload(code=f"X{uuid.uuid4().hex[:5].upper()}", form_factor="21700"),
        director,
    )
    form = BatteryCellPayload(code=created["code"], form_factor="21700")

    with pytest.raises(ValidationError, match="Такого матеріалу немає на складі"):
        await director_cells.update_cell(db, created["id"], form, director, (2_000_000_000,))


async def test_the_route_links_and_an_old_form_leaves_the_link(
    client, db, make_worker, auth_cookie
):
    director = await make_worker("super_admin")
    cells = await a_material(db, "Елементи")
    code = f"W{uuid.uuid4().hex[:5].upper()}"
    created = await client.post(
        CELLS,
        json={"code": code, "form_factor": "21700", "material_id": cells.id},
        headers=auth_cookie(director),
    )
    assert created.status_code == 201, created.text
    cell_id = created.json()["data"]["id"]
    assert created.json()["data"]["material_id"] == cells.id

    # A form that predates «Матеріал складу» sends no such key.
    edited = await client.put(
        f"{CELLS}/{cell_id}",
        json={"code": code, "form_factor": "21700", "model": "INR21700-50E"},
        headers=auth_cookie(director),
    )
    assert edited.status_code == 200, edited.text
    assert edited.json()["data"]["material_id"] == cells.id


# --- the one reader --------------------------------------------------------

# Who may name `BatterySpec` at all: the helper reads needs; the card editor
# reads and writes the typed lines and counts them for the rename and delete
# dialogs; the warehouse lists and upserts them. No other module reads a need.
SPEC_READERS = {"card_needs.py", "director_batteries.py", "warehouse_service.py"}


async def test_nothing_else_reads_battery_specs_for_a_need():
    services = Path(__file__).resolve().parent.parent / "services"
    naming = {
        path.name
        for path in services.rglob("*.py")
        # The ORM class, or the table in raw SQL; a docstring naming the table is no read.
        if re.search(
            r"\bBatterySpec\b|(?i:\b(?:from|join)\s+battery_specs\b)",
            path.read_text(encoding="utf-8"),
        )
    }
    assert naming == SPEC_READERS
