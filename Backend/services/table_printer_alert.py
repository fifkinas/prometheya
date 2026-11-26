"""The table's printer is not ready and somebody is told («ПГ-1», P-168 D3, 26.11.2026).

`station_watch` tells of a PC once per silence, at the moment it goes quiet --
and on 24.11.2026 that was one message at an evening switch-off, then nothing
for two days while two tables could not print. This module ties the message to
the need instead. One function decides and sends, and three moments call it:

- **a person takes a table** (`production_service.bind_worker`, which the
  foreman's seat and the table-code login both go through), after its commit;
- **a print is refused** because the table's station printer is not ready
  (`printer_service.refuse_unless_ready`, `unit_labels._refuse_unless_ready`),
  so the phone's path and a table nobody «took» are covered;
- **the shift has started**: ten minutes past the plant's own start of shift
  (`seat_notice`), Monday to Saturday, once a day, from the minute pulse --
  one message listing every planned or seated table whose printer is dark.

Only a table with its own printer card is ever told about: a table that prints
on the plant's machine has no box at arm's length to switch on. No person is
named -- the errand is the table, and a hidden person stays hidden.

The audience is the holders of MANAGE_SYSTEM (who get `station_offline`) and of
MANAGE_PRODUCTION (the errand is a button on the floor); one chat is told once.
One message per table and cause in two hours, remembered in Redis only -- no
column, no migration. Redis down sends nothing, as `idle_watch` does: without
the key every seat would repeat it.

The two request callers can never be failed by this: it reads in a session of
its own after their commit, every error is logged and swallowed, and the send
is a detached task (`device_inventory.deliver`).
"""

import html
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from core.logger import logger
from core.permissions import Permission
from core.printer_registry import PrinterRecord
from core.redis_client import redis_client
from core.timeutils import KYIV_TZ
from database.config import AsyncSessionLocal
from database.models import Printer, Workplace, WorkplaceBinding
from services.device_inventory import Notice, deliver

KIND = "table_printer_not_ready"
AUDIENCE = (Permission.MANAGE_SYSTEM, Permission.MANAGE_PRODUCTION)
# Two hours per table and cause: a person who sits down at 08:05 and another at
# 08:40 at the same dark table are one errand, and the floor has heard of it.
REPEAT_AFTER_SECONDS = 2 * 3600
KEY_PREFIX = "tg:table_printer"
# Ten minutes past the start: people have switched on what they switch on, and
# what is still dark is an errand, not noise.
SHIFT_CHECK_DELAY_MINUTES = 10
# The day's key outlives its day by a margin; its date ends its use.
SHIFT_KEY_SECONDS = 2 * 86_400
# Monday..Saturday by `datetime.weekday()`; Sunday the plant does not work.
SHIFT_CHECK_WEEKDAYS = range(0, 6)
# Past `station_watch.STATION_WATCH_HOURS` nobody is told about the morning.
SHIFT_CHECK_UNTIL = time(19, 0)

# A network printer's errand; the station printer's causes are
# `print_agent_service.not_ready_cause`'s words.
CAUSE_UNREACHABLE = "unreachable"


@dataclass(frozen=True)
class NotReady:
    """Why one table's own printer will not print now, in both lengths."""

    cause: str
    detail: str
    short: str


async def table_printer_not_ready(
    db: AsyncSession, workplace: Workplace, now: datetime | None = None
) -> NotReady | None:
    """The table's own printer's errand, or None when it is ready or not its own.

    The same readings the station screen draws (`production_service.printer_state`),
    narrowed to what this module may tell about: an active assembly table, an
    active card of its own, a station PC or a network printer that is not ready.
    """
    from services import production_service
    from services.print_agent_service import (
        agent_and_state,
        not_ready_cause,
        not_ready_detail,
        not_ready_short,
    )
    from services.printer_service import (
        PROBE_UNREACHABLE,
        TRANSPORT_AGENT,
        TRANSPORT_TCP,
        network_probe,
        unreachable_sentence,
    )

    if not workplace.is_active or workplace.station_kind != "assembly":
        return None
    printer = await production_service._printer_for_table(db, workplace)
    if printer is None or not printer.is_active:
        return None
    if printer.transport == TRANSPORT_AGENT:
        agent, probe = await agent_and_state(db, printer)
        state = probe["state"]
        cause = not_ready_cause(agent, state)
        detail = not_ready_detail(printer.label_uk, agent, state, now)
        short = not_ready_short(agent, state, now)
        if cause is None or detail is None or short is None:
            return None
        return NotReady(cause, detail, short)
    if printer.transport == TRANSPORT_TCP and network_probe(printer)["state"] == PROBE_UNREACHABLE:
        return NotReady(
            CAUSE_UNREACHABLE,
            unreachable_sentence(printer.label_uk, printer.address),
            production_service.UNREACHABLE_SHORT,
        )
    return None


def table_message(table_label: str, detail: str) -> str:
    """The seat's and the refusal's message: the table, then the whole sentence."""
    return (
        f"<b>Стіл «{html.escape(table_label)}»: за столом працюють, а принтер не готовий</b>\n"
        f"{html.escape(detail)}"
    )


def shift_message(lines: list[tuple[str, str]]) -> str:
    """The shift start's one message: a line per dark table, then the errand."""
    rows = "\n".join(
        f"• «{html.escape(label)}» — {html.escape(_without_prefix(short))}"
        for label, short in lines
    )
    return (
        f"<b>Зміна почалась: принтери {len(lines)} столів не готові</b>\n{rows}\n"
        "Увімкніть ПК цих столів."
    )


