import asyncio
import json
import os
import secrets
import traceback
from collections import Counter
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
from typing import Literal, NamedTuple, NoReturn
from zoneinfo import ZoneInfo

from fastapi import BackgroundTasks, HTTPException
from sqlalchemy import delete, or_, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select
from sqlalchemy.orm import aliased

from core import door_budget, e2e_two_factor
from core.errors import (
    AttendanceLockedError,
    InsufficientStockError,
    NotFoundError,
    ShiftStateError,
    ValidationError,
)
from core.logger import logger
from core.passwords import (
    burn_verification_time,
    drop_password,
    looks_like_bcrypt,
    password_too_short,
    store_password,
    verify_and_upgrade_secret,
)
from core.permissions import Permission
from core.post_groups import rest_posts, trade_of
from core.redis_client import redis_client, redis_get_str
from core.role_registry import (
    management_roles,
    password_2fa_roles,
    role_rank,
    supervisor_roles,
)
from core.schemas import AttendanceItem, SyncShiftRequest
from core.security import permissions_for
from core.sessions import revoke_all, revoke_others
from core.spec_registry import read_spec_facts, spec_facts
from core.stealth import stealth_mask
from core.timeutils import now_kyiv, to_kyiv, today_kyiv
from database.models import (
    AdminActionLog,
    Attendance,
    AttendanceReset,
    MaterialTransaction,
    Shift,
    Specialization,
    Worker,
    WorkLog,
)

# The module, not `from ... import send_message`: the test suite's autouse
# Telegram stub patches the attribute on the module (docs/testing.md), and a
# direct import would keep a private reference to the real sender.
from services import (
    card_needs,
    director_batteries,
    scan_write_off,
    telegram_binding,
    telegram_service,
    warehouse_ledger,
    worker_journal,
)
from services.auth_service import PERSON_CHANGED_THE_PASSWORD, tell_the_keepers_of_a_password
from services.day_post import posts_on
from services.director_common import mark_source_label
from services.employment_dates import on_the_staff
from services.notification_prefs import filter_chat_ids, filter_workers
from services.own_shift import (
    ATTENDANCE_LOCKED_REFUSAL,
    OwnRow,
    book_hands_in_decided_only,
    drop_untouched_prefills,
    management_row,
    move_own_row_on_reopen,
    others_rows_count,
    own_mark_out_of_draft,
    own_row_home,
    take_own_rows_out,
    undecided_default_lines,
    undecided_prefill_count,
)
from services.removed_numbers import resolve_typed_number
from services.role_service import workers_with_permission
from services.spec_order import sort_workers
from services.telegram_binding import forget_previous_chat, previous_chat
from services.telegram_service import (
    escape_html,
    notify_admins_about_shift,
    notify_chats,
    send_complaint_to_tg,
    send_detached,
    send_tg_alert,
    send_tg_confirmation,
)

KYIV_TZ = ZoneInfo("Europe/Kyiv")

# Who is allowed to edit shifts other than their own, and who hears about the
# paperwork. It was a hardcoded triple; it is now every bundle at or above
# SUPERVISOR_RANK, so a role the director invents this afternoon can supervise
# shifts without an edit here. Today's membership is identical — pinned by
# tests/test_role_registry.py.

# How long a login request lives. It was 3600 seconds -- an hour to press a button
# in Telegram is far too wide a window for an unfinished authentication.
AUTH_SESSION_TTL = int(os.getenv("AUTH_SESSION_TTL", 300))

# How far back the tablet's offline queue may replay a shift. Wide enough for a
# tablet that spent a long weekend without wifi, narrow enough that «any date in
# history» is not an option -- see process_offline_sync.
SYNC_BACKDATE_DAYS = int(os.getenv("SYNC_BACKDATE_DAYS", 14))


async def assert_can_edit_shift(db: AsyncSession, shift_id: int, user: Worker) -> Shift:
    """
    Checks that the user is allowed to modify this particular shift.

    Without this check any foreman could rewrite another shift's timesheet: a shift
    id is an ordinary integer, and the merged timesheet feeds payroll directly.

    """
    res = await db.execute(select(Shift).where(Shift.id == shift_id))
    shift = res.scalar_one_or_none()
    if not shift:
        raise HTTPException(status_code=404, detail="Зміну не знайдено")

    if user.system_role in supervisor_roles():
        # A supervisor walks past `closed` on purpose -- that is what the
        # «Здати за бригадира» button means, and the control panel offers it
        # for a tablet that died mid-shift. `exported` is a different word:
        # the 17:40 job has uploaded the merged report and somebody has been
        # paid from it.
        #
        # The director's own three attendance paths already refuse this
        # through `assert_day_not_exported`, and this branch did not -- so the
        # same edit, by the same person, against the same day, was refused on
        # one screen and accepted on another (audit 26.08.2026, finding M-2).
        # Reached through PUT attendance, POST log and DELETE log; close and
        # the offline replay had their own refusals already.
        #
        # The shift's own status rather than the day's, which is the sharper
        # question and the one this function can ask: a draft nobody exported
        # is still editable even if a colleague's shift on that date went out.
        #
        # «Х-9» (29.10.2026): the refusal is the shared one. Without
        # CORRECT_EXPORTED_DAY it names who can; with it, it sends the holder to
        # the person's card, where the consequences are shown and one confirmed
        # press unlocks, rewrites and re-exports — this panel has no screen to
        # show them on.
        if shift.status == "exported":
            from services.exported_day import refuse_exported_day

            await refuse_exported_day(db, shift.date, user)
        return shift

    if shift.foreman_id != user.id:
        raise HTTPException(status_code=403, detail="Це зміна іншого бригадира")

    if shift.status in ("closed", "exported"):
        raise ShiftStateError("Зміну вже здано - зміни неможливі")

    return shift


# Which trade a senior is senior OF, as it stood on 24.09.2026 — kept as data,
# read only while the post cache is empty (a fresh process before its first
# refresh). The live rule since «Л-2a» (07.10.2026) is the dictionary's: a post
# leads the posts of its own trade group that stand below it on the rank ladder
# (`core.post_groups.trade_of`), so a senior post a director creates works
# without a deploy. For the seeded dictionary the two answers are the same, and
# `tests/test_senior_trade_rule.py` pins that.
#
# The narrowing exists so a senior solderer cannot mark a welder; it is keyed
# off the SPECIALIZATION, not the role (test_a_senior_solderer_cannot_mark_a_
# welder). Trainees are not listed: which trade a trainee post belongs to is
# recorded in `specializations.trainee_next_posts`, read by `_trade_posts`.
FROZEN_SENIOR_TRADES: dict[str, frozenset[str]] = {
    "senior_welder": frozenset({"welder"}),
    "senior_solderer": frozenset({"solderer", "connector_solderer"}),
}


@dataclass(frozen=True)
class Reach:
    """How far one person's roster reaches, and with it their print.

    Three answers, and every screen that asks «whose people are these» takes
    them from here. Until «Л-1» there were two rules in two files. The roster
    (`get_allowed_workers`) narrowed on the POST alone and never read a right;
    the print route read the rights first and the post second. A senior
    appointed before D1, still wearing the foreman bundle and its
    VIEW_ALL_LOGS, was therefore narrowed to his trade on the panel while the
    same bundle gave him the whole plant everywhere else — one job title
    answering the same question two ways, which is the strangeness the owner
    reported on 12.09.2026.
    """

    kind: Literal["plant", "trade", "no_trade"]
    # The posts the trade itself is done under, empty unless `kind` is
    # «trade». The trade, not its trainees: expanding it needs the dictionary,
    # so `_trade_posts` does that where a session is in hand and this stays
    # pure — `check-session` and the print gate both ask before they query.
    trade: frozenset[str] = frozenset()
    # «Х-6», 07.10.2026: the holder also leads «усі інші» — every post outside
    # the led groups and management (`core.post_groups.rest_posts`). Set by
    # LEAD_OUTSIDE_TRADES, the group leader's right; `kind` is then «trade»
    # even when `trade` is empty, so every caller that narrows a trade
    # narrows this too.
    rest: bool = False


def reach_of(user: Worker) -> Reach:
    """Whose people this person may see and print for.

    LEAD_EVERYONE comes first: «Веде всіх працівників» is the whole plant,
    its people as well as its output. Until 07.10.2026 («Х-6») the key was
    VIEW_ALL_LOGS, and the group leader holds that one for «Огляд» and «Люди»
    — so her roster was the plant, solderers and welders included, where the
    owner wants «усі інші». The read right no longer widens anybody's roster.

    Below it, a post that leads the lower posts of its trade group is a
    senior of that trade and reaches it, and LEAD_OUTSIDE_TRADES adds the
    rest. Every other post reaches nobody but its holder, because there the
    roster is the whole visible plant and narrowing it is not something this
    function can do.

    Synchronous, from the post cache (`core.spec_registry.spec_facts`); an
    empty cache reads the frozen map of 24.09 instead, so a fresh process is
    wrong only for a post a director created, and only until the first refresh.
    """
    perms = permissions_for(user)
    if Permission.LEAD_EVERYONE in perms:
        return Reach("plant")
    code = str(user.specialization or "")
    facts = spec_facts()
    trade = trade_of(code, facts) if facts else FROZEN_SENIOR_TRADES.get(code, frozenset())
    rest = Permission.LEAD_OUTSIDE_TRADES in perms
    if trade or rest:
        return Reach("trade", trade, rest)
    return Reach("no_trade")


async def _trade_posts(db: AsyncSession, trade: frozenset[str]) -> set[str]:
    """The posts a senior of this trade marks: the trade, and its trainees.

    A trainee post feeding `solderer` is a solderer's trainee, so the senior
    solderer marks them — the dictionary already says so and nothing here has
    to be told twice.

    A trainee post with NO next post decided (plain `trainee`, «стажер» with no
    trade attached) is in no senior's list since 07.10.2026 («Х-5») — it went
    to every senior until then. Such a trainee is one of «усі інші», the group
    leader's (`rest_posts`), until HR gives him the trade's trainee post.
    """
    rows = await db.execute(
        select(Specialization.code, Specialization.trainee_next_posts).where(
            Specialization.is_trainee.is_(True)
        )
    )
    posts = set(trade)
    for code, next_posts in rows.all():
        if next_posts and trade & set(next_posts):
            posts.add(code)
    return posts


async def _reach_posts(db: AsyncSession, holder: Worker, reach: Reach) -> set[str]:
    """Every post a «trade» reach covers: the trade with its trainees, and the
    rest when the holder leads it.

    The rest is read from the database, not the cache: it is the whole
    dictionary minus the led groups, and one row another replica has not yet
    refreshed would move a person from one roster to another.
    """
    posts = await _trade_posts(db, reach.trade) if reach.trade else set()
    if reach.rest:
        posts |= rest_posts(await read_spec_facts(db), role_rank(holder.system_role))
    return posts


async def print_reach_of(db: AsyncSession, caller: Worker) -> tuple[Reach, set[str]]:
    """The caller's reach and, for a senior, the posts it covers.

    One round trip to the dictionary for the two consumers that ask the same
    question at opposite ends of a print: the roster route, which flags every
    row the picker may offer, and the print route, which refuses a target that
    was not one of them. They used to ask `get_allowed_workers`, which answers
    a different question — see `may_print_for`.
    """
    reach = reach_of(caller)
    own_posts = await _reach_posts(db, caller, reach) if reach.kind == "trade" else set()
    return reach, own_posts


def reaches(caller: Worker, target: Worker, reach: Reach, own_posts: set[str]) -> bool:
    """Whether `target` is one of `caller`'s own people.

    The one answer to «чиї це люди», asked by everything that acts on somebody
    else rather than merely looking at them: putting labels under their payroll
    number, and, since «Р-15» (24.09.2026), changing the post on their card.
    Two callers, one function -- a senior who sees a welder in his print picker
    and is then refused that welder's post would be reading two different
    definitions of his own section of the floor, and neither screen could tell
    him which one is the plant's.

    The same people as `get_allowed_workers` for a «trade» reach since
    07.10.2026 («Х-5»). From «Р-2» (20.09.2026) until then this was the
    narrower of the two, because the attendance roster still carried
    management for a senior so the director's day could be marked (owner,
    19.08.2026) while the print did not — the owner, 20.09.2026:
    «старший паяльщик может распечатать только паяльщикам или себе».
    He took that arm out of attendance too; management marks itself now.

    So: the whole plant for a LEAD_EVERYONE holder, own trade and its trainees
    for a senior, «усі інші» for a LEAD_OUTSIDE_TRADES holder, and in every
    case the caller himself. Nobody else.
    """
    if target.id == caller.id:
        return True
    if reach.kind == "plant":
        return True
    if reach.kind == "no_trade":
        return False
    return str(target.specialization or "") in own_posts


def may_print_for(caller: Worker, target: Worker, reach: Reach, own_posts: set[str]) -> bool:
    """Whether this person may put labels under that person's payroll number.

    The print route's name for `reaches` above, kept because that is what the
    roster row is flagged with and what the refusal is written about: a sentence
    that says «не з вашої ділянки — етикетки для нього друкує бригадир» is about
    printing, and the guard that raises it should read as being about printing.
    """
    return reaches(caller, target, reach, own_posts)


def on_the_floor_today() -> tuple:
    """Who can be picked today at all, before any question of whose list.

    get_allowed_workers starts from these three, and so does the print route's
    lookup (printer_service._assert_target_on_roster). That route refuses a
    person outside the caller's roster BY NAME, so it has to answer somebody
    these conditions leave out as the payroll number nobody holds — or typing
    short codes into it lists the names of the director's hidden people, the
    stealth switch undone (review of N4, 11.09.2026). One tuple for both, so a
    fourth condition added here reaches the print route without anybody having
    to remember it.
    """
    return (
        # isnot(True) rather than == False: a NULL in is_hidden otherwise hides
        # the worker entirely.
        Worker.is_hidden.isnot(True),
        # archived_at IS NULL: somebody who no longer works here cannot be
        # marked present. Their past marks and output stay exactly where they
        # are — this filters who can be picked today, not what happened before.
        Worker.archived_at.is_(None),
        # starts_on is the same idea pointed the other way: HR enters a new hire
        # days before they turn up, and until they do they are not somebody a
        # foreman can mark. NULL means «вже працює» — every row written before
        # the column existed, and most rows since.
        or_(Worker.starts_on.is_(None), Worker.starts_on <= today_kyiv()),
        # The order partner («У-1») is nobody's to mark or print for: he is not
        # staff, and a foreman's roster offering him a 9-hour day would be a
        # payroll line for a man in Dnipro.
        on_the_staff(),
    )


