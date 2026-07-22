import hashlib
from sqlalchemy.orm import Session
from sqlalchemy.exc import IntegrityError
from sqlalchemy import func
from fastapi import HTTPException
from database.models import Worker
from core.schemas import WorkerRegistration
from core.crud import get_next_worker_code, get_worker_by_contact
from services.ws_manager import manager

def hash_pin(pin: str) -> str:
    return hashlib.sha256(pin.encode()).hexdigest()

async def process_registration(data: WorkerRegistration, db: Session) -> Worker:
    # 1. Перевіряємо, чи немає вже такого телефону або email у ІНШОЇ людини
    conflict_contact = db.query(Worker).filter(
        (Worker.email == data.email) | (Worker.phone == data.phone)
    ).first()

    if conflict_contact:
        raise HTTPException(status_code=400, detail="Співробітник з такою поштою або телефоном вже існує")

    # 2. SMART MERGE: Шукаємо точний збіг по ПІБ (без урахування регістру)
    existing_worker = db.query(Worker).filter(
        func.lower(Worker.full_name) == data.full_name.strip().lower()
    ).first()

    try:
        if existing_worker:
            # Якщо людина є (додана бригадиром), але контакти порожні -> ОНОВЛЮЄМО (Злиття)
            if not existing_worker.phone and not existing_worker.email:
                existing_worker.phone = data.phone
                existing_worker.email = data.email
                existing_worker.specialization = data.role
                existing_worker.unique_code = get_next_worker_code(db)
                existing_worker.pin_code = None  # Ліквідація паролів для роботяг

                db.commit()
                db.refresh(existing_worker)

                if hasattr(data, 'session_id') and data.session_id:
                    await manager.send_auth_success(data.session_id, existing_worker.unique_code, existing_worker.full_name)

                return existing_worker
            else:
                # Контакти вже є -> це або однофамілець, або він вже зареєстрований
                raise HTTPException(status_code=400, detail="Співробітник з таким ім'ям вже має обліковий запис.")

        # 3. Якщо такого ПІБ немає -> СТВОРЮЄМО НОВОГО
        new_code = get_next_worker_code(db)
        new_worker = Worker(
            full_name=data.full_name.strip(),
            email=data.email,
            phone=data.phone,
            unique_code=new_code,
            specialization=data.role,
            system_role="worker",
            pin_code=None  # Ліквідація паролів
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

    try:
        if session_id:
            await manager.send_auth_success(session_id, worker.unique_code, worker.full_name)
        return worker
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Помилка зв'язку з планшетом: {e}")