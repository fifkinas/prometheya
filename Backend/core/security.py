import os
from datetime import UTC, datetime, timedelta
from enum import Enum

import jwt
from fastapi import Cookie, Depends, HTTPException, Request
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select

# Hashing lives in a separate, dependency-free module shared by the application
# and the Telegram bot. The re-export stays for call-site compatibility.
from core.netpolicy import WORKERS_LAN_ONLY_DETAIL, connection_on_factory_lan
from core.passwords import hash_secret, verify_secret
from database.config import get_db
from database.models import Worker

# The token signing key. This used to have a default value right there in the code --
# so anyone with access to the repository could forge a token for any payroll
# number. The application now refuses to start at all without JWT_SECRET_KEY.
SECRET_KEY = os.getenv("JWT_SECRET_KEY", "").strip()
if not SECRET_KEY:
    raise RuntimeError(
        "КРИТИЧНА ПОМИЛКА: змінна JWT_SECRET_KEY не задана. "
        "Згенеруйте ключ (`openssl rand -hex 32`) і додайте його в GitHub Secrets."
    )
if len(SECRET_KEY) < 32:
    raise RuntimeError(
        "КРИТИЧНА ПОМИЛКА: JWT_SECRET_KEY закороткий — потрібно щонайменше 32 символи."
    )

ALGORITHM = "HS256"

# Worker session lifetime. It was 30 days for everyone -- far too long for an
# account that grants access to payroll data; a worker re-scans the QR anyway.
ACCESS_TOKEN_EXPIRE_MINUTES = int(os.getenv("ACCESS_TOKEN_EXPIRE_MINUTES", 60 * 12))

# Password + Telegram 2FA holders keep their session much longer (owner
# decision, 2026-08-15): the director and foremen had to log in again every
# single morning. Their credential is strong, and token_version still revokes
# every outstanding cookie the moment a role changes.
MANAGEMENT_SESSION_EXPIRE_MINUTES = int(
    os.getenv("MANAGEMENT_SESSION_EXPIRE_MINUTES", 60 * 24 * 30)
)

# Cookie flags. secure=True is switched on with a single variable once the plant
# has HTTPS; for now it stays off deliberately.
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
    # Changing warehouse stock and catalogues. Writing to the warehouse used to be
    # protected by a READ permission (VIEW_ALL_LOGS), so a shift supervisor could edit stock.
    MANAGE_WAREHOUSE = "manage_warehouse"
    MANAGE_SYSTEM = "manage_system"
    # Opens the Control Panel («Панель керування») route. Granted by role to
    # super_admin/director and per-person via workers.is_elite — the "elite
    # foreman" mechanism. Deliberately NOT bundled into MANAGE_SYSTEM: an
    # elite foreman may open the panel yet still cannot touch the audit log
    # or system settings.
    ACCESS_CONTROL_PANEL = "access_control_panel"


# Ukrainian labels for the rights viewer («Системні ролі» in the control
# panel). Lives beside the enum so the structural test can catch a new
# Permission added without a label — an unlabeled right would render as its
# raw English code in the director's panel.
PERMISSION_LABELS = {
    Permission.PRINT_LABELS: "Друкує етикетки",
    Permission.VIEW_OWN_LOGS: "Бачить власний виробіток",
    Permission.VIEW_ALL_LOGS: "Бачить явку і виробіток усіх, коригує явку",
    Permission.DOWNLOAD_EXCEL: "Завантажує Excel-звіти",
    Permission.REGISTER_WORKERS: "Додає нових працівників",
    Permission.DELETE_WORKERS: "Видаляє працівників",
    Permission.SUBMIT_REPORTS: "Здає звіти змін (панель бригадира)",
    Permission.MANAGE_WAREHOUSE: "Керує складом і матеріалами",
    Permission.MANAGE_SYSTEM: "Керує системою: посади, налаштування, скидання явки за день",
    Permission.ACCESS_CONTROL_PANEL: "Відкриває панель керування",
}

# Roles for which a linked Telegram account is mandatory (the second factor).
MANAGEMENT_ROLES = ("sub_admin", "super_admin", "shift_supervisor", "director", "hr")

# Roles that hold a password + Telegram 2FA and may work off the factory LAN.
# `senior` («старший зварник/паяльщик») is deliberately here but NOT in
# MANAGEMENT_ROLES: seniors log in like management, yet they stay line workers
# everywhere else — «авто-явка» default rows, no elite/control-panel, absent from
# «Статуси бригадирів» and management broadcasts.
PASSWORD_2FA_ROLES = (*MANAGEMENT_ROLES, "senior")