async def get_allowed_workers(db: AsyncSession, foreman: Worker) -> list[Worker]:
    # on_the_floor_today() first: hidden, archived and not-yet-started people
    # are in nobody's roster. assert_worker_on_roster is built on this
    # function, so that is the whole guard — not just the button, the forged
    # worker_id too.
    #
    # The caller is excluded from his own roster: a foreman must not mark his own
    # presence -- it is written automatically when he submits the shift, and
    # anyone else's deliberate mark outranks it (core/timesheet.py).
    #
    # `can_mark_self` is the per-person exception to that, set in the dossier
    # (owner, 22.08.2026). Off for everybody by default, so the rule above is
    # what the plant still runs on; on, and the person is in their own list
    # like anybody else. This is the whole guard, not just the button:
    # assert_worker_on_roster is built on this function, so a forged worker_id
    # is refused by the same condition.
    #
    # Everyone else IS in a plant-wide roster, management included (owner
    # decision, 2026-08): directors and department heads used to be
    # hard-excluded here, so nobody could mark their attendance at all.
    # Per-person hiding is the director's stealth switch (is_hidden), not a
    # role list. A senior's and a group leader's rosters carry no management
    # since 07.10.2026 — see below.
    stmt = select(Worker).where(
        *on_the_floor_today(),
        or_(Worker.id != foreman.id, Worker.can_mark_self.is_(True)),
    )

    # One reach rule for this list and for the print route it feeds («Л-1»),
    # and the first thing it reads is the right rather than the post: a
    # LEAD_EVERYONE holder gets the plant everywhere, and the narrowing is what
    # a senior or a group leader WITHOUT it gets.
    reach = reach_of(foreman)
    if reach.kind == "trade":
        own_posts = await _reach_posts(db, foreman, reach)
        # His own trade, or «усі інші» for the group leader, and nobody else.
        #
        # A management arm stood here from 19.08.2026 (`bcb657d6`, the owner:
        # «Меня бригадиры не могут отметить в явке, я директор»): whoever held
        # «Старший зварник» saw welders only, so the director was in nobody's
        # list. «Р-2» (20.09.2026) took management off the senior's PRINT list
        # and left it here on purpose. On 07.10.2026 («Х-5») the owner took it
        # off attendance too — «старший пайщик видит только всех пайщиков и все, ни больше, ни меньше» —
        # after a senior's sheet offered him the programmer. Management marks
        # itself («Моя явка сьогодні», `can_mark_self` on every management
        # wearer since `d4a8f2c6e917`) or is marked by a LEAD_EVERYONE holder.
        stmt = stmt.where(
            or_(
                Worker.specialization.in_(own_posts),
                # And himself, whom the trade filter would otherwise delete:
                # «Старший зварник» is not a welder, so the arm above does not
                # match his own row, and from 28.08.2026 the submit refuses a
                # shift whose holder has not answered for his day. No new
                # permission: the clause above still requires `can_mark_self`,
                # so this arm only readmits somebody the roster already let in.
                Worker.id == foreman.id,
            )
        )

    result = await db.execute(stmt)
    # Ordered here rather than with an ORDER BY: the rank of a post is computed
    # from «Довідник посад», not stored on the worker row. The query used to
    # have no ordering at all, so the roster arrived in whatever order Postgres
    # produced that second and rearranged itself between refetches.
    return await sort_workers(db, result.scalars().all())


async def assert_worker_on_roster(db: AsyncSession, foreman: Worker, worker_id: int) -> None:
    """Refuse a mark for someone this foreman's roster does not contain.

    The roster is a filtered list — `is_hidden` is the director's stealth
    switch, and a senior solderer only sees solderers — but the write routes
    took `worker_id` straight from the URL and never checked it against the
    list. So the visibility feature undid itself: anyone could mark a hidden
    worker, or a person outside their own specialization, by editing the id.
    """
    allowed = await get_allowed_workers(db, foreman)
    if worker_id not in {w.id for w in allowed}:
        raise HTTPException(status_code=403, detail="Цього працівника немає у вашому списку")


# One answer for «no such number», «not a management account» and «wrong
# password». Compared byte for byte by test_management_door.py.
REFUSED_AT_THE_DOOR = "Невірний номер або пароль"


async def _count_a_login_miss(
    subject: int | str, source_address: str, label: str
) -> tuple[int, bool]:
    """Charge a wrong password to the door and put the count where only we read it."""
    fails, closed = await door_budget.charge_failure(subject, source_address)
    logger.warning(
        "[AUTH] wrong password for %s from %s: %d of %d%s",
        label,
        source_address,
        fails,
        door_budget.MAX_DOOR_FAILS,
        ", door closed for this address" if closed else "",
    )
    return fails, closed


async def _spend_an_attempt(subject: str, source_address: str) -> None:
    """Count the attempt about to be checked, or refuse it unchecked once the window is spent."""
    if not await door_budget.count_attempt(subject, source_address):
        closed = await door_budget.door_closed(subject, source_address)
        raise HTTPException(
            status_code=429,
            detail=closed or door_budget.ATTEMPTS_SPENT_UNTIL.format(t=door_budget.clock_after(0)),
        )


async def _refuse_the_miss(subject: str, source_address: str) -> NoReturn:
    """The answer to a miss: the lock's own sentence if this miss closed the door, else the one refusal.

    Read back from Redis rather than from what the miss returned, so the 3rd
    miss and the 5th attempt of the window are answered by the same reading,
    and the later of two locks is the one named.
    """
    if closed := await door_budget.door_closed(subject, source_address):
        raise HTTPException(status_code=429, detail=closed)
    raise HTTPException(status_code=404, detail=REFUSED_AT_THE_DOOR)


async def process_auth_request(
    foreman_code: str,
    pin_code: str,
    db: AsyncSession,
    *,
    source_address: str,
    device: str | None = None,
) -> dict[str, str]:
    """
    First step of a management login: number plus password, then confirmation in Telegram.

    Returns the answer of `/foreman/request-auth`: `{status: "pending",
    poll_token, expires_at}` when a chat is bound, or, for the right password
    of an account with no chat, `{status: "bind_telegram", link, expires_at,
    poll}` («СК-53», `start_telegram_binding`). The poll token is the identifier
    the tablet polls the status with.
    The confirmation token (the one that goes to Telegram) is a DIFFERENT value and
    is never given to the client. Both roles used to be played by one session_id
    from the response body, so an attacker simply called /confirm-auth on
    themselves, and the second factor did not exist as a defence.

    Every refusal that depends on the password reads the same for a real account
    and for a number that opens nothing, from the first guess to the spent budget
    (M2-21, F8, F11; `core/door_budget.py`).

    «СК-51»: the budget is keyed by what was typed, so a lock is read before the
    number is looked up. A try inside it is not checked and not counted, and is
    answered with the minute the lock ends; the miss that closes the door is
    answered the same way at once, never «Невірний номер або пароль».

    «СК-53»: the password is checked BEFORE the chat is looked at.
    «Telegram не прив'язано!» used to be said to anybody who knew a management
    number; now a wrong password of an unbound account is the one refusal, byte for byte, and
    the right one gets the bind link instead of a sentence.
    """
    typed = (foreman_code or "").strip()
    subject = door_budget.number_subject(typed)
    if closed := await door_budget.door_closed(subject, source_address):
        raise HTTPException(status_code=429, detail=closed)

    # A merged duplicate's number names the card that stayed («ДЛ-1b»).
    foreman = await resolve_typed_number(db, typed)

    # One answer for «no such number» and «not a management account», given
    # before any credential is checked. Three distinguishable replies turned
    # sequential payroll numbers (001, 002, 003…) into a directory of every
    # management account — the reconnaissance half of a bot PIN attack.
    # A missing chat is no longer a reply of its own («СК-53»): it is looked at
    # only after the password, below.
    #
    # Only sub_admin and super_admin used to be let in here, so the director, HR and
    # the shift supervisor could not sign in at all -- even though the system
    # describes permissions for them. Seniors joined later: same password +
    # Telegram flow, worker rights everywhere else.
    # `archived_at` joins the same condition rather than getting a line of its
    # own, and for the reason the paragraph above gives: three distinguishable
    # replies turn payroll numbers into a directory, and the most interesting
    # entry such a directory could hold is «цей керівник більше тут не працює».
    # Management works from anywhere (the geo-split in get_current_user), so
    # this door is the one an ex-manager would knock on.
    if (
        not foreman
        or foreman.system_role not in password_2fa_roles()
        or foreman.archived_at is not None
    ):
        # The same budget, the same stopwatch and the same words as a wrong
        # password below. A number that never ran out of guesses and answered
        # in two milliseconds would be the directory by another road.
        await _spend_an_attempt(subject, source_address)
        await asyncio.to_thread(burn_verification_time, pin_code)
        await _count_a_login_miss(subject, source_address, "a number that opens nothing")
        await _refuse_the_miss(subject, source_address)

    # The account's own number. The same key as `subject` unless a merged
    # duplicate's number was typed («ДЛ-1b»): its misses land on the card that
    # stayed, so one more read of the lock is owed before anything is checked.
    account = door_budget.account_subject(foreman.unique_code)
    if account != subject and (closed := await door_budget.door_closed(account, source_address)):
        raise HTTPException(status_code=429, detail=closed)

    # BEFORE the Telegram check, and the order is the whole point. Somebody
    # just promoted into a password role has no credential of any kind, and
    # since «СК-53» the way to Telegram is this door's own button, behind the
    # password: sending them to the binding first once walked them into a
    # fifteen-minute lockout on their third guess. Nothing is counted against
    # them here: an account with no password cannot have got one wrong.
    #
    # Yes, this distinguishes «management account awaiting a password» from
    # everything else: it reaches only someone who already knows a management
    # payroll number, and the repair is the person's own to ask for.
    if not foreman.password_hash and not foreman.pin_code:
        raise HTTPException(
            status_code=403,
            detail=(
                "Пароля ще немає. Керівник зміни або директор відкриє вам вікно для пароля "
                "і прочитає код, тоді на сторінці входу введіть свій номер телефону."
            ),
        )

    # 1. The attempt budget of this number from this address: a stranger's
    # failures close the door in front of the stranger. The address has to
    # reach the attempt budget too. Keyed by the account alone, six junk
    # requests would answer 429 to the owner's right password before it was
    # ever checked, and a reset on success never gets its turn.
    await _spend_an_attempt(account, source_address)

    # 2. Password check.
    # Salted bcrypt; a legacy pin_code value (unsalted SHA-256 or outright
    # plaintext) is accepted once and immediately moved into
    # password_hash -- see core/passwords.py.
    if not await verify_and_upgrade_secret(db, foreman, pin_code):
        # A legacy value is compared without bcrypt, and the stopwatch would
        # tell that account apart from a number that burned the time above.
        if not looks_like_bcrypt(foreman.password_hash):
            await asyncio.to_thread(burn_verification_time, pin_code)
        _, door_shut = await _count_a_login_miss(account, source_address, f"№{foreman.unique_code}")
        # One warning per account per lockout period, however many addresses
        # are spending their budgets on it.
        if (
            door_shut
            and foreman.tg_chat_id
            and await redis_client.set(
                f"lockout_alert:{foreman.id}", "1", nx=True, ex=door_budget.DOOR_LOCKOUT_SECONDS
            )
        ):
            send_detached(send_tg_alert(foreman.tg_chat_id))
        await telegram_service.watch_the_day_of_wrong_passwords(
            foreman.id, foreman.full_name, foreman.tg_chat_id, source_address
        )
        await _refuse_the_miss(account, source_address)

    await door_budget.reset_after_success(account, source_address)
    # After the password, and only here («СК-53»): an account with no chat gets
    # the bind link, minted by the very check the bot's typed dialog used to make.
    if not foreman.tg_chat_id:
        return await start_telegram_binding(foreman)
    poll_token = await start_telegram_confirmation(foreman, device=device)
    return {
        "status": "pending",
        "poll_token": poll_token,
        "expires_at": _clock_after(AUTH_SESSION_TTL),
    }


def _clock_after(seconds: int) -> str:
    """The moment `seconds` from now, ISO in Kyiv time: the screen says «до {t}» from it."""
    return to_kyiv(now_kyiv() + timedelta(seconds=seconds)).isoformat()


async def start_telegram_binding(foreman: Worker) -> dict[str, str]:
    """The right password of an account with no chat: the bind link and the sign-in waiting on it.

    «СК-53» (P-187.3, P-197.1). A pending sign-in under a fresh poll token,
    living as long as the ticket, and a `tg:bind:` ticket that names it. The
    chat that opens the link binds nothing: the bot sends it four digits
    (`bind_code.offer_bind_code`), the person types them on this screen, and
    only then does the backend bind the chat and approve this sign-in
    (`bind_code.redeem_bind_code`). The ticket is minted after the bcrypt check
    and never before, so it proves the password, typed into a TLS form instead
    of a chat's history; the code proves that the chat's holder sits at the
    browser that typed it. A link alone, photographed or forwarded, is worth
    nothing without the screen.
    """
    poll = secrets.token_urlsafe(32)
    session_data = {"foreman_id": foreman.id, "status": "pending", "binding": True}
    await redis_client.setex(
        f"auth_session:{poll}", telegram_binding.BIND_TTL_SECONDS, json.dumps(session_data)
    )
    ticket = await telegram_binding.open_bind_ticket(foreman.id, poll)
    link = telegram_binding.bind_link(ticket)
    if e2e_two_factor.enabled():
        e2e_two_factor.deliver_bind_link(foreman.id, link)
    logger.info("[AUTH] bind link minted for №%s", foreman.unique_code)
    return {
        "status": "bind_telegram",
        "link": link,
        "expires_at": _clock_after(telegram_binding.BIND_TTL_SECONDS),
        "poll": poll,
    }


async def approve_bound_sign_in(
    poll: str,
    worker_id: int,
    telegram_name: str,
    *,
    from_status: str = telegram_binding.SIGN_IN_OLD_CHAT_ASKED,
) -> bool:
    """A chat was bound for a bind ticket's sign-in: that sign-in is approved («СК-53»).

    The same effect as «Підтвердити вхід»: the ticket proved the password, the
    code typed on the site proved the chat's holder sits at that browser
    (P-197.1), and a press would prove nothing more. Two callers, each from its
    own state: the site's code route from `code_sent`, and the old chat's «Так»
    in the bot from `old_chat_asked` (the default). The bound account's
    Telegram name rides along, so the site's next screen can name it. False
    when the sign-in is gone, is no binding, is not this account's or is not in
    the state its caller left it in.
    """
    data = await redis_client.get(f"auth_session:{poll}")
    if not data:
        return False
    session = json.loads(data)
    if (
        session.get("foreman_id") != worker_id
        or not session.get("binding")
        or session.get("status") != from_status
    ):
        return False
    session["status"] = "approved"
    session["telegram_name"] = telegram_name
    ttl = await redis_client.ttl(f"auth_session:{poll}")
    await redis_client.setex(f"auth_session:{poll}", max(int(ttl or 0), 30), json.dumps(session))
    return True


