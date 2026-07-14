import os
import uuid
import httpx
import pandas as pd
import hashlib
from fastapi import APIRouter, Depends, HTTPException, BackgroundTasks, Response, Cookie
from sqlalchemy.orm import Session
from typing import List, Optional, Dict
from pydantic import BaseModel
from datetime import datetime, timedelta
from dotenv import load_dotenv

from database.config import get_db
from database.models import Worker, Shift, Attendance, WorkLog, ProductionOrder, TaskType
from core.schemas import SyncShiftRequest

# Імпортуємо внутрішню функцію для Excel
from services.excel_service import _generate_excel_response

load_dotenv()
BOT_TOKEN = os.getenv("AUTH_BOT_TOKEN")
FRONTEND_URL = os.getenv("FRONTEND_URL", "http://localhost:3000")

router = APIRouter(prefix="/api/v1/foreman", tags=["foreman"])

# ==========================================
# 2FA И ЗАЩИТА ОТ СПАМА (In-Memory)
# ==========================================
auth_sessions: Dict[str, dict] = {}
rate_limits: Dict[int, List[datetime]] = {}


class AuthRequest(BaseModel):
    foreman_code: str
    pin_code: str  # Приймаємо PIN-код від фронтенду


class WorkerResponse(BaseModel):
    id: int
    full_name: str
    system_role: str
    specialization: Optional[str] = None # <-- ДОБАВИТЬ ЭТО
    model_config = {"from_attributes": True}


class OrderResponse(BaseModel):
    id: int
    order_number: str
    description: Optional[str] = None
    model_config = {"from_attributes": True}


# ==========================================
# ФУНКЦИИ ТЕЛЕГРАМ БОТА ТА ЕКСПОРТУ
# ==========================================

async def send_tg_confirmation(chat_id: str, session_id: str, bot_token: str):
    """Фонова задача для отправки сообщения через Telegram API"""
    if not chat_id:
        return

    # Заменяем localhost на IP компа, чтобы кнопка открывалась на телефоне!
    safe_url = FRONTEND_URL.replace("localhost", "192.168.0.208")
    confirm_url = f"{safe_url}/foreman-confirm?session={session_id}"
    message = f"🔒 Запит на вхід у панель бригадира!\n\nНатисніть кнопку нижче для підтвердження:"

    # Формируем красивую кнопку под сообщением
    reply_markup = {
        "inline_keyboard": [[
            {"text": "✅ Підтвердити вхід", "url": confirm_url}
        ]]
    }

    tg_api_url = f"https://api.telegram.org/bot{bot_token}/sendMessage"
    async with httpx.AsyncClient() as client:
        try:
            await client.post(tg_api_url, json={
                "chat_id": chat_id,
                "text": message,
                "reply_markup": reply_markup
            })
        except Exception as e:
            print(f"[TG ERROR] Помилка відправки: {e}")

def get_shift_df(db: Session, shift_id: int) -> pd.DataFrame:
    """Збирає дані про виробіток за конкретну зміну у pandas DataFrame"""
    logs = db.query(WorkLog, Worker, ProductionOrder) \
        .join(Worker, WorkLog.worker_id == Worker.id) \
        .join(ProductionOrder, WorkLog.order_id == ProductionOrder.id) \
        .filter(WorkLog.shift_id == shift_id).all()

    data = []
    for log, worker, order in logs:
        data.append({
            "Працівник": worker.full_name,
            "Роль": worker.system_role.value if hasattr(worker.system_role, "value") else worker.system_role,
            "Замовлення": order.order_number,
            "Тип роботи": log.task_type.value if hasattr(log.task_type, "value") else log.task_type,
            "Кількість (шт)": log.amount
        })

    return pd.DataFrame(data)


