"""The warm standby's scripts refuse what they must and keep what they must («И-2b»).

`scripts/standby/` is bash, and most of it drives docker -- which these tests
never run. What they pin is the part that decides safety without docker:

  * serve.sh, the one file the standby's key can run on the plant server,
    answers five verbs and refuses everything else before it touches docker,
    and the verb comes from SSH_ORIGINAL_COMMAND whenever that is set;
  * its pg_dump flags are the nightly backup's, so a standby copy restores as
    a Drive copy does, and its row-count statement is the one lib.sh compares;
  * the retention pass keeps the right copies and never the newest one away;
  * failover.sh refuses while the primary answers a ping, and without root;
  * a box that has become the primary runs no pull and no rehearsal.

docker, ping and logger are replaced by stubs on PATH that record their
arguments. The scripts are not in the backend image, so inside the container
these skip; CI runs them from the checkout.
"""

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from services import backup_job

STANDBY = Path(__file__).resolve().parents[2] / "scripts" / "standby"

pytestmark = pytest.mark.skipif(
    not (STANDBY / "serve.sh").is_file(), reason="scripts/standby is not in this checkout"
)


def _find_bash() -> str | None:
    """Git Bash on Windows (System32's bash.exe is WSL, a different machine), bash elsewhere."""
    candidates: list[Path] = []
    if os.environ.get("STANDBY_TEST_BASH"):
        candidates.append(Path(os.environ["STANDBY_TEST_BASH"]))
    if sys.platform == "win32":
        for root in (
            os.environ.get("PROGRAMFILES", r"C:\Program Files"),
            r"C:\Program Files (x86)",
        ):
            candidates.append(Path(root) / "Git" / "bin" / "bash.exe")
    found = shutil.which("bash")
    if found and "system32" not in found.lower():
        candidates.append(Path(found))
    for candidate in candidates:
        if not candidate.is_file():
            continue
        try:
            probe = subprocess.run(  # noqa: S603 — fixed argv, a bash found on this machine
                [str(candidate), "-c", "date -d '2026-10-04 12:00' +%Y && echo ok"],
                capture_output=True,
                timeout=30,
            )
        except (OSError, subprocess.TimeoutExpired):
            continue
        if probe.returncode == 0 and probe.stdout.split() == [b"2026", b"ok"]:
            return str(candidate)
    return None


BASH = _find_bash()
needs_bash = pytest.mark.skipif(BASH is None, reason="no bash with GNU date on this machine")


def _bash_path(path: Path) -> str:
    """The path as bash reads it: /c/Users/... under Git Bash, unchanged elsewhere."""
    text = path.as_posix()
    if sys.platform == "win32" and re.match(r"^[A-Za-z]:/", text):
        return "/" + text[0].lower() + text[2:]
    return text


FAKE_DOCKER = """#!/bin/bash
printf 'docker %s\\n' "$*" >> "$FAKE_CALLS"
if [ -n "${FAKE_DOCKER_FAIL:-}" ] && [ "$1" = "$FAKE_DOCKER_FAIL" ]; then
    echo "Error: No such container: prometheya_backend" >&2
    exit 1
fi
case "$*" in
    *working_dir*) echo "${FAKE_PROJECT_DIR:-}" ;;
    *com.docker.compose.project*) echo prometheya ;;
    *"config --images"*) printf 'img-b\\nimg-a\\nimg-a\\ncertbot/certbot@sha256:0\\n' ;;
    *"image inspect"*img-a*) echo sha256:aaa ;;
    *"image inspect"*img-b*) echo; exit 1 ;;
    *"printenv POSTGRES_USER"*) echo admin ;;
    *"printenv POSTGRES_DB"*) echo prometheya ;;
    *pg_roles*) if [ "${FAKE_HAS_BACKUP_ROLE:-0}" = 1 ]; then echo 1; fi ;;
    *pg_dump*) echo "-- dump" ;;
    *psql*) printf 'alpha|1\\nbeta|2\\n' ;;
esac
exit 0
"""
FAKE_PING = """#!/bin/bash
printf 'ping %s\\n' "$*" >> "$FAKE_CALLS"
exit "${FAKE_PING_RC:-1}"
"""
FAKE_LOGGER = """#!/bin/bash
printf 'logger %s\\n' "$*" >> "$FAKE_CALLS"
"""
FAKE_IP = """#!/bin/bash
if [ "${FAKE_HOLDS_PRIMARY:-0}" = 1 ]; then
    echo "2: eno1    inet 192.168.0.109/24 brd 192.168.0.255 scope global eno1"
fi
"""


