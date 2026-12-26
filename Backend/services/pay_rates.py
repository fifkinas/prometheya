"""Salary rates as a list, and the one place that says what a day's hour costs.

Batch «Щ», the owner on 16.10.2026:
«Ставки зарплати почему сейчас на сайте нельзя добавлять или удалять».
Until then the plant had a pair of integers on
`payroll_settings` and a per-post flag choosing between them. Now:

- a rate is a row of `pay_rates` with dated amounts (`pay_rate_amounts`): the
  amount on a day is the row with the greatest `valid_from` not after it, or
  the earliest row when the day precedes them all;
- a post points at one rate (`specializations.pay_rate_id`), live — moving a
  post reprices its unpaid days, a paid day is frozen on its receipt line;
- a person may carry an amount of his own from a date (`worker_pay_rates`); a
  NULL entry returns him to the post's rate from its date;
- a day with no known post, a legacy code and the pooled deleted rows are
  priced by the default rate (`payroll_settings.default_pay_rate_id`), as they
  were priced LOW before — under-guessing pay is recoverable.

The order for one person's day, then: his own entry in force that day when its
amount is not NULL → the post stamped on the day → its rate's amount that day;
no post or an unknown code → the default rate's. `load_pricing` reads all of it
in four small queries once per request; `Pricing.rate_for` answers per day with
no database at all, which is what lets the payroll workbook and «Оплати» price
the same day the same way.

A rate is retired, never deleted (the «Ш» rule): days were priced by it, and
«списати» is what the owner's «удалять» means here, as it did for persons and
posts. Every write lands in «Оплати» of the plant's journal; a personal rate
also in the person's own journal. Nothing here commits — the routes do.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import TYPE_CHECKING

from sqlalchemy import false, func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from core.errors import ConflictError, NotFoundError, ValidationError
from core.money import per_hour
from core.stealth import copied_name
from core.timeutils import now_kyiv, today_kyiv
from database.models import (
    AdminActionLog,
    PayRate,
    PayRateAmount,
    PayrollSettings,
    Specialization,
    Worker,
    WorkerPayRate,
)
from services import worker_journal
from services.self_attendance import refuse_own_hours

if TYPE_CHECKING:
    from services.worked_days import WorkedDay

# The names a priced day reads when it was not priced by a rate of the list.
PERSONAL_LABEL = "особиста"
MANUAL_LABEL = "вручну"

# How many posts a refusal names before «…».
NAMED_POSTS = 5

# The seed of a database built straight from the models (a test schema, an
# empty stack): the migration seeds the real pair from the singleton.
FALLBACK_LABEL = "Звичайна"
FALLBACK_AMOUNT = Decimal(150)

JOURNAL = "Оплати"


@dataclass(frozen=True)
class PricedRate:
    """What priced one day: the amount per hour, the name a person reads, why."""

    amount: Decimal
    label: str
    # "personal" | "post" | "default" | "manual"
    source: str
    rate_id: int | None = None

    def view(self) -> dict:
        return {"amount": self.amount, "label": self.label, "source": self.source}


@dataclass
class Pricing:
    """Everything a day's price depends on, loaded once per request."""

    # rate id → its amounts, oldest first
    amounts: dict[int, list[tuple[date, Decimal]]]
    labels: dict[int, str]
    # post code → rate id
    post_rate: dict[str, int]
    default_rate_id: int
    # worker id → entries oldest first; a None amount is «за посадою»
    personal: dict[int, list[tuple[date, Decimal | None]]] = field(default_factory=dict)

    def amount_of(self, rate_id: int, on: date) -> Decimal:
        rows = self.amounts.get(rate_id) or self.amounts.get(self.default_rate_id) or []
        if not rows:
            raise ConflictError(
                "Для ставки не задано жодної суми - задайте суму в «Оплати» → «Ставки зарплати»"
            )
        in_force = [amount for valid_from, amount in rows if valid_from <= on]
        return in_force[-1] if in_force else rows[0][1]

    def personal_on(self, worker_id: int | str, on: date) -> Decimal | None:
        if not isinstance(worker_id, int):
            return None
        entries = [
            amount for valid_from, amount in self.personal.get(worker_id, []) if valid_from <= on
        ]
        return entries[-1] if entries else None

    def rate_on(self, worker_id: int | str, spec_code: str, on: date) -> PricedRate:
        own = self.personal_on(worker_id, on)
        if own is not None:
            return PricedRate(own, PERSONAL_LABEL, "personal")
        rate_id = self.post_rate.get(spec_code) if spec_code else None
        source = "post"
        if rate_id is None:
            rate_id, source = self.default_rate_id, "default"
        return PricedRate(
            self.amount_of(rate_id, on), self.labels.get(rate_id, ""), source, rate_id
        )

    def rate_for(self, day: WorkedDay) -> PricedRate:
        """The rate one `WorkedDay` is priced at."""
        return self.rate_on(day.worker_id, day.spec_code, day.work_date)


