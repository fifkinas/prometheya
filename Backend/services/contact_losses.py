"""Every station device's contact with the server, by day, and every silence («ЗС-1a», P-250).

The question it answers is whether a table's Wi-Fi is good enough or the table
needs a cable, and what existed could not: `scan_replay.record_contact` notes
that a TABLE was silent, for 72 hours, so a living tablet hid a dead PC beside
it, a table that never beat read as «без обривів», and no silence had a cause.

**What is kept.** One row a device, Kyiv day and table (`StationContactDay`):
the exposure, because only a device with a row was on contact that day. And one
row a silence (`StationContactLoss`): a beat that comes more than
`SILENCE_SECONDS` after the device's previous one, whatever the previous one's
age. The server cannot tell a dead network from a tablet switched off, so its
rows say 'unknown', or 'dark' when the tablets' screen plan kept the tablet dark
all that time. The page's own records, the only ones that may say «мережа», join
in «ЗС-1b». Nothing is pruned, and no person is on any row.

**Never the beat's price.** The beat services hand out a `Beat`, and the route
gives it to `record` on the request's own session, after the service committed:
one read and one upsert on a quiet beat, bounded by `WRITE_SECONDS_MAX`, and a
failure is a rollback and a line in the log. No second session: a hall that
returns together would need two connections a beat from a pool of thirty. A beat
waits in memory until it is written, and a device's beats are written one at a
time in their order. So what the database could not take in time comes with the
device's next beat, and up to an hour of failed records neither reads as a
silence nor hides one.

**A device, not a table.** Two PC pages at one table are two devices. A silence
belongs to the table where it BEGAN: a tablet carried to another bench overnight
charges the night to the bench it left, and one that began at no table is
nobody's loss.

**A PC's id is the page's own**, minted anew by a page whose storage fails and
free to any caller on the LAN. So a PC id not seen for `PC_IDS_DAYS` gets a row
only under a ceiling, and the beat of a page that shows no table, which nothing
vouches for, may only say that a PC which lost its table today is still heard.
"""

from __future__ import annotations

import asyncio
from contextlib import suppress
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Literal

from sqlalchemy import Select, func, literal, select, tuple_, update
from sqlalchemy import text as sa_text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import InterfaceError, OperationalError
from sqlalchemy.ext.asyncio import AsyncSession

from core.logger import logger
from core.timeutils import now_kyiv, to_kyiv
from database.models import BackendStart, StationContactDay, StationContactLoss
from services import tablet_screen

Kind = Literal["tablet", "pc"]
TABLET: Kind = "tablet"
PC: Kind = "pc"

# A beat comes every 60 s (`station_tablets.TABLET_BEAT_SECONDS`): two missed in
# a row and half a beat of patience.
SILENCE_SECONDS = 150
# The most a beat waits for its contact record: a held row puts the count off
# to the device's next beat, never the answer to this one.
WRITE_SECONDS_MAX = 3.0
# A PC id unseen for this many days is a new one, and only this many are kept.
PC_IDS_DAYS = 30
PC_IDS_MAX = 300

DARK = "dark"
UNKNOWN = "unknown"
FROM_SERVER = "server"

# The day the ceiling was last said in the log: once a day, not once a beat.
_ceiling_said: date | None = None

# What the database had no time for, told from what it refused: a refused beat
# would be refused again.
_NO_TIME = (TimeoutError, OperationalError, InterfaceError)


@dataclass(frozen=True)
class Said:
    """What a tablet said of itself with one beat; a PC says nothing."""

    battery: int | None = None
    plugged: bool | None = None
    screen_on: bool | None = None


@dataclass(frozen=True)
class Beat:
    """What a beat service hands out beside the page's answer.

    `workplace_code` is the table's code as stored, never the path's text, and
    '' for a tablet at no table. `before` is what the tablet said the time
    before, which the service's own upsert has overwritten by now; `can_darken`
    is whether the site can switch its screen off at all. The moment and the
    table of the previous beat are not here: the device's newest day row holds
    both, for a PC too, whose service forgets the page after three minutes.
    """

    device_id: str
    kind: Kind
    at: datetime
    workplace_id: int | None
    workplace_code: str
    address: str | None = None
    can_darken: bool = False
    before: Said = field(default_factory=Said)
    now: Said = field(default_factory=Said)


