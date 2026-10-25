"""The net credit rule on hand-built pack histories («КЯ-3», 25.10.2026).

The symptom it ends: a welding defect found at «ВТК» was charged to the welder
on the board («П-5») and taken off nobody's count, the pass-2 weld that fixed
it counted for nobody (the norm read pass 1 only), so the man who redid the
pack worked for free and the man who spoiled it was paid for it. The owner:
the redoer gets the pack, the maker gets nothing for it.

Each scenario the brief names is one test, by name. No database: the rule is
pure, and `tests/test_credit_reads.py` proves the loader hands it the right
rows.
"""

from datetime import datetime, timedelta

from core.credit import (
    CreditLine,
    PackEvent,
    charged_scan,
    credit_lines,
    debit_times,
    net_by_task,
    pack_lines,
)
from core.norms import UnitTick, over_norm_units
from core.timeutils import KYIV_TZ

P1, P2, S1, TESTER, FOREMAN = 1, 2, 3, 4, 5
DAY1 = datetime(2026, 10, 20, 8, 0, tzinfo=KYIV_TZ)
DAY2 = DAY1 + timedelta(days=1)
DAY3 = DAY1 + timedelta(days=2)


class Pack:
    """One pack's history, written step by step the way the floor records it."""

    def __init__(self, unit_id: int = 100, battery_id: int = 7) -> None:
        self.unit_id = unit_id
        self.battery_id = battery_id
        self.events: list[PackEvent] = []

    def step(
        self,
        stage: str,
        worker_id: int | None,
        at: datetime,
        pass_no: int = 1,
        *,
        source: str = "station",
        workplace_id: int | None = 9,
        defect_stage: str | None = None,
        spec: str | None = "post_x",
    ) -> "Pack":
        self.events.append(
            PackEvent(
                event_id=len(self.events) + 1 + self.unit_id * 100,
                unit_id=self.unit_id,
                battery_id=self.battery_id,
                stage=stage,
                pass_no=pass_no,
                worker_id=worker_id,
                specialization_code=spec,
                scanned_at=at,
                source=source,
                workplace_id=workplace_id,
                defect_stage=defect_stage,
            )
        )
        return self


def whole(lines: list[CreditLine]) -> dict[int, dict[str, int]]:
    return {worker: dict(tasks) for worker, tasks in net_by_task(lines).items()}


def day(lines: list[CreditLine], start: datetime) -> list[CreditLine]:
    return [line for line in lines if start <= line.at < start + timedelta(days=1)]


def the_owners_pack(*, soldered_on_pass_1: bool = True) -> Pack:
    """P1 welds, S1 solders, «ВТК» finds a welding fault, P2 rewelds and solders pass 2."""
    pack = Pack()
    pack.step("assembled", 10, DAY1)
    pack.step("welded", P1, DAY1 + timedelta(minutes=10))
    if soldered_on_pass_1:
        pack.step("soldered", S1, DAY1 + timedelta(minutes=20))
        pack.step("tested_defect", TESTER, DAY1 + timedelta(minutes=30), defect_stage="Зварювання")
    else:
        # Marked at a desk before the pack ever reached the soldering table.
        pack.step(
            "tested_defect",
            FOREMAN,
            DAY1 + timedelta(minutes=15),
            source="manual",
            workplace_id=None,
            defect_stage="Зварювання",
        )
    pack.step("welded", P2, DAY1 + timedelta(hours=2), pass_no=2)
    pack.step("soldered", P2, DAY1 + timedelta(hours=2, minutes=10), pass_no=2)
    return pack


def test_the_owners_scenario_the_maker_nets_zero_and_the_redoer_gets_the_pack():
    lines = pack_lines(the_owners_pack().events)

    net = whole(lines)

    assert net[P1] == {"welding": 0}
    kinds = {(line.worker_id, line.task, line.kind, line.delta) for line in lines}
    assert (P1, "welding", "scan", 1) in kinds
    assert (P1, "welding", "debit", -1) in kinds
    assert (P2, "welding", "redo", 1) in kinds


def test_the_redoers_pass_2_soldering_is_a_pass_through_when_pass_1_was_soldered():
    net = whole(pack_lines(the_owners_pack().events))

    assert net[P2] == {"welding": 1}


def test_the_pass_1_solderer_keeps_his_pack():
    net = whole(pack_lines(the_owners_pack().events))

    assert net[S1] == {"soldering": 1}