def manual(amount: Decimal) -> PricedRate:
    """The one-off amount typed in the pay panel (decision 6 as amended by (B))."""
    return PricedRate(amount, MANUAL_LABEL, "manual")


async def payroll_settings(db: AsyncSession) -> PayrollSettings:
    """The singleton row, created on a schema that never had one.

    The migration seeds it with the default rate, so on the plant it always
    exists; the branch below is for a schema built straight from the models,
    where the rate list is empty too.
    """
    settings = await db.get(PayrollSettings, 1)
    if settings is not None:
        return settings
    rate_id = (
        await db.execute(
            select(PayRate.id).where(func.lower(PayRate.label_uk) == FALLBACK_LABEL.lower())
        )
    ).scalar_one_or_none()
    if rate_id is None:
        rate = PayRate(label_uk=FALLBACK_LABEL)
        db.add(rate)
        await db.flush()
        db.add(PayRateAmount(rate_id=rate.id, amount=FALLBACK_AMOUNT, valid_from=today_kyiv()))
        rate_id = rate.id
    await db.execute(
        pg_insert(PayrollSettings)
        .values(id=1, default_pay_rate_id=rate_id)
        .on_conflict_do_nothing(index_elements=["id"])
    )
    settings = await db.get(PayrollSettings, 1)
    assert settings is not None  # noqa: S101 — just inserted if it was missing
    return settings


async def load_pricing(
    db: AsyncSession, worker_ids: Iterable[int] | None = None, last: date | None = None
) -> Pricing:
    """The rates, their amounts, the posts' links, the default and the named
    persons' own entries. `worker_ids=None` reads every person's (the grid and
    the workbook); `last` drops entries that start after the window.
    """
    settings = await payroll_settings(db)
    # By id: the workbook's stamp walks `labels` in this order, and two runs
    # over the same list must print the same sentence.
    rates = (await db.execute(select(PayRate.id, PayRate.label_uk).order_by(PayRate.id))).all()
    amounts: dict[int, list[tuple[date, Decimal]]] = {}
    for row in (
        await db.execute(
            select(PayRateAmount.rate_id, PayRateAmount.valid_from, PayRateAmount.amount).order_by(
                PayRateAmount.rate_id, PayRateAmount.valid_from
            )
        )
    ).all():
        amounts.setdefault(row.rate_id, []).append((row.valid_from, row.amount))
    posts = (await db.execute(select(Specialization.code, Specialization.pay_rate_id))).all()

    query = select(WorkerPayRate.worker_id, WorkerPayRate.valid_from, WorkerPayRate.amount)
    if worker_ids is not None:
        ids = list(worker_ids)
        query = query.where(WorkerPayRate.worker_id.in_(ids)) if ids else query.where(false())
    if last is not None:
        query = query.where(WorkerPayRate.valid_from <= last)
    personal: dict[int, list[tuple[date, Decimal | None]]] = {}
    for entry in (await db.execute(query.order_by(WorkerPayRate.valid_from))).all():
        personal.setdefault(entry.worker_id, []).append((entry.valid_from, entry.amount))

    return Pricing(
        amounts=amounts,
        labels={row.id: row.label_uk for row in rates},
        post_rate={row.code: row.pay_rate_id for row in posts},
        default_rate_id=settings.default_pay_rate_id,
        personal=personal,
    )


