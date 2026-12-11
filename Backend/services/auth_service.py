import hashlib
import html
import logging
import re
import secrets
from datetime import timedelta
from typing import Literal, NamedTuple

from fastapi import BackgroundTasks, HTTPException
from sqlalchemy import or_, text
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select

from core import door_budget
from core.passwords import password_too_short, store_password
from core.permissions import Permission
from core.redis_client import redis_client, redis_get_str
from core.role_registry import is_external_role, password_2fa_roles, role_label
from core.security import payroll_number
from core.timeutils import as_aware, now_kyiv
from database.models import AdminActionLog, Worker
from services import telegram_binding, telegram_service, worker_journal
from services.removed_numbers import removed_numbers
from services.role_service import workers_with_permission
from services.ws_manager import manager

# A child of "prometheya": a bare name propagates to the handler-less root
# and every INFO line silently vanishes from app.log.
logger = logging.getLogger("prometheya.auth_service")

# Postgres advisory lock key. The value is arbitrary; what matters is that it is
# the same in every process: the backend runs several workers, so a Python-level
# lock would achieve nothing.
_WORKER_CODE_LOCK_KEY = 0x70726F6D  # "prom"

# The partner's hour to set a first password from anywhere («Х-4»). Stamped when
# the director acts, not when the person reaches a computer — which is the honest
# reading of «an hour», and also the thing to watch: if
# «Відкрив вікно першого пароля» starts outnumbering «Змінено роль» in the
# journal, this constant is wrong and the people are not.
FIRST_PASSWORD_WINDOW = timedelta(minutes=60)
# «Х-4b» (09.10.2026): what «Відчинити планшет» gives a plant account with no
# password and no chat — the walk from the office to the entrance, not an
# afternoon. The stamp shares the partner's column and opens one QR login alone
# (`keeper_window_open`): the plant network, a live code, the screen's socket,
# one scan. Lives here, not in `admin_roles`, because `keeper_window_open`
# bounds the stamp by it and `admin_roles` imports this module.
TABLET_DOOR_WINDOW = timedelta(minutes=15)

# What a `lnk_` ticket holds when it was minted in the cabinet («СК-32»).
_CABINET_TICKET_MARK = "cabinet:"

# The keeper's one-time code on the partner's window («СК-32», F4).
FIRST_WINDOW_CODE_PREFIX = "first_pw_code:"
FIRST_WINDOW_CODE_FAILS_PREFIX = "first_pw_code_fails:"
FIRST_WINDOW_CODE_MAX_FAILS = 5
# One sentence for a missing, a mistyped and a dead code: which of them it was
# is worth something to a stranger holding the phone number and nothing to the
# person, who does the same thing about all three.
FIRST_WINDOW_CODE_REFUSAL = (
    "Потрібен правильний одноразовий код. Його читає керівник, коли відкриває вам вікно "
    "для пароля. Перевірте цифри або попросіть відкрити вікно ще раз."
)


# One door instead of three.
#
# The plant used to ask the person to know which of them they were: a QR code
# for a worker, a separate «Вхід для керівництва» button for management, and a
# plaque telling anybody else to go and find a foreman. The owner, 21.08.2026:
# one field, and the system works out the rest.
#
# What it must NOT work out loud. A payroll number is 001, 002, 003 — walk it
# and you have a directory of the plant, which is why `process_auth_request`
# and the bot answer «no such number» and «not a management account» with one
# sentence. Phone numbers do not run in sequence, so telling a manager's phone
# from a stranger's is not the same gift; a worker's is, because the answer
# would confirm the person exists and hand over their payroll number. So
# `worker` and `unknown` leave here as one outcome with identical fields.
#
# `promoted_at_screen` never leaves the route under that name: it is the plant
# account on a password post with no password yet, holding a live QR code from
# a screen in the hall («Х-4», 08.10.2026), for whom the door is open («Х-4b»,
# 09.10.2026) — a bound Telegram chat, whose button then confirms the new
# password, or a keeper's fifteen minutes. The route answers it as `promoted`
# with no ticket, and the login screen sends the person through the worker
# door. Without either key the same person is a `worker` here, with a code or
# not: the security review of 08.10 showed that a QR alone proves only that
# somebody on the plant network knows the number — enough, for an account with
# no chat, to set the password and bind their own Telegram.
IdentifyOutcome = Literal["management", "promoted", "promoted_at_screen", "worker", "unknown"]

# The number the door needs, held server-side and handed out as an opaque
# string. The login screen learns a phone number belongs to a manager; it must
# not learn which manager, and a payroll number in the browser is exactly that.
LOGIN_TICKET_PREFIX = "login:ticket:"
# The same idea for the bot: a deep link carries this instead of «/start 007».
TG_LINK_PREFIX = "tg:link:"
TICKET_TTL_SECONDS = 600

