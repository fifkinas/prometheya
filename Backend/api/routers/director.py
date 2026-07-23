from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session
from datetime import datetime, timedelta, date
from zoneinfo import ZoneInfo

from database.config import get_db
from database.models import Worker, Shift, PrintLog
from core.security import RequirePermission, Permission

router = APIRouter(prefix="/api/v1/director", tags=["director"])
KYIV_TZ = ZoneInfo("Europe/Kyiv")

@router.get("/shifts/live")
def get_live_shifts_status(
        db: Session = Depends(get_db),
        current_user: Worker = Depends(RequirePermission(Permission.VIEW_ALL_LOGS))
):
    """Панель реального часу: хто з бригадирів здав зміну, а хто ще ні."""
    target_date = datetime.now(KYIV_TZ).date()

    # Шукаємо всіх бригадирів та керівників
    admins = db.query(Worker).filter(Worker.system_role.in_(["sub_admin", "super_admin"])).all()
    shifts = db.query(Shift).filter(Shift.date == target_date).all()

    shift_map = {s.foreman_id: s for s in shifts}

    result = []
    for admin in admins:
        s = shift_map.get(admin.id)
        status = s.status if s else "not_started"

        time_str = "-"
        if s and s.submitted_at:
            local_time = s.submitted_at.astimezone(KYIV_TZ) if s.submitted_at.tzinfo else s.submitted_at.replace(tzinfo=ZoneInfo("UTC")).astimezone(KYIV_TZ)
            time_str = local_time.strftime("%H:%M")

        result.append({
            "foreman_id": admin.id,
            "foreman_name": admin.full_name,
            "shift_id": s.id if s else None,
            "status": status, # 'not_started', 'draft', 'closed', 'exported'
            "submitted_at": time_str
        })

    return {"status": "success", "data": result}

@router.get("/analytics/prints")
def get_print_analytics(
        db: Session = Depends(get_db),
        current_user: Worker = Depends(RequirePermission(Permission.VIEW_ALL_LOGS))
):
    """Гігантська аналітика: хто, кому, скільки. З порівнянням за 1, 3 і 7 днів."""
    now = datetime.now(KYIV_TZ)
    today_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    days_3_start = today_start - timedelta(days=3)
    days_7_start = today_start - timedelta(days=7)

    # Витягуємо логи за останні 7 днів
    logs = db.query(PrintLog).filter(PrintLog.timestamp >= days_7_start).all()

    # Завантажуємо імена всіх працівників для швидкого доступу
    workers = {w.id: w.full_name for w in db.query(Worker.id, Worker.full_name).all()}

    stats_global = {"today": 0, "last_3_days": 0, "last_7_days": 0}
    matrix = {} # Хто кому друкував (за сьогодні)
    worker_totals = {} # Суми по конкретних робітниках

    for log in logs:
        if not log.timestamp: continue
        log_time = log.timestamp.astimezone(KYIV_TZ) if log.timestamp.tzinfo else log.timestamp.replace(tzinfo=ZoneInfo("UTC")).astimezone(KYIV_TZ)

        target_name = workers.get(log.worker_id, "Невідомо")
        author_name = workers.get(log.printed_by_id, target_name) # Якщо автора нема, значить сам собі

        # Рахуємо загальні метрики
        stats_global["last_7_days"] += log.amount
        if log_time >= days_3_start:
            stats_global["last_3_days"] += log.amount

        # Аналітика СЬОГОДНІ
        if log_time >= today_start:
            stats_global["today"] += log.amount

            # Наповнюємо статистику по кожному робітнику
            if target_name not in worker_totals:
                worker_totals[target_name] = {"total": 0, "roles": {}}
            worker_totals[target_name]["total"] += log.amount
            worker_totals[target_name]["roles"][log.role] = worker_totals[target_name]["roles"].get(log.role, 0) + log.amount

            # Матриця: ХТО надрукував -> КОМУ
            if author_name not in matrix:
                matrix[author_name] = {}
            matrix[author_name][target_name] = matrix[author_name].get(target_name, 0) + log.amount

    # Перетворюємо матрицю у зручний формат для фронтенду
    matrix_list = []
    for author, targets in matrix.items():
        targets_list = [{"target": t, "amount": a} for t, a in targets.items()]
        matrix_list.append({"author": author, "printed_for": targets_list, "total_by_author": sum(targets.values())})

    return {
        "status": "success",
        "global_trends": stats_global,
        "worker_totals": worker_totals,
        "print_matrix": matrix_list # Хто і для кого старався
    }

@router.get("/shifts/live-attendance")
def get_live_attendance_board(
        db: Session = Depends(get_db),
        current_user: Worker = Depends(RequirePermission(Permission.VIEW_ALL_LOGS))
):
    """Повертає детальну явку онлайн: хто поставив, які конфлікти."""
    target_date = datetime.now(KYIV_TZ).date()

    # Шукаємо всі зміни за сьогодні, які вже здані
    closed_shifts = db.query(Shift).filter(Shift.date == target_date, Shift.status.in_(['closed', 'exported'])).all()

    if not closed_shifts:
        return {"status": "success", "is_empty": True, "data": []}

    shift_ids = [s.id for s in closed_shifts]
    foremen_dict = {f.id: f.full_name for f in db.query(Worker).filter(Worker.system_role.in_(["sub_admin", "super_admin"])).all()}

    attendances = db.query(Attendance, Worker).join(Worker, Attendance.worker_id == Worker.id).filter(Attendance.shift_id.in_(shift_ids)).all()

    worker_data = {}
    for att, worker in attendances:
        shift = next((s for s in closed_shifts if s.id == att.shift_id), None)
        if not shift: continue

        if worker.id not in worker_data:
            worker_data[worker.id] = {
                "worker_name": worker.full_name,
                "specialization": worker.specialization or "Різноробочий",
                "marks": [],
                "has_conflict": False
            }

        foreman_name = foremen_dict.get(shift.foreman_id, "Невідомий бригадир")
        worker_data[worker.id]["marks"].append({
            "foreman": foreman_name,
            "is_present": att.is_present,
            "hours": att.hours,
            "minutes": getattr(att, "minutes", 0)
        })

    # Визначаємо конфлікти
    for w_id, w_info in worker_data.items():
        unique_marks = set((m["is_present"], m["hours"], m["minutes"]) for m in w_info["marks"])
        if len(unique_marks) > 1:
            w_info["has_conflict"] = True

    return {"status": "success", "is_empty": False, "data": list(worker_data.values())}