import asyncio
import re
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Literal
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field, field_validator, model_validator
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select

from core.logger import logger
from core.ratelimit import RateLimit
from core.security import Permission, RequirePermission
from core.timeutils import content_disposition, today_kyiv
from database.config import get_db
from database.models import Shift, Worker
from services import (
    admin_service,
    defect_service,
    director_service,
    export_job,
    export_settings,
    journal_retention,
    payments,
    worker_requests,
)
from services.announce_service import speak_text
from services.broadcast_service import audio_selfcheck, send_telegram_broadcast
from services.excel_service import generate_corporate_worklog_buffer, generate_shift_report_buffer
from services.spec_order import spec_priority_map
from services.ws_manager import manager

router = APIRouter(prefix="/api/v1/director", tags=["director"])
KYIV_TZ = ZoneInfo("Europe/Kyiv")


class BroadcastRequest(BaseModel):
    text: str = Field(min_length=1, max_length=1000)
    target: Literal["telegram", "audio"]


class DirectorAttendanceUpdate(BaseModel):
    is_present: bool
    hours: int = Field(default=0, ge=0, le=24)
    minutes: int = Field(default=0, ge=0, le=59)
    absence_reason: str | None = None
    # Same convention as the foreman schema: absent = leave the stored note
    # alone, "" = clear it, text = set it.
    comment: str | None = Field(default=None, max_length=500)


class DefectReasonPayload(BaseModel):
    name: str = Field(min_length=2, max_length=64)


class DefectReasonRetirePayload(BaseModel):
    is_retired: bool


class BatteryLabelLinePayload(BaseModel):
    # `^[^\r\n]*$` for the reason BatteryPrintRequest is pattern-restricted:
    # these strings end up in an EZPL stream, EZPL is a line protocol, and a
    # newline inside a field starts a new command to the printer. A blacklist
    # rather than a whitelist because the wording is free-form Ukrainian and
    # the owner is the one inventing it.
    label: str = Field(min_length=1, max_length=40, pattern=r"^[^\r\n]*$")
    # Empty is meaningful and not an oversight: a line with no value is not
    # printed, which is how «з елементами / без елементів» works without a
    # second setting.
    value: str = Field(default="", max_length=60, pattern=r"^[^\r\n]*$")


class WeightUnitPayload(BaseModel):
    # The same shape ck_weight_units_code enforces. A unit is printed straight
    # into an EZPL field, so a space or a newline in it is a command to the
    # printer, not a character on the sticker.
    code: str = Field(min_length=1, max_length=12, pattern=r"^\S{1,12}$")


class BatteryConfigPayload(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    norm: int = Field(default=1, gt=0)
    # The number alone. Until 04.09.2026 this was unconstrained free text, and
    # two cards filled in «1,95 кг» printed «Вага: 1,95 кг кг» on every sticker
    # for a month -- the renderer appends the unit itself. It is refused here
    # rather than stripped: the panel now has a selector for the unit, and a
    # server that quietly rewrites what was typed teaches nobody where it went.
    weight: str | None = None
    weight_unit: str | None = Field(default=None, max_length=12)
    is_active: bool = True
    # NULL means «nobody has said», and the box form asks. Zero is refused here
    # as well as by ck_battery_configs_units_per_box.
    units_per_box: int | None = Field(default=None, gt=0)
    # The whole list, every time: the screen edits a card as one thing, and a
    # wholesale replace is the only shape that cannot leave a reorder half done.
    # 20 lines is far past anything that fits on a 58x40 sticker.
    label_lines: list[BatteryLabelLinePayload] = Field(default_factory=list, max_length=20)

    @field_validator("weight")
    @classmethod
    def _weight_is_a_number(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        if not cleaned:
            return None
        if not re.fullmatch(r"\d+([.,]\d{1,3})?", cleaned):
            raise ValueError(
                "Вага — саме число, наприклад «1,95». Одиницю виміру виберіть у списку поруч"
            )
        # The plant writes a decimal comma and the sticker prints what is
        # stored, so a dot typed out of habit is settled here rather than
        # leaving two cards printing the same weight two ways.
        return cleaned.replace(".", ",")

    @model_validator(mode="after")
    def _a_weight_carries_its_unit(self) -> "BatteryConfigPayload":
        if self.weight and not self.weight_unit:
            raise ValueError("Разом із вагою виберіть одиницю виміру")
        return self


# ==========================================
# DASHBOARD AND ANALYTICS
# ==========================================


@router.get("/shifts/live")
async def get_live_shifts_status(
    target_date_str: str = Query(None, alias="date"),
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.VIEW_ALL_LOGS)),
):
    # Same optional `?date=` as the attendance board below: the two panels sit
    # under one date picker, and until 03.09.2026 this one ignored it and
    # always answered about today.
    if target_date_str:
        try:
            target_date = date.fromisoformat(target_date_str)
        except ValueError:
            raise HTTPException(
                status_code=422, detail="Невірний формат дати. Очікується РРРР-ММ-ДД"
            )
    else:
        target_date = None
    data = await director_service.get_live_shifts_status(db, target_date)
    return {"status": "success", "data": data}