async def start_telegram_confirmation(foreman: Worker, *, device: str | None = None) -> str:
    """Send the «Підтвердити вхід» button to the person's bound chat; return the poll token.

    The second half of every management login. The caller has checked whatever
    credential it checks; this only knows the chat.
    """
    # Two independent secrets instead of one:
    #   poll_token    -- in the response to the client, for status polling only;
    #   confirm_token -- only in the Telegram direct message.
    # Holding poll_token does not let you confirm a login, and that is the whole point of 2FA.
    chat = foreman.tg_chat_id
    if not chat:
        # Both callers look at the chat first (the door after the password,
        # «СК-53»); this is the type's guard, and a sentence rather than an
        # assert in case a third caller forgets.
        raise HTTPException(
            status_code=409,
            detail="Telegram не підключено: увійдіть ще раз - сайт дасть кнопку Telegram.",
        )
    poll_token = secrets.token_urlsafe(32)
    confirm_token = secrets.token_urlsafe(32)

    session_data: dict[str, object] = {"foreman_id": foreman.id, "status": "pending"}
    await redis_client.setex(
        f"auth_session:{poll_token}", AUTH_SESSION_TTL, json.dumps(session_data)
    )
    await redis_client.setex(f"auth_confirm:{confirm_token}", AUTH_SESSION_TTL, poll_token)

    # Awaited, NOT fire-and-forget: the background version answered «pending»
    # before Telegram had said anything, so when the send failed (deleted
    # chat, blocked bot, wrong chat id) the UI told the person to press a
    # button in a chat that stayed empty, and the spinner ran the full five
    # minutes. A login must not claim the second factor is on its way until
    # Telegram has actually accepted the message.
    sent = await send_tg_confirmation(chat, confirm_token, device=device)
    if not sent:
        # Burn both halves of the session: nothing can be confirmed anyway.
        await redis_client.delete(f"auth_session:{poll_token}")
        await redis_client.delete(f"auth_confirm:{confirm_token}")
        raise HTTPException(
            status_code=502,
            detail=(
                "Не вдалося надіслати повідомлення в Telegram. Відкрийте чат "
                "з ботом, натисніть /start і спробуйте ввійти ще раз."
            ),
        )
    return poll_token


class SignInStatus(NamedTuple):
    """What the login poll answers («СК-53»).

    `telegram_name` is the chat a bind ticket's sign-in is about: the one the
    code went to (`enter_code`) or the one bound on the way (`approved`), for
    the site to name it. `expires_at` is the minute the code lives to.
    """

    status: str
    worker: Worker | None
    telegram_name: str | None
    expires_at: str | None = None


async def check_auth_session_status(poll_token: str, db: AsyncSession) -> SignInStatus:
    """The poll's answer: the status, the account once approved, and the chat's name.

    A bind ticket's sign-in («СК-53», P-197.1) reads `pending` until the bot
    sends the code, then `enter_code` with the chat's name and the code's
    minute, then `old_chat_asked` while the chat with the say decides.
    """
    data = await redis_client.get(f"auth_session:{poll_token}")
    if not data:
        raise HTTPException(status_code=404, detail="Сесія закінчилась")

    session = json.loads(data)
    if session["status"] == telegram_binding.SIGN_IN_CODE_SENT:
        return SignInStatus(
            "enter_code", None, session.get("telegram_name"), session.get("code_until")
        )
    if session["status"] != "approved":
        return SignInStatus(session["status"], None, None)

    # The session is single-use: the cookie is issued exactly once, after which the
    # login request is burnt. Otherwise the same token would stay valid for its whole
    # TTL and allow a repeat login with no fresh Telegram confirmation.
    #
    # The burn is also what decides a race, which is why it is GETDEL and not a
    # read followed by a delete. The read above ends in an await, so the event
    # loop is free to put a second poll of the same token right there; both then
    # saw "approved", both deleted, and both went on to open a device row and set
    # a cookie. One login, two rows on the devices screen. GETDEL hands the value
    # back to exactly one caller; the loser is told the session is spent, which
    # its own first request had already made true.
    claimed = await redis_client.getdel(f"auth_session:{poll_token}")
    if not claimed:
        raise HTTPException(status_code=404, detail="Сесія закінчилась")

    # Read from what the claim returned, never from the copy above: the cookie
    # must be minted from the status this call actually took off the key.
    session = json.loads(claimed)
    if session["status"] != "approved":
        raise HTTPException(status_code=404, detail="Сесія закінчилась")

    res = await db.execute(select(Worker).where(Worker.id == session["foreman_id"]))
    worker = res.scalar_one_or_none()
    if not worker:
        raise HTTPException(status_code=404, detail="Обліковий запис не знайдено")

    return SignInStatus("approved", worker, session.get("telegram_name"))


async def confirm_session(confirm_token: str):
    """Confirmation from Telegram. Takes the token that exists only in that chat."""
    poll_token = await redis_get_str(f"auth_confirm:{confirm_token}")
    if not poll_token:
        raise HTTPException(status_code=404, detail="Запит не знайдено або час підтвердження минув")

    # The link is single-use: following it a second time confirms nothing.
    await redis_client.delete(f"auth_confirm:{confirm_token}")

    data = await redis_client.get(f"auth_session:{poll_token}")
    if not data:
        raise HTTPException(status_code=404, detail="Сесія закінчилась")

    session = json.loads(data)
    session["status"] = "approved"

    # The lifetime is not extended: confirmation has to fit in the original window.
    ttl = await redis_client.ttl(f"auth_session:{poll_token}")
    await redis_client.setex(
        f"auth_session:{poll_token}", max(int(ttl or 0), 30), json.dumps(session)
    )
    return True


async def deny_session(confirm_token: str):
    """
    «Ні» from Telegram: the account owner says the login attempt is not theirs.

    Burns the confirm token exactly like confirm_session does and marks the
    session denied so the tablet's poll shows the refusal. Leaving the token
    alive was finding A-35: the deny button only painted a local error, and
    the very link the owner just refused could still approve the login for
    the rest of its TTL.
    """
    poll_token = await redis_get_str(f"auth_confirm:{confirm_token}")
    if not poll_token:
        raise HTTPException(status_code=404, detail="Запит не знайдено або час підтвердження минув")

    await redis_client.delete(f"auth_confirm:{confirm_token}")

    data = await redis_client.get(f"auth_session:{poll_token}")
    if not data:
        return True

    session = json.loads(data)
    session["status"] = "denied"

    # The refusal must survive long enough for the tablet's next poll to see
    # it, even when the session's own TTL is nearly gone.
    ttl = await redis_client.ttl(f"auth_session:{poll_token}")
    await redis_client.setex(
        f"auth_session:{poll_token}", max(int(ttl or 0), 30), json.dumps(session)
    )
    return True


# The person's journal line under «Це не я» («СК-52», P-187.2).
PASSWORD_UNDONE_BY_THE_PERSON = "Пароль скасовано: людина натиснула «Це не я»"  # noqa: S105 - a sentence


async def undo_promotion_password(db: AsyncSession, worker_id: int, chat: str) -> bool:
    """«Це не я» under the notice about a password set on the promotion screen.

    The plant's tablet lets a chat-bound account with no password in on the
    number alone, and this button is what proves the person afterwards. The
    press says somebody else stood there, so the account goes back exactly where
    the reset or the promotion left it: no password, the chat bound again (the
    password had cleared it, «СК-32»), every session of whoever set it ended, and
    the next scan of the tablet is the owner's. Every keeper hears of it.

    False when there is nothing to undo: the password is gone already, or a chat
    is bound again, which means the person finished and this button is stale. False
    as well when this chat no longer has the say («СК-37», F1): a keeper's clear is
    the repair for a lost phone, and the phone in somebody's hands kept a button
    that took the new password off and bound that very chat back, for a week.
    Nothing remembered reads as no say. The row is locked first, because the clear
    locks it too and forgets the chat before it commits: whichever comes second
    sees what the first one did.
    """
    res = await db.execute(select(Worker).where(Worker.id == worker_id).with_for_update())
    worker = res.scalar_one_or_none()
    if await previous_chat(worker_id) != chat:
        return False
    if (
        worker is None
        or worker.tg_chat_id is not None
        or not (worker.password_hash or worker.pin_code)
    ):
        return False
    # The chat a neighbouring row may have taken since: one chat, one account.
    await db.execute(
        update(Worker)
        .where(Worker.tg_chat_id == chat, Worker.id != worker.id)
        .values(tg_chat_id=None, tg_bound_device_id=None)
    )
    drop_password(worker)
    worker.password_reset_required = True
    worker.tg_chat_id = chat
    # The chat comes back: every home session from before it stays dead.
    worker.tg_bound_at = now_kyiv()
    worker.tg_bound_device_id = None
    worker.token_version = (worker.token_version or 0) + 1
    await revoke_all(db, worker.id, "Відхилено пароль у Telegram")
    db.add(
        AdminActionLog(
            admin_name=worker.full_name,
            action_type="Паролі",
            description="Відхилив у Telegram пароль, придуманий на екрані підвищення",
            subject_worker_id=worker.id,
        )
    )
    worker_journal.record(
        db,
        worker_id=worker.id,
        actor_name=worker.full_name,
        action_type="rights",
        details=PASSWORD_UNDONE_BY_THE_PERSON,
    )
    tasks = BackgroundTasks()
    await tell_the_keepers_of_a_password(
        db,
        worker,
        tasks,
        heading="Пароль відхилено",
        how="Людина натиснула «Це не я» у Telegram - пароль знято, Telegram прив'язано "
        "назад, вхід без пароля знову відчинений лише їй.",
    )
    await db.commit()
    await forget_previous_chat(worker.id)
    await tasks()
    logger.info("[ПАРОЛІ] %s відхилив пароль з екрана підвищення", worker.unique_code)
    return True


async def get_or_insert_shift(db: AsyncSession, foreman_id: int, day: date) -> Shift:
    """
    This foreman's shift for this day, creating it if it does not exist yet.

    Both callers used to do select-then-insert, and there was no unique key
    behind them. The tablet retries a queued report every 30 seconds and the
    panel is opened from more than one place, so two of these overlapping
    inserted two shifts for one foreman on one day.

    The second row did not merely duplicate. Both callers then read the shift
    with scalar_one_or_none(), which raises MultipleResultsFound on two rows --
    so from that moment the panel answered 500 to every open and every close,
    for that foreman, for that day, and nothing in the UI could clear it.

    INSERT ... ON CONFLICT DO NOTHING makes the race a no-op instead: whichever
    request arrives second finds the row rather than creating it.
    """
    await db.execute(
        pg_insert(Shift)
        .values(date=day, foreman_id=foreman_id, status="draft")
        .on_conflict_do_nothing(constraint="uq_shifts_foreman_date")
    )
    res = await db.execute(select(Shift).where(Shift.date == day, Shift.foreman_id == foreman_id))
    return res.scalar_one()


async def _reset_tombstones(db: AsyncSession, work_date: date, worker_ids: set[int]) -> set[int]:
    """
    Which of these workers hold an attendance-reset tombstone for the date.

    Every path that writes attendance WITHOUT a person deciding about that
    worker right now (the panel's default rows, the submit's auto-self row,
    an offline tablet's replay) must consult this set and skip the matches —
    otherwise a director's «Скинути явку» silently undoes itself on the next
    panel open. A deliberate live mark (upsert_attendance) instead CLEARS the
    tombstone: marking someone after a reset is normal work again.
    """
    if not worker_ids:
        return set()
    res = await db.execute(
        select(AttendanceReset.worker_id).where(
            AttendanceReset.work_date == work_date,
            AttendanceReset.worker_id.in_(worker_ids),
        )
    )
    # `IN (...)` never matches NULL, so the query already excludes a row whose
    # worker was deleted; the comprehension is what says so to the type checker.
    return {wid for wid in res.scalars().all() if wid is not None}


async def _ensure_self_attendance(db: AsyncSession, shift: Shift) -> None:
    """
    The submitting foreman's own presence row, written as a side effect of the
    submit itself.

    He is excluded from every roster he can edit (get_allowed_workers), so this
    is the only way his presence enters the day at all. The row is flagged
    is_auto_self: the payroll merge discards it the moment anyone marks him by
    hand (core/timesheet.py), which is what lets another foreman's absence beat
    his own "I submitted, therefore I was here".

    DO NOTHING, not DO UPDATE: a supervisor may have already placed a deliberate
    mark for him inside this very shift, and the submit must not overwrite a
    person's judgement with a default.
    """
    if not shift.foreman_id:
        return
    # A stealth foreman (levels 2 and 3) must never surface in «Явка»: nobody
    # can mark him (rosters exclude is_hidden), and this auto-self row was the
    # one remaining path that leaked his surname into the exports. His crew's
    # marks still flow — exports walk shifts by date, not by who submitted.
    foreman_row = (
        await db.execute(select(Worker.is_hidden).where(Worker.id == shift.foreman_id))
    ).one_or_none()
    if foreman_row is None or foreman_row.is_hidden:
        return
    # A director erased his day («Скинути явку») — submitting must not
    # quietly restore it; only a deliberate mark from someone else may.
    if await _reset_tombstones(db, shift.date, {shift.foreman_id}):
        return
    # «ДФ-3», D4: his own mark already lives in the date's management shift —
    # an automatic row here would be a second row of him on the date.
    if await management_row(db, shift.foreman_id, shift.date) is not None:
        return
    # The post held on the shift's date, not today's: a draft of yesterday
    # handed in today is yesterday's day («Х-12»).
    post = (await posts_on(db, [shift.foreman_id], shift.date))[shift.foreman_id]
    await db.execute(
        pg_insert(Attendance)
        .values(
            shift_id=shift.id,
            worker_id=shift.foreman_id,
            spec_code=post,
            is_present=True,
            hours=9,
            minutes=0,
            is_auto_self=True,
        )
        .on_conflict_do_nothing(constraint="uq_attendances_shift_worker")
    )


async def _assert_marked_self(db: AsyncSession, shift: Shift, foreman: Worker) -> None:
    """Refuse a shift from somebody who may answer for their own day and has not.

    The owner, 28.08.2026: if they have not marked themselves, show them a
    window saying so and do not let them past until they have. A management
    person who holds the tablet is in
    their own roster now (`can_mark_self`), and an unanswered row there is the
    commonest way an hour goes missing from the timesheet — the panel is handed
    in, everybody else's day is recorded, and the person who recorded it is not
    in the document at all.

    Three conditions narrow it to the case that is actually a mistake:

    -   **They may mark themselves.** Exactly `may_mark_self`, the predicate the
        write itself uses. Anything looser — the `can_mark_self` column alone —
        would demand a mark from an HR manager, whom `mark_own_attendance`
        refuses by name, and the shift could then never be handed in at all.
        An ordinary foreman with the switch off is untouched: his presence is
        still written for him by `_ensure_self_attendance` below.
    -   **The shift is today's.** A tablet that spent the weekend offline
        replays days whose answer can no longer be given, and the queue must
        drain. Only the day a person can still speak for is held.
    -   **The shift has not been exported.** Never ask for something the server
        would then refuse: on the tablet «Моя явка» writes through
        `assert_can_edit_shift`, which refuses an `exported` shift, so demanding
        the mark there would leave the day unsubmittable by any route. The
        SHIFT's status and not the day's, for the reason spelled out in that
        function: a colleague's exported shift does not freeze this draft, and
        the mark being asked for would go through perfectly well.

    Deliberately not called from `close_shift_and_notify`: that is the
    director's «Здати за бригадира» from the control panel, one person handing
    in another person's shift. Holding it hostage to the ABSENT foreman's own
    mark would block the very button that exists because he is not there.
    """
    from services.self_attendance import may_mark_self

    if not may_mark_self(foreman):
        return
    if shift.date != today_kyiv() or shift.status == "exported":
        return
    own = await db.execute(
        select(Attendance.id)
        .where(Attendance.shift_id == shift.id, Attendance.worker_id == foreman.id)
        .limit(1)
    )
    if own.scalar_one_or_none() is not None:
        return
    # «ДФ-3», D4: a supervisor's own mark lives in the management shift, and
    # that answers for his day as much as a row in this shift does.
    if await management_row(db, foreman.id, shift.date) is not None:
        return
    raise ShiftStateError(
        "Ви не відмітили себе - відмітьте, будь ласка, свою явку і здайте зміну ще раз"
    )


