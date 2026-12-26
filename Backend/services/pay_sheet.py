"""One person's pay over a period, day by day — the per-person pay sheet («Ж-6»).

The payroll workbook (`services/director_salary.py`) answers «what did the
plant earn»: one row per person, the period's money quantized once. It cannot
answer the question a pay dispute or a leaving worker asks, which is
«скільки мені нарахували і за що», because the row has no days in it. This
sheet is that answer: one line per worked day, priced as the workbook prices it.

Three choices, each the design's (22.10.2026):

- **Live pricing, the receipt as information.** Every line is priced by
  `Pricing.rate_for` — the same call, the same inputs as the workbook — so the
  two documents never disagree about what a day is worth. A receipt that froze
  a different rate (`paid_days.rate_amount`) is shown beside the live one,
  «180 (виплачено за 150)», because that difference is what the dispute is
  about. Pricing paid days by the receipt instead would make the workbook
  contradict its own earlier runs.
- **Rounded per day.** Each line is a figure somebody may be handed, so it is
  rounded on its own (`hours_amount`, ROUND_HALF_UP) and the total is the sum
  of the lines; the workbook rounds once per person-period. The sheet says so
  under its total; the difference is at most a kopiyka a day.
- **Days, not marks.** The days come out of `services/worked_days.py` — the
  merge rule of `core/timesheet.py` already applied — and a day with zero
  hours or an absence is not a line.

The premium («ПР-3», P-85) is the second pay line: a «Премія, ₴» column
with each day's signed Δ — frozen on a live premium receipt, live from the
open period otherwise (`premium.sheet_days`, the one computing place) — and a
status in the total row, «виплачено DD.MM» or «не виплачено». The Δ is the
day's share of the base, not money handed over: the premium itself is the
coefficient × the period's Σ Δ, and only above «Премія від».

Archived people are not filtered: settling somebody who has left is the main
case this sheet exists for («Archived people are paid»). Nothing here filters
on stealth either — the workbook pays a hidden person like anybody else, and a
sheet that dropped them would disagree with it.
"""

from __future__ import annotations

import io
import logging
from dataclasses import dataclass
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal

import xlsxwriter
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from core.money import PER_HOUR
from core.schemas import post_label
from core.timeutils import to_kyiv
from database.models import (
    AdminActionLog,
    PaidDay,
    Payout,
    SalaryReportRun,
    Worker,
    WorkerPayRate,
)
from services import norm_balance, premium
from services.excel_service import SAFE_STRINGS
from services.pay_rates import JOURNAL, load_pricing
from services.worked_days import hours_amount, load_worked_days

logger = logging.getLogger(f"prometheya.{__name__}")

KOPIYKA = Decimal("0.01")

SHEET = "Працівник"
TOTAL_NOTE = (
    "Підсумок округлено по днях; у загальній відомості - за період; різниця ≤ 1 коп на день"
)
HEADERS = [
    "Дата",
    "Посада",
    "Год",
    f"Ставка, {PER_HOUR}",
    "Зароблено, ₴",
    "Виплачено",
    "Премія, ₴",
    "Примітка",
]

# Characters a file name may not carry on the office's Windows machines.
_NOT_IN_A_FILE_NAME = set('\\/:*?"<>|')


@dataclass(frozen=True)
class SheetLine:
    """One worked day as the sheet prints it."""

    work_date: date
    post: str
    hours: Decimal
    # The live rate, as the workbook prices the day.
    rate: Decimal
    # What the receipt froze, only when it differs from the live rate.
    paid_rate: Decimal | None
    # Rounded per day.
    amount: Decimal
    paid_on: date | None
    note: str
    # «ПР-3»: the day's signed Δ of the premium; None on a day it does not count.
    premium: Decimal | None = None