@router.get("/shifts/live-attendance")
async def get_live_attendance_board(
    target_date_str: str = Query(None, alias="date"),
    # Off by default: a shift reaches this board when the foreman submits it,
    # not while he is still filling the panel. «Показати чернетки» in the
    # control panel is the one thing that turns it on.
    drafts: bool = Query(False),
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.VIEW_ALL_LOGS)),
):
    if target_date_str:
        try:
            target_date = date.fromisoformat(target_date_str)
        except ValueError:
            raise HTTPException(
                status_code=422, detail="Невірний формат дати. Очікується РРРР-ММ-ДД"
            )
    else:
        target_date = datetime.now(KYIV_TZ).date()
    # 🔥 The router just calls the service
    is_empty, data = await director_service.get_live_attendance_board(db, target_date, drafts)
    return {"status": "success", "is_empty": is_empty, "data": data}


@router.get("/analytics/prints")
async def get_print_analytics(
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.VIEW_ALL_LOGS)),
):
    data = await director_service.get_print_analytics(db)
    return {"status": "success", **data}


@router.get("/analytics/phases")
async def get_phases_analytics(
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.VIEW_ALL_LOGS)),
):
    data = await director_service.get_phases_analytics(db)
    return {"status": "success", "data": data}


@router.get("/analytics/output")
async def get_worker_output(
    target_date: date | None = None,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.VIEW_ALL_LOGS)),
):
    """Who made how much, for one day. Defaults to today.

    Same right as the phase chart beside it: this is the same output data, cut
    per person instead of per phase.
    """
    data = await director_service.get_worker_output(db, target_date or today_kyiv())
    return {"status": "success", "data": data}


@router.get("/analytics/quality")
async def get_quality_analytics(
    start_date: date | None = None,
    end_date: date | None = None,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.VIEW_ALL_LOGS)),
):
    """Scrap over a period, by person, item, cause and stage. Defaults to a week.

    Bounded at 366 days: the query reads every output row in the window into
    Python to merge it (the SUM this deliberately does not do would count the
    same scrap once per foreman), so an open-ended range is a memory bill any
    caller could ask for.
    """
    end = end_date or today_kyiv()
    start = start_date or (end - timedelta(days=6))
    if start > end:
        raise HTTPException(status_code=422, detail="Початок періоду пізніше за кінець")
    if (end - start).days > 366:
        raise HTTPException(status_code=422, detail="Період не може перевищувати рік")
    data = await defect_service.get_quality_analytics(db, start, end)
    return {"status": "success", "data": data}


@router.get("/quality/reasons")
async def list_defect_reasons(
    include_retired: bool = False,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.VIEW_ALL_LOGS)),
):
    rows = await defect_service.get_defect_reasons(db, include_retired=include_retired)
    return {
        "status": "success",
        "data": [{"id": r.id, "code": r.code, "is_retired": bool(r.is_retired)} for r in rows],
    }


@router.post("/quality/reasons", status_code=201)
async def create_defect_reason(
    payload: DefectReasonPayload,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.MANAGE_SYSTEM)),
):
    reason = await defect_service.create_defect_reason(db, payload.name, current_user)
    return {"status": "success", "data": {"id": reason.id, "code": reason.code}}


