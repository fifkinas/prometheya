"""Shipments per article: an order goes out in parts («ЗВ-1»)

Revision ID: c7e2a9f4b318
Revises: b8d4f2a6c913
Create Date: 2026-11-15

The owner, 07.11.2026: how much is packed and how much is sent, the shift
lead marks it on the order, and the difference shows -- ready on the shelf,
sent, and what is still left. Until now an order shipped whole or not at all.

- **`production_order_items` gains `uq_production_order_items_id_order`**
  (`id`, `order_id`) -- redundant as a key (the id alone is one), it is the
  target the shipment's composite foreign key needs, so the schema itself
  says a shipment's article belongs to that shipment's order.
- **`production_order_shipments`** -- one row per article per truck:
  `order_id` (`fk_production_order_shipments_order`, CASCADE like every other
  child of an order), `item_id` with `(item_id, order_id)` →
  `production_order_items (id, order_id)` (`fk_production_order_shipments_item`,
  NO ACTION: checked at the end of the statement, so deleting an order takes
  both children at once, while removing one article that has a shipment is
  refused), `quantity` (`ck_production_order_shipments_quantity`, 1..100 000),
  `shipped_at` timestamptz NOT NULL, `shipped_by_id` / `voided_by_id`
  (SET NULL) with the name copies, `note` ≤ 300, `voided_at` and
  `void_reason` ≤ 300 with `ck_production_order_shipments_void` -- a void
  carries its reason, a live row none (the spelling of
  `ck_premium_payouts_void`, the reason here one character at least). Nothing
  is ever deleted: a wrong shipment is voided.
- **`ix_production_order_shipments_order_live`** (`order_id`, `item_id`)
  WHERE `voided_at IS NULL` -- every read sums the live rows of an order.

**Repair.** An order already `shipped` went out whole, before the act could
say how many: it gets one row per article, its whole quantity, at the
order's own `shipped_at` and by its `shipped_by_name`, so «відправлено» reads
the truth for the old orders too and a void of such a row reopens the order
the same way it reopens a new one. The rows are counted; an order that
already has a row is skipped, so the carry never doubles one.

The downgrade counts the rows it drops -- the one place the «nothing is
deleted» rule yields -- then drops the table and the item key.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "c7e2a9f4b318"
down_revision: str | None = "b8d4f2a6c913"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ITEMS = "production_order_items"
ORDERS = "production_orders"
SHIPMENTS = "production_order_shipments"

UQ_ITEM_ORDER = "uq_production_order_items_id_order"
FK_ORDER = "fk_production_order_shipments_order"
FK_ITEM = "fk_production_order_shipments_item"
FK_SHIPPED_BY = "fk_production_order_shipments_shipped_by"
FK_VOIDED_BY = "fk_production_order_shipments_voided_by"
CK_QUANTITY = "ck_production_order_shipments_quantity"
CK_VOID = "ck_production_order_shipments_void"
IX_LIVE = "ix_production_order_shipments_order_live"

QUANTITY_SQL = "quantity BETWEEN 1 AND 100000"
VOID_SQL = (
    "(voided_at IS NULL AND void_reason IS NULL) OR "
    "(voided_at IS NOT NULL AND void_reason IS NOT NULL "
    "AND char_length(btrim(void_reason)) >= 1)"
)
# The words a person reads beside a row carried over from a whole-order shipment.
BACKFILL_NOTE = "Відвантажено цілим замовленням до відправок частинами"


def upgrade() -> None:
    bind = op.get_bind()
    op.execute(f"ALTER TABLE {ITEMS} DROP CONSTRAINT IF EXISTS {UQ_ITEM_ORDER}")
    op.create_unique_constraint(UQ_ITEM_ORDER, ITEMS, ["id", "order_id"])

    op.create_table(
        SHIPMENTS,
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("order_id", sa.Integer(), nullable=False),
        sa.Column("item_id", sa.Integer(), nullable=False),
        sa.Column("quantity", sa.Integer(), nullable=False),
        sa.Column("shipped_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("shipped_by_id", sa.Integer(), nullable=True),
        sa.Column("shipped_by_name", sa.String(120), server_default="", nullable=False),
        sa.Column("note", sa.String(300), nullable=True),
        sa.Column("voided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("voided_by_id", sa.Integer(), nullable=True),
        sa.Column("voided_by_name", sa.String(120), nullable=True),
        sa.Column("void_reason", sa.String(300), nullable=True),
        sa.ForeignKeyConstraint(["order_id"], [f"{ORDERS}.id"], name=FK_ORDER, ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["item_id", "order_id"], [f"{ITEMS}.id", f"{ITEMS}.order_id"], name=FK_ITEM
        ),
        sa.ForeignKeyConstraint(
            ["shipped_by_id"], ["workers.id"], name=FK_SHIPPED_BY, ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["voided_by_id"], ["workers.id"], name=FK_VOIDED_BY, ondelete="SET NULL"
        ),
        sa.CheckConstraint(QUANTITY_SQL, name=CK_QUANTITY),
        sa.CheckConstraint(VOID_SQL, name=CK_VOID),
    )
    op.create_index(
        IX_LIVE,
        SHIPMENTS,
        ["order_id", "item_id"],
        postgresql_where=sa.text("voided_at IS NULL"),
    )

    carried = bind.execute(
        sa.text(
            f"INSERT INTO {SHIPMENTS} "
            "(order_id, item_id, quantity, shipped_at, shipped_by_name, note) "
            "SELECT o.id, i.id, i.quantity, o.shipped_at, "
            "left(COALESCE(o.shipped_by_name, ''), 120), :note "
            f"FROM {ORDERS} o JOIN {ITEMS} i ON i.order_id = o.id "
            "WHERE o.status = 'shipped' AND o.shipped_at IS NOT NULL "
            f"AND NOT EXISTS (SELECT 1 FROM {SHIPMENTS} s WHERE s.order_id = o.id)"
        ),
        {"note": BACKFILL_NOTE},
    ).rowcount
    print(
        "[МІГРАЦІЯ] Відправки частинами: рядків відправок для вже відвантажених "
        f"замовлень перенесено {carried}"
    )


def downgrade() -> None:
    bind = op.get_bind()
    dropped = bind.execute(sa.text(f"SELECT count(*) FROM {SHIPMENTS}")).scalar() or 0
    op.drop_index(IX_LIVE, table_name=SHIPMENTS)
    op.drop_table(SHIPMENTS)
    op.drop_constraint(UQ_ITEM_ORDER, ITEMS, type_="unique")
    print(f"[МІГРАЦІЯ] Відправки частинами прибрано: рядків відправок видалено {dropped}")
