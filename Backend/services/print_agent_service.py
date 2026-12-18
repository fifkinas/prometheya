"""The server half of a printer that is not attached to this server.

Batch «М», item «М-1». Three Godex machines stand in the server room and are
printed to by opening a device node in this process. The fourth stands on an
assembly bench, plugged into that bench's own PC, because the owner said on
17.09.2026 that hanging it off the server's USB and running a cable across the
shop floor is a terrible idea. This module is what that costs: a printer this
process cannot open has to be reached by asking the machine that can.

**The station dials out; this server never dials in.** The agent long-polls
`/api/v1/agent/poll` over https and the reply carries the job. Nothing here
opens a connection to a station, nothing here needs to know a station's address,
and a mini-PC that moves to another socket keeps working. The one server-to-PC
path this repository had, `PRINT_AGENT_URL` (removed by «M2-33», 14.11.2026),
was the opposite of all three -- inbound, unauthenticated, plain http -- and is
what this design was written against.

**Latency is not the poll interval.** The request is held on an `asyncio.Event`
per printer and released the instant a job is queued, so «Друкувати» on a phone
reaches the head in well under a second while the agent is connected. The 25
second hold is only what bounds an idle connection.

**The outbox is the PC's, keyed by agent id** («С-2», 27.09.2026). It was keyed
by printer code while an agent row belonged to exactly one printer; now a PC
carries any number of them (`printers.agent_id`), so a job names its printer by
code and by USB serial and the agent finds the node itself. `_attempt_print` is
still handed a `PrinterRecord` and no session: the record carries `agent_id`
from the registry cache, so `dispatch` needs no query at all, and the refusal
that actually protects the person is made earlier and with a session, in
`probe_agent_printer` -- «принтер не на зв'язку, нічого не надруковано».
"""

import asyncio
import base64
import contextlib
import hashlib
import json
import logging
import secrets
from collections import deque
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from core.printer_registry import PrinterRecord
from core.redis_client import redis_client, redis_get_str
from database.models import PrintAgent, Printer, StationDevice

logger = logging.getLogger(f"prometheya.{__name__}")


# ==========================================
# THE NUMBERS, AND WHAT EACH ONE IS FOR
# ==========================================

# How long one poll is held open with nothing to say. nginx allows 300 s on
# `/api/` (`proxy_read_timeout`), so this is nowhere near the proxy's patience
# and leaves the whole remaining budget to an awaited run.
POLL_HOLD_SECONDS = 25.0

# How long `dispatch` waits for an ack. Above the agent's own 10 s write
# deadline on purpose: a printer that has stopped taking bytes is reported by
# the agent in its own words, and this timeout is left for the case the agent
# cannot answer at all -- a cable pulled, a PC rebooted mid-run.
ACK_TIMEOUT_SECONDS = 15.0

# A poll every 25 s, so one missed poll plus slack. Read from `last_seen_at`,
# which every poll writes, so a backend restart changes nothing about it.
OFFLINE_AFTER_SECONDS = 40

# An enrolment code is typed by hand from a panel into a station's terminal.
ENROLL_TTL_SECONDS = 900
ENROLL_GROUPS = 2
ENROLL_GROUP_LEN = 4
# No 0/O, no 1/I/L: the code is read off a screen and typed on another machine.
ENROLL_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"
ENROLL_PREFIX = "agent_enroll:"

# 32 random bytes, urlsafe-base64. See `_hash_key` for why this is sha256 and
# not bcrypt.
KEY_BYTES = 32

# «ПГ-2», P-168 D4: a revoked PC that is switched on keeps polling and is
# refused each time -- 26.11.2026's station-1 knocked for five days and only
# its own journal saw it. The refusal leaves `{at, ip}` here for 25 minutes:
# two retry periods and slack, so a PC that stops knocking is silent again
# on the panel within half an hour.
KNOCK_PREFIX = "agent:knock:"
KNOCK_TTL_SECONDS = 25 * 60

# The agent's report is stored as JSON and rendered as a badge. A cap, because
# a field this server never reads should not be able to grow a row.
MAX_REPORT_BYTES = 1024
REPORT_KEYS = ("present", "device", "serial")

# One job's EZPL. A label is a few kilobytes; this is the flood ceiling, and the
# agent refuses the same size on its own side.
MAX_JOB_BYTES = 256 * 1024

