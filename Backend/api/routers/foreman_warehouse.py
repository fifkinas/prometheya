"""«Склад» on the foreman panel («Ж-4b», 23.10.2026): take, return, and the list.

Every route here is behind SUBMIT_REPORTS — the right that opens the foreman
panel at all — and none behind VIEW_WAREHOUSE: the foreman records what he
took and brought back, and reads names and units, never stock. The rules live
in `services/foreman_warehouse.py`; this file is the door.

No `response_model` anywhere here: the bodies carry quantities, and a Decimal
field in one would serialise as a string (invariant 5, `test_schema_contract`).
The return annotations are for mypy; `response_model=None` keeps FastAPI
from turning them into one.
"""

from typing import Any

from fastapi import APIRouter, BackgroundTasks, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from core.schemas import ForemanMoveCreate
from core.security import Permission, RequirePermission
from database.config import get_db
from database.models import Worker
from services import foreman_warehouse

router = APIRouter(prefix="/api/v1/foreman/warehouse", tags=["foreman"])


@router.get("/materials", response_model=None)
async def get_foreman_materials(
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.SUBMIT_REPORTS)),
) -> list[dict[str, Any]]:
    """The picker: `[{id, name, unit}]`, and not a number of stock."""
    return await foreman_warehouse.materials(db)


@router.get("/warehouses", response_model=None)
async def get_foreman_warehouses(
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.SUBMIT_REPORTS)),
) -> list[dict[str, Any]]:
    """The switched-on warehouses, the default first: `[{id, name, is_default}]`."""
    return await foreman_warehouse.warehouses(db)


@router.get("/my-moves", response_model=None)
async def get_my_moves(
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.SUBMIT_REPORTS)),
) -> list[dict[str, Any]]:
    """«Мої рухи»: the last 20 takes and returns this person recorded, newest first."""
    return await foreman_warehouse.my_moves(db, current_user)


async def _move(
    tx_type: foreman_warehouse.Move,
    data: ForemanMoveCreate,
    background_tasks: BackgroundTasks,
    db: AsyncSession,
    actor: Worker,
) -> dict[str, Any]:
    # The panels' refresh and a return's order re-check run inside `record`,
    # after its commit, where a failure is logged rather than answered.
    row, _new = await foreman_warehouse.record(db, data, tx_type, actor, background_tasks)
    return row


@router.post("/take", response_model=None)
async def take_from_warehouse(
    data: ForemanMoveCreate,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.SUBMIT_REPORTS)),
) -> dict[str, Any]:
    """«Взяв зі складу»: an `OUT` the foreman records about himself.

    The same request again within a minute answers the row it already wrote
    (200, the same body) — the phone's retry after a lost answer.
    """
    return await _move("OUT", data, background_tasks, db, current_user)


@router.post("/return", response_model=None)
async def return_to_warehouse(
    data: ForemanMoveCreate,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.SUBMIT_REPORTS)),
) -> dict[str, Any]:
    """«Повернув на склад»: a `RETURN` with the foreman as the one who brought it.

    No more than is out on him from that warehouse (409 with his own number
    otherwise) — `foreman_warehouse.outstanding`.
    """
    return await _move("RETURN", data, background_tasks, db, current_user)
