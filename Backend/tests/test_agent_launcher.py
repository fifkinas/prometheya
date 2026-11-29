"""The launcher that picks which agent.py runs, and the script that signs a release («ПГ-6a», P-175).

`scripts/station-agent/prometheya-agent` is the trust boundary of the agent's
self-update, so it runs here for real: `sh`, `ssh-keygen`, a throwaway ed25519
key made in `tmp_path`, two or three versions signed with it, and stand-in
agents that write what they were started as into a log. The launcher's three
fixed paths (the root-owned lib, python, ssh-keygen) are rewritten in a copy
-- each line asserted to exist exactly once -- so nothing here needs root or
touches `/usr/local/lib`; the state directory comes from `STATE_DIRECTORY` as
it does under systemd, and the two clocks are shrunk through the environment
the way the brief allows (never stretched).

POSIX only. Skipped off CI when `sh`, `ssh-keygen` or GNU `stat` are absent
(a Windows workstation); under CI a missing tool fails instead.
"""

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from station_agent import agent

REPO = Path(__file__).resolve().parents[2]
LAUNCHER = REPO / "scripts" / "station-agent" / "prometheya-agent"
SIGN_RELEASE = REPO / "scripts" / "station-agent" / "sign_release.sh"

SH = shutil.which("sh")
SSH_KEYGEN = shutil.which("ssh-keygen")
POSIX = sys.platform != "win32" and SH is not None and SSH_KEYGEN is not None

pytestmark = [
    pytest.mark.skipif(
        not POSIX and not os.environ.get("CI"),
        reason="needs sh, ssh-keygen and GNU stat (a Linux container; CI has them)",
    ),
    pytest.mark.skipif(
        not LAUNCHER.is_file(), reason="needs the checkout: scripts/ is not in the backend image"
    ),
]

FLOOR = "1.3"
ATTEMPT = "11"

# A stand-in agent. MODE decides what it does when started with `run`:
#   plain   -- logs and exits 0 (an ordinary version, picked by the launcher);
#   promote -- logs, writes `current`, drops the trial, exits 0;
#   crash   -- logs and exits 3 before promoting;
#   config  -- logs and exits 2, the way main() refuses a broken config (ConfigError);
#   hang    -- logs and sleeps without ever touching trial.alive;
#   offline -- logs and touches trial.alive forever, never promoting;
#   slow    -- logs, sleeps SLOW seconds (the environment's, 0 if unset), exits 3;
#   stage   -- logs, writes a `trial` for 9.9 the way an agent staging an update does, exits 0.
STAND_IN = """\
AGENT_VERSION = "{version}"
REQUIRES_INSTALLER = 3
MODE = "{mode}"
import os, sys, time, pathlib
state = pathlib.Path(os.environ["STATE_DIRECTORY"])
with open(os.environ["RANLOG"], "a") as log:
    log.write(AGENT_VERSION + " " + " ".join(sys.argv[1:]) + "\\n")
if sys.argv[1:2] != ["run"] or MODE == "plain":
    sys.exit(0)
if MODE == "promote":
    (state / "current").write_text(AGENT_VERSION + "\\n")
    for name in ("trial", "trial.starts", "trial.alive"):
        (state / name).unlink(missing_ok=True)
    sys.exit(0)
if MODE == "crash":
    sys.exit(3)
if MODE == "config":
    sys.exit(2)
if MODE == "slow":
    time.sleep(float(os.environ.get("SLOW", "0")))
    sys.exit(3)
if MODE == "stage":
    (state / "trial").write_text("9.9\\n12\\n")
    sys.exit(0)
if MODE == "hang":
    time.sleep(120)
while True:
    (state / "trial.alive").write_text(str(time.time()))
    time.sleep(0.3)
"""


