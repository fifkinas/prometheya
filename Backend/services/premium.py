"""The premium for exceeding the norm («ПР-1», design P-85, 07.11.2026) — the one place it is computed.

The people list, the person's preview, the payout and the void all read
`_period`, so the figure on the screen is the figure that is paid: there is no
second implementation to drift from it.

**The formula.** A counted day is a day with output that has a norm
(`norms_service.day_share`, both tasks together, exact) and marked hours on a
closed shift (`worked_days.load_worked_days`). Its pay is the rate in force
that day (`Pricing.rate_for`: personal → post → default) × the hours. Its Δ is
`(share − 1) × pay`: a day at 120 % on 1 500 ₴ is +300 ₴, a day at 80 % is
−300 ₴. A debit-only day («КЯ-5b», a defect charged on a day without output)
has `share ≤ 0`; its Δ is `share × pay` and its pay does not join the base of
the percent, because nobody worked to a norm on it; without hours it is 0.
Over the period:

    period % = 100 + Σ Δ / Σ pay × 100        (Σ pay over counted days)
    premium  = coefficient × Σ Δ              when period % > «Премія від»

so a day above the norm and a day below it net out, and a shortfall carries:
nothing is paid, nothing is written, and the next look starts from the same
first day. The gate is decided on the exact figure, never on the rounded one.

**The period** is fixed by the system, not chosen: it starts on the latest of
the day after the person's last live receipt, «Премія діє з», and the norm
balance's reset in force («КЯ-12»). Only its end («по») is picked, never later
than yesterday — today is still being made.

**Off until a date is set.** `payroll_settings.premium_from` is NULL after the
migration; while it is, nothing here computes a payable figure, and the pages
say `OFF`. No job, scan or export writes a premium: only a holder of
`EXPORT_SALARY` pressing «Виплатити премію» does.

**Frozen at the receipt.** The coefficient, the rate, the hours and every
day's Δ are copied onto the receipt and its lines (`premium_payouts`,
`premium_paid_days`). The money is rounded once: the base and the premium are
the exact Σ quantized to the kopiyka, never a sum of rounded days. A void is a
status with its reason; it releases the days, and only a person's latest live
receipt can be voided — the next period starts after it, so a voided receipt
in the middle could never be settled again.

**What a premium-paid day freezes.** The norm balance counts only the days no
live premium line holds (`norm_balance.paid_days`), and a correction
(«КЯ-4») or an article change («КЯ-14») on such a day is refused with
`PAID_DAY_REFUSAL` (`premium_paid_day`).
"""

from __future__ import annotations

import logging
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal
from fractions import Fraction
from math import floor
from typing import Any, Literal

from sqlalchemy import func, select, update
from sqlalchemy import text as sql_text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from core.errors import ConflictError, NotFoundError, ValidationError
from core.money import hryvnia
from core.plural import plural
from core.schemas import post_label
from core.stealth import stealth_mask
from core.timeutils import now_kyiv, to_kyiv, today_kyiv
from database.models import (
    AdminActionLog,
    PayrollSettings,
    PremiumPaidDay,
    PremiumPayout,
    Specialization,
    Worker,
)
from services import norms_service, worker_journal
from services.norm_balance import active_days, debit_days, latest_resets
from services.norms_service import day_bounds
from services.pay_rates import JOURNAL, Pricing, load_pricing, payroll_settings
from services.self_attendance import refuse_own_hours
from services.spec_order import spec_priority_map, spec_rank, worker_sort_key
from services.worked_days import WorkedDay, load_worked_days

logger = logging.getLogger(f"prometheya.{__name__}")

KOPIYKA = Decimal("0.01")
COEFFICIENT_LOW = Decimal("1.00")
COEFFICIENT_HIGH = Decimal("3.00")
THRESHOLD_LOW = 100
THRESHOLD_HIGH = 200
# NUMERIC(6, 1): a day or a period at a hundred thousand per cent is a card's
# norm typed wrong, not a premium.
PERCENT_CEILING = Fraction(99_999)
VOID_REASON_MIN = 3
VOID_REASON_MAX = 200
NOTE_MAX = 500
RECEIPTS_MAX_DAYS = 92
# The people list keeps a person whose period is empty for this long after
# their last receipt, so the receipt can still be read and voided from there.
RECENT_RECEIPT_DAYS = 31

