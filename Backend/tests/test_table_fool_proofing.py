"""
Fool-proofing around a table («О-9», 19.09.2026).

Five traps the pilot day would have walked into, each closed by one rule:
archiving somebody leaves their table held by a person the plant has parted
with; a table switched off while somebody stands at it answers every scan with
a refusal he cannot repair; the wall's print button credits whoever holds the
table at the moment it is pressed rather than whoever the screen drew; and a
server that was off all night comes up with yesterday's floor still bound.

The printer is a recorder, as in test_production_units.py: what a label looks
like is test_unit_label.py's subject. The retired table's sticker is the fifth
rule and lives with the rest of the card, in test_workplace_sticker.py.
"""

import uuid
from datetime import timedelta

import pytest
from sqlalchemy import select

import services.production_service as production
from core.errors import ConflictError
from core.timeutils import now_kyiv, start_of_day_kyiv
from database.models import BatteryConfig, BatteryUnit, WorkerSession, Workplace
from database.models import WorkplaceBinding as Binding
from services import unit_labels
from services.admin_archive import archive
from services.station_pin import STATION_SESSION_LABEL
from services.unit_labels import LabelRun
from services.ws_manager import manager

pytestmark = pytest.mark.db

PRINTER_LABEL = "Принтер столу «Складання 1»"


@pytest.fixture(autouse=True)
def quiet_topics(monkeypatch):
    async def swallow(topic: str, reason: str) -> None:
        return None

    monkeypatch.setattr(manager, "notify_topic", swallow)


@pytest.fixture
def printer(monkeypatch) -> list[list[str]]:
    """The serials of every run that would have reached paper, in order."""
    runs: list[list[str]] = []

    async def queue(db, serials, battery, made_on, printer=None):
        runs.append(list(serials))
        return LabelRun("st_asm", PRINTER_LABEL, None, [], None)

    monkeypatch.setattr(unit_labels, "queue_unit_labels", queue)
    return runs


async def make_workplace(db, kind: str | None = "assembly", *, active: bool = True) -> Workplace:
    workplace = Workplace(
        code=f"o9_{uuid.uuid4().hex[:9]}",
        station_kind=kind,
        label_uk=f"Стіл {uuid.uuid4().hex[:4]}",
        is_active=active,
    )
    db.add(workplace)
    await db.flush()
    return workplace


async def make_battery(db) -> BatteryConfig:
    battery = BatteryConfig(name=f"PRO-O9-{uuid.uuid4().hex[:8]}", norm=1, is_active=True)
    db.add(battery)
    await db.flush()
    return battery


async def binding_of(db, worker_id: int) -> Binding:
    return (
        (
            await db.execute(
                select(Binding)
                .where(Binding.worker_id == worker_id)
                .order_by(Binding.id)
                .execution_options(populate_existing=True)
            )
        )
        .scalars()
        .one()
    )


# --------------------------------------------------------------------------
# Archiving somebody frees the table they were standing at
# --------------------------------------------------------------------------


async def test_archiving_somebody_frees_the_table_they_were_standing_at(db, make_worker):
    """Otherwise every scan there is credited to them until the 23:50 close."""
    worker = await make_worker("worker", specialization="welder")
    director = await make_worker("super_admin")
    table = await make_workplace(db, "welding")
    await production.bind_worker(db, worker, table.code)

    await archive(db, worker, actor=director)
    await db.flush()

    row = await binding_of(db, worker.id)
    assert row.release_reason == "left"
    assert row.released_at is not None


async def test_the_freed_table_is_taken_by_the_next_person_without_displacing_anybody(
    db, make_worker
):
    worker = await make_worker("worker", specialization="welder")
    successor = await make_worker("worker", specialization="welder")
    director = await make_worker("super_admin")
    table = await make_workplace(db, "welding")
    await production.bind_worker(db, worker, table.code)
    await archive(db, worker, actor=director)
    await db.flush()

    result = await production.bind_worker(db, successor, table.code)

    assert result["result"] == "bound"
    assert result["occupant"] is None


