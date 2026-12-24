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
answered. An id, a payroll number, a short form of a name, a workbook and a
WebSocket frame are out of its reach: each is masked where it is built.
"""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass

from sqlalchemy import select

from core.logger import logger
from core.security import RequestReader
from core.stealth import DOER_KEYS, DOER_SUFFIXES, HIDDEN_NAME, StealthMask, names_the_paid
from database.config import AsyncSessionLocal
from database.models import Worker

# How long one read of the hidden people serves every answer of this process.
KEPT_FOR = 5.0

# A test lends its own session here: the people it hides are not committed.
open_session = AsyncSessionLocal


@dataclass
class _Known:
    """Who is hidden, as this process last read it."""

    people: tuple[tuple[int, str], ...] = ()
    read_at: float | None = None
    # Raised by every write: a read that began before one is not kept.
    generation: int = 0


_known = _Known()


def forget_hidden() -> None:
    """Somebody was hidden, shown or renamed: the next answer reads the list again."""
    _known.generation += 1
    _known.read_at = None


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


async def _hidden_people() -> tuple[tuple[tuple[int, str], ...], bool]:
    """((id, full name) of every hidden card, whether that is certain).

    Read at most once in `KEPT_FOR` seconds. A database that does not answer
    must not turn `/health` into a 500, and must not read as «nobody is hidden»
    either: the last list known comes back, marked as uncertain.
    """
    now = time.monotonic()
    if _known.read_at is not None and now - _known.read_at < KEPT_FOR:
        return _known.people, True
    generation = _known.generation
    try:
        async with open_session() as db:
            rows = (
                await db.execute(
                    select(Worker.id, Worker.full_name).where(Worker.is_hidden.is_(True))
                )
            ).all()
    except Exception:
        logger.warning("[STEALTH] The hidden people were not read", exc_info=True)
        return _known.people, False
    people = tuple((row.id, row.full_name) for row in rows if row.full_name)
    if generation == _known.generation:
        _known.people, _known.read_at = people, now
    return people, True


async def floor_mask(reader: RequestReader | None) -> FloorMask:
    """The mask for this reader; nobody known is a table's screen, and reads no hidden name."""
    people, certain = await _hidden_people()
    own = reader.full_name if reader is not None else None
    names = {name for _, name in people if name != own}
    return FloorMask(tuple(sorted(names, key=len, reverse=True)), own, certain)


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


def mask_body(body: bytes, mask: FloorMask, *, status: int, path: str) -> bytes:
    """`body`, a JSON answer of `path`, without the hidden doers in it."""
    spelled = {name: _spellings(name) for name in mask.names}
    met = [name for name, ways in spelled.items() if any(way in body for way in ways)]
    if not mask.certain:
        own = _spellings(mask.own) if mask.own is not None else ()
        body = _ANY_DOER.sub(lambda said: said[0] if said[2] in own else said[1] + _MASKED, body)
    elif met:
        values = b"|".join(re.escape(way) for name in met for way in spelled[name])
        body = re.sub(
            b"(" + _DOER + b')"(?:' + values + b')"', lambda said: said[1] + _MASKED, body
        )
    if met and status >= 400 and not names_the_paid(path):
        body = _mask_refusal(body, StealthMask(names=tuple(met)))
    return body


def _mask_refusal(body: bytes, mask: StealthMask) -> bytes:
    """The refusal's sentence without the hidden names; a `detail` that is a list stays."""
    try:
        answer = json.loads(body)
    except ValueError:
        return body
    said = answer.get("detail") if isinstance(answer, dict) else None
    if not isinstance(said, str):
        return body

    def scrubbed(found: re.Match[bytes]) -> bytes:
        # The refusal's own `detail`, not one that lies deeper in its facts.
        if json.loads(found[2]) != said:
            return found[0]
        return found[1] + json.dumps(mask.scrub(said), ensure_ascii=False).encode()

    return _DETAIL.sub(scrubbed, body)
