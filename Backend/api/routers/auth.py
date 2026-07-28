import logging
from typing import Optional
from fastapi import APIRouter, Depends, Response, Cookie
from sqlalchemy.orm import Session
from pydantic import BaseModel

from database.config import get_db
from database.models import Worker
from core.schemas import WorkerRegistration

# Імпортуємо бізнес-логіку
from services.auth_service import process_registration, process_login
from services.ws_manager import manager

from services.auth_service import process_registration, process_login, get_today_prints

logger = logging.getLogger("auth_router")

router = APIRouter(prefix="/api/v1/auth", tags=["auth"])

class LoginRequest(BaseModel):
    session_id: str
    contact_info: str
    pin_code: Optional[str] = None

# 🔥 Опції для кук (Big Tech practice: виносимо в константу для консистентності)
# Оскільки ми працюємо локально через HTTP (192.168.0.109), secure=False.
# Коли буде повноцінний домен із HTTPS, треба змінити на secure=True.
COOKIE_SETTINGS = {
    "key": "worker_code",
    "httponly": True,
    "secure": False,
    "samesite": "lax",
    "max_age": 30 * 24 * 60 * 60  # Кука живе 30 днів
}

@router.post("/register")
async def register_worker(
        data: WorkerRegistration,
        response: Response,
        db: Session = Depends(get_db)
):
    worker = await process_registration(data, db)

    # Ставимо безпечну куку
    response.set_cookie(value=worker.unique_code, **COOKIE_SETTINGS)

    return {
        "status": "success",
        "worker_name": worker.full_name,
        "worker_id": worker.unique_code,
        "role": worker.system_role
    }


@router.post("/login")
async def login_worker(
        data: LoginRequest,
        response: Response,
        db: Session = Depends(get_db)
):
    worker = await process_login(data.session_id, data.contact_info, data.pin_code, db)

    # Ставимо безпечну куку
    response.set_cookie(value=worker.unique_code, **COOKIE_SETTINGS)

    return {
        "status": "success",
        "worker_name": worker.full_name,
        "worker_id": worker.unique_code,
        "role": worker.system_role
    }


@router.get("/check")
async def check_session(
        session_id: Optional[str] = None,
        response: Response = None,
        worker_code: Optional[str] = Cookie(default=None),
        db: Session = Depends(get_db)
):
    if not worker_code:
        return {"status": "not_authorized"}

    worker = db.query(Worker).filter(Worker.unique_code == worker_code).first()

    if worker:
        # Безпечне надсилання по WebSocket
        if session_id:
            try:
                today_prints = get_today_prints(db, worker.id) # 🔥 Рахуємо
                await manager.send_auth_success(session_id, worker.unique_code, worker.full_name, today_prints)
            except Exception as e:
                logger.warning(f"Не вдалося відправити WS повідомлення: {e}")

        return {
            "status": "success",
            "worker_name": worker.full_name,
            "worker_id": worker.unique_code,
            "role": worker.system_role,
            "has_tg": bool(worker.tg_chat_id)
        }
    else:
        # Якщо кука є, але юзера немає в БД (видалили) — чистимо "хвіст"
        if response:
            response.delete_cookie("worker_code", httponly=True, samesite="lax", secure=False)
        return {"status": "not_authorized"}


# 🔥 НОВИЙ МАРШРУТ ДЛЯ ВИХОДУ З ПРОФІЛЮ
@router.post("/logout")
async def logout(response: Response):
    """
    Правильне (безпечне) видалення куки на стороні сервера.
    """
    response.delete_cookie(
        key="worker_code",
        httponly=True,
        samesite="lax",
        secure=False
    )

    return {"status": "success", "message": "Вихід виконано"}