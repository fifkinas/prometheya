import asyncio
import json
import math
import os
import secrets
import time
from dataclasses import dataclass

from starlette.websockets import WebSocket

from core.logger import logger
from core.redis_client import redis_client

# How long a freshly displayed QR code lives while nobody has scanned it.
# The tablet refreshes the code more often than this (see useTabletCore), so the
# screen always shows a valid QR.
#
# 300 rather than the old 120: the tablet redraws every 90 s, so a code on
# screen could already be 90 s old when somebody scanned it, leaving 30 s to act
# — enough for the one-field login, nothing else. Invariant 25 (refresh below
# TTL) now holds with three times the margin.
QR_SESSION_TTL = int(os.getenv("QR_SESSION_TTL", 300))

# How long there is to act AFTER scanning. Extended on EVERY touch from the
# phone, not only the first: the window used to be a fixed 600 s from the scan,
# so a person interrupted on the shop floor came back to a dead code no matter
# how live their page still was.
#
# «СК-31» (M2-21 F3): it slides only inside the code's absolute life, its own
# TTL + this window from the moment it was drawn -- a table code 11 min, a kiosk
# code 15 -- whatever was polled. `/auth/check` needs no cookie, so a window
# with no ceiling let one code opened on the floor be kept alive from home for
# days. A first claim always comes within the TTL, so it still gets the whole
# window: the interrupted person loses nothing, only the polling does.
QR_CLAIM_TTL = int(os.getenv("QR_CLAIM_TTL", 600))

# The table code («СК-23», P-10, decided on Fable 30.10.2026): the one code on a
# station's screen, bound to its table, signs a phone in AND seats it. It lives
# 60 s unscanned and the station redraws it every 30 s, so the oldest code on
# screen still has half its life when the camera reads it — a real scan takes
# 5–15 s from the camera to the opened link. Once a phone has it open, the
# claim window below takes over, exactly as for the kiosk's code. Invariant 25
# again: the redraw must stay below the TTL.
TABLE_QR_TTL = int(os.getenv("TABLE_QR_TTL", 60))
TABLE_QR_REFRESH_MS = 30_000

# A cap on how many QR sessions one tablet may hold at once. Every `get_qr` used
# to create a new record without clearing the previous one -- an open /ws let
# anyone exhaust the server's memory with a simple loop of requests.
MAX_SESSIONS_PER_TABLET = int(os.getenv("MAX_SESSIONS_PER_TABLET", 5))

# How long the tablet may keep printing after a successful QR scan, and how
# many jobs that one scan is worth. Without this the /ws print action took any
# payroll number from anyone on the shop network: a single frame could send
# 1000 labels through the physical printer under someone else's name.
#
# The grant is a token rather than the socket itself on purpose — the tablet
# reconnects on every network hiccup, and binding to the socket would have
# thrown the worker back to the QR screen mid-print.
PRINT_GRANT_TTL = int(os.getenv("PRINT_GRANT_TTL", 900))
PRINT_GRANT_MAX_USES = int(os.getenv("PRINT_GRANT_MAX_USES", 5))

# The socket's denial-of-service ceilings, and they are in-process rather than
# in Redis like core/ratelimit.py deliberately. That limiter fails OPEN when
# Redis is unreachable, which is the right call for an HTTP route and the wrong
# one here: a Redis outage must not be the moment these caps evaporate. Nor may
# it be the moment the plant's tablets are locked out of the socket that
# carries their QR codes, which is what a fail-CLOSED Redis limiter would do.
# A plain integer in this process answers correctly whatever Redis is doing.
#
# Every number is roughly twenty-five times a measured peak: a ceiling on
# absurdity, not a throttle anybody legitimate can feel. The measurements, from
# Frontend/src/TabletApp/useKioskSocket.ts — a tablet sends one `get_qr` every
# 90 s and one `pong` per 20 s server ping, so four frames a minute, maybe
# fifteen through a login-and-print. The largest legitimate frame is the print
# payload: a payroll number, a role, two integers and a 32-character token, a
# few hundred bytes. And there is one socket per wall tablet — sixteen slots in
# the plant today — plus whatever management dashboards are open.
WS_MAX_MESSAGE_BYTES = int(os.getenv("WS_MAX_MESSAGE_BYTES", 65536))
WS_MAX_MESSAGES_PER_MINUTE = int(os.getenv("WS_MAX_MESSAGES_PER_MINUTE", 240))
WS_MAX_CONNECTIONS = int(os.getenv("WS_MAX_CONNECTIONS", 500))
WS_MAX_CONNECTIONS_PER_IP = int(os.getenv("WS_MAX_CONNECTIONS_PER_IP", 40))