async def _shift_state(db: AsyncSession, shift: Shift) -> dict:
    """The shift as the foreman panel renders it: attendance plus output.

    Read by the shift's holder, and masked as for him («Ж-15b»): below the
    stealth gate no row about a hidden person leaves here, his own statement's
    included (the roster beside it does not name them either, and the save
    spares the rows withheld here: `_upsert_attendance`), and a hidden foreman's name over
    somebody's mark or note reads «приховано».
    """
    holder = (
        (await db.execute(select(Worker).where(Worker.id == shift.foreman_id))).scalar_one_or_none()
        if shift.foreman_id is not None
        else None
    )
    mask = await stealth_mask(db, holder)
    res_all_atts = await db.execute(select(Attendance).where(Attendance.shift_id == shift.id))
    attendances = [a for a in res_all_atts.scalars().all() if not mask.hides(a.worker_id)]

    # «ДФ-3», D5: the book shows the holder's own row from where it lives. When
    # the date's management shift holds it, it comes back among this shift's
    # rows, in their shape and with its lock — unless this shift holds a locked
    # row of him, which wins (`own_shift.own_row_home`).
    held: OwnRow | None = None
    holder_id = shift.foreman_id
    if holder_id is not None and not shift.is_management:
        held = await management_row(db, holder_id, shift.date)
        if held is not None and not any(
            a.worker_id == holder_id and a.locked_at is not None for a in attendances
        ):
            attendances = [a for a in attendances if a.worker_id != holder_id] + [held.row]
    # The holder's own management row is never read back as another person's mark.
    held_id = held.row.id if held is not None else -1

    res_logs = await db.execute(select(WorkLog).where(WorkLog.shift_id == shift.id))
    # As his attendance above: a hidden person's output does not leave here either («Ж-15c»).
    work_logs = [log for log in res_logs.scalars().all() if not mask.hides(log.worker_id)]

    # Notes other foremen left on the same date — «Усі, хто відмічає» see each
    # other's comments (owner decision). A flat list keyed by worker, not a
    # field on this shift's rows: a comment must be visible even for a worker
    # this foreman has not marked yet.
    foreman_worker = aliased(Worker)
    res_others = await db.execute(
        select(
            Attendance.worker_id,
            Attendance.comment,
            Shift.foreman_id,
            foreman_worker.full_name,
            Shift.is_management,
            Attendance.edited_by_id,
            Attendance.locked_at,
        )
        .join(Shift, Attendance.shift_id == Shift.id)
        # Outer join (invariant 3): a deleted foreman's note must still show.
        .outerjoin(foreman_worker, Shift.foreman_id == foreman_worker.id)
        .where(
            Shift.date == shift.date,
            Attendance.shift_id != shift.id,
            Attendance.id != held_id,
            Attendance.comment.isnot(None),
        )
    )
    others_comments = [
        {
            "worker_id": wid,
            # «ДФ-3», D6: a person's own mark in the management shift says so.
            "foreman_name": mark_source_label(
                mask.author(name, author_id) or "Невідомо",
                is_management=is_management,
                worker_id=wid,
                edited_by_id=edited_by,
                locked_at=locked_at,
            ),
            "comment": comment,
        }
        for wid, comment, author_id, name, is_management, edited_by, locked_at in res_others.all()
        if wid is not None and not mask.hides(wid)
    ]

    # «Р-23»: what the other foremen of the date have already handed in about
    # the same people. Closed and exported shifts only -- a draft is not a
    # claim yet -- and never a foreman's automatic row about himself. The
    # tablet compares these with its own unsaved draft, which the server cannot
    # see; that is why this is a list and not a conflict flag.
    res_marks = await db.execute(
        select(
            Attendance.worker_id,
            Attendance.is_present,
            Attendance.hours,
            Attendance.minutes,
            Attendance.absence_reason,
            Shift.status,
            Shift.foreman_id,
            foreman_worker.full_name,
            Shift.is_management,
            Attendance.edited_by_id,
            Attendance.locked_at,
        )
        .join(Shift, Attendance.shift_id == Shift.id)
        .outerjoin(foreman_worker, Shift.foreman_id == foreman_worker.id)
        .where(
            Shift.date == shift.date,
            Attendance.shift_id != shift.id,
            Attendance.id != held_id,
            Shift.status.in_(("closed", "exported")),
            Attendance.is_auto_self.is_(False),
        )
    )
    others_marks = [
        {
            "worker_id": wid,
            "foreman_name": mark_source_label(
                mask.author(name, author_id) or "Невідомо",
                is_management=is_management,
                worker_id=wid,
                edited_by_id=edited_by,
                locked_at=locked_at,
            ),
            "shift_status": status,
            "is_present": is_present,
            "hours": hours,
            "minutes": minutes,
            "absence_reason": reason,
        }
        for (
            wid,
            is_present,
            hours,
            minutes,
            reason,
            status,
            author_id,
            name,
            is_management,
            edited_by,
            locked_at,
        ) in res_marks.all()
        if wid is not None and not mask.hides(wid)
    ]

    # «ДФ-3» C2 (P-154): a book under D9 says so, and how many untouched
    # prefills its hand-in would leave out — the tablet draws one line above the
    # button from these. A foreman's book carries neither key: its payload stays
    # exactly what it was.
    decided: dict[str, bool | int] = {}
    if (
        holder_id is not None
        and not shift.is_management
        and holder is not None
        and book_hands_in_decided_only(holder)
    ):
        decided = {
            "decided_only": True,
            "undecided_count": await undecided_prefill_count(db, shift, holder_id),
        }

    return {
        "status": "success",
        "shift_id": shift.id,
        "shift_status": shift.status,
        # The panel states the handover in words -- «здана о 07:16» -- because
        # the status alone left the foreman re-reading a button to work out
        # whether the day had gone in at all.
        "submitted_at": shift.submitted_at.isoformat() if shift.submitted_at else None,
        "others_comments": others_comments,
        "others_marks": others_marks,
        "attendances": [
            {
                "id": a.id,
                "worker_id": a.worker_id,
                "is_present": a.is_present,
                "hours": a.hours,
                "minutes": getattr(a, "minutes", 0),
                "absence_reason": getattr(a, "absence_reason", None),
                "comment": getattr(a, "comment", None),
                # Locked by the director's «Перезаписати явку»: this row is the
                # settled answer, the tablet's next autosave will not overwrite
                # it (the ON CONFLICT clause refuses), and the panel shows it
                # read-only rather than letting a foreman fight a WHERE clause
                # he cannot see.
                "locked_at": a.locked_at.isoformat() if a.locked_at else None,
            }
            for a in attendances
        ],
        "work_logs": [
            {
                "id": log.id,
                "worker_id": log.worker_id,
                "order_id": log.order_id,
                "battery_name": getattr(log, "battery_name", "Невідомо"),
                "task_type": log.task_type.value
                if hasattr(log.task_type, "value")
                else log.task_type,
                "amount": log.amount,
                "time_period": getattr(log, "time_period", "MORNING"),
                "is_defect": getattr(log, "is_defect", False),
                "defect_reason": getattr(log, "defect_reason", None),
                "defect_stage": getattr(log, "defect_stage", None),
            }
            for log in work_logs
        ],
        **decided,
    }


def _constraint_of(exc: IntegrityError) -> str | None:
    """The constraint psycopg names on an integrity error, or None."""
    return getattr(getattr(exc.orig, "diag", None), "constraint_name", None)


async def get_or_create_shift(worker_code: str, db: AsyncSession) -> dict:
    res = await db.execute(select(Worker).where(Worker.unique_code == worker_code))
    foreman = res.scalar_one_or_none()
    if not foreman:
        raise HTTPException(status_code=403, detail="Не авторизовано")

    today = today_kyiv()
    allowed_workers = await get_allowed_workers(db, foreman)

    try:
        shift = await get_or_insert_shift(db, foreman.id, today)

        # A look never changes a shift («ДФ-1», 02.10.2026). Until then a shift
        # that was closed but never handed in -- the self-mark from the control
        # panel («Моя явка сьогодні») closes the empty shift it creates so the
        # 17:40 export can claim it -- went back to draft here and took the
        # whole roster at nine hours. Opening the panel and leaving at once then
        # hid the mark: the board, the export and the merge read closed shifts
        # only, and nothing re-closed it. A crew after a self-mark now comes
        # through the recall that exists («Відкрити зміну для бригади» →
        # `reopen_shift`), and the next GET prefills the draft it leaves.
        #
        # Only a draft takes default rows. A closed or exported shift is a
        # statement already made; a row inserted into it by a look (a worker
        # registered after the export, the next panel open) would be a claim
        # nobody made.
        if shift.status == "draft":
            # Management gets no default row (owner decision, 2026-08): a director
            # visible in every roster would otherwise be recorded present 9h in
            # every foreman's shift nobody ever touched. They reach «Явка» only
            # when someone explicitly marks them -- or, for a foreman, when his own
            # submit writes the auto-self row. Deliberately management_roles() and
            # not password_2fa_roles(): a `senior` logs in like management but is a
            # line worker in the «табель» and MUST keep the «авто-явка» default.
            #
            # And nobody gets one in their OWN shift, whatever their bundle. The
            # panel must be able to tell «has not said yet» from «said nine hours»,
            # because from 28.08.2026 it refuses to hand the shift in until the
            # person holding the tablet has answered for their own day (owner: do
            # not let them past until they have marked themselves). A default row is
            # already an answer, and a prefilled one at that. The `senior` in
            # somebody ELSE'S roster is untouched -- `w.id != foreman.id` removes
            # exactly one person from exactly one shift.
            default_rows = [
                w
                for w in allowed_workers
                if w.system_role not in management_roles() and w.id != foreman.id
            ]
            # A worker whose day a director reset stays unmarked until a person
            # marks them again — the default insert must not resurrect the row.
            if default_rows:
                tombstoned = await _reset_tombstones(db, today, {w.id for w in default_rows})
                default_rows = [w for w in default_rows if w.id not in tombstoned]
            if default_rows:
                # Insert the rows that are missing, in one statement, and let the
                # database decide what "missing" means. Reading the existing worker
                # ids and inserting the difference is a decision made from a
                # snapshot: two panels opening at once both saw the same gap and
                # both filled it, leaving one worker on the timesheet twice -- which
                # the payroll merge reads as two foremen disagreeing about them.
                await db.execute(
                    pg_insert(Attendance)
                    .values(
                        [
                            {
                                "shift_id": shift.id,
                                "worker_id": w.id,
                                # The post as of the day the row is written (H-2).
                                "spec_code": w.specialization,
                                "is_present": True,
                                "hours": 9,
                                "minutes": 0,
                            }
                            for w in default_rows
                        ]
                    )
                    .on_conflict_do_nothing(constraint="uq_attendances_shift_worker")
                )
        await db.commit()

    except Exception as e:
        await db.rollback()
        # A card merged away or removed between the roster read and this
        # insert («ДЛ-1b», P-159 R2): its default row meets the card's foreign
        # key. Not a database failure — re-raised, so `main.py`'s handler
        # answers 409 with the constraint's sentence (A2) and the next open
        # reads a roster without the card.
        if isinstance(e, IntegrityError) and _constraint_of(e) == "attendances_worker_id_fkey":
            raise
        logger.error(f"[БД] Помилка створення зміни: {e}\n{traceback.format_exc()}")
        raise HTTPException(status_code=500, detail="КРИТИЧНА ПОМИЛКА БАЗИ ДАНИХ")

    return await _shift_state(db, shift)


async def close_shift_and_notify(
    shift_id: int, db: AsyncSession, background_tasks, actor: Worker | None = None
) -> dict[str, int] | None:
    """
    Submits a shift: draft -> closed, then tells everyone who needs to know.

    Returns `{"handed_in", "left_out"}` for a book that hands in only decided
    rows («ДФ-3» D9, P-154 C2) — how many rows of other people went in and how
    many untouched prefills did not — and None for every other book, whose
    answer stays what it was.

    `actor` is whoever pressed the button. It is None on the foreman's own
    path (the tablet submits its own day), and the supervisor's Worker row
    when the shift is submitted for him from the control panel -- a dead
    tablet, or a foreman who went home with the day half-entered.

    That second case is not the same action as a foreman handing in his own
    shift: it is management writing into another person's timesheet, and that
    timesheet feeds payroll. So it is named in the journal, and the foreman is
    told in Telegram that his day went in and who sent it -- his one chance to
    catch a mistake before the 17:40 export.
    """
    res = await db.execute(select(Shift).where(Shift.id == shift_id))
    shift = res.scalar_one_or_none()
    if not shift:
        raise HTTPException(status_code=404, detail="Зміну не знайдено")

    # An exported shift is already part of a report on Drive. Only supervisor
    # roles get past assert_can_edit_shift with one, and "closing" it again
    # demoted the status -- after which the boot-time catch-up re-exported the
    # date as a second, partial file under the same Drive filename.
    if shift.status == "exported":
        raise ShiftStateError("Зміну вже вивантажено у звіт - повторне закриття неможливе")

    now = datetime.now(KYIV_TZ)
    if shift.status in ["closed", "exported"] and shift.submitted_at:
        local_sub = (
            shift.submitted_at.astimezone(KYIV_TZ)
            if shift.submitted_at.tzinfo
            else shift.submitted_at.replace(tzinfo=ZoneInfo("UTC")).astimezone(KYIV_TZ)
        )
        if (now - local_sub).total_seconds() < 30:
            shift.submitted_at = now
            await db.commit()
            return None

    # Placed after the 30-second guard above on purpose: a double tap is one
    # submission and must not become two lines in the journal.
    on_behalf_of: str | None = None
    if actor is not None and actor.id != shift.foreman_id:
        res_o = await db.execute(select(Worker.full_name).where(Worker.id == shift.foreman_id))
        on_behalf_of = res_o.scalar_one_or_none() or f"#{shift.foreman_id}"
        db.add(
            AdminActionLog(
                admin_name=actor.full_name,
                action_type="Зміна",
                description=(
                    f"Здано зміну #{shift.id} за бригадира {on_behalf_of} "
                    f"({shift.date.strftime('%d.%m.%Y')})"
                ),
                # The foreman whose shift it is, not the hand that pressed.
                subject_worker_id=shift.foreman_id,
            )
        )

    # «ДФ-3», D9: a supervisor's book hands in only the rows somebody decided.
    # The panel prefilled every person at 9 hours on a look; handed in as they
    # stood, those prefills paid the whole roster a full day from one tap.
    # The gate is the rank alone (P-154 C1), not `own_mark_never_waits`.
    summary: dict[str, int] | None = None
    if shift.status == "draft" and shift.foreman_id is not None:
        res_h = await db.execute(select(Worker).where(Worker.id == shift.foreman_id))
        holder = res_h.scalar_one_or_none()
        if holder is not None and book_hands_in_decided_only(holder):
            left_out = await drop_untouched_prefills(
                db, shift, holder.id, actor.full_name if actor is not None else holder.full_name
            )
            summary = {
                "handed_in": await others_rows_count(db, shift.id, holder.id),
                "left_out": left_out,
            }

    # Same rule as /sync-shift: submitting is the foreman's attendance.
    await _ensure_self_attendance(db, shift)

    shift.status = "closed"
    shift.submitted_at = now
    await db.commit()

    res_f = await db.execute(select(Worker).where(Worker.id == shift.foreman_id))
    foreman = res_f.scalar_one_or_none()

    # foreman.id used to be read before the None check (in the if branch below) --
    # if the foreman had been deleted, closing the shift died with an AttributeError.
    if not foreman:
        logger.warning(
            f"[ЗМІНА] Зміну {shift.id} закрито, але бригадира {shift.foreman_id} не знайдено - сповіщення пропущено"
        )
        return summary

    # The foreman pressed nothing: his day has just gone into the timesheet
    # without him, and he is the only person who can tell whether it is right.
    if on_behalf_of is not None and foreman.tg_chat_id:
        background_tasks.add_task(
            telegram_service.send_message,
            foreman.tg_chat_id,
            f"📋 <b>ВАШУ ЗМІНУ ЗДАНО</b>\n\n"
            f"Керівництво (<b>{escape_html(actor.full_name) if actor else ''}</b>) "
            f"здало ваш звіт за {shift.date.strftime('%d.%m.%Y')} замість вас.\n"
            "Якщо в даних є помилка - відкрийте Панель Бригадира, натисніть "
            "«Відкликати звіти», виправте та здайте повторно.",
        )

    # Whoever may see everybody's attendance and output — which is exactly who
    # a submitted shift concerns. It used to be the literal list
    # ["sub_admin", "super_admin"], which left out HR (the owner's ask,
    # 21.08.2026), the DIRECTOR, and every bundle a director builds at runtime.
    #
    # «К-N17»: the right still says who MAY be told; the filter removes whoever
    # asked not to be. This is the notice the owner named as the noise source.
    other_admins = await filter_workers(
        db,
        "shift_submitted",
        await workers_with_permission(db, Permission.VIEW_ALL_LOGS, exclude_id=foreman.id),
    )

    if other_admins:
        background_tasks.add_task(
            notify_admins_about_shift,
            foreman.full_name,
            shift.id,
            shift.submitted_at,
            list(other_admins),
        )
    return summary


