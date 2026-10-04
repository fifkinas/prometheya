"""
The plant is never started under `QUARANTINE` («И-2a»).

The flag turns the backend into a process that reads and answers and sends
nothing -- no 17:40 export, no 04:00 backup, no Telegram, no watchdog ping
(core/quarantine.py). On the standby that is the whole point. On the plant it
would be a quiet outage: `/health` stays 200 by design, so the deploy gate
passes, and the first anybody hears of it is an evening with no report. The
CRITICAL line at every start is the alarm after the fact; these checks keep
the flag out of everything that starts the plant in the first place.
"""

import re
from pathlib import Path

import pytest


def _repo_root() -> Path | None:
    for candidate in Path(__file__).resolve().parents:
        if (candidate / "docker-compose.yml").is_file():
            return candidate
    return None


ROOT = _repo_root()
pytestmark = pytest.mark.skipif(
    ROOT is None, reason="the workflows are not in the backend image -- run from a checkout"
)

FLAG = re.compile(r"\bQUARANTINE\b")


@pytest.mark.parametrize(
    "relative",
    [
        ".github/workflows/deploy.yml",
        "docker-compose.yml",
        "Backend/Dockerfile",
        "Backend/prestart.sh",
    ],
)
def test_nothing_that_starts_the_plant_names_the_flag(relative):
    path = (ROOT or Path()) / relative
    assert path.is_file(), f"{relative} moved -- point this check at its new place"
    assert FLAG.search(path.read_text(encoding="utf-8")) is None, (
        f"{relative} mentions QUARANTINE: the plant would start sending nothing"
    )


def test_no_workflow_sets_the_flag():
    """Any workflow, not only deploy.yml: a future one could write the .env too."""
    workflows = sorted(((ROOT or Path()) / ".github" / "workflows").glob("*.y*ml"))
    assert workflows, "no workflows found -- the check would pass on nothing"
    for path in workflows:
        assert FLAG.search(path.read_text(encoding="utf-8")) is None, path.name


def test_only_the_standby_override_sets_it():
    """The one compose file allowed to name the flag, and it sets it on."""
    composes = sorted((ROOT or Path()).glob("docker-compose*.yml"))
    naming = [path.name for path in composes if FLAG.search(path.read_text(encoding="utf-8"))]
    assert naming == ["docker-compose.standby.yml"]
