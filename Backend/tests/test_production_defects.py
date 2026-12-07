"""
The testing table's verdict and the defect shelf («З-4»).

A failed test and a defect marked from the panel are the same fact (a
`tested_defect` event); re-testing a defect pack is free; re-entry at welding
needs `/rework`, which is what makes a genuine second weld legal and a second
beep illegal; `/scrap` keeps the shelf finite and keeps why the pack failed.
"""

import uuid

import pytest
from sqlalchemy import select
from sqlalchemy import text as sa_text

import services.production_service as production
from core.defects import QC_STAGE
from core.errors import ConflictError, ValidationError
from core.serials import mint_serial
from core.timeutils import now_kyiv
from database.models import (
    AdminActionLog,
    BatteryConfig,
    BatteryUnit,
    DefectReason,
    StageEvent,
    TaskType,
    Workplace,
)
from services.ws_manager import manager

pytestmark = pytest.mark.db

IN_DEFECT = "Виріб у браку. Бригадир відкриває його на повторний прохід."
SCRAPPED = "Виріб списаний — сканування не зараховується."


@pytest.fixture(autouse=True)
def quiet_topics(monkeypatch):
    async def swallow(topic: str, reason: str) -> None:
        return None

    monkeypatch.setattr(manager, "notify_topic", swallow)


async def make_workplace(db, kind: str | None) -> Workplace:
    workplace = Workplace(
        code=f"d_{uuid.uuid4().hex[:10]}", station_kind=kind, label_uk=f"Стіл {kind}"
    )
    db.add(workplace)
    await db.flush()
    return workplace


async def make_battery(db) -> BatteryConfig:
    battery = BatteryConfig(name=f"PRO-DEF-{uuid.uuid4().hex[:8]}", norm=1)
    db.add(battery)
    await db.flush()
    return battery


async def make_unit(db, stage: str = "soldered", rework_pass: int = 1, **fields) -> BatteryUnit:
    battery = await make_battery(db)
    n = (await db.execute(sa_text("SELECT nextval('battery_unit_serial_seq')"))).scalar_one()
    unit = BatteryUnit(
        serial=mint_serial(int(n)),
        battery_id=battery.id,
        current_stage=stage,
        rework_pass=rework_pass,
        created_at=now_kyiv(),
        **fields,
    )
    db.add(unit)
    await db.flush()
    return unit


async def make_reason(db, *, retired: bool = False) -> DefectReason:
    reason = DefectReason(code=f"Тест-причина {uuid.uuid4().hex[:6]}", is_retired=retired)
    db.add(reason)
    await db.flush()
    return reason


async def events_of(db, unit: BatteryUnit) -> list[StageEvent]:
    return list(
        (
            await db.execute(
                select(StageEvent).where(StageEvent.unit_id == unit.id).order_by(StageEvent.id)
            )
        )
        .scalars()
        .all()
    )


async def journal_lines(db, serial: str) -> list[AdminActionLog]:
    return list(
        (
            await db.execute(
                select(AdminActionLog)
                .where(
                    AdminActionLog.action_type == "Виробництво",
                    AdminActionLog.description.contains(serial),
                )
                .order_by(AdminActionLog.id)
            )
        )
        .scalars()
        .all()
    )


# --------------------------------------------------------------------------
# The verdict
# --------------------------------------------------------------------------


async def test_an_ok_verdict_makes_a_soldered_pack_ready(db, make_worker):
    inspector = await make_worker("worker")
    table = await make_workplace(db, "testing")
    await production.bind_worker(db, inspector, table.code)
    unit = await make_unit(db)

    result = await production.record_test_result(db, unit.serial, table.code, "ok")

    assert result["unit"]["current_stage"] == "ready"
    assert result["event"]["stage"] == "tested_ok"
    assert result["event"]["worker_id"] == inspector.id
    assert result["event"]["defect_reason"] is None


async def test_a_defect_verdict_writes_the_reason_and_defaults_the_stage_to_qc(db):
    table = await make_workplace(db, "testing")
    unit = await make_unit(db)
    reason = await make_reason(db)

    result = await production.record_test_result(
        db, unit.serial, table.code, "defect", defect_reason=f"  {reason.code.upper()} "
    )

    assert result["unit"]["current_stage"] == "defect"
    # The dictionary's own spelling, not whatever the station typed.
    assert result["unit"]["defect_reason"] == reason.code
    assert result["unit"]["defect_stage"] == QC_STAGE
    assert result["event"]["stage"] == "tested_defect"
    assert result["event"]["defect_reason"] == reason.code
    assert result["event"]["defect_stage"] == QC_STAGE


async def test_a_defect_verdict_may_name_no_reason_and_a_production_stage(db):
    table = await make_workplace(db, "testing")
    unit = await make_unit(db)

    result = await production.record_test_result(
        db, unit.serial, table.code, "defect", defect_stage=TaskType.WELDING.value
    )

    assert result["unit"]["defect_reason"] is None
    assert result["unit"]["defect_stage"] == TaskType.WELDING.value


