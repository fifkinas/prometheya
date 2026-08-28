"""The worker card: creating one, correcting one, and refusing a duplicate.

The normalisation helpers at the top are shared by the two writers on purpose.
Every one of them exists because those two disagreed once — registration
normalised the payroll number and the dossier did not, so «7» typed onto a card
already holding «007» made a second row the unique index accepted and nobody on
the floor could tell apart. A refusal names the person who already holds the
number or the contact, because a clash is almost always a typo on the wrong
card rather than something invented.
"""

from fastapi import HTTPException
from sqlalchemy import func, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select

from core.errors import ConflictError, NotFoundError, ValidationError
from core.logger import logger
from core.role_registry import (
    SENIOR_POST_BUNDLES,
    role_label,
)
from core.schemas import EMPLOYMENT_KIND_LABELS, ROLE_TRANSLATIONS
from core.sessions import revoke_all
from core.timeutils import now_kyiv, to_kyiv, today_kyiv
from database.models import (
    AdminActionLog,
    Worker,
)
from services.admin_authority import (
    assert_can_manage,
    has_full_authority,
    role_grant_refusal,
    self_role_change_refusal,
)
from services.admin_posts import (
    assert_assignable_specialization,
    assert_usable_as_post_default,
)

# Shared with the QR registration path: the same Postgres advisory lock, so two
# people being registered at the same time can never get the same number. The
# key is taken directly for the manual-number branch, which must serialize
# against the auto-assignment scan without running it.
from services.auth_service import (
    _WORKER_CODE_LOCK_KEY,
    contact_variants,
    get_next_worker_code_async,
)
from services.role_service import (
    default_role_for_specialization,
)


def normalized_worker_code(raw: str) -> str:
    """A typed payroll number as the database stores it.

    `unique_code` is the JWT `sub` as well as the number on somebody's locker,
    so it is digits only and zero-padded to three. Both writers share this:
    registration used to normalize and the dossier did not, so «7» typed into
    a card that already held «007» produced a second row the unique index was
    happy with and no person in the plant could tell apart.
    """
    code = (raw or "").strip()
    if not code.isdigit():
        raise ValidationError("Табельний номер має складатися лише з цифр")
    if int(code) == 0:
        raise ValidationError("Табельний номер має бути більшим за нуль")
    return f"{int(code):03d}"


# The only country code the plant dials, and how many digits follow it.
PHONE_PREFIX = "+380"
PHONE_DIGITS = 9


def normalized_phone(raw: str | None) -> str | None:
    """A typed number as the database stores it: «+380XXXXXXXXX», or None.

    There was no rule at all until 27.08.2026: «+380666600007a» went in exactly
    as typed, which is a number nobody can dial and a row nothing can repair
    afterwards. Three things follow from what people actually type:

    - The digits are pulled out of whatever arrived. «+38 (066) 660-00-07» is
      pasted out of a messenger and refusing it would be pedantry.
    - «380…», «80…», «0…» and a bare nine digits are the four ways the same
      handset gets written down, and all four normalise to one string.
    - Empty stays empty. A worker with no phone is an ordinary worker, and a
      bare «+380» in the column is a number that looks entered and dials
      nowhere.

    The browser mirrors this in `lib/validators.ts` so the message appears
    while somebody types; this is where the rule lives.
    """
    digits = "".join(ch for ch in (raw or "") if ch.isdigit())
    if not digits:
        # Something was typed and none of it was a digit: that is a mistake
        # worth naming rather than silently storing as «no phone».
        if (raw or "").strip():
            raise ValidationError("Телефон має складатися з цифр")
        return None

    tail = digits
    for prefix in ("380", "80"):
        if tail.startswith(prefix):
            tail = tail[len(prefix) :]
            break
    else:
        tail = tail[1:] if tail.startswith("0") else tail

    if len(tail) != PHONE_DIGITS:
        raise ValidationError(
            f"Введіть {PHONE_DIGITS} цифр після {PHONE_PREFIX} — зараз {len(tail)}"
        )
    return f"{PHONE_PREFIX}{tail}"


