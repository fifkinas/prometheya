"""A table's PC is switched on from the panel («ПГ-3a», P-168 amendment 1, D6.6).

One function decides, and every caller asks it: `wake(db, agent, source,
actor)`. Today the one caller is «Пристрої» → «Увімкнути ПК» (T3); «ПГ-3b»
adds the wake before the shift and the wake at the seat, through the same door.

**Two senders, either is enough.** Sender one is `waker` (`Backend/waker`), a
sidecar in the host's network that sends the magic packet to the directed
broadcast of every network the server is on; it is asked over a Unix socket in
the `waker_sock` volume, and a refused connect means «down», not an error.
Sender two is up to two live table PCs (agent ≥ 1.2) on the same network as the
silent one: their next poll answer carries `wake: [{"mac": …}]` and the agent
sends the packet from its own card. The relay list lives in process memory
beside `station_commands`, is handed out once, and dies with the process -- a
wake that outlives a restart would switch a PC on long after anyone asked.

**What was sent is remembered in Redis for five minutes** (`wake:{agent_id}` =
`{at, source, by, via}`), and the verdict is read, never stored: the PC's first
poll within 150 s of the signal is «на зв'язку», none is «не відповів». The poll
route calls `note_poll`, which writes that first poll's time into the record of
a PC this process is waiting for.

What it cannot do (D6.8): a pulled plug, a strip switched off, a pulled cable or
a dead box; a box that never ran agent 1.2 has no known card. The first power-on
of every box is a hand.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import time
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from core.devices import (
    NET_WAKE_ARMED,
    NET_WAKE_OFF,
    clean_net,
    net_network,
    reports_net,
)
from core.errors import ConflictError
from core.logger import logger
from core.redis_client import redis_client, redis_get_str
from core.timeutils import as_aware, kyiv_day_clock
from database.models import AdminActionLog, PrintAgent, Worker
from services import print_agent_service as agents

JOURNAL = "Пристрої"

SOCKET_PATH = "/run/waker/wake.sock"
SOCKET_DEADLINE_SECONDS = 2.0
MAX_LINE_BYTES = 256
PING_CACHE_SECONDS = 30.0

RECORD_TTL_SECONDS = 300
REPEAT_WITHIN_SECONDS = 30
ANSWER_WITHIN_SECONDS = 150
MAX_RELAYS = 2
MAX_RELAY_ENTRIES = 5

SOURCE_PANEL = "panel"
VIA_SERVER = "server"

# The readiness a PC row shows. `old_agent` is a new word beside the three a
# card reports, never a new value of the card's own enum.
READY_ARMED = NET_WAKE_ARMED
READY_OFF = NET_WAKE_OFF
READY_UNKNOWN = "unknown"
READY_OLD_AGENT = "old_agent"

# The sentences, verbatim from the plan (P-168 amendment 1, D6.6).
ALREADY_ONLINE = "ПК «{pc}» уже на зв'язку."
REVOKED = "ПК «{pc}» прибрано з системи - спершу «Повернути ПК»."
NO_CARD = (
    "ПК «{pc}» ще не повідомляв свою мережеву адресу - перший раз його вмикають кнопкою на корпусі."
)
NOT_ARMED = (
    "На ПК «{pc}» вмикання по мережі не налаштоване - його вмикають кнопкою на корпусі. "
    "Налаштування - один запуск robustness.sh адміністратором."
)
TOO_SOON = "Сигнал уже надіслано о {time} - зачекайте хвилину."
NOBODY_SENDS = (
    "Нема кому надіслати сигнал: служба вмикання на сервері не відповідає "
    "і жоден інший ПК столів не на зв'язку. Напишіть програмісту."
)

SENT_LINE = "Сигнал надіслано о {time} - {via}. ПК вмикається до двох хвилин."
UNCONFIRMED = " ПК ще ні разу не підтвердив, що його можна ввімкнути по мережі."
ANSWERED_LINE = "ПК «{pc}» на зв'язку з {time}."
SILENT_LINE = "ПК «{pc}» не відповів на сигнал о {time} - перевірте живлення і мережевий кабель."

# agent id -> the MACs its next poll hands to it, at most MAX_RELAY_ENTRIES.
_relays: dict[int, list[dict]] = {}
# Agents this process has sent a wake for and has not yet seen poll.
_awaiting: set[int] = set()
# (monotonic time, answer) of the last ping of `waker`.
_ping: tuple[float, dict] | None = None


def _now() -> datetime:
    return datetime.now(UTC)


def _key(agent_id: int) -> str:
    return f"wake:{agent_id}"


# --- what the PC said about itself ---------------------------------------------


def cards(agent: PrintAgent) -> list[dict]:
    """The wired cards of the PC's last report, re-validated on the way out."""
    report = agent.last_report if isinstance(agent.last_report, dict) else {}
    return clean_net(report.get("net")) or []


