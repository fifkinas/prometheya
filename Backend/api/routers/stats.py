from fastapi import APIRouter, Depends, HTTPException
from datetime import datetime, timedelta
from sqlalchemy.orm import Session

from database.config import get_db
from database.models import PrintLog, Worker

# Импортируем твою гениальную систему безопасности!
from core.security import get_current_user, Permission, ROLE_PERMISSIONS

# УЛУЧШЕНИЕ: Добавили префикс и теги, чтобы Swagger UI был красивым и структурированным
router = APIRouter(prefix="/api/v1/stats", tags=["stats"])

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
        # УЛУЧШЕНИЕ: Сбрасываем время до 00:00:00, чтобы брать полные 7 дней
        seven_days_ago = datetime.now() - timedelta(days=7)
        seven_days_ago = seven_days_ago.replace(hour=0, minute=0, second=0, microsecond=0)
        today_date = datetime.now().date()

        # ==========================================
        # УЛУЧШЕНИЕ: Убрали глючный cast() для SQLite.
        # Выгружаем сырые данные за 7 дней и быстро считаем в Python!
        # ==========================================
        logs = db.query(PrintLog.timestamp, PrintLog.amount).filter(
            PrintLog.worker_id == target_worker.id,
            PrintLog.timestamp >= seven_days_ago
        ).all()

        # Группируем логи по дням
        daily_totals = {}
        for timestamp, amount in logs:
            if timestamp:
                d = timestamp.date()
                daily_totals[d] = daily_totals.get(d, 0) + amount

        # 1. Сколько напечатано сегодня?
        today_total = daily_totals.get(today_date, 0)

        # 2. Ищем стату за предыдущий активный день (строго до сегодня)
        past_dates = [d for d in daily_totals.keys() if d < today_date]
        past_dates.sort(reverse=True)
        last_active_total = daily_totals[past_dates[0]] if past_dates else None

        # 3. Считаем среднее за неделю (только по тем дням, когда человек РАБОТАЛ)
        week_totals = list(daily_totals.values())
        week_avg = round(sum(week_totals) / len(week_totals)) if week_totals else "-"

        # 4. Считаем тренды с защитой от "деления на ноль"
        trend_yesterday = None
        if today_total > 0 and last_active_total is not None and last_active_total > 0:
            trend_yesterday = round(((today_total - last_active_total) / last_active_total) * 100)
        elif today_total > 0 and (last_active_total is None or last_active_total == 0):
            trend_yesterday = 100 # За вчера 0, а сегодня работал — рост!

        trend_week = None
        if today_total > 0 and week_avg != "-" and week_avg > 0:
            trend_week = round(((today_total - week_avg) / week_avg) * 100)
        elif today_total > 0 and (week_avg == "-" or week_avg == 0):
            trend_week = 100

        # ВОТ ЗДЕСЬ ОСТАЕТСЯ ТВОЯ ЛОГИКА ПРОЧЕРКОВ:
        # Если реально ничего не печатал — будет красивый минус.
        display_today = today_total if today_total > 0 else "-"
        display_last_active = last_active_total if last_active_total is not None and last_active_total > 0 else "-"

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