OFF = "Премію не ввімкнено - задайте «Премія діє з»"
COEFFICIENT_OUT_OF_RANGE = "Коефіцієнт премії - від 1,00 до 3,00"
THRESHOLD_OUT_OF_RANGE = "«Премія від» - від 100 до 200 % норми. Введіть ціле число відсотків"
END_NOT_YET = "Премію рахують по вчорашній день - виберіть дату не пізніше {day}"
NOTHING_YET = "Період премії починається {start} - днів у ньому ще немає"
NOTHING_COUNTED = "У періоді немає дня з нормою і відміченою явкою - премії немає"
WAITING = "Явку не відмічено за {n} {days} - премія чекає"
BELOW_GATE = "Період не вище {gate} % - премії немає; {carry} переходить далі"
CARRY_SHORT = "недобір {amount}"
CARRY_OVER = "база {amount}"
LESS_THAN_KOPIYKA = "Премія менша за копійку - платити нічого"
PERCENT_TOO_HIGH = "{day}: {percent} % норми - так не буває; перевірте норму на картці виробу"
AMOUNT_MOVED = (
    "Премія змінилася, поки сторінка була відкрита: тепер {amount}. Перевірте й натисніть ще раз"
)
DAY_ALREADY_PAID = "Цей день уже оплачено премією: {days}"
VOID_REASON_SHORT = "Напишіть причину анулювання - щонайменше 3 символи"
VOID_REASON_LONG = "Причина анулювання - не довше 200 символів"
NOTE_TOO_LONG = "Примітка до премії - не довше 500 символів"
ALREADY_VOID = "Премію вже анульовано: {name}, {date}"
NOT_LATEST = "Анулювати можна лише останню премію людини - спершу анулюйте премію за {period}"
RECEIPT_NOT_FOUND = "Квитанцію премії не знайдено - оновіть сторінку"
PERSON_NOT_FOUND = "Працівника не знайдено - картку могли видалити. Оновіть список людей"
RECEIPTS_TOO_LONG = "Квитанції премій показують за період до 92 днів - звузьте його"
RECEIPTS_BACKWARDS = "Початок періоду пізніше за кінець - поміняйте дати місцями"
PAID_DAY_REFUSAL = (
    "День уже оплачено премією (квитанція від {receipt}): {day} у {name} - спершу анулюйте премію"
)

Kind = Literal["counted", "debit", "no_hours", "no_norm"]
# What the day table says beside a day that does not count the plain way.
KIND_NOTE: dict[str, str | None] = {
    "counted": None,
    "debit": "лише брак",
    "no_hours": "явку не відмічено",
    "no_norm": "без норми",
}


def _kopecks(value: Fraction) -> Decimal:
    """Round to the kopiyka, half away from zero — once, at the receipt."""
    hundred = value * 100
    whole = floor(abs(hundred) + Fraction(1, 2))
    return (Decimal(whole if hundred >= 0 else -whole) / 100).quantize(KOPIYKA)


def _tenth(value: Fraction) -> Decimal:
    """A percent to one decimal, half away from zero, the way the board rounds it."""
    tens = value * 10
    whole = floor(abs(tens) + Fraction(1, 2))
    return (Decimal(whole if tens >= 0 else -whole) / 10).quantize(Decimal("0.1"))


def _comma(value: Decimal, places: int = 2) -> str:
    """«1,30» — a coefficient inside a Ukrainian sentence."""
    return f"{value:.{places}f}".replace(".", ",")


def _signed(amount: Decimal) -> str:
    """«+1 240 ₴» / «−430 ₴» — `hryvnia` already writes the true minus."""
    return f"+{hryvnia(amount)}" if amount > 0 else hryvnia(amount)


def _span(first: date, last: date) -> str:
    """«01–07.11» — the period as the footer and the phone write it."""
    if first == last:
        return f"{first:%d.%m}"
    if (first.year, first.month) == (last.year, last.month):
        return f"{first:%d}-{last:%d.%m}"
    return f"{first:%d.%m}-{last:%d.%m}"


@dataclass(frozen=True)
class DayLine:
    """One day of a period as the premium reads it."""

    day: date
    kind: Kind
    share: Fraction | None
    hours: Decimal | None
    rate: Decimal | None
    pay: Fraction = Fraction(0)
    delta: Fraction = Fraction(0)

    @property
    def settled(self) -> bool:
        """A line the receipt writes: it moved the period's money, or a debit had nowhere to land."""
        return self.kind in ("counted", "debit")