def rates_sentence(priced: Iterable[tuple[PricedRate, Decimal]]) -> str:
    """«Висока 180 ₴/год × 56 год, особиста 200 ₴/год × 16 год» — a receipt's rates.

    Grouped by (name, amount) in the order they first appear, hours summed.
    """
    groups: dict[tuple[str, Decimal], Decimal] = {}
    for rate, hours in priced:
        key = (rate.label, rate.amount)
        groups[key] = groups.get(key, Decimal(0)) + hours
    return ", ".join(
        f"{label} {per_hour(amount)} × {hours_text(hours)} год"
        for (label, amount), hours in groups.items()
    )


def hours_text(hours: Decimal) -> str:
    """«56», «7,5» — hours as a person writes them."""
    return f"{hours.quantize(Decimal('0.01')).normalize():f}".replace(".", ",")


def _journal(
    db: AsyncSession, actor: Worker, text: str, *, subject_worker_id: int | None = None
) -> None:
    db.add(
        AdminActionLog(
            admin_name=actor.full_name,
            action_type=JOURNAL,
            description=text,
            subject_worker_id=subject_worker_id,
        )
    )


def _clean_label(label: str) -> str:
    cleaned = " ".join((label or "").split())
    if len(cleaned) < 2:
        raise ValidationError("Вкажіть назву ставки - щонайменше два символи")
    if len(cleaned) > 60:
        raise ValidationError("Назва ставки - не довша за 60 символів")
    return cleaned


def _check_amount(amount: Decimal) -> Decimal:
    if amount <= 0:
        raise ValidationError("Ставка має бути більшою за нуль")
    return amount.quantize(Decimal("0.01"))


async def _rate(db: AsyncSession, rate_id: int, *, lock: bool = False) -> PayRate:
    query = select(PayRate).where(PayRate.id == rate_id)
    if lock:
        query = query.with_for_update()
    rate = (await db.execute(query)).scalar_one_or_none()
    if rate is None:
        raise NotFoundError("Ставку не знайдено")
    return rate


async def _assert_label_free(db: AsyncSession, label: str, except_id: int | None = None) -> None:
    query = select(PayRate).where(func.lower(PayRate.label_uk) == label.lower())
    if except_id is not None:
        query = query.where(PayRate.id != except_id)
    twin = (await db.execute(query)).scalar_one_or_none()
    if twin is None:
        return
    if twin.retired_at is not None:
        raise ConflictError(f"Ставка «{twin.label_uk}» уже є, але списана - поверніть її")
    raise ConflictError(f"Ставка «{twin.label_uk}» уже є")


async def _amount_rows(db: AsyncSession, rate_id: int) -> list[PayRateAmount]:
    return list(
        (
            await db.execute(
                select(PayRateAmount)
                .where(PayRateAmount.rate_id == rate_id)
                .order_by(PayRateAmount.valid_from)
            )
        )
        .scalars()
        .all()
    )


def _amount_on(rows: list[PayRateAmount], on: date) -> Decimal | None:
    if not rows:
        return None
    in_force = [row.amount for row in rows if row.valid_from <= on]
    return in_force[-1] if in_force else rows[0].amount


def _posts_phrase(labels: list[str]) -> str:
    shown = ", ".join(labels[:NAMED_POSTS])
    more = ", …" if len(labels) > NAMED_POSTS else ""
    count = len(labels)
    noun = (
        "посада"
        if count % 10 == 1 and count % 100 != 11
        else ("посади" if count % 10 in (2, 3, 4) and count % 100 not in (12, 13, 14) else "посад")
    )
    return f"{count} {noun}: {shown}{more}"


# ------------------------------------------------------------------------------
# the list «Ставки зарплати»
# ------------------------------------------------------------------------------


