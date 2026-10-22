"""The schema «У-M» lays down for the orders from Dnipro (e5b8c2f7a931).

Nothing writes these tables yet -- «У-1» and «У-2» do -- so what is pinned
here is the floor the service will stand on: the partner's post seeded the way
the plan describes it, the key to it held by «Програміст» alone, and every
rule the order form will never send refused by the database with the
constraint the sentence in `CONSTRAINT_MESSAGES` is keyed on.
"""

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from main import CONSTRAINT_MESSAGES

pytestmark = [pytest.mark.asyncio, pytest.mark.db]


async def _refusal(db, sql: str, params: dict | None = None) -> str | None:
    with pytest.raises(IntegrityError) as caught:
        async with db.begin_nested():
            await db.execute(text(sql), params or {})
    diag = getattr(caught.value.orig, "diag", None)
    return getattr(diag, "constraint_name", None)


async def _one(db, sql: str, params: dict | None = None):
    return (await db.execute(text(sql), params or {})).scalar_one()


async def _battery(db, name: str) -> int:
    return await _one(
        db, "INSERT INTO battery_configs (name, norm) VALUES (:n, 1) RETURNING id", {"n": name}
    )


async def _order(db, number: str) -> int:
    return await _one(
        db,
        "INSERT INTO production_orders (order_number, customer) "
        "VALUES (:n, 'ТОВ «Тест»') RETURNING id",
        {"n": number},
    )


# ---------------------------------------------------------------------------
# The partner's post («У-1»)
# ---------------------------------------------------------------------------


async def test_the_partner_post_is_seeded_external_with_two_rights(db):
    bundle = await _one(
        db, "SELECT default_role_code FROM specializations WHERE code = 'order_manager'"
    )
    spec_id = await _one(db, "SELECT id FROM specializations WHERE code = 'order_manager'")
    assert bundle == f"post_{spec_id}"
    row = (
        await db.execute(
            text(
                "SELECT rank, is_management, long_session, is_post_base, is_external, "
                "is_builtin, control_panel_sections FROM roles WHERE code = :c"
            ),
            {"c": bundle},
        )
    ).one()
    assert row.rank == 0
    assert row.is_management and row.long_session and row.is_post_base
    assert row.is_external and not row.is_builtin
    assert list(row.control_panel_sections) == ["orders"]
    rights = (
        (
            await db.execute(
                text(
                    "SELECT permission_code FROM role_permissions WHERE role_code = :c "
                    "ORDER BY permission_code"
                ),
                {"c": bundle},
            )
        )
        .scalars()
        .all()
    )
    assert rights == ["access_control_panel", "manage_orders"]


async def test_only_the_programmer_holds_the_key_to_the_partner_post(db):
    holders = (
        (
            await db.execute(
                text(
                    "SELECT role_code FROM role_permissions "
                    "WHERE permission_code = 'assign_external_posts'"
                )
            )
        )
        .scalars()
        .all()
    )
    assert holders == ["programmer"]


async def test_no_builtin_is_external(db):
    assert await _one(db, "SELECT count(*) FROM roles WHERE is_builtin AND is_external") == 0
    refused = await _refusal(db, "UPDATE roles SET is_external = true WHERE code = 'worker'")
    assert refused == "ck_roles_external_not_builtin"


# ---------------------------------------------------------------------------
# The order and its rows («У-2»)
# ---------------------------------------------------------------------------


async def test_a_new_order_is_placed_with_the_stock_unknown(db):
    order = await _order(db, "ORD-T0001")
    row = (
        await db.execute(
            text("SELECT status, stock_status, placed_at FROM production_orders WHERE id = :i"),
            {"i": order},
        )
    ).one()
    assert row.status == "placed"
    assert row.stock_status == "unknown"
    assert row.placed_at is not None


@pytest.mark.parametrize(
    ("change", "constraint"),
    [
        (
            "UPDATE production_orders SET status = 'done' WHERE id = :i",
            "ck_production_orders_status",
        ),
        (
            "UPDATE production_orders SET stock_status = 'many' WHERE id = :i",
            "ck_production_orders_stock_status",
        ),
        (
            "UPDATE production_orders SET status = 'shipped' WHERE id = :i",
            "ck_production_orders_shipped_fields",
        ),
        (
            "UPDATE production_orders SET cancelled_at = now() WHERE id = :i",
            "ck_production_orders_cancelled_fields",
        ),
        (
            "UPDATE production_orders SET placed_by_id = -1 WHERE id = :i",
            "fk_production_orders_placed_by",
        ),
    ],
)
async def test_an_order_refuses_what_the_service_never_writes(db, change, constraint):
    order = await _order(db, "ORD-T0002")
    refused = await _refusal(db, change, {"i": order})
    assert refused == constraint
    # A SET NULL key needs no sentence (the schema contract's rule): the
    # service writes the placer from the session, never from the form.
    if constraint.startswith("ck_"):
        assert constraint in CONSTRAINT_MESSAGES


