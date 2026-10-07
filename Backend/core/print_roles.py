"""Which sticker series a post suggests when somebody prints for that person.

The mobile print route accepts two label roles — `welder` and `solderer`
(`printer_service.ALLOWED_PRINT_ROLES`) — and until «Л-1» whoever pressed
«Друкувати» answered that question with nothing to go on but the name on the
card. A senior welder printing for his own welder answered it twice a shift,
and a wrong answer is a sticker in the wrong series.

So the post answers it first. Not as a rule the server enforces: a person's
task differs from their post often enough — a solderer sent to the welding
bench for a morning — and a senior cannot change a post himself, so a refusal
here would name a cause its reader has no way to repair. The label role stays
a question the person answers; it stops starting blank.

Since «Л-2a» (07.10.2026) the answer comes from the post's group on its
dictionary card (`specializations.group_code`), not from a list of post codes
kept here. The series is a printer fact — there are two rolls — and the
membership is the dictionary's: a post a director creates in the welders'
group prints welder stickers the minute it exists, without a deploy. The
senior's «ділянка» is read from the same group (`core.post_groups.trade_of`),
so the two answers cannot drift apart again.

Pure on purpose: every caller already holds the post's row or reads it in the
same query, and passes the group in.
"""

from collections.abc import Iterable
from typing import Literal

PrintRole = Literal["welder", "solderer"]
ProductionRole = Literal["welding", "soldering"]

# The trade groups whose work IS one of the two label series. A connector
# solderer is in the solderers' group: the post was split off in batch 4 for
# the pay tier, not because the sticker changed. Handymen, feeders and
# management have no series on purpose. No answer is better than a guessed
# one, and the picker says so out loud rather than starting on a series
# somebody then has to notice and correct.
LABEL_SERIES_BY_GROUP: dict[str, PrintRole] = {
    "welder": "welder",
    "solderer": "solderer",
}


def print_role_for(
    group_code: str | None,
    *,
    is_trainee: bool = False,
    next_post_groups: Iterable[str | None] = (),
) -> PrintRole | None:
    """The series this post suggests, or None when it suggests nothing.

    A trainee post inherits from the trade it feeds: `trainee_next_posts` is
    already the dictionary's own answer to which trade a trainee belongs to —
    the very column `foreman_service._trade_posts` reads to decide whose
    roster that trainee is on — so the caller passes the groups of those posts
    and they decide.

    Only when that answer is unambiguous, though. A trainee post feeding both
    a welder and a solderer post, and a plain «Стажер» feeding nothing at all,
    answer None: whoever is printing knows which bench the trainee stood at
    this morning, and the dictionary does not.
    """
    direct = LABEL_SERIES_BY_GROUP.get(group_code or "")
    if direct is not None:
        return direct
    if not is_trainee:
        return None
    roles = {LABEL_SERIES_BY_GROUP[g] for g in next_post_groups if g in LABEL_SERIES_BY_GROUP}
    if len(roles) == 1:
        return roles.pop()
    return None


# The same two trades read as the flow's stages, for a table whose own
# `station_kind` is empty. One map and not a second post list: a senior welder
# welds, a connector solderer solders, and a trainee inherits by the rule
# above -- all three answers are already decided, and deciding them twice is
# how the server's and the client's lists came to disagree about who is a
# solderer. Assembly and testing are absent because no post maps to them: the
# assembly table mints rather than scans, and the testing bench belongs to
# whoever is standing at it, not to a post of its own.
_STAGE_BY_PRINT_ROLE: dict[PrintRole, ProductionRole] = {
    "welder": "welding",
    "solderer": "soldering",
}


def production_role_for(
    group_code: str | None,
    *,
    is_trainee: bool = False,
    next_post_groups: Iterable[str | None] = (),
) -> ProductionRole | None:
    """Which stage this post scans, or None when the post scans nothing.

    Read only for a table whose `station_kind` is empty — a bench created on
    the hall plan before anybody decided its place in the flow. A table that
    names its own kind always wins: the kind is what the foreman set, and a
    welder sent to a soldering bench for a morning solders there.
    """
    role = print_role_for(group_code, is_trainee=is_trainee, next_post_groups=next_post_groups)
    return _STAGE_BY_PRINT_ROLE.get(role) if role is not None else None
