"""The person card's one read («Р-27» pass 3): who may open whose card, and which keys.

The rule is the roster's and nothing else: yourself, or a person
`get_allowed_workers` puts on your list — the list «Явка» draws and every
attendance write is checked against. A senior welder's card reach is his
welders; a solderer is a stranger to him and is refused in words. The
director's roster is the floor, so his reach is everyone. Rates need «Оплати»
(EXPORT_SALARY), the journal its own right, and money is a JSON number, never
a Decimal string (invariant 5).

Nothing here reaches api.telegram.org: the suite's autouse stub holds.
"""

import pytest

from database.models import Worker
from services import worker_journal

pytestmark = pytest.mark.asyncio

ME = "/api/v1/people/me/profile"


def card(worker: Worker) -> str:
    return f"/api/v1/people/{worker.id}/profile"


async def test_your_own_card_carries_your_rate_month_and_badge(client, make_worker, auth_cookie):
    welder = await make_worker("worker", specialization="welder", full_name="Петренко Олена")

    resp = await client.get(ME, headers=auth_cookie(welder))

    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["person"]["id"] == welder.id
    assert data["person"]["is_self"] is True
    assert data["person"]["tab_no"] == welder.unique_code
    # The phone's own rate and month, as the «Оплата» card shows them.
    assert data["rates"] is not None and len(data["rates"]) == 1
    assert data["month"] is not None and data["month"]["shifts"] == 0
    assert data["badge"]["available"] is True
    # A worker holds VIEW_OWN_LOGS: his own journal, empty on a fresh card.
    assert data["journal"] == []
    # Nothing scanned today: the day is not drawn at all.
    assert data["today"] is None


async def test_your_own_id_is_the_same_card_as_me(client, make_worker, auth_cookie):
    welder = await make_worker("worker", specialization="welder")

    resp = await client.get(card(welder), headers=auth_cookie(welder))

    assert resp.status_code == 200, resp.text
    assert resp.json()["person"]["is_self"] is True


async def test_a_senior_opens_a_person_on_his_roster(client, make_worker, auth_cookie):
    senior = await make_worker("senior", specialization="senior_welder")
    welder = await make_worker("worker", specialization="welder", full_name="Бондаренко Ігор")

    resp = await client.get(card(welder), headers=auth_cookie(senior))

    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["person"]["full_name"] == "Бондаренко Ігор"
    assert data["person"]["is_self"] is False
    # Another person's month and badge code are nobody else's to see.
    assert data["month"] is None
    assert data["badge"]["available"] is False


async def test_a_senior_is_refused_a_stranger_in_words(client, make_worker, auth_cookie):
    senior = await make_worker("senior", specialization="senior_welder")
    solderer = await make_worker("worker", specialization="solderer")

    resp = await client.get(card(solderer), headers=auth_cookie(senior))

    assert resp.status_code == 403
    assert resp.json()["detail"] == "Ця людина не у вашому списку"


async def test_a_worker_has_no_roster_and_opens_nobody_else(client, make_worker, auth_cookie):
    # Without the gate a plain worker's «roster» would read as the whole plant.
    worker = await make_worker("worker", specialization="welder")
    other = await make_worker("worker", specialization="welder")

    resp = await client.get(card(other), headers=auth_cookie(worker))

    assert resp.status_code == 403
    assert resp.json()["detail"] == "Ця людина не у вашому списку"


async def test_rates_and_journal_are_null_without_their_rights(client, make_worker, auth_cookie):
    senior = await make_worker("senior", specialization="senior_welder")
    welder = await make_worker("worker", specialization="welder")

    data = (await client.get(card(welder), headers=auth_cookie(senior))).json()

    # A senior holds neither EXPORT_SALARY nor VIEW_ACTION_LOGS.
    assert data["rates"] is None
    assert data["journal"] is None


async def test_the_director_sees_everyone_with_rates_and_journal(
    client, db, make_worker, auth_cookie
):
    director = await make_worker("super_admin", specialization="director")
    welder = await make_worker("worker", specialization="welder")
    solderer = await make_worker("worker", specialization="solderer")
    worker_journal.record(
        db,
        worker_id=solderer.id,
        actor_name=director.full_name,
        action_type="post",
        details="Посаду змінено: Зварник → Паяльник",
    )
    await db.flush()

    for person in (welder, solderer):
        resp = await client.get(card(person), headers=auth_cookie(director))
        assert resp.status_code == 200, resp.text

    data = (await client.get(card(solderer), headers=auth_cookie(director))).json()
    assert data["rates"] is not None
    assert data["page"] is True
    assert [line["text"] for line in data["journal"]] == ["Посаду змінено: Зварник → Паяльник"]


async def test_money_is_a_number_not_a_decimal_string(client, make_worker, auth_cookie):
    director = await make_worker("super_admin", specialization="director")
    welder = await make_worker("worker", specialization="welder")

    rate = (await client.get(card(welder), headers=auth_cookie(director))).json()["rates"][0]
    own = (await client.get(ME, headers=auth_cookie(welder))).json()

    assert isinstance(rate["hourly"], int | float) and not isinstance(rate["hourly"], bool)
    assert rate["hourly"] > 0
    assert isinstance(own["month"]["total"], int | float)


async def test_the_journal_is_the_newest_three(client, db, make_worker, auth_cookie):
    director = await make_worker("super_admin", specialization="director")
    welder = await make_worker("worker", specialization="welder")
    for n in range(5):
        worker_journal.record(
            db,
            worker_id=welder.id,
            actor_name=director.full_name,
            action_type="other",
            details=f"Запис {n}",
        )
        await db.flush()

    data = (await client.get(card(welder), headers=auth_cookie(director))).json()

    assert len(data["journal"]) == 3


async def test_the_card_names_the_foreman_whose_shift_marked_the_person(
    client, make_worker, auth_cookie
):
    senior = await make_worker("senior", specialization="senior_welder", full_name="Бондар Василь")
    welder = await make_worker("worker", specialization="welder")
    shift = await client.get("/api/v1/foreman/shift/current", headers=auth_cookie(senior))
    assert shift.status_code == 200, shift.text
    marked = await client.put(
        f"/api/v1/foreman/shift/{shift.json()['shift_id']}/attendance/{welder.id}",
        headers=auth_cookie(senior),
        json={"is_present": True, "hours": 8, "minutes": 30},
    )
    assert marked.status_code == 200, marked.text

    data = (await client.get(card(welder), headers=auth_cookie(senior))).json()

    assert data["person"]["foreman"] == {"id": senior.id, "full_name": "Бондар Василь"}
