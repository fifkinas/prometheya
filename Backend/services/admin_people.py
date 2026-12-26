"""The worker card: creating one, correcting one, and refusing a duplicate.

The normalisation helpers at the top are shared by the two writers on purpose.
Every one of them exists because those two disagreed once — registration
normalised the payroll number and the dossier did not, so «7» typed onto a card
already holding «007» made a second row the unique index accepted and nobody on
the floor could tell apart. A refusal names the person who already holds the
number or the contact, because a clash is almost always a typo on the wrong
card rather than something invented.
"""

from dataclasses import dataclass
from datetime import date

from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select

from core.errors import ConflictError, ForbiddenError, NotFoundError, ValidationError
from core.logger import logger
from core.permissions import Permission
from core.person_match import name_key
from core.role_registry import role_label
from core.schemas import EMPLOYMENT_KIND_LABELS, post_label
from core.security import permissions_for
from core.sessions import revoke_all
from core.spec_registry import ensure_specs_fresh
from core.stealth import is_unknown_to
from core.stealth_floor import forget_hidden
from core.timeutils import now_kyiv, to_kyiv, today_kyiv
from core.worker_status import INTERNSHIP_FAILED
from database.models import (
    AdminActionLog,
    Specialization,
    Worker,
)
from services import employment_history, removed_numbers, similar_people, worker_journal
from services.admin_authority import (
    OFFICE_POST_REFUSAL,
    assert_can_manage,
    assert_employment_backdate,
    assert_may_change_post,
    assert_not_own_employment,
    assert_post_grant,
    employment_guard,
    has_supervisor_authority,
    holds_office_key,
    is_office_post,
    may_read_contacts,
    refresh_post_facts,
)
from services.admin_posts import (
    OFFICE_DOOR_OFF_OFFICE,
    OFFICE_DOOR_ONLY_OFFICE,
    TRADE_DOOR_FIELDS,
    TRADE_DOOR_ONLY_POST,
    assert_assignable_specialization,
    assert_may_assign_trade_post,
    assert_registrable_bundle,
)
from services.admin_rights import apply_post_rights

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
from services.self_attendance import default_can_mark_self, follow_post_default
from services.trainee_promotions import note_post_change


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

# Why a stealth switch is refused, said once. The save route raises it and
# `/foreman/check-session` ships it as `guards.stealth.refusal`, so the greyed
# switch in the dossier and the 403 behind it are the same sentence — one rule
# said one way, whichever of the two the person meets first.
STEALTH_REFUSAL = "Стелс-режим змінюють лише керівник зміни, директор і програміст."

# Why the card refuses «Оформлення» and its date to a caller without
# EXPORT_SALARY. Names neither the person's kind nor a date: the refusal is
# about the caller, and it is raised before the history is read. «Ж-11»: the
# date is no longer called «Діє з» on the card, so the sentence names it by
# what it is.
EMPLOYMENT_KIND_REFUSAL = (
    "Оформлення та його дату змінює лише той, хто завантажує зарплатну відомість."
)

# «Ж-11» (P-233 D4): the registration form's date beside «Оформлення», typed
# for a later day. The cause, then the two ways out: the paper's own date, or
# «Дата виходу» for a person who starts later.
KIND_SINCE_AHEAD = (
    "Дата оформлення не може бути пізніше за сьогодні. Вкажіть дату з наказу чи "
    "договору, а майбутній перший день - у полі «Дата виходу»."
)


def kind_since_before_start(starts_on: date) -> str:
    """A date typed beside the kind of a hire who waits for their first day.

    The card refuses the same thing in its own act 1: a hire who has not
    started is filed from the first day, never from before it.
    """
    return (
        f"Людина виходить {starts_on:%d.%m.%Y}, і оформлення діє з цього дня. "
        "Приберіть дату оформлення або змініть «Дата виходу»."
    )


def asked_kind_since(data) -> date | None:
    """«Ж-11» (P-233 D4): the date typed beside «Оформлення» at registration.

    None when nobody typed one: the card is then dated by the old rule, the
    planned first day or today. A later day than today is refused, and so is
    any date for a hire who waits for a first day still ahead, because that
    first day is when their paperwork starts. Read before anything is locked
    or allocated, so a refusal costs the registrar nothing.
    """
    asked: date | None = getattr(data, "employment_kind_since", None)
    if asked is None:
        return None
    today = today_kyiv()
    if asked > today:
        raise HTTPException(status_code=422, detail=KIND_SINCE_AHEAD)
    starts_on = getattr(data, "starts_on", None)
    if starts_on is not None and starts_on > today:
        raise HTTPException(status_code=422, detail=kind_since_before_start(starts_on))
    return asked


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
            f"Введіть {PHONE_DIGITS} цифр після {PHONE_PREFIX} - зараз {len(tail)}"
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
# A third set, and not a filter over the second («К-N16b», owner 12.09.2026):
# somebody whose trial ended badly is not in the archive on any screen, and the
# word must not be written about them here either. The contact is held all the
# same — the number stays theirs — so the refusal still names the holder.
_CONTACT_FAILED_TRIAL = {
    "phone": "Цей номер телефону закріплений за людиною, яка не пройшла стажування: {name}",
    "email": "Цю пошту закріплено за людиною, яка не пройшла стажування: {name}",
}

