"""Archiving splits off deletion

Revision ID: d4b7e2a9c163
Revises: f2c7a91e4d63
Create Date: 2026-08-29

«This person has left» lands on the HR manager's desk first — she registers
everybody and keeps their cards — but the only right that could put somebody
into the archive was DELETE_WORKERS, which also deletes outright: the row
gone, the payroll number back in circulation, the name off every printed
report. The archive is reversible and the deletion is not, and the owner's
ask of 28.08.2026 is that HR holds the first without the second.

**Who is seeded.** The capability was inside DELETE_WORKERS, so every bundle
holding that right keeps what it could already do — «Керівник», «Програміст»
and «Бригадир» by capability, exactly like the view_warehouse split. Plus
`hr` by code, which is the grant this migration exists for. A bundle the
director invented without DELETE_WORKERS gains nothing: it never had the
door, and a rights migration hands out names for capabilities, not new keys.

ON CONFLICT DO NOTHING throughout: a right somebody has already ticked by
hand in «Системні ролі» must not fail the deploy with a duplicate row.

The rank ladder is untouched. Holding the right still reaches nobody at or
above the holder's own rank, and management still leaves the roster only
from the top tier — that refusal lives in `services/admin_archive.py`.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "d4b7e2a9c163"
down_revision: str | None = "f2c7a91e4d63"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ARCHIVE_WORKERS = "archive_workers"

# Granted by code as well as by capability, and for a stated reason.
HR_ROLE = "hr"


def upgrade() -> None:
    bind = op.get_bind()

    granted = bind.execute(
        sa.text(
            "INSERT INTO role_permissions (role_code, permission_code) "
            "SELECT DISTINCT rp.role_code, :archive "
            "FROM role_permissions rp "
            "WHERE rp.permission_code = 'delete_workers' "
            "ON CONFLICT DO NOTHING"
        ).bindparams(archive=ARCHIVE_WORKERS)
    ).rowcount

    to_hr = bind.execute(
        sa.text(
            "INSERT INTO role_permissions (role_code, permission_code) "
            "SELECT r.code, :archive FROM roles r WHERE r.code = :hr "
            "ON CONFLICT DO NOTHING"
        ).bindparams(archive=ARCHIVE_WORKERS, hr=HR_ROLE)
    ).rowcount

    # Zero on both lines means `roles` is empty and the plant is running on
    # BUILTIN_ROLES — survivable by design, but worth seeing in the log.
    print(f"[МІГРАЦІЯ] Наборів прав, що отримали «{ARCHIVE_WORKERS}»: {granted}")
    print(f"[МІГРАЦІЯ] HR-Менеджер отримав «{ARCHIVE_WORKERS}»: {to_hr}")


def downgrade() -> None:
    op.execute(
        sa.text("DELETE FROM role_permissions WHERE permission_code = :archive").bindparams(
            archive=ARCHIVE_WORKERS
        )
    )
