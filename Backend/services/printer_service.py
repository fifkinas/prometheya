import asyncio
import os
import traceback
from database.config import SessionLocal
from database.models import PrintLog
from core.logger import logger

print_queue = asyncio.Queue()

# Берем путь к принтеру из переменных окружения.
# По умолчанию ставим "MOCK" (эмулятор), чтобы на Windows ничего не падало.
PRINTER_DEVICE = os.getenv("PRINTER_DEVICE", "MOCK")


def generate_ezpl_command(unique_code: str, role: str, amount: int, start_from: int = 1) -> tuple[bytes, str]:
    is_it_welder = (role == "welder")
    short_name = 'Св' if is_it_welder else 'П'
    final_text = f"{short_name}_{unique_code}"
    specific_x = 7 if is_it_welder else 26

    setup_commands = (
        f"^Q20,2\r\n"
        f"^W30\r\n"
        f"^H12\r\n"
        f"^P1\r\n"
        f"^S2\r\n"
        f"^AD\r\n"
    )

    labels_commands = ""
    for i in range(start_from, amount + start_from):
        counter_text = str(i)

        counter_x = 230 - (len(counter_text) * 20)

        labels_commands += (
            f"^L\r\n"
            f"AG,{specific_x},33,1,1,0,0,{final_text}\r\n"
            f"AD,{counter_x},111,1,1,0,0,{counter_text}\r\n"
            f"E\r\n"
        )

    ezpl_command = setup_commands + labels_commands

    return ezpl_command.encode('cp1251'), final_text


def send_to_printer(ezpl_bytes: bytes):
    """Отвечает исключительно за отправку байтов на оборудование (или эмулятор)"""
    if PRINTER_DEVICE == "MOCK":
        # Мы на Windows (в режиме разработки). Просто имитируем задержку железа.
        logger.info(f"[ПРИНТЕР-ЭМУЛЯТОР] Отправлено {len(ezpl_bytes)} байт. Имитация печати...")
        # Задержка для эмуляции времени работы реального принтера
        import time
        time.sleep(2)
        return

    # Мы на Linux сервере. Пишем напрямую в USB-порт.
    if not os.path.exists(PRINTER_DEVICE):
        raise FileNotFoundError(f"USB-принтер не найден по пути: {PRINTER_DEVICE}")

    with open(PRINTER_DEVICE, "wb") as printer_file:
        printer_file.write(ezpl_bytes)
        printer_file.flush()


async def print_worker():
    mode = "ЭМУЛЯТОР" if PRINTER_DEVICE == "MOCK" else f"РЕАЛЬНОЕ УСТРОЙСТВО ({PRINTER_DEVICE})"
    logger.info(f"[СИСТЕМА] Воркер печати запущен. Режим: {mode}")

    while True:
        job = await print_queue.get()

        worker_name = job.get("worker_name")
        unique_code = job.get("unique_code")
        role = job.get("role")
        amount = job.get("amount")
        start_from = job.get("start_from", 1)
        log_id = job.get("log_id")
        websocket = job.get("websocket")

        db = SessionLocal()
        log_entry = db.query(PrintLog).filter(PrintLog.id == log_id).first()

        try:
            logger.info(f"[ПЕЧАТЬ] Задание для: {worker_name} ({role}), {amount} шт.")

            # Сообщаем планшету, что пошла жара (если печатают с планшета)
            if websocket:
                try:
                    await websocket.send_json({
                        "type": "print_processing",
                        "message": "Відправка на принтер..."
                    })
                except Exception:
                    pass

            # 1. Генерируем команду
            ezpl_bytes, final_text = generate_ezpl_command(unique_code, role, amount, start_from)

            # 2. Отправляем на железо (выполняем блокирующую I/O операцию в отдельном потоке)
            await asyncio.to_thread(send_to_printer, ezpl_bytes)

            # 3. Успех
            if log_entry:
                log_entry.status = "Успешно"
                db.commit()

            # Сообщаем об успехе ТОЛЬКО ЕСЛИ ЕСТЬ СОКЕТ
            if websocket:
                try:
                    await websocket.send_json({
                        "type": "print_success",
                        "message": f"Готово: {final_text} ({amount} шт.)"
                    })
                except Exception:
                    pass

        except FileNotFoundError as e:
            logger.error(f"[ОШИБКА] Принтер отключен или выключен: {e}")
            if log_entry:
                log_entry.status = "Ошибка оборудования (Отключен)"
                db.commit()
            if websocket:
                try:
                    await websocket.send_json({
                        "type": "print_error",
                        "message": "Принтер не подключен к серверу по USB!"
                    })
                except Exception:
                    pass

        except OSError as e:
            logger.error(f"[ОШИБКА] Сбой связи с USB. Кабель отошел во время печати? {e}")
            if log_entry:
                log_entry.status = "Ошибка связи (Кабель)"
                db.commit()
            if websocket:
                try:
                    await websocket.send_json({
                        "type": "print_error",
                        "message": "Ошибка USB-кабеля. Проверьте соединение с принтером!"
                    })
                except Exception:
                    pass

        except Exception as e:
            logger.error(f"[ОШИБКА] Неизвестный сбой: {e}")
            traceback.print_exc()
            if log_entry:
                log_entry.status = "Критическая ошибка печати"
                db.commit()
            if websocket:
                try:
                    await websocket.send_json({
                        "type": "print_error",
                        "message": "Системная ошибка принтера."
                    })
                except Exception:
                    pass

        finally:
            db.close()
            # ГЛАВНОЕ: всегда говорим очереди, что мы закончили с задачей!
            print_queue.task_done()