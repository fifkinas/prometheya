"""One person card («Р-27» pass 3): the drawer, the page and the phone's «Профіль».

One read for all three frames, and the viewer's rights decide which keys come
back filled. A key the viewer may not read is `None`, never an empty list or a
zero: the screen draws a section only when its key is there, so «no right» and
«nothing to show» cannot look alike.

**Who may open whose card — the roster, then the lists the viewer already
reads («Р-27k»).** A person may always open their own. Anybody else's card
asks for SUBMIT_REPORTS first: the drawer is the foreman panel's, and a viewer
without that right has no roster at all, so for him every other card is
refused — without the gate a plain worker's «roster» would read as the whole
visible plant (`reach_of` answers «no_trade», which only narrows nothing).
Behind the gate there are two doors:

* **the roster** — the person is on `foreman_service.get_allowed_workers`,
  the list «Явка» draws and every attendance write is checked against. The
  director's roster is everyone on the floor, as it is on «Явка»;
* **off the floor** — the person is on nobody's roster today for a reason
  `on_the_floor_today()` names, and the viewer already sees people of that
  kind in a list: archived needs ARCHIVE_WORKERS (the «Архів» chip); hidden
  needs VIEW_ALL_LOGS at SUPERVISOR_RANK or above (the rank the leaderboard
  opens the stealth papers at); a first day ahead and an outside partner need
  VIEW_ALL_LOGS («Люди» reads them on «Штат»). A person off the floor for two
  reasons needs both rights. A future hire waits in the archive without an
  `archive_reason` (`not_yet_started`): that is «not started», not «archived».

A person who is on the floor but outside a senior's trade has no reason and
is refused, as before. Every refusal — no right, no reason, no such id — is
one status and one sentence, `NOT_ON_ROSTER`, so a refusal never tells
anybody that a hidden person exists. An off-the-floor card carries
`off_roster` (the reason the screen names, and since when) and no `today`.

What else is decided here, key by key:

* `rates` — another person's with EXPORT_SALARY («Оплати»), the right every
  other read of a rate is behind; your own always, as the cabinet's «Оплата»
  card already shows it (`GET /auth/profile/pay`).
* `month` — your own only: the figure the phone's «Оплата» card draws, from
  the same `payments.worker_payments`.
* `journal` — the last three lines of the person's journal: another person's
  with VIEW_ALL_LOGS and VIEW_ACTION_LOGS or VIEW_PEOPLE_LOGS («Ж-14»), read
  as `worker_journal.journal_reach` reads the dossier's tab (money lines with
  EXPORT_SALARY, «Доступи» with MANAGE_ACCESSES, «Права» never for
  VIEW_PEOPLE_LOGS alone); your own
  with VIEW_OWN_LOGS, without the money and the accesses lines — the payout
  sentence names the plant's rates, which the cabinet never carries.
* `badge` — whether a code may be shown: your own phone badge as `/auth/profile`
  offers it; nobody's else, because nothing in the product shows another
  person's code (the printed badge's code exists only on the sticker).
* `today` — the day under the roster's name, read by `forecast.day_rows`, the
  function behind `GET /foreman/shift/current/day`; `None` on an off-the-floor
  card, whose day nobody leads (the table too: it comes from the same read).
* `off_roster` — `None` on one's own card and on the roster's; on the third
  door, the reason the card's status line names, the date it starts from and,
  beside «archived», the stored `archive_reason`. Such a card names no
  foreman either: nobody leads the day it does not read.

Money leaves as a float of hryvnias, the way «Щ» and `/auth/profile/pay` send
it: never a Decimal on the wire (invariant 5).
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime
from typing import Any, Literal

from fastapi import HTTPException
from sqlalchemy import and_, not_, select
from sqlalchemy.ext.asyncio import AsyncSession

from core.permissions import Permission
from core.role_registry import SUPERVISOR_RANK, role_rank
from core.schemas import post_label
from core.security import permissions_for
from core.stealth import stealth_mask
from core.timeutils import KYIV_TZ, to_kyiv, today_kyiv
from database.models import Attendance, Shift, Worker
from services import (
    forecast,
    foreman_service,
    pay_rates,
    payments,
    phone_badges,
    worker_journal,
)
from services.employment_dates import not_yet_started, on_the_staff
from services.photo_service import photo_versions

# One sentence for every refusal, whatever its cause («Р-27k»): a different one
# for «hidden» would tell a senior that the person exists.
NOT_ON_ROSTER = (
    "Цієї людини немає у вашому списку явки, тому її картка вам недоступна. "
    "Її бачить той, хто веде її зміну, і керівник зміни."
)

OffRosterReason = Literal["archived", "hidden", "not_started", "partner"]

# The largest id `workers.id` (a Postgres integer) can hold.
MAX_WORKER_ID = 2**31 - 1

# The order the status line picks the reason it names in.
REASON_ORDER: tuple[OffRosterReason, ...] = ("archived", "hidden", "not_started", "partner")

# How many journal lines the card carries; the rest are on the dossier's tab.
JOURNAL_LINES = 3

# «норма зварювання»: the task the day's norm is counted in, as the phone's
# «Сьогодні» card names it (`TodayCard.NORM_WORDS`).
TASK_WORDS: dict[str, str] = {
    "assembly": "збирання",
    "welding": "зварювання",
    "soldering": "паяння",
    "testing": "перевірки",
}


def _reason_rights(viewer: Worker, held: list[Permission]) -> dict[OffRosterReason, bool]:
    """Which off-the-floor reasons this viewer already sees people for in a list."""
    sees_all = Permission.VIEW_ALL_LOGS in held
    return {
        "archived": Permission.ARCHIVE_WORKERS in held,
        # The leaderboard's own rank test for the stealth papers
        # (`api/routers/admin.py`, `full_authority`), not a second rule.
        "hidden": sees_all and role_rank(viewer.system_role) >= SUPERVISOR_RANK,
        "not_started": sees_all,
        "partner": sees_all,
    }


async def _off_the_floor(
    db: AsyncSession, worker_id: int
) -> tuple[Worker, list[OffRosterReason]] | None:
    """The person and why `on_the_floor_today()` leaves them out, or None for no such id.

    Each reason is the negation of one of that function's conditions, read
    off the same columns in SQL, so the two cannot drift apart: `is_hidden`
    true (NULL is not hidden, invariant 4), archived for good (a future hire
    waiting in the archive is «not started» instead), a first day after today,
    a bundle that is not staff.
    """
    row = (
        await db.execute(
            select(
                Worker,
                Worker.is_hidden.is_(True).label("hidden"),
                and_(Worker.archived_at.isnot(None), not_(not_yet_started())).label("archived"),
                and_(Worker.starts_on.isnot(None), Worker.starts_on > today_kyiv()).label(
                    "not_started"
                ),
                not_(on_the_staff()).label("partner"),
            ).where(Worker.id == worker_id)
        )
    ).first()
    if row is None:
        return None
    reasons = [reason for reason in REASON_ORDER if getattr(row, reason)]
    return row[0], reasons


def _off_roster(person: Worker, reasons: list[OffRosterReason]) -> dict[str, Any]:
    """`{"reason", "since", "archive_reason"}` for the status line.

    The reason is the first by `REASON_ORDER`. `archive_reason` is the stored
    code, carried only beside «archived»: a failed trainee is archived and
    opens on the same right, but «К-N16b» never writes «архів» about him, so
    the screen needs the code to say «Не пройшов стажування» instead.
    """
    reason = reasons[0]
    since = None
    archive_reason = None
    if reason == "archived" and person.archived_at is not None:
        since = to_kyiv(person.archived_at).date().isoformat()
        archive_reason = person.archive_reason
    elif reason == "not_started" and person.starts_on is not None:
        since = person.starts_on.isoformat()
    return {"reason": reason, "since": since, "archive_reason": archive_reason}


async def subject_for(
    db: AsyncSession, viewer: Worker, worker_id: int | None
) -> tuple[Worker, dict[str, Any] | None]:
    """The person whose card this is and its `off_roster`, or a 403 when no door opens.

    Every refusal below is the same status and the same sentence, and a
    viewer past the gate always runs both reads, so neither the body nor the
    number of queries tells a missing id from a hidden person.
    """
    if worker_id is None or worker_id == viewer.id:
        return viewer, None
    held = permissions_for(viewer)
    # An id no `workers.id` (int4) can hold is refused before any read: bound
    # into SQL it would overflow into a 500, which is a different answer
    # from the one a missing id gets.
    if Permission.SUBMIT_REPORTS not in held or not 1 <= worker_id <= MAX_WORKER_ID:
        raise HTTPException(status_code=403, detail=NOT_ON_ROSTER)
    for person in await foreman_service.get_allowed_workers(db, viewer):
        if person.id == worker_id:
            return person, None
    found = await _off_the_floor(db, worker_id)
    if found is not None:
        person, reasons = found
        rights = _reason_rights(viewer, held)
        if reasons and all(rights[reason] for reason in reasons):
            return person, _off_roster(person, reasons)
    raise HTTPException(status_code=403, detail=NOT_ON_ROSTER)


async def _foreman_today(
    db: AsyncSession, viewer: Worker, subject: Worker, now: datetime
) -> dict | None:
    """Who leads the person today: the owner of the shift their newest mark is in.

    A hidden foreman reads «приховано» below the stealth gate («Ж-15b»), as
    the author of a mark does everywhere else, and without his id: the id beside
    the mask would say who it is on every page that names people («Ж-15c»).
    """
    today = now.astimezone(KYIV_TZ).date()
    rows = (
        await db.execute(
            select(Shift.foreman_id, Attendance.marked_at)
            .join(Shift, Shift.id == Attendance.shift_id)
            .where(Shift.date == today, Attendance.worker_id == subject.id)
        )
    ).all()
    owners = [
        (marked_at, foreman_id)
        for foreman_id, marked_at in rows
        if foreman_id is not None and foreman_id != subject.id
    ]
    if not owners:
        return None
    # The newest mark decides; a row with no stamp is the oldest.
    owners.sort(key=lambda pair: pair[0].timestamp() if pair[0] else 0.0)
    foreman_id = owners[-1][1]
    name = (
        await db.execute(select(Worker.full_name).where(Worker.id == foreman_id))
    ).scalar_one_or_none()
    if not name:
        return None
    shown = (await stealth_mask(db, viewer)).author(name, foreman_id)
    return {"id": foreman_id if shown == name else None, "full_name": shown}


def _task_count(norm_day: Mapping[str, Any] | None, task: str) -> int:
    """The day's credited units of one task, from the `NormDay` the roster read."""
    if not norm_day:
        return 0
    return sum(
        int(article["count"])
        for block in norm_day.get("tasks", [])
        if block["task"] == task
        for article in block["articles"]
    )