async def test_archiving_ends_the_pin_session_that_table_opened(db, make_worker):
    """`revoke_all` already did this; the seat is what «О-9» had to add.

    Pinned together because the pair is the promise: access ends and the seat
    ends in the same breath.
    """
    worker = await make_worker("worker", specialization="welder")
    director = await make_worker("super_admin")
    table = await make_workplace(db, "welding")
    await production.bind_worker(db, worker, table.code)
    db.add(
        WorkerSession(
            worker_id=worker.id,
            jti=uuid.uuid4().hex,
            device_label=STATION_SESSION_LABEL.format(code=table.code),
            expires_at=now_kyiv() + timedelta(hours=12),
        )
    )
    await db.flush()

    await archive(db, worker, actor=director)
    await db.flush()

    session = (
        (
            await db.execute(
                select(WorkerSession)
                .where(WorkerSession.worker_id == worker.id)
                .execution_options(populate_existing=True)
            )
        )
        .scalars()
        .one()
    )
    assert session.revoked_at is not None


async def test_archiving_somebody_who_holds_no_table_changes_nothing_on_the_floor(db, make_worker):
    worker = await make_worker("worker")
    director = await make_worker("super_admin")

    await archive(db, worker, actor=director)
    await db.flush()

    rows = (await db.execute(select(Binding).where(Binding.worker_id == worker.id))).all()
    assert rows == []
    assert worker.archived_at is not None


# --------------------------------------------------------------------------
# A table switched off releases whoever is standing at it
# --------------------------------------------------------------------------


async def test_switching_a_table_off_releases_its_occupant(db, make_worker):
    """A deliberate reversal of the refusal this file pinned until «О-4».

    The refusal existed because a switched-off table answers
    `INACTIVE_WORKPLACE` to every scan and every bind, so its occupant was
    trapped holding a seat he could not free. «О-4»'s migration widens
    `ck_workplace_bindings_reason` with `retired`, so the switch-off closes the
    binding itself -- and `retired`, not `left`, because the only question a
    later query asks of this row is whose decision ended the seat.
    """
    worker = await make_worker("worker", specialization="welder")
    lead = await make_worker("shift_lead")
    table = await make_workplace(db, "welding")
    await production.bind_worker(db, worker, table.code)

    await production.update_workplace(db, lead, table.id, {"is_active": False})

    await db.refresh(table)
    assert table.is_active is False
    binding = (
        await db.execute(
            select(Binding)
            .where(Binding.workplace_id == table.id)
            .execution_options(populate_existing=True)
        )
    ).scalar_one()
    assert binding.released_at is not None
    assert binding.release_reason == "retired"


async def test_a_free_table_is_switched_off(db, make_worker):
    lead = await make_worker("shift_lead")
    table = await make_workplace(db, "welding")

    await production.update_workplace(db, lead, table.id, {"is_active": False})

    await db.refresh(table)
    assert table.is_active is False


async def test_switching_a_busy_table_back_on_is_never_refused(db, make_worker):
    """The guard is about switching OFF: an on takes nothing from anybody."""
    worker = await make_worker("worker", specialization="welder")
    lead = await make_worker("shift_lead")
    table = await make_workplace(db, "welding")
    await production.bind_worker(db, worker, table.code)
    table.is_active = False
    await db.flush()

    await production.update_workplace(db, lead, table.id, {"is_active": True})

    await db.refresh(table)
    assert table.is_active is True


async def test_renaming_a_busy_table_is_never_refused(db, make_worker):
    worker = await make_worker("worker", specialization="welder")
    lead = await make_worker("shift_lead")
    table = await make_workplace(db, "welding")
    await production.bind_worker(db, worker, table.code)

    await production.update_workplace(db, lead, table.id, {"label_uk": "Зварювання 1"})

    await db.refresh(table)
    assert table.label_uk == "Зварювання 1"
    assert table.is_active is True


# --------------------------------------------------------------------------
# The wall prints for whoever it drew, or says who is there now
# --------------------------------------------------------------------------


