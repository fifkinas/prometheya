"""Printers and label kinds stop being constants in a source file

Revision ID: f5c1e8a3b0d7
Revises: e4a9c7b2f651
Create Date: 2026-08-20

The plant is getting a third Godex, and the two it already has were a pair of
module-level serials with an if/else choosing between them. The owner asked on
19.08.2026 for «новые размеры, настраиваемые» and for the machine each label
goes to to be a choice — a request that cannot be answered by a constant at all.

**The seed is a photograph of today's code, not a fresh opinion.** Every value
for `people` and `batteries` is lifted from `printer_service.generate_*` as it
stands -- 30x20 gap 2 darkness 12 speed 5, and 65x20 gap 3 darkness 12 speed 4 --
so the first label printed after this migration is byte-identical to the last one
printed before it. Changing any of them is now an edit on a screen; it is not
this migration's business.

`device_fallback` is seeded from the environment the container already carries
(PRINTER_DEVICE, PRINTER_BATTERIES, PRINTER_SPEC), which is where those paths
live today. After this, the column is the only source: the env vars are read
once, here.

The third printer is real hardware with a known serial (254607F6, read off its
own self-test page). Its gap is seeded 3 -- the value the printer itself reports
-- and its roll is 58x40, measured by the owner. Both are editable, which is the
entire point of the table.
"""

import os
from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "f5c1e8a3b0d7"
down_revision: str | None = "e4a9c7b2f651"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


# code, label_uk, usb_serial, env var holding the fallback path,
# width_mm, height_mm, gap_mm, darkness, speed
PRINTERS = [
    ("people", "Працівники", "250207F4", "PRINTER_DEVICE", 30, 20, 2, 12, 5),
    ("batteries", "Батареї", "254607DA", "PRINTER_BATTERIES", 65, 20, 3, 12, 4),
    ("spec", "Великі наклейки", "254607F6", "PRINTER_SPEC", 58, 40, 3, 12, 4),
]

# code, label_uk, printer_code, position
LABEL_KINDS = [
    ("people", "Етикетки працівників", "people", 1),
    ("battery_small", "Батарея (мала)", "batteries", 2),
    ("battery_spec", "Батарея (характеристики)", "spec", 3),
    ("box", "Коробка", "spec", 4),
]


def upgrade() -> None:
    bind = op.get_bind()

    op.create_table(
        "printers",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("code", sa.String(), nullable=False),
        sa.Column("label_uk", sa.String(), nullable=False),
        sa.Column("usb_serial", sa.String(), nullable=False),
        sa.Column("device_fallback", sa.String(), server_default=sa.text("'MOCK'"), nullable=False),
        sa.Column("width_mm", sa.Integer(), nullable=False),
        sa.Column("height_mm", sa.Integer(), nullable=False),
        sa.Column("gap_mm", sa.Integer(), nullable=False),
        sa.Column("darkness", sa.Integer(), nullable=False),
        sa.Column("speed", sa.Integer(), nullable=False),
        sa.Column("is_active", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("code", name="uq_printers_code"),
        sa.CheckConstraint("width_mm BETWEEN 1 AND 110", name="ck_printers_width"),
        sa.CheckConstraint("height_mm BETWEEN 1 AND 300", name="ck_printers_height"),
        sa.CheckConstraint("gap_mm BETWEEN 0 AND 20", name="ck_printers_gap"),
        sa.CheckConstraint("darkness BETWEEN 0 AND 20", name="ck_printers_darkness"),
        sa.CheckConstraint("speed BETWEEN 1 AND 10", name="ck_printers_speed"),
    )
    op.create_index(op.f("ix_printers_id"), "printers", ["id"])
    op.create_index(op.f("ix_printers_code"), "printers", ["code"])

    op.create_table(
        "label_kinds",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("code", sa.String(), nullable=False),
        sa.Column("label_uk", sa.String(), nullable=False),
        sa.Column("printer_code", sa.String(), nullable=False),
        sa.Column("position", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("code", name="uq_label_kinds_code"),
        sa.ForeignKeyConstraint(
            ["printer_code"],
            ["printers.code"],
            name="fk_label_kinds_printer_code",
            ondelete="RESTRICT",
        ),
    )
    op.create_index(op.f("ix_label_kinds_id"), "label_kinds", ["id"])
    op.create_index(op.f("ix_label_kinds_code"), "label_kinds", ["code"])

    insert_printer = sa.text(
        "INSERT INTO printers "
        "(code, label_uk, usb_serial, device_fallback, width_mm, height_mm, gap_mm, "
        " darkness, speed, is_active) "
        "VALUES (:code, :label_uk, :serial, :device, :w, :h, :gap, :dark, :speed, true) "
        "ON CONFLICT (code) DO NOTHING"
    )
    for code, label_uk, serial, env_var, w, h, gap, dark, speed in PRINTERS:
        # "MOCK" is not a placeholder for «not configured yet»: it is the switch
        # that makes printing an emulation, and it is the right value anywhere
        # the hardware is not attached. On the factory server compose sets these.
        device = os.getenv(env_var) or "MOCK"
        bind.execute(
            insert_printer.bindparams(
                code=code,
                label_uk=label_uk,
                serial=serial,
                device=device,
                w=w,
                h=h,
                gap=gap,
                dark=dark,
                speed=speed,
            )
        )
        print(f"[МІГРАЦІЯ] Принтер «{label_uk}»: {serial}, {w}x{h} мм, вивід {device}")

    insert_kind = sa.text(
        "INSERT INTO label_kinds (code, label_uk, printer_code, position) "
        "VALUES (:code, :label_uk, :printer, :position) "
        "ON CONFLICT (code) DO NOTHING"
    )
    for code, label_uk, printer_code, position in LABEL_KINDS:
        bind.execute(
            insert_kind.bindparams(
                code=code, label_uk=label_uk, printer=printer_code, position=position
            )
        )

    print(f"[МІГРАЦІЯ] Типів наклейок призначено принтерам: {len(LABEL_KINDS)}")


def downgrade() -> None:
    # label_kinds first: its FK is RESTRICT, so dropping printers under it fails.
    op.drop_table("label_kinds")
    op.drop_table("printers")
