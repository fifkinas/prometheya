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
from collections.abc import Iterable
from datetime import datetime
from typing import NamedTuple

from fastapi import BackgroundTasks, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select

from core import door_budget
from core.logger import logger
from core.passwords import (
    drop_password,
    password_too_short,
    store_password,
    verify_and_upgrade_secret,
)
from core.permissions import Permission
from core.role_registry import (
    is_external_role,
    known_role,
    password_2fa_roles,
    role_label,
)
from core.security import permissions_for
from core.sessions import revoke_all, revoke_others, revoke_table_sessions
from core.spec_registry import ensure_specs_fresh
from core.timeutils import now_kyiv
from database.models import (
    AdminActionLog,
    Role,
    RolePermission,
    Worker,
)

# Imported as a module, not by name: the autouse test fixture stubs
# `telegram_service.send_message`, and a `from … import send_message` here would
# bind the real function before the stub is installed — the suite would reach
# api.telegram.org with the factory's live bot token (invariant 26).
from services import telegram_service  # isort: skip

from services import entry_without_qr, power_watch, telegram_binding, worker_journal
from services.admin_authority import (
    assert_can_manage,
    has_supervisor_authority,
    role_grant_refusal,
    self_role_change_refusal,
)
from services.auth_service import (
    FIRST_PASSWORD_WINDOW,
    RESET_BY_A_CODE,
    TABLET_DOOR_WINDOW,
    issue_first_password_code,
    remote_first_password,
)

# Why the same button refuses a plant account whose chat is bound: a screen's
# code lets it in already, and that chat can take back the password typed there.
TABLET_OPEN_BY_TELEGRAM = "Вхід без пароля для цієї людини і так відчинений: Telegram прив'язано"

# «СК-32»: the dossier's clear of a lost phone.
TELEGRAM_CLEAR_RANK_REFUSAL = "Очищати прив'язку Telegram можуть лише керівник зміни, директор і програміст — і лише людині нижчого рівня"
TELEGRAM_CLEAR_SELF_REFUSAL = "Власну прив'язку Telegram очищає інший керівник"
NOTHING_TO_CLEAR = "Telegram не прив'язано — очищати нічого"

# «Х-4c» (10.10.2026, the owner's pick): who may press «Відчинити планшет» on a
# plant account. ASSIGN_ROLES opens the route, and «HR-менеджер» holds it — so
# without this she could open the door for anybody below her and set that
# person's first password after a scan herself. The texts for people name the
# shift lead and the director, and so does the door now.
TABLET_DOOR_KEEPER_REFUSAL = "Вхід без пароля відчиняє керівник зміни або директор"

# Why a reset refuses an account that has no password («СК-52», P-187.2, D3):
# there is nothing to take. Until then a bound chat let it through, and the
# reset ended every session and stamped nothing anybody needed; the road to a
# first password is the window's button, whatever the chat. The partner's hour
# is that button's too (`reopen_first_password_window`), so no account needs
# this reset to reach its door.
NOTHING_TO_RESET = "Пароля немає - скидати нічого. Відкрийте вікно для пароля."

# Why a password write refuses an account that signs in by a QR scan; the
# lift of «СК-52» says it too.
NOT_A_PASSWORD_ACCOUNT = (
    "Пароль потрібен лише тим, хто входить із паролем — спочатку призначте керівну роль"  # noqa: S105 - a sentence
)

# The person's journal line for a reset («СК-52», P-187.2).
PASSWORD_RESET_LINE = "Пароль скинуто"  # noqa: S105 - a sentence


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


class MoveFacts(NamedTuple):
    """What moving a person onto another bundle does to them («Х-4»)."""

    takes_away: bool
    """The new rank is lower, the password login goes, or a right held today is
    not held after the move. Only then do the person's sessions end."""

    target_long_session: bool
    """The new bundle signs in with a password + Telegram."""

    target_external: bool
    """The new bundle is a partner's («У-1») — the one case that still gets the
    first-password hour, because the partner cannot stand at a plant screen."""