# What a start date on somebody who has already left reads as. The column is
# what «Штат» draws a future hire from, so a date written onto a leaver would
# put them back on that screen beside people who start next Monday — and the
# 00:05 job that clears a passed date would then wipe the reason they left,
# silently. The repair is the button that exists for it, named here.
_START_DATE_FROZEN = (
    "Дату виходу можна змінити лише тому, хто працює або ще не вийшов. "
    "Спочатку поверніть людину кнопкою «Повернути»."
)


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
    if holder.archived_at is None:
        template = _CONTACT_TAKEN
    elif holder.archive_reason == INTERNSHIP_FAILED:
        template = _CONTACT_FAILED_TRIAL
    else:
        template = _CONTACT_ARCHIVED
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
    if worker is None or is_unknown_to(current_user, worker):
        raise NotFoundError("Співробітника не знайдено")

    # «Ж-15» D1: one question, asked here and by the journal before it shows a
    # contact value (`admin_authority.may_read_contacts`).
    if not may_read_contacts(current_user, worker):
        # The ladder's own sentence; without REGISTER_WORKERS the route's
        # dependency has already answered.
        assert_can_manage(current_user, worker)
        raise ForbiddenError("Відмова в доступі. Потрібне право: register_workers")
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
    # The office's two columns are the office's at this door too. The card
    # refuses «Оформлення» and its date to a caller without EXPORT_SALARY;
    # registration is gated by REGISTER_WORKERS alone, which the foreman
    # holds, and the form only hides the field from him, so without this a
    # foreman could file a person's kind, and since «Ж-11» backdate it,
    # through the API (security review of «Ж-11», 17.12.2026). Asked first,
    # before anything is read, locked or numbered; the same sentence as the
    # card's. A null is no write: the tablet sends `employment_kind: null`.
    if (
        getattr(data, "employment_kind", None) is not None
        or getattr(data, "employment_kind_since", None) is not None
    ) and Permission.EXPORT_SALARY not in permissions_for(current_user):
        raise ForbiddenError(EMPLOYMENT_KIND_REFUSAL)
    full_name = normalized_full_name(data.full_name)
    # «Ж-11»: checked before the name's lock and the number's. «Ж-11b»: below
    # full authority the typed date reaches back at most a week
    # (`employment_backdate_refusal`), asked here for the same reason, before
    # anything is locked, numbered or written.
    kind_since = asked_kind_since(data)
    assert_employment_backdate(current_user, kind_since)

    # Empty string and None are the same intention — «без посади» — and the
    # column is nullable, so only one of the two shapes is ever stored.
    specialization = (getattr(data, "specialization", None) or "").strip() or None
    if specialization is not None:
        await assert_assignable_specialization(db, specialization)

    phone = normalized_phone(data.phone)
    email = normalized_email(data.email)

    # «ДЛ-1a» (P-159 D2): a warning that names the people, never a block.
    # Two people called «Петренко» on one floor is ordinary, and father and
    # son with one full name exist, so a similar card is a question: the 409
    # names every card the name resembles (`similar_people`), on the roster
    # and in the archive, and the form asks before the button rather than
    # after it. `allow_duplicate_name` is the answer «це інша людина»; it lifts
    # this check and nothing else.
    #
    # The surname's advisory lock is taken BEFORE the read and held to the
    # commit: two registrars typing the same person at the same second are
    # serialised, and the second one reads the first one's card (P-158).
    allow_duplicate = bool(getattr(data, "allow_duplicate_name", False))
    await similar_people.lock_name(db, full_name)
    similar = await similar_people.find_similar(db, full_name, viewer=current_user)
    if similar and not allow_duplicate:
        raise similar_people.similar_refusal(similar)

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
    # by the foreman and HR too, and a post whose base outranks them would
    # otherwise be a way to mint an account above themselves. A long-session
    # post additionally demands a contact — the password login is found by
    # phone or e-mail, and an account with neither can never sign in.
    granted_role = await default_role_for_specialization(db, specialization)
    # «Ж-13»: a post that is not plain is the key's, whoever registers; read
    # the bundles and the posts afresh first, the rule is the write's moment.
    await refresh_post_facts(db)
    assert_post_grant(current_user, None, new_post=specialization, new_role=granted_role)
    # «БХ-1»: the office key's guard reads the post dictionary snapshot.
    await ensure_specs_fresh(db)
    assert_registrable_bundle(current_user, granted_role, has_contact=bool(phone or email))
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
    employment_kind = getattr(data, "employment_kind", None)
    # Whether the card is being opened straight onto the trainee post — that
    # is the day the internship starts (or the planned first day, for a hire
    # entered ahead of time). Evidence the nightly counter never needs, but
    # the office does: «відколи він стажується?» must not be answered by
    # scrolling the journal.
    spec_is_trainee = False
    if specialization:
        spec_is_trainee = bool(
            (
                await db.execute(
                    select(Specialization.is_trainee).where(Specialization.code == specialization)
                )
            ).scalar_one_or_none()
        )
    worker = Worker(
        full_name=full_name,
        unique_code=new_code,
        phone=phone,
        email=email,
        specialization=specialization,
        system_role=granted_role,
        # No password: the column's default. Only core/passwords.py writes it.
        pin_code=None,
        # A card opened straight onto a post that signs in with a password is
        # the fourth way to make an account with none. Since «СК-54» (P-187.4)
        # it opens no hour, a partner's included: there is no hour without the
        # code, and the code is shown by «Відкрити вікно для пароля» on the
        # card, to the keeper who reads it to the person.
        first_password_open_until=None,
        is_hidden=False,
        # «Ч-1»: the seniors and the group leader start with their own row in
        # the list they look at; every other post starts without it.
        can_mark_self=default_can_mark_self(specialization),
        starts_on=starts_on,
        employment_kind=employment_kind,
        # The paperwork holds from the day the person is in — the planned
        # first day for a future hire, today for somebody already standing on
        # the floor. Nothing for a card entered without an «оформлення».
        # «Ж-11»: a date the registrar typed from the order wins over both
        # (`asked_kind_since` already refused it for a hire still to start).
        employment_kind_since=(
            (kind_since or starts_on or today_kyiv()) if employment_kind else None
        ),
        # Same day, same reasoning, for a card opened straight onto the
        # trainee post: the internship begins when the person does. «Ж-11c»:
        # a date of «Оформлення» typed from the paper starts the stage too, so
        # a trainee entered two days late does not count two days short.
        internship_started_on=(
            ((kind_since if employment_kind else None) or starts_on or today_kyiv())
            if spec_is_trainee
            else None
        ),
        # Somebody who starts on Monday has not worked a day yet, so the first
        # working day is the day they start — the one fact about them the form
        # actually has. For everybody else it is left for the first attendance
        # mark to stamp.
        employed_since=employed_since or starts_on,
        archived_at=now_kyiv() if starts_on else None,
        archived_by_id=current_user.id if starts_on else None,
    )
    db.add(worker)
    # Composed once and written twice: the plant-wide journal and the person's
    # own tab say the same sentence about the same registration, because they
    # are one fact and a reader comparing the two must not find two wordings.
    registered = (
        f"Додано працівника '{full_name}' (№{new_code}), посада: "
        f"{post_label(specialization) if specialization else 'Без посади'}, "
        f"права: «{role_label(granted_role)}»"
        # «в архіві до» rather than «вихід», because that is now what the
        # date does: the person is entered, filed away, and let out on the
        # morning it names.
        + (f", в архіві до {starts_on.strftime('%d.%m.%Y')}" if starts_on else "")
        + (
            f", оформлення: {EMPLOYMENT_KIND_LABELS[worker.employment_kind].lower()}"
            if worker.employment_kind
            else ""
        )
        # «Ж-11»: a date typed from the paper is a fact the journal keeps; the
        # default one (today, the first day) says nothing new.
        + (f" з {kind_since:%d.%m.%Y}" if worker.employment_kind and kind_since is not None else "")
    )

    try:
        # The id both journal lines are keyed by. Inside the try because a flush
        # can raise the very IntegrityError the commit below is guarded
        # against — a phone or an e-mail that collided with a row inserted
        # between our check and this statement.
        await db.flush()
        db.add(
            AdminActionLog(
                admin_name=current_user.full_name,
                action_type="Реєстрація",
                description=registered,
                subject_worker_id=worker.id,
            )
        )
        # «Ж-9»: the dated row beside the column, in the same transaction, so
        # a past day's list files the person from the day the card says.
        if worker.employment_kind and worker.employment_kind_since:
            await employment_history.record(
                db,
                worker,
                worker.employment_kind,
                worker.employment_kind_since,
                current_user,
            )
        worker_journal.record(
            db,
            worker_id=worker.id,
            actor_name=current_user.full_name,
            action_type="registration",
            details=registered,
        )
        # «ДЛ-1a» D5: an override leaves a trace on the new card, and its pair row («ДЛ-1b»).
        await similar_people.record_distinct_pair(
            db, worker_id=worker.id, others=similar, actor=current_user, act="create"
        )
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


