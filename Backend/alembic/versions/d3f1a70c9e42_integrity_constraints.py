"""The integrity constraints the schema never had

Revision ID: d3f1a70c9e42
Revises: b41d9e2c7a58
Create Date: 2026-08-08

Before this migration the database had two unique constraints, both incidental,
and no CHECK constraints at all. Every rule the plant runs on lived only in
Python, on one code path.

**This migration runs as the backend's ENTRYPOINT** (prestart.sh, before uvicorn
starts). A migration that fails on the plant's data is not an inconvenience, it
is the whole system refusing to start, at six in the morning, on a shift day. I
cannot see that data from here. So every constraint below is preceded by a
repair that provably makes it satisfiable, and the repairs follow two rules:

* **Nothing that carries information is deleted.** Out-of-range values are
  clamped, unknown enum values are mapped, NULLs are backfilled. The only rows
  deleted are duplicates, and their children are re-parented onto the survivor
  first, so no timesheet row and no output row is lost.
* **Every repair reports how many rows it touched**, into the deploy log. A
  silent repair of production data would be worse than the fault it fixes.

The backfill values are chosen to preserve current behaviour rather than to look
tidy: a NULL `hours` is already read as 0 by consolidate_attendance
(`r["hours"] or 0`), and a NULL `is_present` is already falsy there, so filling
them in with 0/false changes no payroll figure. That is a different question
from what a *new* row should default to, which is why the model still says
"present for a full day".
"""

import sqlalchemy as sa

from alembic import op

revision = "d3f1a70c9e42"
down_revision = "b41d9e2c7a58"
branch_labels = None
depends_on = None


# Anything beyond this is not a warehouse quantity, it is corruption -- and it
# would overflow numeric(18,4) and fail the migration. Compared as text as well,
# because a float8 column can hold NaN and Infinity, and PostgreSQL orders both
# of those *above* every finite value, so `abs(x) > 1e13` alone would not catch
# NaN reliably.
ABSURD = "1e13"


def _repair(sql: str, what: str) -> None:
    """Run one repair statement and report what it changed."""
    result = op.get_bind().execute(sa.text(sql))
    if result.rowcount:
        print(f"  [repair] {what}: {result.rowcount} row(s)")


