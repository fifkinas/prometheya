from fastapi import HTTPException
from datetime import datetime, timedelta
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select
from database.models import PrintLog, Worker
from core.security import Permission, ROLE_PERMISSIONS
from core.timeutils import days_ago_start, today_kyiv, to_kyiv

async def get_worker_stats_data(target_worker_code: str, db: AsyncSession, current_user: Worker) -> dict:
    if current_user.unique_code != target_worker_code:
        user_permissions = ROLE_PERMISSIONS.get(current_user.system_role, [])
        if Permission.VIEW_ALL_LOGS not in user_permissions:
            raise HTTPException(status_code=403, detail="Відмова в доступі.")

    res = await db.execute(select(Worker).where(Worker.unique_code == target_worker_code))
    target_worker = res.scalar_one_or_none()
    if not target_worker:
        raise HTTPException(status_code=404, detail="Співробітника не знайдено")

    # An aware bound in Kyiv time: a naive value used to be compared against
    # timestamptz as if it were UTC, while the log's date was taken in UTC and
    # matched against local "today" -- the statistics drifted at the day boundary.
    seven_days_ago = days_ago_start(7)
    today_date = today_kyiv()

    logs_res = await db.execute(
        select(PrintLog.timestamp, PrintLog.amount)
        .where(PrintLog.worker_id == target_worker.id, PrintLog.timestamp >= seven_days_ago)
    )
    logs = logs_res.all()

    daily_totals = {}
    for timestamp, amount in logs:
        if timestamp:
            d = to_kyiv(timestamp).date()
            daily_totals[d] = daily_totals.get(d, 0) + amount

    today_total = daily_totals.get(today_date, 0)
    past_dates = sorted([d for d in daily_totals.keys() if d < today_date], reverse=True)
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

    return {
        "today": today_total if today_total > 0 else "-",
        "last_active": last_active_total if last_active_total is not None and last_active_total > 0 else "-",
        "week_avg": week_avg,
        "trends": {"vs_last_active": trend_yesterday, "vs_week_avg": trend_week}
    }