# At most one push per topic in this many seconds (batch «З», 11.09.2026). A
# station scans every few seconds at the peak, and every push makes each
# subscriber refetch its whole screen; without a window three welding tables
# and the dashboard would turn every burst of scans into a burst of GETs. The
# first change in a quiet window is pushed at once, so a lone scan still shows
# up immediately; changes inside the window collapse into one trailing push at
# its end, carrying the latest reason — nothing is lost, only merged.
TOPIC_COALESCE_SECONDS = 2.0

# At most this many topics on one socket (batch «З», 11.09.2026). A station
# watches one topic and the production panel one; `useStationChannel` opens a
# socket per topic. Without a cap one socket could name a new 16-character
# station with every frame it is allowed and keep all of them registered for
# as long as it stays connected. Four leaves room for a screen that watches
# its own station and the panel on one socket, and then some.
WS_MAX_TOPICS_PER_SOCKET = 4


def _text(value: object) -> str | None:
    """A Redis reply as text: the client may hand back bytes or str."""
    if isinstance(value, bytes):
        return value.decode()
    return value if isinstance(value, str) else None


@dataclass(slots=True)
class QrSession:
    """
    The tablet's single-use QR code.

    It names the tablet, not the socket. Binding a code to the socket object it
    was born on is what made scanning unreliable: `get_valid_session` refused any
    session whose socket had left `active_connections`, and `disconnect` deleted
    every session the socket owned — so one Wi-Fi hiccup, one kiosk unlock, or
    one deploy invalidated every code on every wall in the plant, while the codes
    themselves stayed on screen looking perfectly good. The tablet is back three
    seconds later and it is the same tablet; the code should still work.
    """

    session_id: str
    tablet_id: str
    claimed: bool = False
    # «СК-23»: the table whose screen drew the code, from the station's kiosk
    # cookie — never from the client. None for the wall kiosk's `get_qr`.
    workplace_code: str | None = None
    # When it was drawn (wall-clock seconds), on every code since «СК-31»: its
    # absolute life counts from here. 0.0 is a code from before that deploy.
    issued_at: float = 0.0

    @property
    def is_table_code(self) -> bool:
        return self.workplace_code is not None

    @property
    def ttl(self) -> int:
        """How long it lives unscanned."""
        return TABLE_QR_TTL if self.is_table_code else QR_SESSION_TTL

    @property
    def deadline(self) -> float:
        """The wall-clock second it dies at, whatever was polled («СК-31»)."""
        return self.issued_at + self.ttl + QR_CLAIM_TTL