def _today(row: dict[str, Any], norm_day: Mapping[str, Any] | None, now: datetime) -> dict | None:
    """«38 з 64 шт · норма зварювання», the tempo and the two forecast hours, or None.

    The task is the clock's — the one the person is on now — else the day's
    main one; the count is the units credited against its norm, as the phone's
    «Сьогодні» card counts them (`norm − packs_left`), else the credited units
    of that task. None when nothing at all was credited today and no clock runs.
    """
    clock = norm_day.get("clock") if norm_day else None
    output = row.get("today_output")
    if clock is None and output is None:
        return None
    if clock is not None:
        task = str(clock["task"])
    else:
        assert output is not None  # noqa: S101 — the guard above returned otherwise
        task = str(output["task"])
    norm = clock.get("norm") if clock else None
    packs_left = clock.get("packs_left") if clock else None
    done = (
        max(0, int(norm) - int(packs_left))
        if norm is not None and packs_left is not None
        else _task_count(norm_day, task)
    )
    tempo_seconds = clock.get("tempo_seconds") if clock else None
    fc = row.get("forecast")
    return {
        "date": now.astimezone(KYIV_TZ).date().isoformat(),
        "task": task,
        "unit_word": TASK_WORDS.get(task, task),
        "done": done,
        "norm": int(norm) if norm is not None else None,
        # Three decimals: a pack in 20 s is 0.333 min, and one decimal would
        # send the screen 18 s («У-3b»).
        "tempo_min": round(float(tempo_seconds) / 60, 3) if tempo_seconds else None,
        "forecast": (
            {"at_tempo": fc["at_tempo"], "with_evening": fc["with_evening"]} if fc else None
        ),
    }