# «Х-4»: the worker door's refusal to a promoted plant worker who reached it
# without a code from a screen. It may say «вас підвищено» where /auth/identify
# may not: this route's 403 already tells a management number from a worker's.
# Since «Х-4b» it is said only to somebody for whom the door is open.
PROMOTED_NEEDS_A_SCREEN = (
    "Вас підвищено: придумайте пароль на телефоні, де ви вже увійшли, "
    "або відскануйте QR-код з екрана будь-якого столу в цеху"
)

# «Х-4b» (09.10.2026): the same door's refusal when the door is shut for the
# person — no bound chat to confirm a password typed there, and no keeper's
# fifteen minutes running. It names the two doors that remain: the phone
# already signed in, and a keeper who opens «вхід без пароля» with the person
# in front of them. After a reset every cookie is gone, so that sentence names
# the keeper alone.
PROMOTED_NEEDS_A_KEEPER = (
    "Вас підвищено: придумайте пароль на телефоні, де ви вже увійшли. "
    "Якщо того телефону немає під рукою - підійдіть до керівника зміни або "
    "директора: він відчинить вам вхід без пароля, і ви відскануєте QR-код з "
    "екрана столу."
)
RESET_NEEDS_A_KEEPER = (
    "Пароль скинуто: підійдіть до керівника зміни або директора - він відчинить "
    "вам вхід без пароля. Відскануйте QR-код з екрана столу й придумайте новий "
    "пароль."
)

# «СК-52» (P-187.2, D6/D7): the same two refusals for an account that sets its
# password away from the plant (`remote_first_password`: a partner, or a plant
# card holding «Вхід без QR-коду»). Its road is the keeper's window and code,
# so telling it to scan a table's code sends it to a door it does not have.
PROMOTED_BY_A_CODE = (
    "Вас підвищено: тепер ви входите за паролем. Придумайте його на сайті: керівник "
    "зміни або директор відкриє вам вікно для пароля і прочитає код."
)
RESET_BY_A_CODE = (
    "Пароль скинуто. Новий пароль ви придумаєте на сайті: керівник зміни або директор "
    "відкриє вам вікно для пароля і прочитає код."
)

# The person's own journal lines for a password («СК-52», P-187.2).
PERSON_SET_A_PASSWORD = "Людина задала пароль"  # noqa: S105 - a sentence
PERSON_CHANGED_THE_PASSWORD = "Людина змінила пароль"  # noqa: S105 - a sentence

# A code that is dead, or whose screen is not on its socket right now. One
# sentence for every door a QR code goes through; `table_login` imports it.
SCREEN_GONE = (
    "Екран столу не показує код? Увійдіть паролем для столу чи бейджем або покличте бригадира."
)
# «СК-55» E1 (P-187.6): the screen here is dark or deaf, so it draws no fresh
# code to scan; the sentence names the two ways in that need no screen. A code
# somebody else took first keeps «відскануйте новий код з екрана»
# (`table_login.CODE_USED`): that screen has already drawn the next one.

# «СК-55» E4: a number the worker's door cannot find, an archived person's
# included, word for word the same. The phone keeps it on screen until the
# number is changed (`useWorkerAuth`), where a six-second toast used to vanish.
NUMBER_NOT_FOUND = (
    "Сайт не знайшов цей номер. Перевірте цифри. Якщо все правильно - зверніться до "
    "бригадира або у відділ кадрів."
)


def remote_first_password(worker: Worker, bundle: str | None) -> bool:
    """Whether this account sets its first password away from the plant («СК-48», P-179 A1).

    The partner's road — the keeper's hour and six digits, `/auth/identify`'s
    `promoted` with a ticket, `/auth/set-first-password` — serves an external
    bundle, and since «СК-48» a plant account whose card holds
    «Вхід без QR-коду». The three places that decide it ask this one helper,
    so they cannot drift: the plant branch of `reopen_first_password_window`, the
    `promoted` arm of `identify_contact` and the bundle test of
    `set_first_password`. Asked at use, so a switch turned off inside an open
    hour shuts the road. Only the keeper's button opens it for a plant
    account: the four events that stamp a partner's hour stamp nothing here.
    The switch counts on a password post only. A move off one clears the column
    (`entry_without_qr.leave_password_post`), and so does a bundle that stops
    being one (`entry_without_qr.clear_for_bundle`, «СК-48a»); the bundle test
    here still refuses a column left on by any other write.
    """
    if is_external_role(bundle):
        return True
    return bool(worker.entry_without_qr) and bundle in password_2fa_roles()