def normalized_email(raw: str | None) -> str | None:
    """A typed address, lowercased, or None. Deliberately loose.

    One @, something either side of it, and a dot in the domain. The strict
    grammar accepts addresses no mail server here will ever see and refuses
    ones that work; the only real test of an address is sending to it.
    """
    email = (raw or "").strip().lower()
    if not email:
        return None
    local, sep, domain = email.partition("@")
    if not sep or not local or "." not in domain or domain.startswith(".") or " " in email:
        raise ValidationError("Пошта має виглядати як ivan@example.com")
    if len(domain.rsplit(".", 1)[-1]) < 2:
        raise ValidationError("Пошта має виглядати як ivan@example.com")
    return email


def unchanged_contact(field: str, stored: str | None, value: str | None) -> bool:
    """Is the value being saved the same contact the row already holds?

    Compared like against like. The column is NOT normalised: registration
    wrote down whatever the foreman typed since the plant opened, and
    normalisation only arrived on 27.08.2026 — so `0501112206` in the database
    and `+380501112206` on the way in are one number said twice.

    Without this, every «Зберегти» on an untouched card rewrote the row and put
    a line in «Журнал дій» saying somebody had changed their phone to the
    number it already was. The old value is left exactly as it is: the plan for
    this batch was to validate on the WRITE and not to break what is already
    stored, and a save that changes nothing is not a write.
    """
    if field != "phone":
        return stored == value
    return normalized_phone(stored) == value


# What a taken contact reads as. Two sentences rather than one with a shared
# tail: «номер» and «пошта» take different endings in Ukrainian, and a message
# built by concatenation gets one of the two wrong.
_CONTACT_TAKEN = {
    "phone": "Цей номер телефону вже використовує: {name}",
    "email": "Цю пошту вже використовує: {name}",
}
_CONTACT_ARCHIVED = {
    "phone": "Цей номер телефону закріплений за працівником з архіву: {name}",
    "email": "Цю пошту закріплено за працівником з архіву: {name}",
}


async def contact_conflict_detail(
    db: AsyncSession, field: str, value: str, exclude_id: int
) -> str | None:
    """Who already signs in with this phone or email -- or None if nobody does.

    Both columns are UNIQUE, so a clash is refused either way and
    CONSTRAINT_MESSAGES holds the fallback sentence. This one names the person,
    which is the half that makes the refusal actionable: a contact is almost
    always typed onto the wrong card rather than invented.

    A phone is looked up in EVERY shape it could have been written down in,
    not only the one being saved. The column is not normalised — registration
    wrote down whatever the foreman typed since the plant opened, so
    `0502248506`, `380502248506` and `+380502248506` are all real rows — and
    since 27.08.2026 a save normalises before it writes. Comparing the
    normalised form against a raw row therefore found nothing, and two people
    ended up holding one number: `contact_variants` is the same list
    `/auth/identify` signs somebody in by, so «taken» here means exactly
    «would open a login» there.

    `scalars().first()`, not `scalar_one_or_none()`: those legacy shapes mean
    the query can genuinely return two rows, and a save that answered 500
    instead of naming the holder would be the worse of the two failures.
    """
    if field == "phone":
        wanted = contact_variants(value)
        column = Worker.phone
    else:
        wanted = [value]
        column = Worker.email
    res = await db.execute(
        select(Worker).where(column.in_(wanted), Worker.id != exclude_id).order_by(Worker.id)
    )
    holder = res.scalars().first()
    if not holder:
        return None
    template = _CONTACT_ARCHIVED if holder.archived_at is not None else _CONTACT_TAKEN
    return template[field].format(name=holder.full_name)


async def get_worker_contacts(db: AsyncSession, worker_id: int, current_user: Worker) -> dict:
    """The two fields the roster deliberately does not carry.

    /admin/leaderboard is refetched every two minutes on every management
    screen, and it already once shipped four pay rates to people whose screens
    never drew them. Contacts are read one card at a time instead, by whoever
    is about to edit that card -- and the same rank ladder decides who that is.
    """
    res = await db.execute(select(Worker).where(Worker.id == worker_id))
    worker = res.scalar_one_or_none()
    if not worker:
        raise NotFoundError("Співробітника не знайдено")

    assert_can_manage(current_user, worker)
    return {"phone": worker.phone, "email": worker.email}


def normalized_full_name(raw: str | None) -> str:
    """A typed name as the plant stores it, or a refusal saying what is missing.

    One rule in one place. The form asked for two words and this service asked
    for three characters, so «Іван» was refused on the screen and accepted
    through the API — and the row it created has no surname on any timesheet
    the plant prints. The panel still checks before sending, because a message
    that appears while you type is better than one that arrives after a round
    trip; it repeats this rule rather than standing in for it.

    Inner whitespace is collapsed too: «Іван  Петренко» and «Іван Петренко»
    must not be two people, and the duplicate check below compares strings.
    """
    full_name = " ".join((raw or "").split())
    if len(full_name) < 3 or len(full_name.split(" ")) < 2:
        raise ValidationError("Вкажіть прізвище та ім’я працівника")
    return full_name


