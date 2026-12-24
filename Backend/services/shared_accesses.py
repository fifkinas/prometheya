"""The registry «Доступи»: every shared credential, who answers for it, who holds it.

«И-5b» (designed 23.10.2026, decisions 5, 8, 10 and 11). The owner's line of
03.09.2026 asked for one button that closes a leaver out of every shared
mailbox and service. What was missing was not the button — «Архівувати»
exists — but the list it should produce: nobody knew which shared credentials
the plant has or who holds them (`docs/incident-runbook.md` had «-» in the
holder column for most of its rows). This module keeps that list:

  * `registry` — the card's payload: every access with its owner and its open
    holders as people chips, and the people the pickers offer;
  * `create_access`, `add_holder`, `close_holder`, `mark_rotated` — the four
    acts of the card (decision 11), each journaled «Доступи» in the plant-wide
    journal and in the journal of the person it concerns, each committed here;
  * `update_access` — «Змінити» («И-5c»): the name, the kind, how it closes,
    the Google account, the person responsible, the vault item and the note
    of an access already in the registry, with the journal line naming what
    changed.

**Never a secret value** (decision 10). A row holds a name, a kind, how it is
closed to a leaver, the owner, a hint naming the vault item, dates and notes.
There is no column a password could be typed into, and the notes field is the
director's own prose.

Every person a client names comes through `_person` before it is compared or
stored: the same rule as the warehouse's (`warehouse_service._person`) — a
hidden person is answered to a viewer below the stealth gate exactly as a
missing id is, and an archived one cannot be given a credential.
"""

from datetime import datetime
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from core.errors import ConflictError, NotFoundError, ValidationError
from core.stealth import HIDDEN_NAME, is_unknown_to, sees_hidden
from core.timeutils import now_kyiv, to_kyiv
from database.models import AdminActionLog, SharedAccess, SharedAccessHolder, Worker
from services import worker_journal, workspace_admin
from services.spec_order import name_sort_key, spec_priority_map, spec_rank, worker_sort_key

# The plant-wide journal's word for every line this module and
# `services/offboarding.py` write («Журнал» → people tab).
JOURNAL_ACTION = "Доступи"
# The person's journal code (ck_worker_journal_action, widened by e3b7c9d2a614).
PERSON_JOURNAL_CODE = "access"

KINDS = ("mailbox", "service", "device", "key", "site_account")
ROTATIONS = ("api_google", "manual", "retrieve")
KIND_LABELS = {
    "mailbox": "пошта",
    "service": "сервіс",
    "device": "пристрій",
    "key": "ключ",
    "site_account": "обліковий запис на сайті",
}

NAME_MAX = 120
ADDRESS_MAX = 254
HINT_MAX = 200
NOTES_MAX = 2000

NO_ACCESS = "Доступ не знайдено - оновіть сторінку і повторіть"
NO_HOLDER = "Тримача не знайдено - оновіть сторінку і повторіть"
NO_PERSON = "Людину не знайдено - оновіть список і оберіть її ще раз"
PERSON_ARCHIVED = "{name} в архіві - доступ можна дати лише тому, хто працює"
NAME_REQUIRED = "Назвіть доступ: наприклад «Пошта відділу кадрів» або «Ключ від складу»"
NAME_TOO_LONG = f"Назва доступу - до {NAME_MAX} символів"
HINT_TOO_LONG = f"Назва запису у сховищі паролів - до {HINT_MAX} символів"
NOTES_TOO_LONG = f"Примітка - до {NOTES_MAX} символів"
BAD_KIND = "Оберіть вид доступу: пошта, сервіс, пристрій, ключ або обліковий запис на сайті"
BAD_ROTATION = "Оберіть, як закривати доступ: через Google, вручну змінити пароль або забрати"
OWNER_REQUIRED = "Назвіть відповідального за цей доступ"
DUPLICATE_NAME = "Доступ з такою назвою вже є"
ALREADY_HOLDS = "Ця людина вже тримає цей доступ"
ALREADY_CLOSED = "Цього тримача вже закрито - оновіть сторінку"
ACCESS_OFF = "Доступ «{name}» вимкнено - його не дають новим людям"
RETRIEVE_NOT_ROTATED = "Доступ «{name}» забирають, а не змінюють - пароля в нього немає"
# The two sentences of `CONSTRAINT_MESSAGES` for f7c2a9d4b815, said before the
# database would («И-5c»).
ADDRESS_REQUIRED = "Для автоматичної зміни пароля вкажіть адресу акаунта Google"
ADDRESS_FORMAT = "Адреса акаунта має вигляд name@domain"
ADDRESS_TOO_LONG = f"Адреса акаунта - до {ADDRESS_MAX} символів"
NOTHING_CHANGED = "Нічого не змінено - поля такі самі, як були"


