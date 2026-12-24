"""What a reader below the stealth gate still learns of a hidden person («Ж-15c», 24.12.2026).

Three doors stood open after «Ж-15»: the plant's action journal named hidden
people on the screen, in the count and in the workbook; the roster sent their
rows and left the hiding to the browser; the pay answers named a hidden person
who had voided a payout, set a rate or built a workbook.

The journal's lines here are in March 2009, as in `test_journal_period.py`:
nothing on a shared database lives there. The second half reads the source:
every `select` over the journal applies the one WHERE, or says why not.
"""

import ast
import io
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import openpyxl
import pytest
import pytest_asyncio
from sqlalchemy import delete, select

from core.permissions import Permission
from core.timeutils import KYIV_TZ, now_kyiv, today_kyiv
from database.models import (
    AdminActionLog,
    Attendance,
    DayExport,
    PaidDay,
    Payout,
    PremiumPayout,
    SalaryReportRun,
    Shift,
    Worker,
    WorkerPayRate,
    WorkerRequest,
)
from services import payments, premium
from services.director_journal import (
    count_in_period,
    get_action_logs,
    get_action_logs_for_period,
    line_key,
    rows_in_period,
)
from services.exported_day import DayExportedError, pass_exported_day

BACKEND = Path(__file__).resolve().parent.parent
MASKED = "приховано"
JOURNAL = "/api/v1/director/action-logs"
EXPORT = "/api/v1/director/action-logs/export.xlsx"
ROSTER = "/api/v1/admin/leaderboard"
FIRST, LAST = date(2009, 3, 10), date(2009, 3, 14)
PERIOD = {"date_from": FIRST.isoformat(), "date_to": LAST.isoformat()}

GHOST = "Прихований Тарас"
GHOST_BOSS = "Начальниця Тиха"
SEEN = "Видимий Петро"


@pytest.fixture
def auth_cookie(auth_cookie):
    """One cookie per person: a request expires every row the test holds."""
    minted: dict[int, dict] = {}

    def _cookie(worker):
        if id(worker) not in minted:
            minted[id(worker)] = auth_cookie(worker)
        return minted[id(worker)]

    return _cookie


@pytest_asyncio.fixture
async def cast(db, make_worker, auth_cookie):
    """The widest reader below the gate, one at it, and the people they read of."""
    rights = [
        Permission.VIEW_ACTION_LOGS.value,
        Permission.EXPORT_SALARY.value,
        Permission.MANAGE_PAY_RATES.value,
        Permission.DOWNLOAD_EXCEL.value,
    ]
    people = {
        "below": await make_worker("hr", full_name="Кадровик Ольга", granted_permissions=rights),
        "at_gate": await make_worker("shift_lead", full_name="Керівник Верхній"),
        "director": await make_worker("super_admin", full_name="Директор Відкритий"),
        "ghost": await make_worker("worker", full_name=GHOST, is_hidden=True),
        "ghost_boss": await make_worker("super_admin", full_name=GHOST_BOSS, is_hidden=True),
        "seen": await make_worker("worker", full_name=SEEN, specialization="welder"),
    }
    await db.commit()
    for person in people.values():
        await db.refresh(person)
        auth_cookie(person)
    return {**people, "ids": {name: person.id for name, person in people.items()}}


async def say(db, minute: int, words: str, *, by: str = "Тест Журналу", about: int | None = None):
    """One line of the journal, `minute` minutes into 12.03.2009."""
    db.add(
        AdminActionLog(
            admin_name=by,
            action_type="Профіль",
            description=words,
            subject_worker_id=about,
            timestamp=datetime(2009, 3, 12, 10, minute, tzinfo=KYIV_TZ),
        )
    )
    await db.flush()


async def shown(db, reader) -> list[str]:
    """What this reader reads of the period, the same by the screen, the count and the file."""
    page = await get_action_logs_for_period(db, FIRST, LAST, reader=reader)
    rows = await rows_in_period(db, FIRST, LAST, reader=reader)
    words = [row["desc"] for row in page["data"]]
    assert words == [row.description for row in rows]
    assert page["total"] == len(words) == await count_in_period(db, FIRST, LAST, reader=reader)
    return words


