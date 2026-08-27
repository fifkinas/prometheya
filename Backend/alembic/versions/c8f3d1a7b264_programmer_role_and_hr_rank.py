"""«Програміст» becomes a bundle, and HR rises to rank 4

Revision ID: c8f3d1a7b264
Revises: a1c4e7b92d50
Create Date: 2026-08-27

Two decisions of the owner, 27.08.2026, that are one change to the ladder.

**HR rank 2 → 4.** She registers everybody and keeps their cards, and
«everybody» includes the foremen and the seniors whose post hands them
`sub_admin` (rank 3) — a group leader, the senior solderer. The strictly-below
rule in `services/admin_authority.py` refused her their photograph, their
telephone number and their post, and on the shop floor that reads as the
system being broken rather than as a rule. 4 clears 3 and still stops below 6.

`core/role_registry.SUPERVISOR_RANK` moves 4 → 5 in the same deploy so this
raise does not also hand her authority over shifts — a different axis, and
one nobody asked to move. Nothing in the database encodes that number.

**The right `assign_roles`,** split off MANAGE_SYSTEM, because the raise is
worth nothing without it: `PUT /admin/worker/{id}/role` was gated on
MANAGE_SYSTEM, so HR could not put a bundle on anybody at any rank. Handing
her MANAGE_SYSTEM instead would have handed her the audit log, the printer
registry and «скинути явку за день» — the same mistake `manage_posts` was
split off to avoid. It is seeded to every bundle already holding
MANAGE_SYSTEM, so nobody gains or loses a capability, plus `hr` by name.
Choosing a bundle is now a separate right from editing what a bundle contains.

**The bundle «Програміст»,** at rank 6 alongside «Керівник» so that the owner
can still take it back from whoever holds it. It carries every right
«Керівник» carries plus `delete_action_logs`, which is new and is seeded here
to this bundle and to nothing else: erasing a line of the journal is
maintenance, and management should not be able to edit the record of what
management did.

**What the post does NOT do.** The plan for this batch had the post
`programmer` default to the bundle. It cannot: `assert_usable_as_post_default`
refuses any long-session bundle as a post default, and refuses it again at
every registration — so the stored default would have made the post
unregisterable for everybody, including the owner. The reason that guard
exists is exactly this bundle's shape: a password bundle needs a linked
Telegram account, a new hire has none, and the account would be created unable
to log in. So «Програміст» is granted person by person, from the dossier,
after the Telegram link exists — like «Бригадир» and «HR-Менеджер» before it.

**What this migration will not do.** If a bundle with the code `programmer`
already exists — typed in by hand from «Системні ролі» — it is left exactly
as it is, rights and rank both, and the log says so. Raising a stranger's
bundle to rank 6 and adding `manage_system` to it would promote whoever
happens to wear it to full authority, silently, during a deploy. Repair is
for damage with one obvious reading; this is not that.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "c8f3d1a7b264"
down_revision: str | None = "a1c4e7b92d50"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ROLE_CODE = "programmer"
ROLE_LABEL = "Програміст"
# 30 is the gap «Директор» left when e5b2c8a41f36 retired it: below «Керівник»
# (20) in the listing, above «Бригадир» (40), and no other row renumbered.
ROLE_DISPLAY_ORDER = 30
FULL_AUTHORITY_RANK = 6

DELETE_ACTION_LOGS = "delete_action_logs"
ASSIGN_ROLES = "assign_roles"

# Written out rather than imported from core.permissions: a migration has to
# reproduce the state of 27 August 2026 forever, and an import reproduces
# whatever the application says next year.
PROGRAMMER_PERMISSIONS = [
    "print_labels",
    "print_trainee_labels",
    "view_own_logs",
    "view_all_logs",
    "override_attendance",
    "download_excel",
    "export_salary",
    "register_workers",
    "delete_workers",
    "submit_reports",
    "view_warehouse",
    "manage_warehouse",
    "manage_posts",
    ASSIGN_ROLES,
    "manage_system",
    "access_control_panel",
    DELETE_ACTION_LOGS,
]

HR_ROLE_CODE = "hr"
HR_OLD_RANK = 2
HR_NEW_RANK = 4


def upgrade() -> None:
    bind = op.get_bind()

    # --- 1. HR up one step ---------------------------------------------------
    # Guarded on the old value rather than written unconditionally: a plant
    # that has already moved HR somewhere else from «Системні ролі» made that
    # choice on purpose, and a deploy is not the place to overrule it.
    hr_moved = bind.execute(
        sa.text("UPDATE roles SET rank = :new WHERE code = :hr AND rank = :old").bindparams(
            new=HR_NEW_RANK, hr=HR_ROLE_CODE, old=HR_OLD_RANK
        )
    ).rowcount
    print(f"[МІГРАЦІЯ] HR-Менеджер піднято до рангу {HR_NEW_RANK}: {hr_moved}")

    # --- 2. The bundle -------------------------------------------------------
    existed = bind.execute(
        sa.text("SELECT 1 FROM roles WHERE code = :code").bindparams(code=ROLE_CODE)
    ).scalar()

    if existed:
        print(
            f"[МІГРАЦІЯ] Набір прав «{ROLE_CODE}» уже існує — залишено без змін. "
            f"Права та ранг перевірте вручну в «Системні ролі»."
        )
    else:
        bind.execute(
            sa.text(
                "INSERT INTO roles "
                "(code, label_uk, rank, display_order, is_builtin, is_management, long_session) "
                "VALUES (:code, :label, :rank, :order, true, true, true)"
            ).bindparams(
                code=ROLE_CODE,
                label=ROLE_LABEL,
                rank=FULL_AUTHORITY_RANK,
                order=ROLE_DISPLAY_ORDER,
            )
        )
        granted = bind.execute(
            sa.text(
                "INSERT INTO role_permissions (role_code, permission_code) "
                "SELECT :code, unnest(CAST(:rights AS text[])) "
                "ON CONFLICT DO NOTHING"
            ).bindparams(code=ROLE_CODE, rights=PROGRAMMER_PERMISSIONS)
        ).rowcount
        print(f"[МІГРАЦІЯ] Набір прав «{ROLE_LABEL}» створено, прав видано: {granted}")

    # --- 3. Choosing a bundle stops being the same right as editing one ------
    by_capability = bind.execute(
        sa.text(
            "INSERT INTO role_permissions (role_code, permission_code) "
            "SELECT DISTINCT rp.role_code, :assign FROM role_permissions rp "
            "WHERE rp.permission_code = 'manage_system' "
            "ON CONFLICT DO NOTHING"
        ).bindparams(assign=ASSIGN_ROLES)
    ).rowcount
    to_hr = bind.execute(
        sa.text(
            "INSERT INTO role_permissions (role_code, permission_code) "
            "SELECT r.code, :assign FROM roles r WHERE r.code = :hr "
            "ON CONFLICT DO NOTHING"
        ).bindparams(assign=ASSIGN_ROLES, hr=HR_ROLE_CODE)
    ).rowcount
    print(f"[МІГРАЦІЯ] Наборів прав, що отримали «{ASSIGN_ROLES}»: {by_capability}")
    print(f"[МІГРАЦІЯ] HR-Менеджер отримав «{ASSIGN_ROLES}»: {to_hr}")


def downgrade() -> None:
    bind = op.get_bind()

    bind.execute(
        sa.text("DELETE FROM role_permissions WHERE permission_code = :assign").bindparams(
            assign=ASSIGN_ROLES
        )
    )
    # Only if nobody wears it. Deleting a bundle out from under a person would
    # leave workers.system_role pointing at a row that is gone.
    bind.execute(
        sa.text(
            "DELETE FROM role_permissions WHERE role_code = :code "
            "AND NOT EXISTS (SELECT 1 FROM workers w WHERE w.system_role = :code)"
        ).bindparams(code=ROLE_CODE)
    )
    bind.execute(
        sa.text(
            "DELETE FROM roles WHERE code = :code "
            "AND NOT EXISTS (SELECT 1 FROM workers w WHERE w.system_role = :code)"
        ).bindparams(code=ROLE_CODE)
    )
    # The right itself goes wherever it was ticked, not only where it was seeded.
    bind.execute(
        sa.text("DELETE FROM role_permissions WHERE permission_code = :right").bindparams(
            right=DELETE_ACTION_LOGS
        )
    )
    bind.execute(
        sa.text("UPDATE roles SET rank = :old WHERE code = :hr AND rank = :new").bindparams(
            old=HR_OLD_RANK, hr=HR_ROLE_CODE, new=HR_NEW_RANK
        )
    )
