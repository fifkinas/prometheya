"""The checklist archiving a person leaves behind, and the 09:00 reminder.

«И-5b» (designed 23.10.2026, decisions 6, 7 and 10). The owner asked for one
button that closes a leaver out of everything. The button exists —
«Архівувати» — and it already ended everything INSIDE the site (the cookie,
the sessions, the badge, the seat, the Hik door) without leaving a word of
proof, and closed nothing OUTSIDE it: the shared mailboxes and services the
person knew stayed open, and nobody had the list of them. This module is the
list and the proof:

  * `open_checklist` — called by `admin_archive.archive` in the archive's own
    transaction, for the reasons `dismissed` and `internship_failed` (never a
    duplicate card). The in-app steps the archive just did are written DONE
    with its timestamp; the Hik door is a step OPEN until the sync reads it
    revoked; every shared credential the person holds is a step due in 24 h
    («Змінити пароль: …»), or in 7 days for one that is taken back rather than
    rotated («Забрати: …»); a management post that held any of them adds the
    vault and the Drive folders.
  * `cancel_on_restore` — the person came back: the open checklist becomes
    «скасовано — повернувся». Its steps stay as they were («Ш»).
  * `complete_step` — «Виконано» / «Пропустити — чому?», by the step's
    assignee or a MANAGE_ACCESSES holder; an access step closes the holder row.
  * `checklists`, `worker_checklists` — the reads of the card and of the
    person's card.
  * `remind_overdue` — the 09:00 job (decision 7): the Hik steps the sync has
    settled are closed, then one Telegram per assignee with their overdue steps
    and one summary to whoever holds MANAGE_ACCESSES.
  * `rotate_access` — «И-5c»: the shared mailbox Google Workspace changes by
    itself, pressed from the step («Змінити автоматично», MANAGE_ACCESSES
    only). The new password goes back in the one response and is never
    written anywhere; every rotation tells the MANAGE_ACCESSES holders by
    Telegram, without the password («И-5c-fix»).
  * `mailbox_password` — «И-5f» (decision «В-45» ★ a, 30.10.2026): the designed
    path for a shared mailbox. The step generates a 20-character password from
    `secrets` and returns it in that one response; the person pastes it in the
    admin console behind the step's link and into the vault, and
    «Пароль змінено» (`complete_step`) records when, by whom and `manual`. The ERP
    never stores the password and the journal names the mailbox only.
  * The leaver's own Google account is a HAND step since «И-5c-fix»: the
    step shows the address, who last changed it on the card and when (the
    journal's contact-edit line), and the admin-console link; the director
    suspends it there and presses «Виконано».

Worker id 1 — the owner — is never the subject of anything automatic here
(decision 10): no checklist is opened for him and no step of his is closed by
a job. Nothing in this module deletes a row.
"""

from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import exists, func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from core.errors import ConflictError, ForbiddenError, NotFoundError, ValidationError
from core.logger import logger
from core.permissions import Permission
from core.role_registry import management_roles
from core.security import permissions_for
from core.stealth import is_unknown_to
from core.timeutils import now_kyiv, to_kyiv
from database.config import AsyncSessionLocal
from database.models import (
    AdminActionLog,
    Offboarding,
    OffboardingStep,
    SharedAccess,
    SharedAccessHolder,
    Worker,
    WorkerJournalEntry,
)
from services import hik_card, workspace_admin
from services.notification_prefs import filter_chats
from services.role_service import workers_with_permission
from services.shared_accesses import (
    HIDDEN_NAME,
    JOURNAL_ACTION,
    chip_sort_key,
    journal,
    journal_name,
    person_chip,
    sees_hidden,
)
from services.spec_order import name_sort_key, spec_priority_map
from services.telegram_service import escape_html, send_message

# The owner's own card (decision 10): never the subject of an automatic act.
OWNER_WORKER_ID = 1

NOTIFICATION_KIND = "offboarding_due"

ROTATE_DUE = timedelta(hours=24)
RETRIEVE_DUE = timedelta(days=7)

OPEN = "open"
DONE = "done"
SKIPPED = "skipped"
CANCELLED = "cancelled"

# The step titles. None of them says «архів»: a checklist is opened for a
# trainee who did not pass too, and the owner's rule of 12.09.2026 is that the
# word is never written about those people.
SESSIONS_TITLE = "Вхід на сайт закрито: завершено сесій - {count}"
BADGE_TITLE = "Бейдж відкликано"
SEAT_TITLE = "Звільнено стіл {code}"
HIK_TITLE = "Закрити прохід у Hik-Connect"
ROTATE_TITLE = "Змінити пароль: {name}"
# «И-5f»: a shared mailbox's step names the mailbox by its address when it has one.
MAILBOX_TITLE = "Змінити пароль скриньки {address}"
RETRIEVE_TITLE = "Забрати: {name}"
VAULT_TITLE = "Прибрати з організації у сховищі паролів"
DRIVE_TITLE = "Відкликати доступи до папок Google Диска"
GOOGLE_TITLE = "Призупинити акаунт Google: {email}"
GOOGLE_TITLE_HIDDEN = "Призупинити акаунт Google"
# Said on a restore when the person's Workspace account step was closed: the
# site never un-suspends it («И-5c»), the director does in the console.
STILL_SUSPENDED = "; акаунт Google лишається призупиненим - увімкніть його в консолі Google"