def keeper_window_open(worker: Worker) -> bool:
    """Whether a keeper's fifteen minutes are running on this plant account («Х-4b»).

    `first_password_open_until` means two things by the bundle since «Х-4». On
    a partner's account it is the hour in which the first password may be set
    from anywhere. On a plant account nothing stamps it but the keeper's
    «вхід без пароля» (`reopen_first_password_window`), and what it opens is
    one QR login alone — the plant network, a live code, the screen's socket,
    one scan. No door reads the stamp on a plant account but this one.

    Since «СК-48» a plant account holding «Вхід без QR-коду» reads the stamp
    as the partner's hour (`remote_first_password`), which the keeper's code
    guards: the screen must not read that hour as fifteen minutes of a
    passwordless scan, or a live code and the number would set the password
    without the six digits for an hour.

    And a stamp further ahead than `TABLET_DOOR_WINDOW` is no keeper's fifteen
    minutes, whatever wrote it: the keeper's hour for a switched account read
    after a switch-off that raced it, or any other hour left on the column,
    never opens the passwordless scan (security review of «СК-48», item 1).
    """
    if remote_first_password(worker, worker.system_role):
        return False
    until = worker.first_password_open_until
    if until is None:
        return False
    now = now_kyiv()
    return now < as_aware(until) <= now + TABLET_DOOR_WINDOW


def screen_opens_for(worker: Worker) -> bool:
    """The two keys of the QR door for a plant account with no password.

    A bound chat: the password typed after the scan ends every session and the
    bot asks that chat to confirm, so a stranger who knew the number gets a
    password the owner refuses with one press. Or a keeper's stamp: somebody of
    rank 5 or above has just opened «вхід без пароля» for this one person.
    """
    return bool(worker.tg_chat_id) or keeper_window_open(worker)


def promoted_refusal(worker: Worker) -> str:
    """What the worker door tells a plant account with no password whose door is shut.

    Chosen by the road, not by the bundle («СК-52»): an account that sets its
    password by the keeper's code is told about the code, a hall account about
    the table's screen.
    """
    if remote_first_password(worker, worker.system_role):
        return RESET_BY_A_CODE if worker.password_reset_required else PROMOTED_BY_A_CODE
    return RESET_NEEDS_A_KEEPER if worker.password_reset_required else PROMOTED_NEEDS_A_KEEPER


def normalise_contact(contact: str) -> str:
    """What the person typed, in the shape the column holds.

    A phone keyboard adds spaces, brackets and dashes, and half the plant
    writes 067… where the database holds +38067…. Both doors run it, so a
    contact that identifies as a worker is the same contact /auth/login then
    finds — otherwise the unified screen would send somebody to a 404 it had
    just told them was an account.
    """
    trimmed = contact.strip()
    if "@" in trimmed:
        return trimmed
    digits = re.sub(r"[^\d+]", "", trimmed)
    if digits.startswith("+"):
        return digits
    if digits.startswith("380"):
        return f"+{digits}"
    if digits.startswith("0") and len(digits) == 10:
        return f"+38{digits}"
    return trimmed


def contact_variants(contact: str) -> list[str]:
    """Every shape the column may hold for the one thing a person typed.

    Normalising the input is only half the job, because the column is not
    normalised either: registration has written down whatever the foreman
    typed since the plant opened, so `0502248506`, `+380502248506` and
    `380502248506` are all real rows. Matching a single shape would lose the
    others, and the worker whose row is the local form would meet a 404 on the
    screen that had just told them they were an account.
    """
    trimmed = contact.strip()
    if "@" in trimmed:
        return [trimmed]
    normalised = normalise_contact(trimmed)
    shapes = [trimmed, normalised]
    if normalised.startswith("+38") and len(normalised) == 13:
        shapes.append(normalised[1:])  # 380XXXXXXXXX
        shapes.append(normalised[3:])  # 0XXXXXXXXX
    return list(dict.fromkeys(shape for shape in shapes if shape))


async def _find_by_contact(contact: str, db: AsyncSession) -> Worker | None:
    shapes = contact_variants(contact)
    res = await db.execute(
        select(Worker)
        .where(or_(Worker.phone.in_(shapes), Worker.email.in_(shapes)))
        .order_by(Worker.id)
    )
    # Not `scalar_one_or_none`: the same person can hold two rows written in
    # two shapes, and a login screen that answers 500 to that is worse than one
    # that picks the older row.
    return res.scalars().first()


