"""The battery constructor: the article stops being a typed string

Revision ID: e8b3d5f2a7c4
Revises: b6e4d9a2c751
Create Date: 2026-09-05

A battery card has had exactly one identifying column since the beginning:
`name`, free text, typed by a director into a field labelled «Назва». Every
work log, print row, bill of material and payroll line joins on that string.
What the string MEANS — six groups in series, three cells in parallel, a
21700 EVE50E cell, revision one — lives nowhere in this database at all.

Two things follow from that, and both were reported rather than predicted.

- **Nothing can be asked about a battery's parts.** There is no query behind
  «скільки ми зібрали на елементах Samsung». The foreman's tablet filters the
  battery list by manufacturer with three literals compiled into
  `BatteryPicker.tsx` — `EVE`, `50S`, `P42A` matched as substrings of the name
  — and the third of them matches no card the plant has ever had. A filter
  chip that silently selects nothing is the shape this defect takes on a
  screen.
- **A card can be named anything.** `PRO-6S3P-21700-EVE50E-01` is the house
  spelling and all twelve live cards follow it, but nothing enforced it, and
  the two batteries the small sticker could print before 20.08.2026 were the
  two whose format strings happened to be written into the print path.

The owner's decisions of 05.09.2026 are what this migration puts into the
schema:

1. **The article is an identity and is immutable inside a card.** It is S, P,
   the form factor, the cell code and the revision. A different part is a new
   revision — a new row — and a typo is an explicit «Перейменувати» that
   repoints the specification, journals both names and leaves past output
   under the old one. `battery_renames` is the record of that, and it is the
   only place the database will ever be able to answer the question
   «як ця картка називалася раніше».
2. **A battery's components are warehouse materials.** One item master, not
   two: `materials` gains a `kind` out of a small dictionary, and the bill of
   material is `battery_specs` gaining `battery_id`. A second «Комплектуючі»
   directory would have been free to disagree with the shelf about how much of
   something there is.
3. **The cell is a row, not a substring.** `battery_cells` is what the
   constructor picks from and `cell_manufacturers` is what the tablet's filter
   chips will be built from, so a chip cannot go stale the way `P42A` did.

**The grammar is frozen in this file and it is a copy on purpose.** The same
regular expression lives in `core/battery_article.py`, in
`ck_battery_configs_article_parts` and in the frontend mirror, and the four
have to agree byte for byte. A migration that imported the application's copy
would reproduce whatever the application says in 2028, not what it said on the
day this ran — and the twelve rows it repaired were repaired under the rule as
it was written here. `tests/fixtures/battery_articles.json` is the shared
fixture that keeps the living copies from drifting apart; this one is not
supposed to move at all.

**Why the round trip and not only the regex.** A name links to its parts only
when composing those parts back yields the stored name byte for byte. The
regex already refuses a leading zero and a `00` revision, so the round trip
looks redundant — and it is the lock rather than the belt. Any future widening
of the grammar that would let two different names produce the same five parts
is caught here without anybody remembering to think about it, and
`ck_battery_configs_article_parts` enforces exactly the same equality in the
schema afterwards. The two cannot disagree.

**An unknown cell code is captured, never assumed.** If a card parses in full
but names a cell that is not in the directory, the code is inserted as a
`battery_cells` row with `is_active = false` and `manufacturer_code` NULL —
the form factor comes from the name, everything else stays empty — and the
card is linked to it. This is the `c9d5e7f3a8b2` precedent: capture what the
data proves existed, and do not make it assignable. The alternative was to
leave such a card with five NULL parts forever, because nothing outside a
migration ever reads a legacy name again. On the plant, as of 05.09.2026,
there are no such cards: all twelve are `EVE50E` or `50S`, both seeded.

**What this migration will not do.** It never writes `battery_configs.name`.
That column is the join key of every report in the system, and a name a repair
step «corrected» would detach a card from its own output silently. A card
whose name does not parse keeps its name, keeps all five parts NULL — a legal
state, `ck_battery_configs_article_parts` says so — and is printed on the
deploy log by name and by reason, so a person can decide about it. Nothing is
deleted, here or anywhere: a `battery_specs` row naming a card that does not
exist stays exactly where it is, unlinked, and is named on the log too.

**The weight-unit CHECK is widened, not duplicated.** `weight_gross` and
`weight_box` join `weight`, and all three share ONE `weight_unit`. Three unit
dropdowns on one card would invite «1,95 кг» beside «2100 г» on the same
sticker — the same class of defect as the «кг кг» month of 04.09.2026 that
created the unit column in the first place, and harder to spot, because each
field would be internally consistent. So `ck_battery_configs_weight_unit`
becomes «any weight at all means the unit is named» rather than gaining two
siblings. Dropping and re-creating a CHECK on a live table is a schema change,
and it is safe here for a reason worth writing down rather than trusting: the
two new columns are NULL on every existing row at the moment it happens, so
the new predicate reduces to the old one exactly and there is nothing to
repair before it.

What the plant's own database will print, and what the staging rehearsal must
show before this reaches `main`: `cell_manufacturers 0→3`, `battery_cells 0→2`,
`material_kinds 0→7`, no table smaller than it was, and three log lines —
«карток розібрано на частини: 12», «не вдалося розібрати: 0» and
«елементів без характеристик: 2». Any other number stops the push.

Notes on the SQL:

- the four new tables carry their constraints inline in `create_table`. There
  is nothing to repair on a table that did not exist a statement ago
  (`c2d7f4b8e163` makes the same point), so the repair-then-constrain split
  applies only to `battery_configs`, `battery_specs` and `materials` — which
  is exactly what step 7 covers.
- `ADD COLUMN IF NOT EXISTS` throughout step 5, and the count printed there is
  read back out of `information_schema` rather than assumed: a partial earlier
  run must be able to finish.
- `fk_battery_configs_cell` has no ON UPDATE, alone among the foreign keys
  here. A cascade would move `cell_code` while `name` stayed as it was, which
  is precisely the disagreement `ck_battery_configs_article_parts` exists to
  forbid, and the write would fail at the far end of a rename nobody could
  explain. The cell editor refuses a code change instead.
- `P42A` is deliberately NOT seeded, although Molicel is. It is the fixture
  `scripts/check_migration_repairs.py` uses to prove the capture path above,
  and it is on no live card; the director adds it from «Елементи» with its
  electrical values when the plant first builds on it.
- `norm` is named explicitly by nothing here because nothing here inserts a
  battery card, and `ALTER COLUMN norm SET DEFAULT` is deliberately not done:
  the 1 on all twelve live cards is what the form shipped with, not a
  measurement, and changing a default is not this feature's business.
"""

