"""«Явка» by «Оформлення» — one kind or several, a day or a period («Ж-9»).

P-138 D4 as amended by P-138a. A list by kind is only worth anything while
it IS the plain «Явка» cut by the kind that held on the row's own day: the four
lists never share a person and add up to the plain sheet, a combined list is
the single lists merged in the house order, and a person who changed later is
filed in the old list with the change named in «Примітка». The office column
rides on `EXPORT_SALARY`; the plain downloads and the 17:40 file never carry it.

Every date here is in 2018: no shift on the dev database lives there, so a
read finds the rows this test planted and nothing else.
"""

import copy
import inspect
import io
import json
import zipfile
from datetime import date, timedelta
from pathlib import Path
from urllib.parse import unquote

import openpyxl
import pytest
import pytest_asyncio
from sqlalchemy import delete, select

from api.routers.director import (
    EMPLOYMENT_DAY_VIEW_AS_REFUSAL,
    EMPLOYMENT_PERIOD_VIEW_AS_REFUSAL,
    PERIOD_TOO_LONG,
)
from core.timeutils import now_kyiv
from database.models import AdminActionLog, Attendance, Shift, Worker
from services import employment_exports, employment_history
from services.admin_reports import get_attendance_rows
from services.employment_exports import NO_EMPLOYMENT, UNKNOWN_EMPLOYMENT, title_part
from services.excel_service import ROW_WORKER_ID, generate_shift_report_buffer
from services.spec_order import spec_priority_map

pytestmark = pytest.mark.db

DAY_URL = "/api/v1/director/export/attendance-by-employment"
PERIOD_URL = "/api/v1/director/export/day-book-by-employment"
PLAIN_URL = "/api/v1/director/export/attendance"
PLAIN_COLUMNS = ["Працівник", "Спеціалізація", "Явка", "Відпрацьовані години", "Коментарі"]


async def handed_in(db, foreman, day, marks, status="closed") -> Shift:
    """One foreman's statement for `day`: (person, present) pairs."""
    shift = Shift(foreman_id=foreman.id, date=day, status=status, submitted_at=now_kyiv())
    db.add(shift)
    await db.flush()
    for person, present in marks:
        db.add(
            Attendance(
                shift_id=shift.id,
                worker_id=person.id,
                is_present=present,
                hours=9 if present else 0,
                minutes=0,
                absence_reason=None if present else "vacation",
            )
        )
    await db.flush()
    return shift


async def filed_as(db, person, *changes) -> None:
    """The dated rows, oldest first, and the card set to the newest."""
    for kind, since in changes:
        await employment_history.record(db, person, kind, since, None)
    person.employment_kind, person.employment_kind_since = changes[-1]
    await db.flush()


def file_name(res) -> str:
    return unquote(res.headers["content-disposition"].split("filename*=UTF-8''")[1])


class Sheet:
    """The «Явка» sheet: title, headers, the rows under them, the lines after."""

    def __init__(self, content: bytes):
        ws = openpyxl.load_workbook(io.BytesIO(content), data_only=True)["Явка"]
        self.title = ws["A1"].value
        self.headers = [value for value in next(ws.iter_rows(min_row=2, values_only=True)) if value]
        self.rows: list[tuple] = []
        self.lines: dict[str, str] = {}
        rows = ws.iter_rows(min_row=3, max_col=len(self.headers), values_only=True)
        for row in rows:
            if row[0] is None:
                break
            self.rows.append(tuple("" if value is None else value for value in row))
        for row in rows:
            if row[0] is not None and row[1] is not None:
                self.lines[str(row[0])] = str(row[1])

    def column(self, name: str) -> list:
        index = self.headers.index(name)
        return [row[index] for row in self.rows]

    def plain(self) -> list[tuple]:
        return [row[: len(PLAIN_COLUMNS)] for row in self.rows]


async def day(client, headers, when: date, *kinds, mode="final"):
    params: list[tuple[str, str]] = [("date", str(when)), ("mode", mode)]
    params += [("employment", kind) for kind in kinds]
    return await client.get(DAY_URL, params=params, headers=headers)


async def period(client, headers, start: date, end: date, *kinds):
    params: list[tuple[str, str]] = [("start_date", str(start)), ("end_date", str(end))]
    params += [("employment", kind) for kind in kinds]
    return await client.get(PERIOD_URL, params=params, headers=headers)