async def list_rates(db: AsyncSession) -> dict:
    """The card: every rate with its amount now, the next one, its posts, its people."""
    settings = await payroll_settings(db)
    today = today_kyiv()
    rates = (await db.execute(select(PayRate).order_by(PayRate.id))).scalars().all()
    amounts: dict[int, list[PayRateAmount]] = {}
    for row in (
        (await db.execute(select(PayRateAmount).order_by(PayRateAmount.valid_from))).scalars().all()
    ):
        amounts.setdefault(row.rate_id, []).append(row)
    posts = (
        await db.execute(
            select(Specialization.code, Specialization.label_uk, Specialization.pay_rate_id)
            .where(Specialization.is_retired.is_(False))
            .order_by(Specialization.display_order, Specialization.id)
        )
    ).all()
    holders = dict(
        (
            await db.execute(
                select(Worker.specialization, func.count(Worker.id))
                .where(Worker.specialization.isnot(None), Worker.archived_at.is_(None))
                .group_by(Worker.specialization)
            )
        )
        .tuples()
        .all()
    )

    data = []
    for rate in rates:
        rows = amounts.get(rate.id, [])
        started = [row for row in rows if row.valid_from <= today]
        current = started[-1] if started else (rows[0] if rows else None)
        upcoming = [row for row in rows if row.valid_from > today]
        rate_posts = [p for p in posts if p.pay_rate_id == rate.id]
        data.append(
            {
                "id": rate.id,
                "label": rate.label_uk,
                "amount_now": current.amount if current is not None else None,
                "valid_from_now": current.valid_from.isoformat() if current is not None else None,
                "next": (
                    {"amount": upcoming[0].amount, "valid_from": upcoming[0].valid_from.isoformat()}
                    if upcoming
                    else None
                ),
                "posts": [{"code": p.code, "label": p.label_uk} for p in rate_posts],
                "people": sum(holders.get(p.code, 0) for p in rate_posts),
                "is_default": rate.id == settings.default_pay_rate_id,
                "retired_at": rate.retired_at.isoformat() if rate.retired_at else None,
            }
        )

    return {"rates": data, "personal": await personal_now(db)}


async def personal_now(db: AsyncSession) -> list[dict]:
    """Every non-archived person whose own amount is in force today."""
    today = today_kyiv()
    rows = (
        await db.execute(
            select(WorkerPayRate, Worker.full_name)
            .join(Worker, Worker.id == WorkerPayRate.worker_id)
            .where(Worker.archived_at.is_(None), WorkerPayRate.valid_from <= today)
            .order_by(WorkerPayRate.worker_id, WorkerPayRate.valid_from)
        )
    ).all()
    latest: dict[int, tuple[WorkerPayRate, str]] = {}
    for entry, name in rows:
        latest[entry.worker_id] = (entry, name)
    found = [
        {
            "worker_id": entry.worker_id,
            "full_name": name,
            "amount": entry.amount,
            "valid_from": entry.valid_from.isoformat(),
        }
        for entry, name in latest.values()
        if entry.amount is not None
    ]
    return sorted(found, key=lambda row: row["full_name"])


async def live_rate_options(db: AsyncSession) -> list[dict]:
    """The live rates with their amount today — what the posts' Select offers."""
    settings = await payroll_settings(db)
    pricing = await load_pricing(db, worker_ids=[])
    today = today_kyiv()
    rates = (
        (await db.execute(select(PayRate).where(PayRate.retired_at.is_(None)).order_by(PayRate.id)))
        .scalars()
        .all()
    )
    return [
        {
            "id": rate.id,
            "label": rate.label_uk,
            "amount": pricing.amount_of(rate.id, today) if pricing.amounts.get(rate.id) else None,
            "is_default": rate.id == settings.default_pay_rate_id,
        }
        for rate in rates
    ]


async def create_rate(
    db: AsyncSession, label: str, amount: Decimal, valid_from: date, actor: Worker
) -> dict:
    cleaned = _clean_label(label)
    value = _check_amount(amount)
    await _assert_label_free(db, cleaned)
    rate = PayRate(label_uk=cleaned, created_by_id=actor.id, created_by_name=actor.full_name)
    db.add(rate)
    await db.flush()
    db.add(
        PayRateAmount(
            rate_id=rate.id,
            amount=value,
            valid_from=valid_from,
            set_by_id=actor.id,
            set_by_name=actor.full_name,
        )
    )
    _journal(db, actor, f"Додано ставку «{cleaned}»: {per_hour(value)} з {valid_from:%d.%m.%Y}")
    return {"id": rate.id, "label": cleaned}


