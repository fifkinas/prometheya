# api/routers/websocket.py
import asyncio
import json
import secrets

from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from pydantic import ValidationError
from sqlalchemy.future import select

from core.crud import create_print_log
from core.log_context import log_context
from core.schemas import PrintRequest
from core.security import ROLE_PERMISSIONS, Permission, verify_token_safe
from database.config import AsyncSessionLocal
from database.models import Worker
from services.ws_manager import manager

router = APIRouter()


async def _may_watch_dashboard(websocket: WebSocket) -> bool:
    """
    Whether this socket's owner is allowed to see dashboard updates.

    The signal itself carries no data, but even the fact that "the timesheet just
    changed" is not for outside eyes, so we check the same cookie and the same
    permission as the HTTP routes the client re-fetches afterwards.

    Depends() does not work here: a WebSocket has no standard FastAPI dependency
    chain for cookie authentication, so the check is done by hand.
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
    # One tablet connection = one tag (F-2). The QR session ids rotate every
    # 90 s on this socket, so the connection id, not a session id, is the
    # stable handle for one kiosk's story in the log. No reset: the tag dies
    # with this handler's task.
    log_context.set(f"ws:{secrets.token_hex(4)}")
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
                # This used to be uuid4()[:8] -- 8 hexadecimal characters.
                # The QR session id is now the only thing standing between a
                # stranger and an unlocked tablet, so it has to be
                # cryptographically random, not a truncated UUID.
                new_session_id = secrets.token_urlsafe(12)
                manager.assign_session(new_session_id, websocket)
                await websocket.send_json({"type": "new_qr", "session_id": new_session_id})
            elif action == "subscribe_dashboard":
                if not await _may_watch_dashboard(websocket):
                    await websocket.send_json(
                        {
                            "type": "subscribe_error",
                            "message": "Потрібен вхід керівника.",
                        }
                    )
                    continue
                manager.subscribe_dashboard(websocket)
                await websocket.send_json({"type": "subscribed", "topic": "dashboard"})
            elif action == "print":
                try:
                    print_req = PrintRequest(**payload)
                except ValidationError:
                    await websocket.send_json({"type": "print_error", "message": "Помилка даних."})
                    continue

                # Printing is allowed only to whoever just scanned the QR.
                # There was no check at all: anyone on the plant network could
                # open /ws and queue a thousand labels under someone else's name.
                if not manager.use_print_grant(print_req.print_token, print_req.worker_id):
                    await websocket.send_json(
                        {
                            "type": "print_error",
                            "message": "Сесію втрачено. Відскануйте QR-код ще раз.",
                        }
                    )
                    continue

                # 🔥 Fully asynchronous, no thread pool
                async with AsyncSessionLocal() as db:
                    worker, new_log = await create_print_log(
                        db, print_req.worker_id, print_req.role, print_req.amount
                    )

                if not worker:
                    await websocket.send_json(
                        {"type": "print_error", "message": "Номер не знайдено"}
                    )
                    continue

                from services.printer_service import print_queue

                await print_queue.put(
                    {
                        "worker_name": worker.full_name,
                        "unique_code": worker.unique_code,
                        "role": print_req.role,
                        "amount": print_req.amount,
                        "start_from": print_req.start_from,
                        "log_id": new_log.id,
                        "websocket": websocket,
                    }
                )

                await websocket.send_json(
                    {"type": "print_processing", "message": f"Друк для {worker.full_name}"}
                )

    except (TimeoutError, WebSocketDisconnect):
        pass
    finally:
        manager.disconnect(websocket)
        ping_task.cancel()