def upgrade() -> None:
    print("[d3f1a70c9e42] repairing data before constraining it")

    # ------------------------------------------------------------------
    # 1. Duplicate shifts -- merged, not deleted.
    #
    # The survivor is the lowest id, and it inherits the furthest-advanced
    # status and the latest submitted_at of the group: a merge must not undo
    # the fact that one of them had been closed or exported.
    # ------------------------------------------------------------------
    op.execute("""
        CREATE TEMP TABLE _shift_merge ON COMMIT DROP AS
        SELECT id AS dup_id,
               min(id) OVER (PARTITION BY foreman_id, date) AS keep_id
        FROM shifts
        WHERE foreman_id IS NOT NULL
    """)
    op.execute("DELETE FROM _shift_merge WHERE dup_id = keep_id")

    _repair(
        """
        UPDATE shifts k SET
            status = COALESCE((
                SELECT CASE max(CASE d.status
                                  WHEN 'exported' THEN 3 WHEN 'closed' THEN 2 ELSE 1 END)
                       WHEN 3 THEN 'exported' WHEN 2 THEN 'closed' ELSE 'draft' END
                FROM shifts d JOIN _shift_merge m ON d.id = m.dup_id
                WHERE m.keep_id = k.id
            ), k.status),
            submitted_at = GREATEST(k.submitted_at, (
                SELECT max(d.submitted_at)
                FROM shifts d JOIN _shift_merge m ON d.id = m.dup_id
                WHERE m.keep_id = k.id
            ))
        WHERE k.id IN (SELECT keep_id FROM _shift_merge)
    """,
        "duplicate shifts: status/submitted_at carried onto the survivor",
    )

    for table in ("attendances", "work_logs", "material_transactions"):
        _repair(
            f"""
            UPDATE {table} t SET shift_id = m.keep_id
            FROM _shift_merge m WHERE t.shift_id = m.dup_id
        """,
            f"{table} moved onto the surviving shift",
        )

    _repair(
        "DELETE FROM shifts WHERE id IN (SELECT dup_id FROM _shift_merge)",
        "duplicate shifts removed (now empty)",
    )

    # ------------------------------------------------------------------
    # 2. Duplicate timesheet rows -- deduplicated by the payroll rule itself.
    #
    # core/timesheet.consolidate_attendance keeps presence from the record that
    # says present, and the *minimum* hours among those. The same order is used
    # here, so the surviving row is the one payroll would already have chosen.
    # Runs after the shift merge, which can itself create duplicates by moving
    # two shifts' timesheets onto one.
    # ------------------------------------------------------------------
    op.execute("""
        CREATE TEMP TABLE _att_merge ON COMMIT DROP AS
        SELECT id AS dup_id,
               first_value(id) OVER (
                   PARTITION BY shift_id, worker_id
                   ORDER BY is_present DESC NULLS LAST,
                            hours ASC NULLS LAST,
                            minutes ASC NULLS LAST,
                            id DESC
               ) AS keep_id
        FROM attendances
        WHERE shift_id IS NOT NULL AND worker_id IS NOT NULL
    """)
    op.execute("DELETE FROM _att_merge WHERE dup_id = keep_id")

    # attendance_audit cascades from attendances, so the audit trail has to be
    # moved before the duplicate goes, or deleting a duplicate would delete the
    # record of who edited it.
    _repair(
        """
        UPDATE attendance_audit a SET attendance_id = m.keep_id
        FROM _att_merge m WHERE a.attendance_id = m.dup_id
    """,
        "attendance audit rows moved onto the surviving timesheet row",
    )

    _repair(
        "DELETE FROM attendances WHERE id IN (SELECT dup_id FROM _att_merge)",
        "duplicate timesheet rows removed",
    )

    # ------------------------------------------------------------------
    # 3. Duplicate bill-of-material lines. The highest id wins: create_or_update_spec
    #    updated in place, so the newest row is the one somebody last meant.
    # ------------------------------------------------------------------
    _repair(
        """
        DELETE FROM battery_specs bs USING (
            SELECT id, row_number() OVER (
                PARTITION BY battery_name, material_id ORDER BY id DESC
            ) AS rn
            FROM battery_specs WHERE material_id IS NOT NULL
        ) d
        WHERE bs.id = d.id AND d.rn > 1
    """,
        "duplicate bill-of-material lines removed (they doubled every write-off)",
    )

    # ------------------------------------------------------------------
    # 4. NULLs, out-of-range values and unknown enum values.
    # ------------------------------------------------------------------
    _repair(
        "UPDATE shifts SET status = 'draft' "
        "WHERE status IS NULL OR status NOT IN ('draft', 'closed', 'exported')",
        "shifts with no or unknown status -> 'draft'",
    )
    # Least privilege on purpose: an unrecognised role can only lose access here,
    # never gain it.
    _repair(
        "UPDATE workers SET system_role = 'worker' WHERE system_role IS NULL OR system_role NOT IN "
        "('worker', 'sub_admin', 'super_admin', 'shift_supervisor', 'director', 'hr')",
        "workers with no or unknown role -> 'worker'",
    )
    # The sign already records what the movement was; the label is what drifted.
    _repair(
        "UPDATE material_transactions SET tx_type = CASE WHEN amount >= 0 THEN 'IN' ELSE 'OUT' END "
        "WHERE tx_type IS NULL OR tx_type NOT IN ('IN', 'OUT', 'AUTO_SPEND')",
        "warehouse movements with an unknown type -> IN/OUT by sign",
    )

    _repair(
        "UPDATE attendances SET is_present = false WHERE is_present IS NULL",
        "timesheet rows with no presence flag -> absent (what payroll already read)",
    )
    _repair(
        "UPDATE attendances SET hours = LEAST(GREATEST(COALESCE(hours, 0), 0), 24) "
        "WHERE hours IS NULL OR hours < 0 OR hours > 24",
        "timesheet hours outside 0..24 clamped",
    )
    _repair(
        "UPDATE attendances SET minutes = LEAST(GREATEST(COALESCE(minutes, 0), 0), 59) "
        "WHERE minutes IS NULL OR minutes < 0 OR minutes > 59",
        "timesheet minutes outside 0..59 clamped",
    )

    _repair(
        "UPDATE work_logs SET battery_name = 'Невідомо' WHERE battery_name IS NULL",
        "output rows with no battery name",
    )
    _repair("UPDATE work_logs SET amount = 0 WHERE amount < 0", "negative output amounts -> 0")
    _repair(
        "UPDATE print_logs SET amount = 0 WHERE amount IS NULL OR amount < 0",
        "print log amounts that were NULL or negative -> 0",
    )

    _repair(
        f"UPDATE materials SET current_stock = 0 WHERE current_stock IS NULL "
        f"OR current_stock < 0 OR current_stock::text IN ('NaN', 'Infinity', '-Infinity') "
        f"OR abs(current_stock) > {ABSURD}",
        "stock that was NULL, negative or not a number -> 0",
    )
    _repair(
        f"UPDATE material_transactions SET amount = 0 "
        f"WHERE amount::text IN ('NaN', 'Infinity', '-Infinity') OR abs(amount) > {ABSURD}",
        "ledger amounts that were not numbers -> 0",
    )
    _repair(
        "UPDATE battery_specs SET quantity_per_unit = abs(quantity_per_unit) "
        "WHERE quantity_per_unit < 0",
        "negative consumption norms -> their absolute value",
    )
    _repair(
        f"UPDATE battery_specs SET quantity_per_unit = 0 "
        f"WHERE quantity_per_unit::text IN ('NaN', 'Infinity', '-Infinity') "
        f"OR quantity_per_unit > {ABSURD}",
        "consumption norms that were not numbers -> 0",
    )

    print("[d3f1a70c9e42] applying the schema changes")

    # ------------------------------------------------------------------
    # 5. The warehouse leaves binary floating point.
    #
    # numeric(18,4): a tenth of a gramme, up to ninety-nine trillion units. The
    # clamps above make the cast unable to overflow.
    # ------------------------------------------------------------------
    op.alter_column(
        "materials",
        "current_stock",
        existing_type=sa.Float(),
        type_=sa.Numeric(18, 4),
        postgresql_using="current_stock::numeric(18,4)",
        nullable=False,
        server_default="0",
    )
    op.alter_column(
        "material_transactions",
        "amount",
        existing_type=sa.Float(),
        type_=sa.Numeric(18, 4),
        postgresql_using="amount::numeric(18,4)",
        nullable=False,
    )
    op.alter_column(
        "battery_specs",
        "quantity_per_unit",
        existing_type=sa.Float(),
        type_=sa.Numeric(18, 4),
        postgresql_using="quantity_per_unit::numeric(18,4)",
        nullable=False,
    )

    # ------------------------------------------------------------------
    # 6. NOT NULL, with defaults the database itself holds.
    #
    # `default=` in a SQLAlchemy model is filled in by the ORM as it builds the
    # INSERT; it does not exist in the database. Everything that is not this
    # application -- psql, a migration, the next service -- wrote NULL into
    # columns the code reads as numbers.
    #
    # Deliberately still nullable: shifts.foreman_id, and the foreign keys on
    # attendances/work_logs/print_logs. A shift with no foreman is still read by
    # the evening export, so its timesheet still reaches payroll; repairing those
    # rows would mean either inventing an owner or deleting payroll data, and
    # neither is a decision a migration should take on its own at 06:00.
    # ------------------------------------------------------------------
    op.alter_column(
        "workers", "system_role", existing_type=sa.String(), nullable=False, server_default="worker"
    )
    op.alter_column(
        "shifts", "status", existing_type=sa.String(), nullable=False, server_default="draft"
    )
    op.alter_column(
        "attendances",
        "is_present",
        existing_type=sa.Boolean(),
        nullable=False,
        server_default=sa.text("true"),
    )
    op.alter_column(
        "attendances", "hours", existing_type=sa.Integer(), nullable=False, server_default="9"
    )
    op.alter_column(
        "attendances", "minutes", existing_type=sa.Integer(), nullable=False, server_default="0"
    )
    op.alter_column(
        "work_logs",
        "battery_name",
        existing_type=sa.String(),
        nullable=False,
        server_default="Невідомо",
    )
    op.alter_column(
        "print_logs", "amount", existing_type=sa.Integer(), nullable=False, server_default="0"
    )

    # ------------------------------------------------------------------
    # 7. The natural keys.
    # ------------------------------------------------------------------
    op.create_unique_constraint("uq_shifts_foreman_date", "shifts", ["foreman_id", "date"])
    op.create_unique_constraint(
        "uq_attendances_shift_worker", "attendances", ["shift_id", "worker_id"]
    )
    op.create_unique_constraint(
        "uq_battery_specs_name_material", "battery_specs", ["battery_name", "material_id"]
    )

    # ------------------------------------------------------------------
    # 8. The value and range rules.
    #
    # work_logs.task_type is deliberately absent: every writer today passes a
    # TaskType value, but the column has years of history written by code that
    # did not, and a repair step would have to guess at content I cannot see.
    # ------------------------------------------------------------------
    op.create_check_constraint(
        "ck_workers_system_role",
        "workers",
        "system_role IN ('worker', 'sub_admin', 'super_admin', "
        "'shift_supervisor', 'director', 'hr')",
    )
    op.create_check_constraint(
        "ck_shifts_status", "shifts", "status IN ('draft', 'closed', 'exported')"
    )
    op.create_check_constraint("ck_attendances_hours", "attendances", "hours >= 0 AND hours <= 24")
    op.create_check_constraint(
        "ck_attendances_minutes", "attendances", "minutes >= 0 AND minutes <= 59"
    )
    op.create_check_constraint("ck_work_logs_amount", "work_logs", "amount >= 0")
    op.create_check_constraint("ck_print_logs_amount", "print_logs", "amount >= 0")
    op.create_check_constraint("ck_materials_stock_non_negative", "materials", "current_stock >= 0")
    op.create_check_constraint(
        "ck_material_transactions_tx_type",
        "material_transactions",
        "tx_type IN ('IN', 'OUT', 'AUTO_SPEND')",
    )
    op.create_check_constraint(
        "ck_battery_specs_quantity_non_negative", "battery_specs", "quantity_per_unit >= 0"
    )

    print("[d3f1a70c9e42] done")


