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

This is the third place in the system that maps a post onto a trade, and the
only pure one. `foreman_service.SENIOR_TRADES` says which trade a SENIOR
leads; the client's `TRADE_GROUPS` (`Frontend/src/lib/roles.ts`) groups posts
for the output form. «Л-2a» is where all three become one column of the post
dictionary — «Довідник посад», `specializations.leads_post_codes` — and a
director can add a fourth trade without a deploy. Until then they are kept in
step by hand
and by `tests/test_print_role_hint.py`, which pins that every post a senior
leads has a print role here and that every print role is one the printer
accepts.
"""

from typing import Literal

PrintRole = Literal["welder", "solderer"]
ProductionRole = Literal["welding", "soldering"]

# The posts whose work IS one of the two label series. A connector solderer is
# a solderer: the post was split off in batch 4 for the pay tier, not because
# the sticker changed. Every other post — packers, assemblers, management, and
# whatever a director invents this afternoon — is absent on purpose. No answer
# is better than a guessed one, and the picker says so out loud rather than
# starting on a series somebody then has to notice and correct.
PRINT_ROLE_BY_POST: dict[str, PrintRole] = {
    "welder": "welder",
    "senior_welder": "welder",
    "solderer": "solderer",
    "connector_solderer": "solderer",
    "senior_solderer": "solderer",
}


def print_role_for(
    spec_code: str | None,
    *,
    is_trainee: bool = False,
    trainee_next_posts: list[str] | None = None,
) -> PrintRole | None:
    """The series this post suggests, or None when it suggests nothing.

    A trainee post inherits from the trade it feeds: `trainee_next_posts` is
    already the dictionary's own answer to which trade a trainee belongs to —
    the very column `foreman_service._trade_posts` reads to decide whose
    roster that trainee is on — so reading it here beats a second list that
    would go stale the first time a director added a trainee post.

    Only when that answer is unambiguous, though. A trainee post feeding both
    a welder and a solderer post, and a plain «Стажер» feeding nothing at all,
    answer None: whoever is printing knows which bench the trainee stood at
    this morning, and the dictionary does not.
    """
    direct = PRINT_ROLE_BY_POST.get(spec_code or "")
    if direct is not None:
        return direct
    if not is_trainee:
        return None
    roles = {
        PRINT_ROLE_BY_POST[post]
        for post in (trainee_next_posts or [])
        if post in PRINT_ROLE_BY_POST
    }
    if len(roles) == 1:
        return roles.pop()
    return None


# The same two trades read as the flow's stages, for a table whose own
# `station_kind` is empty. One map and not a second post list: a senior welder
# welds, a connector solderer solders, and a trainee inherits by the rule
# above -- all three answers are already decided, and deciding them twice is
# how `SENIOR_TRADES` and `TRADE_GROUPS` came to disagree about who is a
# solderer. Assembly and testing are absent because no post maps to them: the
# assembly table mints rather than scans, and the testing bench belongs to
# whoever is standing at it, not to a post of its own.
_STAGE_BY_PRINT_ROLE: dict[PrintRole, ProductionRole] = {
    "welder": "welding",
    "solderer": "soldering",
}


def production_role_for(
    spec_code: str | None,
    *,
    is_trainee: bool = False,
    trainee_next_posts: list[str] | None = None,
) -> ProductionRole | None:
    """Which stage this post scans, or None when the post scans nothing.

    Read only for a table whose `station_kind` is empty — a bench created on
    the hall plan before anybody decided its place in the flow. A table that
    names its own kind always wins: the kind is what the foreman set, and a
    welder sent to a soldering bench for a morning solders there.
    """
    role = print_role_for(spec_code, is_trainee=is_trainee, trainee_next_posts=trainee_next_posts)
    return _STAGE_BY_PRINT_ROLE.get(role) if role is not None else None