async def reopen_shift(
    db: AsyncSession, shift_id: int, current_user: Worker, background_tasks
) -> None:
    """
    «Відкликати звіти»: returns a submitted shift to draft.

    The HTTP twin of the bot's "reject report" button (auth_bot.py), with the
    same state rules for a closed shift; a draft has nothing to recall.
    submitted_at is deliberately KEPT (bot parity) -- the merge orders records
    by it, and the next submit overwrites it anyway.

    An *exported* shift may be recalled by its own foreman only (owner
    decision): the figures have already reached payroll, and if the person who
    submitted them notices a mistake there has to be a way back that is not a
    hand-written UPDATE in the database. Supervisors get no such shortcut here
    -- an exported day belongs to a file on Drive, and unlocking one shift of
    it from the outside would leave the rest of the day frozen and the file
    half-true. That is what the director's whole-day unlock is for.

    Recalling an exported shift stamps reopened_at, which keeps the hourly
    catch-up off the date until somebody deliberately re-exports it.

    assert_can_edit_shift is NOT reused here: it raises for an owner on a
    closed shift, but reopening one's own closed shift is exactly the point.
    """
    res = await db.execute(select(Shift).where(Shift.id == shift_id))
    shift = res.scalar_one_or_none()
    if not shift:
        raise HTTPException(status_code=404, detail="Зміну не знайдено")

    is_owner = shift.foreman_id == current_user.id
    if current_user.system_role not in supervisor_roles() and not is_owner:
        raise HTTPException(status_code=403, detail="Це зміна іншого бригадира")

    was_exported = shift.status == "exported"
    if was_exported and not is_owner:
        raise ShiftStateError(
            "Зміну вже вивантажено у звіт - відкликати може лише її бригадир. "
            "Розблокуйте день цілком у панелі керівника"
        )
    if shift.status == "draft":
        raise ShiftStateError("Зміну ще не здано - відкликати нічого")

    # Closed and never handed in is the self-mark's shift («ДФ-1»): nothing was
    # submitted, so «Відкликано звіт» would name a report nobody wrote. This is
    # the door a crew takes into a day the holder has already marked himself.
    self_marked_only = not was_exported and shift.submitted_at is None
    # «ДФ-3», D3: read before the status moves — once the shift is a draft the
    # question would no longer see the export this very shift belonged to.
    from services.exported_day import day_is_exported

    day_exported = await day_is_exported(db, shift.date)
    shift.status = "draft"
    if was_exported:
        shift.reopened_at = now_kyiv()
    if was_exported:
        description = (
            f"Відкликано вивантажений звіт (зміна #{shift.id}) у чернетку - "
            f"потрібна корекція за {shift.date.strftime('%d.%m.%Y')}"
        )
    elif self_marked_only:
        description = f"Відкрито зміну для бригади після власної відмітки (зміна #{shift.id})"
    else:
        description = f"Відкликано звіт (зміна #{shift.id}) у чернетку"
    db.add(
        AdminActionLog(
            admin_name=current_user.full_name,
            action_type="Зміна",
            description=description,
            # The shift's holder: himself on his own recall, or whose report it was.
            subject_worker_id=shift.foreman_id,
        )
    )
    # «ДФ-3», D2 (4): a supervisor's own manual row leaves the shift that has
    # just become a draft, so his day stays counted while the crew's marks wait.
    # Never on an exported day (D3): the recall of an exported shift moves
    # nothing, its rows wait for the deliberate re-export together.
    if shift.foreman_id is not None and not day_exported:
        holder = (
            await db.execute(select(Worker).where(Worker.id == shift.foreman_id))
        ).scalar_one_or_none()
        if holder is not None:
            await move_own_row_on_reopen(db, holder, shift, current_user.full_name)
    await db.commit()

    # The owner recalling his own shift is looking at the panel; a reopen by
    # management must reach the foreman in Telegram, or he never learns his
    # day needs resubmitting and the 17:40 export sails past the draft.
    if shift.foreman_id and not is_owner:
        res_f = await db.execute(select(Worker).where(Worker.id == shift.foreman_id))
        foreman = res_f.scalar_one_or_none()
        if foreman and foreman.tg_chat_id:
            background_tasks.add_task(
                telegram_service.send_message,
                foreman.tg_chat_id,
                f"⚠️ <b>УВАГА!</b>\n\nКерівництво (<b>{escape_html(current_user.full_name)}</b>) "
                f"відкликало ваш звіт за {shift.date.strftime('%d.%m.%Y')}!\n"
                "Він знову переведений у статус <b>Чернетка</b>. Будь ласка, "
                "виправте дані у Панелі Бригадира та здайте звіт повторно.",
            )

    # The other direction, and the one that matters more: a foreman has just
    # pulled back figures that are already in a report on Drive and in payroll.
    # Management learns about that immediately, not when the numbers stop
    # matching at the end of the month.
    #
    # The chat ids are read here rather than inside the task: background tasks
    # run after the response, when this request's session is gone.
    if was_exported:
        res_m = await db.execute(
            # Supervisor roles, not MANAGEMENT_ROLES: that tuple includes every
            # sub_admin, and the other foremen have nothing to do with this.
            select(Worker.tg_chat_id).where(
                Worker.system_role.in_(supervisor_roles()), Worker.tg_chat_id.isnot(None)
            )
        )
        chat_ids = await filter_chat_ids(db, "shift_reopened", {row[0] for row in res_m.all()})
        if chat_ids:
            background_tasks.add_task(
                notify_chats,
                chat_ids,
                f"✏️ <b>ЗВІТ ВІДКЛИКАНО ПІСЛЯ ВИВАНТАЖЕННЯ</b>\n\n"
                f"Бригадир <b>{escape_html(current_user.full_name)}</b> відкликав свою зміну за "
                f"{shift.date.strftime('%d.%m.%Y')} - табель за цей день уже був на Google Drive.\n\n"
                f"<i>Після виправлення натисніть «Фінальне зведення дня» - буде створено "
                f"новий файл (корекцію), а попередній позначено застарілим.</i>",
            )


async def get_readonly_shift_data(shift_id: int, db: AsyncSession, reader: Worker) -> dict:
    """One shift, read only: who was marked how, and what was written down as made.

    «Ж-15b»: below the stealth gate a hidden person has no row in either list
    and a hidden foreman's name reads «приховано»; a reader's own rows stay.
    """
    res = await db.execute(select(Shift).where(Shift.id == shift_id))
    shift = res.scalar_one_or_none()
    if not shift:
        raise HTTPException(status_code=404, detail="Зміна не знайдена")

    res_f = await db.execute(select(Worker).where(Worker.id == shift.foreman_id))
    foreman = res_f.scalar_one_or_none()

    res_atts = await db.execute(select(Attendance).where(Attendance.shift_id == shift.id))
    mask = await stealth_mask(db, reader)
    attendances = [a for a in res_atts.scalars().all() if not mask.hides(a.worker_id)]

    res_logs = await db.execute(select(WorkLog).where(WorkLog.shift_id == shift.id))
    work_logs = [wl for wl in res_logs.scalars().all() if not mask.hides(wl.worker_id)]

    worker_ids = {a.worker_id for a in attendances} | {wl.worker_id for wl in work_logs}
    res_w = await db.execute(select(Worker).where(Worker.id.in_(worker_ids)))
    workers = res_w.scalars().all()
    # Keyed `int | None` because that is what is looked up in it: a row whose
    # worker was deleted carries NULL and has to miss, not fail.
    worker_map: dict[int | None, dict[str, str]] = {
        w.id: {"name": w.full_name, "role": w.specialization or w.system_role} for w in workers
    }

    return {
        "status": "success",
        "foreman_name": mask.author(foreman.full_name, foreman.id) if foreman else "Невідомо",
        "submitted_at": shift.submitted_at.isoformat() if shift.submitted_at else None,
        # Row ids travel with the payload so the frontend can key its lists on
        # something stable. Keyed by array index, React reused the wrong card
        # whenever a row was inserted above an existing one.
        "attendances": [
            {
                "id": a.id,
                "worker_name": worker_map.get(a.worker_id, {}).get("name", "Невідомо"),
                "role": worker_map.get(a.worker_id, {}).get("role", ""),
                "is_present": a.is_present,
                "hours": a.hours,
                "minutes": getattr(a, "minutes", 0),
                "absence_reason": getattr(a, "absence_reason", None),
            }
            for a in attendances
        ],
        "work_logs": [
            {
                "id": wl.id,
                "worker_name": worker_map.get(wl.worker_id, {}).get("name", "Невідомо"),
                "battery_name": getattr(wl, "battery_name", "Невідомо"),
                "task_type": wl.task_type.value if hasattr(wl.task_type, "value") else wl.task_type,
                "amount": wl.amount,
                "time_period": getattr(wl, "time_period", "MORNING"),
                "is_defect": getattr(wl, "is_defect", False),
                "defect_reason": getattr(wl, "defect_reason", None),
                "defect_stage": getattr(wl, "defect_stage", None),
            }
            for wl in work_logs
        ],
    }


async def process_complaint(
    shift_id: int, worker_code: str, text: str, db: AsyncSession, background_tasks
):
    res_c = await db.execute(select(Worker).where(Worker.unique_code == worker_code))
    complainer = res_c.scalar_one_or_none()
    if not complainer:
        raise HTTPException(status_code=403, detail="Ініціатора не знайдено")

    res_s = await db.execute(select(Shift).where(Shift.id == shift_id))
    shift = res_s.scalar_one_or_none()
    if not shift:
        raise HTTPException(status_code=404, detail="Зміну не знайдено")

    # A complaint is «our marks for this day disagree», so it only makes sense
    # from someone who worked the same day. Any shift id is an ordinary integer
    # and there was no check at all: the route was a channel for writing
    # arbitrary text into a named manager's private chat, over the plant's live
    # bot token, from any account holding SUBMIT_REPORTS.
    if shift.foreman_id == complainer.id:
        raise HTTPException(status_code=400, detail="Не можна поскаржитись на власний звіт")

    same_day = await db.execute(
        select(Shift.id).where(Shift.date == shift.date, Shift.foreman_id == complainer.id).limit(1)
    )
    if same_day.scalar_one_or_none() is None and complainer.system_role not in supervisor_roles():
        raise HTTPException(status_code=403, detail="У вас немає зміни за цю дату")

    res_a = await db.execute(select(Worker).where(Worker.id == shift.foreman_id))
    author = res_a.scalar_one_or_none()
    if not author or not author.tg_chat_id:
        raise HTTPException(status_code=400, detail="Автор звіту не має прив'язки до Telegram")

    # «К-N17»: the author may have turned this kind off. The 400 above is about
    # a chat that does not exist, which the complainer can do nothing about; a
    # mute is a choice, so the complaint is recorded and simply not announced.
    if await filter_chat_ids(db, "complaint", {author.tg_chat_id}):
        background_tasks.add_task(
            send_complaint_to_tg, author.tg_chat_id, complainer.full_name, shift.id, text
        )


UNKNOWN_BATTERY = "Невідомо"


async def _consumption_for_output(db: AsyncSession, logs) -> dict:
    """
    Material implied by a set of output rows: {material_id: quantity}.

    Accepts either WorkLog rows or the payload's WorkLogItem objects -- both carry
    `battery_name` and `amount`, and the calculation must be identical for the two
    or the before/after comparison in `_charge_shift_for_output` would compare
    quantities derived two different ways.

    A handful of queries regardless of how many rows arrive. It used to be one
    query per row plus another per component, which on a full shift's output
    was a few hundred round trips inside the request that closes the shift.

    **By the card, not by the string** («Ж-4e»). The output names its battery
    (`work_logs.battery_name` is history and is never rewritten), the bill of
    material is keyed by the card's id, and `card_ids_for_names` is the one
    bridge — the current name, or the name the card had before a rename. So a
    renamed card keeps charging its materials, and a report recorded before
    the rename and replayed after it charges what it charged the first time.
    """
    per_name: dict = {}
    for log in logs:
        name = getattr(log, "battery_name", None)
        if not name or name == UNKNOWN_BATTERY:
            continue
        per_name[name] = per_name.get(name, 0) + log.amount

    if not per_name:
        return {}

    cards = await director_batteries.card_ids_for_names(db, per_name.keys())
    per_card: dict = {}
    for name, amount in per_name.items():
        card_id = cards.get(name)
        if card_id is not None:
            per_card[card_id] = per_card.get(card_id, 0) + amount
    if not per_card:
        return {}

    # The card's needs through the one reader («Ж-10»): the typed lines plus
    # the cells line of the article.
    found = await card_needs.needs_for(db, per_card.keys())

    consumption: dict = {}
    for card_id, needs in found.items():
        for material_id, per_unit in needs.lines:
            # Decimal * int stays Decimal, so this is the same number the ledger
            # holds rather than one that happens to be within 1e-9 of it.
            quantity = per_unit * per_card[card_id]
            consumption[material_id] = consumption.get(material_id, Decimal(0)) + quantity
    return consumption