@dataclass
class Period:
    """A person's open period and everything it adds up to."""

    worker_id: int
    start: date | None
    end: date
    coefficient: Decimal
    threshold: int
    lines: list[DayLine] = field(default_factory=list)

    @property
    def enabled(self) -> bool:
        return self.start is not None

    @property
    def waiting(self) -> list[date]:
        return [line.day for line in self.lines if line.kind == "no_hours"]

    @property
    def counted(self) -> list[DayLine]:
        return [line for line in self.lines if line.kind == "counted"]

    @property
    def sum_pay(self) -> Fraction:
        return sum((line.pay for line in self.counted), Fraction(0))

    @property
    def sum_delta(self) -> Fraction:
        return sum((line.delta for line in self.lines if line.settled), Fraction(0))

    @property
    def percent(self) -> Fraction | None:
        """100 + Σ Δ / Σ pay × 100, exact; None without a counted day."""
        pay = self.sum_pay
        if pay == 0:
            return None
        return 100 + self.sum_delta / pay * 100

    @property
    def base(self) -> Decimal:
        return _kopecks(self.sum_delta)

    @property
    def above_gate(self) -> bool:
        percent = self.percent
        return percent is not None and percent > self.threshold

    @property
    def amount(self) -> Decimal | None:
        """The premium, quantized once from the exact Σ Δ, or None below the gate."""
        if not self.above_gate:
            return None
        return _kopecks(Fraction(self.coefficient) * self.sum_delta)

    @property
    def reason(self) -> str | None:
        """Why the button is disabled, in the words the page prints; None when it may pay."""
        if self.start is None:
            return OFF
        if self.start > self.end:
            return NOTHING_YET.format(start=f"{self.start:%d.%m.%Y}")
        waiting = self.waiting
        if waiting:
            n = len(waiting)
            shown = ", ".join(f"{day:%d.%m}" for day in waiting[:5])
            return f"{WAITING.format(n=n, days=plural(n, 'день', 'дні', 'днів'))} ({shown})"
        for line in self.lines:
            if line.share is not None and abs(line.share * 100) > PERCENT_CEILING:
                return PERCENT_TOO_HIGH.format(
                    day=f"{line.day:%d.%m.%Y}", percent=_tenth(line.share * 100)
                )
        percent = self.percent
        if percent is None:
            return NOTHING_COUNTED
        if not self.above_gate:
            base = self.base
            carry = (CARRY_SHORT if base < 0 else CARRY_OVER).format(amount=_signed(base))
            return BELOW_GATE.format(gate=self.threshold, carry=carry)
        amount = self.amount
        if amount is None or amount <= 0:
            return LESS_THAN_KOPIYKA
        return None

    def view(self) -> dict[str, Any]:
        """The period as the API sends it: every amount and percent a string."""
        percent = self.percent
        amount = self.amount
        reason = self.reason
        return {
            "start": self.start.isoformat() if self.start is not None else None,
            "end": self.end.isoformat(),
            "enabled": self.enabled,
            "coefficient": str(self.coefficient),
            "threshold": self.threshold,
            "days": [
                {
                    "date": line.day.isoformat(),
                    "kind": line.kind,
                    "note": KIND_NOTE[line.kind],
                    "percent": (
                        None
                        if line.share is None or line.kind == "debit"
                        else str(_tenth(line.share * 100))
                    ),
                    "debit_percent": (
                        str(_tenth(line.share * 100))
                        if line.kind == "debit" and line.share is not None
                        else None
                    ),
                    "hours": None if line.hours is None else str(line.hours.quantize(KOPIYKA)),
                    "rate": None if line.rate is None else str(line.rate),
                    "delta": str(_kopecks(line.delta)) if line.settled else None,
                }
                for line in self.lines
            ],
            "counted_days": len(self.counted),
            "waiting_days": len(self.waiting),
            "percent": None if percent is None else str(_tenth(percent)),
            "base": str(self.base),
            "amount": None if amount is None else str(amount),
            "payable": reason is None,
            "reason": reason,
            "span": (
                _span(self.start, self.end)
                if self.start is not None and self.start <= self.end
                else None
            ),
        }


def settings_view(settings: PayrollSettings) -> dict[str, Any]:
    """The three numbers of the premium, as the settings form reads them."""
    return {
        "coefficient": str(settings.premium_coefficient),
        "threshold": settings.piece_bonus_threshold,
        "premium_from": (
            settings.premium_from.isoformat() if settings.premium_from is not None else None
        ),
        "enabled": settings.premium_from is not None,
        "off_text": None if settings.premium_from is not None else OFF,
    }


def _last_day(end: date | None) -> date:
    """The period's «по»: yesterday by default, never today or later."""
    yesterday = today_kyiv() - timedelta(days=1)
    if end is None:
        return yesterday
    if end > yesterday:
        raise ValidationError(END_NOT_YET.format(day=f"{yesterday:%d.%m.%Y}"))
    return end


async def _starts(
    db: AsyncSession, settings: PayrollSettings, worker_ids: Iterable[int], end: date
) -> dict[int, date]:
    """Each person's first day: the latest of the day after the last live receipt, the switch and the reset."""
    ids = sorted(set(worker_ids))
    if settings.premium_from is None or not ids:
        return {}
    last_to = {
        int(worker_id): day
        for worker_id, day in (
            await db.execute(
                select(PremiumPayout.worker_id, func.max(PremiumPayout.date_to))
                .where(PremiumPayout.worker_id.in_(ids), PremiumPayout.voided_at.is_(None))
                .group_by(PremiumPayout.worker_id)
            )
        ).all()
    }
    resets = await latest_resets(db, ids, end)
    out: dict[int, date] = {}
    for worker_id in ids:
        start = settings.premium_from
        if worker_id in last_to:
            start = max(start, last_to[worker_id] + timedelta(days=1))
        reset = resets.get(worker_id)
        if reset is not None:
            start = max(start, reset["reset_from"])
        out[worker_id] = start
    return out


async def _posts(db: AsyncSession, workers: Iterable[Worker]) -> dict[str, str]:
    """post code → its Ukrainian name, for the people in hand."""
    codes = {w.specialization for w in workers if w.specialization}
    if not codes:
        return {}
    rows = (
        await db.execute(
            select(Specialization.code, Specialization.label_uk).where(
                Specialization.code.in_(codes)
            )
        )
    ).all()
    return {row.code: row.label_uk for row in rows}


def _priced(pricing: Pricing, worked: WorkedDay | None) -> tuple[Decimal | None, Decimal | None]:
    """The hours and the rate of a marked day, or a pair of None without a mark."""
    if worked is None:
        return None, None
    return worked.hours, pricing.rate_for(worked).amount