async def journal_lines(db) -> list[AdminActionLog]:
    found = await db.execute(
        select(AdminActionLog)
        .where(AdminActionLog.description.like("%за оформленням%"))
        .order_by(AdminActionLog.id)
    )
    return list(found.scalars().all())


async def floor(db, make_worker, when: date) -> dict[str, Worker]:
    """Five people on one day: one of each kind, one with no kind, one away."""
    foreman = await make_worker("sub_admin")
    people = {
        "official": await make_worker(
            "worker", full_name="Бондар Олена", specialization="solderer"
        ),
        "unofficial": await make_worker(
            "worker", full_name="Антоненко Ігор", specialization="solderer"
        ),
        "trainee": await make_worker("worker", full_name="Гнатюк Марта", specialization="welder"),
        "none": await make_worker("worker", full_name="Дорошенко Яна", specialization="welder"),
        "away": await make_worker("worker", full_name="Євтух Роман", specialization="solderer"),
    }
    await filed_as(db, people["official"], ("official", date(2018, 1, 2)))
    await filed_as(db, people["unofficial"], ("unofficial", date(2018, 1, 2)))
    await filed_as(db, people["trainee"], ("trainee", date(2018, 1, 2)))
    await filed_as(db, people["away"], ("official", date(2018, 1, 2)))
    await handed_in(
        db,
        foreman,
        when,
        [(people[key], key != "away") for key in ("official", "unofficial", "trainee", "none")]
        + [(people["away"], False)],
    )
    return people


# --- who may ------------------------------------------------------------------


async def test_a_foreman_is_refused_and_hr_and_the_director_get_it(
    client, db, make_worker, auth_cookie
):
    """A foreman keeps the plain «Явка»; the office column is `EXPORT_SALARY`'s."""
    when = date(2018, 2, 5)
    await floor(db, make_worker, when)
    foreman = await make_worker("sub_admin")
    hr = await make_worker("hr")
    boss = await make_worker("super_admin")

    assert (await day(client, auth_cookie(foreman), when, "official")).status_code == 403
    assert (await period(client, auth_cookie(foreman), when, when, "official")).status_code == 403
    assert (
        await client.get(PLAIN_URL, params={"date": str(when)}, headers=auth_cookie(foreman))
    ).status_code == 200
    for person in (hr, boss):
        assert (await day(client, auth_cookie(person), when, "official")).status_code == 200
        assert (
            await period(client, auth_cookie(person), when, when, "official")
        ).status_code == 200


@pytest_asyncio.fixture
async def fresh_redis_connections():
    """The session and the view-as mode live in Redis; a pooled connection must
    not outlive this test's event loop (`test_view_as.py`)."""
    from core.redis_client import redis_client

    await redis_client.connection_pool.disconnect()
    yield
    await redis_client.connection_pool.disconnect()


async def test_both_are_refused_under_view_as_and_leave_no_line(
    client, db, make_worker, device_cookie, fresh_redis_connections
):
    """A programmer wearing HR's screen passes `EXPORT_SALARY` as HR, and the
    journal line would then name HR."""
    when = date(2018, 2, 6)
    await floor(db, make_worker, when)
    actor = await make_worker("programmer", full_name="Петренко Петро")
    hr = await make_worker("hr", full_name="Кадри Чужі")
    headers = await device_cookie(actor)
    entered = await client.post(f"/api/v1/admin/view-as/{hr.id}", headers=headers)
    assert entered.status_code == 200, entered.text
    worn = {"Cookie": f"{headers['Cookie']}; view_as={entered.cookies.get('view_as')}"}

    one_day = await day(client, worn, when, "official")
    many = await period(client, worn, when, when, "official")

    assert one_day.status_code == 403
    assert one_day.json()["detail"] == EMPLOYMENT_DAY_VIEW_AS_REFUSAL
    assert many.status_code == 403
    assert many.json()["detail"] == EMPLOYMENT_PERIOD_VIEW_AS_REFUSAL
    assert await journal_lines(db) == []


# --- the lists ----------------------------------------------------------------