async def identify_contact(
    contact: str, db: AsyncSession, *, at_screen: bool = False
) -> tuple[IdentifyOutcome, Worker | None]:
    """Which of the four doors this phone number or email opens.

    `promoted` is the one the plant kept tripping over: somebody was moved into
    a role that signs in with a password, on a day when nobody told them, and
    every screen they knew answered «спробуйте ще раз». It is a distinct
    outcome so the answer can be «вас підвищено», which is a thing a person can
    act on.

    Since 08.10.2026 («Х-4») the hour is a partner's alone. A plant worker
    promoted without a password is told so only with a code from a screen in
    the hall — `at_screen`, a live QR code, which the caller verifies — and
    anywhere else answers as a worker, field for field: the number alone is no
    longer a way in to an account that has no password. Since 09.10.2026
    («Х-4b») the screen's code tells it only to an account for whom the door is
    open — a bound chat or a keeper's fifteen minutes (`screen_opens_for`); to
    anybody else it answers as a worker too.
    """
    worker = await _find_by_contact(contact, db)
    if worker is None:
        return "unknown", None
    # Archived is `unknown` here for the same reason `worker` is: this outcome
    # decides whether the screen offers the Telegram bot link, and that link
    # binds a chat to an account and greets it by name and payroll number.
    # Somebody who has left the plant must not be reachable through it, and the
    # answer must not differ from a stranger's — see the note on IdentifyOutcome.
    if worker.archived_at is not None:
        return "unknown", None
    if worker.system_role not in password_2fa_roles():
        return "worker", worker
    if not worker.password_hash and not worker.pin_code:
        # An hour, and outside it this account is answered exactly as a stranger
        # is. Not «зачинено», which would be a third sentence and a gift: it
        # would tell whoever is holding a phone number both that the number
        # belongs to management AND that the account is standing open with no
        # password on it. That is precisely the directory question the outcome
        # above folds away. Somebody inside the hour gets the news; everybody
        # else gets a plain worker's answer, field for field — which is also
        # what keeps the byte-identity test honest.
        # The partner's hour, and since «СК-48» a switched plant account's —
        # stamped for it by the keeper's button alone (P-179 A1).
        if remote_first_password(worker, worker.system_role):
            until = worker.first_password_open_until
            if until is not None and as_aware(until) > now_kyiv():
                return "promoted", worker
        if not is_external_role(worker.system_role) and at_screen and screen_opens_for(worker):
            return "promoted_at_screen", worker
        return "worker", worker
    return "management", worker


async def issue_login_ticket(worker: Worker) -> str:
    """A ten-minute stand-in for a payroll number, for /foreman/request-auth.

    Deliberately NOT single-use. A password typed wrong is the ordinary case,
    and burning the ticket on the first attempt would send the person back to
    re-enter their phone number for every typo. Nothing is protected by that:
    the ticket alone opens no door — the password and the Telegram confirmation
    behind it are untouched, and `auth_request` is rate limited either way.
    """
    ticket = secrets.token_urlsafe(24)
    await redis_client.setex(
        f"{LOGIN_TICKET_PREFIX}{ticket}", TICKET_TTL_SECONDS, payroll_number(worker)
    )
    return ticket


# The password step behind a ticket that has expired or never existed
# («СК-51»): the page is older than its ticket, and only the phone step mints a
# new one. Said before any number is read, so it costs no budget.
PAGE_OUTLIVED_ITS_TICKET = "Сторінка застаріла — введіть номер телефону ще раз."


async def resolve_login_ticket(ticket: str) -> str | None:
    value = await redis_client.get(f"{LOGIN_TICKET_PREFIX}{ticket}")
    if value is None:
        return None
    return value.decode() if isinstance(value, bytes) else str(value)


async def spend_login_ticket(ticket: str) -> str | None:
    """The same read, except the ticket does not survive it.

    Only `set_first_password` uses this, and `/foreman/request-auth`
    deliberately does not — see `issue_login_ticket`. The difference is whether
    a refusal is an ordinary thing to meet. At the foreman's door it is: a
    password typed wrong is the common case, and burning the ticket would cost
    the person their phone number over a typo. Here it is not — every refusal
    this route can answer is terminal — and the ticket is the only secret
    standing between a phone number and a credential, so it is spent on the
    first use whether that use succeeded or not.
    """
    key = f"{LOGIN_TICKET_PREFIX}{ticket}"
    value = await redis_client.get(key)
    if value is None:
        return None
    await redis_client.delete(key)
    return value.decode() if isinstance(value, bytes) else str(value)


