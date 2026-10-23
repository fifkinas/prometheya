"""One key for a bill of material: `battery_specs` by `battery_id`, the name column goes

Revision ID: d6a2f8c4b519
Revises: c8f2a6d4e193
Create Date: 2026-10-23

Batch «Ж», item «Ж-4e» (designed 23.10.2026, decision 11). Since «Ж-1» a line
of a bill of material has carried two keys: `battery_name`, the free-text
string the foreman book and the warehouse's `/specs` read it by, and
`battery_id`, the card the components editor, «У-6» and «У-7» read it by. Two
keys meant two natural uniques (`uq_battery_specs_name_material` beside
`uq_battery_specs_battery_material`) and a service that had to keep the
columns equal on every write — and a rename that had to repoint the string,
or the book stopped finding the card's materials. This file keeps the id and
drops the name:

  * **Repair** -- every line with no `battery_id` is linked to its card by
    the name it carries: the exact name first, then the name with the case
    and the outer spaces ignored, and that second pass only when exactly one
    card answers; then a name the card was renamed away from, through the
    newest `battery_renames` row whose card still exists — the rule the app's
    `card_ids_for_names` reads a replayed report by. A name nothing answers
    to, or one that two cards answer to once the case is ignored and no
    rename places, is not guessed: the migration **refuses**
    before it writes anything, prints every such line, and raises with the
    count and the first ten names — the owner corrects the names on the
    plant and the deploy is run again. Lines that would land on the same
    (card, material) pair are folded onto the newest one (the largest id,
    the rule `d3f1a70c9e42` used), and every line taken out is printed with
    its values first — nothing leaves without a trace in the deploy log.
  * **Constrain** -- `battery_id` becomes NOT NULL; the id unique
    `uq_battery_specs_battery_material`, the foreign key
    `fk_battery_specs_battery` (CASCADE) and `ix_battery_specs_battery_id`
    are already in place from `e8b3d5f2a7c4` and stay; the name unique, its
    index and the column itself go.

**The downgrade** puts the column back exactly as the revision below had it
— added, refilled from the card each line belongs to, NOT NULL, indexed and
unique with the material — and lets `battery_id` be NULL again. It cannot
collide: the card names are unique and so is (card, material). The id
unique is not touched, because it belongs to `e8b3d5f2a7c4`.

Every SQL string interpolates constants only (M2-20l).
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "d6a2f8c4b519"
down_revision: str | None = "c8f2a6d4e193"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SPECS = "battery_specs"
CARDS = "battery_configs"
MATERIALS = "materials"
RENAMES = "battery_renames"
NAME_COLUMN = "battery_name"
NAME_UNIQUE = "uq_battery_specs_name_material"
NAME_INDEX = "ix_battery_specs_battery_name"

# How many unmatched names the refusal spells out; the rest are counted.
SHOWN = 10

# The card a line names: its exact name, or its name with the case and the
# outer spaces ignored when exactly one card answers that way. `HAVING` with no
# `GROUP BY` makes the second one a single group that yields no row — so NULL —
# unless there is exactly one candidate: two cards that differ only by case are
# a question for a person, not a coin this migration tosses.
EXACT = f"(SELECT c.id FROM {CARDS} c WHERE c.name = s.battery_name)"
LOOSE = (
    f"(SELECT min(c.id) FROM {CARDS} c "
    "WHERE lower(btrim(c.name)) = lower(btrim(s.battery_name)) HAVING count(*) = 1)"
)
# A line typed under a name its card has since been renamed away from: the
# newest `battery_renames` row carrying that old name whose card still exists —
# the exact old name, then the old name with the case and the outer spaces
# ignored. It is the rule `card_ids_for_names` reads a replayed report by, so a
# name the app resolves never refuses the deploy; a rename whose card was
# deleted (`battery_id` SET NULL) leads nowhere and the line still refuses.
RENAMED = (
    "COALESCE("
    f"(SELECT r.battery_id FROM {RENAMES} r JOIN {CARDS} c ON c.id = r.battery_id "
    "WHERE r.old_name = s.battery_name ORDER BY r.renamed_at DESC, r.id DESC LIMIT 1), "
    f"(SELECT r.battery_id FROM {RENAMES} r JOIN {CARDS} c ON c.id = r.battery_id "
    "WHERE lower(btrim(r.old_name)) = lower(btrim(s.battery_name)) "
    "ORDER BY r.renamed_at DESC, r.id DESC LIMIT 1))"
)
RESOLVED = f"COALESCE(s.battery_id, {EXACT}, {LOOSE}, {RENAMED})"

UNMATCHED = (
    f"SELECT s.id, s.battery_name FROM {SPECS} s WHERE {RESOLVED} IS NULL "
    "ORDER BY s.battery_name, s.id"
)
# The cards an unmatched name answers to once the case is ignored — two or
# more, or the line would not be unmatched.
CANDIDATES = (
    f"SELECT c.name FROM {CARDS} c WHERE lower(btrim(c.name)) = lower(btrim(:name)) ORDER BY c.name"
)
# Lines that resolve onto a (card, material) pair another line also resolves
# onto: every one but the newest. Lines with no material are left alone — the
# unique does not reach them (NULLs are distinct) and nothing here can say
# which material they meant.
DUPLICATES = f"""
    WITH resolved AS (
        SELECT s.id, s.material_id, s.battery_name, s.quantity_per_unit,
               {RESOLVED} AS card_id
        FROM {SPECS} s
        WHERE s.material_id IS NOT NULL
    ), ranked AS (
        SELECT r.*, max(r.id) OVER (PARTITION BY r.card_id, r.material_id) AS kept_id
        FROM resolved r
    )
    SELECT ranked.id, ranked.battery_name, ranked.card_id, c.name, ranked.material_id,
           m.name, ranked.quantity_per_unit, ranked.kept_id
    FROM ranked
    JOIN {CARDS} c ON c.id = ranked.card_id
    LEFT JOIN {MATERIALS} m ON m.id = ranked.material_id
    WHERE ranked.id <> ranked.kept_id
    ORDER BY ranked.id
