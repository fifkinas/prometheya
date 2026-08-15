"""allow 'senior' in ck_workers_system_role

Revision ID: b2c7e4a9d6f1
Revises: e9c4a7d2b5f8
Create Date: 2026-08-14

The new `senior` role («старший зварник/паяльщик»): a line worker who logs in
with password + Telegram like management (PASSWORD_2FA_ROLES in
core/security.py) but keeps worker permissions everywhere else.

No repair step: this migration only WIDENS the allowed set, so no existing
row can violate the new constraint — there is nothing to repair. (Contrast
docs/database.md's repair-then-constrain rule, which applies when a
constraint is introduced or tightened.)
"""

from collections.abc import Sequence

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "b2c7e4a9d6f1"
down_revision: str | None = "e9c4a7d2b5f8"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ROLES_WITH_SENIOR = (
    "('worker', 'senior', 'sub_admin', 'super_admin', 'shift_supervisor', 'director', 'hr')"
)
ROLES_WITHOUT_SENIOR = (
    "('worker', 'sub_admin', 'super_admin', 'shift_supervisor', 'director', 'hr')"
)


def upgrade() -> None:
    # A CHECK constraint cannot be altered in place — drop and recreate.
    # IF EXISTS: same defensive posture as the other constraint migrations.
    op.execute("ALTER TABLE workers DROP CONSTRAINT IF EXISTS ck_workers_system_role")
    op.create_check_constraint(
        "ck_workers_system_role",
        "workers",
        f"system_role IN {ROLES_WITH_SENIOR}",
    )


def downgrade() -> None:
    # Tightening back DOES need a repair: any senior must become a plain
    # worker first, or the recreated constraint refuses the table.
    op.execute("UPDATE workers SET system_role = 'worker' WHERE system_role = 'senior'")
    op.execute("ALTER TABLE workers DROP CONSTRAINT IF EXISTS ck_workers_system_role")
    op.create_check_constraint(
        "ck_workers_system_role",
        "workers",
        f"system_role IN {ROLES_WITHOUT_SENIOR}",
    )
