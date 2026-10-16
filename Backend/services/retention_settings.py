"""How long the plant keeps its technical records, and who may change it.

«К-N5» (owner, 11.09.2026) moved four retention windows out of Python
constants and the environment into `retention_settings`: one row, `id = 1`,
seeded by `a4c6e8f1d257` with the values the code ran on that morning.

«Ш-1» (owner, 16.10.2026) took three of them away again, in his words:
«журнал на сайті повний, абсолютно повний; нічого не видаляється».
Shifts with their
attendance and output, the dossier's journal with `attendance_history`, and
the action journal's cosmetic lines are kept for all time, so they have no
window and no nightly purge. The columns `shift_days`, `worker_journal_days`
and `cosmetic_journal_days` stay in the table, unread and unwritten, until the
next migration bundle drops them; a PUT naming one of them is refused as an
unknown setting. ONE window is left, `session_history_days`: finished device
sessions, a technical record.

Two readers, deliberately different:

  * `get_settings` is the `export_settings.py` shape — get-or-seed, for the
    two routes. It may write, so it belongs inside a request's transaction.
  * `windows` is what the sessions purge calls: one SELECT, no write, and a
    fallback to the constant the row was seeded FROM when there is no row at
    all. A cleanup must never be the thing that creates a settings row, and it
    must never decline to run because one is missing.

Backup keep-days stay in the environment: the backup job runs before the
application is up and cannot read this table (question 10).
"""

from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from core.errors import ValidationError
from core.logger import logger
from database.models import AdminActionLog, RetentionSettings, Worker

# The action type the journal line is written under. Not in COSMETIC_ACTIONS,
# so a change to a retention window outlives every window it changed.
JOURNAL_ACTION = "Система"

# Each window's bounds and the sentence a value outside them is refused with.
#
# The sentence is the one `main.CONSTRAINT_MESSAGES` carries for the CHECK on
# this column, repeated here rather than imported because `main`
# imports the routers and the routers import this module. A test asserts the
# two copies are the same string, which is what keeps them from drifting —
# the person who reads a refusal must not be able to tell whether it came
# from the service or from PostgreSQL.
#
# The card keeps no copy at all: `as_dict` serves this table beside the values,
# so a floor moved by a later migration reaches the browser with the next GET.
#
# One entry since «Ш-1» (16.10.2026): the three business windows are gone, and
# a key missing here is what `set_windows` refuses by name.
FIELD_BOUNDS: dict[str, tuple[int, int, str]] = {
    "session_history_days": (7, 365, "Історія сеансів — від 7 до 365 днів"),
}

# What each window is called in the journal line. Lower case: they are read
# inside a sentence, never on their own.
FIELD_LABELS: dict[str, str] = {
    "session_history_days": "історія сеансів",
}


@dataclass(frozen=True)
class RetentionWindows:
    """The window as the sessions purge needs it: days, already an integer."""

    session_history_days: int


def _fallbacks() -> RetentionWindows:
    """The window the code ran on before the row existed.

    Imported inside the function because `session_cleanup` imports this
    module: by the time anything calls this it is loaded, while at import time
    it is halfway through loading. The constant stays where it is rather than
    moving here — it is what the migration seeded the row from.
    """
    from services.session_cleanup import HISTORY

    return RetentionWindows(session_history_days=HISTORY.days)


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
    """What the sessions purge measures its cutoff from.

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

    return RetentionWindows(session_history_days=row.session_history_days)


def _validate(field: str, days: int) -> None:
    low, high, message = FIELD_BOUNDS[field]
    if not low <= days <= high:
        raise ValidationError(message)


async def set_windows(db: AsyncSession, changes: dict[str, int], actor: Worker) -> dict:
    """Change the window. An omitted one is left where it is.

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
