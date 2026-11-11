"""«Огляд»'s two count reads: a session with `view_all_logs`, and no names.

Until «M2-31» (11.11.2026) these were `/api/v1/public/production-today` and
`/api/v1/public/quality/today` -- sessionless, for the shop-floor TV. The TV was
retired with «Р-27b», and their one reader left is «Огляд» inside the panel,
so they moved under `/api/v1/director/` behind that page's right. The payloads
did not change: bare counts, asserted by their keys and by what they must NOT
contain -- a worker's name, a card's article, a serial.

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
from services import defect_service

pytestmark = pytest.mark.db

URL = "/api/v1/director/production-today"
QUALITY_URL = "/api/v1/director/quality-today"
READS = (URL, QUALITY_URL)


@pytest_asyncio.fixture(autouse=True)
async def leave_redis_disconnected():
    """Hand the next file a pool with nothing live in it.

    The session check dials the module-level Redis pool on the test's own event
    loop, which closes with the test. A connection left in the pool made the
    next file that drops the pool (test_role_changes.py) raise «Event loop is
    closed» in its own fixture. The test_worker_journal.py remedy, best-effort
    as in test_worker_sessions.py.
    """
    yield
    with contextlib.suppress(RuntimeError):
        await redis_client.connection_pool.disconnect()


@pytest_asyncio.fixture
async def director_headers(make_worker, auth_cookie):
    return auth_cookie(await make_worker("super_admin"))


@pytest.mark.parametrize("url", READS)
async def test_without_a_session_the_reads_answer_401(client, url):
    """The one thing «M2-31» is for: no count of the floor without a session."""
    resp = await client.get(url)

    assert resp.status_code == 401


@pytest.mark.parametrize("url", READS)
async def test_a_session_without_view_all_logs_is_refused(client, make_worker, auth_cookie, url):
    worker = await make_worker("worker")

    resp = await client.get(url, headers=auth_cookie(worker))

    assert resp.status_code == 403


async def test_quality_today_answers_the_same_three_figures(db, client, director_headers):
    resp = await client.get(QUALITY_URL, headers=director_headers)

    assert resp.status_code == 200
    assert resp.json() == {
        "status": "success",
        "data": await defect_service.today_quality_totals(db),
    }


async def test_todays_counts_are_aggregates_and_carry_no_names(
    db, client, make_worker, director_headers
):
    before = (await client.get(URL, headers=director_headers)).json()["data"]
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

    resp = await client.get(URL, headers=director_headers)

    assert resp.status_code == 200
    after = resp.json()["data"]
    # The first tile came off the wall with «П-0» (19.09.2026), when it counted
    # printed labels under the word «Зібрано», and came back with «П-1»
    # (20.09.2026) counting the assembly scan it was always named for.
    assert set(after) == {"assembled", "welded", "soldered", "ready"}
    # Every value a bare count: a later field that nested rows would carry
    # names or serials, and must fail here before it reaches «Огляд».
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
