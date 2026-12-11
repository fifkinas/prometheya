"""The card says who can sign in, and whose step is next («СК-52», plan P-187.2).

On 09.12.2026 an HR account could not sign in for about two hours, and her
password was reset twice, because the card told the keeper nothing: not whether
she had a password, not whether Telegram was bound, not that a lock was live,
not what the next step was or whose. One function answers it now, `standing`,
read from the columns and the door's own Redis keys; `as_payload` turns it into
the finished sentences for one reader, the way `entry_without_qr.view` builds
its own. The card composes none.

**Kinds**, tested in this order: `archived`, `no_password` (neither
`password_hash` nor `pin_code`), `needs_telegram` (no `tg_chat_id`), `ready`.
That is the management door's own order (`foreman_service.process_auth_request`
answers the missing password before the chat), and `tests/test_sign_in_standing.py`
pins the two together: the card never says «Може входити.» for an account the
door refuses, and never refuses one the door lets through.

**Roads**, only with `no_password`. The away road (`auth_service.remote_first_password`:
a partner, or a plant card holding «Вхід без QR-коду») is `code_live` (the hour
is open and `first_pw_code:{id}` exists), `code_dead` (the hour is open and the
code is gone; `first_pw_code_fails:{id}` says whether five wrong tries killed
it) or `window_shut`. The hall road is `hall_own` (a bound chat opens the
table's screen) or `hall_keeper` (no chat: a keeper's fifteen minutes).

**Locks** are a line of their own and never change the kind: the site's latest
`lockout:` and the latest `rate:` standing at its cap, from any address, under
both subjects `door_budget.clear_door_counters` walks. The minute comes from
`door_budget.lock_clock`. The bot's own lock went with its password dialog
(«СК-53»): the bot takes no password any more.

**The old chat's say** (`old_chat_holds_say`, «СК-53»): a chat a new password
or a promotion took off the card is remembered for seven days and asked first
when a bind ticket comes from another chat. The card reads it to draw
«Відключити Telegram» with no chat bound.

**«Зняти блокування»** (`lift_locks`): MANAGE_SYSTEM on the route, rank 5 and
up, never yourself, the ladder, a password account, a live lock, three a day
per person (`door_budget.MAX_LIFTS_PER_DAY`). It is `clear_door_counters`
with a journal line, a message to the bound chat and an announcement.

A keeper here is rank 5 and up holding MANAGE_SYSTEM: the person who can make
the keeper's step. Anybody else reads «Далі - керівник зміни або директор: …».
"""

from __future__ import annotations

import html
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Literal

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from core import door_budget
from core.logger import logger
from core.permissions import Permission
from core.redis_client import redis_client
from core.role_registry import password_2fa_roles
from core.security import permissions_for
from core.timeutils import as_aware, now_kyiv, to_kyiv
from database.models import AdminActionLog, Worker, WorkerSession

# Imported as a module, not by name: the autouse test fixture stubs
# `telegram_service.send_message` (invariant 26).
from services import telegram_service  # isort: skip

from services import power_watch, telegram_binding, worker_journal
from services.admin_authority import assert_can_manage, has_supervisor_authority
from services.admin_roles import NOT_A_PASSWORD_ACCOUNT
from services.auth_service import (
    FIRST_WINDOW_CODE_FAILS_PREFIX,
    FIRST_WINDOW_CODE_MAX_FAILS,
    FIRST_WINDOW_CODE_PREFIX,
    remote_first_password,
)

Kind = Literal["archived", "no_password", "needs_telegram", "ready"]
Road = Literal["code_live", "code_dead", "window_shut", "hall_own", "hall_keeper"]
Actor = Literal["keeper", "person"]

# A password set less than this long ago is «young»: the reset's confirm names it.
YOUNG_PASSWORD = timedelta(hours=24)

# --- Sentences a person reads (P-187.2, copied as written) --------------------

READY = "Може входити."
NEEDS_TELEGRAM = "Не може увійти: Telegram ще не підключено."
NO_PASSWORD = "Не може увійти: пароля ще немає."  # noqa: S105 - a sentence
CODE_LIVE = "Не може увійти: пароля ще немає. Вікно для пароля відкрите до {t}."
CODE_DEAD_BY_MISSES = (
    "Не може увійти: пароля ще немає. Код більше не діє: його п'ять разів ввели неправильно."
)
CODE_DEAD = "Не може увійти: пароля ще немає. Код більше не діє."
WINDOW_SHUT = "Не може увійти: пароля ще немає, вікно для пароля закрите."
ARCHIVED = "В архіві: вхід закрито."

