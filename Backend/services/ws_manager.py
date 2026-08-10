import os
import secrets
import time

from starlette.websockets import WebSocket

from core.logger import logger

# How long a freshly displayed QR code lives while nobody has scanned it.
# The tablet refreshes the code more often than this (see useTabletCore), so the
# screen always shows a valid QR.
QR_SESSION_TTL = int(os.getenv("QR_SESSION_TTL", 120))

# How long there is to fill in the form AFTER scanning. Registration asks for a
# full name, a phone number and an email -- that does not fit in 120 seconds, so
# the first touch from the phone extends the session's lifetime.
QR_CLAIM_TTL = int(os.getenv("QR_CLAIM_TTL", 600))

# A cap on how many QR sessions one tablet may hold at once. Every `get_qr` used
# to create a new record without clearing the previous one -- an open /ws let
# anyone exhaust the server's memory with a simple loop of requests.
MAX_SESSIONS_PER_SOCKET = 5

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


class QrSession:
    """The tablet's single-use QR code."""

    __slots__ = ("claimed", "expires_at", "session_id", "websocket")

    def __init__(self, session_id: str, websocket: WebSocket):
        self.session_id = session_id
        self.websocket = websocket
        self.expires_at = time.monotonic() + QR_SESSION_TTL
        self.claimed = False

    @property
    def is_expired(self) -> bool:
        return time.monotonic() > self.expires_at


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

        # session_id -> QrSession
        self.sessions: dict[str, QrSession] = {}

        # The reverse mapping. Deliberately a SET rather than one session_id:
        # the tablet reissues its QR constantly, and the old disconnect cleared only
        # the last one -- every earlier session stayed in memory forever, holding a
        # reference to an already-dead socket.
        self.ws_to_sessions: dict[WebSocket, set[str]] = {}

        # print_token -> PrintGrant
        self.print_grants: dict[str, PrintGrant] = {}

    # --- Connections ---

    async def connect(self, websocket: WebSocket):
        await websocket.accept()
        self.active_connections.add(websocket)
        self.ws_to_sessions.setdefault(websocket, set())
        logger.info("[WS] Планшет підключено. Всього: %s", len(self.active_connections))

    def disconnect(self, websocket: WebSocket):
        self.active_connections.discard(websocket)
        self.dashboard_subscribers.discard(websocket)

        for session_id in self.ws_to_sessions.pop(websocket, set()):
            self.sessions.pop(session_id, None)

        logger.info("[WS] Планшет відключено. Всього: %s", len(self.active_connections))

    # --- QR sessions ---

    def _prune_expired(self):
        expired = [sid for sid, s in self.sessions.items() if s.is_expired]
        for sid in expired:
            session = self.sessions.pop(sid, None)
            if session:
                self.ws_to_sessions.get(session.websocket, set()).discard(sid)

    def assign_session(self, session_id: str, websocket: WebSocket) -> QrSession:
        self._prune_expired()

        owned = self.ws_to_sessions.setdefault(websocket, set())

        # The oldest sessions belonging to the same tablet are evicted deliberately: the
        # previous QR is no longer on screen, so keeping it valid serves nothing.
        while len(owned) >= MAX_SESSIONS_PER_SOCKET:
            oldest = min(
                owned, key=lambda sid: self.sessions[sid].expires_at if sid in self.sessions else 0
            )
            owned.discard(oldest)
            self.sessions.pop(oldest, None)

        session = QrSession(session_id, websocket)
        self.sessions[session_id] = session
        owned.add(session_id)
        return session

    def get_valid_session(self, session_id: str | None) -> QrSession | None:
        """A valid session exists, has not expired, and its tablet is still connected."""
        if not session_id:
            return None

        session = self.sessions.get(session_id)
        if not session:
            return None

        if session.is_expired or session.websocket not in self.active_connections:
            self.sessions.pop(session_id, None)
            self.ws_to_sessions.get(session.websocket, set()).discard(session_id)
            return None

        return session

    def claim_session(self, session_id: str) -> bool:
        """
        First touch from the phone: the code was scanned and the form opened.

        Extends the lifetime so the worker has time to fill in the registration form,
        but does not yet count as a login -- the session stays unused.
        """
        session = self.get_valid_session(session_id)
        if not session:
            return False

        if not session.claimed:
            session.claimed = True
            session.expires_at = time.monotonic() + QR_CLAIM_TTL
        return True

    def consume_session(self, session_id: str) -> QrSession | None:
        """Takes the session away for good -- the same QR cannot be used to log in twice."""
        session = self.get_valid_session(session_id)
        if not session:
            return None

        self.sessions.pop(session_id, None)
        self.ws_to_sessions.get(session.websocket, set()).discard(session_id)
        return session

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

        Returns False if the session is already gone (expired, used, or the tablet
        dropped) -- the caller decides whether that is an error.
        """
        session = self.consume_session(session_id)
        if not session:
            logger.warning("[WS] Сесію %s не знайдено або вона вже використана.", session_id)
            return False

        # The print grant is issued together with the unlock: the QR session itself is
        # burnt at that moment, so binding the print to it would not be possible.
        print_token = self.issue_print_grant(worker_id)

        try:
            await session.websocket.send_json(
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
            self.disconnect(session.websocket)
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