@router.put("/quality/reasons/{reason_id}")
async def retire_defect_reason(
    reason_id: int,
    payload: DefectReasonRetirePayload,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.MANAGE_SYSTEM)),
):
    reason = await defect_service.set_defect_reason_retired(
        db, reason_id, payload.is_retired, current_user
    )
    return {
        "status": "success",
        "data": {"id": reason.id, "code": reason.code, "is_retired": bool(reason.is_retired)},
    }


@router.delete("/quality/reasons/{reason_id}")
async def delete_defect_reason(
    reason_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.MANAGE_SYSTEM)),
):
    """Remove a reason from the dictionary for good.

    The PUT above is the other half of the choice, and the one to reach for
    when the plant has simply stopped seeing a fault: it hides the word from
    the foreman and keeps it everywhere it was ever chosen. This one is for
    the entry that should never have been added.

    Defects already filed are untouched: `work_logs.defect_reason` holds the
    text that was chosen, not a reference to this row.
    """
    data = await defect_service.delete_reason(db, reason_id, current_user)
    return {"status": "success", "data": data}


@router.get("/export/salary")
async def export_salary_report(
    start_date: date,
    end_date: date,
    db: AsyncSession = Depends(get_db),
    # EXPORT_SALARY, not VIEW_ALL_LOGS: this was the least-gated export in the
    # file — the attendance sheet two routes down asks for more — and every
    # foreman could read what every colleague earns (audit 26.08.2026, M-4).
    # Its own right rather than DOWNLOAD_EXCEL, because «Бригадир» holds that
    # one too and the swap would have changed nothing.
    current_user: Worker = Depends(RequirePermission(Permission.EXPORT_SALARY)),
):
    # Typed as date, not str: FastAPI returns 422 on a malformed date by itself. The raw
    # string used to travel into strptime inside the service, where a ValueError turned
    # into a 404 carrying the exception text -- so a bad format and missing data looked
    # identical to the client.
    if start_date > end_date:
        raise HTTPException(status_code=422, detail="Початкова дата пізніша за кінцеву")

    # The rates used to arrive as two query parameters, filled from whatever
    # `localStorage` in that browser happened to hold — so which computer the
    # workbook was made on decided what the plant paid. They now come from the
    # one row every screen edits (batch «Д6»).
    rate_high, rate_low = await payments.current_rates(db)

    try:
        output = await director_service.generate_salary_report(
            db, start_date, end_date, rate_high, rate_low, current_user
        )
        headers = content_disposition(f"Зарплата_{start_date}_{end_date}.xlsx")
        return StreamingResponse(
            output,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers=headers,
        )
    except ValueError as e:
        # Two cases reach here, each with its own sentence: no closed shifts in
        # the period, and closed shifts in which nobody was marked present.
        raise HTTPException(status_code=404, detail=str(e))


@router.get("/salary/runs")
async def list_salary_runs(
    limit: int = Query(10, ge=1, le=50),
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.EXPORT_SALARY)),
):
    """What the last payroll workbooks were priced with, newest first.

    The high-rate set is read live off the posts dictionary and the rates
    themselves can be edited at any time, so before this list there was no way
    to answer the question of «за якими ставками ми платили в липні», short of
    asking whoever pressed the button (audit H-2).
    """
    data = await director_service.list_salary_runs(db, limit)
    return {"status": "success", "data": data}


class PayrollRatesPayload(BaseModel):
    """Whole hryvnia. The column is an integer and every rate the plant has
    used is a round number; a kopiyka an hour is not a price anybody sets.

    The ceiling is a typo guard, not a business rule: 100 000 an hour is a
    missing decimal point or a fat finger, and the CHECK behind it only refuses
    zero and negatives.
    """

    rate_high: int = Field(gt=0, le=100_000)
    rate_low: int = Field(gt=0, le=100_000)


@router.get("/payroll-rates")
async def get_payroll_rates(
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.EXPORT_SALARY)),
):
    """What an hour costs, for the whole office rather than for one browser."""
    settings = await payments.payroll_settings(db)
    return {
        "status": "success",
        "data": {
            "rate_high": settings.rate_high,
            "rate_low": settings.rate_low,
            "updated_at": settings.updated_at.isoformat() if settings.updated_at else None,
        },
    }


