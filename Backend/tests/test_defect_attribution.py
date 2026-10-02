"""Whose defect it is («П-5», owner 26.09.2026).

The tester finds a defect and names the stage it came from; the pack's own
scan of that stage names the person who made it. Welding and soldering match
the defect's own pass — a reworked pack was welded again, by whoever welded it
the second time. Assembly matches the latest assembly at or before it, because
a rework never re-assembles a pack. «ВТК» and no stage name nobody.
"""

import uuid
from datetime import datetime, timedelta

import pytest
from sqlalchemy import text

from core.defects import QC_STAGE, producer_stage
from core.serials import mint_serial
from core.timeutils import start_of_day_kyiv, today_kyiv
from database.models import BatteryConfig, BatteryUnit, StageEvent, TaskType
from services import production_reads, self_production
from services.norms_service import day_bounds

pytestmark = pytest.mark.db

BASE = "/api/v1/production"


def noon() -> datetime:
    """Today's noon in Kyiv — the anchor every fixture time is counted back from.

    Counting back from the wall clock put «30 minutes ago» into yesterday for a
    run between midnight and 05:00 Kyiv (CI at 00:11 on 03.10.2026), and the
    day-bounded reads then found nothing. The reads under test filter by the
    day, never against the clock, so a time later than now is harmless.
    """
    return start_of_day_kyiv() + timedelta(hours=12)


@pytest.fixture
def card(db):
    async def _make() -> BatteryConfig:
        made = BatteryConfig(name=f"PRO-MADE-{uuid.uuid4().hex[:8]}", norm=1)
        db.add(made)
        await db.flush()
        return made

    return _make


@pytest.fixture
def unit(db):
    async def _make(battery, stage: str = "defect", rework_pass: int = 1, **kw) -> BatteryUnit:
        n = (await db.execute(text("SELECT nextval('battery_unit_serial_seq')"))).scalar_one()
        made = BatteryUnit(
            serial=mint_serial(n),
            battery_id=battery.id,
            current_stage=stage,
            rework_pass=rework_pass,
            created_at=noon() - timedelta(hours=6),
            **kw,
        )
        db.add(made)
        await db.flush()
        return made

    return _make


@pytest.fixture
def scan(db):
    async def _make(pack, stage, person=None, minutes_ago=60, pass_no=1, **kw) -> StageEvent:
        event = StageEvent(
            unit_id=pack.id,
            stage=stage,
            pass_no=pass_no,
            worker_id=person.id if person is not None else None,
            scanned_at=noon() - timedelta(minutes=minutes_ago),
            source=kw.pop("source", "station"),
            **kw,
        )
        db.add(event)
        await db.flush()
        return event

    return _make


def window():
    return day_bounds(today_kyiv())


def test_the_stage_names_the_scan_whose_person_made_it():
    assert producer_stage(TaskType.WELDING.value) == "welded"
    assert producer_stage(TaskType.SOLDERING.value) == "soldered"
    assert producer_stage(TaskType.ASSEMBLY.value) == "assembled"
    assert producer_stage(QC_STAGE) is None
    assert producer_stage(None) is None


async def test_a_weld_defect_is_the_welders(db, make_worker, card, unit, scan):
    welder, tester = await make_worker("worker"), await make_worker("worker")
    pack = await unit(await card(), defect_stage=TaskType.WELDING.value)
    await scan(pack, "assembled", minutes_ago=200)
    await scan(pack, "welded", welder, minutes_ago=150)
    await scan(
        pack,
        "tested_defect",
        tester,
        minutes_ago=30,
        defect_reason="Непровар",
        defect_stage=TaskType.WELDING.value,
    )

    [defect] = [
        d for d in await production_reads.defects_made(db, *window()) if d["serial"] == pack.serial
    ]

    assert defect["made_by_id"] == welder.id
    assert defect["made_by_name"] == welder.full_name
    assert defect["found_by_name"] == tester.full_name
    assert defect["made_stage"] == "welded"


async def test_a_second_pass_weld_defect_is_the_second_welders(db, make_worker, card, unit, scan):
    first, second = await make_worker("worker"), await make_worker("worker")
    pack = await unit(await card(), rework_pass=2, defect_stage=TaskType.WELDING.value)
    await scan(pack, "welded", first, minutes_ago=300, pass_no=1)
    await scan(pack, "tested_defect", None, minutes_ago=250, pass_no=1, defect_stage=QC_STAGE)
    await scan(pack, "welded", second, minutes_ago=100, pass_no=2)
    await scan(
        pack, "tested_defect", None, minutes_ago=20, pass_no=2, defect_stage=TaskType.WELDING.value
    )

    made = [
        d for d in await production_reads.defects_made(db, *window()) if d["serial"] == pack.serial
    ]

    assert [d["made_by_id"] for d in made] == [None, second.id]