async def test_the_four_lists_are_disjoint_and_add_up_to_the_plain_sheet(
    client, db, make_worker, auth_cookie
):
    when = date(2018, 2, 7)
    await floor(db, make_worker, when)
    hr = auth_cookie(await make_worker("hr"))
    plain = await client.get(PLAIN_URL, params={"date": str(when)}, headers=hr)
    assert plain.status_code == 200, plain.text
    expected = Sheet(plain.content).plain()

    lists = {}
    for kind in employment_exports.ORDER:
        res = await day(client, hr, when, kind)
        assert res.status_code == 200, (kind, res.text)
        lists[kind] = Sheet(res.content).plain()

    names = [row[0] for rows in lists.values() for row in rows]
    assert len(names) == len(set(names)) == len(expected) == 5
    assert sorted(row for rows in lists.values() for row in rows) == sorted(expected)
    assert [row[0] for row in lists["official"]] == ["Бондар Олена", "Євтух Роман"]
    assert [row[0] for row in lists["none"]] == ["Дорошенко Яна"]


async def test_a_later_change_files_the_person_in_the_old_list_with_the_note(
    client, db, make_worker, auth_cookie
):
    """The case of 02.11.2026: the card says «Офіційно» today, the day said not."""
    when = date(2018, 3, 2)
    foreman = await make_worker("sub_admin")
    person = await make_worker("worker", full_name="Кравець Ніна", specialization="solderer")
    steady = await make_worker("worker", full_name="Лисенко Ганна", specialization="solderer")
    await filed_as(db, person, ("unofficial", date(2018, 1, 1)), ("official", date(2018, 3, 14)))
    await filed_as(db, steady, ("unofficial", date(2018, 1, 1)))
    await handed_in(db, foreman, when, [(person, True), (steady, True)])
    hr = auth_cookie(await make_worker("hr"))

    unofficial = await day(client, hr, when, "unofficial")
    official = await day(client, hr, when, "official")

    assert unofficial.status_code == 200, unofficial.text
    sheet = Sheet(unofficial.content)
    assert sheet.headers == [*PLAIN_COLUMNS, "Примітка"]
    assert sheet.column("Працівник") == ["Кравець Ніна", "Лисенко Ганна"]
    assert sheet.column("Примітка") == ["з 14.03.2018 — Офіційно", ""]
    assert official.status_code == 404


async def test_no_note_means_no_note_column(client, db, make_worker, auth_cookie):
    when = date(2018, 3, 5)
    await floor(db, make_worker, when)
    hr = auth_cookie(await make_worker("hr"))

    res = await day(client, hr, when, "trainee")

    assert res.status_code == 200, res.text
    sheet = Sheet(res.content)
    assert sheet.headers == PLAIN_COLUMNS
    assert sheet.title == "ЯВКА ЗА 05.03.2018 · СТАЖЕРИ"
    assert file_name(res) == "Явка_2018-03-05_стажери.xlsx"
    assert sheet.lines["Разом присутні"] == "1 чол."
    assert sheet.lines["Усього у списку"] == "1 чол."
    # One list says nothing about the others.
    assert "Офіційні" not in sheet.lines and "Стажери" not in sheet.lines


async def test_nobody_of_the_kinds_is_a_404_sentence_and_no_line(
    client, db, make_worker, auth_cookie
):
    when = date(2018, 3, 6)
    foreman = await make_worker("sub_admin")
    person = await make_worker("worker", full_name="Мельник Іра")
    await filed_as(db, person, ("unofficial", date(2018, 1, 1)))
    await handed_in(db, foreman, when, [(person, True)])
    hr = auth_cookie(await make_worker("hr"))

    one = await day(client, hr, when, "official")
    two = await day(client, hr, when, "trainee", "official")
    many = await period(client, hr, when, when, "official", "trainee")

    assert one.status_code == 404
    assert one.json()["detail"] == (
        "За 06.03.2018 у явці немає людей з оформленням «Офіційно» — "
        "оберіть інше оформлення або дату"
    )
    assert two.status_code == 404
    assert two.json()["detail"] == (
        "За 06.03.2018 у явці немає людей з оформленням «Офіційно» чи «Стажер» — "
        "оберіть інше оформлення або дату"
    )
    assert many.status_code == 404
    assert many.json()["detail"].startswith("З 06.03.2018 по 06.03.2018 у явці немає людей")
    assert await journal_lines(db) == []


