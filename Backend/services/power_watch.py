"""New power in the system, said out loud («M2-20f», 03.10.2026).

The census of 27.09.2026 found that a new administrator appears silently: a
bundle edit, a personal grant, a promotion or a registration into a high post
writes a journal line and tells nobody. The journal is read when somebody goes
looking, which after a stolen session is too late.

Two halves, because power arrives in two shapes.

**A state that changed — the census.** Who stands at rank `POWER_RANK` or above,
and who holds one of `SENSITIVE_RIGHTS`, is recomputed by the minute pulse
(`heartbeat.pulse`) and compared with the last answer, which lives in Redis so
a restart neither forgets it nor re-announces the whole plant. A census rather
than a hook in every writer: five places assign `system_role`, three edit a
bundle and two edit a person's own rights, and the one path an alarm exists for
is the one nobody wrote — a direct database write, a migration, a script. A
census sees all of them, and the next new route as well.

Who did it is read from the journals written in the same window: the person's
own lines (`worker_journal` — registration, post, rights) and, for a bundle
edit that reaches everybody wearing it, the plant journal's «Ролі». When the
window holds neither, the message says so — a change with no journal line is a
change made around the panel, and that sentence is the most important one this
module can send.

**An act with no state to compare — sent from where it happens.** A kiosk
password set or reset, a view-as session opened, somebody else's password
changed or reset: `announce` is called by the writer, with the actor in hand.

The audience is the journal's own readers at rank 5 and above —
«Керівник зміни», «Директор», «Програміст» — hidden accounts included, because
this is an alarm and not a mailing. Never mutable (`security_admin_change`). The person who
gained the power is told too when they are among them: on a stolen session the
owner of the account is the one who knows it was not them.
"""

from __future__ import annotations

import asyncio
import html
import json
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from core.logger import logger
from core.permissions import PERMISSION_LABELS, Permission
from core.redis_client import redis_client
from core.role_registry import (
    SUPERVISOR_RANK,
    ordered_roles,
    refresh_roles,
    role_label,
    role_rank,
)
from core.timeutils import KYIV_TZ
from database.config import AsyncSessionLocal
from database.models import AdminActionLog, Worker, WorkerJournalEntry

KIND = "security_admin_change"

# Rank 4 is «Груп лідер» and «HR-менеджер»: the first rung that registers people
# and edits somebody else's card. Below it a promotion is the floor's business.
POWER_RANK = 4

# The keys only the top of the plant holds, each of which can hide or rewrite
# what the others see: the server, the devices, the journal's eraser, another
# person's screen, the label eraser and the outside partner's post.
SENSITIVE_RIGHTS: tuple[Permission, ...] = (
    Permission.MANAGE_SYSTEM,
    Permission.MANAGE_DEVICES,
    Permission.DELETE_ACTION_LOGS,
    Permission.VIEW_AS_OTHER,
    Permission.ERASE_LABELS,
    Permission.ASSIGN_EXTERNAL_POSTS,
)

CENSUS_KEY = "power_census:v1"

# The person-journal codes a change of power is written under.
PERSON_ACTIONS = ("registration", "post", "rights")
# The plant-journal type a bundle edit is written under; it names no person.
BUNDLE_ACTION = "Ролі"
JOURNAL_ACTION = "Безпека"
JOURNAL_ACTOR = "Перепис влади"

# A journal line is stamped with its transaction's `now()`, which is when the
# request STARTED; a slow request that began before the last census commits
# after it. A minute of slack keeps its line inside the window — at worst a line
# already told appears once more beside a second gain of the same person.
WINDOW_SLACK = timedelta(seconds=60)

# One message, however many people a migration touched; the rest are counted.
MAX_LISTED = 10

_background_tasks: set[asyncio.Task] = set()


@dataclass(frozen=True)
class Power:
    """What one person holds that the census watches."""

    rank: int
    rights: frozenset[str]


@dataclass(frozen=True)
class Gain:
    """What one person holds now that they did not hold at the last census."""

    worker_id: int
    rank_from: int | None
    rank_to: int | None
    rights: frozenset[str]


# ==========================================
# THE CENSUS
# ==========================================