class Box:
    """A standby home in tmp_path, the stubs on PATH, and a way to run a script."""

    def __init__(self, tmp_path: Path):
        self.home = tmp_path / "home"
        self.home.mkdir()
        self.bin = tmp_path / "bin"
        self.bin.mkdir()
        self.calls = tmp_path / "calls.log"
        self.calls.write_text("")
        for name, body in (
            ("docker", FAKE_DOCKER),
            ("ping", FAKE_PING),
            ("logger", FAKE_LOGGER),
            ("ip", FAKE_IP),
        ):
            stub = self.bin / name
            stub.write_bytes(body.encode())
            stub.chmod(0o755)
        self.conf = tmp_path / "standby.conf"
        self.conf.write_text(
            f'STANDBY_HOME="{_bash_path(self.home)}"\n'
            'PRIMARY_SSH=""\nSTANDBY_CHAT_IDS=""\nSTANDBY_PING_URL=""\nMIN_FREE_MB=0\n'
        )

    @property
    def pulls(self) -> Path:
        return self.home / "pulls"

    def run(self, script: str, *args: str, **env: str) -> subprocess.CompletedProcess:
        environ = {
            k: v for k, v in os.environ.items() if k not in ("SSH_ORIGINAL_COMMAND", "SSH_CLIENT")
        }
        environ["PATH"] = str(self.bin) + os.pathsep + os.environ.get("PATH", "")
        environ["STANDBY_CONF"] = _bash_path(self.conf)
        environ["FAKE_CALLS"] = _bash_path(self.calls)
        environ.update(env)
        assert BASH is not None
        done = subprocess.run(  # noqa: S603 — our own script under a bash found above
            [BASH, _bash_path(STANDBY / script), *args],
            capture_output=True,
            env=environ,
            timeout=60,
        )
        done.out = done.stdout.decode("utf-8", "replace")  # type: ignore[attr-defined]
        done.err = done.stderr.decode("utf-8", "replace")  # type: ignore[attr-defined]
        return done

    def docker_calls(self) -> list[str]:
        return [line for line in self.calls.read_text().splitlines() if line.startswith("docker ")]


@pytest.fixture
def box(tmp_path: Path) -> Box:
    return Box(tmp_path)


def _sh_array(text: str, name: str) -> tuple[str, ...]:
    match = re.search(rf"^{name}=\((.*)\)$", text, re.MULTILINE)
    assert match, f"{name}=( … ) is not in the file"
    return tuple(match.group(1).split())


def _sh_string(text: str, name: str) -> str:
    match = re.search(rf'^{name}="(.*)"$', text, re.MULTILINE)
    assert match, f'{name}="…" is not in the file'
    return match.group(1)


# --- the text pins: no bash needed ------------------------------------------


def test_serve_dumps_with_the_nightly_backups_flags():
    """A standby copy restores exactly as a Drive copy does (backup_job.py:62)."""
    serve = (STANDBY / "serve.sh").read_text(encoding="utf-8")
    assert _sh_array(serve, "PG_DUMP_FLAGS") == backup_job.PG_DUMP_FLAGS


def test_serve_and_lib_count_rows_with_one_statement():
    """The primary's count and the restored count must be the same query to compare."""
    serve = (STANDBY / "serve.sh").read_text(encoding="utf-8")
    lib = (STANDBY / "lib.sh").read_text(encoding="utf-8")
    assert _sh_string(serve, "COUNTS_SQL") == _sh_string(lib, "COUNTS_SQL")


def test_every_script_stops_on_the_first_failure():
    for name in ("pull.sh", "rehearse.sh", "failover.sh"):
        text = (STANDBY / name).read_text(encoding="utf-8")
        assert "\nset -Eeuo pipefail\n" in text, name
    assert "\nset -euo pipefail\n" in (STANDBY / "serve.sh").read_text(encoding="utf-8")


# --- serve.sh: the five verbs and nothing else --------------------------------


@needs_bash
@pytest.mark.parametrize(
    ("command", "words"),
    [
        ("rm -rf /", "невідома команда"),
        ("bash -i", "невідома команда"),
        ("dump now", "невідома команда"),
        ("dump;counts", "невідома команда"),
        ("", "порожня команда"),
    ],
)
def test_serve_refuses_anything_but_a_verb(box: Box, command: str, words: str):
    done = box.run("serve.sh", SSH_ORIGINAL_COMMAND=command, SSH_CLIENT="192.168.0.50 51234 22")
    assert done.returncode == 2
    assert "Відмовлено" in done.err and words in done.err
    assert box.docker_calls() == []
    assert "from=192.168.0.50" in box.calls.read_text()


@needs_bash
def test_serve_refuses_a_local_call_without_a_verb(box: Box):
    done = box.run("serve.sh")
    assert done.returncode == 2
    assert "порожня команда" in done.err
    assert box.docker_calls() == []


