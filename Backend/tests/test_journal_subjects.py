"""«Ж-15» D1 (19.12.2026): the journal never shows what the reader may not see on the card.

Both readers of `worker_journal`, «Люди › Журнал» (`GET /admin/people-journal`)
and a card's «Журнал» tab (`GET /admin/worker/{id}/journal`), ask one helper,
`worker_journal.JournalSubjects`:

- a line about a hidden person reaches only a reader who sees hidden people in
  the roster (`core.stealth.sees_hidden`); for anyone else it does not exist,
  filtered in SQL so the page and the cursor stay right; a deleted card's line
  stays;
- a contact value (a phone, an e-mail, a Telegram name) about a person whose
  contacts the reader is refused by the contacts route's own rule
  (`admin_authority.may_read_contacts`) is «приховано», the field name kept.
"""

from datetime import timedelta

import pytest
import pytest_asyncio

from core.role_registry import refresh_roles
from core.timeutils import now_kyiv, today_kyiv
from database.models import AttendanceHistory, WorkerJournalEntry
from services import people_journal, worker_journal
from services.admin_authority import may_read_contacts
from services.worker_journal import JournalSubjects, hide_contacts

pytestmark = [pytest.mark.asyncio, pytest.mark.db]

LIST = "/api/v1/admin/people-journal"
CARD_TAB = "/api/v1/admin/worker/{id}/journal"
CONTACTS = "/api/v1/admin/worker/{id}/contacts"
HIDDEN = "приховано"


@pytest.fixture
def auth_cookie(auth_cookie):
    """One cookie per person: a request commits and expires every row the test
    holds, and a second cookie would lazy-load the actor outside the loop."""
    minted: dict[int, dict] = {}

    def _cookie(worker):
        if id(worker) not in minted:
            minted[id(worker)] = auth_cookie(worker)
        return minted[id(worker)]

    return _cookie


@pytest_asyncio.fixture
async def readers(db, make_worker, auth_cookie):
    """The plant's HR officer (bundle `hr`: register_workers, export_salary, no
    office key), a shift lead, a director and a programmer, each with a cookie."""
    await refresh_roles(db)
    people = {
        "hr": await make_worker("hr", full_name="Кадровик Ольга"),
        "shift_lead": await make_worker("shift_lead"),
        "director": await make_worker("super_admin"),
        "programmer": await make_worker("programmer"),
    }
    for person in people.values():
        auth_cookie(person)
    return people


def a_line(person_id: int | None, kind: str, details: str, **kw) -> WorkerJournalEntry:
    return WorkerJournalEntry(
        worker_id=person_id,
        actor_name=kw.pop("actor_name", "Директор Іванов"),
        action_type=kind,
        details=details,
        created_at=kw.pop("created_at", now_kyiv() - timedelta(minutes=10)),
    )


def phone_change(name: str) -> str:
    """The card save's sentence, as `admin_people.update_worker_profile` writes it."""
    return (
        f"Змінено профіль '{name}': телефон: '+380501112233' на '+380671112233', "
        "пошту: 'o'brien@example.com' на 'new@example.com', працює з: '-' на '01.12.2026'"
    )


def phone_change_hidden(name: str) -> str:
    return (
        f"Змінено профіль '{name}': телефон: '{HIDDEN}' на '{HIDDEN}', "
        f"пошту: '{HIDDEN}' на '{HIDDEN}', працює з: '-' на '01.12.2026'"
    )


async def list_rows(client, cookie, **params) -> list[dict]:
    res = await client.get(LIST, params=params, headers=cookie)
    assert res.status_code == 200, res.text
    return res.json()["data"]


async def tab_rows(client, cookie, person_id: int) -> list[dict]:
    res = await client.get(CARD_TAB.format(id=person_id), headers=cookie)
    assert res.status_code == 200, res.text
    return res.json()["data"]


# ---------------------------------------------------------------------------
# a. A hidden person's lines
# ---------------------------------------------------------------------------


