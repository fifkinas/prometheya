"""The quality subsystem: the reasons dictionary, and what the scrap adds up to.

Before this the plant had one boolean per output row. It could say that a
welder scrapped five percent of his week and could not say what he scrapped or
where it was noticed, so the Friday message was a number with nowhere to go.

Two things live here. The dictionary of reasons the director edits (same shape
and same rules as the posts dictionary, owner decision D-5), and the analytics
that read the recorded scrap back.

The analytics deliberately go through core/output.consolidate_output rather
than SUM()ing in SQL. A GROUP BY would count the same scrap once per foreman
who wrote it down -- which is precisely the defect this batch was raised on,
and re-introducing it in the screen built to watch for it would be a poor joke.
"""

from datetime import date

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from core.errors import ConflictError, NotFoundError, ValidationError
from core.output import consolidate_output, defect_rate
from core.schemas import post_label
from core.stealth import NO_MASK, StealthMask
from core.timeutils import today_kyiv
from database.models import (
    AdminActionLog,
    BatteryUnit,
    DefectReason,
    Shift,
    StageEvent,
    Worker,
    WorkLog,
)

# Shown wherever a defect was recorded without naming a cause. Not a dictionary
# entry: it is the absence of one, and a director must be able to tell a blank
# field from a foreman deliberately choosing «Інше».
UNSPECIFIED = "Не вказано"


async def get_defect_reasons(db: AsyncSession, include_retired: bool = False) -> list[DefectReason]:
    """The reasons a foreman may pick from, in the director's order."""
    stmt = select(DefectReason).order_by(DefectReason.display_order, DefectReason.id)
    if not include_retired:
        stmt = stmt.where(DefectReason.is_retired.isnot(True))
    return list((await db.execute(stmt)).scalars().all())


async def create_defect_reason(db: AsyncSession, name: str, current_user: Worker) -> DefectReason:
    """A new reason. The director types Ukrainian; the text IS the stored code."""
    code = " ".join((name or "").split())
    if len(code) < 2:
        raise ValidationError("Вкажіть назву причини браку")
    if len(code) > 64:
        raise ValidationError("Назва причини занадто довга")

    dup = await db.execute(
        select(DefectReason).where(func.lower(DefectReason.code) == code.lower())
    )
    existing = dup.scalar_one_or_none()
    if existing:
        if existing.is_retired:
            raise ConflictError(
                f"Причина «{existing.code}» вже існує, але виведена з ужитку - поверніть її"
            )
        raise ConflictError(f"Причина «{existing.code}» вже існує")

    max_order = (
        await db.execute(select(func.coalesce(func.max(DefectReason.display_order), 0)))
    ).scalar_one()
    reason = DefectReason(code=code, display_order=max_order + 1)
    db.add(reason)
    db.add(
        AdminActionLog(
            admin_name=current_user.full_name,
            action_type="Якість",
            description=f"Додано причину браку «{code}»",
        )
    )
    # A race between two directors lands on uq_defect_reasons_code and the
    # central IntegrityError handler answers in Ukrainian (invariant 9).
    await db.commit()
    await db.refresh(reason)
    return reason


async def set_defect_reason_retired(
    db: AsyncSession, reason_id: int, retired: bool, current_user: Worker
) -> DefectReason:
    """Retire or restore a reason.

    Retirement takes it out of the foreman's dropdown and nothing else. Records
    that already name it keep naming it and every report keeps showing it: the
    point of recording a cause is to compare this month against last, and a
    dictionary edit that silently rewrote history would destroy exactly that.
    """
    res = await db.execute(select(DefectReason).where(DefectReason.id == reason_id))
    reason = res.scalar_one_or_none()
    if not reason:
        raise NotFoundError("Причину браку не знайдено")

    if bool(reason.is_retired) != retired:
        # An UPDATE rather than an attribute assignment: models.py declares its
        # columns in the legacy Column() style, so mypy reads the attribute as
        # Column[bool] and an assignment as a type error. This module is new and
        # therefore outside the carve-out list in pyproject.toml, which is meant
        # to shrink and never grow.
        await db.execute(
            update(DefectReason).where(DefectReason.id == reason_id).values(is_retired=retired)
        )
        verb = "Виведено з ужитку" if retired else "Повернуто"
        db.add(
            AdminActionLog(
                admin_name=current_user.full_name,
                action_type="Якість",
                description=f"{verb} причину браку «{reason.code}»",
            )
        )
        await db.commit()
        await db.refresh(reason)
    return reason


