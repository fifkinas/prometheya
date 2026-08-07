import os
from datetime import datetime, timedelta, timezone
from enum import Enum
from fastapi import HTTPException, Depends, Cookie
import jwt
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select

from database.config import get_db
from database.models import Worker
# Хешування живе в окремому модулі без залежностей — його ділять застосунок
# і Telegram-бот. Реекспорт лишається заради сумісності викликів.
from core.passwords import hash_secret, verify_secret

# Ключ підпису токенів. Раніше тут стояло значення за замовчуванням просто в коді —
# отже, будь-хто з доступом до репозиторію міг підробити токен на будь-який
# табельний номер. Тепер без JWT_SECRET_KEY застосунок не стартує взагалі.
SECRET_KEY = os.getenv("JWT_SECRET_KEY", "").strip()
if not SECRET_KEY:
    raise RuntimeError(
        "КРИТИЧНА ПОМИЛКА: змінна JWT_SECRET_KEY не задана. "
        "Згенеруйте ключ (`openssl rand -hex 32`) і додайте його в GitHub Secrets."
    )
if len(SECRET_KEY) < 32:
    raise RuntimeError("КРИТИЧНА ПОМИЛКА: JWT_SECRET_KEY закороткий — потрібно щонайменше 32 символи.")

ALGORITHM = "HS256"

# Термін життя сесії. Було 30 днів — надто довго для облікового запису,
# який дає доступ до зарплатних даних.
ACCESS_TOKEN_EXPIRE_MINUTES = int(os.getenv("ACCESS_TOKEN_EXPIRE_MINUTES", 60 * 12))

# Прапорці cookie. secure=True вмикається однією змінною, коли на заводі
# з'явиться HTTPS; поки що лишається вимкненим свідомо.
COOKIE_SECURE = os.getenv("COOKIE_SECURE", "false").lower() in ("1", "true", "yes")
COOKIE_SAMESITE = os.getenv("COOKIE_SAMESITE", "lax")

COOKIE_PARAMS = {
    "key": "worker_code",
    "httponly": True,
    "secure": COOKIE_SECURE,
    "samesite": COOKIE_SAMESITE,
    "path": "/",
}

class Permission(str, Enum):
    PRINT_LABELS = "print_labels"
    VIEW_OWN_LOGS = "view_own_logs"
    VIEW_ALL_LOGS = "view_all_logs"
    DOWNLOAD_EXCEL = "download_excel"
    REGISTER_WORKERS = "register_workers"
    DELETE_WORKERS = "delete_workers"
    SUBMIT_REPORTS = "submit_reports"
    # Зміна залишків і довідників складу. Раніше запис у склад був захищений
    # правом на ЧИТАННЯ (VIEW_ALL_LOGS), тому керівник зміни міг правити залишки.
    MANAGE_WAREHOUSE = "manage_warehouse"
    MANAGE_SYSTEM = "manage_system"

# Ролі, для яких обов'язкова прив'язка Telegram (другий фактор).
MANAGEMENT_ROLES = ("sub_admin", "super_admin", "shift_supervisor", "director", "hr")

ROLE_PERMISSIONS = {
    "worker": [Permission.PRINT_LABELS, Permission.VIEW_OWN_LOGS],
    "sub_admin": [
        Permission.PRINT_LABELS, Permission.VIEW_OWN_LOGS, Permission.VIEW_ALL_LOGS,
        Permission.DOWNLOAD_EXCEL, Permission.REGISTER_WORKERS, Permission.DELETE_WORKERS,
        Permission.SUBMIT_REPORTS
    ],
    "super_admin": [
        Permission.PRINT_LABELS, Permission.VIEW_OWN_LOGS, Permission.VIEW_ALL_LOGS,
        Permission.DOWNLOAD_EXCEL, Permission.REGISTER_WORKERS, Permission.DELETE_WORKERS,
        Permission.SUBMIT_REPORTS, Permission.MANAGE_WAREHOUSE, Permission.MANAGE_SYSTEM
    ],
    # REGISTER_WORKERS is deliberate: a shift supervisor already edits any
    # shift's attendance, so denying them the ability to add the person they
    # are marking present made no sense — it forced every new hire through the
    # tablet QR flow, which needs the worker's own phone to be present.
    "shift_supervisor": [
        Permission.PRINT_LABELS, Permission.VIEW_OWN_LOGS, Permission.VIEW_ALL_LOGS,
        Permission.DOWNLOAD_EXCEL, Permission.SUBMIT_REPORTS, Permission.REGISTER_WORKERS
    ],
    # Ролі director і hr зустрічалися в даних і у фільтрах запитів, але запису
    # в ROLE_PERMISSIONS не мали. `.get(role, [])` мовчки повертав порожній
    # список, тож такі користувачі отримували 403 на кожному захищеному маршруті.
    "director": [
        Permission.PRINT_LABELS, Permission.VIEW_OWN_LOGS, Permission.VIEW_ALL_LOGS,
        Permission.DOWNLOAD_EXCEL, Permission.REGISTER_WORKERS, Permission.DELETE_WORKERS,
        Permission.SUBMIT_REPORTS, Permission.MANAGE_WAREHOUSE, Permission.MANAGE_SYSTEM
    ],
    "hr": [
        Permission.VIEW_OWN_LOGS, Permission.VIEW_ALL_LOGS,
        Permission.DOWNLOAD_EXCEL, Permission.REGISTER_WORKERS
    ],
}

def verify_password(plain_password: str, hashed_password: str) -> bool:
    return verify_secret(plain_password, hashed_password)

def get_password_hash(password: str) -> str:
    return hash_secret(password)

def create_access_token(data: dict, expires_delta: timedelta | None = None) -> str:
    to_encode = data.copy()
    # timezone.utc, а не datetime.utcnow(): останній повертає наївний час
    # і в Python 3.12 позначений застарілим.
    expire = datetime.now(timezone.utc) + (expires_delta if expires_delta else timedelta(minutes=15))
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
        worker_code: str = Cookie(None),
        db: AsyncSession = Depends(get_db)
) -> Worker:
    """
    Єдиний спосіб визначити користувача — підписана cookie.

    Раніше приймався ще й заголовок `admin-code` із сирим табельним номером.
    Номери видаються послідовно (001, 002, ...), тобто `curl -H 'admin-code: 001'`
    давав повні права super_admin без жодного пароля, в обхід JWT, PIN
    і Telegram-2FA. Цей шлях прибрано повністю.
    """
    if not worker_code:
        raise HTTPException(status_code=401, detail="Потрібна авторизація")

    target_code = verify_token(worker_code)

    stmt = select(Worker).where(Worker.unique_code == target_code)
    result = await db.execute(stmt)
    user = result.scalar_one_or_none()

    if not user:
        raise HTTPException(status_code=401, detail="Сесія недійсна")

    if user.system_role in MANAGEMENT_ROLES and not user.tg_chat_id:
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