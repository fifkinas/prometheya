"""«ЗВ-0a»: with all four stages scanned, a table takes and refuses exactly what it did.

The owner's condition for «Етапи зі сканером» was that the plant, ticking all
four, notices nothing. `_next_stage` was rewritten to ask the route what a
table requires, so this file keeps a frozen copy of the function as it stood
on dev `1d3fa52b` (12.11.2026) and compares the two over every stage a pack
can stand at × every kind of table × every verdict: the same stage, or the
same exception with the same sentence.

Do not edit `_frozen_next_stage` to make a red go away: it is the judge.
"""

import itertools

import pytest

import services.production_service as production
from core.errors import ConflictError
from core.route import FULL_ROUTE, Route

STAGES = (
    "printed",
    "assembled",
    "welded",
    "soldered",
    "ready",
    "defect",
    "scrapped",
    "discarded",
)
KINDS = ("assembly", "welding", "soldering", "testing")
VERDICTS = ("ok", "defect", None)


def _frozen_next_stage(current: str, kind: str, verdict: str | None = None) -> str:
    """`production_service._next_stage` at 1d3fa52b, verbatim but for the names."""
    if current == "scrapped":
        raise ConflictError(production.SCRAPPED)
    if kind == "assembly":
        if current in ("printed", "assembled"):
            return "assembled"
        if current == "defect":
            raise ConflictError(production.DEFECT_AT_ASSEMBLY)
        raise ConflictError(production.PAST_ASSEMBLY)
    if current == "printed":
        raise ConflictError(production.NOT_ASSEMBLED)
    if kind == "testing":
        if current in ("soldered", "defect", "ready"):
            return "ready" if verdict == "ok" else "defect"
        raise ConflictError(production.NOT_SOLDERED)
    if current == "ready":
        raise ConflictError(production.ALREADY_READY)
    if current == "defect":
        raise ConflictError(production.IN_DEFECT)
    if kind == "welding":
        if current == "assembled":
            return "welded"
        raise production._SamePassError("welded")
    if kind == "soldering":
        if current == "welded":
            return "soldered"
        if current == "assembled":
            raise ConflictError(production.NOT_WELDED)
        raise production._SamePassError("soldered")
    raise ValueError(f"no stage is scanned at a {kind!r} workplace")


def _outcome(fn, *args) -> tuple[str, str]:
    """What a call answers, as (kind of answer, its content)."""
    try:
        return ("stage", fn(*args))
    except production._SamePassError as same:
        return ("same_pass", same.stage)
    except ConflictError as refused:
        return ("refused", refused.detail)


CASES = list(itertools.product(STAGES, KINDS, VERDICTS))


def test_the_comparison_covers_every_case():
    assert len(CASES) == 8 * 4 * 3 == 96


@pytest.mark.parametrize(("current", "kind", "verdict"), CASES)
def test_the_full_route_answers_as_the_frozen_table(current, kind, verdict):
    frozen = _outcome(_frozen_next_stage, current, kind, verdict)
    assert _outcome(production._next_stage, current, kind, verdict, FULL_ROUTE) == frozen
    # And the default, which every older caller relied on.
    assert _outcome(production._next_stage, current, kind, verdict) == frozen


def test_no_case_differs():
    """The count the report quotes: 96 cases compared, 0 differences."""
    differences = [
        case
        for case in CASES
        if _outcome(_frozen_next_stage, *case) != _outcome(production._next_stage, *case, Route())
    ]
    assert differences == []


# --- The route moves the demand ---


def test_assembly_and_testing_the_vtk_table_takes_an_assembled_pack():
    route = Route(assembly=True, welding=False, soldering=False, testing=True)
    assert production._next_stage("assembled", "testing", "ok", route) == "ready"
    assert production._next_stage("assembled", "testing", "defect", route) == "defect"
    # A blank still waits for assembly, because assembly is ticked.
    assert _outcome(production._next_stage, "printed", "testing", "ok", route) == (
        "refused",
        production.NOT_ASSEMBLED,
    )


def test_soldering_takes_a_printed_pack_when_nothing_before_it_is_ticked():
    route = Route(assembly=False, welding=False, soldering=True, testing=True)
    assert production._next_stage("printed", "soldering", None, route) == "soldered"
    assert production._next_stage("printed", "welding", None, route) == "welded"
    assert production._next_stage("printed", "assembly", None, route) == "assembled"
    # «ВТК» now requires soldering.
    assert _outcome(production._next_stage, "welded", "testing", "ok", route) == (
        "refused",
        production.NOT_SOLDERED,
    )


