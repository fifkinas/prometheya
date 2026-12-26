"""Which working days have been paid for, and settling the ones that have not.

The plant pays in cash. Until 27.08.2026 the record of who had been paid for
what was a notebook and two people's memory of it, and the question the owner
actually asked — «оплатити зараз і всі борги покажуться» — had no answer the
system could give.

Nothing here computes wages from scratch. The hours and the post held on each
day come out of `services/worked_days.py`, the same module the payroll workbook
reads, so the panel and the sheet cannot disagree about a day. What this module
owns is the other half: the fact of payment, and therefore the debt, which is
defined as **a day worked with no receipt line against it** — since «БХ-5»
(05.12.2026) only on or after «Виплати ведуться з» (`payouts_from`): the plant
pays cash outside the system, and with that date empty no day is a debt.

Two consequences worth stating, because they are choices and not accidents:

- **Archived people are not filtered out anywhere in this file.** They are the
  main case: somebody leaves and the last fortnight still has to be settled.
  Everything else in the product hides them; payments must not.
- **A paid day is frozen.** `paid_days` stores the hours and the amount as they
  were when the money changed hands. If a director later overrides that day,
  the receipt does not move with it — the difference becomes visible, which is
  the only way it can be argued about.
"""

import logging
from collections.abc import Sequence
from datetime import date, timedelta
from decimal import Decimal

from sqlalchemy import desc, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from core.days_phrase import days_phrase
from core.errors import ConflictError, NotFoundError, ValidationError
from core.money import hryvnia, per_hour
from core.post_groups import POST_GROUP_LABELS
from core.stealth import copied_name, stealth_mask
from core.timeutils import now_kyiv, to_kyiv, today_kyiv
from database.models import (
    AdminActionLog,
    PaidDay,
    Payout,
    PayrollSettings,
    Specialization,
    Worker,
)
from services import exported_day, pay_rates, worker_journal
from services.pay_rates import PricedRate, Pricing, load_pricing, rates_sentence
from services.self_attendance import refuse_own_hours
from services.spec_order import spec_priority_map, worker_sort_key
from services.worked_days import (
    WorkedDay,
    hours_amount,
    load_absent_days,
    load_worked_days,
)

logger = logging.getLogger(f"prometheya.{__name__}")

# The longest stretch «Оплати» draws as a grid («Р-21», owner 20.09.2026,
# item #31). A quarter: long enough for «what did the summer cost», short
# enough that ninety-odd columns still scroll inside their own box. The debt
# beside the grid is never bounded by it.
MAX_PERIOD_DAYS = 92

# «БХ-5» (plan P-131, amended 05.12.2026): every worked day is in exactly one of
# three states. The plant pays cash outside the system, so «no receipt» alone is
# not a debt: a day is `owed` only on or after «Виплати ведуться з»
# (`payroll_settings.payouts_from`), and with that date empty nothing is.
PAID = "paid"
OWED = "owed"
UNTRACKED = "untracked"


def pay_state(work_date: date, receipt: PaidDay | None, payouts_from: date | None) -> str:
    """`paid` — a live receipt line (any date: a receipt is a fact); `owed` — no
    receipt and worked on or after `payouts_from`; `untracked` — otherwise."""
    if receipt is not None:
        return PAID
    if payouts_from is not None and work_date >= payouts_from:
        return OWED
    return UNTRACKED


def _iso(day: date | None) -> str | None:
    return day.isoformat() if day is not None else None


async def payroll_settings(db: AsyncSession) -> PayrollSettings:
    """The singleton row — `pay_rates.payroll_settings`, kept here for its readers."""
    return await pay_rates.payroll_settings(db)


def month_bounds(month: date) -> tuple[date, date]:
    """The first and last day of the month `month` falls in.

    Computed rather than looked up in a table of lengths: February is the
    reason, and a leap year is the reason after that.

    December 9999 is the one month the step forward cannot represent, and it
    is reachable: `?month=` is a plain query parameter on both readers — the
    office panel and the worker's own cabinet. Refused here rather than in the
    two routes, so both are covered by one guard and neither can be forgotten;
    the 500 it replaces was the same ValueError either way.
    """
    first = month.replace(day=1)
    if first.year == date.max.year and first.month == 12:
        raise ValidationError("Некоректний місяць: оберіть місяць не пізніше грудня 9999 року")
    next_first = (
        first.replace(year=first.year + 1, month=1)
        if first.month == 12
        else first.replace(month=first.month + 1)
    )
    return first, next_first - timedelta(days=1)


