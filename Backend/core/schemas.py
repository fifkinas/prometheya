# core/schemas.py
from datetime import date
from decimal import Decimal
from enum import Enum
from typing import Literal

from pydantic import BaseModel, Field, model_validator

from core.defects import clean_reason, is_known_stage
from database.models import TaskType

# Every code that can appear in `workers.specialization`, translated. It is a
# post dictionary, not a role one: 'shift_supervisor' and 'director' are in it
# because people carry those codes as job titles. They were free-text values
# with no dictionary row for a long while, which is what this map was for;
# b6e4d9a2c751 gave both a real row, so `spec_label` normally answers first and
# these two lines are what a fresh process reads before its first refresh.
# Removing them would print raw English in a roster or a sheet in that window.
ROLE_TRANSLATIONS = {
    "solderer": "Паяльник",
    "welder": "Зварник",
    "handyman": "Різноробочий",
    "packer": "Пакувальник",
    "preparator": "Препаратор",
    "feeder": "Фідер",
    "assembler": "Оператор позиції комплектування",
    "trainee": "Стажер",
    "connector_solderer": "Паяльник конекторів",
    "storekeeper": "Комірник",
    "student": "Студент",
    "senior_solderer": "Старший паяльник",
    "senior_welder": "Старший зварник",
    "group_leader": "Груп лідер",
    "industrial_engineer": "Індастріал інженер",
    "product_engineer": "Продукт інженер",
    "programmer": "Програміст",
    "shift_supervisor": "Керівник зміни",
    # The POST, seeded by «c7e3a1d9b620» (14.09.2026) so the dictionary stops
    # calling the head of HR a group leader. Lowercase «м» against the bundle
    # «HR-Менеджер» below on purpose: one is the job, the other the set of
    # rights, and they are read on different screens.
    "hr_manager": "HR-менеджер",
    "director": "Директор",
    "worker": "Різноробочий",
    "sub_admin": "Бригадир",
    # «Керівник» until «Ж-1b» renamed the bundle (05.09.2026). Kept in step with
    # `role_registry.BUILTIN_ROLES` on purpose: the two maps answer the same
    # question for the same person from two columns, and a card that read
    # «Директор» beside «Керівник» would look like two different jobs.
    "super_admin": "Директор",
    "hr": "HR-Менеджер",
}


def post_label(code: str | None) -> str:
    """The post as a person reads it. The only place that decides this.

    Since f3b8d2c6a917 every dictionary code is an English slug and the
    Ukrainian lives in `specializations.label_uk`, cached in
    `core.spec_registry`. That cache answers first; `ROLE_TRANSLATIONS` stays
    as the shipped fallback for the seeded codes (a fresh process before its
    first refresh, and the handful of job titles that live on
    `workers.specialization` without a dictionary row). The bare code is the
    last resort and the honest one for orphan free-text values.

    It exists because label and code were once assumed to be one thing: «Д1»
    filled `roles.label_uk` — a column whose whole contract is «what a person
    reads» — with the raw code, and seventeen post bundles went to production
    labelled `solderer`, `handyman`, `trainee`. Anything naming a post goes
    through here rather than reasoning about the dictionary again.
    """
    from core.spec_registry import spec_label

    if not code:
        return ""
    live = spec_label(code)
    if live is not None:
        return live
    return ROLE_TRANSLATIONS.get(code, code)


# Whether the plant carries somebody on the books. The column
# (`workers.employment_kind`) allows these three and NULL, and the CHECK
# `ck_workers_employment_kind` says the same thing in the schema — this Literal
# is what stops a bad value ever reaching it, so the constraint is the floor
# and not the error message people see.
#
# «Стажер» (D2) is PAPER status, not the trainee posts: «Стажер паяльщик» is a
# dictionary row (`specializations.is_trainee`) that decides what the person
# does and what they graduate into, while this value records how the office
# carries them meanwhile. The two axes are independent and routinely disagree —
# somebody can solder unsupervised and still be a paper trainee for a week.
EmploymentKind = Literal["official", "unofficial", "trainee"]

