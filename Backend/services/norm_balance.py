"""The norm balance: a short day made up on another, until the days are paid («КЯ-5», 25.10.2026).

The owner asked that a missed norm be counted, and that a short day be made up
on a good one while the days are not yet paid:
«в один день не добрал, в другой добрал — может компенсироваться»
Until this, `norms_service.day_norms` gave a percent per task per day and
nothing carried from one day to the next.

**The arithmetic.** Per Kyiv day, the day's percent is `norms_service.day_percent`
— every (task, article) pair with a norm, Σ count / norm × 100, the people
board's single figure — and the day's Δ is that percent − 100. A day counts
only when it has a norm AND some output: a day with no scan and no book line is
the timesheet's business (an absence, a day off), never −100, and a day whose
output carries no norm at all says nothing about the norm. Per article the Δ is
also given in units, `count − norm`, where the article has a norm.

**A debit-only day** («КЯ-5b», 30.10.2026). «КЯ-3» charges a defect −1 on the
day it was FOUND, so a producer with no scan that day used to lose the −1 from
the balance (it did reach that day's net count). Such a day is listed with its
debits as day-fractions — Δ = Σ −units / norm × 100 — WITHOUT the −100 base:
it is not a worked day, it has no day percent, and it is not counted in
`unpaid_days`. «29.10 — брак знайдено: −1 шт → −2,5 % (день без сканів)». The
window, the payouts and the resets treat it like any counted day.

**Paid days are frozen — by the premium receipt** («ПР-1», 07.11.2026). A day
is paid when a live `premium_paid_days` line names it (`void` false — a voided
premium receipt settles nothing). The premium is this balance's money
(`services/premium.py` nets the same Δ over a payout period), so its receipt
is what closes a day here; the salary receipt (`paid_days`) no longer does.
A paid day is listed, marked «оплачено», and left out of the balance: what was
handed over was handed over, and a good day after the payout does not reopen
it. The balance is Σ Δ over the UNPAID counted days of the range; `since` is
the first of them, so after a premium receipt it starts anew the day after
the receipt's last day.

**A reset** («КЯ-12», 30.10.2026, «Скинути баланс з дати…»). A dated row of
`norm_balance_resets`, never an edit. The person's row with the latest `at`
whose `reset_from` is on or before the range's end decides; the days before
`reset_from` are listed, marked «до скидання», and left out, exactly as paid
days are. With a reset in force and nothing counted after it the balance is 0
from `reset_from` — the figure starts again. A wrong reset is undone by a newer
reset with an earlier date; nothing is deleted (the «Ш» rule). The right is «КЯ-4»'s
CORRECT_PRODUCTION, own people only (`foreman_service.reaches`), never oneself.

**The units.** The balance in days is Δ ÷ 100 (−40 % reads «−0,4 дня»). In units it
is counted in the dominant article — the (task, article) pair with the most
counted units in the range that has a norm — as round(balance % / 100 × its
norm): «−0,4 дня ≈ −9 шт PRO-6S3P».

**Where it shows.** One person over any period (the panel's person card and
the «Ж-6» sheet), and over the last `WINDOW_DAYS` days for the people board and
the person's own phone, which have no period of their own.

**What it does not do.** It never changes what a day counts — `day_norms` owns
that, and the net rule of «КЯ-3» lands there, inherited here. It pays nothing
itself: `services/premium.py` reads the same days (`active_days`, `debit_days`,
`latest_resets`) and prices their Δ on the day's pay.

Cost: one `day_norms` (six queries) per counted day. The board and the phone
skip every day already paid for everybody it concerns, and every day before
the person's reset.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from datetime import date, timedelta
from typing import Any

from sqlalchemy import Date, cast, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from core.credit import credit_lines
from core.errors import ForbiddenError, NotFoundError, ValidationError
from core.stealth import NO_MASK, StealthMask, mask_person, stealth_mask
from core.timeutils import KYIV_TZ, now_kyiv, to_kyiv, today_kyiv
from database.models import (
    AdminActionLog,
    NormBalanceReset,
    PremiumPaidDay,
    Shift,
    StageEvent,
    Worker,
    WorkLog,
)
from services import credit_reads, norms_service
from services.foreman_service import on_the_floor_today, print_reach_of, reaches
from services.norms_service import LEGACY_TASK, STAGE_TASK, NormDay, day_bounds, day_percent
from services.spec_order import spec_priority_map, worker_sort_key

# The board's and the phone's window: a month, the longest the plant goes
# between pay talks. A day older than this is not on the board's figure; the
# person's card reads any period up to the panel's ceiling.
WINDOW_DAYS = 31

MINUS = "−"

# «КЯ-12»: the journal's section for a reset, and the reason's bounds (the
# schema says the lower one too, `ck_norm_balance_resets_reason`).
JOURNAL_ACTION = "Баланс норми"
RESET_REASON_MIN = 3
RESET_REASON_MAX = 200
RESET_REASON_SHORT = "Напишіть причину скидання балансу - щонайменше 3 символи"
RESET_REASON_LONG = "Причина скидання балансу - не довше 200 символів"
RESET_TOO_LATE = "Скинути баланс можна з дати не пізніше завтрашньої - виберіть іншу дату"
RESET_SELF = "Скинути власний баланс не можна - попросіть іншого, хто виправляє облік."
RESET_OFF_SECTION = "{name} - не ваша дільниця; баланс скидає бригадир або керівник зміни."
RESET_PERSON_NOT_FOUND = "Картку працівника не знайдено - її могли видалити. Оновіть список людей."


def _number(value: float, digits: int = 1) -> str:
    """«−0,4», «+1,2», «0»: the sign always, the Ukrainian comma, a real minus."""
    text = f"{abs(value):.{digits}f}".replace(".", ",")
    if text.strip("0,") == "":
        return "0"
    return f"{MINUS if value < 0 else '+'}{text}"


def days_text(days: float) -> str:
    """«−0,4 дня», «+1,0 дня», «0 днів»: a decimal is read in the genitive, as Ukrainian reads it."""
    number = _number(days)
    return f"{number} {'дня' if ',' in number else 'днів'}"


def balance_text(summary: dict[str, Any]) -> str | None:
    """«−0,4 дня ≈ −9 шт PRO-6S3P», or None when no unpaid day had a norm."""
    if summary.get("balance_days") is None:
        return None
    text = days_text(float(summary["balance_days"]))
    if summary.get("balance_units") is not None and summary.get("unit_article"):
        text += f" ≈ {_number(summary['balance_units'], 0)} шт {summary['unit_article']}"
    return text


def short_name(full_name: str) -> str:
    """«Шевченко О.» from «Шевченко Олена Петрівна» — the surname is stored first."""
    words = (full_name or "").split()
    if not words:
        return "-"
    if len(words) == 1:
        return words[0]
    return f"{words[0]} {words[1][0]}."


async def active_days(
    db: AsyncSession, start: date, end: date, worker_ids: list[int] | None
) -> dict[int, set[date]]:
    """Who has output on which Kyiv day of the range: a counted scan or a book line.

    The same two sources `day_norms` reads, so a day it would count is never
    missed here; a day listed here that `day_norms` finds nothing to count in
    simply drops out.
    """
    first, _ = day_bounds(start)
    _, last = day_bounds(end)
    scan_day = cast(func.timezone(KYIV_TZ.key, StageEvent.scanned_at), Date)
    scans = (
        select(StageEvent.worker_id, scan_day)
        .where(
            StageEvent.stage.in_(tuple(STAGE_TASK)),
            StageEvent.scanned_at >= first,
            StageEvent.scanned_at < last,
            StageEvent.worker_id.isnot(None),
        )
        .group_by(StageEvent.worker_id, scan_day)
    )
    book = (
        select(WorkLog.worker_id, Shift.date)
        .join(Shift, WorkLog.shift_id == Shift.id)
        .where(
            Shift.date >= start,
            Shift.date <= end,
            WorkLog.task_type.in_(tuple(LEGACY_TASK)),
            WorkLog.worker_id.isnot(None),
        )
        .group_by(WorkLog.worker_id, Shift.date)
    )
    if worker_ids is not None:
        scans = scans.where(StageEvent.worker_id.in_(worker_ids))
        book = book.where(WorkLog.worker_id.in_(worker_ids))
    out: dict[int, set[date]] = defaultdict(set)
    for statement in (scans, book):
        for worker_id, day in (await db.execute(statement)).all():
            out[int(worker_id)].add(day)
    return out


async def debit_days(
    db: AsyncSession, start: date, end: date, worker_ids: list[int] | None
) -> dict[int, set[date]]:
    """Who was charged a defect found on which Kyiv day of the range («КЯ-5b»).

    A debit lands on the day its defect was found (`core/credit.py`), so only
    the packs with a `tested_defect` in the range can carry one: an empty
    person list asks `pack_histories` for exactly those packs.
    """
    first, _ = day_bounds(start)
    _, last = day_bounds(end)
    histories = await credit_reads.pack_histories(db, first, last, worker_ids=())
    wanted = None if worker_ids is None else set(worker_ids)
    out: dict[int, set[date]] = defaultdict(set)
    for line in credit_lines(histories, first, last):
        if line.delta < 0 and (wanted is None or line.worker_id in wanted):
            out[line.worker_id].add(to_kyiv(line.at).date())
    return out


async def paid_days(
    db: AsyncSession, worker_ids: Iterable[int], start: date, end: date
) -> dict[int, set[date]]:
    """The days of the range a live premium receipt settled, per person («ПР-1»).

    `void` is mirrored from the receipt in the same transaction as its void, so
    the line alone answers. The WHERE follows
    `uq_premium_paid_days_worker_day_live` (worker, then day, live lines).
    """
    ids = sorted(set(worker_ids))
    out: dict[int, set[date]] = defaultdict(set)
    if not ids:
        return out
    for worker_id, day in (
        await db.execute(
            select(PremiumPaidDay.worker_id, PremiumPaidDay.day).where(
                PremiumPaidDay.worker_id.in_(ids),
                PremiumPaidDay.day >= start,
                PremiumPaidDay.day <= end,
                PremiumPaidDay.void.is_(False),
            )
        )
    ).all():
        out[int(worker_id)].add(day)
    return out


async def latest_resets(
    db: AsyncSession, worker_ids: Iterable[int], end: date, mask: StealthMask = NO_MASK
) -> dict[int, dict[str, Any]]:
    """Each person's reset in force on `end`: the latest `at` whose `reset_from` ≤ `end`.

    `mask` is the reader's: a reset by a hidden person reads «приховано» from
    here on, in the sentence `reset_note` too, where the name is shortened and
    the floor on the wire would not know it («Ж-15c»).

    One query for everybody (`ix_norm_balance_resets_worker_at`, person then
    time); a newer reset with an earlier date re-widens the balance.
    """
    ids = sorted(set(worker_ids))
    out: dict[int, dict[str, Any]] = {}
    if not ids:
        return out
    rows = (
        await db.execute(
            select(NormBalanceReset)
            .where(NormBalanceReset.worker_id.in_(ids), NormBalanceReset.reset_from <= end)
            .order_by(NormBalanceReset.worker_id, NormBalanceReset.at, NormBalanceReset.id)
        )
    ).scalars()
    for row in rows:
        assert row.worker_id is not None  # noqa: S101 — the WHERE names the person
        out[row.worker_id] = {
            "reset_from": row.reset_from,
            "reset_at": to_kyiv(row.at),
            "reset_by": mask.author(row.by_name, row.by_id),
            "reset_reason": row.reason,
        }
    return out


def _day_line(norm_day: NormDay, paid: bool, debit_only: bool = False) -> dict[str, Any] | None:
    """One counted day as the card lists it, or None when the day has no norm.

    A debit-only day («КЯ-5b») has no day percent: its Δ is the debits alone
    in day-fractions, without the −100 base.
    """
    percent, _ = day_percent(norm_day)
    if percent is None:
        return None
    tasks = []
    for task in norm_day["tasks"]:
        tasks.append(
            {
                "task": task["task"],
                "percent": None if task["percent"] is None else round(task["percent"], 1),
                "articles": [
                    {
                        "battery_name": article["battery_name"],
                        "count": article["count"],
                        "norm": article["norm"],
                        "delta_units": (
                            None
                            if article["norm"] is None
                            else article["count"] - (0 if debit_only else article["norm"])
                        ),
                    }
                    for article in task["articles"]
                ],
            }
        )
    return {
        "date": norm_day["date"],
        "paid": paid,
        "before_reset": False,
        "debit_only": debit_only,
        "debit_units": (
            sum(a["count"] for t in norm_day["tasks"] for a in t["articles"])
            if debit_only
            else None
        ),
        "source": norm_day["source"],
        "percent": None if debit_only else round(percent, 1),
        "delta_percent": round(percent if debit_only else percent - 100, 1),
        "tasks": tasks,
    }


def day_delta(norm_day: NormDay) -> float | None:
    """One counted day's Δ on the balance, as its card line says it, or None without a norm.

    «КЯ-15»: the day's strip prints the Δ under the drawing; it is read from
    `_day_line` so the strip and «Баланс норми» cannot say two numbers.
    """
    line = _day_line(norm_day, paid=False)
    return None if line is None else float(line["delta_percent"])


def reset_note(reset: dict[str, Any] | None) -> str | None:
    """«скинуто 30.10.2026, Іваненко О.: причина», or None without a reset."""
    if reset is None:
        return None
    return (
        f"скинуто {reset['reset_at']:%d.%m.%Y}, {short_name(reset['reset_by'])}: "
        f"{reset['reset_reason']}"
    )


def summarise(lines: list[dict[str, Any]], reset: dict[str, Any] | None = None) -> dict[str, Any]:
    """The balance of a person's counted days: Σ Δ over the unpaid ones after the reset.

    `lines` are `_day_line` results in date order. The dominant article is
    read from every counted day of the range, paid or not — it names the work
    the person does, which a payout does not change. With a reset in force
    and no counted day after it the balance is 0 from `reset_from`.
    """
    counted = [line for line in lines if not line["paid"] and not line["before_reset"]]
    units: dict[tuple[str, str], int] = defaultdict(int)
    norms: dict[tuple[str, str], int] = {}
    for line in lines:
        if line["debit_only"]:
            continue
        for task in line["tasks"]:
            for article in task["articles"]:
                if article["norm"] is None:
                    continue
                key = (task["task"], article["battery_name"])
                units[key] += article["count"]
                norms[key] = article["norm"]
    if counted:
        balance_percent: float | None = round(sum(line["delta_percent"] for line in counted), 1)
    else:
        balance_percent = 0.0 if reset is not None else None
    dominant = max(units, key=lambda key: (units[key], key[1], key[0])) if units else None
    balance_units = (
        round(balance_percent / 100 * norms[dominant])
        if balance_percent is not None and dominant is not None
        else None
    )
    if counted:
        since: str | None = counted[0]["date"]
    else:
        since = reset["reset_from"].isoformat() if reset is not None else None
    worked = [line for line in lines if not line["debit_only"]]
    return {
        "balance_percent": balance_percent,
        "balance_days": None if balance_percent is None else round(balance_percent / 100, 2),
        "balance_units": balance_units,
        "unit_article": dominant[1] if dominant and balance_units is not None else None,
        "unit_task": dominant[0] if dominant and balance_units is not None else None,
        "since": since,
        "unpaid_days": sum(1 for line in counted if not line["debit_only"]),
        "paid_days": sum(1 for line in worked if line["paid"]),
        "debit_days": sum(1 for line in counted if line["debit_only"]),
        "before_reset_days": sum(1 for line in lines if line["before_reset"] and not line["paid"]),
        "reset_from": None if reset is None else reset["reset_from"].isoformat(),
        "reset_at": None if reset is None else reset["reset_at"].isoformat(),
        "reset_by": None if reset is None else reset["reset_by"],
        "reset_reason": None if reset is None else reset["reset_reason"],
        "reset_note": reset_note(reset),
    }


async def person_balance(
    db: AsyncSession, worker_id: int, start: date, end: date, mask: StealthMask = NO_MASK
) -> dict[str, Any]:
    """One person's counted days over `[start, end]`, each marked paid or not, and the balance."""
    active = (await active_days(db, start, end, [worker_id])).get(worker_id, set())
    debits = (await debit_days(db, start, end, [worker_id])).get(worker_id, set()) - active
    paid = (await paid_days(db, [worker_id], start, end)).get(worker_id, set())
    reset = (await latest_resets(db, [worker_id], end, mask)).get(worker_id)
    lines: list[dict[str, Any]] = []
    for day in sorted(active | debits):
        norm_day = (await norms_service.day_norms(db, day, [worker_id]))[worker_id]
        line = _day_line(norm_day, day in paid, debit_only=day in debits)
        if line is not None:
            line["before_reset"] = reset is not None and day < reset["reset_from"]
            lines.append(line)
    summary = summarise(lines, reset)
    return {
        "worker_id": worker_id,
        "start": start.isoformat(),
        "end": end.isoformat(),
        **summary,
        "text": balance_text(summary),
        "days": lines,
    }


