"""A promotion no longer needs Telegram first

Revision ID: c1f7b4e3d902
Revises: a4e7c2b9f513
Create Date: 2026-08-19

Promoting somebody into a role that signs in with a password used to be
refused outright until their Telegram was linked. That refusal was the first
of three walls, and not the one that mattered: linking Telegram means proving
who you are to the bot with a password, and a shop-floor worker has none —
`password_hash` and `pin_code` are both NULL for everyone who only ever
scanned a QR code. Three guesses in the bot then locked the account for
fifteen minutes. Nothing in the system could issue that first password; the
managers who have one got it typed into the database by hand.

Three columns carry the way out:

  must_change_password — a director-issued password is temporary by
    construction. NOT NULL with a server default, for the reason every other
    boolean on this table is: a NULL here reads as neither true nor false in
    the filters and the flag silently stops applying.

  role_notice_from / role_notice_at — the role the person wore BEFORE the
    change, and when it changed. The new role is `system_role`, so one column
    holds the whole message «X → Y». Both are cleared together when the person
    acknowledges the notice, which is why the pair is nullable: NULL means
    "nothing to tell them", the state almost every row is in almost always.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "c1f7b4e3d902"
down_revision: str | None = "a4e7c2b9f513"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # IF NOT EXISTS throughout: the production schema was built by create_all()
    # and has drifted from the models, so a bare ADD COLUMN can abort a whole
    # deployment over a column that is already there (same reasoning as
    # 7cb62549afdc).
    op.execute(
        "ALTER TABLE workers ADD COLUMN IF NOT EXISTS "
        "must_change_password BOOLEAN NOT NULL DEFAULT false"
    )
    op.execute("ALTER TABLE workers ADD COLUMN IF NOT EXISTS role_notice_from VARCHAR")
    op.execute(
        "ALTER TABLE workers ADD COLUMN IF NOT EXISTS role_notice_at TIMESTAMP WITH TIME ZONE"
    )

    # Repair before the rule, on the off-chance the column already existed
    # nullable from a hand-made schema: SET NOT NULL below would fail on those
    # rows, and the failure would arrive from a statement that cannot explain
    # itself (invariant 10).
    op.execute("UPDATE workers SET must_change_password = false WHERE must_change_password IS NULL")
    op.alter_column(
        "workers",
        "must_change_password",
        existing_type=sa.BOOLEAN(),
        server_default=sa.text("false"),
        nullable=False,
    )


def downgrade() -> None:
    op.drop_column("workers", "role_notice_at")
    op.drop_column("workers", "role_notice_from")
    op.drop_column("workers", "must_change_password")
