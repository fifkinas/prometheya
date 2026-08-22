"""Whether a person appears in their own attendance list

Revision ID: c8a1e4f60b39
Revises: b4e9a1f2c703
Create Date: 2026-08-22

The owner, 22.08.2026: «самого себя показывать нет смысла» — a foreman marking
his own crew has no business ticking himself in, because his presence is
already written when he submits the shift. That has been true in
get_allowed_workers for a long time; what was missing was the exception:
«нужно добавить опцию бригадиру в досье, может ли он себя отмечать или нет».

Hence a per-person column rather than a rule. FALSE for everybody, which is
exactly the behaviour the plant runs on today, so this migration changes
nothing on the day it lands — it only makes the existing rule adjustable.

NOT NULL with a server default, like every other boolean on `workers`: a NULL
would answer neither TRUE nor FALSE to `.is_(True)` and would decide somebody's
visibility with nothing on any screen to explain it. That defect has already
shipped once here (see is_hidden).
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "c8a1e4f60b39"
down_revision: str | None = "b4e9a1f2c703"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # IF NOT EXISTS, and the constraint applied separately afterwards, for the
    # reason c1f7b4e3d902 gives: the plant's schema was built by create_all()
    # and has drifted, so a bare ADD COLUMN can abort a whole deployment over a
    # column that is already there — and if it IS already there it may well be
    # nullable, which is the one shape this flag must never have.
    op.execute(
        "ALTER TABLE workers ADD COLUMN IF NOT EXISTS can_mark_self BOOLEAN NOT NULL DEFAULT false"
    )

    # Repair before the rule (invariant 10). Every reader of this flag asks
    # `.is_(True)`; a NULL is neither, so the person would be missing from
    # their own list for a reason nobody could see — and SET NOT NULL below
    # would abort on exactly those rows, from a statement that cannot explain
    # itself. Cheap on a table that holds one plant's staff.
    fixed = (
        op.get_bind()
        .execute(sa.text("UPDATE workers SET can_mark_self = false WHERE can_mark_self IS NULL"))
        .rowcount
    )
    print(f"[МІГРАЦІЯ] Рядків, де «може відмічати себе» було порожнім: {fixed}")

    op.alter_column(
        "workers",
        "can_mark_self",
        existing_type=sa.BOOLEAN(),
        server_default=sa.text("false"),
        nullable=False,
    )


def downgrade() -> None:
    op.drop_column("workers", "can_mark_self")
