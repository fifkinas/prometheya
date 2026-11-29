"""The agent updates itself («ПГ-6a», plan P-175, D5 and D7), held to «The wire».

Every test is pure in the way `test_station_agent.py` is: the transport is a
fake answering from lists, the verify and the self-test are seams, and the
state directory and the root-owned lib are folders in `tmp_path`. Two tests at
the end run the real `ssh-keygen` and the real `selftest` subprocess; the first
is skipped only off CI when the tool is absent.
"""

import hashlib
import itertools
import os
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest

from station_agent import agent

NOWHERE = Path("/nonexistent/prometheya-test")


def _bump(version: str, by: int) -> str:
    parts = version.split(".")
    return ".".join([*parts[:-1], str(int(parts[-1]) + by)])


# The offered release is always above the tree's own version. Written as a
# literal it stopped being newer the day the tree took that number: the
# happy path was refused `version` and the main-loop case polled forever
# until the gate ran out of memory (dev run 676, 29.11.2026, agent 1.4).
NEXT = _bump(agent.AGENT_VERSION, 1)
OTHER = _bump(agent.AGENT_VERSION, 2)

RELEASE = (
    b'"""A release under test."""\n'
    + f'AGENT_VERSION = "{NEXT}"\n'.encode()
    + b"REQUIRES_INSTALLER = 3\n"
    + b"print('hello')\n"
)
SIG = b"-----BEGIN SSH SIGNATURE-----\nfake\n-----END SSH SIGNATURE-----\n"
OK = (200, {"status": "success", "data": {}})


def _offer(data: bytes = RELEASE, version: str = NEXT, attempt: int = 7) -> dict:
    return {
        "attempt": attempt,
        "version": version,
        "sha256": hashlib.sha256(data).hexdigest(),
        "size": len(data),
    }


def _poll(jobs: list | None = None, update: dict | None = None, commands: list | None = None):
    data: dict[str, Any] = {"jobs": jobs or []}
    if update is not None:
        data["update"] = update
    if commands is not None:
        data["commands"] = commands
    return (200, {"status": "success", "data": data})


def _job(job_id: str = "j1") -> dict:
    return {"id": job_id, "title": "0000000123", "ezpl_b64": "QQ=="}


# No case here needs more than a few dozen calls. A BaseException, because
# the loop under test survives every Exception by design.
MAX_CALLS = 500


class RunawayLoop(BaseException):
    """The fake server's stop for a loop that would otherwise run forever."""


class Server:
    """Polls answered in order, acks answered 200, two downloads by path."""

    def __init__(self, polls: list, downloads: dict | None = None, acks: list | None = None):
        self.polls = list(polls)
        self.downloads = (
            downloads
            if downloads is not None
            else {agent.RELEASE_PATH: (200, RELEASE), agent.RELEASE_SIG_PATH: (200, SIG)}
        )
        self.ack_answers = list(acks or [])
        self.calls: list[tuple[str, Any]] = []

    def post(self, path: str, payload: dict, key: str | None = None, timeout: float = 0.0):
        self.calls.append((path, payload))
        if len(self.calls) > MAX_CALLS:
            raise RunawayLoop(f"{len(self.calls)} calls: the loop under test never ended")
        if path == agent.POLL_PATH:
            answer = self.polls.pop(0) if len(self.polls) > 1 else self.polls[0]
        elif path == agent.UPDATE_ACK_PATH and self.ack_answers:
            answer = self.ack_answers.pop(0)
        else:
            answer = OK
        if isinstance(answer, Exception):
            raise answer
        return answer

    def get(self, path: str, key: str, limit: int, timeout: float = 0.0):
        self.calls.append((f"GET {path}", None))
        answer = self.downloads[path]
        if isinstance(answer, Exception):
            raise answer
        status, data = answer
        return status, data[: limit + 1]

    def update_acks(self) -> list[dict]:
        return [payload for path, payload in self.calls if path == agent.UPDATE_ACK_PATH]

    def gets(self) -> list[str]:
        return [path for path, _ in self.calls if path.startswith("GET ")]

    def poll_count(self) -> int:
        return sum(1 for path, _ in self.calls if path == agent.POLL_PATH)


class Printer(agent.Device):
    def __init__(self) -> None:
        super().__init__(agent.MOCK_DEVICE)
        self.labels = 0

    def describe(self) -> dict:
        return {"present": True, "device": self.path, "serial": ""}

    def write(self, data: bytes, serial: str = "") -> None:
        self.labels += 1