async def test_the_four_period_lists_add_up_to_the_plain_day_book(
    client, db, make_worker, auth_cookie
):
    """The period's lists are the plain «Явка і виробіток» cut by each day's kind:
    disjoint, and together every (day, person) row of the book, a change inside
    the period included."""
    first, second = date(2018, 6, 11), date(2018, 6, 12)
    people = await floor(db, make_worker, first)
    await employment_history.record(db, people["trainee"], "official", second, None)
    foreman = await make_worker("sub_admin")
    await handed_in(db, foreman, second, [(person, True) for person in people.values()])
    boss = auth_cookie(await make_worker("super_admin"))
    plain = await client.get(
        "/api/v1/director/export/day-book",
        params={"start_date": str(first), "end_date": str(second)},
        headers=boss,
    )
    assert plain.status_code == 200, plain.text
    expected = [row[:6] for row in Sheet(plain.content).rows]

    lists = {}
    for kind in employment_exports.ORDER:
        res = await period(client, boss, first, second, kind)
        assert res.status_code == 200, (kind, res.text)
        lists[kind] = [row[:6] for row in Sheet(res.content).rows]

    every = [row for rows in lists.values() for row in rows]
    assert len(every) == len(set(every)) == len(expected) == 10
    assert sorted(every) == sorted(expected)
    marta = {
        (row[0].date(), kind)
        for kind, rows in lists.items()
        for row in rows
        if row[1] == "Гнатюк Марта"
    }
    assert marta == {(first, "trainee"), (second, "official")}


async def test_the_period_file_has_no_count_line_per_kind(client, db, make_worker, auth_cookie):
    """P-154 B5: a day's combined file closes with a count per ticked kind, the
    period's never does -- a person is a row per day there, so a line per kind
    over a period would add up person-days and read as people."""
    first, second = date(2018, 6, 18), date(2018, 6, 19)
    people = await floor(db, make_worker, first)
    await employment_history.record(db, people["trainee"], "official", second, None)
    foreman = await make_worker("sub_admin")
    await handed_in(db, foreman, second, [(person, True) for person in people.values()])
    boss = auth_cookie(await make_worker("super_admin"))

    res = await period(client, boss, first, second, *employment_exports.ORDER)

    assert res.status_code == 200, res.text
    sheet = Sheet(res.content)
    assert sheet.rows
    labels = {words[3] for words in employment_exports._WORDS.values()}
    assert not labels & set(sheet.lines)


async def test_a_reversed_or_too_long_period_is_refused_and_leaves_no_line(
    client, db, make_worker, auth_cookie
):
    hr = auth_cookie(await make_worker("hr"))
    start = date(2018, 1, 1)

    reversed_ = await period(client, hr, date(2018, 1, 5), start, "official")
    too_long = await period(client, hr, start, start + timedelta(days=92), "official")
    longest = await period(client, hr, start, start + timedelta(days=91), "official")

    assert reversed_.status_code == 422
    assert reversed_.json()["detail"] == "Початкова дата пізніша за кінцеву"
    assert too_long.status_code == 413
    assert too_long.json()["detail"] == PERIOD_TOO_LONG
    # 92 days is the cap, not past it: nobody of the kind there, so the sentence.
    assert longest.status_code == 404
    assert await journal_lines(db) == []


async def test_hidden_archived_several_foremen_and_the_management_shift(
    client, db, make_worker, auth_cookie
):
    """The lists are cut from the merged day, whatever made it: two foremen
    marking one person, the management shift's row, a hidden person and an
    archived one stand in the lists exactly as they stand in the plain sheet."""
    when = date(2018, 6, 18)
    first, second = await make_worker("sub_admin"), await make_worker("sub_admin")
    boss = await make_worker("super_admin")
    shared = await make_worker("worker", full_name="Гончар Василь", specialization="solderer")
    hidden = await make_worker(
        "worker", full_name="Ткачук Лілія", specialization="welder", is_hidden=True
    )
    archived = await make_worker("worker", full_name="Савчук Олег", specialization="solderer")
    archived.archived_at = now_kyiv()
    overridden = await make_worker("worker", full_name="Руденко Інна", specialization="welder")
    await filed_as(db, shared, ("official", date(2018, 1, 1)))
    await filed_as(db, hidden, ("trainee", date(2018, 1, 1)))
    await filed_as(db, archived, ("unofficial", date(2018, 1, 1)))
    await filed_as(db, overridden, ("unofficial", date(2018, 1, 1)))
    await handed_in(db, first, when, [(shared, True), (hidden, True)])
    await handed_in(db, second, when, [(shared, True), (archived, True)])
    management = Shift(foreman_id=None, date=when, status="closed", is_management=True)
    db.add(management)
    await db.flush()
    db.add(
        Attendance(
            shift_id=management.id,
            worker_id=overridden.id,
            is_present=True,
            hours=9,
            minutes=0,
            edited_by_id=boss.id,
        )
    )
    await db.flush()
    hr = auth_cookie(await make_worker("hr"))
    plain = Sheet(
        (await client.get(PLAIN_URL, params={"date": str(when)}, headers=hr)).content
    ).plain()

    lists = {}
    for kind in employment_exports.ORDER:
        res = await day(client, hr, when, kind)
        lists[kind] = Sheet(res.content).plain() if res.status_code == 200 else []

    every = [row for rows in lists.values() for row in rows]
    assert sorted(every) == sorted(plain)
    assert len(every) == len({row[0] for row in every})
    filed = {row[0]: kind for kind, rows in lists.items() for row in rows}
    in_plain = {row[0] for row in plain}
    assert filed.get("Гончар Василь") == "official"
    assert filed.get("Руденко Інна") == "unofficial"
    for name, kind in (("Ткачук Лілія", "trainee"), ("Савчук Олег", "unofficial")):
        assert (name in in_plain) == (filed.get(name) == kind)


