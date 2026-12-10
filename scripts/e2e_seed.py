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
`create_session_token` -- because a worker's real sign-in is a QR shown on a
wall tablet, which a browser on this stack cannot scan.

The director can also sign in for real («CI-2»): a contact, a password from
`E2E_ADMIN_PASSWORD` (minted per run by Frontend/e2e/global-setup.ts, never
written down), and the Telegram step, which this stack delivers to the
backend's log (`E2E_2FA_TO_LOG`, core/e2e_two_factor.py).
"""

import asyncio
import json
import os
import sys
from datetime import timedelta
from decimal import Decimal

from sqlalchemy import select, update

# isort: split
# The Backend's own modules, resolved from Backend/ at run time. The split keeps
# this block apart whether ruff runs from Backend/ (first-party) or from the
# repo root with --config Backend/pyproject.toml (third-party).
from core.badges import badge_hash, new_badge_code
from core.passwords import hash_secret, password_too_short
from core.security import create_session_token, session_expire_minutes
from core.sessions import open_session
from core.timeutils import now_kyiv
from database.config import DATABASE_URL, AsyncSessionLocal
from database.models import (
    BatteryConfig,
    BatterySpec,
    BatteryUnit,
    Material,
    Printer,
    ProductionSettings,
    StageEvent,
    Warehouse,
    Worker,
    WorkerBadge,
    Workplace,
    WorkplaceBinding,
)
from services import warehouse_ledger
from services.kiosk_service import change_kiosk_password

MARKER = "E2E_SEED_JSON"
DATABASE_NAME = "prometheya_e2e"

# key -> (unique_code, full_name, system_role, specialization, tg_chat_id).
# The admin's chat id is a placeholder: a password + Telegram role is refused
# without one (`get_current_user`), and this stack has no bot token, so
# nothing is ever sent to it -- the 2FA confirm token addressed to it goes to
# the backend's log instead («CI-2»).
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
    "badged": ("e2e_917", "e2e_Паяльщик Бейджовий", "worker", "solderer", None),
    # «Р-27» pass 2: a welder halfway through the day -- seated, six welds
    # minutes apart -- so the phone's hero, «До норми» and the table card, and
    # the foreman's output and forecast lines, have something to draw. A
    # person and a table of their own: no other flow reads either.
    "forecast": ("e2e_918", "e2e_Зварник Прогнозний", "worker", "welder", None),
    # «СК-44»: the table's one code on the real socket. Four people and a table
    # of their own (`door`), so no other flow's seat is touched: one signs in
    # from a live cookie, one from no cookie by the phone number below, and two
    # play the second phone on one code.
    "door_seated": ("e2e_921", "e2e_Зварник Вхідний", "worker", "welder", None),
    "door_new": ("e2e_922", "e2e_Зварник Новий", "worker", "welder", None),
    "door_holder": ("e2e_923", "e2e_Зварник Тримач", "worker", "welder", None),
    "door_late": ("e2e_924", "e2e_Зварник Запізнілий", "worker", "welder", None),
}

# key -> phone, the login screen's one field. Only the cookie-less door needs
# one; the number is outside every real operator's range.
PHONES = {"door_new": "+380990000922"}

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
    "forecast": ("e2e_weld5", "welding", "e2e_Зварка 5"),
    # «СК-44»: the table whose code the phones scan; nobody else binds it.
    "door": ("e2e_weld6", "welding", "e2e_Зварка 6"),
}

# The «forecast» welder's morning: this many welds, this far apart, the last
# this long ago. Seven minutes is past `BATCH_GAP_SECONDS`, so each weld is a
# batch of its own and the median between them is a tempo the clock can use.
FORECAST_WELDS = 6
FORECAST_GAP = timedelta(minutes=7)
FORECAST_LAST_AGO = timedelta(minutes=12)
# Serials of their own, far above anything the assembly route mints in a run.
FORECAST_SERIAL_BASE = 9_180_000_000

BATTERY_NAME = "e2e_battery"

# «У-9a» live walk (e2e/order-form.spec.ts): one card WITH a bill of material
# and the material on the shelf, so the plant's answer can be
# «Складу вистачає». `e2e_battery` has no components and answers the plant's
# state today, «не заповнено комплектуючі». A card and a material of their
# own: no other flow orders, prints or scans either.
ORDER_BATTERY_NAME = "e2e_order_battery"
ORDER_MATERIAL = ("e2e_Конектор XT60", "шт")
ORDER_MATERIAL_STOCK = Decimal(1000)

# The director's contact for the login screen's one field (`/auth/identify`).
# `.test` is reserved (RFC 2606): nothing can ever be delivered to it.
ADMIN_EMAIL = "e2e-director@prometheya.test"


def fail(message: str) -> int:
    sys.stderr.write(f"[E2E SEED] {message}\n")
    return 1


async def seed(kiosk_password: str, admin_password: str) -> dict:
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
                phone=PHONES.get(key),
            )
            db.add(person)
            people[key] = person

        # The director in the state the promotion screen leaves a person in once
        # both steps are done (`set_promotion_password`, «Х-4»): a bcrypt hash,
        # no legacy pin, no door left open, nothing to force-change -- with the
        # placeholder chat above as the bound Telegram. `promotion_step` is then
        # None, so neither the gate nor `get_current_user` stops the cookie
        # below or a real login. No service sets a password outside a request
        # (each one spends a ticket or a session); these are its columns.
        admin = people["admin"]
        admin.email = ADMIN_EMAIL
        admin.password_hash = hash_secret(admin_password)
        admin.pin_code = None
        admin.first_password_open_until = None
        admin.password_reset_required = False
        admin.must_change_password = False

        places: dict[str, Workplace] = {}
        for key, (code, kind, label) in WORKPLACES.items():
            place = Workplace(code=code, station_kind=kind, label_uk=label)
            db.add(place)
            places[key] = place

        battery = BatteryConfig(name=BATTERY_NAME, norm=10, norm_weld=10)
        db.add(battery)
        order_battery = BatteryConfig(name=ORDER_BATTERY_NAME, norm=10, norm_weld=10)
        material = Material(name=ORDER_MATERIAL[0], unit=ORDER_MATERIAL[1])
        db.add_all([order_battery, material])
        await db.flush()
        db.add(
            BatterySpec(battery_id=order_battery.id, material_id=material.id, quantity_per_unit=1)
        )
        # The receipt the warehouse would write: the shelf and the total in one
        # move (`warehouse_ledger.apply`), on the migration's default warehouse.
        warehouse_id = (
            await db.execute(select(Warehouse.id).where(Warehouse.is_default.is_(True)))
        ).scalar_one()
        await warehouse_ledger.apply(
            db,
            material_id=material.id,
            warehouse_id=warehouse_id,
            delta=ORDER_MATERIAL_STOCK,
            tx_type="IN",
            actor=people["admin"],
            comment="e2e",
        )

        # The «forecast» welder's morning, written as the welding station would
        # have written it: a seat, then one welded event per pack, each pack
        # already past assembly. Times are Kyiv's, before now.
        welder = people["forecast"]
        table = places["forecast"]
        last = now_kyiv() - FORECAST_LAST_AGO
        first = last - FORECAST_GAP * (FORECAST_WELDS - 1)
        db.add(
            WorkplaceBinding(
                workplace_id=table.id, worker_id=welder.id, bound_at=first - timedelta(minutes=4)
            )
        )
        for index in range(FORECAST_WELDS):
            unit = BatteryUnit(
                serial=str(FORECAST_SERIAL_BASE + index),
                battery_id=battery.id,
                current_stage="welded",
                created_by_id=welder.id,
            )
            db.add(unit)
            await db.flush()
            db.add(
                StageEvent(
                    unit_id=unit.id,
                    stage="welded",
                    worker_id=welder.id,
                    specialization_code=welder.specialization,
                    workplace_id=table.id,
                    scanned_at=first + FORECAST_GAP * index,
                    source="station",
                )
            )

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

        # Every session is born proved at the plant («СК-24»), as a phone that
        # signed in by a table's code would be: a browser here cannot scan a
        # screen, and the routes that act on the floor (`require_floor_proof`:
        # the bind, the phone's print) refuse a device with no `proved_at`.
        # The station day starts at 06:00 Kyiv, so a stamp of now holds for
        # the whole run.
        cookies: dict[str, str] = {}
        for key, person in people.items():
            lifetime = timedelta(minutes=session_expire_minutes(person.system_role))
            session_id = await open_session(db, person, None, lifetime, proved=True)
            cookies[key] = create_session_token(person, lifetime, session_id=session_id)
        await db.commit()

        return {
            "battery": {"id": battery.id, "name": battery.name},
            "order_battery": {"id": order_battery.id, "name": order_battery.name},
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
                    "phone": person.phone,
                }
                for key, person in people.items()
            },
            "badges": badges,
            # The password is not here: global-setup minted it and writes it
            # into the seed file itself, as it does the kiosk one.
            "admin_contact": ADMIN_EMAIL,
        }


def main() -> int:
    if not (DATABASE_URL or "").rstrip("/").endswith("/" + DATABASE_NAME):
        return fail(f"refusing to seed a database other than {DATABASE_NAME}")
    kiosk_password = os.getenv("E2E_KIOSK_PASSWORD", "").strip()
    if not kiosk_password:
        return fail("E2E_KIOSK_PASSWORD is empty; run the stack through Frontend/e2e/stack.ts")
    admin_password = os.getenv("E2E_ADMIN_PASSWORD", "").strip()
    if not admin_password:
        return fail("E2E_ADMIN_PASSWORD is empty; run the stack through Frontend/e2e/stack.ts")
    if too_short := password_too_short(admin_password):
        return fail(f"E2E_ADMIN_PASSWORD is refused by the password rule: {too_short}")
    try:
        payload = asyncio.run(seed(kiosk_password, admin_password))
    except Exception as exc:  # any failure is a seed that did not happen
        return fail(f"seeding failed: {exc!r}")
    # The one line Frontend/e2e/global-setup.ts reads; ensure_ascii keeps the
    # Ukrainian names safe from whatever encoding the pipe on the host uses.
    sys.stdout.write(f"{MARKER} {json.dumps(payload)}\n")
    sys.stdout.flush()
    return 0


if __name__ == "__main__":
    sys.exit(main())
