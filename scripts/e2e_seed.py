"""Seed the browser-flow stack (docker-compose.e2e.yml) and hand Playwright its sessions.

Runs once per run inside the `seed` one-shot container: prestart.sh has just
migrated the empty database to head, and the backend has not started yet, so
its startup read of `kiosk_settings` sees the password written here.

Every fixture name starts with `e2e_`. Nothing here opens a shift, and nothing
here runs against any database but the stack's own: a DATABASE_URL that does
not name `prometheya_e2e` is refused before a single row is written.

The last line on stdout is `E2E_SEED_JSON <json>`: the workplaces, the battery,
and one session cookie per person. The cookies are minted the way the two login
routes mint theirs -- a `worker_sessions` row through `open_session`, then
`create_session_token` -- because neither real sign-in can be driven from a
browser on this stack: a worker's is a QR shown on a wall tablet, and a
manager's second factor is a Telegram message.
"""

import asyncio
import json
import os
import sys
from datetime import timedelta

from sqlalchemy import select, update

from core.badges import badge_hash, new_badge_code
from core.security import create_session_token, session_expire_minutes
from core.sessions import open_session
from database.config import DATABASE_URL, AsyncSessionLocal
from database.models import (
    BatteryConfig,
    Printer,
    ProductionSettings,
    Worker,
    WorkerBadge,
    Workplace,
)
from services.kiosk_service import change_kiosk_password

MARKER = "E2E_SEED_JSON"
DATABASE_NAME = "prometheya_e2e"

# key -> (unique_code, full_name, system_role, specialization, tg_chat_id).
# The admin's chat id is a placeholder: a password + Telegram role is refused
# without one (`get_current_user`), and this stack has no bot token, so
# nothing is ever sent to it.
PEOPLE = {
    "admin": ("e2e_901", "e2e_Директор Тестовий", "super_admin", None, "1000901"),
    "welder": ("e2e_911", "e2e_Зварник Станційний", "worker", "welder", None),
    "holder": ("e2e_912", "e2e_Зварник Перший", "worker", "welder", None),
    "taker": ("e2e_913", "e2e_Зварник Другий", "worker", "welder", None),
    "reader": ("e2e_914", "e2e_Зварник Читач", "worker", "welder", None),
    # «М»: the phone print flow. A person of their own, because a worker holds
    # one table at a time -- an assembler bound here would take the welders off
    # whichever table the flow before it left them on.
    "assembler": ("e2e_915", "e2e_Складальник Перший", "worker", "assembler", None),
    # «П-10»: takes a table from the cabinet. A person and a table of their
    # own, for the same reason as the assembler's.
    "seeker": ("e2e_916", "e2e_Зварник Шукач", "worker", "welder", None),
    # «СК-6»: seated by a badge on the station's scanner, never by a phone. A
    # table of their own, so the seat ends nobody else's.
    "badged": ("e2e_917", "e2e_Паяльник Бейджовий", "worker", "solderer", None),
}

# Who carries a badge. The code is minted here and handed to Playwright in the
# seed JSON, the way it would exist only on the printed sticker.
BADGED = ("badged",)

# key -> (code, station_kind, label_uk). `bind` is a table of its own so the
# displacement flow never touches the table the scan flow credits, and `print`
# is a second assembly table for the same reason: the phone flow points it at a
# printer of its own («М»), and a table with an agent printer prints nothing
# until that agent answers -- which would take the wall's assembly flow with it.
WORKPLACES = {
    "weld": ("e2e_weld", "welding", "e2e_Зварка"),
    "solder": ("e2e_solder", "soldering", "e2e_Паяння"),
    "assembly": ("e2e_asm", "assembly", "e2e_Складання"),
    "bind": ("e2e_bind", "welding", "e2e_Зварка 2"),
    "print": ("e2e_asm2", "assembly", "e2e_Складання 2"),
    "take": ("e2e_take", "welding", "e2e_Зварка 3"),
    # «СК-6»: the badge seat and the «ВТК» verdict, each on a table no other flow
    # binds. The unit the «ВТК» bench checks is welded and soldered on two tables
    # of its own: a scan on `weld` would become the last scan the welding flow's
    # wall expects to be empty.
    "badge": ("e2e_solder2", "soldering", "e2e_Паяння 2"),
    "testing": ("e2e_test", "testing", "e2e_ВТК"),
    "vtk_weld": ("e2e_weld4", "welding", "e2e_Зварка 4"),
    "vtk_solder": ("e2e_solder3", "soldering", "e2e_Паяння 3"),
}

