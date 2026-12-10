"""The post is written «Паяльщик», the classifier's form («Л-4», P-192)

Revision ID: c9f4e2a7b318
Revises: e4b8c2f6a917
Create Date: 2026-12-10

The owner, 10.12.2026: the post of the person who solders is written the way
Ukraine's national classifier of professions writes it --
«ДК 003:2010 Класифікатор професій», code 7212, «Паяльщик». The tool keeps its
own word: «паяльник» is the soldering iron.

The posts are keyed by English codes since f3b8d2c6a917, so the word is a
label, and a post's or a bundle's label lives in exactly two columns:

  * `specializations.label_uk` -- the post, as every screen names it;
  * `roles.label_uk` -- the bundle; for a post's own bundle (`post_{id}`,
    `is_post_base`) the post's name again, spoken by the dossier, the
    password login, the Telegram notice about a changed post and the
    registration refusal (e1a9d7c3b204).

The groups' names («Паяльщики») are code (`core/post_groups.py`), not rows.
`post_deletion_requests.spec_label` and `worker_requests.worker_post` are the
copies a request made the day it was written, the action journal and the
exports are history, and `workers.specialization` and the five stamp sites
hold codes: none of them is touched.

Two arms, each counted as a «[МІГРАЦІЯ]» line:

1.  **The seeded rows, by code.** `solderer`, `connector_solderer` and
    `senior_solderer` still carrying the label they were seeded with get the
    new one, and so do their post bundles (joined on `'post_' || id`, as
    e1a9d7c3b204 joined them).
2.  **A hand-typed label that names the person** -- in those two columns and
    nowhere else -- has the word rewritten in every case and form with the
    letter case kept: «Паяльник» -> «Паяльщик», «паяльника» -> «паяльщика»,
    «ПАЯЛЬНИКІВ» -> «ПАЯЛЬЩИКІВ», «Паяльниця» -> «Паяльщиця». Only the sixth
    letter changes, so a label keeps its length and `roles.label_uk`
    (VARCHAR(60)) cannot overflow. Neither column holds an instruction's or a
    material's name, so the tool cannot be met here.

**What the rename could meet.** Neither label column carries a constraint or
an index: `uq_specializations_code` and `uq_roles_code` are on the codes,
which do not change, and the schema's one unique label index,
`uq_pay_rates_label`, is on the rates, which are not posts. But
`create_specialization` refuses a duplicate post by reading ONE row with its
label (`scalar_one_or_none`), so two posts reading the same word would turn
that refusal into a 500 for that word. A post whose new label would equal
another post's, case ignored, therefore keeps its label, and so does its own
bundle; the deploy log names it for HR to settle on the post card.

**The downgrade** puts the seeded labels back by code, with their post
bundles, wherever they still read the new word. A hand-typed label stays
rewritten: nothing records how it was typed, and «Стажер паяльщик» was typed
with «паяльщик» long before this file -- turning the word back everywhere
would rewrite labels the upgrade never touched.

Every value is spelled out rather than imported from `core.*`
(`f1b3c5e7a802:61-63`); no SQL here is built from anything but constants.
"""

