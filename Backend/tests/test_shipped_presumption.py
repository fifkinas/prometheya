"""Which packs a shipment took off the floor, as arithmetic (P-221, `core.shipped_presumption`).

No database: the counts are handed in. The furthest stage gives first, only
the stages the order's route calls done give at all, and the answer splits
into groups dropped whole and groups of which only the oldest go.
"""

from core.route import FULL_ROUTE, Route
from core.shipped_presumption import (
    NOTHING_SHIPPED,
    TAKE_ORDER,
    Group,
    Presumed,
    presume,
    taken,
)

ASSEMBLY_ONLY = Route(assembly=True, welding=False, soldering=False, testing=False)


def test_the_take_order_is_the_line_backwards_from_packing():
    assert TAKE_ORDER == ("packed", "ready", "soldered", "welded", "assembled")


def test_an_assembly_only_order_shipped_whole_takes_every_assembled_pack():
    assert taken(ASSEMBLY_ONLY, 1920, {"assembled": 1920}) == {"assembled": 1920}


def test_the_furthest_stage_gives_first():
    counts = {"packed": 2, "ready": 5, "soldered": 3}
    assert taken(FULL_ROUTE, 6, counts) == {"packed": 2, "ready": 4}


def test_an_assembly_only_order_takes_its_furthest_packs_first():
    counts = {"ready": 1, "welded": 2, "assembled": 10}
    assert taken(ASSEMBLY_ONLY, 5, counts) == {"ready": 1, "welded": 2, "assembled": 2}


def test_never_below_the_routes_last_ticked_stage():
    # Testing is the last tick: a soldered pack is not done, so it never left.
    route = Route(assembly=True, welding=False, soldering=False, testing=True)
    assert taken(route, 10, {"ready": 2, "soldered": 5, "assembled": 3}) == {"ready": 2}


def test_a_shipment_larger_than_the_floor_takes_what_there_is():
    assert taken(FULL_ROUTE, 50, {"ready": 3}) == {"ready": 3}


def test_nothing_shipped_takes_nothing():
    assert taken(FULL_ROUTE, 0, {"ready": 3}) == {}
    assert taken(FULL_ROUTE, -2, {"ready": 3}) == {}
    assert taken(FULL_ROUTE, 4, {}) == {}


def test_a_defect_or_a_printed_label_is_never_taken():
    assert taken(ASSEMBLY_ONLY, 5, {"defect": 4, "printed": 9}) == {}


def test_presume_splits_whole_groups_from_the_oldest_of_a_partial_one():
    presumed = presume(
        [
            Group(1, 10, FULL_ROUTE, 7, {"packed": 2, "ready": 8}),
            Group(2, 10, ASSEMBLY_ONLY, 4, {"assembled": 4}),
            Group(3, 20, FULL_ROUTE, 1, {"ready": 1, "soldered": 6}),
        ]
    )
    assert presumed.whole == ((1, 10, "packed"), (2, 10, "assembled"), (3, 20, "ready"))
    assert presumed.oldest == ((1, 10, "ready", 5),)
    # One article on two orders: the board subtracts both.
    assert presumed.by_stage == {
        (10, "packed"): 2,
        (10, "ready"): 5,
        (10, "assembled"): 4,
        (20, "ready"): 1,
    }
    assert not presumed.empty


def test_no_shipments_presume_nothing():
    assert presume([]) == Presumed()
    assert NOTHING_SHIPPED.empty
    assert NOTHING_SHIPPED.by_stage == {}