class Stand:
    """One PC in a folder: the root-owned lib, the state directory, the launcher."""

    def __init__(self, tmp_path: Path) -> None:
        assert SSH_KEYGEN, "CI installs openssh-client (scripts/ci/backend.sh)"
        self.root = tmp_path
        self.lib = tmp_path / "lib"
        self.state = tmp_path / "state"
        self.log = tmp_path / "ran.txt"
        self.lib.mkdir()
        self.state.mkdir()
        self.key = tmp_path / "throwaway"
        subprocess.run(  # noqa: S603 -- a tool found on PATH, fixed arguments
            [SSH_KEYGEN, "-q", "-t", "ed25519", "-N", "", "-C", "test", "-f", str(self.key)],
            check=True,
        )
        kind, blob = (tmp_path / "throwaway.pub").read_text().split()[:2]
        (self.lib / "release_signers").write_text(
            f'prometheya-agent-release namespaces="prometheya-agent" {kind} {blob}\n'
        )
        (self.lib / "agent.py").write_text(STAND_IN.format(version=FLOOR, mode="plain"))
        self.launcher = tmp_path / "prometheya-agent"
        self.launcher.write_text(_rewired(LAUNCHER.read_text(encoding="utf-8"), self.lib))

    def version(self, version: str, mode: str = "plain", sign: bool = True) -> Path:
        folder = self.state / "versions" / version
        folder.mkdir(parents=True)
        path = folder / "agent.py"
        path.write_text(STAND_IN.format(version=version, mode=mode))
        if sign:
            _sign(self.key, path)
        return path

    def trial(self, version: str) -> None:
        (self.state / "trial").write_text(f"{version}\n{ATTEMPT}\n")

    def run(self, *args: str, **env: str) -> subprocess.CompletedProcess[str]:
        assert SH
        return subprocess.run(  # noqa: S603 -- sh found on PATH, our own launcher copy
            [SH, str(self.launcher), *args],
            capture_output=True,
            text=True,
            timeout=60,
            env={
                **os.environ,
                "STATE_DIRECTORY": str(self.state),
                "RANLOG": str(self.log),
                "PROMETHEYA_TRIAL_STALE": "3",
                "PROMETHEYA_TRIAL_UNPROMOTED": "6",
                **env,
            },
        )

    def ran(self) -> list[str]:
        return self.log.read_text().splitlines() if self.log.exists() else []

    def read(self, name: str) -> str | None:
        path = self.state / name
        return path.read_text() if path.exists() else None


def _rewired(text: str, lib: Path) -> str:
    """The launcher with its three fixed paths pointed at the stand; each line exists once."""
    for line, value in (
        ("LIB=/usr/local/lib/prometheya-agent", f"LIB={lib}"),
        ("PYTHON=/usr/bin/python3", f"PYTHON={sys.executable}"),
        ("SSH_KEYGEN=/usr/bin/ssh-keygen", f"SSH_KEYGEN={SSH_KEYGEN}"),
    ):
        assert len(re.findall(rf"^{re.escape(line)}$", text, re.M)) == 1, line
        text = re.sub(rf"^{re.escape(line)}$", value, text, flags=re.M)
    return text


def _sign(key: Path, path: Path) -> None:
    assert SSH_KEYGEN
    subprocess.run(  # noqa: S603 -- as above
        [SSH_KEYGEN, "-Y", "sign", "-q", "-f", str(key), "-n", "prometheya-agent", str(path)],
        check=True,
        capture_output=True,
    )


@pytest.fixture
def stand(tmp_path: Path) -> Stand:
    return Stand(tmp_path)


# ---- D4: which file runs


def test_with_nothing_in_the_state_directory_the_floor_runs(stand):
    stand.run("run")

    assert stand.ran() == [f"{FLOOR} run"]


def test_current_is_picked_when_it_verifies_is_above_the_floor_and_did_not_fail(stand):
    stand.version("1.4")
    (stand.state / "current").write_text("1.4\n")

    stand.run("run")

    assert stand.ran() == ["1.4 run"]


def test_a_signature_that_does_not_verify_runs_the_floor(stand):
    path = stand.version("1.4")
    path.write_text(path.read_text() + "# one more line\n")
    (stand.state / "current").write_text("1.4\n")

    stand.run("run")

    assert stand.ran() == [f"{FLOOR} run"]


def test_an_unsigned_version_runs_the_floor(stand):
    stand.version("1.4", sign=False)
    (stand.state / "current").write_text("1.4\n")

    stand.run("run")

    assert stand.ran() == [f"{FLOOR} run"]


@pytest.mark.parametrize("version", ["1.3", "1.2"])
def test_current_not_above_the_floor_runs_the_floor(stand, version):
    stand.version(version)
    (stand.state / "current").write_text(f"{version}\n")

    stand.run("run")

    assert stand.ran() == [f"{FLOOR} run"]


