"""The dossier's «Журнал»: writing one line, reading one person, kept for all time.

Two functions, one subsystem. `record` is the dual write — every call site
already writes an AdminActionLog line about the same change, in the same
transaction, and this adds the per-person copy beside it, never instead of it.
`worker_journal` is the read: one person's lines merged with their attendance
history, newest first, which is exactly what the tab draws. Nothing here
deletes: `purge_worker_journal`, the nightly pass that aged both tables out at
sixty days, left the code with «Ш-1» (owner, 16.10.2026 — the site keeps
everything for all time).

What deliberately does NOT land here:

- **Stealth.** The tab is behind VIEW_ALL_LOGS and a journal right, which the
  HR manager holds since «Ж-14», and the stealth papers are director-only by
  the audit of 26.08.2026 (H-3). A journal line saying somebody was hidden
  would leak through the weaker gate, so stealth stays in the plant-wide
  journal and the dossier's own gated fields.
- **Attendance edits.** They already have a per-person table
  (`attendance_history`) with its own vocabulary; the read merges it rather
  than copying it, so one decision is one row.

What lands here but is not handed to everybody: money, employment kind and
contact history. Those lines ARE written — a director's tab would be missing
its most important half otherwise — and the read drops them for a caller
without EXPORT_SALARY. See `SENSITIVE_ACTION_TYPES` and `journal_reach`.

«Ж-14» (P-239, 18.12.2026) adds a second reader and a second read: the right
VIEW_PEOPLE_LOGS reads every kind but «rights», and `people_journal` (its own
module) lists the lines across people by period. `journal_reach` is the one
place that says which kinds each reader receives; both routes and the card's
last three lines ask it.

«Ж-15» D1 (19.12.2026) adds the people a line is about: `JournalSubjects` says
whose lines a reader receives at all (a hidden person's only for a reader who
sees hidden people in the roster) and whose contact values (a phone, an
e-mail, a Telegram name) are shown rather than «приховано». Both routes ask
it, and the card's last three lines with them. «Ж-15» D6 adds the actor: a
hidden person's name in `actor_name` reads «приховано» below the stealth gate,
and the people journal's actor filter never finds it.
"""

import datetime as dt
import re
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from sqlalchemy import Boolean, exists, func, literal, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import QueryableAttribute, aliased
from sqlalchemy.sql.elements import ColumnElement

from core.permissions import Permission
from core.stealth import HIDDEN_NAME, sees_hidden, stealth_mask
from core.timeutils import start_of_day_kyiv, to_kyiv
from database.models import AttendanceHistory, Worker, WorkerJournalEntry
from services.admin_authority import may_read_contacts

# The vocabulary of ck_worker_journal_action, importable so a writer that
# invents a code fails a test rather than a director's save.
JOURNAL_ACTION_TYPES = (
    "registration",
    "post",
    "rights",
    "archive",
    "payout",
    "profile",
    "access",
    "other",
)

# One screen of lines, the newest. Both tables are kept for all time since
# «Ш-1» (16.10.2026), so this is the guard against growth (invariant 20): a
# card with years behind it still answers with one screen.
JOURNAL_READ_LIMIT = 200

# The codes a reader without EXPORT_SALARY never receives. A journal line is a
# verbatim copy of the plant-wide sentence, and these three carry what the rest
# of the product gates: «payout» names the sum AND the plant's rate pair
# (services/payments.py composes «(ставки …/… ₴/год)», and audit M-6 stripped
# exactly that pair off the leaderboard), «registration» names
# «оформлення: неофіційно/офіційно», «profile» names the old and the new
# telephone number. VIEW_ALL_LOGS alone is «Бригадир», and since audit L-1 that
# right no longer opens the plant-wide journal these lines are copied from.
#
# THE CONTRACT EVERY WRITE SITE OWES THIS LIST: the filter reads `action_type`,
# the secret lives in `details`, so a row's code must describe the MOST
# sensitive thing inside it — not the most interesting one. A writer whose save
# spans both classes splits the row instead of picking a code: one row for the
# operational half, one typed into this list for the office half. It is not a
# hypothetical. `admin_people.update_worker_profile` saves the whole card at
# once, and while it wrote one row typed «post if the post moved, else profile»
# a single «Картка працівника» PATCH that moved the post AND corrected the
# telephone number landed as «post» — readable by the very foreman the number is
# withheld from. It now writes up to two rows, one per audience.
SENSITIVE_ACTION_TYPES = ("payout", "registration", "profile")

