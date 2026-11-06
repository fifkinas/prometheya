"""The director's digest: the day at 18:00, the week on Monday at 08:00 («АВ-3», P-78).

The third of the P-77 order the owner accepted («Да, по ★»): the director had
the Friday defect report and the panel, and no evening picture of the plant.
One Telegram message, a glance rather than a report, every figure read from the
place the panel reads it -- nothing estimated, nothing against a plan, because
no plan quantity exists (output is set against the NORMS):

* «Виготовлено» -- `production_charts._output_by_day`, the four stages scanned
  at a table, and N the distinct packs those scans touched;
* «Норма» -- `norms_service.day_norms` → `day_percent` per person, the median
  here (over person-days for the week), «нижче 80 %» and «без норми» apart;
* «Брак» -- the period's `tested_defect` rows over all work rows,
  `core.output.defect_rate`;
* «Відмови сканів» -- `scan_refusals.total_between`, from the kept rows;
* «Явка» -- `director_live.get_live_attendance_board`, the submitted
  statements as the day settles them (`merged.is_present`);
* «Простої» -- the idle watch's day tally (`idle_watch.count_key`) and the
  `quality_alerts` rows of the period;
* «Склад» -- `stock_prediction.stock_alerts`, the 08:45 forecast's own list.

18:00 Monday to Saturday, twenty minutes after the 17:40 export, which may
still be running; the week (Monday to Saturday) on Monday at 08:00. Each is
sent once: Redis `SET NX digest:{period}:{first day}` for a day, so a restart
inside the misfire grace sends nothing twice. Redis down sends anyway, with a
warning: the price is a rare duplicate, and the alternative is an evening
with no picture at all.

The audience is the weekly defect report's pair of rights, ACCESS_CONTROL_PANEL
and VIEW_ALL_LOGS -- whoever can open every figure on «Панель керування» --
through the mutable kind `day_digest`. It names no person, so stealth has
nothing to mask.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from statistics import median
from typing import Literal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from core.logger import logger
from core.output import defect_rate
from core.permissions import Permission
from core.plural import plural
from core.redis_client import redis_client
from core.timeutils import now_kyiv, start_of_day_kyiv, to_kyiv
from database.config import AsyncSessionLocal
from database.models import StageEvent, Worker
from services import (
    director_live,
    idle_watch,
    norms_service,
    production_charts,
    quality_alerts,
    scan_refusals,
    stock_prediction,
)
from services.norms_service import day_bounds, day_percent
from services.notification_prefs import filter_chat_ids
from services.production_reads import _AT_A_TABLE
from services.role_service import permission_predicate
from services.spec_order import name_sort_key
from services.telegram_service import escape_html, notify_chats, with_panel_button

Period = Literal["day", "week"]

KIND = "day_digest"
# «нижче 80 %»: the line the brief names; under it a day is a conversation.
LOW_NORM_PERCENT = 80
# Past five names the stock line stops being a glance; the rest is a count.
STOCK_NAMES = 5
_KEY_TTL_SECONDS = 86400


@dataclass(frozen=True)
class Norms:
    median: float | None
    counted: int
    below: int
    without: int


def period_days(day: date, period: Period) -> tuple[date, date]:
    """The Kyiv days a digest covers: the day itself, or Monday to Saturday of its week."""
    if period == "day":
        return day, day
    monday = day - timedelta(days=day.weekday())
    return monday, monday + timedelta(days=5)


def _days(first: date, last: date) -> list[date]:
    return [first + timedelta(days=n) for n in range((last - first).days + 1)]


def _share(value: float) -> str:
    return f"{value:.1f}".replace(".", ",")


async def _output(db: AsyncSession, first: date, last: date) -> tuple[dict[str, int], int, int]:
    """Per stage the period's scans at a table, the distinct packs, and the defects."""
    rows, _ = await production_charts._output_by_day(db, first, last)
    by_stage = {
        stage: sum(int(row[stage]) for row in rows) for stage in production_charts.OUTPUT_STAGES
    }
    lo, _ = day_bounds(first)
    _, hi = day_bounds(last)
    packs = (
        await db.execute(
            select(func.count(func.distinct(StageEvent.unit_id))).where(
                StageEvent.stage.in_(production_charts.OUTPUT_STAGES),
                StageEvent.scanned_at >= lo,
                StageEvent.scanned_at < hi,
                _AT_A_TABLE,
            )
        )
    ).scalar_one()
    defects = (
        await db.execute(
            select(func.count()).where(
                StageEvent.stage == "tested_defect",
                StageEvent.scanned_at >= lo,
                StageEvent.scanned_at < hi,
            )
        )
    ).scalar_one()
    return by_stage, int(packs), int(defects)