STEP_NEEDS_TELEGRAM = (
    "Далі - сама людина: на сайті вводить свій номер і пароль, сайт дасть кнопку Telegram."
)
STEP_CODE_LIVE = (
    "Далі - сама людина: на сайті вводить свій номер телефону, код від вас і новий пароль."
)
STEP_CODE_DEAD = "Далі - ви: дайте новий код і прочитайте його людині."
STEP_CODE_DEAD_OTHER = "Далі - керівник зміни або директор: дає новий код і читає його людині."
STEP_WINDOW_SHUT = "Далі - ви: відкрийте вікно для пароля і прочитайте людині код."
STEP_WINDOW_SHUT_OTHER = (
    "Далі - керівник зміни або директор: відкриває вікно для пароля і читає людині код."
)
STEP_HALL_OWN = (
    "Далі - сама людина, у цеху: сканує код з екрана стола і придумує пароль. "
    "Вона не на заводі - увімкніть нижче «Вхід без QR-коду»."
)
STEP_HALL_OWN_OTHER = (
    "Далі - сама людина, у цеху: сканує код з екрана стола і придумує пароль. "
    "Вона не на заводі - «Вхід без QR-коду» вмикає керівник зміни або директор."
)
STEP_HALL_KEEPER = (
    "Далі - ви, у цеху: «Відчинити вхід без пароля на 15 хвилин». "
    "Людина не на заводі - увімкніть нижче «Вхід без QR-коду»."
)
STEP_HALL_KEEPER_OTHER = (
    "Далі - керівник зміни або директор, у цеху: відчиняє вхід без пароля на 15 хвилин. "
    "Людина не на заводі - він же вмикає «Вхід без QR-коду»."
)

FACT_PASSWORD_DATED = "Пароль: задано {date}"  # noqa: S105 - a sentence
FACT_PASSWORD = "Пароль: є"  # noqa: S105 - a sentence
FACT_TELEGRAM = "Telegram: підключено {date}"
FACT_LAST_SIGN_IN = "Останній вхід: {date}"
FACT_CODE_MISSES = "Невдалих спроб коду: {n} з 5"

LOCK_SITE_FAILS = "Є блокування входу до {t}: три невдалі спроби пароля."
LOCK_SITE_RATE = "Є блокування входу до {t}: забагато спроб за пів години."
FAILED_TODAY = "Невдалих спроб за останню добу: {n}."

RESET_WARNING_YOUNG = "Цей пароль людина задала {date}. Скидання зітре його, і вона почне спочатку."
RESET_WARNING_NEEDS_TELEGRAM = (
    "Людина вже має пароль і ще не підключила Telegram. Їй лишився один крок, "
    "скидання його не зробить."
)

LIFT_RANK_REFUSAL = "Блокування знімає керівник зміни або директор."
LIFT_SELF_REFUSAL = "Власне блокування знімає інший керівник зміни або директор."
NOTHING_TO_LIFT = "Блокування немає - знімати нічого."
LIFT_CAP_REFUSAL = (
    "Сьогодні блокування цій людині вже знімали тричі. Далі - зачекати до {t} або скинути пароль."
)
NOT_FOUND = "Співробітника не знайдено"
JOURNAL_LIFT = "Блокування входу знято"
LIFT_MESSAGE = (
    "🔓 Блокування входу знято. Це зробив: {keeper}. "
    "Якщо пароль вводили не ви - скажіть керівнику зміни."
)


@dataclass(frozen=True)
class Lock:
    """One live lock: whose door, why, and the minute it ends («15:47»)."""

    kind: Literal["site"]
    cause: Literal["fails", "rate"]
    until: str
    # How long it still has, so the latest of several is found across midnight
    # too, where «00:05» sorts before «23:50».
    left_ms: int = field(default=0, compare=False)


@dataclass(frozen=True)
class Standing:
    """What can be said about one password account's sign-in, read now."""

    kind: Kind
    road: Road | None
    locks: tuple[Lock, ...]
    failed_today: int
    code_misses: int
    password_set_at: datetime | None
    telegram_bound_at: datetime | None
    last_sign_in_at: datetime | None
    window_until: datetime | None
    # Beside the facts, what the sentences and the lift's refusal need of the
    # person: whether a password exists at all, whether an old chat still has
    # its say, and the row the ladder is asked about.
    has_password: bool = False
    old_chat_holds_say: bool = False
    worker: Worker | None = field(default=None, repr=False, compare=False)


def is_password_account(worker: Worker, role: str | None) -> bool:
    """The door's own test, and `admin_roles._assert_password_account`'s: a password + Telegram bundle."""
    return role in password_2fa_roles()


