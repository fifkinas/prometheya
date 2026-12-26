import asyncio
import re
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Literal
from zoneinfo import ZoneInfo

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    File,
    HTTPException,
    Query,
    Request,
    UploadFile,
)
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel, Field, ValidationInfo, field_validator, model_validator
from pydantic import ValidationError as PayloadInvalid
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select
from starlette.background import BackgroundTask

from core.battery_article import by_the_scheme, compose, name_problem, normalise_name, resolve
from core.errors import ValidationError
from core.logger import logger
from core.quarantine import is_quarantined
from core.ratelimit import RateLimit
from core.role_registry import SUPERVISOR_RANK
from core.security import (
    Permission,
    RequireAnyPermission,
    RequirePermission,
    RequireProgrammer,
    RequireRank,
    permissions_for,
    viewing_as_of,
)
from core.stealth import authors_for, is_unknown_to, stealth_mask
from core.timeutils import content_disposition, now_kyiv, today_kyiv
from database.config import get_db
from database.models import AdminActionLog, Attendance, Shift, Worker
from services import (
    admin_service,
    backup_job,
    battery_import,
    battery_norms,
    defect_service,
    director_batteries,
    director_cells,
    director_journal,
    director_service,
    employment_exports,
    export_job,
    export_settings,
    exported_day,
    gdrive_service,
    host_metrics,
    journal_export,
    merge_settings,
    pay_rates,
    pay_sheet,
    payments,
    period_daybook,
    premium,
    printer_service,
    production_reads,
    production_service,
    quality_alerts,
    request_files,
    retention_windows,
    worker_requests,
)
from services.announce_service import speak_text
from services.broadcast_service import audio_selfcheck, send_telegram_broadcast
from services.director_attendance import (
    DAY_AHEAD_REFUSAL,
    DAY_HISTORY_LIMIT,
    OVERRIDE_FUTURE_REFUSAL,
)
from services.excel_service import generate_corporate_worklog_buffer, generate_shift_report_buffer
from services.label_render import TitleSetting
from services.scheduler_service import job_guard
from services.self_attendance import own_hours_locked, refuse_own_hours
from services.spec_order import spec_priority_map
from services.worker_journal import JournalSubjects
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
    # «Х-9»: the answer to a `day_exported` refusal — the day is unlocked, the
    # mark written and the correction started in one press. The reason goes
    # into the journal verbatim; its length is checked by the gate, so the
    # refusal names it in words rather than as a schema error.
    confirm_correction: bool = False
    reason: str | None = Field(default=None, max_length=300)


class DefectReasonPayload(BaseModel):
    name: str = Field(min_length=2, max_length=64)


class DefectReasonRetirePayload(BaseModel):
    is_retired: bool


class QualityAlertsPayload(BaseModel):
    # Plain ints: the range is checked by `set_quality_alerts`, whose sentence
    # names the field and its bounds, not by a schema error.
    defect_alert_percent: int
    defect_alert_window_days: int
    refusal_streak: int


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


# Which of the three weights a refusal is about. A card carries a net, a gross
# and a box weight under ONE unit («Ж-1», B5), so a message that always said
# «Вага» would send a director to the first field of a row of three.
_WEIGHT_TITLES = {
    "weight": "Вага",
    "weight_gross": "Вага брутто",
    "weight_box": "Вага коробки",
}


def _checked_name(value: str) -> str:
    """A card's name as it is stored, or the sentence saying why it cannot be.

    Shared by the card and the rename, so the two doors cannot disagree about
    what a name may be (`core.battery_article`).
    """
    name = normalise_name(value)
    problem = name_problem(name)
    if problem is not None:
        raise ValueError(problem)
    return name


class BatteryConfigPayload(BaseModel):
    """One battery card, whole, on both the create and the edit route.

    The whole card every time, and no field means «leave this alone»: an
    omitted label line is a deleted label line and there is exactly one reading
    of a missing value anywhere on this payload. The two things edited as their
    own lists — the components and the role bonuses — are NOT here. They became
    sub-resources with their own full-replacement PUTs («Ж-1», A1), because one
    payload carrying two different omission rules cannot be read correctly from
    the client side, and the card PUT keeps the contract it had before.
    """

    # The article, and the whole of the card's identity: the edit route refuses
    # a name that differs from the stored one, and a typo is «Перейменувати».
    #
    # Any text since «Ж-1e» (the owner, 28.10.2026):
    # «PRO-6S3P-21700-EVE50E-01 (стрлк)» is a legal card. The rule is
    # `_a_name_is_one_line` below —
    # normalised, at most `NAME_MAX` (48) characters — and the bound here is
    # only the request's, so a name that normalises under 48 is not refused in
    # pydantic's English before the validator can settle its spaces.
    name: str = Field(max_length=200)
    # The five parts, the card's own fields. Optional and all-or-none: a request
    # without them gets them read off a name spelled by the scheme, as every
    # request did before «Ж-1e»; a request with them keeps them as given, even
    # when the name says something else — the card then answers
    # `by_scheme: false` and nothing is refused. `form_factor` may be left out:
    # it is a property of the cell and the service takes it off the directory.
    cells_series: int | None = Field(default=None, ge=1, le=99)
    cells_parallel: int | None = Field(default=None, ge=1, le=99)
    form_factor: str | None = Field(default=None, max_length=8)
    cell_code: str | None = Field(default=None, max_length=7)
    revision: int | None = Field(default=None, ge=1, le=99)
    norm: int = Field(default=1, gt=0)
    # The welding norm, beside `norm`, which is the soldering one. Deliberately
    # NOT defaulted to 1: `norm` reads 1 on all twelve live cards because that
    # is what the form shipped with, not because anybody timed a shift, and the
    # owner's own measured figures are nothing like it. None is «не задана», and
    # the journal line prints those words instead of a number nobody stands
    # behind.
    norm_weld: int | None = Field(default=None, gt=0)
    # No assembly or testing norm («У-5b», 13.11.2026, the owner's word): only
    # welding and soldering have one. An old client still sending
    # `norm_assemble` / `norm_test` and their dates is not refused -- the body
    # ignores unknown fields, as it does every other one.
    # «КЯ-18»: the date a CHANGED norm runs from, one shape for both. None
    # is today; a past date is an explicit correction (the journal says so); a
    # future one is refused by the service with its Ukrainian sentence. A date
    # beside a norm that did not change writes nothing.
    norm_valid_from: date | None = None
    norm_weld_valid_from: date | None = None
    # The number alone. Until 04.09.2026 this was unconstrained free text, and
    # two cards filled in «1,95 кг» printed «Вага: 1,95 кг кг» on every sticker
    # for a month -- the renderer appends the unit itself. It is refused here
    # rather than stripped: the panel now has a selector for the unit, and a
    # server that quietly rewrites what was typed teaches nobody where it went.
    weight: str | None = None
    # «вага брутто» and «вага короб» from the plant's own catalogue, under a copy
    # of the same rule. Neither prints on a sticker today — only the net weight
    # does — so they are card data a director reads, and no label test moves.
    weight_gross: str | None = None
    weight_box: str | None = None
    # ONE unit for all three, which is a decision and not an omission. Three
    # unit selectors on one card is an invitation to save «1,95 кг» beside
    # «2100 г» and print both from the same row — the «кг кг» defect again, in a
    # shape where every individual field looks right.
    weight_unit: str | None = Field(default=None, max_length=12)
    is_active: bool = True
    # NULL means «nobody has said», and the box form asks. Zero is refused here
    # as well as by ck_battery_configs_units_per_box.
    units_per_box: int | None = Field(default=None, gt=0)
    # The six catalogue fields a director types by hand, at their columns'
    # lengths. `^[^\r\n]*$` for the reason the label lines carry it: any of the
    # six can end up in an EZPL field, where a newline starts a new command to
    # the printer. They ship empty and nothing prefills them — the workbook they
    # were specified against never arrived (owner, 05.09.2026), so there is
    # nothing to import and a payload may not invent.
    display_name: str | None = Field(default=None, max_length=120, pattern=r"^[^\r\n]*$")
    modification: str | None = Field(default=None, max_length=120, pattern=r"^[^\r\n]*$")
    options: str | None = Field(default=None, max_length=200, pattern=r"^[^\r\n]*$")
    geometry: str | None = Field(default=None, max_length=120, pattern=r"^[^\r\n]*$")
    cell_layout: str | None = Field(default=None, max_length=120, pattern=r"^[^\r\n]*$")
    video_url: str | None = Field(default=None, max_length=500, pattern=r"^[^\r\n]*$")
    # Three bench facts of the pack («Ж-3»). Lengths travel in MILLIMETRES,
    # which is what the column stores; the panel shows centimetres and converts
    # at its own edge, so there is exactly one unit on the wire and in the
    # database. The catalogue this came from spells the same column «15 см»,
    # «7,5 см» and «10см», and picking a unit here is what stops that
    # disagreement travelling any further.
    wire_length_mm: int | None = Field(default=None, gt=0)
    balancer_length_mm: int | None = Field(default=None, gt=0)
    weld_strip: str | None = Field(default=None, max_length=120, pattern=r"^[^\r\n]*$")
    # Which battery sticker the «Батареї» print tab offers first for this card
    # («Р-19», owner 20.09.2026). None is «не задано» and the tab then asks the
    # person to choose; the two label kinds and their printers are untouched.
    preferred_label_kind: Literal["battery_small", "battery_spec"] | None = None
    # «Ж-1f»: the card's own layout for its article on the stickers. None is
    # «Автоматично». The validators mirror `ck_battery_configs_label_title_*`;
    # whether the setting fits the rolls is the service's question, asked of
    # the label builders (`printer_service.title_setting_refusal`).
    label_title_break: int | None = None
    label_title_font: str | None = None
    # The whole list, every time: the screen edits a card as one thing, and a
    # wholesale replace is the only shape that cannot leave a reorder half done.
    # 20 lines is far past anything that fits on a 58x40 sticker.
    label_lines: list[BatteryLabelLinePayload] = Field(default_factory=list, max_length=20)

    @field_validator("name")
    @classmethod
    def _a_name_is_one_line(cls, value: str) -> str:
        """Any printable text on one line, normalised, at most 48 characters.

        Until «Ж-1e» this refused every space, and the plant's first customer
        variant — «PRO-6S3P-21700-EVE50E-01 (стрлк)», the same pack for
        Starlink — could not be entered at all. Normalised rather than refused
        now: the trim and the collapse of a double space are what
        `ck_battery_configs_name_shape` requires, so the name stored is the one
        the schema holds every other writer to, and a pasted trailing space can
        no longer become a second product beside the first.
        """
        return _checked_name(value)

    @field_validator("label_title_break")
    @classmethod
    def _break_after_a_word(cls, value: int | None) -> int | None:
        if value is not None and not 1 <= value <= 7:
            raise ValueError(
                "Артикул переноситься на другий рядок після 1-7-го слова, або оберіть «Автоматично»"
            )
        return value

    @field_validator("label_title_font")
    @classmethod
    def _a_narrower_face(cls, value: str | None) -> str | None:
        if value is not None and value not in ("B", "C"):
            raise ValueError("Дрібніший шрифт артикула - B або C, або оберіть «Автоматично»")
        return value

    @model_validator(mode="after")
    def _the_parts_come_together(self) -> "BatteryConfigPayload":
        # All four a person chooses, or none of them: a card with a series and
        # no cell is not a card anything can be derived for, and
        # `ck_battery_configs_parts_together` says the same in the schema.
        given = [self.cells_series, self.cells_parallel, self.cell_code, self.revision]
        if any(value is not None for value in given) and any(value is None for value in given):
            raise ValueError(
                "Частини артикула - S, P, елемент і ревізія - заповнюються разом. "
                "Заповніть усі чотири або очистіть їх"
            )
        if self.form_factor is not None and self.cell_code is None:
            raise ValueError("Форм-фактор задається разом з елементом")
        return self

    @field_validator("weight", "weight_gross", "weight_box")
    @classmethod
    def _weight_is_a_number(cls, value: str | None, info: ValidationInfo) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        if not cleaned:
            return None
        if not re.fullmatch(r"\d+([.,]\d{1,3})?", cleaned):
            # `field_name` is optional only in the stubs — a field validator
            # always has one — and «Вага» is the honest fallback if that stops
            # being true, because the net weight is the field people fill in.
            title = _WEIGHT_TITLES.get(info.field_name or "", "Вага")
            raise ValueError(
                f"{title} - саме число, наприклад «1,95». Одиницю виміру виберіть у списку поруч"
            )
        # The plant writes a decimal comma and the sticker prints what is
        # stored, so a dot typed out of habit is settled here rather than
        # leaving two cards printing the same weight two ways.
        return cleaned.replace(".", ",")

    @model_validator(mode="after")
    def _a_weight_carries_its_unit(self) -> "BatteryConfigPayload":
        # Any of the three, because the unit belongs to all three:
        # `ck_battery_configs_weight_unit` says the same thing in the schema, and
        # `_weight_unit_for` clears the unit only when all three are empty.
        if (self.weight or self.weight_gross or self.weight_box) and not self.weight_unit:
            raise ValueError("Разом із вагою виберіть одиницю виміру")
        return self


