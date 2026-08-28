"""A post change answers with the rights question instead of ignoring it.

«Довідник посад» has always stored a default bundle per post, and until
26.08.2026 exactly one caller read it: registration. Move somebody onto
«Бригадир» afterwards and the dictionary said foreman while the account kept
«Працівник» (audit M-3). Applying the bundle silently was the other wrong
answer — a post edit is not a rights edit — so the save now RETURNS the
question (`role_suggestion`) and changes nothing by itself. The panel asks it;
yes goes through the ordinary role change with its ladder checks, its session
revocation and its journal line.

Nothing is offered the asker could not carry out: the same refusals
`set_worker_role` would raise are checked in advance, and a suggestion that
would end in a 403 is simply not made.
"""

import pytest
from sqlalchemy import select, update

from database.models import Specialization, Worker

pytestmark = pytest.mark.db


async def _make_foreman_post(db, code: str = "group_leader") -> None:
    """Point a seeded post's default bundle at «Бригадир», like the dictionary
    editor does — the seed itself defaults everything to «Працівник»."""
    await db.execute(
        update(Specialization)
        .where(Specialization.code == code)
        .values(default_role_code="sub_admin")
    )
    await db.flush()


def _save(spec_code: str) -> dict:
    return {"specialization": spec_code, "is_hidden": False}


async def test_moving_onto_a_foreman_post_returns_the_question(
    db, client, make_worker, auth_cookie
):
    await _make_foreman_post(db)
    boss = await make_worker("super_admin")
    worker = await make_worker("worker", specialization="solderer")

    res = await client.put(
        f"/api/v1/admin/worker/{worker.id}/specialization",
        headers=auth_cookie(boss),
        json=_save("group_leader"),
    )

    assert res.status_code == 200, res.text
    suggestion = res.json()["data"]["role_suggestion"]
    assert suggestion is not None
    assert suggestion["role_code"] == "sub_admin"
    assert suggestion["current_role_code"] == "worker"
    # Labels ship with the codes so the dialog can be a sentence, not a lookup.
    assert suggestion["role_label"] and suggestion["spec_label"]


async def test_the_question_grants_nothing_by_itself(db, client, make_worker, auth_cookie):
    """The save is a post edit and stays one: the account's bundle must be
    exactly what it was until somebody answers yes through the role route."""
    await _make_foreman_post(db)
    boss = await make_worker("super_admin")
    worker = await make_worker("worker", specialization="solderer")

    res = await client.put(
        f"/api/v1/admin/worker/{worker.id}/specialization",
        headers=auth_cookie(boss),
        json=_save("group_leader"),
    )

    assert res.status_code == 200, res.text
    fresh = (await db.execute(select(Worker).where(Worker.id == worker.id))).scalar_one()
    assert fresh.specialization == "group_leader", "посаду збережено"
    assert fresh.system_role == "worker", "а права — ні, без окремого «так»"


async def test_no_question_when_the_rights_already_match(db, client, make_worker, auth_cookie):
    await _make_foreman_post(db)
    boss = await make_worker("super_admin")
    foreman = await make_worker("sub_admin", specialization="sub_admin")

    res = await client.put(
        f"/api/v1/admin/worker/{foreman.id}/specialization",
        headers=auth_cookie(boss),
        json=_save("group_leader"),
    )

    assert res.status_code == 200, res.text
    assert res.json()["data"]["role_suggestion"] is None


async def test_no_question_when_the_post_did_not_change(db, client, make_worker, auth_cookie):
    """A contacts-only save carries the post back unchanged; re-asking the
    rights question on every phone edit would train people to dismiss it."""
    await _make_foreman_post(db)
    boss = await make_worker("super_admin")
    worker = await make_worker("worker", specialization="group_leader")

    res = await client.put(
        f"/api/v1/admin/worker/{worker.id}/specialization",
        headers=auth_cookie(boss),
        json={**_save("group_leader"), "phone": "+380501112233"},
    )

    assert res.status_code == 200, res.text
    assert res.json()["data"]["role_suggestion"] is None


async def test_nobody_is_offered_their_own_promotion(db, client, make_worker, auth_cookie):
    """The self-change refusal, asked in advance: a director editing their own
    card must not be handed a button set_worker_role would refuse."""
    await _make_foreman_post(db)
    boss = await make_worker("super_admin")

    res = await client.put(
        f"/api/v1/admin/worker/{boss.id}/specialization",
        headers=auth_cookie(boss),
        json=_save("group_leader"),
    )

    assert res.status_code == 200, res.text
    assert res.json()["data"]["role_suggestion"] is None


async def test_the_senior_trades_are_offered_the_senior_bundle(
    db, client, make_worker, auth_cookie
):
    """The two posts whose default cannot live in the dictionary at all.

    `assert_usable_as_post_default` refuses a long-session bundle as a post's
    default, and rightly: registering a new hire straight onto one would mint
    an account that cannot sign in, because a password role with no Telegram is
    answered 403. So «Старший зварник» stores `worker` and always will — and a
    director moving somebody onto it was offered nothing whatsoever (owner,
    28.08.2026, «почему права не подтягиваются автоматически»).
    `SENIOR_POST_BUNDLES` overlays exactly those two.
    """
    boss = await make_worker("super_admin")
    welder = await make_worker("worker", specialization="welder")

    res = await client.put(
        f"/api/v1/admin/worker/{welder.id}/specialization",
        headers=auth_cookie(boss),
        json=_save("senior_welder"),
    )

    assert res.status_code == 200, res.text
    suggestion = res.json()["data"]["role_suggestion"]
    assert suggestion is not None
    assert suggestion["role_code"] == "senior"
    assert suggestion["current_role_code"] == "worker"


async def test_and_a_post_the_director_invented_still_gets_the_dictionary(
    db, client, make_worker, auth_cookie
):
    """The overlay is a claim about two job titles, not a rule about seniority.

    Anything else asks «Довідник посад», which is the screen that exists to
    answer it — including a post created this morning with «Старший» in the
    name.
    """
    await _make_foreman_post(db, code="packer")
    boss = await make_worker("super_admin")
    worker = await make_worker("worker", specialization="solderer")

    res = await client.put(
        f"/api/v1/admin/worker/{worker.id}/specialization",
        headers=auth_cookie(boss),
        json=_save("packer"),
    )

    assert res.status_code == 200, res.text
    assert res.json()["data"]["role_suggestion"]["role_code"] == "sub_admin"
