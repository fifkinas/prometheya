import hmac
import hashlib
import base64
import os
from enum import Enum
from fastapi import HTTPException, Header, Depends, Cookie
from sqlalchemy.orm import Session
from database.config import get_db
from database.models import Worker

# Секретний ключ для підпису
SECRET_KEY = os.getenv("AUTH_BOT_TOKEN", "super-secret-fallback-key")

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

# --- КРИПТОГРАФІЯ ---
def create_secure_token(worker_code: str) -> str:
    """Створює підписаний токен для захисту від підміни"""
    payload = base64.urlsafe_b64encode(worker_code.encode()).decode()
    signature = hmac.new(SECRET_KEY.encode(), payload.encode(), hashlib.sha256).hexdigest()
    return f"{payload}.{signature}"

def verify_secure_token(token: str) -> str | None:
    """Перевіряє підпис токена"""
    try:
        payload, signature = token.split(".")
        expected_sig = hmac.new(SECRET_KEY.encode(), payload.encode(), hashlib.sha256).hexdigest()
        if hmac.compare_digest(signature, expected_sig):
            return base64.urlsafe_b64decode(payload).decode()
    except Exception:
        return None
    return None

def get_current_user(
        admin_code: str = Header(None, alias="admin-code"),
        worker_code: str = Cookie(None),
        db: Session = Depends(get_db)
):
    target_code = None

    # 1. Захист веб-браузера (Куки тепер підписані!)
    if worker_code:
        target_code = verify_secure_token(worker_code)
        if not target_code:
            raise HTTPException(status_code=401, detail="Підроблений або недійсний токен безпеки (Cookie)")

    # 2. Захист планшета (Header)
    elif admin_code:
        target_code = admin_code

    else:
        raise HTTPException(status_code=401, detail="Код доступу не надано")

    user = db.query(Worker).filter(Worker.unique_code == target_code).first()
    if not user:
        raise HTTPException(status_code=401, detail="Невірний код доступу")

    if user.system_role in ["sub_admin", "super_admin", "shift_supervisor"]:
        if not user.tg_chat_id:
            raise HTTPException(status_code=403, detail="БЕЗПЕКА: Профіль керівника має бути в Telegram!")

    return user

class RequirePermission:
    def __init__(self, required_permission: Permission):
        self.required_permission = required_permission

    def __call__(self, user: Worker = Depends(get_current_user)):
        user_permissions = ROLE_PERMISSIONS.get(user.system_role, [])
        if self.required_permission not in user_permissions:
            raise HTTPException(status_code=403, detail=f"Відмова в доступі. Потрібне право: {self.required_permission.value}")
        return user