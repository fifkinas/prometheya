"""How hard the server is working — CPU, memory and disk for the «Система» card.

Decision of 11.09.2026 («К-N13»): the owner asked to see, from the control panel,
when this one box stops being enough. One card, three meters, a gauge that is
the worst of the three, and at critical a single sentence saying what to do
about it. Nothing here is stored: the card polls every 10 s and a figure is
only ever as old as the last poll.

Why CPU and memory are the whole server's. psutil reads `/proc/stat` and
`/proc/meminfo`, and inside a container `/proc` is the host kernel's — Docker
gives no per-container view of either without lxcfs. So the figures are
host-wide, which is what the card means («is the server big enough»). But that
holds only because `docker-compose.yml` sets no cgroup limits on the backend. A
`deploy.resources.limits` line would cap the container while `/proc` kept
reporting the host, and the card would read calm while the backend was being
throttled at its own ceiling. Whoever adds such a line changes what this card
means and has to change this module in the same PR.

Why disk is only the container's. `psutil.disk_usage("/")` is a statvfs of the
container's own root filesystem — the overlay under the host's Docker data
root — and `pgdata` is a named volume somewhere else again. A true SSD figure
needs `- /:/hostfs:ro` in compose plus `DISK_METRICS_PATH=/hostfs`, and that
compose line is the owner's call (question 16), not made. Until it is, the
payload says `scope: "container"` and the card labels the meter
«Диск контейнера» rather than passing the figure off as the server's. The
variable is read here already, so the day the mount lands the scope flips with
it and no code has to move.

Why the disk is read on its own. It is the one of the three that a deploy can
break by hand: CPU and memory come from `/proc`, which is always there, while
the disk comes from a path that — the day question 16 is answered — is set in
two files at once, `DISK_METRICS_PATH` in the environment and `- /:/hostfs:ro`
in compose. A mount that is missing, mistyped, or dropped in a later compose
edit makes `disk_usage` raise `OSError`, and a card that fell over on that
would hide the CPU and memory it had just read perfectly well and blame the
server for not answering. So a failed disk read answers `available: false`
with the path it tried, the other two meters stay on screen, and the verdict
is the worst of what was actually measured.

The CPU figure is sampled against the previous call (`interval=None`), never
by sleeping inside a request. Two consequences, both handled below: the
baseline is primed at import, so the first poll after a restart is not psutil's
documented meaningless 0.0; and two panels polling a moment apart would each
get a sample a few milliseconds wide — noise, 0 % or 100 % — so a figure
younger than `MIN_CPU_SAMPLE_S` is answered from the last one. Everything is
called on the event loop's own thread and not through `asyncio.to_thread`
(invariant 21 is about slow calls; these read three files under `/proc` and
one statvfs): psutil keeps the `interval=None` baseline per thread, and a pool
thread that never sampled before would answer 0.0.
"""

import os
import time
from typing import Literal, TypedDict

import psutil

from core.logger import logger

Level = Literal["ok", "warning", "critical"]
DiskScope = Literal["container", "host"]

# The owner's thresholds (plan, «К-N13»). At or above the first number the meter
# turns amber, at or above the second red. Disk gets more room before it warns:
# a disk at 78 % is an ordinary Tuesday, a CPU at 78 % all day is not.
CPU_WARNING, CPU_CRITICAL = 75.0, 90.0
MEMORY_WARNING, MEMORY_CRITICAL = 75.0, 90.0
DISK_WARNING, DISK_CRITICAL = 80.0, 90.0

# How old a CPU sample may be before a poll takes a fresh one. The panel polls
# every 10 s; this only keeps two panels a few milliseconds apart from reading
# a sample too narrow to mean anything.
MIN_CPU_SAMPLE_S = 2.0

_SEVERITY: dict[Level, int] = {"ok": 0, "warning": 1, "critical": 2}

_last_cpu: float | None = None
_last_cpu_at = 0.0

# Prime the per-thread baseline on the importing thread, which is the thread
# the event loop runs on.
psutil.cpu_percent(interval=None)


class Gauge(TypedDict):
    percent: float
    level: Level


class Capacity(TypedDict):
    percent: float
    level: Level
    used_bytes: int
    total_bytes: int


class DiskCapacity(Capacity):
    available: Literal[True]
    scope: DiskScope


class DiskUnavailable(TypedDict):
    """A disk that could not be read: the path that was tried, and whose it is."""

    available: Literal[False]
    scope: DiskScope
    path: str


class HostLoad(TypedDict):
    level: Level
    cpu: Gauge
    memory: Capacity
    disk: DiskCapacity | DiskUnavailable


def level_for(percent: float, warning: float, critical: float) -> Level:
    """Where one figure sits against its two thresholds; both are inclusive."""
    if percent >= critical:
        return "critical"
    if percent >= warning:
        return "warning"
    return "ok"


def worst(*levels: Level) -> Level:
    """The gauge is the worst of the three: one red meter is a red server."""
    return max(levels, key=lambda level: _SEVERITY[level], default="ok")


def disk_path() -> str:
    """`DISK_METRICS_PATH` when compose mounts the host's root, else the container's."""
    return os.getenv("DISK_METRICS_PATH", "").strip() or "/"


def disk_scope() -> DiskScope:
    return "host" if os.getenv("DISK_METRICS_PATH", "").strip() else "container"


def _cpu_percent() -> float:
    global _last_cpu, _last_cpu_at
    now = time.monotonic()
    if _last_cpu is not None and now - _last_cpu_at < MIN_CPU_SAMPLE_S:
        return _last_cpu
    _last_cpu = float(psutil.cpu_percent(interval=None))
    _last_cpu_at = now
    return _last_cpu


def _disk() -> DiskCapacity | DiskUnavailable:
    """The disk's figures, or the path that was tried when it could not be read."""
    path = disk_path()
    try:
        usage = psutil.disk_usage(path)
    except OSError as exc:
        logger.warning(f"[СИСТЕМА] Диск не прочитано, шлях {path}: {exc}")
        return {"available": False, "scope": disk_scope(), "path": path}

    percent = round(float(usage.percent), 1)
    return {
        "available": True,
        "percent": percent,
        "level": level_for(percent, DISK_WARNING, DISK_CRITICAL),
        "used_bytes": int(usage.used),
        "total_bytes": int(usage.total),
        "scope": disk_scope(),
    }


def snapshot() -> HostLoad:
    """The three figures, each with its level, and the worst of them on top."""
    cpu = round(_cpu_percent(), 1)
    memory = psutil.virtual_memory()
    disk = _disk()

    cpu_level = level_for(cpu, CPU_WARNING, CPU_CRITICAL)
    memory_percent = round(float(memory.percent), 1)
    memory_level = level_for(memory_percent, MEMORY_WARNING, MEMORY_CRITICAL)
    # The worst of what was measured. A disk that could not be read is a meter
    # missing from the card, not a red one: it says nothing about the server.
    levels = [cpu_level, memory_level]
    if disk["available"]:
        levels.append(disk["level"])

    return {
        "level": worst(*levels),
        "cpu": {"percent": cpu, "level": cpu_level},
        "memory": {
            "percent": memory_percent,
            "level": memory_level,
            # total − available, not psutil's `used`: on Linux `used` leaves out
            # buffers and cache the kernel will not hand back, and `percent`
            # is computed from `available` — the two numbers on the card have
            # to agree with each other.
            "used_bytes": int(memory.total - memory.available),
            "total_bytes": int(memory.total),
        },
        "disk": disk,
    }
