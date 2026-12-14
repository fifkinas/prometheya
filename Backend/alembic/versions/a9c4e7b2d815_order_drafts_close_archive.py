"""«ЗВ-8», «ЗВ-9»: order drafts, a close by hand, the kinds of a cancel, the archive

Revision ID: a9c4e7b2d815
Revises: f5b9d2c8a417
Create Date: 2026-12-14

Plan P-211, the one migration of batch «ЗВ-8…ЗВ-14».

- **`production_order_drafts`**: an order begun and not placed. `owner_id`
  (`fk_production_order_drafts_owner`, CASCADE), `token` VARCHAR(36), the
  one-press token of b4e8a2d6c915, not blank (`ck_production_order_drafts_token`),
  `payload` JSONB holding an object (`ck_production_order_drafts_payload_object`),
  one row per person and token (`uq_production_order_drafts_owner_token`), the
  list's index `ix_production_order_drafts_owner_updated`.
- **`production_orders`** gains `closed_short` + `close_reason`
  (`ck_production_orders_closed_short`: a reason beside a shipped order closed
  by hand, and nowhere else), `cancel_kind` (`ck_production_orders_cancel_kind`),
  `archived_at` + `archived_by_id` + `archived_by_name`
  (`ck_production_orders_archived`: shipped or cancelled only;
  `fk_production_orders_archived_by`, SET NULL).
- **`ix_production_order_trucks_sent`** `(sent_at DESC, id DESC)`: the register
  of every truck («ЗВ-10») reads by it.

**Repair, then constrain (invariant 10).** Every order on the plant arrives
with the defaults, so there is nothing there to repair. The columns are still
adopted where somebody added one by hand, since a column is the easiest thing
in a plan to add early: a mark without a shipped status or a reason is taken
off, a reason without the mark is cleared, a kind off the list or beside an
order not cancelled is cleared, an archive mark on an order in work is
cleared, and an archiver who is no card is forgotten; each is counted in the
deploy log, and only then come NOT NULL, the CHECKs and the key. The table is
new and is not adopted: a table of that name made by hand stops the deploy.

**The downgrade** says how many drafts, hand closes, kinds and archive marks
are forgotten, and drops them. An order closed by hand stays `shipped`, which
the code before reads as any shipped order.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

from alembic import op

revision: str = "a9c4e7b2d815"
down_revision: str | Sequence[str] | None = "f5b9d2c8a417"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ORDERS = "production_orders"
DRAFTS = "production_order_drafts"
TRUCKS = "production_order_trucks"

FK_OWNER = "fk_production_order_drafts_owner"
UQ_OWNER_TOKEN = "uq_production_order_drafts_owner_token"  # noqa: S105 (a constraint's name)
CK_PAYLOAD = "ck_production_order_drafts_payload_object"
CK_TOKEN = "ck_production_order_drafts_token"  # noqa: S105 (a constraint's name)
IX_OWNER_UPDATED = "ix_production_order_drafts_owner_updated"
CK_CLOSED = "ck_production_orders_closed_short"
CK_KIND = "ck_production_orders_cancel_kind"
CK_ARCHIVED = "ck_production_orders_archived"
FK_ARCHIVED_BY = "fk_production_orders_archived_by"
IX_TRUCKS_SENT = "ix_production_order_trucks_sent"

KINDS = "'mistake', 'customer', 'replaced', 'other'"
CLOSED_SQL = (
    "(NOT closed_short AND close_reason IS NULL) OR "
    "(closed_short AND status = 'shipped' AND close_reason IS NOT NULL "
    "AND char_length(btrim(close_reason)) >= 1)"
)
KIND_SQL = f"cancel_kind IS NULL OR (status = 'cancelled' AND cancel_kind IN ({KINDS}))"
ARCHIVED_SQL = "archived_at IS NULL OR status IN ('shipped', 'cancelled')"


def _count(conn: sa.Connection, sql: str) -> int:
    return int(conn.exec_driver_sql(sql).rowcount or 0)


def upgrade() -> None:
    conn = op.get_bind()

    # --- the drafts -----------------------------------------------------------
    op.create_table(
        DRAFTS,
        sa.Column("id", sa.BigInteger(), primary_key=True),
        sa.Column("owner_id", sa.Integer(), nullable=False),
        sa.Column("token", sa.String(36), nullable=False),
        sa.Column("payload", JSONB(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.ForeignKeyConstraint(["owner_id"], ["workers.id"], name=FK_OWNER, ondelete="CASCADE"),
        sa.UniqueConstraint("owner_id", "token", name=UQ_OWNER_TOKEN),
        sa.CheckConstraint("jsonb_typeof(payload) = 'object'", name=CK_PAYLOAD),
        sa.CheckConstraint("char_length(btrim(token)) >= 1", name=CK_TOKEN),
    )
    op.create_index(IX_OWNER_UPDATED, DRAFTS, ["owner_id", sa.text("updated_at DESC")])

    # --- the order's columns, adopted where somebody made them by hand --------
    op.execute(
        f"ALTER TABLE {ORDERS} ADD COLUMN IF NOT EXISTS closed_short BOOLEAN DEFAULT false, "
        "ADD COLUMN IF NOT EXISTS close_reason VARCHAR(300), "
        "ADD COLUMN IF NOT EXISTS cancel_kind VARCHAR(16), "
        "ADD COLUMN IF NOT EXISTS archived_at TIMESTAMPTZ, "
        "ADD COLUMN IF NOT EXISTS archived_by_id INTEGER, "
        "ADD COLUMN IF NOT EXISTS archived_by_name VARCHAR(120)"
    )
    op.execute(f"ALTER TABLE {ORDERS} DROP CONSTRAINT IF EXISTS {CK_CLOSED}")
    op.execute(f"ALTER TABLE {ORDERS} DROP CONSTRAINT IF EXISTS {CK_KIND}")
    op.execute(f"ALTER TABLE {ORDERS} DROP CONSTRAINT IF EXISTS {CK_ARCHIVED}")
    op.execute(f"ALTER TABLE {ORDERS} DROP CONSTRAINT IF EXISTS {FK_ARCHIVED_BY}")

    # --- repair ----------------------------------------------------------------
    marks = _count(
        conn,
        f"UPDATE {ORDERS} SET closed_short = false WHERE closed_short IS NULL "
        "OR (closed_short AND (status <> 'shipped' OR btrim(coalesce(close_reason, '')) = ''))",
    )
    reasons = _count(
        conn,
        f"UPDATE {ORDERS} SET close_reason = NULL "
        "WHERE NOT closed_short AND close_reason IS NOT NULL",
    )
    kinds = _count(
        conn,
        f"UPDATE {ORDERS} SET cancel_kind = NULL WHERE cancel_kind IS NOT NULL "
        f"AND (status <> 'cancelled' OR cancel_kind NOT IN ({KINDS}))",
    )
    archived = _count(
        conn,
        f"UPDATE {ORDERS} SET archived_at = NULL, archived_by_id = NULL, archived_by_name = NULL "
        "WHERE archived_at IS NOT NULL AND status NOT IN ('shipped', 'cancelled')",
    )
    strangers = _count(
        conn,
        f"UPDATE {ORDERS} SET archived_by_id = NULL WHERE archived_by_id IS NOT NULL "
        f"AND NOT EXISTS (SELECT 1 FROM workers w WHERE w.id = {ORDERS}.archived_by_id)",
    )

    # --- constrain --------------------------------------------------------------
    op.execute(
        f"ALTER TABLE {ORDERS} ALTER COLUMN closed_short SET DEFAULT false, "
        "ALTER COLUMN closed_short SET NOT NULL"
    )
    op.create_check_constraint(CK_CLOSED, ORDERS, CLOSED_SQL)
    op.create_check_constraint(CK_KIND, ORDERS, KIND_SQL)
    op.create_check_constraint(CK_ARCHIVED, ORDERS, ARCHIVED_SQL)
    op.create_foreign_key(
        FK_ARCHIVED_BY, ORDERS, "workers", ["archived_by_id"], ["id"], ondelete="SET NULL"
    )
    op.create_index(IX_TRUCKS_SENT, TRUCKS, [sa.text("sent_at DESC"), sa.text("id DESC")])
    print(
        f"[MIGRATION] {ORDERS}: {marks} hand-close marks and {reasons} close reasons, "
        f"{kinds} cancel kinds, {archived} archive marks and {strangers} archivers repaired"
    )


def downgrade() -> None:
    conn = op.get_bind()
    drafts = conn.exec_driver_sql(f"SELECT count(*) FROM {DRAFTS}").scalar_one()
    closed, kinds, archived = conn.exec_driver_sql(
        "SELECT count(*) FILTER (WHERE closed_short), count(cancel_kind), count(archived_at) "
        f"FROM {ORDERS}"
    ).one()
    op.drop_index(IX_TRUCKS_SENT, table_name=TRUCKS)
    op.drop_constraint(FK_ARCHIVED_BY, ORDERS, type_="foreignkey")
    op.drop_constraint(CK_ARCHIVED, ORDERS, type_="check")
    op.drop_constraint(CK_KIND, ORDERS, type_="check")
    op.drop_constraint(CK_CLOSED, ORDERS, type_="check")
    op.execute(
        f"ALTER TABLE {ORDERS} DROP COLUMN archived_by_name, DROP COLUMN archived_by_id, "
        "DROP COLUMN archived_at, DROP COLUMN cancel_kind, DROP COLUMN close_reason, "
        "DROP COLUMN closed_short"
    )
    op.drop_table(DRAFTS)
    print(
        f"[MIGRATION] {DRAFTS} dropped with {drafts} drafts; {closed} hand closes, "
        f"{kinds} cancel kinds and {archived} archive marks forgotten"
    )
