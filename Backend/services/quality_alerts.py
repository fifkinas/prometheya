"""Quality that signals itself («АВ-1», P-78, 06.11.2026).

Three signals, each sent at the moment of its event rather than by a cron, so
the foreman learns of a run of scrap while it is still the same shift:

- **the person**: after a `tested_defect` row is committed (a testing verdict,
  a defect found at a work table, a defect marked at the panel), the maker the
  defect is charged to (`core.credit.charged_scan`, the pay's rule) has their
  share over the window computed -- defects charged to them
  (`production_reads.defects_made_by`) against their own production scans at a
  table plus those defects (`core.output.defect_rate`). At or above
  `defect_alert_percent`, over at least `QUALITY_ALERT_MIN_PACKS`, the foremen
  who reach that person are told once a day;
- **the article**: the same moment, the pack's article instead of the maker --
  its defects against its packs worked in the window -- told once a day to
  whoever runs production, because an article's scrap is a material or a
  design, not a person;
- **the streak**: after a refused scan is kept (`scan_refusals.keep`), the
  table's refusals since its last accepted scan today, `rate` aside, reaching
  `refusal_streak` -- told once per streak to the foremen who reach whoever
  holds the table, or to production when nobody does.

The checks run detached (`telegram_service.send_detached`) in a session of
their own (`open_session`), so neither the defect's answer nor the scan's is
held. One Redis key per signal makes it once: Redis down sends nothing, as
`idle_watch` does -- a signal repeated at every defect teaches foremen to mute
it. Every signal sent is a `quality_alerts` row, which «Якість» lists.
"""

from __future__ import annotations

from collections import Counter
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from core.credit import charged_scan
from core.defects import PRODUCER_EVENT, producer_stage
from core.logger import logger
from core.output import defect_rate
from core.permissions import Permission
from core.plural import plural
from core.redis_client import redis_client
from core.security import permissions_for
from core.stealth import stealth_mask
from core.timeutils import now_kyiv, start_of_day_kyiv, to_kyiv
from database.config import AsyncSessionLocal
from database.models import (
    BatteryConfig,
    BatteryUnit,
    QualityAlert,
    ScanRefusal,
    StageEvent,
    Worker,
    Workplace,
)
from services import credit_reads
from services.defect_service import UNSPECIFIED
from services.foreman_service import print_reach_of, reaches
from services.notification_prefs import filter_chats
from services.production_reads import _AT_A_TABLE, defects_made_by
from services.role_service import workers_with_permission
from services.telegram_service import escape_html, notify_chats, send_detached, with_panel_button

# Below twenty packs one defect is five percent of nothing: a new person's
# first morning, or an article built twice this week, would fire on the first
# fault it meets. The floor is on `total`, the share's own denominator.
QUALITY_ALERT_MIN_PACKS = 20

PERSON = "person"
ARTICLE = "article"
STREAK = "streak"

KIND_PERSON = "quality_person"
KIND_ARTICLE = "quality_article"
KIND_STREAK = "refusal_streak"

# A day for the share signals («one line per person per day»), an hour for a
# streak: a table refused all morning is told again after an hour of it.
_DAY_SECONDS = 86_400
_STREAK_SECONDS = 3_600

# The production stages a defect can be charged to, and so a maker's work.
PRODUCER_STAGES = tuple(dict.fromkeys(PRODUCER_EVENT.values()))

NO_TABLE = "позначено в панелі"

# Where the checks take their own session. A module attribute so the suite can
# point it at the test's connection, as `scan_refusals.open_session`.
open_session = AsyncSessionLocal


# --- Shared pieces ---------------------------------------------------------


def _share_text(share: float) -> str:
    return f"{share:.1f}".replace(".", ",")


def _clock(moment: datetime) -> str:
    return to_kyiv(moment).strftime("%H:%M")


def _reason(value: str | None) -> str:
    return value or UNSPECIFIED.lower()


def _window(now: datetime, days: int) -> tuple[date, datetime, datetime]:
    """The Kyiv day of `now`, and the `days` calendar days ending with it, half-open."""
    today = to_kyiv(now).date()
    first = today - timedelta(days=days - 1)
    return today, start_of_day_kyiv(first), start_of_day_kyiv(today + timedelta(days=1))