async def power_snapshot(db: AsyncSession) -> dict[int, Power]:
    """Everybody not archived who stands at `POWER_RANK` or holds a watched right.

    The role cache is reloaded first: a bundle edited around the application is
    exactly the change this exists to see, and the cache would not know it.
    """
    await refresh_roles(db)
    holders: dict[int, set[str]] = {}
    from services.role_service import permission_predicate

    for right in SENSITIVE_RIGHTS:
        ids = (
            await db.execute(
                select(Worker.id).where(permission_predicate(right), Worker.archived_at.is_(None))
            )
        ).scalars()
        for worker_id in ids:
            holders.setdefault(worker_id, set()).add(right.value)

    high = tuple(r.code for r in ordered_roles() if r.rank >= POWER_RANK)
    rows = await db.execute(
        select(Worker.id, Worker.system_role).where(
            Worker.archived_at.is_(None),
            or_(Worker.system_role.in_(high), Worker.id.in_(list(holders))),
        )
    )
    return {
        worker_id: Power(role_rank(code), frozenset(holders.get(worker_id, ())))
        for worker_id, code in rows.all()
    }


def gains(before: dict[int, Power], after: dict[int, Power]) -> list[Gain]:
    """What is new since the last census. Pure; losing power is not news."""
    found: list[Gain] = []
    for worker_id, now in sorted(after.items()):
        was = before.get(worker_id)
        rose = now.rank >= POWER_RANK and (was is None or now.rank > was.rank)
        rights = now.rights - (was.rights if was else frozenset())
        if rose or rights:
            found.append(
                Gain(
                    worker_id=worker_id,
                    rank_from=(was.rank if was else None) if rose else None,
                    rank_to=now.rank if rose else None,
                    rights=frozenset(rights),
                )
            )
    return found


def _encode(snapshot: dict[int, Power], at: datetime) -> str:
    return json.dumps(
        {
            "at": at.isoformat(),
            "holders": {
                str(k): {"rank": v.rank, "rights": sorted(v.rights)} for k, v in snapshot.items()
            },
        }
    )


def _decode(raw: str | bytes) -> tuple[dict[int, Power], datetime]:
    data = json.loads(raw)
    snapshot = {
        int(k): Power(int(v["rank"]), frozenset(v["rights"])) for k, v in data["holders"].items()
    }
    return snapshot, datetime.fromisoformat(data["at"])


async def _attribution(
    db: AsyncSession, gained: list[Gain], since: datetime
) -> tuple[dict[int, list[str]], list[str]]:
    """The journal lines written in the window: per person, and for bundles."""
    start = since - WINDOW_SLACK
    per_person: dict[int, list[str]] = {}
    rows = await db.execute(
        select(WorkerJournalEntry)
        .where(
            WorkerJournalEntry.worker_id.in_([g.worker_id for g in gained]),
            WorkerJournalEntry.action_type.in_(PERSON_ACTIONS),
            WorkerJournalEntry.created_at >= start,
        )
        .order_by(WorkerJournalEntry.created_at)
    )
    for entry in rows.scalars():
        if entry.worker_id is not None:
            per_person.setdefault(entry.worker_id, []).append(
                f"{entry.actor_name}: {entry.details}"
            )
    bundles = [
        f"{row.admin_name}: {row.description}"
        for row in (
            await db.execute(
                select(AdminActionLog)
                .where(
                    AdminActionLog.action_type == BUNDLE_ACTION,
                    AdminActionLog.timestamp >= start,
                )
                .order_by(AdminActionLog.timestamp)
            )
        ).scalars()
    ]
    return per_person, bundles


def _what(gain: Gain) -> str:
    parts = []
    if gain.rank_to is not None:
        parts.append(f"рівень {gain.rank_to}")
    parts.extend(
        f"«{PERMISSION_LABELS.get(Permission(code), code)}»" for code in sorted(gain.rights)
    )
    return ", ".join(parts)


def _who(gain: Gain, per_person: dict[int, list[str]], bundles: list[str]) -> list[str]:
    lines = per_person.get(gain.worker_id) or bundles
    if lines:
        return lines
    return [
        "у журналі дій за цей час запису про права немає - зміну зроблено в обхід "
        "панелі (база, міграція або скрипт)"
    ]


async def compose(
    db: AsyncSession, gained: list[Gain], since: datetime, now: datetime
) -> tuple[str, list[str]]:
    """The Telegram message and one journal sentence per person."""
    people = {
        w.id: w
        for w in (
            await db.execute(select(Worker).where(Worker.id.in_([g.worker_id for g in gained])))
        ).scalars()
    }
    per_person, bundles = await _attribution(db, gained, since)
    blocks: list[str] = []
    sentences: list[str] = []
    for gain in gained:
        person = people.get(gain.worker_id)
        name = person.full_name if person else f"#{gain.worker_id}"
        post = role_label(person.system_role) if person else ""
        what = _what(gain)
        who = _who(gain, per_person, bundles)
        sentences.append(f"Нова влада: {name} ({post}) - {what}. Хто: {'; '.join(who)}")
        if len(blocks) < MAX_LISTED:
            blocks.append(
                f"• <b>{html.escape(name)}</b> ({html.escape(post)}): {html.escape(what)}\n"
                + "\n".join(f"  {html.escape(line)}" for line in who)
            )
    if len(gained) > MAX_LISTED:
        blocks.append(f"…і ще {len(gained) - MAX_LISTED}")
    window = (
        f"{since.astimezone(KYIV_TZ).strftime('%H:%M')}-{now.astimezone(KYIV_TZ).strftime('%H:%M')}"
    )
    text = (
        "<b>Нова влада в системі</b>\n\n"
        + "\n\n".join(blocks)
        + f"\n\nЗа {window}. Подробиці - «Журнал дій», розділ «{JOURNAL_ACTION}»."
    )
    return text, sentences


