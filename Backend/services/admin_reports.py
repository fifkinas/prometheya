"""Everything the panel hands over as a file, and the day merge behind it.

The exports are bounded on purpose: `get_logs_dataframe` used to read the
plant's entire print history into pandas before filtering it. The day merge
below is the same arithmetic as the evening export — `core/timesheet.py` for
what is paid, `core/output.py` for what was made — because a screen and a file
that add the same rows up two ways will disagree on a shift somebody was paid
for.
"""

from datetime import date, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import pandas as pd
from fastapi import HTTPException
from sqlalchemy import func
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select

from core.role_registry import role_label
from core.schemas import post_label
from core.stealth import NO_MASK, StealthMask
from core.timesheet import MergeRule, consolidate_attendance
from core.timeutils import EPOCH, as_aware, start_of_day_kyiv, today_kyiv
from database.models import (
    Attendance,
    PrintLog,
    Shift,
    Worker,
)
from services import merge_settings
from services.director_common import MANAGEMENT_SHIFT_LABEL, mark_source_label
from services.employment_dates import had_left_before, on_the_books, on_the_staff
from services.excel_service import ROW_WORKER_ID

KYIV_TZ = ZoneInfo("Europe/Kyiv")


# How many log rows are returned at once. print_logs is the fastest-growing table
# (a row per printed label), and it used to be read IN FULL, with no date filter
# and no limit, straight into pandas.
# At the plant that would sooner or later have ended in an OOM during a routine export.
MAX_EXPORT_ROWS = 200_000

# How many days are taken when no period is given explicitly.
DEFAULT_EXPORT_DAYS = 90


async def get_logs_dataframe(
    db: AsyncSession, start_date=None, end_date=None, *, mask: StealthMask = NO_MASK
) -> pd.DataFrame:
    """
    Print operation log over a period.

    The period is effectively mandatory: if none is passed we take the last
    DEFAULT_EXPORT_DAYS days rather than all history. Whom `mask` hides reads
    «приховано» with no number («Ж-15c»); the labels are counted as they were.
    """
    if end_date is None:
        end_date = today_kyiv()
    if start_date is None:
        start_date = end_date - timedelta(days=DEFAULT_EXPORT_DAYS)

    period_start = start_of_day_kyiv(start_date)
    period_end = start_of_day_kyiv(end_date + timedelta(days=1))

    total = (
        await db.execute(
            select(func.count())
            .select_from(PrintLog)
            .where(PrintLog.timestamp >= period_start, PrintLog.timestamp < period_end)
        )
    ).scalar_one()

    if total > MAX_EXPORT_ROWS:
        raise HTTPException(
            status_code=413,
            detail=(
                f"За вибраний період {total:,} записів - це забагато для одного файлу. "
                f"Звузьте діапазон дат (ліміт - {MAX_EXPORT_ROWS:,})."
            ).replace(",", " "),
        )

    res = await db.execute(
        select(PrintLog, Worker)
        .outerjoin(Worker, PrintLog.worker_id == Worker.id)
        .where(PrintLog.timestamp >= period_start, PrintLog.timestamp < period_end)
        .order_by(PrintLog.timestamp)
    )
    data = []
    for log, worker in res.all():
        local_time = ""
        if log.timestamp:
            dt = (
                log.timestamp.replace(tzinfo=ZoneInfo("UTC"))
                if not log.timestamp.tzinfo
                else log.timestamp
            )
            local_time = dt.astimezone(KYIV_TZ).strftime("%Y-%m-%d %H:%M:%S")
        data.append(
            {
                "ID Операції": log.id,
                # A print with no worker is not always a hole in the data: a
                # trainee has no worker card at all, so the number typed at the
                # printer is the only name this row will ever have. Reading
                # «Видалений/Невідомий» there would send the director looking
                # for a worker who never existed.
                "Код співробітника": "-"
                if mask.hides(log.worker_id)
                else (worker.unique_code if worker else (log.trainee_code or "???")),
                "Співробітник": mask.name(worker.id, worker.full_name)
                if worker
                else (f"Стажер {log.trainee_code}" if log.trainee_code else "Видалений/Невідомий"),
                "Час": local_time,
                "Роль": post_label(log.role),
                "Кількість етикеток": log.amount,
            }
        )
    return pd.DataFrame(data)