# ---------------------------------------------------------------------------
# G1, G2: the action journal
# ---------------------------------------------------------------------------


@pytest.mark.db
async def test_a_line_about_a_hidden_person_is_absent_below_the_gate(db, cast):
    """By the column, with no name in the words; a line about nobody stays."""
    await say(db, 1, "Змінив пароль на планшеті")
    await say(db, 2, "Скинув пароль (№0077)", about=cast["ghost"].id)
    await say(db, 3, f"Скинув пароль '{SEEN}'", about=cast["seen"].id)

    assert await shown(db, cast["below"]) == [
        f"Скинув пароль '{SEEN}'",
        "Змінив пароль на планшеті",
    ]
    assert len(await shown(db, cast["at_gate"])) == 3


@pytest.mark.db
async def test_an_old_line_that_names_one_is_absent_whatever_the_case(db, cast):
    """The lines from before the column have the words alone."""
    await say(db, 1, f"Оновлено фото працівника '{GHOST}'")
    await say(db, 2, f"Оновлено фото працівника '{GHOST.upper()}'")
    await say(db, 3, f"Стіл 7: «{SEEN}», звільнивши місце «{GHOST}»", about=cast["seen"].id)
    await say(db, 4, "Оновлено фото працівника 'Прихований Іван'")

    assert await shown(db, cast["below"]) == ["Оновлено фото працівника 'Прихований Іван'"]
    assert len(await shown(db, cast["at_gate"])) == 4


@pytest.mark.db
async def test_a_line_a_hidden_person_wrote_is_absent(db, cast):
    await say(db, 1, f"Змінив посаду '{SEEN}'", by=GHOST_BOSS, about=cast["seen"].id)
    await say(db, 2, "Змінив кількість етикеток", by=GHOST_BOSS)

    assert await shown(db, cast["below"]) == []
    assert len(await shown(db, cast["at_gate"])) == 2


@pytest.mark.db
async def test_the_reader_is_no_exception_on_either_side(db, cast):
    """Their own act on a hidden person would hand back the name the act answered with
    «приховано»; a hidden person's act on them is that person's line."""
    me = cast["below"]
    await say(db, 1, f"Оновлено фото працівника '{GHOST}'", by=me.full_name)
    await say(db, 2, f"Оновлено фото працівника '{SEEN}'", by=me.full_name)
    await say(db, 3, f"Змінив посаду '{me.full_name}'", by=GHOST_BOSS, about=me.id)

    assert await shown(db, me) == [f"Оновлено фото працівника '{SEEN}'"]


@pytest.mark.db
async def test_a_payroll_number_is_found_as_the_lines_write_it(db, cast, make_worker):
    """«(№12)» beside a name is a person; «№12» is a payout or a correction."""
    await make_worker("worker", full_name="Прихований Номер", unique_code="12", is_hidden=True)
    stay = [
        "Скасував виплату №12 на 800 ₴",
        "Сформовано корекцію №12",
        "Скинув пароль 'Інша Людина' (№112)",
        "Скинув пароль 'Інша Людина' (№121)",
    ]
    for minute, words in enumerate([*stay, "Скинув пароль 'Колишнє Прізвище' (№12)"]):
        await say(db, minute, words)

    assert sorted(await shown(db, cast["below"])) == sorted(stay)
    assert len(await shown(db, cast["at_gate"])) == 5


@pytest.mark.db
async def test_a_hidden_reader_is_not_hidden_from_themselves(db, cast, make_worker):
    """The mask never lists the reader: their acts, and the lines about them, stay."""
    me = await make_worker("hr", full_name="Кадровик Тиха", is_hidden=True)
    await say(db, 1, f"Оновлено фото працівника '{SEEN}'", by="Кадровик Тиха")
    await say(db, 2, "Змінено профіль 'Кадровик Тиха'", about=me.id)
    await say(db, 3, f"Змінено профіль '{GHOST}'", about=cast["ghost"].id)

    assert len(await shown(db, me)) == 2
    assert await shown(db, cast["below"]) == []