# Probe states, the agent's three. The good case deliberately answers the
# existing `PROBE_SERIAL` rather than a fourth new word: the panel's card means
# «this is the real device» by it, and that is exactly what the agent reported.
PROBE_AGENT_PENDING = "agent_pending"  # a row in the panel, no agent enrolled yet
PROBE_AGENT_OFFLINE = "agent_offline"  # revoked, never polled or silent: not_ready_cause
PROBE_AGENT_NO_DEVICE = "agent_no_device"  # the PC answers and does not see the printer
# «С-2»: the PC answers and its agent is configured to emulate. Printing
# «succeeds» and no paper comes out -- the 26.09.2026 silence at table 1_1.
PROBE_AGENT_MOCK = "agent_mock"


def pc_name(agent: PrintAgent) -> str:
    """What a person calls this PC: the name given on the site, else its hostname."""
    return agent.label_uk or agent.hostname or f"ПК №{agent.id}"


# The agent's own words for its two known failures (`station_agent/agent.py`,
# `STALLED_ERROR` and `NOT_ATTACHED_ERROR`); `dispatch` turns each into a
# sentence the person at the table can act on.
AGENT_STALLED = "write stalled"
AGENT_NOT_ATTACHED = "printer not attached"
NOT_ATTACHED_DETAIL = "{printer} не підключено до ПК - перевірте кабель USB і живлення принтера."


class AgentPrintError(OSError):
    """A station printer refused a run, in the agent's own words.

    An `OSError` so that `_drain_printer`'s existing handler treats it exactly
    like a machine in the server room that did not answer: no retry, the
    sentence reaches a person, the job stops. `NotAPrinterDeviceError` is an
    `OSError` for the same reason.
    """


# ==========================================
# IN-MEMORY STATE
# ==========================================
# Everything here dies with the process, and that is the contract: a backend
# restart kills any run in flight with the request that started it, the phone
# shows a connection error rather than a sentence, and nothing was committed.
# The durable half of an agent -- its key, its last report, its revocation --
# is in `print_agents`.

_outbox: dict[int, deque[dict]] = {}
_wakeups: dict[int, asyncio.Event] = {}
_issued: dict[str, int] = {}  # job id -> the agent it was handed to
_futures: dict[str, asyncio.Future] = {}
_aborted_runs: set[str] = set()

# «ПГ-6b», P-175 D6: the stamps the update guards read, beside the outbox
# because they are its facts and die with it. Empty after a restart, and
# empty is not «idle» -- which is why S6 waits five minutes after the start.
PROCESS_STARTED_AT = datetime.now(UTC)
_last_acked: dict[int, datetime] = {}  # agent id -> its last print answered (S3)
_last_poll: dict[int, datetime] = {}  # agent id -> its last poll's start
_steady_since: dict[int, datetime] = {}  # agent id -> polls without a 40 s gap since (S5)
# agent id -> (the PC's name, when it said «staged»): a print that times out
# while the agent restarts says so instead of sending somebody to the cable.
_updating: dict[int, tuple[str, datetime]] = {}
UPDATING_FOR_SECONDS = 15 * 60
UPDATING_DETAIL = "ПК «{pc}» саме оновлює агент - повторіть друк за хвилину."


def note_poll(agent_id: int, now: datetime | None = None) -> None:
    """A poll began: the PC is steady since its first poll after a gap over 40 s."""
    now = now or datetime.now(UTC)
    previous = _last_poll.get(agent_id)
    if previous is None or now - previous > timedelta(seconds=OFFLINE_AFTER_SECONDS):
        _steady_since[agent_id] = now
    _last_poll[agent_id] = now


def steady_since(agent_id: int) -> datetime | None:
    return _steady_since.get(agent_id)


def last_acked(agent_id: int) -> datetime | None:
    return _last_acked.get(agent_id)


def note_updating(agent_id: int, pc: str, now: datetime | None = None) -> None:
    _updating[agent_id] = (pc, now or datetime.now(UTC))


def clear_updating(agent_id: int) -> None:
    _updating.pop(agent_id, None)


