"""The table tablet: its heartbeat, its row on «Пристрої», its acts («Т-2b», «СК-38»).

Batch «Т» (designed 27.09.2026): the table's screen is a tablet in a locked box
running `/station/<code>` in Fully Kiosk. Nothing on the server knew a tablet:
the page holds the kiosk cookie and a socket, and a tablet that went flat or
crashed was found by walking to it. Now the page posts a beat every minute
(`TABLET_BEAT_SECONDS`) and the beat is the tablet's row -- `station_tablets`,
an upsert on the id the page knows itself by.

**What the beat cannot say.** The scanner: a wedge over OTG is a keyboard to
the page and invisible to it, so there is no tablet twin of `scanner_lost`; a
table whose scans stop is «Р-18»'s idle notice. Whether Fully holds Device Owner:
Fully's JavaScript interface has `rebootDevice()` either way and it does
nothing without the privilege, so the panel says what was asked and the
tablet's return (or not) after it is the answer.

**The two acts** -- «Перезапустити сторінку» and «Перезавантажити планшет» --
ride the beat's answer, not the socket: `notify_topic` coalesces per topic and
keeps only the last reason, so a command sent as a socket message could be
overwritten by the next scan's. The box is in process memory, one command per
tablet, the `station_commands` idiom («С-4») keyed by tablet id; the station
view carries `tablet_command_waiting` so the page, which refetches that view on
every push of its topic, beats at once instead of at the end of its minute.

**The move («СК-38», the owner 04.11.2026, plan P-62).** A third command in the
same box: «Поставити на стіл…» / «Перенести на стіл…» on the tablet's row. The
beat that takes it answers with the table, the route re-mints the kiosk cookie
bound to it (`api/routers/production.py`, as `pc_beat` does since «СК-28») and
the page writes its homed code and navigates. The refusals are the PC page's
own (`device_admin._refuse_move`), and the move is addressed to the kiosk
identity the admin saw («СК-29»): `_kids` keeps the identity of each tablet's
last beat, in memory like the box, because a tablet the refusals let through
has beaten within two and a half minutes. After a restart the row names no
identity until its next beat, and a press in that minute is refused.

**The page with no table (`record_home_beat`).** The start address of every
tablet is the bare `/station`; its beat goes to `POST /station/tablet-beat` and
its answer says which table the kiosk cookie is bound to. Bound, the row takes
that table and the page opens it. Unbound, the row reads no table, the page
says so and keeps beating, and the office sees it at once.
"""

from __future__ import annotations

import re
import secrets
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta

from sqlalchemy import case, func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from core.errors import ConflictError, NotFoundError, ValidationError
from core.logger import logger
from core.timeutils import KYIV_TZ
from database.models import AdminActionLog, StationTablet, Worker, Workplace
from services import contact_losses, pilot_meter, tablet_screen, tablet_shell

JOURNAL = "Пристрої"

# The page's interval (`useTabletBeat.ts`, TABLET_BEAT_MS). Kept in step by hand.
TABLET_BEAT_SECONDS = 60
# Two and a half beats: one missed beat (a Wi-Fi hiccup, the page reloading)
# is not «не на зв'язку» on the panel; two in a row are.
TABLET_ONLINE_WITHIN_SECONDS = 150
# «Не заряджається» once a second beat has said so: the first «not charging»
# stamps `unplugged_since`, and a beat at least this long after it confirms it.
# A cable reseated between two beats says nothing.
TABLET_UNPLUGGED_CONFIRM_SECONDS = 45
# Every tablet ever heard keeps its row until somebody forgets it; a page that
# makes a new id on every load (storage blocked) would otherwise grow the
# table without end. Three hundred is three times the hundred tables of «О-2».
TABLETS_MAX = 300
# Fully's device id is hex; the page's own is 32 hex characters. Anything
# printable and short is accepted -- the id is a key, never shown as HTML.
DEVICE_ID_RE = re.compile(r"^[A-Za-z0-9._:-]{8,64}$")
MODEL_LEN = 80
APP_LEN = 40
LABEL_LEN = 80
SCANNER_LEN = 80
# The ceiling of the SMALLINT the day's missed beats live in: a count that
# reaches it stops there instead of failing the beat that would pass it.
BEATS_MISSED_MAX = 32_767

RELOAD_PAGE = "reload_page"
REBOOT_TABLET = "reboot_tablet"
MOVE_TABLE = "move_table"
# «Т-14», P-154 D2.2: the two acts only our shell carries out, fetched by its own
# native request (`take_shell`) and never by the page's beat (`take`).
OPEN_TABLET = "open_tablet"
RETIRE_KIOSK = "retire_kiosk"
SHELL_KINDS = (OPEN_TABLET, RETIRE_KIOSK)
KINDS = (RELOAD_PAGE, REBOOT_TABLET, MOVE_TABLE, OPEN_TABLET, RETIRE_KIOSK)
# What `send` queues; the move names a table and comes through `send_move`,
# the two shell acts through `send_shell`.
ACTS = (RELOAD_PAGE, REBOOT_TABLET)
# Door 1 opens for this long (P-144 D9); the shell caps it at ten as well.
OPEN_MINUTES = 10
# The shell asks every five minutes while lit and at once on a new `shell_mark`;
# a command of the two kinds lives ten (P-154 D2.2).
SHELL_FETCH_WITHIN_SECONDS = 600
# The shell answers «Відкрити» before it opens; «Зняти кіоск» waits up to ten
# minutes for a hand on the tablet, and a minute more for the answer to travel.
SHELL_ANSWER_WITHIN_SECONDS = {OPEN_TABLET: 60, RETIRE_KIOSK: 660}
RETIRE_CARD_SECONDS = 600
# A beat comes every minute and the page beats at once on the station view's
# flag: a command nobody fetched in two and a half minutes is a tablet that
# went quiet after the send.
FETCH_WITHIN_SECONDS = 150
# The page answers before it acts; a minute after the fetch without an answer,
# the answer is not coming.
ANSWER_WITHIN_SECONDS = 60

