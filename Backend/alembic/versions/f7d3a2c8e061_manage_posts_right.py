"""The posts dictionary gets its own key

Revision ID: f7d3a2c8e061
Revises: e5b1c8d7a390
Create Date: 2026-08-21

«Довідник посад» sat under MANAGE_SYSTEM, which is also the audit log, the
printer registry and «скинути явку за день». So the only way to let the HR
manager add a post was to hand her all of that — and the owner's instruction of
21.08.2026 is that adding a post is hers: she registers everybody, so she is
the one who finds out a post is missing, usually with the person standing in
front of her.

**Who is seeded, and why it is not just the builtin bundles.** Same reasoning
as d8b3f1c6a742: this right is not new capability being handed out, it is
existing capability being given a name. A bundle the director built with
MANAGE_SYSTEM manages posts today, and a migration that seeded only the
shipped bundles would quietly take that away. So the seed follows the
capability — every bundle holding MANAGE_SYSTEM keeps the dictionary — plus
`hr` by code, which is the whole reason the right exists.

What does NOT come with it is the rights matrix. Which bundle a post grants
stays a MANAGE_SYSTEM question, and `_assert_usable_as_post_default` already
refuses a post whose default outranks its author — so an HR manager cannot
mint a post that hands out more than she holds.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "f7d3a2c8e061"
down_revision: str | None = "e5b1c8d7a390"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

MANAGE_POSTS = "manage_posts"

# Granted by code as well as by capability. This one is the instruction.
HR_ROLE = "hr"


def upgrade() -> None:
    bind = op.get_bind()

    granted = bind.execute(
        sa.text(
            "INSERT INTO role_permissions (role_code, permission_code) "
            "SELECT DISTINCT rp.role_code, :posts "
            "FROM role_permissions rp "
            "WHERE rp.permission_code = 'manage_system' "
            "ON CONFLICT DO NOTHING"
        ).bindparams(posts=MANAGE_POSTS)
    ).rowcount

    # Separate statement rather than an OR in the one above: `hr` has never
    # held manage_system, so it is not part of «keep what you already had» —
    # it is the change itself, and it should read that way in the log.
    to_hr = bind.execute(
        sa.text(
            "INSERT INTO role_permissions (role_code, permission_code) "
            "SELECT r.code, :posts FROM roles r WHERE r.code = :hr "
            "ON CONFLICT DO NOTHING"
        ).bindparams(posts=MANAGE_POSTS, hr=HR_ROLE)
    ).rowcount

    # A number in the deploy log is what tells a seed that found nothing to do
    # from a seed that never ran. Zero on both lines means `roles` is empty and
    # the plant is running on BUILTIN_ROLES — survivable by design, but worth
    # seeing in the log rather than guessing at later.
    print(f"[МІГРАЦІЯ] Наборів прав, що отримали «{MANAGE_POSTS}»: {granted}")
    print(f"[МІГРАЦІЯ] HR-Менеджер отримав «{MANAGE_POSTS}»: {to_hr}")


def downgrade() -> None:
    op.execute(
        sa.text("DELETE FROM role_permissions WHERE permission_code = :posts").bindparams(
            posts=MANAGE_POSTS
        )
    )