def updating_pc(agent_id: int, now: datetime | None = None) -> str | None:
    """The PC's name while its agent restarts into a new version; None otherwise."""
    held = _updating.get(agent_id)
    if held is None:
        return None
    pc, since = held
    if (now or datetime.now(UTC)) - since > timedelta(seconds=UPDATING_FOR_SECONDS):
        _updating.pop(agent_id, None)
        return None
    return pc


def reset_stamps() -> None:
    """For the tests: the stamps as a fresh process has them."""
    for store in (_last_acked, _last_poll, _steady_since, _updating):
        store.clear()


def _wakeup(agent_id: int) -> asyncio.Event:
    event = _wakeups.get(agent_id)
    if event is None:
        event = asyncio.Event()
        _wakeups[agent_id] = event
    return event


# ==========================================
# CREDENTIALS
# ==========================================


def _hash_key(key: str) -> str:
    """sha256 of the agent's key, which is what `print_agents.key_hash` holds.

    Not bcrypt, and the reason is the opposite of the usual one: bcrypt buys
    time against a dictionary, and there is no dictionary for 32 bytes out of
    `secrets`. What the slow hash would cost is real -- it runs on every poll of
    every station, forever -- and what it would buy is nothing. Passwords people
    choose go through `core/passwords.py`; this does not.
    """
    return hashlib.sha256(key.encode()).hexdigest()


def new_key() -> str:
    return secrets.token_urlsafe(KEY_BYTES)


def new_enrollment_code() -> str:
    """Eight characters in two dashed groups, ~39 bits of entropy.

    Short enough to be read off one screen and typed on another, and bounded by
    three other things rather than by its own length: fifteen minutes, one use,
    and ten attempts per ten minutes from one address, on the factory LAN only.
    """
    groups = [
        "".join(secrets.choice(ENROLL_ALPHABET) for _ in range(ENROLL_GROUP_LEN))
        for _ in range(ENROLL_GROUPS)
    ]
    return "-".join(groups)


async def mint_enrollment_code(agent_id: int, minted_by: str) -> str:
    """Put a fresh code in Redis against one agent row and return it once.

    Redis and not a column, because the code is the one secret here with a life
    measured in minutes and no reason to survive a restart: a code that outlived
    the deploy that minted it is a door left open for the next release.
    """
    code = new_enrollment_code()
    payload = json.dumps({"agent_id": agent_id, "minted_by": minted_by})
    await redis_client.setex(ENROLL_PREFIX + _hash_key(code), ENROLL_TTL_SECONDS, payload)
    return code


async def consume_enrollment_code(code: str) -> dict | None:
    """Trade a code for the agent row it names, once. `GETDEL`, so a race loses."""
    raw = await redis_client.getdel(ENROLL_PREFIX + _hash_key(code.strip().upper()))
    if raw is None:
        return None
    if isinstance(raw, bytes):
        raw = raw.decode()
    claim: dict = json.loads(raw)
    return claim


async def agent_for_key(db: AsyncSession, key: str) -> PrintAgent | None:
    """The row this bearer token identifies, or None.

    By hash, which is the indexed column, so there is nothing to compare in
    constant time: an attacker who can make this query answer already has the
    key. A revoked row is returned rather than hidden -- the route answers 401
    with the sentence that names the repair, and «відкликано» is a different
    thing for a person than «невірний ключ».
    """
    if not key:
        return None
    return (
        await db.execute(select(PrintAgent).where(PrintAgent.key_hash == _hash_key(key)))
    ).scalar_one_or_none()


# ==========================================
# PRESENCE
# ==========================================


def _report_of(agent: PrintAgent | None) -> dict:
    report = agent.last_report if agent is not None else None
    return report if isinstance(report, dict) else {}


async def agent_for_printer(
    db: AsyncSession, printer: Printer | PrinterRecord
) -> PrintAgent | None:
    """The PC one printer hangs on, or None for a card no PC carries.

    Two shapes reach this module -- the panel's ORM `Printer` rows and the
    print path's registry `PrinterRecord` -- and since «С-2» both carry
    `agent_id`, so the answer is one primary-key read either way.
    """
    agent_id = getattr(printer, "agent_id", None)
    if agent_id is None:
        return None
    return await db.get(PrintAgent, agent_id)


