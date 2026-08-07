# api/routers/websocket.py
import json
import secrets
import asyncio
from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from sqlalchemy.future import select

from database.config import AsyncSessionLocal
from database.models import Worker
from core.crud import create_print_log
from core.security import Permission, ROLE_PERMISSIONS, verify_token_safe
from services.ws_manager import manager
from core.schemas import PrintRequest
from pydantic import ValidationError

router = APIRouter()


async def _may_watch_dashboard(websocket: WebSocket) -> bool:
    """
    Чи має власник цього сокета право бачити оновлення дашборда.

    Сам сигнал не містить даних, але й факт «щойно змінили табель» не для
    сторонніх очей, тому перевіряємо ту саму cookie й те саме право, що й
    HTTP-маршрути, які клієнт потім перезапитує.

    Depends() тут не працює: у WebSocket немає стандартного ланцюжка залежностей
    FastAPI для cookie-автентифікації, тому перевірка виконується вручну.
    """
    worker_code = verify_token_safe(websocket.cookies.get("worker_code"))
    if not worker_code:
        return False

    async with AsyncSessionLocal() as db:
        res = await db.execute(select(Worker).where(Worker.unique_code == worker_code))
        worker = res.scalar_one_or_none()

    if not worker:
        return False

    return Permission.VIEW_ALL_LOGS in ROLE_PERMISSIONS.get(worker.system_role, [])

@router.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket):
    await manager.connect(websocket)

    async def keep_alive():
        try:
            while True:
                await asyncio.sleep(20)
                await websocket.send_json({"type": "ping"})
        except Exception:
            pass

    ping_task = asyncio.create_task(keep_alive())

    try:
        while True:
            data = await asyncio.wait_for(websocket.receive_text(), timeout=60.0)

            try:
                payload = json.loads(data)
            except json.JSONDecodeError:
                continue

            action = payload.get("action")

            if action == "pong":
                continue
            elif action == "get_qr":
                # Раніше тут стояло uuid4()[:8] — 8 шістнадцяткових символів.
                # Ідентифікатор QR-сесії тепер єдине, що стоїть між чужою
                # людиною і розблокованим планшетом, тому він має бути
                # криптографічно випадковим, а не обрізаним UUID.
                new_session_id = secrets.token_urlsafe(12)
                manager.assign_session(new_session_id, websocket)
                await websocket.send_json({"type": "new_qr", "session_id": new_session_id})
            elif action == "subscribe_dashboard":
                if not await _may_watch_dashboard(websocket):
                    await websocket.send_json({
                        "type": "subscribe_error",
                        "message": "Потрібен вхід керівника.",
                    })
                    continue
                manager.subscribe_dashboard(websocket)
                await websocket.send_json({"type": "subscribed", "topic": "dashboard"})
            elif action == "print":
                try:
                    print_req = PrintRequest(**payload)
                except ValidationError as e:
                    await websocket.send_json({"type": "print_error", "message": "Помилка даних."})
                    continue

                # Друк дозволений лише тому, хто щойно відсканував QR.
                # Раніше перевірки не було зовсім: будь-хто в цеховій мережі
                # відкривав /ws і ставив у чергу тисячу етикеток на чуже ім'я.
                if not manager.use_print_grant(print_req.print_token, print_req.worker_id):
                    await websocket.send_json({
                        "type": "print_error",
                        "message": "Сесію втрачено. Відскануйте QR-код ще раз.",
                    })
                    continue

                # 🔥 ПОВНІСТЮ АСИНХРОННИЙ БЛОК БЕЗ THREADPOOL
                async with AsyncSessionLocal() as db:
                    worker, new_log = await create_print_log(db, print_req.worker_id, print_req.role, print_req.amount)

                if not worker:
                    await websocket.send_json({"type": "print_error", "message": "Номер не знайдено"})
                    continue

                from services.printer_service import print_queue
                await print_queue.put({
                    "worker_name": worker.full_name,
                    "unique_code": worker.unique_code,
                    "role": print_req.role,
                    "amount": print_req.amount,
                    "start_from": print_req.start_from,
                    "log_id": new_log.id,
                    "websocket": websocket
                })

                await websocket.send_json({
                    "type": "print_processing",
                    "message": f"Друк для {worker.full_name}"
                })

    except (WebSocketDisconnect, asyncio.TimeoutError):
        pass
    finally:
        manager.disconnect(websocket)
        ping_task.cancel()