def is_keeper(viewer: Worker) -> bool:
    """Whether this reader can make the keeper's step: rank 5 and up AND MANAGE_SYSTEM."""
    return has_supervisor_authority(viewer) and Permission.MANAGE_SYSTEM in permissions_for(viewer)


def _when(moment: datetime) -> str:
    """«10.12.2026 о 14:05», Kyiv time."""
    return to_kyiv(as_aware(moment)).strftime("%d.%m.%Y о %H:%M")


def _clock(moment: datetime) -> str:
    """«14:05», Kyiv time."""
    return to_kyiv(as_aware(moment)).strftime("%H:%M")


async def _latest(pattern: str, full_seconds: int, *, at_cap: bool) -> tuple[int, str] | None:
    """The key under `pattern` that ends last, as (milliseconds left, «15:47»); None when none lives.

    A rate key counts only while it stands at its cap, as `door_budget.door_closed` reads it.
    """
    best: tuple[int, str] | None = None
    async for key in redis_client.scan_iter(match=pattern, count=500):
        if at_cap and int(await redis_client.get(key) or 0) < door_budget.MAX_DOOR_ATTEMPTS:
            continue
        left = await redis_client.pttl(key)
        if left is None or left == -2:
            continue
        left_ms = full_seconds * 1000 if left < 0 else int(left)
        until = await door_budget.lock_clock(key, full_seconds)
        if until is not None and (best is None or left_ms > best[0]):
            best = (left_ms, until)
    return best


async def read_locks(worker: Worker) -> tuple[Lock, ...]:
    """The account's live locks: the site's, from any address, under both subjects."""
    subjects: list[int | str] = [worker.id]
    if worker.unique_code and worker.unique_code.strip():
        subjects.append(door_budget.account_subject(worker.unique_code))
    fails: tuple[int, str] | None = None
    rate: tuple[int, str] | None = None
    for subject in subjects:
        found = await _latest(
            f"lockout:{subject}:*", door_budget.DOOR_LOCKOUT_SECONDS, at_cap=False
        )
        if found and (fails is None or found[0] > fails[0]):
            fails = found
        found = await _latest(
            f"rate:{subject}:*", door_budget.DOOR_ATTEMPTS_WINDOW_SECONDS, at_cap=True
        )
        if found and (rate is None or found[0] > rate[0]):
            rate = found
    locks: list[Lock] = []
    if fails:
        locks.append(Lock("site", "fails", fails[1], fails[0]))
    if rate:
        locks.append(Lock("site", "rate", rate[1], rate[0]))
    return tuple(locks)


async def standing(db: AsyncSession, worker: Worker, role: str | None) -> Standing | None:
    """The sign-in standing of one account; None for an account that does not sign in by a password.

    `role` is the bundle code the decision is read against (the card passes
    the person's own). Nothing is written.
    """
    if not is_password_account(worker, role):
        return None
    now = now_kyiv()
    has_password = bool(worker.password_hash or worker.pin_code)
    until = worker.first_password_open_until
    window_until = until if until is not None and as_aware(until) > now else None

    road: Road | None = None
    code_misses = 0
    if worker.archived_at is not None:
        kind: Kind = "archived"
    elif not has_password:
        kind = "no_password"
        code_misses = min(
            int(await redis_client.get(f"{FIRST_WINDOW_CODE_FAILS_PREFIX}{worker.id}") or 0),
            FIRST_WINDOW_CODE_MAX_FAILS,
        )
        if remote_first_password(worker, role):
            if window_until is None:
                road = "window_shut"
            elif await redis_client.exists(f"{FIRST_WINDOW_CODE_PREFIX}{worker.id}"):
                road = "code_live"
            else:
                road = "code_dead"
        else:
            road = "hall_own" if worker.tg_chat_id else "hall_keeper"
    elif not worker.tg_chat_id:
        kind = "needs_telegram"
    else:
        kind = "ready"

    last_sign_in = (
        await db.execute(
            select(func.max(WorkerSession.created_at)).where(WorkerSession.worker_id == worker.id)
        )
    ).scalar_one_or_none()
    return Standing(
        kind=kind,
        road=road,
        locks=await read_locks(worker),
        failed_today=int(await redis_client.get(f"fails:day:{worker.id}") or 0),
        code_misses=code_misses,
        password_set_at=worker.password_set_at if has_password else None,
        telegram_bound_at=worker.tg_bound_at if worker.tg_chat_id else None,
        last_sign_in_at=last_sign_in,
        window_until=window_until,
        has_password=has_password,
        old_chat_holds_say=await telegram_binding.previous_chat(worker.id) is not None,
        worker=worker,
    )