# What a step closed by Google says in its note («И-5c»).
ROTATED_NOTE = "змінено автоматично"
NOT_THIS_STEP = "Цей крок не про цей доступ - оновіть сторінку"
NOT_AUTOMATIC = "Цей доступ закривають вручну - автоматично змінюють лише акаунти Google Workspace"

# «И-5f»: the hand rotation of a shared mailbox.
MAILBOX = "mailbox"
NOT_A_MAILBOX = "Цей крок не про спільну скриньку - пароль для нього тут не генерується"
HAND_ROTATED = "Пароль скриньки {address} змінено вручну за посиланням"
# The users list of the admin console: the link when the access names no address.
CONSOLE_USERS = "https://admin.google.com/ac/users"

# «И-5c-fix»: the second pair of eyes on every rotation, and never the password.
ROTATED_TELEGRAM = "Пароль скриньки {address} змінено - {who}, {time}"

# The journal's contact-edit lines name the e-mail as «пошту: 'old' на 'new'»,
# both from «Мій профіль» (`self_profile.update_own_contacts`) and from the
# card (`admin_people`): the hand step's provenance is the newest such line.
EMAIL_EDIT_MARK = "пошту: '"

CANCELLED_LINE = "скасовано - повернувся"

NO_STEP = "Крок не знайдено - оновіть сторінку"
NOT_YOURS = "Цей крок призначено іншій людині - відмітити його може вона або той, хто веде доступи"
STEP_CLOSED = "Цей крок уже закрито - оновіть сторінку"
LIST_CANCELLED = "Список скасовано - людина повернулася на роботу"
NOTE_REQUIRED = "Поясніть, чому крок пропущено"
NOTE_MAX = 2000
NOTE_TOO_LONG = f"Пояснення - до {NOTE_MAX} символів"

# The door statuses (`hik_card.doors`) that mean the portal no longer lets
# this person in.
DOOR_SETTLED = (hik_card.DOOR_REVOKED, hik_card.DOOR_GONE)

WHERE_TO_MARK = (
    "Відмітьте кожен крок «Виконано» або «Пропустити» у картці цієї людини "
    "або на «Система» → «Доступи та офбординг»."
)


def _iso(value: datetime | None) -> str | None:
    return to_kyiv(value).isoformat() if value is not None else None


def _short(value: datetime) -> str:
    return to_kyiv(value).strftime("%d.%m %H:%M")


# --------------------------------------------------------------------------
# Opening, cancelling
# --------------------------------------------------------------------------