async def test_a_period_with_a_change_inside_it_files_each_day_by_its_own_kind(
    client, db, make_worker, auth_cookie
):
    """P-138a: a person who moves between two ticked kinds stays on every day
    and carries the day's kind."""
    foreman = await make_worker("sub_admin")
    person = await make_worker("worker", full_name="Олійник Тарас", specialization="solderer")
    await filed_as(db, person, ("trainee", date(2018, 1, 1)), ("official", date(2018, 5, 9)))
    before, after = date(2018, 5, 8), date(2018, 5, 10)
    await handed_in(db, foreman, before, [(person, True)])
    await handed_in(db, foreman, after, [(person, True)])
    hr = auth_cookie(await make_worker("hr"))

    trainee = await period(client, hr, before, after, "trainee")
    official = await period(client, hr, before, after, "official")
    both = await period(client, hr, before, after, "official", "trainee")

    assert trainee.status_code == 200, trainee.text
    sheet = Sheet(trainee.content)
    assert sheet.headers == ["Дата", *PLAIN_COLUMNS, "Примітка"]
    assert [(row[0].date(), row[1], row[-1]) for row in sheet.rows] == [
        (before, "Олійник Тарас", "з 09.05.2018 — Офіційно")
    ]
    assert Sheet(official.content).headers == ["Дата", *PLAIN_COLUMNS]
    assert [row[0].date() for row in Sheet(official.content).rows] == [after]
    combined = Sheet(both.content)
    assert file_name(both) == "Явка_2018-05-08_2018-05-10_офіційні_стажери.xlsx"
    assert combined.title == "ЯВКА З 08.05.2018 ПО 10.05.2018 · ОФІЦІЙНІ І СТАЖЕРИ"
    assert combined.headers == ["Дата", *PLAIN_COLUMNS, "Оформлення", "Примітка"]
    assert [(row[0].date(), row[1], row[6], row[7]) for row in combined.rows] == [
        (before, "Олійник Тарас", "Стажер", "з 09.05.2018 — Офіційно"),
        (after, "Олійник Тарас", "Офіційно", ""),
    ]
    lines = [line.description for line in await journal_lines(db)]
    assert "Явка з 08.05.2018 по 10.05.2018 за оформленням: офіційні, стажери" in lines


async def test_preview_folds_in_drafts_and_says_so(client, db, make_worker, auth_cookie):
    when = date(2018, 3, 7)
    foreman = await make_worker("sub_admin")
    person = await make_worker("worker", full_name="Петрук Ліна")
    await filed_as(db, person, ("official", date(2018, 1, 1)))
    await handed_in(db, foreman, when, [(person, True)], status="draft")
    hr_person = await make_worker("hr", full_name="Кадри Перегляд")
    hr = auth_cookie(hr_person)

    final = await day(client, hr, when, "official")
    preview = await day(client, hr, when, "official", mode="preview")

    assert final.status_code == 404
    assert preview.status_code == 200, preview.text
    assert file_name(preview) == "Явка_проміжна_2018-03-07_офіційні.xlsx"
    assert Sheet(preview.content).column("Працівник") == ["Петрук Ліна"]
    [line] = await journal_lines(db)
    assert line.description == "Явка за 07.03.2018 (проміжна) за оформленням: офіційні"
    assert (line.action_type, line.admin_name) == ("Вивантаження", "Кадри Перегляд")


