"""
What the request schemas refuse at the door.

Every case here is a value that reached a service layer that had no answer for
it: a `NaN` that survives `ge=0` and then poisons a material's stock forever, a
sync payload with an arbitrary date or an arbitrary number of rows, an EZPL
field carrying a newline. A boundary rule belongs in the schema — the service
gets to assume the value makes sense (invariant 9, one level up from the
database).
"""

from datetime import timedelta

import pytest
from fastapi import BackgroundTasks
from pydantic import ValidationError

from core.errors import ShiftStateError
from core.schemas import (
    AttendanceItem,
    MaterialCreate,
    MaterialTxCreate,
    SyncShiftRequest,
)
from core.timeutils import today_kyiv

# No module-level asyncio mark: pytest.ini runs in `asyncio_mode = auto`, and a
# blanket mark makes pytest-asyncio warn once per synchronous test in the file —
# and most of the tests here are synchronous schema checks.


# ---------------------------------------------------------------------------
# M-1 — NaN / Infinity in a warehouse quantity
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("bad", ["NaN", "Infinity", "-Infinity"])
def test_a_non_finite_stock_is_refused(bad):
    """
    Decimal('NaN') passes `ge=0` — every comparison against NaN is False, so
    the guard never fires — and Postgres then sorts NaN ABOVE every finite
    value, so the balance WHERE clause and the non-negative CHECK pass too.
    One such transaction leaves the material NaN permanently.
    """
    with pytest.raises(ValidationError):
        MaterialCreate(name="Свинець", unit="кг", initial_stock=bad)


@pytest.mark.parametrize("bad", ["NaN", "Infinity", "-Infinity"])
def test_a_non_finite_transaction_amount_is_refused(bad):
    with pytest.raises(ValidationError):
        MaterialTxCreate(material_id=1, amount=bad, tx_type="IN")


def test_ordinary_decimals_still_pass():
    """The fix must not cost the normal path: 0.1 stays exact, not 0.1000...055."""
    material = MaterialCreate(name="Свинець", unit="кг", initial_stock="0.1")
    assert str(material.initial_stock) == "0.1"


# ---------------------------------------------------------------------------
# M-2 — sync-shift: unbounded lists and an arbitrary date
# ---------------------------------------------------------------------------


def test_an_oversized_roster_is_refused():
    with pytest.raises(ValidationError):
        SyncShiftRequest(
            shift_date=today_kyiv(),
            foreman_code="T1",
            attendances=[AttendanceItem(worker_id=i, is_present=True, hours=9) for i in range(501)],
            work_logs=[],
        )


async def test_a_stale_backdated_sync_is_refused(db, make_worker):
    """
    The offline queue replays yesterday's shift, not last month's. Without a
    window a foreman could post `shift_date` anywhere in the past and rewrite
    a day whose report was uploaded and paid weeks ago.
    """
    from services.foreman_service import process_offline_sync

    foreman = await make_worker(role="sub_admin")
    payload = SyncShiftRequest(
        shift_date=today_kyiv() - timedelta(days=60),
        foreman_code=foreman.unique_code,
        attendances=[],
        work_logs=[],
    )

    with pytest.raises(ShiftStateError):
        await process_offline_sync(payload, db, BackgroundTasks(), foreman)


async def test_a_far_future_sync_is_refused(db, make_worker):
    """A tablet with a wrong clock used to open a shift months ahead, where it
    sat invisible until the calendar caught up."""
    from services.foreman_service import process_offline_sync

    foreman = await make_worker(role="sub_admin")
    payload = SyncShiftRequest(
        shift_date=today_kyiv() + timedelta(days=30),
        foreman_code=foreman.unique_code,
        attendances=[],
        work_logs=[],
    )

    with pytest.raises(ShiftStateError):
        await process_offline_sync(payload, db, BackgroundTasks(), foreman)


async def test_yesterdays_sync_still_works(db, make_worker):
    """The window is generous by design — an offline tablet may be days behind."""
    from services.foreman_service import process_offline_sync

    foreman = await make_worker(role="sub_admin")
    payload = SyncShiftRequest(
        shift_date=today_kyiv() - timedelta(days=1),
        foreman_code=foreman.unique_code,
        attendances=[],
        work_logs=[],
    )

    await process_offline_sync(payload, db, BackgroundTasks(), foreman)


# ---------------------------------------------------------------------------
# EZPL injection — the printer speaks a line protocol
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "date_str",
    ["08.2026" + chr(13) + chr(10) + "Z", "08.2026" + chr(10) + "^@", "08.2026;Q", "08.2026" * 20],
)
def test_an_ezpl_control_sequence_is_refused(date_str):
    """The date is typed by hand and interpolated straight into the command
    stream, so a newline starts a new EZPL command — a free hand over printer
    settings. The model is a card id now and carries no text at all."""
    from api.routers.print import BatteryPrintRequest

    with pytest.raises(ValidationError):
        BatteryPrintRequest(battery_id=1, date_str=date_str, amount=1)


def test_the_real_print_payload_still_validates():
    """Exactly what PrintPanel.tsx sends: a battery card and MM.YYYY."""
    from api.routers.print import BatteryPrintRequest

    req = BatteryPrintRequest(battery_id=7, date_str="08.2026", amount=1)
    assert req.battery_id == 7


@pytest.mark.parametrize("battery_id", [0, -1])
def test_a_battery_id_that_cannot_name_a_card_is_refused(battery_id):
    from api.routers.print import BatteryPrintRequest

    with pytest.raises(ValidationError):
        BatteryPrintRequest(battery_id=battery_id, date_str="08.2026", amount=1)
