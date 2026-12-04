"""«Вхід без QR-коду»: one switch on the person's card («СК-48», «СК-49», plan P-179).

One column, `workers.entry_without_qr`, and what it means is decided by the
person's bundle at use, never stored twice:

- on a password post it lets the keeper's «Відкрити вікно для пароля» open the
  partner's road for this plant account — the hour and six digits read over the
  phone, so the first password is set away from the plant
  (`auth_service.remote_first_password`, the three places of P-179 A1);
- on a floor post it is the person's own permit for the read-only door
  «Вхід з дому» while the plant's switch is off
  (`core.home_session.home_door_open`, P-179 A2).

Nothing else moves. A worker session is never minted without a table's code
(D4): the switch opens no route that seats, prints, marks or mints a badge.

The gate is the one «Очистити прив'язку Telegram» has (A3): MANAGE_SYSTEM on the
route, rank 5 and up here, the ladder, never on oneself; an archived person is
refused. Every change is journalled under «Доступ», written to the person's own
journal and announced through `power_watch`. Switching off closes what the
switch had opened, in the same transaction: the hour and the keeper's code on a
plant account with no password, and the person's home sessions on a floor post
while the plant's switch is off.
"""

from __future__ import annotations

from typing import Any, Literal

from fastapi import HTTPException
from sqlalchemy import ColumnElement, exists, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from core.home_session import home_login_enabled, read_auth_settings, revoke_home_sessions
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
NOT_FOUND = "Співробітника не знайдено"

PASSWORD_SENTENCE = (
    "Перший пароль можна задати без заводу: за кодом, який керівник зміни продиктує телефоном."  # noqa: S105 — a sentence
)
FLOOR_SENTENCE = (
    "Може читати свій кабінет з дому: зарплата, виробіток, норма. "
    "Працювати за столом — лише на заводі."
)

JOURNAL = "Доступ"
# Why a home session ended, as the person's list of sessions shows it.
REASON_SWITCHED_OFF = "Вимкнено вхід без QR-коду"

Kind = Literal["password", "floor"]


def kind_of(worker: Worker) -> Kind:
    """Which of the two meanings the switch has on this card now: the bundle decides."""
    return "password" if worker.system_role in password_2fa_roles() else "floor"


def can_set(viewer: Worker, worker: Worker) -> bool:
    """Whether `viewer` may move this card's switch — the route's gate as a question."""
    return (
        Permission.MANAGE_SYSTEM in permissions_for(viewer)
        and has_supervisor_authority(viewer)
        and viewer.id != worker.id
        and can_manage(viewer, worker)
        and worker.archived_at is None
    )


def view(worker: Worker, viewer: Worker) -> dict[str, Any]:
    """What the «Права» tab is told: the state, whether this reader may set it, and why it matters."""
    kind = kind_of(worker)
    return {
        "enabled": bool(worker.entry_without_qr),
        "can_set": can_set(viewer, worker),
        "kind": kind,
        "sentence": PASSWORD_SENTENCE if kind == "password" else FLOOR_SENTENCE,
    }


def _floor_permit() -> tuple[ColumnElement[bool], ...]:
    """A non-archived person on a floor post holding the switch, as a WHERE clause."""
    return (
        Worker.entry_without_qr.is_(True),
        Worker.archived_at.is_(None),
        Worker.system_role.notin_(password_2fa_roles()),
    )


async def personal_permits(db: AsyncSession) -> int:
    """How many people on floor posts hold the switch — «Особистий дозвіл мають: N»."""
    return int(
        (await db.execute(select(func.count(Worker.id)).where(*_floor_permit()))).scalar_one()
    )


async def any_personal_permit(db: AsyncSession) -> bool:
    """Whether anybody holds a personal permit for the home door (A2).

    `/auth/identify` ORs this into its `home_login` flag: one boolean about the
    plant, the same for every contact, never an answer about the person typed.
    """
    return bool((await db.execute(select(exists().where(*_floor_permit())))).scalar())


async def set_switch(
    db: AsyncSession, worker_id: int, enabled: bool, current_user: Worker
) -> dict[str, Any]:
    """`PUT /admin/worker/{id}/entry-without-qr`: turn the switch on or off, journalled.

    The row is locked first, so a keeper's button pressed in the same moment
    reads the switch either before or after this write, never half of it.
    Setting the state the card already holds writes nothing.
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

    if bool(worker.entry_without_qr) == enabled:
        return view(worker, current_user)

    worker.entry_without_qr = enabled
    if not enabled:
        await _close_what_it_opened(db, worker)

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


async def _close_what_it_opened(db: AsyncSession, worker: Worker) -> None:
    """Switching off shuts the roads the switch had opened; the caller commits.

    A plant account with no password: the hour and the keeper's code go, so a
    code already read over the phone sets nothing. Redis first: failing there
    raises before the commit, so the switch is never reported off while its
    code still lives. A floor post
    while the plant's switch is off: the person's home sessions end, so the list
    on the phone says why the door shut (the door itself is shut by
    `home_door_open` at the next request either way).
    """
    plant_account = not is_external_role(worker.system_role)
    if plant_account and not worker.password_hash and not worker.pin_code:
        await redis_client.delete(
            f"{FIRST_WINDOW_CODE_PREFIX}{worker.id}",
            f"{FIRST_WINDOW_CODE_FAILS_PREFIX}{worker.id}",
        )
        worker.first_password_open_until = None
    if kind_of(worker) == "floor" and not home_login_enabled(await read_auth_settings(db)):
        await revoke_home_sessions(db, worker.id, REASON_SWITCHED_OFF)
