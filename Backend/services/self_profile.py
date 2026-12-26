"""What a person may change about their own account, and what they may not.

The rule the owner set on 26.08.2026, on the name, the surname and the payroll
number: «нужно ему не давать возможность менять». Phone and email are the
person's own to correct at any time. Those three are not, and never through
this module -- they are what everything else identifies a person by, and the
payroll number is the JWT subject.

That rule is enforced by shape rather than by a check: `ProfileEdit` in the auth
router has two fields on it, so there is nothing here for a name to arrive in.
A guard can be forgotten; a field that does not exist cannot be sent.
"""

from typing import Protocol

from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from core.logger import logger
from core.role_registry import password_2fa_roles
from core.schemas import post_label
from database.models import AdminActionLog, Worker
from services import phone_badges, worker_journal
from services.admin_people import (
    contact_conflict_detail,
    normalized_email,
    normalized_phone,
    unchanged_contact,
)
from services.photo_service import photo_versions


class ContactEdit(Protocol):
    """The shape `update_own_contacts` needs, and nothing more.

    A protocol rather than the router's `ProfileEdit` itself: the pydantic
    models live with the routes in this codebase, and `services/` importing
    from `api/` would close a loop -- the router already imports this module.

    `model_fields_set` is declared read-only because on a pydantic model it is
    a property; the two fields are ordinary attributes there.
    """

    phone: str | None
    email: str | None

    @property
    def model_fields_set(self) -> set[str]: ...


def own_profile(worker: Worker) -> dict[str, object]:
    """Everything «Мій профіль» shows, said plainly enough to render.

    `editable` travels with the data instead of being reimplemented on the
    screen. The list is short and unlikely to grow, but a frontend deciding for
    itself which fields are its to write is how a form ends up offering an edit
    the server will refuse.
    """
    return {
        "worker_id": worker.id,
        "full_name": worker.full_name,
        "unique_code": worker.unique_code,
        "specialization": worker.specialization,
        # The code above stays for clients that key logic off it; what the
        # person reads comes from the dictionary (f3b8d2c6a917).
        "specialization_label": post_label(worker.specialization),
        "phone": worker.phone,
        "email": worker.email,
        "editable": ["phone", "email"],
        # Whether this account signs in with a password at all, which is what
        # decides whether «Мій профіль» offers to change one («Р-10»). Sent by
        # the server rather than worked out from a role code on the screen,
        # for the reason `print_for` exists: this modal is mounted in the
        # cabinet as well as in the three panels, so a QR-only worker opens it
        # too, and a client deciding for itself would offer a form the route
        # refuses. It is the route's own gate, said once.
        "password_login": worker.system_role in password_2fa_roles(),
        # «Підключити Telegram» reads this («СК-32»). A yes or a no, never the chat id.
        "telegram_bound": bool(worker.tg_chat_id),
        # The chat went with the phone that bound it («СК-35»): an empty chat beside a
        # filled column, which only `_settle_chat` leaves. It stays until the
        # person binds again, so a refetch cannot lose the sentence.
        "telegram_lost_with_phone": not worker.tg_chat_id and worker.tg_bound_device_id is not None,
        # «Мій бейдж» on the cabinet's first screen reads this («Т-7»): the route's
        # own gate, said once, as `password_login` above is.
        "phone_badge": phone_badges.offered_to(worker),
    }


async def own_profile_with_photo(db: AsyncSession, worker: Worker) -> dict[str, object]:
    """`own_profile` plus the photograph's version, or None when there is no photograph.

    The cabinet's header and the phone badge draw the face from it («Т-7»), and
    the screen keeps the answer of an edit as its copy, so an edit answers with
    the version too.
    """
    versions = await photo_versions(db, [worker.id])
    return {**own_profile(worker), "photo_version": versions.get(worker.id)}


async def update_own_contacts(
    db: AsyncSession, worker: Worker, data: ContactEdit
) -> dict[str, object]:
    """Change your own phone or email. Omitted means unchanged, null means clear.

    The same `model_fields_set` contract the dossier uses, and for the same
    reason: an empty phone is a state to reach deliberately -- somebody has
    discovered the number on their card is not theirs -- and never something a
    save that only meant to touch the email should do by omission.

    Written to the journal because a contact is a credential here. `/auth/identify`
    finds a management account by phone number and then offers it a password
    field; a phone quietly moved from one card to another moves who can start
    that login. Nobody would go looking for that in the journal, which is
    exactly why it has to be in there when they do.
    """
    changes: list[str] = []

    for field, label in (("phone", "телефон"), ("email", "пошту")):
        if field not in data.model_fields_set:
            continue
        # The same two normalisers the dossier uses. A person correcting their
        # own number types it the way they say it out loud, and «066 660 00 07»
        # must reach the column in the shape `/auth/identify` looks it up by.
        value = (
            normalized_phone(getattr(data, field))
            if field == "phone"
            else normalized_email(getattr(data, field))
        )
        if unchanged_contact(field, getattr(worker, field), value):
            continue
        if value is not None:
            conflict = await contact_conflict_detail(db, field, value, worker.id)
            if conflict:
                raise HTTPException(status_code=409, detail=conflict)
        changes.append(f"{label}: '{getattr(worker, field) or '-'}' на '{value or '-'}'")
        setattr(worker, field, value)

    if changes:
        edited = f"Змінив(ла) власні контакти (№{worker.unique_code}): " + "; ".join(changes)
        db.add(
            AdminActionLog(
                admin_name=worker.full_name,
                action_type="Профіль",
                description=edited,
                subject_worker_id=worker.id,
            )
        )
        # The actor is the subject: nobody did this to them, they did it
        # themselves, and the tab has to say so — a contact is a credential
        # here, and «хто це змінив» is the question the line answers.
        worker_journal.record(
            db,
            worker_id=worker.id,
            actor_name=worker.full_name,
            action_type="profile",
            details=edited,
        )
        await db.commit()
        logger.info("[ПРОФІЛЬ] %s: %s", worker.full_name, "; ".join(changes))

    return {**await own_profile_with_photo(db, worker), "changed": bool(changes)}