async def test_the_wall_mints_for_the_person_it_drew(db, make_worker, printer):
    worker = await make_worker("worker", specialization="assembler")
    table = await make_workplace(db)
    battery = await make_battery(db)
    await production.bind_worker(db, worker, table.code)

    made = await production.create_units(
        db, table.code, battery.id, 2, expected_worker_id=worker.id
    )

    serials = [unit["serial"] for unit in made["units"]]
    units = (
        (await db.execute(select(BatteryUnit).where(BatteryUnit.serial.in_(serials))))
        .scalars()
        .all()
    )
    assert {unit.created_by_id for unit in units} == {worker.id}


async def test_a_table_that_changed_hands_is_answered_not_credited(db, make_worker, printer):
    """A displacing bind between the page and the button must not move the run."""
    shown = await make_worker("worker", specialization="assembler")
    latecomer = await make_worker("worker", specialization="assembler")
    table = await make_workplace(db)
    battery = await make_battery(db)
    await production.bind_worker(db, shown, table.code)
    await production.bind_worker(db, latecomer, table.code, displace=True)

    with pytest.raises(ConflictError) as refused:
        await production.create_units(db, table.code, battery.id, 1, expected_worker_id=shown.id)

    assert latecomer.full_name in str(refused.value.detail)
    assert "Оновіть сторінку" in str(refused.value.detail)
    assert printer == []


async def test_a_table_emptied_since_the_page_was_drawn_is_answered(db, make_worker, printer):
    worker = await make_worker("worker", specialization="assembler")
    table = await make_workplace(db)
    battery = await make_battery(db)
    await production.bind_worker(db, worker, table.code)
    await production.release_binding(db, worker)

    with pytest.raises(ConflictError) as refused:
        await production.create_units(db, table.code, battery.id, 1, expected_worker_id=worker.id)

    assert "нікому не закріплений" in str(refused.value.detail)
    assert printer == []


async def test_a_wall_that_says_nothing_still_mints(db, make_worker, printer):
    """None asserts nothing, exactly as `expected_occupant_id` does on a bind."""
    worker = await make_worker("worker", specialization="assembler")
    table = await make_workplace(db)
    battery = await make_battery(db)
    await production.bind_worker(db, worker, table.code)

    made = await production.create_units(db, table.code, battery.id, 1)

    assert len(made["units"]) == 1
    assert len(printer) == 1


# --------------------------------------------------------------------------
# A floor left bound overnight is closed on the way up
# --------------------------------------------------------------------------


async def test_a_binding_from_before_this_shift_is_closed_at_boot(db, make_worker):
    worker = await make_worker("worker", specialization="welder")
    table = await make_workplace(db, "welding")
    await production.bind_worker(db, worker, table.code)
    row = await binding_of(db, worker.id)
    row.bound_at = start_of_day_kyiv() - timedelta(hours=6)
    await db.flush()

    closed = await production.close_stale_bindings(db)

    assert closed >= 1
    await db.refresh(row)
    assert row.release_reason == "shift_end"
    assert row.released_at is not None


async def test_somebody_bound_this_morning_keeps_their_table_across_a_restart(db, make_worker):
    """A deploy in the middle of a shift takes nobody's table away."""
    worker = await make_worker("worker", specialization="welder")
    table = await make_workplace(db, "welding")
    await production.bind_worker(db, worker, table.code)
    row = await binding_of(db, worker.id)
    row.bound_at = start_of_day_kyiv() + timedelta(hours=production.SHIFT_STARTS_HOUR, minutes=40)
    await db.flush()

    await production.close_stale_bindings(db)

    await db.refresh(row)
    assert row.released_at is None


async def test_the_shift_end_job_still_closes_everything(db, make_worker):
    worker = await make_worker("worker", specialization="welder")
    table = await make_workplace(db, "welding")
    await production.bind_worker(db, worker, table.code)

    closed = await production.close_open_bindings(db)

    assert closed >= 1
    row = await binding_of(db, worker.id)
    assert row.release_reason == "shift_end"
