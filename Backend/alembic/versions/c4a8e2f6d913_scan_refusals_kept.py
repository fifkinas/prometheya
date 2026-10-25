"""«КЯ-2»: every refused scan kept for good, with the person, the table and the serial

Revision ID: c4a8e2f6d913
Revises: a9d3f7c1e5b2
Create Date: 2026-10-25

Batch «КЯ», item «КЯ-2» (designed 25.10.2026 on Fable). The owner, on the
refusal «Цей виріб ще не зварений»: the plant must see who keeps scanning what
the line refuses, and «це теж має зберігатися». Until now a refusal was a Redis
counter per (day, table, class) for a week (`services/scan_refusals.py`,
«СК-2») -- no serial, no person.

  * **`scan_refusals`** -- one row per refusal of `/production/scan`,
    `/production/test-result` or `/auth/station-badge`: `at`, the table
    (`workplace_id` SET NULL + `workplace_code` copy), its holder at that
    moment (`worker_id` SET NULL + `worker_name` copy; NULL = a free table),
    the pack (`unit_id` SET NULL), `serial` (ten digits) or `scanned_text`
    (what was not ten digits), `route`, `reason` (the eight classes of «СК-2»),
    `detail` (the sentence the station showed) and `source`.
  * **Named CHECKs**: `ck_scan_refusals_route`, `ck_scan_refusals_reason`,
    `ck_scan_refusals_serial`, `ck_scan_refusals_one_text`,
    `ck_scan_refusals_source`; their sentences, and the three keys', are in
    `CONSTRAINT_MESSAGES`.
  * **Four indexes**: by time, and by person, table and pack each with time.
  * **Kept forever**: no purge job reads this table (the «Ш» rule).
  * **No repair**: the table is new, so nothing on the plant can violate it.

**The downgrade** counts the rows it drops and drops the table.

Every value is spelled out rather than imported from `core.*`
(`f1b3c5e7a802:61-63`); no SQL here is built from anything but constants.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "c4a8e2f6d913"
down_revision: str | None = "a9d3f7c1e5b2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "scan_refusals"
COUNT_ROWS = f"SELECT count(*) FROM {TABLE}"


def upgrade() -> None:
    op.create_table(
        TABLE,
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column(
            "workplace_id",
            sa.Integer(),
            sa.ForeignKey("workplaces.id", name="fk_scan_refusals_workplace", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("workplace_code", sa.String(16), nullable=True),
        sa.Column(
            "worker_id",
            sa.Integer(),
            sa.ForeignKey("workers.id", name="fk_scan_refusals_worker", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("worker_name", sa.String(120), nullable=True),
        sa.Column(
            "unit_id",
            sa.Integer(),
            sa.ForeignKey("battery_units.id", name="fk_scan_refusals_unit", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("serial", sa.String(10), nullable=True),
        sa.Column("scanned_text", sa.String(64), nullable=True),
        sa.Column("route", sa.String(16), nullable=False),
        sa.Column("reason", sa.String(16), nullable=False),
        sa.Column("detail", sa.String(400), nullable=False),
        sa.Column("source", sa.String(12), nullable=True),
        sa.CheckConstraint(
            "route IN ('scan', 'test-result', 'station-badge')", name="ck_scan_refusals_route"
        ),
        sa.CheckConstraint(
            "reason IN ('duplicate', 'stage', 'defect', 'label', 'table', 'badge', 'rate', "
            "'other')",
            name="ck_scan_refusals_reason",
        ),
        sa.CheckConstraint(
            "serial IS NULL OR serial ~ '^[0-9]{10}$'", name="ck_scan_refusals_serial"
        ),
        sa.CheckConstraint(
            "serial IS NULL OR scanned_text IS NULL", name="ck_scan_refusals_one_text"
        ),
        sa.CheckConstraint(
            "source IS NULL OR source IN ('station', 'handheld', 'manual')",
            name="ck_scan_refusals_source",
        ),
    )
    op.create_index("ix_scan_refusals_at", TABLE, ["at"])
    op.create_index("ix_scan_refusals_worker_at", TABLE, ["worker_id", "at"])
    op.create_index("ix_scan_refusals_workplace_at", TABLE, ["workplace_id", "at"])
    op.create_index("ix_scan_refusals_unit_at", TABLE, ["unit_id", "at"])


def downgrade() -> None:
    conn = op.get_bind()
    rows = conn.execute(sa.text(COUNT_ROWS)).scalar_one()
    print(f"[МІГРАЦІЯ] Буде втрачено записаних відмов сканування: {rows}")
    op.drop_table(TABLE)