async def _lines(
    db: AsyncSession,
    starts: dict[int, date],
    end: date,
    workers: dict[int, Worker],
    active: dict[int, set[date]] | None = None,
    debits: dict[int, set[date]] | None = None,
) -> dict[int, list[DayLine]]:
    """Every day of every named period, priced: six queries a day for the people on it."""
    ids = sorted(worker_id for worker_id, start in starts.items() if start <= end)
    out: dict[int, list[DayLine]] = defaultdict(list)
    if not ids:
        return out
    first = min(starts[worker_id] for worker_id in ids)
    if active is None:
        active = await active_days(db, first, end, ids)
    if debits is None:
        debits = await debit_days(db, first, end, ids)
    wanted: dict[date, list[int]] = defaultdict(list)
    for worker_id in ids:
        start = starts[worker_id]
        for day in active.get(worker_id, set()) | debits.get(worker_id, set()):
            if start <= day <= end:
                wanted[day].append(worker_id)
    if not wanted:
        return out
    worked = {
        (day.worker_id, day.work_date): day
        for day in await load_worked_days(db, first, end, worker_ids=ids)
        if isinstance(day.worker_id, int)
    }
    pricing = await load_pricing(db, ids, end)
    for day in sorted(wanted):
        norm_days = await norms_service.day_norms(db, day, sorted(wanted[day]))
        for worker_id in sorted(wanted[day]):
            norm_day = norm_days[worker_id]
            if not norm_day["tasks"]:
                continue
            share = norms_service.day_share(norm_day)
            marked = worked.get((worker_id, day))
            hours, rate = _priced(pricing, marked)
            has_hours = hours is not None and hours > 0
            if day not in active.get(worker_id, set()):
                if share is None:
                    continue
                if has_hours and rate is not None and hours is not None:
                    pay = Fraction(hours) * Fraction(rate)
                    out[worker_id].append(
                        DayLine(day, "debit", share, hours, rate, Fraction(0), share * pay)
                    )
                else:
                    # No hours: the debit moves no money, and the line is still
                    # written, so the balance starts anew after the receipt.
                    worker = workers.get(worker_id)
                    post = worker.specialization if worker is not None else None
                    own = pricing.rate_on(worker_id, post or "", day).amount
                    out[worker_id].append(DayLine(day, "debit", share, Decimal(0), own))
                continue
            if share is None:
                out[worker_id].append(DayLine(day, "no_norm", None, hours, rate))
                continue
            if not has_hours or rate is None or hours is None:
                out[worker_id].append(DayLine(day, "no_hours", share, hours, rate))
                continue
            pay = Fraction(hours) * Fraction(rate)
            out[worker_id].append(
                DayLine(day, "counted", share, hours, rate, pay, (share - 1) * pay)
            )
    return out


async def _period(db: AsyncSession, settings: PayrollSettings, worker: Worker, end: date) -> Period:
    """One person's open period up to `end` — what the preview shows and the payout pays."""
    period = Period(
        worker_id=worker.id,
        start=None,
        end=end,
        coefficient=settings.premium_coefficient,
        threshold=settings.piece_bonus_threshold,
    )
    starts = await _starts(db, settings, [worker.id], end)
    if worker.id not in starts:
        return period
    period.start = starts[worker.id]
    period.lines = (await _lines(db, starts, end, {worker.id: worker})).get(worker.id, [])
    return period


def _receipt_view(
    payout: PremiumPayout, names: dict[int, str], worker_name: str | None = None
) -> dict[str, Any]:
    return {
        "id": payout.id,
        "worker_id": payout.worker_id,
        "full_name": worker_name,
        "date_from": payout.date_from.isoformat(),
        "date_to": payout.date_to.isoformat(),
        "span": _span(payout.date_from, payout.date_to),
        "base_amount": str(payout.base_amount),
        "coefficient": str(payout.coefficient),
        "amount": str(payout.amount),
        "percent": str(payout.percent),
        "days_count": payout.days_count,
        "paid_at": to_kyiv(payout.paid_at).isoformat(),
        "paid_by": names.get(payout.paid_by_id) if payout.paid_by_id is not None else None,
        "voided_at": to_kyiv(payout.voided_at).isoformat() if payout.voided_at else None,
        "voided_by": (names.get(payout.voided_by_id) if payout.voided_by_id is not None else None),
        "void_reason": payout.void_reason,
        "note": payout.note,
        "live": payout.voided_at is None,
    }


async def _names(db: AsyncSession, ids: Iterable[int | None]) -> dict[int, str]:
    wanted = sorted({i for i in ids if i is not None})
    if not wanted:
        return {}
    rows = (
        await db.execute(select(Worker.id, Worker.full_name).where(Worker.id.in_(wanted)))
    ).all()
    return {int(row.id): row.full_name for row in rows}


async def _receipts_of(db: AsyncSession, worker_id: int) -> list[dict[str, Any]]:
    """A person's receipts, the newest first, voided ones included and marked."""
    payouts = (
        (
            await db.execute(
                select(PremiumPayout)
                .where(PremiumPayout.worker_id == worker_id)
                .order_by(PremiumPayout.paid_at.desc(), PremiumPayout.id.desc())
            )
        )
        .scalars()
        .all()
    )
    names = await _names(db, [p.paid_by_id for p in payouts] + [p.voided_by_id for p in payouts])
    return [_receipt_view(payout, names) for payout in payouts]


async def _worker(db: AsyncSession, worker_id: int) -> Worker:
    worker = await db.get(Worker, worker_id)
    if worker is None:
        raise NotFoundError(PERSON_NOT_FOUND)
    return worker


def _person_view(worker: Worker, posts: dict[str, str], ranks: dict[str, int]) -> dict[str, Any]:
    post = worker.specialization
    return {
        "worker_id": worker.id,
        "full_name": worker.full_name,
        "specialization": post,
        "post_label": posts.get(post, post) if post else None,
        # The screen sorts by `compareWorkers` («посада → прізвище → id»).
        "spec_order": spec_rank(ranks, worker),
        "is_archived": worker.archived_at is not None,
    }