async def open_checklist(
    db: AsyncSession,
    worker: Worker,
    *,
    actor: Worker,
    archived_at: datetime,
    sessions: int,
    badge: bool,
    seat: str | None,
) -> int | None:
    """The checklist for one person just archived. No commit — `archive()`'s caller does.

    Inserted ON CONFLICT DO NOTHING against `uq_offboardings_open` (invariant
    8): a person who already has an open one keeps it, and None comes back.

    The in-app steps are FACTS the archive just produced, so they are written
    done at `archived_at` by the actor: the sessions (always — the
    `token_version` bump ends every cookie even when no session row was live),
    the badge only if one was revoked, the seat only if one was released. A
    step for a thing that did not exist would be a false proof.
    """
    if worker.id == OWNER_WORKER_ID:
        return None
    offboarding_id = (
        await db.execute(
            pg_insert(Offboarding)
            .values(worker_id=worker.id, archived_at=archived_at, status=OPEN)
            .on_conflict_do_nothing(
                index_elements=["worker_id"], index_where=Offboarding.status == OPEN
            )
            .returning(Offboarding.id)
        )
    ).scalar_one_or_none()
    if offboarding_id is None:
        return None

    steps: list[OffboardingStep] = []

    def done(kind: str, title: str) -> None:
        steps.append(
            OffboardingStep(
                offboarding_id=offboarding_id,
                title=title,
                kind=kind,
                assignee_worker_id=actor.id,
                status=DONE,
                due_at=archived_at,
                done_by_id=actor.id,
                done_at=archived_at,
            )
        )

    def todo(
        kind: str, title: str, assignee: int, due: timedelta, access_id: int | None = None
    ) -> None:
        steps.append(
            OffboardingStep(
                offboarding_id=offboarding_id,
                title=title,
                kind=kind,
                access_id=access_id,
                assignee_worker_id=assignee,
                status=OPEN,
                due_at=archived_at + due,
            )
        )

    done("sessions", SESSIONS_TITLE.format(count=sessions))
    if badge:
        done("badge", BADGE_TITLE)
    if seat:
        done("seat", SEAT_TITLE.format(code=seat))

    # The door: written only when the person has one and the sync is on
    # (`DOOR_OFF` means the ERP is not writing to the portal at all). The
    # sync runs after the commit (`hik_sync.wake`), so at this moment the door
    # is usually still open — the step waits for the 09:00 job to read it
    # closed, rather than claiming what has not happened yet.
    door = (await hik_card.doors(db, [worker.id])).get(worker.id)
    if door is not None and door["status"] != hik_card.DOOR_OFF:
        if door["status"] in DOOR_SETTLED:
            done("hik", HIK_TITLE)
        else:
            todo("hik", HIK_TITLE, actor.id, ROTATE_DUE)

    owner = aliased(Worker)
    held = (
        await db.execute(
            select(SharedAccess, owner)
            .join(SharedAccessHolder, SharedAccessHolder.access_id == SharedAccess.id)
            .outerjoin(owner, owner.id == SharedAccess.owner_worker_id)
            .where(
                SharedAccessHolder.worker_id == worker.id,
                SharedAccessHolder.revoked_at.is_(None),
                SharedAccess.is_active.is_(True),
            )
        )
    ).all()
    for access, access_owner in sorted(held, key=lambda pair: name_sort_key(pair[0].name)):
        # The access's owner closes it — unless the owner is the person
        # leaving, or has left: then the step lands on whoever pressed the
        # button, never on a card nobody signs in with.
        assignee = actor.id
        if (
            access_owner is not None
            and access_owner.id != worker.id
            and access_owner.archived_at is None
        ):
            assignee = access_owner.id
        if access.rotation == "retrieve":
            todo(
                "access", RETRIEVE_TITLE.format(name=access.name), assignee, RETRIEVE_DUE, access.id
            )
        elif access.kind == MAILBOX:
            address = access.account_address or access.name
            todo("access", MAILBOX_TITLE.format(address=address), assignee, ROTATE_DUE, access.id)
        else:
            todo("access", ROTATE_TITLE.format(name=access.name), assignee, ROTATE_DUE, access.id)

    if held and worker.system_role in management_roles():
        todo("vault", VAULT_TITLE, actor.id, ROTATE_DUE)
        todo("drive", DRIVE_TITLE, actor.id, ROTATE_DUE)

    # «И-5c»: the person's own Workspace account, when their card names one in
    # the company's domain (the admin subject's). Always a hand step since
    # «И-5c-fix»: the director suspends the account in the console from the
    # step's link and presses «Виконано» — the address is one the person edits
    # in «Мій профіль», so no button acts on it.
    if workspace_admin.in_domain(worker.email) and (
        workspace_admin.normalise(worker.email) != workspace_admin.subject()
    ):
        email = workspace_admin.normalise(worker.email)
        # A hidden person's address is not stored in the title at all; the
        # one of somebody hidden later is left out at the reading (`title_for`).
        title = (
            GOOGLE_TITLE_HIDDEN if worker.is_hidden is True else GOOGLE_TITLE.format(email=email)
        )
        todo("google", title, actor.id, ROTATE_DUE)

    db.add_all(steps)
    if all(step.status != OPEN for step in steps):
        # Nothing outside the site to close: the checklist is its own proof
        # and is done the moment it is written.
        await db.execute(
            update(Offboarding)
            .where(Offboarding.id == offboarding_id)
            .values(status=DONE, closed_at=archived_at)
            .execution_options(synchronize_session=False)
        )
    await db.flush()
    return int(offboarding_id)


async def cancel_on_restore(db: AsyncSession, worker: Worker, *, actor: Worker) -> bool:
    """The person came back: the open checklist is cancelled. No commit.

    The steps are left exactly as they were — done ones keep their proof, open
    ones are simply no longer asked for (the reads and the reminder skip a
    cancelled checklist). The holder rows stay open: the person holds what
    they held, and the card says so.
    """
    cancelled = (
        await db.execute(
            update(Offboarding)
            .where(Offboarding.worker_id == worker.id, Offboarding.status == OPEN)
            .values(status=CANCELLED, closed_at=now_kyiv())
            .returning(Offboarding.id)
            .execution_options(synchronize_session=False)
        )
    ).scalar_one_or_none()
    if cancelled is None:
        return False
    suspended = (
        await db.execute(
            select(
                exists().where(
                    OffboardingStep.offboarding_id == cancelled,
                    OffboardingStep.kind == "google",
                    OffboardingStep.status == DONE,
                )
            )
        )
    ).scalar()
    tail = STILL_SUSPENDED if suspended else ""
    journal(
        db,
        actor=actor,
        about=worker,
        plant=f"{journal_name(worker)}: список офбордингу {CANCELLED_LINE}{tail}",
        person=f"Список офбордингу {CANCELLED_LINE}{tail}",
    )
    return True


# --------------------------------------------------------------------------
# Completing a step
# --------------------------------------------------------------------------


