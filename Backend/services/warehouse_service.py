# services/warehouse_service.py
from fastapi import HTTPException, BackgroundTasks
from sqlalchemy.orm import Session

from database.models import Material, MaterialTransaction, BatterySpec, Worker
from core.schemas import MaterialCreate, MaterialTxCreate, BatterySpecCreate
from services.telegram_service import send_warehouse_confirmation

def get_all_materials(db: Session):
    """Повертає список всіх матеріалів на складі."""
    return db.query(Material).all()

def create_new_material(db: Session, data: MaterialCreate):
    """Створює новий матеріал."""
    existing = db.query(Material).filter(Material.name == data.name).first()
    if existing:
        raise HTTPException(status_code=400, detail="Такий матеріал вже існує")

    new_mat = Material(name=data.name, unit=data.unit, current_stock=data.initial_stock)
    db.add(new_mat)
    db.commit()
    db.refresh(new_mat)
    return new_mat

def process_transaction(db: Session, data: MaterialTxCreate, background_tasks: BackgroundTasks) -> float:
    """Обробляє прихід/розхід матеріалу та смикає Телеграм-сповіщення."""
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

    # МАГІЯ ТЕЛЕГРАМУ: Якщо це видача і вказано бригадира
    if data.tx_type == 'OUT' and data.target_foreman_id:
        foreman = db.query(Worker).filter(Worker.id == data.target_foreman_id).first()
        if foreman and foreman.tg_chat_id:
            # Беремо abs(amount), бо при OUT воно від'ємне
            background_tasks.add_task(
                send_warehouse_confirmation,
                foreman.tg_chat_id,
                tx.id,
                mat.name,
                abs(data.amount)
            )

    return mat.current_stock

def get_all_specs(db: Session) -> list[dict]:
    """Формує список специфікацій (BOM)."""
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
    return result

def create_or_update_spec(db: Session, data: BatterySpecCreate):
    """Створює або оновлює специфікацію для батареї."""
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

def update_material_info(db: Session, material_id: int, data):
    """Оновлює назву або одиниці виміру матеріалу."""
    mat = db.query(Material).filter(Material.id == material_id).first()
    if not mat:
        raise HTTPException(status_code=404, detail="Матеріал не знайдено")

    mat.name = data.name
    mat.unit = data.unit
    db.commit()