"""How much was made today, by phase and by person.

Every figure here is built on the `core/output.py` merge the evening export
uses, and that is the whole point: each screen used to sum the rows its own
way, so a worker two foremen had both written up counted twice, on the chart
and in the file, which agreed with each other and were both wrong.
"""

from datetime import date, datetime, timedelta
from typing import Any

from sqlalchemy import case, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from core.output import consolidate_output, defect_rate
from core.schemas import post_label
from core.stealth import NO_MASK, StealthMask
from database.models import (
    PrintLog,
    Shift,
    Worker,
    WorkLog,
)
from services.director_common import KYIV_TZ


async def get_print_analytics(db: AsyncSession, mask: StealthMask = NO_MASK) -> dict:
    """
    Summary for the director's dashboard:
      - global_trends -- how many labels were printed today / over 3 / over 7 days;
      - worker_totals -- how many were printed for each worker (broken down by role);
      - print_matrix  -- who actually pressed the button and who they printed for.

    The two splits are keyed by the name, so the people `mask` hides fall under
    one «приховано» with their labels added up («Ж-15c»).
    """
    now = datetime.now(KYIV_TZ)
    today_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    d3_start = today_start - timedelta(days=2)  # today plus the two preceding days
    d7_start = today_start - timedelta(days=6)

    res_trends = await db.execute(
        select(
            func.coalesce(
                func.sum(case((PrintLog.timestamp >= today_start, PrintLog.amount), else_=0)), 0
            ),
            func.coalesce(
                func.sum(case((PrintLog.timestamp >= d3_start, PrintLog.amount), else_=0)), 0
            ),
            func.coalesce(func.sum(PrintLog.amount), 0),
        ).where(PrintLog.timestamp >= d7_start)
    )
    today_sum, d3_sum, d7_sum = res_trends.one()

    # Two separate roles for the workers table: who was printed for, and who printed.
    Target = aliased(Worker)  # noqa: N806 — a mapper alias is a class, PascalCase is the convention
    Author = aliased(Worker)  # noqa: N806

    res_logs = await db.execute(
        select(
            PrintLog.role,
            PrintLog.amount,
            PrintLog.trainee_code,
            Target.id,
            Target.full_name,
            Author.id,
            Author.full_name,
        )
        # outerjoin, not join (invariant 3). Labels for a trainee are printed for
        # nobody -- worker_id stays NULL -- and an inner join dropped that row
        # entirely, hiding from the director the one kind of print they cannot
        # check any other way. A deleted worker's prints used to vanish here too.
        .outerjoin(Target, PrintLog.worker_id == Target.id)
        .outerjoin(Author, PrintLog.printed_by_id == Author.id)
        .where(PrintLog.timestamp >= today_start)
    )

    worker_totals: dict = {}
    matrix: dict = {}

    for role, amount, code, target_id, target_name, author_id, author_name in res_logs.all():
        amount = amount or 0
        role = role or "-"
        # A trainee has no worker card, so there is no name to fall back to: the
        # number IS the identity, and the row reads «Стажер 021».
        target_name = mask.name(target_id, target_name) or (
            f"Стажер {code}" if code else "Невідомий"
        )
        # A print from the tablet has no author -- show it as a self-service print.
        author_name = mask.name(author_id, author_name) or target_name

        entry = worker_totals.setdefault(target_name, {"total": 0, "roles": {}})
        entry["total"] += amount
        entry["roles"][role] = entry["roles"].get(role, 0) + amount

        author_entry = matrix.setdefault(author_name, {"targets": {}, "total": 0})
        author_entry["targets"][target_name] = author_entry["targets"].get(target_name, 0) + amount
        author_entry["total"] += amount

    print_matrix = [
        {
            "author": author,
            "printed_for": sorted(
                [{"target": t, "amount": a} for t, a in data["targets"].items()],
                key=lambda x: x["amount"],
                reverse=True,
            ),
            "total_by_author": data["total"],
        }
        for author, data in matrix.items()
    ]
    print_matrix.sort(key=lambda x: x["total_by_author"], reverse=True)

    return {
        "global_trends": {
            "today": int(today_sum or 0),
            "last_3_days": int(d3_sum or 0),
            "last_7_days": int(d7_sum or 0),
        },
        "worker_totals": worker_totals,
        "print_matrix": print_matrix,
    }


