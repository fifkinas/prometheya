"""One person's sticker series, read from the post dictionary («Р-13», «Л-2a»).

`core/print_roles.py` is pure and the foreman roster feeds it from one
batched query (`post_roles.post_trades`). The wall tablet unlocks for one
worker at a time and has no roster to batch, so `post_roles.print_role_of` is
the same question asked about a single post code. What this file pins is that
the two agree, that a trade post costs one indexed read, and that an answer
of None survives — None is what keeps the picker on screen for a packer.

Since «Л-2a» (07.10.2026) the answer is the post's group on its dictionary
card; until then five post codes were a dictionary lookup that cost no query,
and a post a director created in the welders' group printed nothing.
"""

import pytest
from sqlalchemy import event, select

from core.print_roles import print_role_for
from database.models import Specialization
from services.post_roles import post_trade, post_trades, print_role_of

pytestmark = pytest.mark.asyncio

# The seeded trade posts, backfilled with their groups by a7d2e9c4b163.
SEEDED_TRADE_POSTS = {
    "welder": "welder",
    "senior_welder": "welder",
    "solderer": "solderer",
    "connector_solderer": "solderer",
    "senior_solderer": "solderer",
}


async def _trainee_post(db, code: str, next_posts: list[str] | None) -> None:
    db.add(
        Specialization(
            code=code,
            label_uk=code,
            is_trainee=True,
            trainee_next_posts=next_posts,
        )
    )
    await db.flush()


class _Counter:
    """Statements issued on one session, so a claim about cost is measured."""

    def __init__(self, db) -> None:
        self.engine = db.get_bind()
        self.count = 0

    def _seen(self, *args, **kwargs) -> None:
        self.count += 1

    def __enter__(self) -> "_Counter":
        event.listen(self.engine, "before_cursor_execute", self._seen)
        return self

    def __exit__(self, *exc) -> None:
        event.remove(self.engine, "before_cursor_execute", self._seen)


@pytest.mark.parametrize(("code", "expected"), sorted(SEEDED_TRADE_POSTS.items()))
async def test_a_trade_post_answers_from_one_read_of_its_row(db, code, expected):
    """The five trade posts are the tablet's common case, one per unlock.

    One select by the unique code — the price of the group living on the card
    rather than in a list nobody could edit without a deploy. The session is
    warmed first: the fixture's first statement opens its SAVEPOINT, and that
    is the test harness's cost, not the lookup's.
    """
    await db.execute(select(1))
    with _Counter(db) as counted:
        assert await print_role_of(db, code) == expected
    assert counted.count == 1


async def test_a_post_created_in_the_welders_group_prints_welder_stickers(db):
    """The point of «Л-2a»: a post the dictionary gains this afternoon answers
    from its group the minute it exists."""
    db.add(Specialization(code="night_welder", label_uk="Нічний зварник", group_code="welder"))
    await db.flush()

    assert await print_role_of(db, "night_welder") == "welder"
    assert (await post_trades(db))["night_welder"].print_role == "welder"


async def test_a_trainee_post_inherits_the_trade_it_feeds(db):
    """The dictionary already records which trade a trainee belongs to, and
    that column is what the roster reads to decide whose list they are on."""
    await _trainee_post(db, "trainee_welder_x", ["welder"])

    assert await print_role_of(db, "trainee_welder_x") == "welder"


async def test_a_trainee_of_two_trades_answers_nothing(db):
    """Two trades is not a tie to break: it is the dictionary saying it does
    not know, and the picker is the only thing that can settle it."""
    await _trainee_post(db, "trainee_any", ["welder", "solderer"])

    assert await print_role_of(db, "trainee_any") is None


async def test_a_post_outside_both_trades_answers_nothing(db):
    """A packer's post says nothing about a welding or a soldering label.

    Read off the seeded dictionary rather than a row built here: the claim is
    about a post the plant actually has. None is the answer that keeps the
    day's series question on the kiosk, so it must survive the round trip
    rather than collapse into a default.
    """
    seeded = (
        await db.execute(select(Specialization.code).where(Specialization.code == "packer"))
    ).scalar_one()

    assert await print_role_of(db, seeded) is None


@pytest.mark.parametrize("code", [None, ""])
async def test_a_worker_with_no_post_answers_nothing_and_asks_nothing(db, code):
    """A card with an empty post is the shape a fresh hire arrives in."""
    with _Counter(db) as counted:
        assert await print_role_of(db, code) is None
    assert counted.count == 0


async def test_a_post_that_is_not_in_the_dictionary_answers_nothing(db):
    """Free-text posts predate «Довідник посад» and are still on old cards.

    The lookup misses, and a miss is None — never an exception on the path
    that unlocks the screen a worker is standing in front of.
    """
    assert await print_role_of(db, "старший_пайщик") is None
    assert await post_trade(db, "старший_пайщик") is None


async def test_it_agrees_with_the_pure_rule_it_wraps(db):
    """Two shapes of one question. If they drift, the wall tablet and the
    senior's phone would prefill different series for the same person."""
    await _trainee_post(db, "trainee_solderer_x", ["connector_solderer"])

    assert await print_role_of(db, "trainee_solderer_x") == print_role_for(
        None, is_trainee=True, next_post_groups=["solderer"]
    )
    assert (await post_trades(db))["trainee_solderer_x"].print_role == "solderer"
