"""The person card's one read («Р-27» pass 3): who may open whose card, and which keys.

The rule is the roster's and nothing else: yourself, or a person
`get_allowed_workers` puts on your list — the list «Явка» draws and every
attendance write is checked against. A senior welder's card reach is his
welders; a solderer is a stranger to him and is refused in words. The
director's roster is the floor, so his reach is everyone. Since «Р-27k» a
person off the floor (archived, hidden, a first day ahead, an outside partner)
opens for a viewer who already sees that kind of person in a list, one right
per reason, and every refusal is one sentence and one status. Rates need «Оплати»
(EXPORT_SALARY), the journal its own right, and money is a JSON number, never
a Decimal string (invariant 5).

Nothing here reaches api.telegram.org: the suite's autouse stub holds.
"""

from datetime import datetime, timedelta

import pytest
import pytest_asyncio
from sqlalchemy import text

from core.permissions import Permission
from core.role_registry import refresh_roles
from core.timeutils import KYIV_TZ, now_kyiv, today_kyiv
from database.models import Worker
from services import worker_journal

pytestmark = pytest.mark.asyncio

ME = "/api/v1/people/me/profile"

# The one refusal for every cause («Р-27k»), word for word.
REFUSAL = (
    "Цієї людини немає у вашому списку явки, тому її картка вам недоступна. "
    "Її бачить той, хто веде її зміну, і керівник зміни."
)

# An id no row holds: its refusal is the yardstick for every other one.
NOBODY = "/api/v1/people/987654321/profile"

# Archived just after a Kyiv midnight, when UTC still says the 12th: «since»
# must be the Kyiv date.
ARCHIVED_AT = datetime(2026, 11, 13, 0, 30, tzinfo=KYIV_TZ)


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
    # One's own card is never off the roster.
    assert data["off_roster"] is None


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
    # The roster door: no status line, and the keys it always had.
    assert data["off_roster"] is None
    assert set(data) == {
        "person",
        "badge",
        "page",
        "off_roster",
        "today",
        "rates",
        "month",
        "journal",
    }


async def test_a_senior_is_refused_a_stranger_in_words(client, make_worker, auth_cookie):
    senior = await make_worker("senior", specialization="senior_welder")
    solderer = await make_worker("worker", specialization="solderer")

    resp = await client.get(card(solderer), headers=auth_cookie(senior))

    assert resp.status_code == 403
    assert resp.json()["detail"] == REFUSAL


async def test_a_worker_has_no_roster_and_opens_nobody_else(client, make_worker, auth_cookie):
    # Without the gate a plain worker's «roster» would read as the whole plant.
    worker = await make_worker("worker", specialization="welder")
    other = await make_worker("worker", specialization="welder")

    resp = await client.get(card(other), headers=auth_cookie(worker))

    assert resp.status_code == 403
    assert resp.json()["detail"] == REFUSAL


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


# ---------------------------------------------------------------------------
# «Р-27k»: the third door — off the floor, decided per reason
# ---------------------------------------------------------------------------


@pytest_asyncio.fixture
async def partner_bundle(db) -> str:
    """The order partner's bundle as the migration left it, live in the registry."""
    code = (
        await db.execute(
            text("SELECT default_role_code FROM specializations WHERE code = 'order_manager'")
        )
    ).scalar_one()
    await refresh_roles(db)
    return code


async def refused_like_nobody(client, url: str, headers: dict) -> None:
    """The refusal is the one a missing id gets: the same status, the same body."""
    resp = await client.get(url, headers=headers)
    nobody = await client.get(NOBODY, headers=headers)
    assert resp.status_code == nobody.status_code == 403
    assert resp.json() == nobody.json() == {"detail": REFUSAL}


async def test_an_archived_person_opens_with_archive_workers(client, make_worker, auth_cookie):
    foreman = await make_worker("sub_admin", specialization="foreman")
    leaver = await make_worker(
        "worker", specialization="welder", full_name="Мельник Тарас", archived_at=ARCHIVED_AT
    )

    resp = await client.get(card(leaver), headers=auth_cookie(foreman))

    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["person"]["full_name"] == "Мельник Тарас"
    # The Kyiv date of the archive, not UTC's 12th.
    assert data["off_roster"] == {
        "reason": "archived",
        "since": "2026-11-13",
        "archive_reason": None,
    }
    # Nobody leads a leaver's day: no day block, no table.
    assert data["today"] is None
    assert data["person"]["table"] is None
    # The other keys keep their own rights: a foreman holds neither.
    assert data["rates"] is None
    assert data["journal"] is None
    assert data["month"] is None
    assert data["badge"]["available"] is False


