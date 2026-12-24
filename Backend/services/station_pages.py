"""The station page on a PC: its beat, the table it shows, the move from «Пристрої» («О-4b»).

Since «О-4» the kiosk unit is instance-less: the PC learns its table from the
sticker and keeps the code in the page's own storage, and the server never
heard it -- so «Пристрої» could not say which table a PC stands at, and the
only way to move one was a person at the bench with the sticker. Door 2 of
«О-4b» (designed 10.10.2026) gives the page a beat, as the tablet has had
since «Т-2b»: once a minute the page says «I am <device id>, showing <code>»,
and the beat's answer carries the one command a page can take, «move to».

**Why the page and not the agent.** The agent cannot reach the page's storage
(Chromium's profile belongs to the kiosk user); a `move_to` agent command would
have to rewrite the unit's URL and restart Chromium -- ten dark seconds on the
bench and a polkit change on every PC. The page moves itself exactly as a
sticker moves it.

**Where it lives.** Redis only, three keys per page, all short-lived:

- `pc:<device_id>` → `{code, address, seen_at, bound, kid[, moving_to,
  outbox, clock_drift_seconds]}`, 180 s -- the page as its last beat
  described it: `bound` the table its kiosk cookie is bound to («СК-28»,
  null for none), `kid` the kiosk identity that beat came under
  (`core.security.kiosk_device_id`: the cookie's `tid`, `legacy-<hash>`, or
  null with no cookie -- «СК-29»); silent for three minutes, it is gone;
- `pc:addr:<ip>` → `device_id`, 180 s -- the newest page seen from an address,
  which is how a page finds its PC row (`print_agents.address`, the agent's
  last poll: the agent and the browser run on one machine with one DHCP
  reservation). **Through the NAT hairpin every page arrives as the plant's one
  WAN address and nothing matches -- the match needs split DNS** (the owner's
  step, `docs/network-pilot.md`);
- `pc:<device_id>:command` → `{move_to, kid}`, 180 s -- a move waiting,
  addressed to the kiosk identity the admin saw on the line, taken atomically
  by the next beat under that identity and never delivered twice.

The device id is the page's own (`prometheya.pc.device_id` in localStorage);
it admits no colon, so a page key can never be mistaken for the other two.

No Redis: the beat answers `{command: null}`, and the panel says the page's
table is unknown and refuses the move with that reason -- the «И-1» degrade.

**A page with no table yet («О-4c», 24.10.2026).** A PC out of the box shows
the bare `/station` and holds no kiosk cookie -- the cookie is typed in at a
table's lock card, and there is no table yet. Its beat goes to the LAN-only
`POST /station/pc-beat` and is kept as the same line with `code: None`, under
the same keys and for the same three minutes, so «Пристрої» can seat it with
«Перенести на стіл…» and the sticker is no longer the only first seat.

**The bond («СК-28», 31.10.2026).** The table a beat names is the page's
word; the table its kiosk cookie is bound to (`tbl`) is the server's. The
line carries both, so «Пристрої» can say whether the PC's backdated bench
time would be believed. «Закріпити за столом» (`device_admin.bind_page`)
sends the page a move to the table it already shows: the beat that takes it
re-mints the cookie bound there, and the page, already home, stays put.

**The addressee («СК-29», 01.11.2026, the security review of «СК-28»).** The
device id is the page's own word, so a command addressed to it alone went to
whoever beat under that id first -- and the beat that takes a move re-mints
its cookie bound to the move's table. The line therefore keeps the kiosk
identity each beat came under (`kid`), «Пристрої» shows it, the admin's press
names the identity it saw (`device_admin.PAGE_CHANGED` when the line moved
on), and the command carries it: a beat takes the command only under that
same identity (`_TAKE_ADDRESSED`, one Lua script). A beat under another one
leaves the command where it is and is answered with none. A command written
before «СК-29» carries no `kid` and is taken by any beat, as it was.
"""

from __future__ import annotations

import json
import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from core.errors import ConflictError, NotFoundError, ValidationError
from core.logger import logger
from core.redis_client import redis_client
from database.models import Workplace
from services import contact_losses, scan_replay, station_touches