async def test_a_retest_of_a_defect_pack_is_free_and_an_ok_clears_its_fields(db):
    table = await make_workplace(db, "testing")
    unit = await make_unit(db)
    reason = await make_reason(db)

    await production.record_test_result(
        db, unit.serial, table.code, "defect", defect_reason=reason.code
    )
    await production.record_test_result(
        db, unit.serial, table.code, "defect", defect_reason=reason.code
    )
    result = await production.record_test_result(db, unit.serial, table.code, "ok")

    assert result["unit"]["current_stage"] == "ready"
    assert result["unit"]["defect_reason"] is None
    assert result["unit"]["defect_stage"] is None
    assert [e.stage for e in await events_of(db, unit)] == [
        "tested_defect",
        "tested_defect",
        "tested_ok",
    ]


async def test_a_wrong_ok_is_undone_by_a_defect_at_the_same_table(db):
    # «СК-15»: the scan at «ВТК» records «Готово» at once, so a pack let through
    # by mistake is put right by «Брак», then the same pack, at the same table.
    table = await make_workplace(db, "testing")
    unit = await make_unit(db)

    first = await production.record_test_result(db, unit.serial, table.code, "ok")
    undone = await production.record_test_result(db, unit.serial, table.code, "defect")

    assert first["unit"]["current_stage"] == "ready"
    assert undone["unit"]["current_stage"] == "defect"
    assert undone["unit"]["defect_stage"] == QC_STAGE
    assert [e.stage for e in await events_of(db, unit)] == ["tested_ok", "tested_defect"]


async def test_the_verdict_on_a_pack_not_yet_soldered_is_refused_and_records_nothing(db):
    # «СК-15»: the scan is the verdict now, and the chain rule still holds.
    table = await make_workplace(db, "testing")
    unit = await make_unit(db, stage="welded")

    with pytest.raises(ConflictError) as refused:
        await production.record_test_result(db, unit.serial, table.code, "ok")

    assert refused.value.detail == production.NOT_SOLDERED
    assert await events_of(db, unit) == []


async def test_a_reason_outside_the_dictionary_or_retired_is_refused(db):
    table = await make_workplace(db, "testing")
    unit = await make_unit(db)
    retired = await make_reason(db, retired=True)

    for name in ("Такої причини немає", retired.code):
        with pytest.raises(ValidationError) as refused:
            await production.record_test_result(
                db, unit.serial, table.code, "defect", defect_reason=name
            )
        assert refused.value.detail == (
            f"Причини браку «{name}» немає в довіднику. Виберіть причину зі списку."
        )


async def test_a_stage_outside_the_list_is_refused(db):
    table = await make_workplace(db, "testing")
    unit = await make_unit(db)

    with pytest.raises(ValidationError) as refused:
        await production.record_test_result(
            db, unit.serial, table.code, "defect", defect_stage="Фарбування"
        )

    assert (
        refused.value.detail == "Етапу браку «Фарбування» немає в списку. Виберіть етап зі списку."
    )


async def test_a_verdict_is_given_only_at_the_testing_table(db):
    welding = await make_workplace(db, "welding")
    assembly = await make_workplace(db, "assembly")
    unit = await make_unit(db)

    with pytest.raises(ConflictError) as at_welding:
        await production.record_test_result(db, unit.serial, welding.code, "ok")
    assert at_welding.value.detail == (
        f"Результат перевірки ставлять лише на столі ВТК — це стіл «{welding.label_uk}»."
    )

    # Assembly answers the same sentence as welding since «П-1» (20.09.2026):
    # it records a stage now, so a verdict there is the wrong bench rather than
    # a bench that scans nothing. Until then it read «не сканують етапи».
    with pytest.raises(ConflictError) as at_assembly:
        await production.record_test_result(db, unit.serial, assembly.code, "ok")
    assert at_assembly.value.detail == (
        f"Результат перевірки ставлять лише на столі ВТК — це стіл «{assembly.label_uk}»."
    )


# --------------------------------------------------------------------------
# Rework and scrap
# --------------------------------------------------------------------------


async def test_rework_makes_a_second_weld_legal_and_a_second_beep_still_is_not(db, make_worker):
    lead = await make_worker("shift_lead")
    welding = await make_workplace(db, "welding")
    unit = await make_unit(db, stage="assembled")

    await production.record_scan(db, unit.serial, welding.code)
    unit.current_stage = "defect"
    await db.flush()

    with pytest.raises(ConflictError) as before_rework:
        await production.record_scan(db, unit.serial, welding.code)
    assert before_rework.value.detail == IN_DEFECT

    view = await production.rework_unit(db, unit.serial, lead)
    assert view["current_stage"] == "assembled"
    assert view["rework_pass"] == 2

    second = await production.record_scan(db, unit.serial, welding.code)
    assert second["event"]["pass_no"] == 2

    with pytest.raises(ConflictError) as beep:
        await production.record_scan(db, unit.serial, welding.code)
    assert beep.value.detail.startswith("Цей номер уже відсканований на цьому етапі о ")

    assert [(e.stage, e.pass_no) for e in await events_of(db, unit)] == [
        ("welded", 1),
        ("welded", 2),
    ]


