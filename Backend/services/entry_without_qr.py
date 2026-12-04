"""«Вхід без QR-коду»: one switch on the card of a person on a password post («СК-48», plan P-179).

One column, `workers.entry_without_qr`. On a password post
(`password_2fa_roles()`) it lets the keeper's «Відкрити вікно для пароля» open
the partner's road for this plant account — the hour and six digits read over
the phone, so the first password is set away from the plant
(`auth_service.remote_first_password`, the three places of P-179 A1).

The switch exists on password posts only. The owner dropped «СК-49» on
04.12.2026: «Вхід з дому» opens for every worker by the plant's switch on
«Система», never person by person, so on a floor post the route refuses and
the card is told nothing. The column does not touch the home door at all.

Nothing else moves. A worker session is never minted without a table's code
(D4): the switch opens no route that seats, prints, marks or mints a badge.

The gate is the one «Очистити прив'язку Telegram» has (A3): MANAGE_SYSTEM on the
route, rank 5 and up here, the ladder, never on oneself; an archived person is
refused. Every change is journalled under «Доступ», written to the person's own
journal and announced through `power_watch`. Switching off closes what the
switch had opened, in the same transaction: the hour and the keeper's code on a
plant account with no password.
"""

from __future__ import annotations

from typing import Any

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from core.logger import logger
from core.permissions import Permission
from core.redis_client import redis_client
from core.role_registry import is_external_role, password_2fa_roles
from core.security import permissions_for
from database.models import AdminActionLog, Worker
from services import power_watch, worker_journal
from services.admin_authority import assert_can_manage, can_manage, has_supervisor_authority
from services.auth_service import FIRST_WINDOW_CODE_FAILS_PREFIX, FIRST_WINDOW_CODE_PREFIX

# --- Sentences a person reads ---------------------------------------------------

RANK_REFUSAL = "Вхід без QR-коду вмикає керівник зміни, директор або програміст"
SELF_REFUSAL = "Собі цей перемикач не вмикають"
ARCHIVED_REFUSAL = "Людина в архіві — перемикач не має сенсу"
FLOOR_POST_REFUSAL = (
    "Перемикач діє лише для посад із входом за паролем. "
    "Вхід з дому для працівників вмикається на «Система»."
)
NOT_FOUND = "Співробітника не знайдено"

PASSWORD_SENTENCE = (
    "Перший пароль можна задати без заводу: за кодом, який керівник зміни продиктує телефоном."  # noqa: S105 — a sentence
)
JOURNAL = "Доступ"


# The line both journals get when a post change takes the switch away.
LEFT_PASSWORD_POST = "Вхід без QR-коду вимкнено: посада без входу за паролем"  # noqa: S105 — a sentence


def password_post(worker: Worker) -> bool:
    """Whether the switch exists on this card now: the bundle decides, read at use.

    A plant password post only. A partner's bundle has the partner's road
    already, so the switch would do nothing there and the card offers none.
    """
    return worker.system_role in password_2fa_roles() and not is_external_role(worker.system_role)


def can_set(viewer: Worker, worker: Worker) -> bool:
    """Whether `viewer` may move this card's switch — the route's gate as a question."""
    return (
        Permission.MANAGE_SYSTEM in permissions_for(viewer)
        and has_supervisor_authority(viewer)
        and viewer.id != worker.id
        and can_manage(viewer, worker)
        and worker.archived_at is None
        and password_post(worker)
    )


def view(worker: Worker, viewer: Worker) -> dict[str, Any] | None:
    """What the «Права» tab is told: the state, whether this reader may set it, and why it matters.

    None on a floor post, so the screen draws nothing there.
    """
    if not password_post(worker):
        return None
    return {
        "enabled": bool(worker.entry_without_qr),
        "can_set": can_set(viewer, worker),
        "kind": "password",
        "sentence": PASSWORD_SENTENCE,
    }


