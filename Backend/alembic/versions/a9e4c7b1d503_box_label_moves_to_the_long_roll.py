"""The box label moves to the long narrow roll

Revision ID: a9e4c7b1d503
Revises: b6d3f8c04e17
Create Date: 2026-08-22

The box label was seeded onto `spec`, the 58 x 40 machine, because that is the
roll the plant had when the third printer arrived. The owner, 22.08.2026, put
it on the other one: «наклейки на коробку переместить на маленькие но длинные».
That is `batteries`, 65 x 20 -- the roll the small battery stickers come off.

Not a code-only change. `BUILTIN_LABEL_KINDS` is what the image ships and what
a fresh install falls back to, but the running plant reads `label_kinds`, which
was written once by f5c1e8a3b0d7 and has not been touched since. Editing that
migration would leave the factory server saying one thing and the file another,
so the move happens here, forwards.

Repair before constraint, as invariant 10 asks. Two things can be wrong on a
database that has been lived in:

1.  The target printer row is missing -- somebody cleared the table, or the
    seed ran against a half-created schema. `fk_label_kinds_printer_code` is
    RESTRICT, so an UPDATE would fail and take the whole deploy with it. The
    row is re-seeded first, from the numbers f5c1e8a3b0d7 used.
2.  The `box` label kind is missing entirely. Then there is nothing to move and
    an UPDATE would report zero without saying so; the row is inserted instead.

Both are INSERT ... ON CONFLICT, the shape this repository uses for every seed
(invariant 8): running the migration twice must neither raise nor duplicate.
"""

import os
from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "a9e4c7b1d503"
down_revision: str | None = "b6d3f8c04e17"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

KIND = "box"
KIND_LABEL = "Коробка"
KIND_POSITION = 4
NEW_PRINTER = "batteries"
OLD_PRINTER = "spec"

# The two rows f5c1e8a3b0d7 seeded, repeated here rather than imported: a
# migration that reads another migration changes meaning when the other one is
# edited, and a migration's job is to mean the same thing forever.
#
# label_uk, usb_serial, env var holding the device path, w, h, gap, darkness, speed
PRINTERS = {
    "batteries": ("Батареї", "254607DA", "PRINTER_BATTERIES", 65, 20, 3, 12, 4),
    "spec": ("Великі наклейки", "254607F6", "PRINTER_SPEC", 58, 40, 3, 12, 4),
}

SEED_PRINTER = sa.text(
    "INSERT INTO printers "
    "(code, label_uk, usb_serial, device_fallback, width_mm, height_mm, gap_mm, "
    " darkness, speed, is_active) "
    "VALUES (:code, :label_uk, :serial, :device, :w, :h, :gap, :dark, :speed, true) "
    "ON CONFLICT (code) DO NOTHING"
)

POINT_KIND = sa.text(
    "INSERT INTO label_kinds (code, label_uk, printer_code, position) "
    "VALUES (:code, :label_uk, :printer, :position) "
    "ON CONFLICT (code) DO UPDATE SET printer_code = EXCLUDED.printer_code"
)


def _move(bind, target: str) -> None:
    """Point the box label at one machine, seeding that machine if it is gone."""
    label_uk, serial, env_var, w, h, gap, dark, speed = PRINTERS[target]
    # "MOCK" is not «not configured yet»: it is the switch that makes printing
    # an emulation, and it is the right value anywhere the hardware is absent.
    bind.execute(
        SEED_PRINTER.bindparams(
            code=target,
            label_uk=label_uk,
            serial=serial,
            device=os.getenv(env_var) or "MOCK",
            w=w,
            h=h,
            gap=gap,
            dark=dark,
            speed=speed,
        )
    )
    bind.execute(
        POINT_KIND.bindparams(
            code=KIND, label_uk=KIND_LABEL, printer=target, position=KIND_POSITION
        )
    )


def _current(bind) -> str:
    found = bind.execute(
        sa.text("SELECT printer_code FROM label_kinds WHERE code = :code").bindparams(code=KIND)
    ).scalar()
    return str(found) if found else "не заведено"


def upgrade() -> None:
    bind = op.get_bind()
    was = _current(bind)
    _move(bind, NEW_PRINTER)
    print(f"[МІГРАЦІЯ] Наклейка на коробку: {was} -> {NEW_PRINTER}, ролик 65x20 мм")


def downgrade() -> None:
    # Back onto the big roll. The layout that goes with it lives in the code, so
    # a downgrade of this migration alone leaves a one-line box label on a
    # 58 x 40 sticker: ugly, printable, and the honest result of moving the data
    # back without moving the code.
    bind = op.get_bind()
    _move(bind, OLD_PRINTER)
    print(f"[МІГРАЦІЯ] Наклейка на коробку повернулася на {OLD_PRINTER}, ролик 58x40 мм")