@dataclass(frozen=True)
class PaySheet:
    worker_id: int
    full_name: str
    post_now: str
    archived: bool
    start: date
    end: date
    lines: list[SheetLine]
    # «КЯ-5»: the norm balance over the period's unpaid days, one sentence;
    # None when no day of the period had a norm.
    norm_balance: str | None = None
    # «ПР-3»: «Премія: виплачено 08.11» / «Премія: не виплачено»; None without a premium day.
    premium_status: str | None = None

    @property
    def total_hours(self) -> Decimal:
        return sum((line.hours for line in self.lines), Decimal(0))

    @property
    def total_amount(self) -> Decimal:
        return sum((line.amount for line in self.lines), Decimal(0))

    @property
    def total_premium(self) -> Decimal | None:
        deltas = [line.premium for line in self.lines if line.premium is not None]
        return sum(deltas, Decimal(0)) if deltas else None

    @property
    def paid_count(self) -> int:
        return sum(1 for line in self.lines if line.paid_on is not None)


def rate_text(rate: Decimal) -> str:
    """A rate as a person writes it: 180, and 150.10 when there are kopiykas."""
    return str(int(rate)) if rate == rate.to_integral_value() else f"{rate:.2f}"


def surname(full_name: str) -> str:
    """The first word of «Прізвище Ім'я», safe in a file name.

    The ERP stores one name, surname first (`core/hik_codes.split_name` reads
    it the same way). A name that leaves nothing behind names the file
    «Працівник» rather than «Зарплата__…».
    """
    words = (full_name or "").split()
    first = "".join(ch for ch in (words[0] if words else "") if ch not in _NOT_IN_A_FILE_NAME)
    return first or "Працівник"


def file_name(sheet: PaySheet) -> str:
    return f"Зарплата_{surname(sheet.full_name)}_{sheet.start}_{sheet.end}.xlsx"


def _personal_note(entries: list[tuple[date, Decimal | None, str | None]], on: date) -> str:
    """«Особиста ставка: …» while a personal rate was in force on `on`."""
    in_force = [entry for entry in entries if entry[0] <= on]
    if not in_force:
        return ""
    _, amount, note = in_force[-1]
    if amount is None:
        return ""
    return f"Особиста ставка: {note}" if note else "Особиста ставка"


async def collect(db: AsyncSession, worker: Worker, start: date, end: date) -> PaySheet:
    """The person's worked days in [start, end], priced live, with the receipts.

    The pricing is loaded exactly as the workbook loads it — every rate, every
    post's link, the default, the person's own entries up to the period's last
    day — narrowed to this person only where the answer cannot change.
    """
    days = await load_worked_days(db, start, end, worker_ids=[worker.id])
    pricing = await load_pricing(db, [worker.id], end)

    # Live receipt lines only («Ш-6»): a voided receipt settles nothing. The
    # WHERE follows `ix_paid_days_worker_date` (worker, then date).
    receipts = {
        row.work_date: row
        for row in (
            await db.execute(
                select(PaidDay.work_date, PaidDay.rate_amount, Payout.paid_at)
                .join(Payout, Payout.id == PaidDay.payout_id)
                .where(
                    PaidDay.worker_id == worker.id,
                    PaidDay.work_date >= start,
                    PaidDay.work_date <= end,
                    PaidDay.voided_at.is_(None),
                )
            )
        ).all()
    }
    entries = [
        (row.valid_from, row.amount, row.note)
        for row in (
            await db.execute(
                select(WorkerPayRate.valid_from, WorkerPayRate.amount, WorkerPayRate.note)
                .where(WorkerPayRate.worker_id == worker.id, WorkerPayRate.valid_from <= end)
                .order_by(WorkerPayRate.valid_from)
            )
        ).all()
    ]

    # «ПР-3»: each day's Δ from the one place that computes the premium.
    premium_days = await premium.sheet_days(db, worker, start, end)

    lines: list[SheetLine] = []
    for day in days:
        if day.hours <= 0:
            continue
        rate = pricing.rate_for(day)
        receipt = receipts.get(day.work_date)
        frozen = receipt.rate_amount if receipt is not None else None
        lines.append(
            SheetLine(
                work_date=day.work_date,
                post=day.spec_label,
                hours=day.hours,
                rate=rate.amount,
                paid_rate=frozen if frozen is not None and frozen != rate.amount else None,
                amount=hours_amount(day.hours, rate.amount),
                paid_on=to_kyiv(receipt.paid_at).date() if receipt is not None else None,
                note=_personal_note(entries, day.work_date) if rate.source == "personal" else "",
                premium=premium_days.deltas.get(day.work_date),
            )
        )

    return PaySheet(
        worker_id=worker.id,
        full_name=worker.full_name,
        post_now=post_label(worker.specialization) if worker.specialization else "-",
        archived=worker.archived_at is not None,
        start=start,
        end=end,
        lines=lines,
        norm_balance=norm_balance.sheet_line(
            await norm_balance.person_balance(db, worker.id, start, end)
        ),
        premium_status=premium_days.status([line.work_date for line in lines]),
    )