@pytest.mark.db
async def test_a_name_of_one_word_is_found_in_quotes_alone(db, cast, make_worker):
    """A card entered as «Іван» must not take every «Іванов» out of the journal."""
    await make_worker("worker", full_name="Іван", is_hidden=True)
    stay = [
        "Змінено профіль 'Іванов Петро'",
        "Змінено профіль 'Петро Іваненко'",
        "Змінено профіль 'Стефаніван'",
        # Accepted: a one-word name in free text, with no quotes around it.
        "Замінив Іван, стіл 4",
    ]
    go = [
        "Змінено профіль 'Іван'",
        "Змінено профіль 'ІВАН' (№77)",
        "Посадив «Іван» за стіл «Стіл 4»",
    ]
    for minute, words in enumerate([*stay, *go]):
        await say(db, minute, words)

    assert sorted(await shown(db, cast["below"])) == sorted(stay)
    assert len(await shown(db, cast["at_gate"])) == len(stay) + len(go)


@pytest.mark.db
async def test_a_name_is_words_and_never_a_pattern(db, cast, make_worker):
    """«%», «_», «.» and «(» in a card's name are letters of it."""
    await make_worker("worker", full_name="100%_Тест (новий)", is_hidden=True)
    await make_worker("worker", full_name="А%", is_hidden=True)
    await say(db, 1, "Змінено профіль '100%_Тест (новий)'")
    await say(db, 2, "Змінено профіль '100 і ще Тест (новий)'")
    await say(db, 3, "Змінено профіль 'А%'")
    await say(db, 4, "Змінено профіль 'Антон'")

    assert sorted(await shown(db, cast["below"])) == [
        "Змінено профіль '100 і ще Тест (новий)'",
        "Змінено профіль 'Антон'",
    ]


@pytest.mark.db
async def test_the_first_day_is_the_journals_whoever_is_hidden(db, cast):
    """A date says nothing about a person, and «Весь час» starts at one day for everybody."""
    db.add(
        AdminActionLog(
            admin_name=GHOST_BOSS,
            action_type="Профіль",
            description=f"Змінено профіль '{GHOST}'",
            timestamp=datetime(1999, 1, 1, 9, 0, tzinfo=KYIV_TZ),
        )
    )
    await db.flush()

    below, above = [
        await get_action_logs_for_period(db, FIRST, LAST, reader=cast[who])
        for who in ("below", "at_gate")
    ]

    assert below["first_at"] == above["first_at"]
    assert below["first_at"].startswith("1999-01-01")


@pytest.mark.db
async def test_a_lines_id_counts_nothing(db, cast):
    """The row's number is a sequence: its gaps would count the lines left out."""
    for minute in range(3):
        await say(db, minute, f"Змінив стіл {minute}")
    rows = await rows_in_period(db, FIRST, LAST, reader=cast["at_gate"])
    numbers = [row.id for row in rows]

    pages = [
        [row["id"] for row in (await get_action_logs_for_period(db, FIRST, LAST, reader=r))["data"]]
        for r in (cast["below"], cast["at_gate"], cast["below"])
    ]

    assert pages[0] == pages[1] == pages[2] == [line_key(number) for number in numbers]
    assert not set(pages[0]) & set(numbers) and len(set(pages[0])) == 3
    # A JavaScript number is exact to 2**53.
    assert all(0 <= key < 2**48 for key in pages[0])


@pytest.mark.db
async def test_nobody_reading_is_below_the_gate(db, cast):
    await say(db, 1, f"Змінено профіль '{GHOST}'")
    assert await shown(db, None) == []


@pytest.mark.db
async def test_the_page_without_a_period_follows_the_same_rule(db, cast):
    """The newest lines: a hidden person's do not take places on the page."""
    db.add_all(
        AdminActionLog(admin_name="Тест Журналу", action_type="Профіль", description=words)
        for words in ("Рядок про стіл Ж15в", f"Змінено профіль '{GHOST}'")
    )
    await db.flush()

    below = await get_action_logs(db, 1, reader=cast["below"])
    above = await get_action_logs(db, 2, reader=cast["at_gate"])

    assert GHOST not in str(below) and len(below) == 1
    assert GHOST in str(above)


