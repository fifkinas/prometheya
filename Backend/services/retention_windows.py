"""How long the plant keeps each kind of record, and who may change it («Ш-5»).

The owner, 16.10.2026, in three parts:
«Зберігання даних нужно добавить более точечную настройку»,
«этот доступ нужно дать только управляющему смены, директору и программисту»,
«нужно сделать возможность не удалять никогда данные выбрать».

So the windows come back -- «Ш-1» had taken the business ones away the same
morning -- as a choice per kind, with «назавжди» a value, behind rank 5.

**The registry is the server's.** `RETENTION_KINDS` names every kind that may
have a window: its label and explanation, its group, its floor and ceiling,
its default, and the ONE predicate its count and its purge share -- the card's
«цієї ночі буде видалено: N» is the number the 03:10 pass removes, because
both read the same WHERE clause. The card holds no field ids; it draws what
`as_payload` sends.

Only what was ever purged has a kind (the owner's answer to the fork,
16.10.2026 ≈ 12:50): the non-cosmetic action journal, print logs, scans, day
exports, payouts, stock movements, persons and the label bin have no window,
so no setting anywhere can shorten them.

**A row is somebody's choice; no row is the default.** The four business kinds
default to «назавжди», the two technical ones to the 30 days the code always
ran on. A choice is written with who and when, a change back to the default
included; the journal line under «Система» names every kind that moved, old
→ new.
"""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import TYPE_CHECKING, Any, cast

from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from core.errors import ValidationError
from core.logger import logger
from core.plural import plural
from core.sessions import prunable
from core.timeutils import KYIV_TZ
from database.models import (
    AdminActionLog,
    Attendance,
    AttendanceHistory,
    RetentionWindow,
    Shift,
    StationDevice,
    Worker,
    WorkerJournalEntry,
    WorkerSession,
    WorkLog,
)
from services.device_admin import forgettable

if TYPE_CHECKING:
    from sqlalchemy.engine import CursorResult

# The action type every line about a window is written under. Not cosmetic,
# so a change to a window outlives every window it changed.
JOURNAL_ACTION = "Система"

# When the job runs (`scheduler_service`, the 03:10 slot). Served to the card,
# which prints it in «Цієї ночі о 03:10 …».
NIGHT_AT = "03:10"

BUSINESS = "business"
TECHNICAL = "technical"

UNKNOWN_KIND = "Невідоме налаштування зберігання: {codes}"
OUT_OF_BOUNDS = "„{label}“ - від {floor} до {ceiling} днів або назавжди"
REFUSAL = "Вікна зберігання даних змінюють керівник зміни, директор і програміст"


@dataclass(frozen=True)
class Tally:
    """What a window reaches right now: how many, the oldest, and the edge."""

    rows: int
    oldest: date | None
    until: date


# A kind's count and purge, both over the same cutoff.
Counter = Callable[[AsyncSession, datetime | date], Awaitable[Tally]]
Purger = Callable[[AsyncSession, datetime | date], Awaitable[int]]


@dataclass(frozen=True)
class RetentionKind:
    """One kind of record that may have a window.

    `count` and `purge` take the same cutoff and are built over the same
    predicate. `counted` is the nominative phrase for the night's journal line
    («12 експортованих змін»); `unit` the bare noun the card counts in,
    nominative («потрапляє 1 зміна») and `unit_acc` accusative
    («видалити 1 зміну»), each as the three Ukrainian count forms.
    """

    code: str
    label_uk: str
    explain_uk: str
    group: str
    floor: int
    ceiling: int
    default_days: int | None
    counted: tuple[str, str, str]
    unit: tuple[str, str, str]
    unit_acc: tuple[str, str, str]
    tail: str
    cutoff: Callable[[int, datetime], datetime | date]
    count: Counter
    purge: Purger


def _rowcount(result: Any) -> int:
    return int(cast("CursorResult[Any]", result).rowcount or 0)