async def complete_step(
    db: AsyncSession, actor: Worker, step_id: int, *, skip: bool, note: str | None
) -> dict[str, Any]:
    """«Виконано» or «Пропустити — чому?». Commits.

    Allowed to the step's assignee and to a MANAGE_ACCESSES holder, and to
    nobody else (403). The write is one UPDATE with the open test in its WHERE,
    so two presses close the step once. An access step closes the person's
    holder row whichever way it ends — they have left either way — and a done
    rotation stamps the access's `last_rotated_at`, `last_rotated_by_id` and the
    rotation `manual` («И-5f»: done by a person is done by hand). The checklist
    closes with its last open step.
    """
    found = (
        await db.execute(
            select(OffboardingStep, Offboarding)
            .join(Offboarding, Offboarding.id == OffboardingStep.offboarding_id)
            .where(OffboardingStep.id == step_id)
            # The status tests below read these rows; a session that saw them
            # before a bulk UPDATE (the restore's cancel) must not answer stale.
            .execution_options(populate_existing=True)
        )
    ).first()
    if found is None:
        raise NotFoundError(NO_STEP)
    step, offboarding = found
    if step.assignee_worker_id != actor.id and Permission.MANAGE_ACCESSES not in permissions_for(
        actor
    ):
        raise ForbiddenError(NOT_YOURS)
    if offboarding.status == CANCELLED:
        raise ConflictError(LIST_CANCELLED)

    reason = (note or "").strip()
    if skip and not reason:
        raise ValidationError(NOTE_REQUIRED)
    if len(reason) > NOTE_MAX:
        raise ValidationError(NOTE_TOO_LONG)

    moment = now_kyiv()
    closed = await db.execute(
        update(OffboardingStep)
        .where(OffboardingStep.id == step.id, OffboardingStep.status == OPEN)
        .values(
            status=SKIPPED if skip else DONE,
            note=reason or None,
            done_by_id=actor.id,
            done_at=moment,
        )
        .execution_options(synchronize_session=False)
    )
    if not closed.rowcount:  # type: ignore[attr-defined]
        raise ConflictError(STEP_CLOSED)

    if step.access_id is not None:
        await db.execute(
            update(SharedAccessHolder)
            .where(
                SharedAccessHolder.access_id == step.access_id,
                SharedAccessHolder.worker_id == offboarding.worker_id,
                SharedAccessHolder.revoked_at.is_(None),
            )
            .values(revoked_at=moment)
            .execution_options(synchronize_session=False)
        )
        if not skip:
            await db.execute(
                update(SharedAccess)
                .where(SharedAccess.id == step.access_id, SharedAccess.rotation != "retrieve")
                .values(last_rotated_at=moment, last_rotated_by_id=actor.id, rotation="manual")
                .execution_options(synchronize_session=False)
            )

    finished = await _close_if_finished(db, [offboarding.id], moment)

    person = await db.get(Worker, offboarding.worker_id)
    outcome = f"пропущено: {reason}" if skip else "виконано"
    plant = f"{journal_name(person)}: «{step.title}» - {outcome}"
    access = await db.get(SharedAccess, step.access_id) if step.access_id is not None else None
    if not skip and access is not None and access.kind == MAILBOX:
        # «И-5f»: the line names the mailbox and the person, never the password.
        address = access.account_address or access.name
        plant = f"{HAND_ROTATED.format(address=address)}; {plant}"
    journal(
        db,
        actor=actor,
        about=person,
        plant=plant,
        person=f"Офбординг: «{step.title}» - {outcome}",
    )
    await db.commit()
    return {"status": SKIPPED if skip else DONE, "checklist_closed": bool(finished)}


async def mailbox_password(db: AsyncSession, actor: Worker, step_id: int) -> dict[str, Any]:
    """«Згенерувати пароль» on a shared mailbox's step («И-5f»). Writes nothing.

    The same two people as «Виконано» (the step's assignee, a MANAGE_ACCESSES
    holder); the step open on an open list; the access a mailbox closed by a
    password. Twenty characters from `secrets` — the one generator
    `workspace_admin` already has — returned here and nowhere else: no column,
    no journal line, no log. A second press is a new password; the first is
    gone for good, and the step says so.
    """
    step, _ = await _open_step(db, step_id)
    if step.assignee_worker_id != actor.id and Permission.MANAGE_ACCESSES not in permissions_for(
        actor
    ):
        raise ForbiddenError(NOT_YOURS)
    access = (
        await db.get(SharedAccess, step.access_id, populate_existing=True)
        if step.kind == "access" and step.access_id is not None
        else None
    )
    if access is None or access.kind != MAILBOX or access.rotation == "retrieve":
        raise ValidationError(NOT_A_MAILBOX)
    return {"password": workspace_admin.generate_password()}


def _mailbox(step: OffboardingStep, access: SharedAccess | None) -> dict[str, Any] | None:
    """«И-5f»: what the hand rotation of a shared mailbox draws, or None.

    The address (None when the access names none), the admin console's search
    for it — the users list when there is no address — and the vault item's name.
    """
    if step.kind != "access" or access is None:
        return None
    if access.kind != MAILBOX or access.rotation == "retrieve":
        return None
    address = access.account_address
    return {
        "address": address,
        "console_url": workspace_admin.console_url(address) if address else CONSOLE_USERS,
        "vault_item_hint": access.vault_item_hint,
    }


async def _close_if_finished(
    db: AsyncSession, offboarding_ids: list[int], moment: datetime
) -> list[int]:
    """Every open checklist among these with no open step left becomes done."""
    if not offboarding_ids:
        return []
    still_open = exists().where(
        OffboardingStep.offboarding_id == Offboarding.id, OffboardingStep.status == OPEN
    )
    rows = await db.execute(
        update(Offboarding)
        .where(Offboarding.id.in_(offboarding_ids), Offboarding.status == OPEN, ~still_open)
        .values(status=DONE, closed_at=moment)
        .returning(Offboarding.id)
        .execution_options(synchronize_session=False)
    )
    return [int(i) for i in rows.scalars().all()]


# --------------------------------------------------------------------------
# The two steps Google Workspace closes by itself («И-5c»)
# --------------------------------------------------------------------------


