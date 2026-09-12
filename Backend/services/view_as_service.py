"""Entering and leaving «режим перегляду очима іншого» («К-N15»).

The cookie itself is minted in `core/security.py`, beside the other two, because
that is where every cookie flag in this system lives and where the mode is read
back on each request. What belongs here is the half that has to ask the
database: who may be looked at, and the two journal lines the actor signs.

Owner decision, 11.09.2026 (question 18a): read-only, thirty minutes, and the
image ships the right to «Програміст» alone. Writes are refused by
`get_current_user`, so no row in the plant's journal can ever be mistaken for
the target's own act — which is what makes one right enough to guard this and
why option (b), a full identity swap, was rejected.
"""

import logging
from datetime import UTC, datetime, timedelta

from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from core.role_registry import role_rank
from core.security import VIEW_AS_EXPIRE_MINUTES, create_view_as_token
from database.models import AdminActionLog, Worker

logger = logging.getLogger("prometheya.view_as")

# The journal category both lines are written under. «Права» rather than
# «Доступ»: nothing was granted or taken away here — somebody looked, and the
# record of who looked at whose screen is exactly what an audit journal is for.
# It is outside `COSMETIC_ACTIONS`, so these lines are kept forever.
JOURNAL_ACTION = "Права"

TARGET_NOT_FOUND = "Співробітника не знайдено."
TARGET_IS_SELF = "Це ваш власний обліковий запис — його ви й так бачите."
TARGET_ARCHIVED = "Обліковий запис в архіві. Дивитися очима можна лише чинного співробітника."
TARGET_ABOVE = "Дивитися очима можна лише того, хто не вищий за вас у драбині посад."


async def enter(
    db: AsyncSession, actor: Worker, worker_id: int, session_id: str | None
) -> tuple[str, Worker, datetime]:
    """Mint the cookie for one person's screen, and journal that it was minted.

    The rank ladder is the same one every writer in the panel asks about, with
    the plan's own bound: the target must stand no higher than the actor. The
    shipped holder is «Програміст» at the top of the ladder, so in practice
    this refuses nothing today.

    What it bounds is RANK, and rank is not a superset relation over rights: two
    bundles at neighbouring steps can each hold something the other does not, so
    a holder further down the ladder could wear the screen of a lower-ranked
    bundle and read, on GET routes, what their own bundle refuses them. That is
    tolerable only while the right sits on «Програміст» alone. Before it is
    ticked onto a second bundle the owner has a decision to make (open, wave 2,
    12.09.2026): either this grows a «rights the target holds and you do not»
    refusal, or the ladder is declared to be the whole of the bound. It is not
    quietly one and documented as the other.

    Archived people are refused because the mode would end on the first
    request anyway: `get_current_user` will not substitute an archived card,
    and a cookie that dies on use is a worse answer than a sentence.
    """
    target = await db.get(Worker, worker_id)
    if target is None:
        raise HTTPException(status_code=404, detail=TARGET_NOT_FOUND)
    if target.id == actor.id:
        raise HTTPException(status_code=400, detail=TARGET_IS_SELF)
    if target.archived_at is not None:
        raise HTTPException(status_code=400, detail=TARGET_ARCHIVED)
    if role_rank(target.system_role) > role_rank(actor.system_role):
        raise HTTPException(status_code=403, detail=TARGET_ABOVE)

    token = create_view_as_token(actor, target, session_id)
    # The same clock the token carries: `create_access_token` stamps `exp` from
    # `datetime.now(UTC)`, and the banner counts down to this value.
    expires_at = datetime.now(UTC) + timedelta(minutes=VIEW_AS_EXPIRE_MINUTES)

    db.add(
        AdminActionLog(
            admin_name=actor.full_name,
            action_type=JOURNAL_ACTION,
            description=(
                f"Увійшов у режим перегляду очима {target.full_name} ({target.unique_code})"
            ),
        )
    )
    await db.commit()
    logger.info("[ПЕРЕГЛЯД] %s дивиться очима %s", actor.unique_code, target.unique_code)
    return token, target, expires_at


async def leave(db: AsyncSession, actor: Worker, target: Worker) -> None:
    """Journal the end of a mode that was live. The cookie is cleared by the route.

    Called only when `get_current_user` actually resolved the mode, so an
    expired or stolen cookie leaves no line: the journal says who wore whose
    screen, and a row for a cookie that never worked would say something that
    did not happen.
    """
    db.add(
        AdminActionLog(
            admin_name=actor.full_name,
            action_type=JOURNAL_ACTION,
            description=(
                f"Вийшов з режиму перегляду очима {target.full_name} ({target.unique_code})"
            ),
        )
    )
    await db.commit()
    logger.info(
        "[ПЕРЕГЛЯД] %s вийшов з режиму перегляду очима %s",
        actor.unique_code,
        target.unique_code,
    )
