"""Everyone who runs the plant may record their own day

Revision ID: f1b6d3e9c257
Revises: d9c4e7b1a086
Create Date: 2026-08-27

`can_mark_self` shipped off for everybody (22.08.2026), because the rule then
was that a foreman's presence is written when he submits his shift and anybody
else's deliberate mark outranks it. That rule never covered the people who run
the plant from a desk: a senior between shifts, HR, the director. They are in
nobody's roster with anybody looking at it, so their hours reached the timesheet
only if somebody happened to think of them (owner, 27.08.2026).

So the switch stays a per-person switch — the dossier still turns it off for a
particular manager — and this only moves the DEFAULT for the ranks that have
somewhere to record it: «Моя явка» on the tablet and «Моя явка сьогодні» in the
control panel. Rank 0, the line worker, is untouched: their day is recorded by
whoever watched them work, which is the whole point of «Явка».

Read from `roles` rather than from a list of codes baked in here: the plant
invents bundles from «Системні ролі» without a deploy, and one at rank 2 is
management by the owner's own definition. `roles` is seeded by an earlier
migration, so the table is there; the COALESCE covers a database where it
somehow is not, and falls back to the seven codes that shipped in the image.

Re-entrant: an UPDATE that sets true where it is not true already. Running it
twice changes nothing, and it deliberately does not turn anything OFF — a
manager whose switch was cleared by hand keeps that decision.
"""

from alembic import op

revision = "f1b6d3e9c257"
down_revision = "d9c4e7b1a086"
branch_labels = None
depends_on = None

# The floor, matching services/self_attendance.SELF_MARK_RANK.
SELF_MARK_RANK = 1

# The bundles that shipped in the image at rank >= 1, copied rather than
# imported: a migration must still run when core/role_registry.py has moved on.
FALLBACK_CODES = ("senior", "hr", "sub_admin", "super_admin", "programmer")


def upgrade() -> None:
    conn = op.get_bind()

    has_roles = conn.exec_driver_sql("SELECT to_regclass('public.roles') IS NOT NULL").scalar()

    if has_roles:
        codes = [
            row[0]
            for row in conn.exec_driver_sql(
                f"SELECT code FROM roles WHERE rank >= {SELF_MARK_RANK}"
            ).fetchall()
        ]
    else:
        codes = []

    # A `roles` table that exists but is empty is a database mid-repair, not a
    # factory with no management: fall back rather than silently backfill nobody.
    if not codes:
        codes = list(FALLBACK_CODES)

    quoted = ", ".join("'" + c.replace("'", "''") + "'" for c in codes)
    result = conn.exec_driver_sql(
        f"UPDATE workers SET can_mark_self = true "
        f"WHERE system_role IN ({quoted}) AND can_mark_self IS DISTINCT FROM true"
    )
    print(f"[МІГРАЦІЯ] Дозволено відмічати себе керівним ролям: {result.rowcount} людей")


def downgrade() -> None:
    # Deliberately empty. The column was here before this migration and is here
    # after it; the only thing that changed is what a handful of rows say, and
    # there is no record of which of them said something else beforehand.
    # Guessing would clear a switch somebody turned on by hand.
    pass