class Agent(agent.Station):
    """The loop with every outside thing a seam: clock, sleep, verify, self-test, programs."""

    def __init__(self, server: Server, state: agent.StateDir, verify: int = 0, selftest: int = 0):
        super().__init__(
            server,  # type: ignore[arg-type]
            Printer(),
            "k",
            agent.Inventory(NOWHERE, NOWHERE, NOWHERE, NOWHERE),
            state,
        )
        self.verify_code = verify
        self.selftest_code = selftest
        self.clock = 10_000.0
        self.sleeps: list[float] = []
        self.verified: list[bytes] = []
        self.selftested: list[Path] = []

    def _now(self) -> float:
        return self.clock

    def _pause_for(self, seconds: float) -> None:
        self.sleeps.append(seconds)

    def _jitter(self) -> float:
        return 0.0

    def _run(self, argv: list[str]) -> tuple[int, str, str]:
        return 0, "", ""

    def _verify(self, agent_bytes: bytes, sig_path: Path) -> int:
        self.verified.append(agent_bytes)
        assert sig_path.read_bytes() == SIG
        return self.verify_code

    def _selftest(self, agent_path: Path) -> int:
        self.selftested.append(agent_path)
        return self.selftest_code


@pytest.fixture
def state(tmp_path: Path) -> agent.StateDir:
    lib = tmp_path / "lib"
    lib.mkdir()
    (lib / "installer_generation").write_text("3\n")
    (lib / "release_signers").write_text("prometheya-agent-release ssh-ed25519 AAAA\n")
    root = tmp_path / "state"
    root.mkdir()
    return agent.StateDir(root, lib)


def _nothing_staged(state: agent.StateDir) -> None:
    assert not state.trial.exists()
    assert not (state.versions / NEXT).exists()
    assert not (state.incoming / "agent.py").exists()


def _refused(server: Server, reason: str) -> None:
    assert server.update_acks() == [
        {"attempt": 7, "version": NEXT, "status": "refused", "reason": reason}
    ]


# ---- The happy path


def test_an_offer_in_an_idle_round_is_staged_put_on_trial_acked_and_the_process_exits(state):
    server = Server([_poll(update=_offer()), _poll(update=_offer())])
    station = Agent(server, state)

    station.run(rounds=5)

    assert server.update_acks() == [
        {"attempt": 7, "version": NEXT, "status": "staged", "reason": ""}
    ]
    assert state.trial.read_text() == f"{NEXT}\n7\n"
    assert (state.versions / NEXT / "agent.py").read_bytes() == RELEASE
    assert (state.versions / NEXT / "agent.py.sig").read_bytes() == SIG
    assert not (state.incoming / "agent.py").exists(), "the checked download is cleared"
    # The offer's round, then A7's: and then the loop ended instead of polling on.
    assert server.poll_count() == 2
    assert station.verified == [RELEASE]
    assert len(station.selftested) == 1


def test_main_ends_with_exit_0_after_staging_so_systemd_starts_the_launcher(state, monkeypatch):
    server = Server([_poll(update=_offer()), _poll(update=_offer())])
    station = Agent(server, state)
    monkeypatch.setattr(agent, "load_config", lambda path: agent.Config("https://x", "MOCK", ""))
    monkeypatch.setattr(agent, "read_key", lambda: "k")
    monkeypatch.setattr(agent, "Station", lambda *a, **k: station)

    assert agent.main(["run"]) == 0
    assert state.trial.exists()


# ---- A1-A7, each «no» with its reason and nothing staged


@pytest.mark.parametrize("version", ["1.3", "1.2", "0.9"])
def test_a1_a_version_not_above_the_running_one_is_refused_before_any_download(state, version):
    server = Server([_poll(update=_offer(version=version)), _poll()])

    Agent(server, state).run(rounds=1)

    assert server.update_acks() == [
        {"attempt": 7, "version": version, "status": "refused", "reason": "version"}
    ]
    assert server.gets() == []
    assert not state.trial.exists()


def test_a1_a_version_that_failed_here_is_never_tried_again(state):
    state.failed_path.write_text(f"{NEXT}\n")
    server = Server([_poll(update=_offer()), _poll()])

    Agent(server, state).run(rounds=1)

    _refused(server, "version")
    assert server.gets() == []


