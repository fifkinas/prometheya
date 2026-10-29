"""The article grammar, and the two label numbers that bound it.

This file is the Python half of a pair. `fixtures/battery_articles.json` is run
here and by the frontend article module, and the last test asserts the two
copies of that fixture are byte-identical. That pair is the only thing keeping
two hand-written implementations of one grammar in step — it replaced the idea
of a test comparing the migration's regex text with the module's, which would
have pinned a string a migration is forbidden to change anyway.

The rest is about the number 27. It is neither a preference nor a round figure:
it is the longest title `plan_label` accepts for the 58×40 spec label, and since
the form factor widened to three-to-eight characters it is also the only thing
bounding the length of a composed article — the parts CHECKs no longer do. Both
facts are pinned against the code that produces them instead of restated.
"""

import json
from pathlib import Path

import pytest

from core.battery_article import (
    ARTICLE,
    ARTICLE_ANY_REVISION,
    ARTICLE_PREFIX,
    NAME_MAX,
    SMALL_LABEL_MAX,
    SPEC_TITLE_MAX,
    ArticleParts,
    by_the_scheme,
    compose,
    name_problem,
    normalise_name,
    parse,
    resolve,
    title_fits,
)
from core.printer_registry import BUILTIN_LABEL_KINDS, BUILTIN_PRINTERS
from services.label_render import CELL_W, DOTS_PER_MM, LabelRow, plan_label
from services.printer_service import battery_small_items

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "battery_articles.json"
CASES = json.loads(FIXTURE.read_text(encoding="utf-8"))

# Where the frontend keeps its copy. Not a guess and not a search: a drift gate
# that hunted for the file would pass the day somebody moved it, which is the
# day it stops being run by the frontend suite.
MIRROR = "Frontend/src/features/control-panel/sections/batteries/battery_articles.fixture.json"

# The machines the two battery labels actually go to, read through the kind map
# rather than named directly — «Батарея (характеристики)» is assigned to a
# printer by a row a director can edit, and the assignment is half of what the
# limits below are measured against. BUILTIN rather than the live cache because
# the cache is process state another test may have refreshed.
SPEC_PRINTER = BUILTIN_PRINTERS[BUILTIN_LABEL_KINDS["battery_spec"].printer_code]
SMALL_PRINTER = BUILTIN_PRINTERS[BUILTIN_LABEL_KINDS["battery_small"].printer_code]

# The five rows the plant's own spec label carries, off a real sticker.
SPEC_ROWS = [
    LabelRow("Конфігурація", "6S3P"),
    LabelRow("Ємність", "15 Ah"),
    LabelRow("Напруга", "22,2 В"),
    LabelRow("Струмовіддача", "45 А"),
    LabelRow("Елементи", "EVE 50E"),
]


def _parts(payload: dict) -> ArticleParts:
    """A fixture entry as the dataclass.

    Keyword arguments, so that a mirror which reordered the five fields fails
    here instead of quietly swapping two of them.
    """
    return ArticleParts(**payload)


def _reason(case: dict) -> str:
    return case["reason"]


# ---------------------------------------------------------------------------
# The fixture both implementations run
# ---------------------------------------------------------------------------


def test_the_fixture_carries_the_constants_and_all_three_case_lists():
    """What the frontend has to match, and a guard against a truncated file.

    Every list below feeds a parametrized test, and a parametrized test over an
    empty list runs zero assertions and reports nothing wrong — so the shape of
    the fixture is checked before its contents are trusted.
    """
    constants = CASES["constants"]

    assert constants["article_prefix"] == ARTICLE_PREFIX
    assert constants["name_max"] == NAME_MAX
    assert constants["spec_title_max"] == SPEC_TITLE_MAX
    assert constants["small_label_max"] == SMALL_LABEL_MAX
    assert constants["article_pattern"] == ARTICLE.pattern
    assert constants["article_any_revision_pattern"] == ARTICLE_ANY_REVISION.pattern

    assert len(CASES["compose"]) >= 8
    assert len(CASES["parse"]) >= 20
    assert len(CASES["resolve"]) >= 12
    assert sum(1 for case in CASES["parse"] if case["parts"] is None) >= 12
    assert sum(1 for case in CASES["resolve"] if case["parts"] is None) >= 5
    assert len(CASES["names"]) >= 4
    assert any(case["refused"] for case in CASES["names"])
    assert any(not case["by_scheme"] and not case["refused"] for case in CASES["names"])


