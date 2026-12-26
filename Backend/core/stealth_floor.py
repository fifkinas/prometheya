"""The floor on the wire: no answer names a hidden doer below the gate («Ж-15c», G7).

About sixty keys in about forty services say who did a thing, and a mask per
route loses to the next new key. So the class is closed in one place, on the
bytes a route has already answered (`main.mask_hidden_doers`):

- a string under a doer's key (`core.stealth.names_a_doer`) that IS a hidden
  person's full name reads «приховано»; the whole value, so a namesake is
  masked as well, and never the reader's own name;
- in a refusal (status 400 and up) with a sentence, the hidden names inside the
  sentence are replaced -- except on the paths that name the person paid on
  purpose (`core.stealth.names_the_paid`), where the service masks its doer.

Nothing else is touched. A note a page reads and later saves must not come back
changed, so text in a data field stays; and the bytes are edited in place, never
parsed and written again, so everything but the masked value is what the route
answered. An id, a payroll number, a short form of a name, a workbook, a
WebSocket frame and the name a renamed person had before are out of its reach:
each is masked where it is built.

The list of the hidden people is read BEFORE the route runs
(`refresh_hidden`), when the request holds no database connection yet. Read
after it, a full pool of requests would each wait for one more connection while
holding their own, and none of them would get it.
"""

from __future__ import annotations

import asyncio
import json
import re
import time
from collections.abc import Callable
from dataclasses import dataclass

from sqlalchemy import select

from core.logger import logger
from core.security import RequestReader
from core.stealth import (
    DOER_KEYS,
    DOER_SUFFIXES,
    HIDDEN_NAME,
    StealthMask,
    names_the_paid,
    one_spaced,
    to_look_for,
    whole_word,
)
from database.config import AsyncSessionLocal
from database.models import Worker

# How long one read of the hidden people serves every answer of this process.
KEPT_FOR = 5.0
# A database that hangs holds an answer no longer than this, and after a failed
# read the next requests do not queue up behind another one for a moment.
READ_WITHIN = 1.5
QUIET_AFTER_FAILURE = 1.0
# The probes answer no person and must answer while the database hangs: the
# deploy's own check gives `/health` five seconds.
PROBES = frozenset({"/", "/health"})

# A test lends its own session here: the people it hides are not committed.
open_session = AsyncSessionLocal


@dataclass
class _Known:
    """Who is hidden, as this process last read it."""

    # The last list read. Certain only while `read_at` is set.
    people: tuple[tuple[int, str], ...] = ()
    read_at: float | None = None
    failed_at: float | None = None
    # Raised by every write: a read that began before one is not kept.
    generation: int = 0
    # One reader at a time; a lock belongs to the loop it was first waited on.
    turn: asyncio.Lock | None = None
    loop: asyncio.AbstractEventLoop | None = None


_known = _Known()


def forget_hidden() -> None:
    """Somebody was hidden, shown or renamed: the next answer reads the list again."""
    _known.generation += 1
    _known.read_at = _known.failed_at = None


@dataclass(frozen=True)
class FloorMask:
    """What one reader may not read."""

    # Longest first, so a name that contains another is replaced whole.
    names: tuple[str, ...] = ()
    # The reader's own name is never masked from him.
    own: str | None = None
    # False when the list could not be read: who is hidden is unknown, so every
    # doer reads «приховано» and only then is nobody named by mistake.
    certain: bool = True

    @property
    def idle(self) -> bool:
        return self.certain and not self.names


def _within(since: float | None, seconds: float) -> bool:
    return since is not None and time.monotonic() - since < seconds


def _turn() -> asyncio.Lock:
    loop = asyncio.get_running_loop()
    if _known.turn is None or _known.loop is not loop:
        _known.turn, _known.loop = asyncio.Lock(), loop
    return _known.turn


async def _read_hidden() -> tuple[tuple[int, str], ...]:
    async with open_session() as db:
        rows = (
            await db.execute(select(Worker.id, Worker.full_name).where(Worker.is_hidden.is_(True)))
        ).all()
    return tuple((row.id, row.full_name) for row in rows if row.full_name)


async def refresh_hidden() -> None:
    """Read who is hidden, unless a read of the last `KEPT_FOR` seconds stands.

    One read at a time: whoever comes meanwhile waits for that one. A database
    that refuses or hangs raises nothing here and is not taken for «nobody is
    hidden»: the last list known stays, marked as uncertain.
    """
    if _within(_known.read_at, KEPT_FOR) or _within(_known.failed_at, QUIET_AFTER_FAILURE):
        return
    async with _turn():
        if _within(_known.read_at, KEPT_FOR) or _within(_known.failed_at, QUIET_AFTER_FAILURE):
            return
        began, generation = time.monotonic(), _known.generation
        try:
            people = await asyncio.wait_for(_read_hidden(), READ_WITHIN)
        except Exception:
            logger.warning("[STEALTH] The hidden people were not read", exc_info=True)
            _known.read_at, _known.failed_at = None, time.monotonic()
            return
        if generation == _known.generation:
            _known.people, _known.read_at, _known.failed_at = people, began, None