async def _paid_by_date(db: AsyncSession, worker_id: int) -> dict[date, PaidDay]:
    """The person's LIVE receipt lines by date — a voided one settles nothing («Ш-6»)."""
    rows = (
        (
            await db.execute(
                select(PaidDay).where(PaidDay.worker_id == worker_id, PaidDay.voided_at.is_(None))
            )
        )
        .scalars()
        .all()
    )
    return {row.work_date: row for row in rows}


async def _voided_by_date(db: AsyncSession, worker_id: int) -> dict[date, list[dict]]:
    """The person's voided receipt lines by date, newest void first («Ш-6»).

    A voided receipt stays listed: the day is a debt again, and the screen
    still shows what was once handed over for it and who took it back.
    """
    rows = (
        await db.execute(
            select(PaidDay, Payout.voided_by_name, Payout.voided_by_id)
            .join(Payout, Payout.id == PaidDay.payout_id)
            .where(PaidDay.worker_id == worker_id, PaidDay.voided_at.isnot(None))
            .order_by(desc(PaidDay.voided_at), desc(PaidDay.id))
        )
    ).all()
    found: dict[date, list[dict]] = {}
    for line, voided_by_name, voided_by_id in rows:
        found.setdefault(line.work_date, []).append(
            {
                "payout_id": line.payout_id,
                "hours": line.hours.quantize(Decimal("0.01")),
                "amount": line.amount,
                "voided_at": line.voided_at.isoformat(),
                "voided_by_name": copied_name(voided_by_name, voided_by_id),
            }
        )
    return found


# «Ж-15b», «Ж-15c»: the fields that name whoever acted -- marked a day, paid,
# voided, set a rate, built a workbook -- are masked by the routes
# (`core.stealth.authors_for`): below the stealth gate a hidden author reads
# «приховано». Whose days are paid is not narrowed -- pay keeps its own gate,
# `export_salary`, or nobody could settle those people.


async def _marker_names(db: AsyncSession, days: Sequence[WorkedDay]) -> dict[int, str]:
    """Who the `marked_by_id` on each day belongs to, in one query.

    «Р-12» (the owner, 20.09.2026, item #20): a day on «Оплати» says who marked
    it and when, because «мені не поставили» and «мені поставили не те» are
    arguments that used to end with somebody walking to the shop floor to ask
    which foreman had the tablet that morning.

    A marker is almost always somebody who also worked that month, but not
    necessarily — a director correcting a day may have no marks of his own —
    so the ids are collected and looked up rather than read off a roster that
    happens to be at hand.
    """
    ids = {day.marked_by_id for day in days if day.marked_by_id is not None}
    if not ids:
        return {}
    rows = (await db.execute(select(Worker.id, Worker.full_name).where(Worker.id.in_(ids)))).all()
    return {row.id: row.full_name for row in rows}


def _receipts_of(paid: dict[date, PaidDay]) -> dict[int, dict]:
    """Each live receipt whole, by payout id: its days named, their count, its sum.

    «Щ-7» (P-162 D4): a paid day's receipt names exactly the days it settled,
    so a receipt with gaps never reads as the whole stretch paid. Built from
    the person's live lines already loaded — one receipt belongs to one person
    and a live receipt's lines are all live, so nothing is missing from it.
    """
    grouped: dict[int, list[PaidDay]] = {}
    for line in paid.values():
        grouped.setdefault(line.payout_id, []).append(line)
    return {
        payout_id: {
            "days": len(lines),
            "days_phrase": days_phrase(line.work_date for line in lines),
            "total": sum((line.amount for line in lines), Decimal(0)),
        }
        for payout_id, lines in grouped.items()
    }


def _frozen_rate(paid: PaidDay) -> dict | None:
    """The rate a receipt line was priced with; None on a line paid before «Щ»."""
    if paid.rate_amount is None:
        return None
    return {"amount": paid.rate_amount, "label": paid.rate_label or "", "source": "receipt"}