STATE_ONLINE = "online"
STATE_OFFLINE = "offline"

NO_SUCH_TABLE = "Столу «{code}» немає - перевірте адресу сторінки столу."
BAD_DEVICE_ID = "Сторінка столу назвала себе невідомим ідентифікатором - перезавантажте її."
TOO_MANY = "Записано вже {n} планшетів - забудьте старі на «Пристрої», щоб записати новий."
NO_SUCH_TABLET = "Такого планшета немає - оновіть сторінку «Пристрої»."
UNKNOWN_KIND = "Невідома команда для планшета."
TABLET_NOT_ONLINE = (
    "Планшет «{name}» не на зв'язку - команду нікому забрати. Перевірте живлення і Wi-Fi."
)
# D2.5: a reboot is offered for our shell as for Fully; only a bare browser has no way.
TABLET_NOT_FULLY = (
    "Планшет «{name}» показує стіл у звичайному браузері - перезавантажити його з сайту "
    "неможливо. Перезапустити сторінку можна."
)
SHELL_ONLY = "Планшет «{name}» показує стіл не в оболонці «Прометея» - «{what}» уміє лише вона."
TABLET_BUSY = (
    "Попередню команду для планшета «{name}» ще не виконано - вона чекає відповіді "
    "до {until}, тоді можна надіслати нову."
)
FORGET_ONLINE = "Планшет «{name}» на зв'язку - забути можна лише той, що мовчить."
# «СК-56», P-236a D4: a retired tablet is reset next, and a reset eats the queue.
RETIRE_HOLDS_SCANS = (
    "Планшет «{name}» ще тримає скани, які не дійшли до сервера: {n}. Кіоск не знімається, "
    "поки черга не порожня - планшет відправляє її сам, дочекайтеся і спробуйте ще раз."
)
# The PC page's three refusals (`station_pages`), in the tablet's words.
MOVE_OCCUPIED = "Спершу звільніть стіл «{label}», потім переносьте планшет."
MOVE_ALREADY_THERE = "Планшет уже стоїть за столом «{label}»."
MOVE_TABLE_OFF = "Стіл «{label}» вимкнено - планшет на нього не перенести."

_WHAT = {
    RELOAD_PAGE: "Перезапустити сторінку",
    REBOOT_TABLET: "Перезавантажити планшет",
    MOVE_TABLE: "Перенести на стіл",
    OPEN_TABLET: "Відкрити планшет на 10 хвилин",
    RETIRE_KIOSK: "Зняти кіоск",
}
# What `info.screen_lock` may say (P-154 D1.3).
SCREEN_LOCK_STATES = ("none", "cleared", "stuck")


def what_of(kind: str) -> str:
    """The button's words for a kind, for a refusal that names it."""
    return _WHAT.get(kind, kind)


def _now() -> datetime:
    return datetime.now(UTC)


def _aware(moment: datetime) -> datetime:
    return moment if moment.tzinfo is not None else moment.replace(tzinfo=UTC)


def _printable(raw: str | None, limit: int) -> str:
    text = "".join(ch for ch in (raw or "") if ch.isprintable())
    return " ".join(text.split())[:limit]


def _kyiv_day(moment: datetime) -> date:
    return _aware(moment).astimezone(KYIV_TZ).date()


def day_counters(
    before: StationTablet | None, charge: int | None, now: datetime
) -> tuple[int | None, int]:
    """Today's lowest charge and missed beats after this beat («СК-4»).

    Carried from the row's last beat while it was the same Kyiv day; a beat on
    a new day -- or a tablet's first -- starts both again, so the night between
    two days is never counted as missed beats.
    """
    if before is None or _kyiv_day(before.last_seen_at) != _kyiv_day(now):
        return charge, 0
    readings = [v for v in (before.battery_min_today, charge) if v is not None]
    gap_ms = int((now - _aware(before.last_seen_at)).total_seconds() * 1000)
    missed = (before.beats_missed_today or 0) + pilot_meter.missed_in(gap_ms)
    return (min(readings) if readings else None), min(missed, BEATS_MISSED_MAX)


def _name_of(label: str, model: str, device_id: str) -> str:
    return label or model or f"Планшет {device_id[:6]}"


def tablet_name(tablet: StationTablet) -> str:
    """The name people gave it, else the model, else the start of its id."""
    return _name_of(tablet.label_uk, tablet.model, tablet.device_id)


def tablet_state(tablet: StationTablet, now: datetime | None = None) -> str:
    now = now or _now()
    if now - _aware(tablet.last_seen_at) > timedelta(seconds=TABLET_ONLINE_WITHIN_SECONDS):
        return STATE_OFFLINE
    return STATE_ONLINE


def not_charging(tablet: StationTablet) -> bool:
    """Unplugged, and said so by two beats -- the panel's «не заряджається»."""
    if tablet.plugged is not False or tablet.unplugged_since is None:
        return False
    confirmed = _aware(tablet.last_seen_at) - _aware(tablet.unplugged_since)
    return confirmed >= timedelta(seconds=TABLET_UNPLUGGED_CONFIRM_SECONDS)


# ==========================================
# THE COMMAND BOX
# ==========================================


