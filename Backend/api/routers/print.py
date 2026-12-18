# api/routers/print.py

from typing import Literal

from fastapi import APIRouter, Depends, Response
from pydantic import BaseModel, Field, field_validator, model_validator
from sqlalchemy.ext.asyncio import AsyncSession

from core.ratelimit import RateLimit
from core.security import Permission, RequirePermission, require_floor_proof
from database.config import get_db
from database.models import Worker
from services import printer_service, worker_badges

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
    # The model used to be a free string, `6s3p`, pattern-restricted because it
    # was interpolated straight into the EZPL command stream. It is a battery
    # card now: the name and the weight are read from the row, and the card
    # editor's own schema forbids a newline in either. `label_render.ezpl_field`
    # still strips one, for cards saved before that schema existed.
    battery_id: int = Field(gt=0)
    # This one is still typed by hand, and EZPL is a line protocol: a newline
    # here would start a new command — a free hand over printer configuration,
    # up to and including a reset. The restriction is a pattern rather than an
    # escape, because a production date has never needed anything outside it.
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


class PreviewLine(BaseModel):
    label: str = Field(min_length=1, max_length=40, pattern=NO_NEWLINES)
    value: str = Field(default="", max_length=60, pattern=NO_NEWLINES)


class LabelPreviewRequest(BaseModel):
    """One request for all four stickers. Draws; prints nothing, queues nothing.

    The two fixed-layout labels joined on 22.08.2026. They were left out at
    first because nothing could draw them — they were format strings rather
    than a layout anything could read back — which left the two stickers the
    plant prints most often as the two nobody could check before pressing
    print.
    """

    kind: Literal["battery_spec", "box", "people", "battery_small"]

    # Two ways in, because there are two screens. The print form knows a
    # battery id and wants what the card says today. The card editor is
    # showing lines that have not been saved yet, and «save it to see what it
    # looks like» is the wrong way round -- so it sends the draft instead.
    battery_id: int | None = Field(default=None, gt=0)
    title: str = Field(default="", max_length=60, pattern=NO_NEWLINES)
    lines: list[PreviewLine] | None = Field(default=None, max_length=20)

    include_positions: list[int] | None = Field(default=None, max_length=20)
    units_per_box: int | None = Field(default=None, gt=0, le=10000)
    date_str: str = Field(default="", max_length=20, pattern=NO_NEWLINES)

    # --- the worker sticker ---
    # A code the caller already has: it came out of a list only somebody with
    # PRINT_LABELS can see, and nothing is looked up with it — it is drawn.
    # Pattern-restricted all the same, because EZPL is a line protocol and this
    # is the one preview field that reaches a command builder rather than a
    # battery card.
    worker_code: str = Field(default="", max_length=20, pattern=NO_NEWLINES)
    # A whole number for the reason TraineePrintRequest gives: an int cannot
    # carry a newline. Set, it wins — the padding rule «21 -> Ст_021» stays in
    # `trainee_code` rather than being spelled a second time on the client.
    trainee_number: int | None = Field(default=None, gt=0, le=999)
    role: Literal["solderer", "welder", "trainee"] = "solderer"
    # The picture is the FIRST sticker of the run, and the counter printed on
    # it is the only thing that differs from the rest.
    start_from: int = Field(default=1, gt=0, le=100000)

    # «Ж-1f»: the card editor's article setting, drawn before it is saved.
    # Read only beside `lines` (the draft); a battery id prints what its card
    # says. A face nobody has measured is refused by the service in words.
    title_break: int | None = Field(default=None, ge=1, le=7)
    title_font: Literal["B", "C"] | None = None

    @model_validator(mode="after")
    def something_to_draw(self):
        if self.kind == "people":
            if not self.worker_code.strip() and self.trainee_number is None:
                raise ValueError("Немає що показувати: вкажіть працівника або номер стажера")
            return self
        if self.kind == "battery_small":
            if self.battery_id is None:
                raise ValueError("Немає що показувати: вкажіть батарею")
            return self
        if self.battery_id is None and self.lines is None:
            raise ValueError("Немає що показувати: вкажіть батарею або рядки наклейки")
        return self


