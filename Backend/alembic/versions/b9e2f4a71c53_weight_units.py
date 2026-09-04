"""Split the battery weight into a number and a unit from a dictionary.

On 04.09.2026 the plant's small battery stickers read «Вага: 1,95 кг кг». The
template appends the unit itself; two cards had the unit typed into the value as
well, and nothing anywhere refused it -- the column was free text, the payload
had no pattern, and the field in the panel was labelled «Вага» without ever
saying what unit it wanted.

So the unit stops being a literal in the renderer and a habit in the typist's
fingers, and becomes a column with a dictionary behind it. What the sticker
prints for a card whose unit is «кг» does not change by one byte; what changes
is that the number can no longer contain anything but a number.

The repair reads every existing value and takes it apart. A bare number is given
«кг», because «кг» is exactly what the old template printed for it. A value that
parses as neither number nor number-plus-known-unit is cleared and named on
stdout: a weight that cannot be read cannot be invented, and the owner retypes
those two fields in the panel in less time than any guess would take to review.

Revision ID: b9e2f4a71c53
Revises: a4e9c1d7b528
Create Date: 2026-09-04

"""

from __future__ import annotations

import re
from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "b9e2f4a71c53"
down_revision: str | None = "a4e9c1d7b528"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


# The units the plant is seeded with. The owner adds the rest from the panel,
# which is the whole reason this is a table rather than an enum -- his own words
# on 04.09.2026 were «или добавить свое новое».
SEEDED_UNITS = ("кг", "г", "мг")

# Latin spellings map onto the Cyrillic ones rather than becoming units of their
# own: «kg» and «кг» are the same unit typed on two keyboard layouts, and two
# rows for it is the drift this table exists to prevent.
UNIT_ALIASES = {
    "кг": "кг",
    "kg": "кг",
    "г": "г",
    "g": "г",
    "мг": "мг",
    "mg": "мг",
}

# «1,95 кг», «1.95кг», «2,40», «1,32 кг.» -- the shapes a person actually types.
WEIGHT = re.compile(
    r"^\s*(\d+(?:[.,]\d{1,3})?)\s*(кг|мг|г|kg|mg|g)?(?:\s*\.)?\s*$",
    re.IGNORECASE,
)


def upgrade() -> None:
    op.create_table(
        "weight_units",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("code", sa.String(length=12), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.UniqueConstraint("code", name="uq_weight_units_code"),
        sa.CheckConstraint(r"code ~ '^[^[:space:]]{1,12}$'", name="ck_weight_units_code"),
    )
    op.create_index("ix_weight_units_id", "weight_units", ["id"])

    bind = op.get_bind()
    for code in SEEDED_UNITS:
        bind.execute(
            sa.text(
                "INSERT INTO weight_units (code, is_active) VALUES (:code, TRUE) "
                "ON CONFLICT (code) DO NOTHING"
            ),
            {"code": code},
        )

    op.execute("ALTER TABLE battery_configs ADD COLUMN IF NOT EXISTS weight_unit VARCHAR(12)")

    # ---- repair, before the constraints below can refuse anything ----------
    rows = bind.execute(
        sa.text(
            "SELECT id, name, weight FROM battery_configs "
            "WHERE weight IS NOT NULL AND btrim(weight) <> ''"
        )
    ).fetchall()

    split = 0
    defaulted = 0
    cleared: list[str] = []
    for battery_id, name, raw in rows:
        match = WEIGHT.match(raw)
        if match is None:
            cleared.append(name)
            bind.execute(
                sa.text(
                    "UPDATE battery_configs SET weight = NULL, weight_unit = NULL WHERE id = :id"
                ),
                {"id": battery_id},
            )
            continue
        number, unit = match.group(1), match.group(2)
        if unit is None:
            # The old template printed « кг» after whatever stood here, so this
            # is not a default being invented -- it is the label being written
            # down.
            code = "кг"
            defaulted += 1
        else:
            code = UNIT_ALIASES[unit.lower()]
            split += 1
        bind.execute(
            sa.text(
                "UPDATE battery_configs SET weight = :weight, weight_unit = :unit WHERE id = :id"
            ),
            {"weight": number.replace(".", ","), "unit": code, "id": battery_id},
        )

    # Whitespace-only weights never printed anything sensible either.
    blanked = bind.execute(
        sa.text(
            "UPDATE battery_configs SET weight = NULL, weight_unit = NULL "
            "WHERE weight IS NOT NULL AND btrim(weight) = ''"
        )
    ).rowcount

    print(f"[МІГРАЦІЯ] Ваги з одиницею всередині розділено: {split}")
    print(f"[МІГРАЦІЯ] Ваг без одиниці, яким проставлено «кг»: {defaulted}")
    print(f"[МІГРАЦІЯ] Порожніх ваг очищено: {blanked}")
    for name in cleared:
        print(f"[МІГРАЦІЯ] УВАГА: вагу картки «{name}» не вдалося прочитати — поле очищено")
    if cleared:
        print(f"[МІГРАЦІЯ] Таких карток: {len(cleared)}. Вагу треба ввести в панелі заново.")

    # ---- constrain --------------------------------------------------------
    op.create_foreign_key(
        "fk_battery_configs_weight_unit",
        "battery_configs",
        "weight_units",
        ["weight_unit"],
        ["code"],
        ondelete="RESTRICT",
        onupdate="CASCADE",
    )
    op.create_check_constraint(
        "ck_battery_configs_weight",
        "battery_configs",
        r"weight IS NULL OR weight ~ '^[0-9]+([.,][0-9]{1,3})?$'",
    )
    op.create_check_constraint(
        "ck_battery_configs_weight_unit",
        "battery_configs",
        "weight IS NULL OR weight_unit IS NOT NULL",
    )


def downgrade() -> None:
    # The number and the unit are not glued back together. Every other repair
    # migration here leaves its repair in place for the same reason: putting the
    # damage back is not a rollback, it is a second defect.
    op.drop_constraint("ck_battery_configs_weight_unit", "battery_configs", type_="check")
    op.drop_constraint("ck_battery_configs_weight", "battery_configs", type_="check")
    op.drop_constraint("fk_battery_configs_weight_unit", "battery_configs", type_="foreignkey")
    op.execute("ALTER TABLE battery_configs DROP COLUMN IF EXISTS weight_unit")
    op.drop_index("ix_weight_units_id", table_name="weight_units")
    op.drop_table("weight_units")
