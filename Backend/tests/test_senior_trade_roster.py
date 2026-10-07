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
narrowing belongs to a person who does NOT hold VIEW_ALL_LOGS: whoever may
read the whole plant's output reads the whole plant's people, and the last
case below pins it. These fixtures used to wear «Бригадир» — a bundle that
holds that right — so they asserted the trade rule against people the rest of
the system was already handing the plant to.
"""

import pytest
from sqlalchemy import delete

from database.models import Specialization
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


async def test_a_senior_solderer_sees_the_whole_soldering_trade(db, make_worker):
    await trainee_post(
        db, "trainee_solderer", ["solderer", "connector_solderer"], "Стажер паяльник"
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
        db, "trainee_solderer", ["solderer", "connector_solderer"], "Стажер паяльник"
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


async def test_a_trainee_whose_trade_is_undecided_is_on_every_seniors_list(db, make_worker):
    """`trainee` with no next post is not yet anybody's — so they are everybody's.

    The alternative is worse than a name on two lists: a person nobody is
    allowed to mark, standing on the floor all day, absent from the timesheet
    because a dictionary row had an empty column.
    """
    await trainee_post(db, "trainee", None, "Стажер")
    solderers = await make_worker("senior", specialization="senior_solderer")
    welders = await make_worker("senior", specialization="senior_welder")
    undecided = await make_worker("worker", specialization="trainee")

    assert await sees(db, solderers, undecided)
    assert await sees(db, welders, undecided)


async def test_an_ordinary_foreman_still_sees_the_whole_plant(db, make_worker):
    """The narrowing is a property of the two senior posts, not of the panel."""
    foreman = await make_worker("sub_admin", specialization="foreman")
    solderer = await make_worker("worker", specialization="solderer")
    welder = await make_worker("worker", specialization="welder")
    packer = await make_worker("worker", specialization="packer")

    assert await sees(db, foreman, solderer)
    assert await sees(db, foreman, welder)
    assert await sees(db, foreman, packer)


async def test_a_senior_still_sees_management_whatever_their_trade(db, make_worker):
    """Kept from the 19.08.2026 report: whoever holds «Старший зварник» saw
    welders only, so the director was in nobody's list and nobody could mark
    him. The trade filter narrows the trade; it does not narrow management.

    The BUNDLE is what the arm reads, and since «Ж-1b» (05.09.2026) that is all
    it reads: a second arm used to match «director» and «shift_supervisor» in
    the post column as well, back when those two job titles had no dictionary
    row and no bundle behind them. «Керівник зміни» is here as the case that
    would have been lost with that arm and is not, because the post now hands
    out a management bundle of its own.
    """
    senior = await make_worker("senior", specialization="senior_welder")
    director = await make_worker("super_admin", specialization="director")
    shift_lead = await make_worker("shift_lead", specialization="shift_supervisor")

    assert await sees(db, senior, director)
    assert await sees(db, senior, shift_lead)


async def test_a_view_all_logs_holder_on_a_senior_post_sees_the_plant(db, make_worker):
    """«Л-1», and the owner's report of 12.09.2026 that rights «behave strangely».

    A senior appointed before D1 still wears «Бригадир», VIEW_ALL_LOGS and all.
    The post filter used to read the post alone, so that man was cut down to
    welders on this one list while every other screen in the system — the
    leaderboard, the print route, the whole-plant roster of his own phone —
    handed him the plant. One job title, two answers, neither of them wrong on
    its own. The right decides now, and the trade rule above is what a senior
    without that right gets.
    """
    pre_d1 = await make_worker("sub_admin", specialization="senior_welder")
    solderer = await make_worker("worker", specialization="solderer")
    packer = await make_worker("worker", specialization="packer")

    assert await sees(db, pre_d1, solderer)
    assert await sees(db, pre_d1, packer)