async def floor_mask(reader: RequestReader | None) -> FloorMask:
    """The mask for this reader; nobody known is a table's screen, and reads no hidden name.

    By the list `refresh_hidden` read before the route. It is read again here
    only when the route itself, or one beside it, hid, showed or renamed
    somebody meanwhile, or when that first read failed.
    """
    if _known.read_at is None:
        await refresh_hidden()
    own = one_spaced(reader.full_name) if reader is not None else None
    names = to_look_for(name for _, name in _known.people if one_spaced(name) != own)
    return FloorMask(names, own, certain=_known.read_at is not None)


def _spellings(name: str) -> tuple[bytes, ...]:
    """How a JSON body may write this name: as UTF-8, and with every letter escaped."""
    return tuple(
        dict.fromkeys(json.dumps(name, ensure_ascii=raw)[1:-1].encode() for raw in (False, True))
    )


_MASKED = json.dumps(HIDDEN_NAME, ensure_ascii=False).encode()
# A key of a JSON object cannot be met inside a string: there its quotes would
# be escaped, so these patterns need no tokenizer in front of them.
_DOER = (
    rb'"(?:[^"\\]*(?:'
    + b"|".join(re.escape(end.encode()) for end in DOER_SUFFIXES)
    + rb")|"
    + b"|".join(re.escape(key.encode()) for key in sorted(DOER_KEYS))
    + rb')"\s*:\s*'
)
_ANY_DOER = re.compile(b"(" + _DOER + rb')"((?:[^"\\]|\\.)*)"')
_DETAIL = re.compile(rb'("detail"\s*:\s*)("(?:[^"\\]|\\.)*")')
# An empty value or a code of the server's own («person», «auto:17_40»): no name.
_NO_NAME = re.compile(rb"[a-z0-9_:./-]*")
# What a full name looks like in a sentence: two capitalised words or more. No
# step back inside a word, so a refusal of any length is read once.
_FULL_NAME = re.compile(r"(?<![\w'’ʼ-])[А-ЯІЇЄҐA-Z][\w'’ʼ-]++(?:\s++[А-ЯІЇЄҐA-Z][\w'’ʼ-]++)+")


def mask_body(body: bytes, mask: FloorMask, *, status: int, path: str) -> bytes:
    """`body`, a JSON answer of `path`, without the hidden doers in it."""
    spelled = {name: _spellings(name) for name in mask.names}
    met = [name for name, ways in spelled.items() if any(way in body for way in ways)]
    if not mask.certain:
        own = _spellings(mask.own) if mask.own is not None else ()
        body = _ANY_DOER.sub(
            lambda said: (
                said[0]
                if said[2].strip() in own or _NO_NAME.fullmatch(said[2])
                else said[1] + _MASKED
            ),
            body,
        )
    elif met:
        values = b"|".join(re.escape(way) for name in met for way in spelled[name])
        body = re.sub(
            b"(" + _DOER + b')" *(?:' + values + b') *"', lambda said: said[1] + _MASKED, body
        )
    if status >= 400 and (met or not mask.certain) and not names_the_paid(path):
        body = _mask_refusal(body, lambda said: _scrubbed(said, mask))
    return body


def _scrubbed(said: str, mask: FloorMask) -> str:
    """A refusal's sentence for this reader: his own name stays, whatever else is cut."""
    known = StealthMask(names=mask.names)

    def cut(part: str) -> str:
        part = known.scrub(part)
        # Who is hidden is unknown, so whatever is written as a full name goes too.
        return part if mask.certain else _FULL_NAME.sub(HIDDEN_NAME, part)

    if not mask.own:
        return cut(said)
    # The own name is every odd part.
    parts = re.split(f"({whole_word(mask.own).pattern})", said)
    return "".join(part if at % 2 else cut(part) for at, part in enumerate(parts))


def _mask_refusal(body: bytes, scrub: Callable[[str], str]) -> bytes:
    """The refusal's sentence through `scrub`; a `detail` that is a list stays."""
    try:
        answer = json.loads(body)
    except ValueError:
        return body
    said = answer.get("detail") if isinstance(answer, dict) else None
    if not isinstance(said, str) or scrub(said) == said:
        return body

    def scrubbed(found: re.Match[bytes]) -> bytes:
        # The refusal's own `detail`, not one that lies deeper in its facts.
        if json.loads(found[2]) != said:
            return found[0]
        return found[1] + json.dumps(scrub(said), ensure_ascii=False).encode()

    return _DETAIL.sub(scrubbed, body)