class BatteryComponentPayload(BaseModel):
    """One line of a battery's bill of material: a shelf and how much of it."""

    material_id: int
    # Decimal all the way in, never float (invariant 5), and `gt=0` rather than
    # `ge=0` for the reason `BatterySpecCreate` gives: a line saying a battery
    # consumes nothing of a material is a slip of the finger, and it silently
    # stops that material ever being charged against production.
    quantity_per_unit: Decimal = Field(gt=0, allow_inf_nan=False)


class BatteryComponentsPayload(BaseModel):
    """The card's whole bill of material, every time (A1).

    A line left out of the list is a line deleted. That is the same contract the
    label lines have had since they existed, and it is the only one under which
    «я прибрав конектор» is expressible at all without a second call the screen
    has no reason to make.
    """

    # A request bound and not a business rule, the way `PayDaysRequest` bounds
    # its dates: a battery is a handful of parts, and a hundred is far past
    # anything the plant's own preparation workbooks list on one product.
    components: list[BatteryComponentPayload] = Field(default_factory=list, max_length=100)


class BatteryBonusPayload(BaseModel):
    """What one post earns per unit above the norm on this battery."""

    # The column is an unbounded String and the dictionary decides what is in
    # it: an unknown post is refused by `fk_battery_role_bonuses_specialization`
    # with its own sentence, because only the database can answer that without a
    # race. The length here is the request bound.
    specialization_code: str = Field(min_length=1, max_length=100)
    # Kopecks and an integer, like every other money column here: the owner's
    # own example was «20,50», and two decimal places of a currency carried as a
    # float is how a fortnight's total ends a kopeck away from the sum of its
    # days. The form takes hryvnia with a comma and converts before sending.
    #
    # `gt=0` is `ck_battery_role_bonuses_amount` said at the door — a zero
    # premium is «no premium», which deleting the row says unambiguously. The
    # ceiling is the column and not a business rule: `bonus_kopecks` is a 32-bit
    # Integer, and a number past it raises a DataError, which reaches the browser
    # as a 500 with no sentence in it instead of a refusal anybody can act on.
    bonus_kopecks: int = Field(gt=0, le=2_147_483_647)


class BatteryBonusesPayload(BaseModel):
    """Every post's premium on this card, every time. Same contract as above."""

    # One row per active post is the shape; fifty is past every post the
    # dictionary has ever held at once.
    bonuses: list[BatteryBonusPayload] = Field(default_factory=list, max_length=50)


class BatteryRenamePayload(BaseModel):
    """A typo in an article, and the retype that proves it was meant."""

    # The request bound only; the rule is `_checked_name`, as on the card.
    new_name: str = Field(max_length=200)
    # NOT held to the name rule. This field carries the article the card is
    # called RIGHT NOW, which the director copies out of the dialog — and a
    # card named before «Ж-1e» settled the shape can carry anything up to 120
    # characters. Holding it to 48 would make exactly the cards most likely to
    # need renaming impossible to rename.
    #
    # Required only when there is output to lose; `rename_battery_config` is
    # what decides that, because it is what counted the shifts (A12).
    confirm_name: str | None = Field(default=None, max_length=120)

    @field_validator("new_name")
    @classmethod
    def _a_name_is_one_line(cls, value: str) -> str:
        """The same rule as the card's own name, and for the same reason."""
        return _checked_name(value)


class BatteryCellPayload(BaseModel):
    """One row of the cell directory, as the create and edit forms send it.

    Every length here is a REQUEST bound and not the rule. `services/director_cells`
    checks the code and the form factor by composing an article out of them and
    asking `parse()` whether it reads back — so a bad one is refused with the
    grammar's own sentence instead of a fifth copy of the character classes —
    and every other refusal there names the field it is about, in words:
    «Модель елемента — не більше 60 символів». Bounds tighter than the
    service's would take those sentences away and answer in pydantic's English.
    """

    code: str = Field(max_length=64)
    manufacturer_code: str | None = Field(default=None, max_length=64)
    model: str | None = Field(default=None, max_length=200)
    form_factor: str = Field(max_length=64)
    chemistry: str | None = Field(default=None, max_length=100)
    # The ceiling is the column: all three are 32-bit Integers, and a number
    # past that raises a DataError — a 500 with nothing in it a director could
    # act on. Zero and negatives are refused by the service, which says which of
    # the three is wrong; `ck_battery_cells_capacity` and its two siblings are
    # the floor under that.
    capacity_mah: int | None = Field(default=None, le=2_147_483_647)
    nominal_voltage_mv: int | None = Field(default=None, le=2_147_483_647)
    max_discharge_ma: int | None = Field(default=None, le=2_147_483_647)
    datasheet_url: str | None = Field(default=None, max_length=1000)
    # «Матеріал складу» («Ж-10»): the shelf the cell is bought onto, null for
    # none. A request that leaves the key out leaves the link as it was
    # (`model_fields_set`), so a form that predates it cannot unlink a cell.
    material_id: int | None = None


class CellActivePayload(BaseModel):
    """«Вивести з ужитку» / «Повернути в ужиток», the same shape the defect
    reasons use. A switch of its own and not a field on the cell form: a cell is
    retired for reasons that have nothing to do with its capacity, and an edit
    payload carrying it would let a checkbox nobody noticed take a cell out of
    the constructor while somebody was correcting a datasheet link."""

    is_active: bool


class CellManufacturerPayload(BaseModel):
    """A maker typed into the cell form, «Molicel» being the one that prompted it.

    The name only: the code is transliterated from it by the service, the way
    the posts dictionary derives one, because the database stores no Cyrillic
    codes. The 60-character limit and the sentence that names it live there.
    """

    name: str = Field(min_length=1, max_length=200)


class MaterialKindPayload(BaseModel):
    """A kind of part, added from the warehouse screen or from a battery card.

    Same shape as the manufacturer above and for the same reason — `label_uk` is
    what a person reads and `code` is derived from it.
    """

    label_uk: str = Field(min_length=1, max_length=200)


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
    data = await director_service.get_live_shifts_status(
        db, target_date, await stealth_mask(db, current_user)
    )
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
    # «Ж-15b»: this gate is the foremen's too, so the rows follow the roster's.
    data = director_service.board_as_read(data, await stealth_mask(db, current_user))
    return {"status": "success", "is_empty": is_empty, "data": data}


@router.get(
    "/host-load",
    dependencies=[Depends(RateLimit("host_load", limit=120, window=60))],
)
async def get_host_load(
    current_user: Worker = Depends(RequirePermission(Permission.MANAGE_SYSTEM)),
) -> dict:
    """CPU, memory and disk for the «Система» card («К-N13», 11.09.2026).

    Polled every 10 s by the panel rather than pushed: a signal socket carries
    no data, and a poll is one read of `/proc`. 120 a minute per address is
    room for a dozen open panels behind the plant's one NAT address. What each
    figure is a figure OF — the whole server, or only the container — is
    `services/host_metrics.py`'s docstring.
    """
    return {"status": "success", "data": host_metrics.snapshot()}


# «И-1» (18.10.2026): the copies are the programmer's alone -- a role door, not
# a right (`RequireProgrammer`'s docstring). The director and the shift lead
# hold MANAGE_SYSTEM and still meet this sentence, and the card is not drawn
# for them, so the refusal is what somebody reads only by typing the URL.
BACKUP_REFUSAL = "Резервні копії бази робить і завантажує лише програміст"
_programmer = RequireProgrammer(BACKUP_REFUSAL)

BACKUP_QUARANTINE_REFUSAL = "На резервній машині копій не створюють"

# The fetch is a GET, and the view-as mode lets every GET through as the viewed
# person: a programmer wearing another programmer's screen would otherwise
# carry the plant's database home under that person's name in the journal.
BACKUP_VIEW_AS_REFUSAL = (
    "Копію бази не завантажують у режимі перегляду очима іншого. "
    "Вийдіть із режиму і натисніть «Завантажити копію» ще раз."
)
BACKUP_GONE_REFUSAL = (
    "Цю копію вже завантажено або вона застаріла. Натисніть «Завантажити копію» ще раз."
)

# The buckets are spent only by the programmer: each is a dependency of the
# route AFTER `_programmer`, which FastAPI resolves in order, so somebody
# else's refused calls from the plant's one address cannot use up the
# programmer's three an hour.
_backup_status_limit = RateLimit("backup_status", limit=120, window=60)
_backup_run_limit = RateLimit("backup_run", limit=3, window=3600)
_backup_download_limit = RateLimit("backup_download", limit=3, window=3600)


def _hh_mm(stamp: str | None) -> str:
    """«23:41» out of an ISO stamp the job wrote in Kyiv time."""
    return stamp[11:16] if stamp and len(stamp) >= 16 else "?"


@router.get("/backup")
async def get_backup_state(
    current_user: Worker = Depends(_programmer),
    _limit: None = Depends(_backup_status_limit),
) -> dict:
    """The «Резервна копія» card: the last run, the one in progress, the rules.

    `running` and `last` are null when Redis holds nothing -- a restart, or no
    run since the deploy -- and the card says so rather than guessing. The
    schedule and the keep numbers are the job's own constants, never retyped.
    Polled every 5 s by the card while a copy is being made; 120 a minute per
    address leaves room for a few open panels behind the plant's one NAT address.
    `key_set` is whether BACKUP_ENCRYPTION_KEY is there at all -- never the key:
    without it both buttons are off and the card says why before anyone presses.
    `drive` is which Google identity the uploads use («И-7a»): the service
    account's address and the first eight characters of its key id, the legacy
    token by kind, or none -- read from the mounted file at request time, no
    call to Google, so the owner sees the switch take on the first poll.
    `vault_copy` is the password vault's sealed copy as the minute pulse sees
    it («И-5a-quiet», `heartbeat.vault_copy_state`): its state and the words
    the card shows, or null where no vault is watched.
    `kept` is every sealed copy Drive did not take that waits in the spool
    («И-13», P-170 D10), read from the volume at request time, oldest first.
    """
    from services.heartbeat import vault_copy_state

    running, last = await backup_job.read_backup_state()
    drive = await asyncio.to_thread(gdrive_service.identity)
    vault_state = await asyncio.to_thread(vault_copy_state)
    vault_copy = {"state": vault_state[0], "words": vault_state[1]} if vault_state else None
    kept = await asyncio.to_thread(backup_job.waiting_copies)
    return {
        "status": "success",
        "data": {
            "running": running,
            "last": last,
            "key_set": bool(backup_job.BACKUP_ENCRYPTION_KEY),
            "schedule": [f"{hour:02d}:{minute:02d}" for hour, minute in backup_job.BACKUP_SCHEDULE],
            "keep_days": backup_job.BACKUP_KEEP_DAYS,
            "keep_minimum": backup_job.BACKUP_KEEP_MINIMUM,
            "drive": drive,
            "vault_copy": vault_copy,
            "kept": kept,
        },
    }


