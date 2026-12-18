"""«Журнал дій» by period and as a workbook («Ж-7», 23.10.2026).

The owner asked to pick the first and the last day the journal shows and to
take that period away as a styled Excel file. A period is inclusive Kyiv days;
the screen gets the newest 500 lines of it plus how many it holds; the file
gets every line of it, newest first, with telephone numbers, e-mails and
stealth reasons taken out (the fact of the change stays), and its download is
itself a line in the journal -- so it is refused under view-as.

Every stamp here is in March 2009: nothing on the dev database lives there,
so a period read finds the lines this test planted and nothing else.
"""

import io
import zipfile
from datetime import UTC, date, datetime
from urllib.parse import unquote

import openpyxl
import pytest
import pytest_asyncio
from sqlalchemy import select

from api.routers.director import JOURNAL_VIEW_AS_REFUSAL
from core.timeutils import KYIV_TZ, to_kyiv
from database.models import AdminActionLog
from services import journal_export
from services.director_journal import (
    BAD_PERIOD,
    get_action_logs,
    get_action_logs_for_period,
    rows_in_period,
)
from services.journal_export import CONTACTS_HIDDEN, JOURNAL_ACTION, REASON_HIDDEN

pytestmark = pytest.mark.db

ROUTE = "/api/v1/director/action-logs"
EXPORT = "/api/v1/director/action-logs/export.xlsx"
PERIOD = {"date_from": "2009-03-10", "date_to": "2009-03-14"}


def kyiv(*parts: int) -> datetime:
    return datetime(*parts, tzinfo=KYIV_TZ)


async def line(db, at: datetime, desc: str, action: str = "Явка", admin: str = "Тест Журналу"):
    entry = AdminActionLog(admin_name=admin, action_type=action, description=desc, timestamp=at)
    db.add(entry)
    await db.flush()
    return entry


async def four_lines(db) -> None:
    """The period's two edges, one line inside, and one password line."""
    await line(db, kyiv(2009, 3, 10, 0, 0), "Перша хвилина періоду")
    await line(db, kyiv(2009, 3, 12, 9, 15), "Скинув пароль 'Тест' (№1)", action="Паролі")
    await line(db, kyiv(2009, 3, 13, 11, 30), "Середина періоду", action="Якість")
    await line(db, kyiv(2009, 3, 14, 23, 59), "Остання хвилина періоду")


def sheet(content: bytes):
    return openpyxl.load_workbook(io.BytesIO(content)).active


def sheet_lines(content: bytes) -> list[tuple]:
    return list(sheet(content).iter_rows(min_row=4, values_only=True))


# One card save in the shape `services/admin_people.py` writes it, and one
# «Мій профіль» save in the shape `services/self_profile.py` writes it.
CARD = (
    "Змінено профіль 'Тест Журналу': посаду з 'Пакувальник' на 'Збиральник', "
    "телефон: '+380501112233' на '+380667778899', пошту: '—' на 'test@example.com', "
    "причина стелсу: «лікарняний», термін стелсу: до 2009-04-01"
)
OWN = "Змінив(ла) власні контакти (№1): телефон: '+380501112233' на '+380667778899'"


# --- the period on screen ------------------------------------------------------


async def test_a_period_is_inclusive_kyiv_days_not_utc_days(client, db, make_worker, auth_cookie):
    boss = await make_worker("super_admin")
    await four_lines(db)
    await line(db, kyiv(2009, 3, 9, 23, 59), "День до періоду")
    await line(db, kyiv(2009, 3, 15, 0, 0), "Північ після періоду")
    # 22:30 UTC on the 14th is 00:30 in Kyiv on the 15th (UTC+2 before the
    # March changeover): the UTC day says in, the plant's day says out.
    await line(db, datetime(2009, 3, 14, 22, 30, tzinfo=UTC), "Після півночі за Києвом")

    res = await client.get(ROUTE, params=PERIOD, headers=auth_cookie(boss))

    assert res.status_code == 200, res.text
    shown = [row["desc"] for row in res.json()["data"]]
    assert shown == [
        "Остання хвилина періоду",
        "Середина періоду",
        "Скинув пароль 'Тест' (№1)",
        "Перша хвилина періоду",
    ]
    assert res.json()["total"] == 4


