"""Reading the administrative action log back.

Every service in the panel writes `AdminActionLog` rows; this is the one place
that reads them. Both «Журнал» and the «Що змінилося» card on «Огляд» draw the
same rows under the same query key.
"""

from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession

from database.models import (
    AdminActionLog,
)
from services.director_common import to_kyiv_time


async def get_action_logs(db: AsyncSession, limit: int = 500) -> list[dict]:
    """The administrative trail, newest first.

    500 rather than 50 on the owner's instruction (21.08.2026): fifty entries
    is one busy morning, so the journal answered «what happened today» and
    nothing older. The tabs and the search box are the client's — half a
    thousand rows filter in a browser faster than a round trip, and every
    keystroke would otherwise be a query against a table that only grows.
    """
    res = await db.execute(
        select(AdminActionLog).order_by(desc(AdminActionLog.timestamp)).limit(limit)
    )
    logs = res.scalars().all()
    return [
        {
            # Included so the audit list has a stable React key — it used to be
            # keyed by array index, and the list is ordered newest-first, so
            # every new entry shifted every key.
            "id": log.id,
            "admin": log.admin_name,
            "action": log.action_type,
            "desc": log.description,
            "time": to_kyiv_time(log.timestamp).strftime("%d.%m %H:%M") if log.timestamp else "-",
            # The same instant, machine-readable. «21.08 14:31» cannot be
            # searched by year and cannot be regrouped by day; the search box
            # the owner asked for needs both, and the screen keeps rendering
            # the short form above.
            "at": to_kyiv_time(log.timestamp).isoformat() if log.timestamp else None,
        }
        for log in logs
    ]