# «И-5b» (23.10.2026): the lines «Доступи» writes — which shared mailbox,
# cabinet or key a person held, and what was closed when they left. The
# registry is MANAGE_ACCESSES's alone (decision 8), and VIEW_ALL_LOGS, the
# foreman's key to this tab, must not become a second door to it, so a reader
# without that right never receives these lines.
ACCESS_ACTION_TYPES = ("access",)

# «Ж-14» (P-239): what VIEW_PEOPLE_LOGS reads, before the two office filters
# above take their share. «rights» is not here: roles, single rights,
# passwords, Telegram and the sign-in standing stay VIEW_ACTION_LOGS's.
PEOPLE_LOG_KINDS = ("registration", "post", "profile", "archive", "other", "payout", "access")


@dataclass(frozen=True)
class JournalReach:
    """The kinds of `worker_journal` one reader may see, and nothing else.

    `kinds` are codes of `JOURNAL_ACTION_TYPES`; `unknown` says whether a code
    outside that tuple is shown. The CHECK `ck_worker_journal_action` keeps
    the table inside the tuple today, so `unknown` matters on the day the
    constraint gains a code before this module hears of it: then only a
    reader of the whole journal sees the new lines (fail closed).
    """

    kinds: frozenset[str]
    unknown: bool

    def admits(self, kind: str) -> bool:
        """Whether one line of this kind reaches the reader."""
        if kind in JOURNAL_ACTION_TYPES:
            return kind in self.kinds
        return self.unknown

    def clause(self) -> ColumnElement[bool]:
        """The same answer as `admits`, as SQL, so the page limit counts shown lines."""
        known = WorkerJournalEntry.action_type.in_(sorted(self.kinds))
        if not self.unknown:
            return known
        return or_(known, WorkerJournalEntry.action_type.notin_(JOURNAL_ACTION_TYPES))


def journal_reach(held: Iterable[Permission]) -> JournalReach | None:
    """«Ж-14»: the one place that names the kinds a reader of other people may see.

    None when the reader reads no one else's journal at all: both doors need
    VIEW_ALL_LOGS and one of the two journal rights, the gate of
    `GET /admin/worker/{id}/journal` and `GET /admin/people-journal` and the
    rule `person_profile._journal` draws the card's lines by.

    - VIEW_ACTION_LOGS reads every kind, an unknown one included.
    - VIEW_PEOPLE_LOGS alone reads `PEOPLE_LOG_KINDS`: never «rights», never
      a code this module does not know.
    - Either way the money, registration and contact lines need EXPORT_SALARY
      and the «Доступи» lines MANAGE_ACCESSES, exactly as the per-person route
      filtered them before «Ж-14».

    Read off the reader's EFFECTIVE rights (`security.permissions_for`), so a
    right handed out in the dossier opens what a bundle row would.
    """
    rights = set(held)
    if Permission.VIEW_ALL_LOGS not in rights:
        return None
    everything = Permission.VIEW_ACTION_LOGS in rights
    if not everything and Permission.VIEW_PEOPLE_LOGS not in rights:
        return None
    kinds = set(JOURNAL_ACTION_TYPES if everything else PEOPLE_LOG_KINDS)
    if Permission.EXPORT_SALARY not in rights:
        kinds -= set(SENSITIVE_ACTION_TYPES)
    if Permission.MANAGE_ACCESSES not in rights:
        kinds -= set(ACCESS_ACTION_TYPES)
    return JournalReach(kinds=frozenset(kinds), unknown=everything)


