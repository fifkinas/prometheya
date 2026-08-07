# -*- coding: utf-8 -*-
"""
Склад: знак операції та заборона від'ємного залишку.

`current_stock += data.amount` без звірки зі типом операції означало, що
транзакція 'OUT' із додатною сумою ЗБІЛЬШУВАЛА залишок. Клієнт при цьому
жодного разу не надсилав мінус — тобто кожна видача зі складу поповнювала
його. Знак тепер визначає сервер.
"""
import pytest
from fastapi import BackgroundTasks, HTTPException

from core.schemas import MaterialTxCreate
from database.models import Material
from services.warehouse_service import process_transaction

pytestmark = pytest.mark.db


@pytest.fixture
async def material(db):
    import uuid

    mat = Material(name=f"Нікель {uuid.uuid4().hex[:6]}", unit="м", current_stock=100.0)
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
    """Саме той баг: додатна сума при 'OUT' колись давала +30 замість -30."""
    await process_transaction(
        db,
        MaterialTxCreate(material_id=material.id, amount=+30, tx_type="OUT", comment="тест"),
        BackgroundTasks(),
    )
    await db.refresh(material)
    assert material.current_stock == 70.0, "видача зі складу поповнила склад"


async def test_a_negative_amount_on_an_incoming_transaction_still_adds(db, material):
    """Дзеркальний випадок: знак від клієнта не має значення взагалі."""
    await process_transaction(
        db,
        MaterialTxCreate(material_id=material.id, amount=-10, tx_type="IN", comment="тест"),
        BackgroundTasks(),
    )
    await db.refresh(material)
    assert material.current_stock == 110.0


async def test_stock_cannot_go_negative(db, material):
    with pytest.raises(HTTPException) as exc:
        await process_transaction(
            db,
            MaterialTxCreate(material_id=material.id, amount=500, tx_type="OUT", comment="тест"),
            BackgroundTasks(),
        )
    assert exc.value.status_code == 409

    await db.refresh(material)
    assert material.current_stock == 100.0, "відхилена операція все одно змінила залишок"


async def test_zero_amount_is_rejected(db, material):
    with pytest.raises(HTTPException) as exc:
        await process_transaction(
            db,
            MaterialTxCreate(material_id=material.id, amount=0, tx_type="IN", comment="тест"),
            BackgroundTasks(),
        )
    assert exc.value.status_code == 422


async def test_unknown_transaction_type_is_rejected(db, material):
    with pytest.raises(HTTPException) as exc:
        await process_transaction(
            db,
            MaterialTxCreate(material_id=material.id, amount=5, tx_type="СПИСАТИ", comment="тест"),
            BackgroundTasks(),
        )
    assert exc.value.status_code == 422
