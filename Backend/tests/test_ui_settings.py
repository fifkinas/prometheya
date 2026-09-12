"""Settings that belong to a person rather than to a browser.

The owner, 29.08.2026, on the green-and-red wash behind the roster cards: it
should be possible to turn it off, and the settings screen should be reachable
from the foreman's panel as well as the control panel. The switch is per
account, which is the part these tests pin — a preference kept in
`localStorage` would be back to green on the next computer, and that is the
defect batch «Д6» has just finished removing from the payroll rates.

What is NOT here is the theme. That one stays per browser on purpose: daylight
in the office and a dark shop floor are two different rooms, not two opinions.
"""

import pytest
import pytest_asyncio

from database.models import WorkerUiSettings
from services import ui_settings

pytestmark = [pytest.mark.asyncio, pytest.mark.db]

SETTINGS = "/api/v1/auth/ui-settings"
SESSION = "/api/v1/foreman/check-session"


def expected(**moved: bool) -> dict[str, bool]:
    """The whole answer, with these switches moved off their shipped value.

    Written out rather than asserted key by key: the contract is that every
    setting comes back on every answer, so a switch that quietly stopped being
    reported would still pass a test that only looked at the one it moved.
    """
    return {**ui_settings.DEFAULTS, **moved}


@pytest_asyncio.fixture(autouse=True)
async def fresh_redis_connections():
    """See test_worker_sessions.py: the save route goes through the rate
    limiter, so this file dirties the module-level pool — and the next file
    alphabetically, test_unified_login.py, would open on connections bound to a
    closed loop."""
    from core.redis_client import redis_client

    await redis_client.connection_pool.disconnect()
    yield
    await redis_client.connection_pool.disconnect()


async def test_an_account_that_never_opened_the_tab_gets_the_shipped_answer(
    client, make_worker, auth_cookie
):
    """No row is the ordinary state, not an error state.

    Nothing seeds this table — a row appears the first time somebody moves a
    switch — so the session check has to answer for every account in the plant
    without one.
    """
    boss = await make_worker("super_admin", tg_chat_id="6200001")

    answer = await client.get(SESSION, headers=auth_cookie(boss))

    assert answer.status_code == 200, answer.text
    assert answer.json()["ui_settings"] == expected()


async def test_the_switch_survives_the_browser_it_was_flipped_in(client, make_worker, auth_cookie):
    boss = await make_worker("super_admin", tg_chat_id="6200002")

    saved = await client.put(
        SETTINGS, json={"show_employment_tint": False}, headers=auth_cookie(boss)
    )
    assert saved.status_code == 200, saved.text
    assert saved.json()["ui_settings"] == expected(show_employment_tint=False)

    # A different request with a different cookie — which is what the second
    # computer in the office is.
    read = await client.get(SESSION, headers=auth_cookie(boss))
    assert read.json()["ui_settings"] == expected(show_employment_tint=False)


async def test_one_persons_answer_is_not_everybodys(client, make_worker, auth_cookie):
    boss = await make_worker("super_admin", tg_chat_id="6200003")
    kadry = await make_worker("hr", tg_chat_id="6200004")

    await client.put(SETTINGS, json={"show_employment_tint": False}, headers=auth_cookie(boss))

    theirs = await client.get(SESSION, headers=auth_cookie(kadry))
    assert theirs.json()["ui_settings"] == expected()


async def test_saving_twice_writes_one_row_and_the_second_answer_wins(db, make_worker):
    """The upsert, from both directions: no row, then a row."""
    person = await make_worker("sub_admin", tg_chat_id="6200005")

    first = await ui_settings.save(db, person.id, show_employment_tint=False)
    second = await ui_settings.save(db, person.id, show_employment_tint=True)
    await db.flush()

    assert first == expected(show_employment_tint=False)
    assert second == expected()
    rows = (await db.execute(WorkerUiSettings.__table__.select())).fetchall()
    assert len(rows) == 1


async def test_a_switch_the_request_did_not_name_is_left_alone(db, make_worker):
    """`None` is «не чіпати», not «false».

    There is one setting today and there will be several, saved by whichever
    card the person is looking at. A save that reset the switches it never drew
    would be a settings screen that undoes itself.
    """
    person = await make_worker("sub_admin", tg_chat_id="6200006")
    await ui_settings.save(db, person.id, show_employment_tint=False)

    unchanged = await ui_settings.save(db, person.id, show_employment_tint=None)

    assert unchanged == expected(show_employment_tint=False)


async def test_nobody_signed_out_may_set_anything(client):
    refused = await client.put(SETTINGS, json={"show_employment_tint": False})

    assert refused.status_code == 401


async def test_a_line_worker_may_set_their_own(client, make_worker, auth_cookie):
    """Self-scoped, so no permission gate: this is somebody's own screen.

    The same reasoning as «Пристрої» beside it — a worker with no rights at all
    still owns the answer to how their phone looks.
    """
    worker = await make_worker("worker")

    saved = await client.put(
        SETTINGS, json={"show_employment_tint": False}, headers=auth_cookie(worker)
    )

    assert saved.status_code == 200, saved.text
    assert saved.json()["ui_settings"] == expected(show_employment_tint=False)


async def test_the_roster_switches_reach_the_next_tablet_the_same_person_opens(
    client, make_worker, auth_cookie
):
    """«К-N11» (owner, 11.09.2026): the choice belongs to the foreman.

    The tab used to keep it in the browser, so the tablet at the next bench
    opened on whatever the last foreman had left switched off — and a reload
    undid what this one had just chosen. The second request here IS the second
    tablet: a different call, the same account.
    """
    foreman = await make_worker("sub_admin", tg_chat_id="6200007")

    saved = await client.put(SETTINGS, json={"show_absent": False}, headers=auth_cookie(foreman))

    assert saved.status_code == 200, saved.text
    assert saved.json()["ui_settings"] == expected(show_absent=False)

    read = await client.get(SESSION, headers=auth_cookie(foreman))
    assert read.json()["ui_settings"] == expected(show_absent=False)


async def test_the_two_lists_are_saved_one_switch_at_a_time(db, make_worker):
    """The tab sends only the switch that moved, and the other has to survive.

    Both lists off is a legal state — the tab draws «Обидва списки вимкнено»
    and says how to get people back — so «false» here can never be read as
    «this key was not sent».
    """
    person = await make_worker("sub_admin", tg_chat_id="6200008")

    await ui_settings.save(db, person.id, show_absent=False)
    both = await ui_settings.save(db, person.id, show_present=False)

    assert both == expected(show_present=False, show_absent=False)


async def test_deleting_the_person_takes_their_settings_with_them(db, make_worker):
    """CASCADE, because the row is a preference and not a record of anything.

    Nothing else in the schema points at it, so an orphan here would be a row
    the plant keeps for ever about somebody who has left.
    """
    person = await make_worker("worker")
    await ui_settings.save(db, person.id, show_employment_tint=False)
    await db.flush()

    await db.delete(person)
    await db.flush()

    left = (await db.execute(WorkerUiSettings.__table__.select())).fetchall()
    assert left == []
