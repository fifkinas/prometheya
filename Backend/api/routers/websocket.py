import json
import uuid
import asyncio
from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from fastapi.concurrency import run_in_threadpool

# Импортируем наши инструменты
from services.printer_service import print_queue
from database.config import SessionLocal
from core.crud import create_print_log

# ВАЖНО: manager должен быть общим для всего приложения.
# Обычно его создают в отдельном файле или в main и импортируют сюда.
from services.ws_manager import manager
from core.schemas import PrintRequest
from pydantic import ValidationError

router = APIRouter()


@router.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket):
    await manager.connect(websocket)

    # Фоновая задача для поддержания связи (Ping-Pong)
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
            # Ожидаем сообщение от клиента
            data = await asyncio.wait_for(websocket.receive_text(), timeout=60.0)

            try:
                payload = json.loads(data)
            except json.JSONDecodeError:
                continue

            action = payload.get("action")

            if action == "pong":
                continue

            elif action == "get_qr":
                new_session_id = str(uuid.uuid4())[:8]
                manager.assign_session(new_session_id, websocket)
                await websocket.send_json({"type": "new_qr", "session_id": new_session_id})


            elif action == "print":

                try:
                    print_req = PrintRequest(**payload)
                except ValidationError as e:
                    print(f"[ВАЛИДАЦИЯ] Отклонено: {e}")
                    await websocket.send_json({
                        "type": "print_error",
                        "message": "Ошибка данных: неверная роль или формат."
                    })
                    continue

                worker_code = print_req.worker_id
                role = print_req.role
                amount = print_req.amount
                start_from = print_req.start_from

                # Выполняем работу с БД в отдельном потоке

                def db_task():

                    db = SessionLocal()

                    try:

                        worker, new_log = create_print_log(db, worker_code, role, amount)

                        if not worker:
                            return None

                        # ВАЖНО: Достаем обычный текст ДО закрытия сессии (db.close)

                        return {

                            "full_name": worker.full_name,

                            "unique_code": worker.unique_code,

                            "log_id": new_log.id

                        }

                    finally:

                        db.close()

                # Получаем готовый простой словарь, а не сложный объект базы

                print_data = await run_in_threadpool(db_task)

                if not print_data:
                    await websocket.send_json({"type": "print_error", "message": "Номер не найден"})

                    continue

                # Добавляем задачу в очередь принтера

                await print_queue.put({

                    "worker_name": print_data["full_name"],

                    "unique_code": print_data["unique_code"],

                    "role": role,

                    "amount": amount,

                    "start_from": start_from,

                    "log_id": print_data["log_id"],

                    "websocket": websocket

                })

                await websocket.send_json({

                    "type": "print_processing",

                    "message": f"Печать для {print_data['full_name']}"

                })

    except (WebSocketDisconnect, asyncio.TimeoutError):
        pass
    finally:
        manager.disconnect(websocket)
        ping_task.cancel()