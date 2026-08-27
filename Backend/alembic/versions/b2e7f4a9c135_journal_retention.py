"""What the action journal may forget

Revision ID: b2e7f4a9c135
Revises: a3d7f1c9e582
Create Date: 2026-08-27

The journal has never been purged — there has never been a job that deletes
from `admin_action_logs` — and after 27.08.2026 that is a written rule rather
than an accident: it is never cleared wholesale, and a monthly pass removes
only the cosmetic entries older than thirty days.

`keep_forever` is that rule, in the schema (invariant 9), and it is a
**generated** column on purpose. Forty-six places in this codebase write a
journal row, and migrations write them too — `e5b2c8a41f36` records who lost a
role on deploy day, in raw SQL, past the ORM entirely. A column every writer
must remember to set is a column that will one day be wrong on exactly the row
somebody needs; a column the database computes cannot be.

The consequence is deliberate: changing the retention policy is a migration,
not an edit. For the journal of who did what to whom, that is the right price.
Which action types are cosmetic, and why «Ролі» and «Доступ» are not among
them, is in `core/journal_policy.py`.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "b2e7f4a9c135"
down_revision: str | None = "a3d7f1c9e582"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Spelled out here rather than imported from `core.journal_policy`, which holds
# the same list. A migration has to keep meaning what it meant on the day it
# ran, and a constant it imports is one somebody edits next spring — after
# which this file would read as having created a column it did not create. The
# generated expression is frozen into the schema anyway; the two are kept in
# step by the test that compares them, not by an import.
KEEP_FOREVER_SQL = "action_type NOT IN ('Профіль', 'Паролі', 'Фото')"


def upgrade() -> None:
    # No IF NOT EXISTS and no repair step: a generated column cannot arrive
    # already populated with something wrong, because nothing but the database
    # can write it. If the column is somehow already there the upgrade should
    # stop and be looked at, rather than quietly adopt whatever it holds.
    op.add_column(
        "admin_action_logs",
        sa.Column(
            "keep_forever",
            sa.Boolean(),
            sa.Computed(KEEP_FOREVER_SQL, persisted=True),
            nullable=False,
        ),
    )

    # A partial index over exactly the rows the monthly pass looks at. The
    # table is small today — a few hundred rows on the plant — but it is the
    # one table in this schema that only ever grows, and the pass is a DELETE
    # scanning for the oldest of a shrinking minority. Partial rather than
    # composite because the majority of rows are `keep_forever` and have no
    # business being in this index at all.
    op.create_index(
        "ix_admin_action_logs_purgeable",
        "admin_action_logs",
        ["timestamp"],
        postgresql_where=sa.text("NOT keep_forever"),
    )

    counted = (
        op.get_bind()
        .execute(sa.text("SELECT count(*) FROM admin_action_logs WHERE NOT keep_forever"))
        .scalar_one()
    )
    total = op.get_bind().execute(sa.text("SELECT count(*) FROM admin_action_logs")).scalar_one()
    print(f"[МІГРАЦІЯ] Записів журналу: {total}; з них косметичних: {counted}")


def downgrade() -> None:
    op.drop_index("ix_admin_action_logs_purgeable", table_name="admin_action_logs")
    op.drop_column("admin_action_logs", "keep_forever")
