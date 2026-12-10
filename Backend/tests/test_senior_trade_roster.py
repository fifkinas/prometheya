"""Which people a senior sees, and where the answer comes from.

The owner's rule of 27.08.2026: a senior solderer sees solderers -- ordinary,
connector and trainee alike -- and a senior welder sees welders. Since «Л-2a»
(07.10.2026) the trades are the posts' groups on «Довідник посад» (the posts of
a senior's own group below his rank; `test_senior_trade_rule.py` pins that rule
on its own); who counts as a trainee OF a trade is the dictionary's too --
«Довідник посад» is where the plant invents posts, so a hardcoded list here
would go stale the first time it did.

Every assertion is about the ids this test created. The suite runs against the
real schema and a database that already has people in it, so «no solderer is
on the list» would be a statement about the fixture data, not about the rule.

Every senior here wears «Старший», and that is load-bearing since «Л-1». The
narrowing belongs to a person who does NOT hold LEAD_EVERYONE: whoever leads
the whole plant leads the whole plant's people, and a case below pins it.
These fixtures used to wear «Бригадир» — a bundle that holds that right — so
they asserted the trade rule against people the rest of the system was already
handing the plant to. Until «Х-6» (07.10.2026) the right was VIEW_ALL_LOGS,
which the group leader holds for her panel; it is a read right again since.

The group leader's half («Х-6») is the bottom of the file: «всех остальных отмечает, как раз таки, групп лидер» — every post outside the led groups and
management, read off the dictionary.
"""

import pytest
from sqlalchemy import delete

from core.permissions import Permission
from core.role_registry import refresh_roles
from database.models import Role, RolePermission, Specialization
from services.foreman_service import get_allowed_workers

pytestmark = pytest.mark.asyncio


async def trainee_post(db, code: str, next_posts: list[str] | None, label: str):
    """A trainee row in «Довідник посад», replacing any seeded one for the code.

    `code` is the English slug the rule is written against — `label` is only
    the Ukrainian this dictionary row would read as on a screen, NOT NULL
    since f3b8d2c6a917 and never consulted by `get_allowed_workers`.
    """
    await db.execute(delete(Specialization).where(Specialization.code == code))
    db.add(
        Specialization(code=code, label_uk=label, is_trainee=True, trainee_next_posts=next_posts)
    )
    await db.flush()


async def sees(db, senior, worker) -> bool:
    allowed = await get_allowed_workers(db, senior)
    return worker.id in {w.id for w in allowed}


async def lead_bundle(db, code: str, rights: list[Permission], *, rank: int = 4) -> str:
    """The group leader's post base the way the plant has it: rank 4, a code
    no builtin table knows, live in the registry.

    No builtin holds LEAD_OUTSIDE_TRADES without LEAD_EVERYONE (the three
    rank ≥ 5 bundles hold both), so the rule «усі інші» can only be asked of a
    bundle the database carries — and its rank has to be in the registry,
    because «below the holder's rank» is half of the rule.
    """
    db.add(
        Role(
            code=code,
            label_uk="Груп лідер",
            rank=rank,
            display_order=915,
            is_builtin=False,
            is_management=True,
            long_session=True,
            is_post_base=True,
        )
    )
    for right in rights:
        db.add(RolePermission(role_code=code, permission_code=right.value))
    await db.flush()
    await refresh_roles(db)
    return code


async def test_a_senior_solderer_sees_the_whole_soldering_trade(db, make_worker):
    await trainee_post(
        db, "trainee_solderer", ["solderer", "connector_solderer"], "Стажер паяльщик"
    )
    senior = await make_worker("senior", specialization="senior_solderer")
    solderer = await make_worker("worker", specialization="solderer")
    connectors = await make_worker("worker", specialization="connector_solderer")
    trainee = await make_worker("worker", specialization="trainee_solderer")
    welder = await make_worker("worker", specialization="welder")
    packer = await make_worker("worker", specialization="packer")

    assert await sees(db, senior, solderer)
    assert await sees(db, senior, connectors)
    assert await sees(db, senior, trainee)
    assert not await sees(db, senior, welder)
    assert not await sees(db, senior, packer)