@pytest.mark.db
async def test_the_screen_and_the_workbook_by_their_routes(client, db, cast, auth_cookie):
    await say(db, 1, f"Змінено профіль '{SEEN}'", about=cast["seen"].id)
    await say(db, 2, "Скинув PIN (№0077)", about=cast["ghost"].id)
    await say(db, 3, f"Змінено профіль '{GHOST}'")
    await say(db, 4, "Змінив кількість етикеток", by=GHOST_BOSS)
    await db.commit()
    below = auth_cookie(cast["below"])

    screen = await client.get(JOURNAL, params=PERIOD, headers=below)
    assert screen.status_code == 200, screen.text
    assert [row["desc"] for row in screen.json()["data"]] == [f"Змінено профіль '{SEEN}'"]
    assert screen.json()["total"] == 1

    file = await client.get(EXPORT, params=PERIOD, headers=below)
    assert file.status_code == 200, file.text
    sheet = openpyxl.load_workbook(io.BytesIO(file.content)).active
    assert sheet["A2"].value.startswith("Записів: 1.")
    lines = list(sheet.iter_rows(min_row=4, values_only=True))
    assert [row[3] for row in lines] == [f"Змінено профіль '{SEEN}'"]

    above = await client.get(JOURNAL, params=PERIOD, headers=auth_cookie(cast["at_gate"]))
    assert above.json()["total"] == 4


@pytest.mark.db
async def test_the_line_outlives_the_card(db, cast, make_worker):
    """ON DELETE SET NULL: the words stay, the person is forgotten."""
    gone = await make_worker("worker", full_name="Помилкова Картка")
    await say(db, 1, "Змінено профіль 'Помилкова Картка'", about=gone.id)
    await db.execute(delete(Worker).where(Worker.id == gone.id))

    line = (
        await db.execute(
            select(AdminActionLog.subject_worker_id, AdminActionLog.description).where(
                AdminActionLog.description == "Змінено профіль 'Помилкова Картка'"
            )
        )
    ).one()
    assert line.subject_worker_id is None


# ---------------------------------------------------------------------------
# G3: the roster
# ---------------------------------------------------------------------------


@pytest.mark.db
async def test_the_roster_leaves_a_hidden_row_on_the_server(client, cast, auth_cookie):
    below = await client.get(ROSTER, headers=auth_cookie(cast["below"]))
    assert below.status_code == 200, below.text
    assert GHOST not in below.text and GHOST_BOSS not in below.text
    assert SEEN in below.text

    above = await client.get(ROSTER, headers=auth_cookie(cast["at_gate"]))
    assert GHOST in above.text and GHOST_BOSS in above.text


@pytest.mark.db
async def test_a_hidden_reader_keeps_their_own_row(client, make_worker, cast, auth_cookie):
    me = await make_worker("hr", full_name="Кадровик Тиха", is_hidden=True)
    mine = await client.get(ROSTER, headers=auth_cookie(me))
    names = {row["full_name"] for row in mine.json()["data"]}
    assert "Кадровик Тиха" in names and GHOST not in names


# ---------------------------------------------------------------------------
# G5: who acted, in the pay answers
# ---------------------------------------------------------------------------