@dataclass
class _Command:
    id: str
    tablet_id: int
    workplace_code: str
    kind: str
    sent_at: datetime
    sent_by: str
    fetched_at: datetime | None = None
    answered_at: datetime | None = None
    # sent → fetched → done | failed | declined | expired; expired and lost are
    # also read lazily, when nothing came in time.
    status: str = "sent"
    error: str = ""
    # «СК-38», the move only: where it goes, where it leaves, and the kiosk
    # identity it is addressed to («СК-29»).
    to_code: str | None = None
    to_label: str | None = None
    from_label: str | None = None
    kid: str | None = None


# tablet id -> its latest command, answered or not.
_latest: dict[int, _Command] = {}
# command id -> the tablet it was handed to, for the ack.
_issued: dict[str, int] = {}
# tablet id -> the kiosk identity of its last beat, None for a beat with no
# cookie identity at all («СК-38»). Absent: no beat since this process started.
_kids: dict[int, str | None] = {}
# tablet id -> what the shell's last beat said about a screen lock (P-154 D1.3):
# the state and when it was cleared. Kept in memory like `_kids`: the next beat
# says it again, and a restart costs one minute of the line on the row.
_locks: dict[int, tuple[str, datetime | None]] = {}
# tablet id -> what its page's last beat said of its scan outbox («СК-56»,
# P-236a): the scans it still holds, and the browser's answer to
# `navigator.storage.persisted()` (None: not said). Kept in memory like
# `_locks`; «Зняти кіоск» is refused while the count is above nought.
_held: dict[int, tuple[int, bool | None]] = {}
# A count past this is a page bug, clamped rather than refused (the «Т-6a» rule).
OUTBOX_MAX = 100_000


def _fetch_window(command: _Command) -> timedelta:
    if command.kind in SHELL_KINDS:
        return timedelta(seconds=SHELL_FETCH_WITHIN_SECONDS)
    return timedelta(seconds=FETCH_WITHIN_SECONDS)


def _answer_window(command: _Command) -> timedelta:
    return timedelta(seconds=SHELL_ANSWER_WITHIN_SECONDS.get(command.kind, ANSWER_WITHIN_SECONDS))


def busy_until(command: _Command) -> datetime:
    """The latest moment a waiting command stops holding the box: fetch, then answer.

    A shell act may hold it about twenty-one minutes (ten to be fetched, eleven
    to be answered); the refusal names that moment, not «a minute».
    """
    if command.status == "fetched" and command.fetched_at is not None:
        return command.fetched_at + _answer_window(command)
    return command.sent_at + _fetch_window(command) + _answer_window(command)


def _settle(command: _Command, now: datetime) -> _Command:
    if command.status == "sent" and now - command.sent_at > _fetch_window(command):
        command.status = "expired"
        _issued.pop(command.id, None)
    elif (
        command.status == "fetched"
        and command.fetched_at is not None
        and now - command.fetched_at > _answer_window(command)
    ):
        command.status = "lost"
        _issued.pop(command.id, None)
    return command


def status_of(tablet_id: int, now: datetime | None = None) -> dict | None:
    """The tablet's latest command as the panel draws it; None when none was sent."""
    command = _latest.get(tablet_id)
    if command is None:
        return None
    _settle(command, now or _now())
    return {
        "kind": command.kind,
        "status": command.status,
        "sent_at": command.sent_at,
        "sent_by": command.sent_by,
        "answered_at": command.answered_at,
        "error": command.error,
        "to_label": command.to_label,
        # D2.3: «Підтвердьте на самому планшеті до 14:10» -- the card lives ten
        # minutes from the moment the shell fetched the order.
        "deadline": (
            command.fetched_at + timedelta(seconds=RETIRE_CARD_SECONDS)
            if command.kind == RETIRE_KIOSK and command.fetched_at is not None
            else None
        ),
    }


def command_waiting(workplace_code: str, now: datetime | None = None) -> bool:
    """Whether a tablet at this table has a command it has not fetched yet.

    A shell act counts too, though the beat never hands it: the beat this makes
    the page send carries the new `shell_mark`, and the mark is what makes the
    shell ask for its orders at once.
    """
    now = now or _now()
    return any(
        _settle(c, now).status == "sent"
        for c in list(_latest.values())
        if c.workplace_code == workplace_code
    )


def _pending(tablet_id: int, now: datetime) -> _Command | None:
    command = _latest.get(tablet_id)
    if command is None:
        return None
    _settle(command, now)
    return command if command.status in ("sent", "fetched") else None


def take(tablet_id: int, kid: str | None = None) -> list[dict]:
    """What the beat hands the tablet: its command, once, if one is waiting.

    A move goes only to a beat under the kiosk identity it is addressed to
    («СК-29»): the beat that takes it gets its cookie re-minted. Another
    identity's beat leaves it in the box and is logged, as a PC page's is.
    """
    command = _latest.get(tablet_id)
    if command is None:
        return []
    # P-154 D2.2: the page's beat never hands a shell act and never marks it
    # fetched -- only the shell's own request does (`take_shell`).
    if command.kind in SHELL_KINDS:
        return []
    now = _now()
    _settle(command, now)
    if command.status != "sent":
        return []
    if command.kind == MOVE_TABLE and command.kid != kid:
        logger.warning(
            "[ПРИСТРОЇ] move of tablet %s is addressed to kiosk %s, a beat came from %s",
            tablet_id,
            (command.kid or "none")[:6],
            (kid or "none")[:6],
        )
        return []
    command.status = "fetched"
    command.fetched_at = now
    handed = {"id": command.id, "kind": command.kind}
    return [{**handed, "to_code": command.to_code} if command.kind == MOVE_TABLE else handed]