async def rename_rate(db: AsyncSession, rate_id: int, label: str, actor: Worker) -> dict:
    rate = await _rate(db, rate_id, lock=True)
    cleaned = _clean_label(label)
    if cleaned == rate.label_uk:
        return {"id": rate.id, "label": cleaned, "changed": False}
    await _assert_label_free(db, cleaned, except_id=rate.id)
    was = rate.label_uk
    rate.label_uk = cleaned
    _journal(db, actor, f"Ставку «{was}» перейменовано на «{cleaned}»")
    return {"id": rate.id, "label": cleaned, "changed": True}


async def set_amount(
    db: AsyncSession, rate_id: int, amount: Decimal, valid_from: date, actor: Worker
) -> dict:
    """A new amount from a date. A not-started entry on that date is replaced."""
    rate = await _rate(db, rate_id, lock=True)
    if rate.retired_at is not None:
        raise ConflictError(f"Ставку «{rate.label_uk}» списано - спершу поверніть її")
    value = _check_amount(amount)
    rows = await _amount_rows(db, rate.id)
    same_day = next((row for row in rows if row.valid_from == valid_from), None)
    if same_day is not None and valid_from <= today_kyiv():
        raise ConflictError(f"Сума з {valid_from:%d.%m.%Y} уже діяла - задайте нову з іншої дати")
    was = _amount_on(rows, valid_from)
    if same_day is not None:
        same_day.amount = value
        same_day.set_at = now_kyiv()
        same_day.set_by_id = actor.id
        same_day.set_by_name = actor.full_name
    else:
        db.add(
            PayRateAmount(
                rate_id=rate.id,
                amount=value,
                valid_from=valid_from,
                set_by_id=actor.id,
                set_by_name=actor.full_name,
            )
        )
    before = per_hour(was) if was is not None else "-"
    _journal(
        db,
        actor,
        f"Ставка «{rate.label_uk}»: {before} → {per_hour(value)} з {valid_from:%d.%m.%Y}",
    )
    return {"id": rate.id, "amount": value, "valid_from": valid_from.isoformat()}


async def withdraw_amount(db: AsyncSession, rate_id: int, valid_from: date, actor: Worker) -> dict:
    """Withdraw an amount that has not started yet."""
    rate = await _rate(db, rate_id, lock=True)
    rows = await _amount_rows(db, rate.id)
    entry = next((row for row in rows if row.valid_from == valid_from), None)
    if entry is None:
        raise NotFoundError(f"Суми з {valid_from:%d.%m.%Y} у цієї ставки немає")
    if valid_from <= today_kyiv():
        raise ConflictError(
            f"Сума з {valid_from:%d.%m.%Y} уже діяла - її не прибирають, задайте нову з іншої дати"
        )
    if len(rows) == 1:
        raise ConflictError("Це єдина сума ставки - змініть її, а не прибирайте")
    await db.delete(entry)
    _journal(
        db,
        actor,
        f"Ставка «{rate.label_uk}»: скасовано {per_hour(entry.amount)} з {valid_from:%d.%m.%Y}",
    )
    return {"id": rate.id, "valid_from": valid_from.isoformat()}


async def retire_rate(db: AsyncSession, rate_id: int, actor: Worker) -> dict:
    rate = await _rate(db, rate_id, lock=True)
    if rate.retired_at is not None:
        raise ConflictError(f"Ставку «{rate.label_uk}» уже списано")
    settings = await payroll_settings(db)
    if settings.default_pay_rate_id == rate.id:
        raise ConflictError("Ця ставка типова - спершу зробіть типовою іншу")
    posts = (
        (
            await db.execute(
                select(Specialization.label_uk)
                .where(Specialization.pay_rate_id == rate.id)
                .order_by(Specialization.display_order, Specialization.id)
            )
        )
        .scalars()
        .all()
    )
    if posts:
        raise ConflictError(
            f"На цій ставці {_posts_phrase(list(posts))} - спершу переведіть їх на іншу"
        )
    rate.retired_at = now_kyiv()
    rate.retired_by_id = actor.id
    rate.retired_by_name = actor.full_name
    _journal(db, actor, f"Списано ставку «{rate.label_uk}»")
    return {"id": rate.id, "retired": True}


