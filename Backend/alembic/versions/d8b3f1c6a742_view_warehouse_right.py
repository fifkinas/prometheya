"""The warehouse door gets its own key

Revision ID: d8b3f1c6a742
Revises: c1f7b4e3d902
Create Date: 2026-08-20

`/warehouse` — the screen and the two GET routes behind it — was gated on
VIEW_ALL_LOGS. So was the attendance calendar. That is fine until somebody has
to hold one and not the other, which is exactly what the owner asked for on
19.08.2026: an HR manager who sees the calendar and nothing else.

Neither of the two obvious moves works. Taking VIEW_ALL_LOGS off `hr` takes
the calendar with it. Re-gating the warehouse reads on MANAGE_WAREHOUSE shuts
the screen to everyone who may look but not touch. So the read becomes a right
of its own, and this migration hands it to everyone who has it today.

**Who is seeded, and why it is not just the builtin bundles.** The usual rule
for a new right is «seed the bundles that shipped with the code and leave the
director's own inventions alone» (see b7d1c93a0f45). It does not apply here,
because this right is not new capability being handed out — it is existing
capability being given a name. A bundle the director built with VIEW_ALL_LOGS
opens the warehouse today, and a migration that skipped it would quietly take
that away. So the seed follows the capability: every bundle holding
VIEW_ALL_LOGS keeps the warehouse.

Two adjustments to that:

- `hr` is excluded by code. That is the owner's instruction and the reason the
  right exists at all.
- MANAGE_WAREHOUSE holders are included even without VIEW_ALL_LOGS. Such a
  bundle could write stock but not read it — the screen posted transactions it
  could not display. Granting the read repairs a bundle that only half worked,
  and hands out nothing: writing stock is strictly the larger power.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "d8b3f1c6a742"
down_revision: str | None = "c1f7b4e3d902"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

VIEW_WAREHOUSE = "view_warehouse"

# The bundle that must NOT come out of this with a warehouse. Matched by code,
# so renaming its label changes nothing here.
EXCLUDED_ROLE = "hr"


def upgrade() -> None:
    bind = op.get_bind()

    granted = bind.execute(
        sa.text(
            "INSERT INTO role_permissions (role_code, permission_code) "
            "SELECT DISTINCT rp.role_code, :view "
            "FROM role_permissions rp "
            "WHERE rp.permission_code IN ('view_all_logs', 'manage_warehouse') "
            "  AND rp.role_code <> :excluded "
            "ON CONFLICT DO NOTHING"
        ).bindparams(view=VIEW_WAREHOUSE, excluded=EXCLUDED_ROLE)
    ).rowcount
    # A number in the deploy log is what tells a seed that found nothing to do
    # from a seed that never ran. Zero here means `roles` is empty and the
    # plant is running on BUILTIN_ROLES — survivable by design, but worth
    # seeing in the log rather than guessing at later.
    print(f"[МІГРАЦІЯ] Наборів прав, що отримали «{VIEW_WAREHOUSE}»: {granted}")


def downgrade() -> None:
    op.execute(
        sa.text("DELETE FROM role_permissions WHERE permission_code = :view").bindparams(
            view=VIEW_WAREHOUSE
        )
    )