async def _open_step(db: AsyncSession, step_id: int) -> tuple[OffboardingStep, Offboarding]:
    """A step that is still open on a list that is still open, read fresh."""
    found = (
        await db.execute(
            select(OffboardingStep, Offboarding)
            .join(Offboarding, Offboarding.id == OffboardingStep.offboarding_id)
            .where(OffboardingStep.id == step_id)
            .execution_options(populate_existing=True)
        )
    ).first()
    if found is None:
        raise NotFoundError(NO_STEP)
    step, offboarding = found
    if offboarding.status == CANCELLED:
        raise ConflictError(LIST_CANCELLED)
    if step.status != OPEN:
        raise ConflictError(STEP_CLOSED)
    return step, offboarding


async def _protected_addresses(db: AsyncSession) -> list[str | None]:
    """The owner's own address (decision 10): never a target, whatever a row says."""
    owner = await db.get(Worker, OWNER_WORKER_ID)
    return [owner.email if owner is not None else None]


async def _close_by_google(
    db: AsyncSession, actor: Worker, step: OffboardingStep, note: str, moment: datetime
) -> bool:
    """The step done with the note Google's act earned. No commit.

    Called AFTER Google acted, so it never raises on a step a second press
    closed in the meantime: the act happened, the caller still reports it.
    """
    closed = await db.execute(
        update(OffboardingStep)
        .where(OffboardingStep.id == step.id, OffboardingStep.status == OPEN)
        .values(status=DONE, note=note, done_by_id=actor.id, done_at=moment)
        .execution_options(synchronize_session=False)
    )
    return bool(closed.rowcount)  # type: ignore[attr-defined]


async def _personal_addresses(db: AsyncSession, address: str) -> list[str | None]:
    """Every `workers.email` equal to this address, archived cards included (the belt)."""
    wanted = workspace_admin.normalise(address)
    rows = await db.execute(
        select(Worker.email).where(func.lower(func.trim(Worker.email)) == wanted)
    )
    return list(rows.scalars().all())


async def _tell_the_second_eyes(
    db: AsyncSession, actor: Worker, address: str, moment: datetime
) -> int:
    """One Telegram line per MANAGE_ACCESSES holder: which mailbox, who, when. Never raises.

    The director's offboarding path (`offboarding_due`, not mutable). Called
    after the commit: the password is already changed and lives only in the
    response being built, so a failure here is logged and nothing else.
    """
    try:
        readers = await workers_with_permission(db, Permission.MANAGE_ACCESSES)
        chats = await filter_chats(db, NOTIFICATION_KIND, readers)
        sent = 0
        for reader in readers:
            if reader.tg_chat_id not in chats:
                continue
            who = (
                HIDDEN_NAME
                if actor.is_hidden is True and not sees_hidden(reader)
                else str(actor.full_name)
            )
            line = ROTATED_TELEGRAM.format(
                address=escape_html(address),
                who=escape_html(who),
                time=to_kyiv(moment).strftime("%H:%M"),
            )
            if await send_message(str(reader.tg_chat_id), line, context="ОФБОРДИНГ"):
                sent += 1
        return sent
    except Exception as exc:
        logger.error("[ОФБОРДИНГ] Rotation notice for %s not sent: %s", address, type(exc).__name__)
        return 0


async def rotate_access(
    db: AsyncSession, actor: Worker, access_id: int, step_id: int
) -> dict[str, Any]:
    """«Змінити автоматично»: a new password on the shared mailbox a leaver knew. Commits.

    Everything the database can refuse is refused BEFORE Google is asked: the
    step must be open, about this access, on an open list; the access must be
    an `api_google` one with its account. Then Google; then the stamp, the
    step and the holder row, and the journal line that names the account and
    never the password. When the sign-out alone failed, the password is
    changed and stamped but the step stays open: the leaver's sessions may
    still be alive.

    The password is in the return value and nowhere else.
    """
    step, offboarding = await _open_step(db, step_id)
    if step.kind != "access" or step.access_id != access_id:
        raise ValidationError(NOT_THIS_STEP)
    access = await db.get(SharedAccess, access_id, populate_existing=True)
    if access is None:
        raise NotFoundError(NOT_THIS_STEP)
    address = access.account_address
    if access.rotation != "api_google" or not address:
        raise ValidationError(NOT_AUTOMATIC)

    result = await workspace_admin.rotate(
        address,
        protected=await _protected_addresses(db),
        personal=await _personal_addresses(db, address),
    )

    moment = now_kyiv()
    await db.execute(
        update(SharedAccess)
        .where(SharedAccess.id == access.id)
        .values(last_rotated_at=moment)
        .execution_options(synchronize_session=False)
    )
    step_closed = False
    finished: list[int] = []
    if result.signed_out:
        step_closed = await _close_by_google(db, actor, step, ROTATED_NOTE, moment)
        await db.execute(
            update(SharedAccessHolder)
            .where(
                SharedAccessHolder.access_id == access.id,
                SharedAccessHolder.worker_id == offboarding.worker_id,
                SharedAccessHolder.revoked_at.is_(None),
            )
            .values(revoked_at=moment)
            .execution_options(synchronize_session=False)
        )
        finished = await _close_if_finished(db, [offboarding.id], moment)

    person = await db.get(Worker, offboarding.worker_id)
    plant = f"Пароль акаунта {address} змінено автоматично"
    if result.signed_out:
        plant += f"; офбординг {journal_name(person)}: «{step.title}» - виконано"
        said = f"Офбординг: «{step.title}» - {ROTATED_NOTE}"
    else:
        plant += "; завершити сесії не вдалося - крок лишився відкритим"
        said = f"Офбординг: «{step.title}» - пароль {ROTATED_NOTE}, сесії не завершено"
    journal(db, actor=actor, about=person, plant=plant, person=said)
    await db.commit()
    await _tell_the_second_eyes(db, actor, address, moment)
    return {
        "password": result.password,
        "signed_out": result.signed_out,
        "step_closed": step_closed,
        "checklist_closed": bool(finished),
        "last_rotated_at": to_kyiv(moment).isoformat(),
    }