def test_a_version_in_failed_runs_the_floor(stand):
    stand.version("1.4")
    (stand.state / "current").write_text("1.4\n")
    (stand.state / "failed").write_text("1.4\n")

    stand.run("run")

    assert stand.ran() == [f"{FLOOR} run"]


def test_current_naming_a_path_is_the_floor(stand):
    (stand.state / "current").write_text("../../lib\n")

    stand.run("run")

    assert stand.ran() == [f"{FLOOR} run"]


def test_a_file_that_names_another_version_than_its_folder_runs_the_floor(stand):
    path = stand.version("1.4")
    target = stand.state / "versions" / "1.5"
    path.parent.rename(target)
    (stand.state / "current").write_text("1.5\n")

    stand.run("run")

    assert stand.ran() == [f"{FLOOR} run"]


# ---- D5: the trial


def test_a_trial_that_promotes_becomes_current_and_the_launcher_exits_with_it(stand):
    stand.version("1.4", mode="promote")
    stand.trial("1.4")

    done = stand.run("run")

    assert done.returncode == 0
    assert stand.ran() == ["1.4 run"]
    assert stand.read("current") == "1.4\n"
    assert stand.read("trial") is None
    assert stand.read("failed") is None
    assert stand.read("last_fallback") is None


def test_two_crashes_put_the_version_in_failed_and_the_previous_version_runs(stand):
    stand.version("1.3.1")
    (stand.state / "current").write_text("1.3.1\n")
    stand.version("1.4", mode="crash")
    stand.trial("1.4")

    first = stand.run("run")

    assert first.returncode == 1, "systemd starts the launcher again in 5 s"
    assert stand.read("trial.starts") == "1\n"
    assert stand.read("failed") is None

    stand.run("run")

    assert stand.ran() == ["1.4 run", "1.4 run", "1.3.1 run"]
    assert stand.read("failed") == "1.4\n"
    assert stand.read("last_fallback") == f"1.4\ncrash\n{ATTEMPT}\n"
    assert stand.read("trial") is None
    assert stand.read("current") == "1.3.1\n"


def test_a_hang_is_killed_put_in_failed_and_the_previous_version_runs(stand):
    stand.version("1.4", mode="hang")
    stand.trial("1.4")

    stand.run("run")

    assert stand.ran() == ["1.4 run", f"{FLOOR} run"]
    assert stand.read("failed") == "1.4\n"
    assert stand.read("last_fallback") == f"1.4\nhang\n{ATTEMPT}\n"
    assert stand.read("trial") is None


def test_a_dead_network_clears_the_trial_without_failed(stand):
    stand.version("1.4", mode="offline")
    stand.trial("1.4")

    stand.run("run")

    assert stand.ran() == ["1.4 run", f"{FLOOR} run"]
    assert stand.read("failed") is None, "the server offers the same version again later"
    assert stand.read("last_fallback") == f"1.4\nnetwork\n{ATTEMPT}\n"
    assert stand.read("trial") is None


def test_a_trial_whose_signature_fails_never_starts_and_counts_as_a_crash(stand):
    path = stand.version("1.4", mode="promote")
    path.write_text(path.read_text().replace("promote", "plain"))
    stand.trial("1.4")

    stand.run("run")

    assert stand.ran() == [f"{FLOOR} run"]
    assert stand.read("failed") == "1.4\n"


def test_a_trial_already_in_failed_is_cleared_quietly(stand):
    stand.version("1.4", mode="promote")
    stand.trial("1.4")
    (stand.state / "failed").write_text("1.4\n")

    stand.run("run")

    assert stand.ran() == [f"{FLOOR} run"]
    assert stand.read("trial") is None
    assert stand.read("last_fallback") is None


# ---- After promotion: three quick exits fall back (review «pg6r», finding 4)


