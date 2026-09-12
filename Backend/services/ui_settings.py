"""What one person has asked their own screens to look like.

Two routers read this and they read it for the same account: the session check
carries the answers out to every panel on mount, and the settings tab of
«Мій профіль» writes them back. Nobody may read or write anybody else's —
no worker id in any signature here comes from anywhere but `current_user`.

The defaults live in `DEFAULTS` rather than only in the column definitions,
because a person who has never opened the tab has no row at all and must still
get an answer. That means every setting has exactly two places to state its
default — the server default on the column and the entry here — and they have
to agree; the alternative is a NULL travelling to the browser as «off» for a
switch nobody has ever touched.
"""

from sqlalchemy import func
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from database.models import WorkerUiSettings

# What the screens looked like before there was anything to set, which is the
# only honest default: turning something off for everybody is not a migration's
# decision to make.
#
# `show_present` / `show_absent` are the roster's two lists on the foreman's
# attendance tab («К-N11», owner 11.09.2026). Both true is everybody on screen,
# which is what the tab shows with no row here — and the pair is on the account
# rather than in the browser because a shared tablet's `localStorage` would be
# the last foreman's choice, not this one's.
DEFAULTS: dict[str, bool] = {
    "show_employment_tint": True,
    "show_present": True,
    "show_absent": True,
}


async def read(db: AsyncSession, worker_id: int) -> dict[str, bool]:
    """This person's settings, or the shipped ones if they have never saved."""
    row = await db.get(WorkerUiSettings, worker_id)
    if row is None:
        return dict(DEFAULTS)
    return {name: bool(getattr(row, name)) for name in DEFAULTS}


async def save(db: AsyncSession, worker_id: int, **values: bool | None) -> dict[str, bool]:
    """Write the settings this request named, leaving every other one alone.

    `None` means «not in this request» rather than «false», so a screen that
    saves one switch cannot reset the others to their defaults on the way past.

    An upsert (invariant 8) and not a select-then-insert: the first save from
    two tabs at once would otherwise be a duplicate key on a primary key, and
    the row is created by whichever write happens to be first.
    """
    changes = {name: value for name, value in values.items() if value is not None}
    if not changes:
        return await read(db, worker_id)

    statement = pg_insert(WorkerUiSettings).values(worker_id=worker_id, **changes)
    await db.execute(
        statement.on_conflict_do_update(
            index_elements=[WorkerUiSettings.worker_id],
            set_={**changes, "updated_at": func.now()},
        )
    )
    # populate_existing, because this session may already hold the row from the
    # read that drew the switches, and the identity map would otherwise answer
    # with the value the person just changed away from.
    row = await db.get(WorkerUiSettings, worker_id, populate_existing=True)
    if row is None:  # pragma: no cover - the upsert above just wrote it
        return dict(DEFAULTS)
    return {name: bool(getattr(row, name)) for name in DEFAULTS}