def session_expire_minutes(system_role: str) -> int:
    """
    How long a freshly minted session lives, by role.

    Only plain workers get the short lifetime («щоб тільки worker викидало»):
    their sole credential is a QR scan on the factory floor, so the cookie is
    cheap to reissue and dangerous to keep. Everyone who logged in with a
    password + Telegram keeps the long session. Both the JWT expiry and the
    cookie max_age MUST come from here, or the browser and the token disagree
    about when the login died.
    """
    if system_role in PASSWORD_2FA_ROLES:
        return MANAGEMENT_SESSION_EXPIRE_MINUTES
    return ACCESS_TOKEN_EXPIRE_MINUTES


ROLE_PERMISSIONS = {
    "worker": [Permission.PRINT_LABELS, Permission.VIEW_OWN_LOGS],
    # A senior's rights are a worker's rights — the role exists only to carry
    # the password login (see PASSWORD_2FA_ROLES).
    "senior": [Permission.PRINT_LABELS, Permission.VIEW_OWN_LOGS],
    "sub_admin": [
        Permission.PRINT_LABELS,
        Permission.VIEW_OWN_LOGS,
        Permission.VIEW_ALL_LOGS,
        Permission.DOWNLOAD_EXCEL,
        Permission.REGISTER_WORKERS,
        Permission.DELETE_WORKERS,
        Permission.SUBMIT_REPORTS,
    ],
    "super_admin": [
        Permission.PRINT_LABELS,
        Permission.VIEW_OWN_LOGS,
        Permission.VIEW_ALL_LOGS,
        Permission.DOWNLOAD_EXCEL,
        Permission.REGISTER_WORKERS,
        Permission.DELETE_WORKERS,
        Permission.SUBMIT_REPORTS,
        Permission.MANAGE_WAREHOUSE,
        Permission.MANAGE_SYSTEM,
        Permission.ACCESS_CONTROL_PANEL,
    ],
    # REGISTER_WORKERS is deliberate: a shift supervisor already edits any
    # shift's attendance, so denying them the ability to add the person they
    # are marking present made no sense — it forced every new hire through the
    # tablet QR flow, which needs the worker's own phone to be present.
    "shift_supervisor": [
        Permission.PRINT_LABELS,
        Permission.VIEW_OWN_LOGS,
        Permission.VIEW_ALL_LOGS,
        Permission.DOWNLOAD_EXCEL,
        Permission.SUBMIT_REPORTS,
        Permission.REGISTER_WORKERS,
    ],
    # The director and hr roles appeared in the data and in query filters but had no
    # entry in ROLE_PERMISSIONS. `.get(role, [])` silently returned an empty list, so
    # those users got a 403 on every protected route.
    "director": [
        Permission.PRINT_LABELS,
        Permission.VIEW_OWN_LOGS,
        Permission.VIEW_ALL_LOGS,
        Permission.DOWNLOAD_EXCEL,
        Permission.REGISTER_WORKERS,
        Permission.DELETE_WORKERS,
        Permission.SUBMIT_REPORTS,
        Permission.MANAGE_WAREHOUSE,
        Permission.MANAGE_SYSTEM,
        Permission.ACCESS_CONTROL_PANEL,
    ],
    "hr": [
        Permission.VIEW_OWN_LOGS,
        Permission.VIEW_ALL_LOGS,
        Permission.DOWNLOAD_EXCEL,
        Permission.REGISTER_WORKERS,
    ],
}


def permissions_for(user: "Worker") -> list[Permission]:
    """The single place effective permissions are computed.

    Role grants + the per-person elite override. Every consumer — route
    guards, the WebSocket subscribe check, session responses — must call
    this rather than reading ROLE_PERMISSIONS, or the is_elite override
    silently stops applying there.
    """
    perms = list(ROLE_PERMISSIONS.get(user.system_role, []))
    if getattr(user, "is_elite", False) and Permission.ACCESS_CONTROL_PANEL not in perms:
        perms.append(Permission.ACCESS_CONTROL_PANEL)
    return perms


def verify_password(plain_password: str, hashed_password: str) -> bool:
    return verify_secret(plain_password, hashed_password)


def get_password_hash(password: str) -> str:
    return hash_secret(password)