def _kyiv_date(moment: datetime) -> date:
    return moment.astimezone(KYIV_TZ).date()


def _moment(days: int, now: datetime) -> datetime:
    return now - timedelta(days=days)


def _day(days: int, now: datetime) -> date:
    """Exported shifts are cut by their date, the way «Ш-1»'s purge cut them."""
    return _kyiv_date(now) - timedelta(days=days)


def until_of(cutoff: datetime | date) -> date:
    """The last day a cutoff reaches, as the card and the journal print it."""
    return cutoff if not isinstance(cutoff, datetime) else _kyiv_date(cutoff)


def _as_date(value: datetime | date | None) -> date | None:
    if value is None:
        return None
    return _kyiv_date(value) if isinstance(value, datetime) else value


# ---------------------------------------------------------------------------
# One predicate per kind
# ---------------------------------------------------------------------------


def _exported(cutoff: datetime | date) -> tuple:
    # Exported only: a draft or a closed shift exists in no report yet, and
    # deleting it would be deleting the only copy (the rule since 08.08.2026).
    return (Shift.date <= cutoff, Shift.status == "exported")


async def _count_exported(db: AsyncSession, cutoff: datetime | date) -> Tally:
    rows, oldest = (
        await db.execute(
            select(func.count(Shift.id), func.min(Shift.date)).where(*_exported(cutoff))
        )
    ).one()
    return Tally(int(rows), _as_date(oldest), until_of(cutoff))


async def _purge_exported(db: AsyncSession, cutoff: datetime | date) -> int:
    """The delete half «Ш-1» removed, as it was: explicit, in this order.

    `attendance_audit` goes with its attendance by CASCADE; the warehouse
    ledger keeps its rows (`material_transactions.shift_id` SET NULL).
    """
    ids = list((await db.execute(select(Shift.id).where(*_exported(cutoff)))).scalars())
    if not ids:
        return 0
    await db.execute(delete(WorkLog).where(WorkLog.shift_id.in_(ids)))
    await db.execute(delete(Attendance).where(Attendance.shift_id.in_(ids)))
    await db.execute(delete(Shift).where(Shift.id.in_(ids)))
    return len(ids)


def _by_stamp(model: type[Any], stamp: Any, *extra: Any) -> tuple[Counter, Purger]:
    """A kind that is one table cut by one timestamp."""

    def where(cutoff: datetime | date) -> tuple:
        return (*extra, stamp < cutoff)

    async def count(db: AsyncSession, cutoff: datetime | date) -> Tally:
        rows, oldest = (
            await db.execute(
                select(func.count(), func.min(stamp)).select_from(model).where(*where(cutoff))
            )
        ).one()
        return Tally(int(rows), _as_date(oldest), until_of(cutoff))

    async def purge(db: AsyncSession, cutoff: datetime | date) -> int:
        result = await db.execute(delete(model).where(*where(cutoff)))
        return _rowcount(result)

    return count, purge


_count_history, _purge_history = _by_stamp(AttendanceHistory, AttendanceHistory.created_at)
_count_journal, _purge_journal = _by_stamp(WorkerJournalEntry, WorkerJournalEntry.created_at)
_count_cosmetic, _purge_cosmetic = _by_stamp(
    AdminActionLog, AdminActionLog.timestamp, AdminActionLog.keep_forever.is_(False)
)


# The sessions purge measures from `last_seen_at` and only touches rows that
# are over (`core.sessions.prunable`). Its cutoff is the moment the window
# ends; the predicate wants the window itself, so it is handed back.
def _sessions_where(cutoff: datetime | date) -> tuple:
    assert isinstance(cutoff, datetime)  # noqa: S101 — the registry builds it
    now = datetime.now(UTC)
    return prunable(now, now - cutoff)