async def _charge_shift_for_output(
    db: AsyncSession, shift: Shift, logs, foreman_name: str, foreman: Worker | None = None
):
    """
    Brings the warehouse in line with what this shift has produced.

    The rule is stated as a target, not as an increment: after this runs, the
    material charged to `shift` equals the material its output implies. So the
    same report arriving twice moves nothing the second time, and a corrected
    report moves only the correction.

    That distinction is the whole point. The tablet keeps a report in IndexedDB
    and retries it every 30 seconds until the server answers, and a lost response
    is indistinguishable from a lost request -- so a report that was committed
    perfectly well comes back again. Charging the full amount per arrival drifted
    stock downwards with no matching production, and wrote a second AUTO_SPEND
    row, so the ledger corroborated the wrong figure.

    Both quantities are Decimal, which is what makes "already charged" and
    "should be charged" comparable at all. In binary floating point they were the
    same number computed two ways and did not compare equal, so an exact replay
    wrote a row for the difference -- and the code needed an epsilon to decide
    which differences were real.

    **Not while the scans write off** («У-7»): with
    `warehouse_settings.auto_spend_by_scan` on, every pack took its own
    components at its `assembled` scan, and charging the report too would take
    them twice. The book then writes one journal line instead and nothing else;
    the path stays so the switch can go back.

    **From the default warehouse, through the one writer** («Ж-4a»): the book
    names no warehouse, so the default one's shelf is charged, by
    `warehouse_ledger.apply` like every other movement, and the row names the
    foreman as its author.
    """
    if await scan_write_off.auto_spend_on(db):
        if logs:
            db.add(scan_write_off.skip_journal(shift.id, foreman_name))
        return
    already_charged: dict = {}
    rows = (
        (
            await db.execute(
                select(MaterialTransaction).where(
                    MaterialTransaction.shift_id == shift.id,
                    MaterialTransaction.tx_type == "AUTO_SPEND",
                )
            )
        )
        .scalars()
        .all()
    )
    for row in rows:
        # Stored negative (a write-off); compared as a positive quantity.
        already_charged[row.material_id] = (
            already_charged.get(row.material_id, Decimal(0)) - row.amount
        )

    should_be_charged = await _consumption_for_output(db, logs)

    material_ids = set(already_charged) | set(should_be_charged)
    if not material_ids:
        return

    try:
        warehouse_id = await warehouse_ledger.default_warehouse_id(db)
    except ValidationError:
        # No default warehouse is a schema-level impossibility today
        # (`uq_warehouses_default` plus a route that never unsets it), and
        # still not a reason to lose the shift's attendance over it.
        logger.warning("[СКЛАД] Зміна %s: основний склад не визначено - не списано", shift.id)
        return
    author = warehouse_ledger.Party(foreman.id if foreman is not None else None, foreman_name)

    for material_id in sorted(material_ids):
        delta = should_be_charged.get(material_id, Decimal(0)) - already_charged.get(
            material_id, Decimal(0)
        )
        if delta == 0:
            continue

        # A negative delta is a give-back: a corrected report claiming less output
        # than the previous one. Recorded as its own row rather than by editing the
        # original, because the ledger is an append-only financial record.
        note = "Авто-списання" if delta > 0 else "Коригування авто-списання"
        # The deduction happens in the database, in the writer: the balance
        # test sits in the UPDATE's own WHERE, so a short shelf is a refusal
        # this loop can catch rather than an IntegrityError that would abort
        # the whole transaction — and this transaction is carrying the shift's
        # attendance. Payroll must not be lost over a warehouse record. A
        # skipped write-off leaves the shift under-charged, so the next sync of
        # the same report tries again, which is the correct outcome once the
        # shelf has been restocked.
        try:
            await warehouse_ledger.apply(
                db,
                material_id=material_id,
                warehouse_id=warehouse_id,
                delta=-delta,
                tx_type="AUTO_SPEND",
                actor=author,
                shift_id=shift.id,
                comment=f"{note}. Зміна №{shift.id}, бригадир: {foreman_name}",
            )
        except (InsufficientStockError, NotFoundError) as refusal:
            logger.warning(
                "[СКЛАД] Зміна %s: матеріал %s не списано (%s) - %s",
                shift.id,
                material_id,
                delta,
                refusal,
            )


# «Ш-3» (the owner, 16.10.2026: «ничего не удаляется»): a shift its author has
# handed in is history, and a replay of the submit may no longer take rows out
# of it. The draft rule (fork f) still lets the author remove what he has not
# submitted; once he has, the correction is a supervisor's (or the director's
# day unlock), and this is what the author's replay is told.
SUBMITTED_NO_REMOVALS = "Зміну вже здано - виправлення робить керівник зміни"


def _removals_refused(shift: Shift, actor: Worker) -> bool:
    """Whether a submit replayed onto this shift may remove rows from it.

    Read before the submit stamps the shift, so it answers for the state the
    replay found. `exported` is refused for everybody — the day is a file on
    Drive, and its way back is the director's whole-day unlock. `closed` with a
    `submitted_at` is the author's handed-in shift: refused unless the replay
    is a supervisor's, who walks past `closed` on purpose
    (`assert_can_edit_shift`). `closed` WITHOUT `submitted_at` is the
    self-mark's shift («ДФ-1») — nothing was handed in, so it is still a draft.
    A replay that removes nothing — the same payload again after a lost
    response, the ordinary case — is never refused.
    """
    if shift.status == "exported":
        return True
    return (
        shift.status == "closed"
        and shift.submitted_at is not None
        and actor.system_role not in supervisor_roles()
    )


def _output_key(row) -> tuple:
    """One output row as the fields a submit writes, for the replay comparison."""
    task = row.task_type.value if hasattr(row.task_type, "value") else row.task_type
    return (
        row.worker_id,
        getattr(row, "battery_name", UNKNOWN_BATTERY),
        getattr(row, "order_id", None),
        task,
        row.amount,
        getattr(row, "time_period", "MORNING"),
        bool(getattr(row, "is_defect", False)),
        getattr(row, "defect_reason", None),
        getattr(row, "defect_stage", None),
    )


async def _own_entry_into_management(
    db: AsyncSession, shift: Shift, held: OwnRow, entry: AttendanceItem, foreman: Worker
) -> None:
    """The hand-in's entry for the holder, when the management shift holds his row.

    `closed` and unlocked: the entry updates THAT row — the replay stays
    authoritative for his own mark, as it is for the rest of the payload.
    `exported` or locked: dropped with a log line, the way a tombstoned id is
    dropped. Either way an unlocked copy of him in this shift goes, so the
    hand-in ends with exactly one row of the holder on the date. No commit.
    """
    if held.shift.status == "closed" and held.row.locked_at is None:
        # The post held on the date of the book, not today's («Х-12»).
        spec = (await posts_on(db, [foreman.id], held.shift.date))[foreman.id]
        await db.execute(
            update(Attendance)
            .where(Attendance.id == held.row.id, Attendance.locked_at.is_(None))
            .values(
                spec_code=spec,
                is_present=entry.is_present,
                hours=entry.hours if entry.is_present else 0,
                minutes=getattr(entry, "minutes", 0) if entry.is_present else 0,
                absence_reason=None if entry.is_present else getattr(entry, "absence_reason", None),
                is_auto_self=False,
                comment=(getattr(entry, "comment", None) or "").strip() or None,
                marked_at=now_kyiv(),
                edited_by_id=foreman.id,
            )
        )
        held.shift.last_activity_at = now_kyiv()
    else:
        logger.warning(
            "[SYNC] Shift %s: dropped the holder's own replayed mark - his row %s in the "
            "management shift %s is %s",
            shift.id,
            held.row.id,
            held.shift.id,
            "locked" if held.row.locked_at is not None else held.shift.status,
        )
    await take_own_rows_out(db, foreman, shift, foreman.full_name)


async def _upsert_attendance(db: AsyncSession, shift: Shift, attendances, foreman: Worker) -> int:
    """Write the payload's attendance over whatever the shift already holds.

    Returns how many default lines a book under «ДФ-3» D9 left out of the
    report (P-154 C2): in a draft, the untouched prefills removed here; on a
    closed or exported shift, the payload lines that were not written. 0 for
    every other book.

    **A submit is the whole book («Р-5», owner 20.09.2026).** It used not to be:
    the rows were upserted by `(shift_id, worker_id)` and nothing ever removed
    one, so a mark made in a first submit outlived a second submit that left the
    person out. Reopen a shift, hand in fewer people, and the first version's
    marks were still in the shift and still in the export. Whoever the payload
    does not name is now deleted from this shift, with one `AttendanceHistory`
    row each so the removal is as traceable as the mark was.

    Five kinds of row are spared, and each for a reason that is not a preference:

    - **the ones the payload was forced to omit.** Off-roster and tombstoned ids
      are dropped above rather than refused, so their absence from `by_worker`
      says nothing about what the foreman decided.
    - **the ones the book never showed** («Ж-15b»). Below the stealth gate the
      tablet's read leaves a hidden person out (`_shift_state`), so a row about
      somebody marked in the morning and hidden at noon is missing from the
      payload because the server withheld it.
    - **a day the director settled** (`locked_at`). The same rule the upsert's
      own `WHERE` carries: this panel does not rewrite an override, and deleting
      one would be the loudest form of rewriting it.
    - **the foreman's own row.** `_ensure_self_attendance` owns it and runs right
      after this function; the client filters him out of the payload, so without
      this his hours would be deleted and re-seeded at the default on every
      resubmit.
    - **an auto-self row** (`is_auto_self`). Placed for somebody by the act of
      submitting rather than by a decision about them, and never in the payload.

    A payload that lost every entry to the drops above returns before reaching
    here, deliberately: an empty book is indistinguishable from a client that
    sent nothing, and «delete every mark in the shift» is too much to infer from
    silence. Clearing a shift on purpose is «Скинути явку» and the director's own
    reset, both of which say so.
    """
    # Last entry wins if the payload names a worker twice. A queue replayed
    # from IndexedDB can carry the same worker more than once, and
    # ON CONFLICT DO UPDATE refuses to touch one row twice in a statement --
    # it would fail the whole sync, which is the shift's payroll.
    by_worker = {a.worker_id: a for a in attendances}
    if not by_worker:
        return 0
    # The same roster the two live write routes gate on through
    # assert_worker_on_roster, applied to the replay path -- which used to skip
    # it entirely. So a payload could write attendance, the thing payroll is
    # computed from, for ANY id in the plant: somebody hidden, somebody
    # archived, somebody who has not started yet, somebody outside a senior's
    # trade. The button was guarded and the queue behind it was not.
    #
    # Resolved ONCE for the whole payload rather than per worker: it is the
    # same query and the same answer for every id in the list, and asking per
    # id would turn one SELECT into fifty on the shift's slowest path.
    #
    # Dropped in silence rather than raised, exactly the way a tombstoned id is
    # dropped below and for the same reason: this endpoint IS the offline
    # queue, so an exception over one stale id would fail a whole shift's
    # replay and take every honest mark in the payload with it. An offline
    # tablet also cannot argue -- its list may simply be older than the
    # director's decision to hide or archive somebody. Logged, so that a drop
    # leaves a trace instead of being invisible.
    on_roster = {w.id for w in await get_allowed_workers(db, foreman)}
    off_roster = sorted(set(by_worker) - on_roster)
    if off_roster:
        logger.warning(
            "[SYNC] Shift %s: dropped replayed attendance for %s - not on the "
            "roster of foreman %s (hidden, archived, not started yet, or another trade)",
            shift.id,
            off_roster,
            foreman.id,
        )
        for worker_id in off_roster:
            by_worker.pop(worker_id, None)
        if not by_worker:
            return 0
    # An offline tablet cannot out-vote the director: replayed marks for a
    # worker whose day was reset are dropped, not applied. Only a live PUT
    # (upsert_attendance) clears the tombstone.
    tombstoned = await _reset_tombstones(db, shift.date, set(by_worker))
    for worker_id in tombstoned:
        by_worker.pop(worker_id, None)
    if not by_worker:
        return 0
    # «ДФ-3», D4: the hand-in never forks a second row of the holder. When the
    # date's management shift holds his own row, his entry goes there or
    # nowhere — the payload carries every entry of the book, his own included.
    if foreman.id in by_worker:
        held = await management_row(db, foreman.id, shift.date)
        if held is not None:
            await _own_entry_into_management(db, shift, held, by_worker.pop(foreman.id), foreman)
            if not by_worker:
                return 0
    # «ДФ-3», D9: a supervisor's payload is the whole book, the untouched
    # 9-hour prefills included, and the upsert below stamps an author on every
    # row it writes. So the lines nobody decided are taken out BEFORE the
    # INSERT, on every status (`own_shift.undecided_default_lines` reads the
    # server's rows): nothing of them is written, and they are spared from the
    # removal below — a replay onto a closed or exported shift inserts and
    # deletes nothing. In a draft the untouched prefills they stood for are
    # then removed by the one `_others` / `_touched` test. The gate is the
    # rank alone (P-154 C1), not `own_mark_never_waits`.
    decided_only = book_hands_in_decided_only(foreman)
    undecided: set[int] = set()
    if decided_only:
        undecided = await undecided_default_lines(db, shift, by_worker, foreman.id)
        for worker_id in undecided:
            by_worker.pop(worker_id)
        if not by_worker:
            # In a draft the caller's own drop removes the prefills and counts them.
            return 0 if shift.status == "draft" else len(undecided)
    # The posts held on the shift's date, for the whole book at once: the
    # payload never carried one, and a queue drained a day late, or a draft of
    # yesterday handed in today, is about yesterday («Х-12», H-2).
    spec_by_worker = await posts_on(db, by_worker, shift.date)
    rows = [
        {
            "shift_id": shift.id,
            "worker_id": a.worker_id,
            "spec_code": spec_by_worker.get(a.worker_id),
            "is_present": a.is_present,
            "hours": a.hours if a.is_present else 0,
            "minutes": getattr(a, "minutes", 0) if a.is_present else 0,
            "absence_reason": None if a.is_present else getattr(a, "absence_reason", None),
            # A payload mark is a person's entry -- it demotes any auto-self row
            # it lands on back to a deliberate one.
            "is_auto_self": False,
            # The replay is authoritative for its own shift, comment included —
            # the tablet's queue carries the note the foreman typed offline.
            # Other foremen's notes live in other shifts' rows, untouched here.
            "comment": (getattr(a, "comment", None) or "").strip() or None,
            # When the mark was decided, for the HR calendar's «Відмітив о …».
            # The replay's own clock, not the tablet's: a queue drained after a
            # day of no signal would otherwise stamp yesterday's marks with the
            # moment the Wi-Fi came back, and there is no honest offline time to
            # use — the payload has never carried one.
            "marked_at": now_kyiv(),
            # «Х-10»: a synced row is the foreman's answer, not a prefill — the
            # sign `services/own_shift.py` reads to leave a crew's draft alone.
            "edited_by_id": foreman.id,
        }
        for a in by_worker.values()
    ]
    stmt = pg_insert(Attendance).values(rows)
    await db.execute(
        stmt.on_conflict_do_update(
            constraint="uq_attendances_shift_worker",
            set_={
                "spec_code": stmt.excluded.spec_code,
                "is_present": stmt.excluded.is_present,
                "hours": stmt.excluded.hours,
                "minutes": stmt.excluded.minutes,
                "absence_reason": stmt.excluded.absence_reason,
                "is_auto_self": stmt.excluded.is_auto_self,
                "comment": stmt.excluded.comment,
                # DO UPDATE does not re-apply the column default, so without
                # this line a re-marked person would keep the time of the first
                # decision anybody ever made about them.
                "marked_at": stmt.excluded.marked_at,
                "edited_by_id": stmt.excluded.edited_by_id,
            },
            # A day the director locked is not this panel's to rewrite. THIS is
            # what made «Перезаписати явку в усіх бригадирів» look broken: the
            # panel autosaves, the payload still carried the foreman's own mark,
            # and the override was overwritten within seconds of being made —
            # with no error anywhere, because nothing had gone wrong.
            #
            # A WHERE on DO UPDATE, not a filter on `rows`: the lock has to be
            # checked against the row already in the table, and doing that in
            # Python is the select-then-write race invariant 8 exists to stop.
            where=Attendance.locked_at.is_(None),
        )
    )

    left_out = len(undecided) if shift.status != "draft" else 0
    if decided_only and shift.status == "draft":
        left_out = await drop_untouched_prefills(db, shift, foreman.id, foreman.full_name)

    unseen = (await stealth_mask(db, foreman)).ids
    await _delete_rows_the_payload_left_out(
        db,
        shift,
        foreman,
        spared=set(by_worker) | set(off_roster) | set(tombstoned) | undecided | unseen,
    )
    return left_out


