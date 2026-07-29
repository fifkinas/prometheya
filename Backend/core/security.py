from enum import Enum
from fastapi import HTTPException, Header, Depends
from sqlalchemy.orm import Session
from database.config import get_db
from database.models import Worker

class Permission(str, Enum):
    PRINT_LABELS = "print_labels"
    VIEW_OWN_LOGS = "view_own_logs"
    VIEW_ALL_LOGS = "view_all_logs"
    DOWNLOAD_EXCEL = "download_excel"
    REGISTER_WORKERS = "register_workers"
    DELETE_WORKERS = "delete_workers"
    SUBMIT_REPORTS = "submit_reports"
    MANAGE_SYSTEM = "manage_system" # 🔥 Додали відсутнє право для складу/директора

ROLE_PERMISSIONS = {
    "worker": [
        Permission.PRINT_LABELS
    ],
    "sub_admin": [
        Permission.PRINT_LABELS,
        Permission.VIEW_OWN_LOGS,
        Permission.VIEW_ALL_LOGS,
        Permission.DOWNLOAD_EXCEL,
        Permission.REGISTER_WORKERS,
        Permission.DELETE_WORKERS,
        Permission.SUBMIT_REPORTS
    ],
    "super_admin": [
        Permission.PRINT_LABELS,
        Permission.VIEW_ALL_LOGS,
        Permission.DOWNLOAD_EXCEL,
        Permission.REGISTER_WORKERS,
        Permission.DELETE_WORKERS,
        Permission.SUBMIT_REPORTS,
        Permission.MANAGE_SYSTEM
    ],
    "shift_supervisor": [
        Permission.PRINT_LABELS,
        Permission.VIEW_ALL_LOGS,
        Permission.DOWNLOAD_EXCEL,
        Permission.SUBMIT_REPORTS
    ]
}

def get_current_user(admin_code: str = Header(None), db: Session = Depends(get_db)):
    if not admin_code:
        raise HTTPException(status_code=401, detail="Код доступу не надано")

    user = db.query(Worker).filter(Worker.unique_code == admin_code).first()
    if not user:
        raise HTTPException(status_code=401, detail="Невірний код доступу")

    # 🔥 ГЛОБАЛЬНИЙ ЗАХИСТ: Керівництво БЕЗ Телеграму летить у бан на рівні API
    if user.system_role in ["sub_admin", "super_admin", "shift_supervisor"]:
        if not user.tg_chat_id:
            raise HTTPException(
                status_code=403,
                detail="БЕЗПЕКА: Профіль керівника ОБОВ'ЯЗКОВО має бути прив'язаний до Telegram-бота!"
            )

    return user

class RequirePermission:
    def __init__(self, required_permission: Permission):
        self.required_permission = required_permission

    def __call__(self, user: Worker = Depends(get_current_user)):
        user_permissions = ROLE_PERMISSIONS.get(user.system_role, [])

        if self.required_permission not in user_permissions:
            raise HTTPException(
                status_code=403,
                detail=f"Відмова в доступі. Потрібне право: {self.required_permission.value}"
            )
        return user