async def test_an_archived_person_is_refused_without_archive_workers(
    client, make_worker, auth_cookie
):
    foreman = await make_worker(
        "sub_admin",
        specialization="foreman",
        revoked_permissions=[Permission.ARCHIVE_WORKERS.value],
    )
    leaver = await make_worker("worker", specialization="welder", archived_at=ARCHIVED_AT)

    await refused_like_nobody(client, card(leaver), auth_cookie(foreman))


async def test_a_hidden_person_opens_for_the_shift_lead(client, make_worker, auth_cookie):
    shift_lead = await make_worker("shift_lead", specialization="shift_supervisor")
    hidden = await make_worker("worker", specialization="welder", is_hidden=True)

    resp = await client.get(card(hidden), headers=auth_cookie(shift_lead))

    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["off_roster"] == {"reason": "hidden", "since": None, "archive_reason": None}
    assert data["today"] is None
    # The shift lead holds «Оплати» and the journal's right: both stay filled.
    assert data["rates"] is not None
    assert data["journal"] == []


async def test_a_hidden_person_is_refused_below_supervisor_rank_like_nobody(
    client, make_worker, auth_cookie
):
    # The foreman holds VIEW_ALL_LOGS, but at rank 3: the stealth papers are
    # not his, and the refusal must not tell him the person exists.
    foreman = await make_worker("sub_admin", specialization="foreman")
    hidden = await make_worker("worker", specialization="welder", is_hidden=True)

    await refused_like_nobody(client, card(hidden), auth_cookie(foreman))


async def test_a_hidden_person_is_refused_at_rank_without_view_all_logs(
    client, make_worker, auth_cookie
):
    shift_lead = await make_worker(
        "shift_lead",
        specialization="shift_supervisor",
        revoked_permissions=[Permission.VIEW_ALL_LOGS.value],
    )
    hidden = await make_worker("worker", specialization="welder", is_hidden=True)

    await refused_like_nobody(client, card(hidden), auth_cookie(shift_lead))


async def test_archived_and_hidden_needs_both_rights(client, make_worker, auth_cookie):
    shift_lead = await make_worker("shift_lead", specialization="shift_supervisor")
    shift_lead_no_archive = await make_worker(
        "shift_lead",
        specialization="shift_supervisor",
        revoked_permissions=[Permission.ARCHIVE_WORKERS.value],
    )
    foreman = await make_worker("sub_admin", specialization="foreman")
    both = await make_worker(
        "worker", specialization="welder", is_hidden=True, archived_at=ARCHIVED_AT
    )

    resp = await client.get(card(both), headers=auth_cookie(shift_lead))
    assert resp.status_code == 200, resp.text
    # Archived goes first in the line the card draws.
    assert resp.json()["off_roster"] == {
        "reason": "archived",
        "since": "2026-11-13",
        "archive_reason": None,
    }

    # Hidden without the archive right; archive right without the rank.
    await refused_like_nobody(client, card(both), auth_cookie(shift_lead_no_archive))
    await refused_like_nobody(client, card(both), auth_cookie(foreman))


async def test_a_first_day_ahead_opens_with_view_all_logs(client, make_worker, auth_cookie):
    foreman = await make_worker("sub_admin", specialization="foreman")
    starts = today_kyiv() + timedelta(days=4)
    hire = await make_worker("worker", specialization="welder", starts_on=starts)

    resp = await client.get(card(hire), headers=auth_cookie(foreman))

    assert resp.status_code == 200, resp.text
    assert resp.json()["off_roster"] == {
        "reason": "not_started",
        "since": starts.isoformat(),
        "archive_reason": None,
    }
    assert resp.json()["today"] is None