def build(sheet: PaySheet, generated_by: str | None, generated_at: datetime) -> io.BytesIO:
    """The workbook: a title block, a line per day, the total, the rounding note.

    Synchronous and slow on a long period — the caller runs it through
    `asyncio.to_thread` (invariant 21). Money cells stay numbers in the
    workbook's own `#,##0.00 ₴`, converted to float only here, after the
    Decimal rounding.
    """
    output = io.BytesIO()
    workbook = xlsxwriter.Workbook(output, {"in_memory": True, **SAFE_STRINGS})
    ws = workbook.add_worksheet(SHEET)

    base = {"valign": "vcenter", "border": 1}
    title_format = workbook.add_format(
        {**base, "bold": True, "align": "left", "font_size": 14, "bg_color": "#D9E1F2"}
    )
    info_format = workbook.add_format({**base, "align": "left"})
    stamp_format = workbook.add_format({**base, "align": "left", "italic": True, "font_size": 9})
    header_format = workbook.add_format(
        {**base, "bold": True, "align": "center", "fg_color": "#4CAF50", "font_color": "white"}
    )
    cell = workbook.add_format({**base, "align": "center"})
    left = workbook.add_format({**base, "align": "left"})
    date_format = workbook.add_format({**base, "align": "center", "num_format": "dd.mm.yyyy"})
    hours_format = workbook.add_format({**base, "align": "center", "num_format": "0.00"})
    money_format = workbook.add_format({**base, "align": "center", "num_format": "#,##0.00 ₴"})
    total = {**base, "bold": True, "align": "center", "bg_color": "#FFD966"}
    total_format = workbook.add_format(total)
    total_hours_format = workbook.add_format({**total, "num_format": "0.00"})
    total_money_format = workbook.add_format({**total, "num_format": "#,##0.00 ₴"})
    # The premium's Δ is signed: a short day lowers the base as a long one raises it.
    signed = "+#,##0.00 ₴;-#,##0.00 ₴;0.00 ₴"
    premium_format = workbook.add_format({**base, "align": "center", "num_format": signed})
    total_premium_format = workbook.add_format({**total, "num_format": signed})
    note_format = workbook.add_format({"italic": True, "font_size": 9, "align": "left"})

    last_col = len(HEADERS) - 1
    archived = " · в архіві" if sheet.archived else ""
    who = f" - {generated_by}" if generated_by else ""
    ws.merge_range(0, 0, 0, last_col, f"ЗАРПЛАТА: {sheet.full_name}", title_format)
    ws.merge_range(1, 0, 1, last_col, f"Посада зараз: {sheet.post_now}{archived}", info_format)
    ws.merge_range(
        2, 0, 2, last_col, f"Період: {sheet.start:%d.%m.%Y} - {sheet.end:%d.%m.%Y}", info_format
    )
    ws.merge_range(
        3, 0, 3, last_col, f"Сформовано {generated_at:%d.%m.%Y %H:%M}{who}", stamp_format
    )

    header_row = 5
    for col, name in enumerate(HEADERS):
        ws.write(header_row, col, name, header_format)

    row = header_row + 1
    for line in sheet.lines:
        ws.write_datetime(row, 0, line.work_date, date_format)
        ws.write_string(row, 1, line.post, left)
        ws.write_number(
            row, 2, float(line.hours.quantize(KOPIYKA, rounding=ROUND_HALF_UP)), hours_format
        )
        if line.paid_rate is None:
            ws.write_number(row, 3, float(line.rate), money_format)
        else:
            ws.write_string(
                row, 3, f"{rate_text(line.rate)} (виплачено за {rate_text(line.paid_rate)})", cell
            )
        ws.write_number(row, 4, float(line.amount), money_format)
        ws.write_string(row, 5, f"{line.paid_on:%d.%m.%Y}" if line.paid_on else "-", cell)
        if line.premium is None:
            ws.write_string(row, 6, "-", cell)
        else:
            ws.write_number(row, 6, float(line.premium), premium_format)
        ws.write_string(row, 7, line.note, left)
        row += 1

    ws.write_string(row, 0, "ВСЬОГО:", total_format)
    ws.write_string(row, 1, "-", total_format)
    ws.write_number(
        row,
        2,
        float(sheet.total_hours.quantize(KOPIYKA, rounding=ROUND_HALF_UP)),
        total_hours_format,
    )
    ws.write_string(row, 3, "-", total_format)
    ws.write_number(row, 4, float(sheet.total_amount), total_money_format)
    ws.write_string(row, 5, f"оплачено {sheet.paid_count} з {len(sheet.lines)} дн.", total_format)
    total_premium = sheet.total_premium
    if total_premium is None:
        ws.write_string(row, 6, "-", total_format)
    else:
        ws.write_number(row, 6, float(total_premium), total_premium_format)
    ws.write_string(row, 7, sheet.premium_status or "", total_format)
    ws.write_string(row + 1, 0, TOTAL_NOTE, note_format)
    if sheet.norm_balance:
        ws.write_string(row + 2, 0, sheet.norm_balance, note_format)

    ws.set_column(0, 0, 13)
    ws.set_column(1, 1, 24)
    ws.set_column(2, 2, 9)
    ws.set_column(3, 3, 26)
    ws.set_column(4, 4, 16)
    ws.set_column(5, 5, 18)
    ws.set_column(6, 6, 14)
    ws.set_column(7, 7, 34)
    ws.freeze_panes(header_row + 1, 0)
    ws.fit_to_pages(1, 0)

    workbook.close()
    output.seek(0)
    return output