def test_pass_2_soldering_is_the_packs_first_when_pass_1_never_reached_soldering():
    net = whole(pack_lines(the_owners_pack(soldered_on_pass_1=False).events))

    assert net[P2] == {"welding": 1, "soldering": 1}
    assert net[P1] == {"welding": 0}


def test_the_same_person_redoing_his_own_defect_nets_one_over_two_days():
    pack = Pack()
    pack.step("welded", P1, DAY1)
    pack.step("soldered", S1, DAY1 + timedelta(minutes=10))
    pack.step("tested_defect", TESTER, DAY2, defect_stage="Зварювання")
    pack.step("welded", P1, DAY2 + timedelta(hours=1), pass_no=2)
    lines = pack_lines(pack.events)

    first, second = day(lines, DAY1), day(lines, DAY2)

    assert [(line.kind, line.delta) for line in first if line.worker_id == P1] == [("scan", 1)]
    assert [(line.kind, line.delta) for line in second if line.worker_id == P1] == [
        ("debit", -1),
        ("redo", 1),
    ]
    assert whole(lines)[P1] == {"welding": 1}


def test_a_defect_at_vtk_charges_nobody_and_its_redo_counts_for_nobody():
    pack = Pack()
    pack.step("welded", P1, DAY1)
    pack.step("soldered", S1, DAY1 + timedelta(minutes=10))
    pack.step("tested_defect", TESTER, DAY1 + timedelta(minutes=20), defect_stage="ВТК")
    pack.step("welded", P2, DAY1 + timedelta(hours=1), pass_no=2)
    pack.step("soldered", P2, DAY1 + timedelta(hours=1, minutes=5), pass_no=2)

    net = whole(pack_lines(pack.events))

    assert net[P1] == {"welding": 1}
    assert net[S1] == {"soldering": 1}
    assert P2 not in net
    assert all(line.kind != "debit" for line in pack_lines(pack.events))


def test_a_defect_without_a_stage_charges_nobody_and_its_redo_counts_for_nobody():
    pack = Pack()
    pack.step("welded", P1, DAY1)
    pack.step("tested_defect", TESTER, DAY1 + timedelta(minutes=20), defect_stage=None)
    pack.step("welded", P2, DAY1 + timedelta(hours=1), pass_no=2)

    net = whole(pack_lines(pack.events))

    assert net[P1] == {"welding": 1}
    assert P2 not in net


def test_the_minus_one_lands_on_the_day_the_defect_was_found():
    pack = Pack()
    pack.step("welded", P1, DAY1)
    pack.step("soldered", S1, DAY1 + timedelta(minutes=10))
    pack.step("tested_defect", TESTER, DAY3, defect_stage="Зварювання")
    lines = pack_lines(pack.events)

    on = {
        d: [(line.kind, line.delta) for line in day(lines, d) if line.worker_id == P1]
        for d in (DAY1, DAY2, DAY3)
    }

    assert on[DAY1] == [("scan", 1)]
    assert on[DAY2] == []
    assert on[DAY3] == [("debit", -1)]
    [debit] = [line for line in lines if line.kind == "debit"]
    assert debit.made_at == DAY1
    assert debit.at == DAY3


def test_the_window_keeps_only_the_lines_that_land_in_it():
    pack = Pack()
    pack.step("welded", P1, DAY1)
    pack.step("tested_defect", TESTER, DAY3, defect_stage="Зварювання")

    found_day = credit_lines([pack.events], DAY3 - timedelta(hours=8), DAY3 + timedelta(hours=16))

    # The weld of three days before stays on its own day; the verdict and
    # the charge land on the day of the verdict.
    assert [(line.worker_id, line.kind) for line in found_day] == [(P1, "debit"), (TESTER, "scan")]


def test_a_retest_that_fails_the_same_pass_again_is_one_fault():
    pack = Pack()
    pack.step("welded", P1, DAY1)
    pack.step("tested_defect", TESTER, DAY1 + timedelta(minutes=5), defect_stage="Зварювання")
    pack.step("tested_defect", TESTER, DAY1 + timedelta(minutes=9), defect_stage="Зварювання")

    lines = pack_lines(pack.events)

    assert [line.kind for line in lines if line.worker_id == P1] == ["scan", "debit"]
    # Both verdicts are the tester's work.
    assert whole(lines)[TESTER] == {"testing": 2}


def test_a_pass_through_weld_with_no_defect_behind_it_counts_zero():
    """A pack reopened with no welding fault on record is welded again for nothing new."""
    pack = Pack()
    pack.step("welded", P1, DAY1)
    pack.step("welded", P2, DAY1 + timedelta(hours=1), pass_no=2)

    assert whole(pack_lines(pack.events)) == {P1: {"welding": 1}}