async def _norms(db: AsyncSession, first: date, last: date) -> Norms:
    """Each person-day's percent by the plant's one rule; the median taken here."""
    percents: list[float] = []
    without = 0
    for day in _days(first, last):
        for norm_day in (await norms_service.day_norms(db, day)).values():
            if not norm_day["tasks"]:
                continue
            percent, _ = day_percent(norm_day)
            if percent is None:
                without += 1
            else:
                percents.append(percent)
    return Norms(
        median=median(percents) if percents else None,
        counted=len(percents),
        below=sum(1 for p in percents if p < LOW_NORM_PERCENT),
        without=without,
    )


async def _attendance(db: AsyncSession, first: date, last: date) -> tuple[int, int] | None:
    """(present, on the board) over the submitted statements; None when there were none."""
    present = expected = 0
    any_statement = False
    for day in _days(first, last):
        no_shifts, rows = await director_live.get_live_attendance_board(db, day)
        if no_shifts:
            continue
        any_statement = True
        expected += len(rows)
        present += sum(1 for row in rows if row["merged"] and row["merged"]["is_present"])
    return (present, expected) if any_statement else None


async def _idle(first: date, last: date) -> int | None:
    """The idle watch's tally over the days, or None when Redis cannot say."""
    try:
        total = 0
        for day in _days(first, last):
            value = await redis_client.get(idle_watch.count_key(day.isoformat()))
            total += int(value or 0)
        return total
    except Exception as exc:
        logger.warning(f"[ПІДСУМОК] Лічильник простоїв недоступний: {exc}")
        return None


def _output_line(by_stage: dict[str, int], packs: int) -> str:
    if packs == 0:
        return "Виготовлено: сканів виробітку не було"
    return (
        f"Виготовлено: {packs} {plural(packs, 'пакет', 'пакети', 'пакетів')} — "
        f"зібрано {by_stage['assembled']}, зварено {by_stage['welded']}, "
        f"запаяно {by_stage['soldered']}, перевірено {by_stage['tested_ok']}"
    )


def _norm_line(norms: Norms, period: Period) -> str:
    whom = "людино-днях" if period == "week" else plural(norms.counted, "людині", "людях", "людях")
    if norms.median is None:
        if norms.without:
            return f"Норма: медіани немає, без норми: {norms.without}"
        return "Норма: виробітку з нормою не було"
    line = (
        f"Норма: медіана {round(norms.median)} % по {norms.counted} {whom}, "
        f"нижче {LOW_NORM_PERCENT} %: {norms.below}"
    )
    return f"{line}, без норми: {norms.without}" if norms.without else line


def _attendance_line(attendance: tuple[int, int] | None, period: Period) -> str:
    if attendance is None:
        return "Явка: зданих відомостей немає"
    present, expected = attendance
    unit = " людино-днів" if period == "week" else ""
    return f"Явка: {present} з {expected}{unit}"


def _signals_line(idle: int | None, quality: int) -> str:
    idle_part = (
        "лічильник недоступний"
        if idle is None
        else f"{idle} {plural(idle, 'сигнал', 'сигнали', 'сигналів')}"
    )
    return f"Простої: {idle_part}, сигнали якості: {quality}"


