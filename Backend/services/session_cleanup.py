"""The 03:10 pass over `worker_sessions` (registered in scheduler_service).

The device list is a record as much as a control: «цей телефон вийшов о 14:20»
is the answer somebody asking about a strange login actually needs, so a row is
never deleted to end a session -- `revoked_at` is stamped instead, and the row
stays readable.

That only works if something eventually clears the ones nobody will ever read
again. Ninety days after the cookie behind a row could not have worked anyway
is long past any question a person is still asking, and an order of magnitude
beyond the longest cookie this system mints, so nothing live is ever in range.
"""

from core.logger import logger
from core.sessions import prune_expired
from database.config import AsyncSessionLocal


async def cleanup_old_sessions() -> None:
    """Delete session rows whose cookie died more than ninety days ago."""
    async with AsyncSessionLocal() as db:
        removed = await prune_expired(db)
        await db.commit()

    # Logged only when it did something. This runs every night and will find
    # nothing for the first three months; a nightly «видалено 0» line teaches
    # whoever reads app.log to skip the job's name, which is the opposite of
    # what a log line is for.
    if removed:
        logger.info("[СЕСІЇ] Видалено застарілих записів про пристрої: %s", removed)