def take_shell(tablet_id: int, kid: str | None) -> list[dict]:
    """What the shell's own request hands it: a shell act, once, under its kiosk identity.

    Addressed like a move («СК-29»): another identity's request leaves it in the box.
    """
    command = _latest.get(tablet_id)
    if command is None or command.kind not in SHELL_KINDS:
        return []
    now = _now()
    _settle(command, now)
    if command.status != "sent":
        return []
    if command.kid != kid:
        logger.warning(
            "[ПРИСТРОЇ] %s of tablet %s is addressed to kiosk %s, the shell asked as %s",
            command.kind,
            tablet_id,
            (command.kid or "none")[:6],
            (kid or "none")[:6],
        )
        return []
    command.status = "fetched"
    command.fetched_at = now
    handed: dict = {"id": command.id, "kind": command.kind}
    if command.kind == OPEN_TABLET:
        handed["minutes"] = OPEN_MINUTES
    return [handed]


def shell_command_waiting(tablet_id: int) -> str | None:
    """The id of a shell act the shell has not fetched yet, for the `shell_mark`."""
    command = _latest.get(tablet_id)
    if command is None or command.kind not in SHELL_KINDS:
        return None
    _settle(command, _now())
    return command.id if command.status == "sent" else None


def reset() -> None:
    """For the tests: the box as a fresh process has it."""
    _latest.clear()
    _issued.clear()
    _kids.clear()
    _locks.clear()
    _held.clear()


async def _repaint() -> None:
    from services.ws_manager import manager

    await manager.notify_dashboard("devices")


async def _nudge(workplace_code: str) -> None:
    """Make the page beat now: its view now says a command waits."""
    if not workplace_code:
        return
    from services.ws_manager import manager

    await manager.notify_topic(f"station:{workplace_code}", "tablet_command")


async def _workplace_of(db: AsyncSession, tablet: StationTablet) -> Workplace | None:
    if tablet.workplace_id is None:
        return None
    return await db.get(Workplace, tablet.workplace_id)


def _where(table: Workplace | None) -> str:
    return f" (стіл «{table.label_uk}»)" if table is not None else ""


def _put_in_box(command: _Command) -> None:
    previous = _latest.get(command.tablet_id)
    if previous is not None:
        _issued.pop(previous.id, None)
    _latest[command.tablet_id] = command
    _issued[command.id] = command.tablet_id


def refuse_unless_ready(tablet: StationTablet, now: datetime | None = None) -> None:
    """The box's two refusals: a tablet that cannot take a command, one that has one."""
    name = tablet_name(tablet)
    now = now or _now()
    if tablet_state(tablet, now) != STATE_ONLINE:
        raise ConflictError(TABLET_NOT_ONLINE.format(name=name))
    waiting = _pending(tablet.id, now)
    if waiting is not None:
        until = busy_until(waiting).astimezone(KYIV_TZ).strftime("%H:%M")
        raise ConflictError(TABLET_BUSY.format(name=name, until=until))


async def send(db: AsyncSession, tablet_id: int, kind: str, actor: Worker) -> dict:
    """Queue one of the two acts for this tablet, or say why not."""
    if kind not in ACTS:
        raise ValidationError(UNKNOWN_KIND)
    tablet = await load_tablet(db, tablet_id)
    name = tablet_name(tablet)
    now = _now()
    if tablet_state(tablet, now) != STATE_ONLINE:
        raise ConflictError(TABLET_NOT_ONLINE.format(name=name))
    if (
        kind == REBOOT_TABLET
        and tablet_screen.carrier_of(tablet.app) == tablet_screen.CARRIER_BROWSER
    ):
        raise ConflictError(TABLET_NOT_FULLY.format(name=name))
    refuse_unless_ready(tablet, now)

    table = await _workplace_of(db, tablet)
    command = _Command(
        id=secrets.token_urlsafe(12),
        tablet_id=tablet.id,
        workplace_code=table.code if table is not None else "",
        kind=kind,
        sent_at=now,
        sent_by=actor.full_name,
    )
    _put_in_box(command)

    verb = "Перезапустив сторінку на планшеті" if kind == RELOAD_PAGE else "Перезавантажив планшет"
    db.add(
        AdminActionLog(
            admin_name=actor.full_name,
            action_type=JOURNAL,
            description=f"{verb} «{name}»{_where(table)}",
        )
    )
    await db.commit()
    logger.info(f"[ПРИСТРОЇ] {actor.full_name}: {_WHAT[kind]} - планшет «{name}»")
    await _nudge(command.workplace_code)
    await _repaint()
    return {"status": "sent", "kind": kind}


async def send_shell(db: AsyncSession, tablet: StationTablet, kind: str, actor: Worker) -> dict:
    """Queue «Відкрити планшет на 10 хвилин» or «Зняти кіоск» (P-154 D2.2, D2.3).

    The refusals and the kiosk identity are `device_admin.shell_act`'s; this
    puts the order in the box, addressed to the identity of the last beat.
    """
    if kind not in SHELL_KINDS:
        raise ValidationError(UNKNOWN_KIND)
    name = tablet_name(tablet)
    table = await _workplace_of(db, tablet)
    command = _Command(
        id=secrets.token_urlsafe(12),
        tablet_id=tablet.id,
        workplace_code=table.code if table is not None else "",
        kind=kind,
        sent_at=_now(),
        sent_by=actor.full_name,
        kid=_kids.get(tablet.id),
    )
    _put_in_box(command)
    description = (
        f"Відкрив планшет «{name}»{_where(table)} на {OPEN_MINUTES} хвилин"
        if kind == OPEN_TABLET
        else f"Надіслав «Зняти кіоск» на планшет «{name}»{_where(table)} - "
        "чекає підтвердження на самому планшеті"
    )
    db.add(AdminActionLog(admin_name=actor.full_name, action_type=JOURNAL, description=description))
    await db.commit()
    logger.info(f"[ПРИСТРОЇ] {actor.full_name}: {kind} - планшет {tablet.id}")
    await _nudge(command.workplace_code)
    await _repaint()
    return {"status": "sent", "kind": kind}