def _automatic(
    step: OffboardingStep, access: SharedAccess | None, leaver: Worker | None, *, visible: bool
) -> tuple[str | None, str | None]:
    """(the account the step names, which automatic button) — or neither.

    The leaver's own account (`google`) has its address and never a button
    («И-5c-fix»): it is suspended by hand from the console link.
    """
    if step.kind == "access" and access is not None:
        if access.rotation == "api_google" and access.account_address:
            return access.account_address, "rotate"
        return access.account_address, None
    if step.kind == "google" and leaver is not None and leaver.email:
        if leaver.is_hidden is True and not visible:
            return None, None
        return workspace_admin.normalise(leaver.email), None
    return None, None


def title_for(step: OffboardingStep, leaver: Worker | None, *, visible: bool) -> str:
    """The step's title as this reader may read it («Ж-15c»).

    The stored title of a `google` step carries the leaver's address, and a
    person can be hidden after the checklist was written: whether the address
    is said is decided at the reading, never by what was stored. Every place
    that shows a title to somebody asks here.
    """
    masked = not visible and (leaver is None or leaver.is_hidden is True)
    return GOOGLE_TITLE_HIDDEN if step.kind == "google" and masked else step.title


async def _email_provenance(db: AsyncSession, leaver: Worker, *, visible: bool) -> dict[str, Any]:
    """Who last changed this person's e-mail and when — the newest journal line, or nothing.

    A person edits their own address in «Мій профіль»: the director reads this
    before suspending the account it names («И-5c-fix»). The actor and the
    time only; the line itself also carries the phone, which this card's
    reader may not hold the right to read.

    A reader below the stealth gate (`visible=False`) reads a hidden actor as
    `HIDDEN_NAME`, as the rest of the card and the Telegram line do. The
    journal stores the actor's NAME only, no id, so a hidden actor is
    recognised by that name: the hidden leaver's own edit (the line names
    them), or any worker with `is_hidden IS TRUE` carrying that `full_name`.
    `changed_at` is never masked.
    """
    row = (
        await db.execute(
            select(WorkerJournalEntry.actor_name, WorkerJournalEntry.created_at)
            .where(
                WorkerJournalEntry.worker_id == leaver.id,
                WorkerJournalEntry.details.contains(EMAIL_EDIT_MARK),
            )
            .order_by(WorkerJournalEntry.created_at.desc(), WorkerJournalEntry.id.desc())
            .limit(1)
        )
    ).first()
    if row is None:
        return {"changed_by": None, "changed_at": None}
    changed_by = row.actor_name
    if not visible:
        actor_name = (row.actor_name or "").strip()
        hidden_self = leaver.is_hidden is True and actor_name == str(leaver.full_name).strip()
        hidden_other = (
            hidden_self
            or (
                await db.execute(
                    select(
                        exists().where(
                            func.btrim(Worker.full_name) == actor_name, Worker.is_hidden.is_(True)
                        )
                    )
                )
            ).scalar()
        )
        if hidden_self or hidden_other:
            changed_by = HIDDEN_NAME
    return {"changed_by": changed_by, "changed_at": _iso(row.created_at)}


# --------------------------------------------------------------------------
# The reads
# --------------------------------------------------------------------------