# Beats not written yet, by device, the earliest first: it is the one that may
# have ended a silence. In memory, so a restart forgets them.
OWED_DEVICES_MAX = 500
OWED_BEATS_MAX = 60
_owed: dict[str, list[Beat]] = {}
# Devices whose beats a request is writing now. Two windows of one PC may beat in
# the same moment, and two writers would judge a beat before those owed ahead of it.
_writing: set[str] = set()


async def record(db: AsyncSession, beat: Beat) -> None:
    """Count one beat, and write the silence it ends. Never raises.

    On the request's session, after the beat's service committed on it: what
    fails here is rolled back alone. A beat whose commit went through and was
    not answered in time is counted twice; its silence is still one row.
    """
    _owe(beat)
    if beat.device_id in _writing:
        # The request that writes them takes this one too.
        return
    _writing.add(beat.device_id)
    try:
        async with asyncio.timeout(WRITE_SECONDS_MAX):
            await _write_owed(db, beat.device_id)
    except Exception as exc:
        _say_not_recorded(beat, exc)
        with suppress(Exception):
            await db.rollback()
    finally:
        _writing.discard(beat.device_id)


async def _write_owed(db: AsyncSession, device_id: str) -> None:
    while beats := _owed.get(device_id):
        beat = beats[0]
        try:
            await _record(db, beat)
            await db.commit()
        except _NO_TIME:
            raise
        except Exception as exc:
            # Refused: it would be refused again, so it goes, and it goes alone.
            _say_not_recorded(beat, exc)
            await db.rollback()
        _settle(beat)


def _say_not_recorded(beat: Beat, exc: Exception) -> None:
    logger.warning("[CONTACT] A beat of %s was not recorded: %r", beat.device_id[:12], exc)


def _owe(beat: Beat) -> None:
    beats = [*_owed.pop(beat.device_id, ()), beat]
    if len(_owed) >= OWED_DEVICES_MAX:
        # The one that waits longest most likely never comes back.
        del _owed[next(iter(_owed))]
    _owed[beat.device_id] = beats[:OWED_BEATS_MAX]


def _settle(beat: Beat) -> None:
    left = [one for one in _owed.pop(beat.device_id, ()) if one is not beat]
    if left:
        _owed[beat.device_id] = left


def _newest_row(device_id: str, today: date) -> Select:
    """The device's previous beat, whichever table and day it was at.

    Of the days up to this beat's own: a clock that was ahead for one beat leaves
    a row in the future, and no silence would be written until its date. The day
    is asked and not the moment, because of two beats at once the later may be
    written first, and with today's row passed over the earlier one would read as
    silent since yesterday.
    """
    day = StationContactDay
    return (
        select(day.day, day.workplace_id, day.workplace_code, day.last_beat_at)
        .where(day.device_id == device_id, day.day <= today)
        .order_by(day.day.desc(), day.last_beat_at.desc())
        .limit(1)
    )


async def _record(db: AsyncSession, beat: Beat) -> None:
    # In UTC: two Kyiv moments subtract by the clock on the wall, and the night the
    # clocks change would read as an hour of silence for every device.
    now = beat.at.astimezone(UTC)
    today = to_kyiv(now).date()
    newest = (await db.execute(_newest_row(beat.device_id, today))).one_or_none()
    unknown = newest is None or newest.day <= today - timedelta(days=PC_IDS_DAYS)
    if beat.kind == PC and unknown and await _over_the_ceiling(db, today):
        return

    fresh = pg_insert(StationContactDay).values(
        device_id=beat.device_id,
        day=today,
        workplace_code=beat.workplace_code,
        device_kind=beat.kind,
        workplace_id=beat.workplace_id,
        beats=1,
        first_beat_at=now,
        last_beat_at=now,
        last_addr=beat.address[:45] if beat.address else None,
    )
    await db.execute(
        fresh.on_conflict_do_update(
            index_elements=["device_id", "day", "workplace_code"],
            set_={
                "workplace_id": fresh.excluded.workplace_id,
                "beats": StationContactDay.beats + 1,
                # Two beats may commit in the other order than they came.
                "first_beat_at": func.least(
                    StationContactDay.first_beat_at, fresh.excluded.first_beat_at
                ),
                "last_beat_at": func.greatest(
                    StationContactDay.last_beat_at, fresh.excluded.last_beat_at
                ),
                "last_addr": fresh.excluded.last_addr,
            },
        )
    )
    if newest is None or newest.workplace_code == "":
        return
    if (now - newest.last_beat_at).total_seconds() > SILENCE_SECONDS:
        await _write_silence(
            db, beat, newest.workplace_id, newest.workplace_code, newest.last_beat_at, now
        )