def test_three_quick_exits_of_current_put_it_in_failed_and_the_previous_version_runs(stand):
    stand.version("1.3.1")
    stand.version("1.4", mode="crash")
    (stand.state / "current").write_text(f"1.4\n{ATTEMPT}\n")

    first = stand.run("run")
    second = stand.run("run")

    assert (first.returncode, second.returncode) == (3, 3), "systemd starts it again in 5 s"
    assert stand.read("current.quick") == "1.4 2\n"
    assert stand.read("failed") is None

    stand.run("run")

    assert stand.ran() == ["1.4 run", "1.4 run", "1.4 run", "1.3.1 run"]
    assert stand.read("failed") == "1.4\n"
    assert stand.read("last_fallback") == f"1.4\ncrash\n{ATTEMPT}\n"
    assert stand.read("current") == "1.3.1\n"


def test_three_quick_config_refusals_leave_failed_untouched_and_reset_the_count(stand):
    stand.version("1.3.1")
    stand.version("1.4", mode="config")
    (stand.state / "current").write_text(f"1.4\n{ATTEMPT}\n")
    (stand.state / "current.quick").write_text("1.4 2\n")

    codes = [stand.run("run").returncode for _ in range(3)]

    assert codes == [2, 2, 2]
    assert stand.ran() == ["1.4 run", "1.4 run", "1.4 run"], "the previous version never starts"
    assert stand.read("failed") is None, "a config broken on the PC is not a bad release"
    assert stand.read("last_fallback") is None
    assert stand.read("current.quick") is None, "exit 2 resets the count"
    assert stand.read("current") == f"1.4\n{ATTEMPT}\n"


def test_three_quick_exits_with_no_previous_version_run_the_floor(stand):
    stand.version("1.4", mode="crash")
    (stand.state / "current").write_text("1.4\n")

    for _ in range(3):
        stand.run("run")

    assert stand.ran() == ["1.4 run", "1.4 run", "1.4 run", f"{FLOOR} run"]
    assert stand.read("failed") == "1.4\n"
    assert stand.read("last_fallback") == "1.4\ncrash\n0\n"
    assert stand.read("current") is None


def test_a_run_that_lasts_resets_the_count_of_quick_exits(stand):
    stand.version("1.4", mode="slow")
    (stand.state / "current").write_text(f"1.4\n{ATTEMPT}\n")

    stand.run("run")
    stand.run("run")
    assert stand.read("current.quick") == "1.4 2\n"
    stand.run("run", SLOW="2.2", PROMETHEYA_QUICK_EXIT="1")
    assert stand.read("current.quick") == "1.4 0\n"
    stand.run("run")

    assert stand.read("current.quick") == "1.4 1\n"
    assert stand.read("failed") is None
    assert stand.ran() == ["1.4 run"] * 4


def test_an_exit_that_staged_a_newer_version_is_not_a_quick_exit(stand):
    stand.version("1.4", mode="stage")
    (stand.state / "current").write_text(f"1.4\n{ATTEMPT}\n")
    (stand.state / "current.quick").write_text("1.4 2\n")

    done = stand.run("run")

    assert done.returncode == 0
    assert stand.read("current.quick") is None
    assert stand.read("failed") is None
    assert stand.read("trial") == "9.9\n12\n"


def test_the_floor_is_exec_ed_and_never_counted(stand):
    stand.run("run")
    stand.run("run")
    stand.run("run")

    assert stand.ran() == [f"{FLOOR} run"] * 3
    assert stand.read("current.quick") is None
    assert stand.read("failed") is None


def test_enroll_passes_through_untouched_and_leaves_the_trial_alone(stand):
    stand.version("1.4", mode="promote")
    stand.trial("1.4")

    stand.run("enroll", "AB3K-7XQ2")

    assert stand.ran() == [f"{FLOOR} enroll AB3K-7XQ2"]
    assert stand.read("trial") == f"1.4\n{ATTEMPT}\n"
    assert stand.read("trial.starts") is None


def test_selftest_goes_to_the_chosen_version(stand):
    stand.version("1.4")
    (stand.state / "current").write_text("1.4\n")

    stand.run("selftest")

    assert stand.ran() == ["1.4 selftest"]


# ---- The launcher's own functions, run from its text


def _functions(*names: str) -> str:
    text = LAUNCHER.read_text(encoding="utf-8")
    found = []
    for name in names:
        match = re.search(
            rf"^{name}\(\) \{{[^\n]*\}}$|^{name}\(\) \{{\n.*?^\}}$", text, re.M | re.S
        )
        assert match, f"{name} is gone from the launcher"
        found.append(match.group(0))
    return "\n".join(found)