@needs_bash
def test_an_argument_never_overrides_the_ssh_command(box: Box):
    """Over SSH the forced command passes no argument; one that arrives anyway is ignored."""
    done = box.run("serve.sh", "dump", SSH_ORIGINAL_COMMAND="nope")
    assert done.returncode == 2
    assert box.docker_calls() == []


@needs_bash
def test_dump_runs_pg_dump_with_the_four_flags_as_the_superuser(box: Box):
    done = box.run("serve.sh", SSH_ORIGINAL_COMMAND="dump")
    assert done.returncode == 0, done.err
    assert done.out.strip() == "-- dump"
    dumps = [c for c in box.docker_calls() if " pg_dump " in c]
    assert dumps == [
        "docker exec prometheya_postgres pg_dump -U admin"
        " --clean --if-exists --no-owner --no-privileges prometheya"
    ]


@needs_bash
def test_dump_reads_as_the_backup_role_once_it_exists(box: Box):
    """«И-8»: prometheya_backup reads everything and changes nothing."""
    done = box.run("serve.sh", "dump", FAKE_HAS_BACKUP_ROLE="1")
    assert done.returncode == 0, done.err
    dumps = [c for c in box.docker_calls() if " pg_dump " in c]
    assert len(dumps) == 1 and " -U prometheya_backup " in dumps[0]


@needs_bash
def test_counts_answers_one_line_a_table(box: Box):
    done = box.run("serve.sh", "counts")
    assert done.returncode == 0, done.err
    assert done.out.split() == ["alpha|1", "beta|2"]
    assert any("ON_ERROR_STOP=1" in c for c in box.docker_calls())


@needs_bash
def test_image_ids_names_a_missing_image_on_its_own_line(box: Box, tmp_path: Path):
    """Docker prints an empty line for an image it lacks; the answer stays one line an image.

    The digest-pinned certbot is left to the registry, and a repeated image is named once.
    """
    done = box.run("serve.sh", "image-ids", FAKE_PROJECT_DIR=_bash_path(tmp_path))
    assert done.returncode == 0, done.err
    assert done.out.splitlines() == ["img-a sha256:aaa", "img-b missing"]


@needs_bash
def test_images_saves_the_running_tag_of_what_exists(box: Box, tmp_path: Path):
    """A bare repository would send the deploy's :previous images too; a missing one is skipped."""
    done = box.run("serve.sh", "images", FAKE_PROJECT_DIR=_bash_path(tmp_path))
    assert done.returncode == 0, done.err
    saves = [c for c in box.docker_calls() if c.startswith("docker save")]
    assert saves == ["docker save img-a:latest"]


# --- pull.sh: the retention pass -----------------------------------------------


def _copies(pulls: Path, *stamps: str) -> None:
    pulls.mkdir(parents=True, exist_ok=True)
    for stamp in stamps:
        (pulls / f"{stamp}.sql.enc").write_bytes(b"x")
        (pulls / f"{stamp}.counts").write_text("alpha|1\n")


@needs_bash
def test_prune_keeps_three_days_of_hourly_and_thirty_of_nightly(box: Box):
    _copies(
        box.pulls,
        "2026-09-01_0430-nightly",  # 33 days before «now»: gone
        "2026-09-20_0430-nightly",  # 14 days: kept
        "2026-09-30_1030",  # hourly, 4 days: gone
        "2026-10-02_1430",  # hourly, 2 days: kept
        "2026-10-04_1130",  # the newest: kept
    )
    (box.pulls / "2026-09-15_0930.counts").write_text("orphan\n")
    (box.pulls / "2026-10-04_1230.sql.enc.part").write_bytes(b"half")

    done = box.run("pull.sh", "--prune-only", STANDBY_NOW="2026-10-04 12:00")
    assert done.returncode == 0, done.out + done.err

    assert sorted(p.name for p in box.pulls.iterdir()) == sorted(
        f"{stamp}{suffix}"
        for stamp in ("2026-09-20_0430-nightly", "2026-10-02_1430", "2026-10-04_1130")
        for suffix in (".sql.enc", ".counts")
    )
    assert "видалено старих копій: 2" in done.out
    assert box.docker_calls() == []
    assert not (box.home / "run" / "lock").exists()


@needs_bash
def test_prune_never_deletes_the_newest_copy(box: Box):
    """A standby that stopped pulling for a month still holds its last copy."""
    _copies(box.pulls, "2026-08-01_1030", "2026-08-02_0430-nightly", "2026-08-03_1430")
    done = box.run("pull.sh", "--prune-only", STANDBY_NOW="2026-12-01 12:00")
    assert done.returncode == 0, done.out + done.err
    assert sorted(p.name for p in box.pulls.iterdir()) == [
        "2026-08-03_1430.counts",
        "2026-08-03_1430.sql.enc",
    ]


