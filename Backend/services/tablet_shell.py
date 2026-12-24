"""The site half of the tablet's own shell («Т-14», P-144, P-154 D2 and D5).

The shell asks for its orders by a native request of its own
(`POST /station/tablet-shell`), never through the page: the page's beat cannot
hand a shell act (`station_tablets.take` refuses the two kinds), so a script
in the page can neither read the service PIN nor steal «Зняти кіоск».

The answer has three parts, each kept by the shell when it is missing and
cleared when it is null (`ShellOrders.kt`):

- `commands` -- at most the one shell act waiting in the box, handed once,
  to the kiosk identity it was addressed to;
- `pin` -- the service PIN's record `{salt, hash, iterations}` in lowercase
  hex, or null while none is set (door 2 then stays shut). The PIN itself is
  never stored; the record leaves the server here and nowhere else;
- `shell` -- the newest signed APK lying on the server
  (`Backend/data/kiosk_shell.json`, written by `check_release.py` beside the
  committed file), or null when there is none.

`shell_mark` changes whenever any of the three would, and the beat's answer
carries it to a shell tablet; a new mark makes the shell ask at once instead
of at its next five minutes.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
from collections import OrderedDict
from datetime import datetime
from itertools import pairwise
from pathlib import Path

from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from core.errors import NotFoundError, ValidationError
from core.logger import logger
from core.timeutils import as_aware, now_kyiv
from database.models import AdminActionLog, TabletShellSettings, Worker

JOURNAL = "Пристрої"

# P-154 D5: PBKDF2-HMAC-SHA256, the shell's `PBEKeySpec(pin, salt, rounds, 256)`.
PIN_ROUNDS = 600_000
PIN_SALT_BYTES = 16
PIN_HASH_BYTES = 32
PIN_RE = re.compile(r"^[0-9]{12,32}$")

BAD_PIN = "PIN - лише цифри, від 12 до 32."
WEAK_PIN = "PIN не може складатися з однієї цифри чи йти поспіль (123…): оберіть інший."
PIN_MISMATCH = "PIN у двох полях різний."
NO_SUCH_TABLET = "Такого планшета сайт не знає"

# The manifest of the committed APK, written by `scripts/station-tablet/check_release.py`.
MANIFEST = Path(__file__).resolve().parent.parent / "data" / "kiosk_shell.json"
# The shell refuses any other path (`ShellOrders.kt`).
SHELL_PATH_RE = re.compile(r"^/kiosk/[A-Za-z0-9._-]{1,80}\.apk$")
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")

_manifest_cache: tuple[float, dict | None] | None = None


# ==========================================
# THE SERVICE PIN
# ==========================================


def weak_pin(pin: str) -> bool:
    """One digit over and over, or a run up or down (0123…, 9876…, 7890…)."""
    if len(set(pin)) == 1:
        return True
    steps = {(int(b) - int(a)) % 10 for a, b in pairwise(pin)}
    return steps in ({1}, {9})


def refuse_pin(pin: str, again: str) -> None:
    if not PIN_RE.fullmatch(pin):
        raise ValidationError(BAD_PIN)
    if weak_pin(pin):
        raise ValidationError(WEAK_PIN)
    if pin != again:
        raise ValidationError(PIN_MISMATCH)


def _derive(pin: str, salt: bytes, rounds: int) -> bytes:
    return hashlib.pbkdf2_hmac("sha256", pin.encode("ascii"), salt, rounds)


async def _row(db: AsyncSession) -> TabletShellSettings | None:
    return await db.get(TabletShellSettings, 1)


async def pin_state(db: AsyncSession) -> dict:
    """«Встановлено 17.11.2026 14:02 — {хто}» or «Не встановлено»: never the record."""
    row = await _row(db)
    if row is None or row.pin_set_at is None:
        return {"set": False, "set_at": None, "set_by_name": None}
    by = await db.get(Worker, row.pin_set_by_id) if row.pin_set_by_id is not None else None
    return {
        "set": True,
        "set_at": as_aware(row.pin_set_at),
        "set_by_name": by.full_name if by is not None else None,
    }


async def pin_record(db: AsyncSession) -> dict | None:
    """The record the shell checks a typed PIN against, in the shell's hex."""
    row = await _row(db)
    if row is None or row.pin_salt is None or row.pin_hash is None or row.pin_iterations is None:
        return None
    return {
        "salt": row.pin_salt.hex(),
        "hash": row.pin_hash.hex(),
        "iterations": row.pin_iterations,
    }


async def set_pin(db: AsyncSession, pin: str, again: str, actor: Worker) -> dict:
    """«Зберегти PIN»: a new record, journaled; the PIN goes nowhere else."""
    refuse_pin(pin, again)
    salt = os.urandom(PIN_SALT_BYTES)
    # Half a second of CPU: never on the event loop (invariant 21).
    digest = await asyncio.to_thread(_derive, pin, salt, PIN_ROUNDS)
    now = now_kyiv()
    values = {
        "pin_salt": salt,
        "pin_hash": digest,
        "pin_iterations": PIN_ROUNDS,
        "pin_set_at": now,
        "pin_set_by_id": actor.id,
    }
    stmt = pg_insert(TabletShellSettings).values(id=1, **values)
    await db.execute(stmt.on_conflict_do_update(index_elements=["id"], set_=values))
    db.add(
        AdminActionLog(
            admin_name=actor.full_name,
            action_type=JOURNAL,
            description="Змінив сервісний PIN планшетів",
        )
    )
    await db.commit()
    logger.info(f"[ПРИСТРОЇ] {actor.full_name}: the tablets' service PIN changed")
    from services.ws_manager import manager

    await manager.notify_dashboard("devices")
    return await pin_state(db)


