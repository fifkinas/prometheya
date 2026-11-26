"""A removed card's payroll number: never issued again, and followed to the card that stayed.

«ДЛ-1b» (P-159 D8). A merge deletes the duplicate's row, and with it the only
thing that held its number — so without `worker_removals` the allocator would
hand that number to the next hire, and a person who still types the old number
at a door would sign in as a stranger, or as nobody.

Two questions, both answered from `worker_removals` alone:

- `removal_of(code)` — was this number a removed card's? The allocator skips
  every such number, and the two places that take a typed number for a card
  (`admin_people.code_conflict_detail`) refuse it with a sentence.
- `resolve_typed_number(code)` — the card a typed payroll number names: its
  holder first, always; only when no card at all holds it (archived and
  hidden included) and the number was a merged card's, the card it was
  merged into. A tombstone without a code (`unique_code` NULL) is never
  followed. Used where a person types a number to act as
  or for somebody: the station's number + PIN, the management door's number +
  password, the Telegram bot's number step and the print-for-somebody target.
  A session cookie is NOT one of these: it carries the number of the card it
  was minted for, and a removed card's sessions end with it.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from database.models import Worker, WorkerRemoval


async def removal_of(db: AsyncSession, code: str | None) -> WorkerRemoval | None:
    """The tombstone of the card that carried this number, or None."""
    number = (code or "").strip()
    if not number:
        return None
    found = await db.execute(select(WorkerRemoval).where(WorkerRemoval.unique_code == number))
    return found.scalar_one_or_none()


async def removed_numbers(db: AsyncSession) -> set[str]:
    """Every payroll number a removed card carried — the allocator's extra «taken»."""
    rows = await db.execute(select(WorkerRemoval.unique_code))
    return {str(code) for code in rows.scalars().all() if code}


async def resolve_typed_number(db: AsyncSession, code: str | None, *where: Any) -> Worker | None:
    """The card a typed payroll number names: its holder, else the merged card's survivor.

    `where` narrows both reads the same way (the print target's «on the floor
    today»), so a removed number never reaches a card the live number could
    not have reached.
    """
    number = (code or "").strip()
    if not number:
        return None
    holder = (
        await db.execute(select(Worker).where(Worker.unique_code == number, *where))
    ).scalar_one_or_none()
    if holder is not None:
        return holder
    # Any card holding the number outside `where` — archived and hidden
    # included, no filter here — still owns it: the tombstone is consulted
    # only when NO card at all carries the number. Otherwise an archived
    # person's number typed at a station would sign in somebody else.
    if (
        await db.execute(select(Worker.id).where(Worker.unique_code == number))
    ).scalar_one_or_none() is not None:
        return None
    kept = (
        await db.execute(
            select(Worker)
            .join(WorkerRemoval, WorkerRemoval.kept_worker_id == Worker.id)
            .where(WorkerRemoval.unique_code == number, *where)
        )
    ).scalar_one_or_none()
    return kept