def _day_view(
    day: WorkedDay,
    amount: Decimal,
    rate: PricedRate,
    paid: PaidDay | None,
    markers: dict[int, str],
    voided: list[dict] | None = None,
    receipts: dict[int, dict] | None = None,
    *,
    payouts_from: date | None,
    exported: bool = False,
) -> dict:
    """One calendar cell: what was worked, what it is worth, whether it is settled.

    A paid day reports the amount from the receipt, not the recomputed one. The
    two differ exactly when the day was corrected after payment, and the number
    that was handed over is the true one.

    `receipt` carries the frozen pair separately, so the panel can put the
    timesheet's hours and the receipt's hours side by side when they disagree —
    which is a day corrected after payment, and the difference is the fact the
    freeze exists to preserve.
    """
    return {
        "date": day.work_date.isoformat(),
        "hours": day.hours.quantize(Decimal("0.01")),
        "spec_code": day.spec_code,
        "spec_label": day.spec_label,
        "amount": paid.amount if paid is not None else amount,
        # «Щ»: what an hour of this day costs and why — the person's own rate,
        # the post's, the default — or, once paid, what the line froze.
        "rate": _frozen_rate(paid) if paid is not None else rate.view(),
        "paid": paid is not None,
        # «БХ-5»: `paid` stays for a cached client; the state is what decides
        # whether an unsettled day is a debt («owed») or before the date
        # payouts are recorded from («untracked»).
        "pay_state": pay_state(day.work_date, paid, payouts_from),
        "payout_id": paid.payout_id if paid is not None else None,
        "receipt": (
            {
                "hours": paid.hours.quantize(Decimal("0.01")),
                "amount": paid.amount,
                # «Щ-7»: the whole receipt this day belongs to — which days,
                # how many, and the sum handed over for all of them.
                **(receipts or {}).get(paid.payout_id, {}),
            }
            if paid is not None
            else None
        ),
        # «Р-12». Null when the mark predates the column or the person who put
        # it there has since been deleted — the screen says «невідомо» rather
        # than inventing a name, because the whole point of the line is that it
        # settles an argument.
        "marked_by": (markers.get(day.marked_by_id) if day.marked_by_id is not None else None),
        "marked_at": day.marked_at.isoformat() if day.marked_at is not None else None,
        # «Ш-6»: receipts for this day that were cancelled, struck through on
        # «Оплати» with who cancelled them and when. Never a void button.
        "voided_receipts": voided or [],
        # «Р-27y» (P-228 D3): the day is on Drive now, so a change of its hours
        # asks for the reason in the same window. A read only: the write still
        # passes `exported_day.pass_exported_day`, which decides.
        "exported": exported,
    }