async def create_worker_manually(db: AsyncSession, data, current_user: Worker) -> Worker:
    """
    Register a person straight from the foreman/director dashboard.

    The QR flow (services/auth_service.process_registration) needs the new
    hire's own phone in hand: the tablet shows a code, the phone opens the
    form, and the session dies in two minutes. That is unusable when a foreman
    is simply adding someone to today's crew, so this path skips the QR
    entirely and is gated by REGISTER_WORKERS instead.

    The worker gets no password and no contact details are required — those are
    filled in later if the person ever signs in from their own phone. Neither
    is a post: «просто ввёл имя и добавил в штат» (owner, 21.08.2026). A
    postless person still gets a payroll number, and `default_role_for_specialization`
    already answers «Працівник» for no post at all.
    """
    full_name = normalized_full_name(data.full_name)

    # Empty string and None are the same intention — «без посади» — and the
    # column is nullable, so only one of the two shapes is ever stored.
    specialization = (getattr(data, "specialization", None) or "").strip() or None
    if specialization is not None:
        await assert_assignable_specialization(db, specialization)

    phone = normalized_phone(data.phone)
    email = normalized_email(data.email)

    # Two people called «Петренко» on one floor is ordinary, and
    # ix_workers_full_name_lower is deliberately not unique. So the clash is a
    # question, not a verdict: it names the person and their payroll number so
    # the foreman can simply use the existing card.
    #
    # `allow_duplicate_name` is the answer «це інша людина», and it is sent
    # only by a panel that asked out loud. Without it the screen was a dead
    # end — the message appeared and there was no way past it.
    if not getattr(data, "allow_duplicate_name", False):
        dup = await db.execute(
            select(Worker).where(func.lower(Worker.full_name) == full_name.lower())
        )
        existing = dup.scalar_one_or_none()
        if existing:
            raise ConflictError(
                f"«{existing.full_name}» вже є в системі — табельний номер {existing.unique_code}",
                code="duplicate_name",
            )

    # The number and the contacts stay unique whatever the answer was: a
    # namesake is a second person, not a second card for the same phone.
    for field, value in (("phone", phone), ("email", email)):
        if not value:
            continue
        # exclude_id=0 because nobody is being edited — there is no row yet to
        # exclude, and no worker has id 0.
        conflict = await contact_conflict_detail(db, field, value, 0)
        if conflict:
            raise ConflictError(conflict)

    manual_code = (getattr(data, "unique_code", None) or "").strip()
    if manual_code:
        new_code = normalized_worker_code(manual_code)
        # The SAME advisory lock the auto scan takes (held to transaction
        # end): without it a concurrent QR registration could scan the table
        # before this insert lands and pick the very same number.
        await db.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": _WORKER_CODE_LOCK_KEY})
        conflict = await code_conflict_detail(db, new_code)
        if conflict:
            raise HTTPException(status_code=409, detail=conflict)
        # A high manual number simply becomes an occupied slot: the auto scan
        # fills the gaps below it first, then continues past it.
    else:
        # Same advisory lock as the QR path — two foremen registering at once
        # must receive different payroll numbers.
        new_code = await get_next_worker_code_async(db)

    # The post decides the rights (batch 10). Re-checked against the registrar's
    # own rank rather than trusted from the dictionary: REGISTER_WORKERS is held
    # by the foreman and HR too, and a post whose default outranks them would
    # otherwise be a way to mint an account above themselves.
    granted_role = await default_role_for_specialization(db, specialization)
    assert_usable_as_post_default(current_user, granted_role)

    # A date already gone by is not a future start, it is somebody who works
    # here: stored as NULL so no roster has to compare it every time it is read.
    starts_on = getattr(data, "starts_on", None)
    if starts_on is not None and starts_on <= today_kyiv():
        starts_on = None

    # A future hire waits in the archive rather than in the roster (owner's
    # choice of variant, 27.08.2026). `starts_on` alone already hid them from
    # the foremen; the archive is what also keeps them out of «Штат», the HR
    # calendar and every export, so a person entered three weeks early is not
    # three weeks of a blank row everybody scrolls past. `unarchive_started`
    # lets them out at 00:05 on the day.
    #
    # Archived BY the registrar, not by nobody: «Хто в архів» is a column HR
    # reads, and «система» there would be a lie about who made the decision.
    employed_since = getattr(data, "employed_since", None)
    worker = Worker(
        full_name=full_name,
        unique_code=new_code,
        phone=phone,
        email=email,
        specialization=specialization,
        system_role=granted_role,
        pin_code=None,
        password_hash=None,
        is_hidden=False,
        starts_on=starts_on,
        employment_kind=getattr(data, "employment_kind", None),
        # Somebody who starts on Monday has not worked a day yet, so the first
        # working day is the day they start — the one fact about them the form
        # actually has. For everybody else it is left for the first attendance
        # mark to stamp.
        employed_since=employed_since or starts_on,
        archived_at=now_kyiv() if starts_on else None,
        archived_by_id=current_user.id if starts_on else None,
    )
    db.add(worker)
    db.add(
        AdminActionLog(
            admin_name=current_user.full_name,
            action_type="Реєстрація",
            description=f"Додано працівника '{full_name}' (№{new_code}), посада: "
            f"{ROLE_TRANSLATIONS.get(specialization, specialization) if specialization else 'Без посади'}, "
            f"права: «{role_label(granted_role)}»"
            # «в архіві до» rather than «вихід», because that is now what the
            # date does: the person is entered, filed away, and let out on the
            # morning it names.
            + (f", в архіві до {starts_on.strftime('%d.%m.%Y')}" if starts_on else "")
            + (
                f", оформлення: {EMPLOYMENT_KIND_LABELS[worker.employment_kind].lower()}"
                if worker.employment_kind
                else ""
            ),
        )
    )

    try:
        await db.commit()
        await db.refresh(worker)
    except IntegrityError:
        # The advisory lock covers the code, but phone/email can still collide
        # with a row inserted between our check and this commit.
        await db.rollback()
        raise HTTPException(status_code=409, detail="Такий працівник уже існує")
    except Exception:
        await db.rollback()
        raise

    logger.info("[ШТАТ] %s додав працівника %s (№%s)", current_user.full_name, full_name, new_code)
    return worker