async def set_first_password(
    ticket: str,
    password: str,
    db: AsyncSession,
    background_tasks: BackgroundTasks | None = None,
    *,
    one_time_code: str = "",
) -> Worker:
    """The person themselves chooses the first password of their management life.

    The plant used to do this the other way round: the director pressed
    «Видати тимчасовий пароль», read six digits off the screen, and got them to
    the person somehow. The owner threw it out on 28.08.2026 — you changed
    somebody's rights, so their own screen should meet them with the news and
    ask them to invent a password. He is right, and not only about the errand:
    a password that travels by voice across a shop floor is known to two people
    from the moment it exists, which is why it needed a forced change on first
    use, which is a second screen to get wrong.

    What guards this route, since a password set here signs nobody in on its
    own:

    - the ticket, which is minted only for a contact `/auth/identify` matched
      to a real management account, lives ten minutes, never leaves Redis, and
      is spent here rather than merely read — `spend_login_ticket` says why
      this route differs from `/foreman/request-auth` on that;
    - the keeper's one-time code («СК-32», `issue_first_password_code`), minted
      when a keeper opens the window and read out by them, so a phone number
      alone sets nothing. The one refusal that leaves the ticket standing: a
      mistyped code is the ordinary case, and the code has its own budget;
    - the hour. `first_password_open_until` is stamped by the four events that
      leave an account passwordless, and outside it this route refuses. Until
      04.09.2026 there was no clock at all: the state below was the whole test,
      and it is as true six months after a promotion as it is on the morning of
      one, so anybody who knew the phone number of an account that had never
      been used could set its password whenever they liked;
    - the state, which is exact: the account holds no password of any kind. An
      account WITH one is refused here and goes to «Змінити пароль», which asks
      for the old one;
    - Telegram, which is untouched. No cookie leaves this function; the person
      then signs in the ordinary way, and `get_current_user` refuses anybody
      whose chat is not bound. So a first password alone opens nothing;
    - the journal and a message to everyone holding MANAGE_SYSTEM, because this
      is the one credential in the system nobody in management authorised.

    The chat goes too («СК-32», F4): whatever was bound before this password
    was bound under another credential and is no second factor for this one. The
    person binds again by signing in with the new password: the door answers
    with a bind ticket («СК-53»). The old chat is remembered and asked first
    for seven days (`telegram_binding.remember_previous_chat`).
    """
    # Before the ticket is spent: a password one character short must cost
    # the person a retype, not a second trip through «Увійти».
    if too_short := password_too_short(password):
        raise HTTPException(status_code=400, detail=too_short)

    code = await resolve_login_ticket(ticket)
    if not code:
        raise HTTPException(
            status_code=403, detail="Термін дії посилання минув — введіть номер ще раз"
        )

    res = await db.execute(select(Worker).where(Worker.unique_code == code))
    worker = res.scalar_one_or_none()
    # The three refusals share one sentence on purpose. The ticket already
    # names a row, so this is not the directory problem `identify_contact`
    # guards against — it is that «ви вже маєте пароль» and «вас звільнено»
    # are both answers this screen cannot act on, and a person who sees either
    # of them is being told to go and find a human anyway.
    if (
        worker is None
        or worker.archived_at is not None
        or worker.system_role not in password_2fa_roles()
        or worker.password_hash
        or worker.pin_code
    ):
        await spend_login_ticket(ticket)
        raise HTTPException(
            status_code=409,
            detail="Цей обліковий запис уже має пароль. Увійдіть із ним або зверніться до керівництва.",
        )

    # A plant account never sets its password here, whatever its stamp says
    # («Х-4b», the review of 09.10.2026). Since «Х-4b» the stamp on a plant row
    # is a keeper's fifteen minutes of the QR door, and only a QR login may read
    # it; `identify_contact` mints no ticket for such a row, but a ticket minted
    # while the account still had a password lives ten minutes and survives a
    # reset — with the keeper's stamp after it, that ticket set the password
    # from anywhere. Refused by the bundle, so no ticket can reach the row.
    # Since «СК-48» a plant account holding «Вхід без QR-коду» is admitted the
    # partner's way: its hour is stamped by the keeper's button alone, together
    # with the code below, so a ticket from before a reset still sets nothing
    # without six digits minted after it.
    if not remote_first_password(worker, worker.system_role):
        await spend_login_ticket(ticket)
        raise HTTPException(status_code=403, detail=promoted_refusal(worker))

    # Its own sentence, and NOT a fifth state folded into the block above — the
    # difference is the whole reason that block shares one.
    # «Ви вже маєте пароль» and «вас звільнено» are answers this screen cannot
    # act on, so telling them apart buys the person nothing. A shut window is
    # the opposite: somebody with «Права доступу» can open it again, and the
    # person reading this can go and ask for that in a minute.
    until = worker.first_password_open_until
    if until is None or as_aware(until) <= now_kyiv():
        await spend_login_ticket(ticket)
        raise HTTPException(
            status_code=403,
            detail="Час на встановлення пароля минув. Попросіть керівництво "
            "відкрити його знову — і одразу введіть свій номер телефону.",
        )

    # The ticket survives this one refusal and no other: a mistyped code costs a
    # retype, and five of them kill the code, not the person's trip so far.
    if not await spend_first_password_code(worker.id, one_time_code):
        raise HTTPException(status_code=403, detail=FIRST_WINDOW_CODE_REFUSAL)
    if not await spend_login_ticket(ticket):
        raise HTTPException(
            status_code=403, detail="Термін дії посилання минув — введіть номер ще раз"
        )

    # Bound under another credential, so no second factor for this one («СК-32»).
    previous_chat = worker.tg_chat_id
    worker.tg_chat_id = None
    worker.tg_bound_device_id = None

    # Belt and braces: the branch above already refused a row holding either,
    # and a credential set here must not leave a second one usable beside it;
    # `store_password` clears the legacy pin and stamps the date («СК-52»).
    store_password(worker, password)
    # The window closes behind them. It has done what it was opened for, and a
    # date left standing on a row that now holds a password would be the one
    # thing this column must never mean.
    worker.first_password_open_until = None
    worker.password_reset_required = False
    # The temporary-password gate has nothing to force out — this password was
    # never spoken aloud, and the person who chose it is the only one who knows
    # it. Clearing it is what stops the new door leading straight into the old
    # «придумайте новий пароль» screen.
    worker.must_change_password = False

    db.add(
        AdminActionLog(
            admin_name=worker.full_name,
            action_type="Паролі",
            description=f"Встановлено перший пароль: '{worker.full_name}' (№{worker.unique_code})",
        )
    )
    # The person's own journal, so the card's «Журнал» shows the chain («СК-52»).
    worker_journal.record(
        db,
        worker_id=worker.id,
        actor_name=worker.full_name,
        action_type="rights",
        details=PERSON_SET_A_PASSWORD,
    )
    await db.commit()
    await db.refresh(worker)
    # The chat it had keeps its say for seven days («СК-53», P-187.3): a bind
    # ticket opened from another chat asks it first, the way a promotion's does.
    if previous_chat:
        await telegram_binding.remember_previous_chat(worker.id, previous_chat)

    # The account is almost certainly locked: the way somebody arrives here is
    # having tried to sign in with a password they never had. A new password
    # behind a fifteen-minute wall is not a repair.
    try:
        await door_budget.clear_door_counters(worker.id, worker.unique_code)
    except Exception as e:
        logger.warning("[PASSWORDS] door counters of %s not lifted: %s", worker.unique_code, e)

    if background_tasks is not None:
        if previous_chat:
            background_tasks.add_task(
                telegram_service.send_message,
                previous_chat,
                "🔑 <b>Встановлено новий пароль</b>\n\n"
                "Цей Telegram відв'язано. Щоб підключити його знову, увійдіть на сайті "
                "з новим паролем - сайт дасть кнопку Telegram.\n\n"
                "Якщо це не ви - негайно повідомте керівництво.",
                context="TG PASSWORD",
            )
        await tell_the_keepers_of_a_password(
            db,
            worker,
            background_tasks,
            heading="Встановлено перший пароль",
            how="Людина сама придумала пароль під час входу.",
        )

    logger.info("[ПАРОЛІ] %s встановив собі перший пароль", worker.unique_code)
    return worker