def _decoded(codes: Iterable[str] | None) -> set[Permission]:
    """A per-person array as rights; a code some release dropped grants nothing."""
    out: set[Permission] = set()
    for code in codes or []:
        try:
            out.add(Permission(code))
        except ValueError:
            continue
    return out


async def move_facts(
    db: AsyncSession,
    worker: Worker,
    old_code: str | None,
    new_code: str,
    rights_before: Iterable[Permission],
) -> MoveFacts:
    """Decide what a bundle move takes away, before or after the row is written.

    The owner's word of 07.10.2026: a promotion must not sign anybody out
    («лучше, чтобы этого не было»). So `token_version` is bumped only by a
    move that takes something away — and «something» is the three facts a
    cookie or a guard reads: the rank, the password login, the rights. The
    rights after are the new bundle's own plus the person's arrays as they
    will stand (the caller has already wiped them when that is the answer),
    which is why `rights_before` comes in from the caller: it has to be read
    before the wipe. A gain, or a sideways move with nothing lost, keeps every
    session; the person's next request simply reads the new bundle.

    Read from the table, not from `get_role`, for the reason `_land_on_bundle`
    always gave: the bundle's code comes out of the database, a post created in
    this same request is not in the registry yet, and after a database blip the
    registry falls back to BUILTIN_ROLES, which holds no post bundles at all. A
    bundle the table does not know either is treated as taking away — the
    direction that over-ends sessions rather than leaving one standing.
    """
    codes = {code for code in (old_code, new_code) if code}
    rows = (
        await db.execute(
            select(Role.code, Role.rank, Role.long_session, Role.is_external).where(
                Role.code.in_(codes)
            )
        )
    ).all()
    facts = {row.code: row for row in rows}
    new = facts.get(new_code)
    if new is None:
        return MoveFacts(takes_away=True, target_long_session=False, target_external=False)
    new_base = _decoded(
        (
            await db.execute(
                select(RolePermission.permission_code).where(RolePermission.role_code == new_code)
            )
        ).scalars()
    )
    after = (new_base | _decoded(worker.granted_permissions)) - _decoded(worker.revoked_permissions)
    old = facts.get(old_code) if old_code else None
    takes_away = (
        old is None
        or new.rank < old.rank
        or (old.long_session and not new.long_session)
        or bool(set(rights_before) - after)
    )
    return MoveFacts(
        takes_away=takes_away,
        target_long_session=bool(new.long_session),
        target_external=bool(new.is_external),
    )