async def _count_sessions(db: AsyncSession, cutoff: datetime | date) -> Tally:
    rows, oldest = (
        await db.execute(
            select(func.count(), func.min(WorkerSession.last_seen_at))
            .select_from(WorkerSession)
            .where(*_sessions_where(cutoff))
        )
    ).one()
    return Tally(int(rows), _as_date(oldest), until_of(cutoff))


async def _purge_sessions(db: AsyncSession, cutoff: datetime | date) -> int:
    result = await db.execute(delete(WorkerSession).where(*_sessions_where(cutoff)))
    return _rowcount(result)


async def _count_devices(db: AsyncSession, cutoff: datetime | date) -> Tally:
    assert isinstance(cutoff, datetime)  # noqa: S101 — the registry builds it
    rows, oldest = (
        await db.execute(
            select(func.count(), func.min(StationDevice.absent_since))
            .select_from(StationDevice)
            .where(*forgettable(cutoff))
        )
    ).one()
    return Tally(int(rows), _as_date(oldest), until_of(cutoff))


async def _purge_devices(db: AsyncSession, cutoff: datetime | date) -> int:
    assert isinstance(cutoff, datetime)  # noqa: S101 — the registry builds it
    result = await db.execute(delete(StationDevice).where(*forgettable(cutoff)))
    return _rowcount(result)


RECORDS = ("запис", "записи", "записів")

# Registry order is the card's order and the journal line's.
RETENTION_KINDS: tuple[RetentionKind, ...] = (
    RetentionKind(
        code="exported_shifts",
        label_uk="Експортовані зміни з явкою і виробітком",
        explain_uk=(
            "Зміна, здана у звіт, разом з її відмітками явки, правками відміток і "
            "виробітком. Чернетки й незакриті зміни не чіпаються ніколи"
        ),
        group=BUSINESS,
        floor=30,
        ceiling=3650,
        default_days=None,
        counted=("експортована зміна", "експортовані зміни", "експортованих змін"),
        unit=("зміна", "зміни", "змін"),
        unit_acc=("зміну", "зміни", "змін"),
        tail=" (з явкою і виробітком)",
        cutoff=_day,
        count=_count_exported,
        purge=_purge_exported,
    ),
    RetentionKind(
        code="attendance_history",
        label_uk="Історія правок явки",
        explain_uk="Хто і коли змінив відмітку явки у табелі",
        group=BUSINESS,
        floor=30,
        ceiling=3650,
        default_days=None,
        counted=(
            "запис історії правок явки",
            "записи історії правок явки",
            "записів історії правок явки",
        ),
        unit=RECORDS,
        unit_acc=RECORDS,
        tail="",
        cutoff=_moment,
        count=_count_history,
        purge=_purge_history,
    ),
    RetentionKind(
        code="worker_journal",
        label_uk="Журнал працівника",
        explain_uk="Записи досьє: посада, права, архів, стажування",
        group=BUSINESS,
        floor=30,
        ceiling=3650,
        default_days=None,
        counted=(
            "запис журналу працівника",
            "записи журналу працівника",
            "записів журналу працівника",
        ),
        unit=RECORDS,
        unit_acc=RECORDS,
        tail="",
        cutoff=_moment,
        count=_count_journal,
        purge=_purge_journal,
    ),
    RetentionKind(
        code="cosmetic_journal",
        label_uk="Косметичні записи журналу дій",
        explain_uk=(
            "Рядки про профіль, паролі та фото. Решта журналу дій вікна не має і "
            "зберігається назавжди"
        ),
        group=BUSINESS,
        floor=7,
        ceiling=3650,
        default_days=None,
        counted=(
            "косметичний запис журналу дій",
            "косметичні записи журналу дій",
            "косметичних записів журналу дій",
        ),
        unit=RECORDS,
        unit_acc=RECORDS,
        tail="",
        cutoff=_moment,
        count=_count_cosmetic,
        purge=_purge_cosmetic,
    ),
    RetentionKind(
        code="sessions",
        label_uk="Історія сеансів",
        explain_uk=(
            "Завершені сеанси входу, рахуючи від останнього використання пристрою; "
            "активний сеанс не видаляється"
        ),
        group=TECHNICAL,
        floor=7,
        ceiling=365,
        default_days=30,
        counted=("запис історії сеансів", "записи історії сеансів", "записів історії сеансів"),
        unit=RECORDS,
        unit_acc=RECORDS,
        tail="",
        cutoff=_moment,
        count=_count_sessions,
        purge=_purge_sessions,
    ),
    RetentionKind(
        code="absent_devices",
        label_uk="Зниклі пристрої столів",
        explain_uk="Пристрої столів без принтера, яких не бачили довше за вікно",
        group=TECHNICAL,
        floor=7,
        ceiling=365,
        default_days=30,
        counted=("зниклий пристрій", "зниклі пристрої", "зниклих пристроїв"),
        unit=("пристрій", "пристрої", "пристроїв"),
        unit_acc=("пристрій", "пристрої", "пристроїв"),
        tail="",
        cutoff=_moment,
        count=_count_devices,
        purge=_purge_devices,
    ),
)

