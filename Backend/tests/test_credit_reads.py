"""The net credit rule («КЯ-3», 25.10.2026) as every reader sees it, on real rows.

`tests/test_credit.py` proves the rule on hand-built histories. This file
proves that each reader is handed the rule and nothing else: the norm
(`norms_service.day_norms` — the percent, the over-norm walk, the premium),
the period figures (`productivity.people`), the board (`production_reads.dashboard`)
and the person's own phone (`self_production.own_production`) agree about the
owner's scenario, and the −1 lands on the day the defect was found.

The owner's scenario, on two fixed past Kyiv days: on day 1 P1 welds a pack
and S1 solders it; on day 2 the tester finds a welding defect in it, the pack
is reopened, P2 welds and solders pass 2. P1 nets zero over the two days,
P2 gets the weld and not the solder (pass 1 had one), S1 keeps his.
"""

import uuid
from datetime import date, datetime, timedelta

import pytest
from sqlalchemy import text

from core.serials import mint_serial
from core.timeutils import start_of_day_kyiv
from database.models import BatteryConfig, BatteryRoleBonus, BatteryUnit, Specialization, StageEvent
from services import norms_service, production_reads, productivity, self_production
from services.payments import payroll_settings

pytestmark = pytest.mark.db

DAY1 = date(2026, 9, 7)
DAY2 = DAY1 + timedelta(days=1)
WELDING = "Зварювання"


def at(minute: int, day: date) -> datetime:
    return start_of_day_kyiv(day) + timedelta(hours=8, minutes=minute)


@pytest.fixture
def make_card(db):
    async def _make(norm: int = 1, norm_weld: int | None = None) -> BatteryConfig:
        card = BatteryConfig(name=f"PRO-NET-{uuid.uuid4().hex[:8]}", norm=norm, norm_weld=norm_weld)
        db.add(card)
        await db.flush()
        return card

    return _make


@pytest.fixture
def make_unit(db):
    async def _make(card, stage: str = "welded") -> BatteryUnit:
        n = (await db.execute(text("SELECT nextval('battery_unit_serial_seq')"))).scalar_one()
        unit = BatteryUnit(serial=mint_serial(n), battery_id=card.id, current_stage=stage)
        db.add(unit)
        await db.flush()
        return unit

    return _make


@pytest.fixture
def scan(db):
    async def _scan(unit, stage: str, worker, when: datetime, pass_no: int = 1, **kw) -> StageEvent:
        event = StageEvent(
            unit_id=unit.id,
            stage=stage,
            pass_no=pass_no,
            worker_id=worker.id if worker is not None else None,
            specialization_code=worker.specialization if worker is not None else None,
            scanned_at=when,
            source=kw.pop("source", "station"),
            **kw,
        )
        db.add(event)
        await db.flush()
        return event

    return _scan


@pytest.fixture
async def owners_scenario(db, make_worker, make_card, make_unit, scan):
    """The pack, the four people and the five scans of the module docstring."""
    p1, p2, s1, tester = [await make_worker() for _ in range(4)]
    card = await make_card(norm=2, norm_weld=2)
    unit = await make_unit(card)
    await scan(unit, "welded", p1, at(0, DAY1))
    await scan(unit, "soldered", s1, at(10, DAY1))
    await scan(
        unit, "tested_defect", tester, at(0, DAY2), defect_reason="Обрив", defect_stage=WELDING
    )
    unit.rework_pass = 2
    await scan(unit, "welded", p2, at(30, DAY2), pass_no=2)
    await scan(unit, "soldered", p2, at(40, DAY2), pass_no=2)
    return {"p1": p1, "p2": p2, "s1": s1, "tester": tester, "card": card, "unit": unit}


def counts(norm_day: norms_service.NormDay) -> dict[str, int]:
    """task → the counted units across its articles."""
    return {
        task["task"]: sum(article["count"] for article in task["articles"])
        for task in norm_day["tasks"]
    }


async def test_the_norm_counts_the_owners_scenario_net(db, owners_scenario):
    s = owners_scenario
    people = [s["p1"].id, s["p2"].id, s["s1"].id, s["tester"].id]

    first = await norms_service.day_norms(db, DAY1, people)
    second = await norms_service.day_norms(db, DAY2, people)

    assert counts(first[s["p1"].id]) == {"welding": 1}
    assert counts(first[s["s1"].id]) == {"soldering": 1}
    # The −1 lands on the day the defect was found, not on the day of the weld.
    assert counts(second[s["p1"].id]) == {"welding": -1}
    # P2's pass-2 solder is a pass-through: pass 1 was soldered, and the defect
    # named welding — the solderer of pass 1 keeps his pack.
    assert counts(second[s["p2"].id]).get("welding") == 1
    assert counts(second[s["p2"].id]).get("soldering", 0) == 0
    assert counts(second[s["s1"].id]) == {}
    assert counts(second[s["tester"].id]) == {"testing": 1}


