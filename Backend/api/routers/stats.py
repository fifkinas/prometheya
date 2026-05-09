from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func, cast, Date
from datetime import datetime, timedelta
from sqlalchemy.orm import Session

from database.config import get_db
from database.models import PrintLog, Worker

# Импортируем твою гениальную систему безопасности!
from core.security import get_current_user, Permission, ROLE_PERMISSIONS

router = APIRouter()

@router.get("/{target_worker_code}")
def get_worker_stats(
        target_worker_code: str,
        db: Session = Depends(get_db),
        current_user: Worker = Depends(get_current_user) # ОХРАННИК НА ВХОДЕ
):
    # ==========================================
    # ИНТЕГРАЦИЯ ТВОЕЙ СИСТЕМЫ БЕЗОПАСНОСТИ
    # ==========================================
    if current_user.unique_code != target_worker_code:
        # Человек пытается посмотреть чужую статистику. Проверяем его права!
        user_permissions = ROLE_PERMISSIONS.get(current_user.system_role, [])
        if Permission.VIEW_ALL_LOGS not in user_permissions:
            raise HTTPException(
                status_code=403,
                detail="Отказ в доступе. Нет прав для просмотра чужой статистики."
            )

    # Ищем сотрудника, ЧЬЮ статистику мы хотим посмотреть
    target_worker = db.query(Worker).filter(Worker.unique_code == target_worker_code).first()
    if not target_worker:
        return {"status": "error", "message": "Сотрудник не найден"}

    try:
        seven_days_ago = datetime.now() - timedelta(days=7)
        today_date = datetime.now().date()

        daily_stats = db.query(
            cast(PrintLog.timestamp, Date).label('date'),
            func.sum(PrintLog.amount).label('total')
        ).filter(
            PrintLog.worker_id == target_worker.id,
            PrintLog.timestamp >= seven_days_ago
        ).group_by(
            cast(PrintLog.timestamp, Date)
        ).order_by(
            cast(PrintLog.timestamp, Date).desc()
        ).all()

        today_total = 0
        last_active_total = None
        week_totals = []

        for stat in daily_stats:
            stat_date = stat.date
            stat_total = stat.total

            if stat_date == today_date:
                today_total = stat_total
            else:
                if last_active_total is None:
                    last_active_total = stat_total

            if stat_total > 0:
                week_totals.append(stat_total)

        week_avg = round(sum(week_totals) / len(week_totals)) if week_totals else "-"

        trend_yesterday = None
        if today_total > 0 and last_active_total is not None:
            trend_yesterday = round(((today_total - last_active_total) / last_active_total) * 100)

        trend_week = None
        if today_total > 0 and week_avg != "-":
            trend_week = round(((today_total - week_avg) / week_avg) * 100)

        display_today = today_total if today_total > 0 else "-"
        display_last_active = last_active_total if last_active_total is not None else "-"

        return {
            "status": "success",
            "data": {
                "today": display_today,
                "last_active": display_last_active,
                "week_avg": week_avg,
                "trends": {
                    "vs_last_active": trend_yesterday,
                    "vs_week_avg": trend_week
                }
            }
        }
    except Exception as e:
        return {"status": "error", "message": str(e)}