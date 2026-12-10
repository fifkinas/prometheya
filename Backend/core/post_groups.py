"""The groups a post belongs to («Р-20», 24.09.2026).

Four trades, management and «Інше». The codes are the ones
`ck_specializations_group` spells out -- migration `a7d2e9c4b163` seeded the
first five, `b8d4f2a6c913` («БХ-1», 13.11.2026) added the sixth -- in the same
order; the names are what the dictionary card, the trainee picker and the two
grouped post pickers print. A seventh group is a code change and a deploy on
purpose, exactly as the sixth was: the trainee picker, the people order, the
seniors' reach and the post key each read the group, and a group nobody taught
them would be a list with no default post behind it.

«Інше» (`office`) holds the posts that are neither a trade nor the plant's
management: the HR manager, the accountant, the plant's order clerk and the
outside partner's post. It is not a trade -- `trade_of`, `led_groups` and
`rest_posts` leave it out exactly as they leave management out -- and it has
no default post: no internship ends in it. Its one rule of its own is who
assigns it: `Permission.ASSIGN_OFFICE_POSTS` (`services/admin_authority`).

The names are shipped to the panel by `GET /admin/specializations/manage`
rather than copied into the client, so the two cannot drift.

Since «Л-2a» (07.10.2026) the group is also a senior's «ділянка»: a post leads
the posts of its own trade group that stand below it on the rank ladder
(`trade_of`). Until then three hand-kept maps said the same thing —
`foreman_service.SENIOR_TRADES`, `print_roles.PRINT_ROLE_BY_POST` and the
client's `TRADE_GROUPS` — and a senior post a director created from the
dictionary reached nobody, with a refusal whose repair named a control that
did not exist.
"""

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping

    from core.spec_registry import SpecFacts

MANAGEMENT_GROUP = "management"
OFFICE_GROUP = "office"

POST_GROUP_LABELS: dict[str, str] = {
    "solderer": "Паяльщики",
    "welder": "Зварники",
    "handyman": "Різноробочі",
    "feeder": "Фідери",
    MANAGEMENT_GROUP: "Керівництво",
    OFFICE_GROUP: "Інше",
}

# The groups that are not a trade on the floor. Management is a group and not
# a trade: a director stands above every post and leads none of them by this
# rule — his reach is LEAD_EVERYONE, read before the group ever is. «Інше» is
# the office: nobody marks an accountant at a bench, and no internship ends in
# it, so it stays out of every rule about the floor exactly as management does.
NON_FLOOR_GROUPS: frozenset[str] = frozenset({MANAGEMENT_GROUP, OFFICE_GROUP})

# The groups whose posts are a trade on the floor.
TRADE_GROUPS: frozenset[str] = frozenset(POST_GROUP_LABELS) - NON_FLOOR_GROUPS

# The two grouped post pickers («БХ-1»): the register form and the card's post
# change. Their headings are the groups plus two that are not groups: the
# trainee posts, whatever group they stand in, under «Стажери» between the
# trades and management, and a post with no group under «Без групи», last and
# never hidden. Shipped by `GET /admin/specializations`, so the client keeps no
# copy of a name.
PICKER_TRAINEE_HEADING = "trainee"
PICKER_UNGROUPED_HEADING = "none"
PICKER_HEADINGS: tuple[tuple[str, str], ...] = (
    ("solderer", POST_GROUP_LABELS["solderer"]),
    ("welder", POST_GROUP_LABELS["welder"]),
    ("handyman", POST_GROUP_LABELS["handyman"]),
    ("feeder", POST_GROUP_LABELS["feeder"]),
    (PICKER_TRAINEE_HEADING, "Стажери"),
    (MANAGEMENT_GROUP, POST_GROUP_LABELS[MANAGEMENT_GROUP]),
    (OFFICE_GROUP, POST_GROUP_LABELS[OFFICE_GROUP]),
    (PICKER_UNGROUPED_HEADING, "Без групи"),
)


