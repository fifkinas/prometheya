"""Who is in whose attendance list, and who needs no mark at all.

Two rules, one screen. The owner, 22.08.2026:

    «человеку керівнику или бригадиру самого себя показывать нет смысла»
    «он отправляет звіт и сам становится что он есть»
    «нужно добавить опцию бригадиру в досье, может ли он себя отмечать или нет»

The first has been true in `get_allowed_workers` for a long time; what was
missing was the second — the per-person exception, `workers.can_mark_self`.

The second rule is about management: nobody ticks a director in, so an empty
attendance row for one is the normal state of every single day rather than
something to warn about. `is_management_worker` is what the screens ask, and
since «Ж-1b» (05.09.2026) it reads the BUNDLE and nothing else — through
`management_roles()` rather than a literal tuple, because a director can add a
management bundle at runtime and its wearers must not fall out of the answer.
"""

import pytest

from core.timeutils import today_kyiv
from services.foreman_service import get_allowed_workers
from services.role_service import is_management_worker

pytestmark = pytest.mark.db


async def _open_panel(client, headers):
    resp = await client.get("/api/v1/foreman/shift/current", headers=headers)
    assert resp.status_code == 200, resp.text
    return resp.json()


async def _mark_present(client, headers, shift_id, worker_id):
    return await client.put(
        f"/api/v1/foreman/shift/{shift_id}/attendance/{worker_id}",
        headers=headers,
        json={"is_present": True, "hours": 8, "minutes": 0},
    )


# --------------------------------------------------------------- can_mark_self


async def test_a_foreman_is_not_in_his_own_list(db, make_worker):
    foreman = await make_worker("sub_admin", specialization="sub_admin")
    mate = await make_worker("worker")

    roster = {w.id for w in await get_allowed_workers(db, foreman)}

    assert foreman.id not in roster
    assert mate.id in roster


async def test_the_dossier_switch_puts_him_in_his_own_list(db, make_worker):
    foreman = await make_worker("sub_admin", specialization="sub_admin", can_mark_self=True)

    roster = {w.id for w in await get_allowed_workers(db, foreman)}

    assert foreman.id in roster


async def test_the_switch_is_off_unless_somebody_turns_it_on(db, make_worker):
    """The column landed on a plant that was already running, so its default
    has to be the behaviour of the day before: nobody marks themselves."""
    foreman = await make_worker("sub_admin", specialization="sub_admin")
    assert bool(foreman.can_mark_self) is False


async def test_a_forged_worker_id_cannot_beat_the_rule(client, make_worker, auth_cookie):
    """The list is not the guard — this is. The write route takes `worker_id`
    from the URL, and `assert_worker_on_roster` is built on the very same
    function, so editing the id in the request buys nothing."""
    foreman = await make_worker("sub_admin", specialization="sub_admin")
    headers = auth_cookie(foreman)
    shift_id = (await _open_panel(client, headers))["shift_id"]

    resp = await _mark_present(client, headers, shift_id, foreman.id)

    assert resp.status_code == 403, resp.text


async def test_the_switch_opens_the_write_route_too(client, make_worker, auth_cookie):
    foreman = await make_worker("sub_admin", specialization="sub_admin", can_mark_self=True)
    headers = auth_cookie(foreman)
    shift_id = (await _open_panel(client, headers))["shift_id"]

    resp = await _mark_present(client, headers, shift_id, foreman.id)

    assert resp.status_code == 200, resp.text


async def test_the_switch_is_saved_from_the_dossier(db, client, make_worker, auth_cookie):
    director = await make_worker("super_admin", specialization="director")
    foreman = await make_worker("sub_admin", specialization="sub_admin")

    resp = await client.put(
        f"/api/v1/admin/worker/{foreman.id}/specialization",
        headers=auth_cookie(director),
        json={"specialization": "sub_admin", "can_mark_self": True},
    )

    assert resp.status_code == 200, resp.text
    await db.refresh(foreman)
    assert foreman.can_mark_self is True


