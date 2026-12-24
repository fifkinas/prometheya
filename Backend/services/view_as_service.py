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

from core.permissions import PERMISSION_LABELS
from core.role_registry import FULL_AUTHORITY_RANK, SUPERVISOR_RANK, role_rank
from core.security import (
    VIEW_AS_EXPIRE_MINUTES,
    create_view_as_token,
    permissions_for,
    wearable_rights,
)
from database.models import AdminActionLog, Worker
from services import power_watch

logger = logging.getLogger("prometheya.view_as")

# The journal category both lines are written under. «Права» rather than
# «Доступ»: nothing was granted or taken away here — somebody looked, and the
# record of who looked at whose screen is exactly what an audit journal is for.
# It is outside `COSMETIC_ACTIONS`, so these lines are kept forever.
JOURNAL_ACTION = "Права"

TARGET_NOT_FOUND = "Співробітника не знайдено."
TARGET_IS_SELF = "Це ваш власний обліковий запис - його ви й так бачите."
TARGET_ARCHIVED = "Обліковий запис в архіві. Дивитися очима можна лише чинного співробітника."
TARGET_ABOVE = "Дивитися очима можна лише того, хто стоїть нижче за вас у драбині посад."

# «К-N15b», owner 12.09.2026. The ladder above bounds RANK; these two bound
# RIGHTS, which is what the mode actually hands over for half an hour.
ACTOR_NOT_TOP_TIER = "Дивитися сайт очима іншого можуть лише керівник зміни, директор і програміст."
TARGET_HOLDS_MORE = (
    "Дивитися очима цієї людини не можна: у неї є права, яких немає у вас - {names}. "
    "Спершу отримайте ці права або оберіть іншого співробітника."
)


async def enter(
    db: AsyncSession, actor: Worker, worker_id: int, session_id: str | None
) -> tuple[str, Worker, datetime]:
    """Mint the cookie for one person's screen, and journal that it was minted.

    Three bounds, and the third is the one that does the work. The rank ladder
    is the same one every writer in the panel asks about: the target must stand
    strictly below the actor, except that rank 6 may look at rank 6 — the peers
    at the top correct each other, as `can_manage` lets them.

    But rank is not a superset relation over rights — two bundles at
    neighbouring steps can each hold something the other does not — so the
    ladder on its own would let a holder wear a lower-ranked screen and read, on
    GET routes, what their own bundle refuses them. The owner closed that on
    12.09.2026 («К-N15b») with two more bounds: the actor's own bundle stands at
    SUPERVISOR_RANK or above (FULL_AUTHORITY_RANK until 07.10.2026 — «Х-2»
    gave «Керівник зміни» the director's door, one rung lower), and every right
    the target holds is a right the actor holds. `role_service` refuses to put
    this key on anything lower, and this asks again at use time — a personal
    grant outlives a demotion, a post change may carry the overlay across, and a
    row may simply predate the bound.

    A director therefore cannot wear the programmer's screen, and the refusal
    names the right standing in the way. That is the intended answer rather than
    a gap: `delete_action_logs` is precisely the right the journal's own subject
    may not use, in a mode or out of one.

    Archived people are refused because the mode would end on the first
    request anyway: `get_current_user` will not substitute an archived card,
    and a cookie that dies on use is a worse answer than a sentence.
    """
    actor_rank = role_rank(actor.system_role)
    if actor_rank < SUPERVISOR_RANK:
        raise HTTPException(status_code=403, detail=ACTOR_NOT_TOP_TIER)

    target = await db.get(Worker, worker_id)
    if target is None:
        raise HTTPException(status_code=404, detail=TARGET_NOT_FOUND)
    if target.id == actor.id:
        raise HTTPException(status_code=400, detail=TARGET_IS_SELF)
    if target.archived_at is not None:
        raise HTTPException(status_code=400, detail=TARGET_ARCHIVED)
    target_rank = role_rank(target.system_role)
    if target_rank > actor_rank or (target_rank == actor_rank and actor_rank < FULL_AUTHORITY_RANK):
        raise HTTPException(status_code=403, detail=TARGET_ABOVE)
    held = wearable_rights(actor)
    missing = [p for p in permissions_for(target) if p not in held]
    if missing:
        names = ", ".join(PERMISSION_LABELS.get(p, p.value) for p in missing)
        raise HTTPException(status_code=403, detail=TARGET_HOLDS_MORE.format(names=names))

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
            # The person looked at; a hidden actor is recognised by `admin_name`.
            subject_worker_id=target.id,
        )
    )
    await db.commit()
    await power_watch.announce(
        db, actor, f"увійшов у режим перегляду очима «{target.full_name}» ({target.unique_code})"
    )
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
            subject_worker_id=target.id,
        )
    )
    await db.commit()
    logger.info(
        "[ПЕРЕГЛЯД] %s вийшов з режиму перегляду очима %s",
        actor.unique_code,
        target.unique_code,
    )