async def get_phases_analytics(db: AsyncSession) -> list[dict]:
    """How many units of output were made today, broken down by phase ("Паяння"/"Зварювання"/"Збірка")."""
    target_date = datetime.now(KYIV_TZ).date()

    # SUM in SQL is what this used to be, and it counted the same worker's day
    # once per foreman who recorded it -- the identical `+=` the evening export
    # carried, so the chart and the report inflated together and agreed. The
    # rows are merged per (worker, item, task) in core/output.py first and only
    # then added up by phase, so this chart and the export now say the same
    # thing because they are the same arithmetic.
    res = await db.execute(
        select(
            WorkLog.task_type,
            WorkLog.worker_id,
            WorkLog.battery_name,
            WorkLog.shift_id,
            WorkLog.amount,
            WorkLog.is_defect,
        )
        .join(Shift, WorkLog.shift_id == Shift.id)
        .where(Shift.date == target_date)
    )

    rows = [
        {
            "key": (worker_id, battery_name, task_type),
            "shift_id": shift_id,
            "amount": amount,
            "is_defect": is_defect,
            "task_type": task_type,
        }
        for task_type, worker_id, battery_name, shift_id, amount, is_defect in res.all()
    ]

    totals: dict[str, int] = {}
    for merged in consolidate_output(rows).values():
        task_type = merged["task_type"]
        name = task_type.value if hasattr(task_type, "value") else str(task_type or "-")
        totals[name] = totals.get(name, 0) + merged["net"]

    data: list[dict[str, Any]] = [
        {"name": name, "Кількість": total} for name, total in totals.items()
    ]
    data.sort(key=lambda x: x["Кількість"], reverse=True)
    return data


async def get_worker_output(
    db: AsyncSession, target_date: date, mask: StealthMask = NO_MASK
) -> list[dict]:
    """Who made how much today — the question the control panel could not answer.

    The panel had the phase chart and nothing else: three bars totalling the
    shop, with no way to see that one person built ninety of them and another
    none. This is that list, and it is deliberately built from the same
    core/output.py merge the evening export uses, so a figure the director reads
    here is the figure that will be in the file — the previous arrangement, where
    each screen summed the rows its own way, is exactly how a doubled total
    stayed invisible for as long as it did.

    Only workers with output are returned (owner: «коли він є»). outerjoin
    (invariant 3) so a worker deleted mid-day still accounts for what they made.

    The people `mask` hides are one row, «приховано» with no id and no post,
    their figures added after the merge («Ж-15c»): the plant's total does not
    move, and the callers who need every id ask without a mask.
    """
    res = await db.execute(
        select(
            WorkLog.worker_id,
            WorkLog.battery_name,
            WorkLog.task_type,
            WorkLog.shift_id,
            WorkLog.amount,
            WorkLog.is_defect,
            Worker.full_name,
            Worker.specialization,
            Worker.system_role,
        )
        .select_from(WorkLog)
        .outerjoin(Worker, Worker.id == WorkLog.worker_id)
        .join(Shift, WorkLog.shift_id == Shift.id)
        .where(Shift.date == target_date)
    )

    rows = []
    for wid, battery, task, shift_id, amount, is_defect, name, spec, role in res.all():
        # Deleted workers pool into one row, the same convention the export uses:
        # SET NULL erased which of them it was.
        worker_key = wid if wid is not None else "deleted"
        rows.append(
            {
                "key": (worker_key, battery, task),
                "shift_id": shift_id,
                "amount": amount,
                "is_defect": is_defect,
                "worker_key": worker_key,
                "worker_name": name or "Видалений працівник",
                "specialization": post_label(spec or role) or "-",
            }
        )

    # Merged per job first, then added up per person: a worker's soldering and
    # welding are two jobs, and each is minimised against the foremen separately
    # before either counts towards their day.
    by_worker: dict = {}
    for merged in consolidate_output(rows).values():
        wk = merged["worker_key"]
        hidden = wk != "deleted" and mask.hides(wk)
        if hidden:
            wk = "hidden"
        if wk not in by_worker:
            by_worker[wk] = {
                "worker_id": None if wk in ("deleted", "hidden") else wk,
                "full_name": mask.word if hidden else merged["worker_name"],
                "specialization": "-" if hidden else merged["specialization"],
                "good": 0,
                "defect": 0,
            }
        by_worker[wk]["good"] += merged["net"]
        by_worker[wk]["defect"] += merged["defect"]

    data = [
        {**row, "defect_rate": defect_rate(row["good"], row["defect"])}
        for row in by_worker.values()
        if row["good"] or row["defect"]
    ]
    data.sort(key=lambda x: (-x["good"], x["full_name"]))
    return data


async def worker_output_totals(db: AsyncSession, target_date: date) -> dict[int, dict[str, int]]:
    """`{worker_id: {"good", "defect"}}` for one day — recorded work, not labels.

    Built on get_worker_output rather than beside it, so the figure the roster
    shows and the figure the export writes cannot drift apart. That is not
    caution for its own sake: the whole reason this function exists is that the
    plant reads two different counts of one person's day as if they were one
    number, and a third way of summing them would make it worse.

    Deleted workers pool into a "deleted" key upstream and are dropped here —
    a roster row belongs to somebody who still has an id.
    """
    return {
        row["worker_id"]: {"good": row["good"], "defect": row["defect"]}
        for row in await get_worker_output(db, target_date)
        if row["worker_id"] is not None
    }
