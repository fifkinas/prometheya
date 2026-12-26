"""The payroll workbook: hours per person per day, and what they add up to.

The one report in the panel that the bookkeeper takes away as a file, so the
sheet's shape is part of the contract. Hours are merged by the rule in
`core/timesheet.py` before anything is multiplied — the lowest figure wins
across shifts, rows add up inside one — and never re-derived here.

The premium for exceeding the norm («ПР-3», P-85) is the second pay line: a
«Премія, ₴» column with the live premium receipts PAID in the period (by
`paid_at`, Kyiv days) and a sheet «Премії» listing them. The accountant
reconciles it against money handed over, never against an accrual: a premium
period nets its days across a month's end, so an accrual column would not add
up to anything anybody was given.
"""

import asyncio
import io
from dataclasses import replace
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

import pandas as pd
import xlsxwriter.utility
from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession

from core.money import PER_HOUR, per_hour
from core.stealth import copied_name, stealth_mask
from core.timeutils import now_kyiv, to_kyiv
from database.models import (
    SalaryReportRun,
    Specialization,
    Worker,
)
from services import premium
from services.excel_service import SAFE_STRINGS
from services.pay_rates import PERSONAL_LABEL, Pricing, load_pricing
from services.spec_order import UNKNOWN_ORDER, name_sort_key, spec_priority_map
from services.worked_days import (
    WorkedDay,
    closed_shift_exists,
    load_worked_days,
)

PREMIUM_COLUMN = "Премія, ₴"
PREMIUM_SHEET = "Премії"
PREMIUM_HEADERS = [
    "Працівник",
    "Посада",
    "Період",
    "Днів",
    "Період, %",
    "База, ₴",
    "Коефіцієнт",
    "Премія, ₴",
    "Виплачено",
    "Виплатив",
]
PREMIUM_NOTE = "За датою виплати: премія входить у період, коли її видали, а не коли її заробили"
NO_PREMIUMS = "Премій за цей період не виплачували"


def _write_premiums(
    workbook, premiums: list[premium.PaidPremium], start_date: date, end_date: date
) -> None:
    """The sheet «Премії»: every live premium receipt paid in the period, and their sum."""
    ws = workbook.add_worksheet(PREMIUM_SHEET)
    base = {"valign": "vcenter", "border": 1}
    title_format = workbook.add_format(
        {**base, "bold": True, "align": "center", "font_size": 14, "bg_color": "#D9E1F2"}
    )
    note_format = workbook.add_format({**base, "italic": True, "align": "left", "font_size": 9})
    header_format = workbook.add_format(
        {**base, "bold": True, "align": "center", "fg_color": "#4CAF50", "font_color": "white"}
    )
    cell = workbook.add_format({**base, "align": "center"})
    left = workbook.add_format({**base, "align": "left"})
    percent_format = workbook.add_format({**base, "align": "center", "num_format": "0.0"})
    coefficient_format = workbook.add_format({**base, "align": "center", "num_format": "0.00"})
    money_format = workbook.add_format({**base, "align": "center", "num_format": "#,##0.00 ₴"})
    signed_format = workbook.add_format(
        {**base, "align": "center", "num_format": "+#,##0.00 ₴;-#,##0.00 ₴;0.00 ₴"}
    )
    date_format = workbook.add_format({**base, "align": "center", "num_format": "dd.mm.yyyy"})
    total = {**base, "bold": True, "align": "center", "bg_color": "#FFD966"}
    total_format = workbook.add_format(total)
    total_money_format = workbook.add_format({**total, "num_format": "#,##0.00 ₴"})

    last_col = len(PREMIUM_HEADERS) - 1
    ws.merge_range(0, 0, 0, last_col, f"ПРЕМІЇ З {start_date} ПО {end_date}", title_format)
    ws.merge_range(1, 0, 1, last_col, PREMIUM_NOTE, note_format)
    for col, name in enumerate(PREMIUM_HEADERS):
        ws.write_string(2, col, name, header_format)

    row = 3
    if not premiums:
        ws.merge_range(row, 0, row, last_col, NO_PREMIUMS, cell)
    for receipt in premiums:
        ws.write_string(row, 0, receipt.full_name, left)
        ws.write_string(row, 1, receipt.post, cell)
        ws.write_string(row, 2, f"{receipt.date_from:%d.%m.%Y}-{receipt.date_to:%d.%m.%Y}", cell)
        ws.write_number(row, 3, receipt.days_count, cell)
        ws.write_number(row, 4, float(receipt.percent), percent_format)
        ws.write_number(row, 5, float(receipt.base_amount), signed_format)
        ws.write_number(row, 6, float(receipt.coefficient), coefficient_format)
        ws.write_number(row, 7, float(receipt.amount), money_format)
        ws.write_datetime(row, 8, receipt.paid_on, date_format)
        ws.write_string(row, 9, receipt.paid_by or "-", cell)
        row += 1
    if premiums:
        ws.write_string(row, 0, "ВСЬОГО:", total_format)
        for col in range(1, last_col + 1):
            ws.write_string(row, col, "", total_format)
        ws.write_number(
            row, 7, float(sum((r.amount for r in premiums), Decimal(0))), total_money_format
        )

    ws.set_column(0, 0, 35)
    ws.set_column(1, 1, 22)
    ws.set_column(2, 2, 24)
    ws.set_column(3, 4, 10)
    ws.set_column(5, 5, 16)
    ws.set_column(6, 6, 12)
    ws.set_column(7, 7, 16)
    ws.set_column(8, 8, 13)
    ws.set_column(9, 9, 30)
    ws.freeze_panes(3, 0)
    ws.fit_to_pages(1, 0)


