"""One person card («Р-27» pass 3): the drawer, the page and the phone's «Профіль».

One read for all three frames, and the viewer's rights decide which keys come
back filled. A key the viewer may not read is `None`, never an empty list or a
zero: the screen draws a section only when its key is there, so «no right» and
«nothing to show» cannot look alike.

**Who may open whose card — the roster rule, and nothing else.** A person may
always open their own. Anybody else's card opens when that person is on the
viewer's roster: `foreman_service.get_allowed_workers`, the same list «Явка»
draws and every attendance write is checked against, so the card can never
show somebody the viewer could not mark. The roster is the foreman panel's —
`GET /foreman/workers` is behind SUBMIT_REPORTS — and a viewer without that
right has no roster at all, so for him every other card is refused: without
the gate a plain worker's «roster» would read as the whole visible plant
(`reach_of` answers «no_trade», which only narrows nothing). The director's
roster is everyone on the floor, as it is on «Явка». A refusal says
«Ця людина не у вашому списку».

What else is decided here, key by key:

* `rates` — another person's with EXPORT_SALARY («Оплати»), the right every
  other read of a rate is behind; your own always, as the cabinet's «Оплата»
  card already shows it (`GET /auth/profile/pay`).
* `month` — your own only: the figure the phone's «Оплата» card draws, from
  the same `payments.worker_payments`.
* `journal` — the last three lines of the person's journal: another person's
  with VIEW_ACTION_LOGS, read as that viewer's rights read the dossier's tab
  (money lines with EXPORT_SALARY, «Доступи» with MANAGE_ACCESSES); your own
  with VIEW_OWN_LOGS, without the money and the accesses lines — the payout
  sentence names the plant's rates, which the cabinet never carries.
* `badge` — whether a code may be shown: your own phone badge as `/auth/profile`
  offers it; nobody's else, because nothing in the product shows another
  person's code (the printed badge's code exists only on the sticker).
* `today` — the day under the roster's name, read by `forecast.day_rows`, the
  function behind `GET /foreman/shift/current/day`.

Money leaves as a float of hryvnias, the way «Щ» and `/auth/profile/pay` send
it: never a Decimal on the wire (invariant 5).
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime
from typing import Any

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from core.permissions import Permission
from core.schemas import post_label
from core.security import permissions_for
from core.timeutils import KYIV_TZ, to_kyiv
from database.models import Attendance, Shift, Worker
from services import (
    forecast,
    foreman_service,
    pay_rates,
    payments,
    phone_badges,
    worker_journal,
)
from services.photo_service import photo_versions

NOT_ON_ROSTER = "Ця людина не у вашому списку"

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


async def subject_for(db: AsyncSession, viewer: Worker, worker_id: int | None) -> Worker:
    """The person whose card this is, or a 403 when the roster rule refuses it."""
    if worker_id is None or worker_id == viewer.id:
        return viewer
    if Permission.SUBMIT_REPORTS not in permissions_for(viewer):
        raise HTTPException(status_code=403, detail=NOT_ON_ROSTER)
    for person in await foreman_service.get_allowed_workers(db, viewer):
        if person.id == worker_id:
            return person
    raise HTTPException(status_code=403, detail=NOT_ON_ROSTER)


async def _foreman_today(db: AsyncSession, subject: Worker, now: datetime) -> dict | None:
    """Who leads the person today: the owner of the shift their newest mark is in."""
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
    return {"id": foreman_id, "full_name": name} if name else None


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
        "tempo_min": round(float(tempo_seconds) / 60, 1) if tempo_seconds else None,
        "forecast": (
            {"at_tempo": fc["at_tempo"], "with_evening": fc["with_evening"]} if fc else None
        ),
    }


async def _journal(
    db: AsyncSession, subject: Worker, held: list[Permission], is_self: bool
) -> list[dict] | None:
    if is_self:
        if Permission.VIEW_OWN_LOGS not in held:
            return None
        sensitive = accesses = False
    else:
        if Permission.VIEW_ACTION_LOGS not in held:
            return None
        sensitive = Permission.EXPORT_SALARY in held
        accesses = Permission.MANAGE_ACCESSES in held
    lines = await worker_journal.worker_journal(
        db,
        subject.id,
        include_sensitive=sensitive,
        include_accesses=accesses,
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
    subject = await subject_for(db, viewer, worker_id)
    is_self = subject.id == viewer.id
    held = permissions_for(viewer)

    rows = await forecast.day_rows(db, [subject.id], now)
    row, norm_day = rows[0]
    table = row.get("table")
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
            "foreman": await _foreman_today(db, subject, now),
            "is_self": is_self,
        },
        "badge": {
            "available": is_self and not viewing_as and phone_badges.offered_to(subject),
        },
        "page": Permission.ACCESS_CONTROL_PANEL in held,
        "today": _today(row, norm_day, now),
        "rates": rates,
        "month": month,
        "journal": await _journal(db, subject, held, is_self),
    }
