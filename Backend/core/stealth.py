"""The stealth gate in one place: who may read a hidden person's name («И-6j», «В-29»).

A hidden card (`workers.is_hidden`) is a person whose name the floor does not
read. Two modules used to carry their own copy of the mask word and the gate
(`warehouse_service`, `shared_accesses`, and through them `foreman_warehouse`
and `offboarding`); they now import these, so a fourth surface cannot drift.

`mask_person` is the hall screens' half (the station, the phone's table view,
the cabinet's table list and the bind refusals): a person who sits at a table
while hidden -- or while archived, which the 23:50 close has not caught up
with yet -- reads as «приховано» with no post and no photo to everybody but
himself and a supervisor. `worker_id` is always kept: the phone recognises its
own seat by it («И-6h»), and the id names nobody without a read the stranger
is not allowed.

`stealth_mask` is the reports' half (the scan refusals and a pack's timeline,
«КЯ-10»): a read that lists who did what drops the id and the name of every
hidden card for a reader below the gate, and replaces those names inside the
kept sentences too. The reader is never masked from himself.

`StealthMask.author` and `mask_authors` are the attendance half («Ж-15b»): who
marked, corrected or locked a day, read whole and never replaced inside a
longer name. Every route that returns a person's marks or their authors asks
the mask, and `tests/test_attendance_doors.py` keeps the list of the readers.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from core.schemas import post_label
from database.models import Worker
from services.admin_authority import has_supervisor_authority

# The word that stands in for a hidden person's name below the stealth gate.
HIDDEN_NAME = "приховано"


def sees_hidden(viewer: Worker | None) -> bool:
    """Whether this viewer may see who is hidden: «Керівник зміни» and up.

    The rank the stealth switches open at (`has_supervisor_authority`) --
    «the papers follow the switches», as the leaderboard puts it. No viewer
    (a kiosk, a station screen) sees nobody hidden.
    """
    return viewer is not None and has_supervisor_authority(viewer)


def is_masked_for(viewer: Worker | None, worker: Worker) -> bool:
    """Whether `viewer` reads `worker` as «приховано» on a hall screen.

    A hidden card, or an archived one (only ever passed here while it is still
    bound to a table), is masked for everybody except the person himself and
    a supervisor. `is True` rather than truthiness: a legacy NULL is a visible
    card (invariant 4).
    """
    if worker.is_hidden is not True and worker.archived_at is None:
        return False
    if viewer is not None and viewer.id == worker.id:
        return False
    return not sees_hidden(viewer)


def mask_person(
    viewer: Worker | None, worker: Worker, *, photo_version: int | None = None
) -> dict[str, Any]:
    """One person as a hall screen names them: the real values, or the mask.

    `worker_id`, `full_name`, `post_label` and `photo_version` -- the shape
    `production_service.bound_worker_dict` draws. Masked, the name is
    «приховано» and the post and the photo are gone; the id stays.
    """
    if is_masked_for(viewer, worker):
        return {
            "worker_id": worker.id,
            "full_name": HIDDEN_NAME,
            "post_label": None,
            "photo_version": None,
        }
    return {
        "worker_id": worker.id,
        "full_name": worker.full_name,
        "post_label": post_label(worker.specialization) or None,
        "photo_version": photo_version,
    }


@dataclass(frozen=True)
class StealthMask:
    """Who a reader may not read by name: the hidden people's ids and names.

    `word` is what stands in for them: «приховано» for the stealth mask, and
    «інша дільниця» for the scope's (`production_reads.scope_mask`, «КЯ-16»).
    """

    ids: frozenset[int] = frozenset()
    # Longest first, so a name that contains another is replaced whole.
    names: tuple[str, ...] = ()
    word: str = HIDDEN_NAME

    def hides(self, worker_id: int | None) -> bool:
        return worker_id is not None and worker_id in self.ids

    def scrub(self, value: str) -> str:
        for name in self.names:
            value = value.replace(name, self.word)
        return value

    def person(self, worker_id: int | None, name: str | None) -> tuple[int | None, str | None]:
        """(worker_id, name) as this reader may read them: (None, `word`) for a hidden id.

        A name kept without an id (a copied name, a deleted card) is scrubbed,
        so a hidden person's copied name is masked as well.
        """
        if self.hides(worker_id):
            return None, self.word
        return worker_id, self.scrub(name) if name is not None else None

    def name(self, worker_id: int | None, name: str | None) -> str | None:
        """Only the name half of `person`."""
        return self.person(worker_id, name)[1]

    def author(self, name: str | None, worker_id: int | None = None) -> str | None:
        """Who marked or corrected a day («Ж-15b»): `word` for a hidden person, else the name.

        By the id where the row has one and by the exact name where it kept
        only the text -- a namesake is masked too, the safe side the journal
        chose («Ж-15» D6). Never a replacement inside a longer name, which is
        what `scrub` is for.
        """
        if self.hides(worker_id) or (name is not None and name in self.names):
            return self.word
        return name


NO_MASK = StealthMask()


def mask_authors(data: Any, mask: StealthMask, keys: frozenset[str]) -> Any:
    """`data` with the name under every one of `keys` read through `mask.author`, at any depth.

    For an answer that is already built with the names in it (a month of pay
    days, the attendance board): the reader above the gate gets it untouched.
    """
    if not mask.names:
        return data
    if isinstance(data, dict):
        return {
            key: mask.author(value)
            if key in keys and isinstance(value, str)
            else mask_authors(value, mask, keys)
            for key, value in data.items()
        }
    if isinstance(data, list):
        return [mask_authors(item, mask, keys) for item in data]
    return data


async def stealth_mask(db: AsyncSession, viewer: Worker | None) -> StealthMask:
    """The mask for this reader: nothing above the stealth gate, every hidden card below it.

    `is_(True)`: a legacy NULL is a visible card (invariant 4). The reader is
    never masked from himself.
    """
    if sees_hidden(viewer):
        return NO_MASK
    hidden = (
        await db.execute(select(Worker.id, Worker.full_name).where(Worker.is_hidden.is_(True)))
    ).all()
    own = viewer.id if viewer is not None else None
    people = [(worker_id, name) for worker_id, name in hidden if worker_id != own]
    return StealthMask(
        ids=frozenset(worker_id for worker_id, _ in people),
        names=tuple(sorted({name for _, name in people if name}, key=len, reverse=True)),
    )
