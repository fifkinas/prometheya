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
    # ВАЖНО: Защита от спама принтера. Нельзя напечатать 0, отрицательное число или больше 1000 за раз.
    amount: int = Field(gt=0, le=1000)
    start_from: int = Field(default=1, gt=0)
    target_worker_code: Optional[str] = None

    @field_validator('target_worker_code')
    def clean_target_code(cls, v):
        # Очищаем от случайных пробелов (например, " 021 " станет "021")
        if v is not None:
            v = v.strip()
            return v if v else None # Если после очистки пусто, возвращаем None
        return v

class BatteryPrintRequest(BaseModel):
    battery_type: str  # "6s3p" или "3s9p"
    date_str: str      # "MM.YYYY"
    amount: int = Field(gt=0, le=1000)


@router.post("/mobile")
async def create_mobile_print_job(
        request: PrintRequest,
        db: Session = Depends(get_db),
        # ОХРАННИК: Пропускает только тех, у кого есть базовое право на печать
        current_user: Worker = Depends(RequirePermission(Permission.PRINT_LABELS))
):
    try:
        # По умолчанию печатаем для себя
        target_worker = current_user

        # Если передали чужой код (Режим Админа)
        if request.target_worker_code and request.target_worker_code != current_user.unique_code:
            # Проверяем права текущего пользователя
            user_permissions = ROLE_PERMISSIONS.get(current_user.system_role, [])

            if Permission.VIEW_ALL_LOGS not in user_permissions:
                raise HTTPException(status_code=403, detail="Немає прав друкувати за інших співробітників!")

            # Ищем целевого рабочего
            target_worker = db.query(Worker).filter(Worker.unique_code == request.target_worker_code).first()
            if not target_worker:
                raise HTTPException(status_code=404, detail="Співробітника з таким кодом не знайдено")

        # 1. Создаем лог на имя ЦЕЛЕВОГО рабочего
        new_log = PrintLog(
            worker_id=target_worker.id,
            role=request.role,
            amount=request.amount
        )
        db.add(new_log)
        db.commit()
        db.refresh(new_log)

        # 2. Кидаем задачу в очередь печати
        await print_queue.put({
            "worker_name": target_worker.full_name,
            "unique_code": target_worker.unique_code,
            "role": request.role,
            "amount": request.amount,
            "start_from": request.start_from,
            "log_id": new_log.id,
            "websocket": None  # Для телефона вебсокета нет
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
        # Кладем в очередь с типом 'batteries'
        await print_queue.put({
            "job_type": "batteries",
            "battery_type": request.battery_type,
            "date_str": request.date_str,
            "amount": request.amount,
            "websocket": None # Прямой вызов по HTTP с планшета
        })
        return {"status": "success", "message": f"Черга батарей {request.battery_type} запущена!"}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))