def role_change_closing(facts: MoveFacts, worker: Worker) -> str:
    """The Telegram's last line after a role change: what the person does next.

    Four answers since «Х-4», because the four cases ask different things.
    Signed out — sign in again. A partner — the hour, said with its length, or
    it is a rule only the server knows. A plant password post with no password
    yet — the phone they are already signed in on, or any table's QR code;
    the bot is linked already, or this message could not have reached them.
    Anything else took nothing away and asks nothing.
    """
    if facts.takes_away:
        return "Щоб продовжити роботу, увійдіть у систему заново."
    if facts.target_external:
        return (
            "Протягом години зайдіть на сайт і введіть свій номер телефону — "
            "система попросить придумати пароль і одноразовий код: його прочитає "
            "керівник, який відкриє вам вікно для пароля."
        )
    if facts.target_long_session and not worker.password_hash and not worker.pin_code:
        return (
            "Відкрийте сайт на телефоні, де ви вже увійшли, — система попросить "
            "придумати пароль. Немає входу на телефоні — відскануйте QR-код з "
            "екрана будь-якого стола в цеху."
        )
    return "Нові права вже діють — входити заново не треба."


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
    edits its wearer, so a director no longer re-posts a programmer. A change
    that takes something away — a lower rank, the password login, a right —
    bumps token_version, so the person's live cookie dies with the old role;
    since 08.10.2026 («Х-4», owner: «не выкидывать») a change that only adds
    keeps every session, and a password post the person has no password for
    yet holds them on the promotion screen until they set one and link the
    bot (`core.security.get_current_user`).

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
    since 08.10.2026 the person invents it on the phone they are signed in on
    (`POST /auth/profile/promotion/password`) or after a scan of a table's code; the
    hour of `auth_service.set_first_password` is kept for a partner alone.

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

    # «БХ-1»: the office key's guards read the post dictionary snapshot.
    await ensure_specs_fresh(db)
    assert_can_manage(current_user, worker)

    refusal = role_grant_refusal(current_user, worker, new_role)
    if refusal:
        raise HTTPException(status_code=403, detail=refusal)

    if new_role == worker.system_role:
        return worker

    old_role = worker.system_role
    facts = await move_facts(db, worker, old_role, new_role, permissions_for(worker))
    worker.system_role = new_role
    await entry_without_qr.leave_password_post(db, worker, current_user)
    if facts.takes_away:
        # Revocation: the victim's cookie carries the old version and 401s on
        # its next request — a demoted director does not coast on a 12 h
        # cookie. A gain bumps nothing since 08.10.2026 («Х-4»): the person's
        # phone stays signed in, and a password post they have no password for
        # yet holds them on the promotion screen (`get_current_user`) until
        # they set one and link the bot.
        worker.token_version = (worker.token_version or 0) + 1
        # And the device rows behind those cookies, so «Пристрої» stops
        # calling them active. `keep_session` is set only when somebody is
        # changing their OWN role, where the route hands back a working cookie
        # for this very device — ending the row under it would undo that in
        # the same response.
        await revoke_others(
            db,
            worker.id,
            keep_session if worker.id == current_user.id else None,
            "Змінено роль",
        )
    elif facts.target_long_session:
        # A shared screen is never signed in as a password post, and with no
        # bump nothing else would end the PIN or badge session at a table.
        await revoke_table_sessions(db, worker.id, "Змінено роль")
    # The hour in which a password may be invented without a session is the
    # partner's alone since «Х-4»: a plant worker sets it on the phone he is
    # already signed in on, or after a scan of a table's code when his chat or a
    # keeper's fifteen minutes open it («Х-4b»), and an hour in which whoever
    # knows his number could set it for him was the owner's complaint. Cleared
    # everywhere else, so no stamp a keeper did not press stands on a card.
    if facts.target_external:
        open_first_password_window(worker)
    else:
        worker.first_password_open_until = None

    # The notice the person will see when they next sign in, or on the very
    # next request when the move took nothing away. Not for the actor: they
    # are the one who just did it. A column rather than a toast because a bump
    # has already killed the session any toast would have been drawn in.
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
        closing = role_change_closing(facts, worker)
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
        raise HTTPException(status_code=409, detail=NOT_A_PASSWORD_ACCOUNT)


