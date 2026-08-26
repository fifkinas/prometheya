"""«Директор» and «Керівник зміни» leave the access map

Revision ID: e5b2c8a41f36
Revises: c4e1b9d70f52
Create Date: 2026-08-26

Seven bundles were seeded in f2a6c9b4d817 because seven roles existed in the
code at the time. Two of them describe nothing the plant actually needs:

- **«Директор»** holds byte-for-byte the same fourteen rights as «Керівник»
  and sits at the same rank. Two names for one bundle is not a hierarchy, it
  is a coin toss in the dropdown, and the owner has been picking one at random
  for weeks. His instruction, 26.08.2026: move both holders to «Керівник» and
  take «Директор» out of the list.
- **«Керівник зміни»** has never had a holder. It was seeded on the assumption
  that a rank between the foreman and the boss would be wanted; the plant
  organised itself differently, and the row has done nothing but lengthen the
  «Права доступу» dropdown ever since.

Repair before constraint (invariant 10). Three foreign keys point at
`roles.code` and two of them are ON DELETE RESTRICT, so the DELETE at the end
is refused unless every holder and every post default has been moved first —
and this file must survive a database where somebody holds «Керівник зміни»
even though production does not:

1. «Директор» → «Керівник». Identical rights, identical rank, so nobody gains
   or loses anything and no session has to be revoked: the cookie carries only
   the payroll number and a revocation counter, and the role is read from the
   row on every request.
2. «Керівник зміни» → «Бригадир», the nearest surviving management bundle. It
   is a demotion (VIEW_ALL_LOGS and OVERRIDE_ATTENDANCE do not survive it), so
   it is logged by name and journalled — but the alternative for a role with
   no holders is either failing the migration or silently handing somebody
   full authority, and both are worse.
3. Any post defaulting to either bundle falls back to «Працівник», the floor.
4. Only then are the rights and the bundles themselves deleted.

`scripts/check_migration_repairs.py` seeds a holder of «Керівник зміни» and a
post defaulting to «Директор» and proves both are rescued rather than
crashed on.

**The downgrade restores the bundles, not the people.** Which of the resulting
«Керівники» used to be «Директор» is not recoverable from the schema — it is
written into `admin_action_logs` in step 5, where a human can read it back.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "e5b2c8a41f36"
down_revision: str | None = "c4e1b9d70f52"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# The floor. A post whose default bundle is being deleted falls back here.
DEFAULT_ROLE_CODE = "worker"

# Written out literally, never imported from core.role_registry: a migration
# has to reproduce the state of 26 August 2026 forever, and importing today's
# application code reproduces whatever that code says next year.
RETIRED = {
    # code: (successor for its holders, label as it read in the panel)
    "director": ("super_admin", "Директор"),
    "shift_supervisor": ("sub_admin", "Керівник зміни"),
}

# (code, label_uk, rank, display_order, is_builtin, is_management, long_session)
RESTORE_ROLES = [
    ("director", "Директор", 6, 10, True, True, True),
    ("shift_supervisor", "Керівник зміни", 4, 30, True, True, True),
]

RESTORE_PERMISSIONS = {
    "director": [
        "access_control_panel",
        "delete_workers",
        "download_excel",
        "manage_posts",
        "manage_system",
        "manage_warehouse",
        "override_attendance",
        "print_labels",
        "print_trainee_labels",
        "register_workers",
        "submit_reports",
        "view_all_logs",
        "view_own_logs",
        "view_warehouse",
    ],
    "shift_supervisor": [
        "download_excel",
        "override_attendance",
        "print_labels",
        "print_trainee_labels",
        "register_workers",
        "submit_reports",
        "view_all_logs",
        "view_own_logs",
        "view_warehouse",
    ],
}


def _table_exists(bind: sa.engine.Connection, name: str) -> bool:
    return bool(bind.execute(sa.text("SELECT to_regclass(:n)"), {"n": name}).scalar())


def upgrade() -> None:
    bind = op.get_bind()

    # A database from before f2a6c9b4d817 has no bundles to retire. Nothing to
    # do rather than an exception: this file has to be runnable end to end on a
    # schema that has drifted.
    if not _table_exists(bind, "roles"):
        return

    journal: list[tuple[str, str]] = []

    for code, (successor, label) in RETIRED.items():
        # --- 1 & 2. The holders --------------------------------------------
        moved = bind.execute(
            sa.text("SELECT full_name, unique_code FROM workers WHERE system_role = :c"),
            {"c": code},
        ).all()
        if moved:
            for full_name, unique_code in moved:
                print(f"  [РОЛІ] {full_name} (№{unique_code}): {code} -> {successor}")
            bind.execute(
                sa.text("UPDATE workers SET system_role = :s WHERE system_role = :c"),
                {"s": successor, "c": code},
            )
            names = ", ".join(f"{n} (№{u})" for n, u in moved)
            journal.append(
                (
                    "Ролі",
                    f"Набір прав «{label}» вилучено; переведено в "
                    f"«{_label_of(bind, successor)}»: {names}",
                )
            )

        # --- 3. Posts pointing at it ---------------------------------------
        if _table_exists(bind, "specializations"):
            orphaned = (
                bind.execute(
                    sa.text("SELECT code FROM specializations WHERE default_role_code = :c"),
                    {"c": code},
                )
                .scalars()
                .all()
            )
            if orphaned:
                for post in orphaned:
                    print(f"  [РОЛІ] посада «{post}»: типовий набір {code} -> {DEFAULT_ROLE_CODE}")
                bind.execute(
                    sa.text(
                        "UPDATE specializations SET default_role_code = :d "
                        "WHERE default_role_code = :c"
                    ),
                    {"d": DEFAULT_ROLE_CODE, "c": code},
                )
                journal.append(
                    (
                        "Посади",
                        f"Посади {', '.join(orphaned)}: типовий набір прав «{label}» "
                        f"замінено на «Працівник»",
                    )
                )

    # --- 4. The bundles themselves ------------------------------------------
    # role_permissions cascades, but say it anyway: the cascade is a constraint
    # that has been missing from this schema before, and a leftover rights row
    # would be re-adopted the day somebody creates a bundle with the same code.
    codes = tuple(RETIRED)
    bind.execute(
        sa.text("DELETE FROM role_permissions WHERE role_code IN :codes").bindparams(
            sa.bindparam("codes", value=codes, expanding=True)
        )
    )
    bind.execute(
        sa.text("DELETE FROM roles WHERE code IN :codes").bindparams(
            sa.bindparam("codes", value=codes, expanding=True)
        )
    )

    # --- 5. The journal ------------------------------------------------------
    # Where a person can read back what this did. The downgrade cannot restore
    # who used to be «Директор»; this line is the only record that survives it.
    if journal and _table_exists(bind, "admin_action_logs"):
        for action_type, description in journal:
            bind.execute(
                sa.text(
                    "INSERT INTO admin_action_logs (admin_name, action_type, description) "
                    "VALUES (:a, :t, :d)"
                ),
                {"a": "Система (міграція)", "t": action_type, "d": description},
            )


def _label_of(bind: sa.engine.Connection, code: str) -> str:
    row = bind.execute(sa.text("SELECT label_uk FROM roles WHERE code = :c"), {"c": code}).scalar()
    return str(row) if row else code


def downgrade() -> None:
    bind = op.get_bind()
    if not _table_exists(bind, "roles"):
        return

    for code, label, rank, display_order, is_builtin, is_management, long_session in RESTORE_ROLES:
        bind.execute(
            sa.text(
                "INSERT INTO roles "
                "(code, label_uk, rank, display_order, is_builtin, is_management, long_session) "
                "VALUES (:c, :l, :r, :o, :b, :m, :s) ON CONFLICT (code) DO NOTHING"
            ),
            {
                "c": code,
                "l": label,
                "r": rank,
                "o": display_order,
                "b": is_builtin,
                "m": is_management,
                "s": long_session,
            },
        )
        for permission in RESTORE_PERMISSIONS[code]:
            bind.execute(
                sa.text(
                    "INSERT INTO role_permissions (role_code, permission_code) "
                    "VALUES (:c, :p) ON CONFLICT (role_code, permission_code) DO NOTHING"
                ),
                {"c": code, "p": permission},
            )
