"""«ДЛ-1a» (P-159 D2–D5): a duplicate is caught when it is added, and named.

P-158: two registrars entered the same four trainees four hours apart, each
pair «two words» against «three words» with the given name spelt differently,
and the exact-name check let every one through. These tests use invented names
in the plant's shapes; the matcher's own cases live in `test_person_match.py`.

The concurrent case — two registrars at the same second — needs two committed
transactions and lives with the other races in `test_concurrency.py`.
"""

import uuid

import pytest
from sqlalchemy import select

from core.stealth import HIDDEN_NAME
from core.timeutils import now_kyiv
from database.models import AdminActionLog, WorkerJournalEntry

pytestmark = [pytest.mark.asyncio, pytest.mark.db]

REGISTER = "/api/v1/admin/workers"
SIMILAR = "/api/v1/admin/workers/similar"
CARD = "/api/v1/admin/worker/{id}/specialization"


def _surname() -> str:
    """A surname nobody else in the database carries, Cyrillic letters only."""
    letters = "абвгдежзиклмнопрстуфхцчшщ"
    tail = "".join(letters[int(ch, 16) % len(letters)] for ch in uuid.uuid4().hex[:6])
    return f"Тестенко{tail}"


async def _register(client, headers, full_name, **over):
    return await client.post(REGISTER, json={"full_name": full_name, **over}, headers=headers)


async def _journal(db, worker_id):
    db.expunge_all()
    rows = await db.execute(
        select(WorkerJournalEntry)
        .where(WorkerJournalEntry.worker_id == worker_id)
        .order_by(WorkerJournalEntry.id)
    )
    return rows.scalars().all()


async def test_two_words_against_three_with_another_spelling_is_refused_and_named(
    client, make_worker, auth_cookie
):
    """The plant's own shape: the short card first, the full one typed later."""
    foreman = await make_worker("sub_admin")
    surname = _surname()
    short = await _register(client, auth_cookie(foreman), f"{surname} Олександр")
    assert short.status_code == 201, short.text

    full = await _register(client, auth_cookie(foreman), f"{surname} Олесандр Петрович")

    assert full.status_code == 409, full.text
    body = full.json()
    assert body["code"] == "duplicate_name"
    [match] = body["matches"]
    assert match["id"] == short.json()["worker"]["id"]
    assert match["unique_code"] == short.json()["worker"]["unique_code"]
    assert match["kind"] == "likely"
    assert match["archived"] is False
    # Who registered it and when: read off the card's «registration» line.
    assert match["registered_by"] == foreman.full_name
    assert match["registered_at"]
    assert short.json()["worker"]["unique_code"] in body["detail"]


async def test_the_tick_creates_the_card_and_leaves_a_trace(client, db, make_worker, auth_cookie):
    foreman = await make_worker("sub_admin")
    surname = _surname()
    first = await _register(client, auth_cookie(foreman), f"{surname} Наталя")
    assert first.status_code == 201, first.text

    second = await _register(
        client,
        auth_cookie(foreman),
        f"{surname} Наталія Іванівна",
        allow_duplicate_name=True,
    )

    assert second.status_code == 201, second.text
    lines = await _journal(db, second.json()["worker"]["id"])
    trace = [line for line in lines if line.action_type == "other"]
    assert len(trace) == 1
    code = first.json()["worker"]["unique_code"]
    assert trace[0].details.startswith("Додано попри схожість із карткою")
    assert f"№ {code}" in trace[0].details
    logged = await db.execute(
        select(AdminActionLog.description).where(AdminActionLog.description == trace[0].details)
    )
    assert logged.scalars().all() == [trace[0].details]


async def test_a_namesake_with_the_same_full_name_is_same_and_still_creatable(
    client, make_worker, auth_cookie
):
    """Father and son: the matcher cannot tell them apart, so the tick can."""
    foreman = await make_worker("sub_admin")
    name = f"{_surname()} Олег Петрович"
    father = await _register(client, auth_cookie(foreman), name)
    assert father.status_code == 201, father.text

    refused = await _register(client, auth_cookie(foreman), name)
    assert refused.status_code == 409
    assert refused.json()["matches"][0]["kind"] == "same"

    son = await _register(client, auth_cookie(foreman), name, allow_duplicate_name=True)
    assert son.status_code == 201, son.text
    assert son.json()["worker"]["unique_code"] != father.json()["worker"]["unique_code"]