async def test_a_deleted_worker_is_in_not_specified(client, db, make_worker, auth_cookie):
    """Invariant 3: the card and its dated rows are gone, the day is not."""
    when = date(2018, 3, 8)
    foreman = await make_worker("sub_admin")
    person = await make_worker("worker", full_name="Пішла Назавжди")
    await filed_as(db, person, ("official", date(2018, 1, 1)))
    await handed_in(db, foreman, when, [(person, True)])
    await db.execute(delete(Worker).where(Worker.id == person.id))
    db.expunge(person)
    hr = auth_cookie(await make_worker("hr"))

    none = await day(client, hr, when, "none")
    official = await day(client, hr, when, "official")

    assert none.status_code == 200, none.text
    assert Sheet(none.content).column("Працівник") == ["Видалений працівник"]
    assert file_name(none) == "Явка_2018-03-08_без_оформлення.xlsx"
    assert official.status_code == 404


# --- several kinds (P-138a) ---------------------------------------------------


async def test_two_kinds_are_the_two_lists_merged_in_the_house_order(
    client, db, make_worker, auth_cookie
):
    when = date(2018, 4, 2)
    people = await floor(db, make_worker, when)
    await employment_history.record(db, people["trainee"], "official", date(2018, 4, 20), None)
    hr = auth_cookie(await make_worker("hr"))
    plain = Sheet(
        (await client.get(PLAIN_URL, params={"date": str(when)}, headers=hr)).content
    ).plain()

    official = Sheet((await day(client, hr, when, "official")).content).plain()
    trainee = Sheet((await day(client, hr, when, "trainee")).content).plain()
    res = await day(client, hr, when, "official", "trainee")

    assert res.status_code == 200, res.text
    combined = Sheet(res.content)
    assert combined.headers == [*PLAIN_COLUMNS, "Оформлення", "Примітка"]
    assert combined.plain() == [row for row in plain if row in official + trainee]
    assert len(combined.rows) == len(official) + len(trainee) == 3
    by_name = {row[0]: (row[5], row[6]) for row in combined.rows}
    assert by_name == {
        "Бондар Олена": ("Офіційно", ""),
        "Євтух Роман": ("Офіційно", ""),
        "Гнатюк Марта": ("Стажер", "з 20.04.2018 — Офіційно"),
    }
    assert combined.title == "ЯВКА ЗА 02.04.2018 · ОФІЦІЙНІ І СТАЖЕРИ"
    assert combined.lines["Разом присутні"] == "2 чол."
    assert combined.lines["Відсутні"] == "1 чол."
    assert combined.lines["Усього у списку"] == "3 чол."
    assert combined.lines["Офіційні"] == "2 чол."
    assert combined.lines["Стажери"] == "1 чол."
    assert "Неофіційні" not in combined.lines


async def test_all_four_are_the_plain_sheet_and_the_column(client, db, make_worker, auth_cookie):
    when = date(2018, 4, 3)
    await floor(db, make_worker, when)
    hr = auth_cookie(await make_worker("hr"))
    plain = Sheet((await client.get(PLAIN_URL, params={"date": str(when)}, headers=hr)).content)

    res = await day(client, hr, when, "none", "trainee", "unofficial", "official")

    assert res.status_code == 200, res.text
    every = Sheet(res.content)
    assert file_name(res) == "Явка_2018-04-03_за_оформленням.xlsx"
    assert every.title == "ЯВКА ЗА 03.04.2018 · ЗА ОФОРМЛЕННЯМ"
    assert every.headers == [*plain.headers, "Оформлення"]
    assert every.plain() == plain.plain()
    assert every.column("Оформлення") == [
        {"Бондар Олена": "Офіційно", "Антоненко Ігор": "Неофіційно", "Гнатюк Марта": "Стажер"}.get(
            name, "Не вказано" if name == "Дорошенко Яна" else "Офіційно"
        )
        for name in every.column("Працівник")
    ]


async def test_one_kind_has_no_kind_column_and_repeats_collapse(
    client, db, make_worker, auth_cookie
):
    when = date(2018, 4, 4)
    await floor(db, make_worker, when)
    hr = auth_cookie(await make_worker("hr"))

    once = await day(client, hr, when, "official")
    twice = await day(client, hr, when, "official", "official")

    assert twice.status_code == 200, twice.text
    assert Sheet(once.content).headers == Sheet(twice.content).headers == PLAIN_COLUMNS
    assert Sheet(once.content).rows == Sheet(twice.content).rows
    assert file_name(once) == file_name(twice) == "Явка_2018-04-04_офіційні.xlsx"


