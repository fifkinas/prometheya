"""Two things every part of the director's panel needs.

`to_kyiv_time` is what turns a timestamptz into something a person reads; it
lives here rather than in `core.timeutils` because it also repairs a naive
value by assuming UTC, which the rest of the tree must not start doing.

`assert_day_not_exported` is the rule that a day already on Google Drive is
closed: both timesheet writers ask it before they write, and it is the reason
`reopen_exported_day` exists at all.
"""

from datetime import date, datetime
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from core.errors import ShiftStateError
from database.models import (
    Shift,
)

KYIV_TZ = ZoneInfo("Europe/Kyiv")


async def assert_day_not_exported(db: AsyncSession, work_date: date) -> None:
    """Refuse a timesheet write against a day that has already been exported.

    The 17:40 export uploads the merged report and marks its shifts
    `exported`; from that moment the numbers are a document someone was paid
    from. Every other writer honours this (assert_can_edit_shift, the offline
    replay, close_shift_and_notify) — the three director attendance paths did
    not look at Shift.status at all, and they are gated on VIEW_ALL_LOGS,
    which every foreman holds. Correcting a `closed` day is still fine: that
    is what the override is for, and the export has not run yet.
    """
    res = await db.execute(
        select(Shift.id).where(Shift.date == work_date, Shift.status == "exported").limit(1)
    )
    if res.scalar_one_or_none() is not None:
        raise ShiftStateError(
            f"Табель за {work_date.strftime('%d.%m.%Y')} вже експортовано — зміни неможливі"
        )


def to_kyiv_time(dt: datetime) -> datetime:
    if not dt:
        return None
    return (
        dt.astimezone(KYIV_TZ)
        if dt.tzinfo
        else dt.replace(tzinfo=ZoneInfo("UTC")).astimezone(KYIV_TZ)
    )