# For the panel and for the journal. Absent is «не вказано», which is a real
# answer and reads as one — «—» rather than an empty cell, so a card that was
# never filled in is distinguishable from one still loading.
EMPLOYMENT_KIND_LABELS: dict[str, str] = {
    "official": "Офіційно",
    "unofficial": "Неофіційно",
    "trainee": "Стажер",
}


class WorkerRole(str, Enum):
    WELDER = "welder"
    SOLDERER = "solderer"


class PrintRequest(BaseModel):
    worker_id: str
    role: WorkerRole
    amount: int = Field(default=1, gt=0, le=1000)
    start_from: int = Field(default=1, gt=0)
    # Issued by the tablet's QR unlock (ws_manager.issue_print_grant). Optional
    # in the schema so a missing token fails as "session lost" rather than a
    # generic validation error the kiosk cannot explain to the worker.
    print_token: str | None = None


class AttendanceUpdate(BaseModel):
    is_present: bool
    hours: int = Field(default=0, ge=0, le=24)
    minutes: int = Field(default=0, ge=0, le=59)
    absence_reason: str | None = Field(default=None, max_length=200)
    # None (field absent) = leave the stored note alone; "" = clear it.
    # A mark toggle therefore never eats a comment written earlier.
    comment: str | None = Field(default=None, max_length=500)


class AttendanceItem(AttendanceUpdate):
    worker_id: int


class WorkLogCreate(BaseModel):
    worker_id: int
    battery_name: str = Field(default="Невідомо", max_length=100)
    order_id: int | None = None
    # Validated with an enum at the boundary: an unknown phase now yields 422 rather
    # than an unhandled ValueError -> 500 inside the router.
    task_type: TaskType
    amount: int = Field(gt=0)
    time_period: str = "MORNING"
    is_defect: bool = False
    # Both optional (owner decision, 18.08.2026) -- the amount is the only thing
    # a foreman must supply to record scrap.
    defect_reason: str | None = Field(default=None, max_length=64)
    defect_stage: str | None = Field(default=None, max_length=32)

    @model_validator(mode="after")
    def _details_belong_to_defects(self) -> "WorkLogCreate":
        """Refuse at the edge what ck_work_logs_defect_fields refuses in the schema.

        The database is the backstop and stays the backstop; this is here so the
        answer is a 422 naming the field rather than a 409 naming a constraint,
        and so the offline replay -- which posts the same payloads hours later --
        fails on the tablet that built it instead of at midnight.
        """
        self.defect_reason = clean_reason(self.defect_reason)
        self.defect_stage = clean_reason(self.defect_stage)
        if not self.is_defect and (self.defect_reason or self.defect_stage):
            raise ValueError("Причину і етап вказують лише для браку")
        if self.defect_stage and not is_known_stage(self.defect_stage):
            raise ValueError("Невідомий етап виявлення браку")
        return self


class WorkLogItem(WorkLogCreate):
    pass


class SyncShiftRequest(BaseModel):
    shift_date: date
    foreman_code: str
    # Bounded for the same reason the roster is: a few hundred rows is the
    # whole plant, and an unbounded list is a free memory-and-database bill on
    # an endpoint every foreman can call. (The date window is enforced in
    # process_offline_sync, where «today» is Kyiv's today.)
    attendances: list[AttendanceItem] = Field(max_length=500)
    work_logs: list[WorkLogItem] = Field(max_length=2000)


# Warehouse quantities are Decimal all the way in, not float.
#
# Pydantic parses a JSON number into Decimal through its text form, so 0.1 on the
# wire is Decimal("0.1") here and stays exact through the ledger. Responses are
# unaffected: FastAPI's encoder writes a Decimal back out as a JSON number, so
# the frontend contract does not change. (A `response_model` carrying a Decimal
# field would serialise it as a *string* -- none of the warehouse routes declare
# one, and none should start.)
#
# allow_inf_nan=False on EVERY one of them. Decimal("NaN") passes `ge=0` and
# `gt=0` silently -- every comparison against NaN is False, so the guard does
# not fire -- and Postgres sorts NaN ABOVE every finite value, so the stock
# balance check in the WHERE clause and ck_materials_stock_non_negative both
# pass too. One such transaction leaves the material's stock permanently NaN,
# and no later arithmetic can bring it back.
class MaterialCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    unit: str = Field(min_length=1, max_length=20)
    # What kind of part this is — a `material_kinds.code`, not the Ukrainian
    # label beside it («Ж-1»). The battery card's components picker groups one
    # flat run of names into `<optgroup>`s by this column, which is the whole
    # reason the dictionary exists.
    #
    # Optional, and None is a real answer meaning «вид не вказано» rather than a
    # field somebody forgot: every material the plant already holds predates the
    # dictionary, and there is deliberately no «інше» row for them to be swept
    # into. A code that is not in the dictionary is refused by `fk_materials_kind`
    # with its own sentence — the shape is checked here, the membership there,
    # because only the database can answer the second question without a race.
    kind: str | None = Field(default=None, max_length=40)
    initial_stock: Decimal = Field(default=Decimal(0), ge=0, allow_inf_nan=False)
    # Which shelf the opening stock lands on («Ж-4a»); None is the default
    # warehouse, which is what every client written before it means.
    warehouse_id: int | None = None


