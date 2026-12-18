"""Two acts the site may ask of a table's PC: restart its screen, reboot it («С-4»).

The owner's «управлять всем с сайта» (19.09.2026) meets the agent's deliberate
powerlessness -- `printagent`, no sudo, `NoNewPrivileges`. The door between them
is narrow on both sides: this module queues only these two kinds, and the polkit
rule `bootstrap.sh` installs (`scripts/station-agent/50-prometheya-agent.rules`)
lets `printagent` do exactly these two and nothing else. A compromised server can
blank a screen for half a minute or reboot a PC -- the outage a pulled plug
already is -- and cannot run a line of code on one.

**The box is in process memory, beside the print outbox, and dies with it.** A
command is a request to a PC that is polling right now; one that outlives a
backend restart would reboot a PC minutes after the person who asked for it
walked away. So: one command per PC at a time, fetched by its next poll (under
25 seconds), and the answer kept until the next command or the next restart --
the panel reads «команду надіслано, чекаємо…», then «виконано о HH:MM» or the
PC's own refusal.

**Refused, with the reason, when it would do harm or nothing:** a PC that is
printing (a reboot mid-run loses the labels in flight), a PC that is not polling
(the command would wait for a machine that is off), an agent below 1.1 (it does
not know the words), and a PC with no kiosk unit for «Перезапустити екран».
"""

from __future__ import annotations

import secrets
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from core.devices import reports_devices
from core.errors import ConflictError, NotFoundError, ValidationError
from core.logger import logger
from core.plural import plural
from database.models import AdminActionLog, PrintAgent, Worker, Workplace
from services import print_agent_service as agents

JOURNAL = "Пристрої"

RESTART_KIOSK = "restart_kiosk"
REBOOT = "reboot"
KINDS = (RESTART_KIOSK, REBOOT)

# A PC polls at least every 25 s, so a command nobody fetched in 90 s is a PC
# that stopped polling after the send -- switched off, or its agent stopped.
FETCH_WITHIN_SECONDS = 90
# The agent answers a restart within its own 30 s `systemctl` deadline and a
# reboot before it acts; 90 s after the fetch without an answer, the answer is
# not coming.
ANSWER_WITHIN_SECONDS = 90

UNKNOWN_KIND = "Невідома команда для ПК."
NO_SUCH_PC = "Такого ПК немає - оновіть сторінку «Пристрої»."
PC_NOT_ONLINE = (
    "ПК «{pc}» не на зв'язку - команду нікому забрати. Перевірте, чи він увімкнений і чи є мережа."
)
PC_TOO_OLD = (
    "Агент на ПК «{pc}» - версії {version}, а команди виконує агент 1.1. "
    "Оновіть його: запустіть bootstrap.sh на цьому ПК ще раз."
)
PC_NO_KIOSK = "На ПК «{pc}» немає екрана столу - перезапускати нічого."
PC_PRINTING = "На ПК «{pc}» триває друк: {n} у черзі. Спробуйте, коли друк закінчиться."
PC_BUSY = "Попередню команду для ПК «{pc}» ще не виконано - зачекайте хвилину."

_WHAT = {
    RESTART_KIOSK: "Перезапустити екран",
    REBOOT: "Перезавантажити ПК",
}


@dataclass
class _Command:
    id: str
    agent_id: int
    kind: str
    sent_at: datetime
    sent_by: str
    fetched_at: datetime | None = None
    answered_at: datetime | None = None
    status: str = "sent"  # sent → fetched → done | failed; expired / lost read lazily
    error: str = ""


# agent id -> its latest command, answered or not. One per PC: a second press
# while the first is on its way is refused, not queued behind it.
_latest: dict[int, _Command] = {}
# command id -> the agent it was handed to, for the ack.
_issued: dict[str, int] = {}


def _now() -> datetime:
    return datetime.now(UTC)


def _tables_line(db_tables: list[Workplace], units: list[str]) -> str:
    """« (стіл «Збирання 1»)» for the journal, or nothing for a PC with no screen."""
    labels = [t.label_uk for t in db_tables if t.code in units]
    if not labels:
        return ""
    names = ", ".join(f"«{label}»" for label in labels)
    return f" ({'стіл' if len(labels) == 1 else 'столи'} {names})"


def _kiosk_units(agent: PrintAgent) -> list[str]:
    report = agent.last_report if isinstance(agent.last_report, dict) else {}
    return [u for u in report.get("kiosk_units") or [] if isinstance(u, str)]


def _settle(command: _Command, now: datetime) -> _Command:
    """Turn a command whose answer is not coming into the state that says so."""
    if command.status == "sent" and now - command.sent_at > timedelta(seconds=FETCH_WITHIN_SECONDS):
        command.status = "expired"
        _issued.pop(command.id, None)
    elif (
        command.status == "fetched"
        and command.fetched_at is not None
        and now - command.fetched_at > timedelta(seconds=ANSWER_WITHIN_SECONDS)
    ):
        command.status = "lost"
        _issued.pop(command.id, None)
    return command


