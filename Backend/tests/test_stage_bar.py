"""The order's percent and one segment per stage («ЗВ-2a», owner 11.11.2026).

The owner: «На заказ можно визуализировать % выполнения и цветами каждого этапа».
Pinned here, with no database: `core.eta.stage_bar` turns a row's
cumulative `passed` into segments that sum exactly to the ordered quantity --
done, one per ticked boundary, idle -- each stage capped per article at the
quantity; «Виконано N %» is the mean of the ticked stages' capped shares and
`weighted_percent` is the same rule, so under the full route and without
over-printing it is the old quarter-a-stage number. The order views carry the
bar, the shares and the route's words for the lines under it.
"""

import itertools
from datetime import date
from types import SimpleNamespace

import pytest

from core import eta
from core.route import FULL_ROUTE, Route
from services.order_reads import _order_view
from services.order_route import route_values

ASSEMBLY_ONLY = Route(assembly=True, welding=False, soldering=False, testing=False)
ASSEMBLY_AND_VTK = Route(assembly=True, welding=False, soldering=False, testing=True)
ROUTES = [FULL_ROUTE, ASSEMBLY_ONLY, ASSEMBLY_AND_VTK]

# The director's sample on the approved picture (Z0, Z2).
SAMPLE = {"assembled": 3450, "welded": 3300, "soldered": 3200, "testing": 3000}


def segments_total(bar: eta.StageBar) -> int:
    return bar.done + sum(w["packs"] for w in bar.waiting()) + bar.idle


def old_quarter_rule(rows: list[tuple[int, dict[str, int]]], route: Route) -> float:
    """The rule before «ЗВ-2a»: Σ min(quantity, Σ pack share) over Σ ordered."""
    total = sum(q for q, _ in rows)
    done = sum(
        min(float(q), sum(route.pack_share(stage) * n for stage, n in counts.items()))
        for q, counts in rows
    )
    return round(100.0 * done / total, 1)


def test_the_directors_sample_reads_as_the_picture():
    bar = eta.stage_bar(SAMPLE, 4500, FULL_ROUTE)
    assert bar.done == 3000
    assert bar.waiting() == [
        {"stage": "soldered", "next": "ready", "packs": 200},
        {"stage": "welded", "next": "soldered", "packs": 100},
        {"stage": "assembled", "next": "welded", "packs": 150},
    ]
    assert bar.idle == 1050
    assert segments_total(bar) == 4500
    assert bar.stage_percent == {
        "assembled": 76.7,
        "welded": 73.3,
        "soldered": 71.1,
        "ready": 66.7,
    }
    assert bar.percent == 71.9


@pytest.mark.parametrize("route", ROUTES)
@pytest.mark.parametrize(
    ("quantity", "counts"),
    [
        (4500, {"assembled": 150, "welded": 100, "soldered": 200, "ready": 3000}),
        (100, {"ready": 50, "soldered": 60}),
        (10, {"ready": 12}),
        (10, {}),
        (10, {"printed": 10, "defect": 3}),
        (1, {"welded": 1}),
        (7, {"assembled": 9, "welded": 1}),
    ],
)
def test_the_segments_sum_exactly_to_the_quantity(route, quantity, counts):
    bar = eta.stage_bar(eta.passed(counts), quantity, route)
    assert segments_total(bar) == quantity
    assert all(w["packs"] >= 0 for w in bar.waiting())
    assert bar.idle >= 0
    assert set(bar.stage_percent) == set(route.stages)


def test_an_over_printed_row_is_capped_per_stage():
    # 100 ordered, 50 ready + 60 soldered: every stage but «ВТК» is full.
    # The old rule capped the weighted sum and read 95 %; the mean of the
    # capped shares reads 87,5 % -- the one difference «ЗВ-2a» makes on purpose.
    rows = [(100, {"ready": 50, "soldered": 60})]
    assert old_quarter_rule(rows, FULL_ROUTE) == 95.0
    assert eta.weighted_percent(rows) == 87.5
    bar = eta.stage_bar(eta.passed(rows[0][1]), 100, FULL_ROUTE)
    assert bar.done == 50
    assert bar.waiting()[0] == {"stage": "soldered", "next": "ready", "packs": 50}
    assert bar.idle == 0


def test_assembly_alone_is_done_or_not_started():
    bar = eta.stage_bar(eta.passed({"assembled": 30, "welded": 10}), 50, ASSEMBLY_ONLY)
    assert (bar.done, bar.waiting(), bar.idle) == (40, [], 10)
    assert bar.stage_percent == {"assembled": 80.0}
    assert bar.percent == 80.0


def test_assembly_and_vtk_has_one_boundary():
    bar = eta.stage_bar(
        eta.passed({"assembled": 5, "soldered": 3, "ready": 2}), 20, ASSEMBLY_AND_VTK
    )
    assert bar.done == 2
    assert bar.waiting() == [{"stage": "assembled", "next": "ready", "packs": 8}]
    assert bar.idle == 10
    assert bar.stage_percent == {"assembled": 50.0, "ready": 10.0}
    assert bar.percent == 30.0


def test_the_percent_is_the_old_number_on_the_full_route_without_over_printing():
    # Up to two packs at each stage of a ten-pack row: never over-printed.
    for split in itertools.product(range(3), repeat=5):
        counts = dict(
            zip(("printed", "assembled", "welded", "soldered", "ready"), split, strict=True)
        )
        rows = [(10, counts), (12, {"welded": 2, "ready": 1})]
        assert eta.weighted_percent(rows) == old_quarter_rule(rows, FULL_ROUTE), counts
        assert eta.weighted_percent(rows, ASSEMBLY_AND_VTK) == old_quarter_rule(
            rows, ASSEMBLY_AND_VTK
        ), counts


