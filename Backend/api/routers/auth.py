from fastapi import APIRouter, Depends, Response, Cookie
from pydantic import BaseModel
from sqlalchemy.orm import Session
from sqlalchemy.exc import IntegrityError

from database.config import SessionLocal
from database.models import Worker
from core.schemas import WorkerRegistration
from core.crud import get_next_worker_code, get_worker_by_contact

# Используем менеджер напрямую
from services.ws_manager import manager

router = APIRouter(prefix="/api/v1/auth", tags=["auth"])


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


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
        return {"status": "error", "message": "Сотрудник с такой почтой или телефоном уже существует"}

    try:
        new_code = get_next_worker_code(db)

        new_worker = Worker(
            full_name=data.full_name,
            email=data.email,
            phone=data.phone,
            unique_code=new_code
        )
        db.add(new_worker)
        db.commit()
        db.refresh(new_worker)

        response.set_cookie(
            key="worker_code",
            value=new_worker.unique_code,
            max_age=31536000,
            httponly=True,
            samesite="lax"
        )

        if data.session_id:
            await manager.send_auth_success(data.session_id, new_worker.unique_code, new_worker.full_name)

        return {
            "status": "success",
            "worker_name": new_worker.full_name,
            "worker_id": new_worker.unique_code,
            "role": new_worker.system_role  # <-- ДОБАВЛЕНО: передаем роль на фронтенд
        }

    except IntegrityError:
        db.rollback()
        return {"status": "error", "message": "Ошибка БД: нарушение уникальности данных"}
    except Exception as e:
        db.rollback()
        return {"status": "error", "message": str(e)}


class LoginRequest(BaseModel):
    session_id: str
    contact_info: str


@router.post("/login")
async def login_worker(
        data: LoginRequest,
        response: Response,
        db: Session = Depends(get_db)
):
    worker = get_worker_by_contact(db, data.contact_info)

    if not worker:
        return {
            "status": "error",
            "message": "Сотрудник не найден. Проверьте данные или зарегистрируйтесь."
        }

    response.set_cookie(
        key="worker_code",
        value=worker.unique_code,
        max_age=31536000,
        httponly=True,
        samesite="lax"
    )

    try:
        if data.session_id:
            await manager.send_auth_success(data.session_id, worker.unique_code, worker.full_name)

        return {
            "status": "success",
            "worker_name": worker.full_name,
            "worker_id": worker.unique_code,
            "role": worker.system_role  # <-- ДОБАВЛЕНО: передаем роль на фронтенд
        }
    except Exception as e:
        return {"status": "error", "message": f"Ошибка связи с планшетом: {e}"}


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
            "role": worker.system_role  # <-- ДОБАВЛЕНО: передаем роль на фронтенд
        }
    else:
        response.delete_cookie("worker_code")
        return {"status": "not_authorized"}