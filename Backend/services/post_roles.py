"""A post's trade, read from the post dictionary.

`core/print_roles.py` and `core/post_groups.py` are pure and answer from a
post's group and, for a trainee post, the groups of the posts it ends in. This
module reads those values. Two shapes of one question: `post_trades` for a
caller that resolves a hundred people at once (the foreman roster, the post
pickers) — one select over the whole dictionary — and `post_trade` for one
person (the wall tablet, «Р-13», which unlocks for exactly one worker at a
time; the seat of a table with no kind of its own).

Since «Л-2a» (07.10.2026) the group on the dictionary card decides; until then
a list of five post codes did, and a post a director created in the welders'
group printed nothing and scanned nothing until somebody edited that list.
"""

from collections.abc import Iterable
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from core.post_groups import trade_group_of
from core.print_roles import PrintRole, ProductionRole, print_role_for, production_role_for
from database.models import Specialization


@dataclass(frozen=True)
class PostTrade:
    """What a post's dictionary row says about the work it is."""

    group_code: str | None
    is_trainee: bool
    # The groups of the posts a trainee post ends in, in the order the row
    # names them. Empty for every post that is not a trainee one.
    next_post_groups: tuple[str | None, ...] = ()

    @property
    def trade_group(self) -> str | None:
        """The trade this post is part of — see `post_groups.trade_group_of`."""
        return trade_group_of(
            self.group_code, is_trainee=self.is_trainee, next_post_groups=self.next_post_groups
        )

    @property
    def print_role(self) -> PrintRole | None:
        """The sticker series this post suggests — see `print_roles.print_role_for`."""
        return print_role_for(
            self.group_code, is_trainee=self.is_trainee, next_post_groups=self.next_post_groups
        )

    @property
    def production_role(self) -> ProductionRole | None:
        """The stage this post scans at a table with no kind of its own."""
        return production_role_for(
            self.group_code, is_trainee=self.is_trainee, next_post_groups=self.next_post_groups
        )


def _trade(
    group_code: str | None,
    is_trainee: bool,
    next_posts: Iterable[str] | None,
    group_of: dict[str, str | None],
) -> PostTrade:
    if not is_trainee:
        return PostTrade(group_code, False)
    return PostTrade(group_code, True, tuple(group_of.get(p) for p in (next_posts or ())))


async def post_trades(db: AsyncSession) -> dict[str, PostTrade]:
    """Every post in the dictionary, retired ones included, keyed by code.

    Retired posts stay because people still wear them (D-5), and a retired
    welder post is still welding.
    """
    rows = (
        await db.execute(
            select(
                Specialization.code,
                Specialization.group_code,
                Specialization.is_trainee,
                Specialization.trainee_next_posts,
            )
        )
    ).all()
    group_of = {str(code): group for code, group, _, _ in rows}
    return {
        str(code): _trade(group, bool(is_trainee), next_posts, group_of)
        for code, group, is_trainee, next_posts in rows
    }


async def post_trade(db: AsyncSession, spec_code: str | None) -> PostTrade | None:
    """One post's trade, or None when the dictionary holds no such post.

    One row by its unique code, and a second read only for a trainee post that
    names the posts it ends in.
    """
    code = spec_code or ""
    if not code:
        return None
    row = (
        await db.execute(
            select(
                Specialization.group_code,
                Specialization.is_trainee,
                Specialization.trainee_next_posts,
            ).where(Specialization.code == code)
        )
    ).first()
    if row is None:
        return None
    group_code, is_trainee, next_posts = row
    group_of: dict[str, str | None] = {}
    if is_trainee and next_posts:
        group_of = {
            str(c): g
            for c, g in (
                await db.execute(
                    select(Specialization.code, Specialization.group_code).where(
                        Specialization.code.in_(list(next_posts))
                    )
                )
            ).all()
        }
    return _trade(group_code, bool(is_trainee), next_posts, group_of)


async def print_role_of(db: AsyncSession, spec_code: str | None) -> PrintRole | None:
    """Which sticker series this post suggests, or None when it suggests none.

    None is an answer and not a failure: a packer's post says nothing about a
    welding or a soldering label, and the screen that reads this asks the
    person instead of starting on a series somebody then has to notice.
    """
    trade = await post_trade(db, spec_code)
    return trade.print_role if trade is not None else None