from __future__ import annotations

import re
from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "e8b3d5f2a7c4"
down_revision: str | None = "b6e4d9a2c751"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


# --- The grammar, frozen ----------------------------------------------------
# Byte-identical to `core.battery_article.ARTICLE`, and deliberately a copy
# rather than an import: see the docstring. Group by group —
#   ([1-9][0-9]?)S    S, 1..99, never spelled with a leading zero
#   ([1-9][0-9]?)P    P, the same shape
#   ([A-Z0-9]{3,8})   the form factor of the cell
#   ([A-Z0-9]{1,7})   the cell code
#   ((?!00)[0-9]{2})  the revision: exactly two digits, and never zero
ARTICLE = re.compile(
    r"^PRO-([1-9][0-9]?)S([1-9][0-9]?)P-([A-Z0-9]{3,8})-([A-Z0-9]{1,7})-((?!00)[0-9]{2})$"
)


def _compose(series: int, parallel: int, form_factor: str, cell_code: str, revision: int) -> str:
    """Spell the five parts back into an article, the way `compose()` does."""
    return f"PRO-{series}S{parallel}P-{form_factor}-{cell_code}-{revision:02d}"


# --- Seeds ------------------------------------------------------------------
# (code, name). Molicel has no cell in the directory yet and that is correct:
# the owner's own catalog names it, the plant buys P42A, and the director types
# that cell in with its electrical values rather than having a migration invent
# them. A manufacturer with no cells simply draws no filter chip.
SEEDED_MANUFACTURERS = (
    ("eve", "EVE"),
    ("samsung", "Samsung"),
    ("molicel", "Molicel"),
)

