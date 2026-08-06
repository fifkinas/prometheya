# api/routers/warehouse.py
from fastapi import APIRouter, Depends, BackgroundTasks
from sqlalchemy.orm import Session
from pydantic import BaseModel

from database.config import get_db
from database.models import Worker
from core.schemas import MaterialCreate, MaterialTxCreate, BatterySpecCreate
from core.security import RequirePermission, Permission
from services import warehouse_service # 🔥 ПІДКЛЮЧАЄМО СЕРВІС

router = APIRouter(tags=["Warehouse"])

class MaterialUpdate(BaseModel):
    name: str
    unit: str

# --- МАТЕРІАЛИ ТА ЗАЛИШКИ ---

@router.get("/materials")
def get_materials(db: Session = Depends(get_db), current_user: Worker = Depends(RequirePermission(Permission.VIEW_ALL_LOGS))):
    return warehouse_service.get_all_materials(db)

@router.post("/materials")
def create_material(data: MaterialCreate, db: Session = Depends(get_db), current_user: Worker = Depends(RequirePermission(Permission.VIEW_ALL_LOGS))):
    new_mat = warehouse_service.create_new_material(db, data)
    return {"status": "success", "data": new_mat}

# --- ПРИХІД / РУЧНЕ СПИСАННЯ ---

@router.post("/transaction")
def add_transaction(
        data: MaterialTxCreate,
        background_tasks: BackgroundTasks,
        db: Session = Depends(get_db),
        current_user: Worker = Depends(RequirePermission(Permission.VIEW_ALL_LOGS))
):
    new_stock = warehouse_service.process_transaction(db, data, background_tasks)
    return {"status": "success", "new_stock": new_stock}

# --- СПЕЦИФІКАЦІЇ (BOM) ---

@router.get("/specs")
def get_specs(db: Session = Depends(get_db), current_user: Worker = Depends(RequirePermission(Permission.VIEW_ALL_LOGS))):
    data = warehouse_service.get_all_specs(db)
    return {"status": "success", "data": data}

@router.post("/specs")
def add_spec(data: BatterySpecCreate, db: Session = Depends(get_db), current_user: Worker = Depends(RequirePermission(Permission.VIEW_ALL_LOGS))):
    warehouse_service.create_or_update_spec(db, data)
    return {"status": "success"}

@router.put("/materials/{material_id}")
def update_material(material_id: int, data: MaterialUpdate, db: Session = Depends(get_db), current_user: Worker = Depends(RequirePermission(Permission.VIEW_ALL_LOGS))):
    warehouse_service.update_material_info(db, material_id, data)
    return {"status": "success"}