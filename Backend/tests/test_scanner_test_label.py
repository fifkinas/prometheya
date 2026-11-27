"""The printer's test label answers «Сканер працює» («Р-27p», P-163 D4, 26.11.2026).

`0000000000` is the diagnostic label the printers print (`printer_service.
TEST_UNIT_SERIAL`). Scanned at a table it used to be a refusal like any other:
a 404, a Redis counter, a kept `scan_refusals` row and a step of the refusal
streak -- three test scans at a fresh table paged the foremen. Now the scan
door answers it before the holder and stage rules with a 200 `diagnostic` and
writes nothing; every other unknown serial still refuses and still counts.
"""

import contextlib
import uuid
from datetime import timedelta

import pytest
import pytest_asyncio
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

import services.production_service as production
from core.redis_client import redis_client
from core.security import create_kiosk_token
from core.serials import ALL_ZERO_SERIAL, mint_serial
from core.timeutils import now_kyiv
from database.models import ScanRefusal, StageEvent, Workplace, WorkplaceBinding
from services import scan_refusals
from services.ws_manager import manager

pytestmark = pytest.mark.db

SCAN = "/api/v1/production/scan"
TEST_RESULT = "/api/v1/production/test-result"
KIOSK_PASSWORD = "тестова-етикетка"


@pytest.fixture(autouse=True)
def quiet_topics(monkeypatch):
    async def swallow(topic: str, reason: str) -> None:
        return None

    monkeypatch.setattr(manager, "notify_topic", swallow)


@pytest.fixture(autouse=True)
def kiosk_password(monkeypatch):
    monkeypatch.setenv("TABLET_KIOSK_PASSWORD", KIOSK_PASSWORD)


@pytest.fixture(autouse=True)
def kept_on_this_connection(db, monkeypatch):
    """`scan_refusals.keep` writes in a session of its own; here, on the test's connection."""

    @contextlib.asynccontextmanager
    async def same_connection():
        session = AsyncSession(
            bind=db.bind, expire_on_commit=False, join_transaction_mode="create_savepoint"
        )
        try:
            yield session
        finally:
            await session.close()

    monkeypatch.setattr(scan_refusals, "open_session", same_connection)


@pytest_asyncio.fixture(autouse=True)
async def clean_counts():
    async def wipe() -> None:
        for prefix in ("scan_refusals:*", "rl:production_scan*", "refusal_streak:*"):
            async for key in redis_client.scan_iter(prefix):
                await redis_client.delete(key)

    await wipe()
    yield
    await wipe()


def station() -> dict:
    return {"Cookie": f"kiosk_token={create_kiosk_token()}"}


async def make_workplace(db, kind: str | None = "assembly") -> Workplace:
    workplace = Workplace(
        code=f"tl_{uuid.uuid4().hex[:10]}",
        station_kind=kind,
        label_uk=f"Стіл {uuid.uuid4().hex[:4]}",
    )
    db.add(workplace)
    await db.flush()
    return workplace


async def refusal_rows(db, workplace: Workplace) -> int:
    return (
        await db.execute(
            select(func.count())
            .select_from(ScanRefusal)
            .where(ScanRefusal.workplace_id == workplace.id)
        )
    ).scalar_one()


async def counter_keys(code: str) -> list[str]:
    return [key async for key in redis_client.scan_iter(f"scan_refusals:*{code}*")]


def assert_scanner_works(response) -> None:
    assert response.status_code == 200, response.text
    assert response.json()["data"] == {"diagnostic": True, "detail": production.SCANNER_WORKS}