async def person(db: AsyncSession, worker_id: int, end: date | None = None) -> dict[str, Any]:
    """The person's page: the open period day by day, what it pays, and the receipts."""
    last = _last_day(end)
    worker = await _worker(db, worker_id)
    settings = await payroll_settings(db)
    period = await _period(db, settings, worker, last)
    return {
        "worker": _person_view(worker, await _posts(db, [worker]), await spec_priority_map(db)),
        "settings": settings_view(settings),
        "period": period.view(),
        "receipts": await _receipts_of(db, worker_id),
    }


async def people(db: AsyncSession, end: date | None = None) -> dict[str, Any]:
    """«Оплати → Премії»: everybody with output in their open period, or a recent receipt.

    Ordered «посада → прізвище → id» (invariant 28); money is never a sort key.
    Archived people stay: a person who left is still owed the premium they made.
    """
    last = _last_day(end)
    settings = await payroll_settings(db)
    out: dict[str, Any] = {"end": last.isoformat(), "settings": settings_view(settings)}
    if settings.premium_from is None:
        out["people"] = []
        return out
    first = settings.premium_from
    active = await active_days(db, first, last, None) if first <= last else {}
    debits = await debit_days(db, first, last, None) if first <= last else {}
    recent_from, _ = day_bounds(last - timedelta(days=RECENT_RECEIPT_DAYS))
    latest: dict[int, PremiumPayout] = {}
    for payout in (
        (
            await db.execute(
                select(PremiumPayout)
                .where(PremiumPayout.voided_at.is_(None))
                .order_by(PremiumPayout.worker_id, PremiumPayout.date_to, PremiumPayout.id)
            )
        )
        .scalars()
        .all()
    ):
        latest[payout.worker_id] = payout
    candidates = set(active) | set(debits)
    candidates |= {wid for wid, p in latest.items() if p.paid_at >= recent_from}
    starts = await _starts(db, settings, candidates, last)
    workers = {
        w.id: w
        for w in (await db.execute(select(Worker).where(Worker.id.in_(sorted(candidates)))))
        .scalars()
        .all()
    }
    lines = await _lines(db, starts, last, workers, active, debits)
    keep = set(lines) | {wid for wid in candidates if wid in latest and wid in workers}
    posts = await _posts(db, [workers[wid] for wid in keep if wid in workers])
    names = await _names(db, [latest[wid].paid_by_id for wid in keep if wid in latest])
    ranks = await spec_priority_map(db)
    rows = []
    for worker in sorted(
        (workers[wid] for wid in keep if wid in workers), key=lambda w: worker_sort_key(ranks, w)
    ):
        period = Period(
            worker_id=worker.id,
            start=starts.get(worker.id),
            end=last,
            coefficient=settings.premium_coefficient,
            threshold=settings.piece_bonus_threshold,
            lines=lines.get(worker.id, []),
        )
        view = period.view()
        view.pop("days")
        receipt = latest.get(worker.id)
        rows.append(
            {
                **_person_view(worker, posts, ranks),
                **view,
                "last_receipt": _receipt_view(receipt, names) if receipt is not None else None,
            }
        )
    out["people"] = rows
    return out


def _journal(db: AsyncSession, actor: Worker, worker_id: int | None, text: str) -> None:
    db.add(
        AdminActionLog(
            admin_name=actor.full_name,
            action_type=JOURNAL,
            description=text,
            subject_worker_id=worker_id,
        )
    )
    if worker_id is not None:
        worker_journal.record(
            db, worker_id=worker_id, actor_name=actor.full_name, action_type="payout", details=text
        )


