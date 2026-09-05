"""The battery article: spelled from its parts, and read back into them.

An article names one battery card and nothing else. «PRO-6S3P-21700-EVE50E-01»
is the prefix, six groups in series, three cells in parallel, the form factor of
the cell, the cell's code out of the `battery_cells` directory, and the
revision. A director types S, P and a cell; this module spells the name; the
name is stored in `battery_configs.name` and is never recomputed afterwards.

**This is not the article building that was removed on 20.08.2026.** Until then
the small battery sticker assembled its own title at print time — a format
string `PRO-{тип}-21700-EVE50E-01` filled from a request field, beside a
two-branch `if/elif` over «6s3p» and «3s9p» that picked the weight. Every
battery the plant added after those two therefore printed «Вага: --- кг» under a
name built from a cell format that might not have been its own, and the
frontend's matching `BATTERY_TYPES` literal meant such a card could not even be
selected. Both are gone (`docs/printing.md`, «The small sticker stopped being
hardcoded»): the sticker reads `name`, `weight` and `weight_unit` off the card.

Three properties keep this module from growing back into that:

- **It belongs to the catalog editor, not to the printer.** Its callers are the
  battery routes and their service layer; the migration carries a frozen copy of
  this grammar rather than importing it, the way every data migration here does.
  Nothing in `services/printer_service.py` or `services/label_render.py` imports
  it and nothing there may start to — what reaches a roll is the stored column.
- **It spells a name once**, when a card is created or renamed. A label printed
  a month later is that stored string, so widening the grammar here cannot
  quietly rename what is already on a pallet.
- **The parts come out of a directory.** The form factor and the cell code are a
  row in `battery_cells` that a director can add, not a pair of formats written
  into the code — which is the exact thing that once made two batteries
  printable and every later one not.

What lives here: `compose()`, the strict `parse()` carrying the round-trip law,
the forgiving `resolve()` for a name typed off a shop-floor sheet, and
`title_fits()` — the one number below that came from measuring a label rather
than from the grammar. No session, no label formatting, no logging.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

# «PRO» is the only prefix there is (owner, 05.09.2026), and `compose()` is the
# only place a name is written, so the three letters live here once. The two
# patterns below keep them as a literal instead: their text is frozen byte for
# byte against the migration, the CHECK and the frontend mirror, and an
# f-string would make that comparison a reconstruction. A test asserts the
# constant and the patterns still say the same thing — a prefix that disagreed
# with `ck_battery_configs_article_parts` would refuse every card with a
# constraint violation instead of a sentence anybody can act on.
ARTICLE_PREFIX = "PRO"

# The longest title `plan_label` will accept for the 58×40 spec label, measured
# and not chosen: that roll is 464 dots wide, the 2 mm the head cannot burn
# takes 16 dots off each side, and the title is printed in internal font D — a
# 16-dot cell at multiplier 1. 432 / 16 = 27, and 28 raises
# `LabelOverflowError`. `test_the_spec_title_limit_is_what_plan_label_accepts`
# recomputes it from the printer card rather than trusting this line.
#
# A roll is a row in `printers`, and «Принтери та формати» is where a director
# changes one. If that happens this number stops being the true limit — and the
# place that says so is the print form, where `plan_label` refuses the label
# with its own Ukrainian sentence. Nothing prints silently short.
SPEC_TITLE_MAX = 27

# The small battery sticker and the box label are not searched at all: they are
# `A` commands at fixed coordinates on the 65 mm roll, both starting their rows
# at x=40 in the same 16-dot cell. 520 - 40 leaves exactly thirty characters
# before the name runs off the edge — visibly on the preview and silently on the
# paper, as `box_label_items` puts it.
#
# Nothing in the constructor refuses a name at thirty today, because
# SPEC_TITLE_MAX is the tighter of the two limits and is the one the card editor
# enforces. The number is written down here so that whoever adds the second
# check measures it once instead of deriving it again from a printer card.
SMALL_LABEL_MAX = 30

# The grammar, frozen in four places that have to agree byte for byte: here, the
# migration, `ck_battery_configs_article_parts`, and the frontend mirror.
# `tests/fixtures/battery_articles.json` is what stops the copies drifting — a
# shared fixture both implementations run, chosen over a test that compared the
# migration's regex text with this one, since a migration's regex is frozen by
# design and such a test pins a string nobody is allowed to change anyway.
#
# Group by group:
#   ([1-9][0-9]?)S    S — series groups, 1..99, never spelled with a leading zero
#   ([1-9][0-9]?)P    P — cells per group, the same shape
#   ([A-Z0-9]{3,8})   the form factor of the cell
#   ([A-Z0-9]{1,7})   the cell code, the shape `ck_battery_cells_code` holds
#   ((?!00)[0-9]{2})  the revision: exactly two digits, and never «00»
#
# The form factor was four-to-five digits until 05.09.2026. Three cards in the
# plant's catalog are prismatic and spell it otherwise — PRO-6S1P-330-29AH-01,
# PRO-6S1P-SHP320-35AH-01, PRO-6S1P-SY330-29AH-01 — and because the migration
# lifts a cell code out of a name only when the WHOLE name parses, the narrow
# shape would have kept cells 29AH and 35AH out of the directory and left those
# three cards without parts for good.
ARTICLE = re.compile(
    r"^PRO-([1-9][0-9]?)S([1-9][0-9]?)P-([A-Z0-9]{3,8})-([A-Z0-9]{1,7})-((?!00)[0-9]{2})$"
)

# The same grammar with the revision read at the width somebody typed it. Used
# only by `resolve()` below, which explains what the second width is for.
ARTICLE_ANY_REVISION = re.compile(
    r"^PRO-([1-9][0-9]?)S([1-9][0-9]?)P-([A-Z0-9]{3,8})-([A-Z0-9]{1,7})-([0-9]{2,3})$"
)


@dataclass(frozen=True)
class ArticleParts:
    """The five columns an article is made of, in the order it spells them.

    Frozen because these five are an identity, which is the owner's first
    decision of 05.09.2026: an article never changes inside a card. A different
    part is a new revision — a new card — and a typo is «Перейменувати», which
    journals the old name and repoints the specification. A mutable parts object
    would be a standing invitation to correct one of the five in place and leave
    `battery_configs.name` behind, which is the one state this design has no
    answer for: every report joins output by that name.

    `revision` is an integer and not «01». The column is an integer, its CHECK
    reads `BETWEEN 1 AND 99`, and the two-digit spelling belongs to `compose()`
    alone — which is what makes «-001» and «-01» the same revision rather than
    two strings that merely look alike.
    """

    cells_series: int
    cells_parallel: int
    form_factor: str
    cell_code: str
    revision: int


def compose(parts: ArticleParts) -> str:
    """The one spelling these parts have: «PRO-6S3P-21700-EVE50E-01».

    Two digits for the revision on every path, in every one of the four frozen
    copies (owner, 05.09.2026). `:02d` is a floor and not a truncation, so a
    revision of 100 spells itself in three digits and `parse()` then refuses
    what came back — which is where «a revision above 99 is a parse failure,
    not a truncation» is actually enforced, rather than in a guard that could be
    forgotten in one of the copies.

    Nothing here validates. A CHECK constraint refuses bad parts on the way into
    the database and `parse()` refuses a bad spelling on the way out; a third
    opinion in the middle would only give the three of them somewhere to differ.
    """
    return (
        f"{ARTICLE_PREFIX}-{parts.cells_series}S{parts.cells_parallel}P"
        f"-{parts.form_factor}-{parts.cell_code}-{parts.revision:02d}"
    )


def parse(name: str) -> ArticleParts | None:
    """The parts of a stored article, or None when the name is not one.

    Strict, and deliberately the only reader the card writes, the migration
    backfill and `_apply_article` are allowed to use. Exactly two revision
    digits, plus the round-trip law on top of the regex: a name links to parts
    only when `compose()` spells those parts back byte for byte.

    Today the regex alone already refuses every non-canonical spelling this file
    knows of — `PRO-06S3P-…` fails `[1-9]`, `…-001` fails the two-digit tail —
    so the round trip looks redundant when read next to it. It is the lock that
    keeps the rule true the next time the grammar widens, and the grammar
    widened once already: the form factor went from four digits to three-to-eight
    characters three weeks after it was written down as frozen. One law, no
    special cases, and a card can hold exactly one spelling of its own name.

    `fullmatch` rather than `match`: `$` also matches in front of a trailing
    newline, and a newline inside a name is a free hand over an EZPL printer —
    `label_render.ezpl_field` exists for that one character.
    """
    found = ARTICLE.fullmatch(name)
    if found is None:
        return None
    parts = ArticleParts(
        cells_series=int(found.group(1)),
        cells_parallel=int(found.group(2)),
        form_factor=found.group(3),
        cell_code=found.group(4),
        revision=int(found.group(5)),
    )
    return parts if compose(parts) == name else None


def resolve(name: str) -> ArticleParts | None:
    """The parts of an article somebody typed, with «-001» read as revision 1.

    The catalog delivery of 05.09.2026 writes the same three batteries both
    ways: three article codes and five folder names carry `-001`, while all
    twelve live cards and «Довідка акумулятори.xlsx» carry `-01` without
    exception, and the three-digit form also sits inside the instruction
    workbooks a shop-floor sheet is printed from. Reading one onto the card that
    already exists is what keeps one battery to one row, one norm and one output
    total, instead of offering to create a second card beside the first.

    Three callers and no more: `GET /director/batteries/parse`, the paste path
    in the article builder, and the importer. What is STORED is always
    `compose()` of the result, so only the canonical spelling ever reaches the
    column and `parse()` stays the strict reader of everything already there.

    The refusals need no branches of their own, which is the point of writing it
    this way: `-000` composes back to `-00`, which `(?!00)` in ARTICLE refuses,
    and `-100` composes back to three digits, which its two-digit tail refuses.
    Both fall out of the same law `parse()` obeys, so this function can differ
    from it in the width of the revision and in nothing else.
    """
    found = ARTICLE_ANY_REVISION.fullmatch(name)
    if found is None:
        return None
    parts = ArticleParts(
        cells_series=int(found.group(1)),
        cells_parallel=int(found.group(2)),
        form_factor=found.group(3),
        cell_code=found.group(4),
        revision=int(found.group(5)),
    )
    return parts if parse(compose(parts)) == parts else None


def title_fits(name: str) -> bool:
    """Whether this article can be the title of the 58×40 spec label.

    Characters and not dots, which is exact rather than approximate: the head
    prints the title in internal font D, a fixed-width bitmap face, so one
    character is one cell and counting them is measuring the roll — the same
    multiplication `plan_label` does.

    The guard is needed for a COMPOSED article too, not only for a typed one.
    Until the form factor widened, the parts CHECKs bounded a composed name at
    twenty-seven characters by arithmetic; they no longer do, and the worst case
    the grammar now allows is PRO-99S99P-ABCDEFGH-ABCDEFG-99, thirty characters.
    So the constructor calls this on every path that writes a name, and the
    builder shows the count beside the article before anybody presses save.

    It answers the catalog editor's question — will this article fit — and not
    the printer's. A manually typed name is free text, and `to_cp1251` turns
    «₴» into «грн», three cells where the string has one; `plan_label` still
    refuses such a label at submit time in its own words. This module never
    reaches the print path, and must not start here.
    """
    return len(name) <= SPEC_TITLE_MAX