# A page silent this long is gone from the list: three missed beats.
PAGE_TTL_SECONDS = 180
# A move nobody took within the same three minutes is dropped: the page it was
# for has stopped beating, and a move landing hours later would surprise the
# person who sat down at that PC meanwhile.
COMMAND_TTL_SECONDS = 180
# `useStationBeat.ts` PC_BEAT_MS, kept in step by hand.
PAGE_BEAT_SECONDS = 60

PREFIX = "pc:"
ADDR_PREFIX = "pc:addr:"
COMMAND_SUFFIX = ":command"

# The id the page mints: no colon, so `pc:<id>` is never an address or a command key.
DEVICE_ID_RE = re.compile(r"^[A-Za-z0-9._-]{8,64}$")

# «СК-29»: take the move only when it is addressed to this beat's kiosk
# identity, in one step. GET then DEL in two trips would let two beats both
# read it; a blind GETDEL would hand it to any beat under the page's id.
# ARGV[1] is the beat's identity, "" for none (`kiosk_device_id` never
# answers ""). Answers {1, raw} when taken, {0, raw} when left for its
# addressee, nil when there is no command. A value that is not our JSON is
# taken (and dropped by the reader), as the GETDEL took it. «В-76»: a command
# with no `kid` field was written before «СК-29» and addresses nobody, so it is
# deleted and handed to no beat.
_TAKE_ADDRESSED = """
local raw = redis.call('GET', KEYS[1])
if not raw then return nil end
local ok, cmd = pcall(cjson.decode, raw)
if not ok or type(cmd) ~= 'table' then
  redis.call('DEL', KEYS[1])
  return {1, raw}
end
local kid = cmd['kid']
if kid == nil then
  redis.call('DEL', KEYS[1])
  return {0, raw}
end
if kid == cjson.null then kid = '' end
if kid == ARGV[1] then
  redis.call('DEL', KEYS[1])
  return {1, raw}
end
return {0, raw}
"""

NO_SUCH_TABLE = "Столу «{code}» немає - перевірте адресу сторінки столу."
BAD_DEVICE_ID = "Сторінка столу назвала себе невідомим ідентифікатором - перезавантажте її."
PAGES_UNAVAILABLE = "Стіл сторінки невідомий - Redis недоступний"
PAGE_NOT_SEEN = "Сторінку не бачили понад 3 хв - ПК вимкнений або на іншій адресі"
# «О-4c»: the page beats from the bare `/station`, so it shows no table yet.
PAGE_UNSEATED = "ПК ще не знає свого столу"
NO_SUCH_PAGE = "Такої сторінки вже немає - оновіть сторінку «Пристрої»."
# The bench's own sentence (`useStationHoming.ts`), shared by both doors of
# «О-4b»: a table somebody holds is released first, then the PC moves.
TABLE_OCCUPIED = "Спершу звільніть стіл «{label}», потім переносьте ПК."
ALREADY_THERE = "ПК уже стоїть за столом «{label}»."
TABLE_OFF = "Стіл «{label}» вимкнено - ПК на нього не перенести."


# «СК-20»: what a beat may say about the page's outbox and clock. A count past
# these is a page bug, clamped rather than refused -- a strange number must not
# cost the beat (the «Т-6a» touches rule).
OUTBOX_MAX = 100_000
DRIFT_MAX_SECONDS = 7 * 86_400


def clamp(value: int, high: int, *, low: int = 0) -> int:
    return max(low, min(high, value))


def page_key(device_id: str) -> str:
    return f"{PREFIX}{device_id}"


def addr_key(address: str) -> str:
    return f"{ADDR_PREFIX}{address}"


def command_key(device_id: str) -> str:
    return f"{PREFIX}{device_id}{COMMAND_SUFFIX}"


def _now() -> datetime:
    return datetime.now(UTC)


def _text(value: object) -> str | None:
    if isinstance(value, bytes):
        return value.decode()
    return value if isinstance(value, str) else None


def _json(value: object) -> dict | None:
    """A stored value read back, or None for anything that is not our dict."""
    text = _text(value)
    if text is None:
        return None
    try:
        data = json.loads(text)
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


