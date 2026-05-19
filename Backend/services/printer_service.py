import asyncio
import os
import traceback
import time
from database.config import SessionLocal
from database.models import PrintLog
from core.logger import logger

print_queue = asyncio.Queue()

# =====================================================================
# АВТО-ОПРЕДЕЛЕНИЕ ПОРТОВ: Заводские серийники (Linux Way)
# =====================================================================
SERIAL_PEOPLE = "250207F4"     # Пайщики / Сварщики
SERIAL_BATTERIES = "254607DA"  # Батареи

PRINTER_DEVICE = os.getenv("PRINTER_DEVICE", "MOCK")
PRINTER_BATTERIES = os.getenv("PRINTER_BATTERIES", "MOCK")


def get_printer_port_by_serial(target_serial: str, default_mock: str) -> str:
    """
    Автоматически сканирует USB-шину Linux и находит путь к принтеру (/dev/usb/lpX)
    по его уникальному заводскому серийному номеру.
    """
    if default_mock == "MOCK":
        return "MOCK"

    for i in range(10):
        sys_path = f"/sys/class/usbmisc/lp{i}/device/serial"
        lp_path = f"/dev/usb/lp{i}"

        if os.path.exists(sys_path) and os.path.exists(lp_path):
            try:
                with open(sys_path, "r") as f:
                    if f.read().strip() == target_serial:
                        return lp_path
            except Exception:
                continue
    return default_mock


def generate_ezpl_command(unique_code: str, role: str, amount: int, start_from: int = 1) -> tuple[bytes, str]:
    """
    ПЕЧАТЬ ЛЮДЕЙ: Идеальная работа на скорости S5 без сбоев.
    Циклы убраны. Отправляем 1 легкий шаблон, принтер сам крутит счетчик ^C0.
    """
    is_it_welder = (role == "welder")
    short_name = 'Св' if is_it_welder else 'П'
    final_text = f"{short_name}_{unique_code}"
    specific_x = 7 if is_it_welder else 26

    setup_commands = (
        f"~S,SENSOR,0\r\n"       # Принудительная калибровка (убивает слепой отсчет)
        f"^G1\r\n"               # Датчик на просвет
        f"^Q20,2,0\r\n"          # Жесткая геометрия рулона
        f"^W30\r\n"
        f"^H12\r\n"
        f"^P{amount}\r\n"        # Аппаратный тираж!
        f"^S5\r\n"               # Максимальная скорость
        f"^XSET,CODEPAGE,16\r\n" # Таблица 1251 (на всякий случай)
        f"^C0,3,1,+,\"{start_from:03d}\"\r\n"  # Настройка аппаратного счетчика
    )

    # Шаблон отправляется ровно ОДИН раз
    labels_commands = (
        f"^L\r\n"
        f"AG,{specific_x},33,1,1,0,0,{final_text}\r\n"
        f"AD,170,111,1,1,0,0,^C0\r\n"  # ^C0 сам подставит нужные цифры
        f"E\r\n"
    )

    ezpl_command = setup_commands + labels_commands
    return ezpl_command.encode('cp1251'), final_text


def generate_battery_ezpl_command(battery_type: str, date_str: str, amount: int) -> bytes:
    """
    ПЕЧАТЬ БАТАРЕЙ: Идеальная кириллица без перекодировок (побайтово).
    Циклы убраны, скорость S4, железная калибровка.
    """
    if battery_type.lower() == "6s3p":
        full_text = "PRO-6S3P-21700-EVE50E-01"
    elif battery_type.lower() == "3s9p":
        full_text = "PRO-3S9P-21700-EVE50E-01"
    else:
        full_text = f"PRO-{battery_type.upper()}-21700-EVE50E-01"

    setup_str = (
        "~S,SENSOR,0\r\n"        # Калибровка (исправлена опечатка ^~S)
        "^G1\r\n"                
        "^Q20,3,0\r\n"
        "^W65\r\n"
        "^H12\r\n"
        f"^P{amount}\r\n"        # Аппаратный тираж вместо цикла for
        "^S4\r\n"                # Увеличена скорость (теперь не слетит)
        "^I8\r\n"
        "^XSET,CODEPAGE,16\r\n"  # Жестко включаем кириллицу для шрифта AD
        "^AD\r\n"
    )

    command_bytes = bytearray(setup_str.encode('ascii'))

    ua_label = "Дата виробництва: "
    ua_bytes = ua_label.encode('cp1251')

    # Отправляем этикетку ОДИН раз, остальное напечатает аппаратный тираж ^P
    command_bytes.extend(b"^L\r\n")

    line1 = f"AD,68,35,1,1,0,0,{full_text}\r\n"
    command_bytes.extend(line1.encode('ascii'))

    command_bytes.extend(b"AD,40,95,1,1,0,0,")
    command_bytes.extend(ua_bytes)                   # Вставляем байты кириллицы
    command_bytes.extend(date_str.encode('ascii'))   # Вставляем цифры даты
    command_bytes.extend(b"\r\nE\r\n")

    return bytes(command_bytes)


