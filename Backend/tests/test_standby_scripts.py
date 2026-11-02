"""The warm standby's scripts refuse what they must and keep what they must («И-2b»).

`scripts/standby/` is bash, and most of it drives docker -- which these tests
never run. What they pin is the part that decides safety without docker:

  * serve.sh, the one file the standby's key can run on the plant server,
    answers five verbs and refuses everything else before it touches docker,
    and the verb comes from SSH_ORIGINAL_COMMAND whenever that is set;
  * its pg_dump flags are the nightly backup's, so a standby copy restores as
    a Drive copy does, and its row-count statement is the one lib.sh compares;
  * the retention pass keeps the right copies -- three files each -- and never
    the newest one away;
  * failover.sh refuses while the primary answers a ping, and without root;
  * a box that has become the primary runs no pull and no rehearsal;
  * what the primary sends is judged before it runs («И-2d»): a bundle
    check_bundle.py refuses fails the pull before a copy is written and the
    rehearsal before a byte is unpacked, a compose render check_compose.py
    refuses stops the rehearsal before an image of the primary's runs, and
    --copy restores a copy with its own stamp's bundle;
  * a whole failover judges the copy's compose file before anything of it
    starts, waits for db, redis, backend and frontend and starts the rest
    after them, never stops on a bot that cannot start, and under --break-in
    starts with a new JWT secret, no bot token, no Drive token, no bot and no
    Telegram («И-2d»).

docker, ping and logger are replaced by stubs on PATH that record their
arguments (a failover adds id, curl, netplan, install, systemctl and sleep);
the fake docker answers `compose config --format json` with the file
FAKE_COMPOSE_JSON names, and the two judges run for real on this interpreter.
The scripts are not in the backend image, so inside the container these skip;
CI runs them from the checkout.
"""

import ast
import hashlib
import importlib.util
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
from datetime import datetime
from pathlib import Path

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from core import vault_seal
from core.timeutils import KYIV_TZ
from services import backup_job, vault_backup

ROOT = Path(__file__).resolve().parents[2]
STANDBY = ROOT / "scripts" / "standby"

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
    *"config --format json"*) cat "${FAKE_COMPOSE_JSON:-/dev/null}" ;;
    *"run --rm -i --network none --read-only"*) cat ;;
    *"services.vault_backup --seal-now --core"*) printf '%s\n' "${FAKE_VAULT_META:-}" ;;
    *"exec prometheya_vault_backup cat /vault-backups/"*) printf 'bytes of %s' "$4" ;;
    *working_dir*) echo "${FAKE_PROJECT_DIR:-}" ;;
    *com.docker.compose.project*) echo prometheya ;;
    *"config --images"*) printf 'img-b\\nimg-a\\nimg-a\\ncertbot/certbot@sha256:0\\n' ;;
    *"config --services"*) printf 'db\\nredis\\nbackend\\nfrontend\\nbot\\nmodel_worker\\ncertbot\\n' ;;
    *"ps --all --format"*)
        printf 'bot %s\\nmodel_worker running\\ncertbot running\\n' "${FAKE_BOT_STATE:-running}" ;;
    *"image inspect"*img-a*) echo sha256:aaa ;;
    *"image inspect"*img-b*) if [ "${FAKE_ALL_IMAGES:-0}" = 1 ]; then echo sha256:bbb; else echo; exit 1; fi ;;
    *"printenv POSTGRES_USER"*) echo admin ;;
    *"printenv POSTGRES_DB"*) echo prometheya ;;
    *pg_roles*) if [ "${FAKE_HAS_BACKUP_ROLE:-0}" = 1 ]; then echo 1; fi ;;
    *pg_dump*) echo "-- dump" ;;
    *"exec -i"*psql*) cat > /dev/null; printf 'alpha|1\\nbeta|2\\n' ;;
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
# The failover's own world (Box.as_root): root, the network tools that would
# change this machine, and the backend answering /health on 127.0.0.1.
FAKE_ID = """#!/bin/bash
if [ "$1" = "-u" ]; then echo 0; else exec /usr/bin/id "$@"; fi
"""
FAKE_RECORDER = """#!/bin/bash
printf '%s %s\\n' "$(basename "$0")" "$*" >> "$FAKE_CALLS"
"""
FAKE_CURL = """#!/bin/bash
printf 'curl %s\\n' "$*" >> "$FAKE_CALLS"
case "$*" in
    *"--config -"*) cat > /dev/null ;;
    *"/health"*) echo '{"status":"ok","scheduler":"running"}' ;;
esac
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
        self._stubs(
            ("docker", FAKE_DOCKER),
            ("ping", FAKE_PING),
            ("logger", FAKE_LOGGER),
            ("ip", FAKE_IP),
        )
        # Git Bash puts /mingw64/bin and /usr/bin before the PATH it was given,
        # so a stub named like a coreutils binary (id, sleep, install) or curl
        # would lose to the real one: every bash the scripts start reads this
        # file first and puts the stubs back in front.
        self.bash_env = tmp_path / "stubs-first.sh"
        self.bash_env.write_text(f'PATH="{_bash_path(self.bin)}:$PATH"\n')
        self.conf = tmp_path / "standby.conf"
        # The judges on this interpreter; the rehearsal under the repository's
        # own override, as the dev rehearsal runs it.
        self.conf.write_text(
            f'STANDBY_HOME="{_bash_path(self.home)}"\n'
            'PRIMARY_SSH=""\nSTANDBY_CHAT_IDS=""\nSTANDBY_PING_URL=""\nMIN_FREE_MB=0\n'
            f'PYTHON="{_bash_path(Path(sys.executable))}"\n'
            f'STANDBY_OVERRIDE="{_bash_path(ROOT / "docker-compose.standby.yml")}"\n'
            # The pinned signing key in tmp, never beside the repository's scripts.
            f'VAULT_SIGN_PUB="{_bash_path(tmp_path / "vault_sign.pub")}"\n'
        )
        self.sign_pub = tmp_path / "vault_sign.pub"
        # «И-5a-fix-2b»: lib.sh keeps it beside the pinned key.
        self.last_stamp = tmp_path / "vault_last_stamp"

    def _stubs(self, *stubs: tuple[str, str]) -> None:
        for name, body in stubs:
            stub = self.bin / name
            stub.write_bytes(body.encode())
            stub.chmod(0o755)

    def set(self, name: str, value: str) -> None:
        """One more line of standby.conf, over what is there."""
        with self.conf.open("a", encoding="utf-8") as conf:
            conf.write(f'{name}="{value}"\n')

    def as_root(self) -> None:
        """The failover's box: root, the network stubbed, the primary's address on eno1."""
        self._stubs(
            ("id", FAKE_ID),
            ("curl", FAKE_CURL),
            *((name, FAKE_RECORDER) for name in ("netplan", "install", "systemctl", "sleep")),
        )
        self.set("PRIMARY_IFACE", "eno1")

    @property
    def pulls(self) -> Path:
        return self.home / "pulls"

    def run(self, script: str, *args: str, **env: str) -> subprocess.CompletedProcess:
        environ = {
            k: v for k, v in os.environ.items() if k not in ("SSH_ORIGINAL_COMMAND", "SSH_CLIENT")
        }
        environ["PATH"] = str(self.bin) + os.pathsep + os.environ.get("PATH", "")
        environ["BASH_ENV"] = _bash_path(self.bash_env)
        environ["STANDBY_CONF"] = _bash_path(self.conf)
        environ["FAKE_CALLS"] = _bash_path(self.calls)
        environ.update(env)
        assert BASH is not None
        done = subprocess.run(  # noqa: S603 — our own script under a bash found above
            [BASH, _bash_path(STANDBY / script), *args],
            capture_output=True,
            stdin=subprocess.DEVNULL,
            env=environ,
            timeout=120,
        )
        done.out = done.stdout.decode("utf-8", "replace")  # type: ignore[attr-defined]
        done.err = done.stderr.decode("utf-8", "replace")  # type: ignore[attr-defined]
        return done

    def docker_calls(self) -> list[str]:
        return [line for line in self.calls.read_text().splitlines() if line.startswith("docker ")]

    def log(self, script: str) -> str:
        """The script's dated log: what a failover writes after its terminal is gone."""
        logs = sorted((self.home / "log").glob(f"{script}-*.log"))
        assert logs, f"no log of {script}"
        return logs[-1].read_text(encoding="utf-8")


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


