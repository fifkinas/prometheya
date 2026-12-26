"""Closing the drafts «ДФ-1» left behind — an owner-gated repair, run by hand.

Before fix A (`50eba49`) one look at «Панель бригадира» put a self-marked
shift back to draft and filled it with everybody the holder may mark, at nine
hours each. Nothing closed it again, so the holder's own mark sat inside a
draft that no board, export or merge reads. On the plant, read on 02.10.2026:
the programmer's shifts 2110, 1563, 624 and 599 — no line-paid person's.

Per shift, all or nothing. The shift must still be a draft nobody handed in,
have a holder, and hold the holder's own row marked by the holder
(`edited_by_id == foreman_id`, the self-mark's signature). Then the rows
nobody marked by hand — `edited_by_id IS NULL` and not locked, the defaults
the look inserted — are removed; a row somebody did mark, or the director
locked, is kept and named in the report; the shift goes back to `closed`, the
state the self-mark left it in; one journal row says so.

No attendance history is written: the removed rows sat in a draft, which the
board, the export and the pay never read, so nobody's record changes.

What follows on the plant, stated rather than hidden: a closed shift of a past
date is a candidate of the hourly catch-up (`export_job`), so each repaired
date gets a «Корекція» file and a Telegram line to management — legitimate,
the holder's own hours, never exported before.

`scripts/repair_self_marked_drafts.py` is the door; it plans by default and
writes only with `--apply`. An image without this module is an image without
fix A, and there the script cannot even import — which is the point: before
the fix, one more look at the panel undoes the repair.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from database.models import AdminActionLog, Attendance, Shift, Worker

ACTOR = "Ремонт ДФ-1 (скрипт)"
JOURNAL = "Зміна"


@dataclass
class ShiftRepair:
    """What the repair finds in one shift, or why it touches nothing."""

    shift_id: int
    work_date: date | None = None
    holder: str | None = None
    own_mark: str | None = None
    refusal: str | None = None
    removed: int = 0
    # Rows the repair leaves in place besides the holder's own: marked by a
    # person or locked by the director. Named, so the owner sees them.
    kept: list[str] = field(default_factory=list)
    applied: bool = False


def _mark_words(row: Attendance) -> str:
    if not row.is_present:
        return row.absence_reason or "відсутній"
    if row.minutes:
        return f"{row.hours} год {row.minutes} хв"
    return f"{row.hours} год"


async def plan_repair(db: AsyncSession, shift_id: int, *, lock: bool = False) -> ShiftRepair:
    """Read one shift and say what the repair would do. Writes nothing."""
    report = ShiftRepair(shift_id=shift_id)
    query = select(Shift).where(Shift.id == shift_id)
    if lock:
        query = query.with_for_update()
    shift = (await db.execute(query)).scalar_one_or_none()
    if shift is None:
        report.refusal = f"Зміни #{shift_id} немає."
        return report
    report.work_date = shift.date

    holder = await db.get(Worker, shift.foreman_id) if shift.foreman_id else None
    report.holder = holder.full_name if holder else None
    if shift.status != "draft":
        report.refusal = f"Зміна #{shift_id} уже не чернетка ({shift.status}) - ремонтувати нічого."
        return report
    if shift.submitted_at is not None:
        report.refusal = f"Зміну #{shift_id} колись здавали - це не ДФ-1."
        return report
    if holder is None:
        report.refusal = f"У зміни #{shift_id} немає власника."
        return report

    rows = (
        await db.execute(
            select(Attendance, Worker.full_name)
            .outerjoin(Worker, Worker.id == Attendance.worker_id)
            .where(Attendance.shift_id == shift_id)
        )
    ).all()
    own = [row for row, _ in rows if row.worker_id == holder.id]
    if not own:
        report.refusal = (
            f"У зміні #{shift_id} немає власної відмітки {holder.full_name} - це не ДФ-1."
        )
        return report
    if own[0].edited_by_id != holder.id:
        report.refusal = (
            f"Відмітку {holder.full_name} у зміні #{shift_id} записала інша людина - це не ДФ-1."
        )
        return report
    report.own_mark = _mark_words(own[0])

    for row, name in rows:
        if row.worker_id == holder.id:
            continue
        if row.edited_by_id is None and row.locked_at is None:
            report.removed += 1
        else:
            report.kept.append(name or f"#{row.worker_id}")
    report.kept.sort()
    return report


async def apply_repair(db: AsyncSession, shift_id: int) -> ShiftRepair:
    """Repair one shift in its own transaction, re-reading it under a lock.

    The plan is read again with the shift row locked, so a foreman who submits
    between the dry run and this call makes it refuse instead of undoing his
    submit. Commits; on a refusal rolls back and touches nothing.
    """
    report = await plan_repair(db, shift_id, lock=True)
    if report.refusal is not None:
        await db.rollback()
        return report

    shift = (await db.execute(select(Shift).where(Shift.id == shift_id))).scalar_one()
    await db.execute(
        delete(Attendance).where(
            Attendance.shift_id == shift_id,
            Attendance.worker_id != shift.foreman_id,
            Attendance.edited_by_id.is_(None),
            Attendance.locked_at.is_(None),
        )
    )
    shift.status = "closed"
    db.add(
        AdminActionLog(
            admin_name=ACTOR,
            action_type=JOURNAL,
            description=(
                f"Ремонт ДФ-1: зміна #{shift_id} закрита з однією відміткою, "
                f"знято {report.removed} типових рядків"
            ),
            # Whose own mark the shift was opened by.
            subject_worker_id=shift.foreman_id,
        )
    )
    await db.commit()
    report.applied = True
    return report


def report_line(report: ShiftRepair) -> str:
    """One line per shift, the way the owner reads it in the terminal."""
    head = f"[РЕМОНТ ДФ-1] зміна #{report.shift_id}"
    if report.work_date is not None:
        head += f" ({report.work_date.strftime('%d.%m.%Y')}"
        head += f", {report.holder})" if report.holder else ")"
    if report.refusal is not None:
        return f"{head}: ВІДМОВА - {report.refusal}"
    verb = "знято" if report.applied else "буде знято"
    state = "закрито" if report.applied else "буде закрито"
    kept = ", ".join(report.kept) if report.kept else "-"
    return (
        f"{head}: {verb} {report.removed} типових рядків, власна відмітка «{report.own_mark}» "
        f"лишається, зміну {state}; відмічені вручну й лишаються: {kept}"
    )
