from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from datetime import datetime

from database.config import get_db
from database.models import Worker, Shift, Attendance, WorkLog, ProductionOrder
from core.schemas import SyncShiftRequest

router = APIRouter(prefix="/api/v1/foreman", tags=["foreman"])

@router.post("/sync-shift")
def sync_shift_data(payload: SyncShiftRequest, db: Session = Depends(get_db)):
    # 1. Проверяем бригадира
    foreman = db.query(Worker).filter(Worker.unique_code == payload.foreman_code).first()
    if not foreman:
        raise HTTPException(status_code=404, detail="Бригадир не найден")

    try:
        # 2. Создаем запись о смене
        new_shift = Shift(
            date=payload.shift_date,
            foreman_id=foreman.id,
            status="closed"
        )
        db.add(new_shift)
        db.flush() # Получаем ID новой смены, но пока не коммитим в базу!

        # 3. Фиксируем явку
        for att in payload.attendances:
            db_att = Attendance(
                shift_id=new_shift.id,
                worker_id=att.worker_id,
                is_present=att.is_present
            )
            db.add(db_att)

        # 4. Фиксируем выработку по заказам
        for log in payload.work_logs:
            # Опционально: можно добавить проверку существования order_id
            db_log = WorkLog(
                shift_id=new_shift.id,
                worker_id=log.worker_id,
                order_id=log.order_id,
                task_type=log.task_type,
                amount=log.amount
            )
            db.add(db_log)

        # 5. Сохраняем ВСЁ ВМЕСТЕ
        db.commit()
        return {"status": "success", "message": "Данные смены успешно синхронизированы", "shift_id": new_shift.id}

    except Exception as e:
        db.rollback() # Если где-то ошибка - отменяем все изменения
        raise HTTPException(status_code=500, detail=f"Ошибка синхронизации: {str(e)}")