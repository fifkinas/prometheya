"""Seeing the site through somebody else's eyes: `view_as_other`

Revision ID: f1b3c5e7a802
Revises: e9a2b4d6f691
Create Date: 2026-09-11

Batch «К», item «К-N15» (owner, 11.09.2026, question 18a). A director is told
«у мене цього не видно» and has no way to see what that person sees. Rights
are four layers deep since «Д1» -- the post's base bundle, its rights,
a personal grant, a personal revocation -- and reading those four off a screen
is not the same thing as looking at the screen they add up to.

This migration ships ONE thing: the right, and the single bundle that holds
it. The route it guards (`POST /admin/view-as/{worker_id}`, a second cookie,
GET-only, thirty minutes) arrives with the rest of the item; a right whose
route is not built yet guards nothing and hands out nothing, which is the
order `delete_action_logs` shipped in on 27.08.2026 as well.

**Seeded to «Програміст» and to nobody else** -- the `delete_action_logs`
precedent exactly. Wearing somebody else's screen is maintenance, the answer
to «чому в нього цього немає», and not management: the director is who the
journal is a record OF, and the same argument holds for a mode in which one
person's session draws another person's site. Like every right it is data, so
the owner can tick it onto any bundle in «Системні ролі» the day he wants it
there; a migration may not do that for him.

**One arm, not three.** This is a new capability and not a split: nobody could
see the site as anybody yesterday, so nobody can lose anything today, and
there is no personal-overlay arm to carry (the reason `e3a9f6c1b724` needed
two does not arise here). The single arm goes by code and only while the row
is still `is_builtin`, the guard `a3f7d1c5e982` and `e3a9f6c1b724` both use: a
row under a builtin code that is not the image's is somebody's own bundle, and
this file does not reach into it.

`ON CONFLICT DO NOTHING`, because the row may be there already -- a plant that
re-runs the seed, or a director who ticked the right in «Системні ролі»
between a deploy and a rollback, must not meet `uq_role_permissions_role_perm`
and stop the backend from starting. The count in the log is of bundles the
seed actually reached, so a zero is a fact about this database rather than a
failure: an empty `roles` table means the plant is running on BUILTIN_ROLES,
which carries the right itself.

The downgrade strips the code from `role_permissions` wherever it was ticked,
and from both personal arrays: one release back the enum has no such member,
and the registry skips an unknown code with a warning on every refresh.

Every value is spelled out rather than imported from `core.*`: a migration has
to reproduce 11 September 2026 forever, and an import reproduces whatever the
other file says next year.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "f1b3c5e7a802"
down_revision: str | None = "e9a2b4d6f691"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

VIEW_AS_OTHER = "view_as_other"
RIGHTS = [VIEW_AS_OTHER]

# The one builtin bundle that ships with it. test_k_schema.py holds this list
# against BUILTIN_ROLES, the way test_production_schema.py does for the floor.
BUILTIN_HOLDERS = ["programmer"]

# Copied in shape from a3f7d1c5e982's first arm: by code, only while the row
# is still the image's, and counting the bundles actually reached.
BUILTIN_ARM = (
    "WITH added AS ("
    "INSERT INTO role_permissions (role_code, permission_code) "
    "SELECT r.code, p.code FROM roles r CROSS JOIN unnest(CAST(:rights AS text[])) AS p(code) "
    "WHERE r.code = ANY(CAST(:codes AS text[])) AND r.is_builtin "
    "ON CONFLICT DO NOTHING RETURNING role_code"
    ") SELECT count(DISTINCT role_code) FROM added"
)


def upgrade() -> None:
    conn = op.get_bind()
    seeded = conn.execute(
        sa.text(BUILTIN_ARM), {"rights": RIGHTS, "codes": BUILTIN_HOLDERS}
    ).scalar()
    print(f"[МІГРАЦІЯ] Вбудованих наборів, що отримали «{VIEW_AS_OTHER}»: {seeded}")


def downgrade() -> None:
    conn = op.get_bind()
    # Wherever it was ticked, not only where it was seeded: one release back
    # the enum has no such member, and every row naming it is a warning on
    # each refresh of the registry. The personal arrays for the same reason.
    conn.execute(
        sa.text("DELETE FROM role_permissions WHERE permission_code = :right"),
        {"right": VIEW_AS_OTHER},
    )
    conn.execute(
        sa.text(
            "UPDATE workers SET "
            "granted_permissions = array_remove(granted_permissions, :right), "
            "revoked_permissions = array_remove(revoked_permissions, :right) "
            "WHERE granted_permissions && CAST(:rights AS varchar[]) "
            "OR revoked_permissions && CAST(:rights AS varchar[])"
        ),
        {"right": VIEW_AS_OTHER, "rights": RIGHTS},
    )