def agent_state(agent: PrintAgent | None, device_present: bool | None = None) -> dict[str, str]:
    """What `probe_printer` answers for a machine this server cannot see.

    `device_present` is the printer's own row in `station_devices` when a 1.1
    agent has reported one attached to this card («С-2»): the job then names
    the printer by serial, so that row's presence is the answer and neither the
    agent's configured device nor its MOCK matters. None -- a 1.0 agent, or a
    card no device row holds yet -- reads the agent's one-printer report.

    Same `{state, device}` shape as `printer_service.probe_printer`, and a
    separate function rather than a branch inside it: that one is a synchronous
    two-string helper run in a worker thread and pinned by four tests, and it
    could not read a table if it wanted to. `device_fallback` is never consulted
    here -- the device is chosen by the station's own udev rule, and a path this
    server holds for an agent printer means nothing at all.

    Pure, so a caller that already has the row reads the state and
    `offline_since` off one query instead of two.
    """
    if agent is None or agent.key_hash is None:
        return {"state": PROBE_AGENT_PENDING, "device": ""}

    report = _report_of(agent)
    device = str(report.get("device") or "")

    if agent.revoked_at is not None:
        return {"state": PROBE_AGENT_OFFLINE, "device": device}

    last_seen = agent.last_seen_at
    if last_seen is None:
        return {"state": PROBE_AGENT_OFFLINE, "device": device}
    if last_seen.tzinfo is None:
        last_seen = last_seen.replace(tzinfo=UTC)
    if datetime.now(UTC) - last_seen > timedelta(seconds=OFFLINE_AFTER_SECONDS):
        return {"state": PROBE_AGENT_OFFLINE, "device": device}

    # The good case answers the word the panel already knows.
    from services.printer_service import PROBE_SERIAL

    if device_present is not None:
        return {
            "state": PROBE_SERIAL if device_present else PROBE_AGENT_NO_DEVICE,
            "device": device,
        }
    if device == "MOCK":
        return {"state": PROBE_AGENT_MOCK, "device": device}
    if not report.get("present"):
        return {"state": PROBE_AGENT_NO_DEVICE, "device": device}
    return {"state": PROBE_SERIAL, "device": device}


async def attached_device_present(
    db: AsyncSession, printer: Printer | PrinterRecord
) -> bool | None:
    """Whether the device row attached to this card is plugged in; None if none is."""
    return (
        await db.execute(
            select(StationDevice.present)
            .join(Printer, Printer.id == StationDevice.printer_id)
            .where(Printer.code == printer.code)
        )
    ).scalar_one_or_none()


async def agent_and_state(
    db: AsyncSession, printer: Printer | PrinterRecord
) -> tuple[PrintAgent | None, dict[str, str]]:
    """The PC a card hangs on and what it says about this printer, in one call.

    The three readiness callers (the test print, a label run, the phone's
    «Стіл» tab) need both: the state decides, the row names when it was last
    heard from.
    """
    agent = await agent_for_printer(db, printer)
    present = await attached_device_present(db, printer) if agent is not None else None
    return agent, agent_state(agent, present)


async def probe_agent_printer(db: AsyncSession, printer: Printer | PrinterRecord) -> dict[str, str]:
    """`agent_state` for a caller that holds a printer and no agent row."""
    return (await agent_and_state(db, printer))[1]


def printer_words(label: str) -> str:
    """The card's label as the subject of a sentence, «Принтер столу» said once.

    A station card is created as «Принтер столу «Місце Збирання 1_1»», and the
    sentences used to wrap it once more, so the a1_1 tablet named its printer
    twice on 26.11.2026 («ПГ-1»). A label that already names the printer is
    said as it is; any other label is wrapped.
    """
    if label.strip().lower().startswith("принтер"):
        return label
    return f"Принтер столу «{label}»"