@router.post("/backup/run", status_code=202)
async def run_backup_now(
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(_programmer),
    _limit: None = Depends(_backup_run_limit),
) -> dict:
    """«Зробити копію зараз»: the night's whole chain -- dump, seal, Drive, the
    restore check, prune, Telegram -- started now and answered at once.

    The lock is taken here, before the 202, so a second press meets the 409
    instead of a background run that quietly skips. The run itself goes under
    `job_guard`, so a failure reaches Telegram exactly as the night's would.
    """
    if is_quarantined():
        # Drive and Telegram refuse there anyway; the run would only fail loudly.
        raise HTTPException(status_code=409, detail=BACKUP_QUARANTINE_REFUSAL)
    if not backup_job.BACKUP_ENCRYPTION_KEY:
        raise HTTPException(status_code=409, detail=backup_job.NO_KEY_REFUSAL)

    taken, holder = await backup_job.claim_backup_lock(current_user.full_name)
    if not taken:
        holder = holder or {}
        since = _hh_mm(holder.get("since"))
        who = holder.get("by")
        detail = (
            f"Копія вже створюється - почав {who} о {since}"
            if who
            else f"Копія вже створюється за розкладом - почалася о {since}"
        )
        raise HTTPException(status_code=409, detail=detail)

    # Not one of the journal's cosmetic types (`core/journal_policy.py`): a copy
    # of the whole personnel file is something an audit asks about.
    try:
        db.add(
            AdminActionLog(
                admin_name=current_user.full_name,
                action_type="Резервна копія",
                description="Створив копію вручну",
            )
        )
        await db.commit()
    except BaseException:
        # Nothing will run: the lock must not tell the card otherwise.
        await backup_job.release_backup_lock()
        raise

    background_tasks.add_task(
        job_guard("Резервна копія вручну")(backup_job.auto_backup_database),
        current_user.full_name,
        claimed=True,
    )
    return {"status": "success", "started": True}


@router.post("/backup/download")
async def seal_backup_for_download(
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(_programmer),
    _limit: None = Depends(_backup_download_limit),
) -> dict:
    """«Завантажити копію (.sql.enc)», step one: dump and seal, answer a token.

    No Drive and no restore check -- the one path that works when Google does
    not. JSON on purpose: every refusal (the door, the bucket, no key, a failed
    pg_dump) reaches the card as a sentence, and only a sealed file gets a
    token for the browser to fetch. A POST, so the view-as mode refuses it
    before this runs. The file opens only with BACKUP_ENCRYPTION_KEY, exactly
    as a Drive copy does («Restore» in docs/backups.md).
    """
    try:
        token, file_name = await backup_job.seal_manual_copy()
    except RuntimeError as exc:
        logger.error(f"[BACKUP] The panel's download failed: {exc}")
        raise HTTPException(status_code=409, detail=str(exc))

    try:
        db.add(
            AdminActionLog(
                admin_name=current_user.full_name,
                action_type="Резервна копія",
                description="Завантажив копію (.sql.enc)",
            )
        )
        await db.commit()
    except BaseException:
        # No journal line, no file: the sealed copy does not outlive a refusal.
        taken = backup_job.take_sealed_copy(token)
        if taken:
            taken[0].unlink(missing_ok=True)
        raise

    return {"status": "success", "data": {"token": token, "file_name": file_name}}


@router.get("/backup/download/{token}")
async def download_backup(
    token: str,
    request: Request,
    current_user: Worker = Depends(_programmer),
) -> FileResponse:
    """«Завантажити копію (.sql.enc)», step two: the browser's own download.

    Answers the file the token names once and deletes it once sent. The token
    is 128 random bits handed only to the programmer who sealed the copy, so
    this route carries no bucket of its own; it refuses under view-as, since
    the mode lets a GET through as the viewed person.
    """
    if viewing_as_of(request) is not None:
        raise HTTPException(status_code=403, detail=BACKUP_VIEW_AS_REFUSAL)
    taken = backup_job.take_sealed_copy(token)
    if taken is None:
        raise HTTPException(status_code=404, detail=BACKUP_GONE_REFUSAL)
    enc_path, file_name = taken
    return FileResponse(
        enc_path,
        media_type="application/octet-stream",
        headers=content_disposition(file_name),
        background=BackgroundTask(enc_path.unlink, missing_ok=True),
    )


@router.get("/analytics/prints")
async def get_print_analytics(
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.VIEW_ALL_LOGS)),
):
    data = await director_service.get_print_analytics(db, await stealth_mask(db, current_user))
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
    data = await director_service.get_worker_output(
        db, target_date or today_kyiv(), await stealth_mask(db, current_user)
    )
    return {"status": "success", "data": data}


@router.get("/production-today")
async def get_production_today(
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.VIEW_ALL_LOGS)),
) -> dict[str, object]:
    """Today's scanned floor for «Огляд» -- four counts, no names, no ids.

    Assembled, welded, soldered and ready today. Its one reader is «Огляд» inside
    the panel, so it carries that page's right. Until «M2-31» it was the
    sessionless `/public/production-today` of the retired shop-floor TV.
    """
    data = await production_reads.production_today(db)
    return {"status": "success", "data": data}


@router.get("/quality-today")
async def get_quality_today(
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.VIEW_ALL_LOGS)),
) -> dict[str, object]:
    """Today's scrap share for «Огляд» -- three numbers, no names.

    Its one reader is «Огляд» inside the panel, so it carries that page's right.
    Until «M2-31» it was the sessionless `/public/quality/today` of the retired
    shop-floor TV.
    """
    totals = await defect_service.today_quality_totals(db)
    return {"status": "success", "data": totals}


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
    mask = await stealth_mask(db, current_user)
    data = await defect_service.get_quality_analytics(db, start, end, mask)
    return {"status": "success", "data": data}


@router.get("/quality/alerts")
async def get_quality_alerts(
    start_date: date | None = None,
    end_date: date | None = None,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.VIEW_ALL_LOGS)),
):
    """«Сигнали якості» («АВ-1»): the three thresholds and the period's signals.

    One read for the tab's two cards, bounded as the analytics route is: the
    thresholds the card edits and colours the period by, and every signal the
    floor was sent in the period, newest first.
    """
    end = end_date or today_kyiv()
    start = start_date or (end - timedelta(days=6))
    if start > end:
        raise HTTPException(status_code=422, detail="Початок періоду пізніше за кінець")
    if (end - start).days > 366:
        raise HTTPException(status_code=422, detail="Період не може перевищувати рік")
    return {
        "status": "success",
        "data": {
            "settings": await production_service.quality_alert_settings(db),
            "alerts": await quality_alerts.alerts_between(db, start, end, current_user),
        },
    }


@router.put("/quality/alerts")
async def put_quality_alerts(
    payload: QualityAlertsPayload,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.MANAGE_PRODUCTION)),
):
    """The thresholds of the quality signals, journaled («АВ-1»)."""
    data = await production_service.set_quality_alerts(
        db,
        payload.defect_alert_percent,
        payload.defect_alert_window_days,
        payload.refusal_streak,
        current_user,
    )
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


# The workbook is a GET too, and it writes a `salary_report_runs` row under
# whoever the request is served as — in view-as, the viewed person. Refused
# before any write, as the per-person sheet and `download_backup` are.
SALARY_WORKBOOK_VIEW_AS_REFUSAL = (
    "Відомість зарплати не завантажують у режимі перегляду очима іншого. "
    "Вийдіть із режиму і натисніть «Завантажити Excel» ще раз."
)


@router.get("/export/salary")
async def export_salary_report(
    start_date: date,
    end_date: date,
    request: Request,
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
    if viewing_as_of(request) is not None:
        raise HTTPException(status_code=403, detail=SALARY_WORKBOOK_VIEW_AS_REFUSAL)
    if start_date > end_date:
        raise HTTPException(status_code=422, detail="Початкова дата пізніша за кінцеву")

    # The rates used to arrive as two query parameters, filled from whatever
    # `localStorage` in that browser happened to hold (until «Д6»), then from
    # one pair on the server; since «Щ» every day is priced from the rates list
    # by the rate in force that day — nothing is passed in.
    try:
        output = await director_service.generate_salary_report(
            db, start_date, end_date, current_user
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


# «Ж-6»: the longest period the per-person pay sheet and the period day-book
# accept — a quarter, the cap «Оплати» and «Прохідна» already draw at. The
# all-people workbook above stays uncapped: it is bounded by the number of
# people, not of days.
PERIOD_EXPORT_MAX_DAYS = 92
PERIOD_TOO_LONG = (
    f"Період не більше {PERIOD_EXPORT_MAX_DAYS} днів - оберіть коротший проміжок "
    "або вивантажте кілька файлів"
)

# The sheet is a GET, and the view-as mode lets every GET through as the
# viewed person: without this, the run row and the «Оплати» journal line would
# name that person as the one who took somebody's pay home. Refused exactly as
# `download_backup` refuses, in the same words shaped for this button.
PAY_SHEET_VIEW_AS_REFUSAL = (
    "Відомість не завантажують у режимі перегляду очима іншого. "
    "Вийдіть із режиму і натисніть «Відомість за період» ще раз."
)


def _bounded_period(start_date: date, end_date: date) -> None:
    """Refuse a reversed period (422) and one past the cap (413, invariant 20)."""
    if start_date > end_date:
        raise HTTPException(status_code=422, detail="Початкова дата пізніша за кінцеву")
    if (end_date - start_date).days + 1 > PERIOD_EXPORT_MAX_DAYS:
        raise HTTPException(status_code=413, detail=PERIOD_TOO_LONG)


@router.get("/export/salary/worker/{worker_id}")
async def export_worker_pay_sheet(
    worker_id: int,
    start_date: date,
    end_date: date,
    request: Request,
    db: AsyncSession = Depends(get_db),
    # The workbook's own door (decision 4): whoever may read what everybody
    # earns may read it day by day for one person, and a foreman may do neither.
    current_user: Worker = Depends(RequirePermission(Permission.EXPORT_SALARY)),
):
    """One person's pay over a period, a line per worked day («Ж-6»).

    Priced live by `Pricing.rate_for`, as the workbook prices it, rounded per
    day; a receipt that froze another rate is shown beside the live one. Every
    sheet leaves a `salary_report_runs` row with the person on it and a line in
    «Оплати» of the journal — after the workbook is built. Refused under
    view-as, where both would name the viewed person instead of the actor.
    """
    if viewing_as_of(request) is not None:
        raise HTTPException(status_code=403, detail=PAY_SHEET_VIEW_AS_REFUSAL)
    _bounded_period(start_date, end_date)
    worker = await db.get(Worker, worker_id)
    if worker is None:
        raise HTTPException(status_code=404, detail="Працівника не знайдено")
    sheet = await pay_sheet.collect(db, worker, start_date, end_date)
    if not sheet.lines:
        raise HTTPException(
            status_code=404,
            detail=(
                f"{worker.full_name}: за цей період немає відпрацьованих днів у зданих "
                "змінах - оберіть інші дати"
            ),
        )
    buffer = await asyncio.to_thread(pay_sheet.build, sheet, current_user.full_name, now_kyiv())
    await pay_sheet.record(db, sheet, current_user)
    return StreamingResponse(
        buffer, media_type=_XLSX_MIME, headers=content_disposition(pay_sheet.file_name(sheet))
    )


@router.get("/export/day-book")
async def export_period_day_book(
    start_date: date,
    end_date: date,
    db: AsyncSession = Depends(get_db),
    # The door of the one-day «Явка» and «Виробіток» it lays end to end: a
    # holder can already download every one of these days, one at a time.
    current_user: Worker = Depends(RequirePermission(Permission.DOWNLOAD_EXCEL)),
):
    """«Явка і виробіток» for up to 92 days: the one-day merge, day by day («Ж-6»).

    Handed-in statements only, like the one-day download's `final` mode; a
    day with none is listed under the attendance sheet. No run row: not money.
    """
    _bounded_period(start_date, end_date)
    book = await period_daybook.collect(
        db, start_date, end_date, await stealth_mask(db, current_user)
    )
    if len(book.empty_days) == (end_date - start_date).days + 1:
        raise HTTPException(
            status_code=404,
            detail="Закритих змін за цей період не знайдено - оберіть інші дати",
        )
    buffer = await asyncio.to_thread(period_daybook.build, book)
    return StreamingResponse(
        buffer,
        media_type=_XLSX_MIME,
        headers=content_disposition(period_daybook.file_name(start_date, end_date)),
    )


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
    return {"status": "success", "data": await authors_for(db, current_user, data)}


class PayRateCreate(BaseModel):
    """A new rate of the list («Щ»): its name, its amount and the date it starts.

    The amount's ceiling is a typo guard, not a business rule: 100 000 an hour
    is a missing decimal point, and the CHECK behind it refuses only zero and
    negatives.
    """

    label: str = Field(min_length=1, max_length=60)
    amount: Decimal = Field(gt=0, le=100_000, decimal_places=2)
    valid_from: date


class PayRateRename(BaseModel):
    label: str = Field(min_length=1, max_length=60)


class PayRateAmountSet(BaseModel):
    amount: Decimal = Field(gt=0, le=100_000, decimal_places=2)
    valid_from: date


# One budget for every write on the list, the class the pair's PUT had.
# The writes sit on MANAGE_PAY_RATES since «БХ-2a» (10.12.2026): EXPORT_SALARY
# reads the list and pays by it, «Бухгалтер» holds only that one.
RATES_LIMIT = [Depends(RateLimit("payroll_rates", limit=30, window=600))]


@router.get("/pay-rates")
async def list_pay_rates(
    db: AsyncSession = Depends(get_db),
    # The same right as the workbook and the payments: whoever may see what
    # the plant pays is whoever may say what it pays.
    current_user: Worker = Depends(RequirePermission(Permission.EXPORT_SALARY)),
):
    """The card «Ставки зарплати»: every rate, and the personal rates in force."""
    data = await pay_rates.list_rates(db)
    await db.commit()
    return {"status": "success", "data": data}


@router.post("/pay-rates", status_code=201, dependencies=RATES_LIMIT)
async def create_pay_rate(
    payload: PayRateCreate,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.MANAGE_PAY_RATES)),
):
    data = await pay_rates.create_rate(
        db, payload.label, payload.amount, payload.valid_from, current_user
    )
    await db.commit()
    return {"status": "success", "data": data}


