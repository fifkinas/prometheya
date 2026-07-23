from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from database.config import get_db
from database.models import Worker, Shift, PrintLog, Attendance
from core.security import RequirePermission, Permission
from core.schemas import ROLE_TRANSLATIONS

router = APIRouter(prefix="/api/v1/director", tags=["director"])
KYIV_TZ = ZoneInfo("Europe/Kyiv")

# Словник пріоритетів для правильного сортування на фронтенді (як у Excel)
ROLE_PRIORITY = {
    'Директор': 1, 'Керівник': 2, 'Керівник зміни': 3, 'Бригадир': 4,
    'Груп лідер': 5, 'Продукт інженер': 6, 'Індастріал інженер': 7,
    'Старший пайщик': 8, 'Старший сварщик': 9, 'Пайщик': 10,
    'Сварщик': 11, 'Оператор позиції комплектування': 12, 'Препаратор': 13,
    'Фідер': 14, 'Упаковщик': 15, 'Різноробочий': 16, 'Стажер': 17, 'Студент': 18
}

def _to_kyiv_time(dt: datetime) -> datetime:
    """Хелпер для безпечної конвертації часу у Київський пояс."""
    if not dt:
        return None
    return dt.astimezone(KYIV_TZ) if dt.tzinfo else dt.replace(tzinfo=ZoneInfo("UTC")).astimezone(KYIV_TZ)


@router.get("/shifts/live")
def get_live_shifts_status(
        db: Session = Depends(get_db),
        current_user: Worker = Depends(RequirePermission(Permission.VIEW_ALL_LOGS))
):
    """Панель реального часу: хто з бригадирів здав зміну, а хто ще ні."""
    target_date = datetime.now(KYIV_TZ).date()

    admins = db.query(Worker).filter(Worker.system_role.in_(["sub_admin", "super_admin"])).all()
    shifts = db.query(Shift).filter(Shift.date == target_date).all()

    shift_map = {s.foreman_id: s for s in shifts}
    result = []

    for admin in admins:
        s = shift_map.get(admin.id)
        status = s.status if s else "not_started"
        time_str = "-"

        # БРОНЯ: безпечна перевірка submitted_at
        submitted_time = getattr(s, 'submitted_at', None) if s else None
        if submitted_time:
            local_time = _to_kyiv_time(submitted_time)
            time_str = local_time.strftime("%H:%M")

        result.append({
            "foreman_id": admin.id,
            "foreman_name": admin.full_name,
            "shift_id": s.id if s else None,
            "status": status,
            "submitted_at": time_str
        })

    # Сортуємо бригадирів за алфавітом
    result.sort(key=lambda x: x["foreman_name"])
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

    logs = db.query(PrintLog).filter(PrintLog.timestamp >= days_7_start).all()
    workers = {w.id: w.full_name for w in db.query(Worker.id, Worker.full_name).all()}

    stats_global = {"today": 0, "last_3_days": 0, "last_7_days": 0}
    matrix = {}
    worker_totals = {}

    for log in logs:
        # БРОНЯ: пропускаємо пошкоджені записи без дати
        if not getattr(log, 'timestamp', None):
            continue

        log_time = _to_kyiv_time(log.timestamp)
        target_name = workers.get(log.worker_id, "Невідомо")
        author_name = workers.get(log.printed_by_id, target_name)

        stats_global["last_7_days"] += log.amount
        if log_time >= days_3_start:
            stats_global["last_3_days"] += log.amount

        if log_time >= today_start:
            stats_global["today"] += log.amount

            if target_name not in worker_totals:
                worker_totals[target_name] = {"total": 0, "roles": {}}
            worker_totals[target_name]["total"] += log.amount
            worker_totals[target_name]["roles"][log.role] = worker_totals[target_name]["roles"].get(log.role, 0) + log.amount

            if author_name not in matrix:
                matrix[author_name] = {}
            matrix[author_name][target_name] = matrix[author_name].get(target_name, 0) + log.amount

    matrix_list = []
    for author, targets in matrix.items():
        targets_list = [{"target": t, "amount": a} for t, a in targets.items()]
        # Сортуємо цілі всередині автора за кількістю наліпок (найбільші зверху)
        targets_list.sort(key=lambda x: x["amount"], reverse=True)
        matrix_list.append({"author": author, "printed_for": targets_list, "total_by_author": sum(targets.values())})

    # Сортуємо самих авторів за загальною кількістю надрукованого
    matrix_list.sort(key=lambda x: x["total_by_author"], reverse=True)

    return {
        "status": "success",
        "global_trends": stats_global,
        "worker_totals": worker_totals,
        "print_matrix": matrix_list
    }


@router.get("/shifts/live-attendance")
def get_live_attendance_board(
        db: Session = Depends(get_db),
        current_user: Worker = Depends(RequirePermission(Permission.VIEW_ALL_LOGS))
):
    """Повертає детальну явку онлайн: хто поставив, які конфлікти (з сортуванням за посадою)."""
    target_date = datetime.now(KYIV_TZ).date()

    closed_shifts = db.query(Shift).filter(Shift.date == target_date, Shift.status.in_(['closed', 'exported'])).all()

    if not closed_shifts:
        return {"status": "success", "is_empty": True, "data": []}

    shift_ids = [s.id for s in closed_shifts]
    # Оптимізація: O(1) доступ до змін замість пошуку в циклі
    shift_map = {s.id: s for s in closed_shifts}
    foremen_dict = {f.id: f.full_name for f in db.query(Worker).filter(Worker.system_role.in_(["sub_admin", "super_admin"])).all()}

    attendances = db.query(Attendance, Worker).join(Worker, Attendance.worker_id == Worker.id).filter(Attendance.shift_id.in_(shift_ids)).all()

    worker_data = {}
    for att, worker in attendances:
        shift = shift_map.get(att.shift_id)
        if not shift: continue

        if worker.id not in worker_data:
            # Перекладаємо на українську для сортування та гарного відображення
            spec_ua = ROLE_TRANSLATIONS.get(worker.specialization, worker.specialization) if worker.specialization else "Різноробочий"

            worker_data[worker.id] = {
                "worker_name": worker.full_name,
                "specialization": spec_ua,
                "marks": [],
                "has_conflict": False,
                "_priority": ROLE_PRIORITY.get(spec_ua, 99) # Приховане поле для сортування
            }

        foreman_name = foremen_dict.get(shift.foreman_id, "Невідомий бригадир")
        worker_data[worker.id]["marks"].append({
            "foreman": foreman_name,
            "is_present": att.is_present,
            "hours": att.hours,
            "minutes": getattr(att, "minutes", 0)
        })

    # Визначаємо конфлікти
    for w_info in worker_data.values():
        unique_marks = set((m["is_present"], m["hours"], m["minutes"]) for m in w_info["marks"])
        if len(unique_marks) > 1:
            w_info["has_conflict"] = True

    # 🔥 СОРТУЄМО: спочатку за пріоритетом (керівництво вище), потім за алфавітом (ім'я)
    sorted_data = sorted(list(worker_data.values()), key=lambda x: (x["_priority"], x["worker_name"]))

    # Видаляємо службове поле _priority перед відправкою на фронтенд, щоб не смітити в JSON
    for item in sorted_data:
        del item["_priority"]

    return {"status": "success", "is_empty": False, "data": sorted_data}