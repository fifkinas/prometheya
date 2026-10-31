"""
A test pack deleted for good by the programmer («КЯ-8», 25.10.2026).

The owner: the pilot's packs were tests, and the programmer -- only the
programmer -- deletes one completely, one at a time. What goes is the pack and
its scans; what stays is the tombstone (so «надруковано» keeps its number and
a later scan is told the number is gone), the refusals that named it, and the
journal line. The director meets the door's sentence; a mistyped confirm
deletes nothing.
"""

import uuid

import pytest
import pytest_asyncio
from sqlalchemy import func, select
from sqlalchemy import text as sa_text

import services.production_service as production
from api.routers.production import TEST_UNIT_DELETE_REFUSAL
from core.redis_client import redis_client
from core.serials import mint_serial
from core.timeutils import now_kyiv
from database.models import (
    AdminActionLog,
    BatteryConfig,
    BatteryUnit,
    ErasedLabel,
    ScanRefusal,
    StageEvent,
    StageEventCorrection,
    UnitCorrection,
    Workplace,
)
from services.ws_manager import manager

pytestmark = pytest.mark.db

API = "/api/v1/production"


@pytest.fixture(autouse=True)
def quiet_topics(monkeypatch):
    async def swallow(topic: str, reason: str) -> None:
        return None

    monkeypatch.setattr(manager, "notify_topic", swallow)


@pytest_asyncio.fixture(autouse=True)
async def fresh_bucket():
    """The delete's ten an hour, per test: the suite shares one Redis."""

    async def wipe() -> None:
        async for key in redis_client.scan_iter("rl:test_unit_delete*"):
            await redis_client.delete(key)

    await wipe()
    yield
    await wipe()


async def make_pack(db, *, stage: str, events: list[str]) -> tuple[BatteryUnit, Workplace]:
    battery = BatteryConfig(name=f"PRO-TD-{uuid.uuid4().hex[:8]}", norm=1)
    table = Workplace(code=f"t_{uuid.uuid4().hex[:10]}", station_kind="welding", label_uk="Стіл Т")
    db.add_all([battery, table])
    await db.flush()
    n = (await db.execute(sa_text("SELECT nextval('battery_unit_serial_seq')"))).scalar_one()
    unit = BatteryUnit(
        serial=mint_serial(int(n)),
        battery_id=battery.id,
        current_stage=stage,
        rework_pass=1,
        created_at=now_kyiv(),
    )
    db.add(unit)
    await db.flush()
    for event_stage in events:
        db.add(
            StageEvent(
                unit_id=unit.id,
                stage=event_stage,
                pass_no=1,
                workplace_id=table.id,
                scanned_at=now_kyiv(),
                source="station",
            )
        )
    await db.flush()
    return unit, table


def delete(client, serial: str, confirm: str, headers: dict):
    return client.request(
        "DELETE", f"{API}/units/{serial}", json={"confirm_serial": confirm}, headers=headers
    )


async def test_the_director_meets_the_doors_sentence_and_nothing_goes(
    client, db, make_worker, auth_cookie
):
    director = await make_worker(role="super_admin", tg_chat_id="6420101")
    unit, _ = await make_pack(db, stage="welded", events=["assembled", "welded"])
    await db.commit()

    unit_id = unit.id
    resp = await delete(client, unit.serial, unit.serial, auth_cookie(director))

    assert resp.status_code == 403
    assert resp.json()["detail"] == TEST_UNIT_DELETE_REFUSAL
    db.expire_all()
    assert await db.get(BatteryUnit, unit_id) is not None


async def test_a_confirm_that_does_not_match_deletes_nothing(client, db, make_worker, auth_cookie):
    programmer = await make_worker(role="programmer")
    unit, _ = await make_pack(db, stage="assembled", events=["assembled"])
    await db.commit()

    unit_id, serial = unit.id, unit.serial
    wrong = serial[:-1] + ("1" if serial[-1] == "0" else "0")
    resp = await delete(client, serial, wrong, auth_cookie(programmer))

    assert resp.status_code == 422
    assert resp.json()["detail"] == production.TEST_UNIT_CONFIRM_MISMATCH
    db.expire_all()
    assert await db.get(BatteryUnit, unit_id) is not None