@router.put(
    "/payroll-rates",
    dependencies=[Depends(RateLimit("payroll_rates", limit=30, window=600))],
)
async def put_payroll_rates(
    payload: PayrollRatesPayload,
    db: AsyncSession = Depends(get_db),
    # The same right as reading them and as the workbook itself: whoever may
    # see what the plant pays is whoever may say what it pays.
    current_user: Worker = Depends(RequirePermission(Permission.EXPORT_SALARY)),
):
    """Set both rates. Nothing already calculated or paid moves."""
    data = await payments.set_rates(db, payload.rate_high, payload.rate_low, current_user)
    await db.commit()
    return {"status": "success", **data}


# ==========================================
# ON-DEMAND DAY MERGES («Панель керування»)
# ==========================================
# Two download-only merges («Явка» / «Виробіток», straight to the PC, no Drive,
# no status change) in two flavours each: `final` reads submitted statements
# only, `preview` also folds in drafts so the director sees the day as it
# stands. Plus the guarded "run the evening export now" below.

_XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


class RunDailyExportRequest(BaseModel):
    target_date: date


@router.get("/export/attendance")
async def export_attendance_only(
    target_date: date = Query(alias="date"),
    mode: Literal["final", "preview"] = "final",
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.DOWNLOAD_EXCEL)),
):
    """The merged «Явка» sheet alone -- same merge rule as the evening export."""
    att_rows = await admin_service.get_attendance_rows(
        db, target_date, include_drafts=(mode == "preview")
    )
    # Empty log_data skips the «Виробіток» sheet entirely (excel_service
    # builds sheets only for non-empty frames) -- attendance-only by design.
    spec_priority = await spec_priority_map(db)
    buffer = await asyncio.to_thread(
        generate_shift_report_buffer, att_rows, [], target_date, spec_priority
    )
    buffer.seek(0)
    prefix = "Явка_проміжна" if mode == "preview" else "Явка"
    return StreamingResponse(
        buffer,
        media_type=_XLSX_MIME,
        headers=content_disposition(f"{prefix}_{target_date}.xlsx"),
    )


@router.get("/export/output")
async def export_output_only(
    target_date: date = Query(alias="date"),
    mode: Literal["final", "preview"] = "final",
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.DOWNLOAD_EXCEL)),
):
    """The merged «Виробіток» alone, as the strict production workbook."""
    log_rows = await admin_service.get_output_rows(
        db, target_date, include_drafts=(mode == "preview")
    )
    buffer = await asyncio.to_thread(
        generate_corporate_worklog_buffer, log_rows, target_date, "Об'єднаний звіт"
    )
    buffer.seek(0)
    prefix = "Виробіток_проміжний" if mode == "preview" else "Виробіток"
    return StreamingResponse(
        buffer,
        media_type=_XLSX_MIME,
        headers=content_disposition(f"{prefix}_{target_date}.xlsx"),
    )


class ExportSettingsPayload(BaseModel):
    """Both halves of «Вивантаження на Google Диск», each optional.

    Omitted means «не чіпати». The panel saves one switch at a time, and a
    payload that carried the whole week would let a stale browser undo a change
    somebody made on the next desk a minute ago.
    """

    days: dict[str, bool] | None = None
    skip_today: bool | None = None


@router.get("/export-settings")
async def get_export_settings(
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.MANAGE_SYSTEM)),
):
    """Which days the reports go to Drive on, and whether today is skipped."""
    settings = await export_settings.get_settings(db)
    return {"status": "success", "data": export_settings.as_dict(settings)}


@router.put(
    "/export-settings",
    dependencies=[Depends(RateLimit("export_settings", limit=60, window=600))],
)
async def put_export_settings(
    payload: ExportSettingsPayload,
    db: AsyncSession = Depends(get_db),
    # The same right as «Закриття дня», the fold this block lives inside: who
    # may close a day is who may say where its file goes.
    current_user: Worker = Depends(RequirePermission(Permission.MANAGE_SYSTEM)),
):
    """Change the weekday schedule, the one-off skip, or both."""
    data = None
    if payload.days is not None:
        data = await export_settings.set_schedule(db, payload.days, current_user)
    if payload.skip_today is not None:
        data = await export_settings.set_skip_today(db, payload.skip_today, current_user)
    if data is None:
        data = export_settings.as_dict(await export_settings.get_settings(db))
    await db.commit()
    return {"status": "success", "data": data}


