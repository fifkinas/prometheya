"""«ЗВ-16»: a waybill file up to 10 MB, and a file taken off with its reason

Revision ID: c3e8f1a6b924
Revises: a9c4e7b2d815
Create Date: 2026-12-17

Plan P-215 («DESIGN 16.12.2026»), the one migration of «ЗВ-16».

- **`ck_production_order_files_size`** goes from 5 MiB to 10 MiB: a waybill
  photographed on a phone and a scanned PDF of several sheets did not fit.
  Every row already fits, so the wider CHECK needs no repair.
- **`production_order_files`** gains `voided_at`, `voided_by_name` and
  `void_reason`: «Прибрати» on a truck's waybill scan is a status, never a
  delete («Ш»). `ck_production_order_files_void`: a mark only on a truck's
  file, and a mark carries a reason that is not blank; a live file carries
  neither.

**Repair, then constrain (invariant 10).** The columns are adopted where
somebody added one by hand: a mark on a file that hangs on no truck, a mark
without a reason and a reason without a mark are taken off (the file stays
live, which is what the code before read it as), the name of whoever took it
off goes with the mark; each is counted in the deploy log, and only then
comes the CHECK. The size CHECK is dropped and made again at 10 MiB.

**The downgrade** says how many files taken off come back live (the code
before has no word for it) and drops the columns. The 5 MiB CHECK comes back
NOT VALID when a file above 5 MiB is stored, so the bytes stay and the count
is in the log; the code before checks 5 MiB itself before every write.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "c3e8f1a6b924"
down_revision: str | Sequence[str] | None = "a9c4e7b2d815"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

FILES = "production_order_files"
CK_SIZE = "ck_production_order_files_size"
CK_VOID = "ck_production_order_files_void"

OLD_MAX_BYTES = 5 * 1024 * 1024
NEW_MAX_BYTES = 10 * 1024 * 1024
OLD_SIZE_SQL = f"size_bytes BETWEEN 1 AND {OLD_MAX_BYTES}"
NEW_SIZE_SQL = f"size_bytes BETWEEN 1 AND {NEW_MAX_BYTES}"
# The downgrade puts the 5 MiB CHECK back, NOT VALID when a heavier file stays.
ADD_OLD_SIZE = f"ALTER TABLE {FILES} ADD CONSTRAINT {CK_SIZE} CHECK ({OLD_SIZE_SQL})"
ADD_OLD_SIZE_NOT_VALID = f"{ADD_OLD_SIZE} NOT VALID"
VOID_SQL = (
    "(voided_at IS NULL AND void_reason IS NULL) OR "
    "(voided_at IS NOT NULL AND truck_id IS NOT NULL AND void_reason IS NOT NULL "
    "AND char_length(btrim(void_reason)) >= 1)"
)


def _count(conn: sa.Connection, sql: str) -> int:
    return int(conn.exec_driver_sql(sql).rowcount or 0)


def upgrade() -> None:
    conn = op.get_bind()

    # The columns, adopted where somebody made them by hand.
    op.execute(
        f"ALTER TABLE {FILES} ADD COLUMN IF NOT EXISTS voided_at TIMESTAMPTZ, "
        "ADD COLUMN IF NOT EXISTS voided_by_name VARCHAR(120), "
        "ADD COLUMN IF NOT EXISTS void_reason VARCHAR(300)"
    )
    op.execute(f"ALTER TABLE {FILES} DROP CONSTRAINT IF EXISTS {CK_VOID}")
    op.execute(f"ALTER TABLE {FILES} DROP CONSTRAINT IF EXISTS {CK_SIZE}")

    # Repair.
    off_truck = _count(
        conn,
        f"UPDATE {FILES} SET voided_at = NULL, voided_by_name = NULL, void_reason = NULL "
        "WHERE truck_id IS NULL AND (voided_at IS NOT NULL OR void_reason IS NOT NULL "
        "OR voided_by_name IS NOT NULL)",
    )
    reasonless = _count(
        conn,
        f"UPDATE {FILES} SET voided_at = NULL, voided_by_name = NULL, void_reason = NULL "
        "WHERE voided_at IS NOT NULL AND btrim(coalesce(void_reason, '')) = ''",
    )
    markless = _count(
        conn,
        f"UPDATE {FILES} SET void_reason = NULL, voided_by_name = NULL "
        "WHERE voided_at IS NULL AND (void_reason IS NOT NULL OR voided_by_name IS NOT NULL)",
    )

    # Constrain.
    op.create_check_constraint(CK_SIZE, FILES, NEW_SIZE_SQL)
    op.create_check_constraint(CK_VOID, FILES, VOID_SQL)
    print(
        f"[MIGRATION] {FILES}: {off_truck} marks off a truck, {reasonless} marks without "
        f"a reason and {markless} reasons without a mark repaired; the size limit is "
        f"{NEW_MAX_BYTES} bytes"
    )


def downgrade() -> None:
    conn = op.get_bind()
    voided = conn.exec_driver_sql(
        f"SELECT count(*) FROM {FILES} WHERE voided_at IS NOT NULL"
    ).scalar_one()
    heavy = conn.exec_driver_sql(
        f"SELECT count(*) FROM {FILES} WHERE size_bytes > {OLD_MAX_BYTES}"
    ).scalar_one()
    op.drop_constraint(CK_VOID, FILES, type_="check")
    op.drop_constraint(CK_SIZE, FILES, type_="check")
    op.execute(
        f"ALTER TABLE {FILES} DROP COLUMN void_reason, DROP COLUMN voided_by_name, "
        "DROP COLUMN voided_at"
    )
    # The bytes are never dropped: a file above 5 MiB keeps its row and the
    # CHECK skips the rows it finds (NOT VALID); every new row meets it.
    op.execute(ADD_OLD_SIZE_NOT_VALID if heavy else ADD_OLD_SIZE)
    print(
        f"[MIGRATION] {FILES}: {voided} files taken off come back live; "
        f"{heavy} files above {OLD_MAX_BYTES} bytes kept under a NOT VALID check"
    )
