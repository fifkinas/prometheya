"""What one person has asked to hear about, and the filter every emitter runs.

«К-N17» (owner, 11.09.2026). The shape is `services/ui_settings.py` exactly —
read, save, and the shipped default stated here as well as on the columns,
because a person who has never opened the tab has no row at all and must still
get an answer. The answer for them is «усі, нічого не вимкнено», which is what
the plant already had the day before this landed: no row, no change. One
function builds that answer and every exit returns it, so changing what the
plant ships is one edit rather than four.

The rule, in one place so that the routes, the screen and twenty emitters
cannot each grow their own version of it:

* a NEVER-MUTABLE kind is always delivered. That is what keeps «вимкнено» from
  being a lie — the 2FA message, a password reset, the answer to your own ask,
  your shift closed for you while you pressed nothing, and a background job
  that failed. Neither the mode nor the muted list touches them;
* `off` delivers nothing else at all;
* `important` delivers the important kinds and stops the routine ones;
* `all` delivers everything;
* on top of the mode, `muted_kinds` silences the individual kinds the person
  turned off — in every mode, since an important kind may be one somebody has
  deliberately switched off by name.

Eligibility is NOT checked here. Who an audience is remains the emitter's
decision, derived from a right (`core/notification_kinds.py` names which); this
file only ever removes people from a list somebody else built. It is the WRITE
that refuses an ineligible kind, where there is a person to answer.
"""

from collections.abc import Iterable

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from core.notification_kinds import IMPORTANT, NOTIFICATION_KINDS, is_eligible, kind
from core.permissions import Permission
from database.models import Worker, WorkerNotificationPrefs

# The state of an account that has never opened the tab. Stated here as well as
# in the column defaults, and the two have to agree — the alternative is a
# missing row travelling to the screen as «вимкнено» for somebody who has never
# touched it.
#
# Two values rather than one dict literal, because each reader needs a
# different part: the two exits return the whole answer, the filter needs the
# pair to fall back on. `_shipped()` is the only thing that assembles the dict,
# and it builds a FRESH list every time — one shared default list handed to two
# callers is a single `append` away from a preference nobody ever saved.
DEFAULT_MODE = "all"
DEFAULT_MUTED: tuple[str, ...] = ()

MODES = ("all", "important", "off")


def _shipped() -> dict:
    """The answer for an account with no row, built new for each caller."""
    return {"mode": DEFAULT_MODE, "muted_kinds": list(DEFAULT_MUTED)}


async def read(db: AsyncSession, worker_id: int) -> dict:
    """This person's preference, or the shipped one if they have never saved."""
    row = await db.get(WorkerNotificationPrefs, worker_id)
    if row is None:
        return _shipped()
    return {"mode": row.mode, "muted_kinds": sorted(row.muted_kinds or [])}


async def save(
    db: AsyncSession,
    worker_id: int,
    *,
    mode: str | None = None,
    muted_kinds: list[str] | None = None,
) -> dict:
    """Write what this request named, leaving the other half alone.

    `None` means «not in this request» rather than «reset it»: the screen saves
    the mode when the segmented choice moves and the list when a switch moves,
    and neither may wipe the other on the way past.

    An upsert (invariant 8), like `ui_settings.save`: the first save from two
    open tabs would otherwise be a duplicate key on a primary key.
    """
    changes: dict[str, object] = {}
    if mode is not None:
        changes["mode"] = mode
    if muted_kinds is not None:
        # Sorted and de-duplicated, so the column is a set in everything but
        # name and two screens that saved the same switches compare equal.
        changes["muted_kinds"] = sorted(set(muted_kinds))
    if not changes:
        return await read(db, worker_id)

    statement = pg_insert(WorkerNotificationPrefs).values(worker_id=worker_id, **changes)
    await db.execute(
        statement.on_conflict_do_update(
            index_elements=[WorkerNotificationPrefs.worker_id],
            set_={**changes, "updated_at": func.now()},
        )
    )
    # populate_existing for the same reason the settings service gives: this
    # session may already hold the row from the read that drew the screen, and
    # the identity map would answer with the value just changed away from.
    row = await db.get(WorkerNotificationPrefs, worker_id, populate_existing=True)
    if row is None:  # pragma: no cover - the upsert above just wrote it
        return _shipped()
    return {"mode": row.mode, "muted_kinds": sorted(row.muted_kinds or [])}


