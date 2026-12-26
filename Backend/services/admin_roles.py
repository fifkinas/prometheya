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
from core.redis_client import redis_client
from core.role_registry import (
    known_role,
    password_2fa_roles,
    role_label,
)
from core.security import permissions_for
from core.sessions import revoke_all, revoke_others, revoke_table_sessions
from core.spec_registry import ensure_specs_fresh
from core.stealth import is_unknown_to
from core.timeutils import as_aware, now_kyiv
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

from services import power_watch, telegram_binding, worker_journal
from services.admin_authority import (
    assert_can_manage,
    assert_post_grant,
    has_supervisor_authority,
    refresh_post_facts,
    role_grant_refusal,
    self_role_change_refusal,
)
from services.auth_service import (
    FIRST_PASSWORD_WINDOW,
    FIRST_WINDOW_CODE_PREFIX,
    PROMOTED_BY_A_CODE,
    RESET_BY_A_CODE,
    issue_first_password_code,
)

# «СК-32»: the dossier's clear of a lost phone.
TELEGRAM_CLEAR_RANK_REFUSAL = "Очищати прив'язку Telegram можуть лише керівник зміни, директор і програміст - і лише людині нижчого рівня"
TELEGRAM_CLEAR_SELF_REFUSAL = "Власну прив'язку Telegram очищає інший керівник"
NOTHING_TO_CLEAR = "Telegram не прив'язано - очищати нічого"

# «СК-54» (P-187.4, 11.12.2026): the one road to a password has one keeper,
# the reset's: rank 5 and up holding MANAGE_SYSTEM. «Х-4c» named the shift
# lead and the director for the tablet's fifteen minutes; the hour and its
# code are theirs now for every account, a partner's included.
WINDOW_KEEPER_REFUSAL = "Вікно для пароля відкривають лише керівник зміни і директор"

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
    "Пароль потрібен лише тим, хто входить із паролем - спочатку призначте керівну роль"  # noqa: S105 - a sentence
)

# The person's journal line for a reset («СК-52», P-187.2).
PASSWORD_RESET_LINE = "Пароль скинуто"  # noqa: S105 - a sentence


class FirstPasswordHour(NamedTuple):
    """The keeper's hour and the six digits minted with it («СК-54», P-187.4).

    Shown once, to the keeper who pressed: the reset, the promotion or
    «Відкрити вікно для пароля». Only the digest stays in Redis.
    """

    open_until: datetime
    code: str

    def as_payload(self) -> dict[str, str]:
        return {"open_until": self.open_until.isoformat(), "code": self.code}


class RoleChange(NamedTuple):
    """What `update_worker_role` did: the row, and the hour a keeper's promotion opened."""

    worker: Worker
    first_password: FirstPasswordHour | None


def is_password_keeper(actor: Worker) -> bool:
    """Whether this actor opens the hour and reads the code: rank 5 and up AND MANAGE_SYSTEM.

    The same test as `sign_in_standing.is_keeper`, which the card's sentences
    read; kept here because that module imports this one.
    """
    return has_supervisor_authority(actor) and Permission.MANAGE_SYSTEM in permissions_for(actor)


async def open_hour_with_code(worker: Worker) -> FirstPasswordHour:
    """Stamp the hour and mint its code together: there is no hour without a code.

    Before the caller's commit, so Redis down refuses the whole act rather than
    leaving an hour standing that no code can use.
    """
    until = open_first_password_window(worker)
    code = await issue_first_password_code(worker.id)
    return FirstPasswordHour(until, code)


async def promotion_hour(
    worker: Worker, facts: "MoveFacts", actor: Worker
) -> FirstPasswordHour | None:
    """The hour a move onto a password post opens («СК-54», P-187.4, item 2).

    A keeper's move onto a post that signs in with a password, for somebody
    with no password, opens the hour and returns the code, as the reset does.
    Anybody else's opens nothing: the card's standing names the keeper's step.
    A move onto a QR post clears the stamp, so no hour stands on a card that
    has no password door.
    """
    if not facts.target_long_session:
        worker.first_password_open_until = None
        return None
    if worker.password_hash or worker.pin_code or not is_password_keeper(actor):
        return None
    return await open_hour_with_code(worker)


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
            select(Role.code, Role.rank, Role.long_session).where(Role.code.in_(codes))
        )
    ).all()
    facts = {row.code: row for row in rows}
    new = facts.get(new_code)
    if new is None:
        return MoveFacts(takes_away=True, target_long_session=False)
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
    return MoveFacts(takes_away=takes_away, target_long_session=bool(new.long_session))


