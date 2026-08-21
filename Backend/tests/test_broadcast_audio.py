"""
The announcement audio pipeline, with every subprocess faked.

The real path needs the host PulseAudio socket and Bluetooth speakers; CI has
neither, and gTTS must never reach translate.google.com from a test (the same
discipline as the Telegram stub, docs/testing.md). What IS worth pinning is
the orchestration: the pre-flight check, the mute/unmute bracket, and which
failure produces which Ukrainian message — the toast is the only diagnostic
the director gets.
"""

from pathlib import Path

import pytest

import services.broadcast_service as bs

SOUNDS_DIR = Path(bs.__file__).resolve().parent.parent / "public" / "sounds"


class FakeAudio:
    """Records every _run_audio call; returns rc by first matching rule."""

    def __init__(self, rules: dict[str, int] | None = None):
        self.calls: list[tuple[str, ...]] = []
        self.rules = rules or {}

    def __call__(self, *cmd: str) -> int:
        self.calls.append(cmd)
        for needle, rc in self.rules.items():
            if needle in " ".join(cmd):
                return rc
        return 0


class FakeTTS:
    """gTTS stand-in: writes a dummy mp3 instead of calling Google."""

    def __init__(self, text: str, lang: str):
        assert lang == "uk"

    def save(self, path: str) -> None:
        Path(path).write_bytes(b"not-really-mp3")


class FakeSinks:
    """What `pactl list short sink-inputs` found — the radio, by default."""

    def __init__(self, ids: list[str] | None = None):
        self.ids = ["7", "9"] if ids is None else ids

    def __call__(self) -> list[str]:
        return list(self.ids)


@pytest.fixture
def sinks(monkeypatch):
    fake = FakeSinks()
    monkeypatch.setattr(bs, "_sink_inputs", fake)
    return fake


@pytest.fixture
def audio(monkeypatch, sinks):
    fake = FakeAudio()
    monkeypatch.setattr(bs, "_run_audio", fake)
    monkeypatch.setattr(bs, "gTTS", FakeTTS)
    return fake


def test_the_happy_path_brackets_playback_with_mute_and_unmute(audio):
    assert (SOUNDS_DIR / "ding_dong.mp3").exists(), "the chime ships with the repo"

    bs.play_factory_announcement("Перерва")

    names = [c[0] for c in audio.calls]
    assert names == [
        "pactl",  # info
        "pactl",  # mute 7
        "pactl",  # mute 9
        "mpg123",
        "paplay",  # the chime
        "mpg123",
        "paplay",  # the voice
        "pactl",  # unmute 7
        "pactl",  # unmute 9
    ]
    assert audio.calls[1][1:] == ("set-sink-input-mute", "7", "1")
    assert audio.calls[2][1:] == ("set-sink-input-mute", "9", "1")
    assert audio.calls[-2][1:] == ("set-sink-input-mute", "7", "0")
    assert audio.calls[-1][1:] == ("set-sink-input-mute", "9", "0")
    # The temp files must not accumulate in the image between announcements.
    assert not (SOUNDS_DIR / "announcement.mp3").exists()
    assert not (SOUNDS_DIR / "announcement.wav").exists()
    assert not (SOUNDS_DIR / "ding_dong.wav").exists()


def test_the_output_volume_is_never_touched(audio):
    """The bug the whole change exists for.

    `set-sink-volume @DEFAULT_SINK@ 20%` turned down the sink the announcement
    itself plays to, so the announcement was ducked along with the radio; the
    restore then wrote a flat 100% over whatever the server had been set to.
    """
    bs.play_factory_announcement("Перерва")

    assert all("set-sink-volume" not in " ".join(c) for c in audio.calls)


def test_the_announcement_goes_out_at_full_scale(audio):
    bs.play_factory_announcement("Перерва")

    played = [c for c in audio.calls if c[0] == "paplay"]
    assert played, "nothing was played"
    assert all(c[1] == "--volume=65536" for c in played)


def test_only_the_streams_that_were_already_playing_are_muted(audio, sinks):
    # The announcement's own stream appears on the sink AFTER this snapshot,
    # which is the whole reason the snapshot is taken before playback.
    sinks.ids = ["3"]

    bs.play_factory_announcement("Перерва")

    muting = [c for c in audio.calls if "set-sink-input-mute" in c]
    assert muting == [
        ("pactl", "set-sink-input-mute", "3", "1"),
        ("pactl", "set-sink-input-mute", "3", "0"),
    ]


def test_a_silent_host_needs_nothing_muted(audio, sinks):
    sinks.ids = []

    bs.play_factory_announcement("Перерва")

    assert all("set-sink-input-mute" not in c for c in audio.calls)
    assert any(c[0] == "paplay" for c in audio.calls)


