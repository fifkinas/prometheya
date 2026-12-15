"""The password vault's wiring outside Python («И-5a»): deploy.yml, compose, nginx, the PWA.

The vault is a stock Vaultwarden image; what this repository owns is how it is
reached and fed. Each pin below is a way it fails quietly:

* the admin token is an argon2id PHC string full of `$`, and one wrong quote on
  the way from GitHub Secrets to the env_file writes a different token with no
  error -- the round trip runs deploy.yml's own script and reads the file back
  the way compose does;
* nginx must start while the vault is down or not yet pulled, or a vault
  outage takes the whole ERP with it;
* the PWA's service worker must not answer the vault's pages with the ERP's
  index.html.

Needs the checkout (deploy.yml, nginx, Frontend/); skipped in the image.
"""

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
DEPLOY = ROOT / ".github" / "workflows" / "deploy.yml"
COMPOSE = ROOT / "docker-compose.yml"
NGINX_SSL = ROOT / "Frontend" / "nginx-ssl.conf"
NGINX = ROOT / "Frontend" / "nginx.conf"
VITE = ROOT / "Frontend" / "vite.config.ts"

pytestmark = pytest.mark.skipif(
    not DEPLOY.is_file(), reason="the workflows are not in this checkout"
)

STEP = "      - name: 🔐 Write the password vault's environment"
SAMPLE_HASH = "$argon2id$v=19$m=65540,t=3,p=4$abc$def"


def _find_bash() -> str | None:
    """Git Bash on Windows (System32's bash.exe is WSL, a different machine), bash elsewhere."""
    candidates: list[Path] = []
    if sys.platform == "win32":
        candidates.append(
            Path(os.environ.get("PROGRAMFILES", r"C:\Program Files")) / "Git" / "bin" / "bash.exe"
        )
    found = shutil.which("bash")
    if found and "system32" not in found.lower():
        candidates.append(Path(found))
    return next((str(c) for c in candidates if c.is_file()), None)


BASH = _find_bash()


def _step_lines() -> list[str]:
    text = DEPLOY.read_text(encoding="utf-8").splitlines()
    start = text.index(STEP)
    end = next(
        (i for i in range(start + 1, len(text)) if text[i].startswith("      - name:")),
        len(text),
    )
    return text[start:end]


def _step_script() -> str:
    """The step's `run: |` body, dedented exactly as the runner hands it to bash."""
    lines = _step_lines()
    run = lines.index("        run: |")
    body: list[str] = []
    for line in lines[run + 1 :]:
        if line.strip() and not line.startswith(" " * 10):
            break
        body.append(line[10:])
    return "\n".join(body).rstrip() + "\n"


def _write(tmp_path: Path, **env: str) -> subprocess.CompletedProcess:
    assert BASH is not None
    script = tmp_path / "step.sh"
    script.write_bytes(_step_script().encode("utf-8"))
    environ = {
        k: v
        for k, v in os.environ.items()
        if k not in ("ADMIN_TOKEN",) and not k.startswith("SMTP_")
    }
    environ.update(env)
    return subprocess.run(  # noqa: S603 — fixed argv, a bash found on this machine
        [BASH, str(script)], cwd=tmp_path, env=environ, capture_output=True, timeout=60
    )


def _env_lines(tmp_path: Path) -> list[str]:
    return (tmp_path / "vault" / ".env").read_text(encoding="utf-8").splitlines()


# --- deploy.yml: the step that writes vault/.env ------------------------------


def test_the_step_takes_every_value_through_env_never_spliced_into_the_script():
    lines = _step_lines()
    run = lines.index("        run: |")
    header, script = lines[:run], lines[run:]
    assert "          ADMIN_TOKEN: ${{ secrets.VAULTWARDEN_ADMIN_TOKEN_HASH }}" in header
    assert not any("${{" in line for line in script), "a secrets expression inside run: is spliced"
    workflow = DEPLOY.read_text(encoding="utf-8")
    assert not re.search(r'"[^"\n]*\$\{\{\s*secrets\.VAULTWARDEN', workflow)


def test_the_step_runs_before_the_stack_is_built_and_swapped():
    workflow = DEPLOY.read_text(encoding="utf-8")
    assert workflow.index(STEP) < workflow.index("docker compose build")
    assert workflow.index(STEP) < workflow.index("docker compose up -d --remove-orphans")