async def test_total_counts_the_period_when_the_page_is_cut(client, db, make_worker, auth_cookie):
    boss = await make_worker("super_admin")
    for minute in range(3):
        await line(db, kyiv(2009, 3, 11, 10, minute), f"Рядок {minute}")

    res = await client.get(
        ROUTE,
        params={"date_from": "2009-03-11", "date_to": "2009-03-11", "limit": 2},
        headers=auth_cookie(boss),
    )

    assert res.status_code == 200, res.text
    body = res.json()
    assert [row["desc"] for row in body["data"]] == ["Рядок 2", "Рядок 1"]
    assert body["total"] == 3
    first = datetime.fromisoformat(body["first_at"])
    assert first <= kyiv(2009, 3, 11, 10, 0), "«Весь час» starts no later than the oldest line"


async def test_one_open_end_is_a_period_too(db):
    await four_lines(db)

    page = await get_action_logs_for_period(db, None, date(2009, 3, 12), reader=None)

    mine = [row["desc"] for row in page["data"] if row["admin"] == "Тест Журналу"]
    assert mine == ["Скинув пароль 'Тест' (№1)", "Перша хвилина періоду"]


async def test_without_dates_the_answer_is_todays_byte_for_byte(
    client, db, make_worker, auth_cookie
):
    boss = await make_worker("super_admin")
    await four_lines(db)

    res = await client.get(ROUTE, headers=auth_cookie(boss))

    assert res.status_code == 200, res.text
    assert set(res.json()) == {"status", "data"}
    assert res.json()["data"] == await get_action_logs(db, reader=boss)


async def test_a_reversed_period_and_a_bad_day_are_refused_in_ukrainian(
    client, make_worker, auth_cookie
):
    boss = await make_worker("super_admin")

    reversed_ = await client.get(
        ROUTE,
        params={"date_from": "2009-03-14", "date_to": "2009-03-10"},
        headers=auth_cookie(boss),
    )
    garbled = await client.get(ROUTE, params={"date_from": "14.03.2009"}, headers=auth_cookie(boss))

    assert reversed_.status_code == 422
    assert reversed_.json()["detail"] == BAD_PERIOD
    assert garbled.status_code == 422
    assert "РРРР-ММ-ДД" in garbled.json()["detail"]


# --- the workbook --------------------------------------------------------------


async def test_the_file_is_the_period_row_for_row_and_keeps_the_password_line(
    client, db, make_worker, auth_cookie
):
    boss = await make_worker("super_admin")
    await four_lines(db)
    expected = await rows_in_period(db, date(2009, 3, 10), date(2009, 3, 14), reader=boss)

    res = await client.get(EXPORT, params=PERIOD, headers=auth_cookie(boss))

    assert res.status_code == 200, res.text
    assert res.headers["content-type"].startswith(
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )
    ws = sheet(res.content)
    assert (ws.title, ws.freeze_panes, ws.auto_filter.ref, ws.page_setup.orientation) == (
        "Журнал дій",
        "A4",
        "A3:D7",
        "landscape",
    )
    # Nothing here holds a contact or a stealth reason, so the summary sends
    # nobody to the site.
    assert ws["A2"].value == "Записів: 4."
    lines = sheet_lines(res.content)
    assert lines == [
        (
            to_kyiv(log.timestamp).replace(tzinfo=None),
            log.admin_name,
            log.action_type,
            log.description,
        )
        for log in expected
    ]
    # No «Паролі» line ever held a password value (the «Ж-7» review), so the
    # file keeps it whole.
    assert [row[3] for row in lines] == [
        "Остання хвилина періоду",
        "Середина періоду",
        "Скинув пароль 'Тест' (№1)",
        "Перша хвилина періоду",
    ]