# One's own lines on one's own card (`person_profile._journal`, VIEW_OWN_LOGS):
# everything but the office and «Доступи» lines, as before «Ж-14».
OWN_REACH = JournalReach(
    kinds=frozenset(JOURNAL_ACTION_TYPES) - set(SENSITIVE_ACTION_TYPES) - set(ACCESS_ACTION_TYPES),
    unknown=True,
)


# «Ж-15» D1: the contact values a journal line can carry, as their writers
# compose them. `admin_people.update_worker_profile` and
# `self_profile.update_own_contacts` write «телефон: '<old>' на '<new>'» and
# «пошту: '<old>' на '<new>'» (joined by «, » and «; »), and
# `telegram_binding` writes «Підключено Telegram <name>». A reader the contacts
# route would refuse gets the line with the field name and «приховано» for
# each value. The old value is matched lazily up to «' на '» and the new one
# up to the quote that ends the item, so an apostrophe inside an address
# (o'brien@...) does not end the value early.
CONTACT_VALUE_HIDDEN = HIDDEN_NAME
_CONTACT_CHANGE = re.compile(r"(?P<field>телефон|пошту): '.*?' на '.*?'(?=, |; |$)")
_TELEGRAM_BOUND = re.compile(r"^(?P<field>Підключено Telegram) .+$", re.DOTALL)


def hide_contacts(details: str) -> str:
    """`details` with every contact value replaced by «приховано», field names kept."""
    hidden = CONTACT_VALUE_HIDDEN
    shown = _CONTACT_CHANGE.sub(
        lambda match: f"{match['field']}: '{hidden}' на '{hidden}'",
        details,
    )
    return _TELEGRAM_BOUND.sub(lambda match: f"{match['field']} {hidden}", shown)