def readiness(agent: PrintAgent) -> str:
    """`armed` | `off` | `unknown` | `old_agent` -- the PC row's readiness line."""
    if not reports_net(agent.agent_version):
        return READY_OLD_AGENT
    words = {card["wake"] for card in cards(agent)}
    if READY_ARMED in words:
        return READY_ARMED
    if words == {READY_OFF}:
        return READY_OFF
    return READY_UNKNOWN


def _networks(agent: PrintAgent) -> set[str]:
    return {n for n in (net_network(card) for card in cards(agent)) if n}


# --- sender one: the waker's socket ----------------------------------------------


async def _ask(request: dict) -> dict | None:
    """One line to `waker` and its one line back; None when nobody answers."""
    try:
        reader, writer = await asyncio.wait_for(
            asyncio.open_unix_connection(SOCKET_PATH), SOCKET_DEADLINE_SECONDS
        )
    except (OSError, TimeoutError):
        return None
    try:
        writer.write(json.dumps(request, separators=(",", ":")).encode() + b"\n")
        await writer.drain()
        line = await asyncio.wait_for(reader.readline(), SOCKET_DEADLINE_SECONDS)
    except (OSError, TimeoutError):
        return None
    finally:
        writer.close()
        with contextlib.suppress(OSError):
            await writer.wait_closed()
    if not line or len(line) > MAX_LINE_BYTES * 4:
        return None
    try:
        answer = json.loads(line)
    except ValueError:
        return None
    return answer if isinstance(answer, dict) else None


def _nets_of(answer: dict | None) -> list[str]:
    nets = answer.get("nets") if answer else None
    return [n for n in nets if isinstance(n, str)][:8] if isinstance(nets, list) else []


async def waker_status() -> dict:
    """`{ok, nets}` of a ping, cached for half a minute -- the yellow line."""
    global _ping
    stamp = time.monotonic()
    if _ping is not None and stamp - _ping[0] < PING_CACHE_SECONDS:
        return _ping[1]
    answer = await _ask({"v": 1, "op": "ping"})
    status = {"ok": bool(answer and answer.get("ok") is True), "nets": _nets_of(answer)}
    _ping = (stamp, status)
    return status


async def _send_from_server(macs: list[str]) -> bool:
    """True when `waker` sent at least one of the MACs."""
    sent = False
    for mac in macs:
        answer = await _ask({"v": 1, "op": "wake", "mac": mac})
        if answer and answer.get("ok") is True:
            sent = True
    return sent


# --- sender two: neighbours that relay -------------------------------------------


def _neighbours(target: PrintAgent, fleet: list[PrintAgent], now: datetime) -> list[PrintAgent]:
    """Live agents ≥ 1.2 on the target's last reported network, freshest first."""
    from services.device_admin import PC_ONLINE, pc_state

    wanted = _networks(target)
    if not wanted:
        return []
    found = [
        other
        for other in fleet
        if other.id != target.id
        and reports_net(other.agent_version)
        and pc_state(other, now) == PC_ONLINE
        and _networks(other) & wanted
    ]
    found.sort(key=lambda a: as_aware(a.last_seen_at), reverse=True)
    return found[:MAX_RELAYS]


