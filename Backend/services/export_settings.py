"""When the day's reports are allowed onto Google Drive.

The owner, 29.08.2026, asked for two things at once: a way to say «not today»
before the evening export runs, and a standing rule for the days of the week
nobody wants a file for.

What this module decides is *only whether the two workbooks are uploaded*.
Everything else the evening export does still happens on a skipped day, and
that is a correctness requirement rather than laziness:

  * the claim `closed → exported` has to run, or the hourly catch-up finds the
    shifts still closed at 18:20 and ships the day anyway, from whatever state
    the timesheet is in by then;
  * the `day_exports` row has to be written, or the next correction of that
    date collides on its revision number;
  * the office print copy is somebody standing at a printer, and nothing about
    Google Drive should reach them.

So a skipped day is a day whose paperwork is complete and whose folder is
quiet, which is what «не заливать на гугл диск» actually asks for.
"""

from datetime import date, timedelta

from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from core.errors import ValidationError
from core.plural import plural
from core.timeutils import today_kyiv
from database.models import AdminActionLog, ExportSettings, Worker

# Monday-first, matching `date.weekday()`, and the labels a Ukrainian screen
# uses for them. The order is the tuple's, so the panel and the service cannot
# disagree about which switch is Sunday.
DAY_FIELDS = (
    "upload_mon",
    "upload_tue",
    "upload_wed",
    "upload_thu",
    "upload_fri",
    "upload_sat",
    "upload_sun",
)
DAY_LABELS = ("пн", "вт", "ср", "чт", "пт", "сб", "нд")

# How long one press may pause the upload for («К-N1», owner 11.09.2026). One
# day is the old «Пропустити сьогодні» expressed as a range; two weeks is the
# ceiling because a pause nobody remembers setting is the failure mode here,
# and a fortnight is the longest anybody has to guess about.
MIN_SKIP_DAYS = 1
MAX_SKIP_DAYS = 14


async def get_settings(db: AsyncSession) -> ExportSettings:
    """The single schedule row, created if this database has never had one.

    Same shape and same reasoning as `payments.payroll_settings`: the migration
    seeds it, so in the plant it always exists, and the upsert is for a schema
    built straight from the models — a test database, an empty stack.
    """
    await db.execute(
        pg_insert(ExportSettings).values(id=1).on_conflict_do_nothing(index_elements=["id"])
    )
    settings = await db.get(ExportSettings, 1)
    assert settings is not None  # noqa: S101 — just inserted if it was missing
    return settings


def _skip_range(settings: ExportSettings) -> tuple[date, date] | None:
    """The pause as a closed range, or None when nothing is paused.

    «К-N1» (owner, 11.09.2026) turned the one-day skip into a range without
    moving the day it starts on: `skip_upload_date` is still the first day, and
    `skip_upload_until` is the last. An end of NULL beside a start reads as that
    single day, which is what every row written before the column meant — the
    migration repairs the pair, and nothing here has to care which era a row
    comes from.
    """
    start = settings.skip_upload_date
    if start is None:
        return None
    return start, settings.skip_upload_until or start


async def upload_blocked_reason(db: AsyncSession, target_date: date) -> str | None:
    """Why this date's reports must not go to Drive, or None if they may.

    The sentence comes back rather than a bare boolean because it ends up in
    the Telegram notice, and «пропущено» has to say which of the two reasons it
    was — a standing weekday rule and a pause look identical from the folder,
    and only one of them will still be true next week.

    A pause longer than a day names the day it ends on, because that is the
    thing somebody reading the evening notice needs: «вимкнено на сьогодні»
    repeated for four evenings running says nothing about when the files come
    back.
    """
    settings = await get_settings(db)

    paused = _skip_range(settings)
    if paused and paused[0] <= target_date <= paused[1]:
        start, end = paused
        if start == end:
            return "вимкнено на сьогодні"
        return f"пауза до {end:%d.%m}"

    if not getattr(settings, DAY_FIELDS[target_date.weekday()]):
        return f"за розкладом ({DAY_LABELS[target_date.weekday()]})"

    return None


async def set_schedule(db: AsyncSession, days: dict[str, bool], actor: Worker) -> dict:
    """Turn upload days on and off. An omitted day is left where it is."""
    unknown = set(days) - set(DAY_FIELDS)
    if unknown:
        raise ValidationError(f"Невідомий день: {', '.join(sorted(unknown))}")

    settings = await get_settings(db)
    changed = {field: value for field, value in days.items() if getattr(settings, field) != value}
    if not changed:
        return _answer(settings, changed=False)

    for field, value in changed.items():
        setattr(settings, field, value)

    # The journal names the days that moved and which way, not the resulting
    # week: «which days do we upload on» is what the screen answers, and what a
    # journal is read for months later is what somebody changed.
    wording = ", ".join(
        f"{DAY_LABELS[DAY_FIELDS.index(field)]} {'увімкнено' if value else 'вимкнено'}"
        for field, value in sorted(changed.items(), key=lambda pair: DAY_FIELDS.index(pair[0]))
    )
    db.add(
        AdminActionLog(
            admin_name=actor.full_name,
            action_type="Вивантаження",
            description=f"Розклад вивантаження на Google Диск: {wording}",
        )
    )
    return _answer(settings, changed=True)


