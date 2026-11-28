"""The table PC's agent updates itself, and never while its table works («ПГ-6b», P-175).

The server's half of the update. The PC's half -- the download, the signature
check, the trial and the fallback -- is the agent's and the launcher's
(`station_agent/`); this module never runs a line on a PC and cannot make one
run: the PC verifies every file against a key that is not on this server
(D2). What the server decides is only **when** a PC is told that a newer
version exists, and it tells nobody whose table works.

**The release is this image's own file**, read once per process: the
`station_agent/agent.py` beside this code, its detached signature `agent.py.sig`
and `release_signers`. A build without the signature offers nothing and the
panel says so once, above the PCs (D12) -- there is no upload step, a deploy
that brings a new signed file is the release.

**An offer needs every guard true at the moment of the poll** (D6): S1 nobody
seated, S2 no scan in ten minutes, S3 no print in ten minutes and no open run,
S4 no command, S5 a steady PC, S6 a steady server, S7 the order of D8 (the
canary first, then waves of five, a bad start halts everybody), S8 the switch
and the hold, S9 no repeat of what already failed here. `check` answers with
the first guard that said no, which is what the tests and the panel read.
«Оновити зараз» (D9) is a person's decision: it skips S1, S5, S6, S7, S8's
switch and S9, and keeps everything else.

**Every attempt is a row** (`agent_updates`, D11), so a deploy in the middle of
a rollout forgets nothing. A row nobody moved on is closed lazily: `offered`
after five minutes as `deferred`, `staged` after fifteen as `failed (hang)` --
the PC's own fallback has run by then.
"""

from __future__ import annotations

import hashlib
import html
import logging
import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

from sqlalchemy import Select, func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from core.errors import ConflictError, NotFoundError, ValidationError
from core.permissions import Permission
from core.plural import plural
from core.timeutils import start_of_day_kyiv, to_kyiv
from database.models import (
    AdminActionLog,
    AgentUpdate,
    LabelRun,
    PrintAgent,
    ProductionSettings,
    ScanRefusal,
    StageEvent,
    Worker,
    WorkplaceBinding,
)
from services import print_agent_service as agents
from services import station_commands

logger = logging.getLogger(f"prometheya.{__name__}")

JOURNAL = "Пристрої"

# ==========================================
# THE RELEASE
# ==========================================

RELEASE_DIR = Path(__file__).resolve().parent.parent / "station_agent"
AGENT_FILE = "agent.py"
SIGNATURE_FILE = "agent.py.sig"
SIGNERS_FILE = "release_signers"
# The agent refuses a bigger download (A2); so does the server's copy.
MAX_RELEASE_BYTES = 512 * 1024

# The same line the launcher and the agent read (P-175 «The wire»):
# `AGENT_VERSION = "1.4"` -- digits, one to four parts, nothing else on the
# line. A looser rule here would offer a release every PC refuses as `version`,
# and `version` halts the rollout (review «pg6r», finding 7).
VERSION_LINE = re.compile(r'^AGENT_VERSION = "([0-9]{1,6}(?:\.[0-9]{1,6}){0,3})"$', re.MULTILINE)
INSTALLER_LINE = re.compile(r"^REQUIRES_INSTALLER = ([0-9]{1,4})$", re.MULTILINE)

# The first agent that can update itself, and the installer generation that
# brings its launcher (D14). Below either, the PC «сам не оновлюється».
SELF_UPDATE_SINCE = (1, 3)
INSTALLER_GENERATION = 3


def version_tuple(version: str | None) -> tuple[int, ...] | None:
    """«1.10» → (1, 10): versions compare as tuples of ints, so 1.10 is above 1.9."""
    if not version:
        return None
    pieces = version.split(".")
    if not all(p.isascii() and p.isdigit() for p in pieces):
        return None
    return tuple(int(p) for p in pieces)


@dataclass(frozen=True)
class Release:
    """The agent this image carries, as the server offers it."""

    signed: bool
    version: str | None = None
    sha256: str | None = None
    size: int = 0
    requires_installer: int = 0
    body: bytes = b""
    signature: bytes = b""

    @property
    def key(self) -> tuple[int, ...]:
        return version_tuple(self.version) or ()


def read_release(directory: Path) -> Release:
    """Read the three files once. Anything missing or malformed is «no release».

    The signature is not verified here: this server holds no tool and no
    reason to -- the PC verifies it against its own root-owned signers file,
    and only that check decides. What is checked is that there is something
    to verify: the file, a non-empty signature, the signers file, a version.
    """
    try:
        body = (directory / AGENT_FILE).read_bytes()
        signature = (directory / SIGNATURE_FILE).read_bytes()
        signers = (directory / SIGNERS_FILE).read_bytes()
    except OSError:
        return Release(signed=False)
    if not body or not signature.strip() or not signers.strip():
        return Release(signed=False)
    if len(body) > MAX_RELEASE_BYTES:
        return Release(signed=False)
    text = body.decode("utf-8", errors="replace")
    found = VERSION_LINE.search(text)
    if found is None:
        return Release(signed=False)
    installer = INSTALLER_LINE.search(text)
    return Release(
        signed=True,
        version=found.group(1),
        sha256=hashlib.sha256(body).hexdigest(),
        size=len(body),
        requires_installer=int(installer.group(1)) if installer else 0,
        body=body,
        signature=signature,
    )


_release: Release | None = None