async def get_workers_dataframe(
    db: AsyncSession, *, office: bool = False, mask: StealthMask = NO_MASK
) -> pd.DataFrame:
    """The «Працівники» sheet: everybody the office still has a card for.

    `on_the_books`, not the whole table. This sheet used to print every row
    `workers` had ever held, so a list handed round the plant as "who works
    here" carried people who left years ago — and carried their telephone
    numbers with them.

    `office` says whether the two contact columns are on it. Until 04.09.2026
    they always were, and the route is `DOWNLOAD_EXCEL` — which «Бригадир»
    holds — so every foreman could download the whole plant's telephone
    numbers and e-mail addresses, the director's included, in one click
    (M2-19-5). The same `EXPORT_SALARY` line that the roster payload and the
    «До заповнення» worklist already draw, drawn here too.

    **Default False, and that is the point of the default.** A caller that
    forgets the argument prints a sheet with nothing personal on it; a caller
    that forgets it the other way round would have leaked the plant's contacts
    to whoever it serves. Keyword-only for the same reason: no positional
    caller can hand it a truthy value by accident.

    `mask` («Ж-15c»): the sheet is the plant's list of people, not a timesheet,
    so whom it hides has no line at all, as in the roster on the screen.
    """
    # The partner from Dnipro («У-1») is not on the plant's roster sheet.
    res = await db.execute(select(Worker).where(on_the_books(), on_the_staff()))
    data = [
        {
            "Унікальний код": w.unique_code,
            "ПІБ": w.full_name,
            # Between «ПІБ» and «Роль в системі», where they have always been:
            # pandas takes the column order from the first row's keys, and the
            # office workbook is a file somebody has saved a template against.
            **({"Email": w.email, "Телефон": w.phone} if office else {}),
            "Роль в системі": role_label(w.system_role),
            "Спеціалізація": post_label(w.specialization) if w.specialization else "-",
        }
        for w in res.scalars().all()
        if not mask.hides(w.id)
    ]
    return pd.DataFrame(data)


async def get_stats_dataframe(db: AsyncSession, mask: StealthMask = NO_MASK) -> pd.DataFrame:
    """
    Print totals by person and role.

    Aggregated in SQL, not in pandas. This used to read ALL of print_logs --
    a row per label for the plant's entire history -- and only then run a
    groupby. Now the database returns as many rows as there are
    worker+role pairs, regardless of how big the log is. The people `mask`
    hides are «приховано», one line a role, their labels added up («Ж-15c»).
    """
    # Grouping by the columns themselves rather than by coalesce(...) or `id IN (...)`:
    # Postgres matches the GROUP BY expression against the SELECT expression character by
    # character, and SQLAlchemy substitutes DIFFERENT parameters for two identical
    # expressions -- so the database refuses with a GroupingError. NULLs group together
    # anyway, so deleted and hidden people get their word on the Python side.
    res = await db.execute(
        select(
            Worker.id,
            Worker.full_name,
            PrintLog.role,
            func.sum(PrintLog.amount).label("amount"),
        )
        .outerjoin(Worker, PrintLog.worker_id == Worker.id)
        .group_by(Worker.id, Worker.full_name, PrintLog.role)
    )
    # Added up again under the name shown: two hidden people of one role are one line.
    totals: dict[tuple[str | None, str | None], int] = {}
    for worker_id, full_name, role, amount in res.all():
        shown = (mask.word if mask.hides(worker_id) else full_name, role)
        totals[shown] = totals.get(shown, 0) + int(amount or 0)
    rows = sorted(totals.items(), key=lambda line: -line[1])
    if not rows:
        return pd.DataFrame(columns=["Співробітник", "Роль", "Всього надруковано (шт)"])

    return pd.DataFrame(
        [
            {
                "Співробітник": full_name or "Видалений/Невідомий",
                "Роль": post_label(role),
                "Всього надруковано (шт)": amount,
            }
            for (full_name, role), amount in rows
        ]
    )