AGENT_PENDING_DETAIL = (
    "{printer} ще не зареєстровано. Зареєструйте агент кодом із панелі: Принтери → Принтери столів."
)
# «ПГ-1», P-168 D1: a silent PC, one that never answered, and one removed from
# the system are three errands, so three sentences -- each names the PC, says
# since when, and ends with the repair. 26.11.2026 lost a day to one wording
# for a switched-off box and a revoked one.
AGENT_SILENT_DETAIL = (
    "{printer} не друкує: ПК столу «{pc}» вимкнений або без мережі з {since}. "
    "Увімкніть ПК столу і перевірте мережевий кабель - друк запрацює за хвилину."
)
AGENT_NEVER_DETAIL = (
    "{printer} не друкує: ПК столу «{pc}» ще жодного разу не вийшов на зв'язок. "
    "Увімкніть ПК столу і перевірте мережевий кабель."
)
AGENT_REVOKED_DETAIL = (
    "{printer} не друкує: ПК столу «{pc}» прибрано з системи {day}. "
    "Покличте адміністратора: Панель → Пристрої → ПК «{pc}» → «Повернути ПК»."
)
AGENT_NO_DEVICE_DETAIL = (
    "{printer}: ПК столу «{pc}» на зв'язку, але не бачить принтер. "
    "Перевірте кабель USB і живлення принтера."
)
# A station card whose PC was forgotten, or never attached («С-2»).
NO_PC_DETAIL = (
    "{printer} не прикріплено до жодного ПК. Прикріпіть його: Принтери → Принтери столів."
)
# «С-2»: the agent emulates, so a run would «print» and nothing would come out.
AGENT_MOCK_DETAIL = (
    "{printer} працює в емуляції (MOCK): папір не вийде. "
    "Підключіть Godex до ПК столу і прикріпіть його: Принтери → Принтери столів."
)

# Why a station printer is not ready, one word per errand. The alert
# («ПГ-1» D3) keys its two-hour silence on (table, cause), so another cause at
# the same table is another message.
CAUSE_PENDING = "pending"  # a PC row with no agent enrolled yet
CAUSE_NO_PC = "no_pc"  # the card hangs on no PC at all
CAUSE_SILENT = "silent"  # enrolled, answered once, quiet past OFFLINE_AFTER_SECONDS
CAUSE_NEVER = "never"  # enrolled and never polled
CAUSE_REVOKED = "revoked"  # removed from the system in the panel
CAUSE_NO_DEVICE = "no_device"  # the PC answers and does not see the printer
CAUSE_MOCK = "mock"  # the PC emulates where emulation is not allowed

# P-168 D2: the header strip's words. The strip is one line on a 1024-px
# tablet; the body below it carries the whole sentence, so these name the
# cause and nothing else.
SHORT_BY_CAUSE = {
    CAUSE_PENDING: "Принтер: ПК не зареєстровано",
    CAUSE_NO_PC: "Принтер: не прикріплено до ПК",
    CAUSE_SILENT: "Принтер: ПК вимкнений з {since}",
    CAUSE_NEVER: "Принтер: ПК не виходив на зв'язок",
    CAUSE_REVOKED: "Принтер: ПК прибрано з системи",
    CAUSE_NO_DEVICE: "Принтер: ПК не бачить принтер",
    CAUSE_MOCK: "Принтер: емуляція, папір не вийде",
}

# «Р-27t», P-178 D2 (03.12.2026): the whole errand on one line, cause and
# repair, for a station screen too short for `not_ready_detail`. One table has
# one PC, so the line leaves its name to the long sentence. A cause the closed
# state enum does not tell apart (a silent PC and a revoked one) has its own
# repair, so the line is written here and never composed in the browser.
FOLDED_BY_CAUSE = {
    CAUSE_PENDING: "ПК столу не зареєстровано - код агента: Принтери → Принтери столів",
    CAUSE_NO_PC: "Принтер не прикріплено до ПК - прикріпіть: Принтери → Принтери столів",
    CAUSE_SILENT: "ПК столу вимкнений з {since} - увімкніть ПК, друк запрацює за хвилину",
    CAUSE_NEVER: "ПК столу не виходив на зв'язок - увімкніть ПК і перевірте кабель",
    CAUSE_REVOKED: "ПК столу прибрано з системи {day} - покличте адміністратора",
    CAUSE_NO_DEVICE: "ПК столу не бачить принтер - перевірте кабель USB і живлення",
    CAUSE_MOCK: "Емуляція (MOCK), папір не вийде - підключіть Godex до ПК столу",
}


