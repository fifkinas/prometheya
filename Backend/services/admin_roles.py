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
from datetime import datetime, timedelta

from fastapi import BackgroundTasks, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select

from core.logger import logger
from core.passwords import hash_secret, password_too_short, verify_and_upgrade_secret
from core.redis_client import redis_client
from core.role_registry import (
    known_role,
    password_2fa_roles,
    role_label,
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

from services import power_watch, worker_journal
from services.admin_authority import (
    assert_can_manage,
    has_supervisor_authority,
    role_grant_refusal,
    self_role_change_refusal,
)

# How long somebody has to invent their own first password. Stamped when the
# director acts, not when the person reaches a computer — which is the honest
# reading of «an hour», and also the thing to watch: on a shop floor the
# promoted person may be at a workbench. If «Відкрив вікно першого пароля»
# starts outnumbering «Змінено роль» in the journal, this constant is wrong and
# the people are not.
FIRST_PASSWORD_WINDOW = timedelta(minutes=60)


def open_first_password_window(worker: Worker) -> datetime:
    """Stamp the hour in which this person may invent their own password.

    Re-stamped rather than extended, deliberately: each of the four events that
    calls this — a bundle change, a post change, a registration, a reset — is a
    fresh decision by a human, and the clock belongs to the decision. Two of
    them in a morning should give the person an hour from the second one, not
    two hours from the first.

    It writes and does not commit, so it can be used by `apply_post_rights`,
    which deliberately does not commit either: a card save the server later
    refuses must not leave a window standing open behind it. The stamp comes
    back so a caller can tell the person when it runs out without re-reading
    the row it just wrote.
    """
    until = now_kyiv() + FIRST_PASSWORD_WINDOW
    worker.first_password_open_until = until
    return until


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
    itself. Since 07.10.2026 («Х-3», owner: «самая главная роль это программист, после программиста идет директор») the programmer's bundle is
    the exception on that tier: only a programmer grants it, takes it away or
    edits its wearer, so a director no longer re-posts a programmer. Every
    change bumps token_version, so the person's live cookie dies with the old
    role.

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
    and «Програміст» share rank 6 today, so that swap gains nothing and costs
    nothing (a director still cannot take «Програміст» — `role_grant_refusal`
    keeps that bundle a programmer's to hand out, «Х-3») — yet the move was
    refused outright in August, when the pair on
    that step was «Директор» and «Керівник» and the one holder of the second
    had no way to become the first at all (owner report, 19.08.2026). Downward
    is still forbidden, and that is the point of the rule: nobody may strip
    their own authority and leave the plant with no one able to give it back.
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

    refusal = role_grant_refusal(current_user, worker, new_role)
    if refusal:
        raise HTTPException(status_code=403, detail=refusal)

    if new_role == worker.system_role:
        return worker

    old_role = worker.system_role
    worker.system_role = new_role
    # Revocation: the victim's cookie carries the old version and 401s on its
    # next request — a demoted director does not coast on a 12 h cookie.
    worker.token_version = (worker.token_version or 0) + 1
    # And the hour in which they may invent a password, for a bundle that signs
    # in with one. Only for those: a date on a «Працівник» row would be a
    # promise about a door that role does not have, and it reads on the card as
    # noise. The no-op return above is correctly upstream of this — re-saving
    # the same bundle is not an event and must not re-open anything.
    if new_role in password_2fa_roles():
        open_first_password_window(worker)
    else:
        # And a move the other way takes the door away, so any hour standing on
        # the row is now about a screen this person cannot reach. Harmless where
        # it stands — both readers check the bundle before the clock — but the
        # column has to mean one thing on a card somebody is looking at.
        worker.first_password_open_until = None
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

    # role_label, not ROLE_TRANSLATIONS: a bundle the director invented last
    # week has no entry in the trade dictionary, and the log line is the only
    # place the change is written down.
    moved = f"Змінено роль '{worker.full_name}': {role_label(old_role)} → {role_label(new_role)}"
    db.add(
        AdminActionLog(
            admin_name=current_user.full_name,
            action_type="Ролі",
            description=moved,
        )
    )
    worker_journal.record(
        db,
        worker_id=worker.id,
        actor_name=current_user.full_name,
        action_type="rights",
        details=moved,
    )
    await db.commit()
    await db.refresh(worker)

    # Queued after the commit: the role change is decided, and a Telegram that
    # is down must not undo it. Only reaches the people who already have a chat
    # — everyone else is told by role_notice_from when they next sign in.
    if background_tasks is not None and worker.tg_chat_id:
        # Two closing lines, because the two changes ask different things of
        # the person. Into a password bundle, what they have to do is bounded
        # and they must be told by how much — otherwise the hour is a rule only
        # the server knows. Everywhere else the old sentence is still the whole
        # of it.
        closing = (
            "Протягом години зайдіть на сайт і введіть свій номер телефону — "
            "система попросить придумати пароль. Якщо не встигнете, "
            "попросіть керівництво відкрити вікно ще раз."
            if new_role in password_2fa_roles()
            else "Щоб продовжити роботу, увійдіть у систему заново."
        )
        background_tasks.add_task(
            telegram_service.send_message,
            worker.tg_chat_id,
            f"🔔 <b>Вашу роль змінено</b>\n\n"
            f"{html.escape(role_label(old_role))} → "
            f"<b>{html.escape(role_label(new_role))}</b>\n\n"
            f"Змінив: {html.escape(current_user.full_name)}\n"
            f"{closing}",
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
    if too_short := password_too_short(new_password):
        raise HTTPException(status_code=400, detail=too_short)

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
    await power_watch.announce(
        db, current_user, f"змінив пароль «{worker.full_name}» (№{worker.unique_code})"
    )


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

    Rank 5 and up, and then the ladder. Everything else about a person's card
    is guarded by the ladder alone — you edit those below you — and this one
    needs more, because it hands whoever can reach the phone number the power
    to set a password on the account. The people who may do it are the ones
    who already hold every other key. Until 07.10.2026 that was rank 6; «Х-2»
    gave «Керівник зміни» the director's keys one rung lower (owner: «элементарно управляющий смены не может скинуть пароль»), so he resets anybody below
    rank 5 and `assert_can_manage` keeps the director and the programmer out of
    his reach.

    Everything a reset should take, it takes: the hash, the legacy pin, every
    live cookie, and the lockout that three wrong guesses left behind.
    """
    res = await db.execute(select(Worker).where(Worker.id == worker_id))
    worker = res.scalar_one_or_none()
    if not worker:
        raise HTTPException(status_code=404, detail="Співробітника не знайдено")

    if not has_supervisor_authority(current_user):
        raise HTTPException(
            status_code=403,
            detail=(
                "Скидати пароль можуть лише керівник зміни, директор і програміст — "
                "і лише людині нижчого рівня"
            ),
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
    # Unconditional here: _assert_password_account has already refused anything
    # that is not a password account, so there is no bundle left to test for.
    open_first_password_window(worker)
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
            "придумати новий пароль. Зробіть це протягом години: далі вікно "
            "зачиняється, і його доведеться відкривати знову.\n\n"
            "Якщо ви не очікували цього — негайно повідомте керівництво.",
            context="TG PASSWORD",
        )

    logger.info("[ПАРОЛІ] %s скинув пароль %s", current_user.full_name, worker.unique_code)
    await power_watch.announce(
        db, current_user, f"скинув пароль «{worker.full_name}» (№{worker.unique_code})"
    )


async def reopen_first_password_window(
    db: AsyncSession,
    worker_id: int,
    current_user: Worker,
    background_tasks: BackgroundTasks | None = None,
) -> dict:
    """Give somebody another hour to invent the password they missed.

    The door beside the wall. The hour is stamped when the director acts, and
    the promoted person is usually at a workbench when that happens — so the
    ordinary way to meet a shut window is not an attack, it is a fitter who
    came in at lunchtime. Without this route the answer to that would be a
    password reset, which is a rank-6 operation that ends every session on the
    account, for somebody who never had one.

    ASSIGN_ROLES, deliberately, and NOT the rank 6 its neighbour above demands.
    A reset takes a credential away; this opens an hour on an account that
    already has none, and the person who promoted somebody is exactly the
    person who should be able to finish the job. Nothing here is reachable for
    an account that HAS a password — the 409 below is what keeps the two
    routes from becoming one. Do not «fix» this to match `reset_worker_password`.

    Bounded the same way a reset is: the shared `worker_password` limiter, since
    a loop against this route is a machine handing out windows.
    """
    res = await db.execute(select(Worker).where(Worker.id == worker_id))
    worker = res.scalar_one_or_none()
    if not worker:
        raise HTTPException(status_code=404, detail="Співробітника не знайдено")

    # Your own, for the reason a reset refuses it: the way in through this door
    # is a phone number, and opening it on yourself opens it for anybody who
    # knows yours. Your own password is changed in your own cabinet.
    if worker.id == current_user.id:
        raise HTTPException(
            status_code=400,
            detail="Власний пароль змінюють у своєму кабінеті",
        )
    assert_can_manage(current_user, worker)
    _assert_password_account(worker)

    if worker.password_hash or worker.pin_code:
        raise HTTPException(
            status_code=409,
            detail="Цей обліковий запис уже має пароль. Відкривати вікно нема потреби — "
            "скиньте пароль, якщо його забуто.",
        )

    open_until = open_first_password_window(worker)
    opened = f"Відкрив вікно першого пароля '{worker.full_name}' (№{worker.unique_code})"
    db.add(
        AdminActionLog(
            admin_name=current_user.full_name,
            action_type="Паролі",
            description=opened,
        )
    )
    worker_journal.record(
        db,
        worker_id=worker.id,
        actor_name=current_user.full_name,
        action_type="rights",
        details=opened,
    )
    await db.commit()
    await db.refresh(worker)

    if background_tasks is not None and worker.tg_chat_id:
        background_tasks.add_task(
            telegram_service.send_message,
            worker.tg_chat_id,
            "🔑 <b>Вікно для пароля відкрито</b>\n\n"
            f"Це зробив: {html.escape(current_user.full_name)}.\n"
            "Протягом години зайдіть на сайт, введіть свій номер телефону "
            "і придумайте пароль.",
            context="TG PASSWORD",
        )

    logger.info(
        "[ПАРОЛІ] %s відкрив вікно першого пароля %s",
        current_user.full_name,
        worker.unique_code,
    )
    return {"open_until": open_until.isoformat()}


# set_worker_elite lived here until D1. The per-person Control Panel switch
# became an ordinary row in workers.granted_permissions, written by
# services/admin_rights.set_worker_permission — which, unlike this one ever
# did, also revokes sessions when it takes the right away.