def release() -> Release:
    """This process's release, read on first use and never again."""
    global _release
    if _release is None:
        _release = read_release(RELEASE_DIR)
        if _release.signed:
            logger.info(f"[АГЕНТ] Реліз агента {_release.version} ({_release.sha256})")
        else:
            logger.info("[АГЕНТ] У збірці немає підпису агента — оновлення не пропонуються")
    return _release


def use_release(directory: Path | None) -> Release:
    """For the tests: read a fake release dir, or forget the cached one (None)."""
    global _release
    _release = read_release(directory) if directory is not None else None
    return _release or release()


# ==========================================
# THE NUMBERS
# ==========================================

QUIET_MINUTES = 10  # S2 and S3: no scan, no print
COMMAND_SETTLE_SECONDS = 120  # S4: a reboot in progress
STEADY_MINUTES = 3  # S5: polls without a gap
MIN_UPTIME_SECONDS = 180  # S5
SERVER_STEADY_MINUTES = 5  # S6
CANARY_PROOF_MINUTES = 30  # D8
CANARY_SILENT_HOURS = 24  # D8: a canary off this long hands the turn on
WAVE = 5  # D8: PCs in flight at once after the canary
BUSY_RETRY_MINUTES = 2  # S9
TROUBLE_RETRY_MINUTES = 10  # S9
TROUBLE_PER_DAY = 3  # S9
OFFERED_FOR_MINUTES = 5  # D11
STAGED_FOR_MINUTES = 15  # D11
DONE_SHOWN_HOURS = 24  # D12
ROLLOUT_TOLD_TTL = 180 * 24 * 3600

OPEN = ("offered", "staged")
BY_AUTO = "auto"
BY_BUTTON = "button"

# What the PC may say (D7's A-codes, and the launcher's three ways back).
REFUSAL_REASONS = (
    "version",
    "download",
    "sha256",
    "signature",
    "installer",
    "compile",
    "selftest",
    "disk",
    "busy",
)
ROLLBACK_REASONS = ("crash", "hang", "network")
# D8: these prove the version bad, so it stops for every PC; `download`,
# `disk`, `network` and `installer` are the PC's own trouble and halt nothing.
HALT_REASONS = ("signature", "sha256", "version", "compile", "selftest", "crash", "hang")
TROUBLE_REASONS = ("download", "disk", "network")

# D12's reasons, as the card and the journal say them.
REASON_WORDS = {
    "signature": "підпис не збігся",
    "sha256": "файл прийшов пошкодженим",
    "version": "версія не новіша за встановлену",
    "compile": "не пройшла перевірку на ПК",
    "selftest": "не пройшла перевірку на ПК",
    "crash": "впала під час запуску",
    "hang": "зависла після запуску",
    "disk": "на ПК немає місця",
    "download": "файл не завантажився",
    "installer": "потрібне ручне встановлення",
}

# ==========================================
# THE SENTENCES (P-175 D12, D13 -- copied, not rephrased)
# ==========================================

NEWEST = "Агент {v} — найновіший"
UNSIGNED = "Оновлення агентів вимкнено: у цій збірці сайту немає підпису агента."
OLD_AGENT = "Агент {v} сам не оновлюється. Його ставлять один раз вручну: bootstrap.sh на цьому ПК."
NEEDS_INSTALLER = "Версія {n} потребує ручного встановлення: bootstrap.sh на цьому ПК."
HALTED = "Версію {n} зупинено: вона не запустилась на ПК «{pc}». Чекаємо наступну версію."
HELD = "Агент {v}. Оновлення для цього ПК вимкнено."
SCANNED_AGO = (
    "За столом «{table}» сканували {m} хв тому. Агент оновлюють, коли стіл не працює 10 хвилин."
)
PRINTED_AGO = "На ПК «{pc}» друкували {m} хв тому. Агент оновлюють, коли друку немає 10 хвилин."

DONE_LINE = "Агент на ПК «{pc}» оновлено {v} → {n} ({how})"
FAILED_LINE = "Агент на ПК «{pc}»: версія {n} не запустилась ({reason}), ПК працює на {v}"
HALT_MESSAGE = (
    "Оновлення агентів до {n} зупинено: на ПК «{pc}» версія не запустилась ({reason}). "
    "Решта ПК лишаються на своїх версіях."
)
ROLLOUT_MESSAGE = "Агент {n} стоїть на всіх ПК, що оновлюються самі: {k}."

BAD_ACK = "Ця відповідь не підходить до стану оновлення."
# The `staged` ack re-ran the guards and one said no; the PC undoes its trial and
# answers `refused busy` (review «pg6r», finding 1).
NOT_NOW = "ПК «{pc}» зараз не можна оновлювати: стіл почав працювати."


# ==========================================
# THE PC'S OWN FACTS
# ==========================================


def self_update_of(agent: PrintAgent) -> dict | None:
    report = agent.last_report if isinstance(agent.last_report, dict) else {}
    facts = report.get("self_update")
    return facts if isinstance(facts, dict) else None


def generation_of(agent: PrintAgent) -> int:
    facts = self_update_of(agent)
    generation = facts.get("generation") if facts else None
    return generation if isinstance(generation, int) else 0


def failed_here(agent: PrintAgent) -> list[str]:
    facts = self_update_of(agent)
    failed = facts.get("failed") if facts else None
    return [v for v in failed if isinstance(v, str)] if isinstance(failed, list) else []