# ==========================================
# THE APK ON THE SERVER
# ==========================================


def _read_manifest(path: Path) -> dict | None:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(raw, dict):
        return None
    code, digest, where = raw.get("version_code"), raw.get("sha256"), raw.get("path")
    if (
        not isinstance(code, int)
        or isinstance(code, bool)
        or code < 1
        or not isinstance(digest, str)
        or not SHA256_RE.fullmatch(digest)
        or not isinstance(where, str)
        or not SHELL_PATH_RE.fullmatch(where)
    ):
        logger.warning("[ПРИСТРОЇ] %s is malformed: no shell offer", path.name)
        return None
    return {"version_code": code, "sha256": digest, "path": where}


def manifest(path: Path | None = None) -> dict | None:
    """The offer `{version_code, sha256, path}`, or None: no file, no offer."""
    global _manifest_cache
    path = path or MANIFEST
    try:
        mtime = path.stat().st_mtime
    except OSError:
        return None
    if _manifest_cache is not None and _manifest_cache[0] == mtime:
        return _manifest_cache[1]
    offer = _read_manifest(path)
    _manifest_cache = (mtime, offer)
    return offer


def forget_manifest() -> None:
    """For the tests: read the file again on the next call."""
    global _manifest_cache
    _manifest_cache = None


# ==========================================
# THE ACCESS POINT, IN THE LOG
# ==========================================

# «Т-17a» (P-234 A3): until «Т-17b» reads `ap`, this line is the only place where the
# bench sees which unit a tablet named and which way saw it. «Т-17b» removes it.
ACCESS_POINT_DEVICES = 500
_SAID = ("state", "via", "id", "grant", "loc_on")
# A kept place this old is news again: the dark, where Android names no access point.
_OLD_SECONDS = 3600
# The battery's word on the shell's own road, which carries none.
UNSAID = object()
_UNSAFE = re.compile(r"[^A-Za-z0-9._:-]")
_access_points: OrderedDict[str, tuple[str, ...]] = OrderedDict()


def _plain(value: object) -> str:
    """One value of the tablet's own as a short word that cannot break the log's line."""
    if value is None or isinstance(value, bool | int):
        return str(value)[:40]
    return _UNSAFE.sub("?", value[:40]) if isinstance(value, str) else "?"


def note_access_point(device_id: str, ap: object, battery_status: object = UNSAID) -> None:
    """One line when what a tablet says of its access point or battery differs from its last word.

    Never one per beat, and never a refusal: `ap` comes in any shape, and anything but
    an object is «none». A place gone or back, and one kept past an hour, are changes
    too. An older shell, which says neither, writes nothing. Kept in memory: a restart
    writes each tablet once more, twice when its own ask, which has no battery, came first.
    """
    before = _access_points.get(device_id)
    if battery_status is UNSAID:
        battery = before[-1] if before else "-"
    else:
        battery = _plain(battery_status)
    place = ap if isinstance(ap, dict) else None
    if before is None and place is None and battery in ("-", "None"):
        return
    if place is None:
        said: tuple[str, ...] = ("none", battery)
    else:
        age = place.get("age")
        old = isinstance(age, int | float) and age >= _OLD_SECONDS
        said = (*(_plain(place.get(key)) for key in _SAID), "old" if old else "fresh", battery)
    _access_points[device_id] = said
    _access_points.move_to_end(device_id)
    if len(_access_points) > ACCESS_POINT_DEVICES:
        _access_points.popitem(last=False)
    if said == before:
        return
    line = "none"
    if place is not None:
        keys = (*_SAID, "can_grant", "rssi", "freq", "age")
        line = " ".join(f"{key}={_plain(place.get(key))}" for key in keys)
    # `deploy.yml` drops the lines with « access point: » from a failed deploy's print.
    logger.info(
        f"[ПРИСТРОЇ] tablet {_plain(device_id)} access point: {line} battery_status={battery}"
    )


def forget_access_points() -> None:
    """For the tests: as a fresh process has it."""
    _access_points.clear()


# ==========================================
# THE MARK AND THE ORDERS
# ==========================================


async def shell_mark(db: AsyncSession, tablet_id: int) -> str:
    """Changes when a shell act waits, the PIN record changes, or a newer APK lies here."""
    from services import station_tablets

    row = await _row(db)
    set_at: datetime | None = row.pin_set_at if row is not None else None
    offer = manifest()
    seed = "|".join(
        (
            station_tablets.shell_command_waiting(tablet_id) or "-",
            as_aware(set_at).isoformat() if set_at is not None else "-",
            str(offer["version_code"]) if offer is not None else "-",
        )
    )
    return hashlib.sha256(seed.encode()).hexdigest()[:16]


async def orders(db: AsyncSession, device_id: str, kid: str | None) -> dict:
    """The shell's orders: the waiting act, the PIN record, the APK offer."""
    from services import station_tablets

    tablet = await station_tablets.load_by_device(db, device_id)
    if tablet is None:
        raise NotFoundError(NO_SUCH_TABLET)
    return {
        "commands": station_tablets.take_shell(tablet.id, kid),
        "pin": await pin_record(db),
        "shell": manifest(),
    }