def window(day: date) -> tuple[date, date]:
    """The `WINDOW_DAYS` Kyiv days ending on `day`, both ends included."""
    return day - timedelta(days=WINDOW_DAYS - 1), day


async def window_balances(
    db: AsyncSession,
    day: date,
    worker_ids: list[int] | None = None,
    visible_only: bool = False,
    mask: StealthMask = NO_MASK,
) -> dict[int, dict[str, Any]]:
    """Everybody's balance over the window ending on `day` — the board's column.

    Only the days still unpaid for somebody with output on them, and on or
    after that person's reset, are read: such a day adds nothing to any
    balance, so it costs no `day_norms`. The dominant article is therefore
    read from the counted days here, which is the work the balance is about.

    `visible_only` leaves out people in stealth (`is_hidden`, `.isnot(True)`,
    invariant 4) before anything is counted — the board is a list of people,
    and stealth hides a person from every list, as the below-norm line and
    the charts do. A person's own phone reads their own figure without it.
    """
    start, end = window(day)
    active = await active_days(db, start, end, worker_ids)
    debits = await debit_days(db, start, end, worker_ids)
    people = set(active) | set(debits)
    if visible_only and people:
        visible = set(
            (
                await db.execute(
                    select(Worker.id).where(
                        Worker.id.in_(list(people)), Worker.is_hidden.isnot(True)
                    )
                )
            )
            .scalars()
            .all()
        )
        people &= visible
    paid = await paid_days(db, people, start, end)
    resets = await latest_resets(db, people, end, mask)
    owed: dict[date, list[int]] = defaultdict(list)
    debit_only: set[tuple[int, date]] = set()
    for worker_id in people:
        worked = active.get(worker_id, set())
        for owed_day in worked | debits.get(worker_id, set()):
            if owed_day in paid.get(worker_id, set()):
                continue
            reset = resets.get(worker_id)
            if reset is not None and owed_day < reset["reset_from"]:
                continue
            owed[owed_day].append(worker_id)
            if owed_day not in worked:
                debit_only.add((worker_id, owed_day))
    lines: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for owed_day in sorted(owed):
        norm_days = await norms_service.day_norms(db, owed_day, sorted(owed[owed_day]))
        for worker_id, norm_day in norm_days.items():
            line = _day_line(norm_day, paid=False, debit_only=(worker_id, owed_day) in debit_only)
            if line is not None:
                lines[worker_id].append(line)
    out: dict[int, dict[str, Any]] = {}
    for worker_id in set(lines) | set(resets):
        summary = summarise(lines.get(worker_id, []), resets.get(worker_id))
        out[worker_id] = {
            "worker_id": worker_id,
            **summary,
            "text": balance_text(summary),
        }
    return out


