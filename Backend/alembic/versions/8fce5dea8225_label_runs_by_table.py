"""«ДР-6»: label runs by table, newest first.

Revision ID: 8fce5dea8225
Revises: d4a9e2c7b158
Create Date: 2026-11-28

Plan P-169 (27.11.2026). The «Передрукувати» pane of a table now reads the
labels that table printed from the database, starting from `label_runs` by
`workplace_id` -- and no index of `label_runs` started with the table. This
adds `ix_label_runs_workplace_created (workplace_id, created_at)` and nothing
else: no row is read, written or repaired (invariant 10 has nothing to
repair here). Down drops the index.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "8fce5dea8225"
down_revision: str | Sequence[str] | None = "d4a9e2c7b158"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_index(
        "ix_label_runs_workplace_created",
        "label_runs",
        ["workplace_id", "created_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_label_runs_workplace_created", table_name="label_runs")
