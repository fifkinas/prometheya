"""«Ж-1e»: the article is any text; the scheme only suggests

Revision ID: f3c8a1d6e924
Revises: c9e4a7d2f158
Create Date: 2026-10-28

The owner, 28.10.2026: a Starlink order needs a card named exactly
«PRO-6S3P-21700-EVE50E-01 (стрлк)», and the system is to let it be added, full
stop. `ck_battery_configs_article_parts` (`e8b3d5f2a7c4`) refused it: five
parts present demanded that they spell the name byte for byte. The
parts are the card's own fields now and may disagree with the name.

  * **`ck_battery_configs_article_parts` goes.** Its all-or-none half stays as
    **`ck_battery_configs_parts_together`**: five NULLs or five values, never
    a half-filled set.
  * **`ck_battery_configs_name_shape`** is the schema's half of
    `core.battery_article.normalise_name` and `NAME_MAX`: 1..48 characters, no
    whitespace at either end, no run of it inside, no tab or line break.

**Repair: none is written, by rule.** `battery_configs.name` is the join key of
every work log, print row and report, and no migration in this directory
rewrites it (`e8b3d5f2a7c4`'s docstring, and the harness asks that the names
move by no byte). A name that breaks the new shape — padded, doubled spaces,
over 48 characters — can only be put right by a person through «Перейменувати»,
which leaves a `battery_renames` row behind for the old name. So the upgrade
counts such cards first, names each with its reason, and refuses with nothing
changed when there is one — the `d6a2f8c4b519` pattern for a row nothing but a
person can decide. The card form refused spaces from «Ж-1» (07.09.2026) to
this day and every card before that was the house spelling, so on the plant the
count is expected to be 0. A half-filled part set cannot exist under the
dropped CHECK; it is counted anyway, so the log says so rather than assumes it.

Uniqueness without regard to case is NOT put into the schema: the plant may
hold a lower-case twin of a card (the harness keeps one on purpose, card
9753), and a case-blind unique index could only be built over it by rewriting
a name. `director_batteries._name_clash` refuses a new such twin and names the
card it collides with.

**The downgrade** brings the old CHECK back, which demands that parts spell
the name. A card named off the scheme while keeping parts — the very card this
batch exists for — cannot satisfy that, so its five parts are set to NULL
first, each card printed and counted. The name stays as typed: below this
revision such a card is a hand-named card, which is a legal state there. The
parts are lost on the way down and come back only by being given again; the
names, which everything joins on, are untouched in both directions.

Every value is spelled out rather than imported from `core.*`
(`f1b3c5e7a802:61-63`); no SQL here is built from anything but constants.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "f3c8a1d6e924"
down_revision: str | None = "c9e4a7d2f158"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "battery_configs"
NAME_MAX = 48
SHOWN = 10

ARTICLE_PARTS = "ck_battery_configs_article_parts"
PARTS_TOGETHER = "ck_battery_configs_parts_together"
NAME_SHAPE = "ck_battery_configs_name_shape"

NONE_OF_THEM = (
    "(cells_series IS NULL AND cells_parallel IS NULL AND form_factor IS NULL "
    "AND cell_code IS NULL AND revision IS NULL)"
)
ALL_OF_THEM = (
    "(cells_series IS NOT NULL AND cells_parallel IS NOT NULL "
    "AND form_factor IS NOT NULL AND cell_code IS NOT NULL AND revision IS NOT NULL)"
)
COMPOSED = (
    "'PRO-' || cells_series::text || 'S' || cells_parallel::text "
    "|| 'P-' || form_factor || '-' || cell_code || '-' "
    "|| lpad(revision::text, 2, '0')"
)

PARTS_TOGETHER_CHECK = f"{NONE_OF_THEM} OR {ALL_OF_THEM}"
# Byte for byte what `e8b3d5f2a7c4` created, so a downgrade restores the same
# constraint and not a look-alike.
ARTICLE_PARTS_CHECK = f"{NONE_OF_THEM} OR ({ALL_OF_THEM[1:-1]} AND name = {COMPOSED})"

# The same predicate as `ck_battery_configs_name_shape` in `database/models.py`.
LEADING = "name ~ '^\\s'"
TRAILING = "name ~ '\\s$'"
RUN = "name ~ '\\s\\s'"
CONTROL = "name ~ '[\\t\\n\\r\\v\\f]'"
NAME_SHAPE_CHECK = (
    f"char_length(name) BETWEEN 1 AND {NAME_MAX} AND name !~ '^\\s' AND name !~ '\\s$' "
    "AND name !~ '\\s\\s' AND name !~ '[\\t\\n\\r\\v\\f]'"
)

# Every card the new shape refuses, each with the first reason that applies.
OFF_SHAPE = (
    "SELECT id, name, CASE "
    "WHEN char_length(name) = 0 THEN 'порожня назва' "
    f"WHEN char_length(name) > {NAME_MAX} THEN char_length(name)::text || ' символів, "
    f"а можна {NAME_MAX}' "
    f"WHEN {CONTROL} THEN 'табуляція або перенос рядка' "
    f"WHEN {LEADING} OR {TRAILING} THEN 'пробіл на початку або в кінці' "
    f"WHEN {RUN} THEN 'два пробіли поспіль' "
    "END AS reason "
    f"FROM {TABLE} WHERE NOT ({NAME_SHAPE_CHECK}) ORDER BY id"
)
HALF_SETS = f"SELECT count(*) FROM {TABLE} WHERE NOT ({PARTS_TOGETHER_CHECK})"
CENSUS = (
    f"SELECT count(*) FILTER (WHERE {ALL_OF_THEM}), count(*) FILTER (WHERE {NONE_OF_THEM}) "
    f"FROM {TABLE}"
)

# The cards whose parts no longer spell their name: the reason this batch
# exists, and exactly what the restored CHECK refuses.
PARTS_OFF_THE_NAME = (
    f"SELECT id, name, {COMPOSED} AS composed FROM {TABLE} "
    f"WHERE {ALL_OF_THEM} AND name <> {COMPOSED} ORDER BY id"
)
CLEAR_PARTS = (
    f"UPDATE {TABLE} SET cells_series = NULL, cells_parallel = NULL, form_factor = NULL, "
    f"cell_code = NULL, revision = NULL WHERE {ALL_OF_THEM} AND name <> {COMPOSED}"
)


def _cards(count: int) -> str:
    """«1 картка», «3 картки», «5 карток» — the Ukrainian plural of a count."""
    if count % 10 == 1 and count % 100 != 11:
        return f"{count} картка"
    if count % 10 in (2, 3, 4) and count % 100 not in (12, 13, 14):
        return f"{count} картки"
    return f"{count} карток"


def upgrade() -> None:
    bind = op.get_bind()

    # ---- refuse, before anything is written --------------------------------
    off_shape = bind.execute(sa.text(OFF_SHAPE)).fetchall()
    for card_id, name, reason in off_shape:
        print(f"[МІГРАЦІЯ]   картка #{card_id} «{name}» — {reason}")
    if off_shape:
        listed = ", ".join(f"«{name}»" for _, name, _ in off_shape[:SHOWN])
        more = f" і ще {len(off_shape) - SHOWN}" if len(off_shape) > SHOWN else ""
        raise RuntimeError(
            f"[МІГРАЦІЯ] {_cards(len(off_shape))} з артикулом не за правилом: {listed}{more}. "
            f"Артикул — від 1 до {NAME_MAX} символів в один рядок, без пробілів на початку, "
            "в кінці й двох поспіль. Перейменуйте ці картки в панелі («Батареї» → "
            "«Перейменувати») і запустіть оновлення знову. Нічого не змінено."
        )
    half_sets = bind.execute(sa.text(HALF_SETS)).scalar_one()
    if half_sets:
        raise RuntimeError(
            f"[МІГРАЦІЯ] {_cards(half_sets)} з неповним набором частин артикула — такого "
            f"не дозволяв {ARTICLE_PARTS}, отже базу змінено вручну. Нічого не змінено."
        )

    # ---- constrain ---------------------------------------------------------
    op.drop_constraint(ARTICLE_PARTS, TABLE, type_="check")
    op.create_check_constraint(PARTS_TOGETHER, TABLE, PARTS_TOGETHER_CHECK)
    op.create_check_constraint(NAME_SHAPE, TABLE, NAME_SHAPE_CHECK)

    with_parts, without_parts = bind.execute(sa.text(CENSUS)).one()
    print(
        "[МІГРАЦІЯ] Артикул — вільний текст: правило «назва = частини» знято; "
        f"назв не за правилом 0, виправлено 0; {_cards(with_parts)} з частинами, "
        f"{_cards(without_parts)} без частин."
    )


def downgrade() -> None:
    bind = op.get_bind()

    off_the_name = bind.execute(sa.text(PARTS_OFF_THE_NAME)).fetchall()
    for card_id, name, composed in off_the_name:
        print(
            f"[МІГРАЦІЯ]   картка #{card_id} «{name}»: частини складають «{composed}» — "
            "частини очищено, назва без змін"
        )
    bind.execute(sa.text(CLEAR_PARTS))

    op.drop_constraint(NAME_SHAPE, TABLE, type_="check")
    op.drop_constraint(PARTS_TOGETHER, TABLE, type_="check")
    op.create_check_constraint(ARTICLE_PARTS, TABLE, ARTICLE_PARTS_CHECK)
    print(
        "[МІГРАЦІЯ] Артикул знову мусить збігатися з частинами: "
        f"частини очищено — {_cards(len(off_the_name))}, назви не змінено."
    )