def _kind_label(kind: str | None) -> str:
    return EMPLOYMENT_KIND_LABELS.get(kind or "", "не вказано")


def _since_refusal(previous: date) -> HTTPException:
    """D6's sentence: «Діє з» may not reach back to the run before the current one."""
    return HTTPException(
        status_code=422,
        detail=(f"Раніше, {previous:%d.%m.%Y}, оформлення вже змінювали - дата має бути пізнішою"),
    )


# «Ж-11»: named by what the date is, since the card names it by the kind.
LATER_THAN_TODAY = "Дата оформлення не може бути пізніше за сьогодні"

# P-154 B2, act 3 with nothing before the current run.
NOTHING_TO_UNDO = (
    "Скасовувати нічого: це перше оформлення в історії. Щоб прибрати його, оберіть «не вказано»."
)


@dataclass(frozen=True)
class _Runs:
    """The words of P-154 B2 for one person, read under the row lock.

    `start` is the index of the current run's first row; `since` is **S** (the
    card's «Діє з», else the run's first row; None when it is before the
    records or nothing dates it); `previous` is the previous run (**prevK**,
    **P**); `latest` is **L** (today, or a waiting hire's first day).
    """

    rows: list[employment_history.Entry]
    start: int
    since: date | None
    previous: employment_history.Entry | None
    latest: date

    @property
    def run_first(self) -> date | None:
        return self.rows[self.start].valid_from if self.start < len(self.rows) else None


async def _runs(db: AsyncSession, worker: Worker) -> _Runs:
    rows = await employment_history.history(db, worker.id)
    kind = worker.employment_kind
    start = employment_history.run_start(rows, kind)
    card_since = worker.employment_kind_since if kind is not None else None
    since = card_since or (rows[start].valid_from if start < len(rows) else None)
    today = today_kyiv()
    # A hire who waits in the archive is filed from the first day (registration's rule).
    first_day = worker.starts_on if worker.starts_on and worker.starts_on > today else None
    return _Runs(
        rows=rows,
        start=start,
        since=employment_history.shown_since(since),
        previous=employment_history.previous_run(rows, kind),
        latest=first_day or today,
    )


async def _on_trainee_post(db: AsyncSession, worker: Worker) -> bool:
    """Whether the person's post, as this save leaves it, is a trainee post."""
    if not worker.specialization:
        return False
    return bool(
        (
            await db.execute(
                select(Specialization.is_trainee).where(
                    Specialization.code == worker.specialization
                )
            )
        ).scalar_one_or_none()
    )