def not_ready_cause(agent: PrintAgent | None, state: str) -> str | None:
    """Which of the errands above stands between this printer and paper, or None.

    `agent_state` keeps `agent_offline` for a silent, a never-heard and a
    revoked PC alike -- the frontend's state enum is closed, and a new value
    would fail the parse on every tab that has not reloaded (P-168 D1). The
    split lives here and in the sentence. A None agent is a card on no PC:
    `agent_for_printer` answers None only for that.
    """
    if state == PROBE_AGENT_PENDING:
        return CAUSE_NO_PC if agent is None else CAUSE_PENDING
    if state == PROBE_AGENT_OFFLINE:
        if agent is not None and agent.revoked_at is not None:
            return CAUSE_REVOKED
        if agent is None or agent.last_seen_at is None:
            return CAUSE_NEVER
        return CAUSE_SILENT
    if state == PROBE_AGENT_NO_DEVICE:
        return CAUSE_NO_DEVICE
    if state == PROBE_AGENT_MOCK:
        from services.printer_service import emulation_allowed

        if not emulation_allowed():
            return CAUSE_MOCK
    return None


def not_ready_detail(
    label: str, agent: PrintAgent | None, state: str, now: datetime | None = None
) -> str | None:
    """Why this station printer cannot print right now, or None if it can.

    One place for every caller -- the panel's test print, a label run, the
    station screen and the phone's «Стіл» tab, and the Telegram alert --
    because a person told two different things about one switched-off PC
    learns nothing from either. Each sentence names the cause, the PC, since
    when, and the hand that repairs it.
    """
    cause = not_ready_cause(agent, state)
    if cause is None:
        return None
    printer = printer_words(label)
    pc = pc_name(agent) if agent is not None else ""
    if cause == CAUSE_PENDING:
        return AGENT_PENDING_DETAIL.format(printer=printer)
    if cause == CAUSE_NO_PC:
        return NO_PC_DETAIL.format(printer=printer)
    if cause == CAUSE_SILENT:
        return AGENT_SILENT_DETAIL.format(printer=printer, pc=pc, since=offline_since(agent, now))
    if cause == CAUSE_NEVER:
        return AGENT_NEVER_DETAIL.format(printer=printer, pc=pc)
    if cause == CAUSE_REVOKED:
        return AGENT_REVOKED_DETAIL.format(printer=printer, pc=pc, day=revoked_day(agent))
    if cause == CAUSE_NO_DEVICE:
        return AGENT_NO_DEVICE_DETAIL.format(printer=printer, pc=pc)
    return AGENT_MOCK_DETAIL.format(printer=printer)


def not_ready_short(
    agent: PrintAgent | None, state: str, now: datetime | None = None
) -> str | None:
    """The header strip's form of `not_ready_detail`, or None when the printer is ready."""
    cause = not_ready_cause(agent, state)
    if cause is None:
        return None
    return SHORT_BY_CAUSE[cause].format(since=offline_since(agent, now))


def not_ready_folded(
    agent: PrintAgent | None, state: str, now: datetime | None = None
) -> str | None:
    """`not_ready_detail` on one line, cause and repair, or None when the printer is ready."""
    cause = not_ready_cause(agent, state)
    if cause is None:
        return None
    return FOLDED_BY_CAUSE[cause].format(since=offline_since(agent, now), day=revoked_day(agent))


def offline_since(agent: PrintAgent | None, now: datetime | None = None) -> str:
    """«17:41» for a silence that began today, «24.11 о 17:41» otherwise, or «ніколи».

    The date is the point: the a1_1 tablet on 26.11.2026 said «востаннє о 17:41»
    about a PC switched off on 24.11, and it read as an hour ago.
    """
    if agent is None or agent.last_seen_at is None:
        return "ніколи"
    from core.timeutils import kyiv_day_clock

    return kyiv_day_clock(agent.last_seen_at, now or datetime.now(UTC))


def revoked_day(agent: PrintAgent | None) -> str:
    """«21.11» -- the day this PC was removed from the system."""
    if agent is None or agent.revoked_at is None:
        return ""
    from core.timeutils import to_kyiv

    return to_kyiv(agent.revoked_at).strftime("%d.%m")


# ==========================================
# THE KNOCK OF A REVOKED PC («ПГ-2»)
# ==========================================


def _knock_key(agent_id: int) -> str:
    return f"{KNOCK_PREFIX}{agent_id}"