def known_kiosk(tablet_id: int) -> tuple[bool, str | None]:
    """Whether a beat has named this tablet's kiosk identity, and which («СК-38»)."""
    return tablet_id in _kids, _kids.get(tablet_id)


def _move_line(name: str, from_label: str | None, to_label: str | None) -> str:
    """The journal's sentence for a move that has landed."""
    if from_label is None:
        return f"Планшет «{name}» поставлено на стіл «{to_label}»"
    return f"Планшет «{name}» переставлено зі столу «{from_label}» на стіл «{to_label}»"


async def send_move(
    db: AsyncSession,
    tablet: StationTablet,
    source: Workplace | None,
    target: Workplace,
    actor: Worker,
    *,
    turned_on: bool = False,
) -> dict:
    """Queue the move the refusals have let through; the next beat takes it («СК-38»).

    The press is journaled under the person who pressed; the sentence that says
    the tablet moved is written when the page answers (`answer`), because until
    then nothing has moved. `turned_on` («Я-19» D2): the same press switched
    the target table on, and the one line says both.
    """
    name = tablet_name(tablet)
    command = _Command(
        id=secrets.token_urlsafe(12),
        tablet_id=tablet.id,
        workplace_code=source.code if source is not None else "",
        kind=MOVE_TABLE,
        sent_at=_now(),
        sent_by=actor.full_name,
        to_code=target.code,
        to_label=target.label_uk,
        from_label=source.label_uk if source is not None else None,
        kid=_kids.get(tablet.id),
    )
    _put_in_box(command)
    db.add(
        AdminActionLog(
            admin_name=actor.full_name,
            action_type=JOURNAL,
            description=(
                f"Надіслав планшет «{name}»{_where(source)} на стіл «{target.label_uk}»"
                + (" і ввімкнув цей стіл" if turned_on else "")
            ),
        )
    )
    await db.commit()
    logger.info(f"[ПРИСТРОЇ] {actor.full_name} moves tablet {tablet.id} to {target.code}")
    await _nudge(command.workplace_code)
    await _repaint()
    return {"status": "sent", "kind": MOVE_TABLE, "to_code": target.code}


async def send_swap(
    db: AsyncSession,
    moves: list[tuple[StationTablet, Workplace, Workplace, bool]],
    actor: Worker,
) -> dict:
    """Queue two moves as one («Щ-8» swap): `(tablet, from, to, turned_on)` each.

    `send_move`'s journal line per tablet, one commit for both, and only then
    both commands into the box -- a commit that fails leaves neither queued,
    so a swap never moves one tablet and strands the other. The refusals of
    both moves are the caller's, all asked before this is called.
    """
    commands = []
    for tablet, source, target, turned_on in moves:
        commands.append(
            _Command(
                id=secrets.token_urlsafe(12),
                tablet_id=tablet.id,
                workplace_code=source.code,
                kind=MOVE_TABLE,
                sent_at=_now(),
                sent_by=actor.full_name,
                to_code=target.code,
                to_label=target.label_uk,
                from_label=source.label_uk,
                kid=_kids.get(tablet.id),
            )
        )
        db.add(
            AdminActionLog(
                admin_name=actor.full_name,
                action_type=JOURNAL,
                description=(
                    f"Надіслав планшет «{tablet_name(tablet)}»{_where(source)} на стіл "
                    f"«{target.label_uk}»" + (" і ввімкнув цей стіл" if turned_on else "")
                ),
            )
        )
    await db.commit()
    for command in commands:
        _put_in_box(command)
        logger.info(
            f"[ПРИСТРОЇ] {actor.full_name} swaps tablet {command.tablet_id} to {command.to_code}"
        )
    for command in commands:
        await _nudge(command.workplace_code)
    await _repaint()
    return {"status": "sent", "kind": MOVE_TABLE, "to_codes": [c.to_code for c in commands]}


async def answer(
    db: AsyncSession, tablet: StationTablet, command_id: str, status: str, error: str
) -> bool:
    """The page says what came of it. False when it was never handed this id."""
    if _issued.get(command_id) != tablet.id:
        return False
    _issued.pop(command_id, None)
    command = _latest.get(tablet.id)
    if command is None or command.id != command_id:
        return True
    command.status = status if status in ("done", "declined", "expired") else "failed"
    command.answered_at = _now()
    command.error = _printable(error, 300)
    name = tablet_name(tablet)
    if command.status == "done":
        if command.kind == MOVE_TABLE:
            text = _move_line(name, command.from_label, command.to_label)
        elif command.kind == RELOAD_PAGE:
            text = f"Планшет «{name}»: сторінку перезапущено"
        elif command.kind == OPEN_TABLET:
            text = f"Планшет «{name}» відкрито на {OPEN_MINUTES} хвилин"
        elif command.kind == RETIRE_KIOSK:
            text = f"З планшета «{name}» знято кіоск"
        elif tablet_screen.carrier_of(tablet.app) == tablet_screen.CARRIER_SHELL:
            text = f"Планшет «{name}» перезавантажується"
        else:
            text = f"Планшет «{name}» передав команду на перезавантаження у Fully"
    elif command.status == "declined":
        text = f"На планшеті «{name}» відмовилися: «{_WHAT[command.kind]}» не виконано"
    elif command.status == "expired":
        text = f"Планшет «{name}»: час вийшов - «{_WHAT[command.kind]}» не виконано"
    else:
        text = (
            f"Планшет «{name}» не виконав «{_WHAT[command.kind]}»: "
            f"{command.error or 'без пояснення'}"
        )
    db.add(AdminActionLog(admin_name=name, action_type=JOURNAL, description=text))
    await db.commit()
    await _repaint()
    return True