def capable(agent: PrintAgent) -> bool:
    """Whether this PC can take an update at all: agent 1.3+ and generation 3+.

    A PC that reports no `self_update`, a lower generation or an older agent
    «сам не оновлюється» and never gets an offer or an attempt row.
    """
    if agent.revoked_at is not None or agent.key_hash is None:
        return False
    key = version_tuple(agent.agent_version)
    if key is None or key < SELF_UPDATE_SINCE:
        return False
    return generation_of(agent) >= INSTALLER_GENERATION


def uptime_of(agent: PrintAgent) -> int | None:
    report = agent.last_report if isinstance(agent.last_report, dict) else {}
    uptime = report.get("uptime_seconds")
    return uptime if isinstance(uptime, int) else None


async def plant_settings(db: AsyncSession) -> ProductionSettings:
    # Imported here: production_service is a large module with its own imports.
    from services.production_service import ensure_settings

    return await ensure_settings(db)


# ==========================================
# THE LEDGER
# ==========================================


async def open_attempt(db: AsyncSession, agent_id: int) -> AgentUpdate | None:
    return (
        await db.execute(
            select(AgentUpdate).where(AgentUpdate.agent_id == agent_id, AgentUpdate.state.in_(OPEN))
        )
    ).scalar_one_or_none()


async def settle(db: AsyncSession, now: datetime, agent_id: int | None = None) -> list[int]:
    """Close the rows nobody moved on (D11); returns the ids closed as `failed (hang)`.

    `offered` after five minutes is `deferred` with no reason: the PC never
    took it (switched off, or an agent that ignores the key). `staged` after
    fifteen is `failed (hang)`: the new version never said «running», and the
    launcher's own fallback has run by then. Flushes; the caller commits.
    """
    offered = update(AgentUpdate).where(
        AgentUpdate.state == "offered",
        AgentUpdate.offered_at < now - timedelta(minutes=OFFERED_FOR_MINUTES),
    )
    staged = update(AgentUpdate).where(
        AgentUpdate.state == "staged",
        AgentUpdate.staged_at < now - timedelta(minutes=STAGED_FOR_MINUTES),
    )
    if agent_id is not None:
        offered = offered.where(AgentUpdate.agent_id == agent_id)
        staged = staged.where(AgentUpdate.agent_id == agent_id)
    await db.execute(
        offered.values(state="deferred", reason=None, finished_at=now).execution_options(
            synchronize_session=False
        )
    )
    hung = (
        await db.execute(
            staged.values(state="failed", reason="hang", finished_at=now)
            .returning(AgentUpdate.id, AgentUpdate.agent_id)
            .execution_options(synchronize_session=False)
        )
    ).all()
    for _, owner in hung:
        agents.clear_updating(owner)
    return [row_id for row_id, _ in hung]


async def halt_of(db: AsyncSession, version: str) -> AgentUpdate | None:
    """The first attempt that proved this version bad, or None (D8)."""
    return (
        await db.execute(
            select(AgentUpdate)
            .where(
                AgentUpdate.to_version == version,
                AgentUpdate.state.in_(("failed", "refused")),
                AgentUpdate.reason.in_(HALT_REASONS),
            )
            .order_by(AgentUpdate.finished_at, AgentUpdate.id)
            .limit(1)
        )
    ).scalar_one_or_none()


async def _insert_attempt(
    db: AsyncSession,
    agent: PrintAgent,
    rel: Release,
    *,
    by: str,
    actor_name: str | None,
    now: datetime,
) -> int | None:
    """One open row per PC, against the partial unique index (invariant 8)."""
    statement = (
        pg_insert(AgentUpdate)
        .values(
            agent_id=agent.id,
            from_version=agent.agent_version or "",
            to_version=rel.version,
            by=by,
            actor_name=actor_name,
            offered_at=now,
            state="offered",
        )
        .on_conflict_do_nothing(
            index_elements=["agent_id"],
            index_where=AgentUpdate.state.in_(OPEN),
        )
        .returning(AgentUpdate.id)
    )
    return (await db.execute(statement)).scalar_one_or_none()


def _offer(row_id: int, rel: Release) -> dict:
    return {"attempt": row_id, "version": rel.version, "sha256": rel.sha256, "size": rel.size}


# ==========================================
# D6 + D8 + D9: MAY THIS PC BE OFFERED THE RELEASE NOW?
# ==========================================


@dataclass(frozen=True)
class Verdict:
    """The answer to «offer now?»: `ok`, or the guard that said no and its sentence."""

    ok: bool
    code: str = "ok"
    detail: str = ""
    canary: str | None = None


YES = Verdict(ok=True)


def _no(code: str, detail: str = "", canary: str | None = None) -> Verdict:
    return Verdict(ok=False, code=code, detail=detail, canary=canary)