"""
LOOSE_LINES = (
    f"SELECT s.id, s.battery_name, c.name FROM {SPECS} s JOIN {CARDS} c ON c.id = {LOOSE} "
    f"WHERE s.battery_id IS NULL AND {EXACT} IS NULL ORDER BY s.id"
)
# Read after the exact and the loose links are written, so every line still
# without a card is one only a former name can place.
RENAMED_LINES = (
    f"SELECT s.id, s.battery_name, c.name FROM {SPECS} s JOIN {CARDS} c ON c.id = {RENAMED} "
    "WHERE s.battery_id IS NULL ORDER BY s.id"
)


def _lines(count: int) -> str:
    """«1 специфікація», «3 специфікації», «12 специфікацій» — the owner reads this."""
    if count % 10 == 1 and count % 100 != 11:
        return f"{count} специфікація"
    if 2 <= count % 10 <= 4 and not 12 <= count % 100 <= 14:
        return f"{count} специфікації"
    return f"{count} специфікацій"


def upgrade() -> None:
    bind = op.get_bind()

    # ---- refuse, before anything is written --------------------------------
    unmatched = bind.execute(sa.text(UNMATCHED)).fetchall()
    if unmatched:
        names: list[str] = []
        for spec_id, name in unmatched:
            shown = name if name is not None else "(без назви)"
            candidates = (
                bind.execute(sa.text(CANDIDATES).bindparams(name=name)).scalars().all()
                if name is not None
                else []
            )
            if len(candidates) > 1:
                cards = ", ".join(f"«{card}»" for card in candidates)
                print(
                    f"[МІГРАЦІЯ]   специфікація #{spec_id} «{shown}» підходить до кількох "
                    f"карток: {cards} — оберіть одну"
                )
            else:
                print(
                    f"[МІГРАЦІЯ]   специфікація #{spec_id} «{shown}» — картки з такою назвою немає"
                )
            if shown not in names:
                names.append(shown)
        listed = ", ".join(f"«{name}»" for name in names[:SHOWN])
        more = f" і ще {len(names) - SHOWN}" if len(names) > SHOWN else ""
        raise RuntimeError(
            f"[МІГРАЦІЯ] {_lines(len(unmatched))} без відповідної батареї: {listed}{more}. "
            "Виправте назву батареї в кожній із цих специфікацій так, щоб вона збігалася з "
            "карткою (або створіть картку з такою назвою), і повторіть оновлення. "
            "Нічого не змінено."
        )

    # ---- repair: fold the duplicates, then link by name --------------------
    # Folded first: `uq_battery_specs_battery_material` is already in force, so
    # a link that lands a second line on a pair would abort the UPDATE below.
    duplicates = bind.execute(sa.text(DUPLICATES)).fetchall()
    for spec_id, name, card_id, card_name, material_id, material, quantity, kept in duplicates:
        print(
            f"[МІГРАЦІЯ]   дубль прибрано: специфікація #{spec_id} «{name}» → картка #{card_id} "
            f"«{card_name}», матеріал #{material_id} «{material}», норма {quantity}; "
            f"лишився рядок #{kept}"
        )
    if duplicates:
        bind.execute(
            sa.text(f"DELETE FROM {SPECS} WHERE id = ANY(:ids)").bindparams(
                ids=[row[0] for row in duplicates]
            )
        )

    exact = bind.execute(
        sa.text(
            f"UPDATE {SPECS} s SET battery_id = c.id FROM {CARDS} c "
            "WHERE s.battery_id IS NULL AND c.name = s.battery_name"
        )
    ).rowcount
    loose_lines = bind.execute(sa.text(LOOSE_LINES)).fetchall()
    for spec_id, name, card_name in loose_lines:
        print(
            f"[МІГРАЦІЯ]   специфікацію #{spec_id} «{name}» прив'язано до картки «{card_name}» "
            "(без урахування регістру й пробілів)"
        )
    # `IS NOT NULL` in both: an UPDATE that wrote NULL over NULL would still
    # count the row, and the summary would claim links nobody made.
    loose = bind.execute(
        sa.text(
            f"UPDATE {SPECS} s SET battery_id = {LOOSE} "
            f"WHERE s.battery_id IS NULL AND {LOOSE} IS NOT NULL"
        )
    ).rowcount
    renamed_lines = bind.execute(sa.text(RENAMED_LINES)).fetchall()
    for spec_id, name, card_name in renamed_lines:
        print(
            f"[МІГРАЦІЯ]   специфікацію #{spec_id} «{name}» прив'язано до картки «{card_name}» "
            "(за колишньою назвою картки)"
        )
    renamed = bind.execute(
        sa.text(
            f"UPDATE {SPECS} s SET battery_id = {RENAMED} "
            f"WHERE s.battery_id IS NULL AND {RENAMED} IS NOT NULL"
        )
    ).rowcount

    # The refusal above is what makes this zero; the count is read rather than
    # assumed, because SET NOT NULL over a NULL would fail with PostgreSQL's
    # sentence instead of this one.
    left = bind.execute(sa.text(f"SELECT count(*) FROM {SPECS} WHERE battery_id IS NULL")).scalar()
    if left:
        raise RuntimeError(
            f"[МІГРАЦІЯ] {_lines(left)} без картки після прив'язки. Нічого не змінено."
        )

    # ---- constrain ---------------------------------------------------------
    op.alter_column(SPECS, "battery_id", existing_type=sa.Integer(), nullable=False)
    # IF EXISTS: both came from `create_all` on the plant before migrations
    # adopted the database, and dropping the column takes them anyway — the
    # explicit drops are there so the log of the DDL reads as what it does.
    op.execute(f"ALTER TABLE {SPECS} DROP CONSTRAINT IF EXISTS {NAME_UNIQUE}")
    op.execute(f"DROP INDEX IF EXISTS {NAME_INDEX}")
    op.drop_column(SPECS, NAME_COLUMN)

    total = bind.execute(sa.text(f"SELECT count(*) FROM {SPECS}")).scalar()
    print(
        f"[МІГРАЦІЯ] Специфікації за карткою: прив'язано за назвою {exact}, без урахування "
        f"регістру й пробілів {loose}, за колишньою назвою {renamed}, дублів прибрано "
        f"{len(duplicates)}; рядків {total}. "
        "Колонку назви прибрано — перейменування картки більше не відв'язує її матеріали."
    )


def downgrade() -> None:
    bind = op.get_bind()

    op.add_column(SPECS, sa.Column(NAME_COLUMN, sa.String(), nullable=True))
    filled = bind.execute(
        sa.text(
            f"UPDATE {SPECS} s SET battery_name = c.name FROM {CARDS} c WHERE c.id = s.battery_id"
        )
    ).rowcount
    # Every line has a card (NOT NULL + the foreign key), so every line has its
    # name back; NOT NULL is what the revision below declared.
    op.alter_column(SPECS, NAME_COLUMN, existing_type=sa.String(), nullable=False)
    op.create_index(NAME_INDEX, SPECS, [NAME_COLUMN])
    op.create_unique_constraint(NAME_UNIQUE, SPECS, [NAME_COLUMN, "material_id"])
    op.alter_column(SPECS, "battery_id", existing_type=sa.Integer(), nullable=True)
    print(
        f"[МІГРАЦІЯ] Специфікації: назву батареї повернуто з картки у {filled} рядках; "
        "ключів знову два — за назвою і за карткою."
    )