# ==========================================
# THE BEAT
# ==========================================


def _battery(raw: int | None) -> int | None:
    """A charge the page could not read, or read wrong, is no charge at all."""
    if raw is None or not 0 <= raw <= 100:
        return None
    return raw


async def record_beat(
    db: AsyncSession,
    code: str,
    *,
    device_id: str,
    model: str | None,
    app: str | None,
    battery: int | None,
    plugged: bool | None,
    address: str | None,
    bursts: object = None,
    kid: str | None = None,
    screen_on: bool | None = None,
    screen_lock: str | None = None,
    screen_lock_cleared_at: int | None = None,
    dark_proven: bool | None = None,
    outbox: int = 0,
    storage_persisted: bool | None = None,
) -> tuple[dict, contact_losses.Beat]:
    """The beat of a page at a table. `kid` is the kiosk identity it came under («СК-38»).

    The page's answer, and beside it what the route hands to `contact_losses`
    once this has committed («ЗС-1a»).
    """
    if not DEVICE_ID_RE.match(device_id or ""):
        raise ValidationError(BAD_DEVICE_ID)
    table = (await db.execute(select(Workplace).where(Workplace.code == code))).scalar_one_or_none()
    if table is None:
        raise NotFoundError(NO_SUCH_TABLE.format(code=code))
    return await _record(
        db,
        table,
        device_id=device_id,
        model=model,
        app=app,
        battery=battery,
        plugged=plugged,
        address=address,
        bursts=bursts,
        kid=kid,
        screen_on=screen_on,
        screen_lock=screen_lock,
        screen_lock_cleared_at=screen_lock_cleared_at,
        dark_proven=dark_proven,
        outbox=outbox,
        storage_persisted=storage_persisted,
    )


async def record_home_beat(
    db: AsyncSession,
    bound: str | None,
    *,
    device_id: str,
    model: str | None,
    app: str | None,
    battery: int | None,
    plugged: bool | None,
    address: str | None,
    kid: str | None = None,
    screen_on: bool | None = None,
    screen_lock: str | None = None,
    screen_lock_cleared_at: int | None = None,
    dark_proven: bool | None = None,
    outbox: int = 0,
    storage_persisted: bool | None = None,
) -> tuple[dict, contact_losses.Beat]:
    """The beat of a page on the bare `/station`: the page asks where it belongs («СК-38»).

    `bound` is the table the kiosk cookie names; the answer's `bound` is that
    table while it still exists, and None for no bond or a table gone since.
    The row reads that same table, so an unbound tablet reads none.
    """
    if not DEVICE_ID_RE.match(device_id or ""):
        raise ValidationError(BAD_DEVICE_ID)
    table = (
        (await db.execute(select(Workplace).where(Workplace.code == bound))).scalar_one_or_none()
        if bound
        else None
    )
    result, beat = await _record(
        db,
        table,
        device_id=device_id,
        model=model,
        app=app,
        battery=battery,
        plugged=plugged,
        address=address,
        bursts=None,
        kid=kid,
        screen_on=screen_on,
        screen_lock=screen_lock,
        screen_lock_cleared_at=screen_lock_cleared_at,
        dark_proven=dark_proven,
        outbox=outbox,
        storage_persisted=storage_persisted,
    )
    return {**result, "bound": table.code if table is not None else None}, beat