@router.patch("/pay-rates/{rate_id}", dependencies=RATES_LIMIT)
async def rename_pay_rate(
    rate_id: int,
    payload: PayRateRename,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.MANAGE_PAY_RATES)),
):
    data = await pay_rates.rename_rate(db, rate_id, payload.label, current_user)
    await db.commit()
    return {"status": "success", "data": data}


@router.post("/pay-rates/{rate_id}/amounts", dependencies=RATES_LIMIT)
async def set_pay_rate_amount(
    rate_id: int,
    payload: PayRateAmountSet,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.MANAGE_PAY_RATES)),
):
    """A new amount from a date. Unpaid days from that date reprice; paid ones do not."""
    data = await pay_rates.set_amount(db, rate_id, payload.amount, payload.valid_from, current_user)
    await db.commit()
    return {"status": "success", "data": data}


@router.delete("/pay-rates/{rate_id}/amounts/{valid_from}", dependencies=RATES_LIMIT)
async def withdraw_pay_rate_amount(
    rate_id: int,
    valid_from: date,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.MANAGE_PAY_RATES)),
):
    """Withdraws an amount that has not started yet; a started one is history."""
    data = await pay_rates.withdraw_amount(db, rate_id, valid_from, current_user)
    await db.commit()
    return {"status": "success", "data": data}


@router.post("/pay-rates/{rate_id}/retire", dependencies=RATES_LIMIT)
async def retire_pay_rate(
    rate_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.MANAGE_PAY_RATES)),
):
    data = await pay_rates.retire_rate(db, rate_id, current_user)
    await db.commit()
    return {"status": "success", "data": data}


@router.post("/pay-rates/{rate_id}/restore", dependencies=RATES_LIMIT)
async def restore_pay_rate(
    rate_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.MANAGE_PAY_RATES)),
):
    data = await pay_rates.restore_rate(db, rate_id, current_user)
    await db.commit()
    return {"status": "success", "data": data}


@router.post("/pay-rates/{rate_id}/make-default", dependencies=RATES_LIMIT)
async def make_default_pay_rate(
    rate_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.MANAGE_PAY_RATES)),
):
    data = await pay_rates.make_default(db, rate_id, current_user)
    await db.commit()
    return {"status": "success", "data": data}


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
        db,
        target_date,
        include_drafts=(mode == "preview"),
        mask=await stealth_mask(db, current_user),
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


# «Ж-9»: «Явка» by «Оформлення». Both are GETs that write an `AdminActionLog`
# line naming the actor, and the view-as mode lets every GET through as the
# viewed person — so both refuse first, before any read, as the pay sheet does.
EMPLOYMENT_DAY_VIEW_AS_REFUSAL = (
    "Явку за оформленням не завантажують у режимі перегляду очима іншого. "
    "Вийдіть із режиму і натисніть «Завантажити» ще раз."
)
EMPLOYMENT_PERIOD_VIEW_AS_REFUSAL = (
    "Явку за оформленням не завантажують у режимі перегляду очима іншого. "
    "Вийдіть із режиму і натисніть «Явка за період» ще раз."
)


def _log_employment_download(
    db: AsyncSession, actor: Worker, description: str, *, subject_worker_id: int | None = None
) -> None:
    db.add(
        AdminActionLog(
            admin_name=actor.full_name,
            action_type="Вивантаження",
            description=description,
            subject_worker_id=subject_worker_id,
        )
    )


@router.get("/export/attendance-by-employment")
async def export_attendance_by_employment(
    request: Request,
    target_date: date = Query(alias="date"),
    employment: list[str] = Query(default=[]),
    mode: Literal["final", "preview"] = "final",
    db: AsyncSession = Depends(get_db),
    # «Оформлення» is office information behind EXPORT_SALARY everywhere; a
    # foreman holds DOWNLOAD_EXCEL and keeps the plain «Явка» only.
    current_user: Worker = Depends(RequirePermission(Permission.EXPORT_SALARY)),
):
    """One day's «Явка» of the chosen «Оформлення» lists (P-138 D4, P-138a).

    `employment` is repeatable — `official`, `unofficial`, `trainee`, `none` —
    one to four distinct values in any order; each person is filed by the kind
    that held on that day. A 404 sentence when nobody of those kinds is in the
    day's list; the download is journaled under «Вивантаження».
    """
    if viewing_as_of(request) is not None:
        raise HTTPException(status_code=403, detail=EMPLOYMENT_DAY_VIEW_AS_REFUSAL)
    kinds = employment_exports.chosen(employment)
    buffer = await employment_exports.day_file(
        db, target_date, mode, kinds, await stealth_mask(db, current_user)
    )
    _log_employment_download(
        db,
        current_user,
        f"Явка за {target_date:%d.%m.%Y}"
        + (" (проміжна)" if mode == "preview" else "")
        + f" за оформленням: {employment_exports.journal_part(kinds)}",
    )
    await db.commit()
    return StreamingResponse(
        buffer,
        media_type=_XLSX_MIME,
        headers=content_disposition(employment_exports.day_file_name(target_date, mode, kinds)),
    )


@router.get("/export/day-book-by-employment")
async def export_day_book_by_employment(
    request: Request,
    start_date: date,
    end_date: date,
    employment: list[str] = Query(default=[]),
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.EXPORT_SALARY)),
):
    """The period's «Явка» of the chosen lists, ≤ 92 days (P-138 D4, P-138a).

    The day-book's own read (`period_daybook.collect`), the «Явка» sheet only,
    each (person, day) row filed by the kind on its own day; 413 / 422 as the
    day-book; journaled under «Вивантаження».
    """
    if viewing_as_of(request) is not None:
        raise HTTPException(status_code=403, detail=EMPLOYMENT_PERIOD_VIEW_AS_REFUSAL)
    _bounded_period(start_date, end_date)
    kinds = employment_exports.chosen(employment)
    buffer = await employment_exports.period_file(
        db, start_date, end_date, kinds, await stealth_mask(db, current_user)
    )
    _log_employment_download(
        db,
        current_user,
        f"Явка з {start_date:%d.%m.%Y} по {end_date:%d.%m.%Y} за оформленням: "
        f"{employment_exports.journal_part(kinds)}",
    )
    await db.commit()
    return StreamingResponse(
        buffer,
        media_type=_XLSX_MIME,
        headers=content_disposition(
            employment_exports.period_file_name(start_date, end_date, kinds)
        ),
    )


class ExportSettingsPayload(BaseModel):
    """The three halves of «Вивантаження на Google Диск», each optional.

    Omitted means «не чіпати». The panel saves one switch at a time, and a
    payload that carried the whole week would let a stale browser undo a change
    somebody made on the next desk a minute ago.

    `skip_days` is the pause of several days («К-N1», owner 11.09.2026) and
    `skip_today: false` is the way back out of either kind of pause, so the
    panel needs no fourth field to cancel one.
    """

    days: dict[str, bool] | None = None
    skip_today: bool | None = None
    skip_days: int | None = None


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
    """Change the weekday schedule, the skip, the pause, or several at once."""
    data = None
    if payload.days is not None:
        data = await export_settings.set_schedule(db, payload.days, current_user)
    if payload.skip_today is not None:
        data = await export_settings.set_skip_today(db, payload.skip_today, current_user)
    # Last, so that a body carrying both a cancel and a length reads as «pause
    # for this long» — the panel sends one at a time, and this is the only
    # order in which the confused pair does something rather than nothing.
    if payload.skip_days is not None:
        data = await export_settings.set_skip_days(db, payload.skip_days, current_user)
    if data is None:
        data = export_settings.as_dict(await export_settings.get_settings(db))
    await db.commit()
    return {"status": "success", "data": data}


class RetentionChange(BaseModel):
    """One kind's new window: a number of days, or null for «назавжди»."""

    kind: str
    days: int | None


class RetentionWindowsPayload(BaseModel):
    """The kinds that moved. A kind not named is left where it is («Ш-5»)."""

    changes: list[RetentionChange]


# «Ш-5» (owner, 16.10.2026): the three posts he named and nobody else, whatever
# is ticked on a card -- a rank, not a right (`RequireRank`'s own docstring).
_may_keep = RequireRank(SUPERVISOR_RANK, retention_windows.REFUSAL)


@router.get("/retention-windows")
async def get_retention_windows(
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(_may_keep),
):
    """Every kind's window, who chose it, and what tonight's pass would remove."""
    return {"status": "success", "data": await retention_windows.as_payload(db)}


@router.get(
    "/retention-windows/preview",
    dependencies=[Depends(RateLimit("retention_preview", limit=60, window=600))],
)
async def preview_retention_window(
    kind: str,
    days: int,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(_may_keep),
):
    """What a window not yet saved would reach now: the number the confirm shows."""
    return {"status": "success", "data": await retention_windows.preview(db, kind, days)}


