from fastapi import APIRouter, Depends, Response, Cookie
from pydantic import BaseModel
from sqlalchemy.orm import Session
from sqlalchemy.exc import IntegrityError

from database.config import SessionLocal
from database.models import Worker
from core.schemas import WorkerRegistration
from core.crud import get_next_worker_code, get_worker_by_contact

# Импортируем твой менеджер WebSocket соединений.
# Убедись, что путь и название переменной совпадают с твоими!
from api.routers.websocket import manager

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
    # 1. Защита от дублей: проверяем, нет ли уже такого email или телефона
    existing_worker = db.query(Worker).filter(
        (Worker.email == data.email) | (Worker.phone == data.phone)
    ).first()

    if existing_worker:
        return {"status": "error", "message": "Сотрудник с такой почтой или телефоном уже существует"}

    try:
        # 2. Генерируем следующий личный номер (001, 002...)
        new_code = get_next_worker_code(db)

        # 3. Создаем запись
        new_worker = Worker(
            full_name=data.full_name,
            email=data.email,
            phone=data.phone,
            unique_code=new_code
        )
        db.add(new_worker)
        db.commit()
        db.refresh(new_worker)

        # 4. Устанавливаем защищенную Cookie в браузер телефона (на 1 год)
        response.set_cookie(
            key="worker_code",
            value=new_worker.unique_code,
            max_age=31536000,
            httponly=True,  # Запрещает чтение куки через JS (защита от XSS)
            samesite="lax"  # Разрешает отправку куки в рамках локальной сети
        )

        # 5. КРИТИЧЕСКИЙ ШАГ: Пинаем планшет
        # Отправляем по сокету команду, что авторизация пройдена
        await manager.send_auth_success(data.session_id, new_worker.unique_code)

        return {
            "status": "success",
            "worker_id": new_worker.unique_code
        }

    except IntegrityError:
        db.rollback()
        return {"status": "error", "message": "Ошибка БД: нарушение уникальности данных"}
    except Exception as e:
        db.rollback()
        return {"status": "error", "message": str(e)}


# Схема для получения данных с телефона
class LoginRequest(BaseModel):
    session_id: str
    contact_info: str  # Сюда прилетит либо номер телефона, либо email


@router.post("/login")
async def login_worker(
    data: LoginRequest,
    response: Response, # ДОБАВИЛИ RESPONSE ДЛЯ COOKIE!
    db: Session = Depends(get_db)
):
    # 1. Ищем рабочего (теперь функция ищет и по email, и по телефону)
    worker = get_worker_by_contact(db, data.contact_info)

    if not worker:
        return {
            "status": "error",
            "message": "Сотрудник не найден. Проверьте данные или зарегистрируйтесь."
        }

    # 2. Устанавливаем куку, чтобы телефон запомнил вход!
    response.set_cookie(
        key="worker_code",
        value=worker.unique_code,
        max_age=31536000,
        httponly=True,
        samesite="lax"
    )

    try:
        # 3. Пинаем планшет (используем ТОТ ЖЕ метод, что и в регистрации)
        # Убедись, что глобальный manager импортирован в начале файла!
        await manager.send_auth_success(data.session_id, worker.unique_code)

        return {
            "status": "success",
            "worker_name": worker.full_name,
            "worker_id": worker.unique_code
        }
    except Exception as e:
        return {"status": "error", "message": f"Ошибка связи с планшетом: {e}"}

@router.get("/check")
async def check_session(
        session_id: str,
        response: Response,  # Добавил response для возможности удалять плохие куки
        worker_code: str | None = Cookie(default=None),
        db: Session = Depends(get_db)
):
    # 1. Если куки нет — новый телефон
    if not worker_code:
        return {"status": "not_authorized"}

    # 2. Ищем рабочего по куке
    worker = db.query(Worker).filter(Worker.unique_code == worker_code).first()

    # 3. Если рабочий найден (вернулся на следующий день)
    if worker:
        # ПИНАЕМ ПЛАНШЕТ: Автоматически переводим его на экран выбора роли
        await manager.send_auth_success(session_id, worker.unique_code)

        return {
            "status": "success",
            "worker_name": worker.full_name
        }
    else:
        # 4. Зачистка: кука есть, но рабочего удалили из БД.
        # Удаляем невалидную куку, чтобы телефон запросил новую регистрацию.
        response.delete_cookie("worker_code")
        return {"status": "not_authorized"}