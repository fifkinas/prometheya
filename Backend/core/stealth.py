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

`journal_clauses` is the half for the plant-wide action journal («Ж-15c»): a
line a hidden person wrote, or that is about one, or that says one's name, is
absent for a reader below the gate -- a condition of the query, so a page, its
count and the workbook agree. The people journal keeps the line of a hidden
author about a visible person and masks the author; here the line goes, because
a person's own acts are lines about that person too.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from sqlalchemy import func, not_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.elements import ColumnElement

from core.schemas import post_label
from database.models import AdminActionLog, Worker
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


# The author fields whose key does not end in «_by_name»: whoever marked a day,
# paid, voided, built a file, sent a command, saved a setting last.
AUTHOR_KEYS = frozenset(
    {
        "archived_by",
        "changed_by",
        "confirmed_by",
        "generated_by",
        "marked_by",
        "paid_by",
        "registered_by",
        "removed_by",
        "reset_by",
        "sent_by",
        "updated_by",
        "voided_by",
    }
)


class CopiedName(str):
    """A name a row copied when somebody acted, with the id of whoever it was.

    The words stay as they were written, and the person may be renamed since:
    `mask_authors` asks the id, so a hidden author's former name is masked as
    well («Ж-15c»). To everybody else, JSON included, it is the plain string.
    """

    worker_id: int | None

    def __new__(cls, name: str, worker_id: int | None) -> CopiedName:
        copied = super().__new__(cls, name)
        copied.worker_id = worker_id
        return copied


def copied_name(name: str | None, worker_id: int | None) -> CopiedName | None:
    """`name` as the row kept it, still knowing whose it is; None for an empty column."""
    return CopiedName(name, worker_id) if name is not None else None


def _names_an_author(key: Any, keys: frozenset[str] | None) -> bool:
    if keys is not None:
        return key in keys
    return isinstance(key, str) and (key.endswith("_by_name") or key in AUTHOR_KEYS)


def mask_authors(data: Any, mask: StealthMask, keys: frozenset[str] | None = None) -> Any:
    """`data` with the name under every author key read through `mask.author`, at any depth.

    For an answer that is already built with the names in it (a month of pay
    days, the attendance board): the reader above the gate gets it untouched.
    The author keys are every `*_by_name` and `AUTHOR_KEYS` («Ж-15c»), so a new
    field of an answer that already goes through here is masked without being
    listed; `keys` narrows it to the ones named.
    """
    if not mask.ids and not mask.names:
        return data
    if isinstance(data, dict):
        return {
            key: mask.author(value, getattr(value, "worker_id", None))
            if _names_an_author(key, keys) and isinstance(value, str)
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


async def authors_for(db: AsyncSession, reader: Worker | None, data: Any) -> Any:
    """`mask_authors` for this reader: what a route returns when its answer names who acted."""
    return mask_authors(data, await stealth_mask(db, reader))


async def journal_clauses(db: AsyncSession, reader: Worker | None) -> list[ColumnElement[bool]]:
    """«Ж-15c»: the WHERE that leaves hidden people out of `admin_action_logs` for this reader.

    Empty at the gate. Below it a line is absent when its actor is a hidden
    person, when it is about one (`subject_worker_id`), or when its words hold
    one's full name, whatever the case. The words are looked through on every
    line, not only on those from before the column: a line about one person can
    name another. Like D6 of «Ж-15» it errs on the safe side: a namesake's
    line, or a longer name around a hidden one, is absent as well. The names
    are read once, here, so one call serves a whole request.

    A hidden reader keeps their own lines: `stealth_mask` never lists the
    reader. The actor is text with no id, so it is held against the names too.
    """
    mask = await stealth_mask(db, reader)
    if not mask.ids:
        return []
    subject = AdminActionLog.subject_worker_id
    clauses: list[ColumnElement[bool]] = [or_(subject.is_(None), subject.not_in(mask.ids))]
    for name in mask.names:
        if not name.strip():
            continue
        for words in (AdminActionLog.admin_name, AdminActionLog.description):
            clauses.append(not_(_says(words, name)))
    return clauses


# What a word is made of in a journal line, spelled out: Postgres's own word
# boundary asks the database's locale what a letter is. No apostrophe: the
# lines quote names in them, and «'Іван'» must be found.
_LETTERS = "0-9A-Za-zА-Яа-яЁёЄєІіЇїҐґ"


def _says(words: ColumnElement[str], name: str) -> ColumnElement[bool]:
    """Whether a line's words hold this name, whatever the case.

    A full name is looked for anywhere. A card kept under one word («Іван») is
    looked for as a whole word, or it would take every «Іванов» with it.
    """
    name = name.strip()
    if len(name.split()) > 1:
        return func.strpos(func.lower(words), func.lower(name)) > 0
    whole = f"(^|[^{_LETTERS}]){re.escape(name)}($|[^{_LETTERS}])"
    return func.lower(words).op("~")(func.lower(whole))
