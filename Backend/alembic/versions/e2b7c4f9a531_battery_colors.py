"""Battery colours: the groups, a card's group and its own colour («Ж-8»)

Revision ID: e2b7c4f9a531
Revises: e7b3d9f2a614
Create Date: 2026-10-29

The owner, 29.10.2026: wherever a person picks a battery it is highlighted by
colour -- Samsung green, EVE grey -- the colours are editable, and revisions of
one model are told apart.

  * **`battery_color_groups`** -- `name` String(40), never blank
    (`ck_battery_color_groups_name_not_blank`) and unique ignoring case
    (`uq_battery_color_groups_name`, a unique index on `lower(name)`);
    `color` CHAR(7), lower-case `#rrggbb` (`ck_battery_color_groups_color`);
    `created_at`.
  * **`battery_configs.color_group_id`** -> the group, ON DELETE SET NULL
    (`fk_battery_configs_color_group`), indexed; **`color_override`** CHAR(7)
    NULL under the same pattern (`ck_battery_configs_color_override`).

**The seed.** Every distinct `battery_configs.cell_code`, trimmed and
upper-cased, becomes a group membership: a code starting with EVE joins «EVE»
(the hall palette's graphite), one of the Samsung SDI codes joins «Samsung»
(the hall palette's green), and every other code gets a group named by the code
itself, its colour taken in order from the rest of the hall palette. A NULL or
empty code joins nothing. The colours are the LIGHT-theme values of
`--p-zone-*` in `Frontend/src/index.css`, copied here as constants -- a
migration never imports the frontend. Groups go in `ON CONFLICT DO NOTHING`
and cards are assigned only where `color_group_id` is still NULL, so a second
run changes nothing and a director's later choice is never overwritten.

**No repair.** The table is new, both columns arrive NULL, and the CHECK on
`color_override` is satisfied by NULL.

**The downgrade** counts the groups and the coloured cards it forgets, then
drops the two columns and the table.

Every value is spelled out rather than imported from `core.*`; no SQL here is
built from anything but constants.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import insert as pg_insert

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "e2b7c4f9a531"
down_revision: str | None = "e7b3d9f2a614"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

GROUPS = "battery_color_groups"
CARDS = "battery_configs"
HEX_CHECK = "color ~ '^#[0-9a-f]{6}$'"
OVERRIDE_CHECK = "color_override IS NULL OR color_override ~ '^#[0-9a-f]{6}$'"
NAME_CHECK = "char_length(btrim(name)) > 0"

# The hall palette, LIGHT theme (`Frontend/src/index.css`, «Я-3» on white).
GRAPHITE = "#52525b"
GREEN = "#226e36"
# The rest, in the order a code-named group takes them.
REST = ["#1f62a8", "#8a5100", "#a23a26", "#6a4aa8", "#106b5b", "#6e5630"]

EVE = "EVE"
EVE_PREFIX = "EVE"
SAMSUNG = "Samsung"
SAMSUNG_CODES = {"50S", "50E", "40T", "30T", "35E", "48G", "50G"}

DISTINCT_CODES = (
    "SELECT DISTINCT upper(btrim(cell_code)) AS code FROM battery_configs "
    "WHERE cell_code IS NOT NULL AND btrim(cell_code) <> '' ORDER BY 1"
)
ASSIGN = (
    "UPDATE battery_configs SET color_group_id = "
    "(SELECT id FROM battery_color_groups WHERE lower(name) = lower(:group)) "
    "WHERE color_group_id IS NULL AND upper(btrim(cell_code)) = :code"
)

groups_table = sa.table(
    GROUPS,
    sa.column("name", sa.String),
    sa.column("color", sa.String),
)


def group_of(code: str) -> str:
    """Which group a trimmed, upper-cased cell code joins."""
    if code.startswith(EVE_PREFIX):
        return EVE
    if code in SAMSUNG_CODES:
        return SAMSUNG
    return code


def plan(codes: list[str]) -> dict[str, str]:
    """group name -> colour, for the codes the cards carry."""
    wanted: dict[str, str] = {}
    others = 0
    for code in codes:
        name = group_of(code)
        if name in wanted:
            continue
        if name == EVE:
            wanted[name] = GRAPHITE
        elif name == SAMSUNG:
            wanted[name] = GREEN
        else:
            wanted[name] = REST[others % len(REST)]
            others += 1
    return wanted


def upgrade() -> None:
    op.create_table(
        GROUPS,
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("name", sa.String(40), nullable=False),
        sa.Column("color", sa.CHAR(7), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(HEX_CHECK, name="ck_battery_color_groups_color"),
        sa.CheckConstraint(NAME_CHECK, name="ck_battery_color_groups_name_not_blank"),
    )
    op.create_index("uq_battery_color_groups_name", GROUPS, [sa.text("lower(name)")], unique=True)

    op.add_column(CARDS, sa.Column("color_group_id", sa.Integer(), nullable=True))
    op.add_column(CARDS, sa.Column("color_override", sa.CHAR(7), nullable=True))
    op.create_foreign_key(
        "fk_battery_configs_color_group",
        CARDS,
        GROUPS,
        ["color_group_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index("ix_battery_configs_color_group_id", CARDS, ["color_group_id"])
    op.create_check_constraint("ck_battery_configs_color_override", CARDS, OVERRIDE_CHECK)

    bind = op.get_bind()
    codes = [row.code for row in bind.execute(sa.text(DISTINCT_CODES))]
    wanted = plan(codes)
    if wanted:
        bind.execute(
            pg_insert(groups_table)
            .values([{"name": name, "color": color} for name, color in wanted.items()])
            .on_conflict_do_nothing()
        )
    assigned = 0
    for code in codes:
        assigned += bind.execute(sa.text(ASSIGN), {"group": group_of(code), "code": code}).rowcount
    print(f"[МІГРАЦІЯ] Колірних груп за кодами елементів: {len(wanted)}")
    for name, color in wanted.items():
        print(f"[МІГРАЦІЯ]   «{name}» {color}")
    print(f"[МІГРАЦІЯ] Карток батарей, що отримали колір групи: {assigned}")


def downgrade() -> None:
    bind = op.get_bind()
    groups = bind.execute(sa.text("SELECT count(*) FROM battery_color_groups")).scalar_one()
    coloured = bind.execute(
        sa.text(
            "SELECT count(*) FROM battery_configs "
            "WHERE color_group_id IS NOT NULL OR color_override IS NOT NULL"
        )
    ).scalar_one()
    print(f"[МІГРАЦІЯ] Буде втрачено колірних груп: {groups}")
    print(f"[МІГРАЦІЯ] Буде втрачено кольорів у картках батарей: {coloured}")

    op.drop_constraint("ck_battery_configs_color_override", CARDS, type_="check")
    op.drop_index("ix_battery_configs_color_group_id", table_name=CARDS)
    op.drop_constraint("fk_battery_configs_color_group", CARDS, type_="foreignkey")
    op.drop_column(CARDS, "color_override")
    op.drop_column(CARDS, "color_group_id")
    op.drop_index("uq_battery_color_groups_name", table_name=GROUPS)
    op.drop_table(GROUPS)