def picker_heading(group_code: str | None, *, is_trainee: bool) -> str:
    """Which heading of the grouped post picker a post is filed under."""
    if is_trainee:
        return PICKER_TRAINEE_HEADING
    if group_code in POST_GROUP_LABELS:
        return group_code
    return PICKER_UNGROUPED_HEADING


def group_label(code: str | None) -> str:
    """A group's name for a sentence, «не задана» when the post has none."""
    if code is None:
        return "не задана"
    return POST_GROUP_LABELS.get(code, code)


def trade_group_of(
    group_code: str | None,
    *,
    is_trainee: bool = False,
    next_post_groups: "Iterable[str | None]" = (),
) -> str | None:
    """Which trade a post is part of, or None when it is part of none.

    A post's own group when that group is a trade. A trainee post with no
    group of its own takes the trade of the posts it ends in — the column
    `foreman_service._trade_posts` already reads to put a trainee on a
    senior's list — but only when they agree: a trainee post feeding a welder
    and a solderer post belongs to whichever bench they stood at this
    morning, and the dictionary does not know which.
    """
    if group_code in TRADE_GROUPS:
        return group_code
    if not is_trainee:
        return None
    groups = {g for g in next_post_groups if g in TRADE_GROUPS}
    if len(groups) == 1:
        return groups.pop()
    return None


def trade_of(code: str, facts: "Mapping[str, SpecFacts]") -> frozenset[str]:
    """The posts this post leads: its trade group's posts below its rank.

    Empty for a post with no group, a management or «Інше» post, a post the dictionary
    does not hold, and a post at the bottom of its group — a welder leads
    nobody, a senior welder leads the welders. Retired posts are kept: a
    retirement stops new assignment and never touches the people wearing the
    post (D-5), and they still need a senior to mark them.

    For the seeded dictionary this is exactly the map it replaces
    (`foreman_service.FROZEN_SENIOR_TRADES`), which a test pins.
    """
    own = facts.get(code)
    if own is None or own.group_code not in TRADE_GROUPS:
        return frozenset()
    return frozenset(
        other
        for other, fact in facts.items()
        if fact.group_code == own.group_code and fact.rank < own.rank
    )


def led_groups(facts: "Mapping[str, SpecFacts]") -> frozenset[str]:
    """The trade groups some post leads — today «Паяльщики» and «Зварники».

    A group is led when its posts stand on two rungs or more: then the upper
    post's `trade_of` is the lower ones. Computed from the dictionary, never
    listed, so the day a director creates «Старший різноробочий» in the
    handymen's group, the handymen leave the group leader's roster and go to
    that senior without a deploy.
    """
    ranks: dict[str, set[int]] = {}
    for fact in facts.values():
        if fact.group_code in TRADE_GROUPS:
            ranks.setdefault(fact.group_code, set()).add(fact.rank)
    return frozenset(group for group, seen in ranks.items() if len(seen) > 1)


def rest_posts(facts: "Mapping[str, SpecFacts]", below_rank: int) -> frozenset[str]:
    """«Усі інші» — the posts outside every senior's trade («Х-6», 07.10.2026).

    The owner's words: «всех остальных отмечает, как раз таки, групп лидер».
    So every post that is not management, not «Інше» and not in a led group — handymen,
    feeders, a preparator, a packer, tomorrow's electrician — plus a trainee
    post that ends nowhere or
    ends only outside the led groups (a trainee headed for soldering is the
    senior solderer's).

    Below the holder's own rank, as `trade_of` is: the group leader's own post
    has no group, and without the floor two group leaders would mark each other.
    """
    led = led_groups(facts)
    out: set[str] = set()
    for code, fact in facts.items():
        if fact.group_code in NON_FLOOR_GROUPS or fact.group_code in led:
            continue
        if fact.rank >= below_rank:
            continue
        if fact.is_trainee:
            next_groups = {facts[n].group_code for n in fact.trainee_next_posts if n in facts}
            if next_groups & led:
                continue
        out.add(code)
    return frozenset(out)