async def test_a_future_hire_waiting_in_the_archive_is_not_started_not_archived(
    client, make_worker, auth_cookie
):
    # Variant 2 (27.08.2026): a hire entered early waits in the archive with
    # no reason. He is «перший день», and the archive right is not asked.
    foreman = await make_worker(
        "sub_admin",
        specialization="foreman",
        revoked_permissions=[Permission.ARCHIVE_WORKERS.value],
    )
    starts = today_kyiv() + timedelta(days=6)
    hire = await make_worker(
        "worker", specialization="welder", starts_on=starts, archived_at=now_kyiv()
    )

    resp = await client.get(card(hire), headers=auth_cookie(foreman))

    assert resp.status_code == 200, resp.text
    assert resp.json()["off_roster"] == {
        "reason": "not_started",
        "since": starts.isoformat(),
        "archive_reason": None,
    }


async def test_a_first_day_ahead_is_refused_without_view_all_logs(client, make_worker, auth_cookie):
    senior = await make_worker("senior", specialization="senior_welder")
    hire = await make_worker(
        "worker", specialization="welder", starts_on=today_kyiv() + timedelta(days=4)
    )

    await refused_like_nobody(client, card(hire), auth_cookie(senior))


async def test_an_outside_partner_opens_with_view_all_logs(
    client, make_worker, auth_cookie, partner_bundle
):
    foreman = await make_worker("sub_admin", specialization="foreman")
    partner = await make_worker(
        partner_bundle,
        specialization="order_manager",
        full_name="Партнер Із Дніпра",
        tg_chat_id="1000000",
    )

    resp = await client.get(card(partner), headers=auth_cookie(foreman))

    assert resp.status_code == 200, resp.text
    assert resp.json()["off_roster"] == {"reason": "partner", "since": None, "archive_reason": None}
    assert resp.json()["today"] is None


async def test_an_outside_partner_is_refused_without_view_all_logs(
    client, make_worker, auth_cookie, partner_bundle
):
    senior = await make_worker("senior", specialization="senior_welder")
    partner = await make_worker(
        partner_bundle, specialization="order_manager", tg_chat_id="1000001"
    )

    await refused_like_nobody(client, card(partner), auth_cookie(senior))


async def test_without_submit_reports_an_archived_card_stays_refused(
    client, make_worker, auth_cookie
):
    # HR holds ARCHIVE_WORKERS and VIEW_ALL_LOGS, but not SUBMIT_REPORTS: the
    # gate stands in front of the third door too.
    hr = await make_worker("hr", specialization="hr_manager")
    leaver = await make_worker("worker", specialization="welder", archived_at=ARCHIVED_AT)

    await refused_like_nobody(client, card(leaver), auth_cookie(hr))


async def test_on_the_floor_outside_the_trade_is_still_refused_like_nobody(
    client, make_worker, auth_cookie
):
    # No reason to be off the floor, so the third door has nothing to open.
    senior = await make_worker("senior", specialization="senior_welder")
    solderer = await make_worker("worker", specialization="solderer")

    await refused_like_nobody(client, card(solderer), auth_cookie(senior))


async def test_a_failed_trainee_carries_his_archive_reason(client, make_worker, auth_cookie):
    # «К-N16b»: the same reason and right as any archived person, but the
    # screen must be able to say «Не пройшов стажування» instead of «архів».
    foreman = await make_worker("sub_admin", specialization="foreman")
    trainee = await make_worker(
        "worker",
        specialization="welder",
        archived_at=ARCHIVED_AT,
        archive_reason="internship_failed",
    )

    resp = await client.get(card(trainee), headers=auth_cookie(foreman))

    assert resp.status_code == 200, resp.text
    assert resp.json()["off_roster"] == {
        "reason": "archived",
        "since": "2026-11-13",
        "archive_reason": "internship_failed",
    }
    # Nobody leads the day of a person off the floor.
    assert resp.json()["person"]["foreman"] is None


@pytest.mark.parametrize("worker_id", [2**31, 2**63, 0, -5])
async def test_an_id_no_row_can_hold_is_refused_like_nobody(
    client, make_worker, auth_cookie, worker_id
):
    # Bound into SQL, 2**31 would overflow int4 into a 500.
    director = await make_worker("super_admin", specialization="director")

    await refused_like_nobody(client, f"/api/v1/people/{worker_id}/profile", auth_cookie(director))