async def set_switch(
    db: AsyncSession, worker_id: int, enabled: bool, current_user: Worker
) -> dict[str, Any] | None:
    """`PUT /admin/worker/{id}/entry-without-qr`: turn the switch on or off, journalled.

    The row is locked first, and the keeper's button
    (`admin_roles.reopen_first_password_window`) locks the same row before it
    reads the switch, so the two are ordered: the button reads the switch
    either before or after this write, never half of it. One row each, taken
    first, so the two cannot deadlock. Setting the state the card already
    holds writes nothing.
    """
    res = await db.execute(select(Worker).where(Worker.id == worker_id).with_for_update())
    worker = res.scalar_one_or_none()
    if worker is None:
        raise HTTPException(status_code=404, detail=NOT_FOUND)
    if not has_supervisor_authority(current_user):
        raise HTTPException(status_code=403, detail=RANK_REFUSAL)
    # A stolen session must not open a road from home for its own account.
    if worker.id == current_user.id:
        raise HTTPException(status_code=400, detail=SELF_REFUSAL)
    assert_can_manage(current_user, worker)
    if worker.archived_at is not None:
        raise HTTPException(status_code=409, detail=ARCHIVED_REFUSAL)
    if not password_post(worker):
        raise HTTPException(status_code=409, detail=FLOOR_POST_REFUSAL)

    if bool(worker.entry_without_qr) == enabled:
        return view(worker, current_user)

    worker.entry_without_qr = enabled
    # Either way: off shuts the keeper's hour and code, and on shuts a running
    # fifteen-minute tablet stamp, which `identify` would otherwise read as the
    # partner's hour and answer `promoted` with a ticket from anywhere.
    await _close_what_it_opened(worker)

    verb = "Увімкнув" if enabled else "Вимкнув"
    line = f"{verb} вхід без QR-коду для '{worker.full_name}' (№{worker.unique_code})"
    db.add(AdminActionLog(admin_name=current_user.full_name, action_type=JOURNAL, description=line))
    worker_journal.record(
        db,
        worker_id=worker.id,
        actor_name=current_user.full_name,
        action_type="rights",
        details=line,
    )
    await db.commit()
    await db.refresh(worker)

    logger.info(
        "[ACCESS] %s turned entry without a QR code %s for %s",
        current_user.full_name,
        "on" if enabled else "off",
        worker.unique_code,
    )
    act = "увімкнув" if enabled else "вимкнув"
    await power_watch.announce(
        db,
        current_user,
        f"{act} вхід без QR-коду для «{worker.full_name}» (№{worker.unique_code})",
    )
    return view(worker, current_user)


async def leave_password_post(db: AsyncSession, worker: Worker, actor: Worker | None) -> None:
    """Every write of `system_role` calls this right after it; the caller commits.

    A move that takes the person off a plant password post clears the switch
    in the same transaction, journalled under «Доступ» and on the person's own
    journal, so it never re-arms silently when they come back (security review
    of «СК-48», item 2). The keeper's code goes with it; the stamp is the
    move's own business (`_land_on_bundle`, `update_worker_role`). On a
    password post, or with the switch off, nothing happens.
    """
    if not worker.entry_without_qr or password_post(worker):
        return
    await redis_client.delete(
        f"{FIRST_WINDOW_CODE_PREFIX}{worker.id}",
        f"{FIRST_WINDOW_CODE_FAILS_PREFIX}{worker.id}",
    )
    worker.entry_without_qr = False
    actor_name = actor.full_name if actor is not None else "Система"
    line = f"{LEFT_PASSWORD_POST} ('{worker.full_name}', №{worker.unique_code})"
    db.add(AdminActionLog(admin_name=actor_name, action_type=JOURNAL, description=line))
    worker_journal.record(
        db,
        worker_id=worker.id,
        actor_name=actor_name,
        action_type="rights",
        details=line,
    )
    logger.info(
        "[ACCESS] entry without a QR code cleared for %s: the post has no password login",
        worker.unique_code,
    )


async def _close_what_it_opened(worker: Worker) -> None:
    """A change of the switch shuts what the stamp and the code had opened; the caller commits.

    A plant account with no password: the hour (or a running tablet stamp) and
    the keeper's code go, so a code already read over the phone sets nothing.
    Redis first: failing there raises before the commit, so the switch is never
    reported changed while its code still lives.
    """
    plant_account = not is_external_role(worker.system_role)
    if plant_account and not worker.password_hash and not worker.pin_code:
        await redis_client.delete(
            f"{FIRST_WINDOW_CODE_PREFIX}{worker.id}",
            f"{FIRST_WINDOW_CODE_FAILS_PREFIX}{worker.id}",
        )
        worker.first_password_open_until = None