async def note_knock(agent_id: int, ip: str, now: datetime | None = None) -> None:
    """Remember that a revoked PC asked to be let in, and from where.

    Best effort and never raising: it is called from inside a refusal, and the
    refusal must stay exactly what it is whatever Redis does.
    """
    record = {"at": (now or datetime.now(UTC)).isoformat(), "ip": ip}
    try:
        await redis_client.set(_knock_key(agent_id), json.dumps(record), ex=KNOCK_TTL_SECONDS)
    except Exception as e:  # Redis down costs the panel's line, never the 401
        logger.warning(f"agent:knock:{agent_id} could not be written to Redis: {e}")


async def read_knock(agent_id: int) -> dict | None:
    """`{at, ip}` of the last refused poll within 25 minutes, or None.

    None also when Redis cannot say: the row then reads «не на зв'язку», the
    one of the two sentences that promises nothing.
    """
    try:
        raw = await redis_get_str(_knock_key(agent_id))
    except Exception as e:
        logger.warning(f"agent:knock:{agent_id} could not be read from Redis: {e}")
        return None
    if not raw:
        return None
    try:
        record = json.loads(raw)
    except ValueError:
        return None
    if not isinstance(record, dict):
        return None
    at, ip = record.get("at"), record.get("ip")
    if not isinstance(at, str) or not isinstance(ip, str):
        return None
    return {"at": at, "ip": ip}


# ==========================================
# THE POLL AND THE ACK
# ==========================================


def sanitise_report(raw: object) -> dict:
    """Keep the three keys this server renders, drop everything else.

    The agent is the least trusted of the three identity classes on this LAN,
    and `last_report` is the only field it writes. It is stored as JSON and
    shown through a badge; nothing executes it, nothing branches on a key that
    is not one of the three, and it cannot grow the row without limit.
    """
    if not isinstance(raw, dict):
        return {}
    kept = {k: raw[k] for k in REPORT_KEYS if k in raw}
    kept["present"] = bool(kept.get("present"))
    for key in ("device", "serial"):
        if key in kept:
            kept[key] = str(kept[key])[:120]
    if len(json.dumps(kept).encode()) > MAX_REPORT_BYTES:
        return {"present": kept["present"]}
    return kept


async def wait_for_jobs(agent_id: int) -> list[dict]:
    """Hold the request until this PC has work, or until the hold expires.

    Returns at most one job: `_drain_printer` is sequential per printer, so a
    PC with one printer never has two outstanding, and a PC with two takes them
    one per poll -- the next poll is immediate, because the agent polls again
    the moment it has acked. The job names its printer by `serial` so the agent
    finds the node itself; an empty serial is a card made before «С-2», and the
    agent then writes to the device in its own config, as 1.0 always did.
    """
    queue = _outbox.setdefault(agent_id, deque())
    event = _wakeup(agent_id)
    if not queue:
        event.clear()
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(event.wait(), timeout=POLL_HOLD_SECONDS)
    if not queue:
        return []
    job = queue.popleft()
    _issued[job["id"]] = agent_id
    return [
        {
            "id": job["id"],
            "title": job["title"],
            "ezpl_b64": job["ezpl_b64"],
            "printer_code": job["printer_code"],
            "serial": job["serial"],
        }
    ]


def ack(agent_id: int, job_id: str, status: str, error: str | None) -> bool:
    """Resolve the waiting `dispatch`. False when this agent was never issued it.

    A job id it does not hold is a 404 with no hint in it, and a late ack for an
    id that already timed out resolves nothing -- the id left `_issued` at the
    timeout, and the paper that came out late duplicates a serial the run has
    already reported as unprinted. That is the physical outcome of any reprint:
    one of the two is discarded.
    """
    if _issued.get(job_id) != agent_id:
        return False
    _issued.pop(job_id, None)
    # «ПГ-6b» S3: whatever the answer, this PC printed just now -- a reprint
    # and «Тестовий друк» included, which leave no `label_runs` row.
    _last_acked[agent_id] = datetime.now(UTC)
    future = _futures.pop(job_id, None)
    if future is None or future.done():
        return True
    if status == "printed":
        future.set_result(True)
    else:
        future.set_exception(AgentPrintError(error or "друк не підтверджено"))
    return True


# ==========================================
# DISPATCH
# ==========================================


