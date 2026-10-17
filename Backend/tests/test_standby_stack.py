"""
Structural pin: the standby's override starts a backend that sends nothing («И-2a»).

`docker-compose.standby.yml` is laid over the base file by the standby's nightly
rehearsal (scripts/standby/rehearse.sh, «И-2b»). It is the one place outside the
plant where a backend is started against the plant's data with the plant's
`.env` -- the thing `test_staging_stack.py` forbids staging outright. What makes
it safe is in this file and nowhere else:

  * `QUARANTINE=1` on the backend -- no scheduler, no Telegram, no Drive, no
    watchdog ping, no Sentry (core/quarantine.py, pinned by test_quarantine.py);
  * every outbound credential the deploy writes into `Backend/.env` blanked on
    top of it, so a hole in the flag still has nothing to send with;
  * the bot, the model worker and certbot behind a profile nobody names, so a
    plain `up -d` with the override cannot start a second poller on the
    plant's token or a renewal against the plant's certificate.

Read as text, not through PyYAML, for the reason test_staging_stack.py gives.
"""

import re
from pathlib import Path

import pytest


def _repo_root() -> Path | None:
    """The checkout, or None inside the image (`.dockerignore` keeps compose out)."""
    for candidate in Path(__file__).resolve().parents:
        if (candidate / "docker-compose.yml").is_file():
            return candidate
    return None


ROOT = _repo_root()
pytestmark = pytest.mark.skipif(
    ROOT is None, reason="the compose files are not in the backend image -- run from a checkout"
)

STANDBY = (ROOT or Path()) / "docker-compose.standby.yml"
PRODUCTION = (ROOT or Path()) / "docker-compose.yml"
DEPLOY = (ROOT or Path()) / ".github" / "workflows" / "deploy.yml"

# The rehearsal's own service list (design «И-2», point 3f).
REHEARSED = {"db", "redis", "backend", "frontend"}
NEVER_ON_THE_STANDBY = {"bot", "model_worker", "certbot"}

# Every variable the deploy writes into Backend/.env that lets the backend
# reach something outside the box. A new one added to deploy.yml without a
# blank here fails `test_every_outbound_credential_the_deploy_writes_is_blanked`.
OUTBOUND = {
    "AUTH_BOT_TOKEN",
    "GOOGLE_DRIVE_FOLDER_ID",
    "GDRIVE_WORKLOG_FOLDER_ID",
    "GDRIVE_BACKUP_FOLDER_ID",
    "SENTRY_DSN",
    "HEARTBEAT_URL",
    # The door's portal («ХК»): a stale copy of the staff, synchronised, would
    # grant and revoke the plant's real access.
    "HIK_APP_KEY",
    "HIK_SECRET_KEY",
}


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


def _service_body(compose: Path, name: str) -> str:
    """The lines of one service, up to the next service or top-level key."""
    lines = compose.read_text(encoding="utf-8").splitlines()
    start = lines.index(f"  {name}:")
    body: list[str] = []
    for line in lines[start + 1 :]:
        if re.match(r"^  [a-z]", line) or re.match(r"^[a-z]", line):
            break
        body.append(line)
    return "\n".join(body)


def _backend_environment() -> dict[str, str]:
    body = _service_body(STANDBY, "backend")
    return dict(re.findall(r"^\s+- ([A-Z][A-Z0-9_]*)=(.*)$", body, re.M))


def test_the_override_touches_the_backend_and_parks_the_rest():
    assert sorted(_services(STANDBY)) == sorted({"backend"} | NEVER_ON_THE_STANDBY)


def test_every_overridden_service_exists_in_the_base_file():
    """A typo here would add a service rather than override one."""
    assert set(_services(STANDBY)) <= set(_services(PRODUCTION))


def test_the_backend_is_quarantined():
    assert _backend_environment().get("QUARANTINE") == "1"


def test_every_outbound_credential_the_deploy_writes_is_blanked():
    environment = _backend_environment()
    deploy = DEPLOY.read_text(encoding="utf-8")

    for name in sorted(OUTBOUND):
        assert re.search(rf'echo "{name}=', deploy), f"{name} is no longer written by deploy.yml"
        assert environment.get(name) == "", f"{name} is not blanked on the standby's backend"

    # And the other direction: anything the deploy writes that looks like it
    # reaches out is in OUTBOUND, or is named in NOT_OUTBOUND with its reason.
    reaching_out = re.compile(r"(TOKEN|DSN|URL|FOLDER_ID|API_KEY)$")
    written = set(re.findall(r'echo "([A-Z][A-Z0-9_]*)=', deploy))
    unexplained = {
        name
        for name in written
        if reaching_out.search(name) and name not in OUTBOUND and name not in NOT_OUTBOUND
    }
    assert unexplained == set(), f"outbound variables the standby does not blank: {unexplained}"


# Written by the deploy, shaped like a way out, and left alone on purpose.
NOT_OUTBOUND = {
    # The box's own Postgres, as the three «И-8» roles -- the restored copy.
    "DATABASE_URL": "local",
    "BACKUP_DATABASE_URL": "local",
    "MIGRATION_DATABASE_URL": "local",
    # The site's own name, written into links and the CORS list, never called.
    "FRONTEND_URL": "own name",
    "PUBLIC_BASE_URL": "own name",
    # Synthesis is a person pressing «Озвучити» in the panel, never a job --
    # and the jobs are what the flag stops.
    "ELEVENLABS_API_KEY": "explicit act",
}


def test_the_three_never_start_with_the_override():
    """
    A profile nobody names: `up -d` without a service list skips them, and the
    rehearsal's list (db redis backend frontend) does not name them either.
    """
    for name in sorted(NEVER_ON_THE_STANDBY):
        body = _service_body(STANDBY, name)
        assert 'profiles: ["primary-only"]' in body, f"{name} can start on the standby"

    assert "primary-only" not in PRODUCTION.read_text(encoding="utf-8")


def test_the_rehearsal_needs_nothing_the_override_parks():
    """The four the rehearsal starts are all in the base file and none is parked."""
    assert set(_services(PRODUCTION)) >= REHEARSED
    assert not (REHEARSED & NEVER_ON_THE_STANDBY)


def test_the_override_publishes_no_port_of_its_own():
    """Ports stay the base file's: nothing new reaches the plant's LAN."""
    assert re.search(r"^\s+ports:", STANDBY.read_text(encoding="utf-8"), re.M) is None


def test_the_override_brings_no_volume_or_env_file_of_its_own():
    """
    The rehearsal restores into the base file's `pgdata` and reads the pulled
    `Backend/.env`; a second volume or file here would rehearse something that
    is not what a failover starts.
    """
    text = STANDBY.read_text(encoding="utf-8")
    assert re.search(r"^\s+volumes:", text, re.M) is None
    assert re.search(r"^\s+env_file:", text, re.M) is None
    assert re.search(r"^volumes:", text, re.M) is None