async def pay(
    db: AsyncSession,
    worker_id: int,
    date_to: date,
    actor: Worker,
    expected_amount: Decimal | None = None,
    note: str | None = None,
) -> dict[str, Any]:
    """Pay the person's open period through `date_to`, exactly as the preview computes it.

    The client names the end and, optionally, the amount it showed; it never
    names a price. A figure that moved since the page was drawn is refused
    with the new one, so nobody pays a sum they did not see. The day lines go
    in with ON CONFLICT DO NOTHING against `uq_premium_paid_days_worker_day_live`
    (invariant 8): two people paying one person at once — the loser writes
    nothing and is told which day was already settled.
    """
    refuse_own_hours(actor, worker_id)
    text = (note or "").strip() or None
    if text is not None and len(text) > NOTE_MAX:
        raise ValidationError(NOTE_TOO_LONG)
    last = _last_day(date_to)
    worker = await _worker(db, worker_id)
    settings = await payroll_settings(db)
    period = await _period(db, settings, worker, last)
    reason = period.reason
    if reason is not None:
        raise ConflictError(reason)
    amount = period.amount
    percent = period.percent
    assert amount is not None and percent is not None and period.start is not None  # noqa: S101
    if expected_amount is not None and expected_amount.quantize(KOPIYKA) != amount:
        raise ConflictError(AMOUNT_MOVED.format(amount=hryvnia(amount)))
    settled = [line for line in period.lines if line.settled]
    payout = PremiumPayout(
        worker_id=worker.id,
        date_from=period.start,
        date_to=last,
        base_amount=period.base,
        coefficient=period.coefficient,
        amount=amount,
        percent=_tenth(percent),
        days_count=len(settled),
        paid_by_id=actor.id,
        # Set here rather than left to the server default: the receipt is read
        # back after the commit, and an unloaded column would need a query.
        paid_at=now_kyiv(),
        voided_at=None,
        voided_by_id=None,
        void_reason=None,
        note=text,
    )
    db.add(payout)
    await db.flush()
    landed = set(
        (
            await db.execute(
                pg_insert(PremiumPaidDay)
                .values(
                    [
                        {
                            "payout_id": payout.id,
                            "worker_id": worker.id,
                            "day": line.day,
                            "percent": (
                                None
                                if line.kind == "debit" or line.share is None
                                else _tenth(line.share * 100)
                            ),
                            "hours": (line.hours or Decimal(0)).quantize(KOPIYKA),
                            "rate_amount": line.rate,
                            "delta_amount": _kopecks(line.delta),
                        }
                        for line in settled
                    ]
                )
                .on_conflict_do_nothing(
                    index_elements=["worker_id", "day"],
                    # Word for word the index's predicate: Postgres matches the
                    # partial index by implication, and «void IS false» does not
                    # imply «NOT void» to it.
                    index_where=sql_text("NOT void"),
                )
                .returning(PremiumPaidDay.day)
            )
        )
        .scalars()
        .all()
    )
    already = [line.day for line in settled if line.day not in landed]
    if already:
        await db.rollback()
        shown = ", ".join(f"{day:%d.%m.%Y}" for day in already[:5])
        raise ConflictError(DAY_ALREADY_PAID.format(days=shown))
    sentence = (
        f"Виплачено премію «{worker.full_name}» за {period.start:%d.%m.%Y}-{last:%d.%m.%Y}: "
        f"{hryvnia(amount)} (період {_comma(_tenth(percent), 1)} %, база {_signed(period.base)}, "
        f"× {_comma(period.coefficient)}; днів {len(settled)})"
    )
    _journal(db, actor, worker.id, sentence)
    await db.commit()
    logger.info(
        "[PREMIUM] %s paid worker %s a premium of %s for %s..%s",
        actor.id,
        worker.id,
        amount,
        period.start,
        last,
    )
    names = await _names(db, [actor.id])
    return {"receipt": _receipt_view(payout, names, worker.full_name)}