# Both counters are shared by the whole plant: through the router's NAT hairpin
# every screen inside the building arrives from one address. So the limits are
# generous -- these routes already sit behind PRINT_LABELS, and a limit tight
# enough to stop an attacker would stop a shift instead. The preview gets its
# own, higher one because it draws on every keystroke and prints nothing.
#
# ONE bucket for every route that reaches the physical queue, so that the three
# immediately below join /battery-spec and /box in it. They carried no limit at
# all -- and PRINT_LABELS is in the base «worker» bundle, so an ordinary phone
# could flood the queue through /mobile or /battery until a roll of labels ran
# out, which is a roll somebody has to walk over and replace. /trainee sits
# behind the narrower PRINT_TRAINEE_LABELS and shares the counter anyway: it
# feeds the same rolls, and one number for "requests that put ink on a label"
# is easier to reason about than four.
#
# The ceiling counts REQUESTS, not labels: one request still queues up to a
# thousand stickers, which is what the forms are for. So 200 in ten minutes
# cannot bite a real worker — printing a batch is choosing a number and
# pressing a button once, and it takes 200 of those presses from the whole
# building inside ten minutes to reach the limit.
_print_rate = Depends(RateLimit("label_print", limit=200, window=600))
_preview_rate = Depends(RateLimit("label_preview", limit=1200, window=600))
# «СК-24»: a route that puts ink on a roll in the hall ACTS on the floor, so a
# worker's device must be proved at a table today (`require_floor_proof`) --
# with the phones off the LAN, a stolen cookie must not run a printer from
# home. Management keeps printing from the office as before. The preview
# prints nothing and stays a read.
_on_the_floor = Depends(require_floor_proof)


@router.post("/mobile", dependencies=[_print_rate, _on_the_floor])
async def create_mobile_print_job(
    request: PrintRequest,
    # get_db returns an AsyncSession -- the Session annotation here was simply misleading.
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.PRINT_LABELS)),
):
    target_name = await printer_service.submit_mobile_print_job(db, request, current_user)
    return {"status": "success", "message": f"Відправлено на принтер для {target_name}!"}


@router.post("/badge/{worker_id}", dependencies=[_print_rate, _on_the_floor])
async def create_badge(
    worker_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.PRINT_LABELS)),
):
    """Print a badge from the phone, for oneself or one's own people («Т-1»).

    The print-for-others gate and the rank ladder are in
    `worker_badges.issue_for_own_people`; the answer is the badge's state and
    the printer it came out of, never the code.
    """
    state = await worker_badges.issue_for_own_people(db, current_user, worker_id)
    return {"status": "success", "data": state}


@router.post("/battery", dependencies=[_print_rate, _on_the_floor])
async def create_battery_print_job(
    request: BatteryPrintRequest,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.PRINT_LABELS)),
):
    # This route used to be open: anyone on the plant network could send a queue of
    # up to 1000 labels to the physical printer.
    name = await printer_service.submit_battery_print_job(db, request, current_user)
    return {"status": "success", "message": f"Черга батарей «{name}» запущена!"}


@router.post("/trainee", dependencies=[_print_rate, _on_the_floor])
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


@router.get("/batteries")
async def list_printable_batteries(
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.PRINT_LABELS)),
):
    """What the three battery forms offer, straight from the cards.

    The list used to be `BATTERY_TYPES = ['6s3p', '3s9p']` in the frontend, so
    every battery the plant added after that literal was written could not be
    printed at all.
    """
    data = await printer_service.list_printable_batteries(db)
    return {"status": "success", "data": data}


@router.post("/battery-spec", dependencies=[_print_rate, _on_the_floor])
async def create_battery_spec_print_job(
    request: SpecPrintRequest,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.PRINT_LABELS)),
):
    name = await printer_service.submit_battery_spec_print_job(db, request, current_user)
    return {"status": "success", "message": f"Черга наклейок «{name}» запущена!"}


@router.post("/box", dependencies=[_print_rate, _on_the_floor])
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
        "message": f"Черга коробкових наклейок «{result['name']}» - {result['labels']} шт.",
        **result,
    }


@router.post("/preview", dependencies=[_preview_rate])
async def preview_label(
    request: LabelPreviewRequest,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.PRINT_LABELS)),
):
    """The label as a PNG. Prints nothing, queues nothing, touches no printer."""
    png, drawn = await printer_service.render_label_preview_exact(db, request)
    # «НЛ-1a»: «1» when the picture is the sticker itself (the kind is drawn on
    # its printer and this card fits drawn, «НЛ-1b»), «0» when it imitates the
    # printer's own font — the screen then says the preview is approximate.
    exact = "1" if drawn else "0"
    return Response(content=png, media_type="image/png", headers={"X-Label-Exact": exact})
