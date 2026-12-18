"""The battery article: free text, with a scheme that only suggests.

An article names one battery card and nothing else. Since «Ж-1e» (the owner,
28.10.2026) it is ANY text a director types — «PRO-6S3P-21700-EVE50E-01 (стрлк)»
is the same pack built for a different customer, and the system refusing it was
the defect: it is to be possible to add it, full stop. What
the name must be is now four rules and no grammar: one line, no space at either
end, no run of spaces inside, at most `NAME_MAX` characters — `normalise_name`
below, `ck_battery_configs_name_shape` in the schema — and unique without regard
to case (`director_batteries._name_clash`; the schema keeps its exact-match index
only, because a lower-case twin the plant may already hold could be made unique
only by rewriting a `name`, which no migration may do).

The scheme `PRO-<S>S<P>P-<form>-<cell>-<rev>` stays, demoted to a suggestion: a
PARSER (`parse`, `resolve`) that reads a name written that way into its five
parts, and a COMPOSER (`compose`) behind «Скласти за схемою». The five part
columns are the card's own fields now. A name that parses prefills them; a name
that does not keeps whatever parts the director gave, and the two may disagree
— the card then says «Не за схемою — дозволено» and nothing is refused.

**This is not the article building that was removed on 20.08.2026.** Until then
the small battery sticker assembled its own title at print time — a format
string `PRO-{тип}-21700-EVE50E-01` filled from a request field, beside a
two-branch `if/elif` over «6s3p» and «3s9p» that picked the weight. Both are
gone (`docs/printing.md`, «The small sticker stopped being hardcoded»): the
sticker reads `name`, `weight` and `weight_unit` off the card.

- **It belongs to the catalog editor, not to the printer.** Nothing in
  `services/printer_service.py` or `services/label_render.py` imports it — what
  reaches a roll is the stored column, and how a long one fits the roll is
  `label_render.title_lines`, decided there against the printer's own card.
- **It spells a name once**, when a card is created or renamed. A label printed
  a month later is that stored string.
- **The parts come out of a directory.** The form factor and the cell code are a
  row in `battery_cells`, not a pair of formats written into the code.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

# «PRO» is the scheme's only prefix (owner, 05.09.2026), and `compose()` is the
# only place a scheme name is spelled, so the three letters live here once. The
# two patterns below keep them as a literal instead: their text is frozen byte
# for byte against the migration and the frontend mirror, and an f-string would
# make that comparison a reconstruction. A test asserts the constant and the
# patterns still say the same thing.
ARTICLE_PREFIX = "PRO"

# The longest name a card may carry (owner, 28.10.2026). Not a label number:
# the 58 x 40 roll holds 27 characters of font D on one line and 54 on two, the
# 65 x 20 sticker 30 and 60, so every name this allows prints on every label in
# two lines at most (`label_render.title_lines`). The same bound is
# `ck_battery_configs_name_shape` and the panel's «N / 48» counter.
NAME_MAX = 48

# One line of internal font D at multiplier 1 on the 58 x 40 roll: 464 dots, the
# 2 mm the head cannot burn off each side, a 16-dot cell — 432 / 16 = 27. Since
# «Ж-1e» it limits nothing: a longer title prints on two lines. It stays as the
# measured fact the shared fixture and `test_the_spec_title_limit_is_what_plan_
# label_accepts` hold the one-line search to, so the day a roll or a cell moves
# the test names the number that moved with it.
SPEC_TITLE_MAX = 27

# The same fact for the small battery sticker and the box label: `A` commands at
# x=40 on the 65 mm roll, 520 - 40 = 480 dots, thirty characters to a line.
SMALL_LABEL_MAX = 30

# The scheme, frozen in three places that have to agree byte for byte: here, the
# `e8b3d5f2a7c4` migration, and the frontend mirror. It was four until «Ж-1e»
# dropped `ck_battery_configs_article_parts` — the schema no longer requires a
# name to be spelled by it.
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


def by_the_scheme(name: str) -> bool:
    """Whether this name is spelled by the scheme — what «За схемою» says.

    `parse`, the strict reader: «-001» is legible to `resolve` and still not the
    scheme's spelling. A name that is not by the scheme is legal (owner,
    28.10.2026); this only decides which of two notes the card shows.
    """
    return parse(name) is not None


def normalise_name(text: str) -> str:
    """The name as it is stored: trimmed, inner whitespace runs collapsed to one space.

    Trimmed rather than refused, the reverse of the rule before «Ж-1e»: a
    trailing space out of a spreadsheet is not a different battery, and a name
    may now carry spaces in the middle («… (стрлк)»), so a stray double one is a
    slip to settle, not a second product. The schema says the same thing
    (`ck_battery_configs_name_shape`), so a write that skips this function is
    refused rather than stored unsettled.

    A newline is refused, never collapsed: EZPL is a line protocol and a line
    break inside a field starts a command (`label_render.ezpl_field`), and a
    person who pasted two lines meant something this function cannot guess.
    The sentence is the person's to read, so it is Ukrainian.
    """
    if "\n" in text or "\r" in text:
        raise ValueError("Артикул - один рядок: приберіть перенос рядка")
    return " ".join(text.split())


def name_problem(name: str) -> str | None:
    """What is wrong with an already normalised name, in the sentence that says so.

    None when the name may be stored. Empty, longer than `NAME_MAX`, or carrying
    a character nobody can see on a label (a control character, a zero-width
    mark) — any printable Unicode is fine otherwise: Cyrillic prints, every
    label goes out as cp1251 through `^XSET,CODEPAGE,16`.
    """
    if not name:
        return "Введіть артикул батареї"
    if len(name) > NAME_MAX:
        return f"Артикул - не довше {NAME_MAX} символів, а тут {len(name)}. Скоротіть його"
    if not name.isprintable():
        return "В артикулі є невидимий символ - введіть його заново з клавіатури"
    return None


def title_fits(name: str) -> bool:
    """Whether this name fits ONE line of font D on the 58×40 spec label.

    Since «Ж-1e» a longer name is not refused anywhere — it prints on two lines
    (`label_render.title_lines`). This is kept for the shared fixture, which
    still records the one-line fact per composed case.
    """
    return len(name) <= SPEC_TITLE_MAX
