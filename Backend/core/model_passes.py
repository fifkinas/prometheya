"""The seven gltf-transform passes the server runs on an uploaded export («Р-25»).

The same seven, in the same order and with the same arguments, as
`scripts/model-pipeline/prepare.sh` runs on a PC — that script is the measured
chain (145,808,700 B in, 4,605,292 B out, 05.09.2026), and the server is a
second place the measurement runs, not a second opinion about it. The header of
`prepare.sh` explains why each pass is there and why in this order; it is not
repeated here, so the two cannot drift into different reasons.

`tests/test_model_passes.py` parses `prepare.sh` and asserts these tuples equal
its `step` lines word for word, and that nothing in `BANNED` is in `PASSES`. A
change to the chain is therefore made in the script first, measured, and then
copied here — the test refuses the other order.

The version is pinned for the same reason the script pins it: the chain is a
measurement, and a CLI that resolved to whatever is newest would quietly stop
being the thing that was measured. The backend image installs exactly this
version («Р-25c»), and the worker writes it into every report.
"""

from __future__ import annotations

# The CLI the image installs and the report names. `prepare.sh:72` pins the
# same string; the test reads it from there.
CLI_PACKAGE = "@gltf-transform/cli"
CLI_VERSION = "4.5.0"

# (command, extra arguments) in run order. Each runs as
# `gltf-transform <command> <in> <out> <arguments…>`.
PASSES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("metalrough", ()),
    ("dedup", ()),
    ("prune", ()),
    ("resize", ("--width", "512", "--height", "512")),
    ("webp", ("--quality", "80")),
    ("weld", ()),
    ("quantize", ()),
)

# The commands `prepare.sh` forbids («WHAT MUST NEVER BE PUT IN THIS CHAIN»),
# each with the measured reason there. Five, as the script lists them.
BANNED: frozenset[str] = frozenset({"optimize", "instance", "join", "flatten", "palette"})

# What the panel says while a step runs: «Стискається: крок 4 з 7 — текстури 512».
STEP_LABELS_UK: dict[str, str] = {
    "metalrough": "матеріали",
    "dedup": "дублікати",
    "prune": "зайве",
    "resize": "текстури 512",
    "webp": "WebP",
    "weld": "вершини",
    "quantize": "квантування",
}