BATTERY_NAME = "e2e_battery"


def fail(message: str) -> int:
    sys.stderr.write(f"[E2E SEED] {message}\n")
    return 1


async def seed(kiosk_password: str) -> dict:
    async with AsyncSessionLocal() as db:
        # MOCK or nothing. The migration seeded these from PRINTER_* in the
        # compose file; a card pointing at a device would mean a flow that
        # prints on a real roll, which is the one thing it may never do.
        printers = (await db.execute(select(Printer.code, Printer.device_fallback))).all()
        real = [f"{code}={device}" for code, device in printers if device != "MOCK"]
        if real:
            raise RuntimeError(f"printers not on MOCK: {', '.join(real)}")

        people: dict[str, Worker] = {}
        for key, (code, name, role, spec, chat_id) in PEOPLE.items():
            person = Worker(
                unique_code=code,
                full_name=name,
                system_role=role,
                specialization=spec,
                tg_chat_id=chat_id,
            )
            db.add(person)
            people[key] = person

        places: dict[str, Workplace] = {}
        for key, (code, kind, label) in WORKPLACES.items():
            place = Workplace(code=code, station_kind=kind, label_uk=label)
            db.add(place)
            places[key] = place

        battery = BatteryConfig(name=BATTERY_NAME, norm=10, norm_weld=10)
        db.add(battery)
        await db.flush()

        # The open badge, written the way `issue_badge` writes it, minus the
        # print: the sticker is the one place the code lives.
        badges: dict[str, str] = {}
        for key in BADGED:
            code = new_badge_code()
            db.add(
                WorkerBadge(
                    worker_id=people[key].id,
                    token_hash=badge_hash(code),
                    issued_by_name=people["admin"].full_name,
                )
            )
            badges[key] = code

        # The article the assembly station prints for when nobody picks one.
        # The row itself is the migration's singleton.
        result = await db.execute(
            update(ProductionSettings)
            .where(ProductionSettings.id == 1)
            .values(current_battery_id=battery.id)
        )
        if result.rowcount != 1:
            raise RuntimeError("production_settings has no row 1")
        await db.commit()

        # The panel's own write («Пароль планшетів»): a hash and a fresh
        # version tag. With no password set before, no current one is asked.
        await change_kiosk_password(db, "", kiosk_password, people["admin"])

        cookies: dict[str, str] = {}
        for key, person in people.items():
            lifetime = timedelta(minutes=session_expire_minutes(person.system_role))
            session_id = await open_session(db, person, None, lifetime)
            cookies[key] = create_session_token(person, lifetime, session_id=session_id)
        await db.commit()

        return {
            "battery": {"id": battery.id, "name": battery.name},
            "workplaces": {
                # The id as well as the code: the panel routes «М» sets up with
                # address a table by id, the way every screen that holds a
                # session does.
                key: {"id": place.id, "code": place.code, "label": place.label_uk}
                for key, place in places.items()
            },
            "people": {
                key: {
                    "unique_code": person.unique_code,
                    "full_name": person.full_name,
                    "cookie": cookies[key],
                }
                for key, person in people.items()
            },
            "badges": badges,
        }


def main() -> int:
    if not (DATABASE_URL or "").rstrip("/").endswith("/" + DATABASE_NAME):
        return fail(f"refusing to seed a database other than {DATABASE_NAME}")
    kiosk_password = os.getenv("E2E_KIOSK_PASSWORD", "").strip()
    if not kiosk_password:
        return fail("E2E_KIOSK_PASSWORD is empty; run the stack through Frontend/e2e/stack.ts")
    try:
        payload = asyncio.run(seed(kiosk_password))
    except Exception as exc:  # any failure is a seed that did not happen
        return fail(f"seeding failed: {exc!r}")
    # The one line Frontend/e2e/global-setup.ts reads; ensure_ascii keeps the
    # Ukrainian names safe from whatever encoding the pipe on the host uses.
    sys.stdout.write(f"{MARKER} {json.dumps(payload)}\n")
    sys.stdout.flush()
    return 0


if __name__ == "__main__":
    sys.exit(main())