async def _gather_consolidated_attendance(
    db: AsyncSession,
    shifts,
    work_date: date,
    rule: MergeRule | None = None,
    mask: StealthMask = NO_MASK,
) -> dict:
    """One merged attendance record per worker across the day's shifts.

    `work_date` decides nothing but `had_left_before`, and it is passed rather
    than read off `shifts[0]` so an empty day still answers. `rule` is the
    director's merge rule when the caller already holds it (the period
    day-book reads it once for all its days); otherwise it is read here.
    """
    shift_ids = [s.id for s in shifts]
    a_res = await db.execute(
        select(Attendance, Worker)
        # Outer join (invariant 3): worker_id goes SET NULL on deletion (D-3),
        # and an inner join dropped a deleted person's hours from the export.
        .outerjoin(Worker, Attendance.worker_id == Worker.id)
        .where(Attendance.shift_id.in_(shift_ids))
    )
    attendances = a_res.all()
    # as_aware/EPOCH instead of datetime.min: a naive bound next to a timestamptz
    # crashed sorted() with a TypeError as soon as one shift had no submitted_at.
    # A draft (preview mode) has no submitted_at yet -- its freshest autosave
    # stands in, so its marks still order against closed statements sensibly.
    shift_time_map = {s.id: as_aware(s.submitted_at or s.last_activity_at) for s in shifts}

    # Foreman names for the «Коментарі» column: every note is prefixed with
    # who wrote it, since several foremen may comment on the same person.
    f_res = await db.execute(
        select(Worker.id, Worker.full_name).where(
            Worker.id.in_({s.foreman_id for s in shifts if s.foreman_id})
        )
    )
    # The people of a timesheet are named whole; who wrote the note is a doer
    # like any other, so `mask` stands over him alone («Ж-15b», «Ж-15c»).
    foreman_names = {
        foreman_id: mask.author(name, foreman_id) or "Невідомо"
        for foreman_id, name in f_res.tuples().all()
    }
    shift_foreman_map = {
        # «Х-10»: the management correction has no foreman, and says what it is.
        s.id: (
            MANAGEMENT_SHIFT_LABEL
            if s.is_management
            else foreman_names.get(s.foreman_id, "Невідомо")
        )
        for s in shifts
    }
    management_ids = {s.id for s in shifts if s.is_management}

    worker_attendances: dict[int | str, dict[str, Any]] = {}
    for att, worker in attendances:
        # The same rule as the 17:40 export, and for the same reason: this
        # download and that file are one day's payroll in two documents.
        if had_left_before(worker, work_date):
            continue
        # Deleted workers pool into one row: SET NULL erases which worker it
        # was, the same convention the output sheet uses for work_logs.
        wid = worker.id if worker else f"deleted:{att.worker_id}"
        if wid not in worker_attendances:
            worker_attendances[wid] = {
                "Працівник": worker.full_name if worker else "Видалений працівник",
                "Спеціалізація": (worker.specialization or worker.system_role) if worker else "-",
                "records": [],
                "comments": [],
            }
        comment = getattr(att, "comment", None)
        if comment:
            # «ДФ-3»: a person's own mark in the management shift says so.
            author = mark_source_label(
                shift_foreman_map.get(att.shift_id, "Невідомо"),
                is_management=att.shift_id in management_ids,
                worker_id=att.worker_id,
                edited_by_id=att.edited_by_id,
                locked_at=att.locked_at,
            )
            worker_attendances[wid]["comments"].append(f"{author}: {comment}")
        worker_attendances[wid]["records"].append(
            {
                "is_present": att.is_present,
                "hours": att.hours,
                "minutes": getattr(att, "minutes", 0),
                "absence_reason": getattr(att, "absence_reason", None),
                "submitted_at": shift_time_map.get(att.shift_id, EPOCH),
                # The submitting foreman's own auto row -- outranked by any
                # manual mark inside core.timesheet, not here.
                "is_auto": att.is_auto_self,
                # The director's override stamp, carried for core.timesheet to
                # act on. Missing it here would make this export disagree with
                # the 17:40 one about a day the director had already settled --
                # the exact divergence this shared rule exists to prevent.
                "locked_at": getattr(att, "locked_at", None),
            }
        )

    # core.timesheet, not a local copy: this export and the automated 17:40 one are
    # the same day's payroll figures in two documents, and they each used to
    # implement the rule themselves.
    # And the director's rule («Р-22»), read once for the whole day, for the
    # same reason: two documents, one settlement.
    if rule is None:
        rule = await merge_settings.load_rule(db)
    consolidated_att = {}
    for wid, w_data in worker_attendances.items():
        paid = consolidate_attendance(w_data["records"], rule)
        if paid:
            consolidated_att[wid] = {**w_data, **paid}
    return consolidated_att


