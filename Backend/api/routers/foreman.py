import uuid
import httpx
from fastapi import APIRouter, Depends, HTTPException, BackgroundTasks
from sqlalchemy.orm import Session
from typing import List, Optional, Dict
from pydantic import BaseModel
from datetime import datetime, timedelta

from database.config import get_db
from database.models import Worker, Shift, Attendance, WorkLog, ProductionOrder
from core.schemas import SyncShiftRequest

router = APIRouter(prefix="/api/v1/foreman", tags=["foreman"])

# ==========================================
# 2FA И ЗАЩИТА ОТ СПАМА (In-Memory)
# ==========================================

# Хранилище сессий: { "session_uuid": {"foreman_id": 1, "status": "pending"} }
auth_sessions: Dict[str, dict] = {}
# Хранилище лимитов: { foreman_id: [datetime, datetime, ...] }
rate_limits: Dict[int, List[datetime]] = {}

class AuthRequest(BaseModel):
    foreman_code: str

# Схемы для ответов API
class WorkerResponse(BaseModel):
    id: int
    full_name: str
    system_role: str
    model_config = {"from_attributes": True}

class OrderResponse(BaseModel):
    id: int
    order_number: str
    description: Optional[str] = None
    model_config = {"from_attributes": True}

# ==========================================
# ФУНКЦИИ ТЕЛЕГРАМ БОТА
# ==========================================

async def send_tg_confirmation(chat_id: str, session_id: str, bot_token: str):
    """Фоновая задача для отправки сообщения через Telegram API"""
    if not chat_id:
        print("[TG WARNING] У бригадира не указан tg_chat_id, сообщение не отправлено.")
        return

    confirm_url = f"http://192.168.0.109:3000/foreman-confirm?session={session_id}"
    message = f"🔒 Запит на вхід у панель бригадира!\n\nДля підтвердження натисніть на посилання:\n{confirm_url}"

    tg_api_url = f"https://api.telegram.org/bot{bot_token}/sendMessage"
    async with httpx.AsyncClient() as client:
        try:
            await client.post(tg_api_url, json={"chat_id": chat_id, "text": message})
        except Exception as e:
            print(f"[TG ERROR] Помилка відправки в Telegram: {e}")


# ==========================================
# ЭНДПОИНТЫ АВТОРИЗАЦИИ (2FA)
# ==========================================

@router.post("/request-auth")
async def request_foreman_auth(payload: AuthRequest, background_tasks: BackgroundTasks, db: Session = Depends(get_db)):
    foreman = db.query(Worker).filter(Worker.unique_code == payload.foreman_code).first()
    if not foreman:
        raise HTTPException(status_code=404, detail="Невірний код")

    # 1. Проверка лимитов (макс 5 попыток за 30 минут)
    now = datetime.now()
    if foreman.id in rate_limits:
        rate_limits[foreman.id] = [t for t in rate_limits[foreman.id] if now - t < timedelta(minutes=30)]
    else:
        rate_limits[foreman.id] = []

    if len(rate_limits[foreman.id]) >= 5:
        raise HTTPException(status_code=429, detail="Забагато спроб! Зачекайте 30 хвилин.")

    rate_limits[foreman.id].append(now)

    # 2. Создание сессии
    session_id = str(uuid.uuid4())
    auth_sessions[session_id] = {"foreman_id": foreman.id, "status": "pending"}

    # 3. Отправка в Telegram
    bot_token = "ТВОЙ_ТОКЕН_БОТА" # <-- Вставь сюда токен твоего бота SeTme

    # ПРИМЕР: Пока нет tg_chat_id в БД, можешь раскомментировать это и вставить свой личный Chat ID для тестов
    # test_chat_id = "123456789"
    # background_tasks.add_task(send_tg_confirmation, test_chat_id, session_id, bot_token)

    # В будущем, когда добавишь колонку в модели:
    # background_tasks.add_task(send_tg_confirmation, foreman.tg_chat_id, session_id, bot_token)

    return {"status": "pending", "session_id": session_id}

@router.get("/auth-status/{session_id}")
def check_auth_status(session_id: str):
    session = auth_sessions.get(session_id)
    if not session:
        raise HTTPException(status_code=404, detail="Сесія закінчилась або не знайдена")
    return {"status": session["status"]}

@router.post("/confirm-auth/{session_id}")
def confirm_foreman_auth(session_id: str):
    if session_id in auth_sessions:
        auth_sessions[session_id]["status"] = "approved"
        return {"status": "success"}
    raise HTTPException(status_code=404, detail="Сесія не знайдена")


# ==========================================
# ОСНОВНЫЕ ЭНДПОИНТЫ ДАШБОРДА
# ==========================================

@router.get("/workers", response_model=List[WorkerResponse])
def get_workers(db: Session = Depends(get_db)):
    """Получить список всех сотрудников для отметки явки на смену."""
    return db.query(Worker).all()

@router.get("/orders/active", response_model=List[OrderResponse])
def get_active_orders(db: Session = Depends(get_db)):
    """Получить список активных заказов производства."""
    return db.query(ProductionOrder).filter(ProductionOrder.status == "active").all()

@router.post("/sync-shift")
def sync_shift_data(payload: SyncShiftRequest, db: Session = Depends(get_db)):
    """Транзакционная синхронизация пакета данных за день."""
    foreman = db.query(Worker).filter(Worker.unique_code == payload.foreman_code).first()
    if not foreman:
        raise HTTPException(status_code=404, detail="Бригадир не найден")

    try:
        new_shift = Shift(date=payload.shift_date, foreman_id=foreman.id, status="closed")
        db.add(new_shift)
        db.flush()

        for att in payload.attendances:
            db.add(Attendance(shift_id=new_shift.id, worker_id=att.worker_id, is_present=att.is_present))

        for log in payload.work_logs:
            db.add(WorkLog(shift_id=new_shift.id, worker_id=log.worker_id, order_id=log.order_id, task_type=log.task_type, amount=log.amount))

        db.commit()
        return {"status": "success", "message": "Данные смены успешно синхронизированы", "shift_id": new_shift.id}

    except Exception as e:
        db.rollback()
        print(f"[ERROR] Sync Shift Failed: {str(e)}")
        raise HTTPException(status_code=500, detail=f"Ошибка синхронизации: {str(e)}")