@pytest.mark.skipif(BASH is None, reason="no bash on this machine")
def test_the_argon2_hash_survives_the_write_letter_for_letter(tmp_path: Path):
    done = _write(tmp_path, ADMIN_TOKEN=SAMPLE_HASH + "\r\n")
    assert done.returncode == 0, done.stderr.decode("utf-8", "replace")
    assert _env_lines(tmp_path) == [f"ADMIN_TOKEN='{SAMPLE_HASH}'"]
    if os.name == "posix":
        assert (tmp_path / "vault" / ".env").stat().st_mode & 0o777 == 0o600
    assert not (tmp_path / "vault" / ".env.new").exists()


@pytest.mark.skipif(BASH is None, reason="no bash on this machine")
def test_an_empty_hash_writes_the_inert_file(tmp_path: Path):
    done = _write(tmp_path, ADMIN_TOKEN="")
    assert done.returncode == 0, done.stderr.decode("utf-8", "replace")
    assert _env_lines(tmp_path) == ["ADMIN_TOKEN=''"]
    assert "без сторінки /admin" in done.stdout.decode("utf-8")


@pytest.mark.skipif(BASH is None, reason="no bash on this machine")
def test_smtp_lines_are_written_only_for_the_secrets_that_exist(tmp_path: Path):
    done = _write(
        tmp_path,
        ADMIN_TOKEN=SAMPLE_HASH,
        SMTP_HOST="smtp.example.com",
        SMTP_PORT="587",
        SMTP_PASSWORD="pa$$word\n",
    )
    assert done.returncode == 0, done.stderr.decode("utf-8", "replace")
    assert _env_lines(tmp_path) == [
        f"ADMIN_TOKEN='{SAMPLE_HASH}'",
        "SMTP_HOST='smtp.example.com'",
        "SMTP_PORT='587'",
        "SMTP_PASSWORD='pa$$word'",
    ]


@pytest.mark.skipif(BASH is None, reason="no bash on this machine")
def test_a_value_with_a_single_quote_is_refused_and_no_file_is_left(tmp_path: Path):
    done = _write(tmp_path, ADMIN_TOKEN=SAMPLE_HASH, SMTP_PASSWORD="it's")
    assert done.returncode == 1
    assert "SMTP_PASSWORD" in done.stdout.decode("utf-8")
    assert not (tmp_path / "vault" / ".env").exists()
    assert not (tmp_path / "vault" / ".env.new").exists()


