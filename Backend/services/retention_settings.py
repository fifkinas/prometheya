"""How long the plant keeps what it deletes on a clock, and who may change it.

«К-N5» (owner, 11.09.2026). Four retention windows were a Python constant or
an environment variable, so changing one was a deploy — and one of them,
`SHIFT_RETENTION_DAYS`, was an environment variable a runbook still told
people to set. They live in `retention_settings` now: one row, `id = 1`,
seeded by `a4c6e8f1d257` with the values the code ran on that morning, so the
deploy changed nothing.

Two readers, deliberately different:

  * `get_settings` is the `export_settings.py` shape — get-or-seed, for the
    two routes. It may write, so it belongs inside a request's transaction.
  * `windows` is what the four nightly purges call: one SELECT, no write, and
    a fallback to the constants the row was seeded FROM when there is no row
    at all. A cleanup must never be the thing that creates a settings row, and
    it must never decline to run because one is missing.

What is NOT here is the point of the card that edits it. Payroll facts, the
journal's `keep_forever` rows, stock movements, catalogue photos and models,
and worker requests have no window and no column, so no value written here can
shorten them. Backup keep-days stay in the environment: the backup job runs
before the application is up and cannot read this table (question 10).
"""

from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from core.errors import ValidationError
from core.journal_policy import COSMETIC_RETENTION_DAYS, WORKER_JOURNAL_RETENTION_DAYS
from core.logger import logger
from database.models import AdminActionLog, RetentionSettings, Worker

# The action type the journal line is written under. Not in COSMETIC_ACTIONS,
# so a change to a retention window outlives every window it changed.
JOURNAL_ACTION = "Система"

# Each window's bounds and the sentence a value outside them is refused with.
#
# The sentences are the ones `main.CONSTRAINT_MESSAGES` carries for the five
# CHECKs on this table, repeated here rather than imported because `main`
# imports the routers and the routers import this module. A test asserts the
# two copies are the same string, which is what keeps them from drifting —
# the person who reads a refusal must not be able to tell whether it came
# from the service or from PostgreSQL.
#
# The card keeps no copy at all: `as_dict` serves this table beside the values,
# so a floor moved by a later migration reaches the browser with the next GET.
FIELD_BOUNDS: dict[str, tuple[int, int, str]] = {
    "shift_days": (30, 3650, "Зміни зберігаються щонайменше 30 днів"),
    "worker_journal_days": (30, 3650, "Журнал працівника зберігається щонайменше 30 днів"),
    "cosmetic_journal_days": (7, 3650, "Косметичні записи журналу — щонайменше 7 днів"),
    "session_history_days": (7, 365, "Історія сеансів — від 7 до 365 днів"),
}

# What each window is called in the journal line. Lower case: they are read
# inside a sentence, never on their own.
FIELD_LABELS: dict[str, str] = {
    "shift_days": "зміни",
    "worker_journal_days": "журнал працівника",
    "cosmetic_journal_days": "косметичні записи журналу",
    "session_history_days": "історія сеансів",
}


@dataclass(frozen=True)
class RetentionWindows:
    """The four windows as the purges need them: days, already integers."""

    shift_days: int
    worker_journal_days: int
    cosmetic_journal_days: int
    session_history_days: int


def _fallbacks() -> RetentionWindows:
    """The windows the code ran on before the row existed.

    Imported inside the function because `shift_cleanup` and `session_cleanup`
    import this module: by the time anything calls this they are loaded, while
    at import time one of them is halfway through loading. The constants stay
    where they are rather than moving here — they are what the migration
    seeded the row from, and `tests/test_k_schema.py` pins the seed to them.
    """
    from services.session_cleanup import HISTORY
    from services.shift_cleanup import SHIFT_RETENTION_DAYS

    return RetentionWindows(
        shift_days=SHIFT_RETENTION_DAYS,
        worker_journal_days=WORKER_JOURNAL_RETENTION_DAYS,
        cosmetic_journal_days=COSMETIC_RETENTION_DAYS,
        session_history_days=HISTORY.days,
    )