def _first_line(st: Standing) -> str:
    if st.kind == "archived":
        return ARCHIVED
    if st.kind == "ready":
        return READY
    if st.kind == "needs_telegram":
        return NEEDS_TELEGRAM
    if st.road == "code_live" and st.window_until is not None:
        return CODE_LIVE.format(t=_clock(st.window_until))
    if st.road == "code_dead":
        return CODE_DEAD_BY_MISSES if st.code_misses >= FIRST_WINDOW_CODE_MAX_FAILS else CODE_DEAD
    if st.road == "window_shut":
        return WINDOW_SHUT
    return NO_PASSWORD


def _next_step(st: Standing, keeper: bool) -> dict[str, str] | None:
    """The one next step and whose it is; the keeper's verb for a reader who is not one."""
    if st.kind == "needs_telegram":
        return {"actor": "person", "text": STEP_NEEDS_TELEGRAM}
    if st.kind != "no_password":
        return None
    steps: dict[Road, tuple[Actor, str, str]] = {
        "code_live": ("person", STEP_CODE_LIVE, STEP_CODE_LIVE),
        "code_dead": ("keeper", STEP_CODE_DEAD, STEP_CODE_DEAD_OTHER),
        "window_shut": ("keeper", STEP_WINDOW_SHUT, STEP_WINDOW_SHUT_OTHER),
        "hall_own": ("person", STEP_HALL_OWN, STEP_HALL_OWN_OTHER),
        "hall_keeper": ("keeper", STEP_HALL_KEEPER, STEP_HALL_KEEPER_OTHER),
    }
    if st.road is None:
        return None
    actor, for_keeper, for_other = steps[st.road]
    return {"actor": actor, "text": for_keeper if keeper else for_other}


def _facts(st: Standing) -> list[str]:
    """The finished rows under the two lines, in the design's order, known facts only."""
    rows: list[str] = []
    if st.has_password:
        rows.append(
            FACT_PASSWORD_DATED.format(date=_when(st.password_set_at))
            if st.password_set_at is not None
            else FACT_PASSWORD
        )
    if st.telegram_bound_at is not None:
        rows.append(FACT_TELEGRAM.format(date=_when(st.telegram_bound_at)))
    if st.last_sign_in_at is not None:
        rows.append(FACT_LAST_SIGN_IN.format(date=_when(st.last_sign_in_at)))
    if st.road in ("code_live", "code_dead") and st.code_misses > 0:
        rows.append(FACT_CODE_MISSES.format(n=st.code_misses))
    return rows


def _lock_line(lock: Lock) -> str:
    return (LOCK_SITE_FAILS if lock.cause == "fails" else LOCK_SITE_RATE).format(t=lock.until)


def _young(st: Standing) -> bool:
    return st.password_set_at is not None and now_kyiv() - as_aware(st.password_set_at) < (
        YOUNG_PASSWORD
    )


def _reset_warning(st: Standing) -> str | None:
    """The reset confirm's first sentence: what the reset would destroy."""
    if st.kind == "needs_telegram":
        return RESET_WARNING_NEEDS_TELEGRAM
    if st.kind == "ready" and _young(st) and st.password_set_at is not None:
        return RESET_WARNING_YOUNG.format(date=_when(st.password_set_at))
    return None


def _latest_until(st: Standing) -> str | None:
    """The minute the last live lock ends: until then even a lift may be waited out."""
    latest = max(st.locks, key=lambda lock: lock.left_ms, default=None)
    return latest.until if latest is not None else None


def _lift_refusal(st: Standing, viewer: Worker, lifts_left: int) -> str | None:
    """Why THIS reader cannot press «Зняти блокування», in the route's own order; None when they can."""
    if not is_keeper(viewer):
        return LIFT_RANK_REFUSAL
    if st.worker is not None and viewer.id == st.worker.id:
        return LIFT_SELF_REFUSAL
    if st.worker is not None:
        try:
            assert_can_manage(viewer, st.worker)
        except HTTPException as refused:
            return str(refused.detail)
    if st.locks and lifts_left <= 0:
        return LIFT_CAP_REFUSAL.format(t=_latest_until(st))
    return None