async def _default_role_suggestion(
    db: AsyncSession, worker: Worker, actor: Worker, spec_code: str
) -> dict | None:
    """What the new post grants by default, when that is not what they hold.

    «Довідник посад» stores a default bundle per post, and until 26.08.2026 it
    was read in exactly one place: registration. Move somebody from
    «Пакувальник» to «Бригадир» afterwards and the dictionary said they get a
    foreman's rights while the account kept the old ones — the screen states a
    rule that held for new people only (audit M-3).

    Applying it silently was the other wrong answer: a post edit would become a
    rights edit, and the two are not the same act. So the save answers with a
    question instead, and the panel asks it out loud as a separate, named act:
    «Посада „X“ за замовчуванням дає „Y“ — застосувати?»
    Pressing it goes through the ordinary role change,
    with its ladder checks, its session revocation and its journal line.

    Nothing is offered that the actor could not carry out: both refusals are
    the ones `set_worker_role` would raise, asked in advance rather than after
    the button produces a 403.

    `SENIOR_POST_BUNDLES` overlays the dictionary for the two senior trades.
    Their default cannot be stored in the column — see the constant — so
    without it a move to «Старший зварник» offered nothing at all, and the
    screen's whole promise («посада дає права») held for every post but the two
    where it matters most.
    """
    default_code = SENIOR_POST_BUNDLES.get(spec_code) or await default_role_for_specialization(
        db, spec_code
    )
    if default_code == worker.system_role:
        return None
    if self_role_change_refusal(actor, worker, default_code):
        return None
    if role_grant_refusal(actor, default_code):
        return None
    return {
        "spec_code": spec_code,
        "spec_label": ROLE_TRANSLATIONS.get(spec_code, spec_code),
        "role_code": default_code,
        "role_label": role_label(default_code),
        "current_role_code": worker.system_role,
        "current_role_label": role_label(worker.system_role),
    }