async def _cancel_last_change(
    db: AsyncSession, worker: Worker, runs: _Runs, current_user: Worker
) -> str:
    """Act 3 of P-154 B2: every row of the current run takes the previous kind.

    Returns the journal sentence; the caller writes it. 409 when there is no
    previous run to return to. «Ж-11b»: every day of the run changes kind, so
    below full authority a run that started before the floor is refused
    before the re-file, with the sentence that names when it started.
    """
    previous = runs.previous
    first = runs.run_first
    if previous is None or first is None:
        raise HTTPException(status_code=409, detail=NOTHING_TO_UNDO)
    cancelled_since = runs.since or first
    assert_employment_backdate(
        current_user, min(first, cancelled_since), run_started=cancelled_since
    )
    back_since = employment_history.shown_since(previous.valid_from)
    sentence = (
        f"оформлення: скасовано зміну на '{_kind_label(worker.employment_kind)}' "
        f"з {cancelled_since:%d.%m.%Y} - знову '{_kind_label(previous.kind)}'"
        + (f" з {back_since:%d.%m.%Y}" if back_since else "")
    )
    await employment_history.refile(db, worker, previous.kind, current_user, first=first)
    worker.employment_kind = previous.kind
    worker.employment_kind_since = back_since if previous.kind else None
    return sentence


async def _employment_change(
    db: AsyncSession, worker: Worker, data, current_user: Worker, office_changes: list[str]
) -> None:
    """«Оформлення» and its «Діє з»: acts 1 and 2 of the card (P-154 B2).

    Act 1, a change to K from D: S ≤ D ≤ L (D = S means «the last change named
    the wrong kind»); the row (D, K) is upserted and every row dated after it
    takes K. When K is the previous run's kind and D = S the change IS a
    cancel and runs act 3, so the card's date comes out right.

    Act 2, «Діє з» of the current kind moved to D′, earlier or later: P < D′
    ≤ L. A later D′ hands the run's rows before it back to the previous kind
    (with no previous run they stay: every earlier day already resolves to
    K); an earlier D′ takes the previous run's repeats after it to K. The row
    (D′, K) is upserted either way.

    Rows are only upserted or re-filed (`employment_history`); the journal
    line names the old and the new value. A correction is never held back by
    a list somebody already downloaded (P-154 B4): the «Вивантаження» line
    and this journal line are the trail.

    Omitted keys are «не чіпати» (`model_fields_set`), as everywhere on the card.

    «Ж-11b» (P-239 D3): an act that would change something asks first whether
    the card is the actor's own (nobody changes their own «Оформлення») and
    whether a typed day is before the floor, both before the history is read;
    a change that reaches back into a run started before the floor is asked
    under the lock, before the first write (`employment_backdate_refusal`).
    """
    fields = data.model_fields_set
    kind_sent = "employment_kind" in fields
    since_sent = "employment_kind_since" in fields
    asked_since: date | None = getattr(data, "employment_kind_since", None) if since_sent else None
    today = today_kyiv()

    if kind_sent and data.employment_kind != worker.employment_kind:
        assert_not_own_employment(current_user, worker.id)
        # Every day from the typed one on takes the new kind (an untyped
        # change is dated today or the first day, never before the floor).
        assert_employment_backdate(current_user, asked_since)
        runs = await _runs(db, worker)
        new_kind = data.employment_kind
        valid_from = asked_since or runs.latest
        if valid_from > runs.latest:
            raise HTTPException(status_code=422, detail=LATER_THAN_TODAY)
        started = runs.since
        if started is not None and valid_from < started:
            if started > today:
                # Only a hire who waits in the archive is filed from a later day.
                raise HTTPException(
                    status_code=422,
                    detail=(
                        f"Перший робочий день - {started:%d.%m.%Y}: "
                        "оформлення не може змінитися раніше"
                    ),
                )
            raise HTTPException(
                status_code=422,
                detail=(
                    f"Нинішнє оформлення діє з {started:%d.%m.%Y} - зміна не може бути "
                    "раніше. Якщо помилкова сама ця дата, спершу виправте дату оформлення або "
                    "скасуйте останню зміну."
                ),
            )
        if (
            runs.previous is not None
            and new_kind == runs.previous.kind
            and started is not None
            and valid_from == started
        ):
            office_changes.append(await _cancel_last_change(db, worker, runs, current_user))
            return
        office_changes.append(
            f"оформлення: '{_kind_label(worker.employment_kind)}' на "
            f"'{_kind_label(new_kind)}' з {valid_from:%d.%m.%Y}"
        )
        worker.employment_kind = new_kind
        # A cleared kind clears the date with it: «не вказано з 12.09» is not a
        # sentence on the card; the dated row still says it from that day.
        worker.employment_kind_since = valid_from if new_kind else None
        await employment_history.record(db, worker, new_kind, valid_from, current_user)
        await employment_history.refile(db, worker, new_kind, current_user, first=valid_from)
        return

    kind = worker.employment_kind
    if asked_since is None or kind is None or asked_since == worker.employment_kind_since:
        return
    assert_not_own_employment(current_user, worker.id)
    assert_employment_backdate(current_user, asked_since)
    runs = await _runs(db, worker)
    if asked_since > runs.latest:
        raise HTTPException(status_code=422, detail=LATER_THAN_TODAY)
    previous = runs.previous
    previous_since = employment_history.shown_since(previous.valid_from) if previous else None
    if previous_since is not None and asked_since <= previous_since:
        raise _since_refusal(previous_since)
    before = (
        f"було з {worker.employment_kind_since:%d.%m.%Y}"
        if worker.employment_kind_since
        else "дати не було"
    )
    office_changes.append(
        f"оформлення '{_kind_label(kind)}': діє з {asked_since:%d.%m.%Y} ({before})"
    )
    first = runs.run_first
    if previous is not None and first is not None and first < asked_since:
        # A later day hands the run's days before it back to the previous
        # kind: from the run's first day, which may be before the floor even
        # when the typed day is not.
        started = runs.since or first
        assert_employment_backdate(current_user, min(first, started), run_started=started)
        await employment_history.refile(
            db, worker, previous.kind, current_user, first=first, until=asked_since
        )
    await employment_history.record(db, worker, kind, asked_since, current_user)
    await employment_history.refile(db, worker, kind, current_user, first=asked_since)
    worker.employment_kind_since = asked_since
    # «Ж-11c»: the stage of a trainee and the kind «Стажер» share one start,
    # so a moved date moves the stage with it while the person is still on a
    # trainee post and the stage is open (an ended one is a past fact).
    if (
        kind == "trainee"
        and worker.internship_ended_on is None
        and await _on_trainee_post(db, worker)
    ):
        worker.internship_started_on = asked_since


