# api/routers/websocket.py
import json
import secrets
import asyncio
from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from database.config import AsyncSessionLocal
from core.crud import create_print_log
from services.ws_manager import manager
from core.schemas import PrintRequest
from pydantic import ValidationError

router = APIRouter()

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
            elif action == "print":
                try:
                    print_req = PrintRequest(**payload)
                except ValidationError as e:
                    await websocket.send_json({"type": "print_error", "message": "Помилка даних."})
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