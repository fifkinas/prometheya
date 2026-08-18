"""roles become data: named permission bundles, and posts that default to one

Revision ID: f2a6c9b4d817
Revises: c4e8b7d3f2a6
Create Date: 2026-08-18 18:20:00.000000

Until now a role was a key in a Python dictionary. Describing a job the seven
hardcoded roles did not already describe meant a deploy, so the plant either
misused an existing role or did without. This migration turns the bundle — the
*named set of rights* — into two tables the director edits from the panel:
`roles` and `role_permissions`. The rights themselves stay in the code, because
a permission is the name of a branch in a route guard.

The seed below is written out literally rather than imported from
core.role_registry on purpose. A migration has to reproduce the state of 18
August 2026 forever; a migration that imports today's application code
reproduces whatever that code says next year.

Order matters and is the whole of invariant 10 here:

1.  create the tables and seed the seven bundles — so `roles` is populated
    before anything points at it;
2.  give every post a default bundle;
3.  **repair** `workers.system_role` values no bundle covers, logging each one
    by name, because the FK below would otherwise fail and a failed migration
    is the factory not starting at six in the morning;
4.  only then swap `ck_workers_system_role` for the foreign key.

`scripts/check_migration_repairs.py` seeds a worker holding the role
«капитан» and proves step 3 rescues him instead of the upgrade dying on him.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "f2a6c9b4d817"
down_revision: str | None = "c4e8b7d3f2a6"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# The bundle everything falls back to: the least privileged thing in the system.
DEFAULT_ROLE_CODE = "worker"

# (code, label_uk, rank, display_order, is_management, long_session)
# Labels are Ukrainian: they are what the director reads in «Системні ролі».
BUILTIN_ROLES = [
    ("director", "Директор", 6, 10, True, True),
    ("super_admin", "Керівник", 6, 20, True, True),
    ("shift_supervisor", "Керівник зміни", 4, 30, True, True),
    ("sub_admin", "Бригадир", 3, 40, True, True),
    ("hr", "HR-Менеджер", 2, 50, True, True),
    ("senior", "Старший (вхід без QR)", 1, 60, False, True),
    ("worker", "Працівник", 0, 70, False, False),
]

_FULL = [
    "print_labels",
    "view_own_logs",
    "view_all_logs",
    "download_excel",
    "register_workers",
    "delete_workers",
    "submit_reports",
    "manage_warehouse",
    "manage_system",
    "access_control_panel",
]

BUILTIN_PERMISSIONS = {
    "director": _FULL,
    "super_admin": _FULL,
    "shift_supervisor": [
        "print_labels",
        "view_own_logs",
        "view_all_logs",
        "download_excel",
        "register_workers",
        "submit_reports",
    ],
    "sub_admin": [
        "print_labels",
        "view_own_logs",
        "view_all_logs",
        "download_excel",
        "register_workers",
        "delete_workers",
        "submit_reports",
    ],
    "hr": ["view_own_logs", "view_all_logs", "download_excel", "register_workers"],
    "senior": ["print_labels", "view_own_logs"],
    "worker": ["print_labels", "view_own_logs"],
}


def upgrade() -> None:
    bind = op.get_bind()

    # --- 1. The tables -------------------------------------------------------
    # Raw SQL with IF NOT EXISTS rather than op.create_table: the production
    # schema has drifted from the migration history before, and every statement
    # in this file has to survive being run against a database that already has
    # half of it.
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS roles (
            id SERIAL PRIMARY KEY,
            code VARCHAR(40) NOT NULL,
            label_uk VARCHAR(60) NOT NULL,
            rank INTEGER NOT NULL DEFAULT 0,
            display_order INTEGER NOT NULL DEFAULT 999,
            is_builtin BOOLEAN NOT NULL DEFAULT false,
            is_management BOOLEAN NOT NULL DEFAULT false,
            long_session BOOLEAN NOT NULL DEFAULT false,
            CONSTRAINT uq_roles_code UNIQUE (code),
            CONSTRAINT ck_roles_rank CHECK (rank >= 0 AND rank <= 6)
        )
        """
    )
    op.execute("CREATE INDEX IF NOT EXISTS ix_roles_id ON roles (id)")
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS role_permissions (
            id SERIAL PRIMARY KEY,
            role_code VARCHAR(40) NOT NULL,
            permission_code VARCHAR(40) NOT NULL,
            CONSTRAINT uq_role_permissions_role_perm UNIQUE (role_code, permission_code),
            CONSTRAINT fk_role_permissions_role_code FOREIGN KEY (role_code)
                REFERENCES roles (code) ON DELETE CASCADE
        )
        """
    )
    op.execute("CREATE INDEX IF NOT EXISTS ix_role_permissions_id ON role_permissions (id)")

    # --- 2. Seed the seven bundles the code shipped with ---------------------
    # ON CONFLICT DO NOTHING, not DO UPDATE: re-running this must not undo an
    # edit the director has since made from the panel.
    for code, label, rank, order, management, long_session in BUILTIN_ROLES:
        op.execute(
            sa.text(
                "INSERT INTO roles "
                "(code, label_uk, rank, display_order, is_builtin, is_management, long_session) "
                "VALUES (:code, :label, :rank, :order, true, :management, :long_session) "
                "ON CONFLICT (code) DO NOTHING"
            ).bindparams(
                code=code,
                label=label,
                rank=rank,
                order=order,
                management=management,
                long_session=long_session,
            )
        )
    for code, permissions in BUILTIN_PERMISSIONS.items():
        for permission in permissions:
            op.execute(
                sa.text(
                    "INSERT INTO role_permissions (role_code, permission_code) "
                    "VALUES (:code, :permission) ON CONFLICT DO NOTHING"
                ).bindparams(code=code, permission=permission)
            )

    # --- 3. Every post gets a default bundle ---------------------------------
    # Existing dictionary posts are all line jobs — management posts have never
    # been allowed into it (MANAGEMENT_SPECIALIZATIONS) — so «Працівник» is the
    # truthful default rather than a guess.
    op.execute(
        "ALTER TABLE specializations ADD COLUMN IF NOT EXISTS "
        "default_role_code VARCHAR(40) NOT NULL DEFAULT 'worker'"
    )
    orphan_posts = bind.execute(
        sa.text(
            "UPDATE specializations SET default_role_code = :fallback "
            "WHERE default_role_code IS NULL "
            "OR default_role_code NOT IN (SELECT code FROM roles)"
        ).bindparams(fallback=DEFAULT_ROLE_CODE)
    ).rowcount
    if orphan_posts:
        print(f"[МІГРАЦІЯ] Посад із невідомим набором прав виправлено: {orphan_posts}")

    # --- 4. Repair, then constrain (invariant 10) ----------------------------
    # A role nothing knows about grants nothing while still looking like a role,
    # so the person is locked out and the reason is invisible. Each rescue is
    # logged by name: this is somebody's access changing overnight, and the
    # director must be able to see whose and from what.
    op.execute(
        sa.text(
            "INSERT INTO admin_action_logs (admin_name, action_type, description, timestamp) "
            "SELECT 'Система', 'Ролі', "
            "'Невідома системна роль «' || COALESCE(system_role, '—') || '» у працівника ' "
            "|| full_name || ' — переведено на «Працівник»', NOW() "
            "FROM workers "
            "WHERE system_role IS NULL OR system_role NOT IN (SELECT code FROM roles)"
        )
    )
    orphan_workers = bind.execute(
        sa.text(
            "UPDATE workers SET system_role = :fallback "
            "WHERE system_role IS NULL OR system_role NOT IN (SELECT code FROM roles)"
        ).bindparams(fallback=DEFAULT_ROLE_CODE)
    ).rowcount
    if orphan_workers:
        print(
            f"[МІГРАЦІЯ] Працівників із невідомою роллю переведено на «Працівник»: {orphan_workers}"
        )

    # The CHECK named the seven roles literally; the closed set now lives in
    # `roles`, and the FK is what keeps it closed.
    op.execute("ALTER TABLE workers DROP CONSTRAINT IF EXISTS ck_workers_system_role")
    # DROP-then-ADD because Postgres has no ADD CONSTRAINT IF NOT EXISTS.
    op.execute("ALTER TABLE workers DROP CONSTRAINT IF EXISTS fk_workers_system_role")
    op.execute(
        "ALTER TABLE workers ADD CONSTRAINT fk_workers_system_role "
        "FOREIGN KEY (system_role) REFERENCES roles (code) ON DELETE RESTRICT"
    )
    op.execute(
        "ALTER TABLE specializations DROP CONSTRAINT IF EXISTS fk_specializations_default_role_code"
    )
    op.execute(
        "ALTER TABLE specializations ADD CONSTRAINT fk_specializations_default_role_code "
        "FOREIGN KEY (default_role_code) REFERENCES roles (code) ON DELETE RESTRICT"
    )


def downgrade() -> None:
    # Going back means the closed set of roles returns to the code, so anyone
    # wearing a bundle the code never knew about has to come back to «Працівник»
    # first — otherwise the restored CHECK cannot be created.
    op.execute(
        "UPDATE workers SET system_role = 'worker' WHERE system_role NOT IN "
        "('worker', 'senior', 'sub_admin', 'super_admin', 'shift_supervisor', 'director', 'hr')"
    )
    op.execute(
        "ALTER TABLE specializations DROP CONSTRAINT IF EXISTS fk_specializations_default_role_code"
    )
    op.execute("ALTER TABLE workers DROP CONSTRAINT IF EXISTS fk_workers_system_role")
    op.execute(
        "ALTER TABLE workers ADD CONSTRAINT ck_workers_system_role CHECK "
        "(system_role IN ('worker', 'senior', 'sub_admin', 'super_admin', "
        "'shift_supervisor', 'director', 'hr'))"
    )
    op.execute("ALTER TABLE specializations DROP COLUMN IF EXISTS default_role_code")
    op.execute("DROP TABLE IF EXISTS role_permissions")
    op.execute("DROP TABLE IF EXISTS roles")
