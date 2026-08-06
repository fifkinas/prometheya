# services/stats_service.py
from fastapi import HTTPException
from datetime import datetime, timedelta
from sqlalchemy.orm import Session
from database.models import PrintLog, Worker
from core.security import Permission, ROLE_PERMISSIONS

def get_worker_stats_data(target_worker_code: str, db: Session, current_user: Worker) -> dict:
    if current_user.unique_code != target_worker_code:
        user_permissions = ROLE_PERMISSIONS.get(current_user.system_role, [])
        if Permission.VIEW_ALL_LOGS not in user_permissions:
            raise HTTPException(
                status_code=403,
                detail="Відмова в доступі. Немає прав для перегляду чужої статистики."
            )

    target_worker = db.query(Worker).filter(Worker.unique_code == target_worker_code).first()
    if not target_worker:
        raise HTTPException(status_code=404, detail="Співробітника не знайдено")

    seven_days_ago = datetime.now() - timedelta(days=7)
    seven_days_ago = seven_days_ago.replace(hour=0, minute=0, second=0, microsecond=0)
    today_date = datetime.now().date()

    logs = db.query(PrintLog.timestamp, PrintLog.amount).filter(
        PrintLog.worker_id == target_worker.id,
        PrintLog.timestamp >= seven_days_ago
    ).all()

    daily_totals = {}
    for timestamp, amount in logs:
        if timestamp:
            d = timestamp.date()
            daily_totals[d] = daily_totals.get(d, 0) + amount

    today_total = daily_totals.get(today_date, 0)

    past_dates = [d for d in daily_totals.keys() if d < today_date]
    past_dates.sort(reverse=True)
    last_active_total = daily_totals[past_dates[0]] if past_dates else None

    week_totals = list(daily_totals.values())
    week_avg = round(sum(week_totals) / len(week_totals)) if week_totals else "-"

    trend_yesterday = None
    if today_total > 0 and last_active_total is not None and last_active_total > 0:
        trend_yesterday = round(((today_total - last_active_total) / last_active_total) * 100)
    elif today_total > 0 and (last_active_total is None or last_active_total == 0):
        trend_yesterday = 100

    trend_week = None
    if today_total > 0 and week_avg != "-" and week_avg > 0:
        trend_week = round(((today_total - week_avg) / week_avg) * 100)
    elif today_total > 0 and (week_avg == "-" or week_avg == 0):
        trend_week = 100

    display_today = today_total if today_total > 0 else "-"
    display_last_active = last_active_total if last_active_total is not None and last_active_total > 0 else "-"

    return {
        "today": display_today,
        "last_active": display_last_active,
        "week_avg": week_avg,
        "trends": {
            "vs_last_active": trend_yesterday,
            "vs_week_avg": trend_week
        }
    }