def test_bars_sum_over_the_rows_of_an_order():
    a = eta.stage_bar(eta.passed({"ready": 12}), 10, FULL_ROUTE)
    b = eta.stage_bar(eta.passed({"welded": 4}), 10, FULL_ROUTE)
    both = a + b
    assert both.quantity == 20
    assert both.capped == {"assembled": 14, "welded": 14, "soldered": 10, "ready": 10}
    assert segments_total(both) == 20
    with pytest.raises(ValueError):
        a + eta.stage_bar({}, 10, ASSEMBLY_ONLY)


def test_an_empty_quantity_reads_zero_and_never_divides():
    bar = eta.stage_bar({}, 0, FULL_ROUTE)
    assert bar.percent == 0.0
    assert bar.stage_percent == dict.fromkeys(FULL_ROUTE.stages, 0.0)
    assert eta.weighted_percent([]) == 0.0


def _order(
    status: str = "placed",
    items: list[tuple[int, int]] | None = None,
    route: Route = FULL_ROUTE,
):
    rows = [
        SimpleNamespace(
            id=100 + battery_id,
            battery_id=battery_id,
            quantity=quantity,
            battery=SimpleNamespace(name=f"PRO-{battery_id}", display_name=None),
            position=0,
        )
        for battery_id, quantity in (items or [(1, 4500)])
    ]
    return SimpleNamespace(
        id=1,
        order_number="ORD-00001",
        status=status,
        customer="Дніпро",
        external_number=None,
        placed_by_name="Тест",
        placed_by_id=None,
        placed_at=None,
        due_date=date(2026, 11, 20),
        note="",
        shipped_at=None,
        shipped_by_name=None,
        cancelled_at=None,
        cancelled_by_name=None,
        cancel_reason=None,
        cancel_kind=None,
        closed_short=False,
        close_reason=None,
        archived_at=None,
        archived_by_name=None,
        archived_by_id=None,
        stock_status="ok",
        shortage_note=None,
        shortage_eta=None,
        shipped_stage=None,
        items=rows,
        # «ЗВ-5»: the order's own ticks.
        **route_values(route),
    )


def test_the_views_carry_the_bar_the_shares_and_the_route_words():
    counts = {1: {"assembled": 150, "welded": 100, "soldered": 200, "ready": 3000}}
    view = _order_view(_order(), counts)
    assert view["bar"] == {
        "quantity": 4500,
        "done": 3000,
        "waiting": [
            {"stage": "soldered", "next": "ready", "packs": 200},
            {"stage": "welded", "next": "soldered", "packs": 100},
            {"stage": "assembled", "next": "welded", "packs": 150},
        ],
        "idle": 1050,
        "passed": {"assembled": 3450, "welded": 3300, "soldered": 3200, "ready": 3000},
        "shipped": 0,
        # «ЗВ-3»: nothing packed, so no packing part.
        "packed": 0,
    }
    assert view["stage_percent"]["ready"] == 66.7
    assert view["percent"] == 71.9
    assert view["items"][0]["bar"] == view["bar"]
    assert view["items"][0]["stage_percent"] == view["stage_percent"]
    assert view["route_stages"] == ["assembled", "welded", "soldered", "ready"]
    assert view["unscanned_words"] == ""
    assert view["route"] == FULL_ROUTE.view()

    short = _order_view(_order(route=ASSEMBLY_AND_VTK), counts)
    assert short["route_stages"] == ["assembled", "ready"]
    assert short["route_words"] == "Збірка · ВТК"
    assert short["unscanned_words"] == "Зварювання · Паяння"
    assert short["bar"]["waiting"] == [{"stage": "assembled", "next": "ready", "packs": 450}]
    assert short["route"] == ASSEMBLY_AND_VTK.view()


def test_the_order_bar_caps_each_article_before_it_sums():
    # One article over-printed, one behind: the spare packs of the first never
    # stand in for the missing packs of the second.
    counts = {1: {"ready": 12}, 2: {"welded": 4}}
    view = _order_view(_order(items=[(1, 10), (2, 10)]), counts)
    assert view["bar"]["done"] == 10
    assert view["bar"]["idle"] == 6
    assert view["percent"] == eta.weighted_percent([(10, {"ready": 12}), (10, {"welded": 4})])


def test_the_sent_packs_are_the_left_part_of_done_and_the_shelf_never_negative():
    # «ЗВ-1», P-99 §6: the sent packs are the far-left part of `done`, a number
    # of their own and never a stage colour; P-106a: a route that grew after a
    # shipment leaves fewer packs done than sent, and the shelf reads 0.
    counts = {1: {"soldered": 1500, "ready": 3000}}
    view = _order_view(_order(), counts, {101: 1000})
    assert view["bar"]["shipped"] == 1000
    assert view["bar"]["done"] == 3000
    item = view["items"][0]
    assert (item["shipped"], item["on_shelf"], item["remaining"], item["sendable"]) == (
        1000,
        2000,
        3500,
        2000,
    )
    assert (view["shipped"], view["on_shelf"], view["remaining"]) == (1000, 2000, 3500)
    # The percent is production, untouched by what went out.
    assert view["percent"] == _order_view(_order(), counts)["percent"]

    grown = _order_view(_order(), counts, {101: 3600})
    assert grown["bar"]["shipped"] == 3000
    assert grown["items"][0]["on_shelf"] == 0
    assert grown["items"][0]["remaining"] == 900
