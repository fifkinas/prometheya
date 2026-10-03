"""The payroll workbook: hours per person per day, and what they add up to.

The one report in the panel that the bookkeeper takes away as a file, so the
sheet's shape is part of the contract. Hours are merged by the rule in
`core/timesheet.py` before anything is multiplied — the lowest figure wins
across shifts, rows add up inside one — and never re-derived here.
"""

import asyncio
import io
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

import pandas as pd
import xlsxwriter.utility
from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession

from core.money import PER_HOUR, hryvnia
from core.schemas import post_label
from core.timeutils import now_kyiv
from database.models import (
    SalaryReportRun,
    Worker,
)
from services.excel_service import SAFE_STRINGS
from services.spec_order import UNKNOWN_ORDER, name_sort_key, spec_priority_map
from services.worked_days import (
    WorkedDay,
    closed_shift_exists,
    load_high_rate_codes,
    load_worked_days,
)


def _generate_salary_excel(
    df: pd.DataFrame,
    start_date: date,
    end_date: date,
    total_hours_sum: float,
    total_salary_sum: float,
    stamp: str,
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

        worksheet.fit_to_pages(1, 0)

    output.seek(0)
    return output


def _sum_worker_hours(days: list[WorkedDay]) -> tuple[dict, dict, dict, dict]:
    """Fold the settled days into totals per (person, post).

    Hours are not summed per person but per (person, post). Until 26.08.2026
    the post came from the most recent record in the whole period --
    `max(pool, key=submitted_at)` over the month -- so somebody promoted on the
    15th was priced at the new post's rate for the first fourteen days as well
    (audit H-2). A promotion is not retroactive, and neither is a demotion.

    The days themselves are settled in `services/worked_days.py`, which the
    payments panel reads too: one figure for a day, whichever screen asks.
    """
    hours_by_post: dict = {}
    post_labels: dict = {}
    # Which posts a person worked under, in the order the days ran. It is what
    # the sheet prints as «Стажер паяльщик -> Паяльщик», and the order is the
    # story: it says which way the change went.
    post_order: dict = {}
    worker_names: dict = {}

    # Oldest first, which is the order load_worked_days() returns them in, so
    # the arrow in the sheet reads left to right and the name kept below is the
    # one from the last day worked.
    for day in days:
        segment = (day.worker_id, day.spec_code)
        hours_by_post[segment] = hours_by_post.get(segment, Decimal(0)) + day.hours
        post_labels[segment] = day.spec_label
        if day.spec_code not in post_order.setdefault(day.worker_id, []):
            post_order[day.worker_id].append(day.spec_code)
        worker_names[day.worker_id] = day.worker_name

    return hours_by_post, post_labels, post_order, worker_names


def _format_rate(rate: Decimal) -> str:
    """A rate as a person writes it: 180, and 150.10 when there are kopiykas."""
    return str(int(rate)) if rate == rate.to_integral_value() else f"{rate:.2f}"


def _report_stamp(
    rate_high: Decimal,
    rate_low: Decimal,
    high_rate_codes: set[str],
    generated_by: Worker | None,
) -> str:
    """The line printed under the title: what this copy was priced with.

    Two printouts of the same period used to be indistinguishable, while the
    numbers on them could differ — the rates are typed into a modal that
    remembers them in the browser, and the high-rate set is whatever the posts
    dictionary says at the moment the button is pressed (audit H-2).
    """
    labels = sorted(post_label(code) for code in high_rate_codes)
    posts = (
        f"Висока ставка діє для посад: {', '.join(labels)}."
        if labels
        else "Жодна посада не на високій ставці."
    )
    who = f" — {generated_by.full_name}" if generated_by is not None else ""
    return (
        f"Ставки: висока {hryvnia(rate_high)}/год, "
        f"звичайна {hryvnia(rate_low)}/год. {posts} "
        f"Сформовано {now_kyiv():%d.%m.%Y %H:%M}{who}"
    )


def _salary_rows(
    hours_by_post: dict,
    post_labels: dict,
    post_order: dict,
    worker_names: dict,
    rate_high: Decimal,
    rate_low: Decimal,
    high_rate_codes: set[str],
) -> tuple[list, Decimal, Decimal]:
    """Price the totals into sheet rows; returns (rows, hours sum, salary sum).

    One row per person, as before -- a second row under the same name is how a
    bookkeeper pays somebody twice. When the period contains a post change, the
    two posts and the two rates are printed in the cells that already exist
    («Стажер паяльщик -> Паяльщик», «150 -> 180») and «Зароблено» is the exact
    sum of the two stretches, each priced at its own rate.
    """
    data = []
    kop = Decimal("0.01")
    total_hours_sum = Decimal(0)
    total_salary_sum = Decimal(0)

    for w_id, codes in post_order.items():
        # Membership on the RAW dictionary code, never a substring on the
        # translated label — «Стажер паяльщик» contains «паяльщик» and still
        # must be paid LOW. Unknown/legacy codes price low: under-guessing pay
        # is recoverable, over-guessing is not.
        rates = [rate_high if code in high_rate_codes else rate_low for code in codes]
        hours = [hours_by_post[(w_id, code)] for code in codes]

        total_hours = sum(hours, Decimal(0))
        # Quantized once, over the exact sum of the stretches -- not per
        # stretch and then added, which can differ by a kopiyka from what the
        # same person was paid before the period was split by post.
        salary = sum((h * rate for h, rate in zip(hours, rates, strict=True)), Decimal(0)).quantize(
            kop, rounding=ROUND_HALF_UP
        )

        total_hours_sum += total_hours
        total_salary_sum += salary

        # float() only at the very edge, AFTER Decimal rounding: xlsxwriter
        # writes numbers, and a float of an already-quantized value is exact.
        # A period with two rates in it writes text instead, because there is
        # no one number that is the rate -- printing either would be a receipt
        # for money nobody was paid.
        rate_cell: float | str = (
            float(rates[0])
            if len(set(rates)) == 1
            else " → ".join(_format_rate(rate) for rate in rates)
        )

        data.append(
            {
                "Працівник": worker_names[w_id],
                "Спеціалізація": " → ".join(post_labels[(w_id, code)] for code in codes),
                "Всього год": float(total_hours.quantize(kop, rounding=ROUND_HALF_UP)),
                f"Ставка, {PER_HOUR}": rate_cell,
                "Зароблено, ₴": float(salary),
                # Not printed: the post a person ENDS the period on, which is
                # what the sheet is sorted by. A joined «A -> B» label matches
                # no row of the posts dictionary, so sorting on the printed
                # cell would drop every promoted person to the bottom.
                "_Посада": post_labels[(w_id, codes[-1])],
            }
        )

    return data, total_hours_sum, total_salary_sum


async def generate_salary_report(
    db: AsyncSession,
    start_date: date,
    end_date: date,
    rate_high: Decimal,
    rate_low: Decimal,
    generated_by: Worker | None = None,
) -> io.BytesIO:
    """Build the payroll workbook, and record what it was built from.

    `generated_by` is who pressed the button. It is optional only so that a
    test can call this without inventing a director; every route passes it.
    """
    # The dates arrive already parsed: FastAPI validates the format at the boundary.
    s_date, e_date = start_date, end_date

    # Asked before the days are loaded, because «the period holds no handed-in
    # shift» and «it holds them and nobody was present» are two different
    # answers and the route has a different sentence for each.
    if not await closed_shift_exists(db, s_date, e_date):
        raise ValueError("Немає закритих змін за цей період")

    days = await load_worked_days(db, s_date, e_date)

    # The high-rate set comes from the dictionary the director manages, not
    # from a hardcoded marker list — flipping «Висока ставка» in the panel is
    # all it takes to change how a post is priced.
    high_codes = await load_high_rate_codes(db)

    hours_by_post, post_labels, post_order, worker_names = _sum_worker_hours(days)
    data, total_hours_sum, total_salary_sum = _salary_rows(
        hours_by_post,
        post_labels,
        post_order,
        worker_names,
        rate_high,
        rate_low,
        high_codes,
    )
    kop = Decimal("0.01")

    # Closed shifts with nobody present in them is a different answer from no
    # shifts at all, and both are answers rather than faults. Without this the
    # empty frame below reached `df["Спеціалізація"]` and the director got a
    # 500 where the route already has a sentence for the case.
    if not data:
        raise ValueError("За цей період ніхто не має відпрацьованих годин")

    df = pd.DataFrame(data)
    spec_priority = await spec_priority_map(db)
    # Ranked by «_Посада» — the post the person ENDS the period on — and not by
    # the printed cell, which may now read «Стажер паяльщик → Паяльщик» and
    # matches no row of the dictionary.
    df["Пріоритет"] = df["_Посада"].map(lambda x: spec_priority.get(x, UNKNOWN_ORDER))
    # The sheet is read next to the screen, so it has to agree with it: same
    # rank, same Ukrainian collation. Sorting by the raw name put every «І» and
    # «Ї» surname below «Я».
    df["_Прізвище"] = df["Працівник"].map(name_sort_key)
    df = df.sort_values(by=["Пріоритет", "_Прізвище"]).drop(
        columns=["Пріоритет", "_Прізвище", "_Посада"]
    )

    stamp = _report_stamp(rate_high, rate_low, high_codes, generated_by)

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
    )

    # Written after the workbook exists, so a run that failed to build is not
    # recorded as one that was issued.
    db.add(
        SalaryReportRun(
            period_start=start_date,
            period_end=end_date,
            generated_by_id=generated_by.id if generated_by is not None else None,
            generated_by_name=generated_by.full_name if generated_by is not None else None,
            rate_high=rate_high,
            rate_low=rate_low,
            # Codes, not labels: this is the dictionary's own answer, and a
            # label can be renamed afterwards.
            high_rate_codes=", ".join(sorted(high_codes)),
            row_count=len(data),
            total_hours=total_hours_sum.quantize(kop, rounding=ROUND_HALF_UP),
            total_salary=total_salary_sum,
        )
    )
    await db.commit()

    return output


async def list_salary_runs(db: AsyncSession, limit: int = 10) -> list[dict]:
    """The last payroll runs, newest first — «за якими ставками ми платили».

    Read by the salary modal in the panel, so that the two rates a director is
    about to type are shown next to the ones the plant actually used last time.
    They are not the same thing: the pair lives in the browser (H-2), so a
    second director on a second machine has a second pair of defaults.
    """
    res = await db.execute(
        select(SalaryReportRun).order_by(desc(SalaryReportRun.generated_at)).limit(limit)
    )
    return [
        {
            "id": run.id,
            "period_start": run.period_start.isoformat(),
            "period_end": run.period_end.isoformat(),
            "generated_at": run.generated_at.isoformat(),
            # The name as it was, not a join: the person may be archived or
            # deleted by the time somebody reads this list.
            "generated_by": run.generated_by_name,
            "rate_high": run.rate_high,
            "rate_low": run.rate_low,
            "high_rate_codes": [code for code in run.high_rate_codes.split(", ") if code],
            "row_count": run.row_count,
            "total_hours": run.total_hours,
            "total_salary": run.total_salary,
        }
        for run in res.scalars().all()
    ]
