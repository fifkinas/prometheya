"""A name is recognised whatever space stands around it («Ж-15c»).

Names are trimmed on the way in, and cards from before that keep a stray space
which every row copied with the name. On a copy of the plant's database 372
lines of the journal stayed below the gate because of one: the line said
«Name », and the mask looked for «Name».
"""

import json

import pytest

from core.permissions import Permission
from core.stealth import HIDDEN_NAME, StealthMask, stealth_mask, to_look_for
from core.stealth_floor import FloorMask, mask_body
from core.timeutils import today_kyiv
from database.models import AdminActionLog, WorkerJournalEntry
from services import director_journal

NAME = "Кравець Устим Захарович"
# The card, and what a row copied from it.
SPACED = [(f"{NAME} ", f"{NAME} "), (f"{NAME} ", NAME), (NAME, f"{NAME} "), (f" {NAME}", NAME)]
JOURNAL = "/api/v1/director/action-logs"
PEOPLE = "/api/v1/admin/people-journal"


def line(admin: str, words: str) -> AdminActionLog:
    return AdminActionLog(admin_name=admin, action_type="Зміна", description=words)


@pytest.mark.db
@pytest.mark.asyncio
@pytest.mark.parametrize(("card", "copied"), SPACED)
async def test_a_line_of_the_journal_is_left_out(
    client, db, make_worker, auth_cookie, card, copied
):
    await make_worker("super_admin", full_name=card, is_hidden=True)
    below = await make_worker("hr", granted_permissions=[Permission.VIEW_ACTION_LOGS.value])
    above = await make_worker("super_admin")
    day = today_kyiv()
    before = await director_journal.count_in_period(db, day, day, reader=below)
    db.add_all([line(copied, "Зміну закрито"), line("Хтось", f"Права: {copied}, бригадир")])
    db.add(line("Хтось", "Нічиї слова"))
    await db.commit()

    assert await director_journal.count_in_period(db, day, day, reader=below) == before + 1
    pages = {
        reader.id: (await client.get(JOURNAL, headers=auth_cookie(reader))).text
        for reader in (below, above)
    }
    assert "Нічиї слова" in pages[below.id]
    assert "Кравець" not in pages[below.id]
    assert pages[above.id].count("Кравець") == 2


@pytest.mark.db
@pytest.mark.asyncio
async def test_a_visible_person_with_a_longer_name_keeps_their_lines(db, make_worker):
    await make_worker("worker", full_name="Мельник Віктор", is_hidden=True)
    await make_worker("worker", full_name="Мельник Вікторія Львівна")
    below, day = await make_worker("hr"), today_kyiv()
    before = await director_journal.count_in_period(db, day, day, reader=below)
    kept = ["Посада: Мельник Вікторія Львівна, зварник", "Хто: «МЕЛЬНИК ВІКТОРІЯ ЛЬВІВНА»"]
    gone = [
        "Посада: Мельник Віктор, зварник",
        "Зі слів Мельник Віктора",
        "Замість Мельник Вікторія Львівна став Мельник Віктор",
    ]
    db.add_all([line("Хтось", words) for words in kept + gone])
    await db.commit()
    rows = await director_journal.rows_in_period(db, day, day, reader=below)
    assert len(rows) == before + len(kept)
    assert {row.description for row in rows} & set(kept + gone) == set(kept)


@pytest.mark.db
@pytest.mark.asyncio
@pytest.mark.parametrize(("card", "copied"), SPACED)
async def test_the_actor_of_a_persons_line_is_masked(
    client, db, make_worker, auth_cookie, card, copied
):
    await make_worker("super_admin", full_name=card, is_hidden=True)
    reader, about = await make_worker("hr"), await make_worker("worker")
    db.add(
        WorkerJournalEntry(
            worker_id=about.id, actor_name=copied, action_type="other", details="Рядок картки"
        )
    )
    await db.commit()
    page = await client.get(PEOPLE, headers=auth_cookie(reader))
    assert page.status_code == 200, page.text
    assert "Рядок картки" in page.text
    assert "Кравець" not in page.text