def create_access_token(data: dict, expires_delta: timedelta | None = None) -> str:
    to_encode = data.copy()
    # timezone.utc rather than datetime.utcnow(): the latter returns a naive time
    # and is deprecated as of Python 3.12.
    expire = datetime.now(UTC) + (expires_delta if expires_delta else timedelta(minutes=15))
    to_encode.update({"exp": expire})
    return jwt.encode(to_encode, SECRET_KEY, algorithm=ALGORITHM)


def create_session_token(worker: "Worker", expires_delta: timedelta) -> str:
    """
    The session cookie payload: identity plus the revocation counter.

    Every login path must mint its cookie here. A call site assembling its own
    {"sub": …} would issue version-less tokens — they read as version 0 and
    die on the holder's first role change, which is correct, but they would
    also never carry a bumped version, locking the person out forever.
    """
    return create_access_token(
        {"sub": worker.unique_code, "ver": worker.token_version or 0}, expires_delta
    )


def verify_token(token: str) -> tuple[str, int]:
    """Strict check: raises 401. Returns (unique_code, token_version).

    A token minted before the "ver" claim existed reads as version 0 — exactly
    the backfilled column value, so nothing breaks until a deliberate bump.
    """
    try:
        payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
    except jwt.ExpiredSignatureError:
        raise HTTPException(status_code=401, detail="Час дії токена вичерпано")
    except jwt.PyJWTError:
        raise HTTPException(status_code=401, detail="Недійсний токен")

    sub = payload.get("sub")
    if not sub or not isinstance(sub, str):
        raise HTTPException(status_code=401, detail="Недійсний токен")
    return sub, int(payload.get("ver", 0) or 0)


def verify_token_safe(token: str | None) -> tuple[str, int] | None:
    """
    Soft check: returns None instead of raising. (unique_code, token_version).

    Needed where an expired or forged cookie must not lock a user out forever: the
    caller gets the chance to clear the cookie and show the login form.
    verify_token used to raise in those places, which made the cookie-clearing
    branch unreachable and meant the registration form never appeared again.
    """
    if not token:
        return None
    try:
        payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
    except jwt.PyJWTError:
        return None
    sub = payload.get("sub")
    if not sub:
        return None
    return sub, int(payload.get("ver", 0) or 0)


def session_matches(worker: "Worker", token_version: int) -> bool:
    """One comparison, one home: does this token still govern this account?"""
    return token_version == (worker.token_version or 0)


async def get_current_user(
    request: Request, worker_code: str = Cookie(None), db: AsyncSession = Depends(get_db)
) -> Worker:
    """
    The only way to identify a user is the signed cookie.

    An `admin-code` header carrying a raw payroll number used to be accepted too.
    Numbers are handed out sequentially (001, 002, ...), so `curl -H 'admin-code: 001'`
    granted full super_admin rights with no password at all, bypassing JWT, the PIN
    and Telegram 2FA. That path is gone entirely.
    """
    if not worker_code:
        raise HTTPException(status_code=401, detail="Потрібна авторизація")

    target_code, token_version = verify_token(worker_code)

    stmt = select(Worker).where(Worker.unique_code == target_code)
    result = await db.execute(stmt)
    user = result.scalar_one_or_none()

    if not user:
        raise HTTPException(status_code=401, detail="Сесія недійсна")

    # A role change bumps token_version, so a cookie minted before the change
    # dies here — a demoted director does not keep director access for the
    # rest of the cookie's 12 h just because the browser still holds it.
    if not session_matches(user, token_version):
        raise HTTPException(status_code=401, detail="Сесія недійсна")

    if user.system_role in PASSWORD_2FA_ROLES and not user.tg_chat_id:
        raise HTTPException(
            status_code=403, detail="БЕЗПЕКА: Профіль керівника має бути в Telegram!"
        )

    # The geo-split: password + Telegram 2FA holders (management and seniors)
    # work from anywhere, but a plain worker's only credential is a QR scan on
    # the factory floor — so their cookie is honoured exclusively from the LAN.
    if user.system_role not in PASSWORD_2FA_ROLES and not connection_on_factory_lan(request):
        raise HTTPException(status_code=403, detail=WORKERS_LAN_ONLY_DETAIL)

    return user


class RequirePermission:
    def __init__(self, required_permission: Permission):
        self.required_permission = required_permission

    async def __call__(self, user: Worker = Depends(get_current_user)) -> Worker:
        user_permissions = permissions_for(user)
        if self.required_permission not in user_permissions:
            raise HTTPException(
                status_code=403,
                detail=f"Відмова в доступі. Потрібне право: {self.required_permission.value}",
            )
        return user