@router.post("/export/run-daily")
async def run_daily_export_now(
    payload: RunDailyExportRequest,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.MANAGE_SYSTEM)),
):
    """
    The evening merge, on demand: flips closed → exported and uploads to
    Google Drive. The 17:40 job and the boot catch-up then find nothing for
    this date -- no double export. The claim inside execute_export_for_date
    (UPDATE … RETURNING) stays the single race-safe gate; the count below is
    only for the 409 and the summary text.
    """
    res = await db.execute(
        select(Shift.id).where(Shift.date == payload.target_date, Shift.status == "closed")
    )
    closed_count = len(res.scalars().all())
    if not closed_count:
        raise HTTPException(status_code=409, detail="Немає закритих змін для фінального зведення")

    # Read before the export, because the export writes the next one: this is
    # the number the message has to name.
    state_before = await director_service.get_day_export_state(db, payload.target_date)
    revision = state_before["next_revision"]

    # force_upload: this button is somebody naming a date and asking for it on
    # Drive. The weekday schedule and «пропустити сьогодні» exist to stop the
    # automatic runs, not to argue with the person pressing this.
    await export_job.execute_export_for_date(payload.target_date, force_upload=True)
    await manager.notify_dashboard("daily_export")

    if revision > 1:
        message = (
            f"Корекцію №{revision} за {payload.target_date} сформовано: "
            f"змін у злитті — {closed_count}. Новий файл на Google Drive, "
            "попередній позначено застарілим."
        )
    else:
        message = (
            f"Фінальне зведення за {payload.target_date} виконано: "
            f"змін у злитті — {closed_count}. Звіти вивантажено на Google Drive, "
            "вечірній автоекспорт цю дату пропустить."
        )
    return {"status": "success", "message": message}


class ReopenDayRequest(BaseModel):
    # Required, and it goes into the action log verbatim. Unfreezing a day the
    # plant has already been paid from is not something anyone should be able
    # to do without saying why.
    reason: str = Field(min_length=3, max_length=300)


@router.get("/timesheet/{work_date}/exports")
async def get_timesheet_exports(
    work_date: date,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.VIEW_ALL_LOGS)),
):
    """Which files this day has produced, and whether it is frozen right now."""
    data = await director_service.get_day_export_state(db, work_date)
    return {"status": "success", "data": data}


@router.post("/timesheet/{work_date}/reopen")
async def reopen_exported_timesheet(
    work_date: date,
    payload: ReopenDayRequest,
    db: AsyncSession = Depends(get_db),
    # MANAGE_SYSTEM, like the day-wide attendance reset: the whole day's
    # payroll document is being reopened, not one person's row.
    current_user: Worker = Depends(RequirePermission(Permission.MANAGE_SYSTEM)),
):
    unlocked = await director_service.reopen_exported_day(
        db, work_date, payload.reason, current_user
    )
    await manager.notify_dashboard("timesheet_reopened")
    return {
        "status": "success",
        "message": (
            f"Табель за {work_date} розблоковано (змін: {unlocked}). "
            "Після виправлень натисніть «Фінальне зведення дня» — буде створено корекцію."
        ),
    }


# ==========================================
# TIMESHEET OVERRIDE
# ==========================================


@router.put("/attendance/{att_id}/override")
async def override_attendance(
    att_id: int,
    data: DirectorAttendanceUpdate,
    db: AsyncSession = Depends(get_db),
    # OVERRIDE_ATTENDANCE, not VIEW_ALL_LOGS: this rewrites a mark somebody
    # else made, and VIEW_ALL_LOGS is the right to READ the calendar — which
    # every foreman holds.
    current_user: Worker = Depends(RequirePermission(Permission.OVERRIDE_ATTENDANCE)),
):
    await director_service.override_attendance(db, att_id, data, current_user)
    # The dashboard is open to more people than whoever just edited the timesheet.
    await manager.notify_dashboard("attendance_override")
    return {"status": "success", "message": "Табель перезаписано"}


class OverrideDayRequest(DirectorAttendanceUpdate):
    worker_id: int
    target_date: date


