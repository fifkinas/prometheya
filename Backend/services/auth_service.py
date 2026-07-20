import hashlib
from sqlalchemy.orm import Session
from sqlalchemy.exc import IntegrityError
from fastapi import HTTPException
from database.models import Worker
from core.schemas import WorkerRegistration
from core.crud import get_next_worker_code, get_worker_by_contact
from services.ws_manager import manager

# Утилита изолирована
def hash_pin(pin: str) -> str:
    return hashlib.sha256(pin.encode()).hexdigest()

async def process_registration(data: WorkerRegistration, db: Session) -> Worker:
    existing_worker = db.query(Worker).filter(
        (Worker.email == data.email) | (Worker.phone == data.phone)
    ).first()

    if existing_worker:
        raise HTTPException(status_code=400, detail="Співробітник з такою поштою або телефоном вже існує")

    try:
        new_code = get_next_worker_code(db)
        new_worker = Worker(
            full_name=data.full_name,
            email=data.email,
            phone=data.phone,
            unique_code=new_code,
            pin_code=hash_pin(data.pin_code)
        )
        db.add(new_worker)
        db.commit()
        db.refresh(new_worker)

        if hasattr(data, 'session_id') and data.session_id:
            await manager.send_auth_success(data.session_id, new_worker.unique_code, new_worker.full_name)

        return new_worker

    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=400, detail="Помилка БД: порушення унікальності")

async def process_login(session_id: str, contact_info: str, pin_code: str | None, db: Session) -> Worker:
    worker = get_worker_by_contact(db, contact_info)

    if not worker:
        raise HTTPException(status_code=404, detail="Користувача не знайдено")

    # СЕКЬЮРИТИ: Проверяем PIN-код ТОЛЬКО у руководства!
    if worker.system_role in ["sub_admin", "super_admin"]:
        if not pin_code:
            raise HTTPException(status_code=400, detail="Введіть PIN-код!")

        if worker.pin_code != hash_pin(pin_code) and worker.pin_code != pin_code:
            raise HTTPException(status_code=403, detail="Невірний PIN-код!")

    try:
        if session_id:
            await manager.send_auth_success(session_id, worker.unique_code, worker.full_name)
        return worker
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Помилка зв'язку з планшетом: {e}")