async def test_shipped_and_cancelled_carry_their_dates(db):
    order = await _order(db, "ORD-T0003")
    await db.execute(
        text(
            "UPDATE production_orders SET status = 'shipped', shipped_at = now(), "
            "shipped_by_name = 'Директор' WHERE id = :i"
        ),
        {"i": order},
    )
    other = await _order(db, "ORD-T0004")
    await db.execute(
        text(
            "UPDATE production_orders SET status = 'cancelled', cancelled_at = now(), "
            "cancelled_by_name = 'Партнер', cancel_reason = 'Передумали' WHERE id = :i"
        ),
        {"i": other},
    )
    states = (
        (
            await db.execute(
                text("SELECT status FROM production_orders WHERE id IN (:a, :b) ORDER BY id"),
                {"a": order, "b": other},
            )
        )
        .scalars()
        .all()
    )
    assert states == ["shipped", "cancelled"]


async def test_an_order_holds_one_line_per_article_within_the_range(db):
    order = await _order(db, "ORD-T0005")
    battery = await _battery(db, "У-ТЕСТ-3S4P")
    line = "INSERT INTO production_order_items (order_id, battery_id, quantity) VALUES (:o, :b, :q)"
    await db.execute(text(line), {"o": order, "b": battery, "q": 1500})
    assert (
        await _refusal(db, line, {"o": order, "b": battery, "q": 1})
        == "uq_production_order_items_order_battery"
    )
    other = await _battery(db, "У-ТЕСТ-8S4P")
    for quantity in (0, 100001):
        assert (
            await _refusal(db, line, {"o": order, "b": other, "q": quantity})
            == "ck_production_order_items_quantity"
        )
    assert (
        await _refusal(db, "DELETE FROM battery_configs WHERE id = :b", {"b": battery})
        == "fk_production_order_items_battery"
    )


async def test_a_correction_number_is_taken_once_and_never_negative(db):
    order = await _order(db, "ORD-T0006")
    insert = "INSERT INTO production_order_revisions (order_id, revision) VALUES (:o, :r)"
    await db.execute(text(insert), {"o": order, "r": 0})
    assert (
        await _refusal(db, insert, {"o": order, "r": 0})
        == "uq_production_order_revisions_order_revision"
    )
    assert (
        await _refusal(db, insert, {"o": order, "r": -1})
        == "ck_production_order_revisions_revision"
    )


@pytest.mark.parametrize(
    ("kind", "size", "constraint"),
    [
        ("pdf", 1, "ck_production_order_files_kind"),
        ("invoice", 0, "ck_production_order_files_size"),
        ("invoice", 5 * 1024 * 1024 + 1, "ck_production_order_files_size"),
    ],
)
async def test_a_file_is_an_invoice_or_another_and_never_past_five_mib(db, kind, size, constraint):
    order = await _order(db, "ORD-T0007")
    refused = await _refusal(
        db,
        "INSERT INTO production_order_files "
        "(order_id, kind, filename, content_type, size_bytes, sha256, data) "
        "VALUES (:o, :k, 'a.pdf', 'application/pdf', :s, repeat('0', 64), :d)",
        {"o": order, "k": kind, "s": size, "d": b"%PDF-"},
    )
    assert refused == constraint


async def test_deleting_an_order_takes_its_rows_and_unlinks_the_warehouse(db):
    order = await _order(db, "ORD-T0008")
    battery = await _battery(db, "У-ТЕСТ-10S2P")
    await db.execute(
        text(
            "INSERT INTO production_order_items (order_id, battery_id, quantity) "
            "VALUES (:o, :b, 10)"
        ),
        {"o": order, "b": battery},
    )
    await db.execute(
        text("INSERT INTO production_order_revisions (order_id, revision) VALUES (:o, 0)"),
        {"o": order},
    )
    material = await _one(
        db,
        "INSERT INTO materials (name, unit, current_stock) "
        "VALUES ('Стрічка У-тест', 'м', 10) RETURNING id",
    )
    arrival = await _one(
        db,
        "INSERT INTO material_transactions "
        "(material_id, warehouse_id, amount, tx_type, order_id, actor_name) "
        "VALUES (:m, (SELECT id FROM warehouses WHERE is_default), 5, 'IN', :o, 'Комірник') "
        "RETURNING id",
        {"m": material, "o": order},
    )
    await db.execute(text("DELETE FROM production_orders WHERE id = :o"), {"o": order})
    assert (
        await _one(
            db, "SELECT count(*) FROM production_order_items WHERE order_id = :o", {"o": order}
        )
        == 0
    )
    assert (
        await _one(
            db, "SELECT count(*) FROM production_order_revisions WHERE order_id = :o", {"o": order}
        )
        == 0
    )
    assert (
        await _one(db, "SELECT order_id FROM material_transactions WHERE id = :a", {"a": arrival})
        is None
    )


# ---------------------------------------------------------------------------
# The two switches («У-4», «У-7»)
# ---------------------------------------------------------------------------


async def test_the_assembly_picks_by_order_and_by_article_until_the_owner_says(db):
    modes = (
        (await db.execute(text("SELECT assembly_pick_mode FROM production_settings")))
        .scalars()
        .all()
    )
    assert modes and set(modes) == {"both"}
    assert (
        await _refusal(db, "UPDATE production_settings SET assembly_pick_mode = 'all'")
        == "ck_production_settings_pick_mode"
    )


async def test_the_warehouse_has_one_settings_row_with_the_write_off_off(db):
    rows = (await db.execute(text("SELECT id, auto_spend_by_scan FROM warehouse_settings"))).all()
    assert [(row.id, row.auto_spend_by_scan) for row in rows] == [(1, False)]
    assert (
        await _refusal(db, "INSERT INTO warehouse_settings (id) VALUES (2)")
        == "ck_warehouse_settings_singleton"
    )