async def _first_time(key: str, ttl: int) -> bool:
    """True when nobody was told about this yet; False too when Redis cannot say."""
    try:
        return bool(await redis_client.set(key, "1", nx=True, ex=ttl))
    except Exception as exc:
        logger.warning(f"[ЯКІСТЬ] Redis недоступний, сигнал не надіслано: {exc}")
        return False


async def foremen_of(db: AsyncSession, subject: Worker | None) -> list[Worker]:
    """Who hears about `subject`: the idle line's audience (`idle_watch._seats_for`).

    Whoever may submit a report or runs production, each person once; a
    MANAGE_PRODUCTION holder hears about everybody, anybody else about the
    people `foreman_service.reaches` gives them, and nobody about themselves.
    With no subject (a free table) it is the people who run production.
    """
    if subject is None:
        return await workers_with_permission(db, Permission.MANAGE_PRODUCTION)
    people: dict[int, Worker] = {}
    for permission in (Permission.SUBMIT_REPORTS, Permission.MANAGE_PRODUCTION):
        for person in await workers_with_permission(db, permission):
            people.setdefault(person.id, person)
    heard: list[Worker] = []
    for person in people.values():
        if person.id == subject.id:
            continue
        if Permission.MANAGE_PRODUCTION in permissions_for(person):
            heard.append(person)
            continue
        reach, own_posts = await print_reach_of(db, person)
        if reaches(person, subject, reach, own_posts):
            heard.append(person)
    return heard


async def _send(db: AsyncSession, code: str, people: list[Worker], text: str) -> int:
    """Send `text` (plain, escaped here) with the panel button; how many chats it went to."""
    chats = await filter_chats(db, code, people)
    if chats:
        body, markup = with_panel_button(escape_html(text))
        await notify_chats(chats, body, reply_markup=markup)
    return len(chats)


def _record(db: AsyncSession, **fields: Any) -> None:
    db.add(QualityAlert(**fields))


async def _thresholds(db: AsyncSession) -> tuple[int, int, int]:
    # Here, not at module scope: production_service calls this module after
    # every defect, so a top-level import would be a cycle.
    from services.production_service import ensure_settings

    settings = await ensure_settings(db)
    return (
        int(settings.defect_alert_percent),
        int(settings.defect_alert_window_days),
        int(settings.refusal_streak),
    )


# --- The defect: the person and the article --------------------------------


def schedule_defect_check(event_id: int) -> None:
    """After a `tested_defect` commit: check the maker and the article, detached."""
    send_detached(check_defect(event_id))


async def check_defect(
    event_id: int, *, db: AsyncSession | None = None, now: datetime | None = None
) -> int:
    """Both share signals for one defect row; how many chats were told in all.

    Never raises: it runs detached after the defect's own answer, and a failure
    here is a missed signal, which the log names, never a refused defect.
    """
    moment = now or now_kyiv()
    if db is not None:
        return await _check_defect(db, event_id, moment)
    try:
        async with open_session() as session:
            return await _check_defect(session, event_id, moment)
    except Exception as exc:
        logger.error(f"[ЯКІСТЬ] Перевірка частки браку впала: {exc}", exc_info=True)
        return 0


async def _check_defect(db: AsyncSession, event_id: int, now: datetime) -> int:
    event = await db.get(StageEvent, event_id)
    if event is None or event.stage != "tested_defect":
        return 0
    unit = await db.get(BatteryUnit, event.unit_id)
    if unit is None:
        return 0
    percent, days, _ = await _thresholds(db)
    today, start, end = _window(now, days)
    battery = await db.get(BatteryConfig, unit.battery_id)
    article = battery.name if battery is not None else ""
    told = await _person(db, event, unit, article, percent, days, today, start, end)
    told += await _article(db, unit, article, percent, days, today, start, end)
    return told


async def _maker_of(db: AsyncSession, event: StageEvent, unit: BatteryUnit) -> Worker | None:
    """Whom the defect is charged to: the pay's rule, or None («ВТК», nobody bound)."""
    stage = producer_stage(event.defect_stage)
    if stage is None:
        return None
    scan = charged_scan(await credit_reads.unit_history(db, unit.id), event.pass_no, stage)
    if scan is None or scan.worker_id is None:
        return None
    return await db.get(Worker, scan.worker_id)


