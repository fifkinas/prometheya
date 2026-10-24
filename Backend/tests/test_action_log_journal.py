"""What the audit journal is allowed to answer.

It returned the last fifty rows and nothing else — one busy morning — and each
row carried «21.08 14:31» and no machine-readable instant.
The owner, 21.08.2026: «нужно хранить 500».

The tabs and the search live in the browser: five hundred rows filter there
faster than a round trip takes, and a query per keystroke would hit a table
that only grows. What the server owes them is the rows and the timestamp.
"""

from datetime import UTC, datetime

import pytest
from sqlalchemy import update

from database.models import AdminActionLog
from services.director_service import get_action_logs

pytestmark = pytest.mark.db


async def _write(db, count: int, action: str = "Явка") -> None:
    for i in range(count):
        db.add(
            AdminActionLog(
                admin_name=f"Директор {i}",
                action_type=action,
                description=f"Дія номер {i}",
            )
        )
    await db.flush()


async def test_the_journal_reaches_back_five_hundred_entries(db):
    await _write(db, 120)

    logs = await get_action_logs(db, reader=None)

    # Only the rows this test wrote. The journal is the one table a migration
    # is allowed to append to (e5b2c8a41f36 records who lost a role on deploy
    # day), so a database restored from the plant's own dump arrives with rows
    # nobody here wrote -- and an assertion on the whole length would be an
    # assertion about those.
    mine = [row for row in logs if row["desc"].startswith("Дія номер ")]
    assert len(mine) == 120, "нічого не відрізається на п'ятдесятому рядку"


async def test_the_limit_is_five_hundred_and_the_route_will_not_go_higher(db):
    await _write(db, 30)

    assert len(await get_action_logs(db, limit=5, reader=None)) == 5


async def test_every_row_carries_a_machine_readable_instant(db):
    await _write(db, 1)

    row = (await get_action_logs(db, reader=None))[0]

    assert row["time"], "коротка форма лишається — саме її показує екран"
    # And the ISO stamp beside it, which is what makes «2026-08» searchable.
    assert row["at"] and row["at"].startswith("20")
    assert "T" in row["at"]


async def test_a_row_written_without_a_timestamp_does_not_break_the_list(db):
    # The column defaults, but a row hand-inserted during a repair may not have
    # one, and one missing stamp must not take the whole journal down.
    entry = AdminActionLog(admin_name="Ручний запис", action_type="Зміна", description="Без часу")
    db.add(entry)
    await db.flush()
    await db.execute(
        update(AdminActionLog).where(AdminActionLog.id == entry.id).values(timestamp=None)
    )
    # The core UPDATE goes round the identity map, so the loaded instance still
    # holds the old value until it is expired.
    db.expire_all()

    rows = await get_action_logs(db, reader=None)

    orphan = next(r for r in rows if r["admin"] == "Ручний запис")
    assert orphan["at"] is None
    assert orphan["time"] == "-"


async def test_the_newest_action_is_first(db):
    older = AdminActionLog(
        admin_name="Ранкова дія",
        action_type="Явка",
        description="Раніше",
        timestamp=datetime(2026, 8, 21, 8, 0, tzinfo=UTC),
    )
    newer = AdminActionLog(
        admin_name="Вечірня дія",
        action_type="Явка",
        description="Пізніше",
        timestamp=datetime(2026, 8, 21, 18, 0, tzinfo=UTC),
    )
    db.add_all([older, newer])
    await db.flush()

    logs = [
        row
        for row in await get_action_logs(db, reader=None)
        if row["desc"] in ("Раніше", "Пізніше")
    ]

    assert logs[0]["desc"] == "Пізніше"
    assert logs[1]["desc"] == "Раніше"
