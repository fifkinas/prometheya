"""The floors under the model queue («Р-25»): `catalog_media_jobs` and what left `catalog_media`.

The routes and the worker never write a row these refuse; the constraints are
there for every other writer — a hand-run script, a half-finished migration —
and each one is checked here against the database the migration built, not
against the model's declaration of it. That every name has a sentence is
`test_schema_contract.py`'s business; that the sentences are the ones the
plan gave is pinned below.
"""

import uuid
from datetime import UTC, datetime

import pytest
from sqlalchemy import text as sa_text
from sqlalchemy.exc import IntegrityError

from database.models import BatteryCell, BatteryConfig, CatalogMediaJob
from main import CONSTRAINT_MESSAGES

pytestmark = pytest.mark.db

DIGEST = "a" * 64


@pytest.fixture
async def a_cell(db) -> BatteryCell:
    row = BatteryCell(code=f"J{uuid.uuid4().hex[:6].upper()}", form_factor="21700")
    db.add(row)
    await db.flush()
    return row


def a_job(**overrides) -> CatalogMediaJob:
    values = {"status": "queued", "size_in": 1024, "original_name": "pack.glb"}
    values.update(overrides)
    return CatalogMediaJob(**values)


async def refused(db, constraint: str, job: CatalogMediaJob) -> None:
    with pytest.raises(IntegrityError, match=constraint):
        async with db.begin_nested():
            db.add(job)
            await db.flush()


async def test_a_job_belongs_to_exactly_one_card(db, a_cell):
    battery = BatteryConfig(name=f"PRO-6S3P-21700-50S-{uuid.uuid4().hex[:4].upper()}")
    db.add(battery)
    await db.flush()

    await refused(db, "ck_catalog_media_jobs_one_owner", a_job())
    await refused(
        db, "ck_catalog_media_jobs_one_owner", a_job(cell_id=a_cell.id, battery_id=battery.id)
    )


async def test_the_status_is_one_of_four(db, a_cell):
    await refused(db, "ck_catalog_media_jobs_status", a_job(cell_id=a_cell.id, status="confirmed"))


async def test_an_upload_has_bytes(db, a_cell):
    await refused(db, "ck_catalog_media_jobs_size_in", a_job(cell_id=a_cell.id, size_in=0))


async def test_only_a_ready_job_carries_a_result_and_it_carries_all_of_it(db, a_cell):
    now = datetime.now(UTC)
    whole = {"content": b"\x1f\x8b", "sha256": DIGEST, "byte_size": 2}

    await refused(
        db,
        "ck_catalog_media_jobs_result",
        a_job(cell_id=a_cell.id, status="ready", finished_at=now),
    )
    await refused(db, "ck_catalog_media_jobs_result", a_job(cell_id=a_cell.id, **whole))
    await refused(
        db,
        "ck_catalog_media_jobs_result",
        a_job(cell_id=a_cell.id, status="ready", finished_at=now, content=b"\x1f\x8b", byte_size=2),
    )


async def test_finished_means_ready_or_failed(db, a_cell):
    now = datetime.now(UTC)

    await refused(db, "ck_catalog_media_jobs_finished", a_job(cell_id=a_cell.id, finished_at=now))
    await refused(db, "ck_catalog_media_jobs_finished", a_job(cell_id=a_cell.id, status="failed"))


async def test_one_job_per_card(db, a_cell):
    db.add(a_job(cell_id=a_cell.id))
    await db.flush()

    await refused(db, "uq_catalog_media_jobs_cell", a_job(cell_id=a_cell.id))


async def test_a_well_formed_job_in_every_state_is_accepted(db):
    now = datetime.now(UTC)
    states = [
        {"status": "queued"},
        {"status": "processing", "started_at": now, "attempts": 1},
        {
            "status": "ready",
            "started_at": now,
            "finished_at": now,
            "content": b"\x1f\x8b",
            "sha256": DIGEST,
            "byte_size": 2,
        },
        {"status": "failed", "started_at": now, "finished_at": now, "report": {"refusal": "…"}},
    ]
    for state in states:
        cell = BatteryCell(code=f"J{uuid.uuid4().hex[:6].upper()}", form_factor="21700")
        db.add(cell)
        await db.flush()
        db.add(a_job(cell_id=cell.id, **state))
        await db.flush()


async def test_catalog_media_lost_its_status_and_kept_the_confirmation_pair(db):
    columns = set(
        (
            await db.execute(
                sa_text(
                    "SELECT column_name FROM information_schema.columns "
                    "WHERE table_name = 'catalog_media'"
                )
            )
        ).scalars()
    )
    checks = dict(
        (
            await db.execute(
                sa_text(
                    "SELECT conname, pg_get_constraintdef(oid) FROM pg_constraint "
                    "WHERE conrelid = 'catalog_media'::regclass AND contype = 'c'"
                )
            )
        ).all()
    )

    assert "status" not in columns
    assert {"confirmed_at", "confirmed_by_name"} <= columns
    assert "ck_catalog_media_status" not in checks
    assert "status" not in checks["ck_catalog_media_confirmed"]


def test_the_sentences_are_the_plans():
    same_card = (
        "Для цієї картки вже є модель у черзі або на підтвердженні - "
        "спершу підтвердіть або видаліть її"
    )

    assert CONSTRAINT_MESSAGES["ck_catalog_media_jobs_status"] == (
        "Стан завдання - queued, processing, ready або failed"
    )
    assert CONSTRAINT_MESSAGES["ck_catalog_media_jobs_result"] == (
        "Готове завдання має результат, інші - ні"
    )
    for owner in ("battery", "cell", "material"):
        assert CONSTRAINT_MESSAGES[f"uq_catalog_media_jobs_{owner}"] == same_card
    assert "ck_catalog_media_status" not in CONSTRAINT_MESSAGES
