from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

# 🔥 ВИПРАВЛЕНО: Правильні шляхи імпорту
from database.config import get_db
from database.models import Material, MaterialTransaction, BatterySpec, Worker
from core.schemas import MaterialCreate, MaterialTxCreate, BatterySpecCreate
from core.security import RequirePermission, Permission

from fastapi import BackgroundTasks
from services.telegram_service import send_warehouse_confirmation
from pydantic import BaseModel

router = APIRouter(tags=["Warehouse"])

# --- МАТЕРІАЛИ ТА ЗАЛИШКИ ---

@router.get("/materials")
def get_materials(db: Session = Depends(get_db), current_user: Worker = Depends(RequirePermission(Permission.VIEW_ALL_LOGS))):
    return db.query(Material).all()

@router.post("/materials")
def create_material(data: MaterialCreate, db: Session = Depends(get_db), current_user: Worker = Depends(RequirePermission(Permission.VIEW_ALL_LOGS))):
    existing = db.query(Material).filter(Material.name == data.name).first()
    if existing:
        raise HTTPException(status_code=400, detail="Такий матеріал вже існує")

    new_mat = Material(name=data.name, unit=data.unit, current_stock=data.initial_stock)
    db.add(new_mat)
    db.commit()
    db.refresh(new_mat)
    return {"status": "success", "data": new_mat}

# --- ПРИХІД / РУЧНЕ СПИСАННЯ ---

@router.post("/transaction")
def add_transaction(
        data: MaterialTxCreate,
        background_tasks: BackgroundTasks, # 🔥 ДОДАНО ДЛЯ ФОНОВОЇ ВІДПРАВКИ ТГ
        db: Session = Depends(get_db),
        current_user: Worker = Depends(RequirePermission(Permission.VIEW_ALL_LOGS))
):
    mat = db.query(Material).filter(Material.id == data.material_id).first()
    if not mat:
        raise HTTPException(status_code=404, detail="Матеріал не знайдено")

    mat.current_stock += data.amount

    tx = MaterialTransaction(
        material_id=data.material_id,
        amount=data.amount,
        tx_type=data.tx_type,
        comment=data.comment
    )
    db.add(tx)
    db.commit()
    db.refresh(tx)

    # 🔥 МАГІЯ ТЕЛЕГРАМУ: Якщо це видача і вказано бригадира
    if data.tx_type == 'OUT' and data.target_foreman_id:
        foreman = db.query(Worker).filter(Worker.id == data.target_foreman_id).first()
        if foreman and foreman.tg_chat_id:
            # Беремо abs(amount), бо при OUT воно від'ємне
            background_tasks.add_task(send_warehouse_confirmation, foreman.tg_chat_id, tx.id, mat.name, abs(data.amount))

    return {"status": "success", "new_stock": mat.current_stock}

# --- СПЕЦИФІКАЦІЇ (BOM) ---

@router.get("/specs")
def get_specs(db: Session = Depends(get_db), current_user: Worker = Depends(RequirePermission(Permission.VIEW_ALL_LOGS))):
    specs = db.query(BatterySpec).all()
    result = []
    for spec in specs:
        mat = db.query(Material).filter(Material.id == spec.material_id).first()
        result.append({
            "id": spec.id,
            "battery_name": spec.battery_name,
            "material_name": mat.name if mat else "Видалений матеріал",
            "unit": mat.unit if mat else "",
            "quantity_per_unit": spec.quantity_per_unit
        })
    return {"status": "success", "data": result}

@router.post("/specs")
def add_spec(data: BatterySpecCreate, db: Session = Depends(get_db), current_user: Worker = Depends(RequirePermission(Permission.VIEW_ALL_LOGS))):
    # Перевіряємо чи немає вже такої специфікації для цієї батареї
    existing = db.query(BatterySpec).filter(
        BatterySpec.battery_name == data.battery_name,
        BatterySpec.material_id == data.material_id
    ).first()

    if existing:
        existing.quantity_per_unit = data.quantity_per_unit
    else:
        spec = BatterySpec(
            battery_name=data.battery_name,
            material_id=data.material_id,
            quantity_per_unit=data.quantity_per_unit
        )
        db.add(spec)

    db.commit()
    return {"status": "success"}

from pydantic import BaseModel

class MaterialUpdate(BaseModel):
    name: str
    unit: str

@router.put("/materials/{material_id}")
def update_material(material_id: int, data: MaterialUpdate, db: Session = Depends(get_db), current_user: Worker = Depends(RequirePermission(Permission.VIEW_ALL_LOGS))):
    mat = db.query(Material).filter(Material.id == material_id).first()
    if not mat:
        raise HTTPException(status_code=404, detail="Матеріал не знайдено")

    mat.name = data.name
    mat.unit = data.unit
    db.commit()
    return {"status": "success"}