@router.put(
    "/retention-windows",
    dependencies=[Depends(RateLimit("retention_settings", limit=30, window=600))],
)
async def put_retention_windows(
    payload: RetentionWindowsPayload,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(_may_keep),
):
    """Change one window or several, each refused in its kind's own words before any write."""
    changes = [(change.kind, change.days) for change in payload.changes]
    data = await retention_windows.set_windows(db, changes, current_user)
    await db.commit()
    return {"status": "success", "data": data}


class MergeSettingsPayload(BaseModel):
    """The rule a disputed day is settled by, each half optional.

    Omitted means «не чіпати». The order is the four absence codes, most
    important first; the service refuses anything but the four once each.
    """

    hours_rule: str | None = None
    absence_order: list[str] | None = None


@router.get("/merge-settings")
async def get_merge_settings(
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.MANAGE_SYSTEM)),
):
    """How a day two foremen marked differently is settled («Р-22»)."""
    settings = await merge_settings.get_settings(db)
    await db.commit()
    return {"status": "success", "data": merge_settings.as_dict(settings)}


@router.put(
    "/merge-settings",
    dependencies=[Depends(RateLimit("merge_settings", limit=30, window=600))],
)
async def put_merge_settings(
    payload: MergeSettingsPayload,
    db: AsyncSession = Depends(get_db),
    # MANAGE_SYSTEM, the right every card in «Система» is behind: this one
    # decides what a disputed day pays, in every export and on every payslip.
    current_user: Worker = Depends(RequirePermission(Permission.MANAGE_SYSTEM)),
):
    """Change the hours rule, the order of the reasons, or both."""
    data = await merge_settings.set_rule(
        db, payload.hours_rule, payload.absence_order, current_user
    )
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
    exported = await export_job.execute_export_for_date(
        payload.target_date, force_upload=True, triggered_by=current_user.full_name
    )
    if not exported:
        # Claimed by the 17:40 job or another press between the count above and
        # the claim: the day went out, just not from this press.
        raise HTTPException(
            status_code=409,
            detail="Цю дату щойно звів хтось інший або розклад - оновіть сторінку",
        )
    # «Р-23»: the press is a decision about the day's payroll document, and
    # the unlock beside it is already journaled the same way.
    kind_line = f" (корекція №{revision})" if revision > 1 else ""
    db.add(
        AdminActionLog(
            admin_name=current_user.full_name,
            action_type="Табель",
            description=(
                f"Сформував фінальне зведення за "
                f"{payload.target_date.strftime('%d.%m.%Y')}{kind_line}"
            ),
        )
    )
    await db.commit()
    await manager.notify_dashboard("daily_export")

    if revision > 1:
        message = (
            f"Корекцію №{revision} за {payload.target_date} сформовано: "
            f"змін у злитті - {closed_count}. Новий файл на Google Drive, "
            "попередній позначено застарілим."
        )
    else:
        message = (
            f"Фінальне зведення за {payload.target_date} виконано: "
            f"змін у злитті - {closed_count}. Звіти вивантажено на Google Drive, "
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
    # CORRECT_EXPORTED_DAY since «Х-9» (29.10.2026; MANAGE_SYSTEM before):
    # the same people who may rewrite a shipped mark in one press may also
    # open the day on its own.
    current_user: Worker = Depends(RequirePermission(Permission.CORRECT_EXPORTED_DAY)),
):
    unlocked = await director_service.reopen_exported_day(
        db, work_date, payload.reason, current_user
    )
    await manager.notify_dashboard("timesheet_reopened")
    return {
        "status": "success",
        "message": (
            f"Табель за {work_date} розблоковано (змін: {unlocked}). "
            "Після виправлень натисніть «Фінальне зведення дня» - буде створено корекцію."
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
    row = (
        await db.execute(
            select(Shift.date, Attendance.worker_id)
            .join(Shift, Shift.id == Attendance.shift_id)
            .where(Attendance.id == att_id)
        )
    ).one_or_none()
    correction = None
    if row is not None:
        if (await stealth_mask(db, current_user)).hides(row.worker_id):
            # «Ж-15c»: a hidden person's mark is a mark nobody has, in the words
            # `director_service.override_attendance` gives that one.
            raise HTTPException(status_code=404, detail="Відмітку не знайдено")
        refuse_own_hours(current_user, row.worker_id)
        correction = await exported_day.pass_exported_day(
            db,
            row.date,
            current_user,
            confirm=data.confirm_correction,
            reason=data.reason,
            subject=await _worker_or_none(db, row.worker_id),
            after=exported_day.Mark(data.is_present, data.hours, data.minutes),
        )
    await director_service.override_attendance(db, att_id, data, current_user)
    # The dashboard is open to more people than whoever just edited the timesheet.
    await manager.notify_dashboard("attendance_override")
    if correction is not None:
        await exported_day.after_commit(db, correction, current_user)
        return {"status": "success", "message": correction.message()}
    return {"status": "success", "message": "Табель перезаписано"}


async def _worker_or_none(db: AsyncSession, worker_id: int | None) -> Worker | None:
    if worker_id is None:
        return None
    return (await db.execute(select(Worker).where(Worker.id == worker_id))).scalar_one_or_none()


async def _worker_or_404(
    db: AsyncSession, worker_id: int, reader: Worker, *, paid_by_name: bool = False
) -> Worker:
    """The person a day is written for; a hidden one is nobody below the stealth gate («Ж-15c»).

    `paid_by_name`: the write «Оплати» offers. That screen names everybody it
    pays to a holder of EXPORT_SALARY, so to him the person is known.
    """
    worker = await _worker_or_none(db, worker_id)
    names_the_paid = paid_by_name and Permission.EXPORT_SALARY in permissions_for(reader)
    if worker is None or (not names_the_paid and is_unknown_to(reader, worker)):
        raise HTTPException(status_code=404, detail="Співробітника не знайдено")
    return worker


class OverrideDayRequest(DirectorAttendanceUpdate):
    worker_id: int
    target_date: date


@router.put("/attendance/override-day")
async def override_day_attendance(
    payload: OverrideDayRequest,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.OVERRIDE_ATTENDANCE)),
):
    """The director's mark overwrites every shift of the date that holds the
    person — the single-row override left the others standing and the merge
    re-opened the argument the director had just settled. A person no shift
    holds gets the mark in the actor's own shift («Х-8», 07.10.2026)."""
    refuse_own_hours(current_user, payload.worker_id)
    worker = await _worker_or_404(db, payload.worker_id, current_user, paid_by_name=True)
    if payload.target_date > today_kyiv():
        raise HTTPException(status_code=409, detail=OVERRIDE_FUTURE_REFUSAL)
    correction = await exported_day.pass_exported_day(
        db,
        payload.target_date,
        current_user,
        confirm=payload.confirm_correction,
        reason=payload.reason,
        subject=worker,
        after=exported_day.Mark(payload.is_present, payload.hours, payload.minutes),
    )
    shifts = await director_service.override_day_attendance(
        db, payload.worker_id, payload.target_date, payload, current_user
    )
    await manager.notify_dashboard("attendance_override")
    if correction is not None:
        await exported_day.after_commit(db, correction, current_user)
        return {"status": "success", "message": correction.message()}
    return {
        "status": "success",
        "message": f"Явку перезаписано (змін: {shifts})",
    }


@router.get("/worker/{worker_id}/attendance-history")
async def get_worker_attendance_history(
    worker_id: int,
    limit: int = Query(20, ge=1, le=100),
    day: date | None = Query(None),
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.VIEW_ALL_LOGS)),
):
    """The card's «Зміни явки»: the last 24 hours, or every change about `day`.

    «Ж-15b»: whose lines and whose names is the journal's own rule
    (`JournalSubjects`); a hidden person below the stealth gate answers as a
    person with no lines, which is also what an unknown id answers.
    """
    if day is not None:
        if day > today_kyiv():
            raise HTTPException(status_code=422, detail=DAY_AHEAD_REFUSAL)
        limit = DAY_HISTORY_LIMIT
    data = await director_service.get_worker_attendance_history(
        db, worker_id, limit, day, subjects=JournalSubjects.of(current_user)
    )
    return {"status": "success", "data": data}


class AttendanceResetRequest(BaseModel):
    worker_id: int
    target_date: date
    # «Х-9»: the same confirmation as the override's.
    confirm_correction: bool = False
    reason: str | None = Field(default=None, max_length=300)


class AttendanceDayResetRequest(BaseModel):
    target_date: date
    confirm_correction: bool = False
    reason: str | None = Field(default=None, max_length=300)


@router.post("/attendance/reset")
async def reset_worker_attendance(
    payload: AttendanceResetRequest,
    db: AsyncSession = Depends(get_db),
    # The most destructive of the three: every mark for the day dies and a
    # tombstone keeps the panels from re-adding one. It stood behind a read.
    current_user: Worker = Depends(RequirePermission(Permission.OVERRIDE_ATTENDANCE)),
):
    """«Скинути явку» for one person: every foreman sees them unmarked again."""
    refuse_own_hours(current_user, payload.worker_id)
    worker = await _worker_or_404(db, payload.worker_id, current_user)
    correction = await exported_day.pass_exported_day(
        db,
        payload.target_date,
        current_user,
        confirm=payload.confirm_correction,
        reason=payload.reason,
        subject=worker,
        after=None,
    )
    removed = await director_service.reset_worker_attendance(
        db, payload.worker_id, payload.target_date, current_user
    )
    await manager.notify_dashboard("attendance_reset")
    if correction is not None:
        await exported_day.after_commit(db, correction, current_user)
        return {"status": "success", "message": correction.message()}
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
    correction = await exported_day.pass_exported_day(
        db,
        payload.target_date,
        current_user,
        confirm=payload.confirm_correction,
        reason=payload.reason,
    )
    removed = await director_service.reset_day_attendance(db, payload.target_date, current_user)
    await manager.notify_dashboard("attendance_reset")
    if correction is not None:
        await exported_day.after_commit(db, correction, current_user)
        return {"status": "success", "message": correction.message()}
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
# Everything below calls `services/director_batteries` by name rather than
# through the `director_service` table of contents. That module re-exports the
# six functions this block used to call, so every existing test keeps its
# import; it does not carry «Ж-1»'s new ones, and half a block reached through a
# re-export while the other half is not would make a reader look for a
# difference that does not exist.


@router.get("/batteries")
async def list_batteries(
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.VIEW_ALL_LOGS)),
):
    # One service call and no second one, ever: `list_battery_configs` reads the
    # whole catalogue in exactly two queries — the cards, then every card's label
    # lines at once — and a query per battery is how the print screen got slow.
    # `test_the_catalogue_is_read_in_two_queries_however_many_cards_there_are`
    # counts them. Anything a card needs beyond this list is `/details`.
    data = await director_batteries.list_battery_configs(db)
    return {"status": "success", "data": data}