async def census(db: AsyncSession, now: datetime | None = None) -> list[Gain]:
    """Compare, record, tell. Returns what was new; the first look is silent.

    The first look in a fresh Redis takes the plant as it is: there is nothing
    to compare with, and announcing every director at once would teach the
    audience that this message means nothing.
    """
    now = now or datetime.now(UTC)
    after = await power_snapshot(db)
    raw = await redis_client.get(CENSUS_KEY)
    if raw is None:
        await redis_client.set(CENSUS_KEY, _encode(after, now))
        logger.info("[БЕЗПЕКА] Перепис влади: перший знімок, %s осіб", len(after))
        return []
    before, since = _decode(raw)
    gained = gains(before, after)
    if gained:
        text, sentences = await compose(db, gained, since, now)
        # `compose` writes one sentence per gain, in their order.
        for gain, sentence in zip(gained, sentences, strict=True):
            db.add(
                AdminActionLog(
                    admin_name=JOURNAL_ACTOR,
                    action_type=JOURNAL_ACTION,
                    description=sentence[:2000],
                    subject_worker_id=gain.worker_id,
                )
            )
        await db.commit()
    # Stored only after the journal lines are in: a census that dies between
    # the two finds the same gain again next minute instead of losing it.
    await redis_client.set(CENSUS_KEY, _encode(after, now))
    if gained:
        logger.warning("[БЕЗПЕКА] Нова влада: %s осіб", len(gained))
        await _send(db, text)
    return gained


async def watch_power() -> int:
    """The minute pulse's entry: its own session, never raising into the pulse."""
    async with AsyncSessionLocal() as db:
        return len(await census(db))


# ==========================================
# THE ACTS
# ==========================================


async def audience(db: AsyncSession) -> list[Worker]:
    """The journal's readers at rank 5 and above, hidden accounts included."""
    from services.role_service import workers_with_permission

    readers = await workers_with_permission(db, Permission.VIEW_ACTION_LOGS, skip_hidden=False)
    return [w for w in readers if role_rank(w.system_role) >= SUPERVISOR_RANK]


async def _send(db: AsyncSession, text: str) -> None:
    """Resolve the audience now, send detached: a Telegram retry never holds a request."""
    from services.notification_prefs import filter_chats
    from services.telegram_service import notify_chats

    chat_ids = await filter_chats(db, KIND, await audience(db))
    if not chat_ids:
        return

    async def send() -> None:
        try:
            await notify_chats(chat_ids, text)
        except Exception:
            logger.exception("[БЕЗПЕКА] Повідомлення про нову владу не надіслано")

    task = asyncio.create_task(send())
    _background_tasks.add(task)
    task.add_done_callback(_background_tasks.discard)


async def announce(db: AsyncSession, actor: Worker | None, act: str) -> None:
    """One act of power, said by the writer that did it, after its commit.

    `act` is the sentence after the actor's name, in plain text:
    «скинув пароль Іваненко І.». With no actor it is the whole sentence: a
    Telegram bound by a bind ticket («СК-53») is done by the person's own
    chat, «До запису … підключено Telegram …». Never raises: the act has
    already happened, and a message that failed must not turn it into an error
    on the screen.
    """
    stamp = datetime.now(UTC).astimezone(KYIV_TZ).strftime("%d.%m %H:%M")
    said = (
        html.escape(act) if actor is None else f"{html.escape(actor.full_name)} {html.escape(act)}"
    )
    text = f"<b>Безпека</b>\n{said}\n{stamp}. Якщо це не очікувано - «Журнал дій» і зміна паролів."
    try:
        await _send(db, text)
    except Exception:
        logger.exception("[БЕЗПЕКА] Аудиторію для повідомлення не прочитано")


async def wait_for_deliveries() -> None:
    """For tests: let the detached sends finish."""
    while _background_tasks:
        await asyncio.gather(*list(_background_tasks), return_exceptions=True)
