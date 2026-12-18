"""The tablets' shared password: seeing, changing, and taking it back.

One password unlocks every wall tablet in the plant, and until 28.08.2026 it
lived in a GitHub secret — so changing it meant asking whoever holds the
repository, and a deploy. These three functions are the panel's replacement.

The shape mirrors the pair in `admin_roles.py`, because the trust model is the
same. A *change* proves the current password first: whoever stands at the
panel typing it either set it or was given it, and a stolen management session
alone must not be enough to re-key every tablet in the plant. A *reset* proves
nothing and is rank 6 only — the emergency door for a password nobody
remembers — and it SETS a new password in the same motion, because a kiosk
with no password is locked for good (M2-21a), and «скинути» must never quietly
mean «зупинити всі планшети».

Both writes replace `version_tag`, which is the point of having it: every
year-long kiosk cookie in the plant names the tag it was bought with, so a
fresh tag is a plant-wide revocation with no list of devices to walk.
"""

import secrets

from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select

from core.logger import logger
from core.passwords import hash_secret, verify_secret
from core.role_registry import SUPERVISOR_RANK, role_rank
from core.security import refresh_kiosk_settings
from database.config import AsyncSessionLocal
from database.models import AdminActionLog, KioskSettings, Worker
from services import power_watch


async def _settings_row(db: AsyncSession) -> KioskSettings:
    """The singleton, created open if the migration's seed is somehow gone.

    Creating rather than failing, for the same reason the security module
    keeps an env floor: a missing row is the fail-open state, and the panel
    standing in front of it exists to close it.
    """
    res = await db.execute(select(KioskSettings).where(KioskSettings.id == 1))
    row = res.scalar_one_or_none()
    if row is None:
        row = KioskSettings(id=1, password_hash=None, version_tag=secrets.token_hex(8))
        db.add(row)
        await db.flush()
    return row


async def kiosk_status(db: AsyncSession) -> dict:
    """What the card shows before anybody types: is there a password at all.

    `updated_at` is the row's, so it also moves when a reset re-keys the
    tablets — which is exactly the event «коли востаннє мінявся» should count.
    """
    row = await _settings_row(db)
    await db.commit()
    return {
        "configured": row.password_hash is not None,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
    }


async def change_kiosk_password(
    db: AsyncSession,
    current_password: str,
    new_password: str,
    current_user: Worker,
) -> None:
    """Change the tablets' password, knowing the one in force now.

    With no password set there is nothing to prove and this is the first
    setting — the move that lets a locked kiosk be unlocked at all, which is why
    it does not demand a current password that does not exist.

    The failed guess is journalled like the tablets' own failed unlocks: a
    wrong current password here is either a typo or a management session
    being used by somebody it does not belong to, and the second one is worth
    a line with a name on it.
    """
    row = await _settings_row(db)

    if row.password_hash is not None and not verify_secret(current_password, row.password_hash):
        db.add(
            AdminActionLog(
                admin_name=current_user.full_name,
                action_type="Планшет",
                description="Невдала спроба змінити пароль планшетів - поточний пароль невірний.",
            )
        )
        await db.commit()
        raise HTTPException(status_code=403, detail="Поточний пароль планшетів невірний")

    first_time = row.password_hash is None
    row.password_hash = hash_secret(new_password)
    row.version_tag = secrets.token_hex(8)

    db.add(
        AdminActionLog(
            admin_name=current_user.full_name,
            action_type="Планшет",
            description=(
                "Встановив пароль планшетів - екрани тепер розблоковуються цим паролем."
                if first_time
                else "Змінив пароль планшетів - кожен планшет попросить новий пароль."
            ),
        )
    )
    await db.commit()
    # The checks in core.security answer from their snapshot, and this session
    # just made that snapshot stale.
    await refresh_kiosk_settings(db)
    logger.info("[ПЛАНШЕТИ] %s змінив пароль планшетів", current_user.full_name)
    await power_watch.announce(
        db,
        current_user,
        "встановив пароль планшетів" if first_time else "змінив пароль планшетів",
    )


async def reset_kiosk_password(
    db: AsyncSession,
    new_password: str,
    current_user: Worker,
) -> None:
    """Re-key the tablets without the current password. Rank 5 and up.

    MANAGE_SYSTEM opens the route and the rank narrows it here, the same
    split as a worker's password reset and for the same reason: the
    permission is editable data, and the people who may skip the proof are
    the ones the owner named, not whoever a bundle edit reaches.

    Rank 6 until 07.10.2026. «Х-2» opened it to «Керівник зміни» by the
    owner's answer of that day (Q1): he runs the plant on his shift, and the
    station password is what he needs at 06:00. The door names no person, so
    there is no ladder behind it — every screen asks for the new password.
    """
    if role_rank(current_user.system_role) < SUPERVISOR_RANK:
        raise HTTPException(
            status_code=403,
            detail=(
                "Аварійно скидати пароль планшетів можуть лише керівник зміни, "
                "директор і програміст"
            ),
        )

    row = await _settings_row(db)
    row.password_hash = hash_secret(new_password)
    row.version_tag = secrets.token_hex(8)

    db.add(
        AdminActionLog(
            admin_name=current_user.full_name,
            action_type="Планшет",
            description="Аварійно скинув пароль планшетів - кожен планшет попросить новий пароль.",
        )
    )
    await db.commit()
    await refresh_kiosk_settings(db)
    logger.info("[ПЛАНШЕТИ] %s аварійно скинув пароль планшетів", current_user.full_name)
    await power_watch.announce(db, current_user, "аварійно скинув пароль планшетів")


async def reload_kiosk_settings() -> None:
    """Scheduler job: pull the password row into this process's snapshot (M2-21a).

    The role registry's own timer, for the role registry's reason and one more:
    a change writes through at once, so this catches a row changed straight in
    the database, and it is how a startup read that failed stops locking the
    plant without a restart. `refresh_kiosk_settings` already tolerates a failed
    read by keeping the last snapshot, so anything reaching the `raise` here is
    unexpected and belongs in Telegram (invariant 22).
    """
    try:
        async with AsyncSessionLocal() as db:
            await refresh_kiosk_settings(db)
    except Exception as e:
        logger.error(f"[KIOSK] the scheduled re-read failed: {e}", exc_info=True)
        raise