@router.get("/batteries/parse")
async def parse_battery_article(
    name: str = Query(max_length=120),
    db: AsyncSession = Depends(get_db),
    # The same right as reading the catalogue: this answers «яка це картка», and
    # whoever may see the card may ask which one an article names. Composing a
    # new one is still MANAGE_SYSTEM at the route that saves it.
    current_user: Worker = Depends(RequirePermission(Permission.VIEW_ALL_LOGS)),
):
    """Take an article somebody typed apart, and say which card it is.

    **The one caller of `resolve()` in this file, and the distinction matters.**
    Everything that WRITES uses `parse()`, which is strict: exactly two revision
    digits, and a name links to parts only when `compose()` spells them back
    byte for byte. What is stored is canonical or it has no parts at all.

    This route is the forgiving side of that, because it is what the paste field
    and «Ж-3»'s importer call. The plant's own delivery writes the same three
    batteries both ways — three article codes and five folder names carry
    `-001`, while all twelve live cards and «Довідка акумулятори.xlsx» carry
    `-01` — and the three-digit form is what sits inside the instruction
    workbooks a shop-floor sheet is printed from. `resolve()` reads «-001» as
    revision 1, so an article copied off that sheet lands on the card that
    already exists instead of offering to create a second one beside it: one
    battery, one row, one norm, one output total.

    `name` comes back as `compose()` spelled it, which is the canonical two-digit
    form — so what the builder shows and then saves is what `parse()` will read
    back, and the round-trip law is never bent by this being lenient.
    """
    parts = resolve(name.strip())
    if parts is None:
        # Not by the scheme at all, which is a legal answer and not an error:
        # twelve of the plant's cards were named before any scheme existed, and
        # the builder says so rather than refusing the paste. The keys are all
        # present so the panel validates one response shape either way.
        return {
            "status": "success",
            "data": {
                "name": None,
                "cells_series": None,
                "cells_parallel": None,
                "form_factor": None,
                "cell_code": None,
                "revision": None,
                "battery_id": None,
            },
        }
    canonical = compose(parts)
    return {
        "status": "success",
        "data": {
            "name": canonical,
            "cells_series": parts.cells_series,
            "cells_parallel": parts.cells_parallel,
            "form_factor": parts.form_factor,
            "cell_code": parts.cell_code,
            "revision": parts.revision,
            # The whole reason this is a route and not only the browser's mirror
            # of the grammar: the card an article names is a question only the
            # database can answer. None means «такої картки ще немає».
            "battery_id": await director_batteries.battery_id_for_name(db, canonical),
        },
    }


@router.get("/batteries/title-fit")
async def battery_title_fit(
    name: str = Query(max_length=200),
    # «Ж-1f»: the card's article setting as the editor holds it — `break` is
    # the number of words on the first line, `font` a narrower face.
    title_break: int | None = Query(default=None, alias="break", ge=1, le=7),
    title_font: Literal["B", "C"] | None = Query(default=None, alias="font"),
    # «НЛ-3b»: the saved card being edited, whose characteristic lines bound
    # how large the spec sticker sets the name. Left out for a card not saved yet.
    battery_id: int | None = Query(default=None, alias="battery", ge=1),
    db: AsyncSession = Depends(get_db),
    # The right the parse route asks for, for the same reason: this answers
    # «як надрукується ця назва», which whoever sees a card may ask.
    current_user: Worker = Depends(RequirePermission(Permission.VIEW_ALL_LOGS)),
):
    """How a name prints on the four stickers, before anybody saves it («Ж-1e»).

    The card editor's notes under the article field: whether the name is
    spelled by the scheme (a note, never a refusal), what the save would say
    about it, and per label how many lines the name takes on the roll its kind
    goes to today — laid out by the label builders themselves
    (`printer_service.title_fit_report`), so the editor and the print can never
    disagree. A name with a line break is not one the save would take; it is
    answered with that sentence rather than with a 422, since the field is
    asked on every keystroke.
    """
    try:
        normalised = normalise_name(name)
    except ValueError as exc:
        return {
            "status": "success",
            "data": {"chars": len(name), "by_scheme": False, "problem": str(exc), "labels": []},
        }
    problem = name_problem(normalised)
    setting = TitleSetting(title_break, title_font)
    rows = (
        (await printer_service.card_rows(db, [battery_id])).get(battery_id)
        if battery_id is not None
        else None
    )
    report = (
        await asyncio.to_thread(printer_service.title_fit_report, normalised, setting, rows)
        if normalised
        else {"chars": 0, "labels": []}
    )
    return {
        "status": "success",
        "data": {**report, "by_scheme": by_the_scheme(normalised), "problem": problem},
    }


@router.get("/batteries/{battery_id}/details")
async def get_battery_details(
    battery_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.VIEW_ALL_LOGS)),
):
    """The bill of material, the bonuses, the old names and what refers to this card.

    One route and not two (A11). The modal opens on a card and needs all four
    at once — the rename and delete dialogs quote `usage` back at the director
    in words — and four round trips on open is the shape that made the print
    screen slow before the catalogue list was rewritten.

    No `response_model`, like every route in this file that carries a quantity:
    `quantity_per_unit` is a Decimal, and a declared model would serialise it as
    a string and break the zod schema on the other end (invariant 5).
    """
    data = await director_batteries.get_battery_details(db, battery_id)
    return {"status": "success", "data": await authors_for(db, current_user, data)}


@router.get("/batteries/{battery_id}/norms")
async def get_battery_norms(
    battery_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.VIEW_ALL_LOGS)),
):
    """«КЯ-18»: today's norm per task with the date it runs from, and every row, newest first.

    The sibling card read's gate (`/details`): whoever may open the card may
    read what its norms were. A card that does not exist is a 404, never an
    empty history.
    """
    await director_batteries.load_card(db, battery_id)
    data = await battery_norms.card_norms(db, battery_id)
    return {"status": "success", "data": await authors_for(db, current_user, data)}


@router.get("/weight-units")
async def list_weight_units(
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.VIEW_ALL_LOGS)),
):
    # The same right the catalogue itself asks for: this list is read inside the
    # battery card, and whoever may see the card may see the units on it.
    data = await director_batteries.list_weight_units(db)
    return {"status": "success", "data": data}


@router.post("/weight-units")
async def create_weight_unit(
    payload: WeightUnitPayload,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.MANAGE_SYSTEM)),
):
    # MANAGE_SYSTEM, like editing a battery card: adding a unit is editing the
    # vocabulary the stickers print in.
    data = await director_batteries.create_weight_unit(db, payload.code, current_user)
    return {"status": "success", "data": data}


@router.post("/batteries")
async def create_battery(
    payload: BatteryConfigPayload,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.MANAGE_SYSTEM)),
):
    data = await director_batteries.create_battery_config(db, payload, current_user)
    return {"status": "success", "data": data}


@router.put("/batteries/{battery_id}")
async def update_battery(
    battery_id: int,
    payload: BatteryConfigPayload,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.MANAGE_SYSTEM)),
):
    """Save the card. The article is not editable here and the service says so.

    Exactly the contract it had before «Ж-1»: the whole card, nothing optional
    meaning «unchanged», and `{"status": "success"}` back. A name that differs
    from the stored one is refused with `code="article_immutable"` and the two
    ways out named — «Перейменувати» for a typo, «Нова ревізія» for a variant.
    """
    await director_batteries.update_battery_config(db, battery_id, payload, current_user)
    return {"status": "success"}


@router.put("/batteries/{battery_id}/components")
async def replace_battery_components(
    battery_id: int,
    payload: BatteryComponentsPayload,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.MANAGE_SYSTEM)),
):
    """Rewrite this card's bill of material from the list the editor sent.

    Its own resource rather than a field on the card's PUT (A1): the card
    payload has one meaning for an omitted value, and the only way to keep that
    true while «a line left out is a line deleted» is also true was to give the
    list a door of its own. The panel PUTs this only when the components section
    was opened and is dirty, and keeps the modal open on a refusal.

    No `response_model` — the answer carries `quantity_per_unit`, a Decimal.
    """
    data = await director_batteries.replace_components(
        db, battery_id, payload.components, current_user
    )
    return {"status": "success", "data": data}


@router.put("/batteries/{battery_id}/bonuses")
async def replace_battery_bonuses(
    battery_id: int,
    payload: BatteryBonusesPayload,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.MANAGE_SYSTEM)),
):
    """Rewrite what each post earns per unit above the norm on this battery.

    Full replacement, the same contract as the components beside it. The
    service also asks for `manage_pay_rates` («БХ-2c»): a bonus is a pay rule.
    **Nothing computes with these rows yet**: the payroll that reads them is
    «З-7», and the panel has no editor for them yet.
    """
    data = await director_batteries.replace_bonuses(db, battery_id, payload.bonuses, current_user)
    return {"status": "success", "data": data}


@router.post("/batteries/{battery_id}/rename")
async def rename_battery(
    battery_id: int,
    payload: BatteryRenamePayload,
    db: AsyncSession = Depends(get_db),
    # MANAGE_SYSTEM today, and the plan's own routes table says so. The owner's
    # second-round decision of 05.09.2026 gives this route a narrower right of
    # its own instead — `manage_battery_articles`, because a free-text article
    # is a join key for every report and the right to type one is therefore
    # narrower than the right to edit a card — seeded from the `manage_system`
    # holders. That enum member does not exist in `core/permissions.py` yet, and
    # the set it would be seeded to is exactly the set this guard admits today,
    # so the door is in the right place and only its name is still to come.
    current_user: Worker = Depends(RequirePermission(Permission.MANAGE_SYSTEM)),
):
    """Correct a typo in an article, and say out loud what that costs.

    The article is immutable inside the card, so this is the one door out of
    that rule. **`work_logs` is not touched**: output already recorded stays
    under the old name, because it is what the foreman submitted and what
    payroll was computed from. What moves is the card's name with its five
    parts, and the bill of material, which describes the next one built.

    `confirm_name` — the current article, retyped — is demanded only when there
    is output to lose (A12). The service counts the shifts and decides, because
    it is the same count the dialog quoted to the director.
    """
    data = await director_batteries.rename_battery_config(
        db, battery_id, payload.new_name, payload.confirm_name, current_user
    )
    return {"status": "success", "data": data}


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
    data = await director_batteries.delete_battery_config(db, battery_id, current_user)
    return {"status": "success", "data": data}


# The ceiling on an uploaded workbook. An .xlsx of two thousand catalogue rows
# is under a megabyte; ten leaves room for a book somebody has pasted a logo
# and a decade of formatting into, and stops a 200 MB export from being read.
MAX_WORKBOOK_BYTES = 10 * 1024 * 1024


def _validate_merged_card(values: dict) -> None:
    """A whole battery card, judged by the payload the editing modal posts.

    Handed to the importer so that one model decides what a card may hold. The
    alternative — a second copy of those rules inside `battery_import` — is the
    shape in which a weight without a unit passes the importer, fails
    `ck_battery_configs_weight_unit` at COMMIT, and takes down every other row
    in the file with a sentence about a constraint.

    The first message is the one raised. A row that is wrong in two ways is
    still one row to fix, and pydantic orders its errors by field, so the
    sentence a person reads is about the first field the card declares.
    """
    try:
        BatteryConfigPayload(**values)
    except PayloadInvalid as refused:
        first = refused.errors()[0]
        message = str(first.get("msg", ""))
        # pydantic prefixes what a validator raised with «Value error, ». The
        # sentence behind it is the Ukrainian one written for the modal, and
        # that is what has to reach the import report.
        raise ValueError(message.removeprefix("Value error, ")) from refused


