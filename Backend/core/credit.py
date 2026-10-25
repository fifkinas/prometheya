"""Whose a pack is once it came back: the net credit rule («КЯ-3», 25.10.2026).

The owner (25.10.2026):
«выставить, что эта батарея была браком и переделывал её другой человек — тому человеку +батарея, а этому ноль».
Until this rule a
defect was charged to the person who made it («П-5») and subtracted from
nobody's count, and the redo on the next pass counted for nobody, because the
norm read pass 1 only. This module is the one place that decides what a pack
is worth to each person who touched it; the norm (`services/norms_service`),
the period figures (`services/productivity`), the phone
(`services/self_production`) and the people board (`services/production_reads`)
all read its lines and none of them keeps a rule of its own. It does no I/O:
`services/credit_reads` loads the packs' histories and hands them over.

The rule, per person, per task, per Kyiv day:

    net = first scans of the stage
        + redos: a pass-N scan of stage S when the pack's pass N−1 carried a
          defect charged at S
        − the defects charged to this person at S, on the day each was FOUND

* **A first scan** (+1) is the pack's first scan of that stage on any pass.
  In the ordinary run that is pass 1. On a later pass it is a stage the pack
  never reached before — a welding defect marked at a desk before the pack
  ever saw the soldering table makes the pass-2 soldering the pack's first.
* **A pass-through** (0) is a pass-N scan of a stage the pack already went
  through and nobody found at fault. The pack was counted for that stage the
  first time, and counting it again pays one pack twice.
* **A redo** (+1) is the faulty stage done again: a pass-N scan of S when a
  defect on pass N−1 named S. Whoever redoes it is credited, the original
  maker included, and it is credited even when the faulty scan was bound to
  nobody — the redo is real work on a real pack.
* **A debit** (−1) is charged as «П-5» charges a defect (`charged_scan`):
  welding and soldering to whoever scanned that stage on the defect's own
  pass, assembly to the latest assembly at or before it (a rework never
  re-assembles a pack). Once per pack, pass and stage — a retest that fails
  the same pack again on the same pass is the same fault. It lands on the day
  the defect was FOUND, not on the day of the work: the day the person is told
  is the day it costs, and a day already closed is never reopened by a later
  discovery. A day can therefore net below zero.
* **«ВТК» or no stage** charges nobody, and its redo counts for nobody: the
  tester could not say where the fault came from, and a guess would charge
  somebody for it. The pass after it is pass-throughs.
* **Testing** counts every verdict given at a table, on every pass — a retest
  after a rework is the tester's work again. A desk decision (the panel's
  «Позначити брак»: `manual`, no table) and a defect found at a production
  table («КЯ-1», source `found`) are judgements about a pack, not «ВТК» work,
  and count as testing for nobody; the defect they record is charged as any
  other.

A scan credited to nobody (no binding) is nobody's +1, and a debit whose
faulty scan was credited to nobody is nobody's −1.

The owner's scenario (`tests/test_credit.py`, by name):

    step                                        P1        P2               S1
    pass 1: P1 welds                            weld +1
    pass 1: S1 solders                                                     solder +1
    the tester: defect «Зварювання» (found)     weld −1
    rework, pass 2: P2 welds                              weld +1 (redo)
    pass 2: P2 solders                                    solder 0
    net                                         0         weld 1           solder 1

P2's soldering is a pass-through: the pack was soldered on pass 1, and the
fault was not there. Had the pack been marked defective before the soldering
table, pass 2's soldering would have been its first, and P2's +1.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from core.defects import producer_stage
from core.norms import Task

# The three stages that build a pack, and the task each one is.
WORK_STAGE_TASK: dict[str, Task] = {
    "assembled": "assembly",
    "welded": "welding",
    "soldered": "soldering",
}
VERDICTS: tuple[str, ...] = ("tested_ok", "tested_defect")
CREDIT_STAGES: tuple[str, ...] = (*WORK_STAGE_TASK, *VERDICTS)

# «КЯ-1»: a defect a worker found at a production table. It is the finder's
# judgement about somebody else's work, not a verdict of «ВТК».
FOUND_SOURCE = "found"

CreditKind = Literal["scan", "redo", "debit"]


@dataclass(frozen=True, slots=True)
class PackEvent:
    """One recorded step of one pack, as the rule reads it."""

    event_id: int
    unit_id: int
    battery_id: int
    stage: str
    pass_no: int
    worker_id: int | None
    specialization_code: str | None
    scanned_at: datetime
    source: str = "station"
    workplace_id: int | None = None
    defect_stage: str | None = None


@dataclass(frozen=True, slots=True)
class CreditLine:
    """One +1 or −1 for one person at one task.

    `at` is when it lands: the scan's time, or for a debit when the defect was
    found. `event_id` is the scan, or for a debit the defect event. A debit's
    `specialization_code` is the faulty scan's post snapshot and `made_at` that
    scan's time — the post the unit was paid under is the post it is taken
    back under.
    """

    worker_id: int
    task: Task
    kind: CreditKind
    delta: int
    unit_id: int
    battery_id: int
    event_id: int
    at: datetime
    pass_no: int
    specialization_code: str | None
    made_at: datetime | None = None


def counts_as_verdict(event: PackEvent) -> bool:
    """A verdict given at a table: neither a desk decision nor a defect found in production."""
    if event.source == FOUND_SOURCE:
        return False
    return event.source != "manual" or event.workplace_id is not None


def _ordered(history: Iterable[PackEvent]) -> list[PackEvent]:
    return sorted(history, key=lambda event: (event.scanned_at, event.event_id))


def charged_scan(history: Sequence[PackEvent], pass_no: int, stage: str) -> PackEvent | None:
    """The scan a defect on `pass_no` naming `stage` is charged to («П-5»).

    Welding and soldering match the SAME pass: a reworked pack is welded
    again, and whoever welded it the second time answers for a fault found
    after it. Assembly matches the latest assembly at or before the defect's
    pass. None when the pack has no such scan.
    """
    found: PackEvent | None = None
    for event in _ordered(history):
        if event.stage != stage:
            continue
        if stage == "assembled":
            if event.pass_no <= pass_no:
                found = event
        elif event.pass_no == pass_no:
            found = event
    return found


@dataclass(frozen=True, slots=True)
class Charge:
    """One −1 a defect costs: the defect, the stage it names, the scan it lands on."""

    defect: PackEvent
    stage: str
    maker: PackEvent | None


def _charges(ordered: Sequence[PackEvent]) -> tuple[list[Charge], dict[int, set[str]]]:
    """Every charge in one pack's ordered history, and the stages each pass was charged at.

    The first defect per pass and named stage charges `charged_scan`; a second
    defect naming the same stage on the same pass charges nobody again.
    """
    charges: list[Charge] = []
    charged: dict[int, set[str]] = defaultdict(set)
    for event in ordered:
        if event.stage != "tested_defect":
            continue
        stage = producer_stage(event.defect_stage)
        if stage is None or stage in charged[event.pass_no]:
            continue
        charged[event.pass_no].add(stage)
        charges.append(Charge(event, stage, charged_scan(ordered, event.pass_no, stage)))
    return charges, charged


def debit_times(history: Iterable[PackEvent], event_id: int) -> list[datetime]:
    """When each −1 charged to this one scan lands: the find times of its defects.

    A correction that moves the scan to somebody else («КЯ-4») moves these
    debits with it, so it must know every day it changes, not only the scan's.
    """
    charges, _ = _charges(_ordered(history))
    return [c.defect.scanned_at for c in charges if c.maker and c.maker.event_id == event_id]


def pack_lines(history: Iterable[PackEvent]) -> list[CreditLine]:
    """Every line one pack's whole history earns, whatever the day, in the order they land."""
    ordered = _ordered(history)
    lines: list[CreditLine] = []

    # The stages each pass was found at fault at, and the −1 each first charge costs.
    charges, charged = _charges(ordered)
    for charge in charges:
        event, stage, maker = charge.defect, charge.stage, charge.maker
        if maker is None or maker.worker_id is None:
            continue
        lines.append(
            CreditLine(
                worker_id=maker.worker_id,
                task=WORK_STAGE_TASK[stage],
                kind="debit",
                delta=-1,
                unit_id=event.unit_id,
                battery_id=event.battery_id,
                event_id=event.event_id,
                at=event.scanned_at,
                pass_no=event.pass_no,
                specialization_code=maker.specialization_code,
                made_at=maker.scanned_at,
            )
        )

    first_pass: dict[str, int] = {}
    for event in ordered:
        if event.stage in WORK_STAGE_TASK:
            first_pass[event.stage] = min(first_pass.get(event.stage, event.pass_no), event.pass_no)

    for event in ordered:
        if event.worker_id is None:
            continue
        kind: CreditKind
        if event.stage in WORK_STAGE_TASK:
            task = WORK_STAGE_TASK[event.stage]
            if event.pass_no == first_pass[event.stage]:
                kind = "scan"
            elif event.stage in charged.get(event.pass_no - 1, set()):
                kind = "redo"
            else:
                continue
        elif event.stage in VERDICTS and counts_as_verdict(event):
            task, kind = "testing", "scan"
        else:
            continue
        lines.append(
            CreditLine(
                worker_id=event.worker_id,
                task=task,
                kind=kind,
                delta=1,
                unit_id=event.unit_id,
                battery_id=event.battery_id,
                event_id=event.event_id,
                at=event.scanned_at,
                pass_no=event.pass_no,
                specialization_code=event.specialization_code,
            )
        )
    return sorted(lines, key=lambda line: (line.at, line.event_id, line.delta))


def credit_lines(
    histories: Iterable[Iterable[PackEvent]], start: datetime, end: datetime
) -> list[CreditLine]:
    """The lines of every pack that land in the half-open window `[start, end)`."""
    out = [line for history in histories for line in pack_lines(history) if start <= line.at < end]
    return sorted(out, key=lambda line: (line.at, line.event_id, line.delta))


def net_by_task(lines: Iterable[CreditLine]) -> dict[int, dict[Task, int]]:
    """worker → task → the net count of those lines."""
    out: dict[int, dict[Task, int]] = defaultdict(lambda: defaultdict(int))
    for line in lines:
        out[line.worker_id][line.task] += line.delta
    return out
