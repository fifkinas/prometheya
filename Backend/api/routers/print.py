from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session
from typing import Optional

from database.config import get_db
from database.models import Worker, PrintLog
from core.security import RequirePermission, Permission, ROLE_PERMISSIONS
from services.printer_service import print_queue

router = APIRouter(prefix="/api/v1/print", tags=["print"])

class PrintRequest(BaseModel):
    role: str
    amount: int
    start_from: int = 1
    # НОВОЕ: Код рабочего, ЗА КОТОРОГО мы печатаем (только для админов)
    target_worker_code: Optional[str] = None

@router.post("/mobile")
async def create_mobile_print_job(
        request: PrintRequest,
        db: Session = Depends(get_db),
        # ОХРАННИК: Пропускает только тех, у кого есть базовое право на печать
        current_user: Worker = Depends(RequirePermission(Permission.PRINT_LABELS))
):
    try:
        # По умолчанию печатаем для себя (берем данные текущего пользователя)
        target_worker = current_user

        # Если передали чужой код (Режим Админа)
        if request.target_worker_code and request.target_worker_code != current_user.unique_code:
            # Достаем права текущего пользователя из словаря ролей
            user_permissions = ROLE_PERMISSIONS.get(current_user.system_role, [])

            # Проверяем, есть ли у него право управлять другими
            if Permission.VIEW_ALL_LOGS not in user_permissions:
                raise HTTPException(status_code=403, detail="Нет прав печатать за других!")

            # Ищем рабочего, за которого будем печатать
            target_worker = db.query(Worker).filter(Worker.unique_code == request.target_worker_code).first()
            if not target_worker:
                raise HTTPException(status_code=404, detail="Целевой рабочий не найден")

        # 1. Сразу создаем запись в логах на имя ЦЕЛЕВОГО рабочего
        new_log = PrintLog(
            worker_id=target_worker.id,
            role=request.role,
            amount=request.amount
        )
        db.add(new_log)
        db.commit()
        db.refresh(new_log)

        # 2. Кидаем задачу в ту же самую очередь, которую слушает планшет
        await print_queue.put({
            "worker_name": target_worker.full_name,
            "unique_code": target_worker.unique_code,
            "role": request.role,
            "amount": request.amount,
            "start_from": request.start_from,
            "log_id": new_log.id,
            "websocket": None  # КРИТИЧНО: С телефона вебсокета нет, поэтому None
        })

        return {"status": "success", "message": f"Відправлено на принтер для {target_worker.full_name}!"}

    except HTTPException as http_e:
        # Пробрасываем ошибки HTTP напрямую
        raise http_e
    except Exception as e:
        # При критической ошибке откатываем транзакцию в БД
        db.rollback()
        raise HTTPException(status_code=500, detail=str(e))