async def test_contacts_and_a_stealth_reason_leave_the_file_and_the_summary_says_so(
    client, db, make_worker, auth_cookie
):
    boss = await make_worker("super_admin")
    plain = "Змінено профіль 'Тест Журналу': може відмічати себе: Так"
    await line(db, kyiv(2009, 3, 11, 10, 0), CARD, action="Профіль")
    await line(db, kyiv(2009, 3, 12, 10, 0), OWN, action="Профіль")
    await line(db, kyiv(2009, 3, 13, 10, 0), plain, action="Профіль")

    res = await client.get(EXPORT, params=PERIOD, headers=auth_cookie(boss))

    assert res.status_code == 200, res.text
    assert sheet(res.content)["A2"].value == (
        "Записів: 3. Контакти та причини приховування у файлі приховано."
    )
    lines = sheet_lines(res.content)
    assert [row[3] for row in lines] == [
        plain,
        f"Змінив(ла) власні контакти (№1): телефон: {CONTACTS_HIDDEN}",
        "Змінено профіль 'Тест Журналу': посаду з 'Пакувальник' на 'Збиральник', "
        f"телефон: {CONTACTS_HIDDEN}, пошту: {CONTACTS_HIDDEN}, "
        f"причина стелсу: {REASON_HIDDEN}, термін стелсу: до 2009-04-01",
    ]
    cells = [str(cell) for row in lines for cell in row]
    for value in ("380501112233", "380667778899", "test@example.com", "лікарняний"):
        assert not any(value in cell for cell in cells), value


async def test_the_screen_keeps_the_contacts_the_file_hides(client, db, make_worker, auth_cookie):
    boss = await make_worker("super_admin")
    await line(db, kyiv(2009, 3, 12, 10, 0), OWN, action="Профіль")

    res = await client.get(ROUTE, params=PERIOD, headers=auth_cookie(boss))

    assert OWN in [row["desc"] for row in res.json()["data"]]


async def test_the_file_is_named_by_the_period(client, db, make_worker, auth_cookie):
    boss = await make_worker("super_admin")
    await four_lines(db)

    res = await client.get(EXPORT, params=PERIOD, headers=auth_cookie(boss))

    assert res.status_code == 200, res.text
    disposition = res.headers["content-disposition"]
    assert unquote(disposition.split("filename*=UTF-8''")[1]) == (
        "Журнал_дій_2009-03-10_2009-03-14.xlsx"
    )
    disposition.encode("latin-1")


async def test_a_description_that_looks_like_a_formula_stays_text(
    client, db, make_worker, auth_cookie
):
    boss = await make_worker("super_admin")
    await line(db, kyiv(2009, 3, 11, 8, 0), '=HYPERLINK("http://x","y")', admin="=1+2")

    res = await client.get(EXPORT, params=PERIOD, headers=auth_cookie(boss))

    assert res.status_code == 200, res.text
    with zipfile.ZipFile(io.BytesIO(res.content)) as zf:
        sheets = [name for name in zf.namelist() if name.startswith("xl/worksheets/sheet")]
        assert not any("<f>" in zf.read(name).decode("utf-8") for name in sheets)
    assert sheet_lines(res.content)[0][1:] == ("=1+2", "Явка", '=HYPERLINK("http://x","y")')


async def test_both_days_are_required_for_a_file(client, make_worker, auth_cookie):
    boss = await make_worker("super_admin")

    res = await client.get(EXPORT, params={"date_from": "2009-03-10"}, headers=auth_cookie(boss))

    assert res.status_code == 422
    assert res.json()["detail"] == "Оберіть період: дату «від» і дату «до»."