async def test_the_order_of_the_parameters_changes_nothing(client, db, make_worker, auth_cookie):
    when = date(2018, 4, 5)
    await floor(db, make_worker, when)
    hr = auth_cookie(await make_worker("hr"))

    one_way = await day(client, hr, when, "trainee", "official")
    other_way = await day(client, hr, when, "official", "trainee")

    assert file_name(one_way) == file_name(other_way) == "Явка_2018-04-05_офіційні_стажери.xlsx"
    assert Sheet(one_way.content).rows == Sheet(other_way.content).rows
    assert Sheet(one_way.content).title == Sheet(other_way.content).title


def test_three_kinds_are_titled_with_a_comma_and_one_and():
    assert title_part(("official", "unofficial", "trainee")) == "ОФІЦІЙНІ, НЕОФІЦІЙНІ І СТАЖЕРИ"
    assert employment_exports.chosen(["none", "official", "trainee", "official"]) == (
        "official",
        "trainee",
        "none",
    )


async def test_an_unknown_or_missing_kind_is_a_422(client, db, make_worker, auth_cookie):
    when = date(2018, 4, 6)
    await floor(db, make_worker, when)
    hr = auth_cookie(await make_worker("hr"))

    unknown = await day(client, hr, when, "official", "freelance")
    missing = await day(client, hr, when)
    period_unknown = await period(client, hr, when, when, "staff")

    assert unknown.status_code == 422
    assert (
        unknown.json()["detail"] == UNKNOWN_EMPLOYMENT == "Невідоме оформлення — оберіть зі списку"
    )
    assert missing.status_code == 422
    assert missing.json()["detail"] == NO_EMPLOYMENT
    assert period_unknown.status_code == 422
    assert period_unknown.json()["detail"] == UNKNOWN_EMPLOYMENT
    assert await journal_lines(db) == []


async def test_the_journal_names_the_kinds(client, db, make_worker, auth_cookie):
    when = date(2018, 4, 9)
    await floor(db, make_worker, when)
    hr_person = await make_worker("hr", full_name="Кадри Журнал")

    res = await day(client, auth_cookie(hr_person), when, "trainee", "official")

    assert res.status_code == 200, res.text
    [line] = await journal_lines(db)
    assert line.description == "Явка за 09.04.2018 за оформленням: офіційні, стажери"
    assert (line.action_type, line.admin_name) == ("Вивантаження", "Кадри Журнал")


# --- the files that must not change -------------------------------------------


def members(content: bytes) -> dict[str, bytes]:
    """The workbook's parts, less the two that carry the clock."""
    with zipfile.ZipFile(io.BytesIO(content)) as archive:
        return {
            name: archive.read(name)
            for name in archive.namelist()
            if not name.startswith("docProps/")
        }


# Fixed inputs for the pin below, in the shapes the two callers hand the
# builder: `get_attendance_rows` for the plain download, `_attendance_rows` and
# `consolidate_shift_logs` for the 17:40 file. Fictional people.
PIN_PRIORITY = {"Бригадир": 4, "Паяльщик": 8, "Зварник": 9}
PIN_PLAIN_ROWS = [
    {
        ROW_WORKER_ID: 31,
        "Працівник": "Шевчук Дарина",
        "Спеціалізація": "Зварник",
        "Явка": "Відпустка",
        "Відпрацьовані години": "-",
        "Коментарі": "Бригадир Коваль: відпустка за графіком",
    },
    {
        ROW_WORKER_ID: 12,
        "Працівник": "Бондар Олена",
        "Спеціалізація": "Паяльщик",
        "Явка": "Так",
        "Відпрацьовані години": "9 год",
        "Коментарі": "",
    },
    {
        ROW_WORKER_ID: 0,
        "Працівник": "Видалений працівник",
        "Спеціалізація": "",
        "Явка": "Так",
        "Відпрацьовані години": "7 год 30 хв",
        "Коментарі": "",
    },
    {
        ROW_WORKER_ID: 7,
        "Працівник": "Іваненко Петро",
        "Спеціалізація": "Паяльщик",
        "Явка": "Прогул",
        "Відпрацьовані години": "-",
        "Коментарі": "",
    },
    {
        ROW_WORKER_ID: 4,
        "Працівник": "Коваль Андрій",
        "Спеціалізація": "Бригадир",
        "Явка": "Так",
        "Відпрацьовані години": "13 год",
        "Коментарі": "Бригадир Коваль: затримався на приймання",
    },
]
PIN_1740_ROWS = [
    {
        ("Відпрацьований час" if key == "Відпрацьовані години" else key): value
        for key, value in row.items()
    }
    for row in PIN_PLAIN_ROWS
]
PIN_1740_LOGS = [
    {
        "Працівник": "Бондар Олена",
        "Виріб (Батарея)": "PRO-6S3P",
        "Тип роботи": "Пайка",
        "Придатних (шт)": 40,
        "Брак (шт)": 2,
        "% браку": "4.8%",
        "Причина браку": "холодна пайка (2)",
        "Етап виявлення": "контроль (2)",
    },
    {
        "Працівник": "Коваль Андрій",
        "Виріб (Батарея)": "PRO-6S3P",
        "Тип роботи": "Збірка",
        "Придатних (шт)": 12,
        "Брак (шт)": 0,
        "% браку": "0%",
        "Причина браку": "",
        "Етап виявлення": "",
    },
]
PIN_DAY = date(2026, 11, 2)
# Built once by the builder of 47951b39 (before «Ж-9») from the inputs above.
PIN_FILE = Path(__file__).parent / "fixtures" / "shift_report_pre_zh9.json"