async def test_a_senior_welder_sees_welders_and_the_trainees_who_will_be_welders(db, make_worker):
    await trainee_post(db, "trainee_welder", ["welder"], "Стажер зварник")
    await trainee_post(
        db, "trainee_solderer", ["solderer", "connector_solderer"], "Стажер паяльщик"
    )
    senior = await make_worker("senior", specialization="senior_welder")
    welder = await make_worker("worker", specialization="welder")
    his_trainee = await make_worker("worker", specialization="trainee_welder")
    other_trainee = await make_worker("worker", specialization="trainee_solderer")
    solderer = await make_worker("worker", specialization="solderer")

    assert await sees(db, senior, welder)
    assert await sees(db, senior, his_trainee)
    assert not await sees(db, senior, other_trainee)
    assert not await sees(db, senior, solderer)


async def test_a_trainee_whose_trade_is_undecided_is_on_no_seniors_list(db, make_worker):
    """`trainee` with no next post is the group leader's, not every senior's.

    Until 07.10.2026 («Х-5») such a trainee went to every senior, because
    nobody else could mark him and a name on two lists beat a person absent
    from the timesheet. The owner's rule of that day — «старший пайщик видит только всех пайщиков и все, ни больше, ни меньше» —
    took him off; the group leader's «усі інші» (below) is where he lands now,
    so he is still somebody's.
    """
    await trainee_post(db, "trainee", None, "Стажер")
    solderers = await make_worker("senior", specialization="senior_solderer")
    welders = await make_worker("senior", specialization="senior_welder")
    undecided = await make_worker("worker", specialization="trainee")

    assert not await sees(db, solderers, undecided)
    assert not await sees(db, welders, undecided)


async def test_an_ordinary_foreman_still_sees_the_whole_plant(db, make_worker):
    """The narrowing is a property of the two senior posts, not of the panel."""
    foreman = await make_worker("sub_admin", specialization="foreman")
    solderer = await make_worker("worker", specialization="solderer")
    welder = await make_worker("worker", specialization="welder")
    packer = await make_worker("worker", specialization="packer")

    assert await sees(db, foreman, solderer)
    assert await sees(db, foreman, welder)
    assert await sees(db, foreman, packer)


async def test_a_senior_never_sees_management(db, make_worker):
    """Management is off a senior's attendance list since 07.10.2026 («Х-5»).

    The history, because the rule went back and forth. 19.08.2026
    (`bcb657d6`): whoever held «Старший зварник» saw welders only, so the
    director was in nobody's list — a management arm was added here. «Р-2»
    (20.09.2026) took management off the senior's PRINT list and left it on
    attendance on purpose. 07.10.2026: a senior's sheet offered the programmer,
    and the owner — «старший пайщик видит только всех пайщиков и все, ни больше, ни меньше» —
    took it off attendance too. Management marks itself («Моя явка сьогодні»;
    `can_mark_self` on every management wearer since `d4a8f2c6e917`) or is
    marked by a LEAD_EVERYONE holder, the foreman.
    """
    senior = await make_worker("senior", specialization="senior_welder")
    director = await make_worker("super_admin", specialization="director")
    shift_lead = await make_worker("shift_lead", specialization="shift_supervisor")
    programmer = await make_worker("programmer", specialization="programmer")

    assert not await sees(db, senior, director)
    assert not await sees(db, senior, shift_lead)
    assert not await sees(db, senior, programmer)


async def test_a_foreman_still_sees_management(db, make_worker):
    """The 19.08.2026 wish survives where it was about: the foreman's list.

    «Бригадир» holds LEAD_EVERYONE, so his roster is the plant, management
    included — the person who can mark the director when the director has not
    marked himself.
    """
    foreman = await make_worker("sub_admin", specialization="foreman")
    director = await make_worker("super_admin", specialization="director")

    assert await sees(db, foreman, director)


