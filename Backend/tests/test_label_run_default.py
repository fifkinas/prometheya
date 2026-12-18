"""How many labels a run by order offers first («ДР-7», plan P-176 D5).

The confirm card of a run by order opened with the order's remainder held to
200: an order with thousands left offered 200 labels at once. Now a
plant-wide number, 10 unless somebody with MANAGE_SYSTEM changes it on
«Принтери та формати», rides inside the station's orders. What would go wrong
without each rule:

- a number outside 1..200 would reach the column, and a field opening with 0
  or 500 is a run nobody meant;
- a write that bypasses the service would land anyway without the CHECK, and
  without its sentence the person would read the constraint's name;
- a group leader with only MANAGE_PRINTERS could change a plant-wide number;
- the station would need a request of its own for the number, and open with
  something else until it came back.
"""

import pytest
from sqlalchemy import text as sa_text
from sqlalchemy.exc import IntegrityError

from database.models import AdminActionLog
from main import CONSTRAINT_MESSAGES
from services import order_reads, production_service

pytestmark = pytest.mark.db

API = "/api/v1/admin/label-run-default"


@pytest.fixture
async def default_back(db):
    """The settings row is the plant's one row: put it back whatever a test does."""
    before = (await production_service.ensure_settings(db)).label_run_default_quantity
    yield
    settings = await production_service.ensure_settings(db)
    settings.label_run_default_quantity = before
    await db.commit()


async def test_the_default_is_ten_and_rides_inside_the_station_orders(db, default_back):
    settings = await production_service.ensure_settings(db)
    assert settings.label_run_default_quantity == 10
    answer = await order_reads.station_orders(db)
    assert answer["label_run_default_quantity"] == 10


async def test_the_check_refuses_outside_one_to_two_hundred_with_its_sentence(db):
    await production_service.ensure_settings(db)
    for bad in (0, 201):
        with pytest.raises(IntegrityError) as caught:
            async with db.begin_nested():
                await db.execute(
                    sa_text("UPDATE production_settings SET label_run_default_quantity = :n"),
                    {"n": bad},
                )
        assert "ck_production_settings_label_run_default_quantity" in str(caught.value)
    assert CONSTRAINT_MESSAGES["ck_production_settings_label_run_default_quantity"] == (
        "Кількість етикеток спочатку - від 1 до 200."
    )


async def test_manage_system_sets_it_journaled_and_the_station_reads_it(
    db, client, make_worker, auth_cookie, default_back
):
    boss = auth_cookie(await make_worker(role="super_admin", tg_chat_id="7100001"))
    resp = await client.put(API, json={"quantity": 50}, headers=boss)
    assert resp.status_code == 200, resp.text
    assert resp.json()["data"] == {"quantity": 50}
    assert (await client.get(API, headers=boss)).json()["data"] == {"quantity": 50}
    assert (await order_reads.station_orders(db))["label_run_default_quantity"] == 50
    lines = (
        (
            await db.execute(
                sa_text(
                    "SELECT description FROM admin_action_logs "
                    "WHERE description LIKE 'Кількість етикеток спочатку%'"
                )
            )
        )
        .scalars()
        .all()
    )
    assert lines == ["Кількість етикеток спочатку: 10 → 50"]
    assert AdminActionLog.__tablename__ == "admin_action_logs"


async def test_a_number_out_of_range_is_refused_in_ukrainian_and_nothing_changes(
    db, client, make_worker, auth_cookie, default_back
):
    boss = auth_cookie(await make_worker(role="super_admin", tg_chat_id="7100002"))
    for bad in (0, 201, -5):
        resp = await client.put(API, json={"quantity": bad}, headers=boss)
        assert resp.status_code in (400, 422), resp.text
        assert "Кількість етикеток спочатку - від 1 до 200." in resp.text
    assert (await production_service.ensure_settings(db)).label_run_default_quantity == 10


async def test_without_manage_system_the_number_cannot_be_changed(
    db, client, make_worker, auth_cookie, default_back
):
    worker = auth_cookie(await make_worker(role="worker"))
    assert (await client.put(API, json={"quantity": 20}, headers=worker)).status_code == 403
    assert (await client.get(API, headers=worker)).status_code == 403
    assert (await production_service.ensure_settings(db)).label_run_default_quantity == 10