def as_payload(st: Standing, viewer: Worker, *, lifts_left: int) -> dict[str, Any]:
    """The finished sentences for THIS reader; the card draws them and composes none."""
    keeper = is_keeper(viewer)
    refusal = _lift_refusal(st, viewer, lifts_left)
    return {
        "kind": st.kind,
        "road": st.road,
        "line": _first_line(st),
        "next_step": _next_step(st, keeper),
        "locks": [
            {"kind": lock.kind, "cause": lock.cause, "until": lock.until, "line": _lock_line(lock)}
            for lock in st.locks
        ],
        "failed_today": st.failed_today,
        "failed_today_line": (
            FAILED_TODAY.format(n=st.failed_today) if st.locks and st.failed_today > 0 else None
        ),
        "facts": _facts(st),
        "password_set_at": st.password_set_at.isoformat() if st.password_set_at else None,
        "telegram_bound_at": st.telegram_bound_at.isoformat() if st.telegram_bound_at else None,
        "last_sign_in_at": st.last_sign_in_at.isoformat() if st.last_sign_in_at else None,
        "window_until": st.window_until.isoformat() if st.window_until else None,
        "code_misses": st.code_misses,
        "old_chat_holds_say": st.old_chat_holds_say,
        "young_password": _young(st),
        "reset_warning": _reset_warning(st),
        "lift": {
            "can": refusal is None and bool(st.locks),
            "left_today": max(lifts_left, 0),
            "refusal": refusal,
        },
    }


async def lifts_left(worker_id: int) -> int:
    """How many lifts this person may still be given today."""
    return max(door_budget.MAX_LIFTS_PER_DAY - await door_budget.lifts_today(worker_id), 0)


async def card(db: AsyncSession, worker: Worker, viewer: Worker) -> dict[str, Any] | None:
    """`sign_in` of the «Права» payload: the standing for this reader, or None."""
    st = await standing(db, worker, worker.system_role)
    if st is None:
        return None
    return as_payload(st, viewer, lifts_left=await lifts_left(worker.id))


async def lift_locks(db: AsyncSession, worker_id: int, current_user: Worker) -> dict[str, Any]:
    """`POST /admin/worker/{id}/lift-locks`: «Зняти блокування», journalled («СК-52»).

    The refusals in the brief's order: rank 5 and up (MANAGE_SYSTEM is the
    route's), never yourself, the ladder, a password account, a live lock
    (409), three a day (409). The row is locked first, so two keepers pressing
    together are ordered: the second finds the locks gone, or the day spent.

    Then the act: `clear_door_counters`, the day's count charged in one atomic
    step (a lift that happened, and only that), the «Паролі» line and the
    person's journal, one commit. After it, the bound chat is told and the
    keepers hear of it through `power_watch`; a message that fails never fails
    the lift.
    """
    worker = (
        await db.execute(select(Worker).where(Worker.id == worker_id).with_for_update())
    ).scalar_one_or_none()
    if worker is None:
        raise HTTPException(status_code=404, detail=NOT_FOUND)
    if not has_supervisor_authority(current_user):
        raise HTTPException(status_code=403, detail=LIFT_RANK_REFUSAL)
    if worker.id == current_user.id:
        raise HTTPException(status_code=400, detail=LIFT_SELF_REFUSAL)
    assert_can_manage(current_user, worker)
    st = await standing(db, worker, worker.system_role)
    if st is None:
        raise HTTPException(status_code=409, detail=NOT_A_PASSWORD_ACCOUNT)
    if not st.locks:
        raise HTTPException(status_code=409, detail=NOTHING_TO_LIFT)
    if await door_budget.lifts_today(worker.id) >= door_budget.MAX_LIFTS_PER_DAY:
        raise HTTPException(status_code=409, detail=LIFT_CAP_REFUSAL.format(t=_latest_until(st)))

    await door_budget.clear_door_counters(worker.id, worker.unique_code)
    await door_budget.count_a_lift(worker.id)
    act = f"зняв блокування входу «{worker.full_name}» (№{worker.unique_code})"
    db.add(
        AdminActionLog(
            admin_name=current_user.full_name,
            action_type="Паролі",
            description=act[0].upper() + act[1:],
        )
    )
    worker_journal.record(
        db,
        worker_id=worker.id,
        actor_name=current_user.full_name,
        action_type="rights",
        details=JOURNAL_LIFT,
    )
    await db.commit()
    await db.refresh(worker)

    logger.info(
        "[PASSWORDS] %s lifted the sign-in locks of %s", current_user.full_name, worker.unique_code
    )
    if worker.tg_chat_id:
        try:
            await telegram_service.send_message(
                worker.tg_chat_id,
                LIFT_MESSAGE.format(keeper=html.escape(current_user.full_name)),
                context="TG PASSWORD",
            )
        except Exception as e:
            logger.warning("[PASSWORDS] the lift message to %s failed: %s", worker.unique_code, e)
    await power_watch.announce(db, current_user, act)
    return {"sign_in": await card(db, worker, current_user)}