async def worker_payments(
    db: AsyncSession, worker_id: int, month: date, *, shipped_facts: bool = False
) -> dict:
    """One person's «Оплати» tab: a month of days, and everything still owed.

    The month is what the calendar draws. The debt is not bounded by it — the
    owner's «всі борги покажуться» means all of them, and an unpaid day from
    March is the whole reason this screen exists.

    Two readers since 03.09.2026: the office panel and the worker's own
    cabinet (`GET /auth/profile/pay`). One function on purpose — the phone
    and the office must never name two different sums for the same day. The
    `totals` block (earned today / three days / seven days / the viewed
    month) exists for the cabinet's header; the windows slide from the real
    today, not from the viewed month, because «скільки я заробив сьогодні»
    does not change when the calendar is paged back.

    Every day, unpaid day and absence carries `exported` («Р-27y»): whether
    the date is on Drive now. `shipped_facts` (the office only) adds
    `shipped_days`, those dates with what the «Х-9» confirmation says first
    (when, by whom, the correction number), so the pay window can stand the
    block open at once; the worker's own phone is told the flag alone.
    """
    worker = (await db.execute(select(Worker).where(Worker.id == worker_id))).scalar_one_or_none()
    if worker is None:
        raise NotFoundError("Працівника не знайдено")

    first, last = month_bounds(month)
    # One scan of this person's whole history: the debt is unbounded by
    # definition, and the month view is a slice of the same list. Cheap because
    # load_worked_days() reads only the shifts this person was marked in.
    days = await load_worked_days(db, worker_ids=[worker_id])
    pricing = await load_pricing(db, [worker_id])
    paid = await _paid_by_date(db, worker_id)
    voided = await _voided_by_date(db, worker_id)
    receipts = _receipts_of(paid)
    # Absences are drawn only for the month on screen: they explain a gap in
    # the calendar, and a gap is only visible where the calendar is. The debt,
    # by contrast, stays unbounded — an absent day owes nothing and never
    # enters it.
    absent = await load_absent_days(db, first, last, worker_ids=[worker_id])
    markers = await _marker_names(db, days)
    # «БХ-5»: read once; it decides which unsettled days are a debt.
    payouts_from = (await payroll_settings(db)).payouts_from
    # «Р-27y»: which of the dates on screen are on Drive: the month's every
    # past day (a blank one opens for a correction too) and every unpaid day,
    # whose row under the calendar opens the same window.
    today = today_kyiv()
    on_screen = {first + timedelta(days=n) for n in range((min(last, today) - first).days + 1)}
    on_screen.update(day.work_date for day in days if day.work_date not in paid)
    shipped = await exported_day.shipped_days(db, on_screen)

    month_days = []
    unpaid = []
    owed_days: list[date] = []
    debt_hours = Decimal(0)
    debt_amount = Decimal(0)

    totals = {
        "today": Decimal(0),
        "last3": Decimal(0),
        "week": Decimal(0),
        "month": Decimal(0),
    }

    # The unpaid set grouped by rate («Щ», decision 6): the pay panel shows a
    # line per rate in the selection, narrowed to the ticked days on the client
    # from the per-day figures below, and never asks which rate to use.
    by_rate: dict[tuple[str, Decimal, str], dict] = {}

    for day in days:
        rate = pricing.rate_for(day)
        amount = hours_amount(day.hours, rate.amount)
        receipt = paid.get(day.work_date)
        cancelled = voided.get(day.work_date)
        if first <= day.work_date <= last:
            month_days.append(
                _day_view(
                    day,
                    amount,
                    rate,
                    receipt,
                    markers,
                    cancelled,
                    receipts,
                    payouts_from=payouts_from,
                    exported=day.work_date in shipped,
                )
            )
        # «БХ-5»: `unpaid` stays every day without a live receipt — it is the
        # list a payout is made from, and paying an old day must stay possible.
        # The debt counts the `owed` ones only.
        if receipt is None:
            unpaid.append(
                _day_view(
                    day,
                    amount,
                    rate,
                    None,
                    markers,
                    cancelled,
                    payouts_from=payouts_from,
                    exported=day.work_date in shipped,
                )
            )
        if pay_state(day.work_date, receipt, payouts_from) == OWED:
            owed_days.append(day.work_date)
            debt_hours += day.hours
            debt_amount += amount
            group = by_rate.setdefault(
                (rate.label, rate.amount, rate.source),
                {
                    "label": rate.label,
                    "amount": rate.amount,
                    "source": rate.source,
                    "days": 0,
                    "hours": Decimal(0),
                    "total": Decimal(0),
                },
            )
            group["days"] += 1
            group["hours"] += day.hours
            group["total"] += amount
        # A settled day counts at the receipt's figure, an open one at the
        # recomputed price — the same rule _day_view draws by, so the header
        # is always the sum of the cells under it.
        counted = receipt.amount if receipt is not None else amount
        if day.work_date == today:
            totals["today"] += counted
        if today - timedelta(days=2) <= day.work_date <= today:
            totals["last3"] += counted
        if today - timedelta(days=6) <= day.work_date <= today:
            totals["week"] += counted
        if first <= day.work_date <= last:
            totals["month"] += counted

    answer = {
        "worker": {
            "id": worker.id,
            "full_name": worker.full_name,
            "specialization": worker.specialization,
            "is_archived": worker.archived_at is not None,
        },
        "month": f"{first:%Y-%m}",
        # The person's rate today («Щ»): the same shape a day's `rate` carries.
        "rate_now": pricing.rate_on(worker.id, worker.specialization or "", today).view(),
        "days": month_days,
        "absences": [
            {
                "date": a.work_date.isoformat(),
                "reason": a.reason,
                "exported": a.work_date in shipped,
            }
            for a in absent
        ],
        "unpaid": unpaid,
        "totals": totals,
        # «БХ-5»: «Виплати ведуться з», ISO or null — null means no debt is counted.
        "payouts_from": _iso(payouts_from),
        "debt": {
            "days": len(owed_days),
            "hours": debt_hours.quantize(Decimal("0.01")),
            "amount": debt_amount,
            "oldest": _iso(owed_days[0]) if owed_days else None,
            "by_rate": [
                {**group, "hours": group["hours"].quantize(Decimal("0.01"))}
                for group in by_rate.values()
            ],
        },
    }
    if shipped_facts:
        answer["shipped_days"] = {day.isoformat(): facts for day, facts in shipped.items()}
    return answer


async def own_payments(db: AsyncSession, worker_id: int, month: date) -> dict:
    """The worker's own pay tab (`/auth/profile/pay`, `/home/pay`): `worker_payments`
    with `unpaid` narrowed to the `owed` days («БХ-5»).

    The office keeps every unsettled day, because a payout is made from that
    list; the person's own phone is told only what the plant counts as owed —
    with no «Виплати ведуться з» that is nothing at all.
    """
    data = await worker_payments(db, worker_id, month)
    data["unpaid"] = [day for day in data["unpaid"] if day["pay_state"] == OWED]
    return data