def send_to_hardware(device_path: str, data: bytes):
    """Отвечает за отправку байтов на оборудование с защитой от переполнения буфера"""
    if device_path == "MOCK":
        logger.info(f"[ПРИНТЕР-ЭМУЛЯТОР] Отправлено {len(data)} байт. Имитация печати...")
        time.sleep(1.5)
        return

    if not os.path.exists(device_path):
        raise FileNotFoundError(f"USB-принтер не найден по пути: {device_path}")

    with open(device_path, "wb") as f:
        chunk_size = 512
        for i in range(0, len(data), chunk_size):
            f.write(data[i:i + chunk_size])
            f.flush()
            time.sleep(0.01)


async def print_worker():
    mode = "ЭМУЛЯТОР" if PRINTER_DEVICE == "MOCK" else "РЕАЛЬНЫЕ УСТРОЙСТВА"
    logger.info(f"[СИСТЕМА] Воркер печати запущен. Режим: {mode}")

    while True:
        job = await print_queue.get()

        job_type = job.get("job_type", "workers")
        websocket = job.get("websocket")
        log_id = job.get("log_id")

        db = SessionLocal()
        log_entry = db.query(PrintLog).filter(PrintLog.id == log_id).first() if log_id else None

        try:
            if websocket:
                try:
                    await websocket.send_json({
                        "type": "print_processing",
                        "message": "Відправка на принтер..."
                    })
                except Exception:
                    pass

            # ==========================================
            # ПЕЧАТЬ БАТАРЕЙ
            # ==========================================
            if job_type == "batteries":
                b_type = job.get("battery_type")
                b_date = job.get("date_str")
                b_amount = job.get("amount")

                logger.info(f"[ПЕЧАТЬ БАТАРЕЙ] Задание: {b_type}, Дата: {b_date}, {b_amount} шт.")

                # ИСПРАВЛЕНО: Теперь Питон ищет актуальный порт /dev/usb/lpX
                actual_port = get_printer_port_by_serial(SERIAL_BATTERIES, PRINTER_BATTERIES)

                ezpl_bytes = generate_battery_ezpl_command(b_type, b_date, b_amount)
                await asyncio.to_thread(send_to_hardware, actual_port, ezpl_bytes)

                if websocket:
                    try:
                        await websocket.send_json(
                            {"type": "print_success", "message": f"Готово: Батареї {b_type} ({b_amount} шт.)"})
                    except:
                        pass

            # ==========================================
            # ПЕЧАТЬ ЛЮДЕЙ
            # ==========================================
            else:
                worker_name = job.get("worker_name")
                unique_code = job.get("unique_code")
                role = job.get("role")
                amount = job.get("amount")
                start_from = job.get("start_from", 1)

                logger.info(f"[ПЕЧАТЬ ЛЮДЕЙ] Задание для: {worker_name} ({role}), {amount} шт.")

                # ИСПРАВЛЕНО: Теперь Питон ищет актуальный порт /dev/usb/lpX
                actual_port = get_printer_port_by_serial(SERIAL_PEOPLE, PRINTER_DEVICE)

                ezpl_bytes, final_text = generate_ezpl_command(unique_code, role, amount, start_from)
                await asyncio.to_thread(send_to_hardware, actual_port, ezpl_bytes)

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

        except FileNotFoundError as e:
            logger.error(f"[ОШИБКА] Принтер отключен или не найден по S/N: {e}")
            if log_entry:
                log_entry.status = "Ошибка оборудования (Отключен)"
                db.commit()
            if websocket:
                try:
                    await websocket.send_json({
                        "type": "print_error",
                        "message": "Принтер отключен от USB или перепутан кабель!"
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