@router.put("/attendance/override-day")
async def override_day_attendance(
    payload: OverrideDayRequest,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.OVERRIDE_ATTENDANCE)),
):
    """The director's mark overwrites EVERY foreman's shift for the date —
    the single-row override left the others standing and the merge re-opened
    the argument the director had just settled."""
    shifts = await director_service.override_day_attendance(
        db, payload.worker_id, payload.target_date, payload, current_user
    )
    await manager.notify_dashboard("attendance_override")
    return {
        "status": "success",
        "message": f"Явку перезаписано в усіх бригадирів (змін: {shifts})",
    }


@router.get("/worker/{worker_id}/attendance-history")
async def get_worker_attendance_history(
    worker_id: int,
    limit: int = Query(20, ge=1, le=100),
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.VIEW_ALL_LOGS)),
):
    data = await director_service.get_worker_attendance_history(db, worker_id, limit)
    return {"status": "success", "data": data}


class AttendanceResetRequest(BaseModel):
    worker_id: int
    target_date: date


class AttendanceDayResetRequest(BaseModel):
    target_date: date


@router.post("/attendance/reset")
async def reset_worker_attendance(
    payload: AttendanceResetRequest,
    db: AsyncSession = Depends(get_db),
    # The most destructive of the three: every mark for the day dies and a
    # tombstone keeps the panels from re-adding one. It stood behind a read.
    current_user: Worker = Depends(RequirePermission(Permission.OVERRIDE_ATTENDANCE)),
):
    """«Скинути явку» for one person: every foreman sees them unmarked again."""
    removed = await director_service.reset_worker_attendance(
        db, payload.worker_id, payload.target_date, current_user
    )
    await manager.notify_dashboard("attendance_reset")
    return {
        "status": "success",
        "message": f"Явку скинуто. Видалено відміток: {removed}",
    }


@router.post("/attendance/reset-day")
async def reset_day_attendance(
    payload: AttendanceDayResetRequest,
    db: AsyncSession = Depends(get_db),
    # MANAGE_SYSTEM, unlike the per-worker reset: erasing the whole day's
    # timesheet is a top-role action, not a supervisor's correction.
    current_user: Worker = Depends(RequirePermission(Permission.MANAGE_SYSTEM)),
):
    removed = await director_service.reset_day_attendance(db, payload.target_date, current_user)
    await manager.notify_dashboard("attendance_reset")
    return {
        "status": "success",
        "message": f"Явку скинуто всім за день. Видалено відміток: {removed}",
    }


# ==========================================
# SHOP-FLOOR ANNOUNCEMENTS
# ==========================================


# Rate-limited like the speaker test, and for a stronger reason: this one
# reaches every foreman's Telegram as well as the workshop speakers.
@router.post("/broadcast", dependencies=[Depends(RateLimit("broadcast", limit=20, window=600))])
async def broadcast(
    payload: BroadcastRequest,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.MANAGE_SYSTEM)),
):
    if payload.target == "telegram":
        await send_telegram_broadcast(current_user.full_name, payload.text, db)
        return {"status": "success", "message": "Повідомлення надіслано в Telegram"}

    # Synthesis and playback both block; speak_text threads each of them.
    try:
        await speak_text(db, payload.text)
    except Exception as e:
        # The exception text is logged, not returned: it carries file paths,
        # binary names and PulseAudio socket details straight into a browser.
        logger.error(f"[BROADCAST] Не вдалося озвучити оголошення: {e}")
        raise HTTPException(status_code=503, detail="Не вдалося озвучити оголошення в цеху")
    return {"status": "success", "message": "Оголошення відтворено в цеху"}


@router.get("/audio-status")
async def get_audio_status(
    current_user: Worker = Depends(RequirePermission(Permission.MANAGE_SYSTEM)),
):
    """Which of the four preconditions for an announcement is missing.

    The one screen that answers «чому не працює голосова розсилка» without a
    shell on the server. Subprocesses and an outbound request, so it runs off
    the loop (invariant 21).
    """
    return {"status": "success", "data": await asyncio.to_thread(audio_selfcheck)}


@router.post("/audio-test", dependencies=[Depends(RateLimit("audio_test", limit=10, window=600))])
async def test_audio(
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.MANAGE_SYSTEM)),
):
    """Say one short phrase in the shop, and report exactly what went wrong.

    Unlike /broadcast this returns the real failure text. That endpoint hides
    it deliberately — it is reachable while somebody is trying to make an
    announcement, and the message carries paths and socket details. Here the
    message IS the product, the caller already holds MANAGE_SYSTEM, and the
    alternative is reading container logs over SSH.
    """
    try:
        await speak_text(db, "Перевірка звуку")
    except Exception as e:
        logger.error(f"[BROADCAST] Тест звуку не пройшов: {e}")
        return {"status": "error", "message": str(e)}
    return {"status": "success", "message": "Фразу відтворено в цеху"}