async def _delete_rows_the_payload_left_out(
    db: AsyncSession, shift: Shift, foreman: Worker, *, spared: set[int]
) -> None:
    """The second half of «a submit is the whole book» — see `_upsert_attendance`.

    Separate function because the exclusions are the whole content of the rule
    and reading them in one place is the only way to check them. One SELECT to
    name whose marks are going (the history line is worth the row), then one
    DELETE with the same predicate — the select-then-write race invariant 8
    warns about cannot bite here: a row that appears between the two is one the
    DELETE simply also removes, and one that vanishes leaves a history line for a
    removal somebody else performed in the same breath, which is true either way.
    """
    doomed = (
        select(Attendance.id, Attendance.worker_id, Attendance.is_present, Attendance.hours)
        .where(
            Attendance.shift_id == shift.id,
            Attendance.locked_at.is_(None),
            Attendance.is_auto_self.is_(False),
            Attendance.worker_id != foreman.id,
            # Never empty: every early return above fires on an empty payload.
            Attendance.worker_id.notin_(spared),
        )
        .order_by(Attendance.worker_id)
    )
    rows = (await db.execute(doomed)).all()
    if not rows:
        return
    if _removals_refused(shift, foreman):
        raise ShiftStateError(SUBMITTED_NO_REMOVALS)
    worker_ids = [row.worker_id for row in rows]

    # `AdminActionLog` and not `AttendanceHistory`, for one reason that is worth
    # writing down rather than looking up later: `ck_attendance_history_action`
    # admits four literals, all of them the director's, and widening it is a
    # migration — which this batch deliberately does not carry. The per-person
    # line belongs on the dossier's attendance history and should move there
    # with the first migration of this batch; until then the plant journal has it.
    names = await db.execute(select(Worker.id, Worker.full_name).where(Worker.id.in_(worker_ids)))
    name_by_id = {row.id: row.full_name for row in names}
    listed = ", ".join(
        f"{name_by_id.get(row.worker_id, row.worker_id)} ({row.hours} год)"
        if row.is_present
        else f"{name_by_id.get(row.worker_id, row.worker_id)} (відсутній)"
        for row in rows
    )
    db.add(
        AdminActionLog(
            admin_name=foreman.full_name,
            action_type="Явка",
            description=(
                f"Повторна здача зміни #{shift.id} за {shift.date.strftime('%d.%m.%Y')}: "
                f"знято відмітки, яких немає у новій здачі - {listed}"
            ),
        )
    )
    await db.execute(delete(Attendance).where(Attendance.id.in_([row.id for row in rows])))
    logger.info(
        "[SHIFT] Shift %s: removed %s attendance row(s) absent from the resubmit by foreman %s",
        shift.id,
        len(rows),
        foreman.id,
    )


async def _replace_shift_output(db: AsyncSession, shift: Shift, work_logs, foreman: Worker):
    """Replace the shift's work logs with the payload's and settle the warehouse."""
    # The roster guard the attendance half of this endpoint now applies, applied
    # to output for the same reason and one step further in: the live route
    # gates `data.worker_id` through assert_worker_on_roster
    # (api/routers/foreman.py:316), and this replay path did not. Output is what
    # «Виробіток» counts and what the warehouse is charged for, so an unguarded
    # id here credits production to somebody the foreman may not mark at all.
    #
    # Dropped and logged rather than raised, exactly as the attendance half
    # does: the offline queue must not lose an honest shift over one stale id.
    on_roster = {w.id for w in await get_allowed_workers(db, foreman)}
    kept = [w for w in work_logs if w.worker_id in on_roster]
    dropped = sorted({w.worker_id for w in work_logs} - on_roster)
    if dropped:
        logger.warning(
            "[SYNC] Shift %s: dropped replayed output for %s - not on the roster "
            "of foreman %s (hidden, archived, not started yet, or another trade)",
            shift.id,
            dropped,
            foreman.id,
        )
    # `kept` from here on, the warehouse included: the charge is stated as a
    # target rather than an increment (invariant 7), so it has to be computed
    # from the rows that were actually written, never from the payload.
    work_logs = kept

    res_wl = await db.execute(select(WorkLog).where(WorkLog.shift_id == shift.id))
    old_logs = list(res_wl.scalars().all())
    to_write = work_logs
    if _removals_refused(shift, foreman):
        # «Ш-3»: the rows already handed in stay as they are. Every one of them
        # must be in the replay; what the replay carries beyond them is added.
        # A lost response replayed is therefore a no-op — the ids, too, stay.
        unmatched = Counter(_output_key(row) for row in old_logs)
        to_write = []
        for w in work_logs:
            key = _output_key(w)
            if unmatched[key]:
                unmatched[key] -= 1
            else:
                to_write.append(w)
        if +unmatched:
            raise ShiftStateError(SUBMITTED_NO_REMOVALS)
    else:
        for old_log in old_logs:
            await db.delete(old_log)

    # task_type arrives as an enum (WorkLogItem inherits WorkLogCreate) --
    # store .value so the column holds the same format as it does in the router.
    db.add_all(
        [
            WorkLog(
                shift_id=shift.id,
                worker_id=w.worker_id,
                battery_name=getattr(w, "battery_name", UNKNOWN_BATTERY),
                order_id=getattr(w, "order_id", None),
                task_type=w.task_type.value if hasattr(w.task_type, "value") else w.task_type,
                amount=w.amount,
                time_period=getattr(w, "time_period", "MORNING"),
                is_defect=getattr(w, "is_defect", False),
                defect_reason=getattr(w, "defect_reason", None),
                defect_stage=getattr(w, "defect_stage", None),
            )
            for w in to_write
        ]
    )
    await db.flush()

    await _charge_shift_for_output(db, shift, work_logs, foreman.full_name, foreman)


async def _notify_other_admins(db: AsyncSession, foreman: Worker, shift: Shift, background_tasks):
    """Queue the shift-submitted notice for management other than the submitter.

    The offline twin of the tail of close_shift, and it picks its audience the
    same way: by the right, not by a hand-kept list of role codes.
    """
    other_admins = await filter_workers(
        db,
        "shift_submitted",
        await workers_with_permission(db, Permission.VIEW_ALL_LOGS, exclude_id=foreman.id),
    )
    if other_admins:
        background_tasks.add_task(
            notify_admins_about_shift,
            foreman.full_name,
            shift.id,
            shift.submitted_at,
            list(other_admins),
        )


async def process_offline_sync(
    payload: SyncShiftRequest, db: AsyncSession, background_tasks, current_user: Worker
):
    # The foreman is whoever is authenticated, not whoever the request body names.
    # payload.foreman_code stays in the schema for compatibility with old drafts
    # in IndexedDB on the tablets, but no longer affects anything.
    foreman = current_user

    # The date came straight from the request body with no bound at all, so a
    # foreman could write a shift for any day in history — including one whose
    # report is already on Drive and whose numbers someone was paid from. The
    # window is generous on purpose: this endpoint IS the offline queue, and a
    # tablet that spent the weekend without wifi must still be able to replay.
    today = today_kyiv()
    if not (today - timedelta(days=SYNC_BACKDATE_DAYS) <= payload.shift_date <= today):
        raise ShiftStateError(
            f"Дата зміни поза допустимим періодом (не раніше {SYNC_BACKDATE_DAYS} днів тому "
            "і не в майбутньому)"
        )

    shift = await get_or_insert_shift(db, foreman.id, payload.shift_date)

    left_out = 0
    if payload.attendances:
        left_out = await _upsert_attendance(db, shift, payload.attendances, foreman)
    # «ДФ-3», D9: also when the payload carried no attendance or every entry
    # was dropped before the write — a no-op after `_upsert_attendance` pruned.
    # A draft only: a closed or exported shift loses nothing to a replay.
    # The gate is the rank alone (P-154 C1).
    decided_only = book_hands_in_decided_only(foreman)
    if shift.status == "draft" and decided_only:
        left_out += await drop_untouched_prefills(db, shift, foreman.id, foreman.full_name)

    # Output is replaced only by a payload that actually carries some.
    #
    # This endpoint has two callers with different intentions. A tablet that was
    # offline all shift replays the whole shift at once, and its list is
    # authoritative -- replacing is right, and appending would duplicate every row
    # on the next retry. But the ordinary close from the foreman panel sends
    # attendance and `work_logs: []`, because output went in through
    # POST /shift/{id}/log as it happened. Treating that empty list as
    # authoritative deleted every row of the shift's output, so the act of
    # closing a shift erased what the shift had produced -- and the «Виробіток»
    # sheet came out empty again, this time with the rows genuinely gone rather
    # than merely unjoined.
    if payload.work_logs:
        await _replace_shift_output(db, shift, payload.work_logs, foreman)

    # Nobody hands in a day they have not answered for. Between the payload's
    # marks and the automatic one below, which is the only window where "no row"
    # still means "was not asked" rather than "was filled in for him".
    #
    # Before the commit, so a refusal leaves the shift exactly as it was and the
    # tablet's queue can replay the same payload once the mark is there.
    await _assert_marked_self(db, shift, foreman)

    # Submitting IS the foreman's attendance -- after the payload's marks, so a
    # manual row for him (an old draft from IndexedDB, a supervisor's mark)
    # makes this a no-op rather than being overwritten.
    await _ensure_self_attendance(db, shift)

    # The status must not regress from "exported": the tablet's queue replays a
    # report whenever the response was lost, and a replay landing after the
    # 17:40 export used to demote the shift -- so the next catch-up exported the
    # date a second time. The data updates above still apply (the replay may
    # carry a correction, and the material charge is idempotent either way).
    # «ДФ-3» C2: what this book put in and what it left out, read before the
    # commit — for a book under D9 only; every other answer stays as it was.
    summary: dict[str, int] = {}
    if decided_only:
        summary = {
            "handed_in": await others_rows_count(db, shift.id, foreman.id),
            "left_out": left_out,
        }
    if shift.status != "exported":
        shift.status = "closed"
        shift.submitted_at = datetime.now(KYIV_TZ)
    # A sync is an edit too -- the offline queue may replay corrections long
    # after the panel went quiet, and the director should see the day moved.
    shift.last_activity_at = now_kyiv()
    await db.commit()

    await _notify_other_admins(db, foreman, shift, background_tasks)

    return {"status": "success", "message": "Звіт та склад успішно синхронізовано", **summary}


# ---------------------------------------------------------------------------
# Transaction ownership
#
# Routers never commit: a service function owns exactly one transaction, so a
# route reads as authorization + call + notification and a partial commit
# cannot hide in handler code. (Phase C item 2; docs/database.md.)


async def change_own_pin(
    db: AsyncSession, current_user: Worker, current_pin: str, new_pin: str, keep_session: str | None
) -> int:
    """Changes the caller's own management/senior password.

    One route for two doors («Р-10», the owner, 20.09.2026, item #15). It was
    written for the forced-change curtain a director's issued password raises,
    and until now that curtain was the only screen that reached it: somebody
    who simply wanted to change their own password had nowhere to do it. The
    card in «Мій профіль» → «Налаштування» calls this same function, because
    the alternative was a second route doing one thing on two screens.

    Two things it did not do, and now does.

    **It ends the other devices.** A password change is usually made because
    somebody might know the old one, and leaving four phones signed in on the
    old credential answers nothing. `revoke_others` is what makes the person's
    own «Пристрої» list say what happened; the `token_version` bump beside it is
    the only thing that reaches a cookie minted before that list existed — which
    is exactly the cookie a worried person cannot see. The device asking is kept
    and re-minted by the route, so changing a password never signs anybody out
    of the screen they are standing at.

    **It writes a line.** Every other password act in the plant is a «Паролі»
    row — a director changing somebody's, a director resetting one — and this
    one was silent, so the journal read as though passwords only ever moved by
    management's hand. Under the person's own name, because it is their own act.

    Returns how many other devices were ended, which is what the card says.
    """
    if current_user.system_role not in password_2fa_roles():
        raise HTTPException(status_code=403, detail="Пароль мають лише облікові записи керівництва")

    # The same verification path as login: accepts bcrypt, and a legacy value once,
    # rehashing it immediately.
    if not await verify_and_upgrade_secret(db, current_user, current_pin):
        raise HTTPException(status_code=403, detail="Поточний пароль невірний")

    if new_pin == current_pin:
        raise HTTPException(status_code=400, detail="Новий пароль має відрізнятися від поточного")
    if too_short := password_too_short(new_pin):
        raise HTTPException(status_code=400, detail=too_short)

    store_password(current_user, new_pin)
    # The one place the forced-change flag comes off. A password a director
    # issued was spoken aloud and is known to two people; this is the moment it
    # stops being the account's credential, so it is the moment the gate lifts.
    current_user.must_change_password = False

    ended = await revoke_others(db, current_user.id, keep_session, "Змінено власний пароль")
    current_user.token_version = (current_user.token_version or 0) + 1

    db.add(
        AdminActionLog(
            admin_name=current_user.full_name,
            action_type="Паролі",
            description=(
                f"Змінив власний пароль (№{current_user.unique_code}); "
                f"інших пристроїв завершено: {ended}"
            ),
            subject_worker_id=current_user.id,
        )
    )
    worker_journal.record(
        db,
        worker_id=current_user.id,
        actor_name=current_user.full_name,
        action_type="rights",
        details=PERSON_CHANGED_THE_PASSWORD,
    )
    try:
        await db.commit()
    except Exception:
        await db.rollback()
        raise
    return ended