def test_the_override_is_the_standbys_own_and_never_bundled():
    """«И-2d»: the law of the rehearsal is not the primary's to write."""
    lib = (STANDBY / "lib.sh").read_text(encoding="utf-8")
    assert _sh_string(lib, "STANDBY_OVERRIDE") == "$HERE/docker-compose.standby.yml"
    serve = (STANDBY / "serve.sh").read_text(encoding="utf-8")
    body = re.search(r"^do_bundle\(\) \{\n(.*?)^\}", serve, re.MULTILINE | re.DOTALL)
    assert body, "do_bundle() is not in serve.sh"
    assert "standby.yml" not in body.group(1)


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


COPY_SUFFIXES = (".sql.enc", ".counts", ".bundle.tar")


def _copies(pulls: Path, *stamps: str) -> None:
    pulls.mkdir(parents=True, exist_ok=True)
    for stamp in stamps:
        (pulls / f"{stamp}.sql.enc").write_bytes(b"x")
        (pulls / f"{stamp}.counts").write_text("alpha|1\n")
        (pulls / f"{stamp}.bundle.tar").write_bytes(b"x")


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
    (box.pulls / "2026-09-16_0930.bundle.tar").write_bytes(b"orphan")
    (box.pulls / "2026-10-04_1230.sql.enc.part").write_bytes(b"half")
    (box.pulls / "2026-10-04_1230.bundle.tar.part").write_bytes(b"half")
    # The one bundle of «И-2b», before every copy carried its own.
    (box.home / "state").mkdir()
    (box.home / "state" / "bundle.tar").write_bytes(b"old")

    done = box.run("pull.sh", "--prune-only", STANDBY_NOW="2026-10-04 12:00")
    assert done.returncode == 0, done.out + done.err

    assert sorted(p.name for p in box.pulls.iterdir()) == sorted(
        f"{stamp}{suffix}"
        for stamp in ("2026-09-20_0430-nightly", "2026-10-02_1430", "2026-10-04_1130")
        for suffix in COPY_SUFFIXES
    )
    assert not (box.home / "state" / "bundle.tar").exists()
    assert "видалено старих копій: 2" in done.out
    assert box.docker_calls() == []
    assert not (box.home / "run" / "lock").exists()


@needs_bash
def test_prune_never_deletes_the_newest_copy(box: Box):
    """A standby that stopped pulling for a month still holds its last copy."""
    _copies(box.pulls, "2026-08-01_1030", "2026-08-02_0430-nightly", "2026-08-03_1430")
    done = box.run("pull.sh", "--prune-only", STANDBY_NOW="2026-12-01 12:00")
    assert done.returncode == 0, done.out + done.err
    assert sorted(p.name for p in box.pulls.iterdir()) == sorted(
        f"2026-08-03_1430{suffix}" for suffix in COPY_SUFFIXES
    )


@needs_bash
def test_a_copy_without_its_bundle_is_not_the_newest(box: Box):
    """«И-2d»: a dump without the compose it was taken with is not a copy to restore."""
    _copies(box.pulls, "2026-10-03_1030")
    (box.pulls / "2026-10-04_1130.sql.enc").write_bytes(b"x")
    (box.pulls / "2026-10-04_1130.counts").write_text("alpha|1\n")
    done = box.run("pull.sh", "--prune-only", STANDBY_NOW="2026-12-01 12:00")
    assert done.returncode == 0, done.out + done.err
    # The complete one is the newest and stays; the incomplete one ages out.
    assert sorted(p.name for p in box.pulls.iterdir()) == sorted(
        f"2026-10-03_1030{suffix}" for suffix in COPY_SUFFIXES
    )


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


# --- what the primary sends, judged before it runs («И-2d») ----------------------

BUNDLE_ENV = "BACKUP_ENCRYPTION_KEY=test-key\nPOSTGRES_USER=admin\nPOSTGRES_DB=prometheya\n"


