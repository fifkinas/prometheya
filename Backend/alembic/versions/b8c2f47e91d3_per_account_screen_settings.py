"""Settings that belong to a person rather than to a browser

Revision ID: b8c2f47e91d3
Revises: a1e5c93b7d40
Create Date: 2026-09-02

The owner, 29.08.2026, on the green-and-red wash behind the roster cards, and
on the panel having no settings screen at all. The wash stays — it is how the
attendance screens have looked since batch «В» — but whether an account sees
it is now that account's own answer.

One table, one row per person, created on the first write. No row means the
shipped defaults, which is what somebody who has never opened «Налаштування»
wants, so every column is NOT NULL with a default that reads as «as it always
was». A table rather than columns on `workers`, for the reason `worker_photos`
exists: the roster selects whole Worker rows every two minutes on every screen
in the plant, and a preference nobody asked about would ride along on all of
it.

Repair before constrain (invariant 10). The table is new, so the only damage
possible is somebody having made it by hand ahead of the deploy: a nullable
flag, a row for a worker who has since been deleted, or no foreign key at all.
Each would turn this migration into a backend that will not start.
"""

import sqlalchemy as sa

from alembic import op

revision = "b8c2f47e91d3"
down_revision = "a1e5c93b7d40"
branch_labels = None
depends_on = None

FK_NAME = "fk_worker_ui_settings_worker_id"


def _table_exists(conn, name: str) -> bool:
    return bool(conn.exec_driver_sql(f"SELECT to_regclass('public.{name}') IS NOT NULL").scalar())


def upgrade() -> None:
    conn = op.get_bind()

    if not _table_exists(conn, "worker_ui_settings"):
        op.create_table(
            "worker_ui_settings",
            sa.Column("worker_id", sa.Integer(), primary_key=True),
            sa.Column(
                "show_employment_tint",
                sa.Boolean(),
                nullable=False,
                server_default=sa.text("true"),
            ),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
            sa.ForeignKeyConstraint(
                ["worker_id"], ["workers.id"], name=FK_NAME, ondelete="CASCADE"
            ),
        )
        print("[МІГРАЦІЯ] Налаштування екрана тепер зберігаються для кожного акаунта")
        return

    print("[МІГРАЦІЯ] Таблиця worker_ui_settings уже є — приводимо її до канону")

    # A row for somebody who no longer works here cannot be pointed at by the
    # foreign key that is about to be added, and there is nothing to preserve:
    # it is a preference of an account that does not exist.
    orphans = conn.exec_driver_sql(
        "DELETE FROM worker_ui_settings WHERE worker_id NOT IN (SELECT id FROM workers)"
    ).rowcount
    if orphans:
        print(f"[МІГРАЦІЯ] Видалено налаштувань без працівника: {orphans}")

    # An empty flag is not «off» — it is a column that arrived nullable and was
    # never filled. It becomes the shipped default, the same answer a person
    # with no row at all gets.
    empty = conn.exec_driver_sql(
        "UPDATE worker_ui_settings SET show_employment_tint = true "
        "WHERE show_employment_tint IS NULL"
    ).rowcount
    if empty:
        print(f"[МІГРАЦІЯ] Порожніх перемикачів підсвічування повернуто до типового: {empty}")

    op.alter_column(
        "worker_ui_settings",
        "show_employment_tint",
        existing_type=sa.Boolean(),
        nullable=False,
        server_default=sa.text("true"),
    )

    keys = {fk["name"] for fk in sa.inspect(conn).get_foreign_keys("worker_ui_settings")}
    if FK_NAME in keys:
        print(f"[МІГРАЦІЯ] Звʼязок {FK_NAME} вже стоїть")
    else:
        # ON DELETE CASCADE and not SET NULL: the row IS the person's
        # preference, so it has nothing left to mean once the person is gone.
        op.create_foreign_key(
            FK_NAME,
            "worker_ui_settings",
            "workers",
            ["worker_id"],
            ["id"],
            ondelete="CASCADE",
        )


def downgrade() -> None:
    # Every screen one release back reads the defaults, so dropping the table
    # returns the plant to a wash everybody sees rather than to a broken panel.
    op.drop_table("worker_ui_settings")