@router.post(
    "/batteries/import",
    dependencies=[Depends(RateLimit("battery_import", limit=30, window=600))],
)
async def import_batteries(
    dry_run: bool = Query(default=True),
    file: UploadFile = File(...),
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.MANAGE_SYSTEM)),
):
    """Read a catalogue workbook onto the battery cards («Ж-3»).

    Two calls with the same file: `dry_run=true` says what would happen and
    writes nothing, `dry_run=false` does it. The preview is not advisory — the
    panel will not offer «Застосувати» until it has one — because this route
    can create hundreds of cards in a transaction and «I did not know it would
    do that» is not a state the plant's catalogue should be reachable from.

    The apply plans the file again rather than replaying a report the browser
    sends back. Between the two calls somebody may have created one of these
    cards by hand, and a create replayed blindly against it is a unique
    violation that costs the other rows their import.

    Rate-limited at thirty per ten minutes: each call parses a workbook and
    reads every battery card, and that is not work a screen should be able to
    ask for in a loop. The size ceiling answers 413 before a byte is parsed —
    a fact about the request, not about the spreadsheet inside it.
    """
    raw = await file.read(MAX_WORKBOOK_BYTES + 1)
    if len(raw) > MAX_WORKBOOK_BYTES:
        raise HTTPException(
            status_code=413,
            detail="Файл більший за 10 МБ. Видаліть із книги зайві аркуші й картинки "
            "або розділіть її на кілька",
        )
    if not raw:
        raise HTTPException(status_code=422, detail="Файл порожній")

    # openpyxl parses XML and this is the slow half of the whole feature —
    # off the event loop, or one import stalls every other request on the
    # worker (invariant 21). A file-level refusal is a `ValidationError` and
    # travels to the 422 handler in main.py untouched; the row-level ones are
    # not exceptions at all, they are rows of the report below.
    sheet = await asyncio.to_thread(battery_import.read_sheet, raw)

    # «БХ-2c»: a file that writes a norm asks for the pay rules too; the
    # preview and the apply refuse it as a refused file (403, `REFUSED`).
    if dry_run:
        report = await battery_import.preview(db, sheet, current_user, _validate_merged_card)
    else:
        report = await battery_import.apply(
            db,
            sheet,
            filename=file.filename or "без назви",
            director=current_user,
            validate=_validate_merged_card,
        )
    return {"status": "success", "data": report}


# ==========================================
# THE DICTIONARIES AN ARTICLE IS BUILT FROM
# ==========================================
# The cells, their manufacturers and the kinds of part a warehouse material can
# be («Ж-1»). Two of the five fields of `PRO-6S3P-21700-EVE50E-01` are rows in
# these tables rather than characters somebody typed, which is the point: a cell
# code spelled two ways is two batteries in every report.


@router.get("/cells")
async def list_battery_cells(
    include_retired: bool = False,
    db: AsyncSession = Depends(get_db),
    # VIEW_ALL_LOGS, like the catalogue: this list is read inside the battery
    # card's cell picker as well as on the directory screen.
    current_user: Worker = Depends(RequirePermission(Permission.VIEW_ALL_LOGS)),
):
    """The cell directory. Retired cells only when the screen asks for them.

    The constructor's picker reads this same list, and a cell the plant stopped
    buying is a wrong article waiting in a dropdown — so it is left out by
    default. «Довідник елементів» asks for them explicitly, because retirement
    is reversible and the row has to be reachable to be reversed.
    """
    data = await director_cells.list_cells(db, include_retired=include_retired)
    return {"status": "success", "data": data}


@router.post("/cells", status_code=201)
async def create_battery_cell(
    payload: BatteryCellPayload,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.MANAGE_SYSTEM)),
):
    """Add a cell the constructor may build articles on."""
    data = await director_cells.create_cell(db, payload, current_user, payload.material_id)
    return {"status": "success", "data": data}


@router.put("/cells/{cell_id}")
async def update_battery_cell(
    cell_id: int,
    payload: BatteryCellPayload,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.MANAGE_SYSTEM)),
):
    """Edit a cell — everything except its code, which is part of every article.

    A changed code is refused rather than ignored — the service answers
    «Код елемента не змінюється: він є частиною артикулів». A director who typed
    a new code is trying to do something, and saving the rest of the form
    silently would leave them believing it worked.
    """
    material = (payload.material_id,) if "material_id" in payload.model_fields_set else None
    data = await director_cells.update_cell(db, cell_id, payload, current_user, material)
    return {"status": "success", "data": data}


@router.put("/cells/{cell_id}/active")
async def set_battery_cell_active(
    cell_id: int,
    payload: CellActivePayload,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.MANAGE_SYSTEM)),
):
    """Take a cell out of the constructor, or put it back.

    Nothing that already exists moves: cards built on this cell keep their
    article, keep printing and keep counting, because the code is inside their
    name. That is what makes retirement — and not deletion — the answer for a
    cell the plant has stopped buying.
    """
    data = await director_cells.set_cell_active(db, cell_id, payload.is_active, current_user)
    return {"status": "success", "data": data}


@router.delete("/cells/{cell_id}")
async def delete_battery_cell(
    cell_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.MANAGE_SYSTEM)),
):
    """Drop a cell out of the dictionary outright.

    For a code typed wrong on Monday and noticed on Tuesday, and for nothing
    else. A cell any card is built on is refused with a 409 naming the way out
    («виведіть його з ужитку»); `fk_battery_configs_cell` is RESTRICT and would
    refuse it anyway, so what the route adds is the sentence rather than the rule.
    """
    data = await director_cells.delete_cell(db, cell_id, current_user)
    return {"status": "success", "data": data}


@router.get("/cell-manufacturers")
async def list_cell_manufacturers(
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.VIEW_ALL_LOGS)),
):
    """Whose cells the plant buys — the list the cell form's dropdown holds."""
    data = await director_cells.list_cell_manufacturers(db)
    return {"status": "success", "data": data}


@router.post("/cell-manufacturers", status_code=201)
async def create_cell_manufacturer(
    payload: CellManufacturerPayload,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.MANAGE_SYSTEM)),
):
    """Add a maker from inside the cell form, without leaving it.

    Not behind a dictionary screen of its own, for the reason a weight unit is
    not: the moment somebody needs a maker is the moment they are typing a cell.
    A retired one typed again is revived rather than refused, like
    `create_weight_unit` — telling a director that a maker «already exists»
    while it is nowhere in the list they are looking at helps nobody.
    """
    data = await director_cells.create_cell_manufacturer(db, payload.name, current_user)
    return {"status": "success", "data": data}


@router.get("/material-kinds")
async def list_material_kinds(
    db: AsyncSession = Depends(get_db),
    # VIEW_WAREHOUSE and not VIEW_ALL_LOGS (A4): this is the same object class as
    # the materials it classifies, and it is read by the warehouse form as well
    # as by the battery card's components picker. A director without the
    # warehouse right does not see the components section at all.
    current_user: Worker = Depends(RequirePermission(Permission.VIEW_WAREHOUSE)),
):
    """The kinds a warehouse material can be, in the warehouse's own order."""
    data = await director_cells.list_material_kinds(db)
    return {"status": "success", "data": data}


@router.post("/material-kinds", status_code=201)
async def create_material_kind(
    payload: MaterialKindPayload,
    db: AsyncSession = Depends(get_db),
    # MANAGE_WAREHOUSE, the right that writes a material, rather than
    # MANAGE_SYSTEM (A4). Seven kinds ship with the migration and they are what
    # the plant's own preparation workbooks and its 3D model name between them;
    # the eighth arrives the day somebody fits a part nobody here has seen, and
    # this is the route that lets a storekeeper add it without a deploy.
    current_user: Worker = Depends(RequirePermission(Permission.MANAGE_WAREHOUSE)),
):
    data = await director_cells.create_material_kind(db, payload.label_uk, current_user)
    return {"status": "success", "data": data}


# ==========================================
# ACTION LOG
# ==========================================


@router.get("/action-logs")
async def get_action_logs(
    limit: int = Query(500, ge=1, le=500),
    # «Ж-7»: inclusive Kyiv days, either end may be open. Without both the
    # answer is today's, byte for byte -- the overview's feed reads it so.
    date_from: str | None = Query(None),
    date_to: str | None = Query(None),
    db: AsyncSession = Depends(get_db),
    # VIEW_ACTION_LOGS — its own right since 24.09.2026 («Р-16») — and never
    # VIEW_ALL_LOGS (audit 26.08.2026, L-1). The journal carries role changes,
    # stealth reasons and — since 25.08.2026 — the old and new value of every
    # edited phone number and email in plain text. It never held a password
    # value: the «Паролі» lines say that a password was set, reset or refused,
    # never what it was (read across every writer by the «Ж-7» review, 23.10.2026).
    # VIEW_ALL_LOGS is held by «Бригадир» and by the HR manager, so on that key
    # the plant's security journal would be readable by every foreman. Until
    # 24.09.2026 the gate was MANAGE_SYSTEM; the split lets the group leader
    # read the journal without the settings, and every former holder was
    # seeded the new right (`a7d2e9c4b163`), so nobody lost it.
    #
    # This is the gate the screens assume: «Журнал» is a view_action_logs
    # section in the panel's nav, and the two other readers — the overview's
    # «Останні зміни» and a person's «Журнал» tab — hide themselves on the
    # same right. An elite foreman keeps the panel and never gets the journal,
    # which is exactly what ACCESS_CONTROL_PANEL's own docstring promises.
    current_user: Worker = Depends(RequirePermission(Permission.VIEW_ACTION_LOGS)),
):
    """The plant's action journal — management only.

    With a period the answer also says how many lines the period holds
    (`total`) and when the journal's first line was written (`first_at`).
    """
    first, last = director_journal.parse_day(date_from), director_journal.parse_day(date_to)
    # «И-5b»: the «Доступи» lines only for MANAGE_ACCESSES (`visible_to`).
    if first is None and last is None:
        data = await director_service.get_action_logs(db, limit, reader=current_user)
        return {"status": "success", "data": data}
    director_journal.check_period(first, last)
    page = await director_journal.get_action_logs_for_period(
        db, first, last, limit, reader=current_user
    )
    return {"status": "success", **page}


# The workbook is a GET, and the view-as mode lets every GET through as the
# viewed person: its journal line would then name that person as the one who
# carried the journal home. Refused exactly as `download_backup` refuses, in
# the same words shaped for this button.
JOURNAL_VIEW_AS_REFUSAL = (
    "Журнал не вивантажують у режимі перегляду очима іншого. "
    "Вийдіть із режиму і натисніть «Excel за період» ще раз."
)
JOURNAL_PERIOD_REQUIRED = "Оберіть період: дату «від» і дату «до»."


@router.get("/action-logs/export.xlsx")
async def export_action_logs(
    request: Request,
    date_from: str | None = Query(None),
    date_to: str | None = Query(None),
    db: AsyncSession = Depends(get_db),
    # The journal's own door (decision 2): whoever may read it may take the
    # period with them; contact values and stealth reasons leave the file
    # (`journal_export.MASKED_ACTIONS`), the fact of each change stays.
    current_user: Worker = Depends(RequirePermission(Permission.VIEW_ACTION_LOGS)),
):
    """«Excel за період» on «Журнал» («Ж-7»): the period's lines, newest first.

    Both days are required -- a file is for a period. Counted first and refused
    with 413 past `MAX_EXPORT_ROWS`; every download leaves a line of its own,
    so the route refuses under view-as before it counts anything.
    """
    if viewing_as_of(request) is not None:
        raise HTTPException(status_code=403, detail=JOURNAL_VIEW_AS_REFUSAL)
    first, last = director_journal.parse_day(date_from), director_journal.parse_day(date_to)
    if first is None or last is None:
        raise ValidationError(JOURNAL_PERIOD_REQUIRED)
    director_journal.check_period(first, last)
    output, name = await journal_export.workbook(db, first, last, current_user)
    return StreamingResponse(output, media_type=_XLSX_MIME, headers=content_disposition(name))


class PayDaysRequest(BaseModel):
    """The days a person is being paid for.

    No amounts and, since «Щ», no rates: every day is priced on the server at
    the rate in force that day, because a screen that names its own price is a
    screen that can be made to name any price. The one exception is
    `rate_override` (the owner's answer (B), 16.10.2026): one typed amount for
    the whole selection, frozen «вручну» and journaled with what the list
    would have paid.
    """

    # A month at a time is the realistic shape; the cap is a guard against a
    # request that would price a decade in one transaction, not a business rule.
    work_dates: list[date] = Field(min_length=1, max_length=400)
    # Decimal, not float: it multiplies into money (invariant 5's reason, from
    # the other side). The ceiling is a typo guard, as on the rates list.
    # Checked by the validator below rather than by Field constraints, so a
    # refusal reads as one Ukrainian sentence naming the field instead of
    # Pydantic's English «Decimal input should have no more than 2 decimal places».
    rate_override: Decimal | None = Field(default=None, allow_inf_nan=False)
    comment: str | None = Field(default=None, max_length=500)

    @field_validator("rate_override")
    @classmethod
    def _override_is_money(cls, value: Decimal | None) -> Decimal | None:
        if value is None:
            return None
        exponent = value.normalize().as_tuple().exponent
        if value <= 0 or value > 100_000 or (isinstance(exponent, int) and exponent < -2):
            raise ValueError(
                "Інша сума для цих днів - число більше за нуль і не більше 100 000, "
                "не більше двох знаків після коми; або залиште поле порожнім"
            )
        return value