async def test_the_programmer_deletes_the_pack_its_events_and_leaves_the_tombstone(
    client, db, make_worker, auth_cookie
):
    programmer = await make_worker(role="programmer", full_name="Стас Програміст")
    unit, table = await make_pack(
        db, stage="soldered", events=["assembled", "welded", "soldered", "reprint"]
    )
    db.add(
        ScanRefusal(
            workplace_id=table.id,
            workplace_code=table.code,
            unit_id=unit.id,
            serial=unit.serial,
            route="scan",
            reason="duplicate",
            detail="Речення станції",
        )
    )
    await db.commit()
    unit_id, serial, battery_id, printed_at = (
        unit.id,
        unit.serial,
        unit.battery_id,
        unit.created_at,
    )

    resp = await delete(client, serial, f" {serial} ", auth_cookie(programmer))

    assert resp.status_code == 200, resp.text
    assert resp.json()["data"]["events"] == 4
    db.expire_all()
    assert await db.get(BatteryUnit, unit_id) is None
    left = await db.execute(
        select(func.count()).select_from(StageEvent).where(StageEvent.unit_id == unit_id)
    )
    assert left.scalar_one() == 0
    tomb = (await db.execute(select(ErasedLabel).where(ErasedLabel.serial == serial))).scalar_one()
    assert tomb.battery_id == battery_id and tomb.printed_at == printed_at
    assert tomb.discarded_at == tomb.erased_at
    assert tomb.discarded_by_name == tomb.erased_by_name == "Стас Програміст"
    assert tomb.reprints == 1
    # The refusal stays in the report; only its link to the pack is gone.
    refusal = (
        await db.execute(select(ScanRefusal).where(ScanRefusal.serial == serial))
    ).scalar_one()
    assert refusal.unit_id is None
    line = (
        await db.execute(
            select(AdminActionLog.description).where(
                AdminActionLog.description.like(f"Видалено тестовий виріб {serial}%")
            )
        )
    ).scalar_one()
    # «КЯ-10»: the line names who deleted it, never «за словом власника».
    assert "етап «Спаяно», подій 4; видалив(ла): Стас Програміст" in line
    assert "власника" not in line


async def test_the_timeline_answers_the_tombstone_and_a_second_delete_the_erased_sentence(
    client, db, make_worker, auth_cookie
):
    programmer = await make_worker(role="programmer")
    unit, _ = await make_pack(db, stage="printed", events=[])
    await db.commit()
    serial = unit.serial

    first = await delete(client, serial, serial, auth_cookie(programmer))
    timeline = await client.get(f"{API}/units/{serial}/timeline", headers=auth_cookie(programmer))
    second = await delete(client, serial, serial, auth_cookie(programmer))

    assert first.status_code == 200, first.text
    data = timeline.json()["data"]
    assert data["unit"] is None and data["erased"]["serial"] == serial
    assert data["erased"]["deleted_whole"] is True
    assert data["refusals"] == []
    assert second.status_code == 409
    assert second.json()["detail"].startswith(f"Етикетку {serial} стерто назавжди")


# --------------------------------------------------------------------------
# «КЯ-8b»: the delete takes the pack's corrections with it
# --------------------------------------------------------------------------