async def _touch_shift_activity(db: AsyncSession, shift_id: int) -> None:
    """
    Stamps the shift as "being edited right now".

    The director panel turns this into «Бригадир в процесі: остання дія HH:MM».
    Piggybacks on the caller's transaction -- no commit here, the edit and its
    stamp land together or not at all.
    """
    await db.execute(update(Shift).where(Shift.id == shift_id).values(last_activity_at=now_kyiv()))


async def _own_mark_target(db: AsyncSession, shift: Shift, actor: Worker) -> int:
    """Which shift the holder's own mark from his book goes to («ДФ-3», D5).

    D2 (1) and (2) for everybody: a locked row anywhere refuses with the lock's
    sentence; a row in the date's management shift is where the mark goes — and
    once the day is exported that is refused with the shared sentence (D3).
    D2 (4) for a supervisor on a draft: the management shift, his copy out of
    the draft. Everybody else, and a day already exported, keep the old rule.
    """
    home = await own_row_home(db, actor.id, shift.date)
    if home is not None and home.row.locked_at is not None:
        raise AttendanceLockedError(ATTENDANCE_LOCKED_REFUSAL)
    if home is not None and home.shift.is_management:
        from services.exported_day import refuse_exported_day

        await refuse_exported_day(db, shift.date, actor)
        home.shift.last_activity_at = now_kyiv()
        return home.shift.id
    if shift.status == "draft":
        moved = await own_mark_out_of_draft(db, actor, shift, actor.full_name)
        if moved is not None:
            return moved.id
    return shift.id


async def upsert_attendance(
    db: AsyncSession,
    shift_id: int,
    worker_id: int,
    data,
    *,
    edited_by_id: int | None = None,
    actor: Worker | None = None,
) -> None:
    """Writes one worker's mark for one shift, idempotently, and commits.

    The foreman panel's write path. The row itself is written by
    `write_attendance_row` below, which the self-mark path shares -- one copy of
    the upsert, because a second one would be a second set of rules about
    `marked_at`, the lock and the tombstone, and they would drift.

    `edited_by_id` is whoever flipped the switch («Х-10», 29.10.2026). It is
    what tells a crew the foreman is actually marking from the nine-hour rows
    the panel prefills on a look (`services/own_shift.py`): a self-mark may
    collapse a shift of untouched prefills, never one somebody worked in.

    `actor` is whoever pressed the switch. When it is the holder marking
    himself in his own book, the row goes where his own mark lives
    (`_own_mark_target`, «ДФ-3»), which for a supervisor is never a draft.
    """
    target_id = shift_id
    if actor is not None and worker_id == actor.id:
        shift = (await db.execute(select(Shift).where(Shift.id == shift_id))).scalar_one()
        if shift.foreman_id == actor.id:
            target_id = await _own_mark_target(db, shift, actor)
    await write_attendance_row(db, target_id, worker_id, data, edited_by_id=edited_by_id)
    await _touch_shift_activity(db, shift_id)
    await db.commit()


async def mark_everybody_present(db: AsyncSession, shift_id: int, actor: Worker) -> int:
    """«Скинути явку»: every unlocked roster row present, nine hours («Р-6»).

    The ordinary morning is a full brigade, and the panel made the foreman tap
    every name for it. This is the one tap, and it is a reset rather than an
    «all present» button: it overwrites what is already on the row, so a day
    half-marked in the wrong direction is repaired by it too.

    Nine hours because that is the plant's day everywhere else the number is
    assumed — `Attendance.hours` defaults to it, the toggle seeds it and
    `_ensure_self_attendance` writes it.

    Three rows are left alone. **A locked row**, for the reason every other
    writer leaves it alone: the director has settled that person's day.
    **The foreman's own**, because «Моя явка» is his own answer and a bulk
    control must not answer it for him — the submit still refuses a day he has
    not answered, and that refusal is the point. **Nobody else**: every worker
    the roster shows him is set, marked or not, present or absent.

    Returns how many rows it wrote, which is what the screen says afterwards.
    """
    roster = [w for w in await get_allowed_workers(db, actor) if w.id != actor.id]
    if not roster:
        return 0

    locked = set(
        (
            await db.execute(
                select(Attendance.worker_id).where(
                    Attendance.shift_id == shift_id, Attendance.locked_at.isnot(None)
                )
            )
        )
        .scalars()
        .all()
    )
    shift_date = (
        await db.execute(select(Shift.date).where(Shift.id == shift_id))
    ).scalar_one_or_none()
    # The posts of the whole list in one read, not one per person («Х-12»).
    posts = await posts_on(
        db, [w.id for w in roster if w.id not in locked], shift_date or today_kyiv()
    )
    written = 0
    for worker in roster:
        if worker.id in locked:
            continue
        # Through the shared row writer rather than one bulk upsert: it is what
        # carries the tombstone rule, the `marked_at` stamp and the lock guard,
        # and a second copy of those would be a second set of rules about them.
        await write_attendance_row(
            db,
            shift_id,
            worker.id,
            SimpleNamespace(is_present=True, hours=9, minutes=0, absence_reason=None),
            edited_by_id=actor.id,
            posts=posts,
        )
        written += 1

    day = shift_date.strftime("%d.%m.%Y") if shift_date else "?"
    db.add(
        AdminActionLog(
            admin_name=actor.full_name,
            action_type="Явка",
            description=(
                f"Скинув явку за {day}: усі присутні по 9 годин - {written} осіб"
                + (f", закріплених керівництвом не чіпав: {len(locked)}" if locked else "")
            ),
        )
    )
    await _touch_shift_activity(db, shift_id)
    await db.commit()
    return written


async def clear_attendance(db: AsyncSession, shift_id: int, worker_id: int, actor: Worker) -> None:
    """Take one mark off the shift entirely, and commit («Р-5», 20.09.2026).

    The panel could mark a person present or absent and never un-mark them: the
    switch flips between the two, and every write path upserts. So a person
    marked by mistake could only be turned into an absence — a different fact,
    which the export pays out and the merge reads as a foreman's decision. The
    owner's report was the visible half of that: reopen a shift, hand in fewer
    people, and the first version's marks are still there.

    «Absent» and «not marked» are two states this screen already draws
    differently («Відсутній» against «Не відмічено»), and now both are reachable.

    Refuses exactly what the mark path refuses: a day the director has settled
    (`locked_at`) and a shift this person may not edit — the route checks the
    second before calling. A row that is not there is not an error: the button
    is one tap away from a row somebody else may have cleared a second ago, and
    «нічого не сталося» is the honest answer to «зніміть відмітку» when the mark
    is already gone.
    """
    # One statement with the lock in its WHERE, then the outcome read back —
    # the shape `lock_attendance_row` uses a few functions down, and for the
    # same reason: a director locking the day between a check and a delete
    # would otherwise slip through.
    gone = (
        await db.execute(
            delete(Attendance)
            .where(
                Attendance.shift_id == shift_id,
                Attendance.worker_id == worker_id,
                Attendance.locked_at.is_(None),
            )
            .returning(Attendance.is_present, Attendance.hours)
        )
    ).first()
    if gone is None:
        # Either there was no row, or the one there is locked. Only the second
        # is something to say, and it is the same sentence the mark path gives.
        still_there = (
            await db.execute(
                select(Attendance.locked_at).where(
                    Attendance.shift_id == shift_id, Attendance.worker_id == worker_id
                )
            )
        ).scalar_one_or_none()
        if still_there is not None:
            raise AttendanceLockedError(
                "Явку цього працівника закріпив керівник - зняти її може лише він"
            )
        return

    # See `_delete_rows_the_payload_left_out` for why this is the plant journal
    # and not `AttendanceHistory`: the latter's CHECK admits four literals, all
    # the director's, and widening it is a migration this batch does not carry.
    shift_date = (
        await db.execute(select(Shift.date).where(Shift.id == shift_id))
    ).scalar_one_or_none()
    name = (
        await db.execute(select(Worker.full_name).where(Worker.id == worker_id))
    ).scalar_one_or_none()
    was = f"{gone.hours} год" if gone.is_present else "відсутній"
    day = shift_date.strftime("%d.%m.%Y") if shift_date else "?"
    db.add(
        AdminActionLog(
            admin_name=actor.full_name,
            action_type="Явка",
            description=(
                f"Знято відмітку: {name or worker_id} за {day} (було: {was}). "
                "Людина знову «Не відмічена»"
            ),
            subject_worker_id=worker_id,
        )
    )
    await _touch_shift_activity(db, shift_id)
    await db.commit()


async def write_attendance_row(
    db: AsyncSession,
    shift_id: int,
    worker_id: int,
    data,
    *,
    edited_by_id: int | None = None,
    posts: dict[int, str | None] | None = None,
) -> None:
    """One worker's mark for one shift, written but not committed.

    Refuses a day the director locked, and says so. The replay path
    (_upsert_attendance) drops such rows in silence because an offline queue has
    nobody to tell — here there is a foreman looking at the switch he just
    flipped, and a mark that quietly springs back is the exact failure this
    whole lock was introduced to end.

    `edited_by_id` names whoever decided, when that is worth recording: the
    foreman panel leaves it alone (the shift already says whose list this is),
    and the self-mark sets it to the person themselves.

    `posts` is `day_post.posts_on` for the shift's date, when the caller
    writes a whole list and has read it once; otherwise it is read here.

    No commit and no activity stamp: the caller owns the transaction, and one
    of them writes a journal line in it (services/self_attendance.py).
    """
    # A person deciding about this worker right now beats a past reset: the
    # tombstone dies, and with it the suppression of auto rows and replays.
    shift_date = (
        await db.execute(select(Shift.date).where(Shift.id == shift_id))
    ).scalar_one_or_none()
    if shift_date is not None:
        await db.execute(
            delete(AttendanceReset).where(
                AttendanceReset.worker_id == worker_id,
                AttendanceReset.work_date == shift_date,
            )
        )

    final_hours = data.hours if data.is_present else 0
    final_minutes = data.minutes if data.is_present else 0
    final_reason = data.absence_reason if not data.is_present else None

    # The post held on the shift's date, priced as such by payroll even if the
    # person is promoted before the report is run (H-2) or before somebody
    # marks yesterday's shift («Х-12»). A caller writing a whole list asks for
    # all of it at once and passes it in.
    if posts is None or worker_id not in posts:
        posts = await posts_on(db, [worker_id], shift_date or today_kyiv())
    values = {
        "shift_id": shift_id,
        "worker_id": worker_id,
        "spec_code": posts[worker_id],
        "is_present": data.is_present,
        "hours": final_hours,
        "minutes": final_minutes,
        "absence_reason": final_reason,
        # A hand-placed mark, so any auto-self row it overwrites stops being one.
        "is_auto_self": False,
        # This is the moment the HR calendar reports as «відмічено о HH:MM».
        "marked_at": now_kyiv(),
    }
    if edited_by_id is not None:
        values["edited_by_id"] = edited_by_id
    # Schema convention: an absent comment leaves the stored note alone, so a
    # switch flip never eats it; "" clears; text sets.
    comment = getattr(data, "comment", None)
    if comment is not None:
        values["comment"] = comment.strip() or None

    # One statement, so two foremen marking the same worker at the same moment
    # cannot both find no row and both insert one. A duplicate here is not a
    # cosmetic problem: the payroll merge reads two rows for one worker as two
    # foremen disagreeing, and pays the lower of the two.
    stmt = pg_insert(Attendance).values(**values)
    set_ = {
        "spec_code": stmt.excluded.spec_code,
        "is_present": stmt.excluded.is_present,
        "hours": stmt.excluded.hours,
        "minutes": stmt.excluded.minutes,
        "absence_reason": stmt.excluded.absence_reason,
        "is_auto_self": stmt.excluded.is_auto_self,
        # DO UPDATE skips column defaults — re-marking somebody has to move the
        # stamp, or the calendar reports when they were first decided about.
        "marked_at": stmt.excluded.marked_at,
    }
    if edited_by_id is not None:
        set_["edited_by_id"] = stmt.excluded.edited_by_id
    if comment is not None:
        set_["comment"] = stmt.excluded.comment
    res = await db.execute(
        stmt.on_conflict_do_update(
            constraint="uq_attendances_shift_worker",
            set_=set_,
            where=Attendance.locked_at.is_(None),
        )
        # An explicit RETURNING, read for presence rather than trusting
        # rowcount: with the RETURNING SQLAlchemy adds implicitly, rowcount
        # counts parameter sets and reported 1 for a write the WHERE had just
        # suppressed. No row back means the conflict target matched and the lock
        # held it — which is the case this whole branch exists to catch.
        .returning(Attendance.id)
    )
    # Reading the outcome of the write rather than checking first keeps this
    # race-free: a director locking the day between a check and an update would
    # otherwise slip through in the opposite direction.
    if res.first() is None:
        raise AttendanceLockedError(ATTENDANCE_LOCKED_REFUSAL)


async def create_work_log(db: AsyncSession, shift_id: int, data) -> int:
    """Stores one output entry and returns its id."""
    # .value, not the enum itself: the column is typed String, and without this two
    # incompatible formats for the same phase ended up in the database.
    new_log = WorkLog(
        shift_id=shift_id,
        worker_id=data.worker_id,
        battery_name=data.battery_name,
        order_id=data.order_id,
        task_type=data.task_type.value,
        amount=data.amount,
        time_period=data.time_period,
        is_defect=data.is_defect,
        # Already normalised and checked against is_defect by the schema; the
        # CHECK constraint stands behind both (invariant 9).
        defect_reason=getattr(data, "defect_reason", None),
        defect_stage=getattr(data, "defect_stage", None),
    )
    db.add(new_log)
    await _touch_shift_activity(db, shift_id)
    try:
        await db.commit()
        await db.refresh(new_log)
    except Exception:
        await db.rollback()
        raise
    return new_log.id


async def remove_work_log(db: AsyncSession, log_id: int, current_user: Worker) -> None:
    """Deletes one output entry, if the caller may edit the shift it belongs to.

    A hidden person's entry is left out of the shift this caller reads, so by its
    number it is an entry nobody has («Ж-15c»).
    """
    res = await db.execute(select(WorkLog).where(WorkLog.id == log_id))
    log = res.scalar_one_or_none()
    if not log or (await stealth_mask(db, current_user)).hides(log.worker_id):
        raise HTTPException(status_code=404, detail="Запис виробітку не знайдено")

    # Permission to delete is decided by the owner of the SHIFT the row belongs to:
    # previously anyone could erase someone else's output by guessing log_id.
    # A row whose shift was deleted belongs to nobody, and it is refused here
    # rather than by `Shift.id == None` quietly rendering as IS NULL.
    if log.shift_id is None:
        raise HTTPException(status_code=404, detail="Зміну не знайдено")
    await assert_can_edit_shift(db, log.shift_id, current_user)

    await db.delete(log)
    await _touch_shift_activity(db, log.shift_id)
    try:
        await db.commit()
    except Exception:
        await db.rollback()
        raise
