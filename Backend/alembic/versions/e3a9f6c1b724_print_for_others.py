"""Printing for somebody else gets its own key

Revision ID: e3a9f6c1b724
Revises: d5c9b3e7a142
Create Date: 2026-09-11

The mobile print route put labels under another person's payroll number only
for a holder of `view_all_logs` — a READ right gating a write, the same shape of
mistake `view_warehouse`, `override_attendance` and `export_salary` were split
off it for. A senior does not hold it and should not: he is a foreman of one
trade, not a reader of the whole plant's output. So the foreman panel listed
his welders in the print picker and refused every print he sent (owner item
N4, 11.09.2026). `print_for_others` is that door with a key of its own. How far
it reaches — the caller's own roster, or the whole plant beside
`view_all_logs` — is the application's business, not this file's.

**Who is seeded, in three arms, each with its own count in the log.**

1. The five builtin bundles the image ships it in — «Директор», «Програміст»,
   «Керівник зміни», «Бригадир», «Старший» — by code, and only while the row
   is still marked `is_builtin`. A bundle of the director's own sitting under
   one of those codes is not ours to add to; b6e4d9a2c751 steps around exactly
   that row, and this file does not undo the refusal.
2. Every post's base bundle holding `print_trainee_labels`. Since D1 a senior
   wears his post's hidden `post_{id}` clone rather than `senior` itself, so
   the first arm alone reaches nobody on the floor. The trainee series is what
   tells those posts apart from a line worker's: a post that prints for a
   trainee is a post that stands at the printer for other people.
3. Every bundle holding both `print_labels` and `view_all_logs`, a director's
   own included. Those are precisely the bundles that print for others today,
   and this right is a split — it names a capability that already exists, as
   f7d3a2c8e061 and d8b3f1c6a742 did — and a split may not take away what a
   bundle could already do.

`worker` and `hr` get nothing: the first prints only its own labels, the second
holds no `print_labels` at all.

**Then the per-person overlays, in two more arms.** Rights are
`bundle | granted - revoked` since b8e2d4a7c951 (29.08.2026), and this is the
first split to meet those arrays, so the rule above has to hold per person as
well as per bundle (review of N4, 11.09.2026):

4. Granted, where a person could print for others yesterday — `print_labels`
   and `view_all_logs` both effective, at least one of them from his own
   `granted_permissions` — and his bundle does not carry the new right.
   Without it a worker the director personally handed `view_all_logs` would
   meet the no-right refusal the morning after the deploy.
5. Revoked, where `view_all_logs` is personally revoked from a bundle that
   holds it and the bundle now holds the new right. That person could print
   for nobody yesterday, and the bundle's new row must not hand him a door the
   director had shut. A revocation of `view_all_logs` against a bundle that
   never held it (a senior's) took nothing away, so it is not carried: it
   would take the senior's N4 repair away from him.

Both write one «Доступ» line per person and keep the two arrays disjoint.

Pure seed, no DDL. Every code is spelled out here rather than imported from
`core.*`: a migration has to reproduce 11 September 2026 forever, and an import
reproduces whatever the application says next year.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "e3a9f6c1b724"
down_revision: str | None = "d5c9b3e7a142"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

PRINT_FOR_OTHERS = "print_for_others"

# The builtin bundles that ship with the right, in the order «Системні ролі»
# lists them. Two tests hold this list against BUILTIN_ROLES —
# test_print_for_others.py for the five, test_org_chart_roles.py for the
# shift supervisor's frozen list — because the doctrine above is exactly the
# arrangement in which the two copies drift apart without a word.
BUILTIN_HOLDERS = ["super_admin", "programmer", "shift_lead", "sub_admin", "senior"]


def upgrade() -> None:
    bind = op.get_bind()

    builtin = bind.execute(
        sa.text(
            "INSERT INTO role_permissions (role_code, permission_code) "
            "SELECT r.code, :right FROM roles r "
            "WHERE r.code = ANY(CAST(:codes AS text[])) AND r.is_builtin "
            "ON CONFLICT DO NOTHING"
        ).bindparams(right=PRINT_FOR_OTHERS, codes=BUILTIN_HOLDERS)
    ).rowcount

    posts = bind.execute(
        sa.text(
            "INSERT INTO role_permissions (role_code, permission_code) "
            "SELECT DISTINCT r.code, :right FROM roles r "
            "JOIN role_permissions rp ON rp.role_code = r.code "
            "WHERE r.is_post_base AND rp.permission_code = 'print_trainee_labels' "
            "ON CONFLICT DO NOTHING"
        ).bindparams(right=PRINT_FOR_OTHERS)
    ).rowcount

    kept = bind.execute(
        sa.text(
            "INSERT INTO role_permissions (role_code, permission_code) "
            "SELECT DISTINCT p.role_code, :right FROM role_permissions p "
            "WHERE p.permission_code = 'print_labels' AND EXISTS ("
            "SELECT 1 FROM role_permissions v "
            "WHERE v.role_code = p.role_code AND v.permission_code = 'view_all_logs'"
            ") ON CONFLICT DO NOTHING"
        ).bindparams(right=PRINT_FOR_OTHERS)
    ).rowcount

    # The two personal arms read the bundles as the three statements above
    # left them, so they run last. Each writes one journal line per person
    # in the same statement: a right appearing in somebody's dossier overnight
    # with no line saying why is a deviation nobody can account for.
    granted = bind.execute(
        sa.text(
            "WITH carried AS ("
            "UPDATE workers w SET granted_permissions = "
            "array_append(w.granted_permissions, :right) "
            "WHERE NOT (:right = ANY(w.granted_permissions)) "
            "AND NOT (:right = ANY(w.revoked_permissions)) "
            "AND NOT ('print_labels' = ANY(w.revoked_permissions)) "
            "AND NOT ('view_all_logs' = ANY(w.revoked_permissions)) "
            "AND ('print_labels' = ANY(w.granted_permissions) OR EXISTS ("
            "SELECT 1 FROM role_permissions b WHERE b.role_code = w.system_role "
            "AND b.permission_code = 'print_labels')) "
            "AND ('view_all_logs' = ANY(w.granted_permissions) OR EXISTS ("
            "SELECT 1 FROM role_permissions b WHERE b.role_code = w.system_role "
            "AND b.permission_code = 'view_all_logs')) "
            "AND NOT EXISTS (SELECT 1 FROM role_permissions b "
            "WHERE b.role_code = w.system_role AND b.permission_code = :right) "
            "RETURNING w.full_name, w.unique_code"
            ") "
            "INSERT INTO admin_action_logs (admin_name, action_type, description, timestamp) "
            "SELECT 'Система (міграція)', 'Доступ', "
            "full_name || ' (' || COALESCE(unique_code, 'без номера') || '): особисто надано "
            "«Друкує етикетки за інших». Друк за інших у нього вже був — друк етикеток разом "
            "із «Бачить явку і виробіток усіх», — і розділення прав 11.09.2026 його не забирає.', "
            "NOW() FROM carried"
        ).bindparams(right=PRINT_FOR_OTHERS)
    ).rowcount

    revoked = bind.execute(
        sa.text(
            "WITH carried AS ("
            "UPDATE workers w SET revoked_permissions = "
            "array_append(w.revoked_permissions, :right) "
            "WHERE 'view_all_logs' = ANY(w.revoked_permissions) "
            "AND NOT (:right = ANY(w.revoked_permissions)) "
            "AND NOT (:right = ANY(w.granted_permissions)) "
            "AND EXISTS (SELECT 1 FROM role_permissions b "
            "WHERE b.role_code = w.system_role AND b.permission_code = 'view_all_logs') "
            "AND EXISTS (SELECT 1 FROM role_permissions b "
            "WHERE b.role_code = w.system_role AND b.permission_code = :right) "
            "RETURNING w.full_name, w.unique_code"
            ") "
            "INSERT INTO admin_action_logs (admin_name, action_type, description, timestamp) "
            "SELECT 'Система (міграція)', 'Доступ', "
            "full_name || ' (' || COALESCE(unique_code, 'без номера') || '): особисто знято "
            "«Друкує етикетки за інших». У нього особисто знято «Бачить явку і виробіток "
            "усіх», тож за інших він не друкував, і розділення прав 11.09.2026 цього не додає.', "
            "NOW() FROM carried"
        ).bindparams(right=PRINT_FOR_OTHERS)
    ).rowcount

    # Each line counts what its arm added beyond the arms before it, so a
    # builtin bundle is counted once, on the first line, and the third line is
    # the director's own work that would otherwise have lost a door. Zero on
    # all three means `roles` is empty and the plant runs on BUILTIN_ROLES —
    # survivable by design, and worth seeing in the log rather than guessing.
    print(f"[МІГРАЦІЯ] Вбудованих наборів, що отримали «{PRINT_FOR_OTHERS}»: {builtin}")
    print(
        f"[МІГРАЦІЯ] Наборів прав посад зі стажерськими етикетками, "
        f"що отримали «{PRINT_FOR_OTHERS}»: {posts}"
    )
    print(
        f"[МІГРАЦІЯ] Інших наборів, що вже друкували за інших "
        f"(print_labels і view_all_logs), отримали «{PRINT_FOR_OTHERS}»: {kept}"
    )
    print(
        f"[МІГРАЦІЯ] Працівників, яким «{PRINT_FOR_OTHERS}» надано особисто "
        f"(друкували за інших через особисті права): {granted}"
    )
    print(
        f"[МІГРАЦІЯ] Працівників, у яких «{PRINT_FOR_OTHERS}» знято особисто "
        f"(view_all_logs знято особисто): {revoked}"
    )


def downgrade() -> None:
    # Every row, including a tick the director made by hand after the deploy:
    # the code this returns to has no such right, and the registry would skip
    # the rows with a warning on every refresh.
    op.execute(
        sa.text("DELETE FROM role_permissions WHERE permission_code = :right").bindparams(
            right=PRINT_FOR_OTHERS
        )
    )
    # The personal arrays too, for the same reason. Nobody loses a door by it:
    # a person the upgrade granted the right to still holds the pair that
    # printed for others before, and a person it was revoked from still has
    # view_all_logs revoked.
    op.execute(
        sa.text(
            "UPDATE workers SET "
            "granted_permissions = array_remove(granted_permissions, :right), "
            "revoked_permissions = array_remove(revoked_permissions, :right) "
            "WHERE :right = ANY(granted_permissions) OR :right = ANY(revoked_permissions)"
        ).bindparams(right=PRINT_FOR_OTHERS)
    )
