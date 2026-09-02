"""The 03:10 pass over `worker_sessions` (registered in scheduler_service).

The device list is a record as much as a control: «цей телефон вийшов о 14:20»
is the answer somebody asking about a strange login actually needs, so a row is
never deleted to end a session -- `revoked_at` is stamped instead, and the row
stays readable.

That only works if something eventually clears the ones nobody will ever read
again. The owner, 29.08.2026: «оставь историю последних 30 дней». A month is
about as far back as anybody asks, and it is measured from the last time the
device was actually used, not from the day its cookie happened to expire.
"""

from datetime import timedelta

from core.logger import logger
from core.sessions import prune_expired
from database.config import AsyncSessionLocal

# Named here rather than left to the default, because this job is where the
# plant's retention is decided and the number should be readable next to it.
HISTORY = timedelta(days=30)


async def cleanup_old_sessions() -> None:
    """Delete finished sessions last used more than thirty days ago."""
    async with AsyncSessionLocal() as db:
        removed = await prune_expired(db, older_than=HISTORY)
        await db.commit()

    # Logged only when it did something. This runs every night and will find
    # nothing for the first month; a nightly «видалено 0» line teaches whoever
    # reads app.log to skip the job's name, which is the opposite of what a log
    # line is for.
    if removed:
        logger.info("[СЕСІЇ] Видалено застарілих записів про пристрої: %s", removed)