async def restore_rate(db: AsyncSession, rate_id: int, actor: Worker) -> dict:
    rate = await _rate(db, rate_id, lock=True)
    if rate.retired_at is None:
        raise ConflictError(f"Ставка «{rate.label_uk}» не списана")
    rate.retired_at = None
    rate.retired_by_id = None
    rate.retired_by_name = None
    _journal(db, actor, f"Повернуто ставку «{rate.label_uk}»")
    return {"id": rate.id, "retired": False}


async def make_default(db: AsyncSession, rate_id: int, actor: Worker) -> dict:
    rate = await _rate(db, rate_id)
    if rate.retired_at is not None:
        raise ConflictError(
            f"Ставку «{rate.label_uk}» списано - спершу поверніть її, тоді робіть типовою"
        )
    settings = await payroll_settings(db)
    if settings.default_pay_rate_id == rate.id:
        return {"id": rate.id, "changed": False}
    was = await _rate(db, settings.default_pay_rate_id)
    settings.default_pay_rate_id = rate.id
    _journal(db, actor, f"Типова ставка: «{was.label_uk}» → «{rate.label_uk}»")
    return {"id": rate.id, "changed": True}


async def assert_live_rate(db: AsyncSession, rate_id: int) -> PayRate:
    """The rate a post is being put on: it must exist and not be retired.

    Locked, as `retire_rate` locks it: otherwise a post could be moved onto a
    rate in the same instant it is retired, and both transactions would pass.
    """
    rate = await _rate(db, rate_id, lock=True)
    if rate.retired_at is not None:
        raise ConflictError(
            f"Ставку «{rate.label_uk}» списано - оберіть іншу або спершу поверніть її"
        )
    return rate


# ------------------------------------------------------------------------------
# a person's own rate
# ------------------------------------------------------------------------------


async def _worker(db: AsyncSession, worker_id: int) -> Worker:
    worker = (await db.execute(select(Worker).where(Worker.id == worker_id))).scalar_one_or_none()
    if worker is None:
        raise NotFoundError("Працівника не знайдено")
    return worker


async def rate_now(db: AsyncSession, worker: Worker, pricing: Pricing | None = None) -> dict:
    """The person's rate today, in the shape a priced day carries."""
    priced = pricing if pricing is not None else await load_pricing(db, [worker.id])
    return priced.rate_on(worker.id, worker.specialization or "", today_kyiv()).view()


async def worker_rate(db: AsyncSession, worker_id: int) -> dict:
    """The «Ставка» block of the person's «Оплати» tab: now, the post's, the history."""
    worker = await _worker(db, worker_id)
    pricing = await load_pricing(db, [worker.id])
    today = today_kyiv()
    post = pricing.rate_on("", worker.specialization or "", today)
    own = (
        (
            await db.execute(
                select(WorkerPayRate)
                .where(WorkerPayRate.worker_id == worker.id)
                .order_by(WorkerPayRate.valid_from.desc(), WorkerPayRate.id.desc())
            )
        )
        .scalars()
        .all()
    )
    in_force = next((entry for entry in own if entry.valid_from <= today), None)
    upcoming = [entry for entry in own if entry.valid_from > today]
    return {
        "worker_id": worker.id,
        "now": pricing.rate_on(worker.id, worker.specialization or "", today).view(),
        "post": post.view(),
        "personal": (
            {
                "amount": in_force.amount,
                "valid_from": in_force.valid_from.isoformat(),
                "note": in_force.note,
                "set_by_name": copied_name(in_force.set_by_name, in_force.set_by_id),
                "set_at": in_force.set_at.isoformat() if in_force.set_at else None,
            }
            if in_force is not None and in_force.amount is not None
            else None
        ),
        "next": (
            {"amount": upcoming[-1].amount, "valid_from": upcoming[-1].valid_from.isoformat()}
            if upcoming
            else None
        ),
        "history": [
            {
                "id": entry.id,
                "amount": entry.amount,
                "valid_from": entry.valid_from.isoformat(),
                "note": entry.note,
                "set_by_name": copied_name(entry.set_by_name, entry.set_by_id),
                "set_at": entry.set_at.isoformat() if entry.set_at else None,
            }
            for entry in own
        ],
    }


def _personal_text(amount: Decimal | None) -> str:
    return per_hour(amount) if amount is not None else "за посадою"


