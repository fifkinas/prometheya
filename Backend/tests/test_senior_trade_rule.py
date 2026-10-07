"""A senior's section is his post's group («Л-2a», 07.10.2026).

Until «Л-2a» the section was a map in `foreman_service` (`SENIOR_TRADES`), so a
senior post a director created on «Довідник посад» — group «Зварники», rights
«як у Старший зварник» — reached nobody, and the refusal on his phone named a
repair no screen offered. The rule now reads the dictionary: a post leads the
posts of its own trade group that stand below it on the rank ladder
(`core.post_groups.trade_of`). These tests pin the rule against the seed, a
post made on the card, a post at the bottom of its group, a regroup, and the
frozen map a process reads before its first refresh.
"""

import uuid

import pytest
from sqlalchemy import select

from core.post_groups import trade_of
from core.spec_registry import refresh_specs, reset_specs, spec_facts
from database.models import Specialization
from services.foreman_service import (
    FROZEN_SENIOR_TRADES,
    get_allowed_workers,
    print_reach_of,
    reach_of,
)

pytestmark = pytest.mark.asyncio


async def _create(client, actor, auth_cookie, **extra) -> dict:
    res = await client.post(
        "/api/v1/admin/specializations",
        json={"name": f"Посада {uuid.uuid4().hex[:6]}", **extra},
        headers=auth_cookie(actor),
    )
    assert res.status_code == 201, res.text
    return res.json()["data"]


async def _wearer(db, make_worker, code: str):
    """A person on the post's own bundle, holding the right to print for others.

    The right is granted by hand so the session's `print_for` depends on the
    reach alone, whatever the copied bundle carries. `tg_chat_id` because a
    senior's bundle signs in by password and Telegram.
    """
    bundle = (
        await db.execute(
            select(Specialization.default_role_code).where(Specialization.code == code)
        )
    ).scalar_one()
    return await make_worker(
        bundle,
        specialization=code,
        tg_chat_id="1000000",
        granted_permissions=["print_for_others"],
    )


async def test_the_group_rule_gives_the_seeded_dictionary_the_frozen_map(db):
    """The rule replaced a map; for the posts the plant has, it must say the same."""
    await refresh_specs(db)
    facts = spec_facts()
    assert facts, "the migrations seed the dictionary"

    leads = {code: trade for code in facts if (trade := trade_of(code, facts))}

    assert leads == FROZEN_SENIOR_TRADES


async def test_a_senior_post_made_on_the_card_leads_its_group(client, db, make_worker, auth_cookie):
    """The case that refused before: no deploy, no code, the group decides."""
    director = await make_worker("super_admin")
    post = await _create(
        client, director, auth_cookie, group_code="welder", rights_from_post="senior_welder"
    )
    senior = await _wearer(db, make_worker, post["value"])
    welder = await make_worker("worker", specialization="welder")
    solderer = await make_worker("worker", specialization="solderer")

    reach = reach_of(senior)
    assert reach.kind == "trade"
    assert reach.trade == trade_of("senior_welder", spec_facts())
    assert "welder" in reach.trade

    _, own_posts = await print_reach_of(db, senior)
    assert "welder" in own_posts
    assert "solderer" not in own_posts

    roster = {worker.id for worker in await get_allowed_workers(db, senior)}
    assert welder.id in roster
    assert solderer.id not in roster

    session = await client.get("/api/v1/foreman/check-session", headers=auth_cookie(senior))
    assert session.status_code == 200, session.text
    assert session.json()["print_for"] == "trade"


async def test_a_post_at_the_bottom_of_its_group_leads_nobody(client, db, make_worker, auth_cookie):
    """A group alone is not a section: there must be somebody below the post."""
    director = await make_worker("super_admin")
    post = await _create(client, director, auth_cookie, group_code="welder")
    wearer = await _wearer(db, make_worker, post["value"])

    assert trade_of(post["value"], spec_facts()) == frozenset()
    assert reach_of(wearer).kind == "no_trade"


async def test_a_regroup_on_the_card_moves_the_section_at_once(
    client, db, make_worker, auth_cookie
):
    """The card's save refreshes the post cache, so the next request reads it."""
    director = await make_worker("super_admin")
    post = await _create(
        client, director, auth_cookie, group_code="welder", rights_from_post="senior_welder"
    )
    senior = await _wearer(db, make_worker, post["value"])

    res = await client.put(
        f"/api/v1/admin/specializations/{post['id']}",
        json={"group_code": "solderer"},
        headers=auth_cookie(director),
    )

    assert res.status_code == 200, res.text
    reach = reach_of(senior)
    assert reach.kind == "trade"
    assert reach.trade == trade_of("senior_solderer", spec_facts())
    assert "welder" not in reach.trade


async def test_an_empty_cache_reads_the_frozen_map_until_the_first_refresh(
    client, db, make_worker, auth_cookie
):
    """A fresh process is wrong only for a post a director made, and only briefly."""
    director = await make_worker("super_admin")
    post = await _create(
        client, director, auth_cookie, group_code="welder", rights_from_post="senior_welder"
    )
    made_on_the_card = await _wearer(db, make_worker, post["value"])
    seeded = await make_worker("senior", specialization="senior_solderer")

    reset_specs()

    assert reach_of(seeded).trade == FROZEN_SENIOR_TRADES["senior_solderer"]
    assert reach_of(made_on_the_card).kind == "no_trade"

    await refresh_specs(db)

    assert reach_of(made_on_the_card).kind == "trade"
