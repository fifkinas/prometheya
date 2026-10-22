"""Shelves for the suite's materials («Ж-4a»).

Since the warehouses landed, a material's stock lives on shelves and
`materials.current_stock` is their sum (`scripts/check_stock_totals.py`). A
fixture that sets `current_stock` alone builds a material whose shelves hold
nothing, and the writer refuses to issue from an empty shelf. `shelve` puts the
fixture's stock where the writer looks for it: the default warehouse unless
told otherwise.
"""

from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from database.models import Material, MaterialStock, Warehouse


async def default_warehouse_id(db: AsyncSession) -> int:
    found = await db.scalar(select(Warehouse.id).where(Warehouse.is_default.is_(True)))
    assert found is not None, "the migration seeds a default warehouse"
    return int(found)


async def shelve(
    db: AsyncSession,
    material: Material,
    quantity: Decimal | None = None,
    warehouse_id: int | None = None,
) -> int:
    """Put `quantity` (the material's whole stock by default) on one shelf; its id back."""
    await db.flush()
    if warehouse_id is None:
        warehouse_id = await default_warehouse_id(db)
    amount = Decimal(material.current_stock if quantity is None else quantity)
    stmt = pg_insert(MaterialStock).values(
        material_id=material.id, warehouse_id=warehouse_id, quantity=amount
    )
    await db.execute(
        stmt.on_conflict_do_update(
            constraint="uq_material_stocks_pair", set_={"quantity": stmt.excluded.quantity}
        )
    )
    await db.flush()
    return warehouse_id


async def shelf(db: AsyncSession, material_id: int, warehouse_id: int | None = None) -> Decimal:
    """What one shelf holds now (zero when it was never touched)."""
    if warehouse_id is None:
        warehouse_id = await default_warehouse_id(db)
    found = await db.scalar(
        select(MaterialStock.quantity)
        .where(
            MaterialStock.material_id == material_id,
            MaterialStock.warehouse_id == warehouse_id,
        )
        .execution_options(populate_existing=True)
    )
    return Decimal(found if found is not None else 0)