def _stock_line(alerts: list[stock_prediction.StockAlert]) -> str:
    if not alerts:
        return f"Склад: нічого не закінчується в найближчі {stock_prediction.STOCK_DAYS_AHEAD} дні"
    names = sorted((alert.name for alert in alerts), key=name_sort_key)
    shown = ", ".join(escape_html(name) for name in names[:STOCK_NAMES])
    rest = len(names) - STOCK_NAMES
    tail = f" і ще {rest}" if rest > 0 else ""
    count = len(alerts)
    return (
        f"Склад: {count} {plural(count, 'матеріал', 'матеріали', 'матеріалів')} "
        f"на ≤ {stock_prediction.STOCK_DAYS_AHEAD} дні: {shown}{tail}"
    )


async def compose(db: AsyncSession, day: date, *, period: Period = "day") -> str:
    """The digest's HTML, for `day` or for the Monday-to-Saturday week holding it."""
    first, last = period_days(day, period)
    head = (
        f"<b>Підсумок {first.strftime('%d.%m')}</b>"
        if period == "day"
        else f"<b>Підсумок тижня {first.strftime('%d.%m')}–{last.strftime('%d.%m')}</b>"
    )
    by_stage, packs, defects = await _output(db, first, last)
    work = sum(by_stage.values())
    defect_line = (
        f"Брак: {defects} ({_share(defect_rate(work, defects))} %)" if work + defects else "Брак: 0"
    )
    start = start_of_day_kyiv(first)
    end = start_of_day_kyiv(last + timedelta(days=1))
    lines = [
        head,
        _output_line(by_stage, packs),
        _norm_line(await _norms(db, first, last), period),
        defect_line,
        f"Відмови сканів: {await scan_refusals.total_between(db, first, last)}",
        _attendance_line(await _attendance(db, first, last), period),
        _signals_line(await _idle(first, last), await quality_alerts.count_between(db, start, end)),
        _stock_line(await stock_prediction.stock_alerts(db)),
    ]
    return "\n".join(lines)


async def _chats(db: AsyncSession) -> set[str]:
    """The weekly defect report's audience (`conflict_watch.weekly_defect_report`)."""
    rows = await db.execute(
        select(Worker.tg_chat_id).where(
            permission_predicate(Permission.ACCESS_CONTROL_PANEL),
            permission_predicate(Permission.VIEW_ALL_LOGS),
            Worker.tg_chat_id.isnot(None),
            Worker.archived_at.is_(None),
        )
    )
    return await filter_chat_ids(db, KIND, {row[0] for row in rows.all()})


async def _first_time(key: str) -> bool:
    try:
        return bool(await redis_client.set(key, "1", nx=True, ex=_KEY_TTL_SECONDS))
    except Exception as exc:
        logger.warning(f"[ПІДСУМОК] Redis недоступний, підсумок надіслано без перевірки: {exc}")
        return True


def digest_day(moment: datetime, period: Period) -> date:
    """The day a digest sent at `moment` is about: today, or a day of last week."""
    today = to_kyiv(moment).date()
    return today if period == "day" else today - timedelta(days=7)


async def _send(db: AsyncSession, moment: datetime, period: Period) -> int:
    chats = await _chats(db)
    if not chats:
        return 0
    day = digest_day(moment, period)
    text = await compose(db, day, period=period)
    first, _ = period_days(day, period)
    if not await _first_time(f"digest:{period}:{first.isoformat()}"):
        return 0
    body, markup = with_panel_button(text)
    await notify_chats(chats, body, reply_markup=markup)
    return len(chats)


async def send_digest(
    db: AsyncSession | None = None, now: datetime | None = None, period: Period = "day"
) -> int:
    """Send the digest once; how many chats it went to.

    Re-raises after logging (invariant 22): a digest that dies quietly reads,
    on the director's phone, exactly like a day with nothing to say.
    """
    moment = now or now_kyiv()
    if db is not None:
        return await _send(db, moment, period)
    async with AsyncSessionLocal() as session:
        try:
            return await _send(session, moment, period)
        except Exception as exc:
            logger.error(f"[ПІДСУМОК] Підсумок не надіслано: {exc}", exc_info=True)
            raise


async def send_day_digest() -> int:
    """«Підсумок дня», 18:00 Monday to Saturday."""
    return await send_digest(period="day")


async def send_week_digest() -> int:
    """«Підсумок тижня», Monday 08:00, about Monday to Saturday before it."""
    return await send_digest(period="week")