def downgrade() -> None:
    """
    Drops the constraints and puts the warehouse back on double precision.

    The data repairs are not reversed and cannot be: a clamped 99-hour day and a
    merged duplicate shift have no record of what they were before. Downgrading
    returns the *schema*, not the state.
    """
    for name, table in (
        ("ck_battery_specs_quantity_non_negative", "battery_specs"),
        ("ck_material_transactions_tx_type", "material_transactions"),
        ("ck_materials_stock_non_negative", "materials"),
        ("ck_print_logs_amount", "print_logs"),
        ("ck_work_logs_amount", "work_logs"),
        ("ck_attendances_minutes", "attendances"),
        ("ck_attendances_hours", "attendances"),
        ("ck_shifts_status", "shifts"),
        ("ck_workers_system_role", "workers"),
    ):
        op.drop_constraint(name, table, type_="check")

    op.drop_constraint("uq_battery_specs_name_material", "battery_specs", type_="unique")
    op.drop_constraint("uq_attendances_shift_worker", "attendances", type_="unique")
    op.drop_constraint("uq_shifts_foreman_date", "shifts", type_="unique")

    op.alter_column(
        "print_logs", "amount", existing_type=sa.Integer(), nullable=True, server_default=None
    )
    op.alter_column(
        "work_logs", "battery_name", existing_type=sa.String(), nullable=True, server_default=None
    )
    op.alter_column(
        "attendances", "minutes", existing_type=sa.Integer(), nullable=True, server_default=None
    )
    op.alter_column(
        "attendances", "hours", existing_type=sa.Integer(), nullable=True, server_default=None
    )
    op.alter_column(
        "attendances", "is_present", existing_type=sa.Boolean(), nullable=True, server_default=None
    )
    op.alter_column(
        "shifts", "status", existing_type=sa.String(), nullable=True, server_default=None
    )
    op.alter_column(
        "workers", "system_role", existing_type=sa.String(), nullable=True, server_default=None
    )

    op.alter_column(
        "battery_specs",
        "quantity_per_unit",
        existing_type=sa.Numeric(18, 4),
        type_=sa.Float(),
        postgresql_using="quantity_per_unit::double precision",
        nullable=False,
    )
    op.alter_column(
        "material_transactions",
        "amount",
        existing_type=sa.Numeric(18, 4),
        type_=sa.Float(),
        postgresql_using="amount::double precision",
        nullable=False,
    )
    op.alter_column(
        "materials",
        "current_stock",
        existing_type=sa.Numeric(18, 4),
        type_=sa.Float(),
        postgresql_using="current_stock::double precision",
        nullable=True,
        server_default=None,
    )
