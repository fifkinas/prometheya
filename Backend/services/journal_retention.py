"""The monthly pass over the action journal, and deleting one line by hand.

Two different powers, deliberately in one file so the difference is on one
screen:

`purge_cosmetic_entries` is the rule — it can only ever touch rows the DATABASE
has marked cosmetic (`admin_action_logs.keep_forever`, a generated column), and
only those older than `retention_settings.cosmetic_journal_days`. It cannot be
told to delete anything else, because it does not take an argument.

`delete_entry` is the exception — one row, named by id, by a person holding
`DELETE_ACTION_LOGS`, which is seeded to «Програміст» and to nobody else. It
works on any row, `keep_forever` included, and that is the point: it exists for
the line that should never have been written, not for tidying up.

Both write a journal line about what they did. A journal that can lose rows
without saying so is not a journal, and the line they write is itself
«Журнал» — not cosmetic, and therefore kept forever.
"""

from datetime import timedelta

from fastapi import HTTPException
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from core.logger import logger
from core.timeutils import now_kyiv, to_kyiv
from database.config import AsyncSessionLocal
from database.models import AdminActionLog, Worker
from services import retention_settings

# The action type both of them write under. Not in COSMETIC_ACTIONS, so the
# record of a deletion outlives everything it recorded the deletion of.
JOURNAL_ACTION = "Журнал"


async def purge_cosmetic_entries() -> int:
    """Removes cosmetic journal entries older than the plant's own window.

    «Журнал целиком не чистится никогда» (the owner, 27.08.2026). What goes is
    a replaced photograph, a corrected telephone number, a reset password —
    together more than a third of the plant's journal, and the reason a
    question like «що сталося у серпні» has no readable answer.

    The rest is kept forever, and «the rest» is the default: `keep_forever` is
    computed from the action type by the database, so a kind of entry invented
    next year is safe without anybody having remembered this file.

    Returns how many rows went, for the log.
    """
    async with AsyncSessionLocal() as db:
        try:
            # Read from the row on every run («К-N5», 11.09.2026), so a window
            # changed in «Система» applies on the next pass rather than on the
            # next deploy. `COSMETIC_RETENTION_DAYS` is what that row was
            # seeded with and what a database without one falls back to.
            days = (await retention_settings.windows(db)).cosmetic_journal_days
            cutoff = now_kyiv() - timedelta(days=days)
            # Counted before it is deleted, and by the same predicate: the
            # rowcount of a DELETE would do, but the count is also what the
            # journal line says, and reading it from the statement that
            # produced it is what keeps the two from disagreeing.
            removed = int(
                (
                    await db.execute(
                        select(func.count())
                        .select_from(AdminActionLog)
                        .where(
                            AdminActionLog.keep_forever.is_(False),
                            AdminActionLog.timestamp < cutoff,
                        )
                    )
                ).scalar_one()
            )
            if not removed:
                return 0

            await db.execute(
                delete(AdminActionLog).where(
                    AdminActionLog.keep_forever.is_(False),
                    AdminActionLog.timestamp < cutoff,
                )
            )
            db.add(
                AdminActionLog(
                    admin_name="Система",
                    action_type=JOURNAL_ACTION,
                    description=(
                        f"Щомісячне очищення: видалено косметичних записів — {removed} "
                        f"(старших за {days} днів)"
                    ),
                )
            )
            await db.commit()
            logger.info("[ЖУРНАЛ] Purged %d cosmetic entries", removed)
            return removed
        except Exception:
            await db.rollback()
            logger.exception("[ЖУРНАЛ] Failed to purge cosmetic entries")
            raise


async def delete_entry(db: AsyncSession, entry_id: int, actor: Worker) -> dict:
    """Deletes one journal line, and writes down that it did.

    The replacement line names the id, the type, the author and the day — and
    deliberately NOT the description. Keeping the text would make the deletion
    a no-op with extra steps; keeping everything around it is what lets somebody
    reading the journal next year see that a line was here and go and ask.
    """
    entry = (
        await db.execute(select(AdminActionLog).where(AdminActionLog.id == entry_id))
    ).scalar_one_or_none()
    if entry is None:
        raise HTTPException(status_code=404, detail="Запис журналу не знайдено")

    # A deletion record that can itself be deleted is a loop with no bottom.
    # One step is refused rather than the whole chain: nothing stops the holder
    # of this right from deleting the record of an OLDER deletion, and that is
    # accepted — what is refused is the tidy-up-your-own-tracks move.
    if entry.action_type == JOURNAL_ACTION:
        raise HTTPException(
            status_code=409,
            detail="Це запис про видалення — його видалити не можна",
        )

    when = to_kyiv(entry.timestamp).strftime("%d.%m.%Y") if entry.timestamp else "без дати"
    marker = AdminActionLog(
        admin_name=actor.full_name,
        action_type=JOURNAL_ACTION,
        description=(
            f"Видалено запис журналу №{entry.id}: «{entry.action_type}», "
            f"автор {entry.admin_name}, {when}"
        ),
    )
    await db.delete(entry)
    db.add(marker)
    await db.commit()
    logger.info("[ЖУРНАЛ] %s deleted entry %d", actor.full_name, entry_id)
    return {"deleted_id": entry_id}