def allowed(code: str, mode: str, muted: Iterable[str]) -> bool:
    """The whole rule, on values rather than on rows, so it can be tested alone.

    An unknown code is delivered. A kind this release does not know is a kind
    nobody could have been offered a switch for, and inventing silence for it
    would mean a release that renames a code goes quiet on the plant.
    """
    entry = kind(code)
    if entry is None:
        return True
    if not entry.mutable:
        return True
    if mode == "off":
        return False
    if mode == "important" and entry.importance != IMPORTANT:
        return False
    return code not in set(muted)


async def _preferences(db: AsyncSession, worker_ids: Iterable[int]) -> dict[int, tuple[str, list]]:
    """Mode and muted list per worker id, for the ids that have a row at all."""
    ids = [i for i in worker_ids if i is not None]
    if not ids:
        return {}
    rows = await db.execute(
        select(
            WorkerNotificationPrefs.worker_id,
            WorkerNotificationPrefs.mode,
            WorkerNotificationPrefs.muted_kinds,
        ).where(WorkerNotificationPrefs.worker_id.in_(ids))
    )
    return {row[0]: (row[1], list(row[2] or [])) for row in rows.all()}


async def filter_workers(db: AsyncSession, code: str, workers: Iterable[Worker]) -> list[Worker]:
    """The rows, out of an audience somebody else chose, that still receive it.

    One query for the whole audience rather than one per person: these run in
    background jobs where the audience is every manager in the plant.
    """
    people = list(workers)
    if not people:
        return []
    prefs = await _preferences(db, [w.id for w in people])
    return [w for w in people if allowed(code, *prefs.get(w.id, (DEFAULT_MODE, DEFAULT_MUTED)))]


async def filter_chats(db: AsyncSession, code: str, workers: Iterable[Worker]) -> set[str]:
    """The chat ids of the audience that still receives this kind.

    What almost every emitter calls, because what almost every emitter already
    had in hand is a list of `Worker` rows and a set comprehension over their
    `tg_chat_id`. Replacing that comprehension with this call is the whole of
    the change at a call site.
    """
    kept = await filter_workers(db, code, workers)
    return {w.tg_chat_id for w in kept if w.tg_chat_id}


async def filter_chat_ids(db: AsyncSession, code: str, chat_ids: Iterable[str]) -> set[str]:
    """The same answer for an emitter that holds chat ids and no rows.

    Three of them select `Worker.tg_chat_id` directly — the audience is a rank
    ladder there, not a right — and one sends to a single person's chat. They
    get the same filter without being rewritten around it.

    A chat id that matches no worker is KEPT: it belongs to nobody this filter
    can have a preference for, and dropping it would turn an unreadable row
    into silence.
    """
    wanted = {c for c in chat_ids if c}
    if not wanted:
        return set()
    rows = await db.execute(select(Worker).where(Worker.tg_chat_id.in_(wanted)))
    people = list(rows.scalars().all())
    kept = await filter_workers(db, code, people)
    known = {w.tg_chat_id for w in people if w.tg_chat_id}
    return (wanted - known) | {w.tg_chat_id for w in kept if w.tg_chat_id}


def refusal(code: str, permissions: set[Permission]) -> str | None:
    """Why this person may not mute this kind, in the words they will read.

    None means the mute is allowed. The sentences live here rather than in the
    router because they are the other half of the catalogue — each one names
    the rule that refused and what to do about it, and a screen that has been
    open since before a rights change is the ordinary way to meet them.
    """
    entry = kind(code)
    if entry is None:
        return f"Невідоме сповіщення «{code}» — оновіть сторінку і спробуйте ще раз."
    if not entry.mutable:
        return (
            f"Сповіщення «{entry.label_uk}» надходить завжди — його не можна вимкнути. "
            "Зніміть його зі списку вимкнених і збережіть ще раз."
        )
    if not is_eligible(entry, permissions):
        return (
            f"Сповіщення «{entry.label_uk}» вам не надходить — вимикати нема чого. "
            "Зніміть його зі списку вимкнених і збережіть ще раз."
        )
    return None


def catalogue(permissions: set[Permission]) -> list[dict]:
    """The switches to draw for somebody holding these rights.

    Every kind is answered for, eligible or not, because the screen has to be
    able to say «це вам не надходить» rather than quietly draw a shorter list
    — and because the PUT refuses a mute on a kind the person is not eligible
    for, which is a rule the screen must be able to explain.
    """
    return [
        {
            "code": entry.code,
            "label_uk": entry.label_uk,
            "importance": entry.importance,
            "mutable": entry.mutable,
            "eligible": is_eligible(entry, permissions),
        }
        for entry in NOTIFICATION_KINDS
    ]