async def test_a_lead_everyone_holder_on_a_senior_post_sees_the_plant(db, make_worker):
    """«Л-1», and the owner's report of 12.09.2026 that rights «behave strangely».

    A senior appointed before D1 still wears «Бригадир», and its whole-plant
    right with it. The post filter used to read the post alone, so that man was
    cut down to welders on this one list while every other screen in the
    system — the leaderboard, the print route, the whole-plant roster of his
    own phone — handed him the plant. One job title, two answers, neither of
    them wrong on its own. The right decides now — LEAD_EVERYONE since «Х-6»,
    VIEW_ALL_LOGS before it — and the trade rule above is what a senior
    without that right gets.
    """
    pre_d1 = await make_worker("sub_admin", specialization="senior_welder")
    solderer = await make_worker("worker", specialization="solderer")
    packer = await make_worker("worker", specialization="packer")

    assert await sees(db, pre_d1, solderer)
    assert await sees(db, pre_d1, packer)


async def test_a_senior_ticked_lead_everyone_sees_everybody(db, make_worker):
    """The owner's «чтобы он мог увидеть всех… при надобности я могу определенному человеку включить этот набор прав» — one tick on the card."""
    senior = await make_worker("senior", specialization="senior_solderer")
    senior.granted_permissions = [Permission.LEAD_EVERYONE.value]
    await db.flush()
    welder = await make_worker("worker", specialization="welder")
    director = await make_worker("super_admin", specialization="director")

    assert await sees(db, senior, welder)
    assert await sees(db, senior, director)


# --------------------------------------------------------------------------
# «Х-6» — the group leader leads «усі інші»
# --------------------------------------------------------------------------


async def test_the_group_leader_sees_everybody_outside_the_led_trades(db, make_worker):
    """The owner, 07.10.2026: «групп лидер отмечает только разнорабочих, то есть всех остальных… там может быть какие-то электрики».

    Read off the dictionary, never listed: handymen and feeders are groups no
    post leads, a preparator has no group, a plain trainee has no trade yet.
    Solderers and welders are the seniors'; management marks itself.
    """
    await trainee_post(db, "trainee", None, "Стажер")
    code = await lead_bundle(
        db, "post_9151", [Permission.LEAD_OUTSIDE_TRADES, Permission.SUBMIT_REPORTS]
    )
    leader = await make_worker(code, specialization="group_leader")
    handyman = await make_worker("worker", specialization="handyman")
    feeder = await make_worker("worker", specialization="feeder")
    preparator = await make_worker("worker", specialization="preparator")
    undecided = await make_worker("worker", specialization="trainee")
    solderer = await make_worker("worker", specialization="solderer")
    welder = await make_worker("worker", specialization="welder")
    director = await make_worker("super_admin", specialization="director")

    assert await sees(db, leader, handyman)
    assert await sees(db, leader, feeder)
    assert await sees(db, leader, preparator)
    assert await sees(db, leader, undecided)
    assert not await sees(db, leader, solderer)
    assert not await sees(db, leader, welder)
    assert not await sees(db, leader, director)


async def test_a_post_the_director_creates_tomorrow_falls_to_the_group_leader(db, make_worker):
    """«Електрик» is nobody's post today; the day it is created with no group
    — or a group no senior leads — it is hers without a deploy."""
    db.add(Specialization(code="electrician", label_uk="Електрик"))
    await db.flush()
    code = await lead_bundle(db, "post_9152", [Permission.LEAD_OUTSIDE_TRADES])
    leader = await make_worker(code, specialization="group_leader")
    electrician = await make_worker("worker", specialization="electrician")

    assert await sees(db, leader, electrician)


async def test_another_group_leader_is_not_in_her_list(db, make_worker):
    """Below her own rank, as a senior's trade is: without the floor two
    group leaders would mark each other."""
    code = await lead_bundle(db, "post_9153", [Permission.LEAD_OUTSIDE_TRADES])
    leader = await make_worker(code, specialization="group_leader")
    other = await make_worker(code, specialization="group_leader")

    assert not await sees(db, leader, other)