async def test_hr_gets_no_line_about_a_hidden_person_from_either_route(
    client, db, make_worker, auth_cookie, readers
):
    hidden = await make_worker("worker", is_hidden=True, full_name="Прихований Тарас")
    visible = await make_worker("worker", full_name="Видимий Петро")
    for kind in ("post", "archive", "other", "profile"):
        db.add(a_line(hidden.id, kind, f"Рядок «{kind}» про прихованого"))
    db.add(a_line(visible.id, "post", "Рядок про видимого"))
    db.add(
        AttendanceHistory(
            worker_id=hidden.id,
            work_date=today_kyiv(),
            actor_name="Директор Іванов",
            action="reset",
            details="скинув явку",
            created_at=now_kyiv() - timedelta(minutes=5),
        )
    )
    await db.commit()
    cookie = auth_cookie(readers["hr"])

    assert await list_rows(client, cookie, worker_id=hidden.id) == []
    every = await list_rows(client, cookie, actor="Директор Іванов")
    assert hidden.id not in {row["worker_id"] for row in every}
    assert [row["details"] for row in every if row["worker_id"] == visible.id] == [
        "Рядок про видимого"
    ]
    # The card's tab: empty, the attendance half included, as for an id nobody wears.
    assert await tab_rows(client, cookie, hidden.id) == []
    assert [row["details"] for row in await tab_rows(client, cookie, visible.id)] == [
        "Рядок про видимого"
    ]


async def test_whoever_sees_hidden_people_in_the_roster_reads_their_lines(
    client, db, make_worker, auth_cookie, readers
):
    hidden = await make_worker("worker", is_hidden=True)
    db.add(a_line(hidden.id, "post", "Посаду змінено"))
    await db.commit()

    for role in ("shift_lead", "director", "programmer"):
        cookie = auth_cookie(readers[role])
        assert [r["details"] for r in await list_rows(client, cookie, worker_id=hidden.id)] == [
            "Посаду змінено"
        ], role
        tab = await tab_rows(client, cookie, hidden.id)
        assert [r["details"] for r in tab if r["kind"] == "journal"] == ["Посаду змінено"], role


async def test_a_deleted_cards_line_stays_for_hr(client, db, auth_cookie, readers):
    marker = "Рядок про видалену картку Ж-15"
    db.add(a_line(None, "post", marker))
    await db.commit()

    rows = await list_rows(client, auth_cookie(readers["hr"]), actor="Директор")

    assert [row["details"] for row in rows if row["details"] == marker] == [marker]


