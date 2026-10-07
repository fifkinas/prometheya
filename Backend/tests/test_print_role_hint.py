"""The group→sticker rule and the senior's «ділянка», held as pure functions.

Since «Л-2a» (07.10.2026) a post's sticker series and the people a senior
leads are both read from the post's group on its dictionary card
(`specializations.group_code`). `core/print_roles.py` maps a trade group onto
one of the two series the printer accepts
(`printer_service.ALLOWED_PRINT_ROLES`); `core/post_groups.py` says which
trade a post is part of and which posts it leads.

Pure: no database, no client, no fixtures. Every answer is a statement about
a group code, a rank and the groups a trainee post ends in.
"""

from core.post_groups import MANAGEMENT_GROUP, TRADE_GROUPS, trade_group_of, trade_of
from core.print_roles import LABEL_SERIES_BY_GROUP, print_role_for, production_role_for
from core.spec_registry import SpecFacts
from services.printer_service import ALLOWED_PRINT_ROLES


def _fact(group_code: str | None, rank: int, *, is_trainee: bool = False) -> SpecFacts:
    return SpecFacts(
        label_uk="",
        group_code=group_code,
        default_role_code="worker",
        rank=rank,
        is_trainee=is_trainee,
        trainee_next_posts=(),
    )


def test_every_print_role_is_one_the_printer_accepts():
    """A suggestion the route would refuse is worse than no suggestion: the
    picker would start on a value whose only outcome is a 422."""
    assert set(LABEL_SERIES_BY_GROUP.values()) <= ALLOWED_PRINT_ROLES


def test_every_label_series_belongs_to_a_trade_group():
    """A series keyed by a group the CHECK does not admit could never be
    reached — the card cannot be set to it."""
    assert set(LABEL_SERIES_BY_GROUP) <= TRADE_GROUPS


def test_the_two_trades_print_their_own_series():
    assert print_role_for("welder") == "welder"
    assert print_role_for("solderer") == "solderer"


def test_a_trainee_inherits_the_trade_the_dictionary_says_they_feed():
    """Which trade a trainee post belongs to is already recorded, in
    `specializations.trainee_next_posts` — the same column the roster reads to
    decide whose list that trainee is on. The caller passes those posts'
    groups."""
    assert print_role_for(None, is_trainee=True, next_post_groups=["welder"]) == "welder"
    assert (
        print_role_for(None, is_trainee=True, next_post_groups=["solderer", "solderer"])
        == "solderer"
    )


def test_a_trainee_of_two_trades_answers_nothing():
    """Two trades and no trade are the same answer: the person printing knows
    which bench the trainee stood at this morning, and the dictionary does not.
    A guess here would be a sticker in the wrong series, silently."""
    assert print_role_for(None, is_trainee=True, next_post_groups=["welder", "solderer"]) is None
    assert print_role_for(None, is_trainee=True, next_post_groups=[]) is None
    assert print_role_for(None, is_trainee=True, next_post_groups=[None]) is None


def test_the_inheritance_needs_the_trainee_flag():
    """An ordinary post with a stray next-post list cannot back into a series."""
    assert print_role_for(None, next_post_groups=["welder"]) is None


def test_a_group_that_does_neither_trade_answers_nothing():
    """Handymen, feeders, management and a post with no group yet. No answer
    is better than a guessed one, and the picker says so out loud."""
    for group in ("handyman", "feeder", MANAGEMENT_GROUP, None, ""):
        assert print_role_for(group) is None, group


def test_the_stage_follows_the_series():
    assert production_role_for("welder") == "welding"
    assert production_role_for("solderer") == "soldering"
    assert production_role_for(None, is_trainee=True, next_post_groups=["solderer"]) == "soldering"
    assert production_role_for("feeder") is None


def test_a_posts_trade_is_its_own_trade_group():
    assert trade_group_of("welder") == "welder"
    assert trade_group_of("feeder") == "feeder"
    assert trade_group_of(MANAGEMENT_GROUP) is None
    assert trade_group_of(None) is None


def test_a_trainee_posts_trade_is_the_one_its_next_posts_agree_on():
    assert trade_group_of(None, is_trainee=True, next_post_groups=["welder"]) == "welder"
    assert trade_group_of(None, is_trainee=True, next_post_groups=["welder", "solderer"]) is None
    assert trade_group_of(None, is_trainee=True, next_post_groups=[MANAGEMENT_GROUP]) is None
    assert trade_group_of(None, next_post_groups=["welder"]) is None


FACTS = {
    "welder": _fact("welder", 0),
    "senior_welder": _fact("welder", 1),
    "lead_welder": _fact("welder", 4),
    "solderer": _fact("solderer", 0),
    "connector_solderer": _fact("solderer", 0),
    "senior_solderer": _fact("solderer", 1),
    "feeder": _fact("feeder", 0),
    "director": _fact(MANAGEMENT_GROUP, 6),
    "shift_supervisor": _fact(MANAGEMENT_GROUP, 5),
    "packer": _fact(None, 0),
    "trainee_welder": _fact(None, 0, is_trainee=True),
}


def test_a_senior_leads_the_posts_of_his_group_below_him():
    assert trade_of("senior_welder", FACTS) == {"welder"}
    assert trade_of("senior_solderer", FACTS) == {"solderer", "connector_solderer"}


def test_a_post_higher_up_its_group_leads_everybody_below_it():
    """The ladder, not a list: a third post above the senior leads the senior
    too. Nothing about the senior's own reach changes."""
    assert trade_of("lead_welder", FACTS) == {"welder", "senior_welder"}
    assert trade_of("senior_welder", FACTS) == {"welder"}


def test_a_rank_0_post_with_a_group_leads_nobody():
    """A welder is in the welders' group and stands at its bottom."""
    assert trade_of("welder", FACTS) == frozenset()
    assert trade_of("connector_solderer", FACTS) == frozenset()


def test_management_and_posts_without_a_group_lead_nobody_by_this_rule():
    """A director's reach is VIEW_ALL_LOGS, read before the group ever is."""
    assert trade_of("director", FACTS) == frozenset()
    assert trade_of("packer", FACTS) == frozenset()


def test_a_post_the_dictionary_does_not_hold_leads_nobody():
    assert trade_of("старший_пайщик", FACTS) == frozenset()
    assert trade_of("", FACTS) == frozenset()