async def test_the_test_label_at_a_seated_table_says_the_scanner_works_and_writes_nothing(
    client, db, make_worker, quality_checks_scheduled
):
    table = await make_workplace(db, "welding")
    holder = await make_worker("worker", specialization="welder")
    db.add(WorkplaceBinding(workplace_id=table.id, worker_id=holder.id, bound_at=now_kyiv()))
    await db.commit()

    for _ in range(3):
        answer = await client.post(
            SCAN, json={"serial": ALL_ZERO_SERIAL, "workplace_code": table.code}, headers=station()
        )
        assert_scanner_works(answer)

    events = (
        await db.execute(
            select(func.count()).select_from(StageEvent).where(StageEvent.workplace_id == table.id)
        )
    ).scalar_one()
    assert events == 0
    assert await refusal_rows(db, table) == 0
    assert await counter_keys(table.code) == []
    # Three in a row used to page the foremen; nothing is even scheduled now.
    assert quality_checks_scheduled == []


async def test_the_test_label_answers_at_a_free_table_with_no_stage(client, db):
    # Nobody seated and no stage: before «Р-27p» the no-stage sentence came
    # first. A table being set up is exactly where a scanner is tested.
    table = await make_workplace(db, None)
    await db.commit()

    answer = await client.post(
        SCAN,
        json={"serial": f" {ALL_ZERO_SERIAL}\n", "workplace_code": table.code},
        headers=station(),
    )

    assert_scanner_works(answer)
    assert await refusal_rows(db, table) == 0
    assert await counter_keys(table.code) == []


async def test_a_handheld_scan_and_a_replayed_queued_one_get_the_same_answer(client, db):
    # There is no phone scan route today (the phone mints and reprints, never
    # scans), so the other paths into `record_scan` are these two: the
    # handheld source and a scan the station kept through an outage.
    table = await make_workplace(db, "assembly")
    await db.commit()
    beep = str(uuid.uuid4())
    at = (now_kyiv() - timedelta(minutes=2)).isoformat()

    handheld = await client.post(
        SCAN,
        json={"serial": ALL_ZERO_SERIAL, "workplace_code": table.code, "source": "handheld"},
        headers=station(),
    )
    replayed = await client.post(
        SCAN,
        json={
            "serial": ALL_ZERO_SERIAL,
            "workplace_code": table.code,
            "client_id": beep,
            "scanned_at": at,
            "sent_at": now_kyiv().isoformat(),
        },
        headers=station(),
    )

    assert_scanner_works(handheld)
    assert_scanner_works(replayed)
    assert await refusal_rows(db, table) == 0


async def test_any_other_unknown_serial_still_refuses_and_still_counts(
    client, db, quality_checks_scheduled
):
    table = await make_workplace(db, "welding")
    await db.commit()
    stranger = mint_serial(987_654_321)

    answer = await client.post(
        SCAN, json={"serial": stranger, "workplace_code": table.code}, headers=station()
    )

    assert answer.status_code == 404, answer.text
    assert answer.json()["detail"] == production.UNKNOWN_SERIAL.format(serial=stranger)
    assert await refusal_rows(db, table) == 1
    assert (await scan_refusals.read([table.code]))[table.code]["by_reason"] == {"label": 1}
    assert quality_checks_scheduled == [("streak", table.id)]


async def test_a_verdict_on_the_test_label_keeps_its_refusal(client, db):
    # A test result on a test label is a mistake worth a sentence (P-163 D4).
    table = await make_workplace(db, "testing")
    await db.commit()

    answer = await client.post(
        TEST_RESULT,
        json={"serial": ALL_ZERO_SERIAL, "workplace_code": table.code, "verdict": "ok"},
        headers=station(),
    )

    assert answer.status_code == 404, answer.text
    assert await refusal_rows(db, table) == 1


async def test_a_switched_off_table_still_refuses_the_test_label(client, db):
    table = await make_workplace(db, "assembly")
    table.is_active = False
    await db.commit()

    answer = await client.post(
        SCAN, json={"serial": ALL_ZERO_SERIAL, "workplace_code": table.code}, headers=station()
    )

    assert answer.status_code == 409, answer.text
    assert answer.json()["detail"] == production.INACTIVE_WORKPLACE.format(label=table.label_uk)
