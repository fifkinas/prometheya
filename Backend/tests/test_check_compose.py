"""The standby's two judges refuse what the plant never runs («И-2d»).

`scripts/standby/check_compose.py` reads the compose config docker would run --
rendered, every profile in -- before the standby starts anything the primary
sent; `scripts/standby/check_bundle.py` lists the primary's tar before a byte of
it is unpacked. A root on the primary writes both inputs, so these are the
standby's whole defence against «a compromised primary is a root on the
standby».

The rules run here over JSON and tar fixtures shaped like the real ones: every
refusal once, and every shape the plant's own stack uses passing. The last
check renders the repository's own docker-compose.yml (and the override over
it) with the docker that is installed and runs the rules over that: a compose
change that adds a mount, a capability or a key the allowlist does not know
fails here until check_compose.py allows it in the same pull request -- the
standby would refuse the deploy's file otherwise, on the night after it.

The scripts are not in the backend image; inside the container these skip.
"""

from __future__ import annotations

import importlib.util
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]
STANDBY = ROOT / "scripts" / "standby"

pytestmark = pytest.mark.skipif(
    not (STANDBY / "check_compose.py").is_file(), reason="scripts/standby is not in this checkout"
)


def _load(name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(f"standby_{name}", STANDBY / f"{name}.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


if (STANDBY / "check_compose.py").is_file():
    check_compose = _load("check_compose")
    check_bundle = _load("check_bundle")

# What lib.sh's choose_sound hands the judge: the box owner's pulse socket and
# no cookie, ever.
SOCKET = "/run/user/1000/pulse"
COOKIE = "/dev/null"
ALLOWED = [SOCKET, COOKIE]


def _run(script: str, *args: str, stdin: bytes = b"") -> subprocess.CompletedProcess:
    return subprocess.run(  # noqa: S603 — this interpreter, our own script
        [sys.executable, str(STANDBY / script), *args],
        input=stdin,
        capture_output=True,
        timeout=60,
    )


# --- check_compose.py ----------------------------------------------------------


QUARANTINE_ENV = {
    "QUARANTINE": "1",
    "HEARTBEAT_URL": "",
    "SENTRY_DSN": "",
    "AUTH_BOT_TOKEN": "",
    "GOOGLE_DRIVE_FOLDER_ID": "",
    "GDRIVE_WORKLOG_FOLDER_ID": "",
    "GDRIVE_BACKUP_FOLDER_ID": "",
    "HIK_APP_KEY": "",
    "HIK_SECRET_KEY": "",
}


def _bind(source: str, target: str, *, read_only: bool = False) -> dict[str, Any]:
    mount: dict[str, Any] = {"type": "bind", "source": source, "target": target, "bind": {}}
    if read_only:
        mount["read_only"] = True
    return mount


def _plant(stack: Path, *, quarantine: bool = False) -> dict[str, Any]:
    """The plant's stack as `docker compose config --format json` renders it (03.10.2026)."""
    backend_dir = stack / "Backend"
    network = {"prometeya-network": None}
    backend_env: dict[str, Any] = {"TZ": "Europe/Kyiv"}
    if quarantine:
        backend_env.update(QUARANTINE_ENV)
    parked = {"profiles": ["primary-only"]} if quarantine else {}
    started = {"condition": "service_started", "required": True}
    return {
        "name": "prometheya",
        "networks": {
            "prometeya-network": {
                "name": "prometheya_prometeya-network",
                "driver": "bridge",
                "ipam": {},
            }
        },
        "volumes": {
            name: {"name": f"prometheya_{name}"}
            for name in (
                "pgdata",
                "certbot-etc",
                "certbot-web",
                "model_spool",
                "backup_spool",
                "vault_data",
                "vault_backups",
                "vault_sign",
            )
        },
        "services": {
            "db": {
                "image": "postgres:16",
                "container_name": "prometheya_postgres",
                "env_file": [{"path": str(backend_dir / ".env"), "required": True}],
                "healthcheck": {"test": ["CMD-SHELL", "pg_isready"]},
                "mem_limit": "1g",
                "networks": network,
                "ports": [{"host_ip": "127.0.0.1", "target": 5432, "published": "5432"}],
                "restart": "unless-stopped",
                "stop_grace_period": "30s",
                "volumes": [
                    {"type": "volume", "source": "pgdata", "target": "/data", "volume": {}}
                ],
            },
            "redis": {
                "image": "redis:7",
                "container_name": "prometheya_redis",
                "networks": network,
                "ports": [{"host_ip": "127.0.0.1", "target": 6379, "published": "6379"}],
                "restart": "unless-stopped",
            },
            "backend": {
                "build": {"context": str(backend_dir), "dockerfile": "Dockerfile"},
                "container_name": "prometheya_backend",
                "depends_on": {"db": started, "redis": started},
                "device_cgroup_rules": ["c 180:* rmw"],
                "env_file": [{"path": str(backend_dir / ".env")}],
                "environment": backend_env,
                "extra_hosts": ["host.docker.internal=host-gateway"],
                "mem_limit": "3g",
                "networks": network,
                "ports": [{"host_ip": "127.0.0.1", "target": 8000, "published": "8000"}],
                "restart": "unless-stopped",
                "volumes": [
                    _bind(str(backend_dir / "logs"), "/app/logs"),
                    _bind(str(backend_dir / "secrets"), "/app/secrets", read_only=True),
                    _bind("/dev", "/dev", read_only=True),
                    _bind(SOCKET, "/run/pulse", read_only=True),
                    _bind(COOKIE, "/run/pulse-cookie", read_only=True),
                    {
                        "type": "volume",
                        "source": "model_spool",
                        "target": "/var/spool/prometheya/models",
                        "volume": {},
                    },
                    {
                        "type": "volume",
                        "source": "backup_spool",
                        "target": "/var/spool/prometheya/backups",
                        "volume": {},
                    },
                    {
                        "type": "volume",
                        "source": "vault_backups",
                        "target": "/vault-backups",
                        "read_only": True,
                        "volume": {},
                    },
                ],
            },
            # The vault's copy («В-32»): no network, a read-only root, three mounts.
            "vault_backup": {
                "profiles": ["vault-backup"],
                "build": {"context": str(backend_dir)},
                "container_name": "prometheya_vault_backup",
                "cap_drop": ["ALL"],
                "command": ["-m", "services.vault_backup", "--daemon"],
                "depends_on": {"vault": started},
                "entrypoint": ["python"],
                "mem_limit": "512m",
                "network_mode": "none",
                "pids_limit": 64,
                "read_only": True,
                "restart": "unless-stopped",
                "security_opt": ["no-new-privileges:true"],
                "tmpfs": ["/tmp"],
                "user": "app",
                "volumes": [
                    {
                        "type": "volume",
                        "source": "vault_data",
                        "target": "/vault-data",
                        "read_only": True,
                        "volume": {},
                    },
                    {
                        "type": "volume",
                        "source": "vault_backups",
                        "target": "/vault-backups",
                        "volume": {},
                    },
                    {
                        "type": "volume",
                        "source": "vault_sign",
                        "target": "/sign",
                        "volume": {},
                    },
                    {
                        "type": "bind",
                        "source": str(stack / "vault" / "backup.pub"),
                        "target": "/run/vault_backup.pub",
                        "read_only": True,
                        "bind": {"create_host_path": False},
                    },
                ],
            },
            "bot": {
                **parked,
                "build": {"context": str(backend_dir)},
                "entrypoint": ["python"],
                "command": ["auth_bot.py"],
                "env_file": [{"path": str(backend_dir / ".env")}],
                "networks": network,
                "volumes": [
                    _bind(str(backend_dir / "secrets"), "/app/secrets", read_only=True),
                    _bind("/dev", "/dev", read_only=True),
                ],
            },
            "model_worker": {
                **parked,
                "build": {"context": str(backend_dir)},
                "cap_drop": ["ALL"],
                "cpus": 2.0,
                "depends_on": {"backend": {"condition": "service_healthy", "required": True}},
                "env_file": [{"path": str(backend_dir / ".env")}],
                "networks": network,
                "pids_limit": 256,
                "read_only": True,
                "security_opt": ["no-new-privileges:true"],
                "tmpfs": ["/tmp"],
                "volumes": [
                    {
                        "type": "volume",
                        "source": "model_spool",
                        "target": "/var/spool/prometheya/models",
                        "volume": {},
                    }
                ],
            },
            # «ПГ-3a»: the one service in the host's network, and every lock on it.
            "waker": {
                "build": {"context": str(backend_dir)},
                "container_name": "prometheya_waker",
                "entrypoint": ["python"],
                "command": ["-m", "waker"],
                "user": "app",
                "network_mode": "host",
                "read_only": True,
                "cap_drop": ["ALL"],
                "security_opt": ["no-new-privileges:true"],
                "pids_limit": 32,
                "mem_limit": "64m",
                "restart": "unless-stopped",
                "healthcheck": {"test": ["CMD", "python", "-m", "waker", "ping"]},
                "volumes": [
                    {"type": "volume", "source": "waker_sock", "target": "/run/waker", "volume": {}}
                ],
            },
            "certbot": {
                **parked,
                "image": "certbot/certbot@sha256:0",
                "networks": network,
                "volumes": [
                    {"type": "volume", "source": "certbot-etc", "target": "/etc/letsencrypt"},
                    {"type": "volume", "source": "certbot-web", "target": "/var/www/certbot"},
                ],
            },
            # The password vault («И-5a»): its own env_file, a named volume,
            # no port and no device.
            "vault": {
                "image": "vaultwarden/server:1.37.4-alpine@sha256:0",
                "container_name": "prometheya_vault",
                "env_file": [{"path": str(stack / "vault" / ".env"), "required": False}],
                "environment": {
                    "DOMAIN": "https://svarog.net.ua/vault",
                    "SIGNUPS_ALLOWED": "false",
                },
                "healthcheck": {"test": ["CMD", "curl", "-fsS", "http://localhost/vault/alive"]},
                "mem_limit": "256m",
                "networks": network,
                "restart": "unless-stopped",
                "volumes": [
                    {"type": "volume", "source": "vault_data", "target": "/data", "volume": {}}
                ],
            },
            "frontend": {
                "build": {"context": str(stack / "Frontend")},
                "depends_on": {"backend": started},
                "networks": network,
                "ports": [
                    {"target": 80, "published": "80", "protocol": "tcp"},
                    {"target": 443, "published": "443", "protocol": "tcp"},
                    {"target": 80, "published": "3000", "protocol": "tcp"},
                ],
                "restart": "unless-stopped",
                "volumes": [
                    {
                        "type": "volume",
                        "source": "certbot-etc",
                        "target": "/etc/letsencrypt",
                        "read_only": True,
                    }
                ],
            },
        },
    }


@pytest.fixture
def stack(tmp_path: Path) -> Path:
    path = tmp_path / "stack" / "prometheya"
    (path / "Backend").mkdir(parents=True)
    return path


def _judge(config: dict[str, Any], stack: Path, *, quarantine: bool = False) -> list[str]:
    return check_compose.judge(
        config, stack=str(stack), allow_sources=ALLOWED, quarantine=quarantine
    )


def _shown(path: Any) -> str:
    """A path as a refusal prints it: one line, cut for Telegram (a tmp path is long)."""
    return check_compose._text(str(path))


def test_the_plants_stack_passes(stack: Path):
    """The four backend binds, the printer rule, the hardened worker, the three public ports."""
    assert _judge(_plant(stack), stack) == []


def test_the_plants_stack_passes_in_quarantine(stack: Path):
    assert _judge(_plant(stack, quarantine=True), stack, quarantine=True) == []


def test_a_list_shaped_environment_passes_in_quarantine(stack: Path):
    config = _plant(stack, quarantine=True)
    config["services"]["backend"]["environment"] = [
        f"{key}={value}" for key, value in QUARANTINE_ENV.items()
    ]
    assert _judge(config, stack, quarantine=True) == []


@pytest.mark.parametrize(
    ("key", "value", "refusal"),
    [
        ("privileged", True, "backend — privileged"),
        ("pid", "host", "backend — ключ «pid», якого в стеку заводу немає"),
        ("cap_add", ["SYS_ADMIN"], "backend — ключ «cap_add», якого в стеку заводу немає"),
        ("devices", ["/dev/sda:/dev/sda"], "backend — ключ «devices», якого в стеку заводу немає"),
        ("userns_mode", "host", "backend — ключ «userns_mode», якого в стеку заводу немає"),
        ("cgroup_parent", "/", "backend — ключ «cgroup_parent», якого в стеку заводу немає"),
        ("runtime", "runc", "backend — ключ «runtime», якого в стеку заводу немає"),
        ("volumes_from", ["db"], "backend — ключ «volumes_from», якого в стеку заводу немає"),
        ("secrets", ["key"], "backend — ключ «secrets», якого в стеку заводу немає"),
        ("ipc", "host", "backend — ipc: host"),
        ("network_mode", "host", "backend — network_mode: host"),
        ("network_mode", "service:db", "backend — network_mode: service:db"),
        ("network_mode", "container:x", "backend — network_mode: container:x"),
        ("cgroup", "host", "backend — cgroup: host"),
        (
            "device_cgroup_rules",
            ["a *:* rwm"],
            "backend — правило пристроїв «a *:* rwm» (дозволено лише «c 180:* rmw»)",
        ),
        ("security_opt", ["seccomp=unconfined"], "backend — security_opt «seccomp=unconfined»"),
        ("security_opt", ["apparmor=unconfined"], "backend — security_opt «apparmor=unconfined»"),
        ("logging", {"driver": "syslog"}, "backend — драйвер журналу «syslog»"),
        (
            "networks",
            {"prometeya-network": {"link_local_ips": ["169.254.0.1"]}},
            "backend — параметр мережі prometeya-network «link_local_ips»",
        ),
        ("ports", ["8000:8000"], "backend — порт у незрозумілому вигляді: 8000:8000"),
        (
            "ports",
            [{"target": 8000, "published": "8000"}],
            "backend — порт 8000 відкрито назовні, не на 127.0.0.1",
        ),
        (
            "ports",
            # The address under test: the check must refuse it.
            [{"host_ip": "0.0.0.0", "target": 5432, "published": "5432"}],  # noqa: S104
            "backend — порт 5432 відкрито назовні, не на 127.0.0.1",
        ),
        ("ports", [{"target": 5432}], "backend — порт 5432 відкрито назовні, не на 127.0.0.1"),
        ("env_file", [{"path": "/etc/shadow"}], "backend — env_file /etc/shadow поза стеком"),
    ],
)
def test_a_backend_key_the_plant_never_uses_is_refused(
    stack: Path, key: str, value: Any, refusal: str
):
    config = _plant(stack)
    config["services"]["backend"][key] = value
    assert _judge(config, stack) == [refusal]


@pytest.mark.parametrize(
    ("key", "value", "refusal"),
    [
        ("cap_drop", [], "waker — network_mode: host cap_drop без ALL"),
        ("read_only", False, "waker — network_mode: host не read_only"),
        ("security_opt", [], "waker — network_mode: host без no-new-privileges"),
        ("user", "root", "waker — network_mode: host від root"),
        ("user", None, "waker — network_mode: host від root"),
        ("user", "0:0", "waker — network_mode: host від root"),
        ("user", "root:root", "waker — network_mode: host від root"),
        ("user", "00", "waker — network_mode: host від root"),
        ("user", "0:1000", "waker — network_mode: host від root"),
        ("user", "1000:0", "waker — network_mode: host від root"),
        ("user", "1000:root", "waker — network_mode: host від root"),
        ("user", "app:", "waker — network_mode: host від root"),
        ("user", " 0", "waker — network_mode: host від root"),
        ("user", "+0", "waker — network_mode: host від root"),
        ("user", "-0", "waker — network_mode: host від root"),
        ("user", "0 ", "waker — network_mode: host від root"),
        ("user", "١٠٠٠", "waker — network_mode: host від root"),
        ("user", "", "waker — network_mode: host від root"),
        ("user", "01000", "waker — network_mode: host від root"),
        ("user", "app:app:app", "waker — network_mode: host від root"),
        ("user", 1000, "waker — network_mode: host від root"),
        (
            "volumes",
            [_bind("/etc", "/host-etc", read_only=True)],
            "waker — network_mode: host з монтуванням, що не є іменованим томом",
        ),
    ],
)
def test_the_waker_keeps_the_host_network_only_with_every_lock(
    stack: Path, key: str, value: Any, refusal: str
):
    """«ПГ-3a»: `waker` alone is in the host's network, and only as hardened as it ships."""
    config = _plant(stack)
    if value is None:
        config["services"]["waker"].pop(key)
    else:
        config["services"]["waker"][key] = value
    assert refusal in _judge(config, stack)


@pytest.mark.parametrize("user", ["app", "1000", "1000:1000", "app:app"])
def test_the_waker_as_it_ships_keeps_the_host_network(stack: Path, user: str):
    """`app` is the value docker-compose.yml ships; its numeric forms pass too."""
    config = _plant(stack)
    config["services"]["waker"]["user"] = user
    assert _judge(config, stack) == []


def test_the_host_network_is_still_refused_to_any_other_service(stack: Path):
    config = _plant(stack)
    config["services"]["vault"]["network_mode"] = "host"
    assert "vault — network_mode: host" in _judge(config, stack)


def test_a_service_that_is_not_a_mapping_is_refused(stack: Path):
    config = _plant(stack)
    config["services"]["backend"] = "privileged"
    assert _judge(config, stack) == ["backend — опис сервісу не є словником"]


def test_a_fourth_public_port_is_refused(stack: Path):
    config = _plant(stack)
    config["services"]["frontend"]["ports"].append({"target": 8080, "published": "8080"})
    assert _judge(config, stack) == ["frontend — порт 8080 відкрито назовні, не на 127.0.0.1"]


def _mount_refusals(stack: Path, mount: Any, *, service: str = "backend") -> list[str]:
    config = _plant(stack)
    config["services"][service]["volumes"].append(mount)
    return _judge(config, stack)


@pytest.mark.parametrize(
    ("mount", "refusal"),
    [
        ("/:/host", "backend — монтування у незрозумілому вигляді: /:/host"),
        (
            {"type": "npipe", "source": "x", "target": "/x"},
            "backend — монтування типу «npipe»",
        ),
        (
            {"type": "volume", "source": "pgdata", "target": "/x", "volume": {"labels": {}}},
            "backend — параметр volume «labels»",
        ),
        (
            {"type": "tmpfs", "target": "/x", "tmpfs": {"uid": 0}},
            "backend — параметр tmpfs «uid»",
        ),
        ({"type": "bind", "target": "/x"}, "backend — bind без джерела"),
        ({"type": "bind", "source": "/dev", "target": "/dev"}, "backend — bind /dev на запис"),
        (
            {"type": "bind", "source": SOCKET, "target": "/run/pulse"},
            f"backend — bind {SOCKET} на запис",
        ),
        ({"type": "bind", "source": "/", "target": "/host"}, "backend — bind /"),
        (
            {"type": "bind", "source": "/var/run/docker.sock", "target": "/s", "read_only": True},
            "backend — bind /var/run/docker.sock",
        ),
    ],
)
def test_a_mount_the_plant_never_uses_is_refused(stack: Path, mount: Any, refusal: str):
    assert _mount_refusals(stack, mount) == [refusal]


def test_a_bind_propagation_and_an_unknown_mount_key_are_refused(stack: Path):
    mount = {
        "type": "bind",
        "source": str(stack / "Backend" / "logs"),
        "target": "/x",
        "bind": {"propagation": "rshared"},
        "image": {"subpath": "/"},
    }
    assert _mount_refusals(stack, mount) == [
        "backend — параметр монтування «image»",
        "backend — параметр bind «propagation»",
    ]


def test_a_bind_of_the_standbys_own_home_is_refused(stack: Path, tmp_path: Path):
    """The scripts and the copies sit beside the stack, not inside it."""
    home = tmp_path / "standby"
    home.mkdir()
    refusals = _mount_refusals(stack, _bind(str(home), "/x", read_only=True))
    assert refusals == [f"backend — bind {_shown(home)}"]


def test_dot_dot_out_of_the_stack_is_seen_through(stack: Path):
    # Path keeps the «..» as written; only the check's realpath may resolve it.
    source = str(stack / ".." / ".." / "pulls")
    assert _mount_refusals(stack, _bind(source, "/x", read_only=True)) == [
        f"backend — bind {_shown(source)}"
    ]


def test_a_symlink_out_of_the_stack_is_seen_through(stack: Path, tmp_path: Path):
    outside = tmp_path / "pulls"
    outside.mkdir()
    link = stack / "Backend" / "data"
    try:
        link.symlink_to(outside, target_is_directory=True)
    except OSError:
        pytest.skip("this machine cannot make a symlink")
    assert _mount_refusals(stack, _bind(str(link), "/x", read_only=True)) == [
        f"backend — bind {_shown(link)}"
    ]


def test_a_writable_bind_over_the_compose_file_is_refused(stack: Path):
    """A container that writes the stack rewrites what the next `up` reads."""
    refusals = _mount_refusals(stack, _bind(str(stack), "/stack"))
    assert f"backend — bind {_shown(stack)} на запис накриває файли стека" in refusals


def test_a_writable_bind_over_the_env_file_is_refused(stack: Path):
    """Backend/ holds Backend/.env, an env_file; the logs and secrets binds sit inside it."""
    backend_dir = stack / "Backend"
    inside = "який змонтовано на запис"
    refusals = _mount_refusals(stack, _bind(str(backend_dir), "/app/backend"))
    assert refusals == [
        f"backend — bind {_shown(backend_dir)} на запис накриває файли стека",
        f"backend — bind {_shown(backend_dir / 'logs')} лежить у {_shown(backend_dir)}, {inside}",
        f"backend — bind {_shown(backend_dir / 'secrets')} лежить у {_shown(backend_dir)}, {inside}",
        f"bot — bind {_shown(backend_dir / 'secrets')} лежить у {_shown(backend_dir)}, {inside}",
    ]


def test_a_bind_inside_a_writable_bind_is_refused(stack: Path):
    """The failover starts in two stages: a symlink planted between them would be followed."""
    logs = stack / "Backend" / "logs"
    inner = logs / "keys"
    refusals = _mount_refusals(stack, _bind(str(inner), "/keys", read_only=True), service="bot")
    assert refusals == [
        f"bot — bind {_shown(inner)} лежить у {_shown(logs)}, який змонтовано на запис"
    ]


@pytest.mark.parametrize(
    ("change", "refusal"),
    [
        (lambda c: c.update(secrets={"k": {"file": "/etc/shadow"}}), "верхній ключ «secrets»"),
        (lambda c: c.update(configs={"k": {"file": "/etc"}}), "верхній ключ «configs»"),
        (
            lambda c: c["volumes"]["pgdata"].update(driver_opts={"device": "/", "o": "bind"}),
            "том «pgdata» — driver_opts",
        ),
        (lambda c: c["volumes"]["pgdata"].update(driver="nfs"), "том «pgdata» — драйвер «nfs»"),
        (lambda c: c["volumes"]["pgdata"].update(external=True), "том «pgdata» — external"),
        (
            lambda c: c["networks"]["prometeya-network"].update(driver="host"),
            "мережа «prometeya-network» — драйвер «host»",
        ),
        (
            lambda c: c["networks"]["prometeya-network"].update(driver_opts={"x": "y"}),
            "мережа «prometeya-network» — driver_opts",
        ),
        (
            lambda c: c["networks"]["prometeya-network"]["ipam"].update(config=[{}]),
            "мережа «prometeya-network» — ipam config",
        ),
        (
            lambda c: c["networks"]["prometeya-network"]["ipam"].update(driver="x"),
            "мережа «prometeya-network» — ipam-драйвер «x»",
        ),
    ],
)
def test_a_top_level_key_the_plant_never_uses_is_refused(stack: Path, change: Any, refusal: str):
    config = _plant(stack)
    change(config)
    assert _judge(config, stack) == [refusal]


def test_an_extension_key_passes(stack: Path):
    config = _plant(stack)
    config["x-logging"] = {"driver": "json-file"}
    assert _judge(config, stack) == []


@pytest.mark.parametrize(
    ("change", "refusal"),
    [
        (
            lambda c: c["services"]["backend"]["environment"].update(QUARANTINE="0"),
            "backend — QUARANTINE не «1»: карантин не діє",
        ),
        (
            lambda c: c["services"]["backend"]["environment"].pop("QUARANTINE"),
            "backend — QUARANTINE не «1»: карантин не діє",
        ),
        (
            lambda c: c["services"]["backend"]["environment"].update(HEARTBEAT_URL="https://x"),
            "backend — HEARTBEAT_URL не порожній у карантині",
        ),
        (
            lambda c: c["services"]["backend"]["environment"].pop("SENTRY_DSN"),
            "backend — SENTRY_DSN не порожній у карантині",
        ),
        (
            lambda c: c["services"]["bot"].pop("profiles"),
            "bot — без профілю primary-only у карантині",
        ),
        (
            lambda c: c["services"]["backend"]["depends_on"].update(bot={}),
            "backend — залежить від bot, якого репетиція не запускає",
        ),
    ],
)
def test_a_quarantine_that_does_not_hold_is_refused(stack: Path, change: Any, refusal: str):
    config = _plant(stack, quarantine=True)
    change(config)
    assert _judge(config, stack, quarantine=True) == [refusal]


def test_a_quarantine_without_a_backend_is_refused(stack: Path):
    config = _plant(stack, quarantine=True)
    del config["services"]["backend"]
    assert "у карантині немає сервісу backend" in _judge(config, stack, quarantine=True)


def test_the_base_file_is_not_held_to_the_quarantine(stack: Path):
    """The failover runs the plant as it is: no flag, the bot and certbot unparked."""
    assert _judge(_plant(stack), stack, quarantine=False) == []
    assert _judge(_plant(stack), stack, quarantine=True) != []


def test_a_refusal_is_one_line_cut_for_telegram(stack: Path):
    config = _plant(stack)
    config["services"]["backend"]["security_opt"] = ["x" * 500 + "\nseccomp=unconfined"]
    (line,) = _judge(config, stack)
    assert "\n" not in line and len(line) < 200 and line.endswith("…»")


def test_main_prints_each_refusal_with_the_file_named(stack: Path):
    config = _plant(stack)
    config["services"]["backend"]["privileged"] = True
    config["services"]["redis"]["ipc"] = "host"
    done = _run(
        "check_compose.py",
        "--stack",
        str(stack),
        "--allow-source",
        SOCKET,
        "--allow-source",
        COOKIE,
        stdin=json.dumps(config).encode(),
    )
    assert done.returncode == 1
    assert done.stdout.decode("utf-8") == (
        "docker-compose.yml основного: redis — ipc: host\n"
        "docker-compose.yml основного: backend — privileged\n"
    )


def test_main_passes_the_plants_stack_silently(stack: Path):
    done = _run(
        "check_compose.py",
        "--stack",
        str(stack),
        "--allow-source",
        SOCKET,
        "--allow-source",
        COOKIE,
        "--quarantine",
        stdin=json.dumps(_plant(stack, quarantine=True)).encode(),
    )
    assert (done.returncode, done.stdout) == (0, b"")


@pytest.mark.parametrize(
    ("stdin", "words"),
    [
        (b"not json", "відрисовану конфігурацію compose не прочитано"),
        (b"[]", "відрисована конфігурація compose без services"),
        (b'{"name": "prometheya"}', "відрисована конфігурація compose без services"),
    ],
)
def test_main_refuses_what_is_not_a_rendered_compose_file(stack: Path, stdin: bytes, words: str):
    done = _run("check_compose.py", "--stack", str(stack), stdin=stdin)
    assert done.returncode == 2
    assert words in done.stderr.decode("utf-8")
    assert done.stdout == b""


def test_the_quarantine_blanks_are_the_overrides():
    """The judge holds the rehearsal to exactly what docker-compose.standby.yml blanks."""
    override = (ROOT / "docker-compose.standby.yml").read_text(encoding="utf-8")
    blanks = re.findall(r"^\s+- ([A-Z][A-Z0-9_]*)=\s*$", override, re.M)
    assert sorted(blanks) == sorted(check_compose.QUARANTINE_BLANKS)
    assert re.search(r"^\s+- QUARANTINE=1\s*$", override, re.M)


def test_the_parked_services_are_the_overrides():
    override = (ROOT / "docker-compose.standby.yml").read_text(encoding="utf-8")
    parked = re.findall(r'^  ([a-z_]+):\s*\n    profiles: \["primary-only"\]', override, re.M)
    assert sorted(parked) == sorted(check_compose.PRIMARY_ONLY)


# --- the repository's own files, rendered by docker --------------------------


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


@pytest.mark.skipif(DOCKER is None, reason="no docker compose on this machine")
@pytest.mark.parametrize("quarantine", [False, True], ids=["base", "quarantine"])
def test_the_repositorys_own_compose_files_pass(tmp_path: Path, quarantine: bool):
    """
    The deploy's file, unpacked as the standby unpacks a bundle, rendered as
    lib.sh's judge_stack renders it. A failure here means the standby would
    refuse this compose file the night after the deploy: extend check_compose.py
    in the same pull request, having read what the new key does.
    """
    assert DOCKER is not None
    stack = tmp_path / "stack" / "prometheya"
    (stack / "Backend").mkdir(parents=True)
    # Every bundle carries Backend/.env, and an older compose refuses an
    # env_file that is missing even under --no-env-resolution (CI's does).
    (stack / "Backend" / ".env").write_text("", encoding="utf-8")
    # The vault's env_file («И-5a») is optional; the bundle carries it when
    # the plant has one, so the render reads it as the standby would.
    (stack / "vault").mkdir()
    (stack / "vault" / ".env").write_text("ADMIN_TOKEN=''\n", encoding="utf-8")
    shutil.copy(ROOT / "docker-compose.yml", stack / "docker-compose.yml")
    files = ["-f", str(stack / "docker-compose.yml")]
    if quarantine:
        files += ["-f", str(ROOT / "docker-compose.standby.yml")]
    environ = {k: v for k, v in os.environ.items() if not k.startswith(("PULSE_", "COMPOSE_"))}
    environ.update(PULSE_SOCKET_DIR=SOCKET, PULSE_COOKIE_FILE=COOKIE, MSYS_NO_PATHCONV="1")
    rendered = subprocess.run(  # noqa: S603 — fixed argv, the docker found on PATH
        [
            DOCKER,
            "compose",
            "-p",
            "prometheya",
            "--project-directory",
            str(stack),
            *files,
            "--profile",
            "*",
            "config",
            "--format",
            "json",
            "--no-env-resolution",
        ],
        capture_output=True,
        env=environ,
        timeout=120,
    )
    assert rendered.returncode == 0, rendered.stderr.decode("utf-8", "replace")
    config = json.loads(rendered.stdout)
    # Never vacuous: the render holds the stack, the parked services included.
    assert set(check_compose.REHEARSED) | set(check_compose.PRIMARY_ONLY) <= set(config["services"])
    # The vault («И-5a»): no port, no device, its own env_file, a named volume,
    # and the backend reads that volume read-only.
    vault = config["services"]["vault"]
    assert "ports" not in vault and "devices" not in vault and "device_cgroup_rules" not in vault
    assert [Path(e["path"]).parts[-2:] for e in vault["env_file"]] == [("vault", ".env")]
    assert [(m["type"], m["source"], m["target"]) for m in vault["volumes"]] == [
        ("volume", "vault_data", "/data")
    ]
    # «В-32»: the backend never mounts the vault's data -- read access to it is
    # the vault's server side. It reads the sealed copies, read-only.
    backend_mounts = config["services"]["backend"]["volumes"]
    assert [m for m in backend_mounts if m.get("source") == "vault_data"] == [], (
        "the vault's data is back in the backend: only vault_backup may mount it"
    )
    assert [
        (m["target"], m.get("read_only"))
        for m in backend_mounts
        if m.get("source") == "vault_backups"
    ] == [("/vault-backups", True)]
    # «И-13»: the sealed copies that wait for Drive are the backend's alone,
    # in a named volume (a deploy empties /tmp), and writable there.
    spoolers = sorted(
        name
        for name, service in config["services"].items()
        if any(m.get("source") == "backup_spool" for m in service.get("volumes", []))
    )
    assert spoolers == ["backend"]
    assert [
        (m["type"], m["target"], m.get("read_only", False))
        for m in backend_mounts
        if m.get("source") == "backup_spool"
    ] == [("volume", "/var/spool/prometheya/backups", False)]
    # «ЗК-1»: the files of workers' «Звернення» are the backend's alone, in a
    # named volume outside the image and the dump, and writable there.
    keepers = sorted(
        name
        for name, service in config["services"].items()
        if any(m.get("source") == "request_media" for m in service.get("volumes", []))
    )
    assert keepers == ["backend"]
    assert [
        (m["type"], m["target"], m.get("read_only", False))
        for m in backend_mounts
        if m.get("source") == "request_media"
    ] == [("volume", "/var/lib/prometheya/request_media", False)]
    readers = sorted(
        name
        for name, service in config["services"].items()
        if any(m.get("source") == "vault_data" for m in service.get("volumes", []))
    )
    assert readers == ["vault", "vault_backup"]
    sidecar = config["services"]["vault_backup"]
    assert sidecar["network_mode"] == "none"
    assert sidecar["read_only"] is True
    assert sidecar["user"] == "app"
    assert "env_file" not in sidecar and "ports" not in sidecar and "networks" not in sidecar
    assert sidecar["profiles"] == ["vault-backup"]
    assert [
        (m["type"], Path(m["source"]).name, m["target"], m.get("read_only", False))
        for m in sidecar["volumes"]
    ] == [
        ("volume", "vault_data", "/vault-data", True),
        ("volume", "vault_backups", "/vault-backups", False),
        ("volume", "vault_sign", "/sign", False),
        ("bind", "backup.pub", "/run/vault_backup.pub", True),
    ]
    assert sidecar["volumes"][3]["bind"] == {"create_host_path": False}
    # «И-5a-fix-2»: the signing key lives in its own volume, which only the
    # sidecar mounts; the backend still has exactly the copies, read-only.
    signers = sorted(
        name
        for name, service in config["services"].items()
        if any(m.get("source") == "vault_sign" for m in service.get("volumes", []))
    )
    assert signers == ["vault_backup"]
    assert [
        (m["type"], m["source"], m["target"], m.get("read_only", False))
        for m in backend_mounts
        if str(m.get("source", "")).startswith("vault")
    ] == [("volume", "vault_backups", "/vault-backups", True)]
    refusals = check_compose.judge(
        config, stack=str(stack), allow_sources=ALLOWED, quarantine=quarantine
    )
    assert refusals == [], (
        "check_compose.py refuses the repository's own compose file -- the standby "
        f"would refuse the deploy: {refusals}"
    )


# --- check_bundle.py -----------------------------------------------------------


# (name, kind, data, mode) as serve.sh's `tar -c -C work -f - .` lists them.
Member = tuple[str, bytes, bytes, int]
DIR, FILE = tarfile.DIRTYPE, tarfile.REGTYPE

GOOD: list[Member] = [
    (".", DIR, b"", 0o700),
    ("./.env", FILE, b"PULSE_SOCKET_DIR=/run/user/1000/pulse\n", 0o644),
    ("./Backend", DIR, b"", 0o755),
    ("./Backend/.env", FILE, b"BACKUP_ENCRYPTION_KEY=k\n", 0o600),
    ("./Backend/secrets", DIR, b"", 0o700),
    ("./Backend/secrets/token.json", FILE, b"{}", 0o600),
    ("./Backend/secrets/credentials.json", FILE, b"{}", 0o600),
    # The Drive service account's key («И-7a»), restored by deploy.yml beside the token.
    ("./Backend/secrets/service-account.json", FILE, b"{}", 0o600),
    ("./certbot-etc.tar", FILE, b"", 0o644),
    ("./docker-compose.yml", FILE, b"services: {}\n", 0o644),
    ("./scripts", DIR, b"", 0o755),
    ("./scripts/db_roles.sql", FILE, b"SELECT 1;\n", 0o644),
    ("./STANDBY_PROJECT", FILE, b"prometheya\n", 0o644),
    # The password vault («И-5a»): its env_file, and its data without
    # attachments SEALED to the standby's key, with its meta («В-32»).
    ("./vault", DIR, b"", 0o755),
    ("./vault/.env", FILE, b"ADMIN_TOKEN=''\n", 0o600),
    ("./vault-data.enc", FILE, b"", 0o644),
    ("./vault-meta.json", FILE, b"{}", 0o644),
    # «И-5a-fix-2»: the copy's signature and the sidecar's signing key.
    ("./vault-data.sig", FILE, b"", 0o644),
    ("./vault-sign.pub", FILE, b"", 0o644),
]


def test_an_unsealed_vault_copy_in_the_bundle_is_refused(tmp_path: Path):
    """«В-32»: the bundle carries the vault only sealed; the old tar is a stranger now."""
    bundle = _tar(tmp_path / "b.tar", [*GOOD, ("./vault-data.tar", FILE, b"", 0o644)])
    assert check_bundle.check(str(bundle)) == ["./vault-data.tar — такого файла пакет не містить"]


def _tar(path: Path, members: list[Member], links: dict[str, str] | None = None) -> Path:
    links = links or {}
    with tarfile.open(path, "w", format=tarfile.GNU_FORMAT) as archive:
        for name, kind, data, mode in members:
            info = tarfile.TarInfo(name)
            info.type = kind
            info.mode = mode
            if name in links:
                info.linkname = links[name]
            if kind == FILE:
                info.size = len(data)
                archive.addfile(info, io.BytesIO(data))
            else:
                archive.addfile(info)
    return path


def _with(name: str, kind: bytes, mode: int = 0o644) -> list[Member]:
    """GOOD with one member replaced (or added) by NAME of KIND."""
    rest = [m for m in GOOD if m[0] != name]
    return [*rest, (name, kind, b"", mode)]


def test_the_bundle_serve_sh_makes_passes(tmp_path: Path):
    bundle = _tar(tmp_path / "b.tar", GOOD)
    assert check_bundle.check(str(bundle)) == []
    done = _run("check_bundle.py", str(bundle))
    assert (done.returncode, done.stdout) == (0, b"")


def test_the_optional_members_may_be_absent(tmp_path: Path):
    """No repo-root .env, no Drive keys, no certificate, no vault: a box that never had them."""
    required = [
        m
        for m in GOOD
        if m[0] not in ("./.env", "./certbot-etc.tar")
        and not m[0].startswith(("./Backend/secrets", "./vault"))
    ]
    assert check_bundle.check(str(_tar(tmp_path / "b.tar", required))) == []


@pytest.mark.parametrize(
    ("members", "links", "refusal"),
    [
        (
            _with("./Backend/secrets/token.json", tarfile.SYMTYPE),
            {"./Backend/secrets/token.json": "/home/svob/standby/standby.conf"},
            "./Backend/secrets/token.json — символьне посилання",
        ),
        (
            _with("./docker-compose.yml", tarfile.LNKTYPE),
            {"./docker-compose.yml": "./Backend/.env"},
            "./docker-compose.yml — жорстке посилання",
        ),
        (_with("./scripts/db_roles.sql", tarfile.CHRTYPE), {}, "./scripts/db_roles.sql — пристрій"),
        (_with("./scripts", tarfile.BLKTYPE), {}, "./scripts — пристрій"),
        (
            _with("./certbot-etc.tar", tarfile.FIFOTYPE),
            {},
            "./certbot-etc.tar — не файл і не каталог",
        ),
        (_with("./STANDBY_PROJECT", b"Z"), {}, "./STANDBY_PROJECT — не файл і не каталог"),
        (
            _with("./Backend/.env", FILE, 0o4755),
            {},
            "./Backend/.env — біти setuid/setgid/sticky",
        ),
        (_with("./scripts", DIR, 0o1777), {}, "./scripts — біти setuid/setgid/sticky"),
        (
            [*GOOD, ("./docker-compose.yml", FILE, b"services: {}\n", 0o644)],
            {},
            "./docker-compose.yml — двічі",
        ),
        (_with("./Backend/app.py", FILE), {}, "./Backend/app.py — такого файла пакет не містить"),
        (
            _with("./docker-compose.standby.yml", FILE),
            {},
            "./docker-compose.standby.yml — такого файла пакет не містить",
        ),
        (
            _with("./Backend/secrets/.token.json", FILE),
            {},
            "./Backend/secrets/.token.json — такого файла пакет не містить",
        ),
        (
            _with("./Backend/secrets/notes.txt", FILE),
            {},
            "./Backend/secrets/notes.txt — такого файла пакет не містить",
        ),
        (
            _with("./Backend/secrets/old", DIR, 0o700),
            {},
            "./Backend/secrets/old — такого файла пакет не містить",
        ),
        (
            _with("../standby/rehearse.sh", FILE),
            {},
            "../standby/rehearse.sh — такого файла пакет не містить",
        ),
        (_with("/etc/cron.d/x", FILE), {}, "/etc/cron.d/x — такого файла пакет не містить"),
        (
            [m for m in GOOD if m[0] != "./STANDBY_PROJECT"],
            {},
            "немає ./STANDBY_PROJECT",
        ),
    ],
)
def test_a_bundle_serve_sh_would_never_make_is_refused(
    tmp_path: Path, members: list[Member], links: dict[str, str], refusal: str
):
    bundle = _tar(tmp_path / "b.tar", members, links)
    assert check_bundle.check(str(bundle)) == [refusal]


def test_a_bundle_over_the_cap_is_refused_before_it_is_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setattr(check_bundle, "BUNDLE_MAX_MB", 1)
    bundle = tmp_path / "b.tar"
    bundle.write_bytes(b"\0" * (1024 * 1024 + 1))
    assert check_bundle.check(str(bundle)) == ["понад 1 МБ — такого пакета не буває"]


def test_main_names_the_bundle_in_every_refusal(tmp_path: Path):
    bundle = _tar(tmp_path / "b.tar", _with("./Backend/app.py", FILE))
    done = _run("check_bundle.py", str(bundle))
    assert done.returncode == 1
    assert done.stdout.decode("utf-8") == (
        "пакет з основного: ./Backend/app.py — такого файла пакет не містить\n"
    )


@pytest.mark.parametrize(
    ("args", "words"),
    [
        ((), "використання: check_bundle.py BUNDLE.tar"),
        (("a.tar", "b.tar"), "використання: check_bundle.py BUNDLE.tar"),
        (("absent.tar",), "пакет з основного не прочитано як tar"),
    ],
)
def test_main_refuses_wrong_arguments(tmp_path: Path, args: tuple[str, ...], words: str):
    done = _run("check_bundle.py", *(str(tmp_path / a) for a in args))
    assert done.returncode == 2
    assert words in done.stderr.decode("utf-8")


def test_main_refuses_what_is_not_a_tar(tmp_path: Path):
    garbage = tmp_path / "b.tar"
    garbage.write_bytes(b"<html>502 Bad Gateway</html>\n" * 40)
    done = _run("check_bundle.py", str(garbage))
    assert done.returncode == 2
    assert "пакет з основного не прочитано як tar" in done.stderr.decode("utf-8")


def test_the_cap_is_the_same_on_both_sides():
    """lib.sh cuts the stream one byte past the cap that check_bundle.py refuses."""
    lib = (STANDBY / "lib.sh").read_text(encoding="utf-8")
    match = re.search(r"^BUNDLE_MAX_MB=(\d+)$", lib, re.M)
    assert match, "BUNDLE_MAX_MB=… is not in lib.sh"
    assert int(match.group(1)) == check_bundle.BUNDLE_MAX_MB


# --- check_bundle.py --vault: the password vault's copy («И-5a») ---------------

SYM, HARD = tarfile.SYMTYPE, tarfile.LNKTYPE

GOOD_VAULT: list[Member] = [
    ("db.sqlite3", FILE, b"SQLite format 3\x00", 0o644),
    ("rsa_key.pem", FILE, b"key", 0o644),
    ("config.json", FILE, b"{}", 0o644),
    ("attachments", DIR, b"", 0o755),
    ("attachments/0f8e-cipher", DIR, b"", 0o755),
    ("attachments/0f8e-cipher/a1b2c3", FILE, b"scan", 0o644),
    ("sends", DIR, b"", 0o755),
    ("sends/s-1", FILE, b"send", 0o644),
]


def test_the_vault_copy_vault_backup_writes_passes(tmp_path: Path):
    copy = _tar(tmp_path / "v.tar", GOOD_VAULT)
    assert check_bundle.check_vault(str(copy)) == []
    done = _run("check_bundle.py", "--vault", str(copy))
    assert (done.returncode, done.stdout) == (0, b"")


@pytest.mark.skipif(os.name != "posix", reason="the copy keeps POSIX modes; Windows reports 0666")
def test_the_real_module_s_copy_passes(tmp_path: Path):
    """What services/vault_backup.py actually writes, not a hand-made list."""
    import sqlite3

    from services import vault_backup

    data = tmp_path / "data"
    (data / "attachments" / "c0").mkdir(parents=True)
    connection = sqlite3.connect(data / "db.sqlite3")
    connection.execute("CREATE TABLE users (uuid TEXT)")
    connection.commit()
    connection.close()
    (data / "rsa_key.pem").write_text("key", encoding="utf-8")
    (data / "attachments" / "c0" / "f1").write_bytes(b"x")
    for path in data.rglob("*"):
        path.chmod(0o755 if path.is_dir() else 0o644)
    vault_backup.snapshot_to_file(tmp_path / "v.tar", data)
    assert check_bundle.check_vault(str(tmp_path / "v.tar")) == []


@pytest.mark.parametrize(
    ("members", "links", "refusal"),
    [
        (
            [*GOOD_VAULT, ("../etc/cron.d/x", FILE, b"* * * * * root sh", 0o644)],
            None,
            "../etc/cron.d/x — такого файла сховище не містить",
        ),
        (
            [*GOOD_VAULT, ("attachments/../../x", FILE, b"x", 0o644)],
            None,
            "attachments/../../x — такого файла сховище не містить",
        ),
        (
            [*GOOD_VAULT, ("/etc/passwd", FILE, b"x", 0o644)],
            None,
            "/etc/passwd — такого файла сховище не містить",
        ),
        (
            [*GOOD_VAULT, ("attachments/link", SYM, b"", 0o777)],
            {"attachments/link": "/etc/shadow"},
            "attachments/link — символьне посилання",
        ),
        (
            [*GOOD_VAULT, ("sends/hard", HARD, b"", 0o644)],
            {"sends/hard": "db.sqlite3"},
            "sends/hard — жорстке посилання",
        ),
        (
            [m for m in GOOD_VAULT if m[0] != "rsa_key.pem"]
            + [("rsa_key.pem", FILE, b"key", 0o4755)],
            None,
            "rsa_key.pem — біти setuid/setgid/sticky",
        ),
        (
            [m for m in GOOD_VAULT if m[0] != "config.json"]
            + [("config.json", FILE, b"{}", 0o666)],
            None,
            "config.json — запис дозволено групі чи всім",
        ),
        (
            [*GOOD_VAULT, ("db.sqlite3-wal", FILE, b"", 0o644)],
            None,
            "db.sqlite3-wal — такого файла сховище не містить",
        ),
        (
            [*GOOD_VAULT, (".ssh", DIR, b"", 0o700)],
            None,
            ".ssh — такого файла сховище не містить",
        ),
        (
            [*GOOD_VAULT, ("rsa_key.pem", FILE, b"other", 0o644)],
            None,
            "rsa_key.pem — двічі",
        ),
        (
            [m for m in GOOD_VAULT if m[0] != "db.sqlite3"],
            None,
            "немає db.sqlite3",
        ),
    ],
    ids=[
        "dot-dot",
        "dot-dot-inside-a-tree",
        "absolute",
        "symlink",
        "hard-link",
        "setuid",
        "world-writable",
        "a-stale-wal",
        "a-dotted-directory",
        "twice",
        "no-database",
    ],
)
def test_a_vault_copy_restore_vault_must_not_extract_is_refused(
    tmp_path: Path, members: list[Member], links: dict[str, str] | None, refusal: str
):
    copy = _tar(tmp_path / "v.tar", members, links)
    assert f"сховище паролів: {refusal}" in check_bundle.check_vault(str(copy))
    done = _run("check_bundle.py", "--vault", str(copy))
    assert done.returncode == 1
    assert f"пакет з основного: сховище паролів: {refusal}" in done.stdout.decode("utf-8")


def _good_vault_bytes(tmp_path: Path) -> bytes:
    return _tar(tmp_path / "good.tar", GOOD_VAULT).read_bytes()


def test_a_vault_copy_with_bytes_after_its_end_is_refused(tmp_path: Path):
    copy = tmp_path / "v.tar"
    copy.write_bytes(_good_vault_bytes(tmp_path) + b"#!/bin/sh")
    assert "сховище паролів: дані після кінця архіву" in check_bundle.check_vault(str(copy))


def test_a_member_hidden_after_a_zero_block_is_refused_and_never_rebuilt(tmp_path: Path):
    """A reader that skips zero blocks (GNU tar -i) would extract the second archive."""
    hidden = _tar(tmp_path / "h.tar", [("../../etc/cron.d/x", FILE, b"* * * * * root sh", 0o644)])
    copy = tmp_path / "v.tar"
    copy.write_bytes(_good_vault_bytes(tmp_path) + hidden.read_bytes())
    rebuilt = tmp_path / "rebuilt.tar"
    refusals = check_bundle.check_vault(str(copy), str(rebuilt))
    assert "сховище паролів: дані після кінця архіву" in refusals
    assert not rebuilt.exists()
    done = _run("check_bundle.py", "--vault", str(copy), str(rebuilt))
    assert done.returncode == 1
    assert not rebuilt.exists()


def test_the_rebuilt_copy_keeps_the_members_and_none_of_their_headers(tmp_path: Path):
    """Owners, names of owners, pax records: nothing of the primary's headers is copied."""
    copy = tmp_path / "v.tar"
    with tarfile.open(copy, "w", format=tarfile.PAX_FORMAT) as archive:
        for name, kind, data, mode in GOOD_VAULT:
            info = tarfile.TarInfo(name)
            info.type, info.mode, info.mtime = kind, mode, 1_700_000_000
            info.uid, info.gid, info.uname, info.gname = 4242, 4242, "evil", "evil"
            info.pax_headers = {"comment": "from the primary"}
            info.size = len(data) if kind == FILE else 0
            archive.addfile(info, io.BytesIO(data) if kind == FILE else None)
    rebuilt = tmp_path / "rebuilt.tar"
    assert check_bundle.check_vault(str(copy), str(rebuilt)) == []
    with tarfile.open(rebuilt) as out:
        members = out.getmembers()
        assert [m.name for m in members] == [m[0] for m in GOOD_VAULT]
        for member, (_, kind, data, mode) in zip(members, GOOD_VAULT, strict=True):
            owners = (member.uid, member.gid, member.uname, member.gname)
            assert (member.type, member.mode, owners) == (kind, mode, (0, 0, "", ""))
            assert (member.mtime, member.pax_headers) == (1_700_000_000, {})
            if kind == FILE:
                extracted = out.extractfile(member)
                assert extracted is not None
                assert extracted.read() == data
    assert check_bundle.check_vault(str(rebuilt)) == []
    if os.name == "posix":
        assert rebuilt.stat().st_mode & 0o777 == 0o600


# --- check_bundle.py --vault-sealed / --vault-counts («В-32») ----------------


def _meta(path: Path, sealed: bytes, *, users: int = 1, items: int = 2) -> Path:
    import hashlib

    meta = {
        "stamp": "20261024-110509",
        "sealed_at": "2026-10-24T11:05:09+03:00",
        "users": users,
        "items": items,
        "copies": {"core": {"file": "x.core.enc", "sha256": hashlib.sha256(sealed).hexdigest()}},
    }
    path.write_text(json.dumps(meta), encoding="utf-8")
    return path


def test_a_sealed_copy_that_matches_its_meta_passes(tmp_path: Path):
    sealed = tmp_path / "vault-data.enc"
    sealed.write_bytes(b"PRMVLT1\nsealed")
    meta = _meta(tmp_path / "vault-meta.json", sealed.read_bytes())
    assert check_bundle.check_vault_sealed(str(sealed), str(meta)) == []
    done = _run("check_bundle.py", "--vault-sealed", str(sealed), str(meta))
    assert (done.returncode, done.stdout) == (0, b"")


@pytest.mark.parametrize(
    ("meta_text", "refusal"),
    [
        ("not json", "опис копії не прочитано"),
        ('{"users": 1, "items": 2}', "немає sha256"),
        (
            '{"copies": {"core": {"sha256": "' + "0" * 64 + '"}}}',
            "немає кількостей",
        ),
    ],
    ids=["junk", "no-sha", "no-counts"],
)
def test_a_meta_that_says_too_little_is_refused(tmp_path: Path, meta_text: str, refusal: str):
    sealed = tmp_path / "vault-data.enc"
    sealed.write_bytes(b"x")
    meta = tmp_path / "vault-meta.json"
    meta.write_text(meta_text, encoding="utf-8")
    refusals = check_bundle.check_vault_sealed(str(sealed), str(meta))
    assert len(refusals) == 1 and refusal in refusals[0]


def test_a_sealed_copy_that_differs_from_its_meta_is_refused(tmp_path: Path):
    sealed = tmp_path / "vault-data.enc"
    sealed.write_bytes(b"swapped")
    meta = _meta(tmp_path / "vault-meta.json", b"original")
    assert check_bundle.check_vault_sealed(str(sealed), str(meta)) == [
        "сховище паролів: запечатана копія не збігається зі своїм описом (sha256)"
    ]
    done = _run("check_bundle.py", "--vault-sealed", str(sealed), str(meta))
    assert done.returncode == 1


# --- check_bundle.py --vault-name: the signed name bound to the meta («И-5a-fix-2b»)


def _named_meta(tmp_path: Path, file: object) -> Path:
    path = tmp_path / "vault-meta.json"
    path.write_text(json.dumps({"copies": {"core": {"file": file}}}), encoding="utf-8")
    return path


@pytest.mark.parametrize(
    ("name", "stamp"),
    [
        ("vault_20261024-110509.core.enc", "20261024-110509"),
        ("vault_20261024-0220.core.enc", "20261024-0220"),
    ],
    ids=["on-demand", "night"],
)
def test_the_signed_core_file_the_meta_names_gives_its_stamp(tmp_path: Path, name: str, stamp: str):
    meta = _named_meta(tmp_path, name)
    assert check_bundle.vault_signed_stamp(name, str(meta)) == ([], stamp)
    done = _run("check_bundle.py", "--vault-name", name, str(meta))
    assert (done.returncode, done.stdout) == (0, f"{stamp}\n".encode())


@pytest.mark.parametrize(
    ("signed", "named", "refusal"),
    [
        (
            "vault_20261024-110509.core.enc",
            "vault_20261025-090000.core.enc",
            "підпис належить копії vault_20261024-110509.core.enc, "
            "а опис веде до vault_20261025-090000.core.enc",
        ),
        (
            "vault_20261024-110509.core.enc",
            "../x\nНовий рядок",
            "підпис належить копії vault_20261024-110509.core.enc, а опис веде до ..?x????????????",
        ),
        (
            "vault_20261024-110509.full.enc",
            "vault_20261024-110509.full.enc",
            "назва копії vault_20261024-110509.full.enc — не vault_<час>.core.enc, "
            "такої обробник копій не пише",
        ),
        (
            "vault_20261324-110509.core.enc",
            "vault_20261324-110509.core.enc",
            "у назві копії vault_20261324-110509.core.enc неможливий час",
        ),
        ("vault_20261024-110509.core.enc", None, "в описі копії немає назви файла копії"),
    ],
    ids=["another-copy", "a-hostile-name", "the-full-copy", "month-13", "no-name"],
)
def test_a_signed_name_the_meta_does_not_bind_is_refused(
    tmp_path: Path, signed: str, named: object, refusal: str
):
    meta = _named_meta(tmp_path, named)
    assert check_bundle.vault_signed_stamp(signed, str(meta)) == (
        [f"сховище паролів: {refusal}"],
        "",
    )
    done = _run("check_bundle.py", "--vault-name", signed, str(meta))
    assert done.returncode == 1
    assert done.stdout.decode("utf-8") == f"пакет з основного: сховище паролів: {refusal}\n"


def _vault_db_tar(
    tmp_path: Path, *, users: int, items: int, wal: bool = True, schema: str = ""
) -> Path:
    import sqlite3

    db = tmp_path / "vault.sqlite3"
    connection = sqlite3.connect(db)
    if wal:
        connection.execute("PRAGMA journal_mode=WAL")
    if schema:
        connection.executescript(schema)
    else:
        connection.execute("CREATE TABLE users (uuid TEXT)")
    connection.execute("CREATE TABLE ciphers (uuid TEXT)")
    connection.executemany("INSERT INTO users VALUES (?)", [(f"u{n}",) for n in range(users)])
    connection.executemany("INSERT INTO ciphers VALUES (?)", [(f"c{n}",) for n in range(items)])
    connection.commit()
    connection.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    connection.close()
    data = db.read_bytes()
    if wal:
        assert data[18:20] == b"\x02\x02"
    return _tar(tmp_path / "rebuilt.tar", [("db.sqlite3", FILE, data, 0o644)])


def test_the_rebuilt_copy_s_counts_match_the_meta(tmp_path: Path):
    rebuilt = _vault_db_tar(tmp_path, users=3, items=5)
    meta = _meta(tmp_path / "vault-meta.json", b"", users=3, items=5)
    refusals, line = check_bundle.vault_counts(str(rebuilt), str(meta))
    assert refusals == []
    assert line == "сховище паролів: користувачів 3, записів 5 — як в описі копії"
    done = _run("check_bundle.py", "--vault-counts", str(rebuilt), str(meta))
    assert done.returncode == 0
    assert done.stdout.decode("utf-8").strip() == line


def test_a_rebuilt_copy_that_lost_rows_is_refused(tmp_path: Path):
    rebuilt = _vault_db_tar(tmp_path, users=3, items=4)
    meta = _meta(tmp_path / "vault-meta.json", b"", users=3, items=5)
    refusals, _ = check_bundle.vault_counts(str(rebuilt), str(meta))
    assert refusals == [
        "сховище паролів: після відкриття користувачів 3, записів 4 — а в описі копії 3 і 5"
    ]
    done = _run("check_bundle.py", "--vault-counts", str(rebuilt), str(meta))
    assert done.returncode == 1


# The database is the primary's: read as hostile («В-32», the security review).

VIEW_NAMED_USERS = """
CREATE TABLE real_users (uuid TEXT);
CREATE VIEW users AS SELECT uuid FROM real_users;
CREATE TRIGGER fill INSTEAD OF INSERT ON users BEGIN
    INSERT INTO real_users VALUES (NEW.uuid);
END;
"""
TRIGGER_ON_USERS = """
CREATE TABLE users (uuid TEXT);
CREATE TABLE audit (uuid TEXT);
CREATE TRIGGER spy AFTER INSERT ON users BEGIN INSERT INTO audit VALUES (NEW.uuid); END;
"""


def test_a_view_named_users_is_refused(tmp_path: Path):
    rebuilt = _vault_db_tar(tmp_path, users=3, items=5, schema=VIEW_NAMED_USERS)
    meta = _meta(tmp_path / "vault-meta.json", b"", users=3, items=5)
    refusals, line = check_bundle.vault_counts(str(rebuilt), str(meta))
    assert refusals == ["сховище паролів: у базі копії чуже — trigger fill, view users"]
    assert line == ""
    done = _run("check_bundle.py", "--vault-counts", str(rebuilt), str(meta))
    assert done.returncode == 1


def test_a_trigger_anywhere_is_refused(tmp_path: Path):
    rebuilt = _vault_db_tar(tmp_path, users=3, items=5, schema=TRIGGER_ON_USERS)
    meta = _meta(tmp_path / "vault-meta.json", b"", users=3, items=5)
    refusals, _ = check_bundle.vault_counts(str(rebuilt), str(meta))
    assert refusals == ["сховище паролів: у базі копії чуже — trigger spy"]


def test_a_copy_without_the_ciphers_table_is_refused(tmp_path: Path):
    schema = "CREATE TABLE users (uuid TEXT); CREATE TABLE ciphers_x (uuid TEXT);"
    rebuilt = _vault_db_tar(tmp_path, users=1, items=0, schema=schema)
    with tarfile.open(rebuilt) as archive:
        data = archive.extractfile("db.sqlite3").read()  # type: ignore[union-attr]
    import sqlite3

    db = tmp_path / "no-ciphers.sqlite3"
    db.write_bytes(data)
    connection = sqlite3.connect(db)
    connection.execute("DROP TABLE ciphers")
    connection.commit()
    connection.close()
    rebuilt = _tar(tmp_path / "no-ciphers.tar", [("db.sqlite3", FILE, db.read_bytes(), 0o644)])
    meta = _meta(tmp_path / "vault-meta.json", b"", users=1, items=0)
    refusals, _ = check_bundle.vault_counts(str(rebuilt), str(meta))
    assert refusals == ["сховище паролів: у базі копії немає таблиці ciphers"]


def test_a_check_that_runs_past_its_budget_is_a_refusal(tmp_path: Path):
    rebuilt = _vault_db_tar(tmp_path, users=3, items=5)
    meta = _meta(tmp_path / "vault-meta.json", b"", users=3, items=5)
    refusals, line = check_bundle.vault_counts(str(rebuilt), str(meta), budget=1)
    assert refusals == [
        "сховище паролів: перевірка бази в копії перевищила свій ліміт роботи — "
        "така база не від Vaultwarden"
    ]
    assert line == ""
    # The default budget passes the same file.
    assert check_bundle.vault_counts(str(rebuilt), str(meta))[0] == []


def test_the_copy_is_opened_read_only_without_schema_functions():
    source = (STANDBY / "check_bundle.py").read_text(encoding="utf-8")
    assert '"?mode=ro", uri=True' in source
    assert 'connection.execute("PRAGMA trusted_schema=OFF")' in source
    assert "set_progress_handler" in source
