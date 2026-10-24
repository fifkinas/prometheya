"""The server's passes are the PC script's passes («Р-25», «Р-25d»).

`core/model_passes.py` copies its chain from `scripts/model-pipeline/prepare.sh`
— the measured one — and this file is what stops the copy drifting: the `step`
lines, the pinned CLI and the ban list are read from the script and compared.
The script is not in the backend image, so inside the container these skip;
CI runs them from the repository.
"""

import re
from pathlib import Path

import pytest

from core import model_passes
from services import catalog_media_service as media

PREPARE_SH = Path(__file__).resolve().parents[2] / "scripts" / "model-pipeline" / "prepare.sh"

pytestmark = pytest.mark.skipif(
    not PREPARE_SH.is_file(), reason="scripts/model-pipeline is not in this checkout"
)

# `step N name in out args…`
_STEP = re.compile(r"^step\s+\d+\s+(\S+)\s+\S+\s+\S+(.*)$")
# `#   \`name\`   — the reason`: an entry opens with the name and a dash; the
# reason's own continuation lines quote other words in backticks and must not
# read as entries.
_BANNED_ENTRY = re.compile(r"^#\s+`(\w+)`\s+—")


def _script() -> list[str]:
    return PREPARE_SH.read_text(encoding="utf-8").splitlines()


def test_the_passes_are_the_scripts_step_lines_word_for_word():
    steps = []
    for line in _script():
        match = _STEP.match(line)
        if match:
            steps.append((match.group(1), tuple(match.group(2).split())))

    assert tuple(steps) == model_passes.PASSES


def test_the_cli_is_pinned_to_the_scripts_version():
    pins = [line for line in _script() if line.startswith("CLI=")]

    assert pins == [f'CLI="{model_passes.CLI_PACKAGE}@{model_passes.CLI_VERSION}"']


def test_the_ban_list_is_the_scripts_and_none_of_it_runs():
    lines = _script()
    start = lines.index("# WHAT MUST NEVER BE PUT IN THIS CHAIN")
    end = lines.index("# WHY THIS ORDER")
    banned = {match.group(1) for line in lines[start:end] if (match := _BANNED_ENTRY.match(line))}

    assert banned == model_passes.BANNED
    assert not banned & {command for command, _ in model_passes.PASSES}


def test_every_pass_has_a_label_for_the_panel():
    heavy = model_passes.passes_for(THE_OWNERS_EXPORT, CEILING)

    assert list(model_passes.STEP_LABELS_UK) == [command for command, _ in heavy]
    assert model_passes.STEP_LABELS_UK["simplify"] == "спрощення"


# --- the conditional `simplify` («Р-25d») -------------------------------------------

# The CAD export the door refused on 24.10.2026, and the viewer's ceiling.
THE_OWNERS_EXPORT = 851_183
CEILING = 500_000

# `    step 4s simplify in out args…` — indented under its `if`, so `_STEP`
# (anchored at the line start) never reads it as a fixed pass.
_SIMPLIFY_STEP = re.compile(r"^\s+step\s+\S+\s+simplify\s+\S+\s+\S+(.*)$")


def test_the_ratio_aims_ten_per_cent_under_the_ceiling():
    assert CEILING == media.MAX_TRIANGLES
    assert model_passes.SIMPLIFY_TARGET_TRIANGLES == CEILING * 9 // 10
    assert model_passes.simplify_ratio(THE_OWNERS_EXPORT) == "0.529"
    assert model_passes.simplify_ratio(THE_OWNERS_EXPORT, retry=True) == "0.423"
    assert model_passes.simplify_ratio(4_000_000) == "0.113"
    # The CLI reads a zero ratio as «as far as the error allows».
    assert model_passes.simplify_ratio(10**9, retry=True) == "0.001"


def test_simplify_runs_after_weld_only_over_the_ceiling():
    assert model_passes.passes_for(CEILING, CEILING) == model_passes.PASSES
    assert [command for command, _ in model_passes.passes_for(THE_OWNERS_EXPORT, CEILING)] == [
        "metalrough",
        "dedup",
        "prune",
        "weld",
        "simplify",
        "resize",
        "webp",
        "quantize",
    ]


def test_the_retry_aims_lower_and_accepts_more_error():
    first = dict(model_passes.passes_for(THE_OWNERS_EXPORT, CEILING))["simplify"]
    retry = dict(model_passes.passes_for(THE_OWNERS_EXPORT, CEILING, retry=True))["simplify"]

    assert first == ("--ratio", "0.529", "--error", "0.001")
    assert retry == ("--ratio", "0.423", "--error", "0.01")


def test_the_scripts_simplify_line_is_the_servers_template():
    lines = _script()
    matches = [match for line in lines if (match := _SIMPLIFY_STEP.match(line))]
    assert len(matches) == 1
    args = tuple(matches[0].group(1).split())

    ratio = model_passes.simplify_ratio(THE_OWNERS_EXPORT)
    command, expected = model_passes.simplify_pass(THE_OWNERS_EXPORT)
    assert command == "simplify"
    assert tuple(ratio if word == '"$RATIO"' else word for word in args) == expected

    # Right after the `weld` step line, as `passes_for` places it.
    weld = next(i for i, line in enumerate(lines) if line.startswith("step 4 weld"))
    simplify = next(i for i, line in enumerate(lines) if _SIMPLIFY_STEP.match(line))
    assert lines[weld + 1].strip().startswith('if [ "$RATIO" != "-" ]')
    assert simplify == weld + 2


def test_the_script_takes_its_ratio_from_the_servers_rule():
    # The same arithmetic by construction: `--simplify-ratio` prints
    # `model_passes.simplify_ratio` for the door's own count.
    assert any("--simplify-ratio" in line and "$CHECK" in line for line in _script())
    check_model = PREPARE_SH.parents[1] / "check_model.py"
    source = check_model.read_text(encoding="utf-8")
    assert "simplify_ratio(triangles)" in source
    assert "count_triangles(gltf)" in source