# ==========================================
# BATTERY CATALOGUE
# ==========================================


@router.get("/batteries")
async def list_batteries(
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.VIEW_ALL_LOGS)),
):
    data = await director_service.list_battery_configs(db)
    return {"status": "success", "data": data}


@router.get("/weight-units")
async def list_weight_units(
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.VIEW_ALL_LOGS)),
):
    # The same right the catalogue itself asks for: this list is read inside the
    # battery card, and whoever may see the card may see the units on it.
    data = await director_service.list_weight_units(db)
    return {"status": "success", "data": data}


@router.post("/weight-units")
async def create_weight_unit(
    payload: WeightUnitPayload,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.MANAGE_SYSTEM)),
):
    # MANAGE_SYSTEM, like editing a battery card: adding a unit is editing the
    # vocabulary the stickers print in.
    data = await director_service.create_weight_unit(db, payload.code, current_user)
    return {"status": "success", "data": data}


@router.post("/batteries")
async def create_battery(
    payload: BatteryConfigPayload,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.MANAGE_SYSTEM)),
):
    data = await director_service.create_battery_config(db, payload, current_user)
    return {"status": "success", "data": data}


@router.put("/batteries/{battery_id}")
async def update_battery(
    battery_id: int,
    payload: BatteryConfigPayload,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.MANAGE_SYSTEM)),
):
    await director_service.update_battery_config(db, battery_id, payload, current_user)
    return {"status": "success"}


@router.delete("/batteries/{battery_id}")
async def delete_battery(
    battery_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.MANAGE_SYSTEM)),
):
    """Remove the card, its label lines and its warehouse specification.

    The «Архів» switch on the card is the other half of the owner's choice —
    it hides the model from foremen and keeps everything. This one is the
    delete he asked for on 20.08.2026. Output already recorded is untouched:
    shifts store the battery's NAME, not a reference to this row.
    """
    data = await director_service.delete_battery_config(db, battery_id, current_user)
    return {"status": "success", "data": data}


# ==========================================
# ACTION LOG
# ==========================================


@router.get("/action-logs")
async def get_action_logs(
    limit: int = Query(500, ge=1, le=500),
    db: AsyncSession = Depends(get_db),
    # MANAGE_SYSTEM, not VIEW_ALL_LOGS (audit 26.08.2026, L-1). The journal
    # carries temporary passwords, role changes, stealth reasons and — since
    # 25.08.2026 — the old and new value of every edited phone number and
    # email in plain text. VIEW_ALL_LOGS is held by «Бригадир» and by the HR
    # manager, so the plant's security journal was readable by every foreman.
    #
    # This is the gate the screens already assume: «Журнал» is a manage_system
    # section in the panel's nav, and the two other readers — the overview's
    # «Останні зміни» and a person's «Журнал» tab — now hide themselves the
    # same way. An elite foreman keeps the panel and loses the journal, which
    # is exactly what ACCESS_CONTROL_PANEL's own docstring promises.
    current_user: Worker = Depends(RequirePermission(Permission.MANAGE_SYSTEM)),
):
    """The plant's action journal — management only."""
    data = await director_service.get_action_logs(db, limit)
    return {"status": "success", "data": data}


@router.delete("/action-logs/{entry_id}")
async def delete_action_log(
    entry_id: int,
    db: AsyncSession = Depends(get_db),
    # Its own right, and not MANAGE_SYSTEM above. Reading the journal is what
    # management does; removing a line from it is what the person who
    # maintains the system does, and «Керівник» is who the journal is a record
    # OF. c8f3d1a7b264 seeds DELETE_ACTION_LOGS to «Програміст» and nowhere
    # else — the owner can still tick it elsewhere from «Системні ролі», which
    # is the point of rights being data.
    current_user: Worker = Depends(RequirePermission(Permission.DELETE_ACTION_LOGS)),
):
    """Removes one journal line, leaving a line saying that it did."""
    data = await journal_retention.delete_entry(db, entry_id, current_user)
    return {"status": "success", **data}


