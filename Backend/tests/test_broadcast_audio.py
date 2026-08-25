"""
The announcement audio pipeline, with every subprocess faked.

The real path needs the host PulseAudio socket and the speaker in the
workshop; CI has neither, and gTTS must never reach translate.google.com from
a test (the same discipline as the Telegram stub, docs/testing.md). What IS
worth pinning is the orchestration: the pre-flight check, the duck/restore
bracket, and which failure produces which Ukrainian message — the toast is the
only diagnostic the director gets.
"""

from pathlib import Path

import pytest

import services.broadcast_service as bs

SOUNDS_DIR = Path(bs.__file__).resolve().parent.parent / "public" / "sounds"

# Any bytes will do: mpg123 is faked, and what is being tested is that the
# bytes reach a file that gets played and then removed.
SPEECH = b"not-really-mp3"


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
        Path(path).write_bytes(SPEECH)


class FakeSinks:
    """What was already playing, and how loud — the radio, by default.

    65536 is PulseAudio's PA_VOLUME_NORM. The restore has to write these exact
    numbers back, which is the reason the snapshot keeps them at all.
    """

    def __init__(self, volumes: dict[str, str] | None = None):
        self.volumes = {"7": "65536", "9": "40000"} if volumes is None else volumes

    def __call__(self) -> dict[str, str]:
        return dict(self.volumes)


@pytest.fixture
def sinks(monkeypatch):
    fake = FakeSinks()
    monkeypatch.setattr(bs, "_sink_input_volumes", fake)
    return fake


@pytest.fixture
def audio(monkeypatch, sinks):
    fake = FakeAudio()
    monkeypatch.setattr(bs, "_run_audio", fake)
    monkeypatch.setattr(bs, "gTTS", FakeTTS)
    return fake


def test_the_happy_path_brackets_playback_with_ducking_and_restore(audio):
    assert (SOUNDS_DIR / "ding_dong.mp3").exists(), "the chime ships with the repo"

    bs.play_announcement_audio(SPEECH, chime=True, duck_percent=10)

    names = [c[0] for c in audio.calls]
    assert names == [
        "pactl",  # info
        "pactl",  # duck 7
        "pactl",  # duck 9
        "mpg123",
        "paplay",  # the chime
        "mpg123",
        "paplay",  # the voice
        "pactl",  # restore 7
        "pactl",  # restore 9
    ]
    assert audio.calls[1][1:] == ("set-sink-input-volume", "7", "10%")
    assert audio.calls[2][1:] == ("set-sink-input-volume", "9", "10%")
    # Restored to what each stream was at, not to a flat 100%.
    assert audio.calls[-2][1:] == ("set-sink-input-volume", "7", "65536")
    assert audio.calls[-1][1:] == ("set-sink-input-volume", "9", "40000")
    # The temp files must not accumulate in the image between announcements.
    assert not (SOUNDS_DIR / "announcement.mp3").exists()
    assert not (SOUNDS_DIR / "announcement.wav").exists()
    assert not (SOUNDS_DIR / "ding_dong.wav").exists()


def test_the_output_volume_is_never_touched(audio):
    """The bug the whole change exists for.

    `set-sink-volume @DEFAULT_SINK@ 20%` turned down the sink the announcement
    itself plays to, so the announcement was ducked along with the radio; the
    restore then wrote a flat 100% over whatever the server had been set to.

    Per-stream ducking (`set-sink-input-volume`) is a different command and is
    what replaced it — this test stays because the sink's own volume must stay
    out of it whatever the ducking mechanism becomes.
    """
    bs.play_announcement_audio(SPEECH)

    assert all("set-sink-volume" not in " ".join(c) for c in audio.calls)


def test_the_announcement_goes_out_at_full_scale(audio):
    bs.play_announcement_audio(SPEECH)

    played = [c for c in audio.calls if c[0] == "paplay"]
    assert played, "nothing was played"
    assert all(c[1] == "--volume=65536" for c in played)


def test_a_duck_of_zero_is_a_mute(audio):
    """What the code did before this setting existed, still available as 0."""
    bs.play_announcement_audio(SPEECH, duck_percent=0)

    ducking = [c for c in audio.calls if "set-sink-input-volume" in c]
    assert ducking[0][1:] == ("set-sink-input-volume", "7", "0%")


