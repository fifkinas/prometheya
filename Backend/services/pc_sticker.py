"""«ПК столу · {pc}»: the sticker on a table PC's box («ПГ-4», P-168 D5, 27.11.2026).

26.11.2026: the refusal on a table's tablet names its PC, and the box under
the table said nothing; the owner was to mark the two boxes by hand (step
«Ш-40»). «Пристрої» → a PC → «Надрукувати наклейку на ПК» prints that name on a
printer the person picks.

Nothing new is laid out here: the line goes through `plan_label` with no rows,
the search every sticker since «Ж-1» has used, so the size is the largest the
chosen roll holds and the text is centred on it. The bytes (`ezpl_items`,
cp1251 text commands) and the preview (`render_items`) are built from the one
list `sticker_items` returns, so the preview is the sticker.

One line only: a name broken over two lines on a box is read as two names.
A roll too narrow for the line is refused in a sentence that says so -- on
today's rolls that is the 30 x 20 of the table printers; the 58 x 40 and the
65 x 20 in the server room hold a PC name of sixteen and nineteen characters.
"""

import asyncio
import base64

from sqlalchemy.ext.asyncio import AsyncSession

from core.errors import NotFoundError, ValidationError
from core.logger import logger
from core.printer_registry import PrinterRecord, printer_for
from database.models import AdminActionLog, PrintAgent, Worker
from services import printer_service
from services.label_render import (
    LabelOverflowError,
    TextItem,
    ezpl_items,
    label_png,
    plan_items,
    plan_label,
    render_items,
)
from services.print_agent_service import pc_name
from services.station_commands import NO_SUCH_PC

STICKER_TEXT = "ПК столу · {pc}"
NO_SUCH_PRINTER = "Такого принтера немає"
STICKER_TOO_WIDE = (
    "Наклейка «{text}» не вміщається в один рядок на рулоні {width} × {height} мм. "
    "Оберіть принтер із ширшою наклейкою."
)
# The kind the print log files it under: the queue's own word for a one-off
# label addressed at one machine by its code («Тестовий друк» uses it too).
LABEL_KIND = "test"
JOURNAL = "Пристрої"


def sticker_text(pc: str) -> str:
    return STICKER_TEXT.format(pc=pc)


def sticker_items(pc: str, printer: PrinterRecord) -> list[TextItem]:
    """The placed line, at the largest size this roll holds on one line.

    Raises `ValidationError` (422) with the sentence the panel shows when the
    line needs two lines or does not fit at all.
    """
    text = sticker_text(pc)
    refusal = STICKER_TOO_WIDE.format(text=text, width=printer.width_mm, height=printer.height_mm)
    try:
        plan = plan_label(text, [], printer)
    except LabelOverflowError as exc:
        raise ValidationError(refusal) from exc
    if plan.title_cont:
        raise ValidationError(refusal)
    return plan_items(plan)


async def _load(db: AsyncSession, agent_id: int, printer_code: str) -> tuple[str, PrinterRecord]:
    agent = await db.get(PrintAgent, agent_id)
    if agent is None:
        raise NotFoundError(NO_SUCH_PC)
    try:
        printer = printer_for(printer_code)
    except KeyError as exc:
        raise NotFoundError(NO_SUCH_PRINTER) from exc
    return pc_name(agent), printer


def _preview_png(items: list[TextItem], printer: PrinterRecord) -> str:
    return base64.b64encode(label_png(render_items(items, printer))).decode("ascii")


async def preview(db: AsyncSession, agent_id: int, printer_code: str) -> dict:
    """The sticker as the chosen machine would print it, before anything is sent."""
    pc, printer = await _load(db, agent_id, printer_code)
    items = sticker_items(pc, printer)
    png = await asyncio.to_thread(_preview_png, items, printer)
    return {"text": sticker_text(pc), "png": png}


async def print_sticker(db: AsyncSession, agent_id: int, printer_code: str, actor: Worker) -> dict:
    """One sticker at the chosen machine, the answer held until the machine took it.

    The machine's readiness is asked first and refused in its own sentence
    (`refuse_unless_ready`), the same checks «Тестовий друк» makes; nothing is
    journaled for a sticker that never left the queue.
    """
    pc, printer = await _load(db, agent_id, printer_code)
    items = sticker_items(pc, printer)
    probe = await printer_service.refuse_unless_ready(db, printer)
    job = ezpl_items([items], printer)
    text = sticker_text(pc)
    await printer_service.print_and_wait(printer, job, text, LABEL_KIND, probe)
    db.add(
        AdminActionLog(
            admin_name=actor.full_name,
            action_type=JOURNAL,
            description=f"Надрукував наклейку «{text}» на принтері «{printer.label_uk}»",
        )
    )
    await db.commit()
    logger.info(f"[ПРИСТРОЇ] {actor.full_name} printed the PC sticker of agent {agent_id}")
    return {"text": text, "printer_label": printer.label_uk}