async def test_the_page_and_the_cursor_skip_hidden_lines_in_the_middle(
    client, db, make_worker, auth_cookie, readers
):
    """Hidden lines interleaved with shown ones across the page boundary, some
    at one stamp: the page still holds PAGE shown lines, the cursor neither
    repeats nor skips one, and no hidden line is on either page."""
    shown = await make_worker("worker")
    hidden = await make_worker("worker", is_hidden=True)
    actor = "Ж15 Курсор"
    base = now_kyiv() - timedelta(minutes=30)
    total = people_journal.PAGE + 7
    for n in range(total):
        stamp = base + timedelta(seconds=n // 3)
        db.add(a_line(shown.id, "other", f"Видимий {n}", actor_name=actor, created_at=stamp))
        if n % 4 == 0:
            db.add(
                a_line(hidden.id, "other", f"Прихований {n}", actor_name=actor, created_at=stamp)
            )
    await db.commit()
    cookie = auth_cookie(readers["hr"])

    first = await client.get(LIST, params={"actor": actor}, headers=cookie)
    body = first.json()
    assert len(body["data"]) == people_journal.PAGE
    assert body["next"]
    second = await client.get(LIST, params={"actor": actor, "cursor": body["next"]}, headers=cookie)
    rest = second.json()
    assert rest["next"] is None
    rows = body["data"] + rest["data"]
    assert len(rows) == total
    assert {row["worker_id"] for row in rows} == {shown.id}
    ids = [row["id"] for row in rows]
    assert len(set(ids)) == total

    # Whoever sees hidden people gets them all, on the same two pages.
    lead = auth_cookie(readers["shift_lead"])
    first = (await client.get(LIST, params={"actor": actor}, headers=lead)).json()
    second = (
        await client.get(LIST, params={"actor": actor, "cursor": first["next"]}, headers=lead)
    ).json()
    assert len(first["data"]) + len(second["data"]) == total + len(range(0, total, 4))


# ---------------------------------------------------------------------------
# b. Contact values
# ---------------------------------------------------------------------------


async def test_hr_reads_a_directors_phone_change_with_both_values_hidden(
    client, db, make_worker, auth_cookie, readers
):
    boss = await make_worker("super_admin", full_name="Директор Коваль")
    db.add(a_line(boss.id, "profile", phone_change("Директор Коваль")))
    db.add(
        a_line(
            boss.id,
            "profile",
            "Змінив(ла) власні контакти (№D1): телефон: '+380501112233' на '-'; "
            "пошту: '-' на 'boss@example.com'",
        )
    )
    await db.commit()
    cookie = auth_cookie(readers["hr"])
    # The contacts route refuses her this card: the journal answers the same.
    refused = await client.get(CONTACTS.format(id=boss.id), headers=cookie)
    assert refused.status_code == 403, refused.text

    expected = {
        phone_change_hidden("Директор Коваль"),
        f"Змінив(ла) власні контакти (№D1): телефон: '{HIDDEN}' на '{HIDDEN}'; "
        f"пошту: '{HIDDEN}' на '{HIDDEN}'",
    }
    listed = await list_rows(client, cookie, worker_id=boss.id)
    assert {row["details"] for row in listed} == expected
    tab = await tab_rows(client, cookie, boss.id)
    assert {row["details"] for row in tab} == expected
    for line in expected:
        assert "+380" not in line and "@" not in line


async def test_hr_reads_her_own_workers_phone_change_in_full(
    client, db, make_worker, auth_cookie, readers
):
    welder = await make_worker("worker", full_name="Зварник Іван")
    line = phone_change("Зварник Іван")
    db.add(a_line(welder.id, "profile", line))
    await db.commit()
    cookie = auth_cookie(readers["hr"])
    allowed = await client.get(CONTACTS.format(id=welder.id), headers=cookie)
    assert allowed.status_code == 200, allowed.text

    assert [row["details"] for row in await list_rows(client, cookie, worker_id=welder.id)] == [
        line
    ]
    assert [row["details"] for row in await tab_rows(client, cookie, welder.id)] == [line]


async def test_full_authority_reads_every_value_but_where_the_contacts_route_refuses(
    client, db, make_worker, auth_cookie, readers
):
    """A director reads another director's values and a hidden person's; a
    programmer's card is not his to open (`can_manage`, «Х-3»), so neither are
    its contact values. The programmer reads them all."""
    boss = await make_worker("super_admin", full_name="Директор Другий")
    keeper = await make_worker("programmer", full_name="Програміст Другий")
    hidden = await make_worker("worker", is_hidden=True, full_name="Прихована Олена")
    for person in (boss, keeper, hidden):
        db.add(a_line(person.id, "profile", phone_change(person.full_name)))
    await db.commit()

    director = auth_cookie(readers["director"])
    for person in (boss, hidden):
        rows = await list_rows(client, director, worker_id=person.id)
        assert [row["details"] for row in rows] == [phone_change(person.full_name)]
    rows = await list_rows(client, director, worker_id=keeper.id)
    assert [row["details"] for row in rows] == [phone_change_hidden("Програміст Другий")]

    programmer = auth_cookie(readers["programmer"])
    for person in (boss, keeper, hidden):
        rows = await list_rows(client, programmer, worker_id=person.id)
        assert [row["details"] for row in rows] == [phone_change(person.full_name)]
        tab = await tab_rows(client, programmer, person.id)
        assert [row["details"] for row in tab] == [phone_change(person.full_name)]


async def test_a_telegram_name_is_hidden_where_the_contacts_are(
    client, db, make_worker, auth_cookie, readers
):
    """«Права» lines are VIEW_ACTION_LOGS's; the shift lead reads them, and a
    director's card is above him."""
    boss = await make_worker("super_admin")
    welder = await make_worker("worker")
    db.add(a_line(boss.id, "rights", "Підключено Telegram @boss_private"))
    db.add(a_line(welder.id, "rights", "Підключено Telegram @welder"))
    await db.commit()
    lead = auth_cookie(readers["shift_lead"])

    assert [row["details"] for row in await list_rows(client, lead, worker_id=boss.id)] == [
        f"Підключено Telegram {HIDDEN}"
    ]
    assert [row["details"] for row in await list_rows(client, lead, worker_id=welder.id)] == [
        "Підключено Telegram @welder"
    ]


async def test_a_deleted_cards_contact_values_are_hidden_from_everybody(
    client, db, auth_cookie, readers
):
    """No card is left to ask, and the contacts route refuses a card that is gone."""
    db.add(a_line(None, "profile", phone_change("Видалена Картка"), actor_name="Ж15 Видалена"))
    await db.commit()

    for role in ("hr", "director", "programmer"):
        rows = await list_rows(client, auth_cookie(readers[role]), actor="Ж15 Видалена")
        assert [row["details"] for row in rows] == [phone_change_hidden("Видалена Картка")], role


# ---------------------------------------------------------------------------
# The helper itself
# ---------------------------------------------------------------------------


async def test_the_journal_and_the_contacts_route_ask_one_question(db, make_worker, readers):
    hr = readers["hr"]
    welder = await make_worker("worker")
    boss = await make_worker("super_admin")
    subjects = JournalSubjects.of(hr)
    assert may_read_contacts(hr, welder) and not may_read_contacts(hr, boss)
    assert subjects.details(phone_change("x"), welder) == phone_change("x")
    assert subjects.details(phone_change("x"), boss) == phone_change_hidden("x")
    # One's own card: the contacts route answers it, so the journal does.
    assert may_read_contacts(hr, hr)
    assert not subjects.sees_hidden
    assert JournalSubjects.of(hr, own_card=True).sees_hidden
    assert JournalSubjects.of(readers["shift_lead"]).sees_hidden


async def test_hide_contacts_keeps_every_word_but_the_values():
    assert hide_contacts("Посаду змінено") == "Посаду змінено"
    assert hide_contacts("ім'я: 'Петро' на 'Павло'") == "ім'я: 'Петро' на 'Павло'"
    assert hide_contacts("телефон: '-' на '+380671112233'") == (
        f"телефон: '{HIDDEN}' на '{HIDDEN}'"
    )
    assert hide_contacts("Підключено Telegram без імені") == f"Підключено Telegram {HIDDEN}"


# ---------------------------------------------------------------------------
# «Ж-15» D6: a hidden actor stays hidden
# ---------------------------------------------------------------------------

HIDDEN_ACTOR = "Тихий Ярослав Ж15"
SHOWN_ACTOR = "Відкрита Марта Ж15"


async def acted(db, make_worker, readers):
    """A visible welder with two lines on his card, one by a hidden manager and
    one by a visible one, and an attendance line by the hidden manager."""
    await make_worker("super_admin", is_hidden=True, full_name=HIDDEN_ACTOR)
    await make_worker("hr", full_name=SHOWN_ACTOR)
    welder = await make_worker("worker", full_name="Зварник Ж15")
    db.add(a_line(welder.id, "post", "Посада від прихованого", actor_name=HIDDEN_ACTOR))
    db.add(
        a_line(
            welder.id,
            "post",
            "Посада від видимої",
            actor_name=SHOWN_ACTOR,
            created_at=now_kyiv() - timedelta(minutes=20),
        )
    )
    db.add(
        AttendanceHistory(
            worker_id=welder.id,
            work_date=today_kyiv(),
            actor_name=HIDDEN_ACTOR,
            action="reset",
            details="скинув явку",
            created_at=now_kyiv() - timedelta(minutes=5),
        )
    )
    await db.commit()
    return welder.id


def actors_by_details(rows: list[dict], key: str) -> dict[str, str]:
    return {row["details"]: row[key] for row in rows}


async def test_below_the_gate_a_hidden_actor_reads_as_hidden_and_a_visible_one_by_name(
    client, db, make_worker, auth_cookie, readers
):
    welder_id = await acted(db, make_worker, readers)
    cookie = auth_cookie(readers["hr"])

    listed = await list_rows(client, cookie, worker_id=welder_id)
    assert actors_by_details(listed, "actor") == {
        "Посада від прихованого": HIDDEN,
        "Посада від видимої": SHOWN_ACTOR,
    }
    # The card's tab, the attendance half included.
    tab = await tab_rows(client, cookie, welder_id)
    assert actors_by_details(tab, "actor_name") == {
        "Посада від прихованого": HIDDEN,
        "Посада від видимої": SHOWN_ACTOR,
        "скинув явку": HIDDEN,
    }
    assert HIDDEN_ACTOR not in str(listed) + str(tab)


async def test_the_actor_filter_never_finds_a_hidden_actor_below_the_gate(
    client, db, make_worker, auth_cookie, readers
):
    welder_id = await acted(db, make_worker, readers)
    cookie = auth_cookie(readers["hr"])

    for typed in (HIDDEN_ACTOR, "Тихий", "Ж15"):
        res = await client.get(LIST, params={"actor": typed}, headers=cookie)
        assert res.status_code == 200, res.text
        body = res.json()
        assert all(row["actor"] != HIDDEN for row in body["data"]), typed
        assert "Посада від прихованого" not in {row["details"] for row in body["data"]}, typed
        assert body["next"] is None, typed
    assert await list_rows(client, cookie, actor=HIDDEN_ACTOR) == []
    found = await list_rows(client, cookie, actor="Відкрита Марта")
    assert [(row["worker_id"], row["actor"]) for row in found] == [(welder_id, SHOWN_ACTOR)]


async def test_whoever_sees_hidden_people_reads_and_finds_the_actor_by_name(
    client, db, make_worker, auth_cookie, readers
):
    welder_id = await acted(db, make_worker, readers)

    for role in ("shift_lead", "director", "programmer"):
        cookie = auth_cookie(readers[role])
        listed = await list_rows(client, cookie, worker_id=welder_id)
        assert actors_by_details(listed, "actor")["Посада від прихованого"] == HIDDEN_ACTOR, role
        found = await list_rows(client, cookie, actor=HIDDEN_ACTOR)
        assert [row["details"] for row in found] == ["Посада від прихованого"], role
        tab = await tab_rows(client, cookie, welder_id)
        assert actors_by_details(tab, "actor_name")["скинув явку"] == HIDDEN_ACTOR, role


async def test_ones_own_card_keeps_every_name(db, make_worker, readers):
    """`own_card` (the person card's own read) sees everything, as before."""
    welder_id = await acted(db, make_worker, readers)
    reach = worker_journal.JournalReach(
        kinds=frozenset(worker_journal.JOURNAL_ACTION_TYPES), unknown=True
    )
    hr = readers["hr"]

    masked = await worker_journal.worker_journal(
        db, welder_id, reach=reach, subjects=JournalSubjects.of(hr)
    )
    own = await worker_journal.worker_journal(
        db, welder_id, reach=reach, subjects=JournalSubjects.of(hr, own_card=True)
    )

    assert actors_by_details(masked, "actor_name")["Посада від прихованого"] == HIDDEN
    assert actors_by_details(own, "actor_name")["Посада від прихованого"] == HIDDEN_ACTOR


async def test_a_plain_worker_reads_their_own_phone_change_in_full(db, make_worker, readers):
    """One's own card shows one's own values; the contacts route's rule alone
    (REGISTER_WORKERS and the ladder) would mask them for a plain worker."""
    welder = await make_worker("worker", full_name="Зварник Петро")
    line = phone_change("Зварник Петро")
    db.add(a_line(welder.id, "profile", line))
    await db.commit()
    reach = worker_journal.JournalReach(
        kinds=frozenset(worker_journal.JOURNAL_ACTION_TYPES), unknown=True
    )

    assert not may_read_contacts(welder, welder)
    own = await worker_journal.worker_journal(
        db, welder.id, reach=reach, subjects=JournalSubjects.of(welder, own_card=True)
    )
    assert [row["details"] for row in own] == [line]
    # Somebody else below the contacts rule still reads «приховано».
    other = await make_worker("worker", full_name="Зварник Олег")
    theirs = await worker_journal.worker_journal(
        db, welder.id, reach=reach, subjects=JournalSubjects.of(other)
    )
    assert [row["details"] for row in theirs] == [phone_change_hidden("Зварник Петро")]