@pytest_asyncio.fixture
async def paid(db, cast):
    """Everything the hidden boss may have signed: a day, a void, a rate, a premium, a workbook."""
    boss, seen = cast["ghost_boss"], cast["seen"]
    at = now_kyiv()
    shift = Shift(foreman_id=boss.id, date=today_kyiv(), status="closed", submitted_at=at)
    db.add(shift)
    await db.flush()
    db.add(
        Attendance(
            shift_id=shift.id,
            worker_id=seen.id,
            is_present=True,
            hours=8,
            minutes=0,
            spec_code=seen.specialization,
            edited_by_id=boss.id,
        )
    )
    payout = Payout(
        worker_id=seen.id,
        worker_name=seen.full_name,
        total_amount=Decimal("800.00"),
        paid_by_id=boss.id,
        paid_by_name=boss.full_name,
        voided_at=at,
        voided_by_id=boss.id,
        voided_by_name=boss.full_name,
    )
    db.add(payout)
    await db.flush()
    db.add_all(
        [
            PaidDay(
                payout_id=payout.id,
                worker_id=seen.id,
                work_date=today_kyiv(),
                hours=Decimal("8.00"),
                amount=Decimal("800.00"),
                voided_at=at,
            ),
            WorkerPayRate(
                worker_id=seen.id,
                amount=Decimal("190.00"),
                valid_from=today_kyiv() - timedelta(days=1),
                set_by_id=boss.id,
                set_by_name=boss.full_name,
            ),
            SalaryReportRun(
                period_start=today_kyiv(),
                period_end=today_kyiv(),
                generated_by_id=boss.id,
                generated_by_name=boss.full_name,
                pricing_note="тест",
                high_rate_codes="",
                row_count=1,
                total_hours=Decimal("8.00"),
                total_salary=Decimal("800.00"),
            ),
        ]
    )
    premium_payout = PremiumPayout(
        worker_id=seen.id,
        date_from=today_kyiv() - timedelta(days=7),
        date_to=today_kyiv() - timedelta(days=1),
        base_amount=Decimal("100.00"),
        coefficient=Decimal("1.30"),
        amount=Decimal("130.00"),
        percent=Decimal("110.0"),
        days_count=1,
        paid_at=at,
        paid_by_id=boss.id,
        voided_at=at,
        voided_by_id=boss.id,
        void_reason="помилка",
    )
    db.add(premium_payout)
    await db.commit()
    return {"payout": payout.id, "premium": premium_payout.id, "seen": cast["ids"]["seen"]}


PAY_READS = (
    "/api/v1/director/payments?month={month}",
    "/api/v1/director/payments/worker/{seen}?month={month}",
    "/api/v1/admin/worker/{seen}/pay-rate",
    "/api/v1/director/salary/runs",
    "/api/v1/director/premiums/worker/{seen}",
    "/api/v1/director/premiums/receipts?start_date={first}&end_date={today}",
)


@pytest.mark.db
@pytest.mark.parametrize("read", PAY_READS)
async def test_a_pay_answer_says_hidden_for_whoever_signed_it(
    client, cast, paid, auth_cookie, read
):
    url = read.format(
        seen=paid["seen"],
        month=today_kyiv().replace(day=1).isoformat(),
        first=(today_kyiv() - timedelta(days=7)).isoformat(),
        today=today_kyiv().isoformat(),
    )

    below = await client.get(url, headers=auth_cookie(cast["below"]))
    above = await client.get(url, headers=auth_cookie(cast["director"]))

    assert (below.status_code, above.status_code) == (200, 200), (below.text, above.text)
    assert GHOST_BOSS not in below.text
    assert GHOST_BOSS in above.text, "the read names nobody: the test proves nothing"
    assert MASKED in below.text


@pytest.mark.db
@pytest.mark.parametrize("read", PAY_READS)
async def test_a_hidden_author_renamed_since_is_masked_by_the_id(
    client, db, cast, paid, auth_cookie, read
):
    """The rows copied the name of that day; the card carries another one now."""
    boss = await db.get(Worker, cast["ids"]["ghost_boss"])
    boss.full_name = "Начальниця Нова"
    await db.commit()
    url = read.format(
        seen=paid["seen"],
        month=today_kyiv().replace(day=1).isoformat(),
        first=(today_kyiv() - timedelta(days=7)).isoformat(),
        today=today_kyiv().isoformat(),
    )

    below = await client.get(url, headers=auth_cookie(cast["below"]))

    assert below.status_code == 200, below.text
    assert GHOST_BOSS not in below.text and "Начальниця Нова" not in below.text