async def _shape(
    db: AsyncSession,
    viewer: Worker,
    offboardings: list[Offboarding],
    *,
    only_assigned: bool,
) -> list[dict[str, Any]]:
    """Checklists with their steps, people as chips, in «посада → прізвище → id».

    `only_assigned` keeps the steps assigned to the viewer and drops a
    checklist left with none — the reader without MANAGE_ACCESSES who owns a
    step (decision 6's exception) sees his own lines and nothing else.
    """
    if not offboardings:
        return []
    visible = sees_hidden(viewer)
    ranks = await spec_priority_map(db)
    can_act_all = Permission.MANAGE_ACCESSES in permissions_for(viewer)
    workspace_ready = can_act_all and workspace_admin.ready()
    now = now_kyiv()

    people = {
        w.id: w
        for w in (
            await db.execute(
                select(Worker).where(Worker.id.in_({o.worker_id for o in offboardings}))
            )
        )
        .scalars()
        .all()
    }
    leavers = {o.id: people.get(o.worker_id) for o in offboardings}
    assignee = aliased(Worker)
    closer = aliased(Worker)
    step_rows = (
        await db.execute(
            select(OffboardingStep, assignee, closer, SharedAccess)
            .outerjoin(assignee, assignee.id == OffboardingStep.assignee_worker_id)
            .outerjoin(closer, closer.id == OffboardingStep.done_by_id)
            .outerjoin(SharedAccess, SharedAccess.id == OffboardingStep.access_id)
            .where(OffboardingStep.offboarding_id.in_([o.id for o in offboardings]))
            .order_by(OffboardingStep.id)
        )
    ).all()
    by_list: dict[int, list[dict[str, Any]]] = {}
    for step, who, by, access in step_rows:
        if only_assigned and step.assignee_worker_id != viewer.id:
            continue
        leaver = leavers.get(step.offboarding_id)
        account, auto = _automatic(step, access, leaver, visible=visible)
        auto = auto if workspace_ready else None
        google_account = None
        if step.kind == "google" and account is not None and leaver is not None:
            # «И-5c-fix»: the hand step's three facts.
            google_account = {
                "address": account,
                "console_url": workspace_admin.console_url(account),
                **await _email_provenance(db, leaver, visible=visible),
            }
        by_list.setdefault(step.offboarding_id, []).append(
            {
                "id": step.id,
                "title": title_for(step, leaver, visible=visible),
                "kind": step.kind,
                "status": step.status,
                "note": step.note,
                "due_at": _iso(step.due_at),
                "done_at": _iso(step.done_at),
                "overdue": step.status == OPEN and step.due_at <= now,
                "assignee": person_chip(who, ranks, visible=visible),
                "done_by": person_chip(by, ranks, visible=visible) if by is not None else None,
                "access_id": step.access_id,
                # «И-5c»: the Google account the step names, and the automatic
                # button: «rotate», or none.
                "account": account,
                "auto": auto,
                # «И-5c-fix»: the leaver's own account, for the hand step only.
                "google_account": google_account,
                # «И-5f»: the shared mailbox's hand rotation, open steps only.
                "mailbox": _mailbox(step, access) if step.status == OPEN else None,
                "_open": step.status == OPEN,
                "_mine": step.assignee_worker_id == viewer.id,
                "_due": step.due_at,
            }
        )

    answer: list[tuple[tuple[int, str, int], datetime, dict[str, Any]]] = []
    for offboarding in offboardings:
        steps = by_list.get(offboarding.id, [])
        if only_assigned and not steps:
            continue
        acting = offboarding.status == OPEN
        open_steps = [s for s in steps if s["_open"]]
        oldest = min((s["_due"] for s in open_steps), default=None)
        for s in steps:
            s["can_act"] = acting and s["_open"] and (can_act_all or s["_mine"])
            if not (acting and s["_open"]):
                s["auto"] = None
            for private in ("_open", "_mine", "_due"):
                s.pop(private)
        person = people.get(offboarding.worker_id)
        answer.append(
            (
                chip_sort_key(ranks, person),
                offboarding.archived_at,
                {
                    "id": offboarding.id,
                    "person": person_chip(person, ranks, visible=visible),
                    "archived_at": _iso(offboarding.archived_at),
                    "status": offboarding.status,
                    "closed_at": _iso(offboarding.closed_at),
                    "open_steps": len(open_steps),
                    "total_steps": len(steps),
                    "oldest_due": _iso(oldest),
                    "steps": steps,
                },
            )
        )
    return [row for _, _, row in sorted(answer, key=lambda item: item[0])]


async def checklists(db: AsyncSession, viewer: Worker) -> list[dict[str, Any]]:
    """The card's list: every open checklist, people in the canonical order."""
    rows = await db.execute(select(Offboarding).where(Offboarding.status == OPEN))
    return await _shape(db, viewer, list(rows.scalars().all()), only_assigned=False)


async def worker_checklists(
    db: AsyncSession, viewer: Worker, worker_id: int
) -> list[dict[str, Any]]:
    """One person's checklists, newest first, for their card.

    A MANAGE_ACCESSES holder reads them whole; anybody else reads only the
    steps assigned to them, and an empty list when there are none — so the
    card can ask for every person it opens without a refusal to explain.
    A hidden leaver below the stealth gate is that empty list too («Ж-15c»):
    the route is about one person, and a row «приховано» answered that the
    number is somebody's. `checklists`, the worklist, keeps the row.
    """
    if is_unknown_to(viewer, await db.get(Worker, worker_id)):
        return []
    rows = await db.execute(
        select(Offboarding)
        .where(Offboarding.worker_id == worker_id)
        .order_by(Offboarding.archived_at.desc(), Offboarding.id.desc())
    )
    only_assigned = Permission.MANAGE_ACCESSES not in permissions_for(viewer)
    shaped = await _shape(db, viewer, list(rows.scalars().all()), only_assigned=only_assigned)
    # One person, so the canonical order is no order: newest first is the read.
    return sorted(shaped, key=lambda row: row["archived_at"] or "", reverse=True)


# --------------------------------------------------------------------------
# The 09:00 job
# --------------------------------------------------------------------------