async def update_worker_profile(
    db: AsyncSession, worker_id: int, data, current_user: Worker
) -> dict | None:
    """Save the card. Returns the post's default-role question, if there is one."""
    res = await db.execute(select(Worker).where(Worker.id == worker_id))
    worker = res.scalar_one_or_none()
    if not worker:
        raise HTTPException(status_code=404, detail="Співробітника не знайдено")

    assert_can_manage(current_user, worker)

    old_spec = worker.specialization
    new_spec = data.specialization if data.specialization else None
    changes = []

    if old_spec != new_spec:
        # Only a CHANGE is checked against the dictionary: a rates-only edit
        # carries the current value back, and a worker holding a retired post
        # keeps it (D-5 — retirement never mutates holders). Clearing is free.
        if new_spec is not None:
            await assert_assignable_specialization(db, new_spec)
        changes.append(f"посаду з '{old_spec or 'Без посади'}' на '{new_spec or 'Без посади'}'")
    worker.specialization = new_spec

    # The name, on the same authority as the number below and for the same
    # reason: HR enters everybody, and «Іван» with no surname prints on every
    # timesheet exactly as it stands. Omitted is «не чіпати»; sent, it goes
    # through the one normaliser registration uses, so the two paths cannot
    # disagree about what a name is.
    #
    # No duplicate-name question here. That question exists because a foreman
    # typing a name may be creating a second card for somebody who already has
    # one; renaming an EXISTING person into a namesake is a correction, and the
    # card being corrected is the one in front of them.
    if data.full_name is not None:
        new_name = normalized_full_name(data.full_name)
        if new_name != worker.full_name:
            changes.append(f"ПІБ з '{worker.full_name}' на '{new_name}'")
            worker.full_name = new_name

    # The payroll number is a REGISTER_WORKERS edit, not a director-only one.
    # It used to sit in the full-authority branch below, beside the pay rates,
    # which left the HR manager unable to correct a number she had typed
    # herself a minute earlier -- and she is the person who now enters
    # everybody: «теперь у нас HR всех регистрирует» (owner, 21.08.2026).
    # What keeps her off a foreman's card is assert_can_manage above: the
    # rank ladder, not the list of fields.
    if data.unique_code:
        new_code = normalized_worker_code(data.unique_code)
        if new_code != worker.unique_code:
            # The same advisory lock create_worker_manually takes, for the same
            # reason: the unique index would catch a concurrent registration
            # landing on this number, but only as a 409 nobody can explain.
            await db.execute(
                text("SELECT pg_advisory_xact_lock(:key)"), {"key": _WORKER_CODE_LOCK_KEY}
            )
            conflict = await code_conflict_detail(db, new_code)
            if conflict:
                raise HTTPException(status_code=409, detail=conflict)
            changes.append(f"ID-код з '{worker.unique_code}' на '{new_code}'")
            worker.unique_code = new_code
            # The number IS the identity in the cookie: `sub` holds it, and
            # get_current_user resolves the person with
            # `WHERE unique_code == claims.code`. So changing it kills every
            # cookie the person holds whether or not anybody says so — and
            # until this line nobody did. What they saw was every request
            # answering 401 mid-shift while «Пристрої» went on listing the
            # device as live, which is a bug report reading «сайт зламався».
            #
            # Revoked rather than merely bumped, and both rather than either:
            # the bump is what the cookies actually die of, the revoke is what
            # makes the device list agree, and the reason is what the person
            # reads there instead of guessing.
            worker.token_version = (worker.token_version or 0) + 1
            await revoke_all(db, worker.id, "Змінено табельний номер")

    # The start date, on the same authority again -- if a start slipped by a
    # week that is not a reason to enter the person a second time. A date in
    # the past is stored as NULL: they are here now, and every roster reads
    # this column, so the cheapest thing it can hold is nothing.
    if "starts_on" in data.model_fields_set:
        new_start = data.starts_on
        if new_start is not None and new_start <= today_kyiv():
            new_start = None
        if new_start != worker.starts_on:
            old = worker.starts_on.strftime("%d.%m.%Y") if worker.starts_on else "вже працює"
            now = new_start.strftime("%d.%m.%Y") if new_start else "вже працює"
            changes.append(f"дата виходу: '{old}' на '{now}'")
            worker.starts_on = new_start

    # The two office columns. Same model_fields_set contract as the contacts
    # below: omitted is «не чіпати», null is «не вказано» — a state HR reaches
    # on purpose when a card turns out to have been filled in wrongly, and one
    # a posts-only save must not reach by accident.
    if "employment_kind" in data.model_fields_set:
        new_kind = data.employment_kind
        if new_kind != worker.employment_kind:
            changes.append(
                "оформлення: '{}' на '{}'".format(
                    EMPLOYMENT_KIND_LABELS.get(worker.employment_kind or "", "не вказано"),
                    EMPLOYMENT_KIND_LABELS.get(new_kind or "", "не вказано"),
                )
            )
            worker.employment_kind = new_kind

    if "employed_since" in data.model_fields_set:
        new_since = data.employed_since
        # Tomorrow is not a first working day that has happened. `starts_on` is
        # the field for a person who has not started, and letting this one hold
        # a future date would put «стаж: -3 дні» on a card.
        if new_since is not None and new_since > today_kyiv():
            raise HTTPException(
                status_code=422,
                detail="«Працює з» не може бути в майбутньому — для майбутнього є дата виходу",
            )
        if new_since != worker.employed_since:
            old_since = (
                worker.employed_since.strftime("%d.%m.%Y") if worker.employed_since else "невідомо"
            )
            now_since = new_since.strftime("%d.%m.%Y") if new_since else "невідомо"
            changes.append(f"працює з: '{old_since}' на '{now_since}'")
            worker.employed_since = new_since

    # Contacts, on the same authority as the number. Omitted means "leave
    # alone" and null means "clear it" -- the model_fields_set contract the
    # stealth pair below uses, and for the same reason: an empty phone is a
    # state to reach deliberately when a number turns out to be somebody
    # else's, not something a posts-only save should do by omission.
    for field, label in (("phone", "телефон"), ("email", "пошту")):
        if field not in data.model_fields_set:
            continue
        # Normalised before it is compared, so re-saving «066 660 00 07» over
        # «+380666600007» is correctly no change at all rather than a journal
        # line and a needless conflict check.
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
        changes.append(f"{label}: '{getattr(worker, field) or '—'}' на '{value or '—'}'")
        setattr(worker, field, value)

    # The four pay rates used to be written here, under full authority. They
    # are gone from the payload and from every screen: nothing read them
    # (audit 26.08.2026, M-6), so a save that mentions one now changes nothing
    # -- Pydantic drops the unknown key and the stored figure stays as it is.

    # «Може відмічати себе» is a workflow switch, not a stealth level, so it is
    # deliberately NOT behind the director-only gate below: whoever may edit
    # this profile at all may decide it, and that ladder was already applied by
    # assert_can_manage at the top of this function.
    if data.can_mark_self is not None:
        if bool(worker.can_mark_self) != data.can_mark_self:
            changes.append(f"може відмічати себе: {'Так' if data.can_mark_self else 'Ні'}")
        worker.can_mark_self = data.can_mark_self

    # Stealth is the DIRECTOR'S switch: it used to sit inside a super_admin-only
    # branch, so a director toggling it in the dossier had the change silently
    # dropped. Codes and rates above used to be super_admin-only for the same
    # bad reason and now share this one boundary. None means "not in this
    # payload" -- only fields the caller actually sent are judged or written.
    # The level NUMBERS were swapped in batch 10, on the owner's instruction:
    # they now climb with how much is hidden, so 3 is the most thorough. The
    # columns did not move -- a number is a label on a combination of flags,
    # and `is_hidden` alone is still what hides a person everywhere.
    stealth_labels = {
        "is_hidden": "рівень 3, повний",
        "is_hidden_from_status": "рівень 1, статуси бригадирів",
        "show_in_status_when_hidden": "рівень 2, видимий лише у статусах",
        # Not a level at all -- a separate axis, judged by the same authority
        # and written in the same breath. See get_public_leaderboard.
        "is_hidden_from_rating": "поза рейтингом",
    }
    requested_stealth = {
        field: value for field in stealth_labels if (value := getattr(data, field)) is not None
    }
    # For the flags above, None means "not in this payload". For a date and a
    # free-text reason it cannot: None is also how the dossier says «безстроково»
    # and «без причини». model_fields_set is the only thing that separates
    # "sent as null" from "not sent at all".
    sent_until = "stealth_until" in data.model_fields_set
    sent_reason = "stealth_reason" in data.model_fields_set

    if requested_stealth or sent_until or sent_reason:
        if not has_full_authority(current_user):
            raise HTTPException(
                status_code=403, detail="Стелс-режим може змінювати лише «Керівник»"
            )

        new_reason = (
            (data.stealth_reason or "").strip() if sent_reason else (worker.stealth_reason or "")
        )
        new_until = data.stealth_until if sent_until else worker.stealth_until
        # The state this payload ASKS for, computed before anything is written.
        # Judging the worker object after mutating it would leave a rejected
        # edit sitting dirty in the session, to fail at some later flush -- far
        # from here and unable to explain itself.
        #
        # Rating exclusion is deliberately not part of the test: it keeps a
        # name off one board, it does not hide a person from the plant.
        is_stealthed = bool(
            requested_stealth.get("is_hidden", worker.is_hidden)
            or requested_stealth.get("is_hidden_from_status", worker.is_hidden_from_status)
        )

        # The reason used to be mandatory here and in ck_workers_stealth_reason
        # under it. The owner dropped that in batch 13: hiding somebody is
        # usually urgent and always logged -- AdminActionLog names who did it
        # and when either way -- and a required field only bought a second
        # attempt with the word «треба» typed into it.
        if new_until and new_until < today_kyiv():
            # A deadline already in the past would hide the person until the
            # 03:00 job runs and then quietly un-hide them — a state nobody asked
            # for and nobody would understand while looking at it.
            raise HTTPException(status_code=422, detail="Термін стелсу вже минув")

        stealth_changes = []
        for field, value in requested_stealth.items():
            if getattr(worker, field) != value:
                stealth_changes.append(
                    f"стелс-режим ({stealth_labels[field]}): {'Увімкнено' if value else 'Вимкнено'}"
                )
            setattr(worker, field, value)

        if is_stealthed:
            if new_reason != (worker.stealth_reason or ""):
                stealth_changes.append(
                    f"причина стелсу: «{new_reason}»" if new_reason else "прибрано причину стелсу"
                )
            if new_until != worker.stealth_until:
                stealth_changes.append(
                    f"термін стелсу: до {new_until.isoformat()}"
                    if new_until
                    else "стелс безстроково"
                )
            # NULL, never "": the column is nullable and every reader treats
            # absence as "no reason given". An empty string would print as an
            # empty quote on the roster card.
            worker.stealth_reason = new_reason or None
            worker.stealth_until = new_until
            if stealth_changes:
                # Author and timestamp describe the stealth that is in force
                # NOW, so they are re-stamped every time it is reconfigured --
                # the person who last narrowed a hidden worker's exposure is
                # who the card should name.
                worker.stealth_set_by_id = current_user.id
                worker.stealth_set_at = now_kyiv()
        else:
            # Every stealth flag is off, so the reason, the deadline and the
            # author describe nothing. Cleared rather than kept: the card reads
            # them as "why this person is hidden", and they are not. The history
            # survives in AdminActionLog.
            if worker.stealth_reason or worker.stealth_until:
                stealth_changes.append("знято причину та термін стелсу")
            worker.stealth_reason = None
            worker.stealth_until = None
            worker.stealth_set_by_id = None
            worker.stealth_set_at = None

        changes.extend(stealth_changes)

    # Asked before the commit, answered after it: the post has to be the one
    # that was actually saved, and the question must not be raised at all if
    # the save fails on a conflict below.
    suggestion = (
        await _default_role_suggestion(db, worker, current_user, new_spec)
        if old_spec != new_spec and new_spec
        else None
    )

    if changes:
        db.add(
            AdminActionLog(
                admin_name=current_user.full_name,
                action_type="Профіль",
                description=f"Змінено профіль '{worker.full_name}': " + ", ".join(changes),
            )
        )
    await db.commit()
    return suggestion


async def code_conflict_detail(db: AsyncSession, code: str) -> str | None:
    """Who holds a payroll number — or None if nobody does.

    Both places that refuse a number used to stop at «вже зайнятий», which is
    unanswerable: the number is not on any roster, because the person holding
    it may well have left. The owner asked for the other half, 20.08.2026:
    «выдает ошибку: у того-то этот номер зарезервирован» — and where they went.
    """
    res = await db.execute(select(Worker).where(Worker.unique_code == code))
    holder = res.scalar_one_or_none()
    if not holder:
        return None
    if holder.archived_at is not None:
        when = to_kyiv(holder.archived_at)
        stamp = when.strftime("%d.%m.%Y") if when else ""
        return (
            f"Табельний номер {code} закріплений за: {holder.full_name} — "
            f"працівника переведено в архів {stamp}. Номер не звільняється."
        )
    return f"Табельний номер {code} вже зайнятий: {holder.full_name}"
