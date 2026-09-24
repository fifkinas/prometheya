"""One person's label role, read from the post dictionary.

`core/print_roles.py` is pure and answers from three values; the foreman
roster hands it those values from one batched query, because it resolves a
hundred people at once. This is the other shape of the same question — one
person, one answer — and it exists for the wall tablet («Р-13»), which
unlocks for exactly one worker at a time.

Cheap on purpose. `PRINT_ROLE_BY_POST` answers the five trade posts with no
database at all, so the query below runs only for a post that might be a
trainee one, and then it reads a single row by its unique code.
"""

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from core.print_roles import PRINT_ROLE_BY_POST, PrintRole, print_role_for
from database.models import Specialization


async def print_role_of(db: AsyncSession, spec_code: str | None) -> PrintRole | None:
    """Which sticker series this post suggests, or None when it suggests none.

    None is an answer and not a failure: a packer's post says nothing about a
    welding or a soldering label, and the screen that reads this asks the
    person instead of starting on a series somebody then has to notice.
    """
    code = spec_code or ""
    direct = PRINT_ROLE_BY_POST.get(code)
    if direct is not None:
        return direct
    if not code:
        return None

    row = (
        await db.execute(
            select(Specialization.is_trainee, Specialization.trainee_next_posts).where(
                Specialization.code == code
            )
        )
    ).first()
    if row is None:
        return None
    return print_role_for(code, is_trainee=bool(row.is_trainee), trainee_next_posts=row[1])