async def get_settings(db: AsyncSession) -> RetentionSettings:
    """The single retention row, created if this database has never had one.

    Same shape and same reasoning as `export_settings.get_settings`: the
    migration seeds it, so in the plant it always exists, and the upsert is
    for a schema built straight from the models — a test database, an empty
    stack. The seeded values are the column defaults, which are the same
    numbers the migration wrote.
    """
    await db.execute(
        pg_insert(RetentionSettings).values(id=1).on_conflict_do_nothing(index_elements=["id"])
    )
    settings = await db.get(RetentionSettings, 1)
    assert settings is not None  # noqa: S101 — just inserted if it was missing
    return settings


async def windows(db: AsyncSession) -> RetentionWindows:
    """What the four nightly purges measure their cutoffs from.

    A plain SELECT: this runs inside a cleanup's own transaction, and a
    cleanup that silently created a settings row would make «хто це змінив»
    unanswerable for a value nobody ever set. A missing row falls back to the
    constants and says so in the log, because a night without a purge is worse
    than a night purged by the numbers the plant was already running on.
    """
    row = (
        await db.execute(select(RetentionSettings).where(RetentionSettings.id == 1))
    ).scalar_one_or_none()

    if row is None:
        logger.warning(
            "[ЗБЕРІГАННЯ] retention_settings has no row 1 — falling back to the code's own windows"
        )
        return _fallbacks()

    return RetentionWindows(
        shift_days=row.shift_days,
        worker_journal_days=row.worker_journal_days,
        cosmetic_journal_days=row.cosmetic_journal_days,
        session_history_days=row.session_history_days,
    )


def _validate(field: str, days: int) -> None:
    low, high, message = FIELD_BOUNDS[field]
    if not low <= days <= high:
        raise ValidationError(message)


async def set_windows(db: AsyncSession, changes: dict[str, int], actor: Worker) -> dict:
    """Change one window or several. An omitted one is left where it is.

    Every value is checked against its CHECK's own range before anything is
    written, and refused with the sentence that CHECK carries: a 422 naming
    the floor is an answer the person can act on, where a constraint violation
    surfacing as a 500 is not. The whole payload is checked before the first
    assignment, so a refused second field cannot leave the first one applied.
    """
    unknown = set(changes) - set(FIELD_BOUNDS)
    if unknown:
        raise ValidationError(f"Невідоме налаштування зберігання: {', '.join(sorted(unknown))}")

    for field, days in changes.items():
        _validate(field, days)

    settings = await get_settings(db)
    changed = {
        field: (getattr(settings, field), days)
        for field, days in changes.items()
        if getattr(settings, field) != days
    }
    if not changed:
        return _answer(settings, changed=False)

    for field, (_, days) in changed.items():
        setattr(settings, field, days)

    # Old → new for each window that moved, in the order the card draws them.
    # What it was is the half the screen cannot answer later, and a retention
    # window is read months afterwards by somebody asking why a record is gone.
    wording = ", ".join(
        f"{FIELD_LABELS[field]} {was} → {now} дн."
        for field, (was, now) in sorted(
            changed.items(), key=lambda pair: list(FIELD_BOUNDS).index(pair[0])
        )
    )
    db.add(
        AdminActionLog(
            admin_name=actor.full_name,
            action_type=JOURNAL_ACTION,
            description=f"Зберігання даних: {wording}",
        )
    )
    return _answer(settings, changed=True)


def as_dict(settings: RetentionSettings) -> dict:
    """The shape both routes answer with, and the card draws from.

    The bounds go down with the values so the browser holds no copy of them:
    it draws each field's range from `bounds[field]` and refuses with the same
    sentence PostgreSQL would. The PUT answers in this shape too — the card
    writes the answer straight into its cache, and an answer without the bounds
    would blank the ranges the moment somebody saved.
    """
    return {
        **{field: int(getattr(settings, field)) for field in FIELD_BOUNDS},
        "bounds": {
            field: {"min": low, "max": high, "message": message}
            for field, (low, high, message) in FIELD_BOUNDS.items()
        },
    }


def _answer(settings: RetentionSettings, changed: bool) -> dict:
    return {**as_dict(settings), "changed": changed}