class MaterialTxCreate(BaseModel):
    material_id: int
    amount: Decimal = Field(allow_inf_nan=False)
    # Was a free string checked inside the service. As a Literal it is rejected
    # at the boundary with the field named, and the set cannot drift away from
    # the CHECK constraint on the column without this line changing too.
    #
    # Narrower than the column since «Ж-4a»: a person records a receipt, an
    # issue or a return. AUTO_SPEND is written by the scan and the book only,
    # and TRANSFER by `POST /director/transfer` as two legs — a client sending
    # either here is answered 422 at the boundary.
    tx_type: Literal["IN", "OUT", "RETURN"]
    comment: str | None = Field(default=None, max_length=500)
    # The modal on the plant still sends this for an issue; the service reads
    # it as the counterparty when `counterparty_id` is absent.
    target_foreman_id: int | None = None
    # Who took it (OUT) or brought it back (RETURN — required there).
    counterparty_id: int | None = None
    # None is the default warehouse («Ж-4a»).
    warehouse_id: int | None = None
    # «До замовлення» («У-6»): the order an arrival was brought for. Receipts
    # only -- the service refuses it on an issue.
    order_id: int | None = None


class ForemanMoveCreate(BaseModel):
    """«Взяв зі складу» / «Повернув на склад» from the foreman's phone («Ж-4b»).

    The type is the URL's and the sign the server's; the person is the
    session, so no person id travels here. The quantity's and the note's rules
    are `services.foreman_warehouse.checked`, so a refusal is one Ukrainian
    sentence in `detail` rather than a validator's list.
    """

    material_id: int
    quantity: Decimal = Field(allow_inf_nan=False)
    # None is the default warehouse, as on every other form («В-22»).
    warehouse_id: int | None = None
    note: str | None = None


class TransferCreate(BaseModel):
    """«Перемістити» («Ж-4a»): one material, two shelves, both legs or neither."""

    material_id: int
    from_warehouse_id: int
    to_warehouse_id: int
    amount: Decimal = Field(gt=0, allow_inf_nan=False)
    comment: str | None = Field(default=None, max_length=500)


def _clean_name(value: str | None) -> str | None:
    return None if value is None else value.strip()


class WarehouseCreate(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    keeper_worker_id: int | None = None

    @model_validator(mode="after")
    def _strip(self) -> "WarehouseCreate":
        self.name = _clean_name(self.name) or ""
        return self


class WarehouseUpdate(BaseModel):
    """Only the fields sent are changed (`model_fields_set`); there is no delete."""

    name: str | None = Field(default=None, min_length=1, max_length=60)
    keeper_worker_id: int | None = None
    is_active: bool | None = None
    is_default: bool | None = None

    @model_validator(mode="after")
    def _strip(self) -> "WarehouseUpdate":
        if self.name is not None:
            self.name = _clean_name(self.name)
        return self


class BatterySpecCreate(BaseModel):
    # The card, by id («Ж-4e»): a name is a string a rename changes, and a line
    # written under yesterday's spelling was a line no card could find.
    battery_id: int
    material_id: int
    # gt=0, not ge=0: a bill of materials line saying a battery consumes nothing
    # is a slip of the finger, and it silently stops that material being charged
    # against production at all.
    quantity_per_unit: Decimal = Field(gt=0, allow_inf_nan=False)