async def test_swapped_order_and_another_apostrophe_are_the_same_name(
    client, make_worker, auth_cookie
):
    foreman = await make_worker("sub_admin")
    surname = _surname()
    first = await _register(client, auth_cookie(foreman), f"{surname} Дар'я")
    assert first.status_code == 201, first.text

    swapped = await _register(client, auth_cookie(foreman), f"Дарʼя {surname}")

    assert swapped.status_code == 409, swapped.text
    assert swapped.json()["matches"][0]["kind"] == "same"


async def test_an_archived_card_is_named_after_the_roster_with_its_reason(
    client, make_worker, auth_cookie
):
    foreman = await make_worker("sub_admin")
    surname = _surname()
    archived = await make_worker(
        full_name=f"{surname} Ірина",
        archived_at=now_kyiv(),
        archive_reason="dismissed",
    )
    working = await make_worker(full_name=f"{surname} Ірина Олегівна", specialization="solderer")

    res = await _register(client, auth_cookie(foreman), f"{surname} Ірина")

    assert res.status_code == 409, res.text
    matches = res.json()["matches"]
    assert [m["id"] for m in matches] == [working.id, archived.id]
    assert matches[0]["archived"] is False
    assert matches[1]["archived"] is True
    assert matches[1]["archive_reason"] == "dismissed"
    assert matches[1]["kind"] == "same"
    assert matches[0]["kind"] == "likely"


async def test_a_hidden_card_is_answered_by_the_sentence_alone(client, make_worker, auth_cookie):
    foreman = await make_worker("sub_admin")
    surname = _surname()
    await make_worker(full_name=f"{surname} Таємний", is_hidden=True)

    res = await _register(client, auth_cookie(foreman), f"{surname} Таємний")

    assert res.status_code == 409, res.text
    body = res.json()
    assert body["code"] == "duplicate_name"
    assert body["matches"] == []
    assert body["detail"] == "Схожа людина вже є в системі"
    assert surname not in body["detail"]

    read = await client.get(
        SIMILAR, params={"name": f"{surname} Таємний"}, headers=auth_cookie(foreman)
    )
    assert read.status_code == 200
    assert read.json()["data"] == {
        "any": True,
        "detail": "Схожа людина вже є в системі",
        "matches": [],
    }


async def test_the_similar_read_answers_while_typing(client, make_worker, auth_cookie):
    foreman = await make_worker("sub_admin")
    surname = _surname()
    person = await make_worker(full_name=f"{surname} Василь Іванович")

    one_word = await client.get(SIMILAR, params={"name": surname}, headers=auth_cookie(foreman))
    two_words = await client.get(
        SIMILAR, params={"name": f"{surname} Василь"}, headers=auth_cookie(foreman)
    )
    itself = await client.get(
        SIMILAR,
        params={"name": f"{surname} Василь", "exclude_id": person.id},
        headers=auth_cookie(foreman),
    )

    assert one_word.json()["data"] == {"any": False, "detail": None, "matches": []}
    data = two_words.json()["data"]
    assert data["any"] is True
    assert [m["id"] for m in data["matches"]] == [person.id]
    assert itself.json()["data"]["matches"] == []


async def test_a_hidden_card_cannot_be_asked_about_by_its_own_id(client, make_worker, auth_cookie):
    """«Ж-15c»: the one id whose answer changes is the id of the hidden person."""
    officer = await make_worker("sub_admin")
    lead = await make_worker("shift_lead")
    surname = _surname()
    hidden = await make_worker(full_name=f"{surname} Таємний", is_hidden=True)

    async def asked(reader, exclude_id: int) -> dict:
        res = await client.get(
            SIMILAR,
            params={"name": f"{surname} Таємний", "exclude_id": exclude_id},
            headers=auth_cookie(reader),
        )
        assert res.status_code == 200, res.text
        return res.json()["data"]

    assert (await asked(officer, 2_000_000_001))["any"] is True
    assert await asked(officer, hidden.id) == await asked(officer, 2_000_000_001)
    # Whoever may open the card renames it, and it does not match itself.
    assert (await asked(lead, hidden.id))["any"] is False