def test_a_scan_bound_to_nobody_earns_nobody_and_a_fault_in_it_charges_nobody():
    pack = Pack()
    pack.step("welded", None, DAY1)
    pack.step("tested_defect", TESTER, DAY1 + timedelta(minutes=5), defect_stage="Зварювання")
    pack.step("welded", P2, DAY1 + timedelta(hours=1), pass_no=2)

    net = whole(pack_lines(pack.events))

    # The redo is real work on a real pack, whoever spoiled it.
    assert net[P2] == {"welding": 1}
    assert set(net) == {P2, TESTER}


def test_an_assembly_fault_is_charged_to_the_assembler_of_an_earlier_pass():
    """A rework never re-assembles a pack, so the first assembler stands behind pass 2."""
    pack = Pack()
    pack.step("assembled", P1, DAY1)
    pack.step("welded", P2, DAY1 + timedelta(minutes=5))
    pack.step("welded", P2, DAY1 + timedelta(hours=1), pass_no=2)
    pack.step("tested_defect", TESTER, DAY2, pass_no=2, defect_stage="Збірка")

    assert charged_scan(pack.events, 2, "assembled") == pack.events[0]
    assert whole(pack_lines(pack.events))[P1] == {"assembly": 0}


def test_a_desk_decision_and_a_found_defect_are_nobodys_testing_but_still_charge_the_maker():
    pack = Pack()
    pack.step("welded", P1, DAY1)
    pack.step(
        "tested_defect",
        FOREMAN,
        DAY1 + timedelta(minutes=5),
        source="manual",
        workplace_id=None,
        defect_stage="Зварювання",
    )
    other = Pack(unit_id=101)
    other.step("welded", P1, DAY1)
    other.step(
        "tested_defect",
        S1,
        DAY1 + timedelta(minutes=5),
        source="found",
        defect_stage="Зварювання",
    )

    net = whole([*pack_lines(pack.events), *pack_lines(other.events)])

    assert net == {P1: {"welding": 0}}


def test_a_retest_after_a_rework_is_the_testers_work_again():
    pack = Pack()
    pack.step("welded", P1, DAY1)
    pack.step("tested_defect", TESTER, DAY1 + timedelta(minutes=5), defect_stage="Зварювання")
    pack.step("welded", P2, DAY1 + timedelta(hours=1), pass_no=2)
    pack.step("tested_ok", TESTER, DAY1 + timedelta(hours=2), pass_no=2)

    assert whole(pack_lines(pack.events))[TESTER] == {"testing": 2}


def test_the_premium_walk_follows_the_net_count():
    """A unit taken back the same day is never paid as the tail of the walk."""
    norm = 10
    ticks = [UnitTick(7, "post_x", DAY1 + timedelta(minutes=i), norm) for i in range(12)]
    debit = UnitTick(7, "post_x", DAY1 + timedelta(hours=3), norm)

    # Twelve of ten: 120 %, the eleventh crosses 105 % — two units over.
    assert len(over_norm_units(ticks, 105)) == 2
    # One of them found faulty: eleven net, 110 %, one unit over.
    assert len(over_norm_units(ticks, 105, [debit])) == 1
    # Two found faulty: ten net, 100 %, nothing over.
    assert over_norm_units(ticks, 105, [debit, debit]) == []


def test_a_scans_debits_land_on_the_days_its_faults_were_found():
    """What «Зарахувати іншому» moves with a scan («КЯ-4»): one find time per charge."""
    pack = Pack()
    pack.step("assembled", P1, DAY1)
    pack.step("welded", P2, DAY1 + timedelta(minutes=5))
    pack.step("tested_defect", TESTER, DAY2, defect_stage="Збірка")
    pack.step("tested_defect", TESTER, DAY2 + timedelta(minutes=5), defect_stage="Збірка")
    pack.step("welded", P2, DAY2 + timedelta(hours=1), pass_no=2)
    pack.step("tested_defect", TESTER, DAY3, pass_no=2, defect_stage="Збірка")
    assembled, weld = pack.events[0], pack.events[1]

    # The retest on pass 1 charges nobody again; pass 2's fault falls on the
    # same assembly, since a rework never re-assembles.
    assert debit_times(pack.events, assembled.event_id) == [DAY2, DAY3]
    assert debit_times(pack.events, weld.event_id) == []