@dataclass(frozen=True)
class JournalSubjects:
    """«Ж-15» D1: whose lines one reader receives, and whose contact values.

    - **Hidden people.** A line about a person with `is_hidden` reaches only a
      reader who sees hidden people in the roster (`core.stealth.sees_hidden`,
      the leaderboard's own rank test for the stealth papers). For anyone
      else the line does not exist: `clause` filters it in SQL, before the
      page is cut, so the page, its count and the cursor stay right. A line
      whose person is gone (an outer join's NULL) is kept, as before.
    - **Contact values.** A line about a person whose contacts the reader is
      refused by the contacts route's own rule (`may_read_contacts`) keeps
      its words and its field names, with «приховано» for every value
      (`hide_contacts`). A line whose person is gone has no card to ask, and
      the contacts route refuses a card that is not there, so its values are
      hidden from every reader.

    - **Hidden actors** («Ж-15» D6). `actor_name` is text, no id, so a
      hidden actor is recognised by the name, as `offboarding` and the
      warehouse ledger do: a line whose actor is the `full_name` of any
      worker with `is_hidden IS TRUE` reads «приховано» for a reader who does
      not see hidden people (`actor_hidden`, a correlated EXISTS computed in
      SQL beside the row), and an actor filter never matches it
      (`actor_unmasked`), so neither the rows nor the cursor give the name
      away. A namesake of a hidden person is masked too (the safe side);
      a line written under an earlier name is not matched.

    `own_card` is the person card's own read of one's own lines
    (`person_profile._journal`): the card is always one's own to read, so a
    hidden person still sees their own lines there. Neither route passes it.
    """

    reader: Worker
    sees_hidden: bool

    @classmethod
    def of(cls, reader: Worker, *, own_card: bool = False) -> "JournalSubjects":
        return cls(reader=reader, sees_hidden=own_card or sees_hidden(reader))

    def clause(self) -> ColumnElement[bool] | None:
        """For a query that outer-joins `Worker` on the line's person; None filters nothing."""
        if self.sees_hidden:
            return None
        return Worker.is_hidden.isnot(True)

    def admits(self, person: Worker | None) -> bool:
        """The same answer as `clause`, for one person already read."""
        return self.sees_hidden or person is None or person.is_hidden is not True

    def details(self, details: str, person: Worker | None) -> str:
        """The line's words as this reader receives them.

        One's own lines keep their values: «Мій профіль» shows a person their
        own phone and e-mail, so the journal does not hide them from the same
        person (a plain worker holds no REGISTER_WORKERS, and the contacts
        route's rule alone would mask their own card).
        """
        if person is not None and (
            person.id == self.reader.id or may_read_contacts(self.reader, person)
        ):
            return details
        return hide_contacts(details)

    def _actor_is_hidden(self, actor_name: QueryableAttribute[str]) -> ColumnElement[bool] | None:
        """EXISTS a hidden worker named as this line's actor; None when nothing is masked."""
        if self.sees_hidden:
            return None
        named = aliased(Worker)
        # Trimmed on both sides: a card from before names were trimmed keeps a
        # stray space, and so do the lines it wrote.
        same = func.btrim(named.full_name) == func.btrim(actor_name)
        return exists().where(same, named.is_hidden.is_(True))

    def actor_hidden(self, actor_name: QueryableAttribute[str]) -> ColumnElement[bool]:
        """A column for the select: whether this line's actor reads «приховано»."""
        found = self._actor_is_hidden(actor_name)
        if found is None:
            return literal(False, Boolean).label("actor_hidden")
        return found.label("actor_hidden")

    def actor_unmasked(self, actor_name: QueryableAttribute[str]) -> ColumnElement[bool] | None:
        """For the WHERE of an actor filter: only lines whose actor is shown by name."""
        found = self._actor_is_hidden(actor_name)
        return None if found is None else ~found

    @staticmethod
    def actor(name: str | None, hidden: bool) -> str | None:
        """The actor as the reader receives it."""
        return HIDDEN_NAME if hidden else name

    def history_clause(self) -> ColumnElement[bool] | None:
        """«Ж-15b»: `clause` for the attendance history, one's own lines always kept.

        For a query that outer-joins `Worker` on the line's person. A hidden
        reader reads their own history whatever the flag; everybody else's
        lines follow `clause`.
        """
        admitted = self.clause()
        return None if admitted is None else or_(admitted, Worker.id == self.reader.id)

    def history_actor(self, name: str | None, hidden: bool) -> str | None:
        """`actor` for the attendance history: a hidden reader still reads their own name."""
        return self.actor(name, hidden and name != self.reader.full_name)


def record(
    db: AsyncSession,
    *,
    worker_id: int | None,
    actor_name: str,
    action_type: str,
    details: str,
) -> None:
    """Add one line to a person's journal. No commit — the caller's change and
    the record of it land or fail together, which is the whole point of writing
    them in one transaction.

    `details` is the finished Ukrainian sentence. Compose it at the call site,
    where the old and new values are still in scope — the tab renders it
    verbatim and must never need to look anything up.
    """
    db.add(
        WorkerJournalEntry(
            worker_id=worker_id,
            actor_name=actor_name,
            action_type=action_type,
            details=details,
        )
    )


