"""The gltf-transform passes the server runs on an uploaded export («Р-25»).

Seven fixed passes and one conditional (`simplify`, «Р-25d»), in the same
order and with the same arguments as `scripts/model-pipeline/prepare.sh`
runs on a PC — that script is the measured
chain (145,808,700 B in, 4,605,292 B out, 05.09.2026), and the server is a
second place the measurement runs, not a second opinion about it. The header of
`prepare.sh` explains why each pass is there and why in this order; it is not
repeated here, so the two cannot drift into different reasons.

`tests/test_model_passes.py` parses `prepare.sh` and asserts these tuples equal
its `step` lines word for word, that its conditional `simplify` line is
`simplify_pass`'s template, and that nothing in `BANNED` is in `PASSES`. A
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

Pass = tuple[str, tuple[str, ...]]

# (command, extra arguments) in run order. Each runs as
# `gltf-transform <command> <in> <out> <arguments…>`. `weld` sits before the
# texture work since «Р-25d»: `simplify` follows it when it runs, and the
# CLI's own help says «For best results, apply a 'weld' operation before
# simplification». `weld` touches geometry only and the texture passes touch
# images only, so the move changes nothing for a model that is not simplified.
PASSES: tuple[Pass, ...] = (
    ("metalrough", ()),
    ("dedup", ()),
    ("prune", ()),
    ("weld", ()),
    ("resize", ("--width", "512", "--height", "512")),
    ("webp", ("--quality", "80")),
    ("quantize", ()),
)

# The conditional pass («Р-25d»): an export over the viewer's 500 000
# triangles (`catalog_media_service.MAX_TRIANGLES`) is simplified on the
# server rather than refused. `simplify` is the one reduction that keeps the
# node names the layer checkboxes stand on — `instance`, `join` and `flatten`
# do not. It runs right after `SIMPLIFY_AFTER`.
SIMPLIFY = "simplify"
SIMPLIFY_AFTER = "weld"

# The triangle count the ratio aims at: ten per cent under the ceiling, so a
# simplifier that lands a little short of its target still lands under it.
SIMPLIFY_TARGET_TRIANGLES = 450_000

# `--error` is a fraction of the mesh radius, and the simplifier stops at it
# before it reaches the ratio. 0.001 first, so no part moves past a thousandth
# of its size; if that leaves the model over the ceiling, the one retry aims
# 20 % lower and accepts ten times the error.
SIMPLIFY_ERROR = "0.001"
SIMPLIFY_RETRY_FACTOR = 0.8
SIMPLIFY_RETRY_ERROR = "0.01"


def simplify_ratio(triangles: int, *, retry: bool = False) -> str:
    """`--ratio` for an export of `triangles`: 450 000 / N to three places.

    851 183 → «0.529»; the retry is that ratio × 0.8 → «0.423». A string with
    three decimals because it goes into an argv, and `prepare.sh` gets its
    ratio from this same function through `scripts/check_model.py`.
    """
    if triangles <= 0:
        raise ValueError("a ratio needs a positive triangle count")
    ratio = float(f"{SIMPLIFY_TARGET_TRIANGLES / triangles:.3f}")
    if retry:
        ratio *= SIMPLIFY_RETRY_FACTOR
    # Never «0.000»: to the CLI a zero ratio means «as far as the error allows».
    return f"{max(ratio, 0.001):.3f}"


def simplify_pass(triangles: int, *, retry: bool = False) -> Pass:
    """The conditional pass for an export of `triangles`, first try or retry."""
    error = SIMPLIFY_RETRY_ERROR if retry else SIMPLIFY_ERROR
    return (SIMPLIFY, ("--ratio", simplify_ratio(triangles, retry=retry), "--error", error))


def passes_for(triangles: int, ceiling: int, *, retry: bool = False) -> tuple[Pass, ...]:
    """The chain for one export: `PASSES`, with `simplify` after `weld` when over `ceiling`.

    `triangles` is the door's count of the upload, kept in the job's report,
    so the worker never re-reads a 500 MB file to decide.
    """
    if triangles <= ceiling:
        return PASSES
    chain: list[Pass] = []
    for step in PASSES:
        chain.append(step)
        if step[0] == SIMPLIFY_AFTER:
            chain.append(simplify_pass(triangles, retry=retry))
    return tuple(chain)


# The commands `prepare.sh` forbids («WHAT MUST NEVER BE PUT IN THIS CHAIN»),
# each with the measured reason there. Five, as the script lists them.
BANNED: frozenset[str] = frozenset({"optimize", "instance", "join", "flatten", "palette"})

# What the panel says while a step runs: «Стискається: крок 5 з 7 — текстури 512».
# In run order, the conditional pass where it runs when it does.
STEP_LABELS_UK: dict[str, str] = {
    "metalrough": "матеріали",
    "dedup": "дублікати",
    "prune": "зайве",
    "weld": "вершини",
    "simplify": "спрощення",
    "resize": "текстури 512",
    "webp": "WebP",
    "quantize": "квантування",
}
