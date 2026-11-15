"""«Етапи зі сканером»: which stages the plant scans, and what follows from it («ЗВ-0a»).

The owner, 12.11.2026: while there are not enough scanners for every bench,
packs may be scanned at one stage only -- the holders, or the packers -- and an
order must still ship. One plant setting says where packs are scanned (the
**route**: the ticked stages, at least one), and three things follow it:

- **What a table requires** (`Route.required`): the highest ticked stage below
  the table's own. Nothing ticked below it -- the pack may come straight from
  `printed`. An unticked stage may still be scanned: the table works, the event
  is written and the person is credited; nobody requires it.
- **When a pack is done for its order** (`Route.done`): its rank reaches the
  last ticked stage. An order ships when every article has that many.
- **The bar** (`Route.pack_share`): the ticked stages a pack has passed over
  the ticked stages. All four ticked is the old 0.25 / 0.5 / 0.75 / 1.0.

**Packing, the fifth tick** («ЗВ-3», P-127 §1, 15.11.2026). `packed` is a unit
stage after `ready`, scanned at a `packing` table. Unticked -- the default, so
a deploy changes nothing -- it is only a number on the order. Ticked, it is
the last stage by position, and every rule above follows it with no special
case: what a table requires, readiness, the share, the date and the shelf.

Pure: no database, no clock, no SQLAlchemy. Everything that asks «ready for
the order?» asks this module; no other file decides it.

The words are the product's own, kept here so the backend has one vocabulary:
the table kinds are `TaskType`'s values plus «ВТК» (`core.defects.QC_STAGE`),
and the unit stages are the panel's (`features/production/stageLabels.ts`).
`tests/test_route.py` holds both against their sources.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

# The line in its order. `ready` is the testing table's «Готово».
STAGE_RANK: dict[str, int] = {
    "printed": 0,
    "assembled": 1,
    "welded": 2,
    "soldered": 3,
    "ready": 4,
    "packed": 5,
}

# The kind of table → the stage a scan there records (testing: `ready`, or
# `defect` on a failed verdict, which passes nothing; packing: `packed`).
KIND_STAGE: dict[str, str] = {
    "assembly": "assembled",
    "welding": "welded",
    "soldering": "soldered",
    "testing": "ready",
    "packing": "packed",
}
KINDS: tuple[str, ...] = tuple(KIND_STAGE)
# The four stages that build and check a pack -- the line as «ЗВ-0a» found it.
# Packing comes after them and is off by default, so «today's route» and «the
# stages nobody scans» are counted over these four (`Route.is_full`).
WORK_KINDS: tuple[str, ...] = ("assembly", "welding", "soldering", "testing")
STAGE_KIND: dict[str, str] = {stage: kind for kind, stage in KIND_STAGE.items()}

# The stage names `production_orders.shipped_stage` may hold.
ROUTE_STAGES: tuple[str, ...] = tuple(KIND_STAGE.values())

# The word for a kind of table, and so for the stage it scans (the ship
# sentence names "ВТК"). `TaskType.ASSEMBLY/WELDING/SOLDERING` and `QC_STAGE`;
# «Пакування» is the panel's word for the packing table (`stageLabels.ts`).
KIND_WORDS: dict[str, str] = {
    "assembly": "Збірка",
    "welding": "Зварювання",
    "soldering": "Паяння",
    "testing": "ВТК",
    "packing": "Пакування",
}

# The word for where a pack stands -- «зараз він «Спаяно»».
UNIT_STAGE_WORDS: dict[str, str] = {
    "printed": "Надруковано",
    "assembled": "Зібрано",
    "welded": "Зварено",
    "soldered": "Спаяно",
    "ready": "Готово",
    "packed": "Упаковано",
    "defect": "Брак",
    "scrapped": "Списано",
    "discarded": "Викинуто",
}

# What joins the stage words in a sentence: «Збірка · ВТК».
WORD_JOIN = " · "


def stage_word(stage: str) -> str:
    """The word of a route stage («ВТК» for `ready`); the code itself for an unknown one."""
    kind = STAGE_KIND.get(stage)
    return KIND_WORDS[kind] if kind is not None else stage


@dataclass(frozen=True)
class Route:
    """The ticked stages, one boolean a kind of table. At least one is ticked.

    Packing defaults to unticked: `Route()` is today's four, the route every
    older caller and the frozen table of «ЗВ-0a» read.
    """

    assembly: bool = True
    welding: bool = True
    soldering: bool = True
    testing: bool = True
    packing: bool = False

    def __post_init__(self) -> None:
        if not any(self.flags().values()):
            raise ValueError("a route needs at least one ticked stage")

    @classmethod
    def from_flags(cls, flags: Mapping[str, bool]) -> Route:
        return cls(**{kind: bool(flags.get(kind, False)) for kind in KINDS})

    @classmethod
    def through(cls, last: str | None) -> Route:
        """Every stage up to `last` -- how a shipped order is read after the route moved.

        The order keeps only the stage it shipped by (`shipped_stage`); NULL is
        an order shipped before the setting existed, through «ВТК». An order
        shipped by `packed` is read through all five.
        """
        rank = STAGE_RANK.get(last or "ready", STAGE_RANK["ready"])
        return cls.from_flags({kind: STAGE_RANK[KIND_STAGE[kind]] <= rank for kind in KINDS})

    def flags(self) -> dict[str, bool]:
        return {
            "assembly": self.assembly,
            "welding": self.welding,
            "soldering": self.soldering,
            "testing": self.testing,
            "packing": self.packing,
        }

    @property
    def kinds(self) -> tuple[str, ...]:
        """The ticked kinds, in the line's order."""
        return tuple(kind for kind, on in self.flags().items() if on)

    @property
    def stages(self) -> tuple[str, ...]:
        """The ticked stages, in the line's order."""
        return tuple(KIND_STAGE[kind] for kind in self.kinds)

    @property
    def is_full(self) -> bool:
        """Today's four, exactly: the route under which the page draws no route line.

        Packing counts against it (ZV-3, with card V-117): with the fifth
        tick an order is ready by the packing stage, and the route line under
        the bar is the one place that says so. Unticked packing never makes
        a route short.
        """
        return all(self.flags()[kind] for kind in WORK_KINDS) and not self.packing

    @property
    def last(self) -> str:
        """The highest-ranked ticked stage: a pack past it is done for its order."""
        return self.stages[-1]

    def required(self, kind: str) -> str | None:
        """The highest ticked stage below this kind's own; None when the pack may be `printed`."""
        own = STAGE_RANK[KIND_STAGE[kind]]
        below = [stage for stage in self.stages if STAGE_RANK[stage] < own]
        return below[-1] if below else None

    def is_done(self, stage: str) -> bool:
        """A live pack at `stage` has passed the last ticked stage (`defect` and the rest never)."""
        rank = STAGE_RANK.get(stage)
        return rank is not None and rank >= STAGE_RANK[self.last]

    def done(self, counts: Mapping[str, int]) -> int:
        """Packs of one row done for the order, from its stage → packs counts."""
        return sum(n for stage, n in counts.items() if self.is_done(stage))

    def passed_count(self, stage: str) -> int:
        """How many ticked stages a pack at `stage` has passed (`defect`: none)."""
        rank = STAGE_RANK.get(stage)
        if rank is None:
            return 0
        return sum(1 for ticked in self.stages if STAGE_RANK[ticked] <= rank)

    def pack_share(self, stage: str) -> float:
        """The part of a pack the bar counts for it: passed ticked stages ÷ ticked stages."""
        return self.passed_count(stage) / len(self.stages)

    def words(self) -> str:
        """The ticked stages in the product's words: «Збірка · ВТК»."""
        return WORD_JOIN.join(KIND_WORDS[kind] for kind in self.kinds)

    def unscanned_words(self) -> str:
        """The work stages nobody scans, in the same words; empty with all four ticked («ЗВ-2a»).

        Over the four work stages only (`WORK_KINDS`): packing is unticked on
        most routes, and «не скануємо: … Пакування» under every order would
        be noise about a stage that is not part of today's line.
        """
        return WORD_JOIN.join(KIND_WORDS[kind] for kind in WORK_KINDS if kind not in self.kinds)

    def view(self) -> dict[str, bool]:
        """The five flags as the panel reads them."""
        return self.flags()


FULL_ROUTE = Route()
