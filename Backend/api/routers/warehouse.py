from fastapi import APIRouter, BackgroundTasks, Depends
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from core.schemas import BatterySpecCreate, MaterialCreate, MaterialTxCreate
from core.security import Permission, RequirePermission
from database.config import get_db
from database.models import Worker
from services import order_service, order_stock, scan_write_off, warehouse_service
from services.ws_manager import manager

router = APIRouter(tags=["Warehouse"])


class WarehouseSettingsIn(BaseModel):
    auto_spend_by_scan: bool


class MaterialUpdate(BaseModel):
    name: str
    unit: str
    # Absent means «leave the kind alone», null means «clear it», and the two
    # are told apart by `model_fields_set` rather than by the value. That
    # distinction is load-bearing for exactly one release: the warehouse modal
    # on the plant today sends name and unit only, and a plain
    # `kind: str | None = None` would make every edit of an existing material
    # erase the kind somebody had just chosen for it. When every writer sends
    # the field the distinction stops mattering; until then it is the whole
    # reason the field is not a simple default.
    kind: str | None = Field(default=None, max_length=40)


@router.get("/materials")
async def get_materials(
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.VIEW_WAREHOUSE)),
):
    return await warehouse_service.get_all_materials(db)


# Every WRITE operation requires MANAGE_WAREHOUSE.
# They used to be protected by a READ permission (VIEW_ALL_LOGS), which the shift
# supervisor also holds -- meaning they could edit warehouse stock.


@router.post("/materials")
async def create_material(
    data: MaterialCreate,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.MANAGE_WAREHOUSE)),
):
    new_mat = await warehouse_service.create_new_material(db, data)
    return {"status": "success", "data": new_mat}


@router.post("/transaction")
async def add_transaction(
    data: MaterialTxCreate,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.MANAGE_WAREHOUSE)),
):
    new_stock = await warehouse_service.process_transaction(db, data, background_tasks)
    # Stock levels are visible on the director's dashboard -- let it refresh without waiting.
    await manager.notify_dashboard("warehouse")
    # An arrival may cover an order's shortage («У-6»): the orders stored short
    # are read again, and one that turned green is said once.
    if data.tx_type == "IN" and await order_service.recheck_short(
        db, current_user, background_tasks
    ):
        await manager.notify_dashboard("orders")
    return {"status": "success", "new_stock": new_stock}


@router.get("/arrival-orders")
async def get_arrival_orders(
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.MANAGE_WAREHOUSE)),
):
    """«До замовлення»: the orders in work, with what each is short of by material."""
    return {"status": "success", "data": await order_stock.arrival_orders(db)}


@router.get("/specs")
async def get_specs(
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.VIEW_WAREHOUSE)),
):
    data = await warehouse_service.get_all_specs(db)
    return {"status": "success", "data": data}


@router.post("/specs")
async def add_spec(
    data: BatterySpecCreate,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.MANAGE_WAREHOUSE)),
):
    await warehouse_service.create_or_update_spec(db, data)
    return {"status": "success"}


@router.put("/materials/{material_id}")
async def update_material(
    material_id: int,
    data: MaterialUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.MANAGE_WAREHOUSE)),
):
    await warehouse_service.update_material_info(db, material_id, data)
    return {"status": "success"}


@router.get("/warehouse-settings")
async def get_warehouse_settings(
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.VIEW_WAREHOUSE)),
):
    """«Списання за скануванням» — on or off («У-7»)."""
    return {"status": "success", "data": await scan_write_off.settings_view(db)}


@router.put("/warehouse-settings")
async def put_warehouse_settings(
    data: WarehouseSettingsIn,
    db: AsyncSession = Depends(get_db),
    # MANAGE_WAREHOUSE, not MANAGE_PRODUCTION: the switch decides where the
    # stock's truth comes from, and that is the warehouse's call, not the
    # foreman's (plan «У-7»).
    current_user: Worker = Depends(RequirePermission(Permission.MANAGE_WAREHOUSE)),
):
    result = await scan_write_off.set_auto_spend(db, data.auto_spend_by_scan, current_user)
    await manager.notify_dashboard("warehouse")
    return {"status": "success", "data": result}


@router.get("/scan-write-offs")
async def get_scan_write_offs(
    days: int = 7,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.VIEW_WAREHOUSE)),
):
    """«Списано за сканами»: per day, the packs and what they took off the shelf."""
    return {"status": "success", "data": await scan_write_off.write_off_days(db, days)}