def _quarantine_blanks() -> tuple[str, ...]:
    spec = importlib.util.spec_from_file_location("check_compose", STANDBY / "check_compose.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return tuple(module.QUARANTINE_BLANKS)


def _compose_json(path: Path, **backend: object) -> str:
    """A render both modes pass: the backend in quarantine, plus whatever `backend` adds."""
    environment = {"QUARANTINE": "1", **dict.fromkeys(_quarantine_blanks(), "")}
    service = {"image": "prometheya-backend", "environment": environment, **backend}
    path.write_text(json.dumps({"services": {"backend": service}}), encoding="utf-8")
    return _bash_path(path)


def _bundle(
    path: Path,
    project: str = "prometheya",
    symlink: str | None = None,
    env: str = BUNDLE_ENV,
    secrets: tuple[str, ...] = (),
    vault: dict[str, bytes] | None = None,
) -> None:
    """A bundle as serve.sh writes one; `symlink` adds that member as a link to /etc/passwd.

    `vault` is the vault's members (`_vault_files`): the sealed copy, its
    meta, its signature and the sidecar's signing key («В-32», «И-5a-fix-2»).
    """
    files = {
        **(vault or {}),
        "./Backend/.env": env.encode(),
        "./docker-compose.yml": b"services: {}\n",
        "./scripts/db_roles.sql": b"-- roles\n",
        "./STANDBY_PROJECT": f"{project}\n".encode(),
        **{f"./Backend/secrets/{name}": b"{}\n" for name in secrets},
    }
    with tarfile.open(path, "w", format=tarfile.GNU_FORMAT) as archive:
        for name in (".", "./Backend", "./Backend/secrets", "./scripts"):
            directory = tarfile.TarInfo(name)
            directory.type = tarfile.DIRTYPE
            directory.mode = 0o700
            archive.addfile(directory)
        for name, data in files.items():
            member = tarfile.TarInfo(name)
            member.size = len(data)
            member.mode = 0o600
            archive.addfile(member, io.BytesIO(data))
        if symlink:
            link = tarfile.TarInfo(symlink)
            link.type = tarfile.SYMTYPE
            link.linkname = "/etc/passwd"
            archive.addfile(link)


def _copy(
    pulls: Path,
    stamp: str,
    project: str = "prometheya",
    symlink: str | None = None,
    env: str = BUNDLE_ENV,
    secrets: tuple[str, ...] = (),
    vault: dict[str, bytes] | None = None,
) -> None:
    pulls.mkdir(parents=True, exist_ok=True)
    (pulls / f"{stamp}.sql.enc").write_bytes(b"x")
    # The two tables the fake psql answers with, so a restore's count agrees.
    (pulls / f"{stamp}.counts").write_text("alpha|1\nbeta|2\n")
    _bundle(pulls / f"{stamp}.bundle.tar", project, symlink, env, secrets, vault)


def _primary(tmp_path: Path, *secrets: str) -> str:
    """The primary's checkout as serve.sh's `bundle` reads it."""
    root = tmp_path / "primary"
    (root / "Backend" / "secrets").mkdir(parents=True)
    (root / "scripts").mkdir()
    (root / "docker-compose.yml").write_text("services: {}\n")
    (root / "Backend" / ".env").write_text(BUNDLE_ENV)
    (root / "scripts" / "db_roles.sql").write_text("-- roles\n")
    for name in ("token.json", *secrets):
        (root / "Backend" / "secrets" / name).write_text("{}\n")
    return _bash_path(root)


@needs_bash
def test_a_full_pull_writes_three_files_of_one_stamp(box: Box, tmp_path: Path):
    done = box.run(
        "pull.sh",
        FAKE_PROJECT_DIR=_primary(tmp_path),
        FAKE_COMPOSE_JSON=_compose_json(tmp_path / "compose.json"),
    )
    assert done.returncode == 0, done.out + done.err
    names = sorted(p.name for p in box.pulls.iterdir())
    stamps = {name.split(".", 1)[0] for name in names}
    assert len(stamps) == 1, names
    (stamp,) = stamps
    assert names == sorted(f"{stamp}{suffix}" for suffix in COPY_SUFFIXES)
    with tarfile.open(box.pulls / f"{stamp}.bundle.tar") as archive:
        members = archive.getnames()
    assert "./Backend/secrets/token.json" in members and "./STANDBY_PROJECT" in members
    assert not any("standby" in name.lower() for name in members if name != "./STANDBY_PROJECT")
    # Both renders read: the base file, then the base file under this box's override.
    renders = [c for c in box.docker_calls() if "config --format json" in c]
    assert len(renders) == 2
    assert "docker-compose.standby.yml" not in renders[0]
    assert "docker-compose.standby.yml" in renders[1]
    assert not (box.home / "run" / "check").exists()
    assert not (box.home / "run" / "compose.json").exists()
    assert not (box.home / "state" / "bundle.tar").exists()


@needs_bash
def test_a_pull_carries_the_service_accounts_key_beside_the_token(box: Box, tmp_path: Path):
    """«И-7a»: the key deploy.yml writes rides in the bundle as the token always has."""
    done = box.run(
        "pull.sh",
        FAKE_PROJECT_DIR=_primary(tmp_path, "service-account.json"),
        FAKE_COMPOSE_JSON=_compose_json(tmp_path / "compose.json"),
    )
    assert done.returncode == 0, done.out + done.err
    (bundle,) = (p for p in box.pulls.iterdir() if p.name.endswith(".bundle.tar"))
    with tarfile.open(bundle) as archive:
        members = archive.getnames()
    assert "./Backend/secrets/service-account.json" in members
    assert "./Backend/secrets/token.json" in members


VAULT_META_NAME = "now/vault_20261024-110509.meta.json"
VAULT_MEMBERS = ("./vault-data.enc", "./vault-meta.json", "./vault-data.sig", "./vault-sign.pub")


@needs_bash
def test_a_pull_bundles_the_sidecar_s_sealed_copy_and_its_meta(box: Box, tmp_path: Path):
    """«В-32»: the bundle reads the vault only through the sidecar, sealed."""
    done = box.run(
        "pull.sh",
        FAKE_PROJECT_DIR=_primary(tmp_path),
        FAKE_COMPOSE_JSON=_compose_json(tmp_path / "compose.json"),
        FAKE_VAULT_META=VAULT_META_NAME,
    )
    assert done.returncode == 0, done.out + done.err
    (bundle,) = (p for p in box.pulls.iterdir() if p.name.endswith(".bundle.tar"))
    with tarfile.open(bundle) as archive:
        read = {
            name: archive.extractfile(name).read()  # type: ignore[union-attr]
            for name in VAULT_MEMBERS
        }
    # «И-5a-fix-2»: the copy's signature and the sidecar's signing key ride with it.
    assert read == {
        "./vault-data.enc": b"bytes of /vault-backups/now/vault_20261024-110509.core.enc",
        "./vault-meta.json": b"bytes of /vault-backups/" + VAULT_META_NAME.encode(),
        "./vault-data.sig": b"bytes of /vault-backups/now/vault_20261024-110509.core.enc.sig",
        "./vault-sign.pub": b"bytes of /vault-backups/sign.pub",
    }
    calls = "\n".join(box.docker_calls())
    assert "vault_data" not in calls, "the bundle never mounts the vault's data"


@needs_bash
@pytest.mark.parametrize(
    "answer", ["", "now/../../etc/shadow", "vault_20261024-0220.meta.json"], ids=str
)
def test_a_pull_goes_without_the_vault_when_the_sidecar_answers_no_copy(
    box: Box, tmp_path: Path, answer: str
):
    done = box.run(
        "pull.sh",
        FAKE_PROJECT_DIR=_primary(tmp_path),
        FAKE_COMPOSE_JSON=_compose_json(tmp_path / "compose.json"),
        FAKE_VAULT_META=answer,
    )
    assert done.returncode == 0, done.out + done.err
    (bundle,) = (p for p in box.pulls.iterdir() if p.name.endswith(".bundle.tar"))
    with tarfile.open(bundle) as archive:
        members = archive.getnames()
    assert not set(VAULT_MEMBERS) & set(members)
    assert not any(" cat /vault-backups/" in c for c in box.docker_calls())


@needs_bash
def test_a_pull_refuses_a_bundle_member_off_the_list_before_the_dump(box: Box, tmp_path: Path):
    done = box.run(
        "pull.sh",
        FAKE_PROJECT_DIR=_primary(tmp_path, "notes.txt"),
        FAKE_COMPOSE_JSON=_compose_json(tmp_path / "compose.json"),
    )
    assert done.returncode == 1
    assert (
        "ПОМИЛКА на кроці «налаштування стека»: пакет з основного:"
        " ./Backend/secrets/notes.txt — такого файла пакет не містить"
    ) in done.out
    assert list(box.pulls.iterdir()) == []
    assert not any(" pg_dump " in c for c in box.docker_calls())
    assert (box.home / "state" / "pull-failing").is_file()


@needs_bash
def test_a_pull_refuses_a_compose_the_standby_would_not_run(box: Box, tmp_path: Path):
    """The alarm comes at the hour the file changed, and the copies before it stand."""
    _copies(box.pulls, "2026-10-04_1130")
    done = box.run(
        "pull.sh",
        FAKE_PROJECT_DIR=_primary(tmp_path),
        FAKE_COMPOSE_JSON=_compose_json(tmp_path / "compose.json", privileged=True),
    )
    assert done.returncode == 1
    assert (
        "ПОМИЛКА на кроці «налаштування стека»: docker-compose.yml основного: backend — privileged"
    ) in done.out
    assert sorted(p.name for p in box.pulls.iterdir()) == sorted(
        f"2026-10-04_1130{suffix}" for suffix in COPY_SUFFIXES
    )
    assert not (box.home / "run" / "check").exists()
    assert not any(" pg_dump " in c for c in box.docker_calls())


@needs_bash
def test_a_rehearsal_unpacks_nothing_from_a_bundle_with_a_symlink(box: Box):
    _copy(box.pulls, "2026-10-04_1130", symlink="./Backend/secrets/token.json")
    done = box.run("rehearse.sh", "--copy", "2026-10-04_1130")
    assert done.returncode == 1
    assert (
        "ПОМИЛКА на кроці «розпакування»: пакет з основного:"
        " ./Backend/secrets/token.json — символьне посилання"
    ) in done.out
    assert not (box.home / "stack" / "prometheya").exists()
    assert not any(c.startswith("docker compose ") for c in box.docker_calls())


@needs_bash
def test_a_rehearsal_starts_no_image_of_a_compose_the_check_refuses(box: Box, tmp_path: Path):
    _copy(box.pulls, "2026-10-04_1130")
    done = box.run(
        "rehearse.sh",
        FAKE_COMPOSE_JSON=_compose_json(tmp_path / "compose.json", privileged=True),
    )
    assert done.returncode == 1
    assert (
        "ПОМИЛКА на кроці «образи і карантин»: docker-compose.yml основного: backend — privileged"
    ) in done.out
    calls = box.docker_calls()
    assert any("config --format json" in c and "docker-compose.standby.yml" in c for c in calls)
    assert not any("image inspect" in c or " up " in c or c.startswith("docker run") for c in calls)


@needs_bash
def test_a_named_copy_is_restored_with_its_own_stamps_bundle(box: Box, tmp_path: Path):
    """A primary that poisons its compose at 20:00 leaves every copy before 20:00 whole."""
    _copy(box.pulls, "2026-10-03_1030", project="older")
    _copy(box.pulls, "2026-10-04_1130")
    done = box.run(
        "rehearse.sh",
        "--copy",
        "2026-10-03_1030",
        FAKE_COMPOSE_JSON=_compose_json(tmp_path / "compose.json"),
    )
    composes = [c for c in box.docker_calls() if c.startswith("docker compose ")]
    assert composes, done.out + done.err
    assert all(c.startswith("docker compose -p older ") for c in composes), composes
    assert (box.home / "stack" / "older" / "STANDBY_PROJECT").is_file()
    assert not (box.home / "stack" / "prometheya").exists()


@needs_bash
def test_a_rehearsal_without_the_boxs_own_override_says_where_it_goes(box: Box, tmp_path: Path):
    _copy(box.pulls, "2026-10-04_1130")
    box.set("STANDBY_OVERRIDE", _bash_path(box.home / "absent.yml"))
    done = box.run(
        "rehearse.sh",
        FAKE_COMPOSE_JSON=_compose_json(tmp_path / "compose.json"),
    )
    assert done.returncode == 1
    assert (
        "ПОМИЛКА на кроці «образи і карантин»: на резервному немає"
        " ~/standby/docker-compose.standby.yml — скопіюйте його разом зі скриптами (install.md)"
    ) in done.out
    assert not any("config --format json" in c for c in box.docker_calls())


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


@needs_bash
def test_break_in_and_planned_are_refused_together(box: Box):
    done = box.run("failover.sh", "--planned", "--break-in", FAKE_PING_RC="1")
    assert done.returncode == 2
    assert "--planned і --break-in разом не буває" in done.out
    assert box.docker_calls() == []


# --- failover.sh to the end: the copy's compose judged, the core first («И-2d») ---

STAMP = "2026-10-04_1130"
BOT_TOKEN_LINE = "AUTH_BOT_TOKEN=123456:primary-bot-token\n"
OLD_SECRET = "the-primarys-own-jwt-secret-of-forty-characters"
OLD_HIK_SECRET = "the-primarys-own-door-webhook-secret"


def _failover(
    box: Box, tmp_path: Path, *args: str, compose: str | None = None, **env: str
) -> subprocess.CompletedProcess:
    """A whole failover on a box that already holds the primary's address (the ping skipped)."""
    box.as_root()
    return box.run(
        "failover.sh",
        *args,
        FAKE_PING_RC="1",
        FAKE_HOLDS_PRIMARY="1",
        FAKE_ALL_IMAGES="1",
        FAKE_COMPOSE_JSON=compose or _compose_json(tmp_path / "compose.json"),
        **env,
    )


def _ups(box: Box) -> list[str]:
    return [c for c in box.docker_calls() if " up " in c]


@needs_bash
def test_a_failover_waits_for_the_core_and_starts_the_rest_after(box: Box, tmp_path: Path):
    _copy(box.pulls, STAMP, env=BUNDLE_ENV + BOT_TOKEN_LINE)
    box.set("STANDBY_CHAT_IDS", "111")
    done = _failover(box, tmp_path)
    log = box.log("failover")
    assert done.returncode == 0, done.out + done.err + log
    calls = box.docker_calls()
    # The copy's own file judged as the plant runs it, before anything of it starts.
    renders = [i for i, c in enumerate(calls) if "config --format json" in c]
    ups = [i for i, c in enumerate(calls) if " up " in c]
    assert renders and ups and renders[0] < ups[0]
    assert not any("docker-compose.standby.yml" in c for c in calls)
    core, rest = _ups(box)[-2:]
    assert core.endswith("up -d --no-build --wait --wait-timeout 300 db redis backend frontend")
    assert rest.endswith("up -d --no-build bot model_worker certbot")
    assert "--wait" not in rest
    assert "бот: працює" in log and "обробник 3D-моделей: працює" in log
    assert (box.home / "run" / "PROMOTED").is_file()
    # An ordinary failover reports through the pulled bot token.
    assert any(
        line.startswith("curl ") and "--config -" in line
        for line in box.calls.read_text().splitlines()
    )


@needs_bash
def test_a_bot_that_cannot_start_never_stops_the_switch(box: Box, tmp_path: Path):
    """A token revoked at BotFather before the failover: the plant is up, the bot is named."""
    _copy(box.pulls, STAMP)
    done = _failover(box, tmp_path, FAKE_BOT_STATE="restarting")
    log = box.log("failover")
    assert done.returncode == 0, done.out + done.err + log
    assert (
        "бот: перезапускається — токен відкликано? Новий токен — у GitHub Secrets,"
        " далі деплой на цей сервер"
    ) in log
    assert (box.home / "run" / "PROMOTED").is_file()


@needs_bash
def test_a_failover_starts_nothing_of_a_compose_the_check_refuses(box: Box, tmp_path: Path):
    _copy(box.pulls, STAMP)
    done = _failover(
        box, tmp_path, compose=_compose_json(tmp_path / "compose.json", privileged=True)
    )
    assert done.returncode == 1
    assert (
        "ПОМИЛКА на кроці «compose і образи»: docker-compose.yml основного: backend — privileged"
    ) in done.out
    calls = box.docker_calls()
    assert not any(" up " in c or c.startswith("docker run") or "image inspect" in c for c in calls)
    assert not (box.home / "run" / "PROMOTED").exists()


@needs_bash
def test_a_break_in_failover_starts_without_the_primarys_keys(box: Box, tmp_path: Path):
    env = (
        BUNDLE_ENV
        + f"JWT_SECRET_KEY={OLD_SECRET}\n"
        + f"HIK_WEBHOOK_SECRET={OLD_HIK_SECRET}\n"
        + BOT_TOKEN_LINE
    )
    _copy(box.pulls, STAMP, env=env, secrets=("token.json", "service-account.json"))
    box.set("STANDBY_CHAT_IDS", "111 222")
    done = _failover(box, tmp_path, "--break-in")
    log = box.log("failover")
    assert done.returncode == 0, done.out + done.err + log
    backend = box.home / "stack" / "prometheya" / "Backend"
    values = dict(
        line.split("=", 1) for line in (backend / ".env").read_text().splitlines() if "=" in line
    )
    secret = values["JWT_SECRET_KEY"]
    assert re.fullmatch(r"[0-9a-f]{64}", secret)
    # F23: the door webhook's key is the intruder's too, and it is not the JWT secret.
    hik_secret = values["HIK_WEBHOOK_SECRET"]
    assert re.fullmatch(r"[0-9a-f]{64}", hik_secret)
    assert hik_secret != secret
    assert values["AUTH_BOT_TOKEN"] == ""
    assert values["BACKUP_ENCRYPTION_KEY"] == "test-key"
    # Neither Drive credential survives a break-in: the token nor the account's key.
    assert list((backend / "secrets").iterdir()) == []
    # No bot, and nothing through the pulled token even with chat ids set.
    assert _ups(box)[-1].endswith("up -d --no-build model_worker certbot")
    assert not any("--config" in line for line in box.calls.read_text().splitlines())
    assert "Telegram: вимкнено" in log
    assert "бот: не запущено (злам)" in log
    # The order is said on the terminal before the network moves, and kept in the log.
    assert "Злам: JWT-секрет новий" in done.out and "Злам: JWT-секрет новий" in log
    # The new secret is in the file and nowhere else.
    said = done.out + done.err + log + box.calls.read_text()
    assert secret not in said
    assert hik_secret not in said
    assert OLD_HIK_SECRET not in said
    assert "секрет вебхука Hik новий" in done.out


@needs_bash
def test_a_break_in_gives_a_copy_with_no_hik_line_a_new_secret_too(box: Box, tmp_path: Path):
    """A copy older than the line still comes up with a key nobody else has."""
    env = BUNDLE_ENV + f"JWT_SECRET_KEY={OLD_SECRET}\n" + BOT_TOKEN_LINE
    _copy(box.pulls, STAMP, env=env)
    done = _failover(box, tmp_path, "--break-in")
    assert done.returncode == 0, done.out + done.err + box.log("failover")
    lines = (box.home / "stack" / "prometheya" / "Backend" / ".env").read_text().splitlines()
    hik_lines = [line for line in lines if line.startswith("HIK_WEBHOOK_SECRET=")]
    assert len(hik_lines) == 1
    assert re.fullmatch(r"HIK_WEBHOOK_SECRET=[0-9a-f]{64}", hik_lines[0])


# --- the password vault's copy («И-5a», «В-32», «И-5a-fix-2») ------------------


VAULT_USERS, VAULT_ITEMS = 2, 3
VAULT_COPY_NAME = "vault_20261024-110509.core.enc"
PINNED_REFUSAL = (
    "підпис копії не збігається із закріпленим ключем (vault_sign.pub) — "
    "зміну ключа підтверджує власник руками"
)


def _vault_db() -> bytes:
    """A vault database with VAULT_USERS users and VAULT_ITEMS ciphers."""
    import sqlite3
    import tempfile

    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "db.sqlite3"
        connection = sqlite3.connect(path)
        connection.execute("CREATE TABLE users (uuid TEXT)")
        connection.execute("CREATE TABLE ciphers (uuid TEXT)")
        connection.executemany(
            "INSERT INTO users VALUES (?)", [(f"u{n}",) for n in range(VAULT_USERS)]
        )
        connection.executemany(
            "INSERT INTO ciphers VALUES (?)", [(f"c{n}",) for n in range(VAULT_ITEMS)]
        )
        connection.commit()
        connection.close()
        return path.read_bytes()


def _vault_meta(
    sealed: bytes,
    *,
    users: int = VAULT_USERS,
    items: int = VAULT_ITEMS,
    file: str = VAULT_COPY_NAME,
) -> dict:
    """The meta the sidecar writes beside a sealed copy («В-32»); `file` is its core copy."""
    return {
        "stamp": "20261024-110509",
        "sealed_at": "2026-10-24T11:05:09+03:00",
        "kind": "on-demand",
        "users": users,
        "items": items,
        "copies": {
            "core": {
                "file": file,
                "sha256": hashlib.sha256(sealed).hexdigest(),
            }
        },
    }


def _vault_tar(*, evil: bool) -> bytes:
    """The vault's copy as vault_backup.py writes it; `evil` adds a ../ member and a symlink."""
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w", format=tarfile.PAX_FORMAT) as archive:
        for name, data in (("db.sqlite3", _vault_db()), ("rsa_key.pem", b"key")):
            member = tarfile.TarInfo(name)
            member.size = len(data)
            member.mode = 0o644
            archive.addfile(member, io.BytesIO(data))
        if evil:
            escape = tarfile.TarInfo("../../etc/cron.d/x")
            escape.size = 1
            escape.mode = 0o644
            archive.addfile(escape, io.BytesIO(b"x"))
            link = tarfile.TarInfo("attachments")
            link.type = tarfile.SYMTYPE
            link.linkname = "/etc"
            archive.addfile(link)
    return buffer.getvalue()


def _standby_keys(tmp_path: Path) -> Path:
    """The standby's own pair the copies are sealed to, made here once per test."""
    folder = tmp_path / "standby-keys"
    if not (folder / vault_seal.KEY_FILE).exists():
        folder.mkdir(exist_ok=True)
        vault_seal.keygen(folder)
    return folder


def _signer(tmp_path: Path, name: str = "sidecar-sign") -> Ed25519PrivateKey:
    """A sidecar's signing key, made here as the sidecar makes its own."""
    folder = tmp_path / name
    folder.mkdir(exist_ok=True)
    return vault_seal.ensure_sign_key(folder)


def _sign_pub_text(signer: Ed25519PrivateKey) -> str:
    return vault_seal.sign_public_text(signer.public_key()) + "\n"


def _vault_files(
    tmp_path: Path,
    tar: bytes,
    *,
    meta: dict | None = None,
    items: int = VAULT_ITEMS,
    signer: Ed25519PrivateKey | None = None,
    sig: bool = True,
    name: str = VAULT_COPY_NAME,
) -> dict[str, bytes]:
    """The bundle's vault members as serve.sh writes them.

    The tar is sealed for real to the standby's key and signed by the sidecar's,
    so the box's own python opens and verifies it as it would on the standby.
    `name` is the file the sidecar signed it as -- and, unless `meta` says
    otherwise, the core file the meta names.
    """
    public_line = (_standby_keys(tmp_path) / vault_seal.PUB_FILE).read_text(encoding="ascii")
    sealed = io.BytesIO()
    vault_seal.seal_stream(io.BytesIO(tar), sealed, vault_seal.load_public(public_line))
    signer = signer or _signer(tmp_path)
    out = tmp_path / "sidecar-out"
    out.mkdir(exist_ok=True)
    copy = out / name
    copy.write_bytes(sealed.getvalue())
    vault_seal.sign_file(copy, signer)
    if meta is None:
        meta = _vault_meta(sealed.getvalue(), items=items, file=name)
    files = {
        "./vault-data.enc": sealed.getvalue(),
        "./vault-meta.json": json.dumps(meta).encode(),
        "./vault-sign.pub": _sign_pub_text(signer).encode(),
    }
    if sig:
        files["./vault-data.sig"] = (out / (name + vault_seal.SIG_SUFFIX)).read_bytes()
    return files


def _vault_extracts(box: Box) -> list[str]:
    return [c for c in box.docker_calls() if "_vault_data:/v" in c]


def _vault_key(box: Box, tmp_path: Path) -> Path:
    """The standby's private key in standby.conf: read by the host's python, never by docker."""
    key = _standby_keys(tmp_path) / vault_seal.KEY_FILE
    box.set("VAULT_KEY_FILE", _bash_path(key))
    return key


def _rehearse(box: Box, tmp_path: Path, **env: str) -> tuple[subprocess.CompletedProcess, str]:
    done = box.run(
        "rehearse.sh",
        FAKE_ALL_IMAGES="1",
        FAKE_COMPOSE_JSON=_compose_json(tmp_path / "compose.json"),
        **env,
    )
    return done, box.log("rehearse")


@needs_bash
def test_a_rehearsal_restores_the_vaults_copy_without_its_owners(box: Box, tmp_path: Path):
    key = _vault_key(box, tmp_path)
    _copy(box.pulls, STAMP, vault=_vault_files(tmp_path, _vault_tar(evil=False)))
    done, log = _rehearse(box, tmp_path)
    # The fake box has no backend to answer /health, so the run ends later, at
    # the stack's start; the vault's step is what is under test here.
    assert "ПОМИЛКА на кроці «сховище паролів»" not in log, done.out + done.err + log
    # The fake answers the db image with several lines, so one call spans lines.
    calls = box.calls.read_text()
    assert re.search(r"_vault_data:/v --entrypoint find .*?/v -mindepth 1 -delete", calls, re.S)
    assert re.search(r"_vault_data:/v --entrypoint tar .*?-x -o --no-same-permissions", calls, re.S)
    assert "сховище паролів відновлено в том prometheya_vault_data" in log
    # «И-5a-fix-2»: opened by this box's python, so no container ever runs the
    # opener or sees the key; the counts after the rebuild agree with the meta.
    assert "vault_seal" not in calls and key.name not in calls
    counted = f"сховище паролів: користувачів {VAULT_USERS}, записів {VAULT_ITEMS}"
    assert f"{counted} — як в описі копії" in log
    assert not list(box.home.rglob("vault-data.*")), "nothing of the copy stays on the box"
    assert not list(box.home.rglob("vault-sign.pub"))


@needs_bash
def test_the_first_copy_pins_its_signing_key_and_the_next_is_checked_by_it(
    box: Box, tmp_path: Path
):
    _vault_key(box, tmp_path)
    _copy(box.pulls, STAMP, vault=_vault_files(tmp_path, _vault_tar(evil=False)))
    fingerprint = vault_seal.fingerprint(_signer(tmp_path).public_key())
    _, first = _rehearse(box, tmp_path)
    assert (
        f"ключ підпису копій сховища закріплено вперше (TOFU): {_bash_path(box.sign_pub)}, "
        f"відбиток {fingerprint}"
    ) in first, first
    assert box.sign_pub.read_text(encoding="ascii") == _sign_pub_text(_signer(tmp_path))
    pinned = box.sign_pub.stat().st_mtime_ns
    # The next night's copy: a newer one («И-5a-fix-2b» refuses the same twice).
    newer = "vault_20261025-043012.core.enc"
    _copy(
        box.pulls,
        "2026-10-05_0430",
        vault=_vault_files(tmp_path, _vault_tar(evil=False), name=newer),
    )
    _, both = _rehearse(box, tmp_path)
    second = both[len(first) :]
    assert "закріплено вперше" not in second, second
    assert f"підпис копії {newer} перевірено закріпленим ключем, відбиток {fingerprint}" in second
    assert "сховище паролів відновлено" in second
    assert box.sign_pub.stat().st_mtime_ns == pinned, "the pin is written once"


@needs_bash
def test_a_copy_signed_by_another_key_is_refused_and_the_pin_stays(box: Box, tmp_path: Path):
    _vault_key(box, tmp_path)
    box.sign_pub.write_text(_sign_pub_text(_signer(tmp_path)), encoding="ascii")
    pinned = box.sign_pub.read_bytes()
    stranger = _signer(tmp_path, "stranger-sign")
    _copy(box.pulls, STAMP, vault=_vault_files(tmp_path, _vault_tar(evil=False), signer=stranger))
    done, log = _rehearse(box, tmp_path)
    assert done.returncode == 1
    assert "ПОМИЛКА на кроці «сховище паролів»" in log
    assert PINNED_REFUSAL in log
    assert _vault_extracts(box) == [], "the volume is never touched by a refused copy"
    assert box.sign_pub.read_bytes() == pinned
    assert not list(box.home.rglob("vault-data.*"))


@needs_bash
def test_a_copy_without_its_signature_is_never_opened(box: Box, tmp_path: Path):
    _vault_key(box, tmp_path)
    _copy(box.pulls, STAMP, vault=_vault_files(tmp_path, _vault_tar(evil=False), sig=False))
    done, log = _rehearse(box, tmp_path)
    assert done.returncode == 1
    assert "копія сховища паролів прийшла без підпису (vault-data.sig) — том не змінено" in log
    assert _vault_extracts(box) == []
    assert not box.sign_pub.exists(), "nothing is pinned from a refused copy"


@needs_bash
def test_a_box_without_python3_cryptography_names_the_package(box: Box, tmp_path: Path):
    """The host's python opens the copy; without `cryptography` it says what to install."""
    _vault_key(box, tmp_path)
    _copy(box.pulls, STAMP, vault=_vault_files(tmp_path, _vault_tar(evil=False)))
    shadow = tmp_path / "no-cryptography" / "cryptography"
    shadow.mkdir(parents=True)
    (shadow / "__init__.py").write_text(
        'raise ImportError("cryptography is not installed")\n', encoding="utf-8"
    )
    done, log = _rehearse(box, tmp_path, PYTHONPATH=str(shadow.parent))
    assert done.returncode == 1
    assert "немає python3-cryptography" in log
    assert "sudo apt install -y python3-cryptography" in log and "том не змінено" in log
    assert _vault_extracts(box) == []
    assert not box.sign_pub.exists()


@needs_bash
def test_a_sealed_copy_that_differs_from_its_meta_is_never_opened(box: Box, tmp_path: Path):
    _vault_key(box, tmp_path)
    vault = _vault_files(tmp_path, _vault_tar(evil=False), meta=_vault_meta(b"another"))
    _copy(box.pulls, STAMP, vault=vault)
    done, log = _rehearse(box, tmp_path)
    assert done.returncode == 1
    assert "ПОМИЛКА на кроці «сховище паролів»" in log
    assert "запечатана копія не збігається зі своїм описом (sha256)" in log
    assert not box.sign_pub.exists(), "a swapped copy never reaches the signature"
    assert _vault_extracts(box) == []


@needs_bash
def test_a_copy_whose_counts_differ_from_its_meta_is_refused(box: Box, tmp_path: Path):
    _vault_key(box, tmp_path)
    vault = _vault_files(tmp_path, _vault_tar(evil=False), items=VAULT_ITEMS + 1)
    _copy(box.pulls, STAMP, vault=vault)
    done, log = _rehearse(box, tmp_path)
    assert done.returncode == 1
    assert (
        f"після відкриття користувачів {VAULT_USERS}, записів {VAULT_ITEMS} — "
        f"а в описі копії {VAULT_USERS} і {VAULT_ITEMS + 1}"
    ) in log
    assert _vault_extracts(box) == []


@needs_bash
def test_no_key_on_the_standby_leaves_the_volume_alone(box: Box, tmp_path: Path):
    box.set("VAULT_KEY_FILE", _bash_path(tmp_path / "missing.key"))
    _copy(box.pulls, STAMP, vault=_vault_files(tmp_path, _vault_tar(evil=False)))
    done, log = _rehearse(box, tmp_path)
    assert done.returncode == 1
    assert "немає ключа копій сховища" in log and "«Ключ копій сховища»" in log
    assert _vault_extracts(box) == []


@needs_bash
def test_a_rehearsal_extracts_nothing_of_a_vault_copy_with_a_dot_dot_or_a_link(
    box: Box, tmp_path: Path
):
    _vault_key(box, tmp_path)
    _copy(box.pulls, STAMP, vault=_vault_files(tmp_path, _vault_tar(evil=True)))
    done, log = _rehearse(box, tmp_path)
    assert done.returncode == 1
    assert "ПОМИЛКА на кроці «сховище паролів»" in log
    assert "../../etc/cron.d/x — такого файла сховище не містить" in log
    assert "attachments — символьне посилання" in log
    assert _vault_extracts(box) == [], "the volume is never touched by a refused copy"


@needs_bash
def test_a_refused_vault_copy_never_stops_a_failover(box: Box, tmp_path: Path):
    _vault_key(box, tmp_path)
    _copy(box.pulls, STAMP, vault=_vault_files(tmp_path, _vault_tar(evil=True)))
    done = _failover(box, tmp_path)
    log = box.log("failover")
    assert done.returncode == 0, done.out + done.err + log
    assert "сховище паролів не відновлено — перемикання йде далі без нього" in log
    assert _vault_extracts(box) == []
    assert (box.home / "run" / "PROMOTED").is_file()


# --- the signed name and the stamp: never another copy, never older («И-5a-fix-2b»)

VAULT_STAMP = "20261024-110509"


@needs_bash
def test_a_signature_for_another_copy_than_the_meta_names_is_refused(box: Box, tmp_path: Path):
    """An older copy, validly signed, beside a meta that names a newer one."""
    _vault_key(box, tmp_path)
    tar = _vault_tar(evil=False)
    vault = _vault_files(tmp_path, tar)
    sealed = vault["./vault-data.enc"]
    newer = "vault_20261025-090000.core.enc"
    vault["./vault-meta.json"] = json.dumps(_vault_meta(sealed, file=newer)).encode()
    _copy(box.pulls, STAMP, vault=vault)
    done, log = _rehearse(box, tmp_path)
    assert done.returncode == 1
    assert "ПОМИЛКА на кроці «сховище паролів»" in log
    assert (
        f"сховище паролів: підпис належить копії {VAULT_COPY_NAME}, а опис веде до {newer}"
        " — том не змінено"
    ) in log
    assert _vault_extracts(box) == []
    assert not box.sign_pub.exists(), "nothing is pinned from a refused copy"
    assert not box.last_stamp.exists()
    assert not list(box.home.rglob("vault-data.*"))


@needs_bash
@pytest.mark.parametrize(
    "name",
    ["vault_20261024-110509.full.enc", "vault_backup.core.enc", "vault_2026102-110509.core.enc"],
)
def test_a_signed_name_of_another_shape_is_refused(box: Box, tmp_path: Path, name: str):
    """The meta names the very file that was signed -- but not one the sidecar ever writes."""
    _vault_key(box, tmp_path)
    _copy(box.pulls, STAMP, vault=_vault_files(tmp_path, _vault_tar(evil=False), name=name))
    done, log = _rehearse(box, tmp_path)
    assert done.returncode == 1
    assert (
        f"сховище паролів: назва копії {name} — не vault_<час>.core.enc, такої обробник копій"
        " не пише — том не змінено"
    ) in log
    assert _vault_extracts(box) == []
    assert not box.last_stamp.exists()


@needs_bash
@pytest.mark.parametrize(
    "last",
    ["20261025-000000", VAULT_STAMP, "20261024-1106"],
    ids=["older", "the-same", "a-later-night"],
)
def test_a_copy_that_is_not_newer_is_refused_with_both_stamps(box: Box, tmp_path: Path, last: str):
    _vault_key(box, tmp_path)
    box.last_stamp.write_text(f"{last}\n", encoding="ascii")
    _copy(box.pulls, STAMP, vault=_vault_files(tmp_path, _vault_tar(evil=False)))
    done, log = _rehearse(box, tmp_path)
    assert done.returncode == 1
    assert "ПОМИЛКА на кроці «сховище паролів»" in log
    assert (
        f"копія сховища паролів {VAULT_STAMP} не новіша за останню відновлену {last}"
        f" ({_bash_path(box.last_stamp)}) — старішу копію відновлюють лише навмисно,"
        " з --older-ok; том не змінено"
    ) in log
    assert _vault_extracts(box) == []
    assert box.last_stamp.read_text(encoding="ascii") == f"{last}\n"


@needs_bash
def test_older_ok_restores_the_older_copy_on_purpose_and_keeps_the_stamp(box: Box, tmp_path: Path):
    _vault_key(box, tmp_path)
    box.last_stamp.write_text("20261025-000000\n", encoding="ascii")
    before = box.last_stamp.stat().st_mtime_ns
    _copy(box.pulls, STAMP, vault=_vault_files(tmp_path, _vault_tar(evil=False)))
    done = box.run(
        "rehearse.sh",
        "--copy",
        STAMP,
        "--older-ok",
        FAKE_ALL_IMAGES="1",
        FAKE_COMPOSE_JSON=_compose_json(tmp_path / "compose.json"),
    )
    log = box.log("rehearse")
    assert "ПОМИЛКА на кроці «сховище паролів»" not in log, done.out + done.err + log
    assert (
        f"УВАГА: навмисно (--older-ok) відновлюю копію сховища паролів {VAULT_STAMP},"
        " НЕ НОВІШУ за останню відновлену 20261025-000000;"
    ) in log
    # Said on the terminal of whoever ran it, too.
    assert "УВАГА: навмисно (--older-ok)" in done.out
    assert "сховище паролів відновлено в том prometheya_vault_data" in log
    assert box.last_stamp.read_text(encoding="ascii") == "20261025-000000\n"
    assert box.last_stamp.stat().st_mtime_ns == before, "the stamp is not even rewritten"


@needs_bash
@pytest.mark.parametrize("last", [None, "20261023-2230"], ids=["first-restore", "an-older-night"])
def test_a_newer_copy_moves_the_stamp_through_a_rename(box: Box, tmp_path: Path, last: str | None):
    _vault_key(box, tmp_path)
    if last is not None:
        box.last_stamp.write_text(f"{last}\n", encoding="ascii")
    _copy(box.pulls, STAMP, vault=_vault_files(tmp_path, _vault_tar(evil=False)))
    # The clock is pinned a day after VAULT_STAMP: on the real clock the copy ages past
    # VAULT_STALE_DAYS and the «УВАГА» check below fails on the calendar alone (26.10.2026).
    done, log = _rehearse(box, tmp_path, STANDBY_NOW="2026-10-25 12:00")
    assert "ПОМИЛКА на кроці «сховище паролів»" not in log, done.out + done.err + log
    assert "сховище паролів відновлено в том prometheya_vault_data" in log
    assert box.last_stamp.read_text(encoding="ascii") == f"{VAULT_STAMP}\n"
    assert f"остання відновлена копія сховища: {VAULT_STAMP}" in log
    assert not list(tmp_path.glob("vault_last_stamp.*")), "no temp file left behind"
    if os.name == "posix":
        assert box.last_stamp.stat().st_mode & 0o777 == 0o644
    assert "УВАГА" not in log


@needs_bash
def test_a_damaged_stamp_file_refuses_rather_than_guesses(box: Box, tmp_path: Path):
    _vault_key(box, tmp_path)
    box.last_stamp.write_text("yesterday\n", encoding="ascii")
    _copy(box.pulls, STAMP, vault=_vault_files(tmp_path, _vault_tar(evil=False)))
    done, log = _rehearse(box, tmp_path)
    assert done.returncode == 1
    assert f"файл {_bash_path(box.last_stamp)} пошкоджено («yesterday»)" in log
    assert _vault_extracts(box) == []
    assert box.last_stamp.read_text(encoding="ascii") == "yesterday\n"


@needs_bash
def test_a_failover_to_an_older_copy_restores_its_vault_only_with_older_ok(
    box: Box, tmp_path: Path
):
    """--break-in --copy <before the attack> is the case this exists for."""
    _vault_key(box, tmp_path)
    box.last_stamp.write_text("20261025-000000\n", encoding="ascii")
    _copy(box.pulls, STAMP, vault=_vault_files(tmp_path, _vault_tar(evil=False)))
    done = _failover(box, tmp_path, "--copy", STAMP)
    log = box.log("failover")
    assert done.returncode == 0, done.out + done.err + log
    assert "не новіша за останню відновлену 20261025-000000" in log
    assert "сховище паролів не відновлено — перемикання йде далі без нього" in log
    assert _vault_extracts(box) == []


@needs_bash
def test_a_failover_with_older_ok_restores_the_vault_of_the_chosen_copy(box: Box, tmp_path: Path):
    _vault_key(box, tmp_path)
    box.last_stamp.write_text("20261025-000000\n", encoding="ascii")
    _copy(box.pulls, STAMP, vault=_vault_files(tmp_path, _vault_tar(evil=False)))
    done = _failover(box, tmp_path, "--copy", STAMP, "--older-ok")
    log = box.log("failover")
    assert done.returncode == 0, done.out + done.err + log
    assert "УВАГА: навмисно (--older-ok)" in log
    assert "сховище паролів відновлено в том prometheya_vault_data" in log
    assert box.last_stamp.read_text(encoding="ascii") == "20261025-000000\n"


# --- the nightly report: a copy that stopped coming («И-5a-fix-2b») ---------------

# The rehearsal to its last line: /health answers in quarantine, the site with 200.
FAKE_CURL_QUARANTINE = """#!/bin/bash
printf 'curl %s\\n' "$*" >> "$FAKE_CALLS"
case "$*" in
    *"/health"*) echo '{"status":"ok","scheduler":"quarantine"}' ;;
    *"127.0.0.1:3000"*) printf 200 ;;
esac
"""
STALE_WORDS = "Найновішій копії сховища 3 дн. — обробник копій на основному сервері міг зупинитися"


@needs_bash
@pytest.mark.parametrize(
    ("now", "stale"), [("2026-10-27 12:00", True), ("2026-10-25 12:00", False)], ids=["3d", "1d"]
)
def test_the_nightly_report_says_when_the_newest_vault_copy_is_old(
    box: Box, tmp_path: Path, now: str, stale: bool
):
    """A primary that stops making copies sends bundles without the vault, and every check passes."""
    box._stubs(("curl", FAKE_CURL_QUARANTINE))
    box.last_stamp.write_text(f"{VAULT_STAMP}\n", encoding="ascii")
    _copy(box.pulls, STAMP)
    done, log = _rehearse(box, tmp_path, STANDBY_NOW=now)
    assert done.returncode == 0, done.out + done.err + log
    assert "сховища паролів у пакеті немає — пропущено" in log
    (report,) = [line for line in log.splitlines() if "✅ Резервний сервер: копію" in line]
    if stale:
        assert f"УВАГА: {STALE_WORDS}" in log
        assert report.endswith(f"образ бекенда . {STALE_WORDS}."), report
    else:
        assert "Найновішій копії сховища" not in log
        assert report.endswith("образ бекенда ."), report


@needs_bash
def test_no_vault_ever_restored_is_never_called_old(box: Box, tmp_path: Path):
    """Before «Ш-15» there is no copy at all, and nothing to call old."""
    box._stubs(("curl", FAKE_CURL_QUARANTINE))
    _copy(box.pulls, STAMP)
    done, log = _rehearse(box, tmp_path, STANDBY_NOW="2026-12-31 12:00")
    assert done.returncode == 0, done.out + done.err + log
    assert "Найновішій копії сховища" not in log


# --- the opener and the cage: no bash needed («И-5a-fix-2») --------------------


def test_the_standbys_opener_is_the_backends_own_byte_for_byte():
    """The box opens copies with this file and its own python, never with an image."""
    backend = ROOT / "Backend" / "core" / "vault_seal.py"
    assert (STANDBY / "vault_seal.py").read_bytes() == backend.read_bytes(), (
        "scripts/standby/vault_seal.py differs from Backend/core/vault_seal.py -- copy it over"
    )


def test_the_standby_knows_the_sidecars_copy_names_and_no_other():
    """«И-5a-fix-2b»: check_bundle.py's shape is vault_backup.py's, and so is lib.sh's stamp."""
    spec = importlib.util.spec_from_file_location(
        "standby_check_bundle", STANDBY / "check_bundle.py"
    )
    assert spec and spec.loader
    check_bundle = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(check_bundle)
    assert check_bundle.NIGHTLY_STAMP == vault_backup.NIGHTLY_STAMP
    assert check_bundle.ON_DEMAND_STAMP == vault_backup.ON_DEMAND_STAMP
    moment = datetime(2026, 10, 24, 2, 20, 15, tzinfo=KYIV_TZ)
    for form in (vault_backup.NIGHTLY_STAMP, vault_backup.ON_DEMAND_STAMP):
        name = f"vault_{moment.strftime(form)}.core.enc"
        assert vault_backup.COPY_NAME.fullmatch(name), name
        assert check_bundle.VAULT_CORE_NAME.fullmatch(name), name
    for name in ("vault_20261024-0220.full.enc", "vault_20261024-0220.meta.json"):
        assert vault_backup.COPY_NAME.fullmatch(name)
        assert not check_bundle.VAULT_CORE_NAME.fullmatch(name), "only the core copy is restored"
    lib = (STANDBY / "lib.sh").read_text(encoding="utf-8")
    assert '[[ "$1" =~ ^[0-9]{8}-[0-9]{4}([0-9]{2})?$ ]]' in lib


def test_the_opener_imports_only_the_standard_library_and_cryptography(tmp_path: Path):
    tree = ast.parse((ROOT / "Backend" / "core" / "vault_seal.py").read_text(encoding="utf-8"))
    roots: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            roots |= {alias.name.split(".")[0] for alias in node.names}
        elif isinstance(node, ast.ImportFrom):
            assert node.level == 0, "a relative import would not resolve beside the scripts"
            roots.add((node.module or "").split(".")[0])
    assert roots - set(sys.stdlib_module_names) == {"cryptography"}
    # And it runs on its own: isolated, from a folder that holds nothing else.
    done = subprocess.run(  # noqa: S603 — this interpreter, the file under test
        [sys.executable, "-I", str(STANDBY / "vault_seal.py"), "keygen", "--dir", str(tmp_path)],
        capture_output=True,
        cwd=tmp_path,
        timeout=60,
    )
    assert done.returncode == 0, done.stderr.decode("utf-8", "replace")
    assert (tmp_path / vault_seal.PUB_FILE).is_file()


CAGED_SCRIPTS = ("lib.sh", "rehearse.sh", "failover.sh")
# What a container of the primary's images may never see of this box.
NEVER_MOUNTED = (
    "VAULT_KEY_FILE",
    "standby.conf",
    "STANDBY_CONF",
    "vault_sign.pub",
    "VAULT_SIGN_PUB",
    "vault_last_stamp",
    "VAULT_LAST_STAMP",
    "HERE",
)


def _docker_runs(text: str) -> list[str]:
    """Every logical line that starts a container, its continuations joined."""
    joined = re.sub(r"\\\n[ \t]*", " ", text)
    return [
        line
        for line in joined.splitlines()
        if re.search(r"\bdocker run\b", line) and not line.lstrip().startswith("#")
    ]


def test_every_container_of_the_primarys_images_is_caged_and_mounts_nothing_of_the_box():
    runs = 0
    for name in CAGED_SCRIPTS:
        for line in _docker_runs((STANDBY / name).read_text(encoding="utf-8")):
            runs += 1
            where = f"{name}: {line.strip()}"
            assert "--cap-drop ALL" in line, where
            assert "--security-opt no-new-privileges" in line, where
            mounts = re.findall(r"(?:-v|--volume|--mount)[ =](\S+)", line)
            assert not [m for m in mounts if any(word in m for word in NEVER_MOUNTED)], where
            assert "VAULT_KEY_FILE" not in line, where
    # seal_with, the certificate, the vault's emptying and unpacking, the roles,
    # the quarantine probe: a run that is not seen here is not caged either.
    assert runs >= 6