class PayDaysRequest(BaseModel):
    """The days a person is being paid for, and the rates they were confirmed at.

    No amounts. The client sends dates and the two rates the modal showed;
    every figure is recomputed on the server from the attendance, because a
    screen that names its own price is a screen that can be made to name any
    price.
    """

    # A month at a time is the realistic shape; the cap is a guard against a
    # request that would price a decade in one transaction, not a business rule.
    work_dates: list[date] = Field(min_length=1, max_length=400)
    # Decimal, not float: these two multiply into money (invariant 5's reason,
    # from the other side).
    rate_high: Decimal = Field(gt=0)
    rate_low: Decimal = Field(gt=0)
    comment: str | None = Field(default=None, max_length=500)


@router.get("/payments")
async def payments_month(
    month: date = Query(description="Any day of the month to show; the 1st is the convention"),
    db: AsyncSession = Depends(get_db),
    # EXPORT_SALARY throughout this block, on the owner's instruction of
    # 27.08.2026: this IS salary information, and it is the right he already
    # hands out in «Системні ролі» without a deploy.
    current_user: Worker = Depends(RequirePermission(Permission.EXPORT_SALARY)),
):
    """People down the side, the month's days across, and what is still owed."""
    return {"status": "success", "data": await payments.month_grid(db, month)}


@router.get("/payments/worker/{worker_id}")
async def payments_worker(
    worker_id: int,
    month: date = Query(description="Any day of the month the calendar should show"),
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.EXPORT_SALARY)),
):
    """One person's «Оплати» tab: the month's calendar and every unpaid day.

    Archived people answer this route exactly like anybody else. Settling
    somebody who has left is the main thing it is for.
    """
    return {"status": "success", "data": await payments.worker_payments(db, worker_id, month)}


@router.post("/payments/worker/{worker_id}")
async def pay_worker_days(
    worker_id: int,
    payload: PayDaysRequest,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.EXPORT_SALARY)),
):
    """Records a payment against the days named."""
    data = await payments.pay_days(
        db,
        worker_id,
        payload.work_dates,
        payload.rate_high,
        payload.rate_low,
        current_user,
        payload.comment,
    )
    return {"status": "success", **data}


@router.delete("/payments/payout/{payout_id}")
async def void_payout(
    payout_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.EXPORT_SALARY)),
):
    """Cancels one receipt whole; its days return to the debt.

    The only undo payments have. There is no per-day un-pay on purpose: a
    receipt records one handing-over of cash, and the correction for a wrong
    one is to cancel it and pay the right days again.
    """
    data = await payments.void_payout(db, payout_id, current_user)
    return {"status": "success", **data}


class WorkerRequestVerdict(BaseModel):
    action: Literal["resolve", "decline"]
    comment: str | None = Field(default=None, max_length=500)


@router.get("/worker-requests")
async def list_worker_requests(
    db: AsyncSession = Depends(get_db),
    # EXPORT_SALARY like the whole payments block: the asks are about money
    # and days, and this is the right that already opens both.
    current_user: Worker = Depends(RequirePermission(Permission.EXPORT_SALARY)),
):
    """The workers' asks: everything open, oldest first, and a short answered tail."""
    return {"status": "success", "data": await worker_requests.list_requests(db)}


@router.put("/worker-requests/{request_id}")
async def answer_worker_request(
    request_id: int,
    payload: WorkerRequestVerdict,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.EXPORT_SALARY)),
):
    """Answer one ask: done, or no with the reason in words.

    Answering moves no money — a payout still happens in this same tab, a
    disputed day is corrected in the dossier. The verdict lands in both
    journals and, when the bot knows the person, on their Telegram.
    """
    data = await worker_requests.resolve_request(
        db,
        request_id,
        action=payload.action,
        comment=payload.comment,
        actor=current_user,
    )
    # Other open management panels learn now. The phone does NOT: a dashboard
    # subscription needs VIEW_ALL_LOGS, so a worker's socket is never in that
    # set. The person hears the verdict on Telegram when the bot knows them
    # (`_tell_the_worker`), and the cabinet catches up on its next refetch —
    # the query refetches when the phone regains focus.
    await manager.notify_dashboard("worker_requests")
    return {"status": "success", "request": data}