# (code, manufacturer code, form factor). Exactly the two cells the twelve live
# cards are built on. Electrical values stay NULL — nobody here has measured
# them and a label line computed from a guess is worse than a missing one.
SEEDED_CELLS = (
    ("EVE50E", "eve", "21700"),
    ("50S", "samsung", "21700"),
)

# (code, the Ukrainian name the warehouse screen shows). Seven, not the four
# the plan was written with: the last three have their own sheet in all
# seventeen preparation workbooks, their own instruction workbook, and their
# own geometry in the 3D model, so they are parts the plant fits rather than
# categories somebody imagined.
SEEDED_KINDS = (
    ("connector", "Конектор"),
    ("balancer", "Балансир"),
    ("wire", "Провід"),
    ("weld_strip", "Стрічка для зварювання"),
    ("insulation", "Ізоляція"),
    ("heat_shrink", "Термоусадка"),
    ("holder", "Холдер"),
)

# --- The columns step 5 adds, so that step can count what it did ------------
BATTERY_CONFIG_COLUMNS = (
    ("cells_series", "INTEGER"),
    ("cells_parallel", "INTEGER"),
    ("form_factor", "VARCHAR(8)"),
    ("cell_code", "VARCHAR(7)"),
    ("revision", "INTEGER"),
    ("norm_weld", "INTEGER"),
    ("display_name", "VARCHAR(120)"),
    ("modification", "VARCHAR(120)"),
    ("options", "VARCHAR(200)"),
    ("geometry", "VARCHAR(120)"),
    ("cell_layout", "VARCHAR(120)"),
    ("video_url", "VARCHAR(500)"),
    ("weight_gross", "VARCHAR"),
    ("weight_box", "VARCHAR"),
)

# What step 7 puts on the three tables that already existed, listed so the line
# it prints can be a read-back out of the catalog rather than a number typed
# into a print statement and left to go stale.
CONSTRAINED = (
    "ck_battery_configs_cells_series",
    "ck_battery_configs_cells_parallel",
    "ck_battery_configs_form_factor",
    "ck_battery_configs_revision",
    "ck_battery_configs_norm_weld",
    "ck_battery_configs_text_no_newlines",
    "ck_battery_configs_weight_gross",
    "ck_battery_configs_weight_box",
    "ck_battery_configs_weight_unit",
    "ck_battery_configs_article_parts",
    "fk_battery_configs_cell",
    "fk_battery_specs_battery",
    "uq_battery_specs_battery_material",
    "fk_materials_kind",
)
# The one plain index among them; `pg_constraint` does not know about it.
SPECS_BATTERY_INDEX = "ix_battery_specs_battery_id"

# Why a card could not be taken apart. Both are printed beside the name so the
# director reading the deploy log can tell «this is not our spelling» from
# «this looks like our spelling and is not».
NOT_BY_THE_SCHEME = "не за схемою PRO-6S3P-21700-EVE50E-01"
NO_ROUND_TRIP = "частини не збираються назад у цю саму назву"


def _column_count(bind: sa.engine.Connection, table: str, columns: Sequence[str]) -> int:
    """How many of `columns` the table actually has right now."""
    return int(
        bind.execute(
            sa.text(
                "SELECT count(*) FROM information_schema.columns "
                "WHERE table_name = :t AND column_name = ANY(CAST(:c AS text[]))"
            ).bindparams(t=table, c=list(columns))
        ).scalar()
        or 0
    )


def _constraint_count(bind: sa.engine.Connection, names: Sequence[str]) -> int:
    """How many of `names` the database actually holds as constraints."""
    return int(
        bind.execute(
            sa.text(
                "SELECT count(*) FROM pg_constraint WHERE conname = ANY(CAST(:n AS text[]))"
            ).bindparams(n=list(names))
        ).scalar()
        or 0
    )