@pytest.mark.parametrize(
    "answer",
    [OSError("network is unreachable"), (404, b"no signature"), (200, b"")],
    ids=["network", "404", "empty"],
)
def test_a2_a_download_that_does_not_arrive_is_download(state, answer):
    server = Server(
        [_poll(update=_offer()), _poll()],
        downloads={agent.RELEASE_PATH: answer, agent.RELEASE_SIG_PATH: (200, SIG)},
    )

    Agent(server, state).run(rounds=1)

    _refused(server, "download")
    _nothing_staged(state)


def test_a2_a_file_over_512_kb_is_download_and_is_not_read_past_the_limit(state):
    big = b"x" * (agent.MAX_RELEASE_BYTES + 100)
    server = Server(
        [_poll(update=_offer()), _poll()],
        downloads={agent.RELEASE_PATH: (200, big), agent.RELEASE_SIG_PATH: (200, SIG)},
    )

    Agent(server, state).run(rounds=1)

    _refused(server, "download")
    _nothing_staged(state)


def test_a2_bytes_that_are_not_the_offered_sha256_are_sha256(state):
    server = Server(
        [_poll(update=_offer()), _poll()],
        downloads={
            agent.RELEASE_PATH: (200, RELEASE.replace(b"hello", b"hellO")),
            agent.RELEASE_SIG_PATH: (200, SIG),
        },
    )
    station = Agent(server, state)

    station.run(rounds=1)

    _refused(server, "sha256")
    assert station.verified == [], "nothing was verified, let alone run"
    _nothing_staged(state)


def test_a3_a_signature_that_does_not_verify_is_signature_and_nothing_runs(state):
    server = Server([_poll(update=_offer()), _poll()])
    station = Agent(server, state, verify=1)

    station.run(rounds=1)

    _refused(server, "signature")
    assert station.selftested == [], "an unverified file is never started"
    _nothing_staged(state)


def test_a3_a_pc_without_ssh_keygen_is_installer_which_halts_nobody(state):
    server = Server([_poll(update=_offer()), _poll()])

    Agent(server, state, verify=127).run(rounds=1)

    _refused(server, "installer")
    _nothing_staged(state)


def test_a4_a_file_that_names_another_version_is_version(state):
    other = RELEASE.replace(f'"{NEXT}"'.encode(), f'"{OTHER}"'.encode())
    server = Server(
        [_poll(update=_offer(data=other)), _poll()],
        downloads={agent.RELEASE_PATH: (200, other), agent.RELEASE_SIG_PATH: (200, SIG)},
    )

    Agent(server, state).run(rounds=1)

    _refused(server, "version")
    _nothing_staged(state)


@pytest.mark.parametrize(
    "data",
    [
        RELEASE.replace(b"REQUIRES_INSTALLER = 3", b"REQUIRES_INSTALLER = 4"),
        RELEASE.replace(b"REQUIRES_INSTALLER = 3\n", b""),
    ],
    ids=["needs-4", "names-none"],
)
def test_a4_a_release_needing_a_newer_installer_is_installer(state, data):
    server = Server(
        [_poll(update=_offer(data=data)), _poll()],
        downloads={agent.RELEASE_PATH: (200, data), agent.RELEASE_SIG_PATH: (200, SIG)},
    )

    Agent(server, state).run(rounds=1)

    _refused(server, "installer")
    _nothing_staged(state)


def test_a5_a_file_that_does_not_compile_is_compile(state):
    broken = RELEASE + b"def (:\n"
    server = Server(
        [_poll(update=_offer(data=broken)), _poll()],
        downloads={agent.RELEASE_PATH: (200, broken), agent.RELEASE_SIG_PATH: (200, SIG)},
    )
    station = Agent(server, state)

    station.run(rounds=1)

    _refused(server, "compile")
    assert station.selftested == []
    _nothing_staged(state)


def test_a5_a_failed_selftest_is_selftest(state):
    server = Server([_poll(update=_offer()), _poll()])

    Agent(server, state, selftest=1).run(rounds=1)

    _refused(server, "selftest")
    _nothing_staged(state)


def test_a6_a_state_directory_without_room_is_disk(state, monkeypatch):
    monkeypatch.setattr(state, "free_bytes", lambda: 1024)
    server = Server([_poll(update=_offer()), _poll()])

    Agent(server, state).run(rounds=1)

    _refused(server, "disk")
    _nothing_staged(state)