# The label the journal names the setting by, and how an empty value is written.
PAYOUTS_FROM_LABEL = "Виплати ведуться з"
PAYOUTS_FROM_EMPTY = "не вказано"


def payout_settings_view(settings: PayrollSettings) -> dict:
    return {"payouts_from": _iso(settings.payouts_from)}


async def set_payouts_from(db: AsyncSession, payouts_from: date | None, actor: Worker) -> dict:
    """«Виплати ведуться з», journaled «було → стало» as `premium.set_settings` journals.

    A date in the future is allowed («рахуємо з 1 грудня»); an empty value
    switches the debt off everywhere. A save of the value already stored
    writes nothing.
    """
    settings = await payroll_settings(db)
    if settings.payouts_from != payouts_from:

        def shown(day: date | None) -> str:
            return PAYOUTS_FROM_EMPTY if day is None else f"{day:%d.%m.%Y}"

        text = f"«{PAYOUTS_FROM_LABEL}» {shown(settings.payouts_from)} → {shown(payouts_from)}"
        settings.payouts_from = payouts_from
        db.add(AdminActionLog(admin_name=actor.full_name, action_type="Оплати", description=text))
        await db.commit()
        logger.info("[PAYMENTS] %s changed the date payouts are recorded from", actor.id)
    return payout_settings_view(settings)


async def pay_days(
    db: AsyncSession,
    worker_id: int,
    work_dates: list[date],
    actor: Worker,
    comment: str | None = None,
    rate_override: Decimal | None = None,
) -> dict:
    """Settle the named days, each at the rate in force that day, or none of them.

    The client sends dates; it never sends amounts. Every figure is recomputed
    here from the attendance and the rates list («Щ»), because a screen that
    could name its own price is a screen that can be made to name any price.

    The one exception is the director's own: `rate_override` (the owner's
    answer (B), 16.10.2026) prices every selected day at one typed amount. The
    lines then freeze «вручну», and the journal line says what the list would
    have paid, so the difference is on record.
    """
    refuse_own_hours(actor, worker_id)
    worker = (await db.execute(select(Worker).where(Worker.id == worker_id))).scalar_one_or_none()
    if worker is None:
        raise NotFoundError("Працівника не знайдено")
    if not work_dates:
        raise ValidationError("Не обрано жодного дня")
    if rate_override is not None and rate_override <= 0:
        raise ValidationError("Ставка має бути більшою за нуль")

    wanted = sorted(set(work_dates))
    if wanted[-1] > today_kyiv():
        raise ValidationError("Не можна оплатити день, який ще не настав")

    days = await load_worked_days(db, wanted[0], wanted[-1], worker_ids=[worker_id])
    by_date = {day.work_date: day for day in days}

    missing = [d for d in wanted if d not in by_date]
    if missing:
        # Named, not counted: «один із днів» sends a person back to the
        # calendar to work out which one.
        shown = ", ".join(f"{d:%d.%m}" for d in missing[:5])
        raise ValidationError(f"Ці дні не відпрацьовані, платити нема за що: {shown}")

    pricing = await load_pricing(db, [worker_id], wanted[-1])
    by_list = [(by_date[d], pricing.rate_for(by_date[d])) for d in wanted]
    list_total = sum((hours_amount(day.hours, rate.amount) for day, rate in by_list), Decimal(0))
    override = pay_rates.manual(rate_override) if rate_override is not None else None
    priced = [
        (day, override or rate, hours_amount(day.hours, (override or rate).amount))
        for day, rate in by_list
    ]
    total = sum((amount for _, _, amount in priced), Decimal(0))

    payout = Payout(
        worker_id=worker.id,
        worker_name=worker.full_name,
        paid_by_id=actor.id,
        paid_by_name=actor.full_name,
        # NULL pair since «Щ»: the lines carry the rate each day was priced at.
        rate_high=None,
        rate_low=None,
        total_amount=total,
        comment=comment or None,
    )
    db.add(payout)
    # The id the day rows hang off; the transaction is still open, so a refusal
    # below takes the payout with it.
    await db.flush()

    # ON CONFLICT DO NOTHING against the natural key (invariant 8) — the
    # partial unique index over LIVE lines since «Ш-6», so a day whose receipt
    # was voided can be paid again — and then
    # count what actually landed. Two people pressing «Оплатити зараз» on the
    # same person at the same second is the case this exists for: the loser
    # writes nothing and is told which days were already settled, rather than
    # paying them a second time.
    landed = (
        (
            await db.execute(
                pg_insert(PaidDay)
                .values(
                    [
                        {
                            "payout_id": payout.id,
                            "worker_id": worker.id,
                            "work_date": day.work_date,
                            "hours": day.hours.quantize(Decimal("0.01")),
                            "spec_code": day.spec_code,
                            "amount": amount,
                            "rate_amount": rate.amount,
                            "rate_label": rate.label,
                        }
                        for day, rate, amount in priced
                    ]
                )
                .on_conflict_do_nothing(
                    index_elements=["worker_id", "work_date"],
                    index_where=PaidDay.voided_at.is_(None),
                )
                .returning(PaidDay.work_date)
            )
        )
        .scalars()
        .all()
    )

    already = [d for d in wanted if d not in set(landed)]
    if already:
        await db.rollback()
        shown = ", ".join(f"{d:%d.%m.%Y}" for d in already[:5])
        raise ConflictError(f"Ці дні вже оплачені: {shown}")

    first_day, last_day = wanted[0], wanted[-1]
    # `period` stays first–last for the callers that read it; every sentence
    # names the days as they are («Щ-7», P-162 D4), so a receipt with gaps
    # never reads as the whole stretch settled.
    period = (
        f"{first_day:%d.%m.%Y}"
        if first_day == last_day
        else f"{first_day:%d.%m.%Y}-{last_day:%d.%m.%Y}"
    )
    named = days_phrase(wanted)
    hours = sum((day.hours for day, _, _ in priced), Decimal(0))
    if override is not None:
        settled = (
            f"Оплачено «{worker.full_name}»: {len(wanted)} дн. за {named}, {hryvnia(total)}, "
            f"за сумою, введеною вручну: {per_hour(override.amount)} "
            f"(за списком було б {hryvnia(list_total)})"
        )
        header = f"ставка вручну: {per_hour(override.amount)} × {pay_rates.hours_text(hours)} год"
    else:
        header = f"ставки: {rates_sentence((rate, day.hours) for day, rate, _ in priced)}"
        settled = (
            f"Оплачено «{worker.full_name}»: {len(wanted)} дн. за {named}, "
            f"{hryvnia(total)} ({header})"
        )
    db.add(
        AdminActionLog(
            admin_name=actor.full_name,
            action_type="Оплати",
            description=settled,
            subject_worker_id=worker.id,
        )
    )
    worker_journal.record(
        db,
        worker_id=worker.id,
        actor_name=actor.full_name,
        action_type="payout",
        details=settled,
    )
    await db.commit()
    logger.info(
        "[ОПЛАТИ] %s оплатив %s дн. працівнику %s на суму %s",
        actor.full_name,
        len(wanted),
        worker.full_name,
        total,
    )

    return {
        "payout_id": payout.id,
        "days": len(wanted),
        "total_amount": total,
        "period": period,
        "days_phrase": named,
        # The receipt's header, derived from its lines.
        "rates": header,
    }