async def person_share(
    db: AsyncSession, worker_id: int, start: datetime, end: datetime
) -> tuple[int, int, float]:
    """`(defects, total, share)` of one maker over the window («АВ-1»).

    The defects are the ones charged to the person, found in the window; the
    work is their own production scans at a table in it -- assembly, welding,
    soldering, the stages a defect can be charged to. `total` is both together,
    the denominator `defect_rate` divides by.
    """
    defects = len(await defects_made_by(db, worker_id, start, end))
    work = int(
        (
            await db.execute(
                select(func.count())
                .select_from(StageEvent)
                .where(
                    StageEvent.worker_id == worker_id,
                    StageEvent.scanned_at >= start,
                    StageEvent.scanned_at < end,
                    StageEvent.stage.in_(PRODUCER_STAGES),
                    _AT_A_TABLE,
                )
            )
        ).scalar_one()
    )
    return defects, work + defects, defect_rate(work, defects)


async def _person(
    db: AsyncSession,
    event: StageEvent,
    unit: BatteryUnit,
    article: str,
    percent: int,
    days: int,
    today: date,
    start: datetime,
    end: datetime,
) -> int:
    maker = await _maker_of(db, event, unit)
    # A hidden card never reaches a foreman's phone by this road either, and an
    # archived one is nobody's to talk to.
    if maker is None or maker.is_hidden is True or maker.archived_at is not None:
        return 0
    defects, total, share = await person_share(db, maker.id, start, end)
    if total < QUALITY_ALERT_MIN_PACKS or share < percent:
        return 0
    if not await _first_time(f"quality_alert:person:{maker.id}:{today.isoformat()}", _DAY_SECONDS):
        return 0
    table = NO_TABLE
    if event.workplace_id is not None:
        workplace = await db.get(Workplace, event.workplace_id)
        if workplace is not None:
            table = f"стіл «{workplace.label_uk}»"
    text = (
        f"Брак у {maker.full_name} за {days} дн.: {defects} з {total} "
        f"({_share_text(share)} %), поріг {percent} %. "
        f"Останній: {article}, {_reason(event.defect_reason)}, {table}, {_clock(event.scanned_at)}."
    )
    told = await _send(db, KIND_PERSON, await foremen_of(db, maker), text)
    _record(
        db,
        kind=PERSON,
        worker_id=maker.id,
        battery_id=unit.battery_id,
        workplace_id=event.workplace_id,
        window_days=days,
        defects=defects,
        total=total,
        percent=Decimal(str(share)),
        threshold=percent,
        text=text,
        recipients=told,
    )
    await db.commit()
    return told


async def article_share(
    db: AsyncSession, battery_id: int, start: datetime, end: datetime
) -> tuple[int, int, float, list[tuple[str, int]]]:
    """`(defects, total, share, reasons)` of one article over the window («АВ-1»).

    The defects are every `tested_defect` row on its packs found in the window,
    a desk decision included (`defects_made`'s rule); the work is its packs a
    production stage was scanned on at a table in it, each pack once -- three
    scans of one pack are one pack built. `reasons` is the causes, most first.
    """
    reasons = Counter(
        {
            reason: int(count)
            for reason, count in (
                await db.execute(
                    select(StageEvent.defect_reason, func.count())
                    .join(BatteryUnit, BatteryUnit.id == StageEvent.unit_id)
                    .where(
                        StageEvent.stage == "tested_defect",
                        StageEvent.scanned_at >= start,
                        StageEvent.scanned_at < end,
                        BatteryUnit.battery_id == battery_id,
                    )
                    .group_by(StageEvent.defect_reason)
                )
            ).all()
        }
    )
    defects = sum(reasons.values())
    work = int(
        (
            await db.execute(
                select(func.count(func.distinct(StageEvent.unit_id)))
                .join(BatteryUnit, BatteryUnit.id == StageEvent.unit_id)
                .where(
                    StageEvent.stage.in_(PRODUCER_STAGES),
                    StageEvent.scanned_at >= start,
                    StageEvent.scanned_at < end,
                    BatteryUnit.battery_id == battery_id,
                    _AT_A_TABLE,
                )
            )
        ).scalar_one()
    )
    ordered = sorted(reasons.items(), key=lambda item: (-item[1], _reason(item[0])))
    return (
        defects,
        work + defects,
        defect_rate(work, defects),
        [(_reason(reason), count) for reason, count in ordered],
    )