def _generate_salary_excel(
    df: pd.DataFrame,
    start_date: date,
    end_date: date,
    total_hours_sum: float,
    total_salary_sum: float,
    stamp: str,
    premiums: list[premium.PaidPremium] | None = None,
) -> io.BytesIO:
    output = io.BytesIO()
    with pd.ExcelWriter(
        output, engine="xlsxwriter", engine_kwargs={"options": SAFE_STRINGS}
    ) as writer:
        # startrow=2, not 1: row 1 is the stamp — the rates and the high-rate
        # set this copy was priced with. Two printouts of the same period used
        # to be indistinguishable on paper (H-2).
        df.to_excel(writer, index=False, startrow=2, sheet_name="Зарплата")
        workbook = writer.book
        worksheet = writer.sheets["Зарплата"]

        title_format = workbook.add_format(
            {
                "bold": True,
                "align": "center",
                "valign": "vcenter",
                "font_size": 14,
                "bg_color": "#D9E1F2",
                "border": 1,
            }
        )
        header_format = workbook.add_format(
            {
                "bold": True,
                "align": "center",
                "valign": "vcenter",
                "fg_color": "#4CAF50",
                "font_color": "white",
                "border": 1,
            }
        )
        money_format = workbook.add_format(
            {"num_format": "#,##0.00 ₴", "align": "center", "valign": "vcenter", "border": 1}
        )
        cell_format = workbook.add_format({"align": "center", "valign": "vcenter", "border": 1})
        stamp_format = workbook.add_format(
            {
                "italic": True,
                "align": "left",
                "valign": "vcenter",
                "font_size": 9,
                "text_wrap": True,
                "border": 1,
            }
        )
        name_format = workbook.add_format({"align": "left", "valign": "vcenter", "border": 1})
        total_row_format = workbook.add_format(
            {
                "bold": True,
                "align": "center",
                "valign": "vcenter",
                "bg_color": "#FFD966",
                "border": 1,
            }
        )
        total_money_format = workbook.add_format(
            {
                "bold": True,
                "num_format": "#,##0.00 ₴",
                "align": "center",
                "valign": "vcenter",
                "bg_color": "#FFD966",
                "border": 1,
            }
        )

        max_col = len(df.columns) - 1
        last_col_letter = xlsxwriter.utility.xl_col_to_name(max_col)
        worksheet.merge_range(
            f"A1:{last_col_letter}1", f"ЗАРПЛАТА З {start_date} ПО {end_date}", title_format
        )
        # The parameters, on the sheet itself. The server keeps its own record
        # (salary_report_runs), but the copy that reaches the bookkeeper is a
        # file on a stick, and it has to be able to answer «за якими ставками»
        # on its own.
        worksheet.merge_range(f"A2:{last_col_letter}2", stamp, stamp_format)
        worksheet.set_row(1, 28)

        worksheet.set_column("A:A", 35, name_format)
        worksheet.set_column("B:B", 25, cell_format)
        worksheet.set_column("C:D", 15, cell_format)
        worksheet.set_column("E:E", 20, money_format)

        for col_num, value in enumerate(df.columns.values):
            worksheet.write(2, col_num, value, header_format)

        # startrow=2 puts the header on row 2 and data on rows 3..len(df)+2,
        # so the totals belong on len(df)+3. One row lower than before the
        # stamp; at len(df)+2 they would overwrite the last data row —
        # invisible with one worker (totals equal the row), but every
        # multi-worker report would silently lose its last-sorted person while
        # «ВСЬОГО» still counted them.
        last_row_index = len(df) + 3
        worksheet.write(last_row_index, 0, "ВСЬОГО:", total_row_format)
        worksheet.write(last_row_index, 1, "-", total_row_format)
        worksheet.write(last_row_index, 2, round(total_hours_sum, 2), total_row_format)
        worksheet.write(last_row_index, 3, "-", total_row_format)
        worksheet.write(last_row_index, 4, round(total_salary_sum, 2), total_money_format)
        if PREMIUM_COLUMN in df.columns:
            worksheet.set_column("F:F", 16, money_format)
            worksheet.write(
                last_row_index,
                5,
                round(float(sum((r.amount for r in premiums or []), Decimal(0))), 2),
                total_money_format,
            )

        worksheet.fit_to_pages(1, 0)
        if premiums is not None:
            _write_premiums(workbook, premiums, start_date, end_date)

    output.seek(0)
    return output


