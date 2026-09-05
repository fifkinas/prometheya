"""Which Godex is plugged into which USB slot, and what its serial is.

A printer card is found by its USB serial, and a serial is not written on the
outside of the machine. Until now the way to learn one was to read the source,
which meant a third printer could not be configured by the person who installed
it. Run this on the factory server after plugging one in:

    python scripts/list_printers.py

from the repo root -- the runner's checkout is at
/home/svob/actions-runner/_work/prometheya/prometheya, and reading /sys needs no
container. To run it inside the backend instead, copy it in first: `scripts/` is
outside the image's build context (which is `Backend/`), so there is no
/app/list_printers.py to execute, and

    docker compose exec backend python /app/list_printers.py

answers «No such file or directory». The two-step form is:

    docker compose cp scripts/list_printers.py backend:/app/
    docker compose exec backend python /app/list_printers.py

It reads `/sys/class/usbmisc/lp*/device/../serial` — the same files
`printer_service.get_printer_port_by_serial` probes — so what it prints is
exactly what the application can see. On a Windows or Mac workstation there is
no such directory and it says so rather than pretending.

The known serials come from `core.printer_registry.BUILTIN_PRINTERS`, never from
a copy pasted in here: two lists of serials would eventually disagree, and the
symptom of that is battery labels on the roll of worker stickers.
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "Backend"))
# Also works unchanged inside the container, where the code lives at /app.
sys.path.insert(0, "/app")

USB_CLASS = Path("/sys/class/usbmisc")


def known_serials() -> dict[str, str]:
    """Serial -> the Ukrainian name of the printer that claims it."""
    try:
        from core.printer_registry import BUILTIN_PRINTERS
    except ImportError:
        print("[УВАГА] Не вдалося прочитати картки принтерів — показую лише знайдені пристрої.\n")
        return {}
    return {p.usb_serial: p.label_uk for p in BUILTIN_PRINTERS.values()}


def read(path: Path) -> str:
    try:
        return path.read_text().strip()
    except OSError:
        return ""


def main() -> int:
    if not USB_CLASS.is_dir():
        print(f"Каталог {USB_CLASS} відсутній — ця машина не бачить USB-принтерів.")
        print("Запустіть скрипт на сервері заводу: docker compose exec backend \\")
        print("    python /app/list_printers.py")
        return 1

    claimed = known_serials()
    found = 0

    for i in range(10):
        iface_dir = USB_CLASS / f"lp{i}" / "device"
        device = Path(f"/dev/usb/lp{i}")
        if not iface_dir.is_dir():
            continue

        found += 1
        # `device` is the USB *interface*; serial, manufacturer and product
        # live on the device one level up. Reading them off the interface
        # printed «(не читається)» for every real printer — the same bug
        # printer_service.get_printer_port_by_serial had until 25.08.2026.
        dev_dir = iface_dir / ".."
        serial = read(dev_dir / "serial")
        manufacturer = read(dev_dir / "manufacturer")
        product = read(dev_dir / "product")
        owner = claimed.get(serial)

        print(f"lp{i}: {manufacturer} {product}".rstrip())
        print(f"   Серійний номер: {serial or '(не читається)'}")
        print(f"   Пристрій: {device} {'(є)' if device.exists() else '(немає)'}")
        if owner:
            print(f"   Це принтер «{owner}» — уже налаштований.")
        elif serial:
            print("   Цього номера немає в жодній картці принтера.")
            print("   Впишіть його в «Принтери та формати» в панелі управління.")
        print()

    if not found:
        print("Жодного USB-принтера не знайдено.")
        print("Перевірте кабель і живлення. Якщо запускаєте в контейнері — у")
        print("docker-compose.yml мають бути `- /dev:/dev:ro` і правило")
        print("device_cgroup_rules «c 180:* rmw»; privileged: true не потрібен.")
        return 1

    print(f"Знайдено пристроїв: {found}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
