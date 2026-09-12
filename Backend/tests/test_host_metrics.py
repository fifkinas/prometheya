"""«К-N13»: the server load card — its thresholds, the worst-of rule, its gate.

psutil is replaced in every test that measures: the figures of the machine
running the suite are not something a test can assert on.
"""

from types import SimpleNamespace

import pytest

from services import host_metrics as hm

URL = "/api/v1/director/host-load"
GB = 1024**3


@pytest.mark.parametrize(
    "percent, expected",
    [
        (0, "ok"),
        (74.9, "ok"),
        (75, "warning"),
        (89.9, "warning"),
        (90, "critical"),
        (100, "critical"),
    ],
)
def test_cpu_and_memory_warn_at_75_and_go_critical_at_90(percent, expected):
    assert hm.level_for(percent, hm.CPU_WARNING, hm.CPU_CRITICAL) == expected
    assert hm.level_for(percent, hm.MEMORY_WARNING, hm.MEMORY_CRITICAL) == expected


@pytest.mark.parametrize(
    "percent, expected",
    [(0, "ok"), (79.9, "ok"), (80, "warning"), (89.9, "warning"), (90, "critical")],
)
def test_the_disk_warns_at_80_and_goes_critical_at_90(percent, expected):
    assert hm.level_for(percent, hm.DISK_WARNING, hm.DISK_CRITICAL) == expected


def test_the_gauge_is_the_worst_of_the_three():
    assert hm.worst("ok", "ok", "ok") == "ok"
    assert hm.worst("ok", "warning", "ok") == "warning"
    assert hm.worst("warning", "ok", "critical") == "critical"


@pytest.fixture
def machine(monkeypatch):
    """A machine whose figures the test sets, and a clock the test moves."""
    state = {
        "cpu": 10.0,
        "memory": 20.0,
        "disk": 30.0,
        "disk_paths": [],
        "disk_error": None,
        "clock": 1000.0,
    }

    def cpu_percent(interval=None):
        assert interval is None, "a request must never sleep to sample the CPU"
        return state["cpu"]

    def virtual_memory():
        total = 16 * GB
        return SimpleNamespace(
            percent=state["memory"],
            total=total,
            available=int(total * (1 - state["memory"] / 100)),
        )

    def disk_usage(path):
        state["disk_paths"].append(path)
        if state["disk_error"] is not None:
            raise state["disk_error"]
        return SimpleNamespace(
            percent=state["disk"], used=int(234 * GB * state["disk"] / 100), total=234 * GB
        )

    monkeypatch.setattr(hm.psutil, "cpu_percent", cpu_percent)
    monkeypatch.setattr(hm.psutil, "virtual_memory", virtual_memory)
    monkeypatch.setattr(hm.psutil, "disk_usage", disk_usage)
    monkeypatch.setattr(hm, "time", SimpleNamespace(monotonic=lambda: state["clock"]))
    monkeypatch.setattr(hm, "_last_cpu", None)
    monkeypatch.setattr(hm, "_last_cpu_at", 0.0)
    monkeypatch.delenv("DISK_METRICS_PATH", raising=False)
    return state


def test_a_calm_server_is_green_everywhere(machine):
    load = hm.snapshot()

    assert load["level"] == "ok"
    assert load["cpu"] == {"percent": 10.0, "level": "ok"}
    assert load["memory"]["level"] == "ok"
    assert load["disk"]["level"] == "ok"


def test_one_red_meter_makes_the_whole_card_red(machine):
    machine["disk"] = 91.0

    load = hm.snapshot()

    assert load["cpu"]["level"] == "ok"
    assert load["memory"]["level"] == "ok"
    assert load["disk"]["level"] == "critical"
    assert load["level"] == "critical"


def test_a_disk_at_78_is_calm_where_a_cpu_at_78_is_not(machine):
    machine["cpu"] = 78.0
    machine["disk"] = 78.0

    load = hm.snapshot()

    assert load["cpu"]["level"] == "warning"
    assert load["disk"]["level"] == "ok"
    assert load["level"] == "warning"