async def delete_reason(db: AsyncSession, reason_id: int, current_user: Worker) -> dict:
    """Drop a reason out of the dictionary outright.

    Retirement is the right answer for a cause the plant has stopped seeing:
    it leaves the word in the list and takes it out of the foreman's dropdown.
    What retirement is not is a way to undo a typo, and a dictionary that only
    ever grows is a dropdown a foreman reads past every shift.

    **A reason history names is not deleted («Ш-3», the owner, 16.10.2026:
    «ничего не удаляется»).** `work_logs.defect_reason`, `battery_units` and
    `stage_events` carry the reason as text with no foreign key behind it
    (models.py), so the database would let it go under filed defects; the
    refusal below stops it and names the repair — retirement, which keeps the
    word on every record and takes it out of the foreman's dropdown. What may
    still be deleted is a reason no record names: a typo noticed the same day.

    Returns what went, so the confirmation the director accepted can be
    checked against what actually happened.
    """
    res = await db.execute(select(DefectReason).where(DefectReason.id == reason_id))
    reason = res.scalar_one_or_none()
    if not reason:
        raise NotFoundError("Причину браку не знайдено")

    code = str(reason.code)

    # Every record that names it, across the three places a defect is filed.
    kept = 0
    for column in (WorkLog.defect_reason, BatteryUnit.defect_reason, StageEvent.defect_reason):
        kept += int((await db.execute(select(func.count()).where(column == code))).scalar_one())
    if kept:
        raise ConflictError(
            f"Є записи історії з причиною браку «{code}» (записів: {kept}): "
            "виведіть її з ужитку замість видалення"
        )

    await db.delete(reason)
    db.add(
        AdminActionLog(
            admin_name=current_user.full_name,
            action_type="Якість",
            description=f"Видалено причину браку «{code}» (жоден запис її не називав)",
        )
    )
    await db.commit()
    return {"id": reason_id, "code": code, "work_logs": kept}


def _bump(bucket: dict, name: str, good: int, defect: int) -> None:
    row = bucket.setdefault(name, {"good": 0, "defect": 0})
    row["good"] += good
    row["defect"] += defect


def _ranked(bucket: dict, label: str) -> list[dict]:
    """Turn a bucket into the shape the panel renders, worst quality first."""
    rows = [
        {
            label: name,
            "good": figures["good"],
            "defect": figures["defect"],
            "defect_rate": defect_rate(figures["good"], figures["defect"]),
        }
        for name, figures in bucket.items()
        if figures["good"] or figures["defect"]
    ]
    rows.sort(key=lambda r: (-r["defect"], -r["defect_rate"], str(r[label])))
    return rows