def _sh(script: str) -> str:
    assert SH
    return subprocess.run(  # noqa: S603 -- sh found on PATH, the launcher's own functions
        [SH, "-c", script], capture_output=True, text=True, check=True, timeout=30
    ).stdout


@pytest.mark.parametrize(
    ("a", "b", "above"),
    [
        ("1.10", "1.9", True),
        ("1.9", "1.10", False),
        ("1.4", "1.3", True),
        ("1.3", "1.3", False),
        ("1.3.0", "1.3", False),
        ("1.3.1", "1.3", True),
        ("2", "1.99", True),
        ("1.4", "", True),
    ],
)
def test_above_compares_like_the_agent(a, b, above):
    out = _sh(f"{_functions('above')}\nabove '{a}' '{b}' && echo yes || echo no")

    assert (out.strip() == "yes") is above
    if b:
        assert agent.is_newer(a, b) is above


@pytest.mark.parametrize(
    "text",
    [
        'AGENT_VERSION = "1.4"\n',
        'x = 1\nAGENT_VERSION = "1.10"\nAGENT_VERSION = "9.9"\n',
        'AGENT_VERSION = "1.4"\r\n',
        'AGENT_VERSION = "1.4" \n',
        'AGENT_VERSION = "1.4; rm -rf /"\n',
        'AGENT_VERSION = "1..4"\n',
        'AGENT_VERSION="1.4"\n',
        "AGENT_VERSION = '1.4'\n",
        'AGENT_VERSION = "1.2.3.4.5"\n',
        "",
    ],
)
def test_the_launcher_and_the_agent_read_the_same_version_line(tmp_path, text):
    path = tmp_path / "agent.py"
    path.write_bytes(text.encode())

    out = _sh(f"{_functions('is_version', 'version_of')}\nversion_of '{path}' || true")

    assert (out or None) == agent.release_version(text)


def test_bootstrap_writes_the_installer_generation_with_one_printf_line():
    """Review «pg6r», finding 8: heredoc damage had put a real line break inside the quotes."""
    text = (REPO / "scripts" / "station-agent" / "bootstrap.sh").read_text(encoding="utf-8")
    line = (
        "printf '%s\\n' \"$INSTALLER_GENERATION\" > "
        "/usr/local/lib/prometheya-agent/installer_generation"
    )

    assert text.splitlines().count(line) == 1


def test_no_printf_in_the_station_agent_scripts_closes_its_quote_on_a_later_line():
    """The same damage at bootstrap.sh:142: a `printf '` whose quote held real line breaks."""
    folder = REPO / "scripts" / "station-agent"
    split = [
        f"{path.name}:{number}"
        for path in sorted(p for p in folder.rglob("*") if p.is_file() and p.suffix != ".sig")
        for number, text in enumerate(path.read_text(encoding="utf-8").splitlines(), 1)
        for match in re.finditer(r"printf '", text)
        if "'" not in text[match.end() :]
    ]

    assert split == []
    bootstrap = (folder / "bootstrap.sh").read_text(encoding="utf-8").splitlines()
    assert (
        "        [ -S /tmp/.X11-unix/X0 ] || printf "
        "'\\nX did not come back in 10 s -- reboot this PC before leaving it.\\n'"
    ) in bootstrap


@pytest.mark.parametrize(("asked", "kept"), [("3", "3"), ("1000", "60"), ("0", "60"), ("x", "60")])
def test_the_environment_shrinks_a_clock_and_never_stretches_it(asked, kept):
    out = _sh(f"{_functions('shrink')}\nshrink 60 '{asked}'")

    assert out.strip() == kept


def test_the_real_file_runs_under_the_launcher_selftest(stand, tmp_path):
    """The shipped agent.py as a signed version, started through the launcher."""
    real = Path(agent.__file__).read_bytes()
    folder = stand.state / "versions" / agent.AGENT_VERSION
    folder.mkdir(parents=True)
    (folder / "agent.py").write_bytes(real)
    _sign(stand.key, folder / "agent.py")
    (stand.lib / "agent.py").write_text(STAND_IN.format(version="1.2", mode="plain"))
    (stand.state / "current").write_text(f"{agent.AGENT_VERSION}\n")
    config = tmp_path / "agent.toml"
    config.write_text('server = "https://example.invalid"\ndevice = "MOCK"\n')

    done = stand.run("--config", str(config), "selftest")

    assert done.returncode == 0, done.stdout + done.stderr
    assert "Самоперевірка" in done.stdout
    assert stand.ran() == [], "the floor stand-in did not run"