async def test_an_assembly_defect_after_a_rework_is_the_first_assemblers(
    db, make_worker, card, unit, scan
):
    assembler = await make_worker("worker")
    pack = await unit(await card(), rework_pass=2, defect_stage=TaskType.ASSEMBLY.value)
    await scan(pack, "assembled", assembler, minutes_ago=300, pass_no=1)
    await scan(
        pack, "tested_defect", None, minutes_ago=10, pass_no=2, defect_stage=TaskType.ASSEMBLY.value
    )

    [defect] = [
        d for d in await production_reads.defects_made(db, *window()) if d["serial"] == pack.serial
    ]

    assert defect["made_by_id"] == assembler.id


async def test_the_board_charges_the_maker_and_calls_the_testers_work_checked(
    client, make_worker, auth_cookie, card, unit, scan
):
    welder, tester = await make_worker("worker"), await make_worker("worker")
    pack = await unit(await card(), defect_stage=TaskType.WELDING.value)
    # The welder scanned yesterday: the defect found today still puts them on
    # today's board, because it is theirs to see.
    await scan(pack, "welded", welder, minutes_ago=60 * 30)
    await scan(pack, "tested_defect", tester, minutes_ago=15, defect_stage=TaskType.WELDING.value)
    unknown = await unit(await card(), defect_stage=QC_STAGE)
    await scan(unknown, "tested_defect", tester, minutes_ago=10, defect_stage=QC_STAGE)

    resp = await client.get(
        f"{BASE}/dashboard", headers=auth_cookie(await make_worker(role="sub_admin"))
    )

    data = resp.json()["data"]
    rows = {row["worker_id"]: row for row in data["people"]}
    assert rows[welder.id]["defects_made"] == 1
    assert rows[tester.id]["defects_made"] == 0
    assert rows[tester.id]["counts"]["tested_defect"] == 2
    assert data["defects_unattributed"] >= 1


async def test_a_desk_defect_names_the_maker_and_the_foreman_as_finder(
    db, make_worker, card, unit, scan
):
    solderer, foreman = await make_worker("worker"), await make_worker("sub_admin")
    pack = await unit(await card(), defect_stage=TaskType.SOLDERING.value)
    await scan(pack, "soldered", solderer, minutes_ago=90)
    await scan(
        pack,
        "tested_defect",
        foreman,
        minutes_ago=5,
        source="manual",
        defect_stage=TaskType.SOLDERING.value,
    )

    [defect] = [
        d for d in await production_reads.defects_made(db, *window()) if d["serial"] == pack.serial
    ]

    assert defect["made_by_id"] == solderer.id
    assert defect["found_by_name"] == foreman.full_name


async def test_the_cabinet_lists_the_persons_own_defects_not_the_ones_they_found(
    db, make_worker, card, unit, scan
):
    welder, tester = await make_worker("worker"), await make_worker("worker")
    pack = await unit(await card(), defect_stage=TaskType.WELDING.value)
    await scan(pack, "welded", welder, minutes_ago=120)
    await scan(
        pack,
        "tested_defect",
        tester,
        minutes_ago=15,
        defect_reason="Непровар",
        defect_stage=TaskType.WELDING.value,
    )

    own = await self_production.own_production(db, welder, today_kyiv())
    found = await self_production.own_production(db, tester, today_kyiv())

    assert [d["serial"] for d in own["defects_made"]] == [pack.serial]
    assert own["defects_made"][0]["found_by_name"] == tester.full_name
    assert own["defects_made"][0]["defect_reason"] == "Непровар"
    assert found["defects_made"] == []


async def test_the_shelf_names_who_made_the_defect(
    client, make_worker, auth_cookie, card, unit, scan
):
    solderer = await make_worker("worker")
    pack = await unit(
        await card(), defect_reason="Погана пайка", defect_stage=TaskType.SOLDERING.value
    )
    await scan(pack, "soldered", solderer, minutes_ago=90)
    await scan(pack, "tested_defect", None, minutes_ago=5, defect_stage=TaskType.SOLDERING.value)

    resp = await client.get(
        f"{BASE}/dashboard", headers=auth_cookie(await make_worker(role="sub_admin"))
    )

    [row] = [u for u in resp.json()["data"]["defect_shelf"] if u["serial"] == pack.serial]
    assert row["made_by_name"] == solderer.full_name
    assert row["made_stage"] == "soldered"
