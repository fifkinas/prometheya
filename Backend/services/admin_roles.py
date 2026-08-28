"""Changing what somebody may do, and what they hold the key with.

Three writes live here, and they differ in exactly one thing: whether the person
they are done to agreed. A role change and a password reset are done over
somebody's head, so both bump `token_version` and kill whatever cookie is
already out there — the usual reason to reset a password being that somebody
else got in with the old one. A password *change* is done with the person, who
typed their current password into the form to prove it, so it leaves their
devices alone. The difference is deliberate; see each docstring.
"""

import html

from fastapi import BackgroundTasks, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select

from core.errors import NotFoundError, ValidationError
from core.logger import logger
from core.passwords import hash_secret, verify_and_upgrade_secret
from core.redis_client import redis_client
from core.role_registry import (
    FULL_AUTHORITY_RANK,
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

from services.admin_authority import (
    assert_can_manage,
    role_grant_refusal,
    self_role_change_refusal,
)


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
    — but it is now something the person completes on their way in, rather than
    a precondition their director cannot satisfy. Since 28.08.2026 the password
    is on that same road: the promotion leaves the account without one, and
    `auth_service.set_first_password` is where the person invents their own.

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

    # Before assert_can_manage: its self-edit allowance is for profile fields,
    # and the rank ladder below reads "may I hand this out", not "to whom".
    # Sideways within your own rank is the whole of what is allowed here.
    #
    # Both rules moved into admin_authority as predicates on 26.08.2026: the
    # post-change prompt has to ask the same two questions to decide whether
    # offering «застосувати» would only produce a 403 (audit M-3). The wording
    # of every refusal is unchanged — it is the same sentence, returned from
    # one place instead of written out in two.
    refusal = self_role_change_refusal(current_user, worker, new_role)
    if refusal:
        raise HTTPException(status_code=403, detail=refusal)

    assert_can_manage(current_user, worker)

    refusal = role_grant_refusal(current_user, new_role)
    if refusal:
        raise HTTPException(status_code=403, detail=refusal)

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


def _assert_password_account(worker: Worker) -> None:
    """A plain worker scans a QR code and has no password login to write to.

    Storing one would write a credential nothing ever checks, which reads on
    the card as a person who has a password and cannot use it.
    """
    if worker.system_role not in password_2fa_roles():
        raise HTTPException(
            status_code=409,
            detail="Пароль потрібен лише тим, хто входить із паролем — "
            "спочатку призначте керівну роль",
        )


async def change_worker_password(
    db: AsyncSession,
    worker_id: int,
    current_password: str,
    new_password: str,
    current_user: Worker,
    background_tasks: BackgroundTasks | None = None,
) -> None:
    """Change somebody else's password, knowing the one they have now.

    The owner asked for this on 28.08.2026, and the shape of the ask is what
    makes it safe: the current password goes in the form. A manager sitting
    with the person — who has forgotten theirs, or wants it changed and is not
    at a computer — types the old one and the new one twice. Somebody who does
    not know the old password cannot use this route at all; what they have
    instead is the reset below, which is louder and narrower.

    No `token_version` bump, deliberately, and this is the difference from a
    reset. The person proved the current password in front of the manager, so
    this is consent rather than a seizure, and it matches `change_own_pin`,
    which does not throw the account off its own devices either.
    """
    res = await db.execute(select(Worker).where(Worker.id == worker_id))
    worker = res.scalar_one_or_none()
    if not worker:
        raise HTTPException(status_code=404, detail="Співробітника не знайдено")

    # Yourself is a different action: POST /foreman/change-pin, in your own
    # cabinet. Routing it here would work identically and put the one operation
    # on two screens.
    if worker.id == current_user.id:
        raise HTTPException(
            status_code=400,
            detail="Власний пароль змінюють у своєму кабінеті",
        )
    assert_can_manage(current_user, worker)
    _assert_password_account(worker)

    # The same verification path as login: bcrypt, and a legacy value accepted
    # once and immediately rehashed.
    if not await verify_and_upgrade_secret(db, worker, current_password):
        raise HTTPException(status_code=403, detail="Поточний пароль невірний")

    if new_password == current_password:
        raise HTTPException(status_code=400, detail="Новий пароль має відрізнятися від поточного")

    worker.password_hash = hash_secret(new_password)
    worker.pin_code = None
    # Whatever forced-change state the account was in is answered: it has a
    # password again, and this one was not shouted across a workshop.
    worker.must_change_password = False
    worker.password_reset_required = False

    db.add(
        AdminActionLog(
            admin_name=current_user.full_name,
            action_type="Паролі",
            description=f"Змінив пароль '{worker.full_name}' (№{worker.unique_code})",
        )
    )
    await db.commit()

    # The person is standing next to whoever did this — they typed their own
    # current password into the form. The message is not news to them, it is
    # the thing they can point at if one day it was not them.
    if background_tasks is not None and worker.tg_chat_id:
        background_tasks.add_task(
            telegram_service.send_message,
            worker.tg_chat_id,
            "🔑 <b>Ваш пароль змінено</b>\n\n"
            f"Це зробив: {html.escape(current_user.full_name)}, разом з вами.\n"
            "Ваші пристрої лишаються в системі — виходити нікуди не треба.\n\n"
            "Якщо ви не очікували цього — негайно повідомте керівництво.",
            context="TG PASSWORD",
        )

    logger.info("[ПАРОЛІ] %s змінив пароль %s", current_user.full_name, worker.unique_code)


async def reset_worker_password(
    db: AsyncSession,
    worker_id: int,
    current_user: Worker,
    background_tasks: BackgroundTasks | None = None,
) -> None:
    """Take the password off an account entirely, so its owner sets a new one.

    The emergency door, and it replaced the temporary password on 28.08.2026.
    A temporary password had to be invented by a director, read aloud, and
    carried to somebody — three steps in which it is known to two people, and
    a whole screen to force it out again on first use. This has none: the
    account goes back to the state a promotion leaves it in, and the person's
    own next login says «ваш пароль скинуло керівництво — придумайте новий».

    Rank 6 only. Everything else about a person's card is guarded by the ladder
    — you edit those below you — and this one is not, because it hands whoever
    can reach the phone number the power to set a password on the account. The
    people who may do it are the ones who already hold every other key.

    Everything a reset should take, it takes: the hash, the legacy pin, every
    live cookie, and the lockout that three wrong guesses left behind.
    """
    res = await db.execute(select(Worker).where(Worker.id == worker_id))
    worker = res.scalar_one_or_none()
    if not worker:
        raise HTTPException(status_code=404, detail="Співробітника не знайдено")

    if role_rank(current_user.system_role) < FULL_AUTHORITY_RANK:
        raise HTTPException(
            status_code=403,
            detail="Скидати пароль можуть лише «Керівник» і «Програміст»",
        )

    # Your own is a lock you would be throwing away the key to: the reset ends
    # every session including this one, and the way back in is a route that
    # only answers an account with no password — which yours would then be, so
    # it would work, and it would also work for anybody holding your phone
    # number. Your own password is changed in your own cabinet.
    if worker.id == current_user.id:
        raise HTTPException(
            status_code=400,
            detail="Власний пароль змінюють у своєму кабінеті",
        )
    assert_can_manage(current_user, worker)
    _assert_password_account(worker)

    worker.password_hash = None
    worker.pin_code = None
    worker.password_reset_required = True
    # Nothing left to force out on first use — there is no password at all,
    # and the screen that asks for a new one is the login screen now.
    worker.must_change_password = False
    # A reset revokes like a reset: whoever is holding a live cookie for this
    # account loses it, which is the whole point when the reason was that
    # somebody else had got in. Nothing is spared, including the person's own
    # devices.
    worker.token_version = (worker.token_version or 0) + 1
    await revoke_all(db, worker.id, "Скинуто пароль")

    db.add(
        AdminActionLog(
            admin_name=current_user.full_name,
            action_type="Паролі",
            description=f"Скинув пароль '{worker.full_name}' (№{worker.unique_code})",
        )
    )
    await db.commit()
    await db.refresh(worker)

    # The account is very likely locked — the usual road here is somebody
    # guessing at a password they no longer remember. A reset behind a
    # fifteen-minute wall is not a repair. Both keys, and both are the
    # account's, not the chat's — see the note on _register_pin_failure in
    # auth_bot.py.
    try:
        await redis_client.delete(f"lockout:{worker.id}", f"fails:{worker.id}")
    except Exception as e:
        # Redis being down must not undo a reset that has already committed.
        logger.warning("[ПАРОЛІ] Не вдалося зняти блокування %s: %s", worker.unique_code, e)

    if background_tasks is not None and worker.tg_chat_id:
        background_tasks.add_task(
            telegram_service.send_message,
            worker.tg_chat_id,
            "🔑 <b>Ваш пароль скинуто</b>\n\n"
            f"Це зробив: {html.escape(current_user.full_name)}.\n"
            "Відкрийте сайт, введіть свій номер телефону — система попросить "
            "придумати новий пароль.\n\n"
            "Якщо ви не очікували цього — негайно повідомте керівництво.",
            context="TG PASSWORD",
        )

    logger.info("[ПАРОЛІ] %s скинув пароль %s", current_user.full_name, worker.unique_code)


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