KINDS_BY_CODE: dict[str, RetentionKind] = {kind.code: kind for kind in RETENTION_KINDS}


# ---------------------------------------------------------------------------
# Reading the windows
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Effective:
    """One kind's window as it stands: the row, or the default when there is none."""

    days: int | None
    chosen: bool
    changed_at: datetime | None
    changed_by: str | None


async def effective_windows(db: AsyncSession) -> dict[str, Effective]:
    """Every registry kind's window: its row, else its default. A plain SELECT.

    A row of a kind the registry does not know is ignored and named in the log
    -- there is no CHECK on `kind`, and a row left by a kind that was retired
    must not make the night job guess what it meant. A row below its kind's
    floor (written straight into the database: the CHECK allows 1-3650) is
    read at the floor, the direction nothing is lost in.
    """
    rows = (
        await db.execute(
            select(RetentionWindow, Worker.full_name).outerjoin(
                Worker, Worker.id == RetentionWindow.changed_by_id
            )
        )
    ).all()
    found = {row.kind: (row, name) for row, name in rows}
    for code in sorted(set(found) - set(KINDS_BY_CODE)):
        logger.warning(
            f"[ЗБЕРІГАННЯ] retention_windows has a row of an unknown kind «{code}» - ignored"
        )

    windows: dict[str, Effective] = {}
    for kind in RETENTION_KINDS:
        if kind.code not in found:
            windows[kind.code] = Effective(kind.default_days, False, None, None)
            continue
        row, name = found[kind.code]
        days = row.days
        if days is not None and days < kind.floor:
            logger.warning(
                f"[ЗБЕРІГАННЯ] «{kind.code}» = {days} днів, нижче за {kind.floor} - "
                f"діє {kind.floor}"
            )
            days = kind.floor
        windows[kind.code] = Effective(days, True, row.changed_at, name)
    return windows


async def tally(
    db: AsyncSession, kind: RetentionKind, days: int, now: datetime | None = None
) -> Tally:
    """What a window of `days` would remove from `kind` if the night were now."""
    return await kind.count(db, kind.cutoff(days, now or datetime.now(UTC)))


def _tally_dict(found: Tally) -> dict:
    return {
        "rows": found.rows,
        "oldest": found.oldest.isoformat() if found.oldest else None,
        "until": found.until.isoformat(),
    }


