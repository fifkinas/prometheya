"""Seed a throwaway stand for the screenshots of «Допомога за столом» («ПГ-5b», P-174 D8).

The guide's «Початок зміни» shows four real screens, taken by
`scripts/worker_guide/shoot.mjs` from the app itself, never drawn: a free
table with its code, the code alone, the scanner's check answered, and the
tile after a scan. This writes exactly what those need into an EMPTY database
migrated to head:

- `a1_0`, a free assembly table with no printer (the clean free screen);
- `a1_1`, an assembly table with a made-up assembler already seated, so a
  scan there is credited to somebody;
- one battery card the assembly station mints for when nobody picks one;
- the tablet password, and a made-up director the password change needs.

Nobody here is a real person. Run from Backend/ against a database whose name
ends in `_pg5b` (anything else is refused before a row is written), BEFORE the
backend starts, so the kiosk password is read at startup:

    DATABASE_URL=... python /path/to/scripts/worker_guide/stand_seed.py <tablet-password>

The last line on stdout is `PG5B_STAND <json>`: the battery's id, which the
shooter mints units of.
"""

import asyncio
import json
import sys
from datetime import timedelta

from sqlalchemy import select, update

# isort: split
# The Backend's own modules, resolved from Backend/ at run time.
from core.timeutils import now_kyiv
from database.config import DATABASE_URL, AsyncSessionLocal
from database.models import (
    BatteryConfig,
    ProductionSettings,
    Worker,
    Workplace,
    WorkplaceBinding,
)
from services.kiosk_service import change_kiosk_password

MARKER = "PG5B_STAND"
# code -> the table's name, as the plant names its pilot tables.
FREE_TABLE = ("a1_0", "Місце Збирання 1_0")
SEATED_TABLE = ("a1_1", "Місце Збирання 1_1")
# Made-up people: (unique_code, full_name, role, specialization, tg_chat_id).
DIRECTOR = ("pg5b_901", "Тестовий Директор Стенду", "super_admin", None, "1000901")
ASSEMBLER = ("pg5b_911", "Оксана Приклад", "worker", "assembler", None)
BATTERY = "Батарея 48V 20Ah (стенд)"


async def seed(tablet_password: str) -> dict:
    async with AsyncSessionLocal() as db:
        if (await db.execute(select(Workplace.id).limit(1))).first() is not None:
            raise RuntimeError("the stand database already has tables; start from empty")

        people = []
        for code, name, role, spec, chat_id in (DIRECTOR, ASSEMBLER):
            person = Worker(
                unique_code=code,
                full_name=name,
                system_role=role,
                specialization=spec,
                tg_chat_id=chat_id,
            )
            db.add(person)
            people.append(person)
        director, assembler = people

        free = Workplace(code=FREE_TABLE[0], station_kind="assembly", label_uk=FREE_TABLE[1])
        seated = Workplace(
            code=SEATED_TABLE[0], station_kind="assembly", label_uk=SEATED_TABLE[1]
        )
        battery = BatteryConfig(name=BATTERY, norm=10, norm_weld=10)
        db.add_all([free, seated, battery])
        await db.flush()

        # Seated twenty minutes ago, as a phone at the table's code would seat her.
        db.add(
            WorkplaceBinding(
                workplace_id=seated.id,
                worker_id=assembler.id,
                bound_at=now_kyiv() - timedelta(minutes=20),
            )
        )
        result = await db.execute(
            update(ProductionSettings)
            .where(ProductionSettings.id == 1)
            .values(current_battery_id=battery.id)
        )
        if result.rowcount != 1:
            raise RuntimeError("production_settings has no row 1")
        await db.commit()

        await change_kiosk_password(db, "", tablet_password, director)
        return {
            "battery": battery.id,
            "free": FREE_TABLE[0],
            "seated": SEATED_TABLE[0],
            "person": assembler.full_name,
        }


def main() -> int:
    if not (DATABASE_URL or "").rsplit("/", 1)[-1].endswith("_pg5b"):
        sys.stderr.write("[PG5B STAND] refused: DATABASE_URL does not name a *_pg5b database\n")
        return 1
    if len(sys.argv) != 2 or len(sys.argv[1]) < 8:
        sys.stderr.write("[PG5B STAND] usage: stand_seed.py <tablet-password, 8+ chars>\n")
        return 1
    state = asyncio.run(seed(sys.argv[1]))
    print(f"{MARKER} {json.dumps(state, ensure_ascii=False)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