async def worker_journal(
    db: AsyncSession,
    worker_id: int,
    *,
    reach: JournalReach,
    subjects: JournalSubjects,
    limit: int = JOURNAL_READ_LIMIT,
    day: dt.date | None = None,
) -> list[dict[str, Any]]:
    """One person's journal, merged with their attendance history, newest first.

    Two tables because two vocabularies (`action_type` against `action` +
    `work_date`), one list because one screen: the reader asks
    «що з ним робили», not «у якій таблиці це лежить». Merged in Python
    rather than UNION'd — the shapes differ, both sides are indexed
    (worker_id, created_at) and capped, and the cap on the merged list is
    what bounds the answer.

    `reach` is the reader's answer from `journal_reach` (or `OWN_REACH` for
    one's own card): the kinds of journal line this reader receives. The
    attendance history is merged for every reader the caller let in. No
    default on purpose: a reader's rights are not a thing this module can
    guess, and a forgotten argument must fail here rather than quietly hand a
    foreman the pay lines. Filtered in SQL, so the limit counts the rows that
    will actually be shown.

    `subjects` («Ж-15» D1) is the reader's `JournalSubjects`: a hidden
    person's journal is empty for a reader who does not see hidden people,
    the attendance half included, exactly as an id nobody wears answers; the
    contact values of a person whose contacts the reader may not read come
    back as «приховано». No default, for the reason `reach` has none.

    `limit` is how many of the newest lines the reader wants: the dossier's
    screen, or the person card's last three («Р-27» pass 3).

    `day` («Р-27m», the panel's chosen day) cuts both sources to the lines
    written within that Kyiv day — midnight to midnight by `start_of_day_kyiv`
    (invariant 2), so a line at 23:59 Kyiv belongs to its day whatever the
    offset of the moment it was stored in.
    """
    person = (await db.execute(select(Worker).where(Worker.id == worker_id))).scalar_one_or_none()
    if not subjects.admits(person):
        return []
    entries_query = select(
        WorkerJournalEntry, subjects.actor_hidden(WorkerJournalEntry.actor_name)
    ).where(WorkerJournalEntry.worker_id == worker_id)
    # «Ж-15» D6 masks the attendance half's actor the same way: it is the same
    # card's journal, and the same hidden name.
    marks_query = select(
        AttendanceHistory, subjects.actor_hidden(AttendanceHistory.actor_name)
    ).where(AttendanceHistory.worker_id == worker_id)
    if day is not None:
        start = start_of_day_kyiv(day)
        end = start_of_day_kyiv(day + dt.timedelta(days=1))
        entries_query = entries_query.where(
            WorkerJournalEntry.created_at >= start, WorkerJournalEntry.created_at < end
        )
        marks_query = marks_query.where(
            AttendanceHistory.created_at >= start, AttendanceHistory.created_at < end
        )
    entries_query = entries_query.where(reach.clause())
    entries = (
        await db.execute(entries_query.order_by(WorkerJournalEntry.created_at.desc()).limit(limit))
    ).all()
    marks = (
        await db.execute(marks_query.order_by(AttendanceHistory.created_at.desc()).limit(limit))
    ).all()
    # A line's words name people too: «(у бригадира: …)». By the reader himself,
    # not by `subjects`: on one's own card a hidden foreman is still hidden.
    mask = await stealth_mask(db, subjects.reader)

    # Sorted on the datetimes, not on their serialized forms: Kyiv isoformat
    # strings change offset at the DST border, and a string sort across that
    # border is only accidentally right. Rows predating created_at's default
    # sort as older than any stamp, which is what they are.
    oldest = dt.datetime.min.replace(tzinfo=dt.UTC)
    stamped: list[tuple[dt.datetime, dict[str, Any]]] = [
        (
            e.created_at or oldest,
            {
                "kind": "journal",
                "action_type": e.action_type,
                "actor_name": subjects.actor(e.actor_name, e_hidden),
                "details": mask.scrub(subjects.details(e.details, person)),
                "created_at": to_kyiv(e.created_at).isoformat() if e.created_at else None,
            },
        )
        for e, e_hidden in entries
    ] + [
        (
            m.created_at or oldest,
            {
                "kind": "attendance",
                "action_type": m.action,
                "actor_name": subjects.actor(m.actor_name, m_hidden),
                "details": mask.scrub(m.details),
                "work_date": m.work_date.isoformat(),
                "created_at": to_kyiv(m.created_at).isoformat() if m.created_at else None,
            },
        )
        for m, m_hidden in marks
    ]
    stamped.sort(key=lambda pair: pair[0], reverse=True)
    return [row for _, row in stamped[:limit]]
