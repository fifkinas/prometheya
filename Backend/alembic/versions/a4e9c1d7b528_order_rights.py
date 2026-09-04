"""Writing an order and approving one become two rights

Revision ID: a4e9c1d7b528
Revises: c2d7f4b8e163
Create Date: 2026-09-04

Batch «Ж-0». The orders system needs a person who writes an order down (the
accountant, who is the one the customer talks to) and a person who decides the
plant will build it. Shipping that as one `orders` right would make the author
of a request its own approver, which is the shape of mistake `manage_posts`,
`export_salary` and `archive_workers` were each split off to avoid.

**Who is seeded.** Unlike those three, neither capability existed anywhere
before this migration — there was no order UI at all — so there is no prior
holder to follow. The seed therefore follows `manage_system`, the top tier:
whoever runs the plant can enter an order and approve one from day one, and
the feature does not ship behind a door nobody holds. The accountant's own
bundle is built in «Системні ролі» afterwards, holding `manage_orders` alone
— that is a director's decision about a named person, not a migration's.

`ON CONFLICT DO NOTHING` throughout: a right already ticked by hand must not
fail the deploy on a duplicate row.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "a4e9c1d7b528"
down_revision: str | None = "c2d7f4b8e163"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ORDER_RIGHTS = ("manage_orders", "approve_orders")

# The capability the seed follows. Not «who held orders yesterday» — nobody did.
SEED_FROM = "manage_system"


def upgrade() -> None:
    bind = op.get_bind()

    for right in ORDER_RIGHTS:
        granted = bind.execute(
            sa.text(
                "INSERT INTO role_permissions (role_code, permission_code) "
                "SELECT DISTINCT rp.role_code, :right "
                "FROM role_permissions rp "
                "WHERE rp.permission_code = :source "
                "ON CONFLICT DO NOTHING"
            ).bindparams(right=right, source=SEED_FROM)
        ).rowcount

        # Zero means `roles` is empty and the plant is running on BUILTIN_ROLES
        # — survivable by design, but worth seeing in the deploy log.
        print(f"[МІГРАЦІЯ] Наборів прав, що отримали «{right}»: {granted}")


def downgrade() -> None:
    op.execute(
        sa.text("DELETE FROM role_permissions WHERE permission_code = ANY(:rights)").bindparams(
            rights=list(ORDER_RIGHTS)
        )
    )