def upgrade() -> None:
    bind = op.get_bind()

    # --- 1. Whose cells these are -------------------------------------------
    op.create_table(
        "cell_manufacturers",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("code", sa.String(length=40), nullable=False),
        sa.Column("name", sa.String(length=60), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("display_order", sa.Integer(), nullable=False, server_default="9999"),
        sa.UniqueConstraint("code", name="uq_cell_manufacturers_code"),
        sa.UniqueConstraint("name", name="uq_cell_manufacturers_name"),
        sa.CheckConstraint("code ~ '^[a-z0-9_]+$'", name="ck_cell_manufacturers_code_slug"),
        sa.CheckConstraint(
            r"btrim(name) <> '' AND name !~ '[\r\n]'",
            name="ck_cell_manufacturers_name_not_blank",
        ),
    )
    op.create_index("ix_cell_manufacturers_id", "cell_manufacturers", ["id"])

    makers = 0
    for place, (code, name) in enumerate(SEEDED_MANUFACTURERS, start=1):
        makers += bind.execute(
            sa.text(
                "INSERT INTO cell_manufacturers (code, name, is_active, display_order) "
                "VALUES (:code, :name, true, :place) ON CONFLICT (code) DO NOTHING"
            ).bindparams(code=code, name=name, place=place)
        ).rowcount
    print(f"[МІГРАЦІЯ] Виробників елементів додано в довідник: {makers}")

    # --- 2. The cells an article is built from ------------------------------
    op.create_table(
        "battery_cells",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("code", sa.String(length=7), nullable=False),
        # Nullable: the capture path below has no manufacturer to attach, and
        # three of the plant's own prismatic cards name cells whose maker
        # nobody has written down. Both render as «Виробник не вказано».
        sa.Column("manufacturer_code", sa.String(length=40), nullable=True),
        sa.Column("model", sa.String(length=60), nullable=True),
        sa.Column("form_factor", sa.String(length=8), nullable=False),
        sa.Column("chemistry", sa.String(length=20), nullable=True),
        sa.Column("capacity_mah", sa.Integer(), nullable=True),
        sa.Column("nominal_voltage_mv", sa.Integer(), nullable=True),
        sa.Column("max_discharge_ma", sa.Integer(), nullable=True),
        sa.Column("datasheet_url", sa.String(length=500), nullable=True),
        # No reader in this batch: the declared attach point for the automatic
        # S x P line in the bill of material.
        sa.Column("material_id", sa.Integer(), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.UniqueConstraint("code", name="uq_battery_cells_code"),
        sa.CheckConstraint("code ~ '^[A-Z0-9]{1,7}$'", name="ck_battery_cells_code"),
        sa.CheckConstraint("form_factor ~ '^[A-Z0-9]{3,8}$'", name="ck_battery_cells_form_factor"),
        sa.CheckConstraint(
            "capacity_mah IS NULL OR capacity_mah > 0", name="ck_battery_cells_capacity"
        ),
        sa.CheckConstraint(
            "nominal_voltage_mv IS NULL OR nominal_voltage_mv > 0",
            name="ck_battery_cells_voltage",
        ),
        sa.CheckConstraint(
            "max_discharge_ma IS NULL OR max_discharge_ma > 0",
            name="ck_battery_cells_discharge",
        ),
        sa.ForeignKeyConstraint(
            ["manufacturer_code"],
            ["cell_manufacturers.code"],
            name="fk_battery_cells_manufacturer",
            ondelete="RESTRICT",
            onupdate="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["material_id"],
            ["materials.id"],
            name="fk_battery_cells_material",
            ondelete="SET NULL",
        ),
    )
    op.create_index("ix_battery_cells_id", "battery_cells", ["id"])

    cells = 0
    for code, maker, form_factor in SEEDED_CELLS:
        cells += bind.execute(
            sa.text(
                "INSERT INTO battery_cells (code, manufacturer_code, form_factor, is_active) "
                "VALUES (:code, :maker, :ff, true) ON CONFLICT (code) DO NOTHING"
            ).bindparams(code=code, maker=maker, ff=form_factor)
        ).rowcount
    print(f"[МІГРАЦІЯ] Елементів додано в довідник: {cells}")

    # Counted rather than assumed, because a plant that already has cells typed
    # in by hand should read its own number here and not the seed's.
    blank = bind.execute(
        sa.text(
            "SELECT count(*) FROM battery_cells WHERE capacity_mah IS NULL "
            "OR nominal_voltage_mv IS NULL OR max_discharge_ma IS NULL"
        )
    ).scalar()
    print(f"[МІГРАЦІЯ] елементів без характеристик (заповніть у розділі «Елементи»): {blank}")

    # --- 3. What kind of part a material is ---------------------------------
    op.create_table(
        "material_kinds",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("code", sa.String(length=40), nullable=False),
        sa.Column("label_uk", sa.String(length=60), nullable=False),
        sa.Column("display_order", sa.Integer(), nullable=False, server_default="9999"),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.UniqueConstraint("code", name="uq_material_kinds_code"),
        sa.CheckConstraint("code ~ '^[a-z0-9_]+$'", name="ck_material_kinds_code_slug"),
    )
    op.create_index("ix_material_kinds_id", "material_kinds", ["id"])

    kinds = 0
    for place, (code, label) in enumerate(SEEDED_KINDS, start=1):
        kinds += bind.execute(
            sa.text(
                "INSERT INTO material_kinds (code, label_uk, display_order, is_active) "
                "VALUES (:code, :label, :place, true) ON CONFLICT (code) DO NOTHING"
            ).bindparams(code=code, label=label, place=place)
        ).rowcount
    print(f"[МІГРАЦІЯ] Видів комплектуючих додано в довідник: {kinds}")

    # --- 4. Two tables that start empty and stay empty today ----------------
    # No seed and no backfill for either. A premium nobody has agreed to and a
    # rename nobody performed are both facts about the plant that this database
    # does not hold, and inventing one is worse than an empty section in the
    # card editor saying so.
    op.create_table(
        "battery_role_bonuses",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("battery_id", sa.Integer(), nullable=False),
        sa.Column("specialization_code", sa.String(), nullable=False),
        sa.Column("bonus_kopecks", sa.Integer(), nullable=False),
        sa.UniqueConstraint(
            "battery_id", "specialization_code", name="uq_battery_role_bonuses_battery_role"
        ),
        sa.CheckConstraint("bonus_kopecks > 0", name="ck_battery_role_bonuses_amount"),
        sa.ForeignKeyConstraint(
            ["battery_id"],
            ["battery_configs.id"],
            name="fk_battery_role_bonuses_battery",
            ondelete="CASCADE",
        ),
        # RESTRICT on delete, CASCADE on update: the house rule for a foreign
        # key into `specializations.code` since `e5b2c8a41f36`.
        sa.ForeignKeyConstraint(
            ["specialization_code"],
            ["specializations.code"],
            name="fk_battery_role_bonuses_specialization",
            ondelete="RESTRICT",
            onupdate="CASCADE",
        ),
    )
    op.create_index("ix_battery_role_bonuses_id", "battery_role_bonuses", ["id"])

    op.create_table(
        "battery_renames",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("battery_id", sa.Integer(), nullable=True),
        sa.Column("old_name", sa.String(), nullable=False),
        sa.Column("new_name", sa.String(), nullable=False),
        sa.Column(
            "renamed_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column("renamed_by_id", sa.Integer(), nullable=True),
        sa.Column("renamed_by_name", sa.String(), nullable=False),
        sa.CheckConstraint("old_name <> new_name", name="ck_battery_renames_differ"),
        # SET NULL on both, with the names stored beside them: deleting the
        # card or the person must not delete the fact that a rename happened.
        sa.ForeignKeyConstraint(
            ["battery_id"],
            ["battery_configs.id"],
            name="fk_battery_renames_battery",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["renamed_by_id"],
            ["workers.id"],
            name="fk_battery_renames_worker",
            ondelete="SET NULL",
        ),
    )
    op.create_index("ix_battery_renames_id", "battery_renames", ["id"])
    op.create_index("ix_battery_renames_old_name", "battery_renames", ["old_name"])
    print("[МІГРАЦІЯ] Таблиці надбавок і перейменувань створено порожніми, нічого не вигадано: 0")

    # --- 5. The new columns, all nullable -----------------------------------
    # IF NOT EXISTS throughout so a partial earlier run can finish, and the
    # count is read back out of the catalog rather than assumed for the same
    # reason: what matters is what the table has now.
    for column, sql_type in BATTERY_CONFIG_COLUMNS:
        op.execute(f"ALTER TABLE battery_configs ADD COLUMN IF NOT EXISTS {column} {sql_type}")
    op.execute("ALTER TABLE battery_specs ADD COLUMN IF NOT EXISTS battery_id INTEGER")
    op.execute("ALTER TABLE materials ADD COLUMN IF NOT EXISTS kind VARCHAR(40)")

    added = _column_count(bind, "battery_configs", [c for c, _ in BATTERY_CONFIG_COLUMNS])
    added += _column_count(bind, "battery_specs", ["battery_id"])
    added += _column_count(bind, "materials", ["kind"])
    print(f"[МІГРАЦІЯ] Нових колонок на місці: {added}")

    # ---- repair, before the constraints below can refuse anything ----------
    # --- 6a. Every card, taken apart if it can be --------------------------
    known_cells = {
        row[0] for row in bind.execute(sa.text("SELECT code FROM battery_cells")).fetchall()
    }
    parsed = 0
    unparsed: list[tuple[str, str]] = []

    for battery_id, name in bind.execute(
        sa.text("SELECT id, name FROM battery_configs ORDER BY id")
    ).fetchall():
        # `fullmatch` and not `match`: `$` also matches before a trailing
        # newline, and a name ending in one would otherwise be taken apart into
        # parts that compose back into a different string.
        found = ARTICLE.fullmatch(name)
        if found is None:
            unparsed.append((name, NOT_BY_THE_SCHEME))
            continue

        series = int(found.group(1))
        parallel = int(found.group(2))
        form_factor = found.group(3)
        cell_code = found.group(4)
        revision = int(found.group(5))

        if _compose(series, parallel, form_factor, cell_code, revision) != name:
            unparsed.append((name, NO_ROUND_TRIP))
            continue

        if cell_code not in known_cells:
            # Captured, never made assignable: `is_active = false` keeps it out
            # of the constructor while the card that proved it exists keeps a
            # structured article. The manufacturer is left NULL because the
            # name does not carry one and guessing would put a wrong brand on
            # the tablet's filter chips.
            bind.execute(
                sa.text(
                    "INSERT INTO battery_cells "
                    "(code, manufacturer_code, form_factor, is_active) "
                    "VALUES (:code, NULL, :ff, false) ON CONFLICT (code) DO NOTHING"
                ).bindparams(code=cell_code, ff=form_factor)
            )
            known_cells.add(cell_code)
            print(
                f"[МІГРАЦІЯ] Невідомий код елемента «{cell_code}» занесено в довідник як виведений"
            )

        bind.execute(
            sa.text(
                "UPDATE battery_configs SET cells_series = :s, cells_parallel = :p, "
                "form_factor = :ff, cell_code = :code, revision = :rev WHERE id = :id"
            ).bindparams(
                s=series,
                p=parallel,
                ff=form_factor,
                code=cell_code,
                rev=revision,
                id=battery_id,
            )
        )
        parsed += 1

    print(f"[МІГРАЦІЯ] карток розібрано на частини: {parsed}")
    print(f"[МІГРАЦІЯ] карток, назву яких не вдалося розібрати (залишено як є): {len(unparsed)}")
    for name, reason in unparsed:
        print(f"[МІГРАЦІЯ]   «{name}» — {reason}")
    if unparsed:
        print(f"[МІГРАЦІЯ] Таких карток: {len(unparsed)}. Артикул не змінено.")

    # --- 6b. The bill of material, linked by the name it already carries ----
    # `battery_name` has never been a foreign key, so it is free text that may
    # name a card that was renamed by hand or never existed. Those rows are
    # left exactly as they are — unlinked, undeleted, and printed below — and
    # `uq_battery_specs_battery_material` cannot be broken by this UPDATE
    # because `uq_battery_specs_name_material` already forbids two rows sharing
    # a name and a material, and the names it maps from are unique.
    linked = bind.execute(
        sa.text(
            "UPDATE battery_specs s SET battery_id = c.id FROM battery_configs c "
            "WHERE s.battery_id IS NULL AND s.battery_name = c.name"
        )
    ).rowcount
    print(f"[МІГРАЦІЯ] рядків специфікації прив'язано до карток: {linked}")

    orphans = bind.execute(
        sa.text(
            "SELECT DISTINCT battery_name FROM battery_specs "
            "WHERE battery_id IS NULL ORDER BY battery_name"
        )
    ).fetchall()
    for (battery_name,) in orphans:
        print(f"[МІГРАЦІЯ]   УВАГА: специфікація «{battery_name}» — картки з такою назвою немає")
    if orphans:
        print(f"[МІГРАЦІЯ] Таких назв: {len(orphans)}. Рядки специфікації збережено як є.")

    # ---- constrain ---------------------------------------------------------
    # Only the three pre-existing tables appear here. The four created above
    # carry their constraints inline, because a table one statement old has
    # nothing that could contradict them.
    op.create_check_constraint(
        "ck_battery_configs_cells_series",
        "battery_configs",
        "cells_series IS NULL OR (cells_series BETWEEN 1 AND 99)",
    )
    op.create_check_constraint(
        "ck_battery_configs_cells_parallel",
        "battery_configs",
        "cells_parallel IS NULL OR (cells_parallel BETWEEN 1 AND 99)",
    )
    op.create_check_constraint(
        "ck_battery_configs_form_factor",
        "battery_configs",
        "form_factor IS NULL OR form_factor ~ '^[A-Z0-9]{3,8}$'",
    )
    op.create_check_constraint(
        "ck_battery_configs_revision",
        "battery_configs",
        "revision IS NULL OR (revision BETWEEN 1 AND 99)",
    )
    op.create_check_constraint(
        "ck_battery_configs_norm_weld",
        "battery_configs",
        "norm_weld IS NULL OR norm_weld > 0",
    )
    op.create_check_constraint(
        "ck_battery_configs_text_no_newlines",
        "battery_configs",
        r"display_name !~ '[\r\n]' AND modification !~ '[\r\n]' "
        r"AND options !~ '[\r\n]' AND geometry !~ '[\r\n]' "
        r"AND cell_layout !~ '[\r\n]' AND video_url !~ '[\r\n]'",
    )
    op.create_check_constraint(
        "ck_battery_configs_weight_gross",
        "battery_configs",
        r"weight_gross IS NULL OR weight_gross ~ '^[0-9]+([.,][0-9]{1,3})?$'",
    )
    op.create_check_constraint(
        "ck_battery_configs_weight_box",
        "battery_configs",
        r"weight_box IS NULL OR weight_box ~ '^[0-9]+([.,][0-9]{1,3})?$'",
    )
    # Widened in place, so that one unit column goes on serving all three
    # weights. Nothing to repair first: both new columns are NULL on every row
    # at this moment, which makes the new predicate identical to the old one on
    # this data. It stops being identical from the first gross weight typed in,
    # which is the whole point of widening it now rather than later.
    op.drop_constraint("ck_battery_configs_weight_unit", "battery_configs", type_="check")
    op.create_check_constraint(
        "ck_battery_configs_weight_unit",
        "battery_configs",
        "(weight IS NULL AND weight_gross IS NULL AND weight_box IS NULL) "
        "OR weight_unit IS NOT NULL",
    )
    # The schema's half of the round-trip law: the same equality the repair
    # above applied, said in SQL so that nothing outside this application can
    # leave a name and its parts disagreeing.
    op.create_check_constraint(
        "ck_battery_configs_article_parts",
        "battery_configs",
        "(cells_series IS NULL AND cells_parallel IS NULL AND form_factor IS NULL "
        "AND cell_code IS NULL AND revision IS NULL) "
        "OR (cells_series IS NOT NULL AND cells_parallel IS NOT NULL "
        "AND form_factor IS NOT NULL AND cell_code IS NOT NULL AND revision IS NOT NULL "
        "AND name = 'PRO-' || cells_series::text || 'S' || cells_parallel::text "
        "|| 'P-' || form_factor || '-' || cell_code || '-' "
        "|| lpad(revision::text, 2, '0'))",
    )
    op.create_foreign_key(
        "fk_battery_configs_cell",
        "battery_configs",
        "battery_cells",
        ["cell_code"],
        ["code"],
        ondelete="RESTRICT",
    )

    op.create_foreign_key(
        "fk_battery_specs_battery",
        "battery_specs",
        "battery_configs",
        ["battery_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.create_unique_constraint(
        "uq_battery_specs_battery_material", "battery_specs", ["battery_id", "material_id"]
    )
    op.create_index(SPECS_BATTERY_INDEX, "battery_specs", ["battery_id"])

    op.create_foreign_key(
        "fk_materials_kind",
        "materials",
        "material_kinds",
        ["kind"],
        ["code"],
        ondelete="RESTRICT",
        onupdate="CASCADE",
    )
    placed = _constraint_count(bind, CONSTRAINED)
    placed += int(
        bind.execute(
            sa.text(
                "SELECT count(*) FROM pg_class WHERE relname = :name AND relkind = 'i'"
            ).bindparams(name=SPECS_BATTERY_INDEX)
        ).scalar()
        or 0
    )
    print(f"[МІГРАЦІЯ] Обмежень на картки, специфікацію і склад накладено: {placed}")


def downgrade() -> None:
    """Undo exactly what the upgrade added, and nothing more.

    The repair is not reversed, for the reason every repair migration here
    gives: putting the damage back is not a rollback. In this case there is no
    damage to put back either — `battery_configs.name` was never written, so
    the only thing a downgrade loses is the parts, and they go with the columns
    that held them. A cell captured out of a legacy name goes with its table
    and is recomputable from the names, which are untouched.

    The order is the constraints first, then the columns, then the tables, and
    each of those three is the reverse of the way up: a foreign key cannot
    outlive the column it sits on, and `battery_cells` cannot be dropped while
    `battery_configs.cell_code` still points at it.
    """
    bind = op.get_bind()

    # --- The constraints on the three pre-existing tables -------------------
    op.drop_constraint("fk_materials_kind", "materials", type_="foreignkey")
    op.drop_index(SPECS_BATTERY_INDEX, table_name="battery_specs")
    op.drop_constraint("uq_battery_specs_battery_material", "battery_specs", type_="unique")
    op.drop_constraint("fk_battery_specs_battery", "battery_specs", type_="foreignkey")

    op.drop_constraint("fk_battery_configs_cell", "battery_configs", type_="foreignkey")
    for check in (
        "ck_battery_configs_article_parts",
        "ck_battery_configs_text_no_newlines",
        "ck_battery_configs_norm_weld",
        "ck_battery_configs_revision",
        "ck_battery_configs_form_factor",
        "ck_battery_configs_cells_parallel",
        "ck_battery_configs_cells_series",
        "ck_battery_configs_weight_box",
        "ck_battery_configs_weight_gross",
    ):
        op.drop_constraint(check, "battery_configs", type_="check")

    # The widened one is dropped BEFORE its two columns are, and put back in
    # its original single-weight form afterwards. A CHECK over three columns is
    # not dropped automatically by `DROP COLUMN` the way a single-column one
    # is, so leaving it would make the next statement fail.
    op.drop_constraint("ck_battery_configs_weight_unit", "battery_configs", type_="check")

    # --- The columns --------------------------------------------------------
    for column, _sql_type in BATTERY_CONFIG_COLUMNS:
        op.execute(f"ALTER TABLE battery_configs DROP COLUMN IF EXISTS {column}")
    op.execute("ALTER TABLE battery_specs DROP COLUMN IF EXISTS battery_id")
    op.execute("ALTER TABLE materials DROP COLUMN IF EXISTS kind")

    op.create_check_constraint(
        "ck_battery_configs_weight_unit",
        "battery_configs",
        "weight IS NULL OR weight_unit IS NOT NULL",
    )
    left = _column_count(bind, "battery_configs", [c for c, _ in BATTERY_CONFIG_COLUMNS])
    print(f"[МІГРАЦІЯ] Колонок конструктора знято з карток батарей, залишилось: {left}")

    # --- The tables, children first -----------------------------------------
    op.drop_index("ix_battery_renames_old_name", table_name="battery_renames")
    op.drop_index("ix_battery_renames_id", table_name="battery_renames")
    op.drop_table("battery_renames")

    op.drop_index("ix_battery_role_bonuses_id", table_name="battery_role_bonuses")
    op.drop_table("battery_role_bonuses")

    op.drop_index("ix_material_kinds_id", table_name="material_kinds")
    op.drop_table("material_kinds")

    # `battery_cells` before `cell_manufacturers`: the first points at the
    # second, and by now nothing points at either.
    op.drop_index("ix_battery_cells_id", table_name="battery_cells")
    op.drop_table("battery_cells")

    op.drop_index("ix_cell_manufacturers_id", table_name="cell_manufacturers")
    op.drop_table("cell_manufacturers")
    print("[МІГРАЦІЯ] Таблиць конструктора вилучено: 5")