async def tell_the_keepers_of_a_password(
    db: AsyncSession,
    worker: Worker,
    background_tasks: BackgroundTasks,
    *,
    heading: str,
    how: str,
) -> None:
    """Every MANAGE_SYSTEM holder hears of a password nobody in management authorised.

    Two acts end here: the first password of `set_first_password` and the one
    the promotion screen sets («Х-4»). Both are credentials the person chose
    alone, and the message is what lets somebody who could undo it notice one
    that was not theirs.
    """
    keepers = await workers_with_permission(db, Permission.MANAGE_SYSTEM)
    for keeper in keepers:
        if keeper.tg_chat_id and keeper.id != worker.id:
            background_tasks.add_task(
                telegram_service.send_message,
                keeper.tg_chat_id,
                f"🔑 <b>{heading}</b>\n\n"
                f"{html.escape(worker.full_name)} (№{html.escape(worker.unique_code or '—')}) "
                f"— {html.escape(role_label(worker.system_role))}\n\n"
                f"{how} Якщо це не вона — негайно скиньте пароль у картці.",
                context="TG PASSWORD",
            )


class TelegramLink(NamedTuple):
    """What a spent `lnk_` ticket says: whose it was, where it was minted, and on
    which phone («СК-35»)."""

    worker_id: int
    from_cabinet: bool
    device_id: int | None = None


async def issue_telegram_ticket(
    worker: Worker, *, from_cabinet: bool = False, device_id: int | None = None
) -> str:
    """The payload of a `t.me/…?start=lnk_…` link. Single-use, unlike the above.

    Two mints, and the bot treats them differently («СК-32»). `/auth/identify`
    mints one for a management contact, from nothing but a phone number: it
    saves typing a payroll number and binds nothing. `POST
    /auth/profile/telegram-link` mints one for a signed-in worker on a device
    proved today (`from_cabinet=True`), and only that one binds a plain worker's
    chat on the spot. A ticket from before the split carries a bare id and reads
    as the first kind.

    A cabinet ticket also carries the phone that minted it («СК-35»), and the chat
    remembers that phone. The bot binds nothing from a cabinet ticket without one.
    """
    ticket = secrets.token_urlsafe(24)
    value = str(worker.id)
    if from_cabinet:
        value = f"{_CABINET_TICKET_MARK}{worker.id}"
        if device_id is not None:
            value = f"{value}:{device_id}"
    await redis_client.setex(f"{TG_LINK_PREFIX}{ticket}", TICKET_TTL_SECONDS, value)
    return ticket


