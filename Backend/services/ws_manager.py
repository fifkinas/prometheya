import os
import secrets
import time

from starlette.websockets import WebSocket

from core.logger import logger

# Скільки живе щойно показаний QR-код, поки його ніхто не відсканував.
# Планшет оновлює код частіше за цей строк (див. useTabletCore), тому на
# екрані завжди висить дійсний QR.
QR_SESSION_TTL = int(os.getenv("QR_SESSION_TTL", 120))

# Скільки часу дається на заповнення форми ПІСЛЯ сканування. Реєстрація
# вимагає ввести ПІБ, телефон і пошту — у 120 секунд це не вкладається,
# тому перший дотик з телефона продовжує строк життя сесії.
QR_CLAIM_TTL = int(os.getenv("QR_CLAIM_TTL", 600))

# Обмеження на кількість одночасних QR-сесій одного планшета. Раніше кожен
# `get_qr` створював новий запис і не прибирав попередній — відкритий /ws
# дозволяв вичерпати пам'ять сервера простим циклом запитів.
MAX_SESSIONS_PER_SOCKET = 5

# How long the tablet may keep printing after a successful QR scan, and how
# many jobs that one scan is worth. Without this the /ws print action took any
# табельний номер from anyone on the shop network: a single frame could send
# 1000 labels through the physical printer under someone else's name.
#
# The grant is a token rather than the socket itself on purpose — the tablet
# reconnects on every network hiccup, and binding to the socket would have
# thrown the worker back to the QR screen mid-print.
PRINT_GRANT_TTL = int(os.getenv("PRINT_GRANT_TTL", 900))
PRINT_GRANT_MAX_USES = int(os.getenv("PRINT_GRANT_MAX_USES", 5))


class QrSession:
    """Одноразовий QR-код планшета."""

    __slots__ = ("session_id", "websocket", "expires_at", "claimed")

    def __init__(self, session_id: str, websocket: WebSocket):
        self.session_id = session_id
        self.websocket = websocket
        self.expires_at = time.monotonic() + QR_SESSION_TTL
        self.claimed = False

    @property
    def is_expired(self) -> bool:
        return time.monotonic() > self.expires_at


class PrintGrant:
    """Дозвіл на друк, виданий після вдалого сканування QR."""

    __slots__ = ("worker_code", "expires_at", "uses_left")

    def __init__(self, worker_code: str):
        self.worker_code = worker_code
        self.expires_at = time.monotonic() + PRINT_GRANT_TTL
        self.uses_left = PRINT_GRANT_MAX_USES

    @property
    def is_expired(self) -> bool:
        return time.monotonic() > self.expires_at


