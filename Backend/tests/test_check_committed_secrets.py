"""The committed-secrets gate refuses the Drive service account's key by its name.

`scripts/check_committed_secrets.py` runs in CI over every tracked path.
«И-7a» puts a second Google credential beside `token.json`: the private key
of the account the backups upload under, at
`Backend/secrets/service-account.json`. This pins that a key planted there is
reported once, under the entry that says where it really comes from
(deploy.yml), and that the folder's harmless neighbours are not.

The script lives above `Backend/`, outside the image; inside the container
these skip.
"""

import importlib.util
from pathlib import Path
from types import ModuleType

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "check_committed_secrets.py"

pytestmark = pytest.mark.skipif(not SCRIPT.is_file(), reason="scripts/ is not in this checkout")


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("check_committed_secrets", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def gate() -> ModuleType:
    return _load()


@pytest.mark.parametrize(
    "path",
    ["Backend/secrets/service-account.json", "Backend/Secrets/Service-Account.JSON"],
    ids=["as-deployed", "any-case"],
)
def test_a_planted_service_account_key_is_reported_once(gate, path):
    """The explicit entry wins over the wider `*service-account*` glob: one line, not two."""
    assert gate.name_findings([path]) == [
        f"  NAME:    {path} — the Drive service account's private key — "
        "deploy.yml restores it («И-7a»)"
    ]


def test_the_token_beside_it_is_still_reported(gate):
    assert gate.name_findings(["Backend/secrets/token.json"]) == [
        "  NAME:    Backend/secrets/token.json — the Google Drive refresh token — "
        "deploy.yml restores it"
    ]


@pytest.mark.parametrize(
    "path",
    ["Backend/secrets/README.md", "Backend/secrets/.gitkeep", "docs/backups.md"],
    ids=["readme", "gitkeep", "the-runbook"],
)
def test_the_folders_harmless_neighbours_are_not_findings(gate, path):
    assert gate.name_findings([path]) == []
