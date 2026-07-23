from enum import Enum
from fastapi import HTTPException, Header, Depends
from sqlalchemy.orm import Session
from sqlalchemy.orm import relationship
from database.config import get_db
from database.models import Worker


class Permission(str, Enum):
    PRINT_LABELS = "print_labels"
    VIEW_OWN_LOGS = "view_own_logs"
    VIEW_ALL_LOGS = "view_all_logs"
    DOWNLOAD_EXCEL = "download_excel"
    REGISTER_WORKERS = "register_workers"
    DELETE_WORKERS = "delete_workers"
    SUBMIT_REPORTS = "submit_reports" # Добавлено новое право

ROLE_PERMISSIONS = {
    # ...
    "sub_admin": [
        Permission.PRINT_LABELS,
        Permission.VIEW_OWN_LOGS,
        Permission.VIEW_ALL_LOGS,
        Permission.DOWNLOAD_EXCEL,
        Permission.REGISTER_WORKERS,
        Permission.DELETE_WORKERS,
        Permission.SUBMIT_REPORTS # Выдаем право бригадиру
    ],
    "super_admin": [
        Permission.PRINT_LABELS,
        Permission.VIEW_ALL_LOGS,
        Permission.DOWNLOAD_EXCEL,
        Permission.REGISTER_WORKERS,
        Permission.DELETE_WORKERS,
        Permission.SUBMIT_REPORTS # Выдаем право директору/админу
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