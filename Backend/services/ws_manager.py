import json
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
QR_CLAIM_TTL = int(os.getenv("QR_CLAIM_TTL", 600))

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

    def __init__(self) -> None:
        self._memory: dict[str, tuple[QrSession, float]] = {}
        self._degraded = False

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

    def _memory_get(self, session_id: str) -> QrSession | None:
        self._memory_prune()
        entry = self._memory.get(session_id)
        return entry[0] if entry else None

    # --- the real thing ---

    async def assign(self, session_id: str, tablet_id: str) -> QrSession:
        session = QrSession(session_id=session_id, tablet_id=tablet_id)
        try:
            tablet_key = self._TABLET_KEY.format(tid=tablet_id)
            await redis_client.set(
                self._SESSION_KEY.format(sid=session_id),
                json.dumps({"t": tablet_id, "c": False}),
                ex=QR_SESSION_TTL,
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
            self._memory[session_id] = (session, time.monotonic() + QR_SESSION_TTL)
        return session

    async def get(self, session_id: str | None) -> QrSession | None:
        if not session_id:
            return None
        try:
            raw = await redis_client.get(self._SESSION_KEY.format(sid=session_id))
        except Exception as e:
            self._fall_back(e)
            return self._memory_get(session_id)
        if not raw:
            return None
        data = json.loads(raw)
        return QrSession(session_id=session_id, tablet_id=data["t"], claimed=bool(data.get("c")))

    async def claim(self, session_id: str) -> QrSession | None:
        """The phone has the page open. Push the expiry out; do not spend the code."""
        session = await self.get(session_id)
        if not session:
            return None
        session.claimed = True
        try:
            await redis_client.set(
                self._SESSION_KEY.format(sid=session_id),
                json.dumps({"t": session.tablet_id, "c": True}),
                ex=QR_CLAIM_TTL,
            )
        except Exception as e:
            self._fall_back(e)
            self._memory[session_id] = (session, time.monotonic() + QR_CLAIM_TTL)
        return session

    async def consume(self, session_id: str) -> QrSession | None:
        """Spend the code. The same QR must never unlock a tablet twice."""
        try:
            raw = await redis_client.getdel(self._SESSION_KEY.format(sid=session_id))
        except Exception as e:
            self._fall_back(e)
            session = self._memory_get(session_id)
            self._memory.pop(session_id, None)
            return session
        if not raw:
            return None
        data = json.loads(raw)
        session = QrSession(session_id=session_id, tablet_id=data["t"], claimed=bool(data.get("c")))
        try:
            await redis_client.zrem(self._TABLET_KEY.format(tid=session.tablet_id), session_id)
        except Exception as e:
            # The code is already spent; a leftover index entry expires by TTL.
            self._fall_back(e)
        return session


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

        # Where the QR codes themselves live (Redis, see QrSessionStore).
        self.sessions = QrSessionStore()

        # Which socket is a given wall tablet reachable on RIGHT NOW. The whole
        # point of the indirection: a tablet is a durable thing, a socket is not.
        self.tablet_to_ws: dict[str, WebSocket] = {}
        self.ws_to_tablet: dict[WebSocket, str] = {}

        # print_token -> PrintGrant
        self.print_grants: dict[str, PrintGrant] = {}

    # --- Connections ---

    async def connect(self, websocket: WebSocket, tablet_id: str | None = None):
        """
        `tablet_id` comes from the kiosk cookie (`core.security.kiosk_device_id`)
        and never from the client: it is the address `send_auth_success` writes
        to, so a device that could name its own id could take delivery of a
        neighbouring tablet's unlock. Sockets without one — a manager's dashboard,
        a plant that has not set the kiosk password — get a per-connection id and
        behave exactly as they did before.
        """
        await websocket.accept()
        self.active_connections.add(websocket)

        resolved = tablet_id or f"anon-{secrets.token_hex(6)}"
        self.ws_to_tablet[websocket] = resolved
        self.tablet_to_ws[resolved] = websocket

        logger.info("[WS] Планшет підключено. Всього: %s", len(self.active_connections))

    def disconnect(self, websocket: WebSocket):
        self.active_connections.discard(websocket)
        self.dashboard_subscribers.discard(websocket)

        tablet_id = self.ws_to_tablet.pop(websocket, None)
        # Only if this socket is still the current one. A tablet that reconnected
        # before the old handler's `finally` ran would otherwise erase its own
        # fresh registration and become unreachable.
        if tablet_id and self.tablet_to_ws.get(tablet_id) is websocket:
            self.tablet_to_ws.pop(tablet_id, None)

        # QR sessions deliberately survive: see QrSession.
        logger.info("[WS] Планшет відключено. Всього: %s", len(self.active_connections))

    # --- QR sessions ---

    async def assign_session(self, session_id: str, websocket: WebSocket) -> QrSession:
        tablet_id = self.ws_to_tablet.get(websocket) or f"anon-{secrets.token_hex(6)}"
        return await self.sessions.assign(session_id, tablet_id)

    async def get_valid_session(self, session_id: str | None) -> QrSession | None:
        """A valid session is one that exists and has not expired. That is all.

        It deliberately no longer asks whether the tablet is connected: it is the
        tablet's job to be there when the unlock arrives, and it reconnects in
        three seconds. Asking here meant a code died the moment the Wi-Fi blinked.
        """
        return await self.sessions.get(session_id)

    async def claim_session(self, session_id: str) -> bool:
        """The phone has the page open — push the expiry out, do not spend the code."""
        return await self.sessions.claim(session_id) is not None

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

    async def send_auth_success(
        self,
        session_id: str,
        worker_id: str,
        worker_full_name: str,
        today_prints: dict | None = None,
    ) -> bool:
        """
        Unlocks the tablet and burns the QR session.

        Returns False if the session is already gone (expired or used) or the
        tablet is not reachable right now -- the caller decides whether that is
        an error. The socket is looked up at THIS moment through the tablet id,
        not remembered from when the code was drawn, so a tablet that dropped and
        came back still receives its unlock.
        """
        session = await self.consume_session(session_id)
        if not session:
            logger.warning("[WS] Сесію %s не знайдено або вона вже використана.", session_id)
            return False

        websocket = self.tablet_to_ws.get(session.tablet_id)
        if websocket is None:
            logger.warning("[WS] Планшет %s зараз не на зв'язку.", session.tablet_id)
            return False

        # The print grant is issued together with the unlock: the QR session itself is
        # burnt at that moment, so binding the print to it would not be possible.
        print_token = self.issue_print_grant(worker_id)

        try:
            await websocket.send_json(
                {
                    "type": "auth_success",
                    "worker_id": worker_id,
                    "worker_full_name": worker_full_name,
                    "today_prints": today_prints or {},
                    "print_token": print_token,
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

    async def broadcast(self, message: dict):
        for connection in list(self.active_connections):
            try:
                await connection.send_json(message)
            except Exception as e:
                logger.error("[WS] Помилка broadcast, відключаю сокет: %s", e)
                self.disconnect(connection)


manager = ConnectionManager()
