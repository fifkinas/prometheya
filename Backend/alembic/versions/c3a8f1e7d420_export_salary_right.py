"""Payroll gets its own key

Revision ID: c3a8f1e7d420
Revises: a9f4d21e6b70
Create Date: 2026-08-26

`/director/export/salary` was gated on VIEW_ALL_LOGS — one notch below the
attendance sheet sitting next to it in the same file, which asks for
DOWNLOAD_EXCEL. Both rights are held by «Бригадир», so every foreman could
download the earnings of every person in the plant, and switching the constant
to the neighbour's would have changed nothing at all (audit 26.08.2026, M-4).

**Who is seeded.** Not «keep whatever you had» this time: the point of the
right is that one group stops having it. Payroll goes to every bundle holding
MANAGE_SYSTEM — that is «Керівник» and any bundle the director built with the
same reach — plus `hr` by code. The HR manager already downloads the Excel
reports and registers everybody; taking the pay sheet away from her would be a
change nobody asked for. «Бригадир» is the group this migration is about, and
it is not on either list.

The right is data like every other, so the owner can move it without a
deploy in «Системні ролі» — tick it for «Бригадир» to put the sheet back,
untick it for HR to take it away.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "c3a8f1e7d420"
down_revision: str | None = "a9f4d21e6b70"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

EXPORT_SALARY = "export_salary"

# Granted by code as well as by capability, and for a stated reason.
HR_ROLE = "hr"


def upgrade() -> None:
    bind = op.get_bind()

    granted = bind.execute(
        sa.text(
            "INSERT INTO role_permissions (role_code, permission_code) "
            "SELECT DISTINCT rp.role_code, :salary "
            "FROM role_permissions rp "
            "WHERE rp.permission_code = 'manage_system' "
            "ON CONFLICT DO NOTHING"
        ).bindparams(salary=EXPORT_SALARY)
    ).rowcount

    to_hr = bind.execute(
        sa.text(
            "INSERT INTO role_permissions (role_code, permission_code) "
            "SELECT r.code, :salary FROM roles r WHERE r.code = :hr "
            "ON CONFLICT DO NOTHING"
        ).bindparams(salary=EXPORT_SALARY, hr=HR_ROLE)
    ).rowcount

    # Zero on both lines means `roles` is empty and the plant is running on
    # BUILTIN_ROLES — survivable by design, but worth seeing in the log.
    print(f"[МІГРАЦІЯ] Наборів прав, що отримали «{EXPORT_SALARY}»: {granted}")
    print(f"[МІГРАЦІЯ] HR-Менеджер отримав «{EXPORT_SALARY}»: {to_hr}")


def downgrade() -> None:
    op.execute(
        sa.text("DELETE FROM role_permissions WHERE permission_code = :salary").bindparams(
            salary=EXPORT_SALARY
        )
    )