class ConnectionManager:
    def __init__(self):
        # Активні сокети планшетів (для broadcast).
        self.active_connections: set[WebSocket] = set()

        # Екрани керівництва, що підписалися на оновлення дашборда.
        # Підмножина active_connections: підписка — це стан уже відкритого
        # сокета, а не окреме з'єднання.
        self.dashboard_subscribers: set[WebSocket] = set()

        # session_id -> QrSession
        self.sessions: dict[str, QrSession] = {}

        # Зворотне відображення. Саме МНОЖИНА, а не один session_id:
        # планшет перевипускає QR постійно, а старий disconnect чистив лише
        # останній — усі попередні сесії лишалися в пам'яті назавжди разом
        # із посиланням на вже мертвий сокет.
        self.ws_to_sessions: dict[WebSocket, set[str]] = {}

        # print_token -> PrintGrant
        self.print_grants: dict[str, PrintGrant] = {}

    # --- З'єднання ---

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

    # --- QR-сесії ---

    def _prune_expired(self):
        expired = [sid for sid, s in self.sessions.items() if s.is_expired]
        for sid in expired:
            session = self.sessions.pop(sid, None)
            if session:
                self.ws_to_sessions.get(session.websocket, set()).discard(sid)

    def assign_session(self, session_id: str, websocket: WebSocket) -> QrSession:
        self._prune_expired()

        owned = self.ws_to_sessions.setdefault(websocket, set())

        # Найстаріші сесії цього ж планшета прибираємо примусово: попередній
        # QR на екрані вже не показується, тримати його дійсним немає сенсу.
        while len(owned) >= MAX_SESSIONS_PER_SOCKET:
            oldest = min(owned, key=lambda sid: self.sessions[sid].expires_at
                         if sid in self.sessions else 0)
            owned.discard(oldest)
            self.sessions.pop(oldest, None)

        session = QrSession(session_id, websocket)
        self.sessions[session_id] = session
        owned.add(session_id)
        return session

    def get_valid_session(self, session_id: str | None) -> QrSession | None:
        """Дійсна сесія — існує, не протермінована і її планшет ще на зв'язку."""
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
        Перший дотик з телефона: код відсканували, форма відкрилася.

        Продовжує строк життя, щоб працівник встиг заповнити реєстрацію,
        але сам факт входу ще не зараховує — сесія лишається невикористаною.
        """
        session = self.get_valid_session(session_id)
        if not session:
            return False

        if not session.claimed:
            session.claimed = True
            session.expires_at = time.monotonic() + QR_CLAIM_TTL
        return True

    def consume_session(self, session_id: str) -> QrSession | None:
        """Забирає сесію назавжди — повторно тим самим QR увійти не можна."""
        session = self.get_valid_session(session_id)
        if not session:
            return None

        self.sessions.pop(session_id, None)
        self.ws_to_sessions.get(session.websocket, set()).discard(session_id)
        return session

    # --- Дозволи на друк ---

    def _prune_grants(self):
        for token in [t for t, g in self.print_grants.items() if g.is_expired]:
            self.print_grants.pop(token, None)

    def issue_print_grant(self, worker_code: str) -> str:
        """Видає планшету право друкувати саме за цим табельним номером."""
        self._prune_grants()
        token = secrets.token_urlsafe(24)
        self.print_grants[token] = PrintGrant(worker_code)
        return token

    def use_print_grant(self, token: str | None, worker_code: str | None) -> bool:
        """
        Списує одне використання дозволу.

        Повертає False, якщо токена немає, він протермінований, вичерпаний
        або виданий на іншого працівника — саме це і не давало раніше
        друкувати етикетки від чужого імені.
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

    # --- Повідомлення ---

    async def send_auth_success(
        self,
        session_id: str,
        worker_id: str,
        worker_full_name: str,
        today_prints: dict | None = None,
    ) -> bool:
        """
        Розблоковує планшет і гасить QR-сесію.

        Повертає False, якщо сесії вже немає (протермінована, використана
        або планшет відвалився) — викликач вирішує, чи це помилка.
        """
        session = self.consume_session(session_id)
        if not session:
            logger.warning("[WS] Сесію %s не знайдено або вона вже використана.", session_id)
            return False

        # Право друку видаємо разом із розблокуванням: сама QR-сесія тут же
        # гасне, тому прив'язати друк до неї не вийшло б.
        print_token = self.issue_print_grant(worker_id)

        try:
            await session.websocket.send_json({
                "type": "auth_success",
                "worker_id": worker_id,
                "worker_full_name": worker_full_name,
                "today_prints": today_prints or {},
                "print_token": print_token,
            })
            return True
        except Exception as e:
            logger.error("[WS] Помилка відправки auth_success: %s. Відключаю сокет.", e)
            self.disconnect(session.websocket)
            return False

    # --- Оновлення дашборда керівництва ---

    def subscribe_dashboard(self, websocket: WebSocket) -> None:
        self.dashboard_subscribers.add(websocket)
        logger.info("[WS] Дашборд підписано. Всього підписників: %s", len(self.dashboard_subscribers))

    async def notify_dashboard(self, reason: str) -> None:
        """
        Каже відкритим панелям керівництва, що дані змінилися.

        Свідомо надсилаємо ТІЛЬКИ сигнал, а не самі дані. Дашборд збирається
        з семи різних запитів із різними правами доступу; штовхати їх у сокет
        означало б дублювати всю авторизацію в каналі повідомлень. Замість
        цього клієнт перезапитує те, на що має право — і робить це лише тоді,
        коли справді щось сталося.

        Раніше панель опитувала сервер по колу: сім паралельних запитів кожні
        15 секунд на кожному відкритому екрані, цілу зміну, здебільшого щоб
        отримати ті самі дані.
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
