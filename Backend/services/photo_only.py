"""The people «Люди» hides from a reader, for the photograph alone («Ж-16b», 24.12.2026).

The owner asked that the HR officer change anybody's avatar, the director's and
the programmer's included, and nothing else about them. The photo routes let a
holder of `edit_any_photo` through (`photo_service._load_target`); this is how
the holder finds the person: a list of their own, so the roster and everything
drawn from it stay as they are.

What leaves here is the name, the post and the photograph's version, by the id.
No number, no contact, no date, no right, no sign that would say why the person
is hidden.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from core.schemas import post_label
from core.stealth import stealth_mask
from database.models import Worker
from services.employment_dates import on_the_books
from services.photo_service import photo_versions
from services.spec_order import sort_workers


async def photo_only_people(db: AsyncSession, reader: Worker) -> list[dict[str, Any]]:
    """Everybody with a card whom this reader's roster does not show, in the one order.

    Who that is comes from the stealth mask, the same answer the journal and
    the attendance reads give: nobody for a reader at the gate, and never the
    reader, whose own card is open to them. An archived person is on no list
    of the living, this one included.
    """
    hidden = (await stealth_mask(db, reader)).ids
    if not hidden:
        return []
    people = (
        (await db.execute(select(Worker).where(Worker.id.in_(hidden), on_the_books())))
        .scalars()
        .all()
    )
    ordered = await sort_workers(db, people)
    versions = await photo_versions(db, [person.id for person in ordered])
    return [
        {
            "id": person.id,
            "full_name": person.full_name,
            "post_label": post_label(person.specialization) or None,
            # The address the browser builds from it: `workerPhotoUrl(id, size, version)`.
            "photo_version": versions.get(person.id),
        }
        for person in ordered
    ]