class QrSessionStore:
    """
    Where QR codes live between the tablet drawing one and a phone using it.

    Redis, so the state outlives the socket AND the process: `prestart.sh` runs
    migrations and uvicorn restarts on every deploy, and a wall tablet mid-shift
    keeps showing whatever code it drew last.

    Redis being down must not stop people getting into the plant's system, so
    every method falls back to an in-process dictionary on any Redis error. That
    leg behaves exactly like the old code — a restart forgets everything — and is
    a degraded mode, not the design; it logs the first time it is used.
    """

    _SESSION_KEY = "qr:s:{sid}"
    _TABLET_KEY = "qr:t:{tid}"
    # «СК-23»: which signed-in device took a table code. SET NX, so of two
    # phones on one code exactly one is its owner — the first claim wins.
    _OWNER_KEY = "qr:o:{sid}"
    # «СК-31»: the table codes a phone has open. They leave `qr:t:` so the
    # 30-second redraw cannot evict them, and that took them out of the cap on
    # how many codes one screen may have alive: without a cap of their own every
    # code ever claimed stayed live. Scored by `issued_at`.
    _CLAIMED_KEY = "qr:c:{tid}"

    def __init__(self) -> None:
        self._memory: dict[str, tuple[QrSession, float]] = {}
        self._memory_owners: dict[str, str] = {}
        self._degraded = False
        # Instance attribute so a test can age a code without waiting it out.
        self._wall_clock = time.time

    @staticmethod
    def _encode(session: QrSession) -> str:
        data: dict[str, object] = {
            "t": session.tablet_id,
            "c": session.claimed,
            "at": session.issued_at,
        }
        if session.workplace_code is not None:
            data["w"] = session.workplace_code
        return json.dumps(data)

    @staticmethod
    def _decode(session_id: str, raw: str | bytes) -> QrSession:
        data = json.loads(raw)
        workplace = data.get("w")
        return QrSession(
            session_id=session_id,
            tablet_id=data["t"],
            claimed=bool(data.get("c")),
            workplace_code=workplace if isinstance(workplace, str) else None,
            issued_at=float(data.get("at") or 0.0),
        )

    def _stale(self, session: QrSession) -> bool:
        """A code past its life, whatever the store's own TTL says.

        Unscanned past its TTL, or past its absolute life however often it was
        polled («СК-31»). No `issued_at` is a kiosk code drawn before that
        deploy: refused rather than capped from now, because the deploy's socket
        drop already makes every wall tablet draw a new one on reconnect, and a
        record that cannot say its age is never given the benefit of the doubt.
        """
        if session.issued_at <= 0:
            return True
        now = self._wall_clock()
        if now > session.deadline:
            return True
        return not session.claimed and now - session.issued_at > session.ttl

    def _seconds_left(self, session: QrSession) -> int:
        """The claim window as a store expiry: it slides, never past the code's life."""
        left = math.ceil(session.deadline - self._wall_clock())
        return max(1, min(QR_CLAIM_TTL, left))

    # --- the in-process fallback ---

    def _fall_back(self, error: Exception) -> None:
        if not self._degraded:
            self._degraded = True
            logger.critical(
                "[WS] Redis недоступний — QR-сесії тримаю в пам'яті процесу. "
                "Вони не переживуть перезапуск бекенда: %s",
                error,
            )

    def _memory_prune(self) -> None:
        now = time.monotonic()
        for sid in [sid for sid, (_, exp) in self._memory.items() if exp <= now]:
            self._memory.pop(sid, None)
        # The owner goes with the code, as the Redis key expires with it.
        for sid in [sid for sid in self._memory_owners if sid not in self._memory]:
            self._memory_owners.pop(sid, None)

    def _memory_get(self, session_id: str) -> QrSession | None:
        self._memory_prune()
        entry = self._memory.get(session_id)
        return entry[0] if entry else None

    # --- the real thing ---

    async def assign(
        self, session_id: str, tablet_id: str, workplace_code: str | None = None
    ) -> QrSession:
        session = QrSession(
            session_id=session_id,
            tablet_id=tablet_id,
            workplace_code=workplace_code,
            issued_at=self._wall_clock(),
        )
        ttl = session.ttl
        try:
            tablet_key = self._TABLET_KEY.format(tid=tablet_id)
            await redis_client.set(
                self._SESSION_KEY.format(sid=session_id), self._encode(session), ex=ttl
            )
            # The oldest codes of the SAME tablet are evicted on purpose: the
            # previous QR has left the screen, so keeping it alive serves nobody
            # and an open /ws would otherwise be unbounded key growth.
            pipe = redis_client.pipeline()
            pipe.zadd(tablet_key, {session_id: time.time()})
            pipe.expire(tablet_key, QR_CLAIM_TTL)
            pipe.zrange(tablet_key, 0, -(MAX_SESSIONS_PER_TABLET + 1))
            _, _, stale = await pipe.execute()
            if stale:
                drop = redis_client.pipeline()
                drop.zrem(tablet_key, *stale)
                for sid in stale:
                    drop.delete(self._SESSION_KEY.format(sid=sid))
                await drop.execute()
        except Exception as e:
            self._fall_back(e)
            self._memory_prune()
            owned = [sid for sid, (s, _) in self._memory.items() if s.tablet_id == tablet_id]
            for sid in sorted(owned, key=lambda s: self._memory[s][1])[
                : max(0, len(owned) - MAX_SESSIONS_PER_TABLET + 1)
            ]:
                self._memory.pop(sid, None)
            self._memory[session_id] = (session, time.monotonic() + ttl)
        return session

    async def get(self, session_id: str | None) -> QrSession | None:
        if not session_id:
            return None
        try:
            raw = await redis_client.get(self._SESSION_KEY.format(sid=session_id))
        except Exception as e:
            self._fall_back(e)
            found = self._memory_get(session_id)
            return None if found is None or self._stale(found) else found
        if not raw:
            return None
        session = self._decode(session_id, raw)
        return None if self._stale(session) else session

    async def claim(self, session_id: str) -> QrSession | None:
        """The phone has the page open. Push the expiry out; do not spend the code.

        A table code leaves its tablet's index here («СК-23»): the station
        redraws every 30 s against a cap of five, so a code a phone is busy
        with would otherwise be evicted two and a half minutes into somebody
        typing a phone number. It still dies by its own life («СК-31»): the
        expiry slides only up to `deadline`, and it enters the screen's index of
        claimed codes, where it can be superseded.
        """
        session = await self.get(session_id)
        if not session:
            return None
        first_claim = not session.claimed
        session.claimed = True
        left = self._seconds_left(session)
        try:
            await redis_client.set(
                self._SESSION_KEY.format(sid=session_id), self._encode(session), ex=left
            )
            if session.is_table_code and first_claim:
                await self._index_claimed(session)
        except Exception as e:
            self._fall_back(e)
            self._memory[session_id] = (session, time.monotonic() + left)
        return session

    async def _index_claimed(self, session: QrSession) -> None:
        """Move a table code from the redraw's index to the claimed one, and hold the cap.

        A code is superseded when `MAX_SESSIONS_PER_TABLET` newer ones have been
        claimed on the same screen («СК-31»): it is deleted, with its owner, not
        only dropped from an index. A redraw alone supersedes nothing, so the
        person busy with a code keeps it. An entry past its life is pruned first,
        or the day's dead claims would evict somebody typing now.
        """
        key = self._CLAIMED_KEY.format(tid=session.tablet_id)
        pipe = redis_client.pipeline()
        pipe.zrem(self._TABLET_KEY.format(tid=session.tablet_id), session.session_id)
        pipe.zadd(key, {session.session_id: session.issued_at})
        pipe.expire(key, TABLE_QR_TTL + QR_CLAIM_TTL)
        pipe.zremrangebyscore(key, "-inf", self._wall_clock() - (TABLE_QR_TTL + QR_CLAIM_TTL))
        pipe.zrange(key, 0, -(MAX_SESSIONS_PER_TABLET + 1))
        replies = await pipe.execute()
        superseded = replies[-1]
        if superseded:
            drop = redis_client.pipeline()
            drop.zrem(key, *superseded)
            for sid in superseded:
                drop.delete(self._SESSION_KEY.format(sid=sid), self._OWNER_KEY.format(sid=sid))
            await drop.execute()

    async def take(self, session_id: str, owner: str) -> tuple[QrSession | None, str, bool]:
        """Make `owner` (a session's `sid`) the one device a table code belongs to («СК-23»).

        `(session, "ok", first)` for the first claim and for every later one by
        the same device — `first` True only the first time, so the caller knows
        when to tell the screen to redraw; `(session, "used", False)` when
        another device took it first; `(None, "gone", False)` when the code is
        dead. A wall-kiosk code has no owner to take and answers "ok" — its
        single use is `consume`, as before.
        """
        session = await self.claim(session_id)
        if session is None:
            return None, "gone", False
        if not session.is_table_code:
            return session, "ok", False
        key = self._OWNER_KEY.format(sid=session_id)
        # The owner key expires with the code («СК-31»), never after it.
        left = self._seconds_left(session)
        try:
            first = bool(await redis_client.set(key, owner, nx=True, ex=left))
            holder = owner if first else _text(await redis_client.get(key))
            if not first and holder == owner:
                await redis_client.expire(key, left)
        except Exception as e:
            self._fall_back(e)
            known = self._memory_owners.get(session_id)
            first = known is None
            if first:
                self._memory_owners[session_id] = owner
            holder = owner if first else known
        if holder != owner:
            return session, "used", False
        return session, "ok", first

    async def owner_of(self, session_id: str) -> str | None:
        """The `sid` that took a table code, or None."""
        try:
            return _text(await redis_client.get(self._OWNER_KEY.format(sid=session_id)))
        except Exception as e:
            self._fall_back(e)
            return self._memory_owners.get(session_id)

    async def consume(self, session_id: str) -> QrSession | None:
        """Spend the code. The same QR must never unlock a tablet twice."""
        try:
            raw = await redis_client.getdel(self._SESSION_KEY.format(sid=session_id))
        except Exception as e:
            self._fall_back(e)
            session = self._memory_get(session_id)
            self._memory.pop(session_id, None)
            self._memory_owners.pop(session_id, None)
            return None if session is None or self._stale(session) else session
        if not raw:
            return None
        session = self._decode(session_id, raw)
        try:
            await redis_client.zrem(self._TABLET_KEY.format(tid=session.tablet_id), session_id)
            await redis_client.zrem(self._CLAIMED_KEY.format(tid=session.tablet_id), session_id)
            await redis_client.delete(self._OWNER_KEY.format(sid=session_id))
        except Exception as e:
            # The code is already spent; a leftover index entry expires by TTL.
            self._fall_back(e)
        return None if self._stale(session) else session