async def send_excel_report(chat_id: str, shift_id: int, bot_token: str, db: Session):
    """Фонова задача для генерації та відправки Excel-звіту бригадиру"""
    if not chat_id:
        return

    try:
        # 1. Формуємо таблицю (DataFrame) з бази даних
        df = get_shift_df(db, shift_id)

        if df.empty:
            print(f"[TG EXCEL] Зміна #{shift_id} порожня, немає даних для Excel")
            tg_api_url = f"https://api.telegram.org/bot{bot_token}/sendMessage"
            async with httpx.AsyncClient() as client:
                await client.post(tg_api_url,
                                  json={"chat_id": chat_id, "text": f"✅ Зміну #{shift_id} закрито. Виробітку немає."})
            return

        # 2. Генеруємо файл у пам'яті
        output_buffer, file_name = _generate_excel_response(df, f"Виробіток_Зміна_{shift_id}")

        # 3. Відправляємо документ у Telegram
        tg_api_url = f"https://api.telegram.org/bot{bot_token}/sendDocument"

        async with httpx.AsyncClient() as client:
            response = await client.post(
                tg_api_url,
                data={"chat_id": chat_id, "caption": f"📊 Звіт за зміну #{shift_id} успішно збережено!"},
                files={"document": (file_name, output_buffer.getvalue(),
                                    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")}
            )

            if response.status_code == 200:
                print(f"[TG EXCEL] Звіт успешно відправлено у чат {chat_id}")
            else:
                print(f"[TG EXCEL ERROR] Помилка API Telegram: {response.text}")

    except Exception as e:
        print(f"[TG EXCEL CRITICAL ERROR] Не вдалося згенерувати/відправити звіт: {e}")


# ==========================================
# ЭНДПОИНТЫ АВТОРИЗАЦИИ (2FA)
# ==========================================

@router.post("/request-auth")
async def request_foreman_auth(payload: AuthRequest, background_tasks: BackgroundTasks, db: Session = Depends(get_db)):
    # 1. Ищем человека
    foreman = db.query(Worker).filter(Worker.unique_code == payload.foreman_code).first()
    if not foreman:
        raise HTTPException(status_code=404, detail="Невірний табельний номер")

    # 🔥 2. ЖЕСТКАЯ ПРОВЕРКА РОЛИ НА БЭКЕНДЕ 🔥
    # Если это worker, выдаем 403. Планшет покажет этот текст и НЕ ДАСТ кнопку Телеграма!
    if foreman.system_role not in ["sub_admin", "super_admin"]:
        raise HTTPException(status_code=403, detail="Доступ заборонено: потрібні права адміністратора")

    # 3. Проверяем ПИН-КОД
    hashed_input_pin = hashlib.sha256(payload.pin_code.encode()).hexdigest()
    if foreman.pin_code != hashed_input_pin and foreman.pin_code != payload.pin_code:
        raise HTTPException(status_code=403, detail="Невірний PIN-код")

    # 4. Проверяем привязку Telegram
    if not foreman.tg_chat_id:
        # ВОТ ТОЛЬКО ЗДЕСЬ планшет увидит слово "Telegram не прив'язано" и покажет кнопку!
        raise HTTPException(status_code=403, detail="Telegram не прив'язано! Зайдіть у бота та відправте /start ВАШ_КОД")

    # Защита от спама
    now = datetime.now()
    if foreman.id in rate_limits:
        rate_limits[foreman.id] = [t for t in rate_limits[foreman.id] if now - t < timedelta(minutes=30)]
    else:
        rate_limits[foreman.id] = []

    if len(rate_limits[foreman.id]) >= 5:
        raise HTTPException(status_code=429, detail="Забагато спроб! Зачекайте 30 хвилин.")

    rate_limits[foreman.id].append(now)

    # 5. Генерируем сессию и отправляем в ТГ
    session_id = str(uuid.uuid4())
    auth_sessions[session_id] = {"foreman_id": foreman.id, "status": "pending"}

    background_tasks.add_task(send_tg_confirmation, foreman.tg_chat_id, session_id, BOT_TOKEN)

    return {"status": "pending", "session_id": session_id}

@router.get("/auth-status/{session_id}")
def check_auth_status(session_id: str, response: Response, db: Session = Depends(get_db)):
    session = auth_sessions.get(session_id)
    if not session:
        raise HTTPException(status_code=404, detail="Сесія закінчилась або не знайдена")

    if session["status"] == "approved":
        foreman_id = session["foreman_id"]
        foreman = db.query(Worker).filter(Worker.id == foreman_id).first()
        if foreman:
            response.set_cookie(
                key="worker_code",
                value=foreman.unique_code,
                httponly=True,
                secure=False, # <--- ВИПРАВЛЕНО: Тепер браузер не буде видаляти кукі на звичайному HTTP!
                samesite="lax",
                max_age=21 * 24 * 60 * 60 # 21 день
            )

    return {"status": session["status"]}

# =======================================================
# НОВИЙ МАРШРУТ: Перевірка сесії при оновленні сторінки
# =======================================================
@router.get("/check-session")
def check_session(worker_code: Optional[str] = Cookie(None), db: Session = Depends(get_db)):
    # Якщо куки немає - людина не авторизована
    if not worker_code:
        return {"status": "error", "detail": "Немає збереженої сесії"}

    # Перевіряємо, чи існує такий робітник і чи він бригадир/адмін
    worker = db.query(Worker).filter(Worker.unique_code == worker_code).first()
    if not worker or worker.system_role not in ["sub_admin", "super_admin"]:
        return {"status": "error", "detail": "Сесія недійсна або немає прав"}

    return {
        "status": "success",
        "worker_id": worker.unique_code,
        "role": worker.system_role
        @router.post("/confirm-auth/{session_id}")
    }

def confirm_foreman_auth(session_id: str):
    if session_id in auth_sessions:
        auth_sessions[session_id]["status"] = "approved"
        return {"status": "success"}
    raise HTTPException(status_code=404, detail="Сесія не знайдена")

@router.get("/orders/active", response_model=List[OrderResponse])
def get_active_orders(db: Session = Depends(get_db)):
    return db.query(ProductionOrder).filter(ProductionOrder.status == "active").all()


@router.post("/sync-shift")
def sync_shift_data(payload: SyncShiftRequest, background_tasks: BackgroundTasks, db: Session = Depends(get_db)):
    foreman = db.query(Worker).filter(Worker.unique_code == payload.foreman_code).first()
    if not foreman:
        raise HTTPException(status_code=404, detail="Бригадир не знайдений")

    try:
        new_shift = Shift(date=payload.shift_date, foreman_id=foreman.id, status="closed")
        db.add(new_shift)
        db.flush()

        for att in payload.attendances:
            db.add(Attendance(
                shift_id=new_shift.id,
                worker_id=att.worker_id,
                is_present=att.is_present,
                hours=att.hours  # <--- ТЕПЕР ЗБЕРІГАЄМО ГОДИНИ
            ))

        for log in payload.work_logs:
            db.add(WorkLog(
                shift_id=new_shift.id,
                worker_id=log.worker_id,
                order_id=log.order_id,
                task_type=TaskType(log.task_type),
                amount=log.amount
            ))

        db.commit()

        # Відправляємо звіт бригадиру в Telegram без блокування сервера
        if foreman.tg_chat_id:
            background_tasks.add_task(send_excel_report, foreman.tg_chat_id, new_shift.id, BOT_TOKEN, db)

        return {"status": "success", "message": "Дані зміни успішно синхронізовані", "shift_id": new_shift.id}

    except ValueError as ve:
        db.rollback()
        print(f"[ERROR] Невірний тип завдання: {str(ve)}")
        raise HTTPException(status_code=400, detail="Помилка данных: невідомий тип роботи. Оновіть сторінку.")
    except Exception as e:
        db.rollback()
        print(f"[ERROR] Sync Shift Failed: {str(e)}")
        raise HTTPException(status_code=500, detail=f"Помилка синхронізації: {str(e)}")