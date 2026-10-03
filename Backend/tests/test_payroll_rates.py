"""What an hour costs, and where that number lives.

Until batch «Д6» it lived in `localStorage`: `director_rate_high` and
`director_rate_low`, one copy per browser. The payroll workbook carried the
pair up as two query parameters, so the same fortnight priced differently
depending on which computer pressed the button, and clearing a browser reset
the plant's prices to 180/150 without telling anybody.

What is pinned here is the consequence, not the plumbing: the workbook is
priced from the row in the database, and changing that row changes the money
in the sheet.
"""

import io
import re
import zipfile
from datetime import timedelta

import pytest
from sqlalchemy import select

from core.timeutils import now_kyiv, today_kyiv
from database.models import AdminActionLog, Attendance, PayrollSettings, Shift
from services import payments

pytestmark = [pytest.mark.asyncio, pytest.mark.db]

RATES = "/api/v1/director/payroll-rates"
EXPORT = "/api/v1/director/export/salary"


def _sheet_numbers(body: bytes) -> list[str]:
    with zipfile.ZipFile(io.BytesIO(body)) as zf:
        sheet_xml = zf.read("xl/worksheets/sheet1.xml").decode("utf-8")
    return re.findall(r"<v>([^<]+)</v>", sheet_xml)


@pytest.fixture
def one_worked_hour(db, make_worker):
    """Somebody with exactly one hour on a handed-in shift, priced high.

    One hour so the pay IS the rate: whatever the workbook says that person
    earned is the number the plant charges for an hour, with no arithmetic in
    the way of reading the assertion.
    """

    async def _setup():
        foreman = await make_worker("sub_admin")
        worker = await make_worker(
            "worker", specialization="senior_welder", full_name="Ставка Тест"
        )
        day = today_kyiv() - timedelta(days=1)
        shift = Shift(foreman_id=foreman.id, date=day, status="closed", submitted_at=now_kyiv())
        db.add(shift)
        await db.flush()
        db.add(
            Attendance(shift_id=shift.id, worker_id=worker.id, is_present=True, hours=1, minutes=0)
        )
        await db.flush()
        return day

    return _setup


async def test_the_workbook_is_priced_from_the_database(
    db, client, make_worker, auth_cookie, one_worked_hour
):
    day = await one_worked_hour()
    boss = await make_worker("super_admin", tg_chat_id="6100001")

    await payments.set_rates(db, 200, 100, boss)
    await db.commit()

    params = {"start_date": day.isoformat(), "end_date": day.isoformat()}
    first = await client.get(EXPORT, params=params, headers=auth_cookie(boss))
    assert first.status_code == 200, first.text
    assert "200" in _sheet_numbers(first.content)

    # The same request, the same period, one number changed in one row.
    await payments.set_rates(db, 250, 100, boss)
    await db.commit()

    second = await client.get(EXPORT, params=params, headers=auth_cookie(boss))
    assert second.status_code == 200, second.text
    numbers = _sheet_numbers(second.content)
    assert "250" in numbers, f"ставка з бази не дійшла до аркуша: {numbers}"
    assert "200" not in numbers


async def test_a_rate_the_request_carries_is_ignored(
    db, client, make_worker, auth_cookie, one_worked_hour
):
    """The two query parameters are gone, and FastAPI drops what it does not
    declare rather than failing. A stale browser that still sends them must
    not be able to price a workbook — that is the whole defect."""
    day = await one_worked_hour()
    boss = await make_worker("super_admin", tg_chat_id="6100002")
    await payments.set_rates(db, 200, 100, boss)
    await db.commit()

    answer = await client.get(
        EXPORT,
        params={
            "start_date": day.isoformat(),
            "end_date": day.isoformat(),
            "rate_high": "999",
            "rate_low": "999",
        },
        headers=auth_cookie(boss),
    )

    assert answer.status_code == 200, answer.text
    numbers = _sheet_numbers(answer.content)
    assert "200" in numbers
    assert "999" not in numbers


async def test_the_rates_are_the_same_pair_for_everybody(db, client, make_worker, auth_cookie):
    boss = await make_worker("super_admin", tg_chat_id="6100003")
    other = await make_worker("hr", tg_chat_id="6100004")

    saved = await client.put(
        RATES, json={"rate_high": 210, "rate_low": 170}, headers=auth_cookie(boss)
    )
    assert saved.status_code == 200, saved.text

    # A different person, a different browser, the same numbers — which is the
    # entire point of moving them off localStorage.
    read = await client.get(RATES, headers=auth_cookie(other))
    assert read.status_code == 200, read.text
    assert read.json()["data"]["rate_high"] == 210
    assert read.json()["data"]["rate_low"] == 170


async def test_changing_the_rates_records_both_pairs(db, make_worker):
    boss = await make_worker("super_admin", tg_chat_id="6100005")
    await payments.set_rates(db, 180, 150, boss)

    await payments.set_rates(db, 190, 155, boss)
    await db.flush()

    entry = (
        (
            await db.execute(
                select(AdminActionLog)
                .where(AdminActionLog.action_type == "Оплати")
                .order_by(AdminActionLog.id.desc())
            )
        )
        .scalars()
        .first()
    )
    assert entry is not None
    # What it was, not only what it is. The screen already answers
    # «скільки зараз»; the journal is read for the other half.
    # «Ж-1d»: the pair as every screen writes it — hard spaces, one sign.
    assert "180\u00a0/\u00a0150\u00a0₴/год → 190\u00a0/\u00a0155\u00a0₴/год" in entry.description


async def test_saving_the_same_pair_writes_no_journal_line(db, make_worker):
    boss = await make_worker("super_admin", tg_chat_id="6100006")
    await payments.set_rates(db, 180, 150, boss)
    await db.flush()
    before = len(
        (await db.execute(select(AdminActionLog).where(AdminActionLog.action_type == "Оплати")))
        .scalars()
        .all()
    )

    result = await payments.set_rates(db, 180, 150, boss)
    await db.flush()

    assert result["changed"] is False
    after = len(
        (await db.execute(select(AdminActionLog).where(AdminActionLog.action_type == "Оплати")))
        .scalars()
        .all()
    )
    assert after == before


async def test_a_rate_of_nought_is_refused_before_it_reaches_the_column(
    client, make_worker, auth_cookie
):
    boss = await make_worker("super_admin", tg_chat_id="6100007")

    for payload in ({"rate_high": 0, "rate_low": 150}, {"rate_high": 180, "rate_low": -5}):
        answer = await client.put(RATES, json=payload, headers=auth_cookie(boss))
        assert answer.status_code == 422, answer.text


async def test_a_foreman_may_neither_read_nor_set_what_the_plant_pays(
    client, make_worker, auth_cookie
):
    """EXPORT_SALARY throughout, the same right as the workbook itself: what
    an hour costs is salary information, and «Бригадир» does not hold it."""
    foreman = await make_worker("sub_admin", tg_chat_id="6100008")

    assert (await client.get(RATES, headers=auth_cookie(foreman))).status_code == 403
    refused = await client.put(
        RATES, json={"rate_high": 999, "rate_low": 999}, headers=auth_cookie(foreman)
    )
    assert refused.status_code == 403


async def test_a_database_that_has_never_had_the_row_answers_the_shipped_pair(db):
    """The migration seeds it, so the plant always has one. A schema built
    straight from the models does not, and one code path is better than two."""
    row = (await db.execute(select(PayrollSettings))).scalars().first()
    if row is not None:
        await db.delete(row)
        await db.flush()

    high, low = await payments.current_rates(db)

    assert (int(high), int(low)) == (180, 150)
