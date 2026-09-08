"""Three bench facts of a battery card: two lead lengths and the weld strip

Revision ID: d5c9b3e7a142
Revises: c4d7e9a2f318
Create Date: 2026-09-08

The «Ж-3» importer reads a catalogue spreadsheet onto the battery cards, and
three of its columns have nowhere to land. «Длина провода», «Длина балансира»
and «Лента для сварки» are measurements of the physical object -- how far the
power leads stick out of the pack, how far the balancer lead does, and what
strip the cells are welded with. Nothing in the schema derives any of them, and
a director cannot read them off anything the card already holds.

**Only these three, and that is a decision rather than a shortfall.** The
spreadsheet also carries chemistry, capacity, current, voltage and a datasheet
link, and every one of those is a fact about the CELL, which `battery_cells`
already stores: the sheet's «Емкость (mA)» is the cell's capacity multiplied by
P, and its «Токоотдача» is the cell's discharge multiplied by P, on every row of
the reference workbook. Copying them onto the card would create a second place
for the same number to be wrong in, and the importer instead compares them and
warns. The connector, the balancer model and the wire gauge are bill-of-material
lines (`battery_specs`), and a flat sheet naming a part with no quantity cannot
write one, so the importer reports those columns as recognised and not written.

Lengths are stored in MILLIMETRES as integers, and the panel shows centimetres.
The sheet writes «15 см», «7,5 см» and «10см» -- three spellings of two units in
one column -- so a text column would hand the same disagreement to every reader
downstream, and a float would invite arithmetic on a figure measured with a tape
against a bench. Millimetres make «7,5 см» exactly 75, with nothing to round.

**Purely additive, with one constraint rewritten.**
`ck_battery_configs_text_no_newlines` is dropped and recreated to cover
`weld_strip` beside the six text fields it already governs, for the same reason
it covers them: any of these can reach an EZPL field, where a newline starts a
new command to the printer. There is nothing to repair before that constraint
goes back on -- the six columns it already covered have been under it since
`e8b3d5f2a7c4` and cannot hold a newline, and `weld_strip` is empty one
statement after it is created. That is the whole of the repair analysis, and it
is written out rather than left implicit because `docs/database.md` rule 1 says
repair-then-constrain and a reader is entitled to know why there is no repair.

What the plant's database will print: three columns added and no value invented.
Every card comes out of this migration exactly as it went in, and the three new
fields are empty until a director types them or the importer fills them from a
file somebody chose.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "d5c9b3e7a142"
down_revision: str | None = "c4d7e9a2f318"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


# The six text columns `e8b3d5f2a7c4` put under one no-newline rule, and the
# seventh this migration adds to them. Written once and used by both directions
# so the upgrade and the downgrade cannot drift into two different rules.
TEXT_COLUMNS_BEFORE = (
    "display_name",
    "modification",
    "options",
    "geometry",
    "cell_layout",
    "video_url",
)
TEXT_COLUMNS_AFTER = (*TEXT_COLUMNS_BEFORE, "weld_strip")


def _no_newlines(columns: Sequence[str]) -> str:
    return " AND ".join(rf"{column} !~ '[\r\n]'" for column in columns)


def upgrade() -> None:
    bind = op.get_bind()

    op.add_column("battery_configs", sa.Column("wire_length_mm", sa.Integer(), nullable=True))
    op.add_column("battery_configs", sa.Column("balancer_length_mm", sa.Integer(), nullable=True))
    op.add_column("battery_configs", sa.Column("weld_strip", sa.String(length=120), nullable=True))

    # A length is a distance from a pack to the end of a lead. Zero would mean
    # the lead does not leave the case, which is not a battery anybody ships,
    # and a negative one is not a thing. NULL is «нікого не питали» and is what
    # every existing card carries the moment this runs.
    op.create_check_constraint(
        "ck_battery_configs_wire_length",
        "battery_configs",
        "wire_length_mm IS NULL OR wire_length_mm > 0",
    )
    op.create_check_constraint(
        "ck_battery_configs_balancer_length",
        "battery_configs",
        "balancer_length_mm IS NULL OR balancer_length_mm > 0",
    )

    # Rewritten rather than duplicated: a second constraint over one column
    # would give the same fault two different Ukrainian sentences depending on
    # which field a director typed the newline into.
    op.drop_constraint("ck_battery_configs_text_no_newlines", "battery_configs", type_="check")
    op.create_check_constraint(
        "ck_battery_configs_text_no_newlines",
        "battery_configs",
        _no_newlines(TEXT_COLUMNS_AFTER),
    )

    cards = bind.execute(sa.text("SELECT count(*) FROM battery_configs")).scalar_one()
    print(
        f"[МІГРАЦІЯ] Карток батарей: {cards}; додано колонок: 3 "
        "(довжина проводу, довжина балансира, стрічка); значень не вигадано: 0"
    )


def downgrade() -> None:
    # The constraint goes back to six columns BEFORE the seventh is dropped:
    # the other order leaves a check naming a column that no longer exists, and
    # Postgres refuses the drop rather than quietly rewriting the rule.
    op.drop_constraint("ck_battery_configs_text_no_newlines", "battery_configs", type_="check")
    op.create_check_constraint(
        "ck_battery_configs_text_no_newlines",
        "battery_configs",
        _no_newlines(TEXT_COLUMNS_BEFORE),
    )

    op.drop_constraint("ck_battery_configs_balancer_length", "battery_configs", type_="check")
    op.drop_constraint("ck_battery_configs_wire_length", "battery_configs", type_="check")

    op.drop_column("battery_configs", "weld_strip")
    op.drop_column("battery_configs", "balancer_length_mm")
    op.drop_column("battery_configs", "wire_length_mm")