def _queue_relay(agent_id: int, macs: list[str]) -> None:
    entries = _relays.setdefault(agent_id, [])
    for mac in macs:
        if all(e["mac"] != mac for e in entries) and len(entries) < MAX_RELAY_ENTRIES:
            entries.append({"mac": mac})
    # The held poll returns at once, as a command does.
    agents.wake(agent_id)


def take_relay(agent_id: int) -> list[dict]:
    """What this PC's poll answer carries under `wake`: once, at most five."""
    entries = _relays.pop(agent_id, [])
    return entries[:MAX_RELAY_ENTRIES]


# --- the record and its verdict ---------------------------------------------------


async def _read(agent_id: int) -> dict | None:
    try:
        raw = await redis_get_str(_key(agent_id))
    except Exception as e:  # Redis down is «no record», never a 500
        logger.warning(f"[ПРИСТРОЇ] wake:{agent_id} could not be read from Redis: {e}")
        return None
    if not raw:
        return None
    try:
        record = json.loads(raw)
    except ValueError:
        return None
    return record if isinstance(record, dict) else None


async def _write(agent_id: int, record: dict, ttl: int = RECORD_TTL_SECONDS) -> None:
    try:
        await redis_client.set(_key(agent_id), json.dumps(record, ensure_ascii=False), ex=ttl)
    except Exception as e:  # the wake went out; the record is only the panel's
        logger.warning(f"[ПРИСТРОЇ] wake:{agent_id} could not be written to Redis: {e}")


def _parse(value: object) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        return as_aware(datetime.fromisoformat(value))
    except ValueError:
        return None


def _via_words(via: list[str]) -> str:
    pcs = [f"«{name}»" for name in via if name != VIA_SERVER]
    parts = []
    if VIA_SERVER in via:
        parts.append("із сервера")
    if pcs:
        parts.append("через ПК " + ", ".join(pcs))
    return " і ".join(parts)


def verdict(record: dict, pc: str, now: datetime | None = None) -> dict | None:
    """The last wake as the PC row draws it: settled or not, and its one line."""
    now = now or _now()
    at = _parse(record.get("at"))
    if at is None:
        return None
    via = [v for v in record.get("via") or [] if isinstance(v, str)]
    answered = _parse(record.get("answered_at"))
    deadline = at + timedelta(seconds=ANSWER_WITHIN_SECONDS)
    if answered is not None and answered <= deadline:
        settled, ok = True, True
        line = ANSWERED_LINE.format(pc=pc, time=kyiv_day_clock(answered, now))
    elif now > deadline:
        settled, ok = True, False
        line = SILENT_LINE.format(pc=pc, time=kyiv_day_clock(at, now))
    else:
        settled, ok = False, False
        line = SENT_LINE.format(time=kyiv_day_clock(at, now), via=_via_words(via))
        if record.get("unconfirmed"):
            line += UNCONFIRMED
    return {"at": at, "via": via, "settled": settled, "ok": ok, "line": line}


async def note_poll(agent_id: int, now: datetime | None = None) -> None:
    """The poll route: the first poll after a wake is its answer."""
    if agent_id not in _awaiting:
        return
    _awaiting.discard(agent_id)
    record = await _read(agent_id)
    if record is None or record.get("answered_at"):
        return
    now = now or _now()
    at = _parse(record.get("at"))
    if at is None:
        return
    record["answered_at"] = now.isoformat()
    left = RECORD_TTL_SECONDS - int((now - at).total_seconds())
    await _write(agent_id, record, ttl=max(left, 1))
    await _repaint()


# --- the one decision -------------------------------------------------------------


