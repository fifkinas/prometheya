from starlette.websockets import WebSocket

class ConnectionManager:
    def __init__(self):
        # Список для массовых рассылок (broadcast)
        self.active_connections: list[WebSocket] = []

        # Прямой словарь: Найти сокет по QR-коду (O(1))
        self.sessions: dict[str, WebSocket] = {}

        # Обратный словарь: Найти QR-код по сокету (O(1))
        self.ws_to_session: dict[WebSocket, str] = {}

    async def connect(self, websocket: WebSocket):
        await websocket.accept()
        self.active_connections.append(websocket)
        print(f"[СЕТЬ] Планшет подключен. Всего: {len(self.active_connections)}")

    def disconnect(self, websocket: WebSocket):
        # Безопасно убираем из общего списка
        if websocket in self.active_connections:
            self.active_connections.remove(websocket)
            print(f"[СЕТЬ] Планшет отключен. Всего: {len(self.active_connections)}")

        # Мгновенно находим сессию (без циклов!) и удаляем из обоих словарей
        session_id = self.ws_to_session.get(websocket)
        if session_id:
            self.sessions.pop(session_id, None)
            self.ws_to_session.pop(websocket, None)
            print(f"[СЕТЬ] Сессия {session_id} удалена из памяти.")

    def assign_session(self, session_id: str, websocket: WebSocket):
        self.sessions[session_id] = websocket
        self.ws_to_session[websocket] = session_id
        print(f"[СЕТЬ] QR-сессия {session_id} привязана к планшету.")

    # 🔥 Додаємо аргумент today_prints
    async def send_auth_success(self, session_id: str, worker_id: str, worker_full_name: str, today_prints: dict = None):
        if today_prints is None:
            today_prints = {}

        websocket = self.sessions.get(session_id)

        if websocket:
            try:
                await websocket.send_json({
                    "type": "auth_success",
                    "worker_id": worker_id,
                    "worker_full_name": worker_full_name,
                    "today_prints": today_prints # 🔥 Передаємо на фронтенд
                })
                print(f"[СЕТЬ] Успех авторизации отправлен рабочему {worker_id}")
            except Exception as e:
                print(f"[СЕТЬ] Ошибка отправки: {e}. Принудительное отключение.")
                self.disconnect(websocket)
        else:
            print(f"[СЕТЬ] Ошибка: Планшет с сессией {session_id} не найден")


    async def broadcast(self, message: dict):
        for connections in list(self.active_connections):
            try:
                await connections.send_json(message)
            except Exception as e:
                self.disconnect(connections)
                print(f"[СЕТЬ] Ошибка: Планшет с сессией {e} не найден")

manager = ConnectionManager()