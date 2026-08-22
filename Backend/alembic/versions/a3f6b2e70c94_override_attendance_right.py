"""Correcting somebody else's attendance gets its own key

Revision ID: a3f6b2e70c94
Revises: c8a1e4f60b39
Create Date: 2026-08-22

Three routes rewrote and erased attendance from behind VIEW_ALL_LOGS — the
single-row override, the whole-day override, and «Скинути явку», which deletes
every mark a person has for a date and leaves a tombstone so no panel can put
one back. VIEW_ALL_LOGS is the right to READ the calendar. Every foreman holds
it, and the HR manager holds it. So any foreman could erase any worker's day,
and the erased day went into payroll.

**Who is seeded, and why this one does NOT follow the capability.** The two
splits before it — d8b3f1c6a742 and f7d3a2c8e061 — seeded every bundle that
already held the wider right, because there the point was to give an existing
capability a name without taking anything away. Here taking it away IS the
point: seeding every VIEW_ALL_LOGS holder would reproduce the hole exactly and
call it a migration. So the grant is by code:

- `director` and `super_admin` — full authority, and they already hold
  MANAGE_SYSTEM, which is «скинути явку всім за день»: strictly more than this.
- `shift_supervisor` — «Керівник зміни» exists to settle the day across the
  foremen; this is the tool that does it.
- `hr` — the attendance calendar is her screen and correcting it is her work.

Not `sub_admin` («Бригадир»). A foreman marks HIS OWN shift through the foreman
panel, which has its own guard; these routes reach across every foreman's shift
at once. A director who disagrees can tick the box back on in «Системні ролі» —
that is what the rights matrix is for, and it will then be a decision somebody
made rather than an accident of how the routes were gated.

Bundles a director built by hand are the one real cost: one that carried
VIEW_ALL_LOGS and was used to correct the calendar loses that until the box is
ticked. Named in the deploy log below so it is visible on the day, not
discovered a week later.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "a3f6b2e70c94"
down_revision: str | None = "c8a1e4f60b39"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OVERRIDE = "override_attendance"

# By code, deliberately — see the note above.
GRANTEES = ("director", "super_admin", "shift_supervisor", "hr")


def upgrade() -> None:
    bind = op.get_bind()

    granted = bind.execute(
        sa.text(
            "INSERT INTO role_permissions (role_code, permission_code) "
            "SELECT r.code, :perm FROM roles r WHERE r.code IN :codes "
            "ON CONFLICT DO NOTHING"
        ).bindparams(
            sa.bindparam("perm", OVERRIDE), sa.bindparam("codes", GRANTEES, expanding=True)
        )
    ).rowcount

    # Who is left holding the read right without the write one. Expected on the
    # day: «Бригадир», plus any hand-built bundle that was correcting the
    # calendar through VIEW_ALL_LOGS. The first is the fix; the second is the
    # cost of it, and it should be readable in the deploy log rather than
    # reported later as «кнопка перестала работать».
    lost = (
        bind.execute(
            sa.text(
                "SELECT r.code FROM roles r "
                "JOIN role_permissions rp ON rp.role_code = r.code "
                "WHERE rp.permission_code = 'view_all_logs' "
                "AND NOT EXISTS ("
                "  SELECT 1 FROM role_permissions w "
                "  WHERE w.role_code = r.code AND w.permission_code = :perm"
                ") ORDER BY r.code"
            ).bindparams(perm=OVERRIDE)
        )
        .scalars()
        .all()
    )

    # Zero on the first line means `roles` is empty and the plant is running on
    # BUILTIN_ROLES — survivable by design, but worth seeing rather than
    # guessing at later.
    print(f"[МІГРАЦІЯ] Наборів прав, що отримали «{OVERRIDE}»: {granted}")
    print(f"[МІГРАЦІЯ] Бачать явку, але більше не правлять чужу: {', '.join(lost) or 'немає'}")


def downgrade() -> None:
    op.execute(
        sa.text("DELETE FROM role_permissions WHERE permission_code = :perm").bindparams(
            perm=OVERRIDE
        )
    )