@pytest.mark.parametrize("case", CASES["compose"], ids=_reason)
def test_compose_spells_the_one_name_these_parts_have(case):
    assert compose(_parts(case["parts"])) == case["name"]


@pytest.mark.parametrize("case", CASES["compose"], ids=_reason)
def test_the_title_limit_is_decided_per_case_by_the_fixture(case):
    """`title_fits` is the guard on a composed article, so the fixture carries
    the answer for every composed name and both implementations own it."""
    assert title_fits(case["name"]) is case["title_fits"]


@pytest.mark.parametrize("case", CASES["parse"], ids=_reason)
def test_parse_reads_each_name_exactly_as_the_fixture_says(case):
    expected = case["parts"]
    if expected is None:
        assert parse(case["name"]) is None
    else:
        assert parse(case["name"]) == _parts(expected)


@pytest.mark.parametrize("case", CASES["resolve"], ids=_reason)
def test_resolve_reads_each_name_exactly_as_the_fixture_says(case):
    expected = case["parts"]
    if expected is None:
        assert resolve(case["name"]) is None
    else:
        assert resolve(case["name"]) == _parts(expected)


# ---------------------------------------------------------------------------
# The round-trip law, and the one place the two readers differ
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("case", CASES["names"], ids=_reason)
def test_a_typed_name_is_stored_refused_and_read_as_the_fixture_says(case):
    """«Ж-1e»: the article is any text; the scheme only decides the note.

    The same four answers the frontend gives while somebody is typing — what is
    stored, whether it is refused, whether it is «За схемою», what parts it
    prefills — so the editor and the server cannot disagree about one name.
    """
    name = normalise_name(case["typed"])

    assert name == case["name"]
    assert (name_problem(name) is not None) == case["refused"]
    assert by_the_scheme(name) == case["by_scheme"]
    expected = None if case["parts"] is None else _parts(case["parts"])
    assert parse(name) == expected


def test_a_name_with_a_line_break_is_refused_rather_than_joined():
    """EZPL is a line protocol; a pasted second line is not a space."""
    with pytest.raises(ValueError, match="один рядок"):
        normalise_name("PRO-6S3P-21700-EVE50E-01\n(стрлк)")


def test_every_name_the_fixture_parses_is_spelled_back_byte_for_byte():
    """The round-trip law: a name links to parts only when `compose()` writes
    those parts back as the same string.

    Run over the whole fixture rather than over one example, because that is the
    property the law states — «for every name», not «for this name». It is what
    keeps a card to a single spelling of itself, and every report that joins
    output by `battery_name` depends on that.
    """
    linked = [case for case in CASES["parse"] if case["parts"] is not None]
    assert linked, "a fixture with no accepted name would satisfy this vacuously"

    for case in linked:
        parts = parse(case["name"])
        assert parts is not None, case["reason"]
        assert compose(parts) == case["name"], case["reason"]


@pytest.mark.parametrize("case", CASES["compose"], ids=_reason)
def test_parse_returns_the_parts_compose_was_handed(case):
    """The other direction of the same law, pinned as the owner's decision of
    05.09.2026 spells it: `parse(compose(x)) == x`."""
    parts = _parts(case["parts"])
    assert parse(compose(parts)) == parts