@pytest.mark.db
async def test_ones_own_pay_tab_does_not_name_a_hidden_hand(client, cast, paid, auth_cookie):
    res = await client.get("/api/v1/auth/profile/pay", headers=auth_cookie(cast["seen"]))
    assert res.status_code == 200, res.text
    assert GHOST_BOSS not in res.text
    assert MASKED in res.text


@pytest.mark.db
async def test_the_person_paid_is_named_by_the_pay_answer_alone(client, db, cast, auth_cookie):
    """«Оплати» draws a hidden person's row, and the roster has none to lend it a name."""
    ghost = cast["ids"]["ghost"]
    db.add(
        Payout(
            worker_id=ghost,
            worker_name=GHOST,
            total_amount=Decimal("500.00"),
            paid_by_id=cast["ids"]["director"],
            paid_by_name="Директор Відкритий",
        )
    )
    await db.commit()
    url = f"/api/v1/director/payments/worker/{ghost}"

    res = await client.get(
        url,
        params={"month": today_kyiv().replace(day=1).isoformat()},
        headers=auth_cookie(cast["below"]),
    )

    assert res.status_code == 200, res.text
    assert GHOST in res.text and "post_label" in res.text


REQUESTS = "/api/v1/director/worker-requests"


@pytest_asyncio.fixture
async def answered(db, cast):
    """A payout ask the hidden boss read, was handed and closed."""
    at = now_kyiv()
    ask = WorkerRequest(
        worker_id=cast["seen"].id,
        worker_name=SEEN,
        kind="payout",
        status="resolved",
        resolved_at=at,
        resolved_by_name=GHOST_BOSS,
        resolution_comment="Виплачено",
        seen_at=at,
        seen_by_name=GHOST_BOSS,
    )
    db.add(ask)
    await db.commit()
    return ask.id


@pytest.mark.db
async def test_an_answered_ask_does_not_name_a_hidden_hand(client, cast, answered, auth_cookie):
    """To the office below the gate, to the worker who asked, and to whoever answers second."""
    below = await client.get(REQUESTS, headers=auth_cookie(cast["below"]))
    above = await client.get(REQUESTS, headers=auth_cookie(cast["director"]))
    own = await client.get("/api/v1/auth/profile/requests", headers=auth_cookie(cast["seen"]))

    assert GHOST_BOSS in above.text, "the read names nobody: the test proves nothing"
    for res in (below, own):
        assert res.status_code == 200, res.text
        assert GHOST_BOSS not in res.text and MASKED in res.text

    for who, name in (("below", MASKED), ("director", GHOST_BOSS)):
        again = await client.put(
            f"{REQUESTS}/{answered}", json={"action": "resolve"}, headers=auth_cookie(cast[who])
        )
        assert again.status_code == 409, again.text
        assert again.json()["detail"].startswith(f"Запит уже закрито ({name},")


@pytest.mark.db
async def test_an_exported_day_does_not_name_a_hidden_hand(db, cast, make_worker):
    """The confirmation's own facts say who built the file."""
    day = today_kyiv() - timedelta(days=3)
    db.add(Shift(foreman_id=cast["seen"].id, date=day, status="exported", submitted_at=now_kyiv()))
    db.add(
        DayExport(work_date=day, revision=1, file_name="табель.xlsx", triggered_by_name=GHOST_BOSS)
    )
    corrector = await make_worker(
        "hr",
        full_name="Кадровик Правка",
        granted_permissions=[Permission.CORRECT_EXPORTED_DAY.value],
    )
    await db.flush()

    for reader, name in ((corrector, MASKED), (cast["director"], GHOST_BOSS)):
        with pytest.raises(DayExportedError) as refused:
            await pass_exported_day(db, day, reader)
        assert refused.value.extra["triggered_by_name"] == name


@pytest.mark.db
async def test_a_second_void_does_not_name_a_hidden_hand(db, cast, paid):
    """The two refusals that say who was first."""
    ids = dict(paid)
    for void in (
        lambda reader: payments.void_payout(db, ids["payout"], reader),
        lambda reader: premium.void(db, ids["premium"], "ще раз помилка", reader),
    ):
        for who, name in (("below", MASKED), ("director", GHOST_BOSS)):
            with pytest.raises(Exception) as refused:
                await void(cast[who])
            assert name in str(getattr(refused.value, "detail", refused.value))


