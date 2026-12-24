"""
Structural pin: the staging stack stays one database and nothing else (C-9).

`docker-compose.staging.yml` exists so a migration meets the plant's real data
on a copy before it meets it during a deploy. The temptation, the first time
somebody wants to click through the rehearsed database, is to add a backend to
it -- and that is the one change that turns a safety net into an outage:

  * the API image starts APScheduler inside the process, so a second one runs
    the 17:40 export and the 04:00 backup a second time, reading a stale copy
    and writing to the real Google Drive and the real Telegram chat;
  * a second bot is invariant 12 -- two pollers on one token steal each other's
    Telegram updates, and the plant's logins start failing at random.

Neither announces itself. The export simply runs twice and the second one wins.
So the shape of the file is pinned here rather than left to a reviewer noticing.

Read as text, not through PyYAML: the backend does not depend on a YAML parser
and this check is not worth adding one for. The file is ours and its indentation
is fixed, which is exactly the case where a regex is honest.
"""

import importlib.util
import os
import re
import subprocess
from pathlib import Path

import pytest


def _repo_root() -> Path | None:
    """
    The checkout, or None when pytest is running from inside the image.

    `.dockerignore` keeps the compose files out of the backend image on purpose
    (invariant 27), so a container run has nothing to look at. CI runs pytest
    from a full checkout, which is where this test does its work.
    """
    for candidate in Path(__file__).resolve().parents:
        if (candidate / "docker-compose.yml").is_file():
            return candidate
    return None


ROOT = _repo_root()
pytestmark = pytest.mark.skipif(
    ROOT is None, reason="the compose files are not in the backend image -- run from a checkout"
)

STAGING = (ROOT or Path()) / "docker-compose.staging.yml"
PRODUCTION = (ROOT or Path()) / "docker-compose.yml"


def _services(compose: Path) -> list[str]:
    """Top-level service names: two-space-indented keys under `services:`."""
    inside = False
    names: list[str] = []
    for line in compose.read_text(encoding="utf-8").splitlines():
        if re.match(r"^[a-z]", line):
            inside = line.startswith("services:")
            continue
        match = re.match(r"^  ([a-z][a-z0-9_-]*):\s*$", line)
        if inside and match:
            names.append(match.group(1))
    return names


def test_the_staging_stack_holds_only_a_database_and_a_one_shot_migration():
    assert sorted(_services(STAGING)) == ["migrate", "staging-db"]


def test_the_migration_runner_cannot_start_by_accident():
    """`up` must not reach it -- only an explicit `run --rm migrate`."""
    body = STAGING.read_text(encoding="utf-8").split("  migrate:", 1)[1]
    assert 'profiles: ["migrate"]' in body

    # And it must not inherit prestart.sh, which ends in `exec uvicorn` -- the
    # scheduler again, this time hidden inside the entrypoint.
    assert 'entrypoint: ["alembic"]' in body


def test_staging_publishes_no_port_at_all():
    """«M2-21b» (F22): not even loopback -- this copy IS payroll.

    Every step of the rehearsal runs through `docker exec` or the stack's own
    network, so a published port only gives the copy one more door.
    """
    text = STAGING.read_text(encoding="utf-8")
    assert re.search(r"^\s*ports:", text, re.M) is None
    assert re.search(r'^\s*- "?[\d.]*:?\d+:\d+"?\s*$', text, re.M) is None


def test_the_staging_password_is_no_constant_in_a_committed_file():
    """F22: the superuser's password is minted per run and read from a secret."""
    text = STAGING.read_text(encoding="utf-8")
    assert "POSTGRES_PASSWORD:" not in text
    assert "POSTGRES_PASSWORD_FILE: /run/secrets/staging_pg_password" in text
    assert "staging:staging@" not in text
    assert "${STAGING_PASSWORD_FILE" in text
    assert "${STAGING_PASSWORD:-}" in text


def test_staging_is_its_own_compose_project():
    """
    Without `name:`, both files land in the project named after the directory,
    and every staging command then reports the plant's containers as orphans.
    A `down --remove-orphans` typed at that warning stops the factory.
    """
    assert re.search(r"^name: prometheya-staging$", STAGING.read_text(encoding="utf-8"), re.M)


def test_staging_never_shares_production_names_or_storage():
    """A shared volume would put the rehearsal inside the plant's data directory."""
    staging = STAGING.read_text(encoding="utf-8")
    production = PRODUCTION.read_text(encoding="utf-8")

    assert "prometheya_staging_postgres" in staging
    assert "container_name: prometheya_postgres" not in staging

    assert "staging-pgdata:/var/lib/postgresql/data" in staging
    assert re.search(r"^\s*- pgdata:", staging, re.M) is None

    # And it must not read the plant's env file: that is where the real
    # POSTGRES_PASSWORD lives, and a rehearsal has no business holding it.
    assert "./Backend/.env" in production
    assert "./Backend/.env" not in staging