async def board(db: AsyncSession, day: date, mask: StealthMask = NO_MASK) -> dict[str, Any]:
    """The people board's «Баланс» column: the window and everybody's figure in it."""
    start, end = window(day)
    balances = await window_balances(db, day, visible_only=True, mask=mask)
    return {
        "start": start.isoformat(),
        "end": end.isoformat(),
        "people": [balances[worker_id] for worker_id in sorted(balances)],
    }


async def own_balance(
    db: AsyncSession, worker_id: int, day: date, mask: StealthMask = NO_MASK
) -> dict[str, Any] | None:
    """The person's own phone: the window's balance, or None when no unpaid day had a norm."""
    start, _ = window(day)
    found = (await window_balances(db, day, [worker_id], mask=mask)).get(worker_id)
    if found is None or found["balance_days"] is None:
        return None
    return {"window_start": start.isoformat(), **found}


async def reset_balance(
    db: AsyncSession, worker_id: int, reset_from: date, reason: str | None, actor: Worker
) -> dict[str, Any]:
    """«Скинути баланс з дати…» («КЯ-12»): a dated row, the journal line, the new summary.

    Refused: a reason under three characters or over 200, a date after
    tomorrow (the schema says both too), the actor's own balance at any rank,
    and a person who is not one of the actor's people (`reaches`). The person
    must be on the floor today (`on_the_floor_today`): a hidden, archived or
    not-yet-started card is answered as missing, like `recredit_event` — one
    answer, no oracle — so the journal line names only floor people. The
    answer is the person's balance over the window ending today.
    """
    text = " ".join((reason or "").split())
    if len(text) < RESET_REASON_MIN:
        raise ValidationError(RESET_REASON_SHORT)
    if len(text) > RESET_REASON_MAX:
        raise ValidationError(RESET_REASON_LONG)
    today = today_kyiv()
    if reset_from > today + timedelta(days=1):
        raise ValidationError(RESET_TOO_LATE)
    if worker_id == actor.id:
        raise ForbiddenError(RESET_SELF)
    person = (
        await db.execute(select(Worker).where(Worker.id == worker_id, *on_the_floor_today()))
    ).scalar_one_or_none()
    if person is None:
        raise NotFoundError(RESET_PERSON_NOT_FOUND)
    reach, own_posts = await print_reach_of(db, actor)
    if not reaches(actor, person, reach, own_posts):
        raise ForbiddenError(RESET_OFF_SECTION.format(name=mask_person(actor, person)["full_name"]))

    db.add(
        NormBalanceReset(
            worker_id=person.id,
            reset_from=reset_from,
            reason=text,
            by_id=actor.id,
            by_name=actor.full_name,
            at=now_kyiv(),
        )
    )
    db.add(
        AdminActionLog(
            admin_name=actor.full_name,
            action_type=JOURNAL_ACTION,
            description=(
                f"Скинуто баланс норми: {person.full_name}, з {reset_from:%d.%m.%Y}, "
                f"причина: {text}"
            ),
            subject_worker_id=person.id,
        )
    )
    await db.flush()
    await db.commit()
    start, end = window(today)
    return await person_balance(db, person.id, start, end, await stealth_mask(db, actor))


