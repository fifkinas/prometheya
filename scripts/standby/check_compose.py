#!/usr/bin/env python3
"""Judge the compose file the primary sent before the standby runs it («И-2d»).

The standby restores the plant's own stack definition every night and, on the
day of a failover, runs it as the plant. The file comes from the primary, and
the plant user on the standby is in the ``docker`` group: a service definition
is root on this box. So nothing in that file starts before this script has read
what docker would actually run -- the rendered config, every profile included,
the shell's interpolation applied -- and found every key on an allowlist of
what the plant's stack uses:

    docker compose -p P --project-directory STACK -f docker-compose.yml \\
        --profile '*' config --format json --no-env-resolution \\
      | python3 check_compose.py --stack STACK [--allow-source PATH ...] [--quarantine]

Standard library only, run by the host's python -- never by the backend image,
which is the primary's too: what is judged must not be the judge.

Exit 0: nothing refused. Exit 1: one Ukrainian line per refusal on stdout; the
caller makes the first of them the Telegram line and the healthchecks body.
Exit 2: the input is not a rendered compose file, or the arguments are wrong.

A change to docker-compose.yml that adds a mount, a capability or a key the
plant never used fails Backend/tests/test_check_compose.py until this file
allows it in the same pull request: that test runs the repository's own two
files through these rules.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from typing import Any

PREFIX = "docker-compose.yml основного: "

# Every key a service of the plant's stack may carry. The set is an allowlist,
# not a blocklist: a key compose learns next year (a hook that runs privileged,
# a GPU, a host namespace) is refused by name until somebody has read what it
# does and added it here.
SERVICE_KEYS = frozenset(
    {
        "build",
        "cap_drop",
        "cgroup",
        "command",
        "container_name",
        "cpu_shares",
        "cpus",
        "depends_on",
        "device_cgroup_rules",
        "entrypoint",
        "env_file",
        "environment",
        "expose",
        "extra_hosts",
        "healthcheck",
        "hostname",
        "image",
        "init",
        "ipc",
        "labels",
        "logging",
        "mem_limit",
        "mem_reservation",
        "memswap_limit",
        "network_mode",
        "networks",
        "pids_limit",
        "platform",
        "ports",
        "privileged",
        "profiles",
        "pull_policy",
        "read_only",
        "restart",
        "security_opt",
        "shm_size",
        "stdin_open",
        "stop_grace_period",
        "stop_signal",
        "sysctls",
        "tmpfs",
        "tty",
        "ulimits",
        "user",
        "volumes",
        "working_dir",
    }
)

# The one device rule the stack has: char major 180 is the USB printer class,
# and the backend writes the Godex through the read-only /dev bind.
DEVICE_RULES = frozenset({"c 180:* rmw"})
SECURITY_OPTS = frozenset({"no-new-privileges:true", "no-new-privileges=true", "no-new-privileges"})
LOGGING_DRIVERS = frozenset({"json-file", "local"})
IPC_MODES = frozenset({"private", "shareable", "none"})
NETWORK_MODES = frozenset({"none", "bridge"})
# «ПГ-3a»: the one service the plant runs in the host's network, `waker`, which
# sends a table PC's magic packet to the hall's broadcast. Allowed by name and
# only as it ships: no capability, a read-only root, no new privileges, a
# non-root user, no port, no env_file, and nothing mounted but named volumes.
HOST_NETWORK_SERVICES = frozenset({"waker"})
CGROUP_MODES = frozenset({"private"})
# What the frontend publishes to the floor; everything else is 127.0.0.1.
PUBLIC_PORTS = frozenset({"80", "443", "3000"})
LOOPBACK = "127.0.0.1"
# Host /dev, read-only: the printer path (docs/printing.md).
HOST_DEV = "/dev"

MOUNT_TYPES = frozenset({"bind", "volume", "tmpfs"})
BIND_OPTIONS = frozenset({"create_host_path"})
VOLUME_OPTIONS = frozenset({"nocopy", "subpath"})
TMPFS_OPTIONS = frozenset({"size", "mode"})
MOUNT_KEYS = frozenset(
    {"type", "source", "target", "read_only", "bind", "volume", "tmpfs", "consistency"}
)
SERVICE_NETWORK_KEYS = frozenset({"aliases", "ipv4_address", "ipv6_address", "priority"})

TOP_KEYS = frozenset({"name", "services", "volumes", "networks"})
TOP_VOLUME_KEYS = frozenset({"name", "labels", "driver"})
TOP_NETWORK_KEYS = frozenset(
    {"name", "driver", "ipam", "labels", "internal", "attachable", "enable_ipv6"}
)

# The rehearsal's contract with docker-compose.standby.yml, which lives in the
# standby's own ~/standby and is never the primary's to write.
REHEARSED = ("db", "redis", "backend", "frontend")
PRIMARY_ONLY = ("bot", "model_worker", "certbot")
PRIMARY_ONLY_PROFILE = "primary-only"
QUARANTINE_FLAG = "QUARANTINE"
QUARANTINE_BLANKS = (
    "HEARTBEAT_URL",
    "SENTRY_DSN",
    "AUTH_BOT_TOKEN",
    "GOOGLE_DRIVE_FOLDER_ID",
    "GDRIVE_WORKLOG_FOLDER_ID",
    "GDRIVE_BACKUP_FOLDER_ID",
    "HIK_APP_KEY",
    "HIK_SECRET_KEY",
)

# The files compose itself reads on every `up`, relative to the stack.
STACK_FILES = ("docker-compose.yml", ".env")


def _text(value: Any, limit: int = 120) -> str:
    """A value as one printable line, cut: it ends up in a Telegram message."""
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
    text = "".join(ch if ch.isprintable() else " " for ch in text)
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _real(path: str) -> str:
    """The path the kernel would open, symlinks followed, case folded on Windows."""
    return os.path.normcase(os.path.realpath(path))


def _under(path: str, root: str) -> bool:
    """Both real paths; True when PATH is ROOT or inside it."""
    try:
        return os.path.commonpath([path, root]) == root
    except ValueError:  # two drives on Windows
        return False


def _same_source(source: str, allowed: str) -> bool:
    # Exact text, or the same real path -- never a lexical fold of "..", which
    # can disagree with the kernel when a component on the way is a symlink.
    return source == allowed or _real(source) == _real(allowed)


def _names(value: Any) -> list[str]:
    """depends_on, networks and profiles render as a dict or a list of names."""
    if isinstance(value, dict):
        return [str(key) for key in value]
    if isinstance(value, list):
        return [str(item) for item in value]
    return []


def _items(value: Any) -> list[Any]:
    """A list-valued key; a bare string is one item, not its letters."""
    if isinstance(value, list):
        return value
    return [] if value is None else [value]


def _is_root_id(part: str) -> bool:
    """`root`, or a numeric id equal to 0 however it is written (`0`, `00`)."""
    return part == "root" or (part.isdigit() and int(part) == 0)


def _non_root_user(value: Any) -> bool:
    """A compose `user` that is neither root nor in root's group.

    Split at the first ':' into user and group: `0:0`, `root:root`, `00` and
    `1000:0` are all root in one way or the other, and an absent user is the
    image's default, which the lock does not take on trust.
    """
    if value is None or isinstance(value, bool):
        return False
    user, sep, group = str(value).partition(":")
    if not user or _is_root_id(user):
        return False
    return not (sep and (not group or _is_root_id(group)))


def _mapping(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _environment(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        return value
    env: dict[str, Any] = {}
    if isinstance(value, list):
        for item in value:
            name, sep, rest = str(item).partition("=")
            env[name] = rest if sep else None
    return env


class Judge:
    def __init__(self, stack: str, allow_sources: list[str]) -> None:
        self.stack = _real(stack)
        self.allow_sources = allow_sources
        self.refusals: list[str] = []
        # Real paths compose and the scripts read after the first `up`: no
        # container may be able to write over them or plant a symlink in them.
        self.protected = [_real(os.path.join(stack, name)) for name in STACK_FILES]
        # (service, source as rendered, real path, writable) for every bind.
        self.binds: list[tuple[str, str, str, bool]] = []

    def refuse(self, line: str) -> None:
        if line not in self.refusals:
            self.refusals.append(line)

    # The whole file.

    def config(self, config: dict[str, Any], *, quarantine: bool) -> list[str]:
        for key in config:
            if key not in TOP_KEYS and not str(key).startswith("x-"):
                self.refuse(f"верхній ключ «{_text(key)}»")
        services = config.get("services") or {}
        for name, service in services.items():
            self.service(str(name), service)
        self.top_volumes(config.get("volumes") or {})
        self.top_networks(config.get("networks") or {})
        self.binds_against_writable()
        if quarantine:
            self.quarantine(services)
        return self.refusals

    # One service.

    def service(self, name: str, service: Any) -> None:
        if not isinstance(service, dict):
            self.refuse(f"{name} — опис сервісу не є словником")
            return
        for key in service:
            if key not in SERVICE_KEYS:
                self.refuse(f"{name} — ключ «{_text(key)}», якого в стеку заводу немає")
        if service.get("privileged") not in (None, False):
            self.refuse(f"{name} — privileged")
        self.one_of(name, service, "ipc", IPC_MODES)
        if service.get("network_mode") == "host" and name in HOST_NETWORK_SERVICES:
            self.host_network(name, service)
        else:
            self.one_of(name, service, "network_mode", NETWORK_MODES)
        self.one_of(name, service, "cgroup", CGROUP_MODES)
        for rule in _items(service.get("device_cgroup_rules")):
            if rule not in DEVICE_RULES:
                self.refuse(
                    f"{name} — правило пристроїв «{_text(rule)}» (дозволено лише «c 180:* rmw»)"
                )
        for option in _items(service.get("security_opt")):
            if option not in SECURITY_OPTS:
                self.refuse(f"{name} — security_opt «{_text(option)}»")
        driver = _mapping(service.get("logging")).get("driver")
        if driver is not None and driver not in LOGGING_DRIVERS:
            self.refuse(f"{name} — драйвер журналу «{_text(driver)}»")
        for network, settings in _mapping(service.get("networks")).items():
            for key in _mapping(settings):
                if key not in SERVICE_NETWORK_KEYS:
                    self.refuse(f"{name} — параметр мережі {_text(network)} «{_text(key)}»")
        for port in _items(service.get("ports")):
            self.port(name, port)
        for env_file in _items(service.get("env_file")):
            path = env_file.get("path") if isinstance(env_file, dict) else env_file
            if not isinstance(path, str) or not _under(_real(path), self.stack):
                self.refuse(f"{name} — env_file {_text(path)} поза стеком")
            else:
                self.protected.append(_real(path))
        for mount in _items(service.get("volumes")):
            self.mount(name, mount)

    def host_network(self, name: str, service: dict[str, Any]) -> None:
        """The host's network for `waker`, only with every lock it ships with."""
        locks = (
            ("ALL" in _items(service.get("cap_drop")), "cap_drop без ALL"),
            (service.get("read_only") is True, "не read_only"),
            (
                any(option in SECURITY_OPTS for option in _items(service.get("security_opt"))),
                "без no-new-privileges",
            ),
            (_non_root_user(service.get("user")), "від root"),
            (not _items(service.get("ports")), "з портами"),
            (not _items(service.get("env_file")), "з env_file"),
            (
                all(
                    isinstance(m, dict) and m.get("type") == "volume"
                    for m in _items(service.get("volumes"))
                ),
                "з монтуванням, що не є іменованим томом",
            ),
        )
        for holds, why in locks:
            if not holds:
                self.refuse(f"{name} — network_mode: host {why}")

    def one_of(self, name: str, service: dict[str, Any], key: str, allowed: frozenset[str]) -> None:
        if key in service and service[key] not in allowed:
            self.refuse(f"{name} — {key}: {_text(service[key])}")

    def port(self, name: str, port: Any) -> None:
        if not isinstance(port, dict):
            self.refuse(f"{name} — порт у незрозумілому вигляді: {_text(port)}")
            return
        if port.get("host_ip") == LOOPBACK:
            return
        published = port.get("published")
        if not port.get("host_ip") and str(published) in PUBLIC_PORTS:
            return
        shown = published if published else port.get("target")
        self.refuse(f"{name} — порт {_text(shown)} відкрито назовні, не на 127.0.0.1")

    def mount(self, name: str, mount: Any) -> None:
        if not isinstance(mount, dict):
            self.refuse(f"{name} — монтування у незрозумілому вигляді: {_text(mount)}")
            return
        for key in mount:
            if key not in MOUNT_KEYS:
                self.refuse(f"{name} — параметр монтування «{_text(key)}»")
        kind = mount.get("type")
        if kind not in MOUNT_TYPES:
            self.refuse(f"{name} — монтування типу «{_text(kind)}»")
            return
        for key, options in (
            ("bind", BIND_OPTIONS),
            ("volume", VOLUME_OPTIONS),
            ("tmpfs", TMPFS_OPTIONS),
        ):
            for option in _mapping(mount.get(key)):
                if option not in options:
                    self.refuse(f"{name} — параметр {key} «{_text(option)}»")
        if kind == "bind":
            self.bind(name, mount)

    def bind(self, name: str, mount: dict[str, Any]) -> None:
        source = mount.get("source")
        if not isinstance(source, str) or not source:
            self.refuse(f"{name} — bind без джерела")
            return
        writable = mount.get("read_only") is not True
        if source == HOST_DEV:
            if writable:
                self.refuse(f"{name} — bind /dev на запис")
            return
        if any(_same_source(source, allowed) for allowed in self.allow_sources):
            if writable:
                self.refuse(f"{name} — bind {_text(source)} на запис")
            return
        real = _real(source)
        if not _under(real, self.stack):
            self.refuse(f"{name} — bind {_text(source)}")
            return
        self.binds.append((name, source, real, writable))

    def binds_against_writable(self) -> None:
        # A container that can write a directory can put a symlink in it before
        # the next `up` (the failover starts the stack in two stages) or rewrite
        # a file compose reads. So nothing the run depends on may sit inside a
        # writable bind.
        writable = [(name, source, real) for name, source, real, rw in self.binds if rw]
        for name, source, real in writable:
            if any(_under(path, real) for path in self.protected):
                self.refuse(f"{name} — bind {_text(source)} на запис накриває файли стека")
        for name, source, real, _rw in self.binds:
            for _owner, outer_source, outer in writable:
                if real != outer and _under(real, outer):
                    self.refuse(
                        f"{name} — bind {_text(source)} лежить у {_text(outer_source)}, "
                        "який змонтовано на запис"
                    )

    # Top level.

    def top_volumes(self, volumes: Any) -> None:
        for name, volume in _mapping(volumes).items():
            settings = _mapping(volume)
            for key in settings:
                if key not in TOP_VOLUME_KEYS:
                    self.refuse(f"том «{_text(name)}» — {_text(key)}")
            driver = settings.get("driver")
            if driver not in (None, "local"):
                self.refuse(f"том «{_text(name)}» — драйвер «{_text(driver)}»")

    def top_networks(self, networks: Any) -> None:
        for name, network in _mapping(networks).items():
            settings = _mapping(network)
            for key in settings:
                if key not in TOP_NETWORK_KEYS:
                    self.refuse(f"мережа «{_text(name)}» — {_text(key)}")
            driver = settings.get("driver")
            if driver not in (None, "bridge"):
                self.refuse(f"мережа «{_text(name)}» — драйвер «{_text(driver)}»")
            ipam = _mapping(settings.get("ipam"))
            for key in ipam:
                if key != "driver":
                    self.refuse(f"мережа «{_text(name)}» — ipam {_text(key)}")
            if ipam.get("driver") not in (None, "default"):
                self.refuse(f"мережа «{_text(name)}» — ipam-драйвер «{_text(ipam.get('driver'))}»")

    # The rehearsal.

    def quarantine(self, services: dict[str, Any]) -> None:
        backend = services.get("backend")
        if not isinstance(backend, dict):
            self.refuse("у карантині немає сервісу backend")
            return
        env = _environment(backend.get("environment"))
        if str(env.get(QUARANTINE_FLAG)) != "1":
            self.refuse(f"backend — {QUARANTINE_FLAG} не «1»: карантин не діє")
        for blank in QUARANTINE_BLANKS:
            if env.get(blank, None) != "":
                self.refuse(f"backend — {blank} не порожній у карантині")
        for name in PRIMARY_ONLY:
            service = services.get(name)
            if isinstance(service, dict) and PRIMARY_ONLY_PROFILE not in _names(
                service.get("profiles")
            ):
                self.refuse(f"{name} — без профілю {PRIMARY_ONLY_PROFILE} у карантині")
        for name in REHEARSED:
            service = services.get(name)
            if not isinstance(service, dict):
                continue
            for dependency in _names(service.get("depends_on")):
                if dependency not in REHEARSED:
                    self.refuse(
                        f"{name} — залежить від {_text(dependency)}, якого репетиція не запускає"
                    )


