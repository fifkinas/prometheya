"""One person's sticker series, read from the post dictionary («Р-13»).

`core/print_roles.py` is pure and the foreman roster feeds it from one
batched query. The wall tablet unlocks for one worker at a time and has no
roster to batch, so `services/post_roles.print_role_of` is the same question
asked about a single post code. What this file pins is that the two agree,
that the trade posts cost no query, and that an answer of None survives —
None is what keeps the picker on screen for a packer.
"""

import pytest
from sqlalchemy import event, select

from core.print_roles import PRINT_ROLE_BY_POST, print_role_for
from database.models import Specialization
from services.post_roles import print_role_of

pytestmark = pytest.mark.asyncio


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


@pytest.mark.parametrize(("code", "expected"), sorted(PRINT_ROLE_BY_POST.items()))
async def test_a_trade_post_answers_without_touching_the_database(db, code, expected):
    """The five trade posts are the tablet's common case, one per unlock.

    They are in the map, so the answer is a dictionary lookup. A query here
    would be a round trip on the plant's busiest path for a value the process
    already holds.
    """
    with _Counter(db) as counted:
        assert await print_role_of(db, code) == expected
    assert counted.count == 0


async def test_a_trainee_post_inherits_the_trade_it_feeds(db):
    """The dictionary already records which trade a trainee belongs to, and
    that column is what the roster reads to decide whose list they are on."""
    await _trainee_post(db, "trainee_welder", ["welder"])

    assert await print_role_of(db, "trainee_welder") == "welder"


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


async def test_it_agrees_with_the_pure_map_it_wraps(db):
    """Two shapes of one question. If they drift, the wall tablet and the
    senior's phone would prefill different series for the same person."""
    await _trainee_post(db, "trainee_solderer", ["connector_solderer"])

    assert await print_role_of(db, "trainee_solderer") == print_role_for(
        "trainee_solderer", is_trainee=True, trainee_next_posts=["connector_solderer"]
    )