def status_of(agent_id: int, now: datetime | None = None) -> dict | None:
    """The PC's latest command as the panel draws it; None when none was sent."""
    command = _latest.get(agent_id)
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
    }


def recently_busy(agent_id: int, now: datetime, answered_within_seconds: int) -> bool:
    """«ПГ-6b» S4: a command waits for this PC, or one was answered moments ago.

    A reboot is acked before the PC acts on it, so the two minutes after the
    answer are the reboot itself.
    """
    if _pending(agent_id, now) is not None:
        return True
    command = _latest.get(agent_id)
    if command is None or command.answered_at is None:
        return False
    return now - command.answered_at < timedelta(seconds=answered_within_seconds)


def _pending(agent_id: int, now: datetime) -> _Command | None:
    command = _latest.get(agent_id)
    if command is None:
        return None
    _settle(command, now)
    return command if command.status in ("sent", "fetched") else None


async def send(db: AsyncSession, agent_id: int, kind: str, actor: Worker) -> dict:
    """Queue one of the two acts for this PC, or say why not."""
    if kind not in KINDS:
        raise ValidationError(UNKNOWN_KIND)
    agent = await db.get(PrintAgent, agent_id)
    if agent is None:
        raise NotFoundError(NO_SUCH_PC)
    # Imported here: device_admin imports this module for the page's status line.
    from services.device_admin import PC_ONLINE, pc_state

    pc = agents.pc_name(agent)
    now = _now()
    if pc_state(agent, now) != PC_ONLINE:
        raise ConflictError(PC_NOT_ONLINE.format(pc=pc))
    if not reports_devices(agent.agent_version):
        raise ConflictError(PC_TOO_OLD.format(pc=pc, version=agent.agent_version or "1.0"))
    units = _kiosk_units(agent)
    if kind == RESTART_KIOSK and not units:
        raise ConflictError(PC_NO_KIOSK.format(pc=pc))
    printing = agents.jobs_in_flight(agent.id)
    if printing:
        labels = f"{printing} {plural(printing, 'етикетка', 'етикетки', 'етикеток')}"
        raise ConflictError(PC_PRINTING.format(pc=pc, n=labels))
    if _pending(agent.id, now) is not None:
        raise ConflictError(PC_BUSY.format(pc=pc))

    command = _Command(
        id=secrets.token_urlsafe(12),
        agent_id=agent.id,
        kind=kind,
        sent_at=now,
        sent_by=actor.full_name,
    )
    previous = _latest.get(agent.id)
    if previous is not None:
        _issued.pop(previous.id, None)
    _latest[agent.id] = command
    _issued[command.id] = agent.id

    tables = list((await db.execute(select(Workplace).where(Workplace.code.in_(units)))).scalars())
    where = _tables_line(tables, units)
    verb = "Перезапустив екран на ПК" if kind == RESTART_KIOSK else "Перезавантажив ПК"
    db.add(
        AdminActionLog(
            admin_name=actor.full_name,
            action_type=JOURNAL,
            description=f"{verb} «{pc}»{where}",
        )
    )
    await db.commit()
    # The poll held open right now is released, so the PC takes the command in
    # a second rather than at the end of its 25-second hold.
    agents.wake(agent.id)
    logger.info(f"[ПРИСТРОЇ] {actor.full_name}: {_WHAT[kind]} - ПК «{pc}»")
    await _repaint()
    return {"status": "sent", "kind": kind}


def take(agent_id: int) -> list[dict]:
    """What the poll hands the PC: its command, once, if one is waiting."""
    command = _latest.get(agent_id)
    if command is None or command.status != "sent":
        return []
    now = _now()
    _settle(command, now)
    if command.status != "sent":
        return []
    command.status = "fetched"
    command.fetched_at = now
    return [{"id": command.id, "kind": command.kind}]


async def answer(
    db: AsyncSession, agent: PrintAgent, command_id: str, status: str, error: str
) -> bool:
    """The PC says what came of it. False when it was never handed this id."""
    if _issued.get(command_id) != agent.id:
        return False
    _issued.pop(command_id, None)
    command = _latest.get(agent.id)
    if command is None or command.id != command_id:
        return True
    command.status = "done" if status == "done" else "failed"
    command.answered_at = _now()
    command.error = error[:300]
    pc = agents.pc_name(agent)
    if command.status == "done":
        text = (
            f"ПК «{pc}»: екран перезапущено"
            if command.kind == RESTART_KIOSK
            else f"ПК «{pc}» прийняв команду на перезавантаження"
        )
    else:
        text = f"ПК «{pc}» не виконав «{_WHAT[command.kind]}»: {command.error or 'без пояснення'}"
    db.add(AdminActionLog(admin_name=pc, action_type=JOURNAL, description=text))
    await db.commit()
    await _repaint()
    return True


async def _repaint() -> None:
    from services.ws_manager import manager

    await manager.notify_dashboard("devices")


def reset() -> None:
    """For the tests: the box as a fresh process has it."""
    _latest.clear()
    _issued.clear()
