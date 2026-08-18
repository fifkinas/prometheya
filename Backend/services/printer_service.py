# services/printer_service.py
import asyncio
import os
import time
from pathlib import Path

from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from core.crud import create_print_log, create_trainee_print_log
from core.logger import logger
from core.security import Permission, permissions_for
from database.models import Worker

print_queue = asyncio.Queue()

SERIAL_PEOPLE = "250207F4"
SERIAL_BATTERIES = "254607DA"
PRINTER_DEVICE = os.getenv("PRINTER_DEVICE", "MOCK")
PRINTER_BATTERIES = os.getenv("PRINTER_BATTERIES", "MOCK")


# ... (get_printer_port_by_serial, generate_ezpl_command and generate_battery_ezpl_command are unchanged) ...
def get_printer_port_by_serial(target_serial: str, default_mock: str) -> str:
    if default_mock == "MOCK":
        return "MOCK"
    for i in range(10):
        sys_path = Path(f"/sys/class/usbmisc/lp{i}/device/serial")
        lp_path = f"/dev/usb/lp{i}"
        if sys_path.exists() and Path(lp_path).exists():
            try:
                if sys_path.read_text().strip() == target_serial:
                    return lp_path
            except Exception:  # noqa: S112 — an unreadable lp slot is normal; probe the next one
                continue
    return default_mock


# What goes before the number on a person's label, and where that text starts.
# A table rather than the `"Св" if welder else "П"` this used to be: that
# conditional printed EVERY unknown role as a solderer, so a third kind of
# label could not exist. «Ст» is two glyphs like «Св» and shares its offset;
# the second letter is what tells a trainee's label from a welder's on the
# shop floor, which is why the trainee prefix is not a bare «С».
LABEL_PREFIXES = {
    "welder": ("Св", 7),
    "solderer": ("П", 26),
    "trainee": ("Ст", 7),
}


def generate_ezpl_command(
    unique_code: str, role: str, amount: int, start_from: int = 1
) -> tuple[bytes, str]:
    short_name, specific_x = LABEL_PREFIXES.get(role, LABEL_PREFIXES["solderer"])
    final_text = f"{short_name}_{unique_code}"
    setup_commands = "^G1\r\n^Q20,2,0\r\n^W30\r\n^H12\r\n^P1\r\n^S5\r\n^XSET,CODEPAGE,16\r\n^AD\r\n"
    labels_commands = ""
    for i in range(start_from, amount + start_from):
        counter_text = str(i)
        counter_x = 230 - (len(counter_text) * 20)
        labels_commands += f"^L\r\nAG,{specific_x},33,1,1,0,0,{final_text}\r\nAD,{counter_x},111,1,1,0,0,{counter_text}\r\nE\r\n"
    labels_commands += "^L\r\nAD,1,1,1,1,0,0, \r\nE\r\n"
    return (setup_commands + labels_commands).encode("cp1251"), final_text


def generate_battery_ezpl_command(battery_type: str, date_str: str, amount: int) -> bytes:
    full_text = f"PRO-{battery_type.upper()}-21700-EVE50E-01"
    if battery_type.lower() == "6s3p":
        weight_text = "Вага: 1,32 кг"
    elif battery_type.lower() == "3s9p":
        weight_text = "Вага: 1,95 кг"
    else:
        weight_text = "Вага: --- кг"

    setup_str = (
        "^G1\r\n^Q20,3,0\r\n^W65\r\n^H12\r\n^P1\r\n^S4\r\n^I8\r\n^XSET,CODEPAGE,16\r\n^AD\r\n"
    )
    command_bytes = bytearray(setup_str.encode("ascii"))
    ua_bytes = "Дата виробництва: ".encode("cp1251")
    weight_bytes = weight_text.encode("cp1251")

    for _ in range(amount):
        command_bytes.extend(b"^L\r\n")
        command_bytes.extend(f"AD,40,20,1,1,0,0,{full_text}\r\n".encode("ascii"))
        command_bytes.extend(b"AD,40,60,1,1,0,0,")
        command_bytes.extend(weight_bytes)
        command_bytes.extend(b"\r\n")
        command_bytes.extend(b"AD,40,100,1,1,0,0,")
        command_bytes.extend(ua_bytes)
        command_bytes.extend(date_str.encode("ascii"))
        command_bytes.extend(b"\r\nE\r\n")
    command_bytes.extend(b"^L\r\nAD,1,1,1,1,0,0, \r\nE\r\n")
    return bytes(command_bytes)