async def beat(
    db: AsyncSession,
    code: str,
    device_id: str,
    address: str | None,
    touches: int = 0,
    outbox: int = 0,
    clock_drift_seconds: int = 0,
    declared: Sequence[UUID] = (),
    tid: str | None = None,
    bound: str | None = None,
    kid: str | None = None,
    storage_persisted: bool | None = None,
) -> tuple[dict, contact_losses.Beat]:
    """The route's half: the table must exist, and is recorded as stored (lower-case).

    The page's answer, and beside it the beat as `contact_losses` needs it
    («ЗС-1a»): the line below lives three minutes, the PC's days for good.

    `touches` is the page's count since its last beat («Т-6a»), added to the
    table's day after the line is written -- a Redis hiccup costs the count,
    never the beat. `outbox` and `clock_drift_seconds` («СК-20») are the
    scans the page still holds and how far its clock is from the server's,
    kept on the line for «Пристрої». `declared` is the page's `outbox_ids`
    («СК-20c»): the scans it holds, kept for this table under its device id
    and `tid`, the kiosk cookie's identity («СК-27»; None declares nothing).
    `bound` is the table the kiosk cookie is bound to («СК-28»), kept on the
    line for «Пристрої». `kid` is the kiosk identity the beat came under
    («СК-29»): kept on the line, and the only identity a move may go to.
    `storage_persisted` is the browser's answer to `persist()` («СК-56»,
    P-236a D3), kept on the line for «Пристрої»; None when the page has not said.
    """
    wanted = (code or "").strip().lower()
    table = (
        await db.execute(select(Workplace).where(Workplace.code == wanted))
    ).scalar_one_or_none()
    if table is None:
        raise NotFoundError(NO_SUCH_TABLE.format(code=code))
    result = await record_beat(
        device_id,
        table.code,
        address,
        outbox=clamp(outbox, OUTBOX_MAX),
        drift=clamp(clock_drift_seconds, DRIFT_MAX_SECONDS, low=-DRIFT_MAX_SECONDS),
        bound=bound,
        kid=kid,
        storage_persisted=storage_persisted,
    )
    await station_touches.add_touches(table.code, touches)
    # The server's record of contact with this table («СК-20», the evidence).
    await scan_replay.record_contact(table.code, device_id=device_id, tid=tid, declared=declared)
    return result, contact_losses.Beat(
        device_id=device_id,
        kind=contact_losses.PC,
        at=_now(),
        workplace_id=table.id,
        workplace_code=table.code,
        address=address,
    )


async def beat_unseated(
    device_id: str, address: str | None, touches: int = 0, kid: str | None = None
) -> dict:
    """The beat of a page that shows no table yet («О-4c»): its line with `code: None`.

    The answer is the table beat's own -- the move waiting for THIS device id,
    or nothing. `touches` is accepted and dropped: the counter is kept per
    table, and a page at no table has none to add them to.

    **The write is bound to the address** (the security review of 24.10.2026):
    the caller holds no cookie, so a device id is all it proves, and an id
    known or guessed would otherwise let any LAN device overwrite a seated
    page's line with `code: None` and take the move meant for it. A line that
    already exists under this id from another address is left alone -- no
    line written, no command taken -- and the answer is `{}`, which tells the
    caller nothing. From the same address (a seated PC whose page fell back to
    the bare `/station`) or for an id with no line, the beat proceeds.

    `kid` is the kiosk identity of whatever cookie the request carried
    («СК-29»; None for none, the usual case here): kept on the line and
    matched against a move's addressee like the seated beat's.
    """
    del touches
    return await record_beat(device_id, None, address, same_address_only=True, kid=kid)


async def _held_elsewhere(device_id: str, address: str | None) -> bool:
    """Whether a line for this id exists and was written from another address.

    Redis down reads as «no»: `record_beat` then fails its own read the same
    way and answers `{command: null}`, writing nothing.
    """
    try:
        data = _json(await redis_client.get(page_key(device_id)))
    except Exception:
        return False
    return data is not None and data.get("address") != address