async def _article(
    db: AsyncSession,
    unit: BatteryUnit,
    article: str,
    percent: int,
    days: int,
    today: date,
    start: datetime,
    end: datetime,
) -> int:
    defects, total, share, reasons = await article_share(db, unit.battery_id, start, end)
    if total < QUALITY_ALERT_MIN_PACKS or share < percent:
        return 0
    key = f"quality_alert:article:{unit.battery_id}:{today.isoformat()}"
    if not await _first_time(key, _DAY_SECONDS):
        return 0
    causes = ", ".join(f"{reason} - {count}" for reason, count in reasons[:2])
    text = (
        f"Брак по {article} за {days} дн.: {defects} з {total} "
        f"({_share_text(share)} %), поріг {percent} %. Причини: {causes}."
    )
    people = await workers_with_permission(db, Permission.MANAGE_PRODUCTION)
    told = await _send(db, KIND_ARTICLE, people, text)
    _record(
        db,
        kind=ARTICLE,
        battery_id=unit.battery_id,
        window_days=days,
        defects=defects,
        total=total,
        percent=Decimal(str(share)),
        threshold=percent,
        text=text,
        recipients=told,
    )
    await db.commit()
    return told


# --- The refused scan: the streak ------------------------------------------


def schedule_streak_check(workplace_id: int) -> None:
    """After a refused scan is kept at a table: check its streak, detached."""
    send_detached(check_streak(workplace_id))


async def check_streak(
    workplace_id: int, *, db: AsyncSession | None = None, now: datetime | None = None
) -> int:
    """The table's refusals in a row; how many chats were told. Never raises."""
    moment = now or now_kyiv()
    if db is not None:
        return await _check_streak(db, workplace_id, moment)
    try:
        async with open_session() as session:
            return await _check_streak(session, workplace_id, moment)
    except Exception as exc:
        logger.error(f"[ЯКІСТЬ] Перевірка відмов поспіль впала: {exc}", exc_info=True)
        return 0


async def streak_since(db: AsyncSession, workplace_id: int, now: datetime) -> datetime:
    """Where the table's streak starts: its last accepted scan today, else the day's start.

    An accepted scan is any `stage_events` row at the table -- the newest one,
    by `ix_stage_events_workplace_scanned`. A streak never runs over midnight:
    two refusals last evening and one this morning are not three in a row.
    """
    last = (
        await db.execute(
            select(func.max(StageEvent.scanned_at)).where(StageEvent.workplace_id == workplace_id)
        )
    ).scalar_one_or_none()
    day_start = start_of_day_kyiv(to_kyiv(now).date())
    return max(last, day_start) if last is not None else day_start