async def record(db: AsyncSession, sheet: PaySheet, actor: Worker) -> None:
    """The run row and the journal line, written after the workbook exists.

    Decision 6: one person's pay is the most sensitive read in the system, so
    every sheet leaves a `salary_report_runs` row with the person on it and a
    line in «Оплати» of the journal. After the build, as the workbook does, so
    a sheet that failed to build is not recorded as one that was issued.
    """
    period = f"{sheet.start:%d.%m.%Y}-{sheet.end:%d.%m.%Y}"
    sentence = f"Відомість за період для {sheet.full_name}: {period}"
    db.add(
        SalaryReportRun(
            period_start=sheet.start,
            period_end=sheet.end,
            generated_by_id=actor.id,
            generated_by_name=actor.full_name,
            kind="person",
            worker_id=sheet.worker_id,
            rate_high=None,
            rate_low=None,
            pricing_note=f"{sentence}.",
            high_rate_codes="",
            row_count=len(sheet.lines),
            total_hours=sheet.total_hours.quantize(KOPIYKA, rounding=ROUND_HALF_UP),
            total_salary=sheet.total_amount,
        )
    )
    db.add(
        AdminActionLog(
            admin_name=actor.full_name,
            action_type=JOURNAL,
            description=sentence,
            subject_worker_id=sheet.worker_id,
        )
    )
    await db.commit()
    logger.info(
        "[PAY SHEET] %s exported the pay sheet of worker %s for %s",
        actor.full_name,
        sheet.worker_id,
        period,
    )
