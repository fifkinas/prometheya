"""The gate of the agent's release («ПГ-6a», plan P-175, «The gate»).

A deploy that brings a new signed `agent.py` IS the release: the server reads
its own image's `station_agent/agent.py`, `agent.py.sig` and `release_signers`
and offers them to every table PC that can update itself. So the tree must
carry a signature that verifies, a version line the launcher can read, an
installer generation no higher than `bootstrap.sh` writes, the three files in
the image, and no private key anywhere.

`test_the_tree_signature_verifies_with_the_tree_signers` is marked
`release_signature`: it is red from the moment `agent.py` changes until the
session signs it with `scripts/station-agent/sign_release.sh`, and it is never
skipped -- a missing `ssh-keygen` under CI fails it too.
"""

import fnmatch
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from station_agent import agent

BACKEND = Path(__file__).resolve().parents[1]
REPO = BACKEND.parent
PACKAGE = BACKEND / "station_agent"
AGENT_PY = PACKAGE / "agent.py"
AGENT_SIG = PACKAGE / "agent.py.sig"
SIGNERS = PACKAGE / "release_signers"
BOOTSTRAP = REPO / "scripts" / "station-agent" / "bootstrap.sh"
GIT = shutil.which("git")
SHIPPED = ("station_agent/agent.py", "station_agent/agent.py.sig", "station_agent/release_signers")


@pytest.mark.release_signature
def test_the_tree_signature_verifies_with_the_tree_signers():
    assert AGENT_SIG.is_file(), (
        "Backend/station_agent/agent.py.sig is missing: the session signs agent.py with "
        "`bash scripts/station-agent/sign_release.sh ~/.ssh/prometheya_agent_release`"
    )
    ssh_keygen = shutil.which("ssh-keygen")
    if ssh_keygen is None:
        if os.environ.get("CI"):
            pytest.fail("ssh-keygen is missing: scripts/ci/backend.sh installs openssh-client")
        pytest.skip("no ssh-keygen on this machine; CI runs this check")
    done = subprocess.run(  # noqa: S603 -- ssh-keygen found on PATH, fixed arguments
        [
            ssh_keygen,
            *("-Y", "verify", "-f", str(SIGNERS)),
            *("-I", agent.RELEASE_IDENTITY, "-n", agent.RELEASE_NAMESPACE),
            *("-s", str(AGENT_SIG)),
        ],
        input=AGENT_PY.read_bytes(),
        capture_output=True,
        timeout=30,
    )
    assert done.returncode == 0, (
        "agent.py.sig does not verify for this agent.py -- it changed after it was signed. "
        "Sign it again: `bash scripts/station-agent/sign_release.sh <key>`. "
        + done.stderr.decode(errors="replace")
    )


def test_the_signers_file_is_one_public_ed25519_line_for_the_release_identity():
    lines = [
        line
        for line in SIGNERS.read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.startswith("#")
    ]
    assert len(lines) == 1
    assert re.match(
        r'^prometheya-agent-release namespaces="prometheya-agent" ssh-ed25519 [A-Za-z0-9+/=]+$',
        lines[0],
    )


def test_the_version_and_the_installer_parse_and_bootstrap_writes_at_least_that_generation():
    text = AGENT_PY.read_bytes().decode("utf-8")

    assert agent.release_version(text) == agent.AGENT_VERSION
    assert agent.release_installer(text) == agent.REQUIRES_INSTALLER
    match = re.search(
        r"^INSTALLER_GENERATION=([0-9]+)$", BOOTSTRAP.read_text(encoding="utf-8"), re.M
    )
    assert match, "bootstrap.sh names its INSTALLER_GENERATION"
    assert int(match.group(1)) >= agent.REQUIRES_INSTALLER


def test_the_image_carries_the_three_files():
    """`Backend/.dockerignore`: no pattern that would drop one of them."""
    patterns = [
        line.strip()
        for line in (BACKEND / ".dockerignore").read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.startswith("#")
    ]

    def ignored(path: str) -> bool:
        verdict = False
        parts = path.split("/")
        prefixes = ["/".join(parts[: i + 1]) for i in range(len(parts))]
        for raw in patterns:
            negate = raw.startswith("!")
            pattern = raw[1:] if negate else raw
            pattern = pattern.rstrip("/")
            hit = any(
                fnmatch.fnmatch(candidate, pattern)
                or ("/" not in pattern and fnmatch.fnmatch(candidate.split("/")[-1], pattern))
                for candidate in prefixes
            )
            if hit:
                verdict = not negate
        return verdict

    assert [path for path in SHIPPED if ignored(path)] == []


def test_the_release_files_are_lf_in_every_checkout():
    if GIT is None or not (REPO / ".git").exists():
        pytest.skip("needs a git checkout")
    out = subprocess.run(  # noqa: S603 -- git found on PATH, fixed arguments
        [GIT, "-C", str(REPO), "check-attr", "eol", "--", *(f"Backend/{p}" for p in SHIPPED)],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    assert out.count("eol: lf") == 3, out


def test_no_private_key_anywhere_in_the_tree():
    marker = "BEGIN OPENSSH " + "PRIVATE KEY"
    if GIT is not None and (REPO / ".git").exists():
        done = subprocess.run(  # noqa: S603 -- git found on PATH, fixed arguments
            [GIT, "-C", str(REPO), "grep", "-I", "-l", "-F", marker],
            capture_output=True,
            text=True,
        )
        assert done.returncode in (0, 1), done.stderr
        assert done.stdout.strip() == ""
    else:
        for path in PACKAGE.rglob("*"):
            if path.is_file():
                assert marker.encode() not in path.read_bytes(), path