def journal_name(person: Worker | None) -> str:
    """A person as a «Доступи» journal sentence names them: a hidden one never by name.

    The sentence is written once and read by every MANAGE_ACCESSES holder — a
    personal grant below the stealth gate included — so it is masked when it is
    written, for every reader, rather than per reader as `person_chip` does.
    The card above the gate still shows the name; the journal says «приховано».
    """
    if person is None or person.is_hidden is True:
        return HIDDEN_NAME
    return str(person.full_name)


def person_chip(person: Worker | None, ranks: dict[str, int], *, visible: bool) -> dict[str, Any]:
    """One person as the card draws a chip: masked below the stealth gate.

    `spec_order` rides along so the screen sorts with `compareWorkers` and
    agrees with the server's order (invariant 28). A masked person has no id
    and no rank — nothing that would let a client tell them from another.
    A person who is gone from the table (never, since nothing is deleted)
    reads as the masked one rather than as a 500.
    """
    if person is None or (person.is_hidden is True and not visible):
        return {"id": None, "full_name": HIDDEN_NAME, "spec_order": None, "archived": False}
    return {
        "id": int(person.id),
        "full_name": str(person.full_name),
        "spec_order": spec_rank(ranks, person),
        "archived": person.archived_at is not None,
    }


def chip_sort_key(ranks: dict[str, int], person: Worker | None) -> tuple[int, str, int]:
    """«Посада → прізвище → id»; a person who cannot be read sorts last."""
    if person is None:
        return (2**31, "", 0)
    return worker_sort_key(ranks, person)


def _iso(value: datetime | None) -> str | None:
    return to_kyiv(value).isoformat() if value is not None else None


def _clean(value: str | None, limit: int, too_long: str) -> str | None:
    text = (value or "").strip()
    if len(text) > limit:
        raise ValidationError(too_long)
    return text or None


async def _person(db: AsyncSession, worker_id: int | None, *, viewer: Worker) -> Worker:
    """A person the card picked: somebody who exists, is visible and works here."""
    if worker_id is None:
        raise ValidationError(OWNER_REQUIRED)
    person = await db.get(Worker, worker_id)
    if person is None or (person.is_hidden is True and not sees_hidden(viewer)):
        raise NotFoundError(NO_PERSON)
    if person.archived_at is not None:
        raise ValidationError(PERSON_ARCHIVED.format(name=person.full_name))
    return person


def _address(rotation: str, value: str | None) -> str | None:
    """The Google account as stored: lower-cased name@domain, required for `api_google`."""
    address = workspace_admin.normalise(value)
    if address is not None:
        if len(address) > ADDRESS_MAX:
            raise ValidationError(ADDRESS_TOO_LONG)
        if not workspace_admin.ADDRESS.match(address):
            raise ValidationError(ADDRESS_FORMAT)
    if rotation == "api_google" and address is None:
        raise ValidationError(ADDRESS_REQUIRED)
    return address


async def _access(db: AsyncSession, access_id: int) -> SharedAccess:
    row = await db.get(SharedAccess, access_id)
    if row is None:
        raise NotFoundError(NO_ACCESS)
    return row


def journal(
    db: AsyncSession, *, actor: Worker, about: Worker | None, plant: str, person: str
) -> None:
    """Both journals, in the caller's transaction (`worker_journal.record`).

    `plant` is the plant-wide sentence and names the person; `person` is the
    same event said on that person's own card, where their name is the header.
    """
    db.add(
        AdminActionLog(
            admin_name=actor.full_name,
            action_type=JOURNAL_ACTION,
            description=plant,
            subject_worker_id=about.id if about is not None else None,
        )
    )
    if about is not None:
        worker_journal.record(
            db,
            worker_id=about.id,
            actor_name=str(actor.full_name),
            action_type=PERSON_JOURNAL_CODE,
            details=person,
        )