async def _record(
    db: AsyncSession,
    table: Workplace | None,
    *,
    device_id: str,
    model: str | None,
    app: str | None,
    battery: int | None,
    plugged: bool | None,
    address: str | None,
    bursts: object,
    kid: str | None,
    screen_on: bool | None = None,
    screen_lock: str | None = None,
    screen_lock_cleared_at: int | None = None,
    dark_proven: bool | None = None,
    outbox: int = 0,
    storage_persisted: bool | None = None,
) -> tuple[dict, contact_losses.Beat]:
    """Write the tablet's row and hand it its command. One UPDATE on a quiet beat.

    The second value is the beat as `contact_losses` needs it («ЗС-1a»): what
    the tablet said before this beat, which the upsert overwrites, and now.

    `bursts` is what the page's wedge meter heard since the last beat; it goes
    to the pilot's measure (`pilot_meter`) after the row is committed, so a
    Redis hiccup never costs the tablet its row.

    «Т-13a»: `screen_on` is what the page read of its screen (NULL: it cannot
    tell). `dark_proven` is the page's own count (P-143a): true once it has
    beaten three times in a row in the dark, which stamps `dark_beat_at`; false
    (its storage lost the count) clears the stamp; nothing keeps it. One dark
    beat proves nothing. The answer carries the screen plan.
    """
    before = (
        await db.execute(select(StationTablet).where(StationTablet.device_id == device_id))
    ).scalar_one_or_none()
    if before is None:
        count = int((await db.execute(select(func.count(StationTablet.id)))).scalar_one())
        if count >= TABLETS_MAX:
            raise ConflictError(TOO_MANY.format(n=count))
    was = (
        None
        if before is None
        else (tablet_state(before), before.plugged, before.workplace_id, before.battery)
    )
    said_before = (
        contact_losses.Said()
        if before is None
        else contact_losses.Said(before.battery, before.plugged, before.screen_on)
    )
    can_darken = before is not None and tablet_screen.can_darken(before)

    now = _now()
    charge = _battery(battery)
    lowest, missed = day_counters(before, charge, now)
    insert = pg_insert(StationTablet).values(
        device_id=device_id,
        workplace_id=table.id if table is not None else None,
        model=_printable(model, MODEL_LEN),
        app=_printable(app, APP_LEN),
        battery=charge,
        plugged=plugged,
        unplugged_since=now if plugged is False else None,
        address=address[:45] if address else None,
        first_seen_at=now,
        last_seen_at=now,
        battery_min_today=lowest,
        beats_missed_today=missed,
        screen_on=screen_on,
        dark_beat_at=now if dark_proven is True else None,
    )
    # The first proven beat is the moment; the page's «not proven» takes it back;
    # a page that says nothing (our shell, a browser) leaves it as it was.
    proof: object = StationTablet.dark_beat_at
    if dark_proven is True:
        proof = func.coalesce(StationTablet.dark_beat_at, insert.excluded.dark_beat_at)
    elif dark_proven is False:
        proof = None
    stmt = insert.on_conflict_do_update(
        constraint="uq_station_tablets_device",
        set_={
            "workplace_id": insert.excluded.workplace_id,
            "model": insert.excluded.model,
            "app": insert.excluded.app,
            "battery": insert.excluded.battery,
            "plugged": insert.excluded.plugged,
            # The first «not charging» is the moment; the next ones keep it.
            "unplugged_since": case(
                (
                    insert.excluded.plugged.is_(False),
                    func.coalesce(StationTablet.unplugged_since, insert.excluded.unplugged_since),
                ),
                else_=None,
            ),
            "address": insert.excluded.address,
            "last_seen_at": insert.excluded.last_seen_at,
            "offline_notified_at": None,
            "battery_min_today": insert.excluded.battery_min_today,
            "beats_missed_today": insert.excluded.beats_missed_today,
            "screen_on": insert.excluded.screen_on,
            "dark_beat_at": proof,
        },
    ).returning(StationTablet.id, StationTablet.label_uk, StationTablet.model)
    tablet_id, label, written_model = (await db.execute(stmt)).one()
    await db.commit()
    kid_was = _kids.get(tablet_id, "")
    _kids[tablet_id] = kid
    lock_moved = _note_lock(tablet_id, screen_lock, screen_lock_cleared_at)
    held_moved = _note_held(tablet_id, outbox, storage_persisted)
    await pilot_meter.record(
        tablet_id,
        battery=charge,
        plugged=plugged,
        bursts=pilot_meter.clean_bursts(bursts, now),
        now=now,
    )

    table_id = table.id if table is not None else None
    if before is None:
        logger.info(f"[ПРИСТРОЇ] Новий планшет{_where(table)}: {device_id[:12]}")
    # The panel polls every 30 s; a push is for what changes a line on it.
    now_state = (STATE_ONLINE, plugged, table_id, charge)
    if was is None or was[:3] != now_state[:3] or kid_was != kid or lock_moved or held_moved:
        await _repaint()
    answer = {
        "tablet_id": tablet_id,
        "name": _name_of(label, written_model, device_id),
        "commands": take(tablet_id, kid),
        "kiosk_id": kid,
        "screen": tablet_screen.wire(await tablet_screen.load(db), now),
    }
    # «Т-14», P-154 D2.2: our shell is told that its orders changed, never what
    # they are -- the page carries the mark to the bridge, the shell asks itself.
    if tablet_screen.carrier_of(_printable(app, APP_LEN)) == tablet_screen.CARRIER_SHELL:
        answer["shell_mark"] = await tablet_shell.shell_mark(db, tablet_id)
    return answer, contact_losses.Beat(
        device_id=device_id,
        kind=contact_losses.TABLET,
        at=now,
        workplace_id=table_id,
        workplace_code=table.code if table is not None else "",
        can_darken=can_darken,
        before=said_before,
        now=contact_losses.Said(charge, plugged, screen_on),
    )


def _note_lock(tablet_id: int, state: str | None, cleared_ms: int | None) -> bool:
    """Keep what the shell's `info.screen_lock` said (P-154 D1.3). Returns whether it moved.

    `none`, a word the shell does not say, or no word at all (a page outside
    the shell) clears the line; `cleared_at` is read from epoch milliseconds
    and dropped when it is not a plausible moment.
    """
    was = _locks.get(tablet_id)
    if state in ("cleared", "stuck"):
        cleared_at = None
        if (
            state == "cleared"
            and isinstance(cleared_ms, int)
            and 0 < cleared_ms < 4_102_444_800_000
        ):
            cleared_at = datetime.fromtimestamp(cleared_ms / 1000, tz=UTC)
        _locks[tablet_id] = (state, cleared_at)
    else:
        _locks.pop(tablet_id, None)
    return _locks.get(tablet_id) != was


def _note_held(tablet_id: int, outbox: int, persisted: bool | None) -> bool:
    """Keep what the page said of its outbox («СК-56»). True when the row's line changes.

    The count is clamped, never refused. A push is for the queue appearing or
    emptying and for a new storage answer; a count that only moves within a
    queue waits for the panel's own 30 s poll.
    """
    count = max(0, min(OUTBOX_MAX, outbox))
    was = _held.get(tablet_id)
    _held[tablet_id] = (count, persisted)
    if was is None:
        return count > 0 or persisted is not None
    return (was[0] > 0) != (count > 0) or was[1] != persisted


def outbox_of(tablet_id: int) -> int:
    """The scans the tablet's last beat said it holds; 0 before a beat since this process started."""
    kept = _held.get(tablet_id)
    return kept[0] if kept is not None else 0


def lock_of(tablet_id: int) -> dict | None:
    """The row's `screen_lock`: `{state, cleared_at}` or None."""
    kept = _locks.get(tablet_id)
    return None if kept is None else {"state": kept[0], "cleared_at": kept[1]}