def test_a7_a_label_in_the_last_round_is_printed_and_the_update_waits_as_busy(state):
    server = Server([_poll(update=_offer()), _poll(jobs=[_job()]), _poll()])
    station = Agent(server, state)

    station.run(rounds=1)

    assert station.device.labels == 1  # type: ignore[attr-defined]
    acks = server.update_acks()
    assert acks == [{"attempt": 7, "version": NEXT, "status": "refused", "reason": "busy"}]
    _nothing_staged(state)


def test_a7_an_answer_that_no_longer_carries_the_offer_is_busy_and_nothing_restarts(state):
    """Review «pg6r», finding 1: the server dropped the offer at A7 -- somebody sat down."""
    server = Server([_poll(update=_offer()), _poll(), _poll()])
    station = Agent(server, state)

    station.run(rounds=1)

    _refused(server, "busy")
    _nothing_staged(state)


def test_a7_an_answer_with_another_attempt_is_busy(state):
    server = Server([_poll(update=_offer()), _poll(update=_offer(attempt=8)), _poll()])

    Agent(server, state).run(rounds=1)

    _refused(server, "busy")
    _nothing_staged(state)


def test_a7_a_command_in_the_last_round_is_busy_too(state):
    server = Server(
        [
            _poll(update=_offer()),
            _poll(commands=[{"id": "c1", "kind": "restart_kiosk"}]),
            _poll(),
        ]
    )

    Agent(server, state).run(rounds=1)

    assert server.update_acks()[-1]["reason"] == "busy"
    _nothing_staged(state)


# ---- The idle clock and the round's own work


def test_an_offer_beside_a_label_in_the_same_round_is_busy_and_the_label_prints(state):
    server = Server([_poll(jobs=[_job()], update=_offer()), _poll()])
    station = Agent(server, state)

    station.run(rounds=1)

    assert station.device.labels == 1  # type: ignore[attr-defined]
    _refused(server, "busy")
    assert server.gets() == []


def test_a_label_printed_minutes_ago_makes_the_offer_busy_until_ten_minutes_pass(state):
    server = Server([_poll(jobs=[_job()]), _poll(update=_offer()), _poll(update=_offer())])
    station = Agent(server, state)
    station.run(rounds=1)  # the label, at clock 10 000
    station.clock += 9 * 60

    station.run(rounds=1)

    _refused(server, "busy")
    assert server.gets() == []

    station.clock += 61
    server.polls = [_poll(update=_offer(attempt=8)), _poll(update=_offer(attempt=8))]
    station.run(rounds=1)
    assert server.update_acks()[-1] == {
        "attempt": 8,
        "version": NEXT,
        "status": "staged",
        "reason": "",
    }


def test_a_fresh_start_counts_as_idle(state):
    station = Agent(Server([_poll()]), state)

    assert station.last_job_at is None
    assert station.idle()


def test_a_staged_ack_nobody_heard_is_refused_busy_on_the_next_round(state):
    """Review «pg6r», finding 3: the server may have written `staged` and lost only the answer."""
    server = Server(
        [_poll(update=_offer()), _poll(update=_offer()), _poll()],
        acks=[OSError("network is unreachable")],
    )

    Agent(server, state).run(rounds=2)

    assert not state.trial.exists()
    assert not (state.versions / NEXT).exists()
    assert server.poll_count() == 3, "the loop went on polling on 1.3"
    assert server.update_acks() == [
        {"attempt": 7, "version": NEXT, "status": "staged", "reason": ""},
        {"attempt": 7, "version": NEXT, "status": "refused", "reason": "busy"},
    ]
    assert not state.unheard_path.exists(), "the note ends once the server answered"


@pytest.mark.parametrize("answer", [OSError("unreachable"), (502, {})], ids=["network", "502"])
def test_an_unheard_staged_leaves_a_note_that_survives_until_the_server_answers(state, answer):
    server = Server(
        [_poll(update=_offer()), _poll(update=_offer()), _poll()],
        acks=[answer, OSError("still unreachable")],
    )
    station = Agent(server, state)

    station.run(rounds=1)

    assert state.unheard() == (NEXT, 7)
    station.run(rounds=1)
    assert state.unheard() == (NEXT, 7), "a refusal that did not arrive is sent again"
    station.run(rounds=1)
    assert not state.unheard_path.exists()
    assert [a["status"] for a in server.update_acks()] == ["staged", "refused", "refused"]


