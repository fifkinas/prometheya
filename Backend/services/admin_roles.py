"""Changing what somebody may do, and handing them the key to do it.

A role change and a password issue are the same kind of act — both take effect
on a person who may be signed in at the time — so both bump `token_version`,
which kills whatever cookie is already out there. That is the point rather than
a side effect: the usual reason to reset a password is that somebody else got
in with the old one.
"""

import html
import secrets
import string

from fastapi import BackgroundTasks, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select

from core.errors import NotFoundError, ValidationError
from core.logger import logger
from core.passwords import hash_secret
from core.redis_client import redis_client
from core.role_registry import (
    known_role,
    management_roles,
    password_2fa_roles,
    role_label,
    role_rank,
)
from core.sessions import revoke_all, revoke_others
from core.timeutils import now_kyiv
from database.models import (
    AdminActionLog,
    Worker,
)

# Imported as a module, not by name: the autouse test fixture stubs
# `telegram_service.send_message`, and a `from … import send_message` here would
# bind the real function before the stub is installed — the suite would reach
# api.telegram.org with the factory's live bot token (invariant 26).
from services import telegram_service  # isort: skip

from services.admin_authority import assert_can_manage, has_full_authority


async def update_worker_role(
    db: AsyncSession,
    worker_id: int,
    new_role: str,
    current_user: Worker,
    background_tasks: BackgroundTasks | None = None,
    keep_session: str | None = None,
) -> Worker:
    """
    The ONLY writer of workers.system_role.

    Until now no endpoint ever wrote the column, so "demoting" a director in
    the dossier changed their specialization label while the director access
    stayed — the frontend then trusted a stale localStorage role on top of it.
    The rules: you assign only roles below your own and only to people below
    you — but a full-authority actor (director and up) counts their own tier as
    reachable, so one director may demote another and hand out «Директор»
    itself. Every change bumps token_version, so the person's live cookie dies
    with the old role.

    A promotion into a password role used to be refused outright until the
    person's Telegram was linked. It was the wrong wall: linking Telegram means
    proving yourself to the bot with a password, and a shop-floor worker has
    none — so the refusal guarded a door whose far side was a fifteen-minute
    lockout, and the plant could not appoint an HR manager at all (owner
    report, 19.08.2026). The second factor is still mandatory to *use* the
    account — get_current_user and process_auth_request both refuse without it
    — but it is now something the person completes on their way in, with a
    password issue_temp_password gave them, rather than a precondition their
    director cannot satisfy.

    Your OWN role is the one exception, and it is narrow: a full-authority
    actor may move sideways within their own rank and nowhere else. «Директор»
    and «Керівник» share rank 6, so that swap gains nothing and costs nothing —
    yet it was refused outright, leaving the only «Керівник» on the plant with
    no way to become «Директор» at all (owner report, 19.08.2026). Downward is
    still forbidden, and that is the point of the rule: nobody may strip their
    own authority and leave the plant with no one able to give it back.
    """
    res = await db.execute(select(Worker).where(Worker.id == worker_id))
    worker = res.scalar_one_or_none()
    if not worker:
        raise HTTPException(status_code=404, detail="Співробітника не знайдено")

    if not known_role(new_role):
        raise HTTPException(status_code=422, detail="Невідома роль")
    actor_rank = role_rank(current_user.system_role)

    # Before assert_can_manage: its self-edit allowance is for profile fields,
    # and the rank ladder below reads "may I hand this out", not "to whom".
    # Sideways within your own rank is the whole of what is allowed here.
    if worker.id == current_user.id and not (
        has_full_authority(current_user) and role_rank(new_role) == actor_rank
    ):
        raise HTTPException(
            status_code=403,
            detail="Власну роль можна змінити лише на рівну за рівнем — "
            "знизити чи підвищити її може лише інший керівник",
        )
    assert_can_manage(current_user, worker)

    if has_full_authority(current_user):
        if role_rank(new_role) > actor_rank:
            raise HTTPException(status_code=403, detail="Не можна призначити роль, вищу за вашу")
    elif role_rank(new_role) >= actor_rank:
        raise HTTPException(
            status_code=403, detail="Не можна призначити роль, рівну вашій або вищу"
        )

    if new_role == worker.system_role:
        return worker

    old_role = worker.system_role
    worker.system_role = new_role
    # Revocation: the victim's cookie carries the old version and 401s on its
    # next request — a demoted director does not coast on a 12 h cookie.
    worker.token_version = (worker.token_version or 0) + 1
    # And the device rows behind those cookies, so «Пристрої» stops calling
    # them active. `keep_session` is set only when somebody is changing their
    # OWN role, where the route hands back a working cookie for this very
    # device — ending the row under it would undo that in the same response.
    await revoke_others(
        db,
        worker.id,
        keep_session if worker.id == current_user.id else None,
        "Змінено роль",
    )

    # The notice the person will see when they next sign in. Not for the actor:
    # they are the one who just did it. It has to be a column rather than a
    # toast because the bump on the line above has already killed the session
    # any toast would have been drawn in.
    if worker.id != current_user.id:
        worker.role_notice_from = old_role
        worker.role_notice_at = now_kyiv()

    db.add(
        AdminActionLog(
            admin_name=current_user.full_name,
            action_type="Ролі",
            # role_label, not ROLE_TRANSLATIONS: a bundle the director invented
            # last week has no entry in the trade dictionary, and the log line
            # is the only place the change is written down.
            description=(
                f"Змінено роль '{worker.full_name}': "
                f"{role_label(old_role)} → {role_label(new_role)}"
            ),
        )
    )
    await db.commit()
    await db.refresh(worker)

    # Queued after the commit: the role change is decided, and a Telegram that
    # is down must not undo it. Only reaches the people who already have a chat
    # — everyone else is told by role_notice_from when they next sign in.
    if background_tasks is not None and worker.tg_chat_id:
        background_tasks.add_task(
            telegram_service.send_message,
            worker.tg_chat_id,
            f"🔔 <b>Вашу роль змінено</b>\n\n"
            f"{html.escape(role_label(old_role))} → "
            f"<b>{html.escape(role_label(new_role))}</b>\n\n"
            f"Змінив: {html.escape(current_user.full_name)}\n"
            f"Щоб продовжити роботу, увійдіть у систему заново.",
            context="TG ROLE",
        )

    logger.info(
        "[РОЛІ] %s: %s -> %s (%s)",
        worker.full_name,
        old_role,
        new_role,
        current_user.full_name,
    )
    return worker


