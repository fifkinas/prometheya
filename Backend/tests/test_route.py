"""«Етапи зі сканером» as a rule («ЗВ-0a», owner 12.11.2026): `core.route` and the bar.

The owner: while there are not enough scanners for every bench, an order must
ship with packs scanned at one stage. Pinned here, with no database: what a
table requires, when a pack is done for its order, the share of a pack on the
bar, the route a shipped order is read by, the one vocabulary (held against
`TaskType`, «ВТК» and the panel's words), and the ETA over the ticked stages.
With all four ticked every number is the old one.
"""

from datetime import date

import pytest

import services.production_service as production
from core import eta
from core.defects import QC_STAGE
from core.route import (
    FULL_ROUTE,
    KIND_WORDS,
    UNIT_STAGE_WORDS,
    Route,
    stage_word,
)
from database.models import TaskType

ASSEMBLY_ONLY = Route(assembly=True, welding=False, soldering=False, testing=False)
ASSEMBLY_AND_VTK = Route(assembly=True, welding=False, soldering=False, testing=True)


def test_a_route_needs_one_ticked_stage():
    with pytest.raises(ValueError):
        Route(assembly=False, welding=False, soldering=False, testing=False)
    with pytest.raises(ValueError):
        Route.from_flags({})


def test_required_is_the_highest_ticked_stage_below_the_table():
    assert [FULL_ROUTE.required(k) for k in ("assembly", "welding", "soldering", "testing")] == [
        None,
        "assembled",
        "welded",
        "soldered",
    ]
    assert ASSEMBLY_AND_VTK.required("testing") == "assembled"
    assert ASSEMBLY_AND_VTK.required("soldering") == "assembled"
    assert (
        Route(assembly=False, welding=False, soldering=True, testing=False).required("welding")
        is None
    )


def test_done_is_past_the_last_ticked_stage():
    counts = {"printed": 1, "assembled": 2, "welded": 3, "soldered": 4, "ready": 5, "defect": 6}
    assert FULL_ROUTE.last == "ready"
    assert FULL_ROUTE.done(counts) == 5
    assert ASSEMBLY_ONLY.last == "assembled"
    assert ASSEMBLY_ONLY.done(counts) == 2 + 3 + 4 + 5
    assert ASSEMBLY_AND_VTK.done(counts) == 5


def test_the_share_of_a_pack_is_ticked_stages_passed_over_ticked_stages():
    assert [FULL_ROUTE.pack_share(s) for s in ("printed", "assembled", "welded", "soldered")] == [
        0.0,
        0.25,
        0.5,
        0.75,
    ]
    assert FULL_ROUTE.pack_share("ready") == 1.0
    assert FULL_ROUTE.pack_share("defect") == 0.0
    assert ASSEMBLY_AND_VTK.pack_share("soldered") == 0.5
    assert ASSEMBLY_ONLY.pack_share("assembled") == 1.0


def test_a_shipped_order_is_read_up_to_its_own_stage():
    assert Route.through(None) == FULL_ROUTE
    assert Route.through("ready") == FULL_ROUTE
    assert Route.through("assembled") == ASSEMBLY_ONLY
    assert Route.through("assembled").done({"assembled": 3, "ready": 1}) == 4


def test_the_words_are_the_products_own():
    assert {
        "assembly": TaskType.ASSEMBLY.value,
        "welding": TaskType.WELDING.value,
        "soldering": TaskType.SOLDERING.value,
        "testing": QC_STAGE,
        # «ЗВ-3»: no task type -- packing has no norm and no pay.
        "packing": "Пакування",
    } == KIND_WORDS
    assert production._KIND_LABELS is KIND_WORDS
    assert production._UNIT_STAGE_WORDS is UNIT_STAGE_WORDS
    assert stage_word("ready") == "ВТК"
    assert stage_word("assembled") == "Збірка"
    assert ASSEMBLY_AND_VTK.words() == "Збірка · ВТК"
    assert FULL_ROUTE.words() == "Збірка · Зварювання · Паяння · ВТК"


# --- The bar and the date over two routes ---


