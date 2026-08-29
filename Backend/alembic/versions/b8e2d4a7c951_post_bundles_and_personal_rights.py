"""Every post carries its own rights, and a person carries their deviations

Revision ID: b8e2d4a7c951
Revises: d4b7e2a9c163
Create Date: 2026-08-29

Until now a person's rights were whatever bundle somebody remembered to pick
in the dossier, and the post dictionary only *suggested* one at registration.
The owner's ask of 29.08.2026 inverts that: the post is the source of rights
(«к спецификациям сделать базовые права»), and the dossier edits per-person
checkbox deviations on top («в досье огромнейший список прав, поиск, галочки»).
Effective rights = post bundle ∪ granted − revoked.

What this migration does, in order (invariant 10 — repair before constrain):

1.  adds the three columns: `roles.is_post_base`, and the two overlay arrays
    on `workers`. Bare ADD COLUMN IF NOT EXISTS first, NULL repair, then
    NOT NULL — the production schema has drifted from the history before,
    and a hand-added nullable copy of a column must not fail the deploy;
2.  repairs any row where a right sits in both arrays — the revocation wins,
    because the safe direction for a repair of *rights* is always fewer —
    and only then adds `ck_workers_permission_overlap`;
3.  clones a hidden bundle `post_{id}` for EVERY dictionary post, retired
    ones included: a retired post still has wearers, and their next rights
    reset needs a base to land on. The clone source is the post's current
    `default_role_code` — except the two senior trades, which clone from
    «Старший»: the dictionary column was never allowed to say `senior`
    (a long-session default was refused at registration), so the suggestion
    machinery kept that mapping in code, and the honest base of those posts
    is what their holders were actually handed;
4.  repoints each post's `default_role_code` at its clone;
5.  repoints ONLY the no-op wearers — people whose `system_role` equals the
    clone source of their own post. Their rights, rank and cookies are
    identical by construction, so no session is revoked and nobody notices.
    Everybody else (NULL post, or wearing a bundle above their post's base)
    keeps their row and migrates naturally at their next post change;
6.  converts `is_elite` into the array it always was: an elite whose bundle
    does not already open the panel gets `access_control_panel` granted.
    The column itself STAYS for one release, unread — it is the cheap
    rollback: the downgrade deletes the arrays, and the old code reads
    `is_elite` again exactly as before.

The seed is written out literally rather than imported from the application
(same reasoning as f2a6c9b4d817): a migration has to reproduce 29 August 2026
forever, not whatever the code says next year.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "b8e2d4a7c951"
down_revision: str | None = "d4b7e2a9c163"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Mirrors core/role_registry.py POST_ROLE_PREFIX, spelled out on purpose.
POST_PREFIX = "post_"

# The two posts whose real base was kept in code (SENIOR_POST_BUNDLES) because
# the dictionary column was forbidden to name a long-session bundle.
SENIOR_POSTS = {"senior_solderer": "senior", "senior_welder": "senior"}

# Post bundles sort behind every human-ordered bundle in «Системні ролі» —
# they are hidden from that panel anyway, but a filter can slip.
POST_DISPLAY_BASE = 900

# The one permission the retired is_elite switch ever granted.
PANEL = "access_control_panel"

# The floor, for a downgrade that cannot reconstruct a better answer.
DEFAULT_ROLE_CODE = "worker"


def upgrade() -> None:
    bind = op.get_bind()

    # --- 1. The columns ------------------------------------------------------
    op.execute("ALTER TABLE roles ADD COLUMN IF NOT EXISTS is_post_base BOOLEAN")
    op.execute("UPDATE roles SET is_post_base = false WHERE is_post_base IS NULL")
    op.execute(
        "ALTER TABLE roles ALTER COLUMN is_post_base SET DEFAULT false, "
        "ALTER COLUMN is_post_base SET NOT NULL"
    )
    for column in ("granted_permissions", "revoked_permissions"):
        op.execute(f"ALTER TABLE workers ADD COLUMN IF NOT EXISTS {column} VARCHAR[]")
        op.execute(f"UPDATE workers SET {column} = '{{}}' WHERE {column} IS NULL")
        op.execute(
            f"ALTER TABLE workers ALTER COLUMN {column} SET DEFAULT '{{}}', "
            f"ALTER COLUMN {column} SET NOT NULL"
        )

    # --- 2. Repair the overlap, then forbid it (invariant 10) ----------------
    # Possible only on a database where the arrays were added by hand, but
    # that is exactly the database this file has to survive. The revocation
    # wins: a repair may hand back fewer rights than intended, never more.
    op.execute(
        sa.text(
            "INSERT INTO admin_action_logs (admin_name, action_type, description, timestamp) "
            "SELECT 'Система', 'Доступ', "
            "'Право одночасно надано і знято у ' || full_name || ' — знято з наданих', NOW() "
            "FROM workers WHERE granted_permissions && revoked_permissions"
        )
    )
    overlaps = bind.execute(
        sa.text(
            "UPDATE workers SET granted_permissions = ("
            "  SELECT COALESCE(array_agg(p ORDER BY p), '{}') "
            "  FROM unnest(granted_permissions) AS p "
            "  WHERE NOT (p = ANY(revoked_permissions))"
            ") WHERE granted_permissions && revoked_permissions"
        )
    ).rowcount
    if overlaps:
        print(f"[МІГРАЦІЯ] Працівників із перетином наданих і знятих прав виправлено: {overlaps}")

    op.execute("ALTER TABLE workers DROP CONSTRAINT IF EXISTS ck_workers_permission_overlap")
    op.execute(
        "ALTER TABLE workers ADD CONSTRAINT ck_workers_permission_overlap "
        "CHECK (NOT (granted_permissions && revoked_permissions))"
    )

    # --- 3—5. A bundle per post, and the pointers onto it --------------------
    specs = bind.execute(
        sa.text("SELECT id, code, display_order, default_role_code FROM specializations")
    ).all()

    cloned = 0
    repointed_posts = 0
    repointed_wearers = 0
    for spec in specs:
        post_code = f"{POST_PREFIX}{spec.id}"
        source = SENIOR_POSTS.get(spec.code, spec.default_role_code)
        if source is None or source.startswith(POST_PREFIX):
            # A previous run of this very migration already got here.
            continue
        source_exists = bind.execute(
            sa.text("SELECT 1 FROM roles WHERE code = :code").bindparams(code=source)
        ).scalar()
        if not source_exists:
            # An empty or hand-gutted roles table. The FK under
            # default_role_code keeps the post consistent as it stands, and
            # inventing a base from nothing is a security decision no
            # migration gets to make.
            print(f"[МІГРАЦІЯ] Посада «{spec.code}»: набору «{source}» не існує — пропущено")
            continue

        cloned += bind.execute(
            sa.text(
                "INSERT INTO roles (code, label_uk, rank, display_order, "
                "is_builtin, is_management, long_session, is_post_base) "
                "SELECT :post, LEFT(:label, 60), r.rank, :place, "
                "false, r.is_management, r.long_session, true "
                "FROM roles r WHERE r.code = :source "
                "ON CONFLICT (code) DO NOTHING"
            ).bindparams(
                post=post_code,
                label=spec.code,
                place=POST_DISPLAY_BASE + spec.display_order,
                source=source,
            )
        ).rowcount
        op.execute(
            sa.text(
                "INSERT INTO role_permissions (role_code, permission_code) "
                "SELECT :post, rp.permission_code FROM role_permissions rp "
                "WHERE rp.role_code = :source "
                "ON CONFLICT DO NOTHING"
            ).bindparams(post=post_code, source=source)
        )

        # No-op wearers only: same code as the clone source of their own
        # post, therefore the same rights and rank under a different name.
        # No token bump, no session revoke — nobody's cookie notices.
        repointed_wearers += bind.execute(
            sa.text(
                "UPDATE workers SET system_role = :post "
                "WHERE specialization = :spec AND system_role = :source"
            ).bindparams(post=post_code, spec=spec.code, source=source)
        ).rowcount

        repointed_posts += bind.execute(
            sa.text(
                "UPDATE specializations SET default_role_code = :post WHERE id = :id"
            ).bindparams(post=post_code, id=spec.id)
        ).rowcount

    print(f"[МІГРАЦІЯ] Посадних наборів створено: {cloned}")
    print(f"[МІГРАЦІЯ] Посад переведено на власний набір: {repointed_posts}")
    print(
        f"[МІГРАЦІЯ] Працівників переведено на посадний набір (без змін у правах): {repointed_wearers}"
    )

    # --- 6. is_elite becomes a granted right ---------------------------------
    # Only where it granted anything: an elite whose bundle already opens the
    # panel held a switch that did nothing, and writing a redundant grant
    # would show a false «змінено вручну» badge in the new dossier tab.
    # A revoked entry (hand drift) stands — the CHECK above is the law now.
    elites = bind.execute(
        sa.text(
            "UPDATE workers SET granted_permissions = "
            "array_append(granted_permissions, :panel_code) "
            "WHERE is_elite IS TRUE "
            "AND NOT (:panel_code = ANY(granted_permissions)) "
            "AND NOT (:panel_code = ANY(revoked_permissions)) "
            "AND NOT EXISTS (SELECT 1 FROM role_permissions rp "
            "  WHERE rp.role_code = workers.system_role "
            "  AND rp.permission_code = :panel_code)"
        ).bindparams(panel_code=PANEL)
    ).rowcount
    print(f"[МІГРАЦІЯ] Елітний доступ перенесено в особисті права: {elites}")


def downgrade() -> None:
    """Back to bundles picked by hand. `is_elite` was never cleared, so the
    old panel switch resumes exactly where it stopped; what IS lost is any
    checkbox somebody granted or revoked after the upgrade — those arrays
    have no representation in the old world.
    """
    bind = op.get_bind()

    # Every post bundle goes back to the bundle it was cloned from. The
    # source was not recorded, so it is reconstructed: a non-post bundle
    # with the same rank, flags and exact permission set IS the source
    # unless the base was edited after the upgrade — in which case the
    # floor(«Працівник») is the only honest fallback, same as f2a6c9b4d817.
    held: dict[str, set[str]] = {}
    for role_code, permission_code in bind.execute(
        sa.text("SELECT role_code, permission_code FROM role_permissions")
    ):
        held.setdefault(role_code, set()).add(permission_code)

    roles = bind.execute(
        sa.text(
            "SELECT code, rank, is_management, long_session, is_builtin, is_post_base FROM roles"
        )
    ).all()
    candidates = [r for r in roles if not r.is_post_base]
    demoted = 0
    sources: dict[str, str] = {}
    for post in (r for r in roles if r.is_post_base):
        matches = sorted(
            (
                c
                for c in candidates
                if (c.rank, c.is_management, c.long_session)
                == (post.rank, post.is_management, post.long_session)
                and held.get(c.code, set()) == held.get(post.code, set())
            ),
            key=lambda c: (not c.is_builtin, c.code),
        )
        sources[post.code] = matches[0].code if matches else DEFAULT_ROLE_CODE
        if not matches:
            demoted += 1
            print(
                f"[МІГРАЦІЯ] Наборові «{post.code}» немає відповідника — повернення на «Працівник»"
            )
    if demoted:
        print(f"[МІГРАЦІЯ] Посадних наборів без відповідника: {demoted}")

    # The dictionary first, while the FK can still land on the old bundles.
    # The senior trades go back to «Працівник» regardless of their clone
    # source: the column was never allowed to say `senior` — the old code
    # kept that mapping in SENIOR_POST_BUNDLES and would hand out password
    # logins at registration if the row said it out loud.
    for spec in bind.execute(
        sa.text("SELECT id, code, default_role_code FROM specializations")
    ).all():
        source = sources.get(spec.default_role_code)
        if source is None:
            continue
        if spec.code in SENIOR_POSTS:
            source = DEFAULT_ROLE_CODE
        op.execute(
            sa.text(
                "UPDATE specializations SET default_role_code = :source WHERE id = :id"
            ).bindparams(source=source, id=spec.id)
        )
    for post_code, source in sources.items():
        op.execute(
            sa.text(
                "UPDATE workers SET system_role = :source WHERE system_role = :post"
            ).bindparams(source=source, post=post_code)
        )

    # role_permissions rows go with their bundle (FK is ON DELETE CASCADE).
    op.execute("DELETE FROM roles WHERE is_post_base")

    op.execute("ALTER TABLE workers DROP CONSTRAINT IF EXISTS ck_workers_permission_overlap")
    op.execute("ALTER TABLE workers DROP COLUMN IF EXISTS granted_permissions")
    op.execute("ALTER TABLE workers DROP COLUMN IF EXISTS revoked_permissions")
    op.execute("ALTER TABLE roles DROP COLUMN IF EXISTS is_post_base")