# --------------------------------------------------------------------------
# The read
# --------------------------------------------------------------------------


async def registry(db: AsyncSession, viewer: Worker) -> dict[str, Any]:
    """The card: every access, its owner and open holders, and the pickers' people.

    Holders are the OPEN rows only; a closed one is history and lives in the
    journal. Accesses in Ukrainian alphabetical order (`name_sort_key`),
    switched-off ones included — the card greys them, it does not hide them.
    `outerjoin`: a holder row whose person cannot be read is still a holder
    (invariant 3 at read time).
    """
    visible = sees_hidden(viewer)
    ranks = await spec_priority_map(db)
    accesses = list((await db.execute(select(SharedAccess))).scalars().all())
    accesses.sort(key=lambda a: (name_sort_key(a.name), a.id))

    owners: dict[int, Worker] = {}
    # «И-5f»: the person who changed a password last is a chip like the owner.
    owner_ids = {a.owner_worker_id for a in accesses} | {
        a.last_rotated_by_id for a in accesses if a.last_rotated_by_id is not None
    }
    if owner_ids:
        rows = await db.execute(select(Worker).where(Worker.id.in_(owner_ids)))
        owners = {w.id: w for w in rows.scalars().all()}

    holders: dict[int, list[tuple[SharedAccessHolder, Worker | None]]] = {}
    held = await db.execute(
        select(SharedAccessHolder, Worker)
        .outerjoin(Worker, Worker.id == SharedAccessHolder.worker_id)
        .where(SharedAccessHolder.revoked_at.is_(None))
    )
    for holder, person in held.all():
        holders.setdefault(holder.access_id, []).append((holder, person))

    def holder_rows(access_id: int) -> list[dict[str, Any]]:
        pairs = sorted(holders.get(access_id, []), key=lambda p: chip_sort_key(ranks, p[1]))
        return [
            {
                "holder_id": holder.id,
                "granted_at": _iso(holder.granted_at),
                "person": person_chip(person, ranks, visible=visible),
            }
            for holder, person in pairs
        ]

    people_rows = await db.execute(
        select(Worker).where(Worker.archived_at.is_(None), Worker.is_hidden.isnot(True))
    )
    people = sorted(people_rows.scalars().all(), key=lambda w: worker_sort_key(ranks, w))

    return {
        "accesses": [
            {
                "id": a.id,
                "name": a.name,
                "kind": a.kind,
                "rotation": a.rotation,
                "owner": person_chip(owners.get(a.owner_worker_id), ranks, visible=visible),
                "vault_item_hint": a.vault_item_hint,
                "account_address": a.account_address,
                "last_rotated_at": _iso(a.last_rotated_at),
                "last_rotated_by": (
                    person_chip(owners.get(a.last_rotated_by_id), ranks, visible=visible)
                    if a.last_rotated_by_id is not None
                    else None
                ),
                "notes": a.notes,
                "is_active": bool(a.is_active),
                "created_at": _iso(a.created_at),
                "holders": holder_rows(a.id),
            }
            for a in accesses
        ],
        "people": [person_chip(w, ranks, visible=True) for w in people],
        # «И-5c»: whether «Змінити автоматично» can work, and the domain the
        # form's address belongs to. The file's presence only, no network.
        "workspace": {"ready": workspace_admin.ready(), "domain": workspace_admin.domain()},
    }


# --------------------------------------------------------------------------
# The four acts of the card
# --------------------------------------------------------------------------