import re
from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "c9f4e2a7b318"
down_revision: str | Sequence[str] | None = "e4b8c2f6a917"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Frozen 10.12.2026: code, the label it was seeded with (f3b8d2c6a917's
# snapshot), the label the classifier gives it.
SEEDED = (
    ("solderer", "Паяльник", "Паяльщик"),
    ("connector_solderer", "Паяльник конекторів", "Паяльщик конекторів"),
    ("senior_solderer", "Старший паяльник", "Старший паяльщик"),
)

# The person in any case and form: «паяльник», «паяльника», «паяльникові»,
# «паяльників», ..., and the feminine «паяльниця». «паяльщик» does not match,
# so a second run and a label typed the new way are left alone.
PERSON = re.compile("паяльни[кц]", re.IGNORECASE)
NEW_WORD = re.compile("паяльщи[кц]", re.IGNORECASE)

SPECS = "SELECT id, code, label_uk FROM specializations ORDER BY id"
BUNDLES = (
    "SELECT r.code, r.label_uk, s.id AS spec_id, s.code AS spec_code "
    "FROM roles r LEFT JOIN specializations s "
    "ON r.is_post_base AND r.code = 'post_' || s.id "
    "ORDER BY r.code"
)
SET_SPEC = "UPDATE specializations SET label_uk = :label WHERE id = :id"
SET_BUNDLE = "UPDATE roles SET label_uk = :label WHERE code = :code"
# Matched in Python, not with `~*`: case folding of Cyrillic in SQL depends on
# the database's locale, and Python's does not.
FREE_TEXT_POSTS = (
    "SELECT w.specialization, count(*) AS people FROM workers w "
    "WHERE w.specialization IS NOT NULL "
    "AND NOT EXISTS (SELECT 1 FROM specializations s WHERE s.code = w.specialization) "
    "GROUP BY w.specialization"
)

RESTORE_SPEC = (
    "UPDATE specializations SET label_uk = :old WHERE code = :code AND label_uk = :new"
)
RESTORE_BUNDLE = (
    "UPDATE roles r SET label_uk = :old FROM specializations s "
    "WHERE r.is_post_base AND r.code = 'post_' || s.id "
    "AND s.code = :code AND r.label_uk = :new"
)
ALL_LABELS = "SELECT label_uk FROM specializations UNION ALL SELECT label_uk FROM roles"

SEEDED_OLD = {code: old for code, old, _new in SEEDED}
SEEDED_NEW = {code: new for code, _old, new in SEEDED}


def _swap(match: re.Match[str]) -> str:
    word = match.group(0)
    return word[:5] + ("Щ" if word[5].isupper() else "щ") + word[6:]


def rewrite(label: str) -> str:
    """The label with every «паяльник» / «паяльниця» spelled the classifier's way."""
    return PERSON.sub(_swap, label)


def _planned(code: str | None, label: str) -> tuple[str, str] | None:
    """(new label, arm) for one row, or None when the row has nothing to rename."""
    if code is not None and SEEDED_OLD.get(code) == label:
        return SEEDED_NEW[code], "seeded"
    if PERSON.search(label):
        return rewrite(label), "typed"
    return None


def upgrade() -> None:
    bind = op.get_bind()

    # --- the posts ---------------------------------------------------------
    specs = bind.execute(sa.text(SPECS)).all()
    plan = {
        row.id: planned
        for row in specs
        if (planned := _planned(row.code, row.label_uk)) is not None
    }
    final = {row.id: plan[row.id][0] if row.id in plan else row.label_uk for row in specs}
    # A rename that would read like another post is left undone, and so is
    # every rename it collides with: which of two posts the plant means by one
    # word is HR's to say, not a migration's at 06:30.
    clashed = {
        spec_id
        for spec_id, (new, _arm) in plan.items()
        if any(other != spec_id and label.lower() == new.lower() for other, label in final.items())
    }
    counts = {"seeded": 0, "typed": 0}
    old_label = {row.id: row.label_uk for row in specs}
    for spec_id, (new, arm) in plan.items():
        if spec_id in clashed:
            print(
                f"[МІГРАЦІЯ] Посаду «{old_label[spec_id]}» не перейменовано: назву «{new}» "
                "уже має інша посада — вирішіть у картці посади"
            )
            continue
        counts[arm] += bind.execute(
            sa.text(SET_SPEC).bindparams(label=new, id=spec_id)
        ).rowcount
    print(f"[МІГРАЦІЯ] Посіяних посад перейменовано за кодом: {counts['seeded']}")
    print(f"[МІГРАЦІЯ] Посад із назвою, введеною вручну, «паяльник» → «паяльщик»: {counts['typed']}")

    # --- the bundles -------------------------------------------------------
    bundle_counts = {"seeded": 0, "typed": 0}
    kept_in_step = 0
    for row in bind.execute(sa.text(BUNDLES)).all():
        planned = _planned(row.spec_code, row.label_uk)
        if planned is None:
            continue
        if row.spec_id in clashed:
            # A post's own bundle says what its post says, so it waits with it.
            kept_in_step += 1
            continue
        new, arm = planned
        bundle_counts[arm] += bind.execute(
            sa.text(SET_BUNDLE).bindparams(label=new, code=row.code)
        ).rowcount
    print(
        f"[МІГРАЦІЯ] Наборів прав перейменовано: за кодом посади {bundle_counts['seeded']}, "
        f"введених вручну {bundle_counts['typed']}; лишено разом із посадою {kept_in_step}"
    )

    # Read-only: a person whose post is free text naming the old word. That
    # column holds codes, so it is not a label this file rewrites; the count
    # tells the rehearsal on the plant's data whether anybody is in that state.
    free_text = sum(
        row.people
        for row in bind.execute(sa.text(FREE_TEXT_POSTS)).all()
        if PERSON.search(row.specialization)
    )
    print(f"[МІГРАЦІЯ] Людей із посадою вільним текстом зі словом «паяльник» (не чіпаємо): {free_text}")


def downgrade() -> None:
    bind = op.get_bind()
    specs_moved = bundles_moved = 0
    for code, old, new in SEEDED:
        specs_moved += bind.execute(
            sa.text(RESTORE_SPEC).bindparams(old=old, new=new, code=code)
        ).rowcount
        bundles_moved += bind.execute(
            sa.text(RESTORE_BUNDLE).bindparams(old=old, new=new, code=code)
        ).rowcount
    print(
        f"[МІГРАЦІЯ] Посіяним посадам повернено «паяльник»: {specs_moved}; "
        f"їхнім наборам прав: {bundles_moved}"
    )
    left = sum(
        1 for (label,) in bind.execute(sa.text(ALL_LABELS)).all() if NEW_WORD.search(label or "")
    )
    print(f"[МІГРАЦІЯ] Назв зі словом «паяльщик», що лишаються як введені: {left}")
