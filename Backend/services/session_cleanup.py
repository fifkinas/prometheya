"""The 03:10 pass over `worker_sessions` and `station_devices` (registered in
scheduler_service).

The device list is a record as much as a control: «цей телефон вийшов о 14:20»
is the answer somebody asking about a strange login actually needs, so a row is
never deleted to end a session -- `revoked_at` is stamped instead, and the row
stays readable.

That only works if something eventually clears the ones nobody will ever read
again. The owner, 29.08.2026: «оставь историю последних 30 дней». A month is
about as far back as anybody asks, and it is measured from the last time the
device was actually used, not from the day its cookie happened to expire.

Since «С-2» (27.09.2026) the same pass forgets the station devices that have
been absent for `device_admin.DEVICE_FORGET_DAYS` and hang on no printer card:
a scanner moved to another port leaves its old row behind, and a hundred PCs
would otherwise keep every port ever used. The job's name in the scheduler,
«Очищення записів про пристрої», now means both.
"""

from datetime import timedelta

from core.logger import logger
from core.sessions import prune_expired
from database.config import AsyncSessionLocal
from services import retention_settings
from services.device_admin import forget_absent_devices

# What this job ran on until «К-N5» (owner, 11.09.2026), and now the seed
# behind it: the window is `retention_settings.session_history_days`,
# a4c6e8f1d257 seeded that column from this value, and a database with no
# settings row falls back to it.
HISTORY = timedelta(days=30)


async def cleanup_old_sessions() -> None:
    """Delete finished sessions unused for longer than the plant's window.

    The window is read on every run rather than held from start-up: it is a
    row somebody edits in «Система», and a job that cached it would go on
    forgetting devices at thirty days until the next deploy.
    """
    async with AsyncSessionLocal() as db:
        days = (await retention_settings.windows(db)).session_history_days
        removed = await prune_expired(db, older_than=timedelta(days=days))
        forgotten = await forget_absent_devices(db)
        await db.commit()

    # Logged only when it did something. This runs every night and will find
    # nothing for the first month; a nightly «видалено 0» line teaches whoever
    # reads app.log to skip the job's name, which is the opposite of what a log
    # line is for.
    if removed:
        logger.info("[СЕСІЇ] Видалено застарілих записів про пристрої: %s", removed)
    if forgotten:
        logger.info("[ПРИСТРОЇ] Забуто пристроїв ПК столів, відсутніх понад місяць: %s", forgotten)
