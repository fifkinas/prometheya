from fastapi import APIRouter, Depends, Response, Cookie, HTTPException
from sqlalchemy.orm import Session
from database.config import get_db
from database.models import Worker
from core.schemas import WorkerRegistration
from pydantic import BaseModel
from typing import Optional

# Импортируем нашу бизнес-логику
from services.auth_service import process_registration, process_login
from services.ws_manager import manager

router = APIRouter(prefix="/api/v1/auth", tags=["auth"])

class LoginRequest(BaseModel):
    session_id: str
    contact_info: str
    pin_code: Optional[str] = None

@router.post("/register")
async def register_worker(
        data: WorkerRegistration,
        response: Response,
        db: Session = Depends(get_db)
):
    worker = await process_registration(data, db)

    response.set_cookie(
        key="worker_code",
        value=worker.unique_code,
        httponly=True,
        secure=True,
        samesite="lax"
    )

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

    response.set_cookie(
        key="worker_code",
        value=worker.unique_code,
        httponly=True,
        secure=True,
        samesite="lax"
    )

    return {
        "status": "success",
        "worker_name": worker.full_name,
        "worker_id": worker.unique_code,
        "role": worker.system_role
    }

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