def _minutes(since: datetime, now: datetime) -> int:
    return max(0, int((now - since).total_seconds() // 60))


@dataclass(frozen=True)
class _Fleet:
    """The PCs that update themselves, the canary among them, and whether it proved N."""

    pcs: list[PrintAgent]
    canary: PrintAgent | None
    proved: bool


async def _fleet(
    db: AsyncSession, rel: Release, settings: ProductionSettings, now: datetime
) -> _Fleet:
    rows = list(
        (
            await db.execute(
                select(PrintAgent)
                .where(PrintAgent.revoked_at.is_(None), PrintAgent.key_hash.is_not(None))
                .order_by(PrintAgent.id)
            )
        ).scalars()
    )
    pcs = [pc for pc in rows if capable(pc)]
    canary = pick_canary(pcs, settings.agent_canary_id, rel, now)
    proved = canary is not None and await canary_proved(db, canary, rel, now)
    return _Fleet(pcs=pcs, canary=canary, proved=proved)


def pick_canary(
    pcs: list[PrintAgent], chosen_id: int | None, rel: Release, now: datetime
) -> PrintAgent | None:
    """D8: the PC named in the setting, else the lowest id -- skipping one off for 24 h.

    A held PC and one whose installer is below the release's never take it, so
    neither may be the canary: every other PC would wait on it for ever (review
    «pg6r», finding 5). A candidate already on the release keeps the turn
    however long it is off: its proof is made. Otherwise a PC silent for a day
    while an update waits hands the turn to the next.
    """
    ordered = sorted(pcs, key=lambda pc: (pc.id != chosen_id, pc.id))
    for pc in ordered:
        if pc.update_hold or generation_of(pc) < rel.requires_installer:
            continue
        if (version_tuple(pc.agent_version) or ()) >= rel.key:
            return pc
        seen = pc.last_seen_at
        if seen is not None and now - _aware(seen) <= timedelta(hours=CANARY_SILENT_HOURS):
            return pc
    return None


def _aware(at: datetime) -> datetime:
    return at if at.tzinfo is not None else at.replace(tzinfo=UTC)


async def canary_proved(db: AsyncSession, canary: PrintAgent, rel: Release, now: datetime) -> bool:
    """Its attempt at N is `done` for thirty minutes and it still polls with N."""
    if (version_tuple(canary.agent_version) or ()) < rel.key:
        return False
    found = (
        await db.execute(
            select(AgentUpdate.id)
            .where(
                AgentUpdate.agent_id == canary.id,
                AgentUpdate.to_version == rel.version,
                AgentUpdate.state == "done",
                AgentUpdate.finished_at <= now - timedelta(minutes=CANARY_PROOF_MINUTES),
            )
            .limit(1)
        )
    ).scalar_one_or_none()
    return found is not None


async def _s9(db: AsyncSession, agent: PrintAgent, rel: Release, now: datetime) -> Verdict | None:
    """S9: what already failed here is not repeated, and trouble backs off."""
    ever_failed = (
        await db.execute(
            select(AgentUpdate.id)
            .where(
                AgentUpdate.agent_id == agent.id,
                AgentUpdate.to_version == rel.version,
                AgentUpdate.state == "failed",
            )
            .limit(1)
        )
    ).scalar_one_or_none()
    if ever_failed is not None:
        return _no("s9")
    today = list(
        (
            await db.execute(
                select(AgentUpdate)
                .where(
                    AgentUpdate.agent_id == agent.id,
                    AgentUpdate.offered_at >= start_of_day_kyiv(to_kyiv(now).date()),
                )
                .order_by(AgentUpdate.offered_at.desc())
            )
        ).scalars()
    )
    trouble = [r for r in today if r.reason in TROUBLE_REASONS]
    if len(trouble) >= TROUBLE_PER_DAY:
        return _no("s9")
    last = today[0] if today else None
    if last is not None and last.finished_at is not None:
        since = now - _aware(last.finished_at)
        if last.reason == "busy" and since < timedelta(minutes=BUSY_RETRY_MINUTES):
            return _no("s9")
        if last.reason in TROUBLE_REASONS and since < timedelta(minutes=TROUBLE_RETRY_MINUTES):
            return _no("s9")
    return None


async def _table_ids(db: AsyncSession, agent: PrintAgent) -> dict[int, str]:
    """T(pc): the tables its printers print for and the tables its screen shows."""
    from services.device_inventory import tables_of

    return {t.id: t.label_uk for t in await tables_of(db, agent)}


def seated_query(ids: list[int]) -> Select:
    """S1, on `uq_workplace_bindings_open_wp`, the partial index of the open bindings."""
    return (
        select(WorkplaceBinding.id)
        .where(WorkplaceBinding.workplace_id.in_(ids), WorkplaceBinding.released_at.is_(None))
        .limit(1)
    )


def scan_queries(ids: list[int], cutoff: datetime) -> list[Select]:
    """S2: the latest scan and the latest refused scan per table since the cutoff.

    Each WHERE leads with `workplace_id`, then the time -- the column order of
    `ix_stage_events_workplace_scanned` and `ix_scan_refusals_workplace_at`
    (invariant 20).
    """
    return [
        select(column_wp, func.max(column_at))
        .select_from(model)
        .where(column_wp.in_(ids), column_at >= cutoff)
        .group_by(column_wp)
        for column_wp, column_at, model in (
            (StageEvent.workplace_id, StageEvent.scanned_at, StageEvent),
            (ScanRefusal.workplace_id, ScanRefusal.at, ScanRefusal),
        )
    ]


def open_run_query(ids: list[int]) -> Select:
    """S3: a run still printing or waiting for the table, on `ix_label_runs_open_workplace`."""
    return (
        select(LabelRun)
        .where(LabelRun.workplace_id.in_(ids), LabelRun.state.in_(("printing", "stopped")))
        .limit(1)
    )


async def _seated(db: AsyncSession, ids: list[int]) -> bool:
    if not ids:
        return False
    return (await db.execute(seated_query(ids))).scalar_one_or_none() is not None


async def _last_scan(
    db: AsyncSession, ids: list[int], now: datetime
) -> tuple[int, datetime] | None:
    """S2: the latest scan or refused scan at T(pc) within ten minutes, and its table."""
    if not ids:
        return None
    found: list[tuple[int, datetime]] = []
    for query in scan_queries(ids, now - timedelta(minutes=QUIET_MINUTES)):
        rows = await db.execute(query)
        found += [(wp, _aware(at)) for wp, at in rows.all() if wp is not None and at is not None]
    if not found:
        return None
    return max(found, key=lambda pair: pair[1])


async def _open_run(db: AsyncSession, ids: list[int]) -> LabelRun | None:
    if not ids:
        return None
    return (await db.execute(open_run_query(ids))).scalar_one_or_none()


def _labels(n: int) -> str:
    return f"{n} {plural(n, 'етикетка', 'етикетки', 'етикеток')}"


async def check(
    db: AsyncSession,
    agent: PrintAgent,
    rel: Release,
    now: datetime,
    *,
    by: str = BY_AUTO,
    settings: ProductionSettings | None = None,
) -> Verdict:
    """D6's S1–S9 (or D9's subset for the button) as one answer, the first «no» winning.

    The cheap guards first -- the release, the PC's own facts, process memory
    -- then the table's rows, and the fleet last, read only for a PC that is
    idle.
    """
    pc = agents.pc_name(agent)
    v = agent.agent_version or "?"
    auto = by == BY_AUTO
    if not rel.signed:
        return _no("unsigned", UNSIGNED)
    if not capable(agent):
        return _no("old_agent", OLD_AGENT.format(v=v))
    if (version_tuple(agent.agent_version) or ()) >= rel.key:
        return _no("newest", NEWEST.format(v=v))
    if generation_of(agent) < rel.requires_installer:
        return _no("installer", NEEDS_INSTALLER.format(n=rel.version))
    # A1 on the PC would refuse with `version` -- which would halt everybody.
    if rel.version in failed_here(agent):
        return _no("failed_here", HALTED.format(n=rel.version, pc=pc))
    halt = await halt_of(db, str(rel.version))
    if halt is not None:
        halting = await db.get(PrintAgent, halt.agent_id)
        name = agents.pc_name(halting) if halting is not None else pc
        return _no("halted", HALTED.format(n=rel.version, pc=name))
    if agent.update_hold:
        return _no("held", HELD.format(v=v))
    settings = settings or await plant_settings(db)
    if auto and not settings.agent_auto_update:
        return _no("s8")

    from services.device_admin import PC_ONLINE, pc_state

    if pc_state(agent, now) != PC_ONLINE:
        return _no("offline", station_commands.PC_NOT_ONLINE.format(pc=pc))
    if auto and now - agents.PROCESS_STARTED_AT < timedelta(minutes=SERVER_STEADY_MINUTES):
        return _no("s6")
    if auto:
        steady = agents.steady_since(agent.id)
        uptime = uptime_of(agent)
        if (
            steady is None
            or now - steady < timedelta(minutes=STEADY_MINUTES)
            or uptime is None
            or uptime < MIN_UPTIME_SECONDS
        ):
            return _no("s5")
    if station_commands.recently_busy(agent.id, now, COMMAND_SETTLE_SECONDS):
        return _no("s4", station_commands.PC_BUSY.format(pc=pc))
    in_flight = agents.jobs_in_flight(agent.id)
    if in_flight:
        return _no("s3", station_commands.PC_PRINTING.format(pc=pc, n=_labels(in_flight)))
    acked = agents.last_acked(agent.id)
    if acked is not None and now - acked < timedelta(minutes=QUIET_MINUTES):
        return _no("s3", PRINTED_AGO.format(pc=pc, m=_minutes(acked, now)))
    if auto:
        backoff = await _s9(db, agent, rel, now)
        if backoff is not None:
            return backoff

    tables = await _table_ids(db, agent)
    ids = list(tables)
    if auto and await _seated(db, ids):
        return _no("s1")
    scan = await _last_scan(db, ids, now)
    if scan is not None:
        table_id, at = scan
        return _no("s2", SCANNED_AGO.format(table=tables[table_id], m=_minutes(at, now)))
    run = await _open_run(db, ids)
    if run is not None:
        left = len(run.unprinted or []) or max(1, run.requested - (run.printed or 0))
        return _no("s3", station_commands.PC_PRINTING.format(pc=pc, n=_labels(left)))

    if auto:
        fleet = await _fleet(db, rel, settings, now)
        if fleet.canary is not None and fleet.canary.id != agent.id:
            if not fleet.proved:
                return _no("s7", canary=agents.pc_name(fleet.canary))
            flying = (
                await db.execute(
                    select(func.count(AgentUpdate.id)).where(
                        AgentUpdate.state.in_(OPEN),
                        AgentUpdate.to_version == rel.version,
                        AgentUpdate.agent_id != fleet.canary.id,
                        AgentUpdate.agent_id != agent.id,
                    )
                )
            ).scalar_one()
            if flying >= WAVE:
                return _no("s7")
    return YES


# ==========================================
# THE POLL AND THE BUTTON
# ==========================================


async def offer_for(
    db: AsyncSession, agent: PrintAgent, now: datetime | None = None
) -> dict | None:
    """The poll answer's `update` key, or None (P-175 «The wire»).

    Asked only at the end of a poll that brought no job and no command. An
    open `offered` row -- the button's, or an automatic one the PC has not
    acted on yet -- is handed out again while its own guards still hold.
    """
    rel = release()
    if not rel.signed or not capable(agent):
        return None
    now = now or datetime.now(UTC)
    hung = await settle(db, now, agent.id)
    if hung:
        await announce_failures(db, hung)
    current = await open_attempt(db, agent.id)
    if current is not None:
        await db.commit()
        if current.state != "offered" or current.to_version != rel.version:
            return None
        verdict = await check(db, agent, rel, now, by=current.by)
        return _offer(current.id, rel) if verdict.ok else None
    verdict = await check(db, agent, rel, now, by=BY_AUTO)
    if not verdict.ok:
        await db.commit()
        return None
    row_id = await _insert_attempt(db, agent, rel, by=BY_AUTO, actor_name=None, now=now)
    await db.commit()
    if row_id is None:
        return None
    logger.info(f"[АГЕНТ] ПК «{agents.pc_name(agent)}»: запропоновано агент {rel.version}")
    await _repaint()
    return _offer(row_id, rel)


async def press(db: AsyncSession, agent_id: int, actor: Worker) -> dict:
    """«Оновити зараз» (D9): the guards the button keeps, then an `offered` row by `button`."""
    agent = await db.get(PrintAgent, agent_id)
    if agent is None:
        raise NotFoundError(station_commands.NO_SUCH_PC)
    rel = release()
    now = datetime.now(UTC)
    hung = await settle(db, now, agent.id)
    if hung:
        await announce_failures(db, hung)
    if await open_attempt(db, agent.id) is not None:
        await db.commit()
        raise ConflictError(station_commands.PC_BUSY.format(pc=agents.pc_name(agent)))
    verdict = await check(db, agent, rel, now, by=BY_BUTTON)
    if not verdict.ok:
        await db.commit()
        raise ConflictError(
            verdict.detail or station_commands.PC_BUSY.format(pc=agents.pc_name(agent))
        )
    row_id = await _insert_attempt(
        db, agent, rel, by=BY_BUTTON, actor_name=actor.full_name, now=now
    )
    await db.commit()
    if row_id is None:
        raise ConflictError(station_commands.PC_BUSY.format(pc=agents.pc_name(agent)))
    # The poll held open right now is released, so the PC takes it in a second.
    agents.wake(agent.id)
    logger.info(f"[АГЕНТ] {actor.full_name}: оновити агент на ПК «{agents.pc_name(agent)}»")
    await _repaint()
    return {"attempt": row_id, "version": rel.version}


async def set_hold(db: AsyncSession, agent_id: int, held: bool, actor: Worker) -> dict:
    """«Не оновлювати цей ПК» (D10), journaled (D13)."""
    agent = await db.get(PrintAgent, agent_id)
    if agent is None:
        raise NotFoundError(station_commands.NO_SUCH_PC)
    if bool(agent.update_hold) != held:
        agent.update_hold = held
        verb = "Вимкнув" if held else "Увімкнув"
        db.add(
            AdminActionLog(
                admin_name=actor.full_name,
                action_type=JOURNAL,
                description=f"{verb} оновлення для ПК «{agents.pc_name(agent)}»",
            )
        )
    await db.commit()
    await _repaint()
    return {"held": held}


async def set_settings(
    db: AsyncSession,
    actor: Worker,
    *,
    auto: bool | None = None,
    canary_id: int | None = None,
    canary_given: bool = False,
) -> dict:
    """The switch and the canary (D8, D10). A switch flipped is a journal line (D13)."""
    settings = await plant_settings(db)
    if auto is not None and bool(settings.agent_auto_update) != auto:
        settings.agent_auto_update = auto
        verb = "Увімкнув" if auto else "Вимкнув"
        db.add(
            AdminActionLog(
                admin_name=actor.full_name,
                action_type=JOURNAL,
                description=f"{verb} самостійне оновлення агентів",
            )
        )
    if canary_given and settings.agent_canary_id != canary_id:
        name = None
        if canary_id is not None:
            chosen = await db.get(PrintAgent, canary_id)
            if chosen is None:
                raise NotFoundError(station_commands.NO_SUCH_PC)
            name = agents.pc_name(chosen)
        settings.agent_canary_id = canary_id
        db.add(
            AdminActionLog(
                admin_name=actor.full_name,
                action_type=JOURNAL,
                description=(
                    f"Першим нову версію агента перевіряє ПК «{name}»"
                    if name
                    else "Першим нову версію агента перевіряє ПК з найменшим номером"
                ),
            )
        )
    await db.commit()
    await _repaint()
    return {"auto": bool(settings.agent_auto_update), "canary_id": settings.agent_canary_id}


# ==========================================
# THE PC'S ANSWER
# ==========================================


async def ack(
    db: AsyncSession, agent: PrintAgent, attempt_id: int, version: str, status: str, reason: str
) -> bool:
    """`POST /api/v1/agent/update/ack`: move the row. False -- not this PC's attempt."""
    row = (
        await db.execute(
            select(AgentUpdate)
            .where(AgentUpdate.id == attempt_id, AgentUpdate.agent_id == agent.id)
            .with_for_update()
        )
    ).scalar_one_or_none()
    if row is None or row.to_version != version:
        return False
    if status == "refused" and reason not in REFUSAL_REASONS:
        raise ValidationError(BAD_ACK)
    if status == "rolled_back" and reason not in ROLLBACK_REASONS:
        raise ValidationError(BAD_ACK)

    now = datetime.now(UTC)
    pc = agents.pc_name(agent)
    # A row the server closed lazily may still be moved on by the PC's own
    # word: an offer taken after five minutes, a trial ended after fifteen.
    lazily_closed = (row.state == "deferred" and row.reason is None) or (
        row.state == "failed" and row.reason == "hang" and row.staged_at is not None
    )
    failed_now: list[int] = []
    done_now = False

    if status == "staged":
        if row.state == "offered" or (row.state == "deferred" and row.reason is None):
            if row.state == "deferred" and await open_attempt(db, agent.id) is not None:
                return True
            # The guards once more, as at the poll that repeated the offer: a
            # seat taken or a scan made in between keeps the PC on its version.
            rel = release()
            verdict = (
                await check(db, agent, rel, now, by=row.by)
                if rel.version == row.to_version
                else _no("release")
            )
            if not verdict.ok:
                # Nothing was written; the commit ends the row lock.
                await db.commit()
                logger.info(
                    f"[АГЕНТ] ПК «{pc}»: перезапуск на {version} відхилено ({verdict.code})"
                )
                raise ConflictError(verdict.detail or NOT_NOW.format(pc=pc))
            row.state = "staged"
            row.staged_at = now
            row.finished_at = None
            agents.note_updating(agent.id, pc, now)
    elif status == "running":
        if row.state in OPEN or lazily_closed:
            row.state = "done"
            row.reason = None
            row.finished_at = now
            # The poll that follows will say so too; the panel need not wait.
            agent.agent_version = version
            agents.clear_updating(agent.id)
            done_now = True
    elif status == "refused":
        if row.state in OPEN:
            row.state = "refused"
            row.reason = reason
            row.finished_at = now
            agents.clear_updating(agent.id)
            if reason != "busy":
                failed_now.append(row.id)
    elif status == "rolled_back":
        if row.state in OPEN or lazily_closed:
            was_failed = row.state == "failed"
            row.state = "deferred" if reason == "network" else "failed"
            row.reason = reason
            row.finished_at = now
            agents.clear_updating(agent.id)
            if row.state == "failed" and not was_failed:
                failed_now.append(row.id)
        elif row.state == "done" and reason in ("crash", "hang"):
            # The launcher's fall-back after promotion (review «pg6r», finding 4):
            # the version answered «running» and then kept crashing. It is
            # failed here like a trial that crashed, and the halt rules apply.
            row.state = "failed"
            row.reason = reason
            row.finished_at = now
            failed_now.append(row.id)
    else:
        raise ValidationError(BAD_ACK)
    await db.flush()

    if done_now:
        how = "сам" if row.by == BY_AUTO else f"кнопкою — {row.actor_name or '?'}"
        db.add(
            AdminActionLog(
                admin_name=row.actor_name if row.by == BY_BUTTON and row.actor_name else pc,
                action_type=JOURNAL,
                description=DONE_LINE.format(pc=pc, v=row.from_version, n=row.to_version, how=how),
            )
        )
        logger.info(f"[АГЕНТ] ПК «{pc}»: агент {row.from_version} → {row.to_version}")
    await db.commit()
    if failed_now:
        await announce_failures(db, failed_now)
    if done_now:
        await _tell_rollout_end(db, row.to_version)
    await _repaint()
    return True


async def announce_failures(db: AsyncSession, row_ids: list[int]) -> None:
    """The journal line for each, and Telegram: a halt once per version, else once per PC.

    Commits. `busy` refusals and `deferred` rows never reach here (D13).
    """
    for row_id in row_ids:
        row = await db.get(AgentUpdate, row_id)
        if row is None or row.reason is None:
            continue
        agent = await db.get(PrintAgent, row.agent_id)
        pc = agents.pc_name(agent) if agent is not None else "?"
        words = REASON_WORDS.get(row.reason, row.reason)
        db.add(
            AdminActionLog(
                admin_name=pc,
                action_type=JOURNAL,
                description=FAILED_LINE.format(
                    pc=pc, n=row.to_version, reason=words, v=row.from_version
                ),
            )
        )
        await db.commit()
        if row.reason in HALT_REASONS:
            first = await halt_of(db, row.to_version)
            if first is not None and first.id == row.id:
                await tell(
                    db,
                    HALT_MESSAGE.format(
                        n=html.escape(row.to_version), pc=html.escape(pc), reason=words
                    ),
                )
            continue
        earlier = (
            await db.execute(
                select(AgentUpdate.id)
                .where(
                    AgentUpdate.agent_id == row.agent_id,
                    AgentUpdate.to_version == row.to_version,
                    AgentUpdate.id != row.id,
                    AgentUpdate.state.in_(("failed", "refused")),
                    AgentUpdate.reason.is_not(None),
                    AgentUpdate.reason != "busy",
                )
                .limit(1)
            )
        ).scalar_one_or_none()
        if earlier is None:
            await tell(
                db,
                html.escape(
                    FAILED_LINE.format(pc=pc, n=row.to_version, reason=words, v=row.from_version)
                ),
            )
        logger.warning(f"[АГЕНТ] ПК «{pc}»: агент {row.to_version} не запустився ({row.reason})")


async def _tell_rollout_end(db: AsyncSession, version: str) -> None:
    """«Агент {n} стоїть на всіх ПК, що оновлюються самі: {k}.» -- once per version."""
    rel = release()
    if rel.version != version:
        return
    pcs = [
        pc
        for pc in (
            await db.execute(
                select(PrintAgent).where(
                    PrintAgent.revoked_at.is_(None), PrintAgent.key_hash.is_not(None)
                )
            )
        ).scalars()
        if capable(pc) and not pc.update_hold
    ]
    if not pcs or any((version_tuple(pc.agent_version) or ()) < rel.key for pc in pcs):
        return
    from core.redis_client import redis_client

    try:
        first = await redis_client.set(
            f"agent_update:rollout_told:{version}", "1", nx=True, ex=ROLLOUT_TOLD_TTL
        )
    except Exception as e:  # Redis down costs this message, never the ack
        logger.warning(f"[АГЕНТ] Кінець розгортання {version} не записано в Redis: {e}")
        return
    if first:
        await tell(db, ROLLOUT_MESSAGE.format(n=html.escape(version), k=len(pcs)))


async def tell(db: AsyncSession, text: str) -> None:
    """One Telegram message to MANAGE_SYSTEM, through the device alerts' channel."""
    from services.device_inventory import Notice, deliver

    await deliver(db, [Notice(code="agent_update", audience=Permission.MANAGE_SYSTEM, text=text)])


async def _repaint() -> None:
    from services.ws_manager import manager

    await manager.notify_dashboard("devices")


# ==========================================
# THE PANEL (D12)
# ==========================================


async def annotate(db: AsyncSession, pcs: list[dict], now: datetime | None = None) -> dict:
    """Each PC row's `agent_update`, and the page's `agent_release` (P-175 «The wire»).

    Four reads whatever the fleet's size: the PCs, the latest attempt of each
    (DISTINCT ON the history index), the halt, the canary's proof.
    """
    now = now or datetime.now(UTC)
    rel = release()
    settings = await plant_settings(db)
    hung = await settle(db, now)
    if hung:
        await announce_failures(db, hung)
    else:
        await db.commit()
    page = {
        "version": rel.version,
        "signed": rel.signed,
        "auto": bool(settings.agent_auto_update),
        "canary_id": settings.agent_canary_id,
    }
    ids = [int(pc["agent_id"]) for pc in pcs]
    rows = {
        a.id: a
        for a in (await db.execute(select(PrintAgent).where(PrintAgent.id.in_(ids)))).scalars()
    }
    latest = {
        r.agent_id: r
        for r in (
            await db.execute(
                select(AgentUpdate)
                .where(AgentUpdate.agent_id.in_(ids))
                .distinct(AgentUpdate.agent_id)
                .order_by(
                    AgentUpdate.agent_id, AgentUpdate.offered_at.desc(), AgentUpdate.id.desc()
                )
            )
        ).scalars()
    }
    halt = await halt_of(db, rel.version) if rel.signed and rel.version else None
    halted_by = None
    if halt is not None:
        halting = rows.get(halt.agent_id) or await db.get(PrintAgent, halt.agent_id)
        halted_by = agents.pc_name(halting) if halting is not None else "?"
    fleet = await _fleet(db, rel, settings, now) if rel.signed else None
    canary_name = agents.pc_name(fleet.canary) if fleet and fleet.canary else None
    page["canary_name"] = canary_name

    from services.device_admin import PC_ONLINE, pc_state

    for pc in pcs:
        agent = rows.get(int(pc["agent_id"]))
        pc["agent_update"] = (
            _card_state(
                agent,
                latest.get(agent.id),
                rel,
                now,
                halted_by,
                fleet,
                pc_state(agent, now) == PC_ONLINE,
            )
            if agent is not None
            else None
        )
    return page


def _card_state(
    agent: PrintAgent,
    last: AgentUpdate | None,
    rel: Release,
    now: datetime,
    halted_by: str | None,
    fleet: _Fleet | None,
    online: bool,
) -> dict | None:
    """One PC's line, as a state the card turns into D12's sentence."""
    if agent.revoked_at is not None or agent.key_hash is None or not agent.agent_version:
        return None
    base = {
        "version": agent.agent_version,
        "target": rel.version,
        "at": None,
        "reason": None,
        "canary": None,
        "halted_by": None,
        "held": bool(agent.update_hold),
        "can_update": False,
    }
    key = version_tuple(agent.agent_version) or ()
    if not capable(agent):
        return {**base, "state": "old_agent"}
    if not rel.signed:
        return {**base, "state": "unsigned"}
    current = last if last is not None and last.to_version == rel.version else None
    if current is not None and current.state in OPEN:
        return {**base, "state": "in_flight"}
    if current is not None and current.finished_at is not None:
        at = _aware(current.finished_at)
        if current.state == "done" and now - at <= timedelta(hours=DONE_SHOWN_HOURS):
            return {**base, "state": "done", "at": at}
        failure = current.state == "failed" or (
            current.state == "refused" and current.reason not in (None, "busy")
        )
        if failure and key < rel.key:
            return {**base, "state": "failed", "at": at, "reason": current.reason}
        if current.state == "deferred" and current.reason == "network" and key < rel.key:
            return {**base, "state": "deferred", "at": at, "reason": current.reason}
    if key >= rel.key:
        return {**base, "state": "newest"}
    if generation_of(agent) < rel.requires_installer:
        return {**base, "state": "installer"}
    if halted_by is not None:
        return {**base, "state": "halted", "halted_by": halted_by}
    if agent.update_hold:
        return {**base, "state": "held"}
    if (
        fleet is not None
        and fleet.canary is not None
        and fleet.canary.id != agent.id
        and not fleet.proved
    ):
        return {
            **base,
            "state": "canary",
            "canary": agents.pc_name(fleet.canary),
            "can_update": online,
        }
    return {**base, "state": "waits", "can_update": online}
