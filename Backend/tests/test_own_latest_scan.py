"""The phone's card of the newest scan («У-4», 02.10.2026).

`own_production.latest` is what the «Стіл» tab draws after every scan: the
serial, the stage and the article's card — the model or the photo, the cell
and the scheme. A reprint is a label and not a pack, so it is passed over;
a day with no work scan has no card. Events land on a fixed past day so
nothing else in the database joins in.
"""

import uuid
from datetime import date, datetime, timedelta

import pytest
from sqlalchemy import text

from core.serials import mint_serial
from core.timeutils import start_of_day_kyiv
from database.models import BatteryCell, BatteryConfig, BatteryUnit, StageEvent
from services import self_production

pytestmark = pytest.mark.db

DAY = date(2026, 9, 6)


def at(minute: int) -> datetime:
    return start_of_day_kyiv(DAY) + timedelta(hours=8, minutes=minute)


async def _card(db) -> BatteryConfig:
    made = BatteryConfig(name=f"PRO-LATEST-{uuid.uuid4().hex[:8]}", norm=1)
    db.add(made)
    await db.flush()
    return made


async def _constructor_card(db) -> BatteryConfig:
    """A card the constructor filled: the article parts go together or not at all."""
    code = f"L{uuid.uuid4().hex[:6].upper()}"
    db.add(BatteryCell(code=code, form_factor="21700", is_active=True))
    await db.flush()
    made = BatteryConfig(
        name=f"PRO-6S3P-21700-{code}-01",
        norm=1,
        cells_series=6,
        cells_parallel=3,
        form_factor="21700",
        cell_code=code,
        revision=1,
    )
    db.add(made)
    await db.flush()
    return made


async def _scan(db, battery, person, minute, stage="welded") -> BatteryUnit:
    n = (await db.execute(text("SELECT nextval('battery_unit_serial_seq')"))).scalar_one()
    pack = BatteryUnit(serial=mint_serial(n), battery_id=battery.id, current_stage="welded")
    db.add(pack)
    await db.flush()
    db.add(
        StageEvent(
            unit_id=pack.id,
            stage=stage,
            worker_id=person.id,
            scanned_at=at(minute),
            source="station",
        )
    )
    await db.flush()
    return pack


async def test_the_card_is_the_newest_work_scan_with_its_article(db, make_worker):
    welder = await make_worker("worker")
    older = await _card(db)
    newer = await _constructor_card(db)
    await _scan(db, older, welder, 0)
    pack = await _scan(db, newer, welder, 5)

    own = await self_production.own_production(db, welder, DAY)

    latest = own["latest"]
    assert latest["serial"] == pack.serial
    assert latest["stage"] == "welded"
    assert latest["battery"]["id"] == newer.id
    assert latest["battery"]["name"] == newer.name
    assert latest["battery"]["cell_code"] == newer.cell_code
    assert latest["battery"]["cells_series"] == 6
    assert latest["battery"]["cells_parallel"] == 3
    assert latest["battery"]["media"] == {"photo": None, "model3d": None, "model3d_thumb": None}


async def test_a_reprint_after_the_scan_does_not_replace_the_card(db, make_worker):
    welder = await make_worker("worker")
    battery = await _card(db)
    pack = await _scan(db, battery, welder, 0)
    await _scan(db, battery, welder, 7, stage="reprint")

    own = await self_production.own_production(db, welder, DAY)

    assert own["latest"]["serial"] == pack.serial


async def test_a_day_without_a_work_scan_has_no_card(db, make_worker):
    welder = await make_worker("worker")
    await _scan(db, await _card(db), welder, 0, stage="reprint")

    own = await self_production.own_production(db, welder, DAY)

    assert own["latest"] is None