async def record_beat(
    device_id: str,
    code: str | None,
    address: str | None,
    *,
    same_address_only: bool = False,
    outbox: int = 0,
    drift: int = 0,
    bound: str | None = None,
    kid: str | None = None,
    storage_persisted: bool | None = None,
) -> dict:
    """Keep the page's line and hand it the move waiting for it, if any.

    One round trip for the read: the command is taken (`_TAKE_ADDRESSED`) and
    the line read in the same pipeline. The beat that delivers a move records `moving_to`, so the
    panel keeps saying «надіслано» until the page's next beat -- from the new
    table, on load -- replaces the line. A page that failed to move beats from
    the old table a minute later and the line simply says so.

    `same_address_only` is the cookie-less beat's guard (`beat_unseated`): it
    is asked before the GETDEL, so a refused beat takes no command either.

    A move to the table the page already shows is a real move only while the
    cookie is not bound there («СК-28», «Закріпити за столом»): the route
    re-mints the cookie on it and the page, already home, stays. Bound
    already, it is dropped as before.

    «СК-29»: the command is taken only by a beat under the kiosk identity it
    is addressed to (`kid`, None for a page with no cookie). Another
    identity's beat leaves it in Redis for its addressee, is answered with no
    command, and is logged. The answer carries the beat's own `kiosk_id`, so
    the station can print it where the person comparing it stands.
    """
    if not DEVICE_ID_RE.match(device_id or ""):
        raise ValidationError(BAD_DEVICE_ID)
    if same_address_only and await _held_elsewhere(device_id, address):
        logger.warning(f"[ПРИСТРОЇ] unseated beat for a page held at another address: {address}")
        return {}
    try:
        pipe = redis_client.pipeline(transaction=False)
        pipe.eval(_TAKE_ADDRESSED, 1, command_key(device_id), kid or "")
        pipe.get(page_key(device_id))
        take, before_raw = await pipe.execute()
        taken = _taken(device_id, kid, take)
        before = _page(device_id, before_raw)
    except Exception as exc:
        # The page keeps working without its line; the panel says why.
        logger.warning(f"[ПРИСТРОЇ] page beat of table {code} not read: {exc}")
        return {"command": None, "kiosk_id": kid}
    raw_target = taken.get("move_to") if taken else None
    move_to = (
        raw_target
        if isinstance(raw_target, str) and (raw_target != code or bound != code)
        else None
    )
    line: dict = {
        "code": code,
        "address": address,
        "seen_at": _now().isoformat(),
        "bound": bound,
        "kid": kid,
    }
    if move_to:
        line["moving_to"] = move_to
    if outbox:
        line["outbox"] = outbox
    if drift:
        line["clock_drift_seconds"] = drift
    if storage_persisted is not None:
        line["storage_persisted"] = storage_persisted
    try:
        pipe = redis_client.pipeline(transaction=False)
        pipe.set(page_key(device_id), json.dumps(line), ex=PAGE_TTL_SECONDS)
        if address:
            pipe.set(addr_key(address), device_id, ex=PAGE_TTL_SECONDS)
        await pipe.execute()
    except Exception as exc:
        # The move was taken, so it is delivered all the same: the page moves,
        # and only the panel's line waits for the next beat.
        logger.warning(f"[ПРИСТРОЇ] page line of table {code} not written: {exc}")
    # The panel polls; a push is for what changes its line -- a new page, a
    # page at another table, a move just taken.
    if (
        before is None
        or before.code != code
        or move_to
        or before.moving_to
        or (before.outbox > 0) != (outbox > 0)
        or before.bound_to != bound
        or before.kiosk_id != kid
        or before.storage_persisted != storage_persisted
    ):
        await _repaint()
    return {"command": {"move_to": move_to} if move_to else None, "kiosk_id": kid}


def _short(kid: object) -> str:
    """An identity in a log line: its first six characters, «none» for none."""
    return kid[:6] if isinstance(kid, str) and kid else "none"


def _taken(device_id: str, kid: str | None, take: object) -> dict | None:
    """The command `_TAKE_ADDRESSED` handed this beat, or None (none, or not its own)."""
    if not isinstance(take, list | tuple) or len(take) != 2:
        return None
    status, raw = take
    if status == 1:
        return _json(raw)
    left = _json(raw) or {}
    logger.warning(
        "[ПРИСТРОЇ] command for page %s at %s is addressed to kiosk %s, a beat came from %s",
        device_id[:6],
        left.get("move_to"),
        _short(left.get("kid")),
        _short(kid),
    )
    return None