VOID_UNTRACKED = "запис про виплату знято, дні до обліку виплат"


async def void_payout(db: AsyncSession, payout_id: int, actor: Worker) -> dict:
    """Cancel one receipt whole: its days go back into the debt.

    All-or-nothing on purpose. A receipt records one handing-over of cash, and
    half a handing-over is not a thing that happened — a wrong receipt is
    cancelled and the correct days are paid again.

    A status since «Ш-6», never a delete (the owner's rule of 16.10.2026): the
    receipt and its `paid_days` are stamped `voided_at` together, the debt
    definition («a day worked with no live receipt line») recovers the days
    without touching the attendance, and the receipt stays listed as
    «Скасовано: {ПІБ}, {дата}». Locked, so two people cancelling one receipt
    at once serialise and the second is told who was first.
    """
    payout = (
        await db.execute(
            select(Payout)
            .options(selectinload(Payout.days))
            .where(Payout.id == payout_id)
            .with_for_update(of=Payout)
        )
    ).scalar_one_or_none()
    if payout is None:
        raise NotFoundError("Виплату не знайдено")
    refuse_own_hours(actor, payout.worker_id)
    if payout.voided_at is not None:
        voided_by = (await stealth_mask(db, actor)).name(payout.voided_by_id, payout.voided_by_name)
        raise ConflictError(
            f"Виплату вже скасовано: {voided_by or 'невідомо хто'}, "
            f"{to_kyiv(payout.voided_at):%d.%m.%Y}"
        )

    days_count = len(payout.days)
    total = payout.total_amount
    worker_name = payout.worker_name
    worker_id = payout.worker_id

    # «БХ-5»: «повернуто в борг» is true only of a day the debt counts. A
    # receipt for days before «Виплати ведуться з» (or with no date at all)
    # returns them to «до обліку виплат», and the journal says so.
    payouts_from = (await payroll_settings(db)).payouts_from
    owed_again = any(pay_state(line.work_date, None, payouts_from) == OWED for line in payout.days)
    returned = "дні повернуто в борг" if owed_again else VOID_UNTRACKED

    stamp = now_kyiv()
    payout.voided_at = stamp
    payout.voided_by_id = actor.id
    payout.voided_by_name = actor.full_name
    for line in payout.days:
        line.voided_at = stamp
    voided = (
        f"Скасував виплату №{payout_id} «{worker_name}»: "
        f"{days_count} дн., {hryvnia(total)} - {returned}"
    )
    db.add(
        AdminActionLog(
            admin_name=actor.full_name,
            action_type="Оплати",
            description=voided,
            subject_worker_id=worker_id,
        )
    )
    worker_journal.record(
        db,
        worker_id=worker_id,
        actor_name=actor.full_name,
        action_type="payout",
        details=voided,
    )
    await db.commit()
    logger.info(
        "[ОПЛАТИ] %s скасував виплату №%s працівнику %s (%s дн., %s)",
        actor.full_name,
        payout_id,
        worker_name,
        days_count,
        hryvnia(total),
    )
    return {
        "payout_id": payout_id,
        "days": days_count,
        "total_amount": total,
        # «БХ-5»: whether a returned day is a debt again — the toast says the
        # journal's sentence, not «повернуто в борг» about days that are not.
        "owed_again": owed_again,
    }


