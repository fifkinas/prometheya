"""A senior may submit a shift; HR marks nobody, including themselves

Revision ID: a3f7c81b5d24
Revises: f1b6d3e9c257
Create Date: 2026-08-28

Two corrections to what a bundle means, both reported the same morning.

**«Старший» could not open the panel it exists for.** The bundle shipped with
three rights -- two printers and a view of its holder's own logs -- and
/foreman-dashboard is behind SUBMIT_REPORTS. «Старший зварник» is a foreman of
one trade: marking that trade's attendance and closing its shift is the job,
and a clean «Старший» was bounced off the only screen the promotion was for.

**HR must not record their own attendance.** `f1b6d3e9c257` turned
`can_mark_self` on for every rank at or above 1, which swept HR in with the
seniors and the director. The owner drew the line explicitly on 28.08.2026
(«кроме ейчар менеджер»): HR keeps the calendar and the paperwork, and their
own hours are not theirs to enter. Rank cannot express it -- HR sits at 4,
between the foreman at 3 and the director at 6 -- so it is a code.

Both halves respect what the plant has already edited by hand. The grant is an
INSERT ... ON CONFLICT DO NOTHING, so a director who added SUBMIT_REPORTS to
«Старший» from «Системні ролі» this morning sees no change; the UPDATE touches
only rows that disagree with it.
"""

from alembic import op

revision = "a3f7c81b5d24"
down_revision = "f1b6d3e9c257"
branch_labels = None
depends_on = None

SENIOR_CODE = "senior"
SUBMIT_REPORTS = "submit_reports"
HR_CODE = "hr"


def upgrade() -> None:
    conn = op.get_bind()

    # `roles` and `role_permissions` are seeded by an earlier migration, but a
    # database mid-repair may be missing either -- and a missing FK target
    # would make the INSERT fail rather than skip.
    has_roles = conn.exec_driver_sql("SELECT to_regclass('public.roles') IS NOT NULL").scalar()
    has_perms = conn.exec_driver_sql(
        "SELECT to_regclass('public.role_permissions') IS NOT NULL"
    ).scalar()

    if has_roles and has_perms:
        result = conn.exec_driver_sql(
            "INSERT INTO role_permissions (role_code, permission_code) "
            f"SELECT '{SENIOR_CODE}', '{SUBMIT_REPORTS}' "
            f"WHERE EXISTS (SELECT 1 FROM roles WHERE code = '{SENIOR_CODE}') "
            "ON CONFLICT (role_code, permission_code) DO NOTHING"
        )
        print(f"[МІГРАЦІЯ] Набору «Старший» додано право здавати зміну: {result.rowcount}")
    else:
        print("[МІГРАЦІЯ] Таблиць ролей ще немає — право «Старшому» не додано")

    result = conn.exec_driver_sql(
        f"UPDATE workers SET can_mark_self = false "
        f"WHERE system_role = '{HR_CODE}' AND can_mark_self IS DISTINCT FROM false"
    )
    print(f"[МІГРАЦІЯ] Ейчар-менеджерам вимкнено власну відмітку: {result.rowcount} людей")


def downgrade() -> None:
    # The grant comes off, because it is a row this migration wrote and the
    # bundle stood without it for months.
    conn = op.get_bind()
    has_perms = conn.exec_driver_sql(
        "SELECT to_regclass('public.role_permissions') IS NOT NULL"
    ).scalar()
    if has_perms:
        conn.exec_driver_sql(
            "DELETE FROM role_permissions "
            f"WHERE role_code = '{SENIOR_CODE}' AND permission_code = '{SUBMIT_REPORTS}'"
        )

    # The switch is deliberately NOT turned back on. Which of those rows said
    # true before this ran is recorded nowhere, and guessing would hand back a
    # right the owner asked to be taken away.
