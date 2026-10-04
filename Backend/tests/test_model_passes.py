"""The server's seven passes are the PC script's seven passes («Р-25»).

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
    assert list(model_passes.STEP_LABELS_UK) == [command for command, _ in model_passes.PASSES]