async def test_rework_clears_the_defect_and_writes_the_journal(db, make_worker):
    lead = await make_worker("shift_lead")
    reason = await make_reason(db)
    unit = await make_unit(db, stage="defect", defect_reason=reason.code, defect_stage=QC_STAGE)

    view = await production.rework_unit(db, unit.serial, lead)

    assert view["defect_reason"] is None
    assert view["defect_stage"] is None
    [line] = await journal_lines(db, unit.serial)
    assert line.admin_name == lead.full_name
    assert "прохід 2" in line.description


@pytest.mark.parametrize("stage", ["assembled", "welded", "soldered", "ready", "scrapped"])
async def test_only_a_defect_pack_is_reworked_or_scrapped(db, make_worker, stage):
    lead = await make_worker("shift_lead")
    unit = await make_unit(db, stage=stage)

    with pytest.raises(ConflictError) as rework:
        await production.rework_unit(db, unit.serial, lead)
    assert rework.value.detail == "На повторний прохід відкривають лише виріб у браку."

    with pytest.raises(ConflictError) as scrap:
        await production.scrap_unit(db, unit.serial, lead)
    assert scrap.value.detail == "Списати можна лише виріб у браку."


async def test_the_ninth_pass_is_the_last_and_the_check_says_so(
    client, db, make_worker, auth_cookie
):
    lead = await make_worker("shift_lead")
    unit = await make_unit(db, stage="defect", rework_pass=9)

    resp = await client.post(
        f"/api/v1/production/units/{unit.serial}/rework", headers=auth_cookie(lead)
    )

    assert resp.status_code == 422
    assert resp.json()["detail"] == "Виріб можна відправити на переробку не більше восьми разів"


async def test_scrap_keeps_why_the_pack_failed(db, make_worker):
    lead = await make_worker("shift_lead")
    reason = await make_reason(db)
    unit = await make_unit(db, stage="defect", defect_reason=reason.code, defect_stage=QC_STAGE)

    view = await production.scrap_unit(db, unit.serial, lead)

    assert view["current_stage"] == "scrapped"
    assert view["defect_reason"] == reason.code
    assert view["defect_stage"] == QC_STAGE
    [line] = await journal_lines(db, unit.serial)
    assert line.description.startswith("Списано: виріб")


# --------------------------------------------------------------------------
# A defect marked from the panel
# --------------------------------------------------------------------------


@pytest.mark.parametrize("stage", ["assembled", "welded", "soldered", "ready", "defect"])
async def test_a_manual_defect_is_a_failed_test_from_any_stage(db, make_worker, stage):
    lead = await make_worker("shift_lead", specialization="shift_lead")
    reason = await make_reason(db)
    unit = await make_unit(db, stage=stage)

    view = await production.mark_defect(
        db, unit.serial, reason.code, TaskType.SOLDERING.value, lead
    )

    assert view["current_stage"] == "defect"
    assert view["defect_reason"] == reason.code
    [event] = await events_of(db, unit)
    assert event.stage == "tested_defect"
    assert event.source == "manual"
    assert event.workplace_id is None
    # Who found it: the shelf names them, and the unattributed tile stays honest.
    assert event.worker_id == lead.id
    assert len(await journal_lines(db, unit.serial)) == 1


async def test_a_scrapped_pack_cannot_be_marked_defective_again(db, make_worker):
    lead = await make_worker("shift_lead")
    unit = await make_unit(db, stage="scrapped")

    with pytest.raises(ConflictError) as refused:
        await production.mark_defect(db, unit.serial, None, None, lead)

    assert refused.value.detail == SCRAPPED


# «Старший» left this list on 25.10.2026 («КЯ-4»): the three acts moved to
# CORRECT_PRODUCTION, which his bundle holds — his own door test is in
# `test_production_corrections.py`.
@pytest.mark.parametrize("role", ["worker", "hr"])
async def test_the_defect_shelf_is_closed_to_a_line_worker_and_hr(
    client, db, make_worker, auth_cookie, role
):
    person = await make_worker(role)
    unit = await make_unit(db, stage="defect")

    for action in ("defect", "rework", "scrap"):
        resp = await client.post(
            f"/api/v1/production/units/{unit.serial}/{action}",
            json={} if action == "defect" else None,
            headers=auth_cookie(person),
        )
        assert resp.status_code == 403, (action, resp.text)


async def test_the_shift_lead_reaches_the_defect_shelf(client, db, make_worker, auth_cookie):
    lead = await make_worker("shift_lead")
    unit = await make_unit(db, stage="soldered")

    resp = await client.post(
        f"/api/v1/production/units/{unit.serial}/defect",
        json={"defect_reason": None, "defect_stage": QC_STAGE},
        headers=auth_cookie(lead),
    )

    assert resp.status_code == 200, resp.text
    assert resp.json()["data"]["current_stage"] == "defect"
