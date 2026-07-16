from fastapi import APIRouter, Depends, Response, Cookie, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session
from sqlalchemy.exc import IntegrityError
import hashlib # Для базового хеширования PIN-кодов

from database.config import SessionLocal
from database.models import Worker
from core.schemas import WorkerRegistration # Убедись, что добавил pin_code в эту схему!
from core.crud import get_next_worker_code, get_worker_by_contact
from services.ws_manager import manager
from typing import Optional

router = APIRouter(prefix="/api/v1/auth", tags=["auth"])

def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()

# Простая функция для защиты PIN-кодов (чтобы не хранить в открытом виде)
def hash_pin(pin: str) -> str:
    return hashlib.sha256(pin.encode()).hexdigest()

@router.post("/register")
async def register_worker(
        data: WorkerRegistration,
        response: Response,
        db: Session = Depends(get_db)
):
    existing_worker = db.query(Worker).filter(
        (Worker.email == data.email) | (Worker.phone == data.phone)
    ).first()

    if existing_worker:
        return {"status": "error", "message": "Співробітник з такою поштою або телефоном вже існує"}

    try:
        new_code = get_next_worker_code(db)

        new_worker = Worker(
            full_name=data.full_name,
            email=data.email,
            phone=data.phone,
            unique_code=new_code,
            pin_code=hash_pin(data.pin_code) # Хешируем PIN перед сохранением
        )
        db.add(new_worker)
        db.commit()
        db.refresh(new_worker)

        # СЕКЬЮРИТИ: Убрали 10 лет, теперь cookie сессионная (до закрытия вкладки) + защита
        response.set_cookie(
            key="worker_code",
            value=new_worker.unique_code,
            httponly=True,
            secure=True, # Только HTTPS (если есть)
            samesite="lax"
        )

        if hasattr(data, 'session_id') and data.session_id:
            await manager.send_auth_success(data.session_id, new_worker.unique_code, new_worker.full_name)

        return {
            "status": "success",
            "worker_name": new_worker.full_name,
            "worker_id": new_worker.unique_code,
            "role": new_worker.system_role
        }

    except IntegrityError:
        db.rollback()
        return {"status": "error", "message": "Помилка БД: порушення унікальності"}

class LoginRequest(BaseModel):
    session_id: str
    contact_info: str
    pin_code: Optional[str] = None

@router.post("/login")
async def login_worker(
        data: LoginRequest,
        response: Response,
        db: Session = Depends(get_db)
):
    worker = get_worker_by_contact(db, data.contact_info)

    if not worker:
        return {"status": "error", "message": "Користувача не знайдено"}

    # 🔥 СЕКЬЮРИТИ: Проверяем PIN-код ТОЛЬКО у руководства!
    if worker.system_role in ["sub_admin", "super_admin"]:
        if not data.pin_code:
            return {"status": "error", "message": "Введіть PIN-код!"}

        if worker.pin_code != hash_pin(data.pin_code) and worker.pin_code != data.pin_code:
            return {"status": "error", "message": "Невірний PIN-код!"}

    # Обычные работяги (worker) пролетают без проверки PIN-кода
    response.set_cookie(
        key="worker_code",
        value=worker.unique_code,
        httponly=True,
        secure=True,
        samesite="lax"
    )

    try:
        if data.session_id:
            await manager.send_auth_success(data.session_id, worker.unique_code, worker.full_name)

        return {
            "status": "success",
            "worker_name": worker.full_name,
            "worker_id": worker.unique_code,
            "role": worker.system_role
        }
    except Exception as e:
        return {"status": "error", "message": f"Помилка зв'язку з планшетом: {e}"}

@router.get("/check")
async def check_session(
        session_id: str,
        response: Response,
        worker_code: str | None = Cookie(default=None),
        db: Session = Depends(get_db)
):
    if not worker_code:
        return {"status": "not_authorized"}

    worker = db.query(Worker).filter(Worker.unique_code == worker_code).first()

    if worker:
        if session_id:
            await manager.send_auth_success(session_id, worker.unique_code, worker.full_name)

        return {
            "status": "success",
            "worker_name": worker.full_name,
            "worker_id": worker.unique_code,
            "role": worker.system_role
        }
    else:
        response.delete_cookie("worker_code")
        return {"status": "not_authorized"}