"""The two hourly rates move out of the browser and into the database

Revision ID: a1e5c93b7d40
Revises: c3f8b1d64a29
Create Date: 2026-09-02

The owner, 29.08.2026, asking why a salary rate could not be typed in
anywhere: it could, and the number went into `localStorage`. `director_rate_
high` and `director_rate_low` lived in whichever browser the payroll modal
was opened in, so the office computer and the laptop held two different
prices, clearing the browser reset both to 180/150 without saying so, and no
database anywhere knew what the plant pays for an hour of work.

One row, `id = 1`, the same shape as `audio_settings` and `kiosk_settings`.
Seeded with 180/150 — not because those are the right numbers, but because
they are the numbers the code has defaulted to since it was written, and a
migration cannot read what was in somebody's browser. The owner checks them
in «Оплати» after this deploys.

Nothing historical moves. `salary_report_runs` keeps the pair each workbook
was priced with and `payouts` keeps the pair frozen onto every receipt: this
row is what the next calculation starts from, never what a past one used.

Repair before constrain (invariant 10). A table created by this migration is
correct by construction; the repairs exist for a database where somebody made
`payroll_settings` by hand — nullable columns, no CHECKs, a zero typed in to
see what would happen, or a second row. Each of those would turn ADD
CONSTRAINT into a backend that will not start.
"""

import sqlalchemy as sa

from alembic import op

revision = "a1e5c93b7d40"
down_revision = "c3f8b1d64a29"
branch_labels = None
depends_on = None

SINGLETON = "ck_payroll_settings_singleton"
HIGH_CHECK = "ck_payroll_settings_rate_high"
LOW_CHECK = "ck_payroll_settings_rate_low"

# What the modal has defaulted to since it was written, and therefore the only
# honest starting pair: the real numbers live in a browser this cannot read.
DEFAULT_HIGH = 180
DEFAULT_LOW = 150


def _table_exists(conn, name: str) -> bool:
    return bool(conn.exec_driver_sql(f"SELECT to_regclass('public.{name}') IS NOT NULL").scalar())


def upgrade() -> None:
    conn = op.get_bind()

    if _table_exists(conn, "payroll_settings"):
        print("[МІГРАЦІЯ] Таблиця payroll_settings уже є — лишаємо ставки як є")
    else:
        op.create_table(
            "payroll_settings",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column(
                "rate_high", sa.Integer(), nullable=False, server_default=sa.text(str(DEFAULT_HIGH))
            ),
            sa.Column(
                "rate_low", sa.Integer(), nullable=False, server_default=sa.text(str(DEFAULT_LOW))
            ),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        )
        print("[МІГРАЦІЯ] Ставки ЗП тепер у базі, спільні для всієї контори")

    # A second row makes the singleton CHECK impossible to add, and there is
    # no merging two pairs of prices: the first one wins and the rest are
    # named in the log, because a deleted rate is not something to be quiet
    # about even when nothing could have written it.
    extra = conn.exec_driver_sql(
        "SELECT id, rate_high, rate_low FROM payroll_settings WHERE id <> 1 ORDER BY id"
    ).fetchall()
    if extra:
        for row_id, high, low in extra:
            print(f"[МІГРАЦІЯ] Зайвий рядок ставок #{row_id} ({high}/{low}) видалено")
        conn.exec_driver_sql("DELETE FROM payroll_settings WHERE id <> 1")

    # Empty because a hand-made column arrived nullable, or nought because
    # nothing was checking. Both become the shipped default rather than
    # failing the deploy: a plant that cannot start its backend is worse off
    # than one whose owner has to retype two numbers.
    repaired = conn.exec_driver_sql(
        "UPDATE payroll_settings SET "
        f"rate_high = CASE WHEN COALESCE(rate_high, 0) < 1 THEN {DEFAULT_HIGH} ELSE rate_high END, "
        f"rate_low = CASE WHEN COALESCE(rate_low, 0) < 1 THEN {DEFAULT_LOW} ELSE rate_low END "
        "WHERE COALESCE(rate_high, 0) < 1 OR COALESCE(rate_low, 0) < 1"
    ).rowcount
    if repaired:
        print(f"[МІГРАЦІЯ] Порожні або нульові ставки повернуто до {DEFAULT_HIGH}/{DEFAULT_LOW}")

    # The row itself. ON CONFLICT rather than a SELECT first (invariant 8),
    # and the columns are named so a hand-made table without defaults still
    # gets a complete row.
    conn.exec_driver_sql(
        "INSERT INTO payroll_settings (id, rate_high, rate_low) "
        f"VALUES (1, {DEFAULT_HIGH}, {DEFAULT_LOW}) ON CONFLICT (id) DO NOTHING"
    )

    for column, default in (("rate_high", DEFAULT_HIGH), ("rate_low", DEFAULT_LOW)):
        op.alter_column(
            "payroll_settings",
            column,
            existing_type=sa.Integer(),
            nullable=False,
            server_default=sa.text(str(default)),
        )

    checks = {c["name"] for c in sa.inspect(conn).get_check_constraints("payroll_settings")}
    for name, condition in (
        (SINGLETON, "id = 1"),
        (HIGH_CHECK, "rate_high > 0"),
        (LOW_CHECK, "rate_low > 0"),
    ):
        if name in checks:
            print(f"[МІГРАЦІЯ] Обмеження {name} вже стоїть")
        else:
            op.create_check_constraint(name, "payroll_settings", condition)

    rates = conn.exec_driver_sql("SELECT rate_high, rate_low FROM payroll_settings").fetchone()
    print(f"[МІГРАЦІЯ] Ставки ЗП: {rates[0]} грн/год висока, {rates[1]} грн/год звичайна")


def downgrade() -> None:
    # The rates go back to being a per-browser setting, which is what the
    # panel one release earlier reads. Nothing else points at this table.
    op.drop_table("payroll_settings")