# Digits, not letters: this code is read aloud across a shop floor and typed on
# a tablet keyboard, and its whole life is one login — must_change_password
# forces it out on first use. Six of them still cost an attacker more than the
# three guesses the Redis lockout allows.
_TEMP_PASSWORD_DIGITS = 6


async def issue_temp_password(
    db: AsyncSession,
    worker_id: int,
    current_user: Worker,
    background_tasks: BackgroundTasks | None = None,
) -> str:
    """
    Give somebody the first password of their management life. Returns it once.

    Nothing in the system could do this before: `change_own_pin` needs the
    current password, and `create_worker` writes `password_hash=None`. Every
    manager on the plant got theirs typed straight into the database, which is
    why a newly promoted HR manager had no way in at all — the bot asks for a
    password to prove who you are before it will link your Telegram.

    The plaintext is returned to the caller and NOWHERE else: not to the log,
    not to AdminActionLog, not to Telegram. What is written down is that a
    password was issued, by whom, for whom.
    """
    res = await db.execute(select(Worker).where(Worker.id == worker_id))
    worker = res.scalar_one_or_none()
    if not worker:
        raise HTTPException(status_code=404, detail="Співробітника не знайдено")

    # Yourself is not a special case to be handled, it is a different action:
    # POST /foreman/change-pin, which asks for the password you already have.
    # Allowing it here would let anyone holding MANAGE_SYSTEM mint themselves a
    # fresh credential without proving they hold the old one.
    if worker.id == current_user.id:
        raise HTTPException(
            status_code=400,
            detail="Власний пароль змінюють у своєму кабінеті, а не через видачу тимчасового",
        )
    assert_can_manage(current_user, worker)

    # A plain worker signs in by scanning the tablet's QR code and has no
    # password login to hand a password to. Issuing one would write a
    # credential nothing ever checks.
    if worker.system_role not in password_2fa_roles():
        raise HTTPException(
            status_code=409,
            detail="Пароль потрібен лише тим, хто входить із паролем — "
            "спочатку призначте керівну роль",
        )

    code = "".join(secrets.choice(string.digits) for _ in range(_TEMP_PASSWORD_DIGITS))
    worker.password_hash = hash_secret(code)
    # The legacy column is where an unsalted SHA-256 or an outright plaintext
    # password may still be sitting. A fresh credential must not leave the old
    # one usable beside it.
    worker.pin_code = None
    worker.must_change_password = True
    # Issuing a password is a credential reset, so it revokes like one: whoever
    # is holding a live cookie for this account loses it, which is the point if
    # the reason for the reset was that somebody else had got in. Nothing is
    # spared here, for that same reason — including whatever device the person
    # themselves left signed in.
    worker.token_version = (worker.token_version or 0) + 1
    await revoke_all(db, worker.id, "Видано новий пароль")

    db.add(
        AdminActionLog(
            admin_name=current_user.full_name,
            action_type="Паролі",
            description=f"Видано тимчасовий пароль для '{worker.full_name}' (№{worker.unique_code})",
        )
    )
    await db.commit()
    await db.refresh(worker)

    # The account almost certainly IS locked: the usual way somebody ends up
    # needing this is three failed guesses in the bot with a password they were
    # never given. A new password behind a fifteen-minute wall is not a repair.
    # Both keys, and both are the account's, not the chat's — see the note on
    # _register_pin_failure in auth_bot.py.
    try:
        await redis_client.delete(f"lockout:{worker.id}", f"fails:{worker.id}")
    except Exception as e:
        # Redis being down must not lose the password that has already been
        # committed. The person waits out the lockout instead, which is the
        # behaviour they had before this function existed.
        logger.warning("[ПАРОЛІ] Не вдалося зняти блокування %s: %s", worker.unique_code, e)

    if background_tasks is not None and worker.tg_chat_id:
        background_tasks.add_task(
            telegram_service.send_message,
            worker.tg_chat_id,
            "🔑 <b>Вам видано тимчасовий пароль</b>\n\n"
            f"Його повідомить особисто {html.escape(current_user.full_name)}.\n"
            "Під час першого входу система попросить придумати власний.\n\n"
            "Якщо ви не очікували цього — негайно повідомте керівництво.",
            context="TG PASSWORD",
        )

    logger.info(
        "[ПАРОЛІ] %s видав тимчасовий пароль %s",
        current_user.full_name,
        worker.unique_code,
    )
    return code