def test_memory_used_is_what_the_percent_is_computed_from(machine):
    machine["memory"] = 25.0

    memory = hm.snapshot()["memory"]

    assert memory["total_bytes"] == 16 * GB
    assert memory["used_bytes"] == 4 * GB


def test_the_disk_is_the_containers_until_compose_mounts_the_host(machine, monkeypatch):
    """Question 16 is the owner's: without the mount the figure says whose it is."""
    assert hm.snapshot()["disk"]["scope"] == "container"
    assert machine["disk_paths"][-1] == "/"

    monkeypatch.setenv("DISK_METRICS_PATH", "/hostfs")

    assert hm.snapshot()["disk"]["scope"] == "host"
    assert machine["disk_paths"][-1] == "/hostfs"


def test_an_unreadable_disk_leaves_the_other_two_meters_standing(machine):
    """The mount of question 16 is hand-made; a missing one must not blank the card."""
    machine["disk_error"] = FileNotFoundError(2, "No such file or directory")
    machine["cpu"] = 80.0

    load = hm.snapshot()

    assert load["cpu"]["level"] == "warning"
    assert load["memory"]["level"] == "ok"
    assert load["disk"] == {"available": False, "scope": "container", "path": "/"}
    # The verdict is the worst of what was measured, not critical because one
    # figure is missing.
    assert load["level"] == "warning"


def test_an_unreadable_disk_names_the_path_it_tried(machine, monkeypatch):
    monkeypatch.setenv("DISK_METRICS_PATH", "/hostfs")
    machine["disk_error"] = FileNotFoundError(2, "No such file or directory")

    disk = hm.snapshot()["disk"]

    assert disk == {"available": False, "scope": "host", "path": "/hostfs"}


def test_a_disk_that_was_read_says_so(machine):
    assert hm.snapshot()["disk"]["available"] is True


def test_two_polls_a_moment_apart_share_one_cpu_sample(machine):
    machine["cpu"] = 40.0
    assert hm.snapshot()["cpu"]["percent"] == 40.0

    machine["cpu"] = 100.0  # what a sample a few milliseconds wide can read
    machine["clock"] += hm.MIN_CPU_SAMPLE_S / 2
    assert hm.snapshot()["cpu"]["percent"] == 40.0

    machine["clock"] += hm.MIN_CPU_SAMPLE_S
    assert hm.snapshot()["cpu"]["percent"] == 100.0


@pytest.mark.db
async def test_the_route_is_manage_system_only(client, make_worker, auth_cookie, machine):
    foreman = await make_worker(role="sub_admin")
    boss = await make_worker(role="super_admin", tg_chat_id="6300013")

    refused = await client.get(URL, headers=auth_cookie(foreman))
    answered = await client.get(URL, headers=auth_cookie(boss))

    assert refused.status_code == 403, refused.text
    assert answered.status_code == 200, answered.text
    data = answered.json()["data"]
    assert data["level"] == "ok"
    assert set(data) == {"level", "cpu", "memory", "disk"}
    assert data["disk"]["scope"] == "container"


@pytest.mark.db
async def test_the_card_still_answers_when_the_disk_cannot_be_read(
    client, make_worker, auth_cookie, machine
):
    machine["disk_error"] = OSError("mount gone")
    boss = await make_worker(role="super_admin", tg_chat_id="6300014")

    answered = await client.get(URL, headers=auth_cookie(boss))

    assert answered.status_code == 200, answered.text
    data = answered.json()["data"]
    assert data["disk"] == {"available": False, "scope": "container", "path": "/"}
    assert data["cpu"]["level"] == "ok"


@pytest.mark.db
async def test_the_route_wants_a_session(client, machine):
    assert (await client.get(URL)).status_code == 401
