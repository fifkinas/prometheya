import os
from datetime import datetime, timedelta
from enum import Enum
from fastapi import HTTPException, Header, Depends, Cookie
from passlib.context import CryptContext
import jwt
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select

from database.config import get_db
from database.models import Worker

# Секрети (повинні бути в .env)
SECRET_KEY = os.getenv("JWT_SECRET_KEY", "super-secret-production-key-change-me")
ALGORITHM = "HS256"
ACCESS_TOKEN_EXPIRE_MINUTES = 60 * 24 * 30  # 30 днів

# Налаштування Bcrypt для хешування паролів та PIN-кодів
pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")

class Permission(str, Enum):
    PRINT_LABELS = "print_labels"
    VIEW_OWN_LOGS = "view_own_logs"
    VIEW_ALL_LOGS = "view_all_logs"
    DOWNLOAD_EXCEL = "download_excel"
    REGISTER_WORKERS = "register_workers"
    DELETE_WORKERS = "delete_workers"
    SUBMIT_REPORTS = "submit_reports"
    MANAGE_SYSTEM = "manage_system"

ROLE_PERMISSIONS = {
    "worker": [Permission.PRINT_LABELS],
    "sub_admin": [
        Permission.PRINT_LABELS, Permission.VIEW_OWN_LOGS, Permission.VIEW_ALL_LOGS,
        Permission.DOWNLOAD_EXCEL, Permission.REGISTER_WORKERS, Permission.DELETE_WORKERS,
        Permission.SUBMIT_REPORTS
    ],
    "super_admin": [
        Permission.PRINT_LABELS, Permission.VIEW_ALL_LOGS, Permission.DOWNLOAD_EXCEL,
        Permission.REGISTER_WORKERS, Permission.DELETE_WORKERS, Permission.SUBMIT_REPORTS,
        Permission.MANAGE_SYSTEM
    ],
    "shift_supervisor": [
        Permission.PRINT_LABELS, Permission.VIEW_ALL_LOGS, Permission.DOWNLOAD_EXCEL,
        Permission.SUBMIT_REPORTS
    ]
}

def verify_password(plain_password: str, hashed_password: str) -> bool:
    return pwd_context.verify(plain_password, hashed_password)

def get_password_hash(password: str) -> str:
    return pwd_context.hash(password)

def create_access_token(data: dict, expires_delta: timedelta | None = None) -> str:
    to_encode = data.copy()
    expire = datetime.utcnow() + (expires_delta if expires_delta else timedelta(minutes=15))
    to_encode.update({"exp": expire})
    return jwt.encode(to_encode, SECRET_KEY, algorithm=ALGORITHM)

def verify_token(token: str) -> str:
    """Сувора перевірка: кидає 401. Використовується там, де доступ обов'язковий."""
    try:
        payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
    except jwt.ExpiredSignatureError:
        raise HTTPException(status_code=401, detail="Час дії токена вичерпано")
    except jwt.PyJWTError:
        raise HTTPException(status_code=401, detail="Недійсний токен")

    sub = payload.get("sub")
    if not sub:
        raise HTTPException(status_code=401, detail="Недійсний токен")
    return sub


def verify_token_safe(token: str | None) -> str | None:
    """
    М'яка перевірка: повертає None замість винятку.

    Потрібна там, де протермінований або підроблений cookie не повинен блокувати
    користувача назавжди: викликач має змогу стерти cookie й показати форму входу.
    Раніше verify_token кидав виняток у таких місцях, через що гілка очищення
    cookie ставала недосяжною і форма реєстрації більше ніколи не з'являлася.
    """
    if not token:
        return None
    try:
        payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
    except jwt.PyJWTError:
        return None
    return payload.get("sub") or None

async def get_current_user(
        admin_code: str = Header(None, alias="admin-code"),
        worker_code: str = Cookie(None),
        db: AsyncSession = Depends(get_db)
) -> Worker:
    target_code = None

    if worker_code:
        target_code = verify_token(worker_code)
    elif admin_code:
        target_code = admin_code
    else:
        raise HTTPException(status_code=401, detail="Код доступу не надано")

    stmt = select(Worker).where(Worker.unique_code == target_code)
    result = await db.execute(stmt)
    user = result.scalar_one_or_none()

    if not user:
        raise HTTPException(status_code=401, detail="Невірний код доступу")

    if user.system_role in ["sub_admin", "super_admin", "shift_supervisor"] and not user.tg_chat_id:
        raise HTTPException(status_code=403, detail="БЕЗПЕКА: Профіль керівника має бути в Telegram!")

    return user

class RequirePermission:
    def __init__(self, required_permission: Permission):
        self.required_permission = required_permission

    async def __call__(self, user: Worker = Depends(get_current_user)):
        user_permissions = ROLE_PERMISSIONS.get(user.system_role, [])
        if self.required_permission not in user_permissions:
            raise HTTPException(status_code=403, detail=f"Відмова в доступі. Потрібне право: {self.required_permission.value}")
        return user