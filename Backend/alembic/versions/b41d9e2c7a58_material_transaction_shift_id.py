"""Attribute automatic write-offs to the shift that caused them

Revision ID: b41d9e2c7a58
Revises: ac819c646915
Create Date: 2026-08-08

`material_transactions` recorded *that* material was written off against output,
but not *which shift* the output belonged to. Two consequences:

1. A shift report that arrived twice -- which the tablet's offline queue does by
   design whenever a response is lost -- deducted the same material again, and
   nothing in the ledger could tell the second write-off from a genuine second
   day's consumption. Stock drifted down with no matching production, and the
   audit trail agreed with the wrong number.
2. Nobody could answer "what did shift N consume?" without re-deriving it from
   the bill of materials, which is exactly the inference that went wrong.

With `shift_id` the already-deducted quantity is a fact that can be read back,
so a re-sent report applies the *difference* rather than the whole amount again.

Existing rows keep NULL: their shift is genuinely unknown and inventing one would
be worse than admitting it. Manual IN/OUT movements have no shift and stay NULL
for good.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "b41d9e2c7a58"
down_revision: str | None = "ac819c646915"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "material_transactions",
        sa.Column("shift_id", sa.Integer(), nullable=True),
    )
    # SET NULL, not CASCADE: cleanup_old_shifts deletes shifts over 90 days old,
    # and the warehouse ledger is a financial record that must outlive them. The
    # movement stays, it just stops naming a shift that no longer exists.
    op.create_foreign_key(
        "fk_material_transactions_shift_id",
        "material_transactions",
        "shifts",
        ["shift_id"],
        ["id"],
        ondelete="SET NULL",
    )
    # The lookup on the sync path: "what has this shift already been charged?"
    # It runs inside the request that closes a shift, so it may not be a seq scan
    # over the whole ledger.
    op.create_index(
        "ix_material_transactions_shift_id",
        "material_transactions",
        ["shift_id"],
    )


def downgrade() -> None:
    op.drop_index("ix_material_transactions_shift_id", table_name="material_transactions")
    op.drop_constraint(
        "fk_material_transactions_shift_id",
        "material_transactions",
        type_="foreignkey",
    )
    op.drop_column("material_transactions", "shift_id")
