"""The monthly pass over the action journal, and nothing else.

`purge_cosmetic_entries` is the whole module now, and it is a rule rather than a
power: it can only ever touch rows the DATABASE has marked cosmetic
(`admin_action_logs.keep_forever`, a generated column), and only those older
than `retention_settings.cosmetic_journal_days`. It cannot be told to delete
anything else, because it does not take an argument. It writes a journal line
about what it did, and that line is itself «Журнал» — not cosmetic, and kept
forever.

**Deleting one line by hand is gone («Р-9», owner 20.09.2026.)** `delete_entry`
stood beside the purge here as the named exception: one row, by id, by a holder
of `DELETE_ACTION_LOGS`, on any row including `keep_forever` ones, for the line
that should never have been written. The owner's instruction is that no line
comes out of the journal at all, and one hand-removable row is one more way for
a record to be wrong than a record should have. What the purge does stands: it
is a retention window over rows the schema itself calls cosmetic, not a choice
anybody makes about a particular line.
"""

from datetime import timedelta

from sqlalchemy import delete, func, select

from core.logger import logger
from core.timeutils import now_kyiv
from database.config import AsyncSessionLocal
from database.models import AdminActionLog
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