def test_resolve_reads_the_three_digit_revision_onto_the_card_that_exists():
    """«PRO-6S3P-21700-EVE50E-001» off a shop-floor sheet is the card that is
    already in the catalog under «PRO-6S3P-21700-EVE50E-01», not a second one.

    Both spellings are in the delivery of 05.09.2026 — three article codes and
    five folder names carry three digits, the twelve live cards carry two — and
    a card opened for each of them is two norms and two output totals for one
    battery.
    """
    typed = resolve("PRO-6S3P-21700-EVE50E-001")

    assert typed is not None
    assert typed.revision == 1
    assert compose(typed) == "PRO-6S3P-21700-EVE50E-01"
    assert parse("PRO-6S3P-21700-EVE50E-01") == typed


def test_resolve_differs_from_parse_in_the_width_of_the_revision_and_nowhere_else():
    """The reason `parse()` did not simply learn to accept three digits.

    Only `resolve()` is forgiving, and only about how wide a revision was typed:
    whatever it returns has to be something the strict reader accepts once
    `compose()` has spelled it canonically, and a name the strict reader already
    accepts has to resolve to exactly the same parts.
    """
    resolvable = [case for case in CASES["resolve"] if case["parts"] is not None]
    assert resolvable, "a fixture with no resolvable name would satisfy this vacuously"

    for case in resolvable:
        parts = resolve(case["name"])
        assert parts is not None, case["reason"]
        assert parse(compose(parts)) == parts, case["reason"]

    for case in CASES["parse"]:
        if case["parts"] is not None:
            assert resolve(case["name"]) == parse(case["name"]), case["reason"]


# ---------------------------------------------------------------------------
# The two numbers measured off a roll
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "rows", [[], SPEC_ROWS[:1], SPEC_ROWS], ids=["title only", "one row", "five rows"]
)
def test_the_spec_title_limit_is_what_plan_label_accepts(rows):
    """SPEC_TITLE_MAX is measured against `plan_label`, not chosen.

    27 characters is the last title the 58×40 roll takes on ONE line; since
    «Ж-1e» the 28th sends the title to a second line rather than being
    refused, so the constant is still recomputed here from the printer card and
    the layout search that will actually print it — as the one-line width.

    Parametrized over three labels because the property has to hold for all of
    them: the size search settles the body multiplier from the widest row, and
    the title is bounded by the width of the roll alone. If a body row ever
    started to cost the title characters, this constant would be a different
    number for a full label than for an empty one — and the card editor, which
    knows nothing about the rows a card carries, could not enforce either.
    """
    plan = plan_label("X" * SPEC_TITLE_MAX, rows, SPEC_PRINTER)
    assert plan.title == "X" * SPEC_TITLE_MAX
    assert plan.title_cont == ""

    longer = plan_label("X" * (SPEC_TITLE_MAX + 1), rows, SPEC_PRINTER)
    assert (longer.title, longer.title_cont) == ("X" * SPEC_TITLE_MAX, "X")


def test_a_composed_article_can_be_longer_than_the_roll_takes():
    """And since «Ж-1e» it prints on two lines rather than being refused.

    The form factor was four-to-five digits until 05.09.2026, and while it was,
    the parts CHECKs bounded a composed article at 27 characters by arithmetic:
    2 + 2 for S and P, 5 for the form factor, 7 for the cell code, 2 for the
    revision. Widening it to three-to-eight characters for the prismatic cards
    took that guarantee away; `title_fits()` used to refuse such a name, and
    now only says it is longer than one line.
    """
    worst = ArticleParts(
        cells_series=99,
        cells_parallel=99,
        form_factor="ABCDEFGH",
        cell_code="ABCDEFG",
        revision=99,
    )
    name = compose(worst)

    assert len(name) == 30
    assert parse(name) == worst, "the grammar is happy with it — the roll is not"
    assert not title_fits(name)
    plan = plan_label(name, SPEC_ROWS, SPEC_PRINTER)
    assert (plan.title, plan.title_cont) == (name[:SPEC_TITLE_MAX], name[SPEC_TITLE_MAX:])

    assert title_fits("PRO-6S3P-21700-EVE50E-01")