@needs_bash
def test_a_running_pull_makes_the_next_one_skip(box: Box):
    """Two pulls never overlap: the second one logs and leaves, status 0."""
    lock = box.home / "run" / "lock"
    lock.mkdir(parents=True)
    # A live holder as bash sees it: a sleeping bash's own $$ (under Git Bash an
    # MSYS pid, which is what the lock's /proc check reads).
    assert BASH is not None
    holder = subprocess.Popen(  # noqa: S603 — fixed argv
        [BASH, "-c", "echo $$; exec sleep 60"], stdout=subprocess.PIPE
    )
    try:
        assert holder.stdout is not None
        (lock / "pid").write_text(holder.stdout.readline().decode().strip() + "\n")
        done = box.run("pull.sh", "--prune-only", STANDBY_NOW="2026-10-04 12:00")
    finally:
        holder.kill()
        holder.wait()
    assert done.returncode == 0
    assert "ще триває" in done.out
    assert lock.is_dir()


@needs_bash
def test_a_dead_holders_lock_is_taken_over(box: Box):
    lock = box.home / "run" / "lock"
    lock.mkdir(parents=True)
    (lock / "pid").write_text("999999\n")
    done = box.run("pull.sh", "--prune-only", STANDBY_NOW="2026-10-04 12:00")
    assert done.returncode == 0, done.out + done.err
    assert "Знято замок процесу 999999" in done.out
    assert not lock.exists()


@needs_bash
def test_a_failed_pull_names_its_step_and_cause_on_the_terminal(box: Box):
    """The verb's answer is redirected into a file; the failure must not follow it there."""
    done = box.run("pull.sh", FAKE_DOCKER_FAIL="inspect")
    assert done.returncode == 1
    assert "ПОМИЛКА на кроці «образи»: Error: No such container: prometheya_backend" in done.out
    assert "ПОМИЛКА" not in (box.home / "state" / "image-ids.new").read_text(encoding="utf-8")
    assert (box.home / "state" / "pull-failing").is_file()
    assert not (box.home / "run" / "lock").exists()


@needs_bash
def test_pull_refuses_an_unknown_argument(box: Box):
    done = box.run("pull.sh", "--everything")
    assert done.returncode == 2
    assert "невідомий аргумент" in done.out
    assert box.docker_calls() == []


@needs_bash
def test_a_missing_conf_is_named(box: Box, tmp_path: Path):
    done = box.run("pull.sh", STANDBY_CONF=_bash_path(tmp_path / "absent.conf"))
    assert done.returncode == 2
    assert "standby.conf.example" in done.err
    assert box.docker_calls() == []


# --- a box that became the primary -----------------------------------------------


@needs_bash
@pytest.mark.parametrize("script", ["pull.sh", "rehearse.sh"])
def test_a_promoted_box_runs_no_pull_and_no_rehearsal(box: Box, script: str):
    (box.home / "run").mkdir(parents=True)
    (box.home / "run" / "PROMOTED").write_text("04.10.2026 03:12\n")
    done = box.run(script)
    assert done.returncode == 0
    assert "основний з 04.10.2026 03:12" in done.out
    assert box.docker_calls() == []


# --- failover.sh: the power button first ---------------------------------------


@needs_bash
def test_failover_refuses_while_the_primary_answers(box: Box):
    done = box.run("failover.sh", FAKE_PING_RC="0")
    assert done.returncode == 2
    assert "відповідає" in done.out and "вимкніть його" in done.out
    assert "ping -c 2 -W 1 192.168.0.109" in box.calls.read_text()
    assert box.docker_calls() == []


@needs_bash
@pytest.mark.skipif(hasattr(os, "geteuid") and os.geteuid() == 0, reason="the test runs as root")
def test_failover_needs_root_once_the_primary_is_silent(box: Box):
    done = box.run("failover.sh", FAKE_PING_RC="1")
    assert done.returncode == 2
    assert "потрібні права root" in done.out
    assert box.docker_calls() == []


@needs_bash
@pytest.mark.skipif(hasattr(os, "geteuid") and os.geteuid() == 0, reason="the test runs as root")
def test_a_failover_rerun_after_taking_the_address_is_not_refused(box: Box):
    """The address on this box is the stopped run's own half, not the primary answering."""
    done = box.run("failover.sh", FAKE_PING_RC="0", FAKE_HOLDS_PRIMARY="1")
    assert "відповідає" not in done.out
    assert "потрібні права root" in done.out
    assert "ping " not in box.calls.read_text()


@needs_bash
def test_failover_refuses_an_unknown_argument_before_anything(box: Box):
    done = box.run("failover.sh", "--force", FAKE_PING_RC="1")
    assert done.returncode == 2
    assert "невідомий аргумент" in done.out
    assert "ping " not in box.calls.read_text()