async def test_a_payload_without_the_flag_leaves_it_alone(db, client, make_worker, auth_cookie):
    """The flags' contract: an absent key means «не чіпати». A contacts-only
    save from another screen must not quietly switch somebody back off."""
    director = await make_worker("super_admin", specialization="director")
    foreman = await make_worker("sub_admin", specialization="sub_admin", can_mark_self=True)

    resp = await client.put(
        f"/api/v1/admin/worker/{foreman.id}/specialization",
        headers=auth_cookie(director),
        json={"specialization": "sub_admin", "phone": "+380501112233"},
    )

    assert resp.status_code == 200, resp.text
    await db.refresh(foreman)
    assert foreman.can_mark_self is True


# ------------------------------------------------------------- is_management


async def test_management_is_read_from_the_bundle_and_from_nothing_else(db, make_worker):
    """The post column has stopped being a second answer to the question.

    It used to be one, and the reason was real: «director» and «shift_supervisor»
    were job titles «Довідник посад» had no row for, so for two people the only
    record of their authority was a string in `workers.specialization`. «Ж-1b»
    (05.09.2026) made both ordinary dictionary rows with their own `post_{id}`
    bundles, and since D1 every post hands its holder a bundle — so the second
    reading was dropped.

    The third case below is the deliberate consequence of dropping it, asserted
    here once because it is the one thing that changed for existing data: a
    person on the «Працівник» bundle whose post string still says
    'shift_supervisor' is NOT management. On the plant nobody is in that state
    — the migration is guarded on the bundle as well as the post, and the two
    real holders wore full authority — but a row put there by hand, or a post
    string typed before the dictionary existed, now reads as what it is: a job
    title, not a grant. Reading authority out of free text a director may
    rename was one rename away from being wrong in both directions.
    """
    by_bundle = await make_worker("super_admin", specialization="solderer")
    by_new_bundle = await make_worker("shift_lead", specialization="shift_supervisor")
    post_string_only = await make_worker("worker", specialization="shift_supervisor")
    plain = await make_worker("worker", specialization="solderer")

    assert is_management_worker(by_bundle) is True
    assert is_management_worker(by_new_bundle) is True
    assert is_management_worker(post_string_only) is False
    assert is_management_worker(plain) is False


async def test_the_roster_says_who_needs_no_mark(client, make_worker, auth_cookie):
    """The tablet used to decide this from a hardcoded list of posts, so a post
    the director invented this morning was never in it. The answer ships with
    the roster now."""
    foreman = await make_worker("sub_admin", specialization="sub_admin")
    director = await make_worker("super_admin", specialization="director")
    mate = await make_worker("worker", full_name="Абрамчук Ольга")

    resp = await client.get("/api/v1/foreman/workers", headers=auth_cookie(foreman))

    assert resp.status_code == 200, resp.text
    flags = {row["id"]: row["is_management"] for row in resp.json()}
    assert flags[director.id] is True
    assert flags[mate.id] is False


async def test_management_stays_in_the_roster(client, make_worker, auth_cookie):
    """Decision of 2026-08, restated here because this batch changes how they
    are DRAWN and must not quietly change who is on the list: a director is
    still somebody a foreman can mark, he is simply not warned about."""
    foreman = await make_worker("sub_admin", specialization="sub_admin")
    director = await make_worker("super_admin", specialization="director")
    headers = auth_cookie(foreman)
    shift_id = (await _open_panel(client, headers))["shift_id"]

    resp = await _mark_present(client, headers, shift_id, director.id)

    assert resp.status_code == 200, resp.text


async def test_the_roster_holds_its_order_across_the_day(db, make_worker, make_shift):
    """The same guarantee as test_worker_order, asserted here against the two
    flags this file is about: neither of them is allowed to reorder anybody."""
    foreman = await make_worker("sub_admin", specialization="sub_admin")
    await make_worker("super_admin", specialization="director", full_name="Яременко Іван")
    await make_worker("worker", full_name="Іваненко Петро")
    await make_worker("worker", full_name="Абрамчук Ольга", can_mark_self=True)

    before = [w.id for w in await get_allowed_workers(db, foreman)]
    await make_shift(foreman, date=today_kyiv())
    after = [w.id for w in await get_allowed_workers(db, foreman)]

    assert before == after