def check_period(first: date, last: date) -> None:
    """Refuse a period the grid cannot draw, naming the repair."""
    if last < first:
        raise ValidationError("Кінець періоду раніше за його початок. Поміняйте дати місцями.")
    if (last - first).days + 1 > MAX_PERIOD_DAYS:
        raise ValidationError(
            f"Період - не більше {MAX_PERIOD_DAYS} днів. Оберіть коротший проміжок "
            "або дивіться помісячно."
        )


async def _posts_of(db: AsyncSession, codes: set[str]) -> dict[str, tuple[str, str | None]]:
    """post code → (its name, its group), for the posts the grid's people hold.

    One query, and from the dictionary itself rather than the label cache: the
    cache refreshes on a timer, and a post renamed a minute ago must not be
    filtered under its old name on the one screen that pays for it.
    """
    if not codes:
        return {}
    rows = (
        await db.execute(
            select(Specialization.code, Specialization.label_uk, Specialization.group_code).where(
                Specialization.code.in_(codes)
            )
        )
    ).all()
    return {row.code: (row.label_uk, row.group_code) for row in rows}


async def month_grid(db: AsyncSession, month: date) -> dict:
    """The payments panel for one calendar month — `period_grid` over its bounds."""
    first, last = month_bounds(month)
    return await period_grid(db, first, last)


