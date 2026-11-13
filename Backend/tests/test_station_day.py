"""«Р-27», pass 1: the station view's day, batch, next break and cell maker.

The day is the seated person's across every task (the board's percent), the
runs are one task and one article in scan order, and the remainder is counted
in units of the article in hand. The batch is the table's last label run,
label by label. The break is the first one today whose end is still ahead.
"""

import secrets
import uuid
from datetime import datetime, time

import pytest
from sqlalchemy import select

import services.production_service as production
from core.timeutils import KYIV_TZ, now_kyiv
from database.models import (
    BatteryCell,
    BatteryConfig,
    BatteryUnit,
    CellManufacturer,
    ScanRefusal,
    Workplace,
)
from services import station_day, unit_labels
from services.presence import BreakRule
from services.unit_labels import LabelRun
from services.ws_manager import manager

pytestmark = pytest.mark.db


@pytest.fixture(autouse=True)
def quiet_topics(monkeypatch):
    async def swallow(topic: str, reason: str) -> None:
        return None

    monkeypatch.setattr(manager, "notify_topic", swallow)


@pytest.fixture
def printer(monkeypatch) -> None:
    async def queue(db, serials, battery, made_on, printer=None):
        return LabelRun("spec", "Принтер специфікацій", None, [], None)

    monkeypatch.setattr(unit_labels, "queue_unit_labels", queue)


async def make_workplace(db, kind: str = "assembly") -> Workplace:
    workplace = Workplace(
        code=f"d_{uuid.uuid4().hex[:10]}", station_kind=kind, label_uk=f"Стіл {kind}"
    )
    db.add(workplace)
    await db.flush()
    return workplace


async def make_battery(db, norm_weld: int | None, cell_code: str | None = None):
    battery = BatteryConfig(
        name=f"PRO-DAY-{uuid.uuid4().hex[:8]}",
        norm=1,
        norm_weld=norm_weld,
        is_active=True,
        # All five parts or none (`ck_battery_configs_parts_together`).
        **(
            {
                "cell_code": cell_code,
                "cells_series": 6,
                "cells_parallel": 3,
                "form_factor": "21700",
                "revision": 1,
            }
            if cell_code
            else {}
        ),
    )
    db.add(battery)
    await db.flush()
    return battery


async def mint(db, code: str, battery_id: int, quantity: int) -> list[str]:
    units = (await production.create_units(db, code, battery_id, quantity))["units"]
    return [unit["serial"] for unit in units]


async def assembled_elsewhere(db, make_worker, batteries: list[tuple[int, int]]) -> list[list[str]]:
    """Packs minted and assembled at another table by another person, ready to weld.

    «У-5b»: assembly has no norm, so a day measured in norms is a welder's.
    """
    assembler = await make_worker("worker")
    bench = await make_workplace(db)
    await production.bind_worker(db, assembler, bench.code)
    out = []
    for battery_id, quantity in batteries:
        serials = await mint(db, bench.code, battery_id, quantity)
        for serial in serials:
            await production.record_scan(db, serial, bench.code)
        out.append(serials)
    return out


# --------------------------------------------------------------------------
# The day
# --------------------------------------------------------------------------


async def test_a_day_of_two_articles_reads_runs_percent_and_the_remainder(db, make_worker, printer):
    """3 of A (norm 8) and 1 of B (norm 4): 62,5 %, three runs, 3 of A still owed."""
    first = await make_battery(db, 8)
    second = await make_battery(db, 4)
    a, b = await assembled_elsewhere(db, make_worker, [(first.id, 3), (second.id, 1)])
    worker = await make_worker("worker")
    table = await make_workplace(db, "welding")
    await production.bind_worker(db, worker, table.code)
    for serial in (a[0], a[1], b[0], a[2]):
        await production.record_scan(db, serial, table.code)

    day = (await production.station_view(db, table.code))["day"]

    assert day["percent"] == 62.5
    assert [(r["article"], r["task"], r["count"], r["percent"]) for r in day["runs"]] == [
        (first.name, "welding", 2, 25.0),
        (second.name, "welding", 1, 25.0),
        (first.name, "welding", 1, 12.5),
    ]
    assert day["runs"][0]["to"] is not None
    assert day["runs"][-1]["to"] is None
    assert day["remaining"] == {"count": 3, "article": first.name, "percent_left": 37.5}
    assert day["norm_missing"] is False
    assert (day["norm"], day["done"], day["article"]) == (8, 5, first.name)


async def test_a_day_at_the_norm_owes_nothing(db, make_worker, printer):
    battery = await make_battery(db, 2)
    [serials] = await assembled_elsewhere(db, make_worker, [(battery.id, 2)])
    worker = await make_worker("worker")
    table = await make_workplace(db, "welding")
    await production.bind_worker(db, worker, table.code)
    for serial in serials:
        await production.record_scan(db, serial, table.code)

    day = (await production.station_view(db, table.code))["day"]

    assert day["percent"] == 100.0
    assert day["remaining"] is None
    assert day["norm_missing"] is False


async def test_a_day_on_an_article_without_a_norm_says_so(db, make_worker, printer):
    battery = await make_battery(db, None)
    [serials] = await assembled_elsewhere(db, make_worker, [(battery.id, 2)])
    worker = await make_worker("worker")
    table = await make_workplace(db, "welding")
    await production.bind_worker(db, worker, table.code)
    for serial in serials:
        await production.record_scan(db, serial, table.code)

    day = (await production.station_view(db, table.code))["day"]

    assert day["percent"] is None
    assert day["remaining"] is None
    assert day["norm_missing"] is True
    assert day["runs"][0]["count"] == 2
    assert day["runs"][0]["percent"] is None