class PrintGrant:
    """The print grant issued after a successful QR scan."""

    __slots__ = ("expires_at", "uses_left", "worker_code")

    def __init__(self, worker_code: str):
        self.worker_code = worker_code
        self.expires_at = time.monotonic() + PRINT_GRANT_TTL
        self.uses_left = PRINT_GRANT_MAX_USES

    @property
    def is_expired(self) -> bool:
        return time.monotonic() > self.expires_at


class ConnectionManager:
    def __init__(self):
        # Active tablet sockets (for broadcast).
        self.active_connections: set[WebSocket] = set()

        # Management screens subscribed to dashboard updates.
        # A subset of active_connections: a subscription is state on an already-open
        # socket, not a separate connection.
        self.dashboard_subscribers: set[WebSocket] = set()

        # Named change channels — `station:<code>` and `production` (batch «З»).
        # The same signal-only idea as the dashboard, split by topic so a
        # welding table is not woken by a scan at the testing bench. A topic
        # whose last subscriber left is removed, so the map holds only what is
        # being watched right now.
        self.topic_subscribers: dict[str, set[WebSocket]] = {}
        # The same membership read the other way: which topics a socket holds.
        # It is what the per-socket cap counts, and it lets disconnect() visit
        # only this socket's topics instead of every topic on the plant.
        self.topics_by_socket: dict[WebSocket, set[str]] = {}

        # The coalescing window's state, per topic: when the last push went
        # out, the newest reason waiting for the trailing push, and the task
        # that will send it. The tasks are held here because the event loop
        # keeps only a weak reference to a task — one nobody holds can be
        # collected mid-sleep and its push silently never happens.
        self.topic_last_sent: dict[str, float] = {}
        self.topic_pending: dict[str, str] = {}
        self.topic_trailing: dict[str, asyncio.Task[None]] = {}

        # The clock and the pause behind that window. Instance attributes so a
        # test can drive the 2 s window without waiting it out; patching the
        # modules instead would move the event loop's own clock as well.
        self._monotonic = time.monotonic
        self._sleep = asyncio.sleep

        # Where the QR codes themselves live (Redis, see QrSessionStore).
        self.sessions = QrSessionStore()

        # Which socket is a given wall tablet reachable on RIGHT NOW. The whole
        # point of the indirection: a tablet is a durable thing, a socket is not.
        self.tablet_to_ws: dict[str, WebSocket] = {}
        self.ws_to_tablet: dict[WebSocket, str] = {}

        # print_token -> PrintGrant
        self.print_grants: dict[str, PrintGrant] = {}

        # How many sockets each address is holding open, for the caps above.
        # Two dictionaries because the count has to be undone on disconnect and
        # the socket is the only thing `disconnect` is handed.
        self.connections_per_ip: dict[str, int] = {}
        self.ws_to_ip: dict[WebSocket, str] = {}

    # --- Connections ---

    def has_room_for(self, client_ip: str) -> bool:
        """Whether another socket may be accepted from this address.

        Asked BEFORE `accept()`, because a handshake that has been accepted has
        already cost what it costs. Two ceilings rather than one: the global
        number protects the process, and the per-address number stops one
        machine on the LAN from spending the whole global budget and starving
        the wall tablets — which is the shape a denial of service here takes.
        """
        if len(self.active_connections) >= WS_MAX_CONNECTIONS:
            return False
        return self.connections_per_ip.get(client_ip, 0) < WS_MAX_CONNECTIONS_PER_IP

    async def connect(
        self, websocket: WebSocket, tablet_id: str | None = None, *, client_ip: str | None = None
    ):
        """
        `tablet_id` comes from the kiosk cookie (`core.security.kiosk_device_id`)
        and never from the client: it is the address `send_auth_success` writes
        to, so a device that could name its own id could take delivery of a
        neighbouring tablet's unlock. It is passed only while that cookie
        CURRENTLY authorises — `kiosk_device_id` checks the signature and the
        `typ` claim but not `kiosk_ver`, so a cookie minted against a password
        that has since been changed still yields a real id. Sockets without one
        — a manager's dashboard, a plant that has not set the kiosk password, a
        tablet whose cookie has gone stale — get a per-connection id and behave
        exactly as they did before.

        `client_ip` is bookkeeping for `has_room_for`, and optional because the
        manager's own tests drive it with sockets that have no peer.
        """
        await websocket.accept()
        self.active_connections.add(websocket)

        if client_ip is not None:
            self.ws_to_ip[websocket] = client_ip
            self.connections_per_ip[client_ip] = self.connections_per_ip.get(client_ip, 0) + 1

        resolved = tablet_id or f"anon-{secrets.token_hex(6)}"
        displaced = self.tablet_to_ws.get(resolved)
        self.ws_to_tablet[websocket] = resolved
        self.tablet_to_ws[resolved] = websocket

        if (
            displaced is not None
            and displaced is not websocket
            and displaced in self.active_connections
        ):
            # Two live sockets answering to one tablet name, and the newcomer
            # takes delivery from here on — which is right for the ordinary
            # cause: a reconnect that overtook the old handler's `finally`,
            # because the shop-floor Wi-Fi blinked and the tablet was back
            # before the 60 s read timeout noticed it had gone. That is why
            # this is a line in the log rather than a refusal, and why it is
            # INFO: on this network it happens by itself.
            #
            # The cause worth being able to grep for is the other one — two
            # devices holding the SAME kiosk cookie, one of which then stops
            # receiving its own unlocks with nothing on screen to say so.
            logger.info("[WS] Планшет %s перехоплено іншим з'єднанням", resolved)

        logger.info("[WS] Планшет підключено. Всього: %s", len(self.active_connections))

    def disconnect(self, websocket: WebSocket):
        self.active_connections.discard(websocket)
        self.dashboard_subscribers.discard(websocket)
        for topic in self.topics_by_socket.pop(websocket, set()):
            subscribers = self.topic_subscribers.get(topic)
            if subscribers is None:
                continue
            subscribers.discard(websocket)
            if not subscribers:
                self.topic_subscribers.pop(topic, None)
                self.topic_last_sent.pop(topic, None)

        client_ip = self.ws_to_ip.pop(websocket, None)
        if client_ip is not None:
            remaining = self.connections_per_ip.get(client_ip, 1) - 1
            if remaining > 0:
                self.connections_per_ip[client_ip] = remaining
            else:
                self.connections_per_ip.pop(client_ip, None)

        tablet_id = self.ws_to_tablet.pop(websocket, None)
        # Only if this socket is still the current one. A tablet that reconnected
        # before the old handler's `finally` ran would otherwise erase its own
        # fresh registration and become unreachable.
        if tablet_id and self.tablet_to_ws.get(tablet_id) is websocket:
            self.tablet_to_ws.pop(tablet_id, None)

        # QR sessions deliberately survive: see QrSession.
        logger.info("[WS] Планшет відключено. Всього: %s", len(self.active_connections))

    # --- QR sessions ---

    async def assign_session(
        self, session_id: str, websocket: WebSocket, workplace_code: str | None = None
    ) -> QrSession:
        tablet_id = self.ws_to_tablet.get(websocket) or f"anon-{secrets.token_hex(6)}"
        return await self.sessions.assign(session_id, tablet_id, workplace_code)

    async def take_session(self, session_id: str, owner: str) -> tuple[QrSession | None, str]:
        """Take a table code for one device («СК-23»): "ok", "used" or "gone".

        Claims it first, so the screen hears `qr_claimed` if nobody had.
        """
        await self.claim_session(session_id)
        session, state, _first = await self.sessions.take(session_id, owner)
        return session, state

    def screen_is_live(self, session: QrSession) -> bool:
        """Whether the screen that drew this code is on its socket right now."""
        return self.tablet_to_ws.get(session.tablet_id) is not None

    async def tell_screen(self, session: QrSession, message: dict) -> bool:
        """One frame to the screen that drew a code, if it is on its socket."""
        websocket = self.tablet_to_ws.get(session.tablet_id)
        if websocket is None:
            return False
        try:
            await websocket.send_json(message)
            return True
        except Exception as e:
            logger.error("[WS] Помилка відправки на екран %s: %s", session.tablet_id, e)
            self.disconnect(websocket)
            return False

    async def get_valid_session(self, session_id: str | None) -> QrSession | None:
        """A valid session is one that exists and has not expired. That is all.

        It deliberately no longer asks whether the tablet is connected: it is the
        tablet's job to be there when the unlock arrives, and it reconnects in
        three seconds. Asking here meant a code died the moment the Wi-Fi blinked.
        """
        return await self.sessions.get(session_id)

    async def claim_session(self, session_id: str) -> bool:
        """The phone has the page open — push the expiry out, do not spend the code.

        «СК-23»: the first claim of a table's code tells the screen that drew
        it (`qr_claimed`), and the screen draws the next one at once -- the
        person behind in the queue is never shown a code a phone already has
        open, so the second phone on one code is the photo, not the queue.
        """
        before = await self.sessions.get(session_id)
        session = await self.sessions.claim(session_id)
        if session is None:
            return False
        if session.is_table_code and before is not None and not before.claimed:
            await self.tell_screen(session, {"type": "qr_claimed", "session_id": session_id})
        return True

    async def consume_session(self, session_id: str) -> QrSession | None:
        """Takes the session away for good -- the same QR cannot be used to log in twice."""
        return await self.sessions.consume(session_id)

    # --- Print grants ---

    def _prune_grants(self):
        for token in [t for t, g in self.print_grants.items() if g.is_expired]:
            self.print_grants.pop(token, None)

    def issue_print_grant(self, worker_code: str) -> str:
        """Grants the tablet the right to print under this specific payroll number."""
        self._prune_grants()
        token = secrets.token_urlsafe(24)
        self.print_grants[token] = PrintGrant(worker_code)
        return token

    def use_print_grant(self, token: str | None, worker_code: str | None) -> bool:
        """
        Consumes one use of the grant.

        Returns False if the token is missing, expired, exhausted or was issued for a
        different worker -- which is exactly what used to allow printing labels under
        somebody else's name.
        """
        if not token or not worker_code:
            return False

        grant = self.print_grants.get(token)
        if not grant:
            return False

        if grant.is_expired or grant.worker_code != worker_code:
            self.print_grants.pop(token, None)
            return False

        grant.uses_left -= 1
        if grant.uses_left <= 0:
            self.print_grants.pop(token, None)
        return True

    # --- Messaging ---

    async def _spend_at_a_live_tablet(self, session_id: str) -> tuple[QrSession, WebSocket] | None:
        """Burn the code and find the tablet that drew it — what «at the tablet» means.

        Both doors through a QR prove presence the same way: the code is spent
        here, once, and the tablet that showed it has to be on its socket now.
        None when either half fails; the code is gone either way, which is the
        point — a second try needs the next code on the screen.
        """
        session = await self.consume_session(session_id)
        if not session:
            logger.warning("[WS] Сесію %s не знайдено або вона вже використана.", session_id)
            return None

        websocket = self.tablet_to_ws.get(session.tablet_id)
        if websocket is None:
            logger.warning("[WS] Планшет %s зараз не на зв'язку.", session.tablet_id)
            return None
        return session, websocket

    def screen_kind(self, websocket: WebSocket) -> str:
        """`station:<code>` for a socket a station page holds, `tablet` otherwise.

        The station's own topic is the tell, and reading it costs a dictionary
        lookup: a station page subscribes to `station:<code>` on the very
        socket that draws its login code, and the wall kiosk subscribes to
        nothing. Sorted only so that a socket holding two (no screen of ours
        does) names the same one every time.
        """
        held = self.topics_by_socket.get(websocket, set())
        stations = sorted(topic for topic in held if topic.startswith("station:"))
        return stations[0] if stations else "tablet"

    async def spend_without_unlock(self, session_id: str) -> bool:
        """Spend a code at a live tablet and leave the tablet locked («Х-4b», 09.10.2026).

        For the promoted person with no password whom the tablet lets in: one
        code opens one account once, exactly as for a worker, but the tablet is
        not unlocked for printing — the person's phone is about to ask for a
        password, not hand them a print screen. The tablet redraws its code
        within 90 seconds.
        """
        return await self._spend_at_a_live_tablet(session_id) is not None

    async def send_auth_success(
        self,
        session_id: str,
        worker_id: str,
        worker_full_name: str,
        today_prints: dict | None = None,
        print_role: str | None = None,
        *,
        is_hidden: bool | None = False,
        seated_at: str | None = None,
    ) -> bool:
        """
        Unlocks the tablet and burns the QR session.

        Returns False if the session is already gone (expired or used) or the
        tablet is not reachable right now -- the caller decides whether that is
        an error. The socket is looked up at THIS moment through the tablet id,
        not remembered from when the code was drawn, so a tablet that dropped and
        came back still receives its unlock.

        «СК-9a» (24.10.2026): the code is drawn on the station page as well as
        on the wall kiosk, and a station is a hall screen anybody walking past
        reads. A hidden worker's name is therefore never sent, to either: the
        screen says «Вхід виконано» without it. One rule for both screens is
        simpler than a rule that has to ask which screen it is.

        «СК-23»: `seated_at` names the table a table code just seated the
        person at; the frame then says `seated: true` and the table, so the
        station shows «Вхід виконано — {ім'я} за столом» and redraws.
        """
        found = await self._spend_at_a_live_tablet(session_id)
        if found is None:
            return False
        _, websocket = found

        # Which kind of screen showed the code — the proof «СК-9b» waits for:
        # one real login from a station before the wall kiosk may go.
        logger.info("[WS] QR login: worker %s on %s", worker_id, self.screen_kind(websocket))

        # The print grant is issued together with the unlock: the QR session itself is
        # burnt at that moment, so binding the print to it would not be possible.
        print_token = self.issue_print_grant(worker_id)

        try:
            await websocket.send_json(
                {
                    "type": "auth_success",
                    "worker_id": worker_id,
                    "worker_full_name": "" if is_hidden else worker_full_name,
                    "today_prints": today_prints or {},
                    "print_token": print_token,
                    # Which sticker series this person's post suggests, so the
                    # tablet can open on the run length rather than put the
                    # day's series question to somebody whose post already
                    # answers it («Р-13»). Null keeps the question: the screen is
                    # the only thing that can settle it for a packer or an
                    # undecided trainee, and a guessed series is a wasted
                    # sticker.
                    "print_role": print_role,
                    "seated": seated_at is not None,
                    "workplace_code": seated_at,
                }
            )
            return True
        except Exception as e:
            logger.error("[WS] Помилка відправки auth_success: %s. Відключаю сокет.", e)
            self.disconnect(websocket)
            return False

    # --- Management dashboard updates ---

    def subscribe_dashboard(self, websocket: WebSocket) -> None:
        self.dashboard_subscribers.add(websocket)
        logger.info(
            "[WS] Дашборд підписано. Всього підписників: %s", len(self.dashboard_subscribers)
        )

    async def notify_dashboard(self, reason: str) -> None:
        """
        Tells open management panels that the data has changed.

        Deliberately sends ONLY a signal, never the data itself. The dashboard is
        assembled from seven different queries with different access rights; pushing
        those through the socket would mean duplicating the whole authorisation layer
        in the messaging channel. Instead the client re-fetches what it is entitled to
        -- and only when something has actually happened.

        The panel used to poll in a loop: seven parallel requests every 15 seconds on
        every open screen, for a whole shift, mostly to receive exactly the same data
        back again.
        """
        if not self.dashboard_subscribers:
            return

        message = {"type": "dashboard_update", "reason": reason}
        for connection in list(self.dashboard_subscribers):
            try:
                await connection.send_json(message)
            except Exception as e:
                logger.error("[WS] Помилка розсилки дашборда, відключаю сокет: %s", e)
                self.disconnect(connection)

    # --- Topic channels (batch «З») ---

    def subscribe_topic(self, websocket: WebSocket, topic: str) -> bool:
        """
        Adds the socket to a topic. Who may subscribe is the router's call.

        False, and nothing registered, when the socket already holds
        WS_MAX_TOPICS_PER_SOCKET other topics. Asking again for a topic the
        socket already holds is not counted: a re-sent subscribe stays harmless.
        """
        held = self.topics_by_socket.setdefault(websocket, set())
        if topic not in held and len(held) >= WS_MAX_TOPICS_PER_SOCKET:
            logger.warning("[WS] Відмовлено в підписці на %s: ліміт каналів на сокет", topic)
            return False
        held.add(topic)
        self.topic_subscribers.setdefault(topic, set()).add(websocket)
        logger.info(
            "[WS] Підписка на %s. Підписників: %s", topic, len(self.topic_subscribers[topic])
        )
        return True

    async def notify_topic(self, topic: str, reason: str) -> None:
        """
        Tells a topic's subscribers that something behind it changed.

        A signal and nothing more, for the reason `notify_dashboard` gives: the
        station and the production panel each refetch through their own gated
        endpoint, so the socket never has to know who may see which numbers.

        Coalesced per topic (see TOPIC_COALESCE_SECONDS). While a trailing push
        is already scheduled, a new change only replaces the reason it will
        carry — sending now as well would put two pushes inside one window
        whenever the loop ran the trailing task a moment late.
        """
        if not self.topic_subscribers.get(topic):
            return

        pending = self.topic_trailing.get(topic)
        if pending is not None and not pending.done():
            self.topic_pending[topic] = reason
            return

        now = self._monotonic()
        last = self.topic_last_sent.get(topic)
        if last is None or now - last >= TOPIC_COALESCE_SECONDS:
            self.topic_last_sent[topic] = now
            await self._send_topic(topic, reason)
            return

        self.topic_pending[topic] = reason
        self.topic_trailing[topic] = asyncio.create_task(
            self._trailing_topic_push(topic, TOPIC_COALESCE_SECONDS - (now - last))
        )

    async def _trailing_topic_push(self, topic: str, delay: float) -> None:
        """The one push at the end of a busy window."""
        try:
            await self._sleep(delay)
        except asyncio.CancelledError:
            # Shutdown. The screens' refetch interval covers a lost signal.
            self.topic_trailing.pop(topic, None)
            self.topic_pending.pop(topic, None)
            raise
        # Every piece of state is settled BEFORE the first await below. A change
        # that arrives while the push is still going out must see an ordinary
        # window that has just started, and schedule a trailing push of its
        # own — not find this task still registered and hand its reason to a
        # push that has already been composed.
        self.topic_trailing.pop(topic, None)
        reason = self.topic_pending.pop(topic, None)
        if reason is None:
            return
        self.topic_last_sent[topic] = self._monotonic()
        await self._send_topic(topic, reason)

    async def _send_topic(self, topic: str, reason: str) -> None:
        subscribers = self.topic_subscribers.get(topic)
        if not subscribers:
            return
        message = {"type": "topic_update", "topic": topic, "reason": reason}
        for connection in list(subscribers):
            try:
                await connection.send_json(message)
            except Exception as e:
                logger.error("[WS] Помилка розсилки каналу %s, відключаю сокет: %s", topic, e)
                self.disconnect(connection)

    async def close_topics(self) -> None:
        """Cancels every scheduled trailing push; for the app's shutdown."""
        tasks = list(self.topic_trailing.values())
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        self.topic_trailing.clear()
        self.topic_pending.clear()

    async def broadcast(self, message: dict):
        for connection in list(self.active_connections):
            try:
                await connection.send_json(message)
            except Exception as e:
                logger.error("[WS] Помилка broadcast, відключаю сокет: %s", e)
                self.disconnect(connection)


manager = ConnectionManager()