def test_only_the_streams_that_were_already_playing_are_ducked(audio, sinks):
    # The announcement's own stream appears on the sink AFTER this snapshot,
    # which is the whole reason the snapshot is taken before playback.
    sinks.volumes = {"3": "65536"}

    bs.play_announcement_audio(SPEECH, duck_percent=10)

    ducking = [c for c in audio.calls if "set-sink-input-volume" in c]
    assert ducking == [
        ("pactl", "set-sink-input-volume", "3", "10%"),
        ("pactl", "set-sink-input-volume", "3", "65536"),
    ]


def test_the_chime_can_be_left_out(audio):
    """Seventeen ding-dongs a day is how people stop hearing a ding-dong."""
    bs.play_announcement_audio(SPEECH, chime=False)

    assert len([c for c in audio.calls if c[0] == "paplay"]) == 1


def test_a_silent_host_needs_nothing_ducked(audio, sinks):
    sinks.volumes = {}

    bs.play_announcement_audio(SPEECH)

    assert all("set-sink-input-volume" not in c for c in audio.calls)
    assert any(c[0] == "paplay" for c in audio.calls)


def test_an_empty_recording_is_an_error_not_a_silent_success(audio):
    # A truncated answer used to «play» in zero seconds and report success:
    # the radio went quiet, nothing was said, the panel went green.
    with pytest.raises(Exception, match="Порожній аудіофайл"):
        bs.play_announcement_audio(b"", chime=False)

    assert audio.calls[-1][1:] == ("set-sink-input-volume", "9", "40000")


def test_an_empty_file_from_gtts_is_an_error(monkeypatch):
    class MuteTTS(FakeTTS):
        def save(self, path: str) -> None:
            Path(path).write_bytes(b"")

    monkeypatch.setattr(bs, "gTTS", MuteTTS)

    with pytest.raises(Exception, match="порожній файл"):
        bs.gtts_mp3("Перерва")


def test_gtts_hands_back_the_bytes_and_leaves_no_file(monkeypatch):
    monkeypatch.setattr(bs, "gTTS", FakeTTS)

    assert bs.gtts_mp3("Перерва") == SPEECH


def test_the_volumes_are_read_out_of_pactls_listing(monkeypatch):
    class Res:
        returncode = 0
        stdout = (
            "Sink Input #7\n"
            "\tDriver: protocol-native.c\n"
            "\tMute: no\n"
            "\tVolume: front-left: 65536 /  100% / 0.00 dB,   "
            "front-right: 65536 /  100% / 0.00 dB\n"
            "\t        balance 0.00\n"
            "\tproperties:\n"
            '\t\tapplication.name = "Music Player Daemon"\n'
            "Sink Input #9\n"
            "\tMute: no\n"
            "\tVolume: front-left: 40000 /   61% / -12.75 dB,   "
            "front-right: 40000 /   61% / -12.75 dB\n"
        )

    monkeypatch.setattr(bs.subprocess, "run", lambda *a, **k: Res())

    assert bs._sink_input_volumes() == {"7": "65536", "9": "40000"}


def test_a_server_that_answers_nothing_reports_nothing_playing(monkeypatch):
    def missing(*a, **k):
        raise FileNotFoundError("pactl")

    monkeypatch.setattr(bs.subprocess, "run", missing)

    assert bs._sink_input_volumes() == {}


def test_a_missing_pulse_socket_names_the_real_problem(audio):
    audio.rules = {"pactl info": 1}

    with pytest.raises(Exception, match="PulseAudio-сокет"):
        bs.play_announcement_audio(SPEECH)

    # Nothing was played, and no generic playback error masked the cause.
    assert all(c[0] != "paplay" for c in audio.calls)


def test_missing_mpg123_is_reported_as_a_deploy_problem(audio):
    audio.rules = {"mpg123": 127}

    with pytest.raises(Exception, match="mpg123 не встановлено"):
        bs.play_announcement_audio(SPEECH)


def test_a_playback_refusal_points_at_the_speakers(audio):
    audio.rules = {"paplay": 1}

    with pytest.raises(Exception, match="Аудіосистема сервера відхилила"):
        bs.play_announcement_audio(SPEECH)


def test_the_radio_comes_back_even_when_playback_fails(audio):
    # A radio left turned down is a silent shop floor until somebody notices.
    audio.rules = {"paplay": 1}

    with pytest.raises(Exception, match="відхилила відтворення"):
        bs.play_announcement_audio(SPEECH)

    assert audio.calls[-2] == ("pactl", "set-sink-input-volume", "7", "65536")
    assert audio.calls[-1] == ("pactl", "set-sink-input-volume", "9", "40000")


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
