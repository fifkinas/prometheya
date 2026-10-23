"""Several warehouses: a shelf per material per warehouse, and a ledger that says who and where

Revision ID: c8f2a6d4e193
Revises: b3e8d1f4a627
Create Date: 2026-10-23

Batch «Ж», item «Ж-4a» (designed 23.10.2026, decisions 2-4). Until this file the
plant's stock was one number per material (`materials.current_stock`) and its
ledger said what moved and when, but not where, not who recorded it and not
who took it. The owner has two warehouses in one room and wants to add more,
with «жорстка звітність». Three changes, all additive:

  * **`warehouses`** -- `name` VARCHAR(60) (`uq_warehouses_name`,
    `ck_warehouses_name_not_blank`), `is_default` with the partial unique index
    `uq_warehouses_default` (at most one), `is_active`
    (`ck_warehouses_default_active`: the default one is never switched off),
    the keeper (`keeper_worker_id` SET NULL + `keeper_name`, the person who
    issues and records), `created_at`. Seeded with ONE row, «Склад 1», the
    default: nobody knows which of today's materials sits in which room, and a
    guessed split would be a lie on screen. The owner renames it, adds
    «Склад 2» and moves what belongs there with a transfer. No row is ever
    deleted (`fk_*_warehouse` RESTRICT); a warehouse is switched off instead.
  * **`material_stocks`** -- the shelf: (material CASCADE, warehouse
    RESTRICT) unique as `uq_material_stocks_pair`, `quantity` NUMERIC(18,4)
    NOT NULL DEFAULT 0 with `ck_material_stocks_non_negative`, indexed
    (warehouse_id, material_id). Every material's `current_stock` is copied
    onto the default shelf here, so Σ shelves = total for every material from
    the first second -- the invariant `scripts/check_stock_totals.py` holds
    after it. `materials.current_stock` stays the maintained total.
  * **`material_transactions`** grows `warehouse_id` (RESTRICT, NOT NULL),
    `actor_id` / `actor_name` (who recorded, NOT NULL; «—» on every legacy
    row), `counterparty_id` / `counterparty_name` (who received or returned),
    `transfer_group` UUID (the two legs of one transfer, partially indexed),
    the indexes (warehouse_id, timestamp) and (timestamp) -- one warehouse's
    period and every warehouse's -- and the CHECK widened to
    IN / OUT / RETURN / TRANSFER / AUTO_SPEND with two rules beside it: a
    return names who returns (`ck_material_transactions_return_counterparty`)
    and a transfer leg -- and only a transfer leg -- carries its group
    (`ck_material_transactions_transfer_group`).

**Repair, then constrain (invariant 10).** The columns arrive nullable, every
legacy ledger row is stamped with the default warehouse and «—» for its
author, and only then do they become NOT NULL. Nothing at b3e8d1f4a627 can
violate the new CHECKs: the old set was strictly narrower and no row carries a
counterparty or a group. Every count is printed.

**The downgrade is lossy and says so in the log.** One release back there is
one number per material and three kinds of movement: a return folds into
«IN» and a transfer leg into «IN» or «OUT» by its sign (the pair still sums to
zero, so the total is unchanged), each with its kind written in front of its
comment; the warehouse, the author and the counterparty leave the rows; the
shelves go and the totals stay. Every count is printed.

Every SQL string interpolates constants only (M2-20l).
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "c8f2a6d4e193"
down_revision: str | None = "b3e8d1f4a627"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

WAREHOUSES = "warehouses"
STOCKS = "material_stocks"
LEDGER = "material_transactions"
MATERIALS = "materials"
WORKERS = "workers"

DEFAULT_NAME = "Склад 1"
LEGACY_ACTOR = "—"

TX_CHECK = "ck_material_transactions_tx_type"
TX_RULE_WIDE = "tx_type IN ('IN', 'OUT', 'RETURN', 'TRANSFER', 'AUTO_SPEND')"
TX_RULE_NARROW = "tx_type IN ('IN', 'OUT', 'AUTO_SPEND')"
RETURN_CHECK = "ck_material_transactions_return_counterparty"
RETURN_RULE = "tx_type <> 'RETURN' OR counterparty_name IS NOT NULL"
GROUP_CHECK = "ck_material_transactions_transfer_group"
GROUP_RULE = "(tx_type = 'TRANSFER') = (transfer_group IS NOT NULL)"

WAREHOUSE_FK = "fk_material_transactions_warehouse"
ACTOR_FK = "fk_material_transactions_actor"
COUNTERPARTY_FK = "fk_material_transactions_counterparty"
WAREHOUSE_TS_INDEX = "ix_material_transactions_warehouse_ts"
TS_INDEX = "ix_material_transactions_ts"
GROUP_INDEX = "ix_material_transactions_transfer_group"

SEED_DEFAULT = (
    f"INSERT INTO {WAREHOUSES} (name, is_default, is_active) "
    "VALUES (:name, true, true) RETURNING id"
)
COPY_TOTALS = (
    f"INSERT INTO {STOCKS} (material_id, warehouse_id, quantity) "
    f"SELECT id, :warehouse, current_stock FROM {MATERIALS}"
)
SUM_TOTALS = f"SELECT coalesce(sum(current_stock), 0) FROM {MATERIALS}"
STAMP_WAREHOUSE = f"UPDATE {LEDGER} SET warehouse_id = :warehouse WHERE warehouse_id IS NULL"
STAMP_ACTOR = f"UPDATE {LEDGER} SET actor_name = :actor WHERE actor_name IS NULL"

# The downgrade's folds. A return was a receipt from a person; a transfer leg
# is a receipt or an issue by its sign. The kind goes in front of the comment
# so the row still says what it was.
FOLD_RETURNS = (
    f"UPDATE {LEDGER} SET tx_type = 'IN', "
    "comment = 'Повернення' || coalesce(' від ' || counterparty_name, '') "
    "|| coalesce(': ' || comment, '') WHERE tx_type = 'RETURN'"
)
FOLD_TRANSFERS = (
    f"UPDATE {LEDGER} SET tx_type = CASE WHEN amount < 0 THEN 'OUT' ELSE 'IN' END, "
    "comment = 'Переміщення між складами' || coalesce(': ' || comment, '') "
    "WHERE tx_type = 'TRANSFER'"
)
COUNT_WAREHOUSES = f"SELECT count(*) FROM {WAREHOUSES}"
COUNT_NAMED = (
    f"SELECT count(*) FROM {LEDGER} "
    f"WHERE actor_name <> '{LEGACY_ACTOR}' OR counterparty_name IS NOT NULL"
)


def upgrade() -> None:
    conn = op.get_bind()

    op.create_table(
        WAREHOUSES,
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("name", sa.String(length=60), nullable=False),
        sa.Column("is_default", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column(
            "keeper_worker_id",
            sa.Integer(),
            sa.ForeignKey(f"{WORKERS}.id", name="fk_warehouses_keeper", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("keeper_name", sa.String(length=120), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.UniqueConstraint("name", name="uq_warehouses_name"),
        sa.CheckConstraint("btrim(name) <> ''", name="ck_warehouses_name_not_blank"),
        sa.CheckConstraint("NOT is_default OR is_active", name="ck_warehouses_default_active"),
    )
    op.create_index(
        "uq_warehouses_default",
        WAREHOUSES,
        ["is_default"],
        unique=True,
        postgresql_where=sa.text("is_default"),
    )
    default_id = conn.execute(sa.text(SEED_DEFAULT), {"name": DEFAULT_NAME}).scalar_one()

    op.create_table(
        STOCKS,
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "material_id",
            sa.Integer(),
            sa.ForeignKey(
                f"{MATERIALS}.id", name="fk_material_stocks_material", ondelete="CASCADE"
            ),
            nullable=False,
        ),
        sa.Column(
            "warehouse_id",
            sa.Integer(),
            sa.ForeignKey(
                f"{WAREHOUSES}.id", name="fk_material_stocks_warehouse", ondelete="RESTRICT"
            ),
            nullable=False,
        ),
        sa.Column("quantity", sa.Numeric(18, 4), nullable=False, server_default=sa.text("0")),
        sa.UniqueConstraint("material_id", "warehouse_id", name="uq_material_stocks_pair"),
        sa.CheckConstraint("quantity >= 0", name="ck_material_stocks_non_negative"),
    )
    op.create_index(
        "ix_material_stocks_warehouse_material", STOCKS, ["warehouse_id", "material_id"]
    )
    shelves = conn.execute(sa.text(COPY_TOTALS), {"warehouse": default_id}).rowcount
    total = conn.execute(sa.text(SUM_TOTALS)).scalar_one()

    # The ledger: repair (stamp), then constrain (NOT NULL, the key).
    op.add_column(LEDGER, sa.Column("warehouse_id", sa.Integer(), nullable=True))
    stamped = conn.execute(sa.text(STAMP_WAREHOUSE), {"warehouse": default_id}).rowcount
    op.alter_column(LEDGER, "warehouse_id", nullable=False)
    op.create_foreign_key(
        WAREHOUSE_FK, LEDGER, WAREHOUSES, ["warehouse_id"], ["id"], ondelete="RESTRICT"
    )

    op.add_column(LEDGER, sa.Column("actor_id", sa.Integer(), nullable=True))
    op.create_foreign_key(ACTOR_FK, LEDGER, WORKERS, ["actor_id"], ["id"], ondelete="SET NULL")
    op.add_column(LEDGER, sa.Column("actor_name", sa.String(length=120), nullable=True))
    conn.execute(sa.text(STAMP_ACTOR), {"actor": LEGACY_ACTOR})
    op.alter_column(LEDGER, "actor_name", nullable=False)

    op.add_column(LEDGER, sa.Column("counterparty_id", sa.Integer(), nullable=True))
    op.create_foreign_key(
        COUNTERPARTY_FK, LEDGER, WORKERS, ["counterparty_id"], ["id"], ondelete="SET NULL"
    )
    op.add_column(LEDGER, sa.Column("counterparty_name", sa.String(length=120), nullable=True))
    op.add_column(LEDGER, sa.Column("transfer_group", postgresql.UUID(as_uuid=True), nullable=True))

    op.create_index(WAREHOUSE_TS_INDEX, LEDGER, ["warehouse_id", "timestamp"])
    op.create_index(TS_INDEX, LEDGER, ["timestamp"])
    op.create_index(
        GROUP_INDEX,
        LEDGER,
        ["transfer_group"],
        postgresql_where=sa.text("transfer_group IS NOT NULL"),
    )

    op.drop_constraint(TX_CHECK, LEDGER, type_="check")
    op.create_check_constraint(TX_CHECK, LEDGER, TX_RULE_WIDE)
    op.create_check_constraint(RETURN_CHECK, LEDGER, RETURN_RULE)
    op.create_check_constraint(GROUP_CHECK, LEDGER, GROUP_RULE)

    print(
        f"[МІГРАЦІЯ] Склади: створено «{DEFAULT_NAME}» (основний); залишки {shelves} "
        f"матеріалів перенесено на його полиці (разом {total}); рухів складу позначено "
        f"цим складом і автором «{LEGACY_ACTOR}»: {stamped}"
    )


def downgrade() -> None:
    conn = op.get_bind()
    warehouses = conn.execute(sa.text(COUNT_WAREHOUSES)).scalar_one()
    named = conn.execute(sa.text(COUNT_NAMED)).scalar_one()

    op.drop_constraint(GROUP_CHECK, LEDGER, type_="check")
    op.drop_constraint(RETURN_CHECK, LEDGER, type_="check")
    returns = conn.execute(sa.text(FOLD_RETURNS)).rowcount
    legs = conn.execute(sa.text(FOLD_TRANSFERS)).rowcount
    op.drop_constraint(TX_CHECK, LEDGER, type_="check")
    op.create_check_constraint(TX_CHECK, LEDGER, TX_RULE_NARROW)

    op.drop_index(GROUP_INDEX, table_name=LEDGER)
    op.drop_index(TS_INDEX, table_name=LEDGER)
    op.drop_index(WAREHOUSE_TS_INDEX, table_name=LEDGER)
    op.drop_column(LEDGER, "transfer_group")
    op.drop_constraint(COUNTERPARTY_FK, LEDGER, type_="foreignkey")
    op.drop_column(LEDGER, "counterparty_name")
    op.drop_column(LEDGER, "counterparty_id")
    op.drop_constraint(ACTOR_FK, LEDGER, type_="foreignkey")
    op.drop_column(LEDGER, "actor_name")
    op.drop_column(LEDGER, "actor_id")
    op.drop_constraint(WAREHOUSE_FK, LEDGER, type_="foreignkey")
    op.drop_column(LEDGER, "warehouse_id")

    op.drop_index("ix_material_stocks_warehouse_material", table_name=STOCKS)
    op.drop_table(STOCKS)
    op.drop_index("uq_warehouses_default", table_name=WAREHOUSES)
    op.drop_table(WAREHOUSES)

    print(
        f"[МІГРАЦІЯ] Склади прибрано: складів {warehouses}, загальні залишки лишаються; "
        f"повернень стало приходом: {returns}; ніжок переміщень стало приходом або "
        f"видачею: {legs}; рухів, що втратили автора чи отримувача: {named}"
    )
