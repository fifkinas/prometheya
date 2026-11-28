"""Seed a throwaway stand for the workers' sheet picture («ПГ-5», P-173 G7).

The sheet carries one real screenshot of a free assembly table whose PC is
enrolled and silent, so the header strip reads «Принтер: ПК вимкнений з …».
This writes exactly that and nothing else into an EMPTY database migrated to
head: the two pilot tables, each with its PC (enrolled, last heard from
yesterday at 17:41 Kyiv, named as on the plant: a1_0's PC carries only its
hostname «station-1»), the station printer card hanging on that PC, the
tablet password, and one director the password change needs as its actor.
Nobody is planned or seated.

Run from Backend/ against a database whose name ends in `_pg5` (anything else
is refused before a row is written), BEFORE the backend starts, so the printer
registry and the kiosk password are read at startup:

    DATABASE_URL=... python /path/to/scripts/worker_sheet/stand_seed.py <tablet-password>

"""

import asyncio
import hashlib
import secrets
import sys
from datetime import UTC, datetime, timedelta

from sqlalchemy import select

# isort: split
# The Backend's own modules, resolved from Backend/ at run time.
from core.timeutils import now_kyiv
from database.config import DATABASE_URL, AsyncSessionLocal
from database.models import Printer, PrintAgent, Worker, Workplace
from services.kiosk_service import change_kiosk_password
from services.printer_admin_service import STATION_ROLLS
from services.printer_service import TRANSPORT_AGENT

# code -> (table name, the PC's site name, the PC's hostname, the card's code).
TABLES = {
    "a1_0": ("Місце Збирання 1_0", "", "station-1", "st_1"),
    "a1_1": ("Місце Збирання 1_1", "Збирання 1_1", "station-a1-1", "st_2"),
}
# Made-up director, the actor of the password change; never a real person.
DIRECTOR = ("pg5_901", "Тестовий Директор Стенду")


async def seed(tablet_password: str) -> None:
    async with AsyncSessionLocal() as db:
        if (await db.execute(select(Workplace.id).limit(1))).first() is not None:
            raise RuntimeError("the stand database already has tables; start from empty")

        director = Worker(
            unique_code=DIRECTOR[0],
            full_name=DIRECTOR[1],
            system_role="super_admin",
            tg_chat_id="1000901",
        )
        db.add(director)

        # Yesterday 17:41 Kyiv: the strip then says «з DD.MM о 17:41», the
        # morning case the sheet's step 3 is written for.
        yesterday = now_kyiv() - timedelta(days=1)
        last_seen = yesterday.replace(hour=17, minute=41, second=0, microsecond=0)
        for index, (code, (table, label, hostname, card_code)) in enumerate(TABLES.items()):
            agent = PrintAgent(
                label_uk=label,
                hostname=hostname,
                address=f"192.0.2.{11 + index}",
                registered_by_name=DIRECTOR[1],
                key_hash=hashlib.sha256(secrets.token_bytes(32)).hexdigest(),
                enrolled_at=last_seen - timedelta(days=3),
                last_seen_at=last_seen.astimezone(UTC),
                last_report={"device": "/dev/godex", "present": True},
                agent_version="1.1",
            )
            db.add(agent)
            await db.flush()
            card = Printer(
                code=card_code,
                label_uk=f"Принтер столу «{table}»",
                usb_serial=f"PG5STAND000{index + 1}",
                device_fallback="MOCK",
                transport=TRANSPORT_AGENT,
                agent_id=agent.id,
                **STATION_ROLLS["30x20"],
            )
            db.add(card)
            await db.flush()
            db.add(
                Workplace(code=code, station_kind="assembly", label_uk=table, printer_id=card.id)
            )
        await db.commit()

        await change_kiosk_password(db, "", tablet_password, director)
        print(f"seeded {', '.join(TABLES)}; PCs last seen {last_seen:%d.%m %H:%M}")


def main() -> int:
    if not DATABASE_URL.rsplit("/", 1)[-1].endswith("_pg5"):
        sys.stderr.write("[PG5 STAND] refused: DATABASE_URL does not name a *_pg5 database\n")
        return 1
    if len(sys.argv) != 2 or len(sys.argv[1]) < 8:
        sys.stderr.write("[PG5 STAND] usage: stand_seed.py <tablet-password, 8+ chars>\n")
        return 1
    asyncio.run(seed(sys.argv[1]))
    print(f"at {datetime.now(UTC):%H:%M} UTC")
    return 0


if __name__ == "__main__":
    sys.exit(main())