async def create_access(
    db: AsyncSession,
    actor: Worker,
    *,
    name: str,
    kind: str,
    rotation: str,
    owner_worker_id: int | None,
    vault_item_hint: str | None,
    notes: str | None,
    account_address: str | None = None,
) -> int:
    """«Додати доступ». The name is the natural key: inserted ON CONFLICT DO NOTHING
    (invariant 8), and a name already taken is refused by its own sentence."""
    clean_name = _clean(name, NAME_MAX, NAME_TOO_LONG)
    if clean_name is None:
        raise ValidationError(NAME_REQUIRED)
    if kind not in KINDS:
        raise ValidationError(BAD_KIND)
    if rotation not in ROTATIONS:
        raise ValidationError(BAD_ROTATION)
    address = _address(rotation, account_address)
    hint = _clean(vault_item_hint, HINT_MAX, HINT_TOO_LONG)
    text = _clean(notes, NOTES_MAX, NOTES_TOO_LONG)
    owner = await _person(db, owner_worker_id, viewer=actor)

    new_id = (
        await db.execute(
            pg_insert(SharedAccess)
            .values(
                name=clean_name,
                kind=kind,
                rotation=rotation,
                owner_worker_id=owner.id,
                vault_item_hint=hint,
                account_address=address,
                notes=text,
                is_active=True,
            )
            .on_conflict_do_nothing(constraint="uq_shared_accesses_name")
            .returning(SharedAccess.id)
        )
    ).scalar_one_or_none()
    if new_id is None:
        raise ConflictError(DUPLICATE_NAME)

    journal(
        db,
        actor=actor,
        about=owner,
        plant=(
            f"Додано доступ «{clean_name}» ({KIND_LABELS[kind]}); "
            f"відповідальний - {journal_name(owner)}"
        ),
        person=f"Призначено відповідальною особою за доступ «{clean_name}»",
    )
    await db.commit()
    return int(new_id)


async def add_holder(db: AsyncSession, actor: Worker, access_id: int, worker_id: int) -> int:
    """«Додати тримача». One open row per person per access, by the partial unique
    index the insert targets (`uq_shared_access_holder_open`)."""
    access = await _access(db, access_id)
    if not access.is_active:
        raise ValidationError(ACCESS_OFF.format(name=access.name))
    person = await _person(db, worker_id, viewer=actor)

    holder_id = (
        await db.execute(
            pg_insert(SharedAccessHolder)
            .values(
                access_id=access.id,
                worker_id=person.id,
                granted_at=now_kyiv(),
                granted_by_id=actor.id,
            )
            .on_conflict_do_nothing(
                index_elements=["access_id", "worker_id"],
                index_where=SharedAccessHolder.revoked_at.is_(None),
            )
            .returning(SharedAccessHolder.id)
        )
    ).scalar_one_or_none()
    if holder_id is None:
        raise ConflictError(ALREADY_HOLDS)

    journal(
        db,
        actor=actor,
        about=person,
        plant=f"{journal_name(person)}: надано доступ «{access.name}»",
        person=f"Надано доступ «{access.name}»",
    )
    await db.commit()
    return int(holder_id)


async def close_holder(db: AsyncSession, actor: Worker, holder_id: int) -> None:
    """«Закрити тримача»: the row gets its end, and stays («Ш»).

    In SQL with the open test in the same WHERE, so two presses close once and
    the second is told so.
    """
    holder = await db.get(SharedAccessHolder, holder_id)
    if holder is None:
        raise NotFoundError(NO_HOLDER)
    closed = await db.execute(
        update(SharedAccessHolder)
        .where(SharedAccessHolder.id == holder_id, SharedAccessHolder.revoked_at.is_(None))
        .values(revoked_at=now_kyiv())
        .execution_options(synchronize_session=False)
    )
    if not closed.rowcount:  # type: ignore[attr-defined]
        raise ConflictError(ALREADY_CLOSED)
    access = await _access(db, holder.access_id)
    person = await db.get(Worker, holder.worker_id)
    journal(
        db,
        actor=actor,
        about=person,
        plant=f"{journal_name(person)}: доступ «{access.name}» закрито",
        person=f"Доступ «{access.name}» закрито",
    )
    await db.commit()


async def mark_rotated(db: AsyncSession, actor: Worker, access_id: int) -> str:
    """«Відмічено: пароль змінено» — the date, never the password."""
    access = await _access(db, access_id)
    if access.rotation == "retrieve":
        raise ValidationError(RETRIEVE_NOT_ROTATED.format(name=access.name))
    moment = now_kyiv()
    access.last_rotated_at = moment
    access.last_rotated_by_id = actor.id
    owner = await db.get(Worker, access.owner_worker_id)
    journal(
        db,
        actor=actor,
        about=owner,
        plant=f"Відмічено: пароль доступу «{access.name}» змінено",
        person=f"Відмічено: пароль доступу «{access.name}» змінено",
    )
    await db.commit()
    return to_kyiv(moment).isoformat()


