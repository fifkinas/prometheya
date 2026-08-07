import logging
from typing import Optional
from datetime import timedelta
from fastapi import APIRouter, Depends, HTTPException, Response, Cookie
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select
from pydantic import BaseModel

from database.config import get_db
from database.models import Worker
from core.schemas import WorkerRegistration
from core.ratelimit import RateLimit
from core.security import (
    create_access_token, verify_token_safe,
    ACCESS_TOKEN_EXPIRE_MINUTES, COOKIE_PARAMS,
)

from services.auth_service import process_registration, process_login, get_today_prints
from services.ws_manager import manager

logger = logging.getLogger("auth_router")
router = APIRouter(prefix="/api/v1/auth", tags=["auth"])

# Єдиний спосіб для робітника отримати сесію — відсканувати QR з планшета.
# Раніше /login видавав токен будь-кому, хто знав чужий номер телефону:
# session_id приймався, але ніде не перевірявся.
QR_REQUIRED_DETAIL = "QR-код недійсний або застарів. Відскануйте код на планшеті ще раз."


def require_qr_session(session_id: Optional[str]) -> None:
    if not manager.get_valid_session(session_id):
        raise HTTPException(status_code=401, detail=QR_REQUIRED_DETAIL)


class LoginRequest(BaseModel):
    session_id: str
    contact_info: str
    pin_code: Optional[str] = None

# Прапорці беруться з core.security (керуються змінною COOKIE_SECURE),
# щоб увімкнути secure одним перемикачем після переходу на HTTPS.
COOKIE_SETTINGS = {**COOKIE_PARAMS, "max_age": ACCESS_TOKEN_EXPIRE_MINUTES * 60}

# Для видалення cookie прапорці мають збігатися з тими, з якими її встановили,
# інакше браузер не вважає це тією самою cookie і не прибирає її.
COOKIE_DELETE_PARAMS = {k: v for k, v in COOKIE_PARAMS.items() if k != "key"}

@router.post("/register", dependencies=[Depends(RateLimit("auth_register", limit=20, window=3600))])
async def register_worker(data: WorkerRegistration, response: Response, db: AsyncSession = Depends(get_db)):
    # Перевіряємо QR ДО створення запису: інакше невдала спроба лишала б
    # у базі напівживого працівника з виданим табельним номером.
    require_qr_session(data.session_id)

    worker = await process_registration(data, db)

    access_token = create_access_token(
        data={"sub": worker.unique_code},
        expires_delta=timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES)
    )
    response.set_cookie(value=access_token, **COOKIE_SETTINGS)

    return {"status": "success", "worker_name": worker.full_name, "worker_id": worker.unique_code, "role": worker.system_role}

@router.post("/login", dependencies=[Depends(RateLimit("auth_login", limit=30, window=600))])
async def login_worker(data: LoginRequest, response: Response, db: AsyncSession = Depends(get_db)):
    require_qr_session(data.session_id)

    worker = await process_login(data.contact_info, db, data.session_id)

    access_token = create_access_token(
        data={"sub": worker.unique_code},
        expires_delta=timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES)
    )
    response.set_cookie(value=access_token, **COOKIE_SETTINGS)

    return {"status": "success", "worker_name": worker.full_name, "worker_id": worker.unique_code, "role": worker.system_role}

@router.get("/check", dependencies=[Depends(RateLimit("auth_check", limit=240, window=600))])
async def check_session(
        response: Response,
        session_id: Optional[str] = None,
        worker_code: Optional[str] = Cookie(default=None),
        db: AsyncSession = Depends(get_db)
):
    # Телефон відкрив сторінку за QR-посиланням. Позначаємо сесію як
    # відскановану: далі людині може знадобитися кілька хвилин на заповнення
    # реєстрації, і 120-секундного вікна показу коду на це не вистачить.
    if session_id:
        manager.claim_session(session_id)

    if not worker_code:
        return {"status": "not_authorized"}

    # М'яка перевірка: протермінований або підроблений cookie не має кидати 401.
    # Інакше фронтенд назавжди показує екран помилки замість форми реєстрації,
    # і вийти з цього стану можна лише ручним очищенням cookie у браузері.
    target_code = verify_token_safe(worker_code)

    if not target_code:
        response.delete_cookie(key="worker_code", **COOKIE_DELETE_PARAMS)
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
        response.delete_cookie(key="worker_code", **COOKIE_DELETE_PARAMS)
        return {"status": "not_authorized"}

@router.post("/logout")
async def logout(response: Response):
    response.delete_cookie(key="worker_code", **COOKIE_DELETE_PARAMS)
    return {"status": "success", "message": "Вихід виконано"}