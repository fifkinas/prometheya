from enum import Enum
from fastapi import HTTPException, Header, Depends
from sqlalchemy.orm import Session
from database.config import get_db
from database.models import Worker


# 1. Справочник всех возможных действий на заводе (Права)
class Permission(str, Enum):
    PRINT_LABELS = "print_labels"  # Печатать этикетки
    VIEW_OWN_LOGS = "view_own_logs"  # Смотреть свою историю
    VIEW_ALL_LOGS = "view_all_logs"  # Смотреть историю всех
    DOWNLOAD_EXCEL = "download_excel"  # Скачивать отчеты
    REGISTER_WORKERS = "register_workers"  # Регистрировать новичков
    DELETE_WORKERS = "delete_workers"  # Удалять людей из базы


# 2. Матрица доступов (Связываем Роли и Права)
ROLE_PERMISSIONS = {
    "worker": [
        Permission.PRINT_LABELS,
        Permission.VIEW_OWN_LOGS
    ],
    "sub_admin": [
        Permission.PRINT_LABELS,
        Permission.VIEW_OWN_LOGS,
        Permission.VIEW_ALL_LOGS,
        Permission.DOWNLOAD_EXCEL,
        Permission.REGISTER_WORKERS
    ],
    "super_admin": [
        Permission.PRINT_LABELS,
        Permission.VIEW_OWN_LOGS,
        Permission.VIEW_ALL_LOGS,
        Permission.DOWNLOAD_EXCEL,
        Permission.REGISTER_WORKERS,
        Permission.DELETE_WORKERS
    ],
}


# 3. Базовая функция проверки: кто к нам пришел?
def get_current_user(admin_code: str = Header(None), db: Session = Depends(get_db)):
    if not admin_code:
        raise HTTPException(status_code=401, detail="Код доступа не предоставлен")

    user = db.query(Worker).filter(Worker.unique_code == admin_code).first()
    if not user:
        raise HTTPException(status_code=401, detail="Неверный код доступа")
    return user


# 4. УМНЫЙ ОХРАННИК: Проверяет наличие конкретного права
class RequirePermission:
    def __init__(self, required_permission: Permission):
        self.required_permission = required_permission

    def __call__(self, user: Worker = Depends(get_current_user)):
        # Берем список прав текущего пользователя (если роли нет, даем пустой список)
        user_permissions = ROLE_PERMISSIONS.get(user.system_role, [])

        # Если нужного права нет в списке — выгоняем
        if self.required_permission not in user_permissions:
            raise HTTPException(
                status_code=403,
                detail=f"Отказ в доступе. Требуется право: {self.required_permission.value}"
            )
        return user