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
from fastapi import BackgroundTasks, HTTPException
from pydantic import ValidationError
from sqlalchemy.exc import IntegrityError
from stock_helpers import shelve

from api.routers.warehouse import MaterialUpdate
from core.errors import InsufficientStockError
from core.errors import ValidationError as DomainValidationError
from core.schemas import MaterialCreate, MaterialTxCreate
from database.models import Material
from services.warehouse_service import (
    create_new_material,
    process_transaction,
    update_material_info,
)

pytestmark = pytest.mark.db


@pytest.fixture
async def material(db):
    # Decimal, not 100.0. The column is numeric now, and a float here would be a
    # different type from anything the database ever hands back.
    mat = Material(name=f"Нікель {uuid.uuid4().hex[:6]}", unit="м", current_stock=Decimal("100"))
    db.add(mat)
    await db.flush()
    # «Ж-4a»: the stock lies on the default warehouse's shelf.
    await shelve(db, mat)
    return mat


@pytest.fixture
async def keeper(make_worker):
    # Every movement names who recorded it («Ж-4a»).
    return await make_worker("shift_lead")


async def test_incoming_increases_the_stock(db, material, keeper):
    await process_transaction(
        db,
        MaterialTxCreate(material_id=material.id, amount=25, tx_type="IN", comment="тест"),
        BackgroundTasks(),
        keeper,
    )
    await db.refresh(material)
    assert material.current_stock == 125.0


async def test_outgoing_decreases_the_stock(db, material, keeper):
    await process_transaction(
        db,
        MaterialTxCreate(material_id=material.id, amount=30, tx_type="OUT", comment="тест"),
        BackgroundTasks(),
        keeper,
    )
    await db.refresh(material)
    assert material.current_stock == 70.0


async def test_a_positive_amount_on_an_outgoing_transaction_still_subtracts(db, material, keeper):
    """The bug itself: a positive amount on 'OUT' once gave +30 instead of -30."""
    await process_transaction(
        db,
        MaterialTxCreate(material_id=material.id, amount=+30, tx_type="OUT", comment="тест"),
        BackgroundTasks(),
        keeper,
    )
    await db.refresh(material)
    assert material.current_stock == 70.0, "видача зі складу поповнила склад"


async def test_a_negative_amount_on_an_incoming_transaction_still_adds(db, material, keeper):
    """The mirror case: the sign from the client must not matter at all."""
    await process_transaction(
        db,
        MaterialTxCreate(material_id=material.id, amount=-10, tx_type="IN", comment="тест"),
        BackgroundTasks(),
        keeper,
    )
    await db.refresh(material)
    assert material.current_stock == 110.0


async def test_stock_cannot_go_negative(db, material, keeper):
    with pytest.raises(InsufficientStockError) as exc:
        await process_transaction(
            db,
            MaterialTxCreate(material_id=material.id, amount=500, tx_type="OUT", comment="тест"),
            BackgroundTasks(),
            keeper,
        )
    assert exc.value.status_code == 409

    await db.refresh(material)
    assert material.current_stock == 100.0, "відхилена операція все одно змінила залишок"


async def test_zero_amount_is_rejected(db, material, keeper):
    with pytest.raises(DomainValidationError) as exc:
        await process_transaction(
            db,
            MaterialTxCreate(material_id=material.id, amount=0, tx_type="IN", comment="тест"),
            BackgroundTasks(),
            keeper,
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


async def test_the_ledger_is_exact(db, material, keeper):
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
            keeper,
        )

    await db.refresh(material)
    assert material.current_stock == Decimal("99.7")
    assert str(material.current_stock) == "99.7000", "the stored value is not exactly 99.7"


class TestTheKindOfMaterial:
    """The «Ж-1» dictionary column, which was readable and unwritable for a week.

    `MaterialCreate` has carried `kind` since the dictionary was added and the
    constructor never passed it on, so the API accepted the field, answered 200
    and stored NULL. Nothing in the tests noticed, because nothing asked what
    was stored — which is what these do.
    """

    async def test_a_new_material_keeps_the_kind_it_was_given(self, db, keeper):
        made = await create_new_material(
            db,
            MaterialCreate(name=f"Конектор {uuid.uuid4().hex[:6]}", unit="шт", kind="connector"),
            keeper,
        )
        assert made.kind == "connector"

    async def test_a_new_material_without_one_is_stored_as_no_kind(self, db, keeper):
        # NULL is a real answer here: every material the plant already holds
        # predates the dictionary.
        made = await create_new_material(
            db, MaterialCreate(name=f"Нікель {uuid.uuid4().hex[:6]}", unit="м"), keeper
        )
        assert made.kind is None

    async def test_a_kind_that_is_not_in_the_dictionary_is_refused_as_such(self, db, keeper):
        # And NOT as «такий матеріал вже існує», which is what the blanket
        # `except IntegrityError` used to answer: the operator would go looking
        # for a duplicate that does not exist.
        with pytest.raises(IntegrityError) as excinfo:
            await create_new_material(
                db,
                MaterialCreate(name=f"Дріт {uuid.uuid4().hex[:6]}", unit="м", kind="не_існує"),
                keeper,
            )
        assert "fk_materials_kind" in str(excinfo.value)

    async def test_a_duplicate_name_still_answers_that_it_is_a_duplicate(
        self, db, material, keeper
    ):
        with pytest.raises(HTTPException) as excinfo:
            await create_new_material(db, MaterialCreate(name=material.name, unit="м"), keeper)
        assert excinfo.value.status_code == 400
        assert excinfo.value.detail == "Такий матеріал вже існує"

    async def test_an_edit_that_says_nothing_about_the_kind_leaves_it_alone(self, db, material):
        # The modal on the plant today sends name and unit only. Treating the
        # missing field as «clear it» would wipe the column on every rename.
        material.kind = "connector"
        await db.flush()

        await update_material_info(db, material.id, MaterialUpdate(name="Конектор XT60", unit="шт"))

        await db.refresh(material)
        assert material.name == "Конектор XT60"
        assert material.kind == "connector"

    async def test_an_edit_that_sends_a_kind_writes_it(self, db, material):
        await update_material_info(
            db, material.id, MaterialUpdate(name=material.name, unit="м", kind="wire")
        )
        await db.refresh(material)
        assert material.kind == "wire"

    async def test_an_edit_that_sends_null_clears_it(self, db, material):
        # «Вид не вказано» has to be reachable: a material given the wrong kind
        # by mistake must be able to go back to having none.
        material.kind = "connector"
        await db.flush()

        await update_material_info(
            db, material.id, MaterialUpdate(name=material.name, unit="м", kind=None)
        )

        await db.refresh(material)
        assert material.kind is None
