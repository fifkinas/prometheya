import asyncio
import os
import traceback
import time
from database.config import SessionLocal
from database.models import PrintLog
from core.logger import logger

print_queue = asyncio.Queue()

# Берем пути к принтерам из переменных окружения.
# PRINTER_DEVICE - для людей (по умолчанию MOCK)
# PRINTER_BATTERIES - для батарей (по умолчанию MOCK)
PRINTER_DEVICE = os.getenv("PRINTER_DEVICE", "MOCK")
PRINTER_BATTERIES = os.getenv("PRINTER_BATTERIES", "MOCK")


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
        f"^S5\r\n"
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


def generate_battery_ezpl_command(battery_type: str, date_str: str, amount: int) -> bytes:
    """
    Автоматическое центрирование и масштабирование длинного текста батарей.
    Ширина этикетки 65мм = 520 точек.
    Высота этикетки 20мм = 160 точек.
    """
    # 1. Жесткий маппинг текста этикетки по твоему ТЗ
    if battery_type.lower() == "6s3p":
        full_text = "PRO-6S3P-21700-EVE50E-01"
    elif battery_type.lower() == "3s9p":
        full_text = "PRO-3S9P-21700-EVE50E-01"
    else:
        # На случай, если в будущем добавится новый тип
        full_text = f"PRO-{battery_type.upper()}-21700-EVE50E-01"

    label_width = 520  # Полная ширина рулона в точках

    # 2. МАТЕМАТИЧЕСКОЕ ЦЕНТРИРОВАНИЕ
    # Для шрифта AF средняя ширина одного символа составляет примерно 18 точек.
    char_width_af = 18

    # Считаем ширину основного текста и находим точку старта X
    text_width = len(full_text) * char_width_af
    x_text = max(10, (label_width - text_width) // 2)

    # Считаем ширину даты (например "05.2026") и находим ее точку старта X
    date_width = len(date_str) * char_width_af
    x_date = max(10, (label_width - date_width) // 2)

    # 3. СБОРКА КОМАНДЫ EZPL
    command = (
        f"^Q20,3\r\n"  # Высота 20мм, зазор 3мм
        f"^W65\r\n"  # Ширина 65мм
        f"^H12\r\n"
        f"^S3\r\n"  # Стабильная скорость 3 — идеальный баланс между скоростью и точностью!
        f"^AD\r\n"
        f"^L\r\n"
        f"AF,{x_text},30,1,1,0,0,{full_text}\r\n"  # Основной код серии строго по центру
        f"AF,{x_date},95,1,1,0,0,{date_str}\r\n"  # Дата сборки строго по центру чуть ниже
        f"E\r\n"
        f"^P{amount}\r\n"  # Аппаратный тираж пачки
    )
    return command.encode('cp1251')


def send_to_hardware(device_path: str, data: bytes):
    """Отвечает за отправку байтов на оборудование с защитой от переполнения буфера"""
    if device_path == "MOCK":
        # Мы на Windows (в режиме разработки). Просто имитируем задержку железа.
        logger.info(f"[ПРИНТЕР-ЭМУЛЯТОР] Отправлено {len(data)} байт. Имитация печати...")
        time.sleep(1.5)
        return

    # Мы на Linux сервере. Пишем напрямую в USB-порт.
    if not os.path.exists(device_path):
        raise FileNotFoundError(f"USB-принтер не найден по пути: {device_path}")

    # Чанкинг (разбивка на куски): Отправляем по 512 байт, чтобы не повесить буфер принтера на больших партиях
    with open(device_path, "wb") as f:
        chunk_size = 512
        for i in range(0, len(data), chunk_size):
            f.write(data[i:i + chunk_size])
            f.flush()
            time.sleep(0.01)  # Микропауза для стабилизации железного буфера Godex


async def print_worker():
    mode = "ЭМУЛЯТОР" if PRINTER_DEVICE == "MOCK" else "РЕАЛЬНЫЕ УСТРОЙСТВА"
    logger.info(f"[СИСТЕМА] Воркер печати запущен. Режим: {mode}")

    while True:
        job = await print_queue.get()

        # Определяем тип задачи: для людей или для батарей
        job_type = job.get("job_type", "workers")
        websocket = job.get("websocket")
        log_id = job.get("log_id")

        db = SessionLocal()
        log_entry = db.query(PrintLog).filter(PrintLog.id == log_id).first() if log_id else None

        try:
            # Сообщаем планшету, что процесс пошел
            if websocket:
                try:
                    await websocket.send_json({
                        "type": "print_processing",
                        "message": "Відправка на принтер..."
                    })
                except Exception:
                    pass

            # ==========================================
            # РАЗДЕЛЕНИЕ ЛОГИКИ: БАТАРЕИ ИЛИ ЛЮДИ
            # ==========================================
            if job_type == "batteries":
                b_type = job.get("battery_type")
                b_date = job.get("date_str")
                b_amount = job.get("amount")

                logger.info(f"[ПЕЧАТЬ БАТАРЕЙ] Задание: {b_type}, Дата: {b_date}, {b_amount} шт.")

                # Генерируем и отправляем на ПРИНТЕР ДЛЯ БАТАРЕЙ
                ezpl_bytes = generate_battery_ezpl_command(b_type, b_date, b_amount)
                await asyncio.to_thread(send_to_hardware, PRINTER_BATTERIES, ezpl_bytes)

                if websocket:
                    try:
                        await websocket.send_json(
                            {"type": "print_success", "message": f"Готово: Батареї {b_type} ({b_amount} шт.)"})
                    except:
                        pass

            else:
                worker_name = job.get("worker_name")
                unique_code = job.get("unique_code")
                role = job.get("role")
                amount = job.get("amount")
                start_from = job.get("start_from", 1)

                logger.info(f"[ПЕЧАТЬ ЛЮДЕЙ] Задание для: {worker_name} ({role}), {amount} шт.")

                # Генерируем и отправляем на ПРИНТЕР ДЛЯ ЛЮДЕЙ
                ezpl_bytes, final_text = generate_ezpl_command(unique_code, role, amount, start_from)
                await asyncio.to_thread(send_to_hardware, PRINTER_DEVICE, ezpl_bytes)

                # Успех
                if log_entry:
                    log_entry.status = "Успешно"
                    db.commit()

                if websocket:
                    try:
                        await websocket.send_json({
                            "type": "print_success",
                            "message": f"Готово: {final_text} ({amount} шт.)"
                        })
                    except Exception:
                        pass

        # ==========================================
        # ТВОЯ ДЕТАЛЬНАЯ ОБРАБОТКА ОШИБОК
        # ==========================================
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
            print_queue.task_done()