async def void(db: AsyncSession, payout_id: int, reason: str, actor: Worker) -> dict[str, Any]:
    """Annul one receipt with its reason: a status, never a delete; its days are released.

    Only the person's latest live receipt: the next period starts the day
    after it, so a void in the middle would leave its days in nobody's period.
    Locked, so two people annulling one receipt serialise and the second is
    told who was first.
    """
    text = (reason or "").strip()
    if len(text) < VOID_REASON_MIN:
        raise ValidationError(VOID_REASON_SHORT)
    if len(text) > VOID_REASON_MAX:
        raise ValidationError(VOID_REASON_LONG)
    payout = (
        await db.execute(
            select(PremiumPayout).where(PremiumPayout.id == payout_id).with_for_update()
        )
    ).scalar_one_or_none()
    if payout is None:
        raise NotFoundError(RECEIPT_NOT_FOUND)
    refuse_own_hours(actor, payout.worker_id)
    if payout.voided_at is not None:
        names = await _names(db, [payout.voided_by_id])
        mask = await stealth_mask(db, actor)
        raise ConflictError(
            ALREADY_VOID.format(
                name=mask.name(payout.voided_by_id, names.get(payout.voided_by_id or 0))
                or "невідомо хто",
                date=f"{to_kyiv(payout.voided_at):%d.%m.%Y}",
            )
        )
    later = (
        await db.execute(
            select(PremiumPayout)
            .where(
                PremiumPayout.worker_id == payout.worker_id,
                PremiumPayout.voided_at.is_(None),
                PremiumPayout.date_to > payout.date_to,
            )
            .order_by(PremiumPayout.date_to.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    if later is not None:
        raise ConflictError(
            NOT_LATEST.format(period=f"{later.date_from:%d.%m.%Y}-{later.date_to:%d.%m.%Y}")
        )
    payout.voided_at = now_kyiv()
    payout.voided_by_id = actor.id
    payout.void_reason = text
    await db.execute(
        update(PremiumPaidDay)
        .where(PremiumPaidDay.payout_id == payout.id)
        .values(void=True)
        .execution_options(synchronize_session=False)
    )
    worker = await db.get(Worker, payout.worker_id)
    name = worker.full_name if worker is not None else "-"
    sentence = (
        f"Анульовано премію «{name}» за {payout.date_from:%d.%m.%Y}-{payout.date_to:%d.%m.%Y}: "
        f"{hryvnia(payout.amount)} - {text}; дні повернуто в період"
    )
    _journal(db, actor, payout.worker_id, sentence)
    await db.commit()
    logger.info("[PREMIUM] %s voided premium receipt %s", actor.id, payout.id)
    names = await _names(db, [payout.paid_by_id, payout.voided_by_id])
    return {"receipt": _receipt_view(payout, names, name)}


async def receipts(db: AsyncSession, start: date, end: date) -> dict[str, Any]:
    """Every receipt paid in `[start, end]` by its Kyiv `paid_at`, bounded to 92 days."""
    if start > end:
        raise ValidationError(RECEIPTS_BACKWARDS)
    if (end - start).days + 1 > RECEIPTS_MAX_DAYS:
        raise ValidationError(RECEIPTS_TOO_LONG)
    first, _ = day_bounds(start)
    _, last = day_bounds(end)
    rows = (
        await db.execute(
            select(PremiumPayout, Worker.full_name)
            .outerjoin(Worker, Worker.id == PremiumPayout.worker_id)
            .where(PremiumPayout.paid_at >= first, PremiumPayout.paid_at < last)
            .order_by(PremiumPayout.paid_at, PremiumPayout.id)
        )
    ).all()
    names = await _names(db, [p.paid_by_id for p, _ in rows] + [p.voided_by_id for p, _ in rows])
    return {
        "start": start.isoformat(),
        "end": end.isoformat(),
        "receipts": [_receipt_view(payout, names, full_name) for payout, full_name in rows],
    }


async def get_settings(db: AsyncSession) -> dict[str, Any]:
    return settings_view(await payroll_settings(db))


async def set_settings(
    db: AsyncSession,
    coefficient: Decimal,
    threshold: int,
    premium_from: date | None,
    actor: Worker,
) -> dict[str, Any]:
    """The coefficient, «Премія від» and «Премія діє з», journaled «було → стало».

    Every number is checked before anything is written; a save of the values
    already stored writes nothing. Setting the date is what switches the
    premium on; clearing it switches it off again, and a receipt already paid
    stays as it was.
    """
    exponent = coefficient.normalize().as_tuple().exponent
    if (
        not coefficient.is_finite()
        or not COEFFICIENT_LOW <= coefficient <= COEFFICIENT_HIGH
        or (isinstance(exponent, int) and exponent < -2)
    ):
        raise ValidationError(COEFFICIENT_OUT_OF_RANGE)
    if not THRESHOLD_LOW <= threshold <= THRESHOLD_HIGH:
        raise ValidationError(THRESHOLD_OUT_OF_RANGE)
    settings = await payroll_settings(db)
    coefficient = coefficient.quantize(KOPIYKA)
    moved = []
    if settings.premium_coefficient != coefficient:
        moved.append(f"коефіцієнт {_comma(settings.premium_coefficient)} → {_comma(coefficient)}")
        settings.premium_coefficient = coefficient
    if settings.piece_bonus_threshold != threshold:
        moved.append(f"«Премія від» {settings.piece_bonus_threshold} → {threshold} %")
        settings.piece_bonus_threshold = threshold
    if settings.premium_from != premium_from:

        def shown(day: date | None) -> str:
            return "не задано" if day is None else f"{day:%d.%m.%Y}"

        moved.append(f"«Премія діє з» {shown(settings.premium_from)} → {shown(premium_from)}")
        settings.premium_from = premium_from
    if moved:
        _journal(db, actor, None, "Премія за перевиконання норми: " + "; ".join(moved))
        await db.commit()
        logger.info("[PREMIUM] %s changed the premium settings", actor.id)
    return settings_view(settings)


async def premium_paid_day(
    db: AsyncSession, pairs: Iterable[tuple[int, date]]
) -> tuple[int, date, date] | None:
    """The earliest (person, day) of `pairs` a live premium settled, and its receipt's Kyiv date.

    The reading `norm_balance.paid_days` uses — a line not `void` — so the
    corrections («КЯ-4»), the article change («КЯ-14») and the balance cannot
    disagree about which day is frozen.
    """
    wanted = {(int(w), d) for w, d in pairs}
    if not wanted:
        return None
    rows = (
        await db.execute(
            select(PremiumPaidDay.worker_id, PremiumPaidDay.day, PremiumPayout.paid_at)
            .join(PremiumPayout, PremiumPayout.id == PremiumPaidDay.payout_id)
            .where(
                PremiumPaidDay.worker_id.in_(sorted({w for w, _ in wanted})),
                PremiumPaidDay.day.in_(sorted({d for _, d in wanted})),
                PremiumPaidDay.void.is_(False),
            )
            .order_by(PremiumPaidDay.day, PremiumPaidDay.worker_id)
        )
    ).all()
    for worker_id, day, paid_at in rows:
        if (int(worker_id), day) in wanted:
            return int(worker_id), day, to_kyiv(paid_at).date()
    return None


@dataclass(frozen=True)
class SheetDays:
    """The premium column of one person's pay sheet («ПР-3»): each day's signed Δ."""

    # Frozen on a live receipt, live from the open period otherwise.
    deltas: dict[date, Decimal]
    # The Kyiv day the receipt holding the day was paid.
    paid_on: dict[date, date]

    def status(self, days: Iterable[date]) -> str | None:
        """«Премія: виплачено 08.11» / «Премія: не виплачено» over the sheet's days.

        None when no day of the sheet carries a premium Δ, so the cell stays
        empty rather than saying «не виплачено» about nothing.
        """
        shown = sorted({day for day in days if day in self.deltas})
        if not shown:
            return None
        paid = sorted({self.paid_on[day] for day in shown if day in self.paid_on})
        unpaid = sum(1 for day in shown if day not in self.paid_on)
        parts = []
        if paid:
            parts.append("виплачено " + ", ".join(f"{day:%d.%m}" for day in paid))
        if unpaid:
            parts.append(
                f"не виплачено {unpaid} {plural(unpaid, 'день', 'дні', 'днів')}"
                if paid
                else "не виплачено"
            )
        return "Премія: " + " · ".join(parts)


async def sheet_days(db: AsyncSession, worker: Worker, start: date, end: date) -> SheetDays:
    """Each day's premium Δ in `[start, end]` for the pay sheet («ПР-3»).

    A day a live receipt settled shows the Δ the receipt froze; a day of the
    open period shows the live Δ the person page shows, from `_period` — the
    one computing place. Days before «Премія діє з», days without a norm and
    days with no marked hours carry nothing.
    """
    rows = (
        await db.execute(
            select(PremiumPaidDay.day, PremiumPaidDay.delta_amount, PremiumPayout.paid_at)
            .join(PremiumPayout, PremiumPayout.id == PremiumPaidDay.payout_id)
            .where(
                PremiumPaidDay.worker_id == worker.id,
                PremiumPaidDay.day >= start,
                PremiumPaidDay.day <= end,
                PremiumPaidDay.void.is_(False),
            )
        )
    ).all()
    deltas: dict[date, Decimal] = {row.day: row.delta_amount for row in rows}
    paid_on = {row.day: to_kyiv(row.paid_at).date() for row in rows}
    settings = await payroll_settings(db)
    last = min(end, today_kyiv() - timedelta(days=1))
    if settings.premium_from is not None and last >= start:
        period = await _period(db, settings, worker, last)
        for line in period.lines:
            if line.settled and start <= line.day <= end and line.day not in deltas:
                deltas[line.day] = _kopecks(line.delta)
    return SheetDays(deltas=deltas, paid_on=paid_on)


@dataclass(frozen=True)
class PaidPremium:
    """One live premium receipt as the salary workbook prints it («ПР-3»)."""

    worker_id: int
    full_name: str
    # The post the person is on now, as the workbook's own rows name it.
    post_code: str
    post: str
    date_from: date
    date_to: date
    days_count: int
    percent: Decimal
    base_amount: Decimal
    coefficient: Decimal
    amount: Decimal
    paid_on: date
    paid_by: str | None


async def paid_in(db: AsyncSession, start: date, end: date) -> list[PaidPremium]:
    """The live receipts paid in `[start, end]` by their Kyiv `paid_at`, oldest first.

    The salary workbook's «Премія»: money handed over in the period, never an
    accrual. Bounded by the two dates on `ix_premium_payouts_paid_at`; a voided
    receipt is no money handed over and is left out.
    """
    first, _ = day_bounds(start)
    _, last = day_bounds(end)
    rows = (
        await db.execute(
            select(PremiumPayout, Worker.full_name, Worker.specialization)
            .outerjoin(Worker, Worker.id == PremiumPayout.worker_id)
            .where(
                PremiumPayout.paid_at >= first,
                PremiumPayout.paid_at < last,
                PremiumPayout.voided_at.is_(None),
            )
            .order_by(PremiumPayout.paid_at, PremiumPayout.id)
        )
    ).all()
    names = await _names(db, [payout.paid_by_id for payout, _, _ in rows])
    return [
        PaidPremium(
            worker_id=payout.worker_id,
            full_name=full_name or "-",
            post_code=code or "",
            post=post_label(code) if code else "-",
            date_from=payout.date_from,
            date_to=payout.date_to,
            days_count=payout.days_count,
            percent=payout.percent,
            base_amount=payout.base_amount,
            coefficient=payout.coefficient,
            amount=payout.amount,
            paid_on=to_kyiv(payout.paid_at).date(),
            paid_by=names.get(payout.paid_by_id) if payout.paid_by_id is not None else None,
        )
        for payout, full_name, code in rows
    ]


async def own_lines(db: AsyncSession, worker: Worker) -> dict[str, Any] | None:
    """The phone's premium lines under «Норма за період» («ПР-3»); None while it is off.

    Two lines at most, oldest first. The person's last live receipt, while it
    was paid in the last month:
    «Премія: 390 ₴ за 25–31.10 · виплачено 01.11».
    The open period up to yesterday:
    «Премія: 1 612 ₴ за 01–07.11 · не виплачено»,
    or at or under «Премія від»: «Премії за період немає: 97,0 %».
    Nothing about days still held: the office answers that.
    """
    settings = await payroll_settings(db)
    if settings.premium_from is None:
        return None
    yesterday = today_kyiv() - timedelta(days=1)
    lines: list[str] = []
    recent_from, _ = day_bounds(yesterday - timedelta(days=RECENT_RECEIPT_DAYS))
    receipt = (
        await db.execute(
            select(PremiumPayout)
            .where(PremiumPayout.worker_id == worker.id, PremiumPayout.voided_at.is_(None))
            .order_by(PremiumPayout.date_to.desc(), PremiumPayout.id.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    if receipt is not None and receipt.paid_at >= recent_from:
        lines.append(
            f"Премія: {hryvnia(receipt.amount)} за {_span(receipt.date_from, receipt.date_to)}"
            f" · виплачено {to_kyiv(receipt.paid_at):%d.%m}"
        )
    period = await _period(db, settings, worker, yesterday)
    percent = period.percent
    if period.start is not None and percent is not None:
        amount = period.amount
        if amount is not None and amount > 0:
            lines.append(
                f"Премія: {hryvnia(amount)} за {_span(period.start, period.end)} · не виплачено"
            )
        elif not period.above_gate:
            lines.append(f"Премії за період немає: {_comma(_tenth(percent), 1)} %")
    return {"lines": lines} if lines else None


def paid_day_refusal(day: date, receipt: date, name: str) -> str:
    """The sentence a correction or an article change on a premium-paid day is refused with."""
    return PAID_DAY_REFUSAL.format(receipt=f"{receipt:%d.%m}", day=f"{day:%d.%m.%Y}", name=name)