def _blocked(agent: PrintAgent, record: dict | None, now: datetime) -> str | None:
    """The refusal that needs no sender to be asked, or None."""
    from services.device_admin import PC_ONLINE, PC_REVOKED, pc_state

    pc = agents.pc_name(agent)
    state = pc_state(agent, now)
    if state == PC_ONLINE:
        return ALREADY_ONLINE.format(pc=pc)
    if state == PC_REVOKED:
        return REVOKED.format(pc=pc)
    if not reports_net(agent.agent_version) or not cards(agent):
        return NO_CARD.format(pc=pc)
    if readiness(agent) == READY_OFF:
        return NOT_ARMED.format(pc=pc)
    at = _parse(record.get("at")) if record else None
    if at is not None and now - at < timedelta(seconds=REPEAT_WITHIN_SECONDS):
        return TOO_SOON.format(time=kyiv_day_clock(at, now))
    return None


async def wake(
    db: AsyncSession, agent: PrintAgent, source: str, actor: Worker | None = None
) -> dict:
    """Send the packet through every sender that can, or say why not.

    Raises ConflictError with the Ukrainian sentence; returns the row's
    `wake` dict (`verdict`) on success.
    """
    now = _now()
    pc = agents.pc_name(agent)
    record = await _read(agent.id)
    refusal = _blocked(agent, record, now)
    if refusal:
        raise ConflictError(refusal)

    # Every card that did not say `off`: an `unknown` one may still wake.
    macs = [card["mac"] for card in cards(agent) if card["wake"] != READY_OFF]
    fleet = list((await db.execute(select(PrintAgent))).scalars())
    relays = _neighbours(agent, fleet, now)
    server_sent = await _send_from_server(macs)
    if not server_sent and not relays:
        raise ConflictError(NOBODY_SENDS)
    for relay in relays:
        _queue_relay(relay.id, macs)

    via = ([VIA_SERVER] if server_sent else []) + [agents.pc_name(r) for r in relays]
    by = actor.full_name if actor is not None else ""
    record = {
        "at": now.isoformat(),
        "source": source,
        "by": by,
        "via": via,
        "unconfirmed": readiness(agent) != READY_ARMED,
    }
    await _write(agent.id, record)
    _awaiting.add(agent.id)

    db.add(
        AdminActionLog(
            admin_name=by or "Система",
            action_type=JOURNAL,
            description=f"Увімкнути ПК «{pc}»: сигнал {_via_words(via)}",
        )
    )
    await db.commit()
    logger.info(f"[ПРИСТРОЇ] {by or source}: wake sent for PC «{pc}» via {', '.join(via)}")
    await _repaint()
    # `at` was written a few lines above, so the verdict is always there.
    return verdict(record, pc, now) or {}


async def annotate(db: AsyncSession, pcs: list[dict]) -> dict:
    """The PC rows of «Пристрої» gain readiness, the last wake and the reason a
    wake cannot work; returns `waker` for the yellow line."""
    status = await waker_status()
    fleet = {a.id: a for a in (await db.execute(select(PrintAgent))).scalars()}
    now = _now()
    for row in pcs:
        agent = fleet.get(row["agent_id"])
        if agent is None:
            continue
        record = await _read(agent.id)
        pc = agents.pc_name(agent)
        shown = verdict(record, pc, now) if record else None
        if shown is not None and not shown["settled"]:
            # A restarted process still hears the PC's first poll.
            _awaiting.add(agent.id)
        blocked = _blocked(agent, record, now)
        if (
            blocked is None
            and not status["ok"]
            and not _neighbours(agent, list(fleet.values()), now)
        ):
            blocked = NOBODY_SENDS
        row["wake_ready"] = readiness(agent)
        row["wake"] = shown
        row["wake_blocked"] = blocked
    return status


async def _repaint() -> None:
    from services.ws_manager import manager

    await manager.notify_dashboard("devices")


def reset() -> None:
    """For the tests: the memory a fresh process has."""
    global _ping
    _relays.clear()
    _awaiting.clear()
    _ping = None