async def test_the_similar_read_is_refused_to_somebody_who_may_not_register(
    client, make_worker, auth_cookie
):
    worker = await make_worker("worker")

    res = await client.get(SIMILAR, params={"name": "Петренко Іван"}, headers=auth_cookie(worker))

    assert res.status_code == 403, res.text


async def test_a_rename_into_a_similar_card_is_asked_the_same_question(
    client, db, make_worker, auth_cookie
):
    """Completing a short name into a full one is how a second card meets the first."""
    hr = await make_worker(role="hr")
    surname = _surname()
    full = await make_worker(full_name=f"{surname} Ігор Миколайович", specialization="solderer")
    short = await make_worker(full_name=f"{surname} І", specialization="solderer")
    await db.commit()

    refused = await client.put(
        CARD.format(id=short.id),
        json={"specialization": "solderer", "full_name": f"{surname} Ігор"},
        headers=auth_cookie(hr),
    )
    assert refused.status_code == 409, refused.text
    assert refused.json()["code"] == "duplicate_name"
    assert [m["id"] for m in refused.json()["matches"]] == [full.id]

    allowed = await client.put(
        CARD.format(id=short.id),
        json={
            "specialization": "solderer",
            "full_name": f"{surname} Ігор",
            "allow_duplicate_name": True,
        },
        headers=auth_cookie(hr),
    )
    assert allowed.status_code == 200, allowed.text
    lines = await _journal(db, short.id)
    assert any(line.details.startswith("Перейменовано попри схожість із карткою") for line in lines)


async def test_a_case_only_correction_is_not_asked(client, db, make_worker, auth_cookie):
    """The folded name did not move, so the question would say nothing new."""
    hr = await make_worker(role="hr")
    surname = _surname()
    await make_worker(full_name=f"{surname} Олена", specialization="solderer")
    twin = await make_worker(full_name=f"{surname.lower()} олена", specialization="solderer")
    await db.commit()

    res = await client.put(
        CARD.format(id=twin.id),
        json={"specialization": "solderer", "full_name": f"{surname} Олена"},
        headers=auth_cookie(hr),
    )

    assert res.status_code == 200, res.text


async def _registered_by(db, card, actor_name):
    """The card's «registration» journal line, written by `actor_name`."""
    db.add(
        WorkerJournalEntry(
            worker_id=card.id,
            actor_name=actor_name,
            action_type="registration",
            details="Зареєстровано",
        )
    )
    await db.flush()


async def _registrar_seen_by(client, viewer, auth_cookie, name):
    res = await client.get(SIMILAR, params={"name": name}, headers=auth_cookie(viewer))
    assert res.status_code == 200, res.text
    [match] = res.json()["data"]["matches"]
    return match["registered_by"]


async def test_a_hidden_registrar_is_masked_below_the_stealth_gate(
    client, db, make_worker, auth_cookie
):
    """M2-21a: the registration line never names a hidden person to a foreman."""
    foreman = await make_worker("sub_admin")
    shift_lead = await make_worker("shift_lead")
    registrar = await make_worker("hr", full_name=f"{_surname()} Прихована", is_hidden=True)
    surname = _surname()
    card = await make_worker(full_name=f"{surname} Василь Іванович")
    await _registered_by(db, card, registrar.full_name)

    below = await _registrar_seen_by(client, foreman, auth_cookie, f"{surname} Василь")
    above = await _registrar_seen_by(client, shift_lead, auth_cookie, f"{surname} Василь")

    assert below == HIDDEN_NAME
    assert above == registrar.full_name

    # The 409 the create route answers carries the same masked line.
    refused = await _register(client, auth_cookie(foreman), f"{surname} Василь")
    assert refused.status_code == 409, refused.text
    assert refused.json()["matches"][0]["registered_by"] == HIDDEN_NAME
    assert registrar.full_name not in refused.text


async def test_an_ordinary_registrar_is_named_to_both_readers(client, db, make_worker, auth_cookie):
    foreman = await make_worker("sub_admin")
    shift_lead = await make_worker("shift_lead")
    registrar = await make_worker("hr", full_name=f"{_surname()} Звичайна")
    surname = _surname()
    card = await make_worker(full_name=f"{surname} Петро Іванович")
    await _registered_by(db, card, registrar.full_name)

    for viewer in (foreman, shift_lead):
        seen = await _registrar_seen_by(client, viewer, auth_cookie, f"{surname} Петро")
        assert seen == registrar.full_name
