from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, field_validator
from sqlalchemy.orm import Session
from typing import Optional

from database.config import get_db
from database.models import Worker, PrintLog
from core.security import RequirePermission, Permission, ROLE_PERMISSIONS
from services.printer_service import print_queue

router = APIRouter(prefix="/api/v1/print", tags=["print"])

class PrintRequest(BaseModel):
    role: str
    # ВАЖЛИВО: Захист від спаму принтера.
    amount: int = Field(gt=0, le=1000)
    start_from: int = Field(default=1, gt=0)
    target_worker_code: Optional[str] = None

    @field_validator('target_worker_code')
    def clean_target_code(cls, v):
        # Очищуємо від випадкових пробілів
        if v is not None:
            v = v.strip()
            return v if v else None
        return v

class BatteryPrintRequest(BaseModel):
    battery_type: str  # "6s3p" або "3s9p"
    date_str: str      # "MM.YYYY"
    amount: int = Field(gt=0, le=1000)


@router.post("/mobile")
async def create_mobile_print_job(
        request: PrintRequest,
        db: Session = Depends(get_db),
        # ПРОПУСКАЄ лише тих, у кого є право друкувати
        current_user: Worker = Depends(RequirePermission(Permission.PRINT_LABELS))
):
    try:
        # За замовчуванням друкуємо для себе
        target_worker = current_user
        is_admin_printing_for_other = False

        # Якщо передали чужий код (Режим Адміна)
        if request.target_worker_code and request.target_worker_code != current_user.unique_code:
            user_permissions = ROLE_PERMISSIONS.get(current_user.system_role, [])

            if Permission.VIEW_ALL_LOGS not in user_permissions:
                raise HTTPException(status_code=403, detail="Немає прав друкувати за інших співробітників!")

            # Шукаємо цільового робітника
            target_worker = db.query(Worker).filter(Worker.unique_code == request.target_worker_code).first()
            if not target_worker:
                raise HTTPException(status_code=404, detail="Співробітника з таким кодом не знайдено")

            is_admin_printing_for_other = True

        # ========================================================
        # АВТО-ПРИЗНАЧЕННЯ СПЕЦІАЛІЗАЦІЇ
        # ========================================================
        # Якщо звичайний роботяга друкує ДЛЯ СЕБЕ, запам'ятовуємо ким він працює
        if not is_admin_printing_for_other and current_user.system_role not in ["sub_admin", "super_admin"]:
            current_user.specialization = request.role
            # Зміни збережуться під час виклику db.commit() нижче

        # 1. Створюємо лог на ім'я ЦІЛЬОВОГО робітника
        new_log = PrintLog(
            worker_id=target_worker.id,
            printed_by_id=current_user.id, # 🔥 ЗАПИСУЄМО АВТОРА
            role=request.role,
            amount=request.amount
        )
        db.add(new_log)
        db.commit()
        db.refresh(new_log)

        # 2. Закидаємо завдання в чергу друку
        await print_queue.put({
            "worker_name": target_worker.full_name,
            "unique_code": target_worker.unique_code,
            "role": request.role,
            "amount": request.amount,
            "start_from": request.start_from,
            "log_id": new_log.id,
            "websocket": None  # Для телефону вебсокета немає
        })

        return {"status": "success", "message": f"Відправлено на принтер для {target_worker.full_name}!"}

    except HTTPException as http_e:
        raise http_e
    except Exception as e:
        db.rollback()
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/battery")
async def create_battery_print_job(request: BatteryPrintRequest):
    try:
        # Кладемо в чергу з типом 'batteries'
        await print_queue.put({
            "job_type": "batteries",
            "battery_type": request.battery_type,
            "date_str": request.date_str,
            "amount": request.amount,
            "websocket": None
        })
        return {"status": "success", "message": f"Черга батарей {request.battery_type} запущена!"}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))