async def _personal_entries(db: AsyncSession, worker_id: int) -> list[WorkerPayRate]:
    """The person's entries oldest first, locked: two writers serialise on them."""
    return list(
        (
            await db.execute(
                select(WorkerPayRate)
                .where(WorkerPayRate.worker_id == worker_id)
                .order_by(WorkerPayRate.valid_from)
                .with_for_update()
            )
        )
        .scalars()
        .all()
    )


def _record_personal(db: AsyncSession, worker: Worker, actor: Worker, text: str) -> None:
    _journal(db, actor, text, subject_worker_id=worker.id)
    # «payout»: the line names money, and that code is the one the journal's
    # reader withholds from a caller without EXPORT_SALARY.
    worker_journal.record(
        db, worker_id=worker.id, actor_name=actor.full_name, action_type="payout", details=text
    )


async def set_personal(
    db: AsyncSession,
    worker_id: int,
    amount: Decimal | None,
    valid_from: date,
    note: str | None,
    actor: Worker,
) -> dict:
    """A personal amount from a date, or (None) the return to the post's rate.

    An entry that has not started yet is replaced by a new one on its date —
    decision 1's rule for a rate's amounts, applied to a person's: a typo in
    a future entry must not pay its first day. A started entry is history.
    """
    refuse_own_hours(actor, worker_id)
    worker = await _worker(db, worker_id)
    value = _check_amount(amount) if amount is not None else None
    entries = await _personal_entries(db, worker.id)
    same_day = next((entry for entry in entries if entry.valid_from == valid_from), None)
    if same_day is not None and valid_from <= today_kyiv():
        raise ConflictError("На цю дату особиста ставка вже задана")
    earlier = [entry.amount for entry in entries if entry.valid_from < valid_from]
    was = earlier[-1] if earlier else None
    if value is None and was is None:
        raise ConflictError(
            f"На {valid_from:%d.%m.%Y} особистої ставки немає - людина й так за ставкою посади"
        )
    if value is not None and was is not None and value == was:
        raise ConflictError(f"Особиста ставка на {valid_from:%d.%m.%Y} уже {per_hour(value)}")

    clean_note = " ".join((note or "").split()) or None
    replaced = None
    if same_day is not None:
        replaced = _personal_text(same_day.amount)
        same_day.amount = value
        same_day.note = clean_note
        same_day.set_at = now_kyiv()
        same_day.set_by_id = actor.id
        same_day.set_by_name = actor.full_name
    else:
        db.add(
            WorkerPayRate(
                worker_id=worker.id,
                amount=value,
                valid_from=valid_from,
                note=clean_note,
                set_by_id=actor.id,
                set_by_name=actor.full_name,
            )
        )
    text = (
        f"Особиста ставка {worker.full_name}: {_personal_text(was)} → {_personal_text(value)}"
        f" з {valid_from:%d.%m.%Y}"
    )
    if clean_note:
        text += f" ({clean_note})"
    if replaced is not None:
        text += f"; замінено запис {replaced}, що ще не діяв"
    _record_personal(db, worker, actor, text)
    return {"worker_id": worker.id, "amount": value, "valid_from": valid_from.isoformat()}


async def withdraw_personal(
    db: AsyncSession, worker_id: int, valid_from: date, actor: Worker
) -> dict:
    """Withdraw a personal entry that has not started yet; a started one is history."""
    refuse_own_hours(actor, worker_id)
    worker = await _worker(db, worker_id)
    entries = await _personal_entries(db, worker.id)
    entry = next((row for row in entries if row.valid_from == valid_from), None)
    if entry is None:
        raise NotFoundError(f"Особистого запису з {valid_from:%d.%m.%Y} у цієї людини немає")
    if valid_from <= today_kyiv():
        raise ConflictError(
            f"Запис з {valid_from:%d.%m.%Y} уже діє - задайте нову ставку з іншої дати"
        )
    shown = _personal_text(entry.amount)
    await db.delete(entry)
    _record_personal(
        db,
        worker,
        actor,
        f"Особиста ставка {worker.full_name}: запис {shown} з {valid_from:%d.%m.%Y}"
        " скасовано - не почав діяти",
    )
    return {"worker_id": worker.id, "valid_from": valid_from.isoformat()}