def test_a_staged_ack_answered_404_leaves_no_note(state):
    server = Server(
        [_poll(update=_offer()), _poll(update=_offer()), _poll()],
        acks=[(404, {"detail": "Такого оновлення для цього ПК немає."})],
    )

    Agent(server, state).run(rounds=2)

    assert not state.unheard_path.exists()
    assert [a["status"] for a in server.update_acks()] == ["staged"]
    _nothing_staged(state)


def test_a_staged_ack_the_server_refuses_with_409_undoes_the_trial_and_says_busy(state):
    """Review «pg6r», finding 1: the server re-ran its guards on `staged` and one said no."""
    server = Server(
        [_poll(update=_offer()), _poll(update=_offer()), _poll()],
        acks=[(409, {"detail": "ПК «Тестовий ПК» зараз не можна оновлювати"})],
    )
    station = Agent(server, state)

    station.run(rounds=2)

    assert server.update_acks() == [
        {"attempt": 7, "version": NEXT, "status": "staged", "reason": ""},
        {"attempt": 7, "version": NEXT, "status": "refused", "reason": "busy"},
    ]
    _nothing_staged(state)
    assert not state.unheard_path.exists()
    assert server.poll_count() == 3, "the agent stayed on its version and polled on"


@pytest.mark.parametrize(
    "update",
    [
        {"attempt": "7", "version": NEXT, "sha256": "0" * 64, "size": 10},
        {"attempt": 7, "version": f"{NEXT}; rm", "sha256": "0" * 64, "size": 10},
        {"attempt": 7, "version": NEXT, "sha256": "xyz", "size": 10},
        {"attempt": 7, "version": NEXT, "sha256": "0" * 64, "size": 10**9},
        NEXT,
    ],
)
def test_a_malformed_offer_is_ignored_without_an_ack(state, update):
    server = Server([_poll(update=update)])

    Agent(server, state).run(rounds=1)

    assert server.update_acks() == []
    assert server.gets() == []


# ---- The version on trial


def _on_trial(state: agent.StateDir, version: str = agent.AGENT_VERSION) -> None:
    state.trial.write_text(f"{version}\n9\n")
    for v in ("1.1", "1.2", version):
        (state.versions / v).mkdir(parents=True, exist_ok=True)
        (state.versions / v / "agent.py").write_text(f'AGENT_VERSION = "{v}"\n')
    state.current.write_text("1.2\n")


def test_on_trial_the_first_act_is_running_then_it_promotes_itself_and_prunes(state):
    _on_trial(state)
    server = Server([_poll()])
    station = Agent(server, state)

    station.run(rounds=2)

    assert server.calls[0] == (
        agent.UPDATE_ACK_PATH,
        {"attempt": 9, "version": agent.AGENT_VERSION, "status": "running", "reason": ""},
    )
    assert len(server.update_acks()) == 1, "running is sent once"
    # The attempt beside the version: the launcher's fall-back after promotion
    # reports it (review «pg6r», finding 4).
    assert state.current.read_text() == f"{agent.AGENT_VERSION}\n9\n"
    assert state.current_version() == agent.AGENT_VERSION
    assert not state.trial.exists()
    assert not state.trial_alive.exists()
    # The new current and the one before it stay; older ones go.
    assert sorted(p.name for p in state.versions.iterdir()) == ["1.2", agent.AGENT_VERSION]


def test_on_trial_it_touches_trial_alive_at_start_and_on_every_turn_even_offline(state):
    _on_trial(state)
    server = Server([OSError("network is unreachable")], acks=[OSError("unreachable")] * 3)
    station = Agent(server, state)
    stamps: list[str] = []
    real = state.touch_alive

    def touch() -> None:
        real()
        stamps.append(state.trial_alive.read_text())

    state.touch_alive = touch  # type: ignore[method-assign]

    station.run(rounds=3)

    assert len(stamps) >= 3
    assert state.trial.exists(), "not promoted without the server's 200"
    assert station.on_trial == (agent.AGENT_VERSION, 9)


class TimingOut(Server):
    """A server that accepts and never answers: every request takes its whole timeout."""

    def __init__(self) -> None:
        super().__init__([_poll()])
        self.station: Agent | None = None

    def post(self, path: str, payload: dict, key: str | None = None, timeout: float = 0.0):
        assert self.station is not None and timeout > 0
        self.calls.append((path, payload))
        self.station.clock += timeout
        raise TimeoutError("timed out")


