"""The TV's production row is three counts and nothing that names anybody (batch «З», «З-8»).

`/api/v1/public/*` has no session: the screen hangs in a public place and the
route is reachable through the public name. So the answer is asserted by its
keys and by what it must NOT contain — a worker's name, a card's article, a
serial.

Three and not four since «П-0» (19.09.2026): the row had a «Зібрано» tile that
counted labels minted, and a wall the whole shop reads must not show printed
paper as output. The three units below still stand at `welded`, `soldered` and
`ready` and must move only the stages their events name.
"""

import contextlib
import uuid

import pytest
import pytest_asyncio
from sqlalchemy import text

from core.redis_client import redis_client
from core.serials import mint_serial
from database.models import BatteryConfig, BatteryUnit, StageEvent

pytestmark = pytest.mark.db

URL = "/api/v1/public/production-today"


@pytest_asyncio.fixture(autouse=True)
async def leave_redis_disconnected():
    """Hand the next file a pool with nothing live in it.

    The route goes through the `public_read` limiter, so every test here dials
    the module-level Redis pool on its own event loop, which closes with the
    test. A connection left in the pool made the next file that drops the pool
    (test_role_changes.py) raise «Event loop is closed» in its own fixture. The
    test_worker_journal.py remedy, best-effort as in test_worker_sessions.py.
    """
    yield
    with contextlib.suppress(RuntimeError):
        await redis_client.connection_pool.disconnect()


async def test_todays_counts_are_aggregates_and_carry_no_names(db, client, make_worker):
    before = (await client.get(URL)).json()["data"]
    worker = await make_worker(full_name=f"Свідок Невидимий {uuid.uuid4().hex[:6]}")
    card = BatteryConfig(name=f"PRO-TV-{uuid.uuid4().hex[:8]}", norm=1)
    db.add(card)
    await db.flush()
    units = []
    for stage in ("assembled", "welded", "soldered", "ready"):
        n = (await db.execute(text("SELECT nextval('battery_unit_serial_seq')"))).scalar_one()
        units.append(BatteryUnit(serial=mint_serial(n), battery_id=card.id, current_stage=stage))
    db.add_all(units)
    await db.flush()
    db.add_all(
        StageEvent(unit_id=unit.id, stage=stage, worker_id=worker.id, source="station")
        for unit, stage in zip(units, ("assembled", "welded", "soldered", "tested_ok"), strict=True)
    )
    await db.flush()

    resp = await client.get(URL)

    assert resp.status_code == 200
    after = resp.json()["data"]
    # The first tile came off the wall with «П-0» (19.09.2026), when it counted
    # printed labels under the word «Зібрано», and came back with «П-1»
    # (20.09.2026) counting the assembly scan it was always named for.
    assert set(after) == {"assembled", "welded", "soldered", "ready"}
    # Every value a bare count: a later field that nested rows would carry
    # names or serials, and must fail here before it reaches the TV.
    assert all(type(value) is int for value in after.values())
    assert {key: after[key] - before[key] for key in after} == {
        "assembled": 1,
        "welded": 1,
        "soldered": 1,
        "ready": 1,
    }
    body = resp.text
    assert worker.full_name not in body
    assert card.name not in body
    assert all(unit.serial not in body for unit in units)