def test_the_bar_under_two_routes():
    rows = [(4, {"assembled": 1, "welded": 1, "soldered": 1, "ready": 1})]
    assert eta.weighted_percent(rows) == 62.5
    assert eta.weighted_percent(rows, FULL_ROUTE) == 62.5
    assert eta.weighted_percent(rows, ASSEMBLY_ONLY) == 100.0
    # Assembly and «ВТК»: assembled, welded and soldered are half, ready whole.
    assert eta.weighted_percent(rows, ASSEMBLY_AND_VTK) == 62.5
    assert eta.weighted_percent([(4, {"assembled": 4})], ASSEMBLY_AND_VTK) == 50.0


def _every_stage(seconds: float, days: int = 3) -> eta.Window:
    return eta.Window(
        article_seconds={(s, 1): [seconds] * 30 for s in eta.STAGES},
        stage_seconds={s: [seconds] * 30 for s in eta.STAGES},
        scans={(s, 1): 300 for s in eta.STAGES},
        days_worked=dict.fromkeys(eta.STAGES, days),
    )


def test_the_date_walks_the_ticked_stages_only():
    w = _every_stage(60.0)
    # Soldering nobody scans: on the full route there is no date.
    del w.days_worked["soldered"]
    queue = [eta.QueuedOrder(1, [eta.Row(1, 100, {})])]
    assert eta.estimate_queue(w, queue, date(2026, 10, 5))[1]["state"] == "unknown"
    short = [eta.QueuedOrder(1, [eta.Row(1, 100, {})], route=ASSEMBLY_AND_VTK)]
    answer = eta.estimate_queue(w, short, date(2026, 10, 5))[1]
    assert answer["state"] == "estimate"
    assert [s["stage"] for s in answer["stages"]] == ["assembled", "testing"]


def test_done_on_a_short_route_names_its_last_stage():
    queue = [eta.QueuedOrder(1, [eta.Row(1, 5, {"assembled": 5})])]
    full = eta.estimate_queue(_every_stage(60.0), queue, date(2026, 10, 5))[1]
    assert full["state"] == "estimate"
    alone = [eta.QueuedOrder(1, [eta.Row(1, 5, {"assembled": 5})], route=ASSEMBLY_ONLY)]
    short = eta.estimate_queue(_every_stage(60.0), alone, date(2026, 10, 5))[1]
    assert short["state"] == "done"
    assert short["last"] == "assembled"
    done_full = eta.estimate_queue(
        _every_stage(60.0), [eta.QueuedOrder(1, [eta.Row(1, 5, {"ready": 5})])], date(2026, 10, 5)
    )[1]
    assert "last" not in done_full


# --- «ЗВ-3»: packing, the fifth route stage ---

ALL_FIVE = Route(packing=True)
PACKING_ALONE = Route(assembly=False, welding=False, soldering=False, testing=False, packing=True)
VTK_AND_PACKING = Route(assembly=False, welding=False, soldering=False, testing=True, packing=True)


def test_the_default_route_is_still_the_four_and_full():
    assert Route() == FULL_ROUTE
    assert FULL_ROUTE.packing is False
    assert FULL_ROUTE.is_full is True
    assert FULL_ROUTE.last == "ready"
    assert Route.through(None) == FULL_ROUTE
    assert Route.through("ready") == FULL_ROUTE
    # Unticked packing still demands «ВТК» before a pack is packed.
    assert FULL_ROUTE.required("packing") == "ready"


def test_all_five_ticked_packing_is_last_and_the_route_is_not_full():
    counts = {"soldered": 1, "ready": 2, "packed": 3}
    assert ALL_FIVE.last == "packed"
    assert ALL_FIVE.is_full is False
    assert ALL_FIVE.required("packing") == "ready"
    assert ALL_FIVE.done(counts) == 3
    assert ALL_FIVE.pack_share("ready") == 0.8
    assert ALL_FIVE.pack_share("packed") == 1.0
    assert ALL_FIVE.words() == "Збірка · Зварювання · Паяння · ВТК · Пакування"
    assert ALL_FIVE.unscanned_words() == ""
    assert Route.through("packed") == ALL_FIVE


def test_packing_alone_takes_any_pack_and_reads_done_by_it():
    assert PACKING_ALONE.last == "packed"
    assert PACKING_ALONE.required("packing") is None
    assert PACKING_ALONE.required("testing") is None
    assert PACKING_ALONE.pack_share("ready") == 0.0
    assert PACKING_ALONE.pack_share("packed") == 1.0
    assert PACKING_ALONE.done({"ready": 4, "packed": 1}) == 1
    assert PACKING_ALONE.unscanned_words() == "Збірка · Зварювання · Паяння · ВТК"