async def _repaint() -> None:
    from services.ws_manager import manager

    await manager.notify_dashboard("devices")


@dataclass
class Page:
    device_id: str
    # None: the page beats from the bare `/station` and knows no table yet («О-4c»).
    code: str | None
    address: str | None
    seen_at: datetime
    moving_to: str | None = None
    # A move written and not yet taken by a beat.
    waiting: str | None = None
    # «СК-20»: scans the page still holds, and its clock minus the server's.
    outbox: int = 0
    clock_drift_seconds: int = 0
    # «СК-28»: the table the page's kiosk cookie is bound to; None for none.
    bound_to: str | None = None
    # «СК-29»: the kiosk identity the last beat came under; None for none.
    kiosk_id: str | None = None
    # «В-76»: False for a line written before beats carried an identity, where
    # None means «not said» rather than «no cookie». The next beat says.
    identified: bool = True
    # «СК-56»: the browser's answer to `persist()`; None when the page has not said.
    storage_persisted: bool | None = None


@dataclass
class Pages:
    """Every page Redis remembers, or `available = False` when it could not say."""

    available: bool
    by_id: dict[str, Page] = field(default_factory=dict)
    by_address: dict[str, str] = field(default_factory=dict)

    @property
    def pending(self) -> bool:
        return any(p.moving_to or p.waiting for p in self.by_id.values())


def _page(device_id: str, raw: object) -> Page | None:
    data = _json(raw)
    if data is None or "code" not in data:
        return None
    code = data["code"]
    if code is not None and not isinstance(code, str):
        return None
    try:
        seen = datetime.fromisoformat(str(data.get("seen_at")))
    except ValueError:
        return None
    address = data.get("address")
    moving = data.get("moving_to")
    outbox = data.get("outbox")
    drift = data.get("clock_drift_seconds")
    bound = data.get("bound")
    kid = data.get("kid")
    persisted = data.get("storage_persisted")
    return Page(
        device_id=device_id,
        code=code,
        address=address if isinstance(address, str) else None,
        seen_at=seen if seen.tzinfo else seen.replace(tzinfo=UTC),
        moving_to=moving if isinstance(moving, str) else None,
        outbox=outbox if isinstance(outbox, int) and not isinstance(outbox, bool) else 0,
        clock_drift_seconds=drift if isinstance(drift, int) and not isinstance(drift, bool) else 0,
        bound_to=bound if isinstance(bound, str) and bound else None,
        kiosk_id=kid if isinstance(kid, str) and kid else None,
        identified="kid" in data,
        storage_persisted=persisted if isinstance(persisted, bool) else None,
    )


async def read_pages() -> Pages:
    """One SCAN over `pc:*` and one MGET: the page lines, the address index, the moves."""
    try:
        keys = [k async for k in redis_client.scan_iter(match=f"{PREFIX}*", count=500)]
        names = [_text(k) or "" for k in keys]
        values = await redis_client.mget(names) if names else []
    except Exception as exc:
        logger.warning(f"[ПРИСТРОЇ] station pages not read: {exc}")
        return Pages(available=False)

    pages = Pages(available=True)
    waiting: dict[str, str] = {}
    for name, raw in zip(names, values, strict=True):
        if name.startswith(ADDR_PREFIX):
            device = _text(raw)
            if device:
                pages.by_address[name[len(ADDR_PREFIX) :]] = device
        elif name.endswith(COMMAND_SUFFIX):
            move = _json(raw)
            if move and isinstance(move.get("move_to"), str):
                waiting[name[len(PREFIX) : -len(COMMAND_SUFFIX)]] = move["move_to"]
        else:
            device_id = name[len(PREFIX) :]
            page = _page(device_id, raw)
            if page is not None:
                pages.by_id[device_id] = page
    for device_id, target in waiting.items():
        if device_id in pages.by_id:
            pages.by_id[device_id].waiting = target
    return pages


