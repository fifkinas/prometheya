import logging
from typing import Optional
from datetime import timedelta
from fastapi import APIRouter, Depends, Response, Cookie
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select
from pydantic import BaseModel

from database.config import get_db
from database.models import Worker
from core.schemas import WorkerRegistration
from core.security import create_access_token, verify_token_safe, ACCESS_TOKEN_EXPIRE_MINUTES

from services.auth_service import process_registration, process_login, get_today_prints
from services.ws_manager import manager

logger = logging.getLogger("auth_router")
router = APIRouter(prefix="/api/v1/auth", tags=["auth"])

class LoginRequest(BaseModel):
    session_id: str
    contact_info: str
    pin_code: Optional[str] = None

COOKIE_SETTINGS = {
    "key": "worker_code",
    "httponly": True,
    "secure": False,  # Обов'язково зміни на True, коли піднімеш HTTPS на сервері!
    "samesite": "lax",
    "path": "/",
    "max_age": ACCESS_TOKEN_EXPIRE_MINUTES * 60
}

@router.post("/register")
async def register_worker(data: WorkerRegistration, response: Response, db: AsyncSession = Depends(get_db)):
    worker = await process_registration(data, db)

    access_token = create_access_token(
        data={"sub": worker.unique_code},
        expires_delta=timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES)
    )
    response.set_cookie(value=access_token, **COOKIE_SETTINGS)

    return {"status": "success", "worker_name": worker.full_name, "worker_id": worker.unique_code, "role": worker.system_role}

@router.post("/login")
async def login_worker(data: LoginRequest, response: Response, db: AsyncSession = Depends(get_db)):
    # 🔥 ФІКС: передаємо data.session_id, щоб планшет отримав зелену галочку по вебсокету!
    worker = await process_login(data.contact_info, db, data.session_id)

    access_token = create_access_token(
        data={"sub": worker.unique_code},
        expires_delta=timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES)
    )
    response.set_cookie(value=access_token, **COOKIE_SETTINGS)

    return {"status": "success", "worker_name": worker.full_name, "worker_id": worker.unique_code, "role": worker.system_role}

@router.get("/check")
async def check_session(
        response: Response,
        session_id: Optional[str] = None,
        worker_code: Optional[str] = Cookie(default=None),
        db: AsyncSession = Depends(get_db)
):
    if not worker_code:
        return {"status": "not_authorized"}

    # М'яка перевірка: протермінований або підроблений cookie не має кидати 401.
    # Інакше фронтенд назавжди показує екран помилки замість форми реєстрації,
    # і вийти з цього стану можна лише ручним очищенням cookie у браузері.
    target_code = verify_token_safe(worker_code)

    if not target_code:
        response.delete_cookie(key="worker_code", path="/", httponly=True, samesite="lax", secure=False)
        return {"status": "not_authorized"}

    stmt = select(Worker).where(Worker.unique_code == target_code)
    result = await db.execute(stmt)
    worker = result.scalar_one_or_none()

    if worker:
        if session_id:
            try:
                today_prints = await get_today_prints(db, worker.id)
                await manager.send_auth_success(session_id, worker.unique_code, worker.full_name, today_prints)
            except Exception as e:
                logger.warning(f"WS Error: {e}")

        return {"status": "success", "worker_name": worker.full_name, "worker_id": worker.unique_code, "role": worker.system_role, "has_tg": bool(worker.tg_chat_id)}
    else:
        response.delete_cookie(key="worker_code", path="/", httponly=True, samesite="lax", secure=False)
        return {"status": "not_authorized"}

@router.post("/logout")
async def logout(response: Response):
    response.delete_cookie(key="worker_code", path="/", httponly=True, samesite="lax", secure=False)
    return {"status": "success", "message": "Вихід виконано"}