def _sum_worker_hours(days: list[WorkedDay], pricing: Pricing) -> dict:
    """Fold the settled days into one priced row per person.

    Each day is priced on its own through `Pricing.rate_for` («Щ»): the post
    stamped that day (H-2 — a promotion on the 15th does not reprice the 1st),
    the amount in force that day (a raise mid-period), and the person's own
    rate when one was in force. So a period may hold three prices, and the row
    keeps the distinct ones in the order the days ran — the story of the cell.

    The money is the exact sum over days, quantized once by the caller, as it
    was when a person's period split by post. The days themselves are settled
    in `services/worked_days.py`, which «Оплати» reads too: one figure for a
    day, whichever screen asks.
    """
    people: dict = {}
    # Oldest first per person, which is the order load_worked_days() returns
    # them in, so «Стажер паяльщик → Паяльщик» reads left to right and the name
    # kept is the one from the last day worked.
    for day in days:
        rate = pricing.rate_for(day)
        person = people.setdefault(
            day.worker_id,
            {
                "name": day.worker_name,
                "codes": [],
                "labels": {},
                "hours": Decimal(0),
                "money": Decimal(0),
                "rates": [],
                "personal": False,
            },
        )
        person["name"] = day.worker_name
        person["hours"] += day.hours
        person["money"] += day.hours * rate.amount
        mark = (rate.amount, rate.source == "personal")
        if mark not in person["rates"]:
            person["rates"].append(mark)
        if rate.source == "personal":
            person["personal"] = True
        if day.spec_code not in person["codes"]:
            person["codes"].append(day.spec_code)
        person["labels"][day.spec_code] = day.spec_label
    return people


def _format_rate(rate: Decimal) -> str:
    """A rate as a person writes it: 180, and 150.10 when there are kopiykas."""
    return str(int(rate)) if rate == rate.to_integral_value() else f"{rate:.2f}"