@router.get("/payments")
async def payments_month(
    month: date | None = Query(
        default=None, description="Any day of the month to show; the 1st is the convention"
    ),
    start: date | None = Query(default=None, description="First day of a period, with `end`"),
    end: date | None = Query(default=None, description="Last day of a period, with `start`"),
    db: AsyncSession = Depends(get_db),
    # EXPORT_SALARY throughout this block, on the owner's instruction of
    # 27.08.2026: this IS salary information, and it is the right he already
    # hands out in «Системні ролі» without a deploy.
    current_user: Worker = Depends(RequirePermission(Permission.EXPORT_SALARY)),
):
    """People down the side, the period's days across, and what is still owed.

    A month by `?month=`, or any stretch up to `payments.MAX_PERIOD_DAYS` by
    `?start=&end=` («Р-21»). Both shapes answer from the same function.
    """
    if start is not None or end is not None:
        if start is None or end is None:
            raise HTTPException(
                status_code=422,
                detail="Період задають двома датами - «від» і «до».",
            )
        grid = await payments.period_grid(db, start, end)
        return {"status": "success", "data": await authors_for(db, current_user, grid)}
    if month is None:
        raise HTTPException(status_code=422, detail="Оберіть місяць або період.")
    grid = await payments.month_grid(db, month)
    return {"status": "success", "data": await authors_for(db, current_user, grid)}


class PayoutSettingsRequest(BaseModel):
    """«Виплати ведуться з» («БХ-5»): the date the debt is counted from; null clears it.

    Its own request, not a field of `PremiumSettingsRequest`: a cached client
    that does not know the field must not be able to clear it, and payouts are
    not premiums.
    """

    payouts_from: date | None


@router.put("/payments/settings")
async def payments_settings_save(
    payload: PayoutSettingsRequest,
    db: AsyncSession = Depends(get_db),
    # «БХ-2a»: the date the debt is counted from is a rule of how the plant pays,
    # not a payment -- MANAGE_PAY_RATES, which «Бухгалтер» does not hold.
    current_user: Worker = Depends(RequirePermission(Permission.MANAGE_PAY_RATES)),
):
    """Journaled «було → стало»; a future date is allowed, null switches the debt off."""
    data = await payments.set_payouts_from(db, payload.payouts_from, current_user)
    return {"status": "success", "data": data}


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
    data = await authors_for(
        db,
        current_user,
        await payments.worker_payments(db, worker_id, month, shipped_facts=True),
    )
    # «M2-21a»: the panel draws no control the routes below would refuse.
    data["worker"]["own_hours_locked"] = own_hours_locked(current_user, worker_id)
    # «Р-27y»: whether a shipped day's window offers the reason and the press,
    # or says who may change it. A read of the reader's right; the write's gate
    # (`exported_day.pass_exported_day`) is unchanged.
    data["may_correct_exported"] = exported_day.may_correct(current_user)
    return {"status": "success", "data": data}


# «БХ-2a» review: a typed amount re-prices the days and freezes that price on
# the receipt «вручну» -- a rate change, so it is the rules' right, not the
# payer's. Paying at the list's rates stays on export_salary.
RATE_OVERRIDE_REFUSAL = (
    "Іншу суму для цих днів задає лише той, хто має право «Ставки та правила оплати». "
    "Оплатіть дні за ставками списку або попросіть директора чи керівника зміни."
)


@router.post("/payments/worker/{worker_id}")
async def pay_worker_days(
    worker_id: int,
    payload: PayDaysRequest,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.EXPORT_SALARY)),
):
    """Records a payment against the days named."""
    if payload.rate_override is not None and Permission.MANAGE_PAY_RATES not in (
        permissions_for(current_user)
    ):
        raise HTTPException(status_code=403, detail=RATE_OVERRIDE_REFUSAL)
    data = await payments.pay_days(
        db,
        worker_id,
        payload.work_dates,
        current_user,
        payload.comment,
        rate_override=payload.rate_override,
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


class PremiumSettingsRequest(BaseModel):
    """The premium's three numbers («ПР-1»): the coefficient, «Премія від», «Премія діє з».

    Decimal for the coefficient (it multiplies into money); the range and the
    two decimals are checked in `premium.set_settings`, so a refusal reads as
    the Ukrainian sentence the schema's CHECK would also give.
    """

    coefficient: Decimal = Field(allow_inf_nan=False)
    threshold: int
    premium_from: date | None = None


class PremiumPayRequest(BaseModel):
    """«Виплатити премію»: the period's end and the amount the page showed.

    No price: the premium is recomputed on the server. `expected_amount`
    refuses a figure that moved since the page was drawn.
    """

    date_to: date
    expected_amount: Decimal | None = Field(default=None, allow_inf_nan=False)
    note: str | None = Field(default=None, max_length=500)


class PremiumVoidRequest(BaseModel):
    reason: str = Field(max_length=200)


@router.get("/premiums")
async def premiums_people(
    end: date | None = Query(default=None, description="The periods' last day; yesterday if empty"),
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.EXPORT_SALARY)),
):
    """«Оплати → Премії»: everybody's open period, and the settings."""
    data = await authors_for(db, current_user, await premium.people(db, end))
    return {"status": "success", "data": data}


@router.get("/premiums/settings")
async def premiums_settings(
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.EXPORT_SALARY)),
):
    return {"status": "success", "data": await premium.get_settings(db)}


@router.put("/premiums/settings")
async def premiums_settings_save(
    payload: PremiumSettingsRequest,
    db: AsyncSession = Depends(get_db),
    # «БХ-2a»: «Премія від», the coefficient and «Премія діє з» are the rules,
    # MANAGE_PAY_RATES; paying a premium and voiding it stay on EXPORT_SALARY.
    current_user: Worker = Depends(RequirePermission(Permission.MANAGE_PAY_RATES)),
):
    """Journaled «було → стало»; setting «Премія діє з» is what switches the premium on."""
    data = await premium.set_settings(
        db, payload.coefficient, payload.threshold, payload.premium_from, current_user
    )
    return {"status": "success", "data": data}


@router.get("/premiums/worker/{worker_id}")
async def premiums_worker(
    worker_id: int,
    end: date | None = Query(default=None, description="The period's last day; yesterday if empty"),
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.EXPORT_SALARY)),
):
    """One person's open period day by day, what it pays, and their receipts."""
    data = await authors_for(db, current_user, await premium.person(db, worker_id, end))
    data["worker"]["own_hours_locked"] = own_hours_locked(current_user, worker_id)
    return {"status": "success", "data": data}


@router.post("/premiums/worker/{worker_id}")
async def premiums_pay(
    worker_id: int,
    payload: PremiumPayRequest,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.EXPORT_SALARY)),
):
    """Pays the open period through `date_to`, as the preview computes it."""
    data = await premium.pay(
        db,
        worker_id,
        payload.date_to,
        current_user,
        expected_amount=payload.expected_amount,
        note=payload.note,
    )
    return {"status": "success", "data": data}


@router.post("/premiums/payout/{payout_id}/void")
async def premiums_void(
    payout_id: int,
    payload: PremiumVoidRequest,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.EXPORT_SALARY)),
):
    """Annuls the person's latest receipt with its reason; its days return to the period."""
    data = await premium.void(db, payout_id, payload.reason, current_user)
    return {"status": "success", "data": await authors_for(db, current_user, data)}


@router.get("/premiums/receipts")
async def premiums_receipts(
    start_date: date = Query(description="First day, by the day the premium was paid"),
    end_date: date = Query(description="Last day, at most 92 days after the first"),
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.EXPORT_SALARY)),
):
    data = await authors_for(db, current_user, await premium.receipts(db, start_date, end_date))
    return {"status": "success", "data": data}


class WorkerRequestVerdict(BaseModel):
    action: Literal["resolve", "decline"]
    comment: str | None = Field(default=None, max_length=500)


class WorkerRequestHandover(BaseModel):
    to: Literal["pay", "other", "bug"]


# «ЗК-1» D4: three rights, each a part of the worklist. The gate admits any of
# them; which rows a reader sees is decided per kind in SQL from what they hold.
_REQUEST_READERS = RequireAnyPermission(
    Permission.EXPORT_SALARY,
    Permission.ANSWER_STAFF_REQUESTS,
    Permission.ANSWER_BUG_REPORTS,
)


def _request_kinds(user: Worker) -> tuple[str, ...]:
    return worker_requests.kinds_for(set(permissions_for(user)))


@router.get("/worker-requests")
async def list_worker_requests(
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(_REQUEST_READERS),
):
    """The workers' asks of the reader's own part: everything open, the oldest
    ask on top, and a short answered tail. `kinds` names the parts this reader
    holds, so the panel draws only their tabs."""
    kinds = _request_kinds(current_user)
    data = await worker_requests.list_requests(db, current_user, kinds)
    return {"status": "success", "data": {**data, "kinds": list(kinds)}}


@router.post("/worker-requests/{request_id}/seen")
async def see_worker_request(
    request_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(_REQUEST_READERS),
):
    """D8: the reader opened the row — the author's list now says «Прочитано»."""
    data = await worker_requests.mark_seen(
        db, request_id, actor=current_user, kinds=_request_kinds(current_user)
    )
    await manager.notify_dashboard("worker_requests")
    return {"status": "success", "request": data}


@router.post("/worker-requests/{request_id}/handover")
async def hand_over_worker_request(
    request_id: int,
    payload: WorkerRequestHandover,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(_REQUEST_READERS),
):
    """D4: give a written ask to another part — a pay question filed as a bug."""
    data = await worker_requests.hand_over(
        db,
        request_id,
        to=payload.to,
        actor=current_user,
        kinds=_request_kinds(current_user),
    )
    await manager.notify_dashboard("worker_requests")
    return {"status": "success", "request": data}


@router.get("/worker-requests/files/{file_id}")
async def worker_request_file(
    file_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(_REQUEST_READERS),
):
    """D7: a file of a row the reader's part covers — any other answers 404."""
    row = await request_files.office_file(db, file_id, _request_kinds(current_user))
    return request_files.file_response(row)


@router.put("/worker-requests/{request_id}")
async def answer_worker_request(
    request_id: int,
    payload: WorkerRequestVerdict,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(_REQUEST_READERS),
):
    """Answer one ask: done, or no with the reason in words.

    Answering moves no money — a payout still happens in this same tab, a
    disputed day is corrected in the dossier. The verdict lands in both
    journals and, when the bot knows the person, on their Telegram. A row
    outside the reader's part answers 404.
    """
    data = await worker_requests.resolve_request(
        db,
        request_id,
        action=payload.action,
        comment=payload.comment,
        actor=current_user,
        kinds=_request_kinds(current_user),
    )
    # Other open management panels learn now. The phone does NOT: a dashboard
    # subscription needs VIEW_ALL_LOGS, so a worker's socket is never in that
    # set. The person hears the verdict on Telegram when the bot knows them
    # (`_tell_the_worker`), and the cabinet catches up on its next refetch —
    # the query refetches when the phone regains focus.
    await manager.notify_dashboard("worker_requests")
    return {"status": "success", "request": data}