async def close_settled_doors(db: AsyncSession, moment: datetime) -> int:
    """Close every open Hik step whose door the sync has since closed. No commit."""
    rows = (
        await db.execute(
            select(OffboardingStep, Offboarding)
            .join(Offboarding, Offboarding.id == OffboardingStep.offboarding_id)
            .where(
                OffboardingStep.kind == "hik",
                OffboardingStep.status == OPEN,
                Offboarding.status == OPEN,
                Offboarding.worker_id != OWNER_WORKER_ID,
            )
            .execution_options(populate_existing=True)
        )
    ).all()
    if not rows:
        return 0
    doors = await hik_card.doors(db, sorted({o.worker_id for _, o in rows}))
    closed_lists: list[int] = []
    for step, offboarding in rows:
        door = doors.get(offboarding.worker_id)
        if door is None or door["status"] not in DOOR_SETTLED:
            continue
        since = datetime.fromisoformat(door["since"]) if door.get("since") else moment
        if since < offboarding.archived_at:
            since = moment
        await db.execute(
            update(OffboardingStep)
            .where(OffboardingStep.id == step.id, OffboardingStep.status == OPEN)
            .values(status=DONE, done_at=since)
            .execution_options(synchronize_session=False)
        )
        person = await db.get(Worker, offboarding.worker_id)
        db.add(
            AdminActionLog(
                admin_name="Система",
                action_type=JOURNAL_ACTION,
                description=(
                    f"{journal_name(person)}: прохід у Hik-Connect закрито (звірка {_short(since)})"
                ),
                subject_worker_id=offboarding.worker_id,
            )
        )
        closed_lists.append(offboarding.id)
    await _close_if_finished(db, closed_lists, moment)
    return len(closed_lists)


async def send_overdue_reminders(db: AsyncSession, *, moment: datetime | None = None) -> dict:
    """The job's work on a given session: settle the doors, then tell people.

    One message per assignee who can be written to (active, a chat id, the
    kind not refused by their preferences — it is not mutable, so that last
    test only keeps the catalogue honest), listing their overdue steps; one
    summary of every overdue step to each MANAGE_ACCESSES holder. Nothing
    overdue, nothing sent. Returns the counts, for the log and the tests.
    """
    now = moment or now_kyiv()
    doors = await close_settled_doors(db, now)
    await db.commit()

    leaver = aliased(Worker)
    assignee = aliased(Worker)
    overdue = (
        await db.execute(
            select(OffboardingStep, leaver, assignee)
            .join(Offboarding, Offboarding.id == OffboardingStep.offboarding_id)
            .outerjoin(leaver, leaver.id == Offboarding.worker_id)
            .outerjoin(assignee, assignee.id == OffboardingStep.assignee_worker_id)
            .where(
                Offboarding.status == OPEN,
                OffboardingStep.status == OPEN,
                OffboardingStep.due_at <= now,
            )
            .order_by(OffboardingStep.due_at, OffboardingStep.id)
        )
    ).all()
    counts = {"doors_closed": doors, "overdue": len(overdue), "assignees": 0, "summaries": 0}
    if not overdue:
        return counts

    ranks = await spec_priority_map(db)

    def leaver_name(person: Worker | None, reader: Worker) -> str:
        if person is None or (person.is_hidden is True and not sees_hidden(reader)):
            return HIDDEN_NAME
        return str(person.full_name)

    by_assignee: dict[int, tuple[Worker, list[tuple[OffboardingStep, Worker | None]]]] = {}
    for step, person, who in overdue:
        if who is None or who.archived_at is not None or not who.tg_chat_id:
            continue
        by_assignee.setdefault(who.id, (who, []))[1].append((step, person))

    for who, steps in by_assignee.values():
        if not await filter_chats(db, NOTIFICATION_KIND, [who]):
            continue
        lines = [f"<b>Офбординг: прострочені кроки - {len(steps)}</b>", ""]
        lines += [
            f"• {escape_html(leaver_name(person, who))} - "
            f"{escape_html(title_for(step, person, visible=sees_hidden(who)))} "
            f"(строк {_short(step.due_at)})"
            for step, person in steps
        ]
        lines += ["", WHERE_TO_MARK]
        if await send_message(str(who.tg_chat_id), "\n".join(lines), context="ОФБОРДИНГ"):
            counts["assignees"] += 1

    # The summary is composed per reader: a MANAGE_ACCESSES holder below the
    # stealth gate (a personal grant) reads a hidden person as «приховано».
    readers = await workers_with_permission(db, Permission.MANAGE_ACCESSES)
    readers.sort(key=lambda w: chip_sort_key(ranks, w))
    chats = await filter_chats(db, NOTIFICATION_KIND, readers)
    for reader in readers:
        if reader.tg_chat_id not in chats:
            continue
        summary = [f"<b>Офбординг: прострочено кроків - {len(overdue)}</b>", ""]
        summary += [
            f"• {escape_html(leaver_name(person, reader))} - "
            f"{escape_html(title_for(step, person, visible=sees_hidden(reader)))}; "
            f"відповідає {escape_html(leaver_name(who, reader))} (строк {_short(step.due_at)})"
            for step, person, who in overdue
        ]
        summary += ["", WHERE_TO_MARK]
        if await send_message(str(reader.tg_chat_id), "\n".join(summary), context="ОФБОРДИНГ"):
            counts["summaries"] += 1
    return counts


async def remind_overdue() -> None:
    """The 09:00 job (`scheduler_service.start_scheduler`, under `job_guard`).

    Its own session, rolled back and re-raised on any failure after the log
    line (invariant 22), so `job_guard` sees it and the programmer is told.
    """
    async with AsyncSessionLocal() as db:
        try:
            counts = await send_overdue_reminders(db)
            logger.info(f"[ОФБОРДИНГ] Overdue reminder: {counts}")
        except Exception:
            await db.rollback()
            logger.error("[ОФБОРДИНГ] The 09:00 overdue reminder failed", exc_info=True)
            raise