async def test_an_assembly_table_shows_the_count_and_no_norm(db, make_worker, printer):
    """«У-5b»: a card's welding and soldering norms do not reach an assembler's day."""
    worker = await make_worker("worker")
    table = await make_workplace(db)
    battery = await make_battery(db, 8)
    await production.bind_worker(db, worker, table.code)
    for serial in await mint(db, table.code, battery.id, 3):
        await production.record_scan(db, serial, table.code)

    day = (await production.station_view(db, table.code))["day"]

    assert day["percent"] is None
    assert day["remaining"] is None
    # No norm is kept for assembly, so none is «не задано» either: the count only.
    assert day["norm_missing"] is False
    assert (day["norm"], day["done"]) == (None, None)
    assert [(r["task"], r["count"], r["percent"]) for r in day["runs"]] == [("assembly", 3, None)]


async def test_a_free_table_has_no_day(db, printer):
    table = await make_workplace(db)
    assert (await production.station_view(db, table.code))["day"] is None


# --------------------------------------------------------------------------
# The batch
# --------------------------------------------------------------------------


async def test_the_batch_is_the_last_run_in_scan_order_with_one_refusal(db, make_worker, printer):
    worker = await make_worker("worker")
    table = await make_workplace(db)
    battery = await make_battery(db, 80)
    await production.bind_worker(db, worker, table.code)
    serials = await mint(db, table.code, battery.id, 4)
    await production.record_scan(db, serials[1], table.code)
    await production.record_scan(db, serials[0], table.code)
    db.add(
        ScanRefusal(
            at=now_kyiv(),
            workplace_id=table.id,
            workplace_code=table.code,
            serial=serials[3],
            unit_id=await db.scalar(select(BatteryUnit.id).where(BatteryUnit.serial == serials[3])),
            route="scan",
            reason="label",
            detail="Етикетку викинуто.",
        )
    )
    await db.commit()

    batch = (await production.station_view(db, table.code))["batch"]

    assert batch is not None
    assert (batch["printed"], batch["scanned"], batch["refused"], batch["waiting"]) == (4, 2, 1, 1)
    assert [(label["serial"], label["state"]) for label in batch["labels"]] == [
        (serials[1], "scanned"),
        (serials[0], "scanned"),
        (serials[3], "refused"),
        (serials[2], "waiting"),
    ]
    assert len(batch["printed_at"]) == 5

    newer = await mint(db, table.code, battery.id, 2)
    batch = (await production.station_view(db, table.code))["batch"]
    assert [label["serial"] for label in batch["labels"]] == newer
    assert batch["waiting"] == 2


async def test_only_an_assembly_table_has_a_batch(db, printer):
    welding = await make_workplace(db, "welding")
    assembly = await make_workplace(db)
    assert (await production.station_view(db, welding.code))["batch"] is None
    assert (await production.station_view(db, assembly.code))["batch"] is None


# --------------------------------------------------------------------------
# The break
# --------------------------------------------------------------------------

BREAKS = [
    BreakRule(starts=time(10, 20), ends=time(10, 25), name="Перерва"),
    BreakRule(starts=time(12, 0), ends=time(12, 30), name="Обід"),
]


def at(hour: int, minute: int) -> datetime:
    return datetime(2026, 11, 9, hour, minute, tzinfo=KYIV_TZ)


def test_before_a_break_counts_down_to_its_start():
    nearest = station_day.next_break_of(BREAKS, at(11, 18))
    assert nearest == {
        "name": "Обід",
        "starts": "12:00",
        "ends": "12:30",
        "minutes_left": 42,
        "now": False,
    }


def test_inside_a_break_counts_down_to_its_end():
    nearest = station_day.next_break_of(BREAKS, at(10, 22))
    assert nearest is not None
    assert (nearest["now"], nearest["minutes_left"], nearest["ends"]) == (True, 3, "10:25")


def test_after_the_last_break_there_is_none():
    assert station_day.next_break_of(BREAKS, at(13, 0)) is None


def test_a_break_not_in_force_today_is_skipped():
    weekend_only = [BreakRule(starts=time(12, 0), ends=time(12, 30), days_mask=0b1100000)]
    assert station_day.next_break_of(weekend_only, at(11, 0)) is None


async def test_the_view_carries_the_next_break_key(db):
    table = await make_workplace(db, "welding")
    view = await production.station_view(db, table.code)
    assert "next_break" in view


# --------------------------------------------------------------------------
# The cell maker
# --------------------------------------------------------------------------


async def test_the_cell_maker_of_the_article_in_hand(db, make_worker, printer):
    slug = secrets.token_hex(4)
    maker = CellManufacturer(code=f"m{slug}", name=f"Maker {slug}")
    db.add(maker)
    await db.flush()
    cell_code = slug[:7].upper()
    db.add(BatteryCell(code=cell_code, manufacturer_code=maker.code, form_factor="21700"))
    await db.flush()
    worker = await make_worker("worker")
    table = await make_workplace(db)
    battery = await make_battery(db, 10, cell_code=cell_code)
    unknown = await make_battery(db, 10)
    await production.bind_worker(db, worker, table.code)
    serial = (await mint(db, table.code, battery.id, 1))[0]
    await production.record_scan(db, serial, table.code)

    assert (await production.station_view(db, table.code))["cells_from"] == maker.name

    other = (await mint(db, table.code, unknown.id, 1))[0]
    await production.record_scan(db, other, table.code)
    assert (await production.station_view(db, table.code))["cells_from"] is None