async def as_payload(db: AsyncSession, now: datetime | None = None) -> dict:
    """The shape both routes answer with, and the card draws from.

    `tonight` is what the next run would delete under the current window --
    six COUNTs, null for a kind kept forever.
    """
    moment = now or datetime.now(UTC)
    windows = await effective_windows(db)
    kinds = []
    for kind in RETENTION_KINDS:
        window = windows[kind.code]
        tonight = None
        if window.days is not None:
            tonight = _tally_dict(await tally(db, kind, window.days, moment))
        kinds.append(
            {
                "code": kind.code,
                "label": kind.label_uk,
                "explain": kind.explain_uk,
                "group": kind.group,
                "floor": kind.floor,
                "ceiling": kind.ceiling,
                "default_days": kind.default_days,
                "days": window.days,
                "changed_at": window.changed_at.isoformat() if window.changed_at else None,
                "changed_by": window.changed_by,
                "unit": list(kind.unit),
                "unit_acc": list(kind.unit_acc),
                "tonight": tonight,
            }
        )
    return {"kinds": kinds, "night_at": NIGHT_AT}


def kind_of(code: str) -> RetentionKind:
    kind = KINDS_BY_CODE.get(code)
    if kind is None:
        raise ValidationError(UNKNOWN_KIND.format(codes=code))
    return kind


def check_days(kind: RetentionKind, days: int | None) -> None:
    """«Назавжди» is always allowed; a number must lie inside the kind's own bounds."""
    if days is not None and not kind.floor <= days <= kind.ceiling:
        raise ValidationError(
            OUT_OF_BOUNDS.format(label=kind.label_uk, floor=kind.floor, ceiling=kind.ceiling)
        )


async def preview(db: AsyncSession, code: str, days: int) -> dict:
    """What a window not yet saved would reach: the number the confirm shows."""
    kind = kind_of(code)
    check_days(kind, days)
    return _tally_dict(await tally(db, kind, days))


# ---------------------------------------------------------------------------
# Changing them
# ---------------------------------------------------------------------------


def days_words(days: int | None) -> str:
    return "назавжди" if days is None else f"{days} {plural(days, 'день', 'дні', 'днів')}"


def _move_words(was: int | None, now: int | None) -> str:
    """«назавжди → 60 днів», «30 → 90 днів», «60 днів → назавжди».

    The unit is written once, after the last number in the pair.
    """
    if now is None:
        return f"{days_words(was)} → назавжди"
    return f"{'назавжди' if was is None else was} → {days_words(now)}"


async def set_windows(
    db: AsyncSession, changes: list[tuple[str, int | None]], actor: Worker
) -> dict:
    """Change one window or several. A kind not named is left where it is.

    Every change is checked before the first write, so a refused second kind
    cannot leave the first one applied. A kind whose value did not move is not
    written. A move back to the default still writes a row: a choice is
    journaled, a default is not.
    """
    unknown = sorted({code for code, _ in changes} - set(KINDS_BY_CODE))
    if unknown:
        raise ValidationError(UNKNOWN_KIND.format(codes=", ".join(unknown)))
    wanted: dict[str, int | None] = {}
    for code, days in changes:
        check_days(KINDS_BY_CODE[code], days)
        wanted[code] = days

    before = await effective_windows(db)
    moved = [
        (kind, before[kind.code].days, wanted[kind.code])
        for kind in RETENTION_KINDS
        if kind.code in wanted and wanted[kind.code] != before[kind.code].days
    ]
    if not moved:
        return {**await as_payload(db), "changed": False}

    for kind, _, days in moved:
        await db.execute(
            pg_insert(RetentionWindow)
            .values(kind=kind.code, days=days, changed_by_id=actor.id, changed_at=func.now())
            .on_conflict_do_update(
                index_elements=[RetentionWindow.kind],
                set_={"days": days, "changed_by_id": actor.id, "changed_at": func.now()},
            )
        )

    wording = "; ".join(f"«{kind.label_uk}» {_move_words(was, now)}" for kind, was, now in moved)
    db.add(
        AdminActionLog(
            admin_name=actor.full_name,
            action_type=JOURNAL_ACTION,
            description=f"Зберігання даних: {wording}",
        )
    )
    await db.flush()
    return {**await as_payload(db), "changed": True}
