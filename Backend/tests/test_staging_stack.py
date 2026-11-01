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
import re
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


def test_staging_publishes_nothing_onto_the_plant_lan():
    """Same rule as production's db, and it bites harder: this copy IS payroll."""
    quoted = re.findall(r'^\s*- "([^"]+)"\s*$', STAGING.read_text(encoding="utf-8"), re.M)
    ports = [entry for entry in quoted if re.match(r"^[\d.]*:?\d+:\d+$", entry)]
    assert ports, "the staging database publishes no port at all -- the script cannot reach it"
    for entry in ports:
        assert entry.startswith("127.0.0.1:"), f"{entry} is reachable from the plant LAN"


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


def test_the_rehearsal_dumps_with_the_same_flags_as_the_backup():
    """
    --no-owner above all: production's dump says `OWNER TO admin`, and there is
    no `admin` role in the staging container. The backup learned each of these
    flags the hard way; the rehearsal must not have to relearn them.
    """
    from services.backup_job import PG_DUMP_FLAGS

    assert ROOT is not None
    spec = importlib.util.spec_from_file_location(
        "staging_migrate", ROOT / "scripts" / "staging_migrate.py"
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    assert module.PG_DUMP_FLAGS == PG_DUMP_FLAGS


def test_the_rehearsal_waits_for_the_real_server_not_the_init_one():
    """
    A fresh volume's init runs a socket-only server that creates the database
    and restarts. A socket probe called it ready and the first rehearsal died on
    «createdb: database "prometheya_staging" already exists» (31.10.2026);
    only a TCP probe waits for the server that stays.
    """
    assert ROOT is not None
    spec = importlib.util.spec_from_file_location(
        "staging_migrate", ROOT / "scripts" / "staging_migrate.py"
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    probe = module.READY_PROBE
    assert "pg_isready" in probe
    assert probe[probe.index("-h") + 1] == "127.0.0.1"
