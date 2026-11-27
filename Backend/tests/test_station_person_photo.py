"""The free table's planned person («Р-27n», P-165 D3-D4).

The plan block names each planned person's post, and a station may read the
photo of a person only while that person is in today's plan for THIS table or
seated at it -- everything else is the same 404. Names are made up.
"""

from __future__ import annotations

import uuid
from datetime import timedelta

import pytest
import pytest_asyncio
from sqlalchemy import select

import services.production_service as production
from core.redis_client import redis_client
from core.security import create_kiosk_token
from core.timeutils import now_kyiv, today_kyiv
from database.models import CanvasDocument, WorkerPhoto, Workplace, WorkplaceBinding
from services import day_plan
from services.ws_manager import manager

pytestmark = pytest.mark.db

KIOSK_PASSWORD = "фото-тест"
FULL = b"\xff\xd8full-jpeg"
THUMB = b"\xff\xd8thumb-jpeg"


@pytest.fixture(autouse=True)
def quiet_topics(monkeypatch):
    async def swallow(topic: str, reason: str) -> None:
        return None

    monkeypatch.setattr(manager, "notify_topic", swallow)


@pytest.fixture(autouse=True)
def kiosk_password(monkeypatch):
    monkeypatch.setenv("TABLET_KIOSK_PASSWORD", KIOSK_PASSWORD)


@pytest_asyncio.fixture(autouse=True)
async def clean_plan_cache():
    """The rule cache lives in Redis, which no rollback reaches."""
    async for key in redis_client.scan_iter("day_plan:*"):
        await redis_client.delete(key)
    yield
    async for key in redis_client.scan_iter("day_plan:*"):
        await redis_client.delete(key)


async def make_table(db) -> Workplace:
    workplace = Workplace(
        code=f"f_{uuid.uuid4().hex[:10]}",
        station_kind="welding",
        label_uk=f"Стіл {uuid.uuid4().hex[:4]}",
        is_active=True,
    )
    db.add(workplace)
    await db.flush()
    return workplace


def card(workplace: Workplace, people=(), note: str | None = None) -> dict:
    return {
        "id": f"wp-{workplace.id}",
        "kind": "workplace",
        "x": 0,
        "y": 0,
        "w": 200,
        "h": 200,
        "z": 1,
        "payload": {
            "workplace_id": workplace.id,
            "people": [p.id for p in people],
            "posts": [],
            "note": note,
        },
    }


async def write_plan(db, key: str, items: list[dict], saved_by: str | None = None) -> None:
    row = (
        await db.execute(select(CanvasDocument).where(CanvasDocument.doc_key == key))
    ).scalar_one_or_none()
    if row is None:
        db.add(
            CanvasDocument(
                doc_key=key,
                items=items,
                version=1,
                updated_at=now_kyiv(),
                updated_by_name=saved_by,
            )
        )
    else:
        row.items = items
        row.updated_by_name = saved_by
        row.version += 1
    await db.flush()
    await day_plan.drop_cache()


async def with_photo(db, worker_id: int, version: int = 3) -> None:
    db.add(WorkerPhoto(worker_id=worker_id, full=FULL, thumb=THUMB, version=version))
    await db.flush()


def photo_url(table: Workplace, worker_id: int, size: str = "full") -> str:
    return f"/api/v1/production/station/{table.code}/people/{worker_id}/photo?size={size}&v=3"


def station(table: Workplace | None = None) -> dict:
    token = create_kiosk_token(table=table.code if table else None)
    return {"Cookie": f"kiosk_token={token}"}


# --------------------------------------------------------------------------
# The plan block
# --------------------------------------------------------------------------


async def test_the_plan_block_carries_each_person_s_post(db, make_worker):
    welder = await make_worker("worker", full_name="Тестенко Петро", specialization="welder")
    bare = await make_worker("worker", full_name="Пробний Олег", specialization=None)
    table = await make_table(db)
    await with_photo(db, welder.id, version=5)
    await write_plan(db, day_plan.day_key(today_kyiv()), [card(table, [welder, bare])])

    block = await day_plan.plan_block(db, table.id, today_kyiv())

    assert block is not None
    assert block["people"] == [
        {
            "worker_id": welder.id,
            "full_name": "Тестенко Петро",
            "post_label": "Зварник",
            "photo_version": 5,
        },
        {
            "worker_id": bare.id,
            "full_name": "Пробний Олег",
            "post_label": None,
            "photo_version": None,
        },
    ]


async def test_seated_by_names_a_visible_saver_of_today_s_own_plan(db, make_worker):
    planned = await make_worker("worker")
    saver = await make_worker("shift_lead", full_name="Зразковий Майстер")
    table = await make_table(db)
    await write_plan(
        db, day_plan.day_key(today_kyiv()), [card(table, [planned])], saved_by=saver.full_name
    )

    block = await day_plan.plan_block(db, table.id, today_kyiv())

    assert block is not None
    assert block["seated_by"] == "Зразковий Майстер"


