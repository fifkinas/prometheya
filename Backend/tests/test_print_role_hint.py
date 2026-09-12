"""The post→sticker map, held against the two lists it has to agree with.

`core/print_roles.py` is the third place that maps a post onto a trade. The
other two are `foreman_service.SENIOR_TRADES` — whose trade a senior leads —
and `printer_service.ALLOWED_PRINT_ROLES`, the two series the printer accepts.
Nothing in the code makes them agree; until «Л-2a» turns all three into one
column of «Довідник посад», this file is what does.

Pure: no database, no client, no fixtures. It is a statement about three
dictionaries.
"""

from core.print_roles import PRINT_ROLE_BY_POST, print_role_for
from services.foreman_service import SENIOR_TRADES
from services.printer_service import ALLOWED_PRINT_ROLES


def test_every_post_a_senior_leads_has_a_print_role():
    """The whole point of the hint is the senior printing for his own people.

    A post inside somebody's trade with no entry here would leave the picker
    blank on exactly the list it was built for — and the blank would look like
    an ordinary «post says nothing» rather than the gap it is.
    """
    for senior_post, trade in SENIOR_TRADES.items():
        assert print_role_for(senior_post) is not None, senior_post
        for post in trade:
            assert print_role_for(post) is not None, post


def test_every_print_role_is_one_the_printer_accepts():
    """A suggestion the route would refuse is worse than no suggestion: the
    picker would start on a value whose only outcome is a 422."""
    assert set(PRINT_ROLE_BY_POST.values()) <= ALLOWED_PRINT_ROLES


def test_a_trainee_inherits_the_trade_the_dictionary_says_they_feed():
    """Which trade a trainee post belongs to is already recorded, in
    `specializations.trainee_next_posts` — the same column the roster reads to
    decide whose list that trainee is on."""
    assert (
        print_role_for("trainee_welder", is_trainee=True, trainee_next_posts=["welder"]) == "welder"
    )
    assert (
        print_role_for(
            "trainee_solderer",
            is_trainee=True,
            trainee_next_posts=["solderer", "connector_solderer"],
        )
        == "solderer"
    )


def test_a_trainee_of_two_trades_answers_nothing():
    """Two trades and no trade are the same answer: the person printing knows
    which bench the trainee stood at this morning, and the dictionary does not.
    A guess here would be a sticker in the wrong series, silently."""
    assert (
        print_role_for("trainee", is_trainee=True, trainee_next_posts=["welder", "solderer"])
        is None
    )
    assert print_role_for("trainee", is_trainee=True, trainee_next_posts=None) is None
    assert print_role_for("trainee", is_trainee=True, trainee_next_posts=[]) is None


def test_a_post_that_does_neither_trade_answers_nothing():
    """Packers, management and whatever a director invents this afternoon. The
    `is_trainee` flag is what opens the inheritance, so an ordinary post with a
    stray `trainee_next_posts` value cannot back into a series either."""
    assert print_role_for("packer") is None
    assert print_role_for("director") is None
    assert print_role_for(None) is None
    assert print_role_for("") is None
    assert print_role_for("packer", trainee_next_posts=["welder"]) is None