async def undo_employment_change(db: AsyncSession, worker_id: int, current_user: Worker) -> dict:
    """«Скасувати останню зміну» (P-154 B2, act 3): the card's block after it.

    The route holds REGISTER_WORKERS, the card's save gate; EXPORT_SALARY is
    asked here first, as the save asks it for these two fields, before the row
    or a single history row is read -- a refusal names neither the kind nor a
    date. Then the save's ladder (`assert_can_manage`) applies. The row is
    locked before the history is read, so a save and a cancel cannot interleave.
    """
    if Permission.EXPORT_SALARY not in permissions_for(current_user):
        raise ForbiddenError(EMPLOYMENT_KIND_REFUSAL)
    # «Ж-11b»: one's own «Оформлення» is another manager's, asked by the id
    # before the row is locked; the floor is asked in `_cancel_last_change`,
    # which needs the run.
    assert_not_own_employment(current_user, worker_id)
    res = await db.execute(
        select(Worker)
        .where(Worker.id == worker_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    worker = res.scalar_one_or_none()
    if worker is None or is_unknown_to(current_user, worker):
        raise HTTPException(status_code=404, detail="Співробітника не знайдено")
    assert_can_manage(current_user, worker)
    runs = await _runs(db, worker)
    sentence = await _cancel_last_change(db, worker, runs, current_user)
    details = f"Змінено профіль '{worker.full_name}': {sentence}"
    db.add(
        AdminActionLog(
            admin_name=current_user.full_name,
            action_type="Профіль",
            description=details,
            subject_worker_id=worker.id,
        )
    )
    worker_journal.record(
        db,
        worker_id=worker.id,
        actor_name=current_user.full_name,
        action_type="profile",
        details=details,
    )
    await db.commit()
    return {
        **await employment_history.card_block(db, worker),
        **employment_guard(current_user, worker.id),
    }


async def update_worker_profile(
    db: AsyncSession, worker_id: int, data, current_user: Worker
) -> dict | None:
    """Save the card. A post change resets the rights to the new post's base.

    The reset (`apply_post_rights`) replaced the old suggestion machinery
    («Посада „X“ за замовчуванням дає „Y“ — застосувати?») on the owner's
    decision of 29.08.2026: rights follow the post, and manual deviations do
    not survive a move. The panel warns BEFORE saving instead of asking
    after; a guard refusal in the reset aborts this whole save, which is what
    keeps MANAGE_POSTS + REGISTER_WORKERS from assembling into ASSIGN_ROLES.

    Returns the reset summary for the route's answer, or None when the post
    did not change or the move landed on the bundle already worn.
    """
    # The row is locked for the whole save: «Діє з» is judged against the dated
    # history, and two saves of one card that both read it before either
    # committed would each pass and file the person under the loser's kind
    # (review of «Ж-9», probe 5). The second save waits here and then reads the
    # card and the rows the first one left.
    res = await db.execute(
        select(Worker)
        .where(Worker.id == worker_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    worker = res.scalar_one_or_none()
    if worker is None or is_unknown_to(current_user, worker):
        raise HTTPException(status_code=404, detail="Співробітника не знайдено")

    # «Оформлення» is the office's column, read behind EXPORT_SALARY on every
    # screen; REGISTER_WORKERS alone (a foreman) does not see it on the card,
    # and must not write it either -- nor learn it from a refusal: the dating
    # rules below name the kind and its day, so the question is asked before
    # a single row of the history is read.
    sent_now = getattr(data, "model_fields_set", None) or set()
    if {"employment_kind", "employment_kind_since"} & set(sent_now) and (
        Permission.EXPORT_SALARY not in permissions_for(current_user)
    ):
        raise ForbiddenError(EMPLOYMENT_KIND_REFUSAL)

    # «БХ-1»: the office doors below read the post dictionary.
    await ensure_specs_fresh(db)

    # «Ж-13» (P-239): who gives which post. A post that is not plain, on
    # either side of the move, or a person whose bundle is not plain, is the
    # key's; `apply_post_rights` asks the same again for the bundle it lands.
    # Through the wide door (REGISTER_WORKERS) it is asked before every door
    # below, so the refusal is the rule's own sentence; through the narrow
    # trade door it is asked after that door, whose refusals name the post
    # and the section and are the more exact repair.
    post_moves = (worker.specialization or None) != (data.specialization or None)
    wide_door = Permission.REGISTER_WORKERS in permissions_for(current_user)

    async def ask_the_post_rule() -> None:
        await refresh_post_facts(db)
        moved_to = data.specialization or None
        assert_post_grant(
            current_user,
            worker,
            new_post=moved_to,
            new_role=await default_role_for_specialization(db, moved_to),
        )

    if post_moves and wide_door:
        await ask_the_post_rule()

    # «БХ-1» (13.11.2026): the posts of «Інше» are the office key's, onto a
    # person and off them -- the HR manager's REGISTER_WORKERS opens every
    # other post and not these, so she cannot make the accountant who pays her.
    # Asked before either door below, because the wide door would otherwise
    # walk her straight through; `apply_post_rights` cannot ask it, since a
    # move between two bundles with equal rights skips its guards silently.
    office_move = (worker.specialization or None) != (data.specialization or None) and (
        is_office_post(data.specialization) or is_office_post(worker.specialization)
    )
    holds_key = holds_office_key(current_user)
    # The key opens a card the ladder keeps shut for one act only: the post of
    # a person wearing an office post within its reach, changed alone. An
    # untyped stub (two suites pass their own) carries no field set and is
    # never «the post alone».
    sent_fields = getattr(data, "model_fields_set", None)
    office_post_only = (
        office_move
        and bool(data.specialization)
        and sent_fields is not None
        and not set(sent_fields) - TRADE_DOOR_FIELDS
    )
    assert_may_change_post(current_user, worker, post_only=office_post_only)
    if office_move and not holds_key:
        raise ForbiddenError(OFFICE_POST_REFUSAL)

    # «Р-15» (24.09.2026): which of the route's two doors this was. The wide
    # one is REGISTER_WORKERS and changes nothing below; the narrow one opens
    # the post field alone, for the caller's own people, onto the posts his own
    # section of the floor is worked under. A caller holding both walks through
    # the wide door -- he was given it, and taking it back here would make the
    # narrower right a demotion instead of an addition.
    #
    # «БХ-1» adds the third door, the office key: the post field alone, onto
    # an office post or between two of them, for anybody the ladder (or the
    # key's own reach, `admin_authority.office_reach`) lets the caller open.
    # Holding the key alone, a move off an office post onto any other post is
    # not his to make (it takes REGISTER_WORKERS as well), and neither is a
    # post change that touches no office post.
    caller_rights = permissions_for(current_user)
    if Permission.REGISTER_WORKERS not in caller_rights:
        sent = set(data.model_fields_set)
        if office_move:
            if sent - TRADE_DOOR_FIELDS or not data.specialization:
                raise ForbiddenError(TRADE_DOOR_ONLY_POST)
            # Off «Інше» is the wide door's too. Without this the key alone
            # was the register right's post half in two steps: a person below
            # the holder's rank onto an office post (the key), then off it onto
            # ANY post strictly below that rank -- a rank-5 key-only bundle
            # minted a group leader.
            if not is_office_post(data.specialization):
                raise ForbiddenError(OFFICE_DOOR_OFF_OFFICE)
        elif holds_key and Permission.ASSIGN_TRADE_POSTS not in caller_rights:
            raise ForbiddenError(
                TRADE_DOOR_ONLY_POST if sent - TRADE_DOOR_FIELDS else OFFICE_DOOR_ONLY_OFFICE
            )
        else:
            await assert_may_assign_trade_post(db, current_user, worker, data.specialization, sent)
        if post_moves:
            await ask_the_post_rule()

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

    # The state this payload ASKS for, computed before anything is written and
    # read again by the stealth block at the bottom, which no longer works any
    # of it out for itself. Judging the worker object after mutating it would
    # leave a rejected edit sitting dirty in the session, to fail at some later
    # flush -- far from here and unable to explain itself.
    #
    # Rating exclusion is deliberately not part of `is_stealthed`: it keeps a
    # name off one board, it does not hide a person from the plant.
    new_reason = (
        (data.stealth_reason or "").strip() if sent_reason else (worker.stealth_reason or "")
    )
    new_until = data.stealth_until if sent_until else worker.stealth_until
    is_stealthed = bool(
        requested_stealth.get("is_hidden", worker.is_hidden)
        or requested_stealth.get("is_hidden_from_status", worker.is_hidden_from_status)
    )
    # Whether any of that MOVES a switch, which is a different question from
    # whether the payload mentions one. A save composed by hand — and the
    # dossier itself before it learned to send only what changed — carries the
    # card's current visibility back with the field somebody did edit; a rule
    # read off «mentions» would then answer the stealth sentence to a foreman
    # whose real refusal is the rank ladder, and would hide that ladder behind
    # a switch he never touched. When the asked-for state is «not hidden», a
    # leftover reason or deadline still counts: the block below clears both,
    # and clearing is a change.
    stealth_moves = any(
        getattr(worker, field) != value for field, value in requested_stealth.items()
    )
    if requested_stealth or sent_until or sent_reason:
        if is_stealthed:
            stealth_moves = (
                stealth_moves
                or new_reason != (worker.stealth_reason or "")
                or new_until != worker.stealth_until
            )
        else:
            stealth_moves = stealth_moves or bool(worker.stealth_reason or worker.stealth_until)

    # The second authority question of this save, asked here beside the first
    # and before a single field is staged («Л-2d», fix 4). It used to be asked
    # at the stealth block far below — after a post change had already run
    # `apply_post_rights`, which writes its own journal rows, bumps the token
    # and ends the person's sessions. One payload carrying both a post change
    # and a stealth flag therefore half-happened: the rights reset landed, the
    # refusal came back, and the person was signed out of a save that «did not
    # go through». Nothing here is computed on the way down — the question is
    # about the payload and the caller — so nothing forced it to wait.
    #
    # The sentence is the one `/foreman/check-session` ships as
    # `guards.stealth.refusal`, word for word: the greyed switch and the
    # refusal behind it are one rule and must not drift into two wordings.
    # Rank ≥ 5 since «Х-2» (07.10.2026); the ladder above already keeps the
    # target strictly below the actor.
    if stealth_moves and not has_supervisor_authority(current_user):
        raise HTTPException(status_code=403, detail=STEALTH_REFUSAL)

    old_spec = worker.specialization
    new_spec = data.specialization if data.specialization else None
    # The save is composed into lists by AUDIENCE rather than into one sentence,
    # because the per-person journal at the bottom writes one row per audience
    # and a row's `action_type` has to describe the most sensitive thing inside
    # it. `changes` is the operational half — post, name, payroll number, the
    # day somebody starts — which a foreman may read; `office_changes` is the
    # office half (the employment columns and the contact details), which only
    # EXPORT_SALARY may; `stealth_changes` further down is director-only and
    # reaches the journal not at all. The plant-wide log joins all three and
    # loses nothing.
    changes: list[str] = []
    office_changes: list[str] = []

    rights_reset = None
    if old_spec != new_spec:
        # Only a CHANGE is checked against the dictionary: a rates-only edit
        # carries the current value back, and a worker holding a retired post
        # keeps it (D-5 — retirement never mutates holders). Clearing is free.
        if new_spec is not None:
            await assert_assignable_specialization(db, new_spec)
        # The reset runs BEFORE a single field of the card is written: its
        # guards are the authority check for the whole save, and a refusal
        # must abort with the row untouched — not lean on the session's
        # on-exception rollback to sweep up half-written edits. This is what
        # keeps MANAGE_POSTS + REGISTER_WORKERS from assembling into
        # ASSIGN_ROLES.
        rights_reset = await apply_post_rights(
            db,
            worker,
            new_spec=new_spec,
            old_spec_label=post_label(old_spec) if old_spec else "Без посади",
            new_spec_label=post_label(new_spec) if new_spec else "Без посади",
            actor=current_user,
            # «К-N6»: getattr, and it stays one. `data` is untyped here because
            # two suites hand this their own `SpecUpdate` stub — not the
            # router's model — and neither carries the field
            # (tests/test_archived_access.py, tests/test_worker_archive.py).
            # Absent is the wipe, the same answer every older client gives.
            keep_overrides=bool(getattr(data, "keep_overrides", False)),
            office_post_only=office_post_only,
        )
        changes.append(f"посаду з '{old_spec or 'Без посади'}' на '{new_spec or 'Без посади'}'")
        # «Ч-1»: the switch follows the NEW post's default, as the rights just
        # did. A value this same payload sends is applied further down and
        # wins — the hand on the card is the later, more specific word.
        self_mark_note = follow_post_default(worker, new_spec)
        if self_mark_note:
            changes.append(self_mark_note)
    worker.specialization = new_spec
    if old_spec != new_spec:
        # Moving onto or off the trainee post stamps the internship dates and
        # closes any open question on the tablets — the dossier assigning a
        # real post IS the force-complete (B3). Same transaction, same journal
        # line: one decision, one record.
        internship_note = await note_post_change(
            db, worker, old_spec=old_spec, new_spec=new_spec, actor=current_user
        )
        if internship_note:
            changes.append(internship_note)

    # The name, on the same authority as the number below and for the same
    # reason: HR enters everybody, and «Іван» with no surname prints on every
    # timesheet exactly as it stands. Omitted is «не чіпати»; sent, it goes
    # through the one normaliser registration uses, so the two paths cannot
    # disagree about what a name is.
    #
    # «ДЛ-1a» (P-159 D4): the rename is asked the same question registration
    # is. It used not to be — renaming an existing person was taken for a
    # correction — and completing a short name into a full one is exactly how
    # a second card meets the first. Asked only when the folded name moves
    # (`name_key`): a case or apostrophe fix says nothing new about who this is.
    renamed_past: list[similar_people.SimilarPerson] = []
    if data.full_name is not None:
        new_name = normalized_full_name(data.full_name)
        if new_name != worker.full_name:
            if name_key(new_name) != name_key(worker.full_name):
                await similar_people.lock_name(db, new_name)
                similar = await similar_people.find_similar(
                    db, new_name, viewer=current_user, exclude_id=worker.id
                )
                if similar and not getattr(data, "allow_duplicate_name", False):
                    raise similar_people.similar_refusal(similar)
                renamed_past = similar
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
        # Frozen once somebody has actually left («К-N16b»). A reason on the
        # card is what tells the two archived states apart from the third: a
        # hire entered for a future Monday also waits with `archived_at` set,
        # carries no reason, and is exactly who this field is for.
        if worker.archived_at is not None and worker.archive_reason is not None:
            raise ConflictError(_START_DATE_FROZEN)
        new_start = data.starts_on
        if new_start is not None and new_start <= today_kyiv():
            new_start = None
        if new_start != worker.starts_on:
            old = worker.starts_on.strftime("%d.%m.%Y") if worker.starts_on else "вже працює"
            now = new_start.strftime("%d.%m.%Y") if new_start else "вже працює"
            changes.append(f"дата виходу: '{old}' на '{now}'")
            worker.starts_on = new_start

    # The two office columns, and the start of the office half of the save:
    # everything from here to the end of the contacts loop is composed into
    # `office_changes`. Same model_fields_set contract as the contacts below:
    # omitted is «не чіпати», null is «не вказано» — a state HR reaches on
    # purpose when a card turns out to have been filled in wrongly, and one a
    # posts-only save must not reach by accident.
    # «Ж-9b»: the change carries the day it counts from («Діє з»), and that day
    # alone may be corrected; both land in `worker_employment_kinds` beside
    # the column and the journal line (`_employment_change`).
    await _employment_change(db, worker, data, current_user, office_changes)

    if "employed_since" in data.model_fields_set:
        new_since = data.employed_since
        # Tomorrow is not a first working day that has happened. `starts_on` is
        # the field for a person who has not started, and letting this one hold
        # a future date would put «стаж: -3 дні» on a card.
        if new_since is not None and new_since > today_kyiv():
            raise HTTPException(
                status_code=422,
                detail="«Працює з» не може бути в майбутньому - для майбутнього є дата виходу",
            )
        if new_since != worker.employed_since:
            old_since = (
                worker.employed_since.strftime("%d.%m.%Y") if worker.employed_since else "невідомо"
            )
            now_since = new_since.strftime("%d.%m.%Y") if new_since else "невідомо"
            office_changes.append(f"працює з: '{old_since}' на '{now_since}'")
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
        office_changes.append(f"{label}: '{getattr(worker, field) or '-'}' на '{value or '-'}'")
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

    # The third audience list, declared out here because the block that fills it
    # is conditional and the plant-wide log below is not. Nothing in it ever
    # reaches the per-person journal — see the note at the journal write.
    stealth_changes: list[str] = []

    # The authority for this block, and every value it works on, were settled at
    # the top of the function beside `assert_can_manage` — see the note there.
    if requested_stealth or sent_until or sent_reason:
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

    # The plant-wide log is the whole save in one sentence — every audience,
    # nothing withheld: `AdminActionLog` is MANAGE_SYSTEM since audit L-1. The
    # three lists are joined only here, which is what lets the journal below
    # take the save apart again by audience rather than by matching on text.
    logged = changes + office_changes + stealth_changes
    if logged:
        db.add(
            AdminActionLog(
                admin_name=current_user.full_name,
                action_type="Профіль",
                description=f"Змінено профіль '{worker.full_name}': " + ", ".join(logged),
                subject_worker_id=worker.id,
            )
        )

    # Up to two journal rows for one save, split by AUDIENCE. This tab is read
    # behind VIEW_ALL_LOGS, which foremen hold, and the read filter decides by
    # `action_type` — so a row's code has to describe the most sensitive thing
    # in its details (`worker_journal.SENSITIVE_ACTION_TYPES`). One line for the
    # whole save could not: a card whose post AND telephone number moved in the
    # same PATCH — which is what «Картка працівника» sends, always with
    # `specialization` and the changed fields beside it — was typed «post», the
    # code a foreman is allowed to read, and the number rode out inside it.
    #
    # So the office half goes to its own «profile» row, which the read filter
    # drops — the same protection the stealth half gets by never being written
    # here at all (audit 26.08.2026, H-3). A save that touched only one audience
    # still writes exactly one row, and a stealth-only save still writes none.
    #
    # Still one row per audience rather than one per field: a card edited in six
    # places is one decision, and the post is what a reader scans the tab for
    # first, so it takes the code whenever it is part of this save.
    if changes:
        worker_journal.record(
            db,
            worker_id=worker.id,
            actor_name=current_user.full_name,
            action_type="post" if old_spec != new_spec else "other",
            details=f"Змінено профіль '{worker.full_name}': " + ", ".join(changes),
        )
    if office_changes:
        worker_journal.record(
            db,
            worker_id=worker.id,
            actor_name=current_user.full_name,
            action_type="profile",
            details=f"Змінено профіль '{worker.full_name}': " + ", ".join(office_changes),
        )
    # «ДЛ-1a» D5: a rename past the warning leaves its trace on the card.
    await similar_people.record_distinct_pair(
        db, worker_id=worker.id, others=renamed_past, actor=current_user, act="rename"
    )
    await db.commit()
    forget_hidden()  # hidden, shown or renamed: the next answer reads the list again
    return rights_reset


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
        # «ДЛ-1b» (P-159 D8): a removed card's number is never issued again —
        # a door that still hears it answers with the card it was merged into.
        removal = await removed_numbers.removal_of(db, code)
        if removal is None:
            return None
        if removal.kind == "merged":
            return (
                f"Табельний номер {code} належав картці-дублю, яку об'єднано з іншою. "
                "Номер більше не видається."
            )
        return (
            f"Табельний номер {code} належав порожній картці, яку видалено. "
            "Номер більше не видається."
        )
    if holder.archived_at is not None:
        when = to_kyiv(holder.archived_at)
        stamp = when.strftime("%d.%m.%Y") if when else ""
        if holder.archive_reason == INTERNSHIP_FAILED:
            # The word «архів» is never written about this person («К-N16b»),
            # and the sentence still has to answer the only question being
            # asked: who holds the number, and why it is not free.
            return (
                f"Табельний номер {code} закріплений за: {holder.full_name} - "
                f"людина не пройшла стажування ({stamp}). Номер не звільняється."
            )
        return (
            f"Табельний номер {code} закріплений за: {holder.full_name} - "
            f"працівника переведено в архів {stamp}. Номер не звільняється."
        )
    return f"Табельний номер {code} вже зайнятий: {holder.full_name}"