@pytest.mark.db
@pytest.mark.asyncio
@pytest.mark.parametrize(("card", "copied"), SPACED)
async def test_a_copied_name_is_masked_where_the_answer_is_built(db, make_worker, card, copied):
    await make_worker("super_admin", full_name=card, is_hidden=True)
    mask = await stealth_mask(db, await make_worker("hr"))
    assert mask.author(copied) == HIDDEN_NAME
    assert "Кравець" not in mask.scrub(f"Закрив {copied}, о 10:14")


@pytest.mark.parametrize(
    ("written", "read"),
    [
        # The forms the services write (`worker_duplicates`, `similar_people`, «Табель»).
        (f"№ 014 «{NAME}» і № 015 «Інша Віра»", f"«{HIDDEN_NAME}» і № 015 «Інша Віра»"),
        (f"карткою № 014 «{NAME}»", f"карткою «{HIDDEN_NAME}»"),
        (f"Скинув пароль '{NAME}' (№014)", f"Скинув пароль '{HIDDEN_NAME}'"),
        (f"«{NAME}» (№ 014), «Інша Віра» (№ 015)", f"«{HIDDEN_NAME}», «Інша Віра» (№ 015)"),
        (f"Посадив {NAME} (№014) за стіл", f"Посадив {HIDDEN_NAME} за стіл"),
        # A number of something else, and a name with none, stay as they were.
        (f"Замовлення № 7: закрив «{NAME}»", f"Замовлення № 7: закрив «{HIDDEN_NAME}»"),
        (f"«{NAME}» (бригадир)", f"«{HIDDEN_NAME}» (бригадир)"),
    ],
)
def test_the_number_beside_a_hidden_name_goes_with_it(written, read):
    assert StealthMask(names=(NAME,)).scrub(written) == read


@pytest.mark.db
@pytest.mark.asyncio
async def test_a_line_about_two_people_names_neither_half_of_the_hidden_one(
    client, db, make_worker, auth_cookie
):
    """«Це різні люди» writes both cards, by number and name, on each: one is hidden later."""
    hidden = await make_worker("worker", full_name=NAME)
    seen = await make_worker("worker", full_name="Інша Віра Львівна")
    above = await make_worker("super_admin")
    below = await make_worker("hr")
    marked = await client.post(
        "/api/v1/admin/workers/distinct-pairs",
        json={"a": hidden.id, "b": seen.id},
        headers=auth_cookie(above),
    )
    assert marked.status_code == 200, marked.text
    hidden.is_hidden = True
    await db.commit()

    for path in (PEOPLE, f"/api/v1/admin/worker/{seen.id}/journal"):
        said = {
            reader.id: (await client.get(path, headers=auth_cookie(reader))).text
            for reader in (below, above)
        }
        assert f"№ {hidden.unique_code}" in said[above.id], path
        assert "Позначено як різних людей" in said[below.id], path
        assert hidden.unique_code not in said[below.id], path
        assert "Кравець" not in said[below.id], path


@pytest.mark.parametrize(("card", "copied"), SPACED)
def test_a_doer_and_a_refusal_are_masked_on_the_wire(card, copied):
    mask = FloorMask(to_look_for([card]))
    body = json.dumps({"closed_by": copied}, ensure_ascii=False).encode()
    assert json.loads(mask_body(body, mask, status=200, path="/x")) == {"closed_by": HIDDEN_NAME}
    refused = json.dumps({"detail": f"Стіл тримає {copied}."}, ensure_ascii=False).encode()
    said = json.loads(mask_body(refused, mask, status=409, path="/x"))["detail"]
    assert "Кравець" not in said and HIDDEN_NAME in said


def test_a_name_is_looked_for_as_stored_and_as_written():
    assert to_look_for([f"{NAME} ", None, " ", NAME]) == (f"{NAME} ", NAME)
    assert to_look_for(["Кравець  Устим"]) == ("Кравець  Устим", "Кравець Устим")
    assert StealthMask(names=(NAME,)).author("Кравець Устимко") == "Кравець Устимко"