def test_on_trial_a_server_that_times_out_never_lets_trial_alive_age_a_minute(state):
    """Review «pg6r», finding 2: ack 15 s + poll 40 s + the backoff once outran the launcher's 60 s.

    Ten minutes of a server that times out on every request: the longest gap
    between two touches of `trial.alive` stays under the launcher's minute, so
    it never reads the version as hung -- and the version stays unpromoted, so
    the launcher's ten-minute network rule is what ends the trial.
    """
    _on_trial(state)
    server = TimingOut()
    station = Agent(server, state)
    server.station = station

    def pause(seconds: float) -> None:
        station.sleeps.append(seconds)
        station.clock += seconds

    station._pause_for = pause  # type: ignore[method-assign]
    touches: list[float] = []
    state.touch_alive = lambda: touches.append(station.clock)  # type: ignore[method-assign]
    start = station.clock

    while station.clock - start < 600:
        station.run(rounds=1)

    gaps = [later - earlier for earlier, later in itertools.pairwise(touches)]
    assert touches[0] == start
    assert max(gaps) < 60 - agent.TRIAL_SLEEP_SLICE_SECONDS
    assert station.on_trial == (agent.AGENT_VERSION, 9), "never promoted without the server"
    assert state.trial.exists()


def test_on_trial_a_long_sleep_is_sliced_so_the_launcher_sees_it_alive(state):
    _on_trial(state)
    station = Agent(Server([_poll()]), state)
    station.on_trial = (agent.AGENT_VERSION, 9)
    touched: list[int] = []
    state.touch_alive = lambda: touched.append(1)  # type: ignore[method-assign]

    station._sleep(agent.REVOKED_SLEEP_SECONDS)

    assert sum(station.sleeps) == agent.REVOKED_SLEEP_SECONDS
    assert max(station.sleeps) <= agent.TRIAL_SLEEP_SLICE_SECONDS
    assert len(touched) >= len(station.sleeps) - 1


def test_an_unpromoted_version_on_trial_ignores_an_offer(state):
    _on_trial(state)
    server = Server([_poll(update=_offer(version=OTHER))], acks=[(409, {"detail": "ні"})] * 5)

    Agent(server, state).run(rounds=2)

    assert [a["status"] for a in server.update_acks()] == ["running", "running"]
    assert server.gets() == []


def test_a_trial_file_for_another_version_does_not_make_this_one_a_trial(state):
    _on_trial(state, version="9.9")
    server = Server([_poll()])

    station = Agent(server, state)
    station.run(rounds=1)

    assert station.on_trial is None
    assert server.update_acks() == []


# ---- rolled_back, once


def test_rolled_back_is_sent_once_from_the_launchers_note_and_the_note_removed(state):
    state.last_fallback.write_text("1.4\nhang\n7\n")
    server = Server([_poll()])

    Agent(server, state).run(rounds=3)

    assert server.update_acks() == [
        {"attempt": 7, "version": "1.4", "status": "rolled_back", "reason": "hang"}
    ]
    assert not state.last_fallback.exists()


def test_rolled_back_that_did_not_reach_the_server_is_sent_on_the_next_turn(state):
    state.last_fallback.write_text("1.4\nnetwork\n7\n")
    server = Server([_poll()], acks=[OSError("unreachable")])

    Agent(server, state).run(rounds=3)

    acks = server.update_acks()
    assert len(acks) == 2 and acks[-1]["reason"] == "network"
    assert not state.last_fallback.exists()


@pytest.mark.parametrize("note", ["1.4\nexploded\n7\n", "../x\ncrash\n7\n", "1.4\ncrash\n-1\n", ""])
def test_a_mangled_note_is_dropped_and_nothing_is_sent(state, note):
    state.last_fallback.write_text(note)
    server = Server([_poll()])

    Agent(server, state).run(rounds=1)

    assert server.update_acks() == []
    assert not state.last_fallback.exists()


# ---- Facts, versions, selftest


def test_the_poll_reports_generation_failed_versions_and_free_space(state):
    state.failed_path.write_text("1.4\nnot a version\n1.4\n1.5\n")
    server = Server([_poll()])

    Agent(server, state).run(rounds=1)

    [(_, body)] = [c for c in server.calls if c[0] == agent.POLL_PATH]
    facts = body["station"]["self_update"]
    assert facts["generation"] == 3
    assert facts["failed"] == ["1.4", "1.5"]
    assert isinstance(facts["free_kb"], int) and facts["free_kb"] > 0


