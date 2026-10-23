"""«Склад» on the foreman panel («Ж-4b», 23.10.2026): take, return, and the list.

Every route here is behind SUBMIT_REPORTS — the right that opens the foreman
panel at all — and none behind VIEW_WAREHOUSE: the foreman records what he
took and brought back, and reads names and units, never stock. The rules live
in `services/foreman_warehouse.py`; this file is the door.

No `response_model` anywhere here: the bodies carry quantities, and a Decimal
field in one would serialise as a string (invariant 5, `test_schema_contract`).
"""

from fastapi import APIRouter, BackgroundTasks, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from core.schemas import ForemanMoveCreate
from core.security import Permission, RequirePermission
from database.config import get_db
from database.models import Worker
from services import foreman_warehouse, order_service, warehouse_ledger
from services.ws_manager import manager

router = APIRouter(prefix="/api/v1/foreman/warehouse", tags=["foreman"])


@router.get("/materials")
async def get_foreman_materials(
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.SUBMIT_REPORTS)),
):
    """The picker: `[{id, name, unit}]`, and not a number of stock."""
    return await foreman_warehouse.materials(db)


@router.get("/warehouses")
async def get_foreman_warehouses(
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.SUBMIT_REPORTS)),
):
    """The switched-on warehouses, the default first: `[{id, name, is_default}]`."""
    return await foreman_warehouse.warehouses(db)


@router.get("/my-moves")
async def get_my_moves(
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.SUBMIT_REPORTS)),
):
    """«Мої рухи»: the last 20 takes and returns this person recorded, newest first."""
    return await foreman_warehouse.my_moves(db, current_user)


async def _move(
    tx_type: foreman_warehouse.Move,
    data: ForemanMoveCreate,
    background_tasks: BackgroundTasks,
    db: AsyncSession,
    actor: Worker,
):
    row, new = await foreman_warehouse.record(db, data, tx_type, actor, background_tasks)
    if new:
        await warehouse_ledger.announce(db)
        # A return may cover an order's shortage («У-6»), exactly as the
        # storekeeper's return does on `POST /director/transaction`.
        if tx_type == "RETURN" and await order_service.recheck_short(db, actor, background_tasks):
            await manager.notify_dashboard("orders")
    return row


@router.post("/take")
async def take_from_warehouse(
    data: ForemanMoveCreate,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.SUBMIT_REPORTS)),
):
    """«Взяв зі складу»: an `OUT` the foreman records about himself.

    The same request again within a minute answers the row it already wrote
    (200, the same body) — the phone's retry after a lost answer.
    """
    return await _move("OUT", data, background_tasks, db, current_user)


@router.post("/return")
async def return_to_warehouse(
    data: ForemanMoveCreate,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.SUBMIT_REPORTS)),
):
    """«Повернув на склад»: a `RETURN` with the foreman as the one who brought it."""
    return await _move("RETURN", data, background_tasks, db, current_user)
