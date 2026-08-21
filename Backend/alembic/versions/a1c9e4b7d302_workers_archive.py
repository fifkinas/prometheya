"""add workers.archived_at and workers.archived_by_id

Revision ID: a1c9e4b7d302
Revises: b3e7a1d5c084
Create Date: 2026-08-20 17:00:00.000000

Deleting a person was a real `DELETE`, and the payroll number went back into
circulation with them: `get_next_worker_code_async` fills the gaps from below,
so the next new hire was handed the number that had just been freed.

The owner, 20.08.2026: «помещаешь в архив — номер закрепляется за человеком».
An archived row reserves its own number for nothing extra — the
row stays and `unique_code` already carries a unique index. What was missing
was a way to say «this person no longer works here» without removing them.

Deliberately NOT `is_hidden`. Stealth is a director's decision about
visibility, with a 03:00 job that lifts it; the archive is a fact about
employment. Sharing a column would mean restoring somebody from the archive
could reveal a person who was hidden on purpose.

Both columns are new and nullable, so there is nothing to repair before a NOT
NULL — but the author FK gets the same defensive NULL-out that
c4e8b7d3f2a6 gives `stealth_set_by_id`, for a database whose history has been
hand-edited (invariant 10).
"""

from collections.abc import Sequence

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "a1c9e4b7d302"
down_revision: str | None = "b3e7a1d5c084"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # IF NOT EXISTS throughout: the production schema has drifted from the
    # migration history before, and both adds are idempotent.
    op.execute("ALTER TABLE workers ADD COLUMN IF NOT EXISTS archived_at TIMESTAMPTZ")
    op.execute("ALTER TABLE workers ADD COLUMN IF NOT EXISTS archived_by_id INTEGER")

    # An author pointing at a worker who no longer exists would fail the FK.
    op.execute(
        "UPDATE workers SET archived_by_id = NULL "
        "WHERE archived_by_id IS NOT NULL "
        "AND archived_by_id NOT IN (SELECT id FROM workers)"
    )

    op.execute("ALTER TABLE workers DROP CONSTRAINT IF EXISTS fk_workers_archived_by_id")
    op.create_foreign_key(
        "fk_workers_archived_by_id",
        "workers",
        "workers",
        ["archived_by_id"],
        ["id"],
        ondelete="SET NULL",
    )

    # Every roster surface now reads `archived_at IS NULL`, which is most of
    # the table — but the archive list reads the other side, and that one is
    # small and worth an index.
    op.execute("CREATE INDEX IF NOT EXISTS ix_workers_archived_at ON workers (archived_at)")


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS ix_workers_archived_at")
    op.drop_constraint("fk_workers_archived_by_id", "workers", type_="foreignkey")
    op.drop_column("workers", "archived_by_id")
    op.drop_column("workers", "archived_at")