def _docker() -> str | None:
    docker = shutil.which("docker")
    if docker is None:
        return None
    try:
        probe = subprocess.run(  # noqa: S603 — fixed argv, the docker found on PATH
            [docker, "compose", "version"], capture_output=True, timeout=60
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    return docker if probe.returncode == 0 else None


DOCKER = _docker()


@pytest.mark.skipif(BASH is None or DOCKER is None, reason="needs bash and docker compose")
def test_compose_reads_back_the_hash_the_step_wrote(tmp_path: Path):
    """The other half of the round trip: compose's own env_file reader, not ours."""
    assert DOCKER is not None
    done = _write(tmp_path, ADMIN_TOKEN=SAMPLE_HASH, SMTP_PASSWORD="pa$$word")
    assert done.returncode == 0, done.stderr.decode("utf-8", "replace")
    (tmp_path / "docker-compose.yml").write_text(
        "services:\n  vault:\n    image: alpine:3\n    env_file:\n"
        "      - path: ./vault/.env\n        required: false\n",
        encoding="utf-8",
    )
    environ = {k: v for k, v in os.environ.items() if not k.startswith("COMPOSE_")}
    rendered = subprocess.run(  # noqa: S603 — fixed argv, the docker found on PATH
        [
            DOCKER,
            "compose",
            "-p",
            "i5aenvcheck",
            "--project-directory",
            str(tmp_path),
            "-f",
            str(tmp_path / "docker-compose.yml"),
            "config",
            "--format",
            "json",
        ],
        capture_output=True,
        env=environ,
        timeout=120,
    )
    assert rendered.returncode == 0, rendered.stderr.decode("utf-8", "replace")
    environment = json.loads(rendered.stdout)["services"]["vault"]["environment"]
    # `config` prints a literal `$` as `$$` so its own output stays a valid
    # compose file; an interpolated one would have come out empty instead
    # (`$v`, `$m` unset). Undone here, every dollar is the hash's own.
    assert environment["ADMIN_TOKEN"].replace("$$", "$") == SAMPLE_HASH
    assert environment["SMTP_PASSWORD"].replace("$$", "$") == "pa$$word"


# --- docker-compose.yml: the service -----------------------------------------


def _service_block(name: str) -> str:
    text = COMPOSE.read_text(encoding="utf-8")
    match = re.search(rf"^  {name}:\n(.*?)(?=^  [a-z_]+:\n|^[a-z]+:)", text, re.M | re.S)
    assert match, f"no service {name}"
    return match.group(1)


def test_the_vault_is_pinned_closed_and_on_its_own_file():
    vault = _service_block("vault")
    image = re.search(r"^    image: (\S+)$", vault, re.M)
    assert image and re.fullmatch(
        r"vaultwarden/server:\d+\.\d+\.\d+-alpine@sha256:[0-9a-f]{64}", image.group(1)
    )
    assert "      - path: ./vault/.env" in vault
    assert "Backend/.env" not in re.sub(r"#.*", "", vault), "never the backend's file"
    code = re.sub(r"#.*", "", vault)
    assert "ports:" not in code and "devices:" not in code and "privileged" not in code
    for setting in (
        "DOMAIN=https://svarog.net.ua/vault",
        "SIGNUPS_ALLOWED=false",
        "INVITATIONS_ALLOWED=true",
        "ORG_EVENTS_ENABLED=true",
        "EMERGENCY_ACCESS_ALLOWED=true",
        "ORG_GROUPS_ENABLED=false",
    ):
        assert f"      - {setting}\n" in vault, setting
    assert "      - vault_data:/data\n" in vault
    assert "http://localhost/vault/alive" in vault
    assert "restart: unless-stopped" in vault


def test_the_backend_reads_only_the_sealed_copies_and_watches_the_vault():
    """«В-32»: the vault's data is the vault's server side; the backend never mounts it."""
    backend = _service_block("backend")
    assert "vault_data" not in re.sub(r"#.*", "", backend)
    # «И-5a-fix-2»: nor the signing key -- that volume is the sidecar's alone.
    assert "vault_sign" not in re.sub(r"#.*", "", backend)
    assert "      - vault_backups:/vault-backups:ro\n" in backend
    assert "      - VAULT_ALIVE_URL=http://vault/vault/alive\n" in backend


def test_the_sidecar_holds_no_secret_and_starts_only_with_its_profile():
    sidecar = re.sub(r"#.*", "", _service_block("vault_backup"))
    assert 'profiles: ["vault-backup"]' in sidecar
    assert "env_file" not in sidecar and ".env" not in sidecar
    assert "network_mode: none" in sidecar
    assert "      - vault_data:/vault-data:ro\n" in sidecar
    assert "      - vault_sign:/sign\n" in sidecar
    assert "        create_host_path: false\n" in sidecar


# --- deploy.yml: the step that writes vault/backup.pub («В-32») --------------

PUB_STEP = "      - name: 🔑 Write the vault copies' public key"
SAMPLE_PUB = "q83vEjRWeJq83vEjRWeJq83vEjRWeJq83vEjRWeJq8M="


def _pub_step_script() -> str:
    text = DEPLOY.read_text(encoding="utf-8").splitlines()
    start = text.index(PUB_STEP)
    run = text.index("        run: |", start)
    body: list[str] = []
    for line in text[run + 1 :]:
        if line.strip() and not line.startswith(" " * 10):
            break
        body.append(line[10:])
    return "\n".join(body).rstrip() + "\n"


def _write_pub(tmp_path: Path, key: str) -> tuple[subprocess.CompletedProcess, str]:
    assert BASH is not None
    script = tmp_path / "pub-step.sh"
    script.write_bytes(_pub_step_script().encode("utf-8"))
    github_env = tmp_path / "github.env"
    github_env.write_text("", encoding="utf-8")
    environ = dict(os.environ)
    environ.update(VAULT_BACKUP_PUBLIC_KEY=key, GITHUB_ENV=str(github_env))
    done = subprocess.run(  # noqa: S603 — fixed argv, a bash found on this machine
        [BASH, str(script)], cwd=tmp_path, env=environ, capture_output=True, timeout=60
    )
    return done, github_env.read_text(encoding="utf-8")


@pytest.mark.skipif(BASH is None, reason="no bash on this machine")
def test_a_set_key_is_written_and_switches_the_sidecar_on(tmp_path: Path):
    done, env = _write_pub(tmp_path, f"  {SAMPLE_PUB}\r\n")
    assert done.returncode == 0, done.stderr
    assert (tmp_path / "vault" / "backup.pub").read_text(encoding="utf-8") == SAMPLE_PUB + "\n"
    assert env.splitlines() == ["VAULT_BACKUP=on", "COMPOSE_PROFILES=vault-backup"]


@pytest.mark.skipif(BASH is None, reason="no bash on this machine")
def test_a_blank_key_removes_the_file_and_keeps_the_sidecar_off(tmp_path: Path):
    (tmp_path / "vault").mkdir()
    (tmp_path / "vault" / "backup.pub").write_text(SAMPLE_PUB + "\n", encoding="utf-8")
    done, env = _write_pub(tmp_path, "")
    assert done.returncode == 0, done.stderr
    assert not (tmp_path / "vault" / "backup.pub").exists()
    assert env.splitlines() == ["VAULT_BACKUP=off"]


@pytest.mark.skipif(BASH is None, reason="no bash on this machine")
@pytest.mark.parametrize("key", ["not-a-key!", SAMPLE_PUB[:-4]], ids=["junk", "short"])
def test_a_malformed_key_fails_the_deploy_before_the_swap(tmp_path: Path, key: str):
    done, env = _write_pub(tmp_path, key)
    assert done.returncode == 1
    assert not (tmp_path / "vault" / "backup.pub").exists()
    assert env == ""


def test_the_swap_recreates_the_sidecar_and_never_fails_on_it():
    deploy = DEPLOY.read_text(encoding="utf-8")
    swap = deploy[deploy.index("      - name: 🔄 Swap to the new images") :]
    swap = swap[: swap.index("      - name: 🩺")]
    assert "docker compose up -d --no-deps --force-recreate vault_backup \\\n" in swap
    assert '|| echo "::warning::vault_backup' in swap
    assert "docker compose --profile vault-backup stop vault_backup 2>/dev/null || true" in swap


def test_the_env_file_is_ignored_and_its_template_holds_no_value():
    assert "/vault/.env" in (ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
    template = (ROOT / "vault" / ".env.example").read_text(encoding="utf-8")
    for line in template.splitlines():
        if not line.strip() or line.startswith("# ") or line == "#":
            continue
        assert re.fullmatch(r"#? ?[A-Z_]+=''", line), line


# --- nginx -----------------------------------------------------------------


def test_nginx_reaches_the_vault_through_a_variable_so_it_starts_without_it():
    conf = NGINX_SSL.read_text(encoding="utf-8")
    code = re.sub(r"#.*", "", conf)
    for location in ("location ^~ /vault/notifications/hub", "location ^~ /vault/"):
        start = code.index(location)
        block = code[start : code.index("\n    }", start)]
        assert "resolver 127.0.0.11" in block, location
        assert "set $vault_upstream vault;" in block, location
        # No URI part after the variable: the path reaches the vault unchanged.
        assert re.search(r"proxy_pass http://\$vault_upstream;", block), location
        assert "Strict-Transport-Security" in block, location
    hub = code[code.index("location ^~ /vault/notifications/hub") :]
    hub = hub[: hub.index("\n    }")]
    assert "proxy_set_header Upgrade $http_upgrade;" in hub
    assert "proxy_set_header Connection $vault_connection_upgrade;" in hub
    assert "client_max_body_size 525m;" in code
    assert "proxy_pass http://vault" not in code, "a static upstream stops nginx without the vault"


def test_the_upgrade_map_is_declared_once_at_the_http_level():
    conf = NGINX.read_text(encoding="utf-8")
    assert conf.count("map $http_upgrade $vault_connection_upgrade") == 1


def test_the_clear_text_port_never_serves_the_vault():
    conf = re.sub(r"#.*", "", NGINX.read_text(encoding="utf-8"))
    start = conf.index("location ^~ /vault")
    block = conf[start : conf.index("}", start)]
    assert "return 301 https://" in block
    assert "proxy_pass" not in block


# --- the PWA -----------------------------------------------------------------


def test_the_service_worker_never_answers_the_vaults_pages():
    vite = VITE.read_text(encoding="utf-8")
    # Prettier may break the list over lines once it grows, hence DOTALL.
    denylist = re.search(r"navigateFallbackDenylist: \[(.*?)\]", vite, re.S)
    assert denylist and r"/^\/vault(?:\/|\?|$)/" in denylist.group(1)