# Telegram's ceiling is 4 096 characters a message; a line of a hundred names
# would take most of it. Past this many the line names the count of the rest.
BELOW_NORM_NAMES = 30


async def below_norm_today(db: AsyncSession, day: date) -> list[tuple[str, float]]:
    """The people who scanned on `day` and came in under 100 %, as (short name, percent).

    Scans only: the end-of-day line is about the scanned floor, and a day read
    from the foreman's book is «Звірка»'s business. A person in stealth
    (`is_hidden`) is left out — the line is a broadcast to the brigade. In the
    plant's order of people (invariant 28), never by the percent.
    """
    below: dict[int, float] = {}
    for worker_id, norm_day in (await norms_service.day_norms(db, day)).items():
        if norm_day["source"] != "scans":
            continue
        percent, _ = day_percent(norm_day)
        if percent is not None and percent < 100:
            below[worker_id] = percent
    if not below:
        return []
    workers = (
        (
            await db.execute(
                select(Worker).where(Worker.id.in_(list(below)), Worker.is_hidden.isnot(True))
            )
        )
        .scalars()
        .all()
    )
    ranks = await spec_priority_map(db)
    return [
        (short_name(worker.full_name), below[worker.id])
        for worker in sorted(workers, key=lambda w: worker_sort_key(ranks, w))
    ]


def below_norm_line(people: list[tuple[str, float]]) -> str | None:
    """«Нижче норми сьогодні: Шевченко О. 72 %, …», or None when nobody was below."""
    if not people:
        return None
    shown = [f"{name} {round(percent)} %" for name, percent in people[:BELOW_NORM_NAMES]]
    rest = len(people) - len(shown)
    tail = f" і ще {rest}" if rest > 0 else ""
    return f"Нижче норми сьогодні: {', '.join(shown)}{tail}"


def sheet_line(summary: dict[str, Any]) -> str | None:
    """The person sheet's line under the days («Ж-6»), or None when no day had a norm.

    After a reset («КЯ-12»): «… з 31.10.2026 (скинуто 30.10.2026): …».
    """
    text = balance_text(summary)
    if text is not None:
        since = date.fromisoformat(summary["since"])
        reset = ""
        if summary.get("reset_at"):
            reset = f" (скинуто {date.fromisoformat(summary['reset_at'][:10]):%d.%m.%Y})"
        return f"Баланс норми за неоплачені дні з {since:%d.%m.%Y}{reset}: {text}"
    if summary.get("paid_days"):
        return "Баланс норми: усі дні з нормою оплачено"
    return None
