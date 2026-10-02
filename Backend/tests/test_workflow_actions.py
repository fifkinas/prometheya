"""Which GitHub Actions the workflows may run, and how they are pinned («M2-20m», 03.10.2026).

An action is code that runs with the repository's token and the deploy's
secrets. GitHub's own (`actions/*`) stay on a major tag: GitHub signs and ships
them, and without Dependabot version PRs (owner, 15.08.2026) a SHA would never
move again. Anybody else's action is pinned by its full commit SHA — a tag is a
pointer its owner can move under us, which is how tj-actions/changed-files
leaked secrets in March 2025. There is none today; this test is the rule for
the day one appears. The rule's text lives in `docs/testing.md`.
"""

import re
from pathlib import Path

import pytest


def _workflows() -> Path | None:
    for candidate in Path(__file__).resolve().parents:
        folder = candidate / ".github" / "workflows"
        if folder.is_dir():
            return folder
    return None


WORKFLOWS = _workflows()
pytestmark = pytest.mark.skipif(
    WORKFLOWS is None, reason="the workflows are not in the backend image -- run from a checkout"
)

USES = re.compile(r"^\s*-?\s*uses:\s*['\"]?([^'\"\s#]+)", re.MULTILINE)
GITHUB_OWN = re.compile(r"^actions/[\w.-]+@v\d+$")
PINNED = re.compile(r"^[\w.-]+/[\w./-]+@[0-9a-f]{40}$")


def test_every_action_is_githubs_own_on_a_tag_or_pinned_by_sha():
    assert WORKFLOWS is not None
    seen = []
    for path in sorted(WORKFLOWS.glob("*.y*ml")):
        for ref in USES.findall(path.read_text(encoding="utf-8")):
            seen.append(ref)
            if ref.startswith("./"):
                continue
            assert GITHUB_OWN.match(ref) or PINNED.match(ref), (
                f"{path.name}: «{ref}» -- a third-party action is pinned by its full "
                "commit SHA (docs/testing.md, «The workflows' actions»)"
            )
    assert seen, "no `uses:` found -- the pattern no longer matches the workflows"