# ---------------------------------------------------------------------------
# The source: every read of the journal applies the one WHERE
# ---------------------------------------------------------------------------

LINE = "AdminActionLog"
ASKS = frozenset({"visible_to", "journal_clauses"})

# A read of the journal that must NOT be narrowed: nobody reads its answer as a
# list of lines, and a narrowed one would be wrong.
UNNARROWED: dict[tuple[str, str], str] = {
    ("services/changes.py", "record_release"): "a start-up job; the last release line of all",
    ("services/power_watch.py", "_attribution"): "a job's message to the management's own chat",
    ("services/worker_badges.py", "_next_sheet_no"): (
        "the sheet's number is a count of lines; a narrowed count prints a number twice"
    ),
    ("services/director_journal.py", "_count"): "counts under the WHERE its caller asked for",
    ("services/director_journal.py", "_rows"): "reads under the WHERE its caller asked for",
}


def _named(node: ast.AST) -> set[str]:
    found = {n.id for n in ast.walk(node) if isinstance(n, ast.Name)}
    return found | {n.attr for n in ast.walk(node) if isinstance(n, ast.Attribute)}


def _reads(node: ast.AST) -> bool:
    """`select(...)` or `.select_from(...)` over the journal, or raw SQL FROM it."""
    for call in ast.walk(node):
        if isinstance(call, ast.Constant) and isinstance(call.value, str):
            raw = " ".join(call.value.lower().split())
            if "from admin_action_logs" in raw or "join admin_action_logs" in raw:
                return True
        if not isinstance(call, ast.Call):
            continue
        name = call.func.attr if isinstance(call.func, ast.Attribute) else None
        name = call.func.id if isinstance(call.func, ast.Name) else name
        if name in {"select", "select_from", "exists"} and any(
            LINE in _named(argument) for argument in call.args
        ):
            return True
    return False


def journal_reads(source: str) -> dict[str, bool]:
    """The top-level names of a module that read the journal -> whether each asks the WHERE."""
    return {
        getattr(top, "name", "<module>"): bool(ASKS & _named(top))
        for top in ast.parse(source).body
        if _reads(top)
    }


def _all_reads() -> dict[tuple[str, str], bool]:
    folders = ("services", "api", "core")
    files = [path for folder in folders for path in (BACKEND / folder).rglob("*.py")]
    return {
        (path.relative_to(BACKEND).as_posix(), name): asks
        for path in sorted([*files, *BACKEND.glob("*.py")])
        for name, asks in journal_reads(path.read_text(encoding="utf-8")).items()
    }


def test_every_read_of_the_journal_applies_the_one_where():
    reads = _all_reads()
    bare = sorted(key for key, asks in reads.items() if not asks and key not in UNNARROWED)
    assert bare == [], (
        "a new read of admin_action_logs: apply `director_journal.visible_to`, or write its "
        "reason into UNNARROWED"
    )
    stale = sorted(key for key in UNNARROWED if reads.get(key) is not False)
    assert stale == [], "gone, or asks now: take it off the list"


def test_the_scan_sees_a_read_in_every_shape():
    """The probe that keeps the test honest."""
    assert journal_reads("def f():\n    return select(AdminActionLog)\n") == {"f": False}
    assert journal_reads("def f():\n    return select(models.AdminActionLog.id)\n") == {"f": False}
    counted = "def f():\n    return select(func.count()).select_from(AdminActionLog)\n"
    assert journal_reads(counted) == {"f": False}
    raw = "def f():\n    return text('SELECT 1 FROM  admin_action_logs')\n"
    assert journal_reads(raw) == {"f": False}
    asks = (
        "async def f(db, r):\n    return select(AdminActionLog).where(*await visible_to(db, r))\n"
    )
    assert journal_reads(asks) == {"f": True}
    assert journal_reads("def f(db):\n    db.add(AdminActionLog(admin_name='a'))\n") == {}