async def test_seated_by_stays_silent_for_a_hidden_saver_and_the_standing_plan(db, make_worker):
    planned = await make_worker("worker")
    hidden = await make_worker("shift_lead", full_name="Прихований Майстер", is_hidden=True)
    table = await make_table(db)
    await write_plan(
        db, day_plan.day_key(today_kyiv()), [card(table, [planned])], saved_by=hidden.full_name
    )
    block = await day_plan.plan_block(db, table.id, today_kyiv())
    assert block is not None
    assert block["seated_by"] is None

    other = await make_table(db)
    await write_plan(db, day_plan.DEFAULT_KEY, [card(other, [planned])], saved_by="Будь-хто")
    standing = await day_plan.plan_block(db, other.id, today_kyiv() + timedelta(days=30))
    assert standing is not None
    assert standing["seated_by"] is None


# --------------------------------------------------------------------------
# The kiosk photo read
# --------------------------------------------------------------------------


async def test_today_s_planned_person_of_this_table_is_shown(client, db, make_worker):
    person = await make_worker("worker")
    table = await make_table(db)
    await with_photo(db, person.id)
    await write_plan(db, day_plan.day_key(today_kyiv()), [card(table, [person])])

    answer = await client.get(photo_url(table, person.id), headers=station(table))

    assert answer.status_code == 200, answer.text
    assert answer.content == FULL
    assert answer.headers["content-type"] == "image/jpeg"
    assert answer.headers["cache-control"] == "private, max-age=43200"

    thumb = await client.get(photo_url(table, person.id, "thumb"), headers=station(table))
    assert thumb.content == THUMB


async def test_the_person_seated_here_is_shown_without_a_plan(client, db, make_worker):
    person = await make_worker("worker")
    table = await make_table(db)
    await with_photo(db, person.id)
    db.add(WorkplaceBinding(workplace_id=table.id, worker_id=person.id, bound_at=now_kyiv()))
    await db.flush()

    answer = await client.get(photo_url(table, person.id), headers=station(table))

    assert answer.status_code == 200, answer.text


async def test_another_table_s_person_is_a_404(client, db, make_worker):
    person = await make_worker("worker")
    here, there = await make_table(db), await make_table(db)
    await with_photo(db, person.id)
    await write_plan(db, day_plan.day_key(today_kyiv()), [card(here), card(there, [person])])

    answer = await client.get(photo_url(here, person.id), headers=station(here))

    assert answer.status_code == 404
    assert answer.json()["detail"] == production.NO_STATION_PHOTO


async def test_yesterday_s_plan_is_a_404(client, db, make_worker):
    person = await make_worker("worker")
    table = await make_table(db)
    await with_photo(db, person.id)
    yesterday = today_kyiv() - timedelta(days=1)
    await write_plan(db, day_plan.day_key(yesterday), [card(table, [person])])

    answer = await client.get(photo_url(table, person.id), headers=station(table))

    assert answer.status_code == 404


async def test_a_hidden_person_is_a_404_even_when_planned(client, db, make_worker):
    person = await make_worker("worker", is_hidden=True)
    table = await make_table(db)
    await with_photo(db, person.id)
    await write_plan(db, day_plan.day_key(today_kyiv()), [card(table, [person])])

    answer = await client.get(photo_url(table, person.id), headers=station(table))

    assert answer.status_code == 404
    # Not named either: a card naming only a hidden person reserves nothing,
    # so the table has no plan block at all.
    assert await day_plan.plan_block(db, table.id, today_kyiv()) is None


async def test_a_cookie_bound_to_another_table_is_a_404(client, db, make_worker):
    person = await make_worker("worker")
    table, elsewhere = await make_table(db), await make_table(db)
    await with_photo(db, person.id)
    await write_plan(db, day_plan.day_key(today_kyiv()), [card(table, [person])])

    answer = await client.get(photo_url(table, person.id), headers=station(elsewhere))

    assert answer.status_code == 404


async def test_a_claimless_kiosk_cookie_is_a_404_even_where_the_person_is_planned(
    client, db, make_worker
):
    # The wall tablet's cookie, or one minted before «СК-28», names no table:
    # it fails closed, while a cookie bound to this table still gets the photo.
    person = await make_worker("worker")
    table = await make_table(db)
    await with_photo(db, person.id)
    await write_plan(db, day_plan.day_key(today_kyiv()), [card(table, [person])])

    claimless = await client.get(photo_url(table, person.id), headers=station())
    bound = await client.get(photo_url(table, person.id), headers=station(table))

    assert claimless.status_code == 404
    assert claimless.json()["detail"] == production.NO_STATION_PHOTO
    assert bound.status_code == 200, bound.text
    assert bound.content == FULL


async def test_a_planned_person_without_a_photo_is_the_same_404(client, db, make_worker):
    person = await make_worker("worker")
    table = await make_table(db)
    await write_plan(db, day_plan.day_key(today_kyiv()), [card(table, [person])])

    answer = await client.get(photo_url(table, person.id), headers=station(table))

    assert answer.status_code == 404
    assert answer.json()["detail"] == production.NO_STATION_PHOTO


async def test_without_a_kiosk_cookie_the_station_gate_refuses(client, db, make_worker):
    person = await make_worker("worker")
    table = await make_table(db)
    await with_photo(db, person.id)
    await write_plan(db, day_plan.day_key(today_kyiv()), [card(table, [person])])

    answer = await client.get(photo_url(table, person.id))

    assert answer.status_code in (401, 403)