def judge(
    config: dict[str, Any], *, stack: str, allow_sources: list[str], quarantine: bool
) -> list[str]:
    """The refusals, without the file prefix; empty when the config passes."""
    return Judge(stack, allow_sources).config(config, quarantine=quarantine)


def main(argv: list[str] | None = None) -> int:
    # A bare "\n" on every platform: the shell takes the first line as the
    # Telegram reason, and a Windows "\r" would ride along on the dev machine.
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            reconfigure(encoding="utf-8", newline="\n")
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--stack", required=True, help="where the bundle was unpacked")
    parser.add_argument(
        "--allow-source",
        action="append",
        default=[],
        help="a host path the caller set (the sound socket, the cookie); read-only",
    )
    parser.add_argument(
        "--quarantine", action="store_true", help="the rehearsal: the override must hold"
    )
    args = parser.parse_args(argv)
    try:
        config = json.loads(sys.stdin.buffer.read().decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as error:
        print(f"відрисовану конфігурацію compose не прочитано: {error}", file=sys.stderr)
        return 2
    if not isinstance(config, dict) or not isinstance(config.get("services"), dict):
        print("відрисована конфігурація compose без services", file=sys.stderr)
        return 2
    refusals = judge(
        config, stack=args.stack, allow_sources=args.allow_source, quarantine=args.quarantine
    )
    for line in refusals:
        print(PREFIX + line)
    return 1 if refusals else 0


if __name__ == "__main__":
    sys.exit(main())
