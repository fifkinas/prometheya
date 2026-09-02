"""When the day's reports are allowed onto Google Drive

Revision ID: c7a4e18b6f92
Revises: b8c2f47e91d3
Create Date: 2026-09-02

The owner, 29.08.2026, asked for two controls at once: a way to say «not today»
before the evening export runs, and a standing choice of the weekdays whose
reports go to Google Drive at all.

One row, seeded with every day on — this migration must change nothing about
tonight's export. Turning a day off is a decision somebody makes on the screen,
and a migration that guessed at it would silently stop a plant's paperwork.

Repair before constrain (invariant 10). The table is new, so the damage worth
rehearsing is somebody having made it by hand ahead of the deploy: nullable
weekday columns, an empty one among them, and a second row that makes the
singleton impossible. An empty weekday becomes TRUE, not FALSE — «nobody
filled this in» is not «do not upload».
"""

import sqlalchemy as sa

from alembic import op

revision = "c7a4e18b6f92"
down_revision = "b8c2f47e91d3"
branch_labels = None
depends_on = None

DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
SINGLETON = "ck_export_settings_singleton"


def _table_exists(conn, name: str) -> bool:
    return bool(conn.exec_driver_sql(f"SELECT to_regclass('public.{name}') IS NOT NULL").scalar())


def upgrade() -> None:
    conn = op.get_bind()

    if not _table_exists(conn, "export_settings"):
        op.create_table(
            "export_settings",
            sa.Column("id", sa.Integer(), primary_key=True),
            *[
                sa.Column(
                    f"upload_{day}", sa.Boolean(), nullable=False, server_default=sa.text("true")
                )
                for day in DAYS
            ],
            sa.Column("skip_upload_date", sa.Date(), nullable=True),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
            sa.CheckConstraint("id = 1", name=SINGLETON),
        )
        conn.exec_driver_sql("INSERT INTO export_settings (id) VALUES (1)")
        print("[МІГРАЦІЯ] Розклад вивантаження на Google Диск створено — усі дні увімкнено")
        return

    print("[МІГРАЦІЯ] Таблиця export_settings уже є — приводимо її до канону")

    # A second row makes the singleton impossible, and there is no way to tell
    # which of two schedules the plant meant. Row 1 is the one every read here
    # looks for, so it is the one that stays.
    extra = conn.exec_driver_sql("DELETE FROM export_settings WHERE id <> 1").rowcount
    if extra:
        print(f"[МІГРАЦІЯ] Видалено зайвих рядків розкладу: {extra}")

    for day in DAYS:
        empty = conn.exec_driver_sql(
            f"UPDATE export_settings SET upload_{day} = true WHERE upload_{day} IS NULL"
        ).rowcount
        if empty:
            print(f"[МІГРАЦІЯ] Порожній день {day} увімкнено — це типовий стан, а не вимкнення")
        op.alter_column(
            "export_settings",
            f"upload_{day}",
            existing_type=sa.Boolean(),
            nullable=False,
            server_default=sa.text("true"),
        )

    names = {c["name"] for c in sa.inspect(conn).get_check_constraints("export_settings")}
    if SINGLETON in names:
        print(f"[МІГРАЦІЯ] Обмеження {SINGLETON} вже стоїть")
    else:
        op.create_check_constraint(SINGLETON, "export_settings", "id = 1")

    # Only after the constraint exists, so a database that arrived here with no
    # row at all leaves with exactly one.
    conn.exec_driver_sql("INSERT INTO export_settings (id) VALUES (1) ON CONFLICT (id) DO NOTHING")


def downgrade() -> None:
    # One release back every day uploads, which is what the plant did before
    # this table and what it does with every switch on.
    op.drop_table("export_settings")