ROTATION_LABELS = {
    "api_google": "через Google Workspace",
    "manual": "зміною пароля",
    "retrieve": "забрати",
}

# The fields «Змінити» may send; anything else in the body is ignored.
EDITABLE = (
    "name",
    "kind",
    "rotation",
    "account_address",
    "owner_worker_id",
    "vault_item_hint",
    "notes",
)


async def update_access(
    db: AsyncSession, actor: Worker, access_id: int, changes: dict[str, Any]
) -> list[str]:
    """«Змінити» an access («И-5c»: the edit gap «И-5b» left). Commits.

    `changes` holds only the fields the client sent; each is checked exactly as
    «Додати доступ» checks it, and the address is checked against the rotation
    the row will have after the edit. The journal line names every field that
    changed (never a value that could be a secret — there is none). A new
    person responsible is told on their own card. Returns the changed fields.
    """
    access = await _access(db, access_id)
    fields = {k: v for k, v in changes.items() if k in EDITABLE}

    name = access.name
    if "name" in fields:
        name = _clean(fields["name"], NAME_MAX, NAME_TOO_LONG) or ""
        if not name:
            raise ValidationError(NAME_REQUIRED)
    kind = fields.get("kind", access.kind)
    if kind not in KINDS:
        raise ValidationError(BAD_KIND)
    rotation = fields.get("rotation", access.rotation)
    if rotation not in ROTATIONS:
        raise ValidationError(BAD_ROTATION)
    address = _address(
        rotation,
        fields.get("account_address", access.account_address),
    )
    hint = (
        _clean(fields["vault_item_hint"], HINT_MAX, HINT_TOO_LONG)
        if "vault_item_hint" in fields
        else access.vault_item_hint
    )
    text = _clean(fields["notes"], NOTES_MAX, NOTES_TOO_LONG) if "notes" in fields else access.notes
    owner: Worker | None = None
    if "owner_worker_id" in fields:
        wanted = fields["owner_worker_id"]
        # A hidden owner's own id is asked about too («Ж-15c»): compared first,
        # it was «nothing changed» where an id nobody has is refused, and that
        # difference says whose access it is.
        if wanted != access.owner_worker_id or is_unknown_to(actor, await db.get(Worker, wanted)):
            owner = await _person(db, wanted, viewer=actor)

    said: list[str] = []
    changed: list[str] = []
    if name != access.name:
        said.append(f"назва «{access.name}» → «{name}»")
        changed.append("name")
    if kind != access.kind:
        said.append(f"вид - {KIND_LABELS[kind]}")
        changed.append("kind")
    if rotation != access.rotation:
        said.append(f"закривати - {ROTATION_LABELS[rotation]}")
        changed.append("rotation")
    if address != access.account_address:
        said.append(f"адреса акаунта - {address}" if address else "адресу акаунта прибрано")
        changed.append("account_address")
    if owner is not None:
        said.append(f"відповідальний - {journal_name(owner)}")
        changed.append("owner_worker_id")
    if hint != access.vault_item_hint:
        said.append("запис у сховищі паролів")
        changed.append("vault_item_hint")
    if text != access.notes:
        said.append("примітка")
        changed.append("notes")
    if not changed:
        raise ValidationError(NOTHING_CHANGED)

    old_name = access.name
    access.name = name
    access.kind = kind
    access.rotation = rotation
    access.account_address = address
    access.vault_item_hint = hint
    access.notes = text
    if owner is not None:
        access.owner_worker_id = owner.id

    about = owner if owner is not None else await db.get(Worker, access.owner_worker_id)
    journal(
        db,
        actor=actor,
        about=about,
        plant=f"Змінено доступ «{old_name}»: {'; '.join(said)}",
        person=(
            f"Призначено відповідальною особою за доступ «{name}»"
            if owner is not None
            else f"Змінено доступ «{name}», за який відповідає ця людина"
        ),
    )
    # The unique name is the schema's (`uq_shared_accesses_name`): a taken one
    # comes back through the central handler as «Доступ з такою назвою вже є».
    await db.commit()
    return changed