async def test_past_the_row_cap_the_file_is_refused_and_nothing_is_written(
    client, db, make_worker, auth_cookie, monkeypatch
):
    monkeypatch.setattr(journal_export, "MAX_EXPORT_ROWS", 2)
    boss = await make_worker("super_admin")
    for minute in range(3):
        await line(db, kyiv(2009, 3, 11, 10, minute), f"Рядок {minute}")

    res = await client.get(EXPORT, params=PERIOD, headers=auth_cookie(boss))

    assert res.status_code == 413
    assert "Звузьте період" in res.json()["detail"]
    trail = await db.execute(
        select(AdminActionLog).where(
            AdminActionLog.action_type == JOURNAL_ACTION,
            AdminActionLog.admin_name == boss.full_name,
        )
    )
    assert trail.scalars().all() == []


async def test_every_download_is_a_line_in_the_journal(client, db, make_worker, auth_cookie):
    lead = await make_worker("shift_lead", full_name="Керівник Вивантаження")
    await four_lines(db)

    res = await client.get(EXPORT, params=PERIOD, headers=auth_cookie(lead))

    assert res.status_code == 200, res.text
    trail = (
        (
            await db.execute(
                select(AdminActionLog).where(
                    AdminActionLog.action_type == JOURNAL_ACTION,
                    AdminActionLog.admin_name == "Керівник Вивантаження",
                )
            )
        )
        .scalars()
        .all()
    )
    assert [row.description for row in trail] == [
        "Керівник Вивантаження вивантажив журнал дій за 10.03.2009-14.03.2009: 4 рядки"
    ]


# --- who may --------------------------------------------------------------------


async def test_the_journal_s_own_right_opens_both_and_nothing_less_does(
    client, db, make_worker, auth_cookie
):
    """VIEW_ACTION_LOGS: «Директор», «Програміст» and «Керівник зміни» hold it;
    «Бригадир» and the HR manager do not (`core/role_registry.py`)."""
    foreman = await make_worker("sub_admin")
    hr = await make_worker("hr")
    lead = await make_worker("shift_lead")
    await four_lines(db)

    for person in (foreman, hr):
        for url in (ROUTE, EXPORT):
            res = await client.get(url, params=PERIOD, headers=auth_cookie(person))
            assert res.status_code == 403, (person.system_role, url, res.text)
    for url in (ROUTE, EXPORT):
        res = await client.get(url, params=PERIOD, headers=auth_cookie(lead))
        assert res.status_code == 200, (url, res.text)


@pytest_asyncio.fixture
async def fresh_redis_connections():
    """The medicine `test_view_as.py` takes: the session and the mode live in
    Redis, and a pooled connection must not outlive this test's event loop."""
    from core.redis_client import redis_client

    await redis_client.connection_pool.disconnect()
    yield
    await redis_client.connection_pool.disconnect()


async def test_the_file_is_refused_under_view_as_and_the_screen_is_not(
    client, db, make_worker, device_cookie, fresh_redis_connections
):
    """A programmer wearing the shift lead's screen passes VIEW_ACTION_LOGS as
    the shift lead; the download's journal line would then name the shift lead."""
    actor = await make_worker("programmer", full_name="Петренко Петро")
    lead = await make_worker("shift_lead", full_name="Керівник Чужий")
    await four_lines(db)
    headers = await device_cookie(actor)
    entered = await client.post(f"/api/v1/admin/view-as/{lead.id}", headers=headers)
    assert entered.status_code == 200, entered.text
    worn = {"Cookie": f"{headers['Cookie']}; view_as={entered.cookies.get('view_as')}"}

    refused = await client.get(EXPORT, params=PERIOD, headers=worn)
    read = await client.get(ROUTE, params=PERIOD, headers=worn)

    assert refused.status_code == 403
    assert refused.json()["detail"] == JOURNAL_VIEW_AS_REFUSAL
    assert read.status_code == 200, read.text
    trail = await db.execute(
        select(AdminActionLog).where(
            AdminActionLog.action_type == JOURNAL_ACTION,
            AdminActionLog.admin_name.in_(["Петренко Петро", "Керівник Чужий"]),
        )
    )
    assert trail.scalars().all() == []