def _people_word(count: int) -> str:
    if count % 10 == 1 and count % 100 != 11:
        return "особа"
    if count % 10 in (2, 3, 4) and count % 100 not in (12, 13, 14):
        return "особи"
    return "осіб"


def _amounts_in_period(pricing: Pricing, rate_id: int, start: date, end: date) -> str:
    """«180 ₴/год», or «180 ₴/год, з 01.11.2026 — 190 ₴/год» when it changed inside.

    The amount in force at the start once, then only real changes: an entry
    inside the period that repeats the amount before it (a period starting
    before the rate's first entry, which prices at that entry) is no change.
    """
    in_force = pricing.amount_of(rate_id, start)
    parts = [per_hour(in_force)]
    for valid_from, amount in pricing.amounts.get(rate_id, []):
        if start < valid_from <= end and amount != in_force:
            parts.append(f"з {valid_from:%d.%m.%Y} - {per_hour(amount)}")
            in_force = amount
    return ", ".join(parts)


async def _pricing_note(
    db: AsyncSession, pricing: Pricing, start: date, end: date, personal_people: int
) -> str:
    """The stamp's rates sentence: every rate a post is on, its amount, its posts.

    Two printouts of the same period used to be indistinguishable, while the
    numbers on them could differ (audit H-2); the sentence is also what the
    run row keeps (`salary_report_runs.pricing_note`).
    """
    posts = (
        await db.execute(
            select(Specialization.label_uk, Specialization.pay_rate_id)
            .where(Specialization.is_retired.is_(False))
            .order_by(Specialization.display_order, Specialization.id)
        )
    ).all()
    on_rate: dict[int, list[str]] = {}
    for row in posts:
        on_rate.setdefault(row.pay_rate_id, []).append(row.label_uk)
    shown = [rate_id for rate_id in pricing.labels if rate_id in on_rate]
    if pricing.default_rate_id not in shown:
        shown.append(pricing.default_rate_id)
    parts = []
    for rate_id in shown:
        names = on_rate.get(rate_id, [])
        # «типова» after the name, as the rates panel writes it — not among the
        # posts, where it read as one more post.
        title = pricing.labels.get(rate_id, "")
        if rate_id == pricing.default_rate_id:
            title += " (типова)"
        on_posts = f" ({', '.join(names)})" if names else ""
        parts.append(f"{title} {_amounts_in_period(pricing, rate_id, start, end)}{on_posts}")
    note = f"Ставки: {', '.join(parts)}"
    if personal_people:
        note += f"; особисті ставки: {personal_people} {_people_word(personal_people)}"
    return f"{note}."


def _report_stamp(note: str, generated_by: Worker | None) -> str:
    """The line printed under the title: what this copy was priced with, who, when."""
    who = f" - {generated_by.full_name}" if generated_by is not None else ""
    return f"{note} Сформовано {now_kyiv():%d.%m.%Y %H:%M}{who}"


