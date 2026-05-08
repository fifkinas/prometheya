# from fastapi import APIRouter
# from sqlalchemy import func, cast, Date
# from datetime import datetime, timedelta
# from database.config import SessionLocal
# from database.models import PrintLog
#
# router = APIRouter()
#
#
# @router.get("/stats/{worker_id}")
# def get_worker_stats(worker_id: int):
#     db = SessionLocal()
#     try:
#         thirty_days_ago = datetime.now() - timedelta(days=30)
#
#         # SQL-магия: Группируем логи по дням и считаем сумму этикеток за каждый день
#         daily_stats = db.query(
#             cast(PrintLog.timestamp, Date).label('date'),
#             func.sum(PrintLog.amount).label('total')
#         ).filter(
#             PrintLog.worker_id == worker_id,
#             PrintLog.status == "Успешно",
#             PrintLog.timestamp >= thirty_days_ago
#         ).group_by(
#             cast(PrintLog.timestamp, Date)
#         ).order_by(
#             cast(PrintLog.timestamp, Date).desc()  # Сортируем от новых к старым
#         ).all()
#
#         today_date = datetime.now().date()
#
#         today_total = 0
#         last_active_total = None  # Вчерашняя или последняя активная смена
#         week_totals = []  # Для среднего за 7 дней
#
#         for stat in daily_stats:
#             stat_date = stat.date
#             stat_total = stat.total
#
#             if stat_date == today_date:
#                 today_total = stat_total
#             else:
#                 # Первая дата в списке, которая не сегодня — это и есть "Вчерашняя" активная смена
#                 if last_active_total is None:
#                     last_active_total = stat_total
#
#             # Собираем данные за последние 7 дней для среднего значения
#             if (today_date - stat_date).days <= 7 and stat_total > 0:
#                 week_totals.append(stat_total)
#
#         # Высчитываем среднее (только по тем дням, когда человек РЕАЛЬНО работал)
#         week_avg = round(sum(week_totals) / len(week_totals)) if week_totals else None
#
#         # Высчитываем ПРОЦЕНТЫ (тренд продуктивности за сегодня по сравнению с прошлым днем)
#         trend_yesterday = None
#         if today_total > 0 and last_active_total:
#             trend_yesterday = round(((today_total - last_active_total) / last_active_total) * 100)
#
#         # Тренд по сравнению со средним за неделю
#         trend_week = None
#         if today_total > 0 and week_avg:
#             trend_week = round(((today_total - week_avg) / week_avg) * 100)
#
#         return {
#             "status": "success",
#             "data": {
#                 "today": today_total,
#                 "last_active": last_active_total if last_active_total is not None else "-",
#                 "week_avg": week_avg if week_avg is not None else "-",
#                 "trends": {
#                     "vs_last_active": trend_yesterday,  # Например: +18 или -5
#                     "vs_week_avg": trend_week
#                 }
#             }
#         }
#     finally:
#         db.close()