# ---- sign_release.sh


GIT = shutil.which("git")
BASH = shutil.which("bash")


def _git(repo: Path, *args: str) -> str:
    assert GIT
    return subprocess.run(  # noqa: S603 -- git found on PATH, fixed arguments
        [GIT, "-C", str(repo), *args], capture_output=True, text=True, check=True
    ).stdout


@pytest.fixture
def repo(stand, tmp_path) -> Path:
    if GIT is None or BASH is None:
        pytest.skip("needs git and bash")
    repo = tmp_path / "repo"
    (repo / "Backend" / "station_agent").mkdir(parents=True)
    _git(repo, "init", "-q")
    _git(repo, "config", "user.email", "test@example.invalid")
    _git(repo, "config", "user.name", "Test")
    _git(repo, "config", "core.autocrlf", "false")
    shutil.copy(stand.lib / "release_signers", repo / "Backend" / "station_agent")
    (repo / "Backend" / "station_agent" / "agent.py").write_text('AGENT_VERSION = "1.3"\nx = 1\n')
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "main")
    _git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")
    return repo


def _sign_release(repo: Path, key: Path) -> subprocess.CompletedProcess[str]:
    assert BASH
    return subprocess.run(  # noqa: S603 -- bash found on PATH, our own script
        [BASH, str(SIGN_RELEASE), str(key)],
        cwd=repo,
        capture_output=True,
        text=True,
        timeout=60,
    )


def test_sign_release_signs_the_staged_blob_verifies_it_and_stages_the_signature(stand, repo):
    agent_py = repo / "Backend" / "station_agent" / "agent.py"
    agent_py.write_text('AGENT_VERSION = "1.4"\nx = 2\n')
    _git(repo, "add", "-A")

    done = _sign_release(repo, stand.key)

    assert done.returncode == 0, done.stderr
    assert "Signed agent 1.4" in done.stdout
    assert "PRIVATE KEY" not in done.stdout + done.stderr
    assert "Backend/station_agent/agent.py.sig" in _git(repo, "diff", "--cached", "--name-only")
    assert SSH_KEYGEN
    verify = subprocess.run(  # noqa: S603 -- as above
        [
            SSH_KEYGEN,
            *("-Y", "verify", "-f", str(stand.lib / "release_signers")),
            *("-I", "prometheya-agent-release", "-n", "prometheya-agent"),
            *("-s", str(agent_py) + ".sig"),
        ],
        input=agent_py.read_bytes(),
        capture_output=True,
    )
    assert verify.returncode == 0


def test_sign_release_refuses_the_same_version_with_other_bytes(stand, repo):
    (repo / "Backend" / "station_agent" / "agent.py").write_text('AGENT_VERSION = "1.3"\nx = 2\n')
    _git(repo, "add", "-A")

    done = _sign_release(repo, stand.key)

    assert done.returncode != 0
    assert "not above main's 1.3" in done.stderr
    assert not (repo / "Backend" / "station_agent" / "agent.py.sig").exists()


def test_sign_release_refuses_an_unstaged_edit(stand, repo):
    (repo / "Backend" / "station_agent" / "agent.py").write_text('AGENT_VERSION = "1.4"\nx = 2\n')

    done = _sign_release(repo, stand.key)

    assert done.returncode != 0
    assert "unstaged" in done.stderr


def test_sign_release_refuses_a_key_that_is_not_the_release_key(stand, repo, tmp_path):
    assert SSH_KEYGEN
    other = tmp_path / "other"
    subprocess.run(  # noqa: S603 -- as above
        [SSH_KEYGEN, "-q", "-t", "ed25519", "-N", "", "-f", str(other)], check=True
    )
    (repo / "Backend" / "station_agent" / "agent.py").write_text('AGENT_VERSION = "1.4"\nx = 2\n')
    _git(repo, "add", "-A")

    done = _sign_release(repo, other)

    assert done.returncode != 0
    assert "is not the release key" in done.stderr
    assert not (repo / "Backend" / "station_agent" / "agent.py.sig").exists()