def test_the_small_label_limit_is_the_room_the_fixed_sticker_leaves():
    """SMALL_LABEL_MAX belongs to the labels whose layout is not searched.

    The small battery sticker is three `A` commands at coordinates measured off
    the roll years ago, so nothing raises when a name is too long for it: the
    glyphs simply run past the edge of the paper. The limit is therefore
    arithmetic — the width of the roll, less the column the rows start in,
    divided by the cell — and it is recomputed here from the sticker itself
    rather than restated, so that moving that column moves the constant.
    """
    items = battery_small_items("PRO-6S3P-21700-EVE50E-01", None, "08.2026")
    name_item = items[0]

    assert name_item.mult == 1, "the fixed stickers print at multiplier 1"
    room = SMALL_PRINTER.width_mm * DOTS_PER_MM - name_item.x
    assert room // CELL_W == SMALL_LABEL_MAX


def test_the_prefix_constant_is_the_prefix_both_patterns_require():
    """«PRO» is the only prefix (owner, 05.09.2026), and it is written in four
    places. Two of them are here, and a third is the fixture above."""
    assert ARTICLE.pattern.startswith(f"^{ARTICLE_PREFIX}-")
    assert ARTICLE_ANY_REVISION.pattern.startswith(f"^{ARTICLE_PREFIX}-")

    assert parse("EPS-3S2P-18650-50S-01") is None
    assert resolve("EPS-3S2P-18650-50S-001") is None


# ---------------------------------------------------------------------------
# The drift gate itself
# ---------------------------------------------------------------------------


def _repo_root() -> Path | None:
    """The checkout, or None when pytest runs from inside the image.

    `.dockerignore` keeps the frontend out of the backend image (invariant 27),
    so a container run has nothing to compare against. CI runs pytest from a
    full checkout, which is where this test does its work.
    """
    for candidate in Path(__file__).resolve().parents:
        if (candidate / "docker-compose.yml").is_file():
            return candidate
    return None


def test_the_frontend_fixture_is_byte_identical():
    """One grammar, two implementations, one file of cases.

    The backend and the frontend each parse an article, and neither can call the
    other: the builder has to say «Розібрано: …» while somebody is still typing,
    and the server has to refuse a name that reaches it by any other route. Two
    implementations of one grammar drift — that is not a risk, it is what
    happened to the small sticker's `BATTERY_TYPES` — so both run this fixture
    and this test refuses to let the two copies of it differ.
    """
    root = _repo_root()
    if root is None:
        pytest.skip("the frontend is not in the backend image -- run pytest from a checkout")

    mirror = root / MIRROR
    if not mirror.is_file():
        strays = sorted(
            path.relative_to(root).as_posix()
            for path in (root / "Frontend" / "src").rglob("battery_articles.fixture.json")
        )
        assert not strays, (
            f"the frontend fixture is at {strays}, and the drift gate reads {MIRROR}. "
            "Move it back, or change MIRROR here and in the frontend suite together."
        )
        pytest.skip(
            f"{MIRROR} does not exist yet -- the frontend article module and its copy of "
            "this fixture ship in the second push, and this gate arms itself when they do"
        )

    ours = FIXTURE.read_bytes()
    theirs = mirror.read_bytes()
    if ours != theirs and ours.replace(b"\r\n", b"\n") == theirs.replace(b"\r\n", b"\n"):
        pytest.fail(
            f"{MIRROR} differs from {FIXTURE.name} only in line endings. Both files are text "
            "and both should be LF -- prettier writes LF, and a CRLF copy means the file was "
            "written by something else."
        )
    assert ours == theirs, (
        f"{MIRROR} and Backend/tests/fixtures/{FIXTURE.name} have drifted. They are one file "
        "in two places on purpose: copy the edited one over the other so both suites run the "
        "same cases."
    )