async def load_by_device(db: AsyncSession, device_id: str) -> StationTablet | None:
    if not DEVICE_ID_RE.match(device_id or ""):
        return None
    return (
        await db.execute(select(StationTablet).where(StationTablet.device_id == device_id))
    ).scalar_one_or_none()


# ==========================================
# «ПРИСТРОЇ»
# ==========================================


async def list_tablets(db: AsyncSession) -> list[dict]:
    """«Планшети» on «Пристрої»: every tablet heard, by table, then by name."""
    rows = list((await db.execute(select(StationTablet))).scalars())
    ids = {t.workplace_id for t in rows if t.workplace_id is not None}
    tables = (
        {
            w.id: w
            for w in (await db.execute(select(Workplace).where(Workplace.id.in_(ids)))).scalars()
        }
        if ids
        else {}
    )
    now = _now()
    pilot = await pilot_meter.read([t.id for t in rows], now)
    today = _kyiv_day(now)

    def order(t: StationTablet) -> tuple:
        table = tables.get(t.workplace_id) if t.workplace_id is not None else None
        return (table is None, table.label_uk if table else "", tablet_name(t), t.id)

    return [
        {
            # «СК-29»: left out until a beat has named it, so the row says nothing
            # rather than «no cookie»; a press in that minute is refused.
            **({"kiosk_id": _kids[t.id]} if t.id in _kids else {}),
            "id": t.id,
            "device_id": t.device_id,
            "name": tablet_name(t),
            "label_uk": t.label_uk,
            "model": t.model,
            "app": t.app,
            "battery": t.battery,
            "plugged": t.plugged,
            "not_charging": not_charging(t),
            "unplugged_since": t.unplugged_since,
            "address": t.address,
            "workplace": (
                {"code": tables[t.workplace_id].code, "label_uk": tables[t.workplace_id].label_uk}
                if t.workplace_id in tables
                else None
            ),
            "state": tablet_state(t, now),
            "first_seen_at": t.first_seen_at,
            "last_seen_at": t.last_seen_at,
            "command": status_of(t.id, now),
            "pilot": pilot.get(t.id),
            "scanner_label": t.scanner_label,
            # Yesterday's counters are not today's: a tablet silent since then
            # reads nothing rather than another day's minimum («СК-4»).
            "battery_min_today": (
                t.battery_min_today if _kyiv_day(t.last_seen_at) == today else None
            ),
            "beats_missed_today": (
                t.beats_missed_today if _kyiv_day(t.last_seen_at) == today else None
            ),
            # «Т-13a»: «екран увімкнено» / «екран вимкнено», nothing when unknown;
            # the carrier and the dark beat say whether the site can light it.
            "screen_on": t.screen_on,
            "carrier": tablet_screen.carrier_of(t.app),
            "dark_beat_at": t.dark_beat_at,
            # P-154 D1.3: what the shell found of a screen lock, None when nothing.
            "screen_lock": lock_of(t.id),
            # «СК-56»: the scans it holds and whether its browser keeps them.
            "outbox": outbox_of(t.id),
            "storage_persisted": _held[t.id][1] if t.id in _held else None,
        }
        for t in sorted(rows, key=order)
    ]


async def load_tablet(db: AsyncSession, tablet_id: int) -> StationTablet:
    tablet = await db.get(StationTablet, tablet_id)
    if tablet is None:
        raise NotFoundError(NO_SUCH_TABLET)
    return tablet


async def rename_tablet(db: AsyncSession, tablet_id: int, label_uk: str, actor: Worker) -> dict:
    """The tablet's name on the site. Empty gives the model back."""
    tablet = await load_tablet(db, tablet_id)
    was = tablet_name(tablet)
    label = _printable(label_uk, LABEL_LEN)
    if label != tablet.label_uk:
        tablet.label_uk = label
        description = (
            f"Перейменував планшет «{was}» на «{label}»"
            if label
            else f"Прибрав назву планшета «{was}» - показується модель"
        )
        db.add(
            AdminActionLog(admin_name=actor.full_name, action_type=JOURNAL, description=description)
        )
        await db.commit()
        await _repaint()
    return {"id": tablet.id, "label_uk": tablet.label_uk, "name": tablet_name(tablet)}


async def set_scanner(db: AsyncSession, tablet_id: int, scanner_label: str, actor: Worker) -> dict:
    """«Сканер»: which scanner hangs on this tablet («СК-4»). Empty clears it."""
    tablet = await load_tablet(db, tablet_id)
    label = _printable(scanner_label, SCANNER_LEN) or None
    if label != tablet.scanner_label:
        name = tablet_name(tablet)
        tablet.scanner_label = label
        description = (
            f"Записав сканер планшета «{name}»: {label}"
            if label
            else f"Прибрав запис сканера планшета «{name}»"
        )
        db.add(
            AdminActionLog(admin_name=actor.full_name, action_type=JOURNAL, description=description)
        )
        await db.commit()
        await _repaint()
    return {"id": tablet.id, "scanner_label": tablet.scanner_label}


async def forget_tablet(db: AsyncSession, tablet_id: int, actor: Worker) -> None:
    """A tablet replaced or reset leaves a silent row; this removes it."""
    tablet = await load_tablet(db, tablet_id)
    name = tablet_name(tablet)
    if tablet_state(tablet) == STATE_ONLINE:
        raise ConflictError(FORGET_ONLINE.format(name=name))
    await db.delete(tablet)
    db.add(
        AdminActionLog(
            admin_name=actor.full_name, action_type=JOURNAL, description=f"Забув планшет «{name}»"
        )
    )
    await db.commit()
    _latest.pop(tablet_id, None)
    _kids.pop(tablet_id, None)
    await pilot_meter.forget(tablet_id)
    await _repaint()