def abort_run(run_id: str) -> None:
    """Stop paying fifteen seconds per label for a printer already known dead.

    The first failure of a run marks it, and every job of that run still queued
    is refused on the spot instead of waiting out its own timeout. Without this
    a two-hundred-label run against an unplugged PC would hold a request for
    fifty minutes.
    """
    _aborted_runs.add(run_id)


def forget_run(run_id: str) -> None:
    _aborted_runs.discard(run_id)
    for job_id, agent_id in list(_issued.items()):
        if _outbox.get(agent_id) is None:
            _issued.pop(job_id, None)


def run_is_aborted(run_id: str | None) -> bool:
    return run_id is not None and run_id in _aborted_runs


async def dispatch(
    agent_id: int | None,
    printer_code: str,
    label: str,
    ezpl_bytes: bytes,
    title: str,
    run_id: str | None = None,
    serial: str = "",
) -> None:
    """Hand one label to the station that owns this printer and wait for the ack.

    Waits, rather than queueing and answering «відправлено»: the assembly
    station's unit labels were fire-and-forget, so «printed» meant «written to a
    socket» and a serial could be committed for a label that never came out.
    The whole point of an agent is that the far end can say whether paper moved.
    """
    if agent_id is None:
        raise AgentPrintError(NO_PC_DETAIL.format(printer=printer_words(label)))
    if run_is_aborted(run_id):
        raise AgentPrintError(f"{printer_words(label)} не відповідає - решту запуску скасовано.")
    if len(ezpl_bytes) > MAX_JOB_BYTES:
        raise AgentPrintError(f"{printer_words(label)}: завдання завелике.")

    job_id = secrets.token_hex(16)
    loop = asyncio.get_running_loop()
    future: asyncio.Future = loop.create_future()
    _futures[job_id] = future
    _outbox.setdefault(agent_id, deque()).append(
        {
            "id": job_id,
            "title": title,
            "ezpl_b64": base64.b64encode(ezpl_bytes).decode(),
            "printer_code": printer_code,
            "serial": serial,
        }
    )
    _wakeup(agent_id).set()

    try:
        await asyncio.wait_for(future, timeout=ACK_TIMEOUT_SECONDS)
    except TimeoutError:
        _issued.pop(job_id, None)
        _futures.pop(job_id, None)
        if run_id is not None:
            abort_run(run_id)
        # «ПГ-6b», P-175 D12: the PC is restarting into a new agent, and the
        # cable is fine -- the repair is a minute's wait.
        updating = updating_pc(agent_id)
        if updating is not None:
            raise AgentPrintError(UPDATING_DETAIL.format(pc=updating)) from None
        raise AgentPrintError(
            f"{printer_words(label)} не відповів за {int(ACK_TIMEOUT_SECONDS)} секунд. "
            f"Перевірте кабель принтера і ПК столу."
        ) from None
    except AgentPrintError as exc:
        if run_id is not None:
            abort_run(run_id)
        # The two failure texts this server owns a sentence for. A head that
        # stopped taking bytes: the repair is paper, the head cover or the
        # pause button -- not the cable it would otherwise send somebody to
        # check. And («С-1») a job whose serial no node on the PC carries: the
        # printer is unplugged or switched off, and the cable is the repair.
        if AGENT_STALLED in str(exc):
            raise AgentPrintError(
                f"{printer_words(label)} не приймає дані: перевірте папір, "
                f"кришку головки і паузу на принтері."
            ) from None
        if AGENT_NOT_ATTACHED in str(exc):
            raise AgentPrintError(
                NOT_ATTACHED_DETAIL.format(printer=printer_words(label))
            ) from None
        raise
    finally:
        _futures.pop(job_id, None)


def outbox_depth(agent_id: int) -> int:
    """For the tests and the panel: how many labels are waiting for one PC."""
    return len(_outbox.get(agent_id, ()))


def jobs_in_flight(agent_id: int) -> int:
    """Labels this PC has queued or in hand -- what a reboot now would lose («С-4»)."""
    handed = sum(1 for owner in _issued.values() if owner == agent_id)
    return outbox_depth(agent_id) + handed


def wake(agent_id: int) -> None:
    """Release the poll this PC is holding open, so it takes what was just queued."""
    _wakeup(agent_id).set()