async def _consolidated_output_rows(db: AsyncSession, shift_ids: list) -> list[dict]:
    """The «Виробіток» rows for a set of shifts.

    This used to be a third private copy of the merge — the same `+=` across
    every foreman's rows, with no is_defect filter, as the evening export and
    the phase chart carried. Three copies is how a doubled figure survives:
    every screen agreed with every other, because all three were wrong in the
    same direction. It now calls the one implementation, so the director's
    manual «Виробіток» download cannot drift from the file the plant is sent.
    """
    # Imported inside the function, not at module level: export_job pulls in the
    # Drive and Telegram clients, and admin_service is imported by routers that
    # have no business waking those up to answer a roster request.
    from services.export_job import consolidate_shift_logs

    return await consolidate_shift_logs(db, shift_ids)


def _attendance_sheet_rows(consolidated_att: dict) -> list[dict]:
    """The «Явка» rows a director reads: status and hours in Ukrainian."""
    att_data = []
    reason_map = {
        "sick": "Лікарняний",
        "vacation": "Відпустка",
        "personal": "Відгул",
        "truancy": "Прогул",
    }
    for wid, data in consolidated_att.items():
        att_data.append(
            {
                # Not printed: the last key of «посада → прізвище → id».
                ROW_WORKER_ID: wid if isinstance(wid, int) else 0,
                "Працівник": data["Працівник"],
                "Спеціалізація": post_label(data["Спеціалізація"]),
                "Явка": "Так"
                if data["is_present"]
                else reason_map.get(data["absence_reason"], "Прогул"),
                "Відпрацьовані години": (
                    f"{data['hours']} год"
                    + (f" {data['minutes']} хв" if data["minutes"] > 0 else "")
                )
                if data["is_present"]
                else "-",
                # Every foreman's note, each prefixed with its author. Appended
                # last so the sheet's positional styling (status colours on C,
                # hours warning on D) keeps pointing at the same columns.
                "Коментарі": "; ".join(data.get("comments", [])),
            }
        )
    return att_data


async def _day_shifts(db: AsyncSession, target_date: date, include_drafts: bool) -> list:
    """The day's shifts feeding a merge; 404 when the day has nothing to merge.

    Final mode reads submitted statements only. Preview mode (include_drafts)
    also pulls shifts still in draft -- the director's intermediate merge shows
    the day as it stands, clearly labelled, before anyone pressed submit.
    """
    statuses = ["draft", "closed", "exported"] if include_drafts else ["closed", "exported"]
    s_res = await db.execute(
        select(Shift).where(Shift.date == target_date, Shift.status.in_(statuses))
    )
    shifts = list(s_res.scalars().all())
    if not shifts:
        detail = (
            "Змін за цю дату не знайдено"
            if include_drafts
            else "Закритих змін за цю дату не знайдено"
        )
        raise HTTPException(status_code=404, detail=detail)
    return shifts


async def get_attendance_rows(
    db: AsyncSession,
    target_date: date,
    include_drafts: bool = False,
    mask: StealthMask = NO_MASK,
) -> list[dict]:
    """The merged «Явка» sheet rows for one day (the same merge as the exports)."""
    shifts = await _day_shifts(db, target_date, include_drafts)
    consolidated_att = await _gather_consolidated_attendance(db, shifts, target_date, mask=mask)
    return _attendance_sheet_rows(consolidated_att)


async def get_output_rows(
    db: AsyncSession, target_date: date, include_drafts: bool = False
) -> list[dict]:
    """The merged «Виробіток» sheet rows for one day."""
    shifts = await _day_shifts(db, target_date, include_drafts)
    return await _consolidated_output_rows(db, [s.id for s in shifts])


async def get_daily_shift_data(
    db: AsyncSession,
    target_date: date,
    rule: MergeRule | None = None,
    mask: StealthMask = NO_MASK,
) -> tuple[list, list]:
    shifts = await _day_shifts(db, target_date, include_drafts=False)

    consolidated_att = await _gather_consolidated_attendance(db, shifts, target_date, rule, mask)
    output_rows = await _consolidated_output_rows(db, [s.id for s in shifts])
    return _attendance_sheet_rows(consolidated_att), output_rows