def _salary_rows(
    people: dict, premiums: dict[int, Decimal] | None = None
) -> tuple[list, Decimal, Decimal]:
    """Price the totals into sheet rows; returns (rows, hours sum, salary sum).

    One row per person, as before -- a second row under the same name is how a
    bookkeeper pays somebody twice. When the period holds more than one price
    the «Ставка» cell prints them as text in the order the days ran («150 →
    180», «180 → 200 (особиста)»), because no one number is the rate; with one
    price it is a number.

    `premiums` («ПР-3») is each person's premium receipts paid in the period;
    given, every row carries its «Премія, ₴» cell, 0 when nothing was paid.
    """
    data = []
    kop = Decimal("0.01")
    total_hours_sum = Decimal(0)
    total_salary_sum = Decimal(0)

    for worker_id, person in people.items():
        # Quantized once, over the exact sum of the days -- not per stretch and
        # then added, which can differ by a kopiyka from the same person's sum.
        salary = person["money"].quantize(kop, rounding=ROUND_HALF_UP)
        total_hours_sum += person["hours"]
        total_salary_sum += salary

        rates = person["rates"]
        # float() only at the very edge, AFTER Decimal rounding: xlsxwriter
        # writes numbers, and a float of an already-quantized value is exact.
        rate_cell: float | str = (
            float(rates[0][0])
            if len(rates) == 1
            else " → ".join(
                _format_rate(amount) + (f" ({PERSONAL_LABEL})" if personal else "")
                for amount, personal in rates
            )
        )
        codes = person["codes"]
        data.append(
            {
                "Працівник": person["name"],
                "Спеціалізація": " → ".join(person["labels"][code] for code in codes),
                "Всього год": float(person["hours"].quantize(kop, rounding=ROUND_HALF_UP)),
                f"Ставка, {PER_HOUR}": rate_cell,
                "Зароблено, ₴": float(salary),
                **(
                    {PREMIUM_COLUMN: float(premiums.get(worker_id, Decimal(0)))}
                    if premiums is not None
                    else {}
                ),
                # Not printed: the post a person ENDS the period on, which is
                # what the sheet is sorted by. A joined «A -> B» label matches
                # no row of the posts dictionary, so sorting on the printed
                # cell would drop every promoted person to the bottom.
                "_Посада": person["labels"][codes[-1]],
            }
        )

    return data, total_hours_sum, total_salary_sum


def _premium_only_rows(paid: list[premium.PaidPremium], people: dict) -> list[dict]:
    """A row for each person paid a premium in the period who worked no hours in it.

    A premium is paid after its days, so a person who left on the 31st may be
    handed theirs on the 2nd; without a row the column would not add up to
    the sheet «Премії» beside it.
    """
    rows: dict[int, dict] = {}
    for receipt in paid:
        if receipt.worker_id in people:
            continue
        row = rows.setdefault(
            receipt.worker_id,
            {
                "Працівник": receipt.full_name,
                "Спеціалізація": receipt.post,
                "Всього год": 0.0,
                f"Ставка, {PER_HOUR}": "-",
                "Зароблено, ₴": 0.0,
                PREMIUM_COLUMN: 0.0,
                "_Посада": receipt.post,
            },
        )
        row[PREMIUM_COLUMN] = float(Decimal(str(row[PREMIUM_COLUMN])) + receipt.amount)
    return list(rows.values())


