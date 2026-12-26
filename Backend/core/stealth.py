"""The stealth gate in one place: who may read a hidden person's name («И-6j», «В-29»).

A hidden card (`workers.is_hidden`) is a person whose name the floor does not
read. Two modules used to carry their own copy of the mask word and the gate
(`warehouse_service`, `shared_accesses`, and through them `foreman_warehouse`
and `offboarding`); they now import these, so a fourth surface cannot drift.

`mask_person` is the hall screens' half (the station, the phone's table view,
the cabinet's table list and the bind refusals): a person who sits at a table
while hidden -- or while archived, which the 23:50 close has not caught up
with yet -- reads as «приховано» with no id, no post and no photo to everybody
but himself and a supervisor. The table is still taken: what says so is the
sitting's own key, `seat_id`, which every such answer carries beside the mask
(«Ж-15c»). A phone recognises its own seat by `worker_id` («И-6h»), and nobody
is masked from himself.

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
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from sqlalchemy import func, not_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.elements import ColumnElement

from core.schemas import post_label
from core.security import RequestReader
from database.models import AdminActionLog, Worker
from services.admin_authority import has_supervisor_authority

# The word that stands in for a hidden person's name below the stealth gate.
HIDDEN_NAME = "приховано"


def sees_hidden(viewer: Worker | RequestReader | None) -> bool:
    """Whether this viewer may see who is hidden: «Керівник зміни» and up.

    The rank the stealth switches open at (`has_supervisor_authority`) --
    «the papers follow the switches», as the leaderboard puts it. No viewer
    (a kiosk, a station screen) sees nobody hidden.
    """
    return viewer is not None and has_supervisor_authority(viewer)


def is_unknown_to(viewer: Worker | None, worker: Worker | None) -> bool:
    """Whether a route about ONE person answers this viewer as if nobody had the id («Ж-15c»).

    True for no row at all and for a hidden card below the gate, so a route asks
    once and gives one refusal for both: the same status and the same words, or
    the difference is the answer. The person himself is known to himself. A card
    that is archived and not hidden is known: archiving hides nobody.
    """
    if worker is None:
        return True
    if worker.is_hidden is not True or sees_hidden(viewer):
        return False
    return viewer is None or viewer.id != worker.id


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
    «приховано» and the other three are null: an id beside the word would name
    him to whoever reads that id somewhere else.
    """
    if is_masked_for(viewer, worker):
        return {
            "worker_id": None,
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


def whole_word(name: str) -> re.Pattern[str]:
    """`name` standing by itself: «Іван» in «(Іван, №7)», never in «Івановим» or «Іван-Франківськ».

    A name is left alone when a letter or a digit touches it, or an apostrophe
    or a hyphen that itself has one on its other side («Мар'яна» for «Мар»).
    Quotes around a name are not that: «'Іван'» is the name.
    """
    joint = "['’ʼ-]"
    return re.compile(rf"(?<![^\W_])(?<![^\W_]{joint}){re.escape(name)}(?![^\W_])(?!{joint}[^\W_])")


def one_spaced(name: str) -> str:
    """`name` as the plant writes names today: one space inside, none around.

    Cards from before `normalized_full_name` keep a stray space, and the rows
    copied it with the name. In SQL the same question is asked with `btrim`.
    """
    return " ".join(name.split())


def _without_its_number(word: str) -> re.Pattern[str]:
    """`word` with the payroll number written beside it: «№ 014 «приховано»», «'приховано' (№014)».

    A line may be about one person and name another; the number alone says who
    the masked half is. Only a number that touches the masked name goes: «№ 7»
    elsewhere in the sentence is an order or a payout.
    """
    said = rf"([«'\"]?{re.escape(word)}[»'\"]?)"
    return re.compile(rf"№ ?[^\s«»'\"(),.;:]+ {said}|{said} \(№ ?[^\s()]+\)")


def to_look_for(names: Iterable[str | None]) -> tuple[str, ...]:
    """The names a mask looks for, longest first: each as it is stored and as it is written."""
    forms = {form for name in names if name for form in (name, one_spaced(name)) if form.strip()}
    return tuple(sorted(forms, key=len, reverse=True))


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
    # The payroll numbers, for the journal's words alone (`journal_clauses`).
    codes: tuple[str, ...] = ()

    def hides(self, worker_id: int | None) -> bool:
        return worker_id is not None and worker_id in self.ids

    def scrub(self, value: str) -> str:
        """`value` without the hidden names, each only as a whole word and as it is written.

        The server's sentences put a name in as it is stored and never decline
        it, so nothing is lost by leaving «Івановим» alone. The payroll number
        beside a name goes with it (`_without_its_number`).
        """
        masked = value
        for name in self.names:
            if name in masked:
                masked = whole_word(name).sub(lambda _: self.word, masked)
        if masked == value:
            return value
        return _without_its_number(self.word).sub(lambda said: said[1] or said[2], masked)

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
        if self.hides(worker_id) or (name is not None and one_spaced(name) in self.names):
            return self.word
        return name


NO_MASK = StealthMask()


# The fields that say who did a thing: any key with one of these endings
# («paid_by», «printed_by_name»), and these words.
DOER_SUFFIXES = ("_by", "_by_name")
DOER_KEYS = frozenset({"actor", "actor_name", "admin", "author", "by", "foreman", "foreman_name"})

# «Ж-15c», kind (f) of plan 8.14: the documents of pay, which name the person
# paid on purpose. Their doers are masked like anybody's, but a refusal there
# may say whose money it is about, so the floor on the wire leaves the sentence
# to the service (`core/stealth_floor.py`). `tests/test_stealth_walk.py` reads
# the same list.
NAMED_PAY_PATHS = (
    "/api/v1/director/payments",
    "/api/v1/director/premiums",
    "/api/v1/director/export/salary",
    "/api/v1/director/salary/runs",
    "/api/v1/director/pay-rates",
    "/api/v1/admin/worker/{worker_id}/pay-rate",
)
_NAMED_PAY = re.compile(
    "(?:" + "|".join(re.sub(r"\{\w+\}", "[^/]+", path) for path in NAMED_PAY_PATHS) + ")(?:/.*)?"
)
# The plant's timesheet workbooks: whole for whoever may open one.
NAMED_WHOLE_PATHS = (
    "/api/v1/admin/export/daily_shift",
    "/api/v1/director/export/attendance",
    "/api/v1/director/export/attendance-by-employment",
    "/api/v1/director/export/day-book",
    "/api/v1/director/export/day-book-by-employment",
    "/api/v1/director/export/output",
)


def names_the_paid(path: str) -> bool:
    """Whether this path, or anything under it, is a document of pay (`NAMED_PAY_PATHS`)."""
    return _NAMED_PAY.fullmatch(path) is not None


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


def names_a_doer(key: Any) -> bool:
    """Whether a field of this name says who did a thing."""
    return isinstance(key, str) and (key.endswith(DOER_SUFFIXES) or key in DOER_KEYS)


def mask_authors(data: Any, mask: StealthMask, keys: frozenset[str] | None = None) -> Any:
    """`data` with the name under every author key read through `mask.author`, at any depth.

    For an answer that is already built with the names in it (a month of pay
    days, the attendance board): the reader above the gate gets it untouched.
    The author keys are the doers' (`names_a_doer`, «Ж-15c»), so a new field of
    an answer that already goes through here is masked without being listed;
    `keys` narrows it to the ones named.
    """
    if not mask.ids and not mask.names:
        return data
    if isinstance(data, dict):
        return {
            key: mask.author(value, getattr(value, "worker_id", None))
            if (names_a_doer(key) if keys is None else key in keys) and isinstance(value, str)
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
        await db.execute(
            select(Worker.id, Worker.full_name, Worker.unique_code).where(
                Worker.is_hidden.is_(True)
            )
        )
    ).all()
    own = viewer.id if viewer is not None else None
    people = [person for person in hidden if person.id != own]
    return StealthMask(
        ids=frozenset(person.id for person in people),
        names=to_look_for(p.full_name for p in people),
        codes=tuple(sorted({p.unique_code for p in people if p.unique_code})),
    )


async def authors_for(db: AsyncSession, reader: Worker | None, data: Any) -> Any:
    """`mask_authors` for this reader: what a route returns when its answer names who acted."""
    return mask_authors(data, await stealth_mask(db, reader))


async def journal_clauses(db: AsyncSession, reader: Worker | None) -> list[ColumnElement[bool]]:
    """«Ж-15c»: the WHERE that leaves hidden people out of `admin_action_logs` for this reader.

    Empty at the gate. Below it a line is absent when

    - it is about a hidden person (`subject_worker_id`); a line about nobody
      passes, which a bare NOT IN would drop;
    - its actor is one: `admin_name` is text with no id, so it is the full name,
      and a namesake's lines go too;
    - its words hold one's full name, or the payroll number exactly as the lines
      write it beside a name, «(№12)». A bare «№12» is a payout or a correction.

    The words are looked through on every line, not only on those from before
    the column: a line about one person can name another. No rule for the
    reader's own acts: a line they wrote about a hidden person would hand back
    the name the act itself answered with «приховано». A hidden reader keeps
    their own lines, because `stealth_mask` never lists the reader.
    """
    mask = await stealth_mask(db, reader)
    if not mask.ids:
        return []
    names = tuple(dict.fromkeys(name.strip() for name in mask.names))
    longer = await _longer_names(db, names)
    subject = AdminActionLog.subject_worker_id
    clauses: list[ColumnElement[bool]] = [or_(subject.is_(None), subject.not_in(mask.ids))]
    words = AdminActionLog.description
    author = func.lower(func.btrim(AdminActionLog.admin_name))
    for name in names:
        clauses.append(author != func.lower(name))
        searched: ColumnElement[str] = func.lower(words)
        for other in longer:
            if name.lower() in other.lower():
                searched = func.replace(searched, func.lower(other), "")
        for said in _as_a_line_says(name):
            clauses.append(func.strpos(searched, func.lower(said)) == 0)
    clauses += [not_(words.contains(f"(№{code})", autoescape=True)) for code in mask.codes]
    return clauses


async def _longer_names(db: AsyncSession, names: tuple[str, ...]) -> list[str]:
    """Visible people whose name begins with a hidden one: «Мельник Вікторія» beside «Мельник Віктор».

    Their names are taken out of a line before it is searched, or every line
    about them would be missing. A word boundary would not do instead: a line
    typed by hand declines a name («Шевченко Івана»), and that line stays out.
    """
    held = [Worker.full_name.icontains(name, autoescape=True) for name in names]
    if not held:
        return []
    rows = await db.execute(
        select(Worker.full_name).where(Worker.is_hidden.isnot(True), or_(*held))
    )
    same = {name.lower() for name in names}
    found = {one_spaced(name) for name in rows.scalars().all()}
    return sorted((name for name in found if name.lower() not in same), key=len, reverse=True)


def _as_a_line_says(name: str) -> tuple[str, ...]:
    """What to look for in a line: a full name as it is, a one-word name only in quotes.

    A card may be kept under one word («Іван»), and the bare word would take
    every «Іванов» with it; the lines put a name into 'these' or «these».
    """
    return (name,) if len(name.split()) > 1 else (f"'{name}'", f"«{name}»")