async def resolve_telegram_ticket(ticket: str) -> TelegramLink | None:
    """Spend the ticket and return what it says. A miss is not an error.

    The bot falls back to asking for a payroll number, which is also what an
    expired link does.
    """
    key = f"{TG_LINK_PREFIX}{ticket}"
    value = await redis_client.get(key)
    if value is None:
        return None
    await redis_client.delete(key)
    raw = value.decode() if isinstance(value, bytes) else str(value)
    from_cabinet = raw.startswith(_CABINET_TICKET_MARK)
    worker_id, _, device_id = raw.removeprefix(_CABINET_TICKET_MARK).partition(":")
    if not worker_id.isdigit():
        return None
    return TelegramLink(
        int(worker_id), from_cabinet, int(device_id) if device_id.isdigit() else None
    )


async def issue_first_password_code(worker_id: int) -> str:
    """The partner's one-time code: six digits, read out by the keeper («СК-32», F4).

    A phone number alone must not set a first password: until 02.11.2026 it did,
    and the chat bound right after it became the second factor. Minted when a
    keeper opens the window and shown to them once, so a person stands behind
    the password. Only the digest stays in Redis, for the window's length.
    Re-minting replaces the code and its failure count.
    """
    code = f"{secrets.randbelow(1_000_000):06d}"
    ttl = int(FIRST_PASSWORD_WINDOW.total_seconds())
    await redis_client.setex(
        f"{FIRST_WINDOW_CODE_PREFIX}{worker_id}", ttl, _first_password_digest(worker_id, code)
    )
    await redis_client.delete(f"{FIRST_WINDOW_CODE_FAILS_PREFIX}{worker_id}")
    return code


def _first_password_digest(worker_id: int, code: str) -> str:
    return hashlib.sha256(f"{worker_id}:{code}".encode()).hexdigest()


async def spend_first_password_code(worker_id: int, given: str) -> bool:
    """Whether `given` is the live code; a right one is spent, five wrong ones kill it."""
    key = f"{FIRST_WINDOW_CODE_PREFIX}{worker_id}"
    fails_key = f"{FIRST_WINDOW_CODE_FAILS_PREFIX}{worker_id}"
    stored = await redis_get_str(key)
    if stored is None:
        return False
    digest = _first_password_digest(worker_id, "".join(given.split()))
    if secrets.compare_digest(stored, digest):
        # GETDEL decides a race between two tabs: one password, one code.
        spent = await redis_client.getdel(key)
        await redis_client.delete(fails_key)
        return bool(spent)
    fails = await redis_client.incr(fails_key)
    if fails == 1:
        await redis_client.expire(fails_key, int(FIRST_PASSWORD_WINDOW.total_seconds()))
    if fails >= FIRST_WINDOW_CODE_MAX_FAILS:
        # The count stays for its hour: it is how the card tells «five wrong
        # tries killed the code» from a code that ran out («СК-52»). A spent or
        # re-minted code clears it; a dead one is refused above, uncounted.
        await redis_client.delete(key)
    return False


# 🔥 Asynchronous code generation (moved here for isolation and speed)
async def get_next_worker_code_async(db: AsyncSession) -> str:
    # Finding a free number and inserting the row have to be indivisible.
    # Without this, two simultaneous registrations read the same table state, got the
    # same code, and the second died on the unique index -- the person saw a
    # "database error" for no visible reason.
    # The lock is held to the end of the transaction and released on commit/rollback.
    await db.execute(
        text("SELECT pg_advisory_xact_lock(:key)"),
        {"key": _WORKER_CODE_LOCK_KEY},
    )

    stmt = select(Worker.unique_code)
    result = await db.execute(stmt)
    # «ДЛ-1b» (P-159 D8): a merged or removed card's number counts as taken
    # for ever — the tombstone holds it once the card row is gone.
    taken = {str(c) for c in result.scalars().all() if c} | await removed_numbers(db)
    existing_codes = {int(c) for c in taken if c.isdigit()}

    next_code = 1
    while next_code in existing_codes:
        next_code += 1
    return f"{next_code:03d}"


# get_today_prints lived here: the day's label counts per role, which the
# `auth_success` frame carried so the wall kiosk could pre-fill its counter.
# The kiosk and its socket print went with «СК-9b»; nothing else read them.


# process_registration lived here: the phone-side «Новий співробітник» form,
# with a smart merge onto a foreman's contactless draft row. Both are gone.
#
# The form was the one caller that spent a QR code without signing anyone in,
# and it was the half of the QR screen that broke: a phone with a live cookie
# unlocked the wall tablet through /auth/check on arrival, burning the code, and the
# registration button next to it then answered «QR-код недійсний». Registration
# now happens where the payroll number is assigned — admin_service
# .create_worker_manually, behind REGISTER_WORKERS.
#
# The merge went with it. A person a foreman entered without a phone number has
# no way to be recognised at the QR door, so give them one: fill the number in
# from «Штат» (RosterPanel edits it). That is one field for the foreman instead
# of a name-matching heuristic that could be aimed at somebody else's account.