def _without_prefix(short: str) -> str:
    """«Принтер: ПК вимкнений з 17:41» → «ПК вимкнений з 17:41»: the line is a printer's already."""
    head, sep, rest = short.partition(":")
    return rest.strip() if sep and head.strip() == "Принтер" else short


def repeat_key(workplace_id: int, cause: str) -> str:
    return f"{KEY_PREFIX}:{workplace_id}:{cause}"


def shift_key(day: date) -> str:
    return f"{KEY_PREFIX}:shift:{day.isoformat()}"


async def _tell_tables(db: AsyncSession, tables: list[Workplace]) -> int:
    """One message per table that is not ready and was not told in two hours."""
    notices: list[Notice] = []
    for table in tables:
        reason = await table_printer_not_ready(db, table)
        if reason is None:
            continue
        # Written before the send, as `seat_notice` does: a second seat a
        # second later must not race it into a second message.
        if not await redis_client.set(
            repeat_key(table.id, reason.cause), "1", nx=True, ex=REPEAT_AFTER_SECONDS
        ):
            continue
        notices.append(Notice(KIND, AUDIENCE, table_message(table.label_uk, reason.detail)))
    await deliver(db, notices)
    return len(notices)


async def after_seat(workplace_id: int) -> int:
    """A person has taken this table; tell if its printer is not ready. Never raises.

    Called after the seat's commit, in a session of its own: whatever goes
    wrong here -- the database, Redis, Telegram -- the seat has already landed
    and its answer is not touched.
    """
    try:
        async with AsyncSessionLocal() as db:
            table = await db.get(Workplace, workplace_id)
            if table is None:
                return 0
            return await _tell_tables(db, [table])
    except Exception:
        logger.exception("[PRINTER ALERT] The seat check failed for table %s", workplace_id)
        return 0


async def after_refusal(printer: PrinterRecord) -> int:
    """A print was refused because this station printer is not ready. Never raises.

    The tables are those that own the card -- a pair of tables may share one --
    and each is told under its own two-hour key.
    """
    try:
        async with AsyncSessionLocal() as db:
            tables = list(
                (
                    await db.execute(
                        select(Workplace)
                        .join(Printer, Printer.id == Workplace.printer_id)
                        .where(Printer.code == printer.code, Workplace.is_active.is_(True))
                        .order_by(Workplace.id)
                    )
                ).scalars()
            )
            return await _tell_tables(db, tables)
    except Exception:
        logger.exception("[PRINTER ALERT] The refusal check failed for printer %s", printer.code)
        return 0


async def _planned_or_seated(db: AsyncSession, day: date) -> list[Workplace]:
    """Every active table with its own printer card that somebody holds or is planned at."""
    from services import day_plan

    seated = set(
        (
            await db.execute(
                select(WorkplaceBinding.workplace_id).where(WorkplaceBinding.released_at.is_(None))
            )
        ).scalars()
    )
    _key, items, scheme = await day_plan.effective_plan(db, day)
    present = await day_plan.present_people(db, day_plan.named_people(items))
    planned = {seat.workplace_id for seat in day_plan.seats_of(items, scheme, present)}
    wanted = seated | planned
    if not wanted:
        return []
    return list(
        (
            await db.execute(
                select(Workplace)
                .where(
                    Workplace.id.in_(wanted),
                    Workplace.is_active.is_(True),
                    Workplace.printer_id.is_not(None),
                )
                .order_by(Workplace.label_uk, Workplace.id)
            )
        ).scalars()
    )


async def check_shift_start(now: datetime | None = None) -> int:
    """The minute pulse's pass: once a day, ten minutes past the start. Returns 1 if sent.

    Re-raises after logging (invariant 22); `heartbeat.pulse` catches it so the
    heartbeat still goes out. The day's key is written when the check is made,
    whatever it finds, so a table planned at noon is the seat check's errand,
    not a second morning message.
    """
    from services.production_service import ensure_settings

    local = (now or datetime.now(UTC)).astimezone(KYIV_TZ)
    if local.weekday() not in SHIFT_CHECK_WEEKDAYS or local.time() >= SHIFT_CHECK_UNTIL:
        return 0
    try:
        async with AsyncSessionLocal() as db:
            settings = await ensure_settings(db)
            due = (
                datetime.combine(local.date(), settings.shift_start)
                + timedelta(minutes=SHIFT_CHECK_DELAY_MINUTES)
            ).time()
            if local.time() < due:
                return 0
            if await redis_client.exists(shift_key(local.date())):
                return 0
            lines: list[tuple[str, str]] = []
            for table in await _planned_or_seated(db, local.date()):
                reason = await table_printer_not_ready(db, table, local)
                if reason is not None:
                    lines.append((table.label_uk, reason.short))
            if not await redis_client.set(
                shift_key(local.date()), str(len(lines)), nx=True, ex=SHIFT_KEY_SECONDS
            ):
                return 0
            if not lines:
                return 0
            await deliver(db, [Notice(KIND, AUDIENCE, shift_message(lines))])
            return 1
    except Exception as exc:
        logger.error("[PRINTER ALERT] The shift-start check failed: %s", exc, exc_info=True)
        raise
