"""The rule every part of the director's panel needs.

`assert_day_not_exported` is the rule that a day already on Google Drive is
closed: both timesheet writers ask it before they write, and it is the reason
`reopen_exported_day` exists at all.
"""

from datetime import date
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
            f"Табель за {work_date.strftime('%d.%m.%Y')} вже експортовано - зміни неможливі"
        )


# «Х-10»: what every timesheet view calls the date's management correction —
# the foreman-less shift a manager's override lands in (services/own_shift.py).
# The author is the row's `edited_by_id`, said beside it, never in its place.
MANAGEMENT_SHIFT_LABEL = "Корекція керівництва"

# «ДФ-3»: a supervisor's own mark lives in the management shift too, unlocked and
# authored by the person themselves. Every view that names a row's source says
# "Власна відмітка" for it, not the correction's label or "Невідомо".
OWN_MARK_LABEL = "Власна відмітка"


def is_own_mark(
    *,
    is_management: bool,
    worker_id: int | None,
    edited_by_id: int | None,
    locked_at: object | None,
) -> bool:
    """A management-shift row the person wrote about themselves, with no lock.

    A locked row is a manager's settlement and somebody else's row a correction;
    both keep the names they had.
    """
    return (
        bool(is_management)
        and worker_id is not None
        and edited_by_id == worker_id
        and locked_at is None
    )


def mark_source_label(
    shift_label: str,
    *,
    is_management: bool,
    worker_id: int | None,
    edited_by_id: int | None,
    locked_at: object | None,
) -> str:
    """Who a row speaks for: "Власна відмітка" for an own mark, else the shift's name."""
    if is_own_mark(
        is_management=is_management,
        worker_id=worker_id,
        edited_by_id=edited_by_id,
        locked_at=locked_at,
    ):
        return OWN_MARK_LABEL
    return shift_label