def match(pages: Pages, address: str | None, ambiguous: set[str]) -> Page | None:
    """The page standing at a PC's address -- none when two PCs claim that address.

    Two agent rows on one address is the hairpin (or a stale row), and a guess
    there would move the wrong bench's screen.
    """
    if not address or address in ambiguous:
        return None
    device_id = pages.by_address.get(address)
    page = pages.by_id.get(device_id) if device_id else None
    return page if page is not None and page.address == address else None


async def load_page(device_id: str) -> Page | None:
    """The page's line now; ConflictError when Redis cannot say."""
    if not DEVICE_ID_RE.match(device_id or ""):
        return None
    try:
        raw = await redis_client.get(page_key(device_id))
    except Exception as exc:
        logger.warning(f"[ПРИСТРОЇ] page not read: {exc}")
        raise ConflictError(PAGES_UNAVAILABLE) from exc
    return _page(device_id, raw)


async def page_at(address: str | None) -> Page | None:
    """The page a PC's address points at now; ConflictError when Redis cannot say."""
    if not address:
        return None
    try:
        device_id = _text(await redis_client.get(addr_key(address)))
    except Exception as exc:
        logger.warning(f"[ПРИСТРОЇ] page by address not read: {exc}")
        raise ConflictError(PAGES_UNAVAILABLE) from exc
    if not device_id:
        return None
    page = await load_page(device_id)
    return page if page is not None and page.address == address else None


async def send_move(device_id: str, to_code: str, kid: str | None) -> None:
    """Leave the move for the page's next beat; ConflictError when Redis is down.

    «СК-29»: addressed to `kid`, the kiosk identity the admin saw on the
    page's line (None: a page beating with no cookie). Only a beat under that
    identity takes it (`record_beat`).
    """
    try:
        await redis_client.set(
            command_key(device_id),
            json.dumps({"move_to": to_code, "kid": kid}),
            ex=COMMAND_TTL_SECONDS,
        )
    except Exception as exc:
        logger.warning(f"[ПРИСТРОЇ] move command not written: {exc}")
        raise ConflictError(PAGES_UNAVAILABLE) from exc


async def send_moves(moves: Sequence[tuple[str, str, str | None]]) -> None:
    """Leave several moves at once, all or none («Щ-8» swap); ConflictError when Redis is down.

    One MULTI/EXEC: either every page finds its command on its next beat, or
    none does -- a swap that moved one PC and not the other would leave two
    PCs at one table and none at the other.
    """
    try:
        pipe = redis_client.pipeline(transaction=True)
        for device_id, to_code, kid in moves:
            pipe.set(
                command_key(device_id),
                json.dumps({"move_to": to_code, "kid": kid}),
                ex=COMMAND_TTL_SECONDS,
            )
        await pipe.execute()
    except Exception as exc:
        logger.warning(f"[ПРИСТРОЇ] swap commands not written: {exc}")
        raise ConflictError(PAGES_UNAVAILABLE) from exc


def page_dict(page: Page, labels: dict[str, str], now: datetime | None = None) -> dict:
    """The page's line as «Пристрої» draws it."""
    moment = now or _now()
    target = page.waiting or page.moving_to
    return {
        "device_id": page.device_id,
        "code": page.code,
        "label_uk": labels.get(page.code) if page.code else None,
        # «О-4c»: said instead of the table line while the page knows none.
        "state_uk": PAGE_UNSEATED if page.code is None else None,
        "address": page.address,
        "seen_at": page.seen_at,
        "seconds_ago": max(0, int((moment - page.seen_at).total_seconds())),
        "move_to": target,
        "move_to_label": labels.get(target) if target else None,
        "outbox": page.outbox,
        "clock_drift_seconds": page.clock_drift_seconds,
        # «СК-28»: whether this PC's backdated bench time would be believed.
        "bound_to": page.bound_to,
        "bound_label": labels.get(page.bound_to) if page.bound_to else None,
        # «СК-29»: the kiosk identity the admin compares with the PC's own screen.
        "kiosk_id": page.kiosk_id,
        # «СК-56»: whether the page's browser keeps its stored scans.
        "storage_persisted": page.storage_persisted,
    }