async def test_a_pack_with_two_corrections_deletes_and_the_journal_names_them(
    client, db, make_worker, auth_cookie
):
    programmer = await make_worker(role="programmer", full_name="Стас Програміст")
    senior = await make_worker(full_name="Старший Іван")
    welder = await make_worker(full_name="Зварник Петро")
    unit, _ = await make_pack(db, stage="welded", events=["assembled", "welded"])
    events = (
        (await db.execute(select(StageEvent).where(StageEvent.unit_id == unit.id))).scalars().all()
    )
    for event, by in zip(events, (senior, programmer), strict=True):
        db.add(
            StageEventCorrection(
                event_id=event.id,
                from_worker_name=None,
                to_worker_id=welder.id,
                to_worker_name=welder.full_name,
                reason="Зварював він, а не стіл",
                corrected_by_id=by.id,
                corrected_by_name=by.full_name,
            )
        )
    await db.commit()
    unit_id, serial = unit.id, unit.serial
    event_ids = [event.id for event in events]

    resp = await delete(client, serial, serial, auth_cookie(programmer))

    assert resp.status_code == 200, resp.text
    assert resp.json()["data"]["corrections"] == 2
    db.expire_all()
    assert await db.get(BatteryUnit, unit_id) is None
    left = await db.execute(
        select(func.count())
        .select_from(StageEventCorrection)
        .where(StageEventCorrection.event_id.in_(event_ids))
    )
    assert left.scalar_one() == 0
    assert (
        await db.execute(select(ErasedLabel).where(ErasedLabel.serial == serial))
    ).scalar_one() is not None
    line = (
        await db.execute(
            select(AdminActionLog.description).where(
                AdminActionLog.description.like(f"Видалено тестовий виріб {serial}%")
            )
        )
    ).scalar_one()
    assert "подій 2, виправлень: 2 (Старший Іван, Стас Програміст); видалив(ла)" in line


async def test_a_pack_without_corrections_keeps_its_journal_line(
    client, db, make_worker, auth_cookie
):
    programmer = await make_worker(role="programmer", full_name="Стас Програміст")
    unit, _ = await make_pack(db, stage="assembled", events=["assembled"])
    await db.commit()
    serial = unit.serial

    resp = await delete(client, serial, serial, auth_cookie(programmer))

    assert resp.status_code == 200, resp.text
    assert resp.json()["data"]["corrections"] == 0
    line = (
        await db.execute(
            select(AdminActionLog.description).where(
                AdminActionLog.description.like(f"Видалено тестовий виріб {serial}%")
            )
        )
    ).scalar_one()
    assert "подій 1; видалив(ла): Стас Програміст" in line
    assert "виправлень" not in line


async def test_a_pack_whose_article_was_changed_deletes_and_the_line_names_both_counts(
    client, db, make_worker, auth_cookie
):
    """«КЯ-14»: `unit_corrections` is a second RESTRICT child of the pack.

    Without its rows going in the same transaction, the delete would answer
    409 on any test pack whose article was ever changed by hand.
    """
    programmer = await make_worker(role="programmer", full_name="Стас Програміст")
    by = await make_worker(role="super_admin", full_name="Директор Петро", tg_chat_id="6420199")
    unit, _ = await make_pack(db, stage="welded", events=["assembled", "welded"])
    event = (
        await db.execute(select(StageEvent).where(StageEvent.unit_id == unit.id).limit(1))
    ).scalar_one()
    db.add(
        StageEventCorrection(
            event_id=event.id,
            from_worker_name=None,
            to_worker_name=by.full_name,
            reason="Зварював він, а не стіл",
            corrected_by_id=by.id,
            corrected_by_name=by.full_name,
        )
    )
    db.add(
        UnitCorrection(
            unit_id=unit.id,
            from_battery_name="PRO-3S6P",
            to_battery_name="PRO-6S3P",
            reason="Працівник обрав не той виріб",
            corrected_at=now_kyiv(),
            corrected_by_id=by.id,
            corrected_by_name=by.full_name,
        )
    )
    await db.commit()
    unit_id, serial = unit.id, unit.serial

    resp = await delete(client, serial, serial, auth_cookie(programmer))

    assert resp.status_code == 200, resp.text
    assert resp.json()["data"]["corrections"] == 1
    assert resp.json()["data"]["article_changes"] == 1
    db.expire_all()
    assert await db.get(BatteryUnit, unit_id) is None
    left = await db.execute(
        select(func.count()).select_from(UnitCorrection).where(UnitCorrection.unit_id == unit_id)
    )
    assert left.scalar_one() == 0
    line = (
        await db.execute(
            select(AdminActionLog.description).where(
                AdminActionLog.description.like(f"Видалено тестовий виріб {serial}%")
            )
        )
    ).scalar_one()
    assert "виправлень: 1 (Директор Петро), виправлень артикула: 1; видалив(ла)" in line