def send_to_hardware(device_path: str, data: bytes):
    if device_path == "MOCK":
        logger.info(f"[ПРИНТЕР] Відправлено {len(data)} байт. Емуляція...")
        time.sleep(1.5)
        return
    if not Path(device_path).exists():
        raise FileNotFoundError(f"USB-принтер не знайдено: {device_path}")
    with Path(device_path).open("wb") as f:
        chunk_size = 512
        for i in range(0, len(data), chunk_size):
            f.write(data[i : i + chunk_size])
            f.flush()
            time.sleep(0.01)


async def _notify(websocket, payload: dict) -> None:
    """
    Tell the tablet how the print job is going.

    A dropped socket is not an error here: the tablet may have rebooted, and the
    print must carry on regardless. But we catch Exception specifically rather than
    everything: a bare `except` also swallowed CancelledError, breaking a clean
    server shutdown, and did so silently.
    """
    if not websocket:
        return
    try:
        await websocket.send_json(payload)
    except Exception as e:
        logger.debug(f"[ДРУК] Планшет не отримав '{payload.get('type')}': {e}")


async def _attempt_print(
    ezpl_bytes: bytes,
    target_serial: str,
    target_mock: str,
    fallback_serial: str,
    fallback_mock: str,
    websocket,
    task_name: str,
):
    actual_port = get_printer_port_by_serial(target_serial, target_mock)
    try:
        await asyncio.to_thread(send_to_hardware, actual_port, ezpl_bytes)
        return "success"
    except (FileNotFoundError, OSError):
        logger.warning(f"[FAILOVER] Принтер {task_name} недоступний. Шукаємо резервний...")
        fallback_port = get_printer_port_by_serial(fallback_serial, fallback_mock)
        try:
            await asyncio.to_thread(send_to_hardware, fallback_port, ezpl_bytes)
            await _notify(
                websocket, {"type": "print_warning", "message": "⚠️ Друкуємо на резервному!"}
            )
            return "failover_success"
        except (FileNotFoundError, OSError) as double_fault:
            logger.critical("[ФАТАЛЬНА ПОМИЛКА] Обидва принтери недоступні!")
            raise double_fault


# ==========================================
# QUEUING JOBS (THE HTTP PATH)
# ==========================================
# The tablet queues jobs directly over the WebSocket (api/routers/websocket.py);
# the phone and the management panel go through these two functions.

ALLOWED_PRINT_ROLES = {"welder", "solderer"}


async def submit_mobile_print_job(db: AsyncSession, request, current_user: Worker) -> str:
    """
    Queues label printing for a worker and returns their name.

    By default a person prints for themselves. If target_worker_code is given the
    print goes to a different worker, and that is allowed to management only:
    otherwise any worker could inflate someone else's print statistics.
    """
    if request.role not in ALLOWED_PRINT_ROLES:
        raise HTTPException(status_code=422, detail="Невідома роль для друку етикеток")

    target_code = request.target_worker_code or current_user.unique_code

    if target_code != current_user.unique_code:
        allowed = permissions_for(current_user)
        if Permission.VIEW_ALL_LOGS not in allowed:
            raise HTTPException(
                status_code=403,
                detail="Друк для іншого працівника доступний лише керівництву",
            )

    worker, new_log = await create_print_log(
        db, target_code, request.role, request.amount, printed_by_id=current_user.id
    )

    if not worker:
        raise HTTPException(status_code=404, detail="Працівника з таким номером не знайдено")
    if not new_log:
        raise HTTPException(status_code=500, detail="Не вдалося зберегти журнал друку")

    await print_queue.put(
        {
            "job_type": "workers",
            "worker_name": worker.full_name,
            "unique_code": worker.unique_code,
            "role": request.role,
            "amount": request.amount,
            "start_from": request.start_from,
            "log_id": new_log.id,
        }
    )

    logger.info(
        f"[ДРУК] {current_user.full_name} поставив у чергу {request.amount} етикеток "
        f"для {worker.full_name} ({worker.unique_code})"
    )
    return worker.full_name