async def set_skip_today(db: AsyncSession, skip: bool, actor: Worker) -> dict:
    """Skip today's upload, or take back whatever pause is running.

    Only today can be skipped, which is why the route takes a boolean rather
    than a date. Skipping a day in the past changes nothing and skipping one in
    the future is a promise this row cannot keep — the person setting it up on
    Monday for Saturday would find it silently forgotten if anybody pressed the
    button in between. A pause of several days is `set_skip_days` below.

    `False` is the one way back out of both («К-N1»): it clears the whole
    range, not only today, because the panel offers it as «Скасувати паузу» and
    a cancel that left the remaining four days in place would be a button that
    lies about what it did.
    """
    settings = await get_settings(db)
    today = today_kyiv()
    paused = _skip_range(settings)

    if skip:
        if paused == (today, today):
            return _answer(settings, changed=False)
        settings.skip_upload_date = today
        settings.skip_upload_until = today
        wording = f"Вивантаження на Google Диск за {today} пропущено"
    else:
        if paused is None:
            return _answer(settings, changed=False)
        start, end = paused
        settings.skip_upload_date = None
        settings.skip_upload_until = None
        wording = (
            f"Скасовано пропуск вивантаження за {start}"
            if start == end
            else f"Скасовано паузу вивантаження {start} — {end}"
        )

    db.add(
        AdminActionLog(
            admin_name=actor.full_name,
            action_type="Вивантаження",
            description=wording,
        )
    )
    return _answer(settings, changed=True)


async def set_skip_days(db: AsyncSession, days: int, actor: Worker) -> dict:
    """Pause the upload for `days` days, starting today.

    The range is closed and starts today for the same reason the one-day skip
    does: a pause somebody sets up on Monday for Saturday is a promise this row
    cannot keep, and a start in the past would be a pause that is already
    partly spent without saying so.

    The ceiling is two weeks. It is not a database CHECK — the CHECK is about
    the pair making sense, and a 60-day pause is a coherent row — but a plant
    that has stopped its own reporting for two months has forgotten it did so,
    and the panel is where that is caught.
    """
    if not MIN_SKIP_DAYS <= days <= MAX_SKIP_DAYS:
        raise ValidationError(f"Пауза — від {MIN_SKIP_DAYS} до {MAX_SKIP_DAYS} днів")

    settings = await get_settings(db)
    start = today_kyiv()
    end = start + timedelta(days=days - 1)
    if _skip_range(settings) == (start, end):
        return _answer(settings, changed=False)

    settings.skip_upload_date = start
    settings.skip_upload_until = end
    # The journal names the range and not the number of days: «на 3 дні» read
    # in November says nothing about which files are missing, and the two dates
    # are what somebody looking for them has to compare against.
    db.add(
        AdminActionLog(
            admin_name=actor.full_name,
            action_type="Вивантаження",
            description=(
                f"Вивантаження на Google Диск призупинено {start} — {end} "
                f"({days} {plural(days, 'день', 'дні', 'днів')})"
            ),
        )
    )
    return _answer(settings, changed=True)


def as_dict(settings: ExportSettings) -> dict:
    """The shape both routes answer with, and the panel draws from."""
    return {
        "days": {field: bool(getattr(settings, field)) for field in DAY_FIELDS},
        # The date itself and not «is today skipped»: a browser left open
        # overnight would otherwise go on showing yesterday's skip as today's.
        # The panel compares it against `today`, which travels with it for the
        # same reason — the plant runs on Kyiv time and the browser may not.
        "skip_upload_date": (
            settings.skip_upload_date.isoformat() if settings.skip_upload_date else None
        ),
        # The last day of the pause, inclusive. NULL beside a start still means
        # that one day, and the panel resolves it the same way `_skip_range`
        # does — so an old row and a new one draw identically.
        "skip_upload_until": (
            settings.skip_upload_until.isoformat() if settings.skip_upload_until else None
        ),
        "today": today_kyiv().isoformat(),
    }


def _answer(settings: ExportSettings, changed: bool) -> dict:
    return {**as_dict(settings), "changed": changed}
