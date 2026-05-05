import asyncio
import os
from database.config import SessionLocal
from database.models import PrintLog
from core.logger import logger

print_queue = asyncio.Queue()

# Берем путь к принтеру из переменных окружения.
# По умолчанию ставим "MOCK" (эмулятор), чтобы на Windows ничего не падало.
PRINTER_DEVICE = os.getenv("PRINTER_DEVICE", "MOCK")


def generate_ezpl_command(unique_code: str, role: str, amount: int) -> tuple[bytes, str]:
    is_it_welder = (role == "welder")
    short_name = 'Св' if is_it_welder else 'П'
    final_text = f"{short_name}_{unique_code}"
    specific_x = 2 if is_it_welder else 10

    setup_commands = (
        f"~R30\r\n"
        f"^Q20,3\r\n"
        f"^W30\r\n"
        f"^H19\r\n"
        f"^P1\r\n"
    )

    labels_commands = ""
    for i in range(1, amount + 1):

        counter_text = str(i)

        # МАГИЯ GOLABEL: Вычисляем координату X для правого края
        # 230 - это правая граница (в точках) для этикетки 30мм.
        # 15 - это ширина одного символа шрифта G в точках.
        counter_x = 230 - (len(counter_text) * 15)

        labels_commands += (
            f"^L\r\n"

            # Основной текст (Св_010)
            # Формат команды: AG, X, Y, X-zoom, Y-zoom, gap, Поворот, Текст
            # Поворот = 2 (это 180 градусов!). X и Y возможно придется чуть-чуть 
            # подвигать под твои идеальные пропорции.
            f"AG,{specific_x},130,1,1,0,2,{final_text}\r\n"

            # Наш счетчик с динамическим выравниванием вправо!
            # Он тоже перевернут (2)
            f"AG,{counter_x},30,1,1,0,2,{counter_text}\r\n"

            f"E\r\n"
        )

    ezpl_command = setup_commands + labels_commands

    return ezpl_command.encode('cp1251'), final_text


def send_to_printer(ezpl_bytes: bytes):
    """Отвечает исключительно за отправку байтов на оборудование (или эмулятор)"""
    if PRINTER_DEVICE == "MOCK":
        # Мы на Windows (в режиме разработки). Просто имитируем задержку железа.
        logger.info(f"[ПРИНТЕР-ЭМУЛЯТОР] Отправлено {len(ezpl_bytes)} байт. Имитация печати...")
        return

    # Мы на Linux сервере. Пишем напрямую в USB-порт.
    if not os.path.exists(PRINTER_DEVICE):
        raise FileNotFoundError(f"USB-принтер не найден по пути: {PRINTER_DEVICE}")

    with open(PRINTER_DEVICE, "wb") as printer_file:
        printer_file.write(ezpl_bytes)
        # flush и os.fsync гарантируют, что данные ушли из буфера прямо в кабель
        printer_file.flush()
        os.fsync(printer_file.fileno())


async def print_worker():
    mode = "ЭМУЛЯТОР" if PRINTER_DEVICE == "MOCK" else f"РЕАЛЬНОЕ УСТРОЙСТВО ({PRINTER_DEVICE})"
    logger.info(f"[СИСТЕМА] Воркер печати запущен. Режим: {mode}")

    while True:
        job = await print_queue.get()

        worker_name = job.get("worker_name")
        unique_code = job.get("unique_code")
        role = job.get("role")
        amount = job.get("amount")
        log_id = job.get("log_id")
        websocket = job.get("websocket")

        db = SessionLocal()
        log_entry = db.query(PrintLog).filter(PrintLog.id == log_id).first()

        try:
            logger.info(f"[ПЕЧАТЬ] Задание для: {worker_name} ({role}), {amount} шт.")

            # 1. Генерируем команду
            ezpl_bytes, final_text = generate_ezpl_command(unique_code, role, amount)

            # 2. Отправляем на железо (выполняем блокирующую I/O операцию в отдельном потоке)
            await asyncio.to_thread(send_to_printer, ezpl_bytes)

            # 3. Успех
            if log_entry:
                log_entry.status = "Успешно"
                db.commit()

            await websocket.send_json({
                "type": "print_success",
                "message": f"Готово: {final_text} ({amount} шт.)"
            })

        except FileNotFoundError as e:
            logger.error(f"[ОШИБКА] Принтер отключен или выключен: {e}")
            if log_entry:
                log_entry.status = "Ошибка оборудования (Отключен)"
                db.commit()
            await websocket.send_json({
                "type": "print_error",
                "message": "Принтер не подключен к серверу по USB!"
            })

        except OSError as e:
            logger.error(f"[ОШИБКА] Сбой связи с USB. Кабель отошел во время печати? {e}")
            if log_entry:
                log_entry.status = "Ошибка связи (Кабель)"
                db.commit()
            await websocket.send_json({
                "type": "print_error",
                "message": "Ошибка USB-кабеля. Проверьте соединение с принтером!"
            })

        except Exception as e:
            logger.error(f"[ОШИБКА] Неизвестный сбой: {e}")
            if log_entry:
                log_entry.status = "Критическая ошибка печати"
                db.commit()
            await websocket.send_json({
                "type": "print_error",
                "message": "Системная ошибка принтера."
            })

        finally:
            db.close()
            print_queue.task_done()