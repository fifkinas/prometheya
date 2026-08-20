# api/routers/print.py

from typing import Literal

from fastapi import APIRouter, Depends, Response
from pydantic import BaseModel, Field, field_validator, model_validator
from sqlalchemy.ext.asyncio import AsyncSession

from core.ratelimit import RateLimit
from core.security import Permission, RequirePermission
from database.config import get_db
from database.models import Worker
from services import printer_service

router = APIRouter(prefix="/api/v1/print", tags=["print"])


class PrintRequest(BaseModel):
    role: str
    amount: int = Field(gt=0, le=1000)
    start_from: int = Field(default=1, gt=0)
    target_worker_code: str | None = None

    @field_validator("target_worker_code")
    @classmethod
    def clean_target_code(cls, v):
        if v is not None:
            v = v.strip()
            return v if v else None
        return v


class BatteryPrintRequest(BaseModel):
    # Both values are interpolated straight into the EZPL command stream sent
    # to the Godex printer (services/printer_service.py). EZPL is a line
    # protocol, so a newline in either field starts a new command — a free
    # hand over printer configuration, up to and including a reset. The
    # restriction is a pattern rather than an escape: battery names and dates
    # have never needed anything outside it.
    battery_type: str = Field(min_length=1, max_length=40, pattern=r"^[A-Za-z0-9 ._-]+$")
    date_str: str = Field(min_length=1, max_length=20, pattern=r"^[A-Za-z0-9 ./-]+$")
    amount: int = Field(gt=0, le=1000)


class TraineePrintRequest(BaseModel):
    # A whole number rather than a string, for the reason BatteryPrintRequest is
    # pattern-restricted: the value is interpolated into the EZPL stream, EZPL is
    # a line protocol, and a newline inside a field starts a new command to the
    # printer. An int cannot carry one. The ceiling is 999 because the label
    # prints three digits, the same width as a worker's code.
    trainee_number: int = Field(gt=0, le=999)
    amount: int = Field(gt=0, le=1000)
    start_from: int = Field(default=1, gt=0)


# A date typed by hand is the one free-text field the big labels carry, and it
# reaches a bitmap rather than a command stream — but the schema forbids these
# two characters in a label line for a reason, and the same rule applies to a
# value that arrives by a different door.
NO_NEWLINES = r"^[^\r\n]*$"


# --- The two big labels ---
# Neither carries any text of its own. Everything printed comes from the battery
# card, read by id, which is why there is no pattern to guard here the way
# BatteryPrintRequest guards its strings: the schema already forbids a newline
# in a label line, and the renderer turns the whole thing into a bitmap before
# it ever reaches the protocol (services/label_render.py).


class SpecPrintRequest(BaseModel):
    battery_id: int = Field(gt=0)
    amount: int = Field(gt=0, le=1000)
    # 1-based positions of the card's lines to include in THIS run. Omitted
    # means every line that has a value. Printing one batch without «Елементи»
    # must not clear the value somebody typed on the card.
    include_positions: list[int] | None = Field(default=None, max_length=20)


class BoxPrintRequest(BaseModel):
    battery_id: int = Field(gt=0)
    # The card's number is a default, not a rule: a run may be packed differently.
    units_per_box: int = Field(gt=0, le=10000)
    # Exactly one of the two. `total_units` is the mode that does the arithmetic
    # — 100 at 9 to a box is eleven «Кількість: 9» and one «Кількість: 1» —
    # and `boxes` is the plain «print me N identical ones».
    total_units: int | None = Field(default=None, gt=0, le=100000)
    boxes: int | None = Field(default=None, gt=0, le=1000)
    date_str: str = Field(default="", max_length=20, pattern=NO_NEWLINES)

    @model_validator(mode="after")
    def one_mode_only(self):
        if (self.total_units is None) == (self.boxes is None):
            raise ValueError("Вкажіть або загальну кількість батарей, або кількість коробок")
        return self


class LabelPreviewRequest(BaseModel):
    kind: Literal["battery_spec", "box"]
    battery_id: int = Field(gt=0)
    include_positions: list[int] | None = Field(default=None, max_length=20)
    units_per_box: int | None = Field(default=None, gt=0, le=10000)
    date_str: str = Field(default="", max_length=20, pattern=NO_NEWLINES)


@router.post("/mobile")
async def create_mobile_print_job(
    request: PrintRequest,
    # get_db returns an AsyncSession -- the Session annotation here was simply misleading.
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.PRINT_LABELS)),
):
    target_name = await printer_service.submit_mobile_print_job(db, request, current_user)
    return {"status": "success", "message": f"Відправлено на принтер для {target_name}!"}


@router.post("/battery")
async def create_battery_print_job(
    request: BatteryPrintRequest,
    current_user: Worker = Depends(RequirePermission(Permission.PRINT_LABELS)),
):
    # This route used to be open: anyone on the plant network could send a queue of
    # up to 1000 labels to the physical printer.
    await printer_service.submit_battery_print_job(request)
    return {"status": "success", "message": f"Черга батарей {request.battery_type} запущена!"}


@router.post("/trainee")
async def create_trainee_print_job(
    request: TraineePrintRequest,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.PRINT_TRAINEE_LABELS)),
):
    # Not PRINT_LABELS: every worker holds that one, to print their own labels.
    # A trainee's number belongs to nobody and is typed by hand, so who may
    # invent one is a right the director hands out in «Системні ролі».
    code = await printer_service.submit_trainee_print_job(db, request, current_user)
    return {"status": "success", "message": f"Відправлено на принтер для стажера {code}!"}


# Both counters are shared by the whole plant: through the router's NAT hairpin
# every screen inside the building arrives from one address. So the limits are
# generous -- these routes already sit behind PRINT_LABELS, and a limit tight
# enough to stop an attacker would stop a shift instead. The preview gets its
# own, higher one because it draws on every keystroke and prints nothing.
_print_rate = Depends(RateLimit("label_print", limit=200, window=600))
_preview_rate = Depends(RateLimit("label_preview", limit=1200, window=600))


@router.post("/battery-spec", dependencies=[_print_rate])
async def create_battery_spec_print_job(
    request: SpecPrintRequest,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.PRINT_LABELS)),
):
    name = await printer_service.submit_battery_spec_print_job(db, request, current_user)
    return {"status": "success", "message": f"Черга наклейок «{name}» запущена!"}


@router.post("/box", dependencies=[_print_rate])
async def create_box_print_job(
    request: BoxPrintRequest,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.PRINT_LABELS)),
):
    # The breakdown comes back so the toast can repeat what was queued: eleven
    # boxes of nine and one of one is the thing somebody has to count against
    # the pallet, and it should not be shown only before the button is pressed.
    result = await printer_service.submit_box_print_job(db, request, current_user)
    return {
        "status": "success",
        "message": f"Черга коробкових наклейок «{result['name']}» — {result['labels']} шт.",
        **result,
    }


@router.post("/preview", dependencies=[_preview_rate])
async def preview_label(
    request: LabelPreviewRequest,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.PRINT_LABELS)),
):
    """The label as a PNG. Prints nothing, queues nothing, touches no printer."""
    png = await printer_service.render_label_preview(db, request)
    return Response(content=png, media_type="image/png")