async def generate_salary_report(
    db: AsyncSession,
    start_date: date,
    end_date: date,
    generated_by: Worker | None = None,
) -> io.BytesIO:
    """Build the payroll workbook, and record what it was built from.

    The rates come from the list («Щ»), day by day — nobody types a pair for
    the sheet. `generated_by` is who pressed the button; optional only so a
    test can call this without inventing a director.
    """
    s_date, e_date = start_date, end_date

    # Asked before the days are loaded, because «the period holds no handed-in
    # shift» and «it holds them and nobody was present» are two different
    # answers and the route has a different sentence for each.
    if not await closed_shift_exists(db, s_date, e_date):
        raise ValueError("Немає закритих змін за цей період")

    days = await load_worked_days(db, s_date, e_date)
    pricing = await load_pricing(db, None, e_date)

    people = _sum_worker_hours(days, pricing)
    # «ПР-3»: the premiums handed over in the period, by the day they were
    # paid — what the accountant gave out, not what the days earned.
    paid_premiums = await premium.paid_in(db, s_date, e_date)
    premium_by_worker: dict[int, Decimal] = {}
    for receipt in paid_premiums:
        premium_by_worker[receipt.worker_id] = (
            premium_by_worker.get(receipt.worker_id, Decimal(0)) + receipt.amount
        )
    data, total_hours_sum, total_salary_sum = _salary_rows(people, premium_by_worker)
    kop = Decimal("0.01")

    # Closed shifts with nobody present in them is a different answer from no
    # shifts at all, and both are answers rather than faults.
    if not data:
        raise ValueError("За цей період ніхто не має відпрацьованих годин")
    data += _premium_only_rows(paid_premiums, people)

    df = pd.DataFrame(data)
    spec_priority = await spec_priority_map(db)
    # Ranked by «_Посада» — the post the person ENDS the period on — and not by
    # the printed cell, which may read «Стажер паяльщик → Паяльщик».
    df["Пріоритет"] = df["_Посада"].map(lambda x: spec_priority.get(x, UNKNOWN_ORDER))
    # The sheet is read next to the screen, so it has to agree with it: same
    # rank, same Ukrainian collation.
    df["_Прізвище"] = df["Працівник"].map(name_sort_key)
    df = df.sort_values(by=["Пріоритет", "_Прізвище"]).drop(
        columns=["Пріоритет", "_Прізвище", "_Посада"]
    )
    # The sheet «Премії» in the main sheet's order: post, then surname, then id.
    paid_premiums.sort(
        key=lambda r: (
            spec_priority.get(r.post_code or r.post, UNKNOWN_ORDER),
            name_sort_key(r.full_name),
            r.worker_id,
            r.paid_on,
        )
    )

    personal_people = sum(1 for person in people.values() if person["personal"])
    note = await _pricing_note(db, pricing, s_date, e_date, personal_people)
    stamp = _report_stamp(note, generated_by)
    mask = await stealth_mask(db, generated_by)

    output = await asyncio.to_thread(
        _generate_salary_excel,
        df,
        start_date,
        end_date,
        # Quantized Decimals converted at the edge — the Excel layer writes
        # plain numbers, the arithmetic above never touched float.
        float(total_hours_sum.quantize(kop, rounding=ROUND_HALF_UP)),
        float(total_salary_sum),
        stamp,
        # «Ж-15c»: who handed a premium over, as whoever pressed may read it.
        [replace(receipt, paid_by=mask.author(receipt.paid_by)) for receipt in paid_premiums],
    )

    # Written after the workbook exists, so a run that failed to build is not
    # recorded as one that was issued. No pair since «Щ»: the note says it.
    db.add(
        SalaryReportRun(
            period_start=start_date,
            period_end=end_date,
            generated_by_id=generated_by.id if generated_by is not None else None,
            generated_by_name=generated_by.full_name if generated_by is not None else None,
            rate_high=None,
            rate_low=None,
            pricing_note=note,
            high_rate_codes="",
            row_count=len(data),
            total_hours=total_hours_sum.quantize(kop, rounding=ROUND_HALF_UP),
            total_salary=total_salary_sum,
        )
    )
    await db.commit()

    return output


async def list_salary_runs(db: AsyncSession, limit: int = 10) -> list[dict]:
    """The last payroll runs, newest first — «за якими ставками ми платили».

    A run made since «Щ» carries `pricing_note` (the stamp's sentence) and no
    pair; an older one carries its pair and the high-rate codes.

    The plant's workbooks only: a per-person pay sheet («Ж-6») writes a run
    of its own kind, and its totals beside the plant's would read as a
    payroll that cost one person's month. By `kind`, never by an empty
    `worker_id`: the key is SET NULL, so a deleted person's sheets have none.
    """
    res = await db.execute(
        select(SalaryReportRun)
        .where(SalaryReportRun.kind == "workbook")
        .order_by(desc(SalaryReportRun.generated_at))
        .limit(limit)
    )
    return [
        {
            "id": run.id,
            "period_start": run.period_start.isoformat(),
            "period_end": run.period_end.isoformat(),
            # In Kyiv, with its offset: the list reads the clock out of the
            # string, so a UTC stamp showed 11:49 for a run made at 14:49.
            "generated_at": to_kyiv(run.generated_at).isoformat(),
            # The name as it was, not a join: the person may be archived or
            # deleted by the time somebody reads this list.
            "generated_by": copied_name(run.generated_by_name, run.generated_by_id),
            "rate_high": run.rate_high,
            "rate_low": run.rate_low,
            "pricing_note": run.pricing_note,
            "high_rate_codes": [code for code in run.high_rate_codes.split(", ") if code],
            "row_count": run.row_count,
            "total_hours": run.total_hours,
            "total_salary": run.total_salary,
        }
        for run in res.scalars().all()
    ]