async def _write_silence(
    db: AsyncSession,
    beat: Beat,
    workplace_id: int | None,
    workplace_code: str,
    since: datetime,
    now: datetime,
) -> None:
    cause = UNKNOWN
    if beat.can_darken and tablet_screen.dark_through(
        await tablet_screen.load(db), since, now, timedelta(seconds=SILENCE_SECONDS)
    ):
        cause = DARK
    started_inside = (
        select(literal(1))
        .select_from(BackendStart)
        .where(BackendStart.started_at >= since, BackendStart.started_at <= now)
        .exists()
    )
    await db.execute(
        pg_insert(StationContactLoss)
        .values(
            device_id=beat.device_id,
            device_kind=beat.kind,
            workplace_id=workplace_id,
            workplace_code=workplace_code,
            started_at=since,
            ended_at=now,
            cause=cause,
            source=FROM_SERVER,
            backend_started_inside=select(started_inside).scalar_subquery(),
            battery_before=beat.before.battery,
            battery_after=beat.now.battery,
            plugged_before=beat.before.plugged,
            plugged_after=beat.now.plugged,
            screen_before=beat.before.screen_on,
            screen_after=beat.now.screen_on,
        )
        # Two beats that judge the same silence write one row.
        .on_conflict_do_nothing(
            index_elements=["device_id", "started_at"],
            index_where=sa_text("source = 'server'"),
        )
    )


async def _over_the_ceiling(db: AsyncSession, today: date) -> bool:
    """Whether as many PC ids as are kept have beaten within `PC_IDS_DAYS`."""
    global _ceiling_said
    ids = (
        select(StationContactDay.device_id)
        .where(
            StationContactDay.device_kind == PC,
            StationContactDay.day > today - timedelta(days=PC_IDS_DAYS),
        )
        .distinct()
        .limit(PC_IDS_MAX)
        .subquery()
    )
    known = (await db.execute(select(func.count()).select_from(ids))).scalar_one()
    if known < PC_IDS_MAX:
        return False
    if _ceiling_said != today:
        _ceiling_said = today
        logger.warning(
            "[CONTACT] %s PC ids in %s days: a new one is answered and not recorded",
            PC_IDS_MAX,
            PC_IDS_DAYS,
        )
    return True


async def heard_unseated(
    db: AsyncSession, device_id: str, address: str | None, now: datetime | None = None
) -> None:
    """A PC whose table is gone beats without one: it is heard, so it is not silent. Never raises.

    Moves the last beat of the row the PC already has today, from the address
    that row was written from (the caller holds no cookie, so its id alone
    proves nothing). It makes no row, changes no table and judges no silence:
    what the PC was silent before this beat today is not written, and one still
    unseated tomorrow reads as silent since today's last beat.
    """
    moment = now or now_kyiv()
    day = StationContactDay
    key = (day.device_id, day.day, day.workplace_code)
    newest = (
        select(*key)
        .where(
            day.device_id == device_id,
            day.day == to_kyiv(moment).date(),
            day.device_kind == PC,
            day.last_addr == (address or "")[:45],
        )
        .order_by(day.last_beat_at.desc())
        .limit(1)
    )
    try:
        async with asyncio.timeout(WRITE_SECONDS_MAX):
            await db.execute(
                update(day)
                .where(tuple_(*key).in_(newest))
                .values(last_beat_at=func.greatest(day.last_beat_at, moment))
                .execution_options(synchronize_session=False)
            )
            await db.commit()
    except Exception as exc:
        logger.warning("[CONTACT] An unseated beat of %s was not kept: %r", device_id[:12], exc)
        with suppress(Exception):
            await db.rollback()


async def record_start(db: AsyncSession, version: str) -> None:
    """One row for this start of the backend, committed."""
    await db.execute(
        pg_insert(BackendStart)
        .values(started_at=now_kyiv(), version=version)
        .on_conflict_do_nothing(index_elements=["started_at"])
    )
    await db.commit()
