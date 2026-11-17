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

- **Stealth.** The tab is behind VIEW_ALL_LOGS, which foremen hold, and the
  stealth papers are director-only by the audit of 26.08.2026 (H-3). A journal
  line saying somebody was hidden would leak through the weaker gate, so
  stealth stays in the plant-wide journal and the dossier's own gated fields.
- **Attendance edits.** They already have a per-person table
  (`attendance_history`) with its own vocabulary; the read merges it rather
  than copying it, so one decision is one row.

What lands here but is not handed to everybody: money, employment kind and
contact history. Those lines ARE written — a director's tab would be missing
its most important half otherwise — and the read drops them for a caller
without EXPORT_SALARY. See `SENSITIVE_ACTION_TYPES` and `include_sensitive`.
"""

import datetime as dt
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from core.timeutils import start_of_day_kyiv, to_kyiv
from database.models import AttendanceHistory, WorkerJournalEntry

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
    include_sensitive: bool,
    include_accesses: bool,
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

    `include_sensitive` is the caller's answer to «does this reader hold
    EXPORT_SALARY». False drops the `SENSITIVE_ACTION_TYPES` rows above and
    keeps everything else, attendance history included. No default on purpose:
    a reader's rights are not a thing this module can guess, and a forgotten
    argument must fail here rather than quietly hand a foreman the pay lines.
    Dropped in SQL, so the limit counts the rows that will actually be shown.

    `include_accesses` is the same answer for MANAGE_ACCESSES and the
    `ACCESS_ACTION_TYPES` rows («И-5b»), and has no default for the same reason.

    `limit` is how many of the newest lines the reader wants: the dossier's
    screen, or the person card's last three («Р-27» pass 3).

    `day` («Р-27m», the panel's chosen day) cuts both sources to the lines
    written within that Kyiv day — midnight to midnight by `start_of_day_kyiv`
    (invariant 2), so a line at 23:59 Kyiv belongs to its day whatever the
    offset of the moment it was stored in.
    """
    entries_query = select(WorkerJournalEntry).where(WorkerJournalEntry.worker_id == worker_id)
    marks_query = select(AttendanceHistory).where(AttendanceHistory.worker_id == worker_id)
    if day is not None:
        start = start_of_day_kyiv(day)
        end = start_of_day_kyiv(day + dt.timedelta(days=1))
        entries_query = entries_query.where(
            WorkerJournalEntry.created_at >= start, WorkerJournalEntry.created_at < end
        )
        marks_query = marks_query.where(
            AttendanceHistory.created_at >= start, AttendanceHistory.created_at < end
        )
    if not include_sensitive:
        entries_query = entries_query.where(
            WorkerJournalEntry.action_type.notin_(SENSITIVE_ACTION_TYPES)
        )
    if not include_accesses:
        entries_query = entries_query.where(
            WorkerJournalEntry.action_type.notin_(ACCESS_ACTION_TYPES)
        )
    entries = (
        (
            await db.execute(
                entries_query.order_by(WorkerJournalEntry.created_at.desc()).limit(limit)
            )
        )
        .scalars()
        .all()
    )
    marks = (
        (await db.execute(marks_query.order_by(AttendanceHistory.created_at.desc()).limit(limit)))
        .scalars()
        .all()
    )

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
                "actor_name": e.actor_name,
                "details": e.details,
                "created_at": to_kyiv(e.created_at).isoformat() if e.created_at else None,
            },
        )
        for e in entries
    ] + [
        (
            m.created_at or oldest,
            {
                "kind": "attendance",
                "action_type": m.action,
                "actor_name": m.actor_name,
                "details": m.details,
                "work_date": m.work_date.isoformat(),
                "created_at": to_kyiv(m.created_at).isoformat() if m.created_at else None,
            },
        )
        for m in marks
    ]
    stamped.sort(key=lambda pair: pair[0], reverse=True)
    return [row for _, row in stamped[:limit]]
