import os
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


class ConnectionManager:
    def __init__(self):
        # Активні сокети планшетів (для broadcast).
        self.active_connections: set[WebSocket] = set()

        # session_id -> QrSession
        self.sessions: dict[str, QrSession] = {}

        # Зворотне відображення. Саме МНОЖИНА, а не один session_id:
        # планшет перевипускає QR постійно, а старий disconnect чистив лише
        # останній — усі попередні сесії лишалися в пам'яті назавжди разом
        # із посиланням на вже мертвий сокет.
        self.ws_to_sessions: dict[WebSocket, set[str]] = {}

    # --- З'єднання ---

    async def connect(self, websocket: WebSocket):
        await websocket.accept()
        self.active_connections.add(websocket)
        self.ws_to_sessions.setdefault(websocket, set())
        logger.info("[WS] Планшет підключено. Всього: %s", len(self.active_connections))

    def disconnect(self, websocket: WebSocket):
        self.active_connections.discard(websocket)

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

        try:
            await session.websocket.send_json({
                "type": "auth_success",
                "worker_id": worker_id,
                "worker_full_name": worker_full_name,
                "today_prints": today_prints or {},
            })
            return True
        except Exception as e:
            logger.error("[WS] Помилка відправки auth_success: %s. Відключаю сокет.", e)
            self.disconnect(session.websocket)
            return False

    async def broadcast(self, message: dict):
        for connection in list(self.active_connections):
            try:
                await connection.send_json(message)
            except Exception as e:
                logger.error("[WS] Помилка broadcast, відключаю сокет: %s", e)
                self.disconnect(connection)


manager = ConnectionManager()