async def _check_streak(db: AsyncSession, workplace_id: int, now: datetime) -> int:
    # Here, not at module scope: scan_refusals calls this module from `keep`.
    from services.scan_refusals import RATE, REASON_WORDS, ROUTE_SCAN

    workplace = await db.get(Workplace, workplace_id)
    if workplace is None:
        return 0
    _, _, streak = await _thresholds(db)
    since = await streak_since(db, workplace_id, now)
    # Column order follows `ix_scan_refusals_workplace_at` (invariant 20).
    in_a_row = (
        ScanRefusal.workplace_id == workplace_id,
        ScanRefusal.at > since,
        ScanRefusal.route == ROUTE_SCAN,
        ScanRefusal.reason != RATE,
    )
    by_reason = {
        reason: int(count)
        for reason, count in (
            await db.execute(
                select(ScanRefusal.reason, func.count())
                .where(*in_a_row)
                .group_by(ScanRefusal.reason)
            )
        ).all()
    }
    count = sum(by_reason.values())
    if count < streak:
        return 0
    key = f"refusal_streak:{workplace.code}:{int(since.timestamp())}"
    if not await _first_time(key, _STREAK_SECONDS):
        return 0
    last = (
        await db.execute(
            select(ScanRefusal)
            .where(*in_a_row)
            .order_by(ScanRefusal.at.desc(), ScanRefusal.id.desc())
            .limit(1)
        )
    ).scalar_one()
    holder = await db.get(Worker, last.worker_id) if last.worker_id is not None else None
    classes = ", ".join(
        f"{REASON_WORDS.get(reason, reason)} - {n}"
        for reason, n in sorted(by_reason.items(), key=lambda item: (-item[1], item[0]))
    )
    # The station's sentence can name a person («… о 10:14, Тихий Остап»), and
    # the foremen who hear this sit below the stealth gate: a hidden card is
    # «приховано» in the message and in the kept row alike.
    detail = (await stealth_mask(db, None)).scrub(last.detail)
    text = (
        f"Стіл «{workplace.label_uk}»: {count} {plural(count, 'відмова', 'відмови', 'відмов')} "
        f"поспіль ({classes}). Остання: «{detail}». Підійдіть."
    )
    told = await _send(db, KIND_STREAK, await foremen_of(db, holder), text)
    _record(
        db,
        kind=STREAK,
        worker_id=holder.id if holder is not None else None,
        workplace_id=workplace_id,
        defects=count,
        threshold=streak,
        text=text,
        recipients=told,
    )
    await db.commit()
    return told


# --- The reads -------------------------------------------------------------

# «Сигнали» draws at most this many; the count covers the whole period.
ALERT_ROWS = 200
KIND_WORDS = {PERSON: "Людина", ARTICLE: "Виріб", STREAK: "Відмови поспіль"}


async def count_between(db: AsyncSession, start: datetime, end: datetime) -> int:
    """How many signals were sent in `[start, end)` -- the digest's figure («АВ-3»)."""
    return int(
        (
            await db.execute(
                select(func.count())
                .select_from(QualityAlert)
                .where(QualityAlert.at >= start, QualityAlert.at < end)
            )
        ).scalar_one()
    )


async def alerts_between(
    db: AsyncSession, first: date, last: date, viewer: Worker | None
) -> dict[str, Any]:
    """«Сигнали» on «Якість»: the period's signals, newest first, with the names.

    The reports' half of `core/stealth.py`, as the scan refusals read it:
    VIEW_ALL_LOGS is granted by post («Ч»), so a reader below «Керівник зміни»
    reads a hidden card as «приховано» -- in the name and inside the kept
    sentence, which named the person when it was sent even if the card was
    hidden only afterwards. The worker's id is never in the row.
    """
    mask = await stealth_mask(db, viewer)
    start = start_of_day_kyiv(first)
    end = start_of_day_kyiv(last + timedelta(days=1))
    total = await count_between(db, start, end)
    rows = (
        await db.execute(
            select(QualityAlert, Worker.full_name, BatteryConfig.name, Workplace.label_uk)
            .outerjoin(Worker, Worker.id == QualityAlert.worker_id)
            .outerjoin(BatteryConfig, BatteryConfig.id == QualityAlert.battery_id)
            .outerjoin(Workplace, Workplace.id == QualityAlert.workplace_id)
            .where(QualityAlert.at >= start, QualityAlert.at < end)
            .order_by(QualityAlert.at.desc(), QualityAlert.id.desc())
            .limit(ALERT_ROWS)
        )
    ).all()
    return {
        "total": total,
        "capped": total > ALERT_ROWS,
        "rows": [
            {
                "id": alert.id,
                "at": to_kyiv(alert.at).isoformat(),
                "kind": alert.kind,
                "kind_label": KIND_WORDS.get(alert.kind, alert.kind),
                "full_name": mask.name(alert.worker_id, full_name),
                "battery_name": battery_name,
                "workplace_label": label,
                "window_days": alert.window_days,
                "defects": alert.defects,
                "total": alert.total,
                # A float for the panel's zod: a Decimal would serialise as a
                # string (invariant 5).
                "percent": float(alert.percent) if alert.percent is not None else None,
                "threshold": alert.threshold,
                "text": mask.scrub(alert.text),
                "recipients": alert.recipients,
            }
            for alert, full_name, battery_name, label in rows
        ],
    }
