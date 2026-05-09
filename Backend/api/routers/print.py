from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from database.config import get_db
from database.models import Worker, PrintLog
from core.security import RequirePermission, Permission
from services.printer_service import print_queue

router = APIRouter(prefix="/api/v1/print", tags=["print"])

class PrintRequest(BaseModel):
    role: str
    amount: int
    start_from: int = 1

@router.post("/mobile")
async def create_mobile_print_job(
        request: PrintRequest,
        db: Session = Depends(get_db),
        # ОХРАННИК: Пропускает только тех, у кого есть право PRINT_LABELS
        current_user: Worker = Depends(RequirePermission(Permission.PRINT_LABELS))
):
    try:
        # 1. Сразу создаем запись в логах со статусом (чтобы статистика учитывала)
        new_log = PrintLog(
            worker_id=current_user.id,
            role=request.role,
            amount=request.amount
        )
        db.add(new_log)
        db.commit()
        db.refresh(new_log)

        # 2. Кидаем задачу в ту же самую очередь, которую слушает планшет!
        await print_queue.put({
            "worker_name": current_user.full_name,
            "unique_code": current_user.unique_code,
            "role": request.role,
            "amount": request.amount,
            "start_from": request.start_from,
            "log_id": new_log.id,
            "websocket": None  # КРИТИЧНО: С телефона вебсокета нет, поэтому None
        })

        return {"status": "success", "message": "Відправлено на принтер!"}

    except Exception as e:
        db.rollback()
        raise HTTPException(status_code=500, detail=str(e))