def pin_inputs(name: str) -> tuple:
    """(att_data, log_data, target_date, role_priority, revision) of one pinned file."""
    if name == "plain":
        return copy.deepcopy(PIN_PLAIN_ROWS), [], PIN_DAY, dict(PIN_PRIORITY), 1
    return (
        copy.deepcopy(PIN_1740_ROWS),
        copy.deepcopy(PIN_1740_LOGS),
        PIN_DAY,
        dict(PIN_PRIORITY),
        2,
    )


def fingerprint(content: bytes) -> dict:
    """What a person sees of the workbook: sheets, every cell, widths, merges."""
    book = openpyxl.load_workbook(io.BytesIO(content))
    sheets = {}
    for ws in book.worksheets:
        sheets[ws.title] = {
            "cells": [
                [value.isoformat() if hasattr(value, "isoformat") else value for value in row]
                for row in ws.iter_rows(values_only=True)
            ],
            "widths": {
                f"{dim.min}-{dim.max}": dim.width
                for _, dim in sorted(ws.column_dimensions.items())
                if dim.width
            },
            "merged": sorted(str(cells) for cells in ws.merged_cells.ranges),
        }
    return {"order": book.sheetnames, "sheets": sheets}


@pytest.mark.parametrize("name", ["plain", "1740"])
def test_the_plain_and_the_1740_files_are_the_files_before_zh9(name):
    """The pin against the builder of 47951b39: the same sheets, headers, cells,
    column widths and summary lines from the same inputs. A change to either
    file shows here, whoever makes it."""
    frozen = json.loads(PIN_FILE.read_text(encoding="utf-8"))[name]

    built = generate_shift_report_buffer(*pin_inputs(name))

    assert fingerprint(built.getvalue()) == frozen


async def test_the_plain_download_is_the_builder_without_the_two_keywords(
    client, db, make_worker, auth_cookie
):
    """The plain «Явка» route calls `generate_shift_report_buffer` as before
    «Ж-9» (the call the pin above holds): every part of the file equal, and not
    a word of the office column in it."""
    when = date(2018, 4, 10)
    people = await floor(db, make_worker, when)
    await employment_history.record(db, people["trainee"], "official", date(2018, 4, 20), None)
    hr = auth_cookie(await make_worker("hr"))

    res = await client.get(PLAIN_URL, params={"date": str(when)}, headers=hr)

    assert res.status_code == 200, res.text
    rows = await get_attendance_rows(db, when)
    direct = generate_shift_report_buffer(rows, [], when, await spec_priority_map(db))
    assert members(res.content) == members(direct.getvalue())
    strings = b"".join(members(res.content).values()).decode("utf-8", "replace")
    for word in ("Оформлення", "Примітка", "Разом присутні", "Усього у списку", " · "):
        assert word not in strings


def test_the_1740_file_and_the_plain_downloads_never_pass_the_keywords():
    from api.routers import admin, director
    from services import export_job

    for source in (
        inspect.getsource(export_job),
        inspect.getsource(admin.export_daily_shift),
        inspect.getsource(director.export_attendance_only),
    ):
        assert "title_suffix" not in source
        assert "list_totals" not in source