async def get_quality_analytics(
    db: AsyncSession, date_from: date, date_to: date, mask: StealthMask = NO_MASK
) -> dict:
    """Scrap over a period, broken down four ways.

    Merged per (day, worker, item, task) before anything is added up. The day is
    part of the key because the merge answers what the foremen between them say
    was made on ONE date -- two dates are two separate answers and must add up,
    while two foremen on one date are one answer and must not.

    The people `mask` hides are one row of `by_worker`, «приховано», their
    figures added after the merge («Ж-15c»).
    """
    res = await db.execute(
        select(
            Shift.date,
            WorkLog.worker_id,
            WorkLog.battery_name,
            WorkLog.task_type,
            WorkLog.shift_id,
            WorkLog.amount,
            WorkLog.is_defect,
            WorkLog.defect_reason,
            WorkLog.defect_stage,
            Worker.full_name,
            Worker.specialization,
            Worker.system_role,
        )
        .select_from(WorkLog)
        # outerjoin, never join (invariant 3): worker_id goes SET NULL on
        # deletion, and an inner join would drop a departed worker's scrap out
        # of the plant's quality history along with them.
        .outerjoin(Worker, Worker.id == WorkLog.worker_id)
        .join(Shift, WorkLog.shift_id == Shift.id)
        .where(Shift.date >= date_from, Shift.date <= date_to)
    )

    rows = []
    # Defect rows kept per shift so the breakdown by cause can be attributed to
    # the one shift whose count survived the merge.
    reasons_by_shift: dict[tuple, list[dict]] = {}
    for (
        day,
        wid,
        battery,
        task,
        shift_id,
        amount,
        is_defect,
        reason,
        stage,
        name,
        spec,
        role,
    ) in res.all():
        worker_key = wid if wid is not None else "deleted"
        key = (day, worker_key, battery, task)
        rows.append(
            {
                "key": key,
                "shift_id": shift_id,
                "amount": amount,
                "is_defect": is_defect,
                "worker_key": worker_key,
                "worker_id": wid,
                "worker_name": name or "Видалений працівник",
                "specialization": post_label(spec or role) or "-",
                "battery_name": battery or "Невідомо",
            }
        )
        if is_defect is True:
            reasons_by_shift.setdefault((key, shift_id), []).append(
                {
                    "amount": int(amount or 0),
                    "reason": reason or UNSPECIFIED,
                    "stage": stage or UNSPECIFIED,
                }
            )

    by_worker: dict = {}
    by_battery: dict = {}
    by_reason: dict = {}
    by_stage: dict = {}
    total_good = 0
    total_defect = 0

    for key, merged in consolidate_output(rows).items():
        total_good += merged["net"]
        total_defect += merged["defect"]
        person = mask.word if mask.hides(merged["worker_id"]) else merged["worker_name"]
        _bump(by_worker, person, merged["net"], merged["defect"])
        _bump(by_battery, merged["battery_name"], merged["net"], merged["defect"])

        # Only the winning shift's rows, so the causes add up to exactly the
        # defect figure shown above them rather than to every foreman's copy.
        for entry in reasons_by_shift.get((key, merged["defect_shift_id"]), []):
            _bump(by_reason, entry["reason"], 0, entry["amount"])
            _bump(by_stage, entry["stage"], 0, entry["amount"])

    return {
        "period": {"from": date_from.isoformat(), "to": date_to.isoformat()},
        "totals": {
            "good": total_good,
            "defect": total_defect,
            "defect_rate": defect_rate(total_good, total_defect),
        },
        "by_worker": _ranked(by_worker, "full_name"),
        "by_battery": _ranked(by_battery, "battery_name"),
        "by_reason": _ranked(by_reason, "reason"),
        "by_stage": _ranked(by_stage, "stage"),
    }


async def top_defect_reason(db: AsyncSession, date_from: date, date_to: date) -> dict | None:
    """The week's leading cause, for the Friday Telegram message.

    Returns None when the period recorded no scrap at all, and when every
    defect in it was filed without a cause — «головна причина: не вказано» is
    a line that teaches a reader to skip the paragraph it sits in.
    """
    analytics = await get_quality_analytics(db, date_from, date_to)
    ranked: list[dict] = analytics["by_reason"]
    for row in ranked:
        if row["reason"] != UNSPECIFIED and row["defect"] > 0:
            return row
    return None


async def today_quality_totals(db: AsyncSession) -> dict:
    """Today's three figures for «Огляд»: good, scrap, share.

    Read through `GET /director/quality-today` behind `view_all_logs`; it was
    the sessionless shop-floor TV's until «M2-31». Names deliberately left
    behind: a scrap board with names on it stops being information about the
    process and becomes an accusation about a person.
    """
    today = today_kyiv()
    totals: dict = (await get_quality_analytics(db, today, today))["totals"]
    return totals