def role_change_closing(facts: MoveFacts, worker: Worker) -> str:
    """The Telegram's last line after a role change: what the person does next.

    Three answers since «СК-54» (P-187.4): signed out, sign in again; a
    password post with no password yet, the one road (`PROMOTED_BY_A_CODE`),
    the same for a partner and a plant account; anything else took nothing
    away and asks nothing.
    """
    if facts.takes_away:
        return "Щоб продовжити роботу, увійдіть у систему заново."
    if facts.target_long_session and not worker.password_hash and not worker.pin_code:
        return PROMOTED_BY_A_CODE
    return "Нові права вже діють - входити заново не треба."


async def update_worker_role(
    db: AsyncSession,
    worker_id: int,
    new_role: str,
    current_user: Worker,
    background_tasks: BackgroundTasks | None = None,
    keep_session: str | None = None,
) -> RoleChange:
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
    since «СК-54» (P-187.4) a keeper's move opens the hour and returns the code
    (`promotion_hour`), which the person types on the phone they are signed in
    on (`POST /auth/profile/promotion/password`) or on the site
    (`auth_service.set_first_password`); anybody else's move opens nothing.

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
    if worker is None or is_unknown_to(current_user, worker):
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

    # «Ж-13» (P-239): a bundle that is not plain, put on or taken off, is the
    # key's whoever holds ASSIGN_ROLES; the post stays as it is.
    await refresh_post_facts(db)
    assert_post_grant(current_user, worker, new_post=worker.specialization, new_role=new_role)

    refusal = role_grant_refusal(current_user, worker, new_role)
    if refusal:
        raise HTTPException(status_code=403, detail=refusal)

    if new_role == worker.system_role:
        return RoleChange(worker, None)

    old_role = worker.system_role
    facts = await move_facts(db, worker, old_role, new_role, permissions_for(worker))
    worker.system_role = new_role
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
    # The one road («СК-54»): a keeper's move opens the hour with its code.
    first_password = await promotion_hour(worker, facts, current_user)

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
            subject_worker_id=worker.id,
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
    return RoleChange(worker, first_password)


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
    if worker is None or is_unknown_to(current_user, worker):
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
                    f"(№{worker.unique_code}) - поточний пароль невірний."
                ),
                subject_worker_id=worker.id,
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
                    "Якщо ви про це не знаєте - негайно повідомте керівництво.",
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
            subject_worker_id=worker.id,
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
            "Ваші пристрої лишаються в системі - виходити нікуди не треба.\n\n"
            "Якщо ви не очікували цього - негайно повідомте керівництво.",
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
) -> FirstPasswordHour:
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

    Since «СК-54» (P-187.4, 11.12.2026) one press does the whole of the
    keeper's part: the password goes, the hour opens and the six digits come
    back in the answer, once, for the keeper to read to the person. The same
    for a partner and a plant account; the hall road (a table's code, a bound
    chat, the tablet's fifteen minutes) is gone. An account with no password
    has nothing to reset, and is refused (`NOTHING_TO_RESET`, «СК-52», D3):
    its road is «Відкрити вікно для пароля».
    """
    res = await db.execute(select(Worker).where(Worker.id == worker_id))
    worker = res.scalar_one_or_none()
    if worker is None or is_unknown_to(current_user, worker):
        raise HTTPException(status_code=404, detail="Співробітника не знайдено")

    if not has_supervisor_authority(current_user):
        raise HTTPException(
            status_code=403,
            detail=(
                "Скидати пароль можуть лише керівник зміни, директор і програміст - "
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
    if not worker.password_hash and not worker.pin_code:
        raise HTTPException(status_code=409, detail=NOTHING_TO_RESET)

    drop_password(worker)
    worker.password_reset_required = True
    # The hour and its code, before the commit (see `open_hour_with_code`).
    hour = await open_hour_with_code(worker)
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
            subject_worker_id=worker.id,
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
    # fifteen-minute wall is not a repair. Every address, both subjects
    # (`door_budget.clear_door_counters`).
    try:
        await door_budget.clear_door_counters(worker.id, worker.unique_code)
    except Exception as e:
        # Redis being down must not undo a reset that has already committed.
        logger.warning("[PASSWORDS] door counters of %s not lifted: %s", worker.unique_code, e)

    if background_tasks is not None and worker.tg_chat_id:
        # The one road for everybody («СК-54»): the keeper reads the code.
        background_tasks.add_task(
            telegram_service.send_message,
            worker.tg_chat_id,
            "🔑 <b>Ваш пароль скинуто</b>\n\n"
            f"Це зробив: {html.escape(current_user.full_name)}.\n"
            f"{RESET_BY_A_CODE}\n\n"
            "Якщо ви не очікували цього - негайно повідомте керівництво.",
            context="TG PASSWORD",
        )

    logger.info("[ПАРОЛІ] %s скинув пароль %s", current_user.full_name, worker.unique_code)
    await power_watch.announce(
        db, current_user, f"скинув пароль «{worker.full_name}» (№{worker.unique_code})"
    )
    return hour


async def reopen_first_password_window(
    db: AsyncSession,
    worker_id: int,
    current_user: Worker,
    background_tasks: BackgroundTasks | None = None,
) -> dict:
    """«Відкрити вікно для пароля»: the hour and its code for an account with no password.

    The door beside the reset, for the account that has nothing to reset: a
    promotion by somebody who is not a keeper, an hour that ran out, a code
    killed by five wrong tries. Since «СК-54» (P-187.4) it is the same act as
    the reset's second half, for every account alike: the hour opens and the
    six digits come back once, to this keeper.

    The keeper is the reset's (`is_password_keeper`: rank 5 and up holding
    MANAGE_SYSTEM). Until «СК-54» a partner's hour stood on ASSIGN_ROLES, so
    HR opened it; there is no hour without a code now, and the code is read
    to the person by somebody who knows them, so it is the keeper's alone.

    A press while a code still works re-mints: a new hour and a new code, and
    the old code dies, because `issue_first_password_code` replaces the digest
    and clears the miss count, so exactly one code ever works. Refusing it
    would lock the person out for up to an hour whenever the keeper closed the
    card or misread a digit, the 09.12 trap again. Whether a code was live is
    read BEFORE the mint, so the journal says «попередній скасовано» only then.
    A dead code (the hour open, the code gone or killed) is the card's
    «дайте новий код», and this button is how it is given too.

    Bounded by the shared `worker_password` limiter, as the reset is: that is
    the only bound on re-minting.
    """
    res = await db.execute(select(Worker).where(Worker.id == worker_id).with_for_update())
    worker = res.scalar_one_or_none()
    if worker is None or is_unknown_to(current_user, worker):
        raise HTTPException(status_code=404, detail="Співробітника не знайдено")

    # Your own, for the reason a reset refuses it. Your own password is
    # changed in your own cabinet.
    if worker.id == current_user.id:
        raise HTTPException(
            status_code=400,
            detail="Власний пароль змінюють у своєму кабінеті",
        )
    if not is_password_keeper(current_user):
        raise HTTPException(status_code=403, detail=WINDOW_KEEPER_REFUSAL)
    assert_can_manage(current_user, worker)
    _assert_password_account(worker)

    if worker.password_hash or worker.pin_code:
        raise HTTPException(
            status_code=409,
            detail="Цей обліковий запис уже має пароль. Відкривати вікно нема потреби - "
            "скиньте пароль, якщо його забуто.",
        )
    until = worker.first_password_open_until
    replaced = bool(
        until is not None
        and as_aware(until) > now_kyiv()
        and await redis_client.exists(f"{FIRST_WINDOW_CODE_PREFIX}{worker.id}")
    )

    hour = await open_hour_with_code(worker)
    hours = int(FIRST_PASSWORD_WINDOW.total_seconds() // 3600)
    who = f"'{worker.full_name}' (№{worker.unique_code})"
    opened = (
        f"Дав новий код для пароля {who} на {hours} год (попередній скасовано)"
        if replaced
        else f"Відкрив вікно для пароля {who} на {hours} год"
    )
    db.add(
        AdminActionLog(
            admin_name=current_user.full_name,
            action_type="Паролі",
            description=opened,
            subject_worker_id=worker.id,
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
            "і придумайте пароль. Код для цього вам прочитає керівник зміни або директор.",
            context="TG PASSWORD",
        )

    logger.info(
        "[PASSWORDS] %s opened the first-password window of %s",
        current_user.full_name,
        worker.unique_code,
    )
    # The account's keepers hear of every hour opened on it («СК-48»), now for
    # a partner too: the hour is one road for everybody.
    named = f"«{worker.full_name}» (№{worker.unique_code})"
    await power_watch.announce(
        db,
        current_user,
        f"дав новий код для пароля {named} на {hours} год (попередній скасовано)"
        if replaced
        else f"відкрив вікно для пароля {named} на {hours} год",
    )
    return hour.as_payload()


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
    if worker is None or is_unknown_to(current_user, worker):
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
            subject_worker_id=worker.id,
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
            "Якщо ви не очікували цього - негайно повідомте керівництво.",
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


# set_worker_elite lived here until D1. The per-person Control Panel switch
# became an ordinary row in workers.granted_permissions, written by
# services/admin_rights.set_worker_permission — which, unlike this one ever
# did, also revokes sessions when it takes the right away.