async def set_worker_elite(
    db: AsyncSession, worker_id: int, is_elite: bool, current_user: Worker
) -> None:
    res = await db.execute(select(Worker).where(Worker.id == worker_id))
    worker = res.scalar_one_or_none()
    if not worker:
        raise NotFoundError("Співробітника не знайдено")
    # The one write to a worker that skipped the ladder. It changes nothing
    # today -- MANAGE_SYSTEM is held only by director and super_admin, both at
    # the top rank, and full authority covers peers anyway. It stops mattering
    # the moment a role carrying MANAGE_SYSTEM can be created at a lower rank,
    # because handing a peer the control panel is exactly the sideways
    # promotion this guard exists to refuse.
    assert_can_manage(current_user, worker)
    if worker.system_role not in management_roles():
        # A plain worker has no management session to carry the permission —
        # the switch is only offered for management roles in the UI, and the
        # backend refuses it outright rather than storing a dead flag.
        raise ValidationError("Доступ до Панелі керування можна надати лише керівному складу")
    if worker.is_elite == is_elite:
        return

    worker.is_elite = is_elite
    verb = "Надав" if is_elite else "Відкликав"
    db.add(
        AdminActionLog(
            admin_name=current_user.full_name,
            action_type="Доступ",
            description=f"{verb} доступ до Панелі керування: {worker.full_name}",
        )
    )
    await db.commit()