def test_an_unticked_table_still_works_and_requires_the_ticked_stage_below_it():
    route = Route(assembly=True, welding=False, soldering=False, testing=True)
    assert production._next_stage("assembled", "welding", None, route) == "welded"
    assert production._next_stage("assembled", "soldering", None, route) == "soldered"
    assert production._next_stage("welded", "soldering", None, route) == "soldered"


def test_the_refusal_names_the_missing_ticked_stage():
    # Welding and testing ticked: a blank at «ВТК» lacks the weld, not the assembly.
    route = Route(assembly=False, welding=True, soldering=False, testing=True)
    assert _outcome(production._next_stage, "printed", "testing", "ok", route) == (
        "refused",
        production.NOT_WELDED,
    )
    assert _outcome(production._next_stage, "printed", "soldering", None, route) == (
        "refused",
        production.NOT_WELDED,
    )
    assert production._next_stage("printed", "welding", None, route) == "welded"


def test_a_pack_past_the_table_is_the_same_pass_path_on_any_route():
    route = Route(assembly=True, welding=False, soldering=False, testing=True)
    assert _outcome(production._next_stage, "soldered", "welding", None, route) == (
        "same_pass",
        "welded",
    )
    assert _outcome(production._next_stage, "ready", "welding", None, route) == (
        "refused",
        production.ALREADY_READY,
    )


def test_the_chain_refusals_are_the_three_sentences_and_the_packing_one():
    # «ЗВ-3»: a packing scan queued before its «ВТК» verdict waits like the rest.
    assert (
        frozenset(
            {
                production.NOT_ASSEMBLED,
                production.NOT_WELDED,
                production.NOT_SOLDERED,
                production.NOT_TESTED,
            }
        )
        == production.CHAIN_REFUSALS
    )
    assert production.PASSED_ON not in production.CHAIN_REFUSALS


# --- «ЗВ-3»: the packing table, the frozen 96 untouched ---

ALL_FIVE = Route(packing=True)
PACKING_ALONE = Route(assembly=False, welding=False, soldering=False, testing=False, packing=True)


@pytest.mark.parametrize("route", [FULL_ROUTE, ALL_FIVE], ids=["unticked", "ticked"])
def test_packing_takes_a_checked_pack_and_refuses_an_unchecked_one(route):
    assert production._next_stage("ready", "packing", None, route) == "packed"
    assert _outcome(production._next_stage, "soldered", "packing", None, route) == (
        "refused",
        production.NOT_TESTED,
    )
    assert _outcome(production._next_stage, "printed", "packing", None, route) == (
        "refused",
        production.NOT_ASSEMBLED,
    )
    assert _outcome(production._next_stage, "packed", "packing", None, route) == (
        "same_pass",
        "packed",
    )
    assert _outcome(production._next_stage, "defect", "packing", None, route) == (
        "refused",
        production.IN_DEFECT,
    )
    assert _outcome(production._next_stage, "scrapped", "packing", None, route) == (
        "refused",
        production.SCRAPPED,
    )


def test_packing_alone_takes_a_pack_wherever_it_stands():
    for current in ("printed", "assembled", "welded", "soldered", "ready"):
        assert production._next_stage(current, "packing", None, PACKING_ALONE) == "packed"
    assert _outcome(production._next_stage, "defect", "packing", None, PACKING_ALONE) == (
        "refused",
        production.IN_DEFECT,
    )


def test_a_packed_pack_elsewhere_is_rechecked_at_vtk_and_past_every_other_table():
    for route in (FULL_ROUTE, ALL_FIVE):
        assert production._next_stage("packed", "testing", "ok", route) == "ready"
        assert production._next_stage("packed", "testing", "defect", route) == "defect"
        assert _outcome(production._next_stage, "packed", "welding", None, route) == (
            "same_pass",
            "welded",
        )
        assert _outcome(production._next_stage, "packed", "assembly", None, route) == (
            "refused",
            production.PAST_ASSEMBLY,
        )


def test_the_frozen_96_do_not_change_when_packing_is_ticked():
    """Packing ticked moves nothing at the four work tables -- it only adds a fifth."""
    differences = [
        case
        for case in CASES
        if _outcome(_frozen_next_stage, *case) != _outcome(production._next_stage, *case, ALL_FIVE)
    ]
    assert differences == []