def test_an_empty_file_from_the_synthesiser_is_an_error_not_a_silent_success(audio, monkeypatch):
    # A truncated answer used to «play» in zero seconds and report success:
    # the radio went quiet, nothing was said, the panel went green.
    class MuteTTS(FakeTTS):
        def save(self, path: str) -> None:
            Path(path).write_bytes(b"")

    monkeypatch.setattr(bs, "gTTS", MuteTTS)

    with pytest.raises(Exception, match="порожній файл"):
        bs.play_factory_announcement("Перерва")

    assert audio.calls[-1][1:] == ("set-sink-input-mute", "9", "0")
    assert not (SOUNDS_DIR / "announcement.mp3").exists()


def test_the_ids_are_read_out_of_pactls_short_listing(monkeypatch):
    class Res:
        returncode = 0
        stdout = (
            "7\talsa_output.pci-0000_00_1f.3\tprotocol-native.c\ts16le 2ch 44100Hz\tRUNNING\n"
            "9\talsa_output.pci-0000_00_1f.3\tprotocol-native.c\tfloat32le 2ch 48000Hz\tRUNNING\n"
        )

    monkeypatch.setattr(bs.subprocess, "run", lambda *a, **k: Res())

    assert bs._sink_inputs() == ["7", "9"]


def test_a_server_that_answers_nothing_reports_nothing_playing(monkeypatch):
    def missing(*a, **k):
        raise FileNotFoundError("pactl")

    monkeypatch.setattr(bs.subprocess, "run", missing)

    assert bs._sink_inputs() == []


def test_a_missing_pulse_socket_names_the_real_problem(audio):
    audio.rules = {"pactl info": 1}

    with pytest.raises(Exception, match="PulseAudio-сокет"):
        bs.play_factory_announcement("Перерва")

    # Nothing was played, and no generic playback error masked the cause.
    assert all(c[0] != "paplay" for c in audio.calls)


def test_missing_mpg123_is_reported_as_a_deploy_problem(audio):
    audio.rules = {"mpg123": 127}

    with pytest.raises(Exception, match="mpg123 не встановлено"):
        bs.play_factory_announcement("Перерва")


def test_a_playback_refusal_points_at_the_speakers(audio):
    audio.rules = {"paplay": 1}

    with pytest.raises(Exception, match="Bluetooth-колонки"):
        bs.play_factory_announcement("Перерва")


def test_the_radio_comes_back_even_when_playback_fails(audio):
    # A radio left muted is a silent shop floor until somebody notices.
    audio.rules = {"paplay": 1}

    with pytest.raises(Exception, match="Bluetooth"):
        bs.play_factory_announcement("Перерва")

    assert audio.calls[-2] == ("pactl", "set-sink-input-mute", "7", "0")
    assert audio.calls[-1] == ("pactl", "set-sink-input-mute", "9", "0")
    # The failed announcement's temp files are still cleaned up.
    assert not (SOUNDS_DIR / "announcement.mp3").exists()


# --- the self-check, which is the panel's only diagnosis --------------------


def _by_name(rows: list[dict]) -> dict[str, dict]:
    return {row["name"]: row for row in rows}


def test_a_healthy_server_reports_all_four_green(audio):
    rows = _by_name(bs.audio_selfcheck())

    assert len(rows) == 4
    assert all(row["ok"] for row in rows.values())
    assert rows[bs.CHECK_SPEECH]["detail"]


def test_a_missing_socket_is_the_row_that_goes_red(audio):
    # The actual state on the factory server: the code is fine, the host
    # PulseAudio socket is not reachable from the container.
    audio.rules = {"pactl info": 1}

    rows = _by_name(bs.audio_selfcheck())

    assert rows[bs.CHECK_SINK]["ok"] is False
    assert "audio-runbook" in rows[bs.CHECK_SINK]["detail"]
    # And the check does not stop there: the remaining three are still answered.
    assert rows[bs.CHECK_DECODER]["ok"] is True
    assert rows[bs.CHECK_PLAYER]["ok"] is True


def test_a_binary_missing_from_the_image_says_so(audio):
    audio.rules = {"paplay": 127}

    rows = _by_name(bs.audio_selfcheck())

    assert rows[bs.CHECK_PLAYER]["ok"] is False
    assert "образі бекенда" in rows[bs.CHECK_PLAYER]["detail"]
    assert rows[bs.CHECK_DECODER]["ok"] is True


def test_no_internet_shows_up_as_the_speech_row(audio, monkeypatch):
    class DeadTTS:
        def __init__(self, text: str, lang: str):
            raise RuntimeError("no route to host")

    monkeypatch.setattr(bs, "gTTS", DeadTTS)

    rows = _by_name(bs.audio_selfcheck())

    assert rows[bs.CHECK_SPEECH]["ok"] is False
    assert "інтернет" in rows[bs.CHECK_SPEECH]["detail"]
    # A dead synthesiser must not hide a working sound system.
    assert rows[bs.CHECK_SINK]["ok"] is True
