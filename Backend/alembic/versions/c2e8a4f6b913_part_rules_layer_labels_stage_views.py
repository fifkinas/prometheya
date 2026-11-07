"""Names and layers as data: `part_rules`, `layer_labels`, `catalog_stage_views` («Р-25g-a»)

Revision ID: c2e8a4f6b913
Revises: f6b3d8a2c917
Create Date: 2026-11-07

Three tables and a seed, and nothing about `catalog_media` changes: a stored
model gets its `part` / `pid` / `name_uk` keys at its first publish, from the
CAD names still in the file, so there is no data pass here.

- `part_rules` — a name or a layer a person gave a group of parts, for the
  whole plant (by the CAD name) or for one battery card (by name, by the CAD
  appearance, by one node of one file); 'draft' until published, 'live'
  after; never deleted, retired. Nine CHECKs and the partial unique index
  `uq_part_rules_key` (one draft and one live rule per key among the rules not
  retired, NULLS NOT DISTINCT so the plant's NULL card counts as one card).
- `layer_labels` — the nine layers' names, plant-wide, seeded from the labels
  `core.battery_layers.LAYERS` carries today (written out below as data, not
  imported: a migration must say the same thing in a year).
- `catalog_stage_views` — a stage's view of a card's model; the table only,
  its route is «Р-25g-c».

**Repair, then constrain** (invariant 10). A `layer_labels` somebody made by
hand before the migration is adopted: a label that is blank or longer than 40
is reset to the seed's and counted, a row for a code outside the nine is
dropped and counted (a label for a layer that does not exist names nothing),
the missing codes are seeded, and only then are its CHECKs created.

The downgrade drops the three tables and counts the rules it forgets.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "c2e8a4f6b913"
down_revision: str | None = "f6b3d8a2c917"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

RULES = "part_rules"
LABELS = "layer_labels"
VIEWS = "catalog_stage_views"

# The nine, in the viewer's order, with the label each carries today.
SEED: tuple[tuple[str, str], ...] = (
    ("cells", "Комірки 21700"),
    ("weld_strip", "Нікелева стрічка"),
    ("balancer", "Балансир"),
    ("holder", "Холдер"),
    ("power", "Силовий провід"),
    ("insulation", "Ізоляційні кільця"),
    ("solder", "Точки пайки"),
    ("shell", "Корпус"),
    ("other", "Інше"),
)
CODES_SQL = ", ".join(f"'{code}'" for code, _label in SEED)

FK_RULES_BATTERY = "fk_part_rules_battery"
CK_RULES_SCOPE = "ck_part_rules_scope"
CK_RULES_MATCH_KIND = "ck_part_rules_match_kind"
CK_RULES_CARD_ONLY = "ck_part_rules_card_only_kinds"
CK_RULES_MATCH_KEY = "ck_part_rules_match_key"
CK_RULES_MEDIA_SHA = "ck_part_rules_media_sha"
CK_RULES_LAYER = "ck_part_rules_layer_code"
CK_RULES_NAME = "ck_part_rules_name_uk"
CK_RULES_STATE = "ck_part_rules_state"
CK_RULES_RETIRED = "ck_part_rules_retired"
UQ_RULES_KEY = "uq_part_rules_key"

CK_LABELS_CODE = "ck_layer_labels_code"
CK_LABELS_LABEL = "ck_layer_labels_label"

FK_VIEWS_BATTERY = "fk_catalog_stage_views_battery"
CK_VIEWS_STAGE = "ck_catalog_stage_views_stage"
CK_VIEWS_LAYERS = "ck_catalog_stage_views_layers"
UQ_VIEWS = "uq_catalog_stage_views_battery_stage"

VIEWS_LAYERS_SQL = (
    "jsonb_typeof(layers) = 'object' AND NOT jsonb_path_exists(layers, "
    "'$.keyvalue() ? (!(@.key like_regex \"^(cells|weld_strip|balancer|holder|"
    'power|insulation|solder|shell|other)$") '
    '|| !(@.value == "shown" || @.value == "ghost" || @.value == "hidden"))\')'
)


def _exists(bind, table: str) -> bool:
    return bool(
        bind.execute(sa.text("SELECT to_regclass(:table) IS NOT NULL"), {"table": table}).scalar()
    )


def _labels(bind) -> tuple[int, int]:
    """Create `layer_labels`, or adopt and repair one made by hand. Returns (reset, dropped)."""
    if not _exists(bind, LABELS):
        op.create_table(
            LABELS,
            sa.Column("code", sa.String(20), primary_key=True),
            sa.Column("label_uk", sa.String(), nullable=False),
            sa.Column("updated_by_name", sa.String(120), nullable=True),
            sa.Column(
                "updated_at",
                sa.DateTime(timezone=True),
                server_default=sa.text("now()"),
                nullable=False,
            ),
        )
        reset = dropped = 0
    else:
        op.execute(f"ALTER TABLE {LABELS} DROP CONSTRAINT IF EXISTS {CK_LABELS_CODE}")
        op.execute(f"ALTER TABLE {LABELS} DROP CONSTRAINT IF EXISTS {CK_LABELS_LABEL}")
        dropped = bind.execute(
            sa.text(f"DELETE FROM {LABELS} WHERE code NOT IN ({CODES_SQL})")
        ).rowcount
        reset = 0
        for code, label in SEED:
            reset += bind.execute(
                sa.text(
                    f"UPDATE {LABELS} SET label_uk = :label, updated_by_name = NULL "
                    "WHERE code = :code AND (label_uk IS NULL "
                    "OR char_length(btrim(label_uk)) NOT BETWEEN 1 AND 40)"
                ),
                {"code": code, "label": label},
            ).rowcount
    for code, label in SEED:
        bind.execute(
            sa.text(
                f"INSERT INTO {LABELS} (code, label_uk) VALUES (:code, :label) "
                "ON CONFLICT (code) DO NOTHING"
            ),
            {"code": code, "label": label},
        )
    op.create_check_constraint(CK_LABELS_CODE, LABELS, f"code IN ({CODES_SQL})")
    op.create_check_constraint(
        CK_LABELS_LABEL, LABELS, "char_length(btrim(label_uk)) BETWEEN 1 AND 40"
    )
    return reset, dropped


def upgrade() -> None:
    bind = op.get_bind()

    op.create_table(
        RULES,
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("scope", sa.String(5), nullable=False),
        sa.Column(
            "battery_id",
            sa.Integer(),
            sa.ForeignKey("battery_configs.id", name=FK_RULES_BATTERY, ondelete="CASCADE"),
            nullable=True,
        ),
        sa.Column("match_kind", sa.String(10), nullable=False),
        sa.Column("match_key", sa.String(300), nullable=False),
        sa.Column("media_sha", sa.String(64), nullable=True),
        sa.Column("layer_code", sa.String(20), nullable=True),
        sa.Column("name_uk", sa.String(), nullable=True),
        sa.Column("state", sa.String(5), server_default=sa.text("'draft'"), nullable=False),
        sa.Column("created_by_name", sa.String(120), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("retired_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("retired_by_name", sa.String(120), nullable=True),
        sa.CheckConstraint(
            "(scope = 'plant' AND battery_id IS NULL) OR (scope = 'card' AND battery_id IS NOT NULL)",
            name=CK_RULES_SCOPE,
        ),
        sa.CheckConstraint(
            "match_kind IN ('name', 'appearance', 'node')", name=CK_RULES_MATCH_KIND
        ),
        sa.CheckConstraint("match_kind = 'name' OR scope = 'card'", name=CK_RULES_CARD_ONLY),
        sa.CheckConstraint("btrim(match_key) <> ''", name=CK_RULES_MATCH_KEY),
        sa.CheckConstraint(
            "(match_kind = 'node') = (media_sha IS NOT NULL) "
            "AND (media_sha IS NULL OR media_sha ~ '^[0-9a-f]{64}$')",
            name=CK_RULES_MEDIA_SHA,
        ),
        sa.CheckConstraint(
            f"layer_code IS NULL OR layer_code IN ({CODES_SQL})", name=CK_RULES_LAYER
        ),
        sa.CheckConstraint(
            "name_uk IS NULL OR char_length(btrim(name_uk)) BETWEEN 1 AND 60", name=CK_RULES_NAME
        ),
        sa.CheckConstraint("state IN ('draft', 'live')", name=CK_RULES_STATE),
        sa.CheckConstraint(
            "(retired_at IS NULL) = (retired_by_name IS NULL)", name=CK_RULES_RETIRED
        ),
    )
    op.create_index(
        UQ_RULES_KEY,
        RULES,
        ["scope", "battery_id", "match_kind", "match_key", "state"],
        unique=True,
        postgresql_where=sa.text("retired_at IS NULL"),
        postgresql_nulls_not_distinct=True,
    )

    reset, dropped = _labels(bind)

    op.create_table(
        VIEWS,
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "battery_id",
            sa.Integer(),
            sa.ForeignKey("battery_configs.id", name=FK_VIEWS_BATTERY, ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("stage", sa.String(10), nullable=False),
        sa.Column("layers", postgresql.JSONB(), nullable=False),
        sa.Column("updated_by_name", sa.String(120), nullable=False),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "stage IN ('assembly', 'welding', 'soldering', 'testing')", name=CK_VIEWS_STAGE
        ),
        sa.CheckConstraint(VIEWS_LAYERS_SQL, name=CK_VIEWS_LAYERS),
        sa.UniqueConstraint("battery_id", "stage", name=UQ_VIEWS),
    )

    print(
        "[МІГРАЦІЯ] Назви деталей як дані: правила, підписи шарів, вигляди етапів; "
        f"підписів скинуто до початкових {reset}, кодів поза дев'ятьма відкинуто {dropped}"
    )


def downgrade() -> None:
    bind = op.get_bind()
    forgotten = bind.execute(sa.text(f"SELECT count(*) FROM {RULES}")).scalar() or 0
    views = bind.execute(sa.text(f"SELECT count(*) FROM {VIEWS}")).scalar() or 0
    op.drop_table(VIEWS)
    op.drop_table(LABELS)
    op.drop_index(UQ_RULES_KEY, table_name=RULES)
    op.drop_table(RULES)
    print(
        "[МІГРАЦІЯ] Назви деталей як дані прибрано: "
        f"забуто правил {forgotten}, виглядів етапів {views}"
    )
