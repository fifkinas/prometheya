from fastapi import HTTPException, BackgroundTasks
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select
from database.models import Material, MaterialTransaction, BatterySpec, Worker
from core.schemas import MaterialCreate, MaterialTxCreate, BatterySpecCreate
from services.telegram_service import send_warehouse_confirmation

async def get_all_materials(db: AsyncSession):
    res = await db.execute(select(Material))
    return res.scalars().all()

async def create_new_material(db: AsyncSession, data: MaterialCreate):
    res = await db.execute(select(Material).where(Material.name == data.name))
    if res.scalar_one_or_none():
        raise HTTPException(status_code=400, detail="Такий матеріал вже існує")

    new_mat = Material(name=data.name, unit=data.unit, current_stock=data.initial_stock)
    db.add(new_mat)
    await db.commit()
    await db.refresh(new_mat)
    return new_mat

async def process_transaction(db: AsyncSession, data: MaterialTxCreate, background_tasks: BackgroundTasks) -> float:
    res = await db.execute(select(Material).where(Material.id == data.material_id))
    mat = res.scalar_one_or_none()
    if not mat:
        raise HTTPException(status_code=404, detail="Матеріал не знайдено")

    if data.tx_type not in ("IN", "OUT", "AUTO_SPEND"):
        raise HTTPException(status_code=422, detail="Невідомий тип операції")
    if data.amount == 0:
        raise HTTPException(status_code=422, detail="Кількість не може дорівнювати нулю")

    # The sign is decided by the server from the operation type, not by the client.
    # The amount used to be added as-is, so an "issue" with a positive amount INCREASED the stock.
    delta = abs(data.amount) if data.tx_type == "IN" else -abs(data.amount)

    new_stock = (mat.current_stock or 0) + delta
    if new_stock < 0:
        raise HTTPException(
            status_code=409,
            detail=f"Недостатньо на складі: залишок {mat.current_stock:.2f} {mat.unit}, потрібно {abs(delta):.2f}"
        )

    mat.current_stock = new_stock
    tx = MaterialTransaction(
        material_id=data.material_id,
        amount=delta,
        tx_type=data.tx_type,
        comment=data.comment
    )
    db.add(tx)
    try:
        await db.commit()
        await db.refresh(tx)
    except Exception:
        await db.rollback()
        raise

    if data.tx_type == 'OUT' and data.target_foreman_id:
        f_res = await db.execute(select(Worker).where(Worker.id == data.target_foreman_id))
        foreman = f_res.scalar_one_or_none()
        if foreman and foreman.tg_chat_id:
            background_tasks.add_task(send_warehouse_confirmation, foreman.tg_chat_id, tx.id, mat.name, abs(data.amount))

    return mat.current_stock

async def get_all_specs(db: AsyncSession) -> list[dict]:
    # One join instead of a separate query per material for each bill of material:
    # the list of bills is opened in the warehouse panel, and at 50 items that was
    # 51 round trips to the database.
    res = await db.execute(
        select(BatterySpec, Material)
        .outerjoin(Material, BatterySpec.material_id == Material.id)
        .order_by(BatterySpec.battery_name)
    )
    return [
        {
            "id": spec.id,
            "battery_name": spec.battery_name,
            "material_name": mat.name if mat else "Видалений матеріал",
            "unit": mat.unit if mat else "",
            "quantity_per_unit": spec.quantity_per_unit,
        }
        for spec, mat in res.all()
    ]

async def create_or_update_spec(db: AsyncSession, data: BatterySpecCreate):
    res = await db.execute(select(BatterySpec).where(BatterySpec.battery_name == data.battery_name, BatterySpec.material_id == data.material_id))
    existing = res.scalar_one_or_none()

    if existing:
        existing.quantity_per_unit = data.quantity_per_unit
    else:
        spec = BatterySpec(battery_name=data.battery_name, material_id=data.material_id, quantity_per_unit=data.quantity_per_unit)
        db.add(spec)
    await db.commit()

async def update_material_info(db: AsyncSession, material_id: int, data):
    res = await db.execute(select(Material).where(Material.id == material_id))
    mat = res.scalar_one_or_none()
    if not mat:
        raise HTTPException(status_code=404, detail="Матеріал не знайдено")

    mat.name = data.name
    mat.unit = data.unit
    await db.commit()