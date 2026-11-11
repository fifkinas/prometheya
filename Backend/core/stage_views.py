"""What each production stage sees of a battery model («Р-25g-c»): data and pure functions.

A welder needs the nickel strip and the cells, a solderer the solder points,
the balancer and the wires; the rest of the pack is in the way. So every
station kind has a view of the model: each of the nine layers is `shown`, a
`ghost` (drawn at 25 %, never answers a touch) or `hidden`.

The defaults live here, in code — one table, the same for every battery. A
card may override single layers from «Налаштування моделі»; the table
`catalog_stage_views` keeps only those differences (sparse), so a default
changed here later reaches every layer a card never touched. The stamp writes
the EFFECTIVE view of all four stages into the file's root
`extras.stage_views`, and the station opens the model in its own stage's view.

No I/O here: the service loads the rows, this module overlays them.
"""

from collections.abc import Mapping
from typing import Any

from core.battery_layers import LAYERS
from core.defects import QC_STAGE
from database.models import TaskType

# The four station kinds, in the order the plant works. A test holds this
# equal to `canvas_service.STATION_KINDS`.
STAGES: tuple[str, ...] = ("assembly", "welding", "soldering", "testing")

STATES: tuple[str, ...] = ("shown", "ghost", "hidden")

LAYER_CODES: tuple[str, ...] = tuple(layer.code for layer in LAYERS)

# The stage's name on every screen: the production phases are `TaskType`'s
# values («Збірка», «Зварювання», «Паяння») and the inspection bench is
# «ВТК» — the same words the defect stages print, derived from the same
# constants rather than written a second time.
STAGE_LABELS: Mapping[str, str] = {
    "assembly": TaskType.ASSEMBLY.value,
    "welding": TaskType.WELDING.value,
    "soldering": TaskType.SOLDERING.value,
    "testing": QC_STAGE,
}

# The state in the journal line: «Комірки фоном → показано».
STATE_WORDS: Mapping[str, str] = {"shown": "показано", "ghost": "фоном", "hidden": "сховано"}


def _view(
    shown: tuple[str, ...], ghost: tuple[str, ...], hidden: tuple[str, ...]
) -> dict[str, str]:
    """One stage's nine layers, in the order written — what this stage works on first.

    The order is kept on purpose: the stamp writes each view in it, JSON keeps
    it, and the station's legend lists the shown layers in it (soldering:
    solder, balancer, power, weld strip), not in the viewer's cells-first
    column order.
    """
    view = dict.fromkeys(shown, "shown")
    view.update(dict.fromkeys(ghost, "ghost"))
    view.update(dict.fromkeys(hidden, "hidden"))
    return view


# Approved 11.11.2026 (plan P-101). «Корпус» and «Інше» are ghosts at the
# three working stages; «ВТК» looks at the whole product.
DEFAULTS: Mapping[str, Mapping[str, str]] = {
    "assembly": _view(
        shown=("cells", "holder", "insulation"),
        ghost=("shell", "other"),
        hidden=("weld_strip", "balancer", "power", "solder"),
    ),
    "welding": _view(
        shown=("weld_strip", "cells"),
        ghost=("holder", "insulation", "shell", "other"),
        hidden=("balancer", "power", "solder"),
    ),
    "soldering": _view(
        shown=("solder", "balancer", "power", "weld_strip"),
        ghost=("cells", "holder", "shell", "other"),
        hidden=("insulation",),
    ),
    "testing": _view(shown=LAYER_CODES, ghost=(), hidden=()),
}


def effective_view(stage: str, saved: Mapping[str, Any] | None) -> dict[str, str]:
    """One stage's view: the default, overlaid layer by layer with the card's saved differences.

    An unknown layer code or state in a saved row is ignored, never an error:
    this runs at stamp time, and a stamp is not where a bad row should stop a
    model from reaching the tables (the schema's CHECK refuses one anyway).
    """
    view = dict(DEFAULTS[stage])
    for code, state in (saved or {}).items():
        if code in view and state in STATES:
            view[code] = state
    return view


def effective(saved: Mapping[str, Mapping[str, Any]] | None) -> dict[str, dict[str, str]]:
    """All four stages' effective views, stages in `STAGES` order.

    `saved` is the card's rows (stage → layer code → state); a stage that is
    not one of the four is ignored like any other junk.
    """
    saved = saved or {}
    return {stage: effective_view(stage, saved.get(stage)) for stage in STAGES}


def difference(stage: str, view: Mapping[str, str]) -> dict[str, str]:
    """What a full view stores: only the layers that differ from the default, `LAYERS` order."""
    default = DEFAULTS[stage]
    return {code: view[code] for code in LAYER_CODES if view[code] != default[code]}


def changed_layers(
    before: Mapping[str, str], after: Mapping[str, str]
) -> list[tuple[str, str, str]]:
    """The layers whose state moved, in `LAYERS` order: (code, was, now)."""
    return [
        (code, before[code], after[code]) for code in LAYER_CODES if before[code] != after[code]
    ]


def clean_on_file(raw: Any) -> dict[str, dict[str, str]] | None:
    """The views a stored file carries, as the station would read them — None when none.

    Only the known stages, codes and states pass; a file stamped before
    «Р-25g-c» has no key, and the station shows the whole product for it.
    """
    if not isinstance(raw, dict):
        return None
    views: dict[str, dict[str, str]] = {}
    for stage, view in raw.items():
        if stage not in STAGES or not isinstance(view, dict):
            continue
        views[stage] = {
            str(code): str(state)
            for code, state in view.items()
            if code in LAYER_CODES and state in STATES
        }
    return views