async def test_the_period_nets_the_maker_to_zero_and_credits_the_redoer(db, owners_scenario):
    s = owners_scenario

    rows = {row["worker_id"]: row for row in await productivity.people(db, DAY1, DAY2)}

    def packs(worker, stage: str) -> int | None:
        found = [r["packs"] for r in rows[worker.id]["stages"] if r["stage"] == stage]
        return found[0] if found else None

    assert packs(s["p1"], "welded") == 0
    assert packs(s["p2"], "welded") == 1
    assert packs(s["p2"], "soldered") in (None, 0)
    assert packs(s["s1"], "soldered") == 1


async def test_the_board_shows_the_scans_and_what_they_are_worth(db, owners_scenario):
    s = owners_scenario

    board = await production_reads.dashboard(db, DAY2)

    row = {person["worker_id"]: person for person in board["people"]}
    assert row[s["p2"].id]["counts"]["welded"] == 1
    assert row[s["p2"].id]["counts"]["soldered"] == 1
    assert row[s["p2"].id]["credit"]["welding"] == 1
    assert row[s["p2"].id]["credit"]["soldering"] == 0
    assert row[s["p2"].id]["credit"]["redos"] == 1
    # P1 scanned nothing on day 2 and is on the board for the pack found faulty.
    assert row[s["p1"].id]["credit"]["welding"] == -1
    assert row[s["p1"].id]["credit"]["debits"] == 1


async def test_the_phone_names_the_minus_one_and_the_plus_one(db, owners_scenario):
    s = owners_scenario

    maker = await self_production.own_production(db, s["p1"], DAY2)
    redoer = await self_production.own_production(db, s["p2"], DAY2)

    [debit] = maker["credit"]
    assert (debit["kind"], debit["delta"], debit["task"]) == ("debit", -1, "welding")
    assert debit["serial"] == s["unit"].serial
    assert datetime.fromisoformat(debit["at"]) == at(0, DAY2)
    assert datetime.fromisoformat(debit["made_at"]) == at(0, DAY1)
    [redo] = redoer["credit"]
    assert (redo["kind"], redo["delta"], redo["task"]) == ("redo", 1, "welding")


async def test_the_percent_and_the_premium_follow_the_net_count(
    db, make_worker, make_card, make_unit, scan
):
    """Three welds of a norm-1 card are 300 % and two premium units; one found faulty
    the same day leaves 200 % and one premium unit."""
    settings = await payroll_settings(db)
    settings.piece_bonus_enabled = False
    settings.piece_bonus_threshold = 105
    post = Specialization(
        code=f"post_{uuid.uuid4().hex[:8]}", label_uk="Посада для норми", display_order=900
    )
    db.add(post)
    await db.flush()
    welder = await make_worker(specialization=post.code)
    tester = await make_worker()
    card = await make_card(norm_weld=1)
    db.add(BatteryRoleBonus(battery_id=card.id, specialization_code=post.code, bonus_kopecks=500))
    units = [await make_unit(card) for _ in range(3)]
    for minute, unit in enumerate(units):
        await scan(unit, "welded", welder, at(minute, DAY1))

    [before] = (await norms_service.day_norms(db, DAY1, [welder.id]))[welder.id]["tasks"]
    await scan(
        units[0], "tested_defect", tester, at(30, DAY1), defect_reason="Обрив", defect_stage=WELDING
    )
    [after] = (await norms_service.day_norms(db, DAY1, [welder.id]))[welder.id]["tasks"]

    assert (before["percent"], before["over_norm_units"], before["bonus_kopecks"]) == (
        300.0,
        2,
        1000,
    )
    assert (after["percent"], after["over_norm_units"], after["bonus_kopecks"]) == (200.0, 1, 500)


async def test_a_defect_at_vtk_changes_nobodys_count(db, make_worker, make_card, make_unit, scan):
    welder, tester = await make_worker(), await make_worker()
    card = await make_card(norm_weld=2)
    unit = await make_unit(card)
    await scan(unit, "welded", welder, at(0, DAY1))
    await scan(
        unit, "tested_defect", tester, at(5, DAY1), defect_reason="Обрив", defect_stage="ВТК"
    )

    norms = await norms_service.day_norms(db, DAY1, [welder.id])

    assert counts(norms[welder.id]) == {"welding": 1}