async def change_worker_password(
    db: AsyncSession,
    worker_id: int,
    current_password: str,
    new_password: str,
    current_user: Worker,
    background_tasks: BackgroundTasks | None = None,
    *,
    source_address: str = "unknown",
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

    The route takes a guess at a password on every call, so it pays what the
    login pays and says what the kiosk's change says (M2-21, F10): no answer
    depends on the guess until the guess is the only thing left to check, a miss
    spends the login's budget for this account from this address, and each miss
    leaves a journal line and a message to the person whose password it was.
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

    # Before the guess is looked at. The other way round, a right guess sent
    # with itself as the new password answered 400 and wrote nothing: a test of
    # somebody's password with no change, no journal and no message.
    if new_password == current_password:
        raise HTTPException(status_code=400, detail="Новий пароль має відрізнятися від поточного")
    if too_short := password_too_short(new_password):
        raise HTTPException(status_code=400, detail=too_short)

    # The login door's own budget, under the account's number («СК-51»): a
    # guess at a password costs the same whichever form it was typed into.
    budget = door_budget.account_subject(worker.unique_code)
    if await door_budget.is_locked(budget, source_address):
        raise HTTPException(status_code=429, detail=door_budget.BUDGET_SPENT_DETAIL)

    # The same verification path as login: bcrypt, and a legacy value accepted
    # once and immediately rehashed.
    if not await verify_and_upgrade_secret(db, worker, current_password):
        await door_budget.charge_failure(budget, source_address)
        db.add(
            AdminActionLog(
                admin_name=current_user.full_name,
                action_type="Паролі",
                description=(
                    f"Невдала спроба змінити пароль '{worker.full_name}' "
                    f"(№{worker.unique_code}) — поточний пароль невірний."
                ),
            )
        )
        await db.commit()
        await telegram_service.watch_the_day_of_wrong_passwords(
            worker.id, worker.full_name, worker.tg_chat_id, source_address
        )
        if worker.tg_chat_id:
            telegram_service.send_detached(
                telegram_service.send_message(
                    worker.tg_chat_id,
                    "⚠️ <b>Невдала спроба змінити ваш пароль</b>\n\n"
                    f"Це зробив: {html.escape(current_user.full_name)}, "
                    "поточний пароль введено невірно. Пароль не змінено.\n\n"
                    "Якщо ви про це не знаєте — негайно повідомте керівництво.",
                    context="TG PASSWORD",
                )
            )
        logger.warning(
            "[PASSWORDS] %s failed the current password of %s from %s",
            current_user.unique_code,
            worker.unique_code,
            source_address,
        )
        raise HTTPException(status_code=403, detail="Поточний пароль невірний")

    store_password(worker, new_password)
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

    try:
        await door_budget.clear_door_counters(worker.id, worker.unique_code)
    except Exception as e:
        # Redis being down must not undo a change that has already committed.
        logger.warning("[PASSWORDS] door counters of %s not lifted: %s", worker.unique_code, e)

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

    Where the new password is set changed on 08.10.2026 («Х-4»). A plant
    worker's account gets no hour any more: whoever knew the phone number
    could use it, which was the owner's complaint about the promotion and is
    the same door here. The person scans the QR code on a table's screen in
    the hall, types the number, and the promotion screen asks for the new
    password — and since «Х-4b» (09.10.2026) the code does that only behind a
    bound chat, whose button then confirms the password, or after a keeper
    opened «вхід без пароля» for the person (an account without a chat). A
    partner (`is_external`, «У-1») cannot stand at that screen, so his account
    keeps the hour. An account with no password has nothing to reset, and is
    refused (`NOTHING_TO_RESET`) whatever its chat («СК-52», D3): its road is
    «Відкрити вікно для пароля», which serves a partner too.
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
    external = is_external_role(worker.system_role)
    if not worker.password_hash and not worker.pin_code:
        raise HTTPException(status_code=409, detail=NOTHING_TO_RESET)

    drop_password(worker)
    worker.password_reset_required = True
    # The partner's door alone (see the docstring): a plant worker sets the new
    # password after a scan of a table's code, and an hour standing on his row would be a
    # window for anybody who knows his number.
    if external:
        open_first_password_window(worker)
    else:
        worker.first_password_open_until = None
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
    worker_journal.record(
        db,
        worker_id=worker.id,
        actor_name=current_user.full_name,
        action_type="rights",
        details=PASSWORD_RESET_LINE,
    )
    await db.commit()
    await db.refresh(worker)

    # The account is very likely locked — the usual road here is somebody
    # guessing at a password they no longer remember. A reset behind a
    # fifteen-minute wall is not a repair. Both keys, and both are the
    # account's, not the chat's — see the note on _register_pin_failure in
    # auth_bot.py.
    try:
        await door_budget.clear_door_counters(worker.id, worker.unique_code)
    except Exception as e:
        # Redis being down must not undo a reset that has already committed.
        logger.warning("[PASSWORDS] door counters of %s not lifted: %s", worker.unique_code, e)

    if background_tasks is not None and worker.tg_chat_id:
        # Chosen by the road, not by the bundle («СК-52», D6): a plant card
        # holding «Вхід без QR-коду» sets its password by the keeper's code, as
        # a partner does, and must not be told to scan a table.
        how = (
            RESET_BY_A_CODE
            if remote_first_password(worker, worker.system_role)
            else "Відскануйте QR-код з екрана будь-якого стола в цеху і введіть свій "
            "номер телефону — система попросить придумати новий пароль. Після цього "
            "Telegram доведеться підключити знову: бот запитає табельний номер і пароль."
        )
        background_tasks.add_task(
            telegram_service.send_message,
            worker.tg_chat_id,
            "🔑 <b>Ваш пароль скинуто</b>\n\n"
            f"Це зробив: {html.escape(current_user.full_name)}.\n"
            f"{how}\n\n"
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

    A partner's hour alone since 08.10.2026 («Х-4»): an hour opened for a plant
    worker was an hour for anybody who knows his number. Since 09.10.2026
    («Х-4b», the owner's pick «Відчинити планшет на 15 хвилин») the same button
    serves a plant account too, and what it opens there is one QR login alone:
    fifteen minutes (`TABLET_DOOR_WINDOW`) in which a table's screen in the hall
    lets this one person in — the plant network, a live code, the screen's
    socket, one scan — and never the hour from anywhere. It is for the person
    promoted from the floor whose phone has signed out and who has no chat:
    the keeper presses it with the person in front of them. A plant account
    whose chat is bound needs no keeper — its door is open, and the bot
    confirms the password — so the button refuses it.

    The keeper is rank 5 and up since 10.10.2026 («Х-4c»): the plant branch
    refuses anybody below `has_supervisor_authority` with
    `TABLET_DOOR_KEEPER_REFUSAL`, so HR's ASSIGN_ROLES no longer opens the
    door. The partner's hour stays on ASSIGN_ROLES and the ladder — the
    argument above is about HR as the target of a promotion, not as the keeper
    of a plant account.

    Since «СК-48» (P-179 A1) a plant account whose card holds
    "Вхід без QR-коду" takes the partner's branch — the hour and the six
    digits shown once to the keeper — and keeps the plant branch's rank rule.
    This button is the only thing that stamps that hour: the four events that
    stamp a partner's stamp nothing on such an account. The row is locked
    before the switch is read, as `entry_without_qr.set_switch` locks it before
    writing: a switch-off and this button are ordered, never interleaved, so
    the hour is never stamped on an account switched off a moment before.
    """
    res = await db.execute(select(Worker).where(Worker.id == worker_id).with_for_update())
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
    external = is_external_role(worker.system_role)
    if not external:
        if not has_supervisor_authority(current_user):
            raise HTTPException(status_code=403, detail=TABLET_DOOR_KEEPER_REFUSAL)
        if not remote_first_password(worker, worker.system_role):
            return await _open_the_tablet(db, worker, current_user)

    open_until = open_first_password_window(worker)
    # Before the commit: Redis down must not leave an hour standing that no code
    # can ever use. The code goes back to this keeper once, and to nobody else.
    one_time_code = await issue_first_password_code(worker.id)
    hours = int(FIRST_PASSWORD_WINDOW.total_seconds() // 3600)
    opened = (
        f"Відкрив вікно першого пароля '{worker.full_name}' (№{worker.unique_code})"
        if external
        else f"Відкрив вікно для пароля без заводу для '{worker.full_name}' "
        f"(№{worker.unique_code}) на {hours} год"
    )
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
            "і придумайте пароль. Одноразовий код для цього вам прочитає керівник.",
            context="TG PASSWORD",
        )

    logger.info(
        "[PASSWORDS] %s opened the first-password window of %s",
        current_user.full_name,
        worker.unique_code,
    )
    if not external:
        # A plant account's keepers hear of every door opened on it, the way
        # they hear of the tablet's fifteen minutes («СК-48»).
        await power_watch.announce(
            db,
            current_user,
            f"відкрив вікно для пароля без заводу для «{worker.full_name}» "
            f"(№{worker.unique_code}) на {hours} год",
        )
    return {"open_until": open_until.isoformat(), "tablet": False, "code": one_time_code}


async def clear_telegram_binding(
    db: AsyncSession,
    worker_id: int,
    current_user: Worker,
    background_tasks: BackgroundTasks | None = None,
) -> None:
    """A lost phone: take the chat off the card, so the person can bind a new one («СК-32»).

    The repair the rebind's «Так» needs: since 02.11.2026 a bound chat has to
    agree before the binding moves, and a chat on a phone in a river agrees to
    nothing. Sibling of `reset_worker_password`, with its gates: MANAGE_SYSTEM on
    the route, rank 5 and up, the ladder, never your own. The previous chat a
    promotion remembered goes too, or the new chat would still be waiting on it.
    Sessions stay: the devices list ends those, and a password account is held
    to the promotion screen by `get_current_user` from the next request on.

    The row is locked and the chat forgotten before the commit («СК-37»): the other
    way round a «Це не я» pressed in between read a cleared row whose chat still
    had the say, and bound it back under the keeper's hand. A commit that fails
    after this leaves a chat with less say than it had, the safe way to be wrong.
    """
    res = await db.execute(select(Worker).where(Worker.id == worker_id).with_for_update())
    worker = res.scalar_one_or_none()
    if not worker:
        raise HTTPException(status_code=404, detail="Співробітника не знайдено")
    if not has_supervisor_authority(current_user):
        raise HTTPException(status_code=403, detail=TELEGRAM_CLEAR_RANK_REFUSAL)
    # Your own: a stolen session must not be able to free the second factor.
    if worker.id == current_user.id:
        raise HTTPException(status_code=400, detail=TELEGRAM_CLEAR_SELF_REFUSAL)
    assert_can_manage(current_user, worker)

    remembered = await telegram_binding.previous_chat(worker.id)
    old_chat = worker.tg_chat_id
    if not old_chat and not remembered:
        raise HTTPException(status_code=409, detail=NOTHING_TO_CLEAR)

    worker.tg_chat_id = None
    worker.tg_bound_device_id = None
    cleared = f"Очистив прив'язку Telegram '{worker.full_name}' (№{worker.unique_code})"
    db.add(
        AdminActionLog(
            admin_name=current_user.full_name,
            action_type="Паролі",
            description=cleared,
        )
    )
    worker_journal.record(
        db,
        worker_id=worker.id,
        actor_name=current_user.full_name,
        action_type="rights",
        details=cleared,
    )
    await telegram_binding.forget_previous_chat(worker.id)
    await db.commit()

    if background_tasks is not None and old_chat:
        background_tasks.add_task(
            telegram_service.send_message,
            old_chat,
            "🔑 <b>Цей Telegram відв'язано від вашого акаунта</b>\n\n"
            f"Це зробив: {html.escape(current_user.full_name)}.\n"
            "Якщо ви не очікували цього — негайно повідомте керівництво.",
            context="TG PASSWORD",
        )

    logger.info(
        "[ПАРОЛІ] %s очистив прив'язку Telegram %s", current_user.full_name, worker.unique_code
    )
    await power_watch.announce(
        db,
        current_user,
        f"очистив прив'язку Telegram «{worker.full_name}» (№{worker.unique_code})",
    )


async def _open_the_tablet(db: AsyncSession, worker: Worker, current_user: Worker) -> dict:
    """«Відчинити планшет»: fifteen minutes of «вхід без пароля» for one plant account («Х-4b»).

    The caller has refused yourself, a peer, an account with a password and a
    QR-only worker. The stamp is the partner's column, read on a plant account
    by `auth_service.keeper_window_open` alone, and cleared by the one login it
    lets through. No Telegram to the person — there is no chat to send to; the
    keepers hear of it the way they hear of a reset.
    """
    if worker.tg_chat_id:
        raise HTTPException(status_code=409, detail=TABLET_OPEN_BY_TELEGRAM)

    open_until = now_kyiv() + TABLET_DOOR_WINDOW
    worker.first_password_open_until = open_until
    minutes = int(TABLET_DOOR_WINDOW.total_seconds() // 60)
    opened = (
        f"Відчинив вхід без пароля для '{worker.full_name}' (№{worker.unique_code}) на {minutes} хв"
    )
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

    logger.info(
        "[PASSWORDS] %s opened the passwordless entry for %s",
        current_user.full_name,
        worker.unique_code,
    )
    await power_watch.announce(
        db,
        current_user,
        f"відчинив вхід без пароля для «{worker.full_name}» (№{worker.unique_code}) на {minutes} хв",
    )
    return {"open_until": open_until.isoformat(), "tablet": True}


# set_worker_elite lived here until D1. The per-person Control Panel switch
# became an ordinary row in workers.granted_permissions, written by
# services/admin_rights.set_worker_permission — which, unlike this one ever
# did, also revokes sessions when it takes the right away.
