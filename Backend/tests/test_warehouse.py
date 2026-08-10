"""
Warehouse: the sign of an operation, and the ban on negative stock.

`current_stock += data.amount` with no reference to the operation type meant an
'OUT' transaction with a positive amount INCREASED the stock. The client never
sent a minus sign even once -- so every issue from the warehouse topped it up
instead. The sign is now decided by the server.
"""

import uuid
from decimal import Decimal

import pytest
from fastapi import BackgroundTasks
from pydantic import ValidationError

from core.errors import InsufficientStockError
from core.errors import ValidationError as DomainValidationError
from core.schemas import MaterialTxCreate
from database.models import Material
from services.warehouse_service import process_transaction

pytestmark = pytest.mark.db


@pytest.fixture
async def material(db):
    # Decimal, not 100.0. The column is numeric now, and a float here would be a
    # different type from anything the database ever hands back.
    mat = Material(name=f"Нікель {uuid.uuid4().hex[:6]}", unit="м", current_stock=Decimal("100"))
    db.add(mat)
    await db.flush()
    return mat


async def test_incoming_increases_the_stock(db, material):
    await process_transaction(
        db,
        MaterialTxCreate(material_id=material.id, amount=25, tx_type="IN", comment="тест"),
        BackgroundTasks(),
    )
    await db.refresh(material)
    assert material.current_stock == 125.0


async def test_outgoing_decreases_the_stock(db, material):
    await process_transaction(
        db,
        MaterialTxCreate(material_id=material.id, amount=30, tx_type="OUT", comment="тест"),
        BackgroundTasks(),
    )
    await db.refresh(material)
    assert material.current_stock == 70.0


async def test_a_positive_amount_on_an_outgoing_transaction_still_subtracts(db, material):
    """The bug itself: a positive amount on 'OUT' once gave +30 instead of -30."""
    await process_transaction(
        db,
        MaterialTxCreate(material_id=material.id, amount=+30, tx_type="OUT", comment="тест"),
        BackgroundTasks(),
    )
    await db.refresh(material)
    assert material.current_stock == 70.0, "видача зі складу поповнила склад"


async def test_a_negative_amount_on_an_incoming_transaction_still_adds(db, material):
    """The mirror case: the sign from the client must not matter at all."""
    await process_transaction(
        db,
        MaterialTxCreate(material_id=material.id, amount=-10, tx_type="IN", comment="тест"),
        BackgroundTasks(),
    )
    await db.refresh(material)
    assert material.current_stock == 110.0


async def test_stock_cannot_go_negative(db, material):
    with pytest.raises(InsufficientStockError) as exc:
        await process_transaction(
            db,
            MaterialTxCreate(material_id=material.id, amount=500, tx_type="OUT", comment="тест"),
            BackgroundTasks(),
        )
    assert exc.value.status_code == 409

    await db.refresh(material)
    assert material.current_stock == 100.0, "відхилена операція все одно змінила залишок"


async def test_zero_amount_is_rejected(db, material):
    with pytest.raises(DomainValidationError) as exc:
        await process_transaction(
            db,
            MaterialTxCreate(material_id=material.id, amount=0, tx_type="IN", comment="тест"),
            BackgroundTasks(),
        )
    assert exc.value.status_code == 422


async def test_unknown_transaction_type_is_rejected(db, material):
    """
    The rejection moved from the service to the schema, and stayed a 422.

    tx_type was a free string checked with an `if` inside process_transaction.
    It is a Literal now, so it never reaches the service -- FastAPI answers 422
    with the field named. That matters beyond tidiness: _charge_shift_for_output
    finds what a shift has already been charged with
    `WHERE tx_type = 'AUTO_SPEND'`, so one row saved as 'AUTO_SPENT' would be
    invisible to it and the material would be deducted twice. The same closed set
    is now a CHECK constraint on the column, so nothing can write one at all.
    """
    with pytest.raises(ValidationError):
        MaterialTxCreate(material_id=material.id, amount=5, tx_type="СПИСАТИ", comment="тест")


async def test_the_ledger_is_exact(db, material):
    """
    Quantities that binary floating point cannot represent still add up.

    0.1 + 0.2 is 0.30000000000000004 in a float column, and the write-off path
    used to need STOCK_EPSILON = 1e-9 to decide which differences were real.
    Three tenths taken from a hundred is 99.7, exactly, or the ledger and the
    shelf drift apart a little more every day for as long as the plant runs.
    """
    for amount in ("0.1", "0.2"):
        await process_transaction(
            db,
            MaterialTxCreate(material_id=material.id, amount=Decimal(amount), tx_type="OUT"),
            BackgroundTasks(),
        )

    await db.refresh(material)
    assert material.current_stock == Decimal("99.7")
    assert str(material.current_stock) == "99.7000", "the stored value is not exactly 99.7"