def test_vtk_and_packing_halves_a_checked_pack():
    assert VTK_AND_PACKING.required("packing") == "ready"
    assert VTK_AND_PACKING.required("testing") is None
    assert VTK_AND_PACKING.pack_share("soldered") == 0.0
    assert VTK_AND_PACKING.pack_share("ready") == 0.5
    assert VTK_AND_PACKING.pack_share("packed") == 1.0


def test_the_flags_carry_the_fifth_tick_and_an_old_body_reads_it_unticked():
    assert ALL_FIVE.flags()["packing"] is True
    assert Route.from_flags(FULL_ROUTE.flags()) == FULL_ROUTE
    old = {"assembly": True, "welding": True, "soldering": True, "testing": True}
    assert Route.from_flags(old) == FULL_ROUTE
    with pytest.raises(ValueError):
        Route(assembly=False, welding=False, soldering=False, testing=False, packing=False)


def test_the_bar_on_five_stages_puts_a_checked_pack_at_80_percent():
    rows = [(10, {"ready": 10})]
    assert eta.weighted_percent(rows, FULL_ROUTE) == 100.0
    assert eta.weighted_percent(rows, ALL_FIVE) == 80.0
    assert eta.weighted_percent([(10, {"packed": 10})], ALL_FIVE) == 100.0
    assert eta.weighted_percent([(10, {"packed": 5, "ready": 5})], PACKING_ALONE) == 50.0


def test_the_bar_draws_the_packed_part_ticked_or_not():
    full = eta.stage_bar(eta.passed({"ready": 6, "packed": 4}), 10, FULL_ROUTE)
    assert full.done == 10 and full.packed == 4
    five = eta.stage_bar(eta.passed({"ready": 6, "packed": 4}), 10, ALL_FIVE)
    assert five.done == 4 and five.packed == 4
    assert five.view()["waiting"][0] == {"stage": "ready", "next": "packed", "packs": 6}
    assert five.view()["packed"] == 4
    assert (five + five).packed == 8
    nothing = eta.stage_bar(eta.passed({"ready": 3}), 10, FULL_ROUTE)
    assert nothing.packed == 0


def test_the_date_is_unknown_naming_packing_until_it_has_intervals():
    w = _every_stage(60.0)
    del w.days_worked["packed"]
    del w.stage_seconds["packed"]
    queue = [eta.QueuedOrder(1, [eta.Row(1, 10, {"ready": 10})])]
    # Unticked: «ВТК» is done, the order is done -- packing is not waited for.
    assert eta.estimate_queue(w, queue, date(2026, 10, 5))[1]["state"] == "done"
    five = [eta.QueuedOrder(1, [eta.Row(1, 10, {"ready": 10})], route=ALL_FIVE)]
    answer = eta.estimate_queue(w, five, date(2026, 10, 5))[1]
    assert answer["state"] == "unknown"
    assert answer["unknown_stage"] == "packed"
    # The per-article minutes name packing only while it is ticked.
    assert "packed" in answer["articles"][0]["stages"]
    full = eta.estimate_queue(w, [eta.QueuedOrder(1, [eta.Row(1, 10, {})])], date(2026, 10, 5))
    assert set(full[1]["articles"][0]["stages"]) == set(eta.WORK_STAGES)


def test_the_date_walks_packing_when_it_is_ticked_and_timed():
    queue = [eta.QueuedOrder(1, [eta.Row(1, 10, {"ready": 10})], route=ALL_FIVE)]
    answer = eta.estimate_queue(_every_stage(60.0), queue, date(2026, 10, 5))[1]
    assert answer["state"] == "estimate"
    assert [s["stage"] for s in answer["stages"]] == ["packed"]
    done = eta.estimate_queue(
        _every_stage(60.0),
        [eta.QueuedOrder(1, [eta.Row(1, 10, {"packed": 10})], route=ALL_FIVE)],
        date(2026, 10, 5),
    )[1]
    assert done == {"state": "done", "articles": done["articles"], "last": "packed"}