def trainee_code(number: int) -> str:
    """«21» on the screen becomes «021» on the label.

    Three digits because that is what a worker's code is (auth_service, and
    admin_service when a director types one in), and the two kinds of label
    hang side by side on the same rack.
    """
    return f"{number:03d}"


async def submit_trainee_print_job(db: AsyncSession, request, current_user: Worker) -> str:
    """Queues a label run for a trainee and returns the code it will carry.

    The trainee has no worker card, so there is nobody to look up and nobody to
    404 on: the number IS the identity, and the caller's right to invent one is
    the whole guard (Permission.PRINT_TRAINEE_LABELS, checked in the router).
    """
    code = trainee_code(request.trainee_number)

    new_log = await create_trainee_print_log(db, code, request.amount, current_user.id)
    if not new_log:
        raise HTTPException(status_code=500, detail="Не вдалося зберегти журнал друку")

    await print_queue.put(
        {
            "job_type": "workers",
            "worker_name": f"Стажер {code}",
            "unique_code": code,
            "role": "trainee",
            "amount": request.amount,
            "start_from": request.start_from,
            "log_id": new_log.id,
        }
    )

    logger.info(
        f"[ДРУК] {current_user.full_name} поставив у чергу {request.amount} етикеток "
        f"для стажера {code}"
    )
    return code


async def submit_battery_print_job(request) -> None:
    """Queues label printing for batteries (a separate printer)."""
    await print_queue.put(
        {
            "job_type": "batteries",
            "battery_type": request.battery_type,
            "date_str": request.date_str,
            "amount": request.amount,
        }
    )
    logger.info(f"[ДРУК] Черга батарей {request.battery_type} — {request.amount} шт.")


# 🔥 FULLY ASYNCHRONOUS WORKER
async def print_worker():
    logger.info("[СИСТЕМА] Воркер друку запущено.")
    while True:
        job = await print_queue.get()
        job_type = job.get("job_type", "workers")
        websocket = job.get("websocket")

        try:
            await _notify(
                websocket, {"type": "print_processing", "message": "Відправка на принтер..."}
            )

            if job_type == "batteries":
                ezpl_bytes = generate_battery_ezpl_command(
                    job.get("battery_type"), job.get("date_str"), job.get("amount")
                )
                status = await _attempt_print(
                    ezpl_bytes,
                    SERIAL_BATTERIES,
                    PRINTER_BATTERIES,
                    SERIAL_PEOPLE,
                    PRINTER_DEVICE,
                    websocket,
                    "БАТАРЕЇ",
                )
                if status == "success":
                    await _notify(
                        websocket, {"type": "print_success", "message": "Готово: Батареї"}
                    )
            else:
                ezpl_bytes, final_text = generate_ezpl_command(
                    job.get("unique_code"),
                    job.get("role"),
                    job.get("amount"),
                    job.get("start_from", 1),
                )
                status = await _attempt_print(
                    ezpl_bytes,
                    SERIAL_PEOPLE,
                    PRINTER_DEVICE,
                    SERIAL_BATTERIES,
                    PRINTER_BATTERIES,
                    websocket,
                    "ЛЮДИ",
                )

                if status == "success":
                    await _notify(
                        websocket, {"type": "print_success", "message": f"Готово: {final_text}"}
                    )

        except asyncio.CancelledError:
            # A server shutdown is not a printing error. Re-raise it, or the worker never
            # finishes and the container hangs until it is killed.
            raise
        except Exception as e:
            # There are deliberately NO retries here: the printer may already have
            # produced some of the labels, and a retry would print duplicates
            # carrying the same numbers. The failure is surfaced to a person, who
            # decides whether to print again.
            logger.error(f"[ПОМИЛКА ДРУКУ] Завдання втрачено ({job_type}): {e}", exc_info=True)
            await _notify(
                websocket, {"type": "print_error", "message": "Системна помилка принтера."}
            )
        finally:
            print_queue.task_done()