async def period_grid(db: AsyncSession, first: date, last: date) -> dict:
    """The payments panel: everybody down the side, the period's days across.

    A month is the ordinary period and the only one the arrows step through;
    since «Р-21» any stretch up to `MAX_PERIOD_DAYS` is drawn the same way, so
    a month is simply the period `month_bounds` names, and the two can never
    price one day differently. Cells are keyed by ISO date, because a period
    may cross the end of a month and «4» would then name two days.

    The grid is the period. The debt column beside it is NOT — it is everything
    the person is owed, whenever it was worked, because a fortnight left unpaid
    in March is invisible in a September grid and is exactly what somebody is
    looking for when they open this screen.

    That second figure costs a full pass over the plant's closed shifts. It is
    the same pass the payroll workbook makes for one month, over a longer
    window; if it ever stops being fast enough, the fix is a materialised
    balance per person, not a smaller answer.

    Each row carries the post's name, its group and the person's
    «Оформлення», so the screen filters by them without a second request —
    the viewer holds `export_salary`, which does not open the post dictionary.
    """
    check_period(first, last)

    days = await load_worked_days(db)
    # Unbounded on purpose: the debt column prices every unpaid day, after
    # `last` as well, and a personal entry that starts after the period must
    # price those days here exactly as «Оплати» prices them for the person.
    pricing: Pricing = await load_pricing(db, None)

    markers = await _marker_names(db, days)
    # Live lines only («Ш-6»): a voided receipt settles nothing.
    paid_rows = (
        (await db.execute(select(PaidDay).where(PaidDay.voided_at.is_(None)))).scalars().all()
    )
    paid_keys = {(row.worker_id, row.work_date): row for row in paid_rows}
    # «БХ-5»: read once; the debt column counts the `owed` days only.
    payouts_from = (await payroll_settings(db)).payouts_from

    # Only people who actually appear in the days: a person with no closed
    # shift behind them has nothing to be paid for and nothing to show.
    worker_ids = {day.worker_id for day in days if isinstance(day.worker_id, int)}
    workers = {
        w.id: w
        for w in (await db.execute(select(Worker).where(Worker.id.in_(worker_ids)))).scalars().all()
    }
    posts = await _posts_of(db, {w.specialization for w in workers.values() if w.specialization})

    rows: dict[int, dict] = {}
    for day in days:
        if not isinstance(day.worker_id, int):
            continue
        worker = workers.get(day.worker_id)
        if worker is None:
            continue
        post = worker.specialization
        # A free-text post the dictionary never held keeps its own spelling
        # and no group: it is still somebody's post, and «без групи» is what
        # the filter calls it.
        post_label, group_code = posts.get(post, (post, None)) if post else (None, None)
        row = rows.setdefault(
            day.worker_id,
            {
                "worker_id": worker.id,
                "full_name": worker.full_name,
                "specialization": post,
                "post_label": post_label,
                "group_code": group_code,
                "employment_kind": worker.employment_kind,
                "is_archived": worker.archived_at is not None,
                # «К-N16b»: the grid goes on paying for days already worked,
                # so the mark beside the name has to say which ending this
                # was. «Не пройшов стажування» is not «Архів», and the owner
                # asked that the second word never stand over the first kind
                # of person — here the grid is the one live screen they stay on.
                "archive_reason": worker.archive_reason,
                "cells": {},
                "period_hours": Decimal(0),
                "period_amount": Decimal(0),
                "debt_days": 0,
                "debt_amount": Decimal(0),
            },
        )
        amount = hours_amount(day.hours, pricing.rate_for(day).amount)
        receipt = paid_keys.get((day.worker_id, day.work_date))
        state = pay_state(day.work_date, receipt, payouts_from)

        if first <= day.work_date <= last:
            row["cells"][day.work_date.isoformat()] = {
                "hours": day.hours.quantize(Decimal("0.01")),
                "amount": receipt.amount if receipt is not None else amount,
                "paid": receipt is not None,
                "pay_state": state,
                # «Р-12»: the same pair the per-person calendar carries, so the
                # grid's tooltip and the day modal answer «хто відмітив» with
                # one sentence instead of two.
                "marked_by": (
                    markers.get(day.marked_by_id) if day.marked_by_id is not None else None
                ),
                "marked_at": day.marked_at.isoformat() if day.marked_at is not None else None,
            }
            row["period_hours"] += day.hours
            row["period_amount"] += receipt.amount if receipt is not None else amount

        if state == OWED:
            row["debt_days"] += 1
            row["debt_amount"] += amount

    # Invariant 28 («посада → прізвище → id»), through the one comparator, and
    # nothing else. Money is no more a sort key here than attendance is
    # anywhere else — a row must not move because somebody paid it.
    ranks = await spec_priority_map(db)
    people = [
        rows[w.id]
        for w in sorted((workers[wid] for wid in rows), key=lambda w: worker_sort_key(ranks, w))
    ]
    for row in people:
        row["period_hours"] = row["period_hours"].quantize(Decimal("0.01"))

    whole_month = month_bounds(first) == (first, last)
    return {
        "start": first.isoformat(),
        "end": last.isoformat(),
        # Set only when the period is exactly one calendar month — what the
        # arrows step through and what the title names.
        "month": f"{first:%Y-%m}" if whole_month else None,
        "days": [
            (first + timedelta(days=offset)).isoformat()
            for offset in range((last - first).days + 1)
        ],
        "groups": [{"code": code, "label": label} for code, label in POST_GROUP_LABELS.items()],
        # «БХ-5»: «Виплати ведуться з», ISO or null — null means no debt is counted.
        "payouts_from": _iso(payouts_from),
        "people": people,
        "totals": {
            "debt_days": sum(r["debt_days"] for r in people),
            "debt_amount": sum((r["debt_amount"] for r in people), Decimal(0)),
            "period_amount": sum((r["period_amount"] for r in people), Decimal(0)),
        },
    }