async def process_login(
    contact_info: str, db: AsyncSession, session_id: str | None = None, *, spend: bool = True
) -> Worker:
    """The worker a QR login names, with the code spent at a live screen.

    `spend=False` («СК-23»): a table's code. The caller spends it itself,
    after the seat -- the code must stay this device's until the table is
    taken, so that «Пересісти сюди» can re-send it within the claim window.
    """
    worker = await resolve_login_worker(contact_info, db, session_id)
    await spend_login_code(worker, db, session_id, spend=spend)
    return worker


async def resolve_login_worker(
    contact_info: str, db: AsyncSession, session_id: str | None = None
) -> Worker:
    """Who a QR login names, or the refusal. Writes nothing and spends nothing.

    Split from the spend for «СК-30»: a phone the person has not vouched for
    gets no session, so its code has to stay alive and a keeper's single-use
    stamp has to stay unused until somebody says yes.
    """
    worker = await _find_by_contact(contact_info, db)

    if not worker:
        raise HTTPException(status_code=404, detail=NUMBER_NOT_FOUND)

    # An archived account gets the answer a stranger gets, and the sameness is
    # the point: /auth/identify already refuses to tell a worker apart from a
    # stranger so the login form cannot be asked «does this person work here»,
    # and «цей номер був, але він в архіві» would answer exactly that question
    # about everybody who has ever left. Somebody archived by mistake goes to
    # the HR manager, who has «Повернути з архіву» on the same screen that put
    # them there.
    if worker.archived_at is not None:
        raise HTTPException(status_code=404, detail=NUMBER_NOT_FOUND)

    # A QR scan plus a phone number is the WORKER credential, and the router
    # mints the cookie with session_expire_minutes(worker.system_role) — so
    # typing the director's phone number here handed out a full director
    # session, for 30 days, with no password and no second factor. A management
    # phone number is not a secret this guard can rely on — the leaderboard is
    # public and the number is known to everybody the manager works with —
    # get_current_user exempts long-session roles from the LAN check, and
    # token_version never changes, so nothing revoked it. Management has its own
    # door and must use it.
    #
    # This used to say «they are in the workers export», which stopped being
    # true on 04.09.2026: the foreman's copy of that sheet no longer carries
    # contacts (M2-19-5). The guard does not depend on it either way — the
    # sentence is corrected rather than dropped because a stale reason is what
    # gets a boundary re-opened by somebody who checks it and finds it false.
    if worker.system_role in password_2fa_roles():
        promoted = (
            not worker.password_hash
            and not worker.pin_code
            and not is_external_role(worker.system_role)
        )
        if promoted:
            # «Х-4» (08.10.2026) made this the one exception: a plant account on
            # a password post with no password yet is let in by the QR the way
            # a worker is, for a worker's twelve hours — a pending cookie that
            # every route but the promotion screen refuses. «Х-4b» (09.10.2026)
            # narrowed it to the two keys that prove the person afterwards — a
            # bound chat or a keeper's fifteen minutes — because a QR alone
            # proves only that somebody on the plant network knows the number.
            if not screen_opens_for(worker):
                raise HTTPException(status_code=403, detail=promoted_refusal(worker))
            if not session_id:
                raise HTTPException(status_code=403, detail=PROMOTED_NEEDS_A_SCREEN)
            return worker
        # The button this used to name is gone: there is one login screen now,
        # and it asks for a password by itself when the contact belongs to a
        # management account. Reaching this line means something bypassed
        # /auth/identify, so the sentence has to stand on its own.
        raise HTTPException(
            status_code=403,
            detail="Для облікового запису керівництва вхід через QR недоступний. "
            "Введіть номер телефону на сторінці входу — система запитає пароль.",
        )
    return worker


async def spend_login_code(
    worker: Worker, db: AsyncSession, session_id: str | None, *, spend: bool = True
) -> None:
    """Spend the code of a login `resolve_login_worker` let through."""
    if worker.system_role in password_2fa_roles():
        # Only a promoted person gets here on a password post.
        # The code is spent as a worker's is — one scan, one account, once —
        # and the screen hears nothing: the phone is about to ask for a
        # password.
        if spend and not await manager.spend_without_unlock(session_id or ""):
            raise HTTPException(status_code=409, detail=SCREEN_GONE)
        # The keeper's stamp is single-use; flushed with the session row the
        # route writes next.
        worker.first_password_open_until = None
        return

    # This used to catch any exception and hand the error text to the client in
    # detail -- leaking internal details outward.
    if (
        session_id
        and spend
        and not await manager.send_auth_success(
            session_id,
            payroll_number(worker),
            worker.full_name,
            is_hidden=worker.is_hidden,
        )
    ):
        raise HTTPException(status_code=409, detail=SCREEN_GONE)