def test_a_pc_installed_before_generation_3_reports_0(tmp_path):
    assert agent.StateDir(tmp_path / "s", tmp_path / "lib").generation() == 0
    (tmp_path / "lib").mkdir()
    (tmp_path / "lib" / "installer_generation").write_text("three\n")
    assert agent.StateDir(tmp_path / "s", tmp_path / "lib").generation() == 0


@pytest.mark.parametrize(
    ("new", "old", "above"),
    [
        ("1.10", "1.9", True),
        ("1.9", "1.10", False),
        ("1.4", "1.3", True),
        ("1.3", "1.3", False),
        ("1.3.0", "1.3", False),
        ("2", "1.99", True),
        ("1.3.1", "1.3", True),
        ("1.3a", "1.3", False),
        ("", "1.3", False),
    ],
)
def test_a_version_is_a_tuple_of_ints(new, old, above):
    assert agent.is_newer(new, old) is above


def test_the_file_declares_its_version_and_installer_on_the_lines_the_launcher_reads():
    text = Path(agent.__file__).read_text(encoding="utf-8")

    assert agent.release_version(text) == agent.AGENT_VERSION
    assert agent.release_installer(text) == agent.REQUIRES_INSTALLER


def _config(tmp_path: Path) -> Path:
    path = tmp_path / "agent.toml"
    path.write_text('server = "https://example.invalid"\ndevice = "MOCK"\n', encoding="utf-8")
    return path


def test_selftest_passes_on_a_good_config_and_fails_without_one(tmp_path):
    assert agent.main(["--config", str(_config(tmp_path)), "selftest"]) == 0
    assert agent.main(["--config", str(tmp_path / "missing.toml"), "selftest"]) == 1
    (tmp_path / "plain.toml").write_text('server = "http://example.invalid"\n')
    assert agent.main(["--config", str(tmp_path / "plain.toml"), "selftest"]) == 1


def test_selftest_of_this_very_file_runs_as_the_previous_version_runs_it(tmp_path, state):
    station = agent.Station(
        Server([_poll()]),  # type: ignore[arg-type]
        Printer(),
        "k",
        agent.Inventory(NOWHERE, NOWHERE, NOWHERE, NOWHERE),
        state,
        config_path=_config(tmp_path),
    )

    assert station._selftest(Path(agent.__file__)) == 0
    assert station._selftest(tmp_path / "no-such-agent.py") != 0


SSH_KEYGEN = shutil.which("ssh-keygen")


@pytest.mark.skipif(
    SSH_KEYGEN is None and not os.environ.get("CI"), reason="no ssh-keygen on this machine"
)
def test_the_real_verify_takes_a_signed_file_and_refuses_one_byte_changed(tmp_path, state):
    assert SSH_KEYGEN, "CI installs openssh-client (scripts/ci/backend.sh)"
    key = tmp_path / "throwaway"
    subprocess.run(  # noqa: S603 -- ssh-keygen found on PATH, fixed arguments
        [SSH_KEYGEN, "-q", "-t", "ed25519", "-N", "", "-C", "test", "-f", str(key)], check=True
    )
    public = (tmp_path / "throwaway.pub").read_text().split()
    state.signers.write_text(
        f'prometheya-agent-release namespaces="prometheya-agent" {public[0]} {public[1]}\n'
    )
    release = tmp_path / "agent.py"
    release.write_bytes(RELEASE)
    subprocess.run(  # noqa: S603 -- as above
        [SSH_KEYGEN, "-Y", "sign", "-q", "-f", str(key), "-n", "prometheya-agent", str(release)],
        check=True,
        capture_output=True,
    )
    station = agent.Station(
        Server([_poll()]),  # type: ignore[arg-type]
        Printer(),
        "k",
        agent.Inventory(NOWHERE, NOWHERE, NOWHERE, NOWHERE),
        state,
    )
    sig = tmp_path / "agent.py.sig"
    real = agent.SSH_KEYGEN
    try:
        agent.SSH_KEYGEN = SSH_KEYGEN
        assert station._verify(RELEASE, sig) == 0
        assert station._verify(RELEASE.replace(b"hello", b"hellO"), sig) != 0
        agent.SSH_KEYGEN = str(tmp_path / "no-ssh-keygen")
        assert station._verify(RELEASE, sig) == 127
    finally:
        agent.SSH_KEYGEN = real
