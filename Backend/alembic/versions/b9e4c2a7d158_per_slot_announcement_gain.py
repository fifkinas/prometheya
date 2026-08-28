"""Each announcement gets a loudness of its own

Revision ID: b9e4c2a7d158
Revises: e7a4d1c9b380
Create Date: 2026-08-28

The global `announce_gain` (d5c2e8a94f31) made every announcement two and a
half times the recording, which is right for the shop floor at 10:20 and wrong
for slots that address a quieter moment. The owner asked (28.08.2026) for a
volume slider on each announcement separately. One nullable column; NULL
means «як загальна» — the slot follows `audio_settings.announce_gain`, and
keeps following it when that knob moves. No default other than NULL, because
the right default for a new slot IS the global setting.

Applied at playback like the global gain: the stored mp3 stays the honest
-14 LUFS master, and turning a slot down later costs nothing.

Repair before constrain (invariant 10). The column is new, so on the plant's
database there is nothing to repair — but this migration also runs on databases
where a half-applied earlier attempt left the column without its CHECK, and a
value outside 100..300 there would make the ALTER fail rather than the row get
fixed. NULL is left alone: NULL is the follow-the-global state, not dirt.
"""

import sqlalchemy as sa

from alembic import op

revision = "b9e4c2a7d158"
down_revision = "e7a4d1c9b380"
branch_labels = None
depends_on = None

CONSTRAINT = "ck_announcement_slots_gain"


def upgrade() -> None:
    conn = op.get_bind()

    # `announcement_slots` arrives with c4e1b9d70f52. A database being rebuilt
    # from a broken state may not have reached it yet, and ALTER on a table
    # that is not there is a migration chain that stops halfway.
    if not conn.exec_driver_sql(
        "SELECT to_regclass('public.announcement_slots') IS NOT NULL"
    ).scalar():
        print("[МІГРАЦІЯ] Таблиці announcement_slots ще немає — гучність слотів не додано")
        return

    columns = {c["name"] for c in sa.inspect(conn).get_columns("announcement_slots")}
    if "gain" in columns:
        print("[МІГРАЦІЯ] Колонка gain вже є — лишаємо значення як є")
    else:
        op.add_column("announcement_slots", sa.Column("gain", sa.Integer(), nullable=True))
        print("[МІГРАЦІЯ] Гучність на кожне оголошення — порожнє значення означає «як загальна»")

    # Repair: clamp what a hand-added column may hold outside the rule below.
    # NULL is not repaired — NULL is «як загальна», the state new rows start in.
    repaired = conn.exec_driver_sql(
        "UPDATE announcement_slots SET gain = LEAST(GREATEST(gain, 100), 300) "
        "WHERE gain IS NOT NULL AND (gain < 100 OR gain > 300)"
    ).rowcount
    if repaired:
        print(f"[МІГРАЦІЯ] Виправлено гучність слотів поза межами 100–300%: {repaired}")

    existing = {c["name"] for c in sa.inspect(conn).get_check_constraints("announcement_slots")}
    if CONSTRAINT in existing:
        print("[МІГРАЦІЯ] Обмеження гучності слотів вже стоїть")
    else:
        op.create_check_constraint(
            CONSTRAINT,
            "announcement_slots",
            "gain IS NULL OR (gain >= 100 AND gain <= 300)",
        )


def downgrade() -> None:
    conn = op.get_bind()
    if not conn.exec_driver_sql(
        "SELECT to_regclass('public.announcement_slots') IS NOT NULL"
    ).scalar():
        return

    existing = {c["name"] for c in sa.inspect(conn).get_check_constraints("announcement_slots")}
    if CONSTRAINT in existing:
        op.drop_constraint(CONSTRAINT, "announcement_slots", type_="check")

    columns = {c["name"] for c in sa.inspect(conn).get_columns("announcement_slots")}
    if "gain" in columns:
        op.drop_column("announcement_slots", "gain")
