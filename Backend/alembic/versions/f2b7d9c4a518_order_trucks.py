"""«ЗВ-6»: a truck becomes a row of its own and carries its waybill («ТТН»)

Revision ID: f2b7d9c4a518
Revises: b8f4d2e6a917
Create Date: 2026-12-06

Plan P-183, block «ЗВ-6». Until now a truck was only the rows of
`production_order_shipments` that shared a press: there was nowhere to write
the waybill's number once, and nothing a scan of the paper could hang on.

- **`production_order_trucks`**: `order_id` (`fk_production_order_trucks_order`,
  CASCADE like every child of an order), `number` smallint
  (`ck_production_order_trucks_number` >= 1, `uq_production_order_trucks_order_number`
  -- counted per order, never reused), `sent_at`, `waybill_number` varchar(40)
  NULL (`ck_production_order_trucks_waybill`: not blank when set),
  `waybill_by_name`, `waybill_at`; `uq_production_order_trucks_id_order` is the
  target of the two composite keys below.
- **`production_order_shipments.truck_id`** NOT NULL with
  `fk_production_order_shipments_truck` (`truck_id`, `order_id`) → the truck's
  (`id`, `order_id`), NO ACTION like the item key: a row cannot ride another
  order's truck, and deleting an order still takes everything at once.
- **`production_order_files.truck_id`** NULL-able with
  `fk_production_order_files_truck` the same way; `ck_production_order_files_kind`
  gains `waybill`, and `ck_production_order_files_waybill_truck` says
  `(kind = 'waybill') = (truck_id IS NOT NULL)`.

**Repair, then constrain** (invariant 10). Both columns are added with
`IF NOT EXISTS`; a value already in them that names no truck of the row's own
order is cleared and counted (the table is new, so any such value is a hand's
work). Then every shipment row without a truck is grouped by the sending it
came from -- `(order_id, shipped_at, shipped_by_id, coalesce(note, ''))`, the
rows one press writes -- and each group becomes one truck, numbered within its
order by `shipped_at`, then by its lowest row id. Voided rows group like live
ones: a voided truck stays a truck. Only after that does `truck_id` become
NOT NULL and the keys are created. A file of kind `waybill` with no truck
(possible only with the old CHECK dropped by hand) becomes `other`, counted.

The downgrade deletes the waybill files (the old CHECK refuses them) and
counts them, counts the trucks whose waybill number it forgets, and drops the
columns, the keys and the table. A rollback of the image alone -- the deploy's
swap, without a downgrade -- leaves the old code unable to send a truck: its
rows carry no `truck_id` and the column is NOT NULL (`docs/database.md`).
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "f2b7d9c4a518"
down_revision: str | Sequence[str] | None = "b8f4d2e6a917"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ORDERS = "production_orders"
TRUCKS = "production_order_trucks"
SHIPMENTS = "production_order_shipments"
FILES = "production_order_files"

FK_TRUCK_ORDER = "fk_production_order_trucks_order"
UQ_NUMBER = "uq_production_order_trucks_order_number"
UQ_ID_ORDER = "uq_production_order_trucks_id_order"
CK_NUMBER = "ck_production_order_trucks_number"
CK_WAYBILL = "ck_production_order_trucks_waybill"
FK_SHIPMENT_TRUCK = "fk_production_order_shipments_truck"
IX_SHIPMENT_TRUCK = "ix_production_order_shipments_truck"
FK_FILE_TRUCK = "fk_production_order_files_truck"
IX_FILE_TRUCK = "ix_production_order_files_truck"
CK_FILE_KIND = "ck_production_order_files_kind"
CK_FILE_WAYBILL_TRUCK = "ck_production_order_files_waybill_truck"

WAYBILL_SQL = "waybill_number IS NULL OR char_length(btrim(waybill_number)) >= 1"
KIND_SQL = "kind IN ('invoice', 'other', 'waybill')"
OLD_KIND_SQL = "kind IN ('invoice', 'other')"
WAYBILL_TRUCK_SQL = "(kind = 'waybill') = (truck_id IS NOT NULL)"

# One sending = the rows one press wrote: the same order, moment, sender and note.
GROUPS_SQL = (
    "SELECT order_id, shipped_at, shipped_by_id, COALESCE(note, '') AS note_key, "
    "ROW_NUMBER() OVER (PARTITION BY order_id ORDER BY shipped_at, MIN(id)) AS number "
    f"FROM {SHIPMENTS} WHERE truck_id IS NULL "
    "GROUP BY order_id, shipped_at, shipped_by_id, COALESCE(note, '')"
)
# A truck_id naming no truck of the row's own order.
DANGLING_SQL = (
    "truck_id IS NOT NULL AND NOT EXISTS ("
    f"SELECT 1 FROM {TRUCKS} t WHERE t.id = {{table}}.truck_id "
    f"AND t.order_id = {{table}}.order_id)"
)
DANGLING_SHIPMENTS_SQL = DANGLING_SQL.format(table=SHIPMENTS)
DANGLING_FILES_SQL = DANGLING_SQL.format(table=FILES)


def upgrade() -> None:
    bind = op.get_bind()
    op.create_table(
        TRUCKS,
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("order_id", sa.Integer(), nullable=False),
        sa.Column("number", sa.SmallInteger(), nullable=False),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("waybill_number", sa.String(40), nullable=True),
        sa.Column("waybill_by_name", sa.String(120), nullable=True),
        sa.Column("waybill_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["order_id"], [f"{ORDERS}.id"], name=FK_TRUCK_ORDER, ondelete="CASCADE"
        ),
        sa.UniqueConstraint("order_id", "number", name=UQ_NUMBER),
        sa.UniqueConstraint("id", "order_id", name=UQ_ID_ORDER),
        sa.CheckConstraint("number >= 1", name=CK_NUMBER),
        sa.CheckConstraint(WAYBILL_SQL, name=CK_WAYBILL),
    )

    # Shipments: adopt a hand-added column, clear what names no truck, then
    # give every row the truck of its sending.
    op.execute(f"ALTER TABLE {SHIPMENTS} ADD COLUMN IF NOT EXISTS truck_id INTEGER")
    op.execute(f"ALTER TABLE {SHIPMENTS} DROP CONSTRAINT IF EXISTS {FK_SHIPMENT_TRUCK}")
    op.execute(f"DROP INDEX IF EXISTS {IX_SHIPMENT_TRUCK}")
    cleared_rows = bind.execute(
        sa.text(f"UPDATE {SHIPMENTS} SET truck_id = NULL WHERE {DANGLING_SHIPMENTS_SQL}")
    ).rowcount
    trucks = bind.execute(
        sa.text(
            f"INSERT INTO {TRUCKS} (order_id, number, sent_at) "
            f"SELECT order_id, number, shipped_at FROM ({GROUPS_SQL}) g"
        )
    ).rowcount
    linked = bind.execute(
        sa.text(
            f"UPDATE {SHIPMENTS} s SET truck_id = t.id "
            f"FROM ({GROUPS_SQL}) g "
            f"JOIN {TRUCKS} t ON t.order_id = g.order_id AND t.number = g.number "
            "WHERE s.truck_id IS NULL AND s.order_id = g.order_id "
            "AND s.shipped_at = g.shipped_at "
            "AND s.shipped_by_id IS NOT DISTINCT FROM g.shipped_by_id "
            "AND COALESCE(s.note, '') = g.note_key"
        )
    ).rowcount
    op.execute(f"ALTER TABLE {SHIPMENTS} ALTER COLUMN truck_id SET NOT NULL")
    op.create_foreign_key(
        FK_SHIPMENT_TRUCK, SHIPMENTS, TRUCKS, ["truck_id", "order_id"], ["id", "order_id"]
    )
    op.create_index(IX_SHIPMENT_TRUCK, SHIPMENTS, ["truck_id"])

    # Files: the same adoption, then the waybill kind and its truck.
    op.execute(f"ALTER TABLE {FILES} ADD COLUMN IF NOT EXISTS truck_id INTEGER")
    op.execute(f"ALTER TABLE {FILES} DROP CONSTRAINT IF EXISTS {FK_FILE_TRUCK}")
    op.execute(f"ALTER TABLE {FILES} DROP CONSTRAINT IF EXISTS {CK_FILE_WAYBILL_TRUCK}")
    op.execute(f"ALTER TABLE {FILES} DROP CONSTRAINT IF EXISTS {CK_FILE_KIND}")
    op.execute(f"DROP INDEX IF EXISTS {IX_FILE_TRUCK}")
    cleared_files = bind.execute(
        sa.text(f"UPDATE {FILES} SET truck_id = NULL WHERE {DANGLING_FILES_SQL}")
    ).rowcount
    orphan_waybills = bind.execute(
        sa.text(f"UPDATE {FILES} SET kind = 'other' WHERE kind = 'waybill' AND truck_id IS NULL")
    ).rowcount
    op.create_check_constraint(CK_FILE_KIND, FILES, KIND_SQL)
    op.create_check_constraint(CK_FILE_WAYBILL_TRUCK, FILES, WAYBILL_TRUCK_SQL)
    op.create_foreign_key(
        FK_FILE_TRUCK, FILES, TRUCKS, ["truck_id", "order_id"], ["id", "order_id"]
    )
    op.create_index(IX_FILE_TRUCK, FILES, ["truck_id"])
    print(
        "[MIGRATION] production_order_trucks: "
        f"{trucks} trucks made from the sendings already recorded, "
        f"{linked} shipment rows linked to their truck, "
        f"{cleared_rows} shipment rows and {cleared_files} files had a truck_id naming "
        "no truck of their order cleared, "
        f"{orphan_waybills} waybill files without a truck became 'other'"
    )


def downgrade() -> None:
    bind = op.get_bind()
    waybill_files = bind.execute(sa.text(f"DELETE FROM {FILES} WHERE kind = 'waybill'")).rowcount
    numbers = (
        bind.execute(
            sa.text(f"SELECT count(*) FROM {TRUCKS} WHERE waybill_number IS NOT NULL")
        ).scalar()
        or 0
    )
    op.drop_index(IX_FILE_TRUCK, table_name=FILES)
    op.drop_constraint(FK_FILE_TRUCK, FILES, type_="foreignkey")
    op.drop_constraint(CK_FILE_WAYBILL_TRUCK, FILES, type_="check")
    op.drop_constraint(CK_FILE_KIND, FILES, type_="check")
    op.drop_column(FILES, "truck_id")
    op.create_check_constraint(CK_FILE_KIND, FILES, OLD_KIND_SQL)

    op.drop_index(IX_SHIPMENT_TRUCK, table_name=SHIPMENTS)
    op.drop_constraint(FK_SHIPMENT_TRUCK, SHIPMENTS, type_="foreignkey")
    op.drop_column(SHIPMENTS, "truck_id")
    op.drop_table(TRUCKS)
    print(
        "[MIGRATION] production_order_trucks dropped; "
        f"{waybill_files} waybill files deleted, "
        f"{numbers} trucks forgot their waybill number"
    )