def _script():
    """scripts/staging_migrate.py as a module (scripts/ is not a package)."""
    assert ROOT is not None
    spec = importlib.util.spec_from_file_location(
        "staging_migrate", ROOT / "scripts" / "staging_migrate.py"
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_rehearsal_dumps_with_the_same_flags_as_the_backup():
    """
    --no-owner above all: production's dump says `OWNER TO admin`, and there is
    no `admin` role in the staging container. The backup learned each of these
    flags the hard way; the rehearsal must not have to relearn them.
    """
    from services.backup_job import PG_DUMP_FLAGS

    assert _script().PG_DUMP_FLAGS == PG_DUMP_FLAGS


def test_the_rehearsal_waits_for_the_real_server_not_the_init_one():
    """
    A fresh volume's init runs a socket-only server that creates the database
    and restarts. A socket probe called it ready and the first rehearsal died on
    «createdb: database "prometheya_staging" already exists» (31.10.2026);
    only a TCP probe waits for the server that stays.
    """
    probe = _script().READY_PROBE
    assert "pg_isready" in probe
    assert probe[probe.index("-h") + 1] == "127.0.0.1"


# --------------------------------------------------------------------------
# «M2-21b» (F22): a password per run, no port, teardown by default
# --------------------------------------------------------------------------


def test_the_password_is_new_every_run_and_only_its_owner_reads_it(tmp_path):
    module = _script()
    first = module.mint_password(tmp_path / "one")
    second = module.mint_password(tmp_path / "two")

    assert first.name == second.name == "staging_pg_password"
    one, two = first.read_text(encoding="ascii"), second.read_text(encoding="ascii")
    assert one != two
    # 32 random bytes in URL-safe base64: nothing to quote inside DATABASE_URL.
    assert len(one) >= 43 and re.fullmatch(r"[A-Za-z0-9_-]+", one)
    assert "staging" not in one

    # A file left by an earlier run is overwritten, not reused.
    again = module.mint_password(tmp_path / "one")
    assert again.read_text(encoding="ascii") != one

    if os.name != "nt":  # Windows has no POSIX mode bits to assert
        assert first.stat().st_mode & 0o777 == 0o600
        assert again.stat().st_mode & 0o777 == 0o600


class _Docker:
    """Stands in for every `docker` call of one rehearsal and records it.

    Every call succeeds and says nothing, but for two things a run that dumps
    the live database needs: the live container is running, and a command whose
    output goes into a file writes one line there. No staging container exists.
    """

    def __init__(self) -> None:
        self.calls: list[tuple[list[str], dict]] = []

    def __call__(self, argv, **kwargs):
        self.calls.append((list(argv), kwargs))
        text = kwargs.get("text") or kwargs.get("encoding")
        said = ""
        if argv[:2] == ["docker", "ps"] and "name=^prometheya_postgres$" in argv:
            said = "prometheya_postgres\n"
        if hasattr(kwargs.get("stdout"), "write"):
            kwargs["stdout"].write(b"SELECT 1;\n")
        return subprocess.CompletedProcess(
            argv, 0, said if text else said.encode(), "" if text else b""
        )

    def argvs(self) -> list[list[str]]:
        return [argv for argv, _ in self.calls]


def _rehearse(monkeypatch, tmp_path, *flags: str):
    module = _script()
    docker = _Docker()
    monkeypatch.setattr(module.subprocess, "run", docker)
    dump = tmp_path / "prod.sql"
    dump.write_text("SELECT 1;\n", encoding="utf-8")
    secret_dir = tmp_path / "run"
    code = module.main(
        ["--from-dump", str(dump), "--no-build", "--secret-dir", str(secret_dir), *flags]
    )
    return module, docker, code, secret_dir / "staging_pg_password"


def test_no_command_publishes_a_port_or_carries_the_password(monkeypatch, tmp_path):
    _, docker, code, password_file = _rehearse(monkeypatch, tmp_path, "--keep")
    assert code == 0
    password = password_file.read_text(encoding="ascii")
    seen: list[str] = []

    for argv in docker.argvs():
        seen.extend(argv)
        assert "-p" not in argv and "--publish" not in argv and "-P" not in argv, argv
        assert not any(password in part for part in argv), "the password is on a command line"
        assert not any("PGPASSWORD=" in part and "$(cat" not in part for part in argv), argv
    assert "up" in seen and "migrate" in seen

    # Only the migrate run gets the password itself, for its DATABASE_URL;
    # every compose call knows where the file lies.
    compose = [(argv, kw) for argv, kw in docker.calls if argv[:2] == ["docker", "compose"]]
    assert compose
    for argv, kw in compose:
        assert kw["env"]["STAGING_PASSWORD_FILE"].endswith("staging_pg_password")
        assert ("STAGING_PASSWORD" in kw["env"]) == ("migrate" in argv)
    migrate_env = next(kw["env"] for argv, kw in compose if "migrate" in argv)
    assert migrate_env["STAGING_PASSWORD"] == password


def test_the_stack_and_the_password_go_at_the_end_by_default(monkeypatch, tmp_path):
    _, docker, code, password_file = _rehearse(monkeypatch, tmp_path)
    assert code == 0
    assert docker.argvs()[-1][-2:] == ["down", "-v"]
    assert not password_file.exists()


def test_down_is_still_accepted_and_keep_leaves_everything_standing(monkeypatch, tmp_path):
    _, docker, code, password_file = _rehearse(monkeypatch, tmp_path, "--down")
    assert code == 0 and docker.argvs()[-1][-2:] == ["down", "-v"]
    assert not password_file.exists()

    kept = tmp_path / "kept"
    kept.mkdir()
    _, docker, code, password_file = _rehearse(monkeypatch, kept, "--keep")
    assert code == 0
    assert not any(argv[-2:] == ["down", "-v"] for argv in docker.argvs())
    assert password_file.exists()


def test_a_failed_rehearsal_still_takes_the_copy_down(monkeypatch, tmp_path):
    module = _script()
    docker = _Docker()

    def failing(argv, **kwargs):
        result = docker(argv, **kwargs)
        if "migrate" in argv:
            return subprocess.CompletedProcess(argv, 1, None, None)
        return result

    monkeypatch.setattr(module.subprocess, "run", failing)
    dump = tmp_path / "prod.sql"
    dump.write_text("SELECT 1;\n", encoding="utf-8")
    with pytest.raises(SystemExit) as stopped:
        module.main(["--from-dump", str(dump), "--no-build"])
    assert stopped.value.code == 1
    assert docker.argvs()[-1][-2:] == ["down", "-v"]


# --------------------------------------------------------------------------
# «И-19»: the live password is never read, a dropped table is lost rows
# --------------------------------------------------------------------------


def test_the_live_dump_neither_reads_nor_passes_the_live_password(monkeypatch, tmp_path):
    """
    A14-14: `-e PGPASSWORD=<value>` stood on a command line, where `ps` shows it
    to every account of the server. The dump now runs through the container's own
    socket, as the user and on the database its own environment names.

    ROOT is pointed at a folder of this test before `main` runs. That is a safety
    rule: were the script ever to read `Backend/.env` again, it finds the canary
    here and never a real password.
    """
    canary = "canary-of-the-live-password"
    env_file = tmp_path / "Backend" / ".env"
    env_file.parent.mkdir()
    env_file.write_text(
        f"POSTGRES_USER=live\nPOSTGRES_PASSWORD={canary}\nPOSTGRES_DB=live_db\n", encoding="utf-8"
    )
    module = _script()
    docker = _Docker()
    monkeypatch.setattr(module, "ROOT", tmp_path)
    monkeypatch.setattr(module.subprocess, "run", docker)

    assert module.main(["--no-build", "--secret-dir", str(tmp_path / "run")]) == 0

    for argv, kwargs in docker.calls:
        assert not any(canary in part for part in argv), argv
        assert not any(canary in value for value in (kwargs.get("env") or {}).values()), argv
        if "prometheya_postgres" in argv:
            assert not any("PGPASSWORD" in part for part in argv), argv

    dumps = [argv for argv in docker.argvs() if any("pg_dump" in part for part in argv)]
    assert len(dumps) == 1 and "prometheya_postgres" in dumps[0]
    assert any('-U "$POSTGRES_USER" -d "$POSTGRES_DB"' in part for part in dumps[0])
    assert tuple(dumps[0][-len(module.PG_DUMP_FLAGS) :]) == module.PG_DUMP_FLAGS


def test_a_dropped_table_that_held_rows_is_lost_rows(capsys):
    """A8-7: 900 rows went with their table and the rehearsal said 0."""
    assert _script().report({"x": 900}, {}, "a", "b", 1.0) == 1
    said = capsys.readouterr()
    assert "dropped    x (900 rows)" in said.out
    assert "900 real rows would disappear from x" in said.err


def test_a_dropped_empty_table_loses_nothing(capsys):
    assert _script().report({"x": 0}, {}, "a", "b", 1.0) == 0
    said = capsys.readouterr()
    assert "dropped    x" in said.out
    assert said.err == ""


def test_a_table_that_shrank_is_still_lost_rows(capsys):
    assert _script().report({"x": 5}, {"x": 3}, "a", "b", 1.0) == 1
    assert "LOST  x: 5 -> 3" in capsys.readouterr().out

    # Both at once: one total and both names.
    assert _script().report({"x": 5, "y": 7}, {"x": 3}, "a", "b", 1.0) == 1
    assert "9 real rows would disappear from x, y" in capsys.readouterr().err