async def _journal(
    db: AsyncSession, viewer: Worker, subject: Worker, held: list[Permission], is_self: bool
) -> list[dict] | None:
    """The card's last three journal lines, by the dossier tab's own rule.

    Somebody else's lines: `worker_journal.journal_reach`, the function that
    gates `GET /admin/worker/{id}/journal` and «Люди › Журнал» («Ж-14»), so the
    card never shows a line the tab beside it would refuse, nor the other way
    round. One's own: VIEW_OWN_LOGS, without the office and «Доступи» lines.
    Whose lines and which contact values («Ж-15» D1): `JournalSubjects`, as
    the tab; one's own card is always one's own to read (`own_card`).
    """
    reach: worker_journal.JournalReach | None
    if is_self:
        reach = worker_journal.OWN_REACH if Permission.VIEW_OWN_LOGS in held else None
    else:
        reach = worker_journal.journal_reach(held)
    if reach is None:
        return None
    lines = await worker_journal.worker_journal(
        db,
        subject.id,
        reach=reach,
        subjects=worker_journal.JournalSubjects.of(viewer, own_card=is_self),
        limit=JOURNAL_LINES,
    )
    return [{"at": line["created_at"], "text": line["details"]} for line in lines]


async def person_profile(
    db: AsyncSession,
    viewer: Worker,
    worker_id: int | None,
    *,
    now: datetime,
    viewing_as: bool = False,
) -> dict[str, Any]:
    """`GET /people/{id}/profile` and `/people/me/profile`: one card, keys by right."""
    subject, off_roster = await subject_for(db, viewer, worker_id)
    is_self = subject.id == viewer.id
    held = permissions_for(viewer)

    # Nobody leads an off-the-floor person's day, so it is not read at all.
    day: dict | None = None
    table = None
    if off_roster is None:
        rows = await forecast.day_rows(db, [subject.id], now)
        row, norm_day = rows[0]
        table = row.get("table")
        day = _today(row, norm_day, now)
    versions = await photo_versions(db, [subject.id])

    rates = None
    if is_self or Permission.EXPORT_SALARY in held:
        priced = await pay_rates.rate_now(db, subject)
        rates = [
            {
                "post": post_label(subject.specialization) if subject.specialization else None,
                "grade": priced["label"],
                "hourly": float(priced["amount"]),
            }
        ]

    month = None
    if is_self:
        today = now.astimezone(KYIV_TZ).date()
        pay = await payments.worker_payments(db, subject.id, today)
        month = {
            "month": pay["month"],
            "shifts": len(pay["days"]),
            "total": float(pay["totals"]["month"]),
        }

    return {
        "person": {
            "id": subject.id,
            "full_name": subject.full_name,
            "photo_version": versions.get(subject.id),
            "tab_no": subject.unique_code,
            "posts": [post_label(subject.specialization)] if subject.specialization else [],
            "table": (
                {
                    "label": table["label"],
                    "since": to_kyiv(datetime.fromisoformat(table["since"])).isoformat(),
                }
                if table
                else None
            ),
            "foreman": None if off_roster else await _foreman_today(db, viewer, subject, now),
            "is_self": is_self,
        },
        "badge": {
            "available": is_self and not viewing_as and phone_badges.offered_to(subject),
        },
        "page": Permission.ACCESS_CONTROL_PANEL in held,
        "off_roster": off_roster,
        "today": day,
        "rates": rates,
        "month": month,
        "journal": await _journal(db, viewer, subject, held, is_self),
    }
