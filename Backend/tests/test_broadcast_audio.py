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

# Any bytes will do: ffmpeg is faked, and what is being tested is that the
# bytes reach a file that gets played and then removed.
SPEECH = b"not-really-mp3"


class FakeAudio:
    """Records every _run_audio call; returns rc by first matching rule."""

    def __init__(self, rules: dict[str, int] | None = None):
        self.calls: list[tuple[str, ...]] = []
        self.limits: list[float] = []
        self.rules = rules or {}

    def __call__(self, *cmd: str, limit: float = bs.COMMAND_LIMIT_S) -> int:
        self.calls.append(cmd)
        self.limits.append(limit)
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
    monkeypatch.setattr(bs, "default_sink", lambda: "Sync Speaker")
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
        "ffmpeg",
        "paplay",  # the chime
        "ffmpeg",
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


def test_the_decoded_wav_is_never_written_beside_its_mp3(audio):
    """The chime's directory belongs to root, and the backend does not (06.10.2026).

    ffmpeg wrote ding_dong.wav next to ding_dong.mp3 in /app/public/sounds;
    after M2-20i the process could not, and every chimed announcement on the
    plant failed with «Не вдалося декодувати звуковий файл для відтворення.»
    """
    bs.play_announcement_audio(SPEECH, chime=True, duck_percent=10)

    decodes = [c for c in audio.calls if c[0] == "ffmpeg"]
    assert len(decodes) == 2, "the chime and the voice"
    for call in decodes:
        source = Path(call[call.index("-i") + 1])
        output = Path(call[-1])
        assert output.parent != source.parent
        assert output.parent.name.startswith("announce-")
        assert not output.parent.exists(), "the directory goes with the playback"
    chime = Path(decodes[0][decodes[0].index("-i") + 1])
    assert chime == bs.default_gong_path()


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


def _filters(calls: list[tuple[str, ...]]) -> list[str]:
    """The `-af` value of every ffmpeg call, which is where the gain lives."""
    return [c[c.index("-af") + 1] for c in calls if c[0] == "ffmpeg" and "-af" in c]


def test_the_configured_loudness_becomes_decibels_on_the_filter(audio):
    """Percent is what the panel shows; dB is what the filter takes.

    The two are not the same scale, and getting the conversion wrong is not a
    crash — it is a shop floor that is quietly the wrong loudness, which is
    exactly the class of defect this setting exists to end. 250 % is +8 dB.
    """
    bs.play_announcement_audio(SPEECH, chime=False, announce_gain=250)

    assert _filters(audio.calls) == ["volume=+8.0dB,alimiter=limit=0.97"]


def test_a_hundred_percent_is_the_recording_as_it_was_made(audio):
    bs.play_announcement_audio(SPEECH, chime=False, announce_gain=100)

    assert _filters(audio.calls) == ["volume=+0.0dB,alimiter=limit=0.97"]


def test_the_chime_is_raised_with_the_words_it_introduces(audio):
    """A ding-dong quieter than the announcement is one nobody looks up at."""
    bs.play_announcement_audio(SPEECH, chime=True, announce_gain=200)

    applied = _filters(audio.calls)
    assert len(applied) == 2, "the chime and the voice"
    assert applied == ["volume=+6.0dB,alimiter=limit=0.97"] * 2


def test_the_limiter_is_what_makes_the_boost_safe(audio):
    """+8 dB on a file mastered to -1.5 dBTP is a square wave without it.

    That square wave has a name in this project: «звук как из бочки», reported
    by the owner on 25.08.2026 about the ×10 workaround. The gain arrived four
    days later and must not bring it back.
    """
    bs.play_announcement_audio(SPEECH, chime=False, announce_gain=300)

    assert all("alimiter=limit=0.97" in f for f in _filters(audio.calls))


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


@pytest.fixture
def played(monkeypatch, audio):
    """Every `_play_mp3`, as (path, bytes) read before the file can be removed."""
    seen: list[tuple[Path, bytes]] = []

    def capture(mp3_path: Path, gain_percent: int = 100) -> None:
        seen.append((mp3_path, mp3_path.read_bytes()))

    monkeypatch.setattr(bs, "_play_mp3", capture)
    return seen


def test_an_uploaded_gong_is_played_instead_of_the_one_in_the_image(played):
    """The owner's own chime, passed in as bytes rather than looked up here.

    This module plays sound and knows nothing about the database, so the gong
    arrives the same way the words do: as bytes, written to a temporary file
    that is removed whatever happens.
    """
    bs.play_announcement_audio(SPEECH, chime=True, gong=b"my-own-bell")

    assert [data for _path, data in played] == [b"my-own-bell", SPEECH]
    # Both were temporary. An announcement a minute, all day, must not leave a
    # file behind each time.
    assert not any(path.exists() for path, _data in played)


def test_without_an_uploaded_gong_the_one_in_the_image_still_plays(played):
    bs.play_announcement_audio(SPEECH, chime=True)

    gong_path, gong_bytes = played[0]
    assert gong_path == bs.default_gong_path(), "the file in the image, not a copy of it"
    assert gong_bytes == bs.default_gong_path().read_bytes()


def test_the_gong_file_in_the_image_is_where_the_service_says_it_is():
    """One path, exported, because the route that auditions it reads it too."""
    assert bs.default_gong_path() == SOUNDS_DIR / "ding_dong.mp3"
    assert bs.default_gong_path().exists(), "the chime ships with the repo"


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


def test_missing_ffmpeg_is_reported_as_a_deploy_problem(audio):
    audio.rules = {"ffmpeg": 127}

    with pytest.raises(Exception, match="ffmpeg не встановлено"):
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


# --- «ОГ-1»: a play that hangs, and a play sent to nowhere -------------------


def test_a_play_answers_the_device_it_was_sent_to(audio):
    assert bs.play_announcement_audio(SPEECH) == "Sync Speaker"


def test_no_device_fails_the_play_before_anything_is_sent_out(audio, monkeypatch):
    """`paplay` into PipeWire's stand-in exits 0: the shop hears nothing, the log says fine."""
    monkeypatch.setattr(bs, "default_sink", lambda: None)

    with pytest.raises(bs.PlaybackError, match="Немає пристрою звуку - колонка не підключена"):
        bs.play_announcement_audio(SPEECH)

    assert all(c[0] not in ("paplay", "ffmpeg") for c in audio.calls)
    assert all("set-sink-input-volume" not in c for c in audio.calls), "the radio was not ducked"


def test_a_failed_play_still_names_its_device(audio):
    audio.rules = {"paplay": 1}

    with pytest.raises(bs.PlaybackError) as refusal:
        bs.play_announcement_audio(SPEECH)

    assert refusal.value.sink == "Sync Speaker"


def _pactl(monkeypatch, answers: dict[str, str | None]) -> None:
    monkeypatch.setattr(bs, "_ask_pactl", lambda *args: answers.get(" ".join(args)))


TWO_SINKS = (
    "Sink #48\n"
    "\tState: SUSPENDED\n"
    "\tName: alsa_output.pci-0000_00_1f.3.analog-stereo\n"
    "\tDescription: Built-in Audio Analog Stereo\n"
    "Sink #8974\n"
    "\tState: RUNNING\n"
    "\tName: bluez_output.F4_4E.1\n"
    "\tDescription: Sync Speaker\n"
)


def test_the_device_is_called_what_it_calls_itself(monkeypatch):
    _pactl(monkeypatch, {"get-default-sink": "bluez_output.F4_4E.1\n", "list sinks": TWO_SINKS})

    assert bs.default_sink() == "Sync Speaker"


@pytest.mark.parametrize("name", [None, "", "\n", "auto_null\n", "@DEFAULT_SINK@\n"])
def test_a_stand_in_sink_is_no_device(monkeypatch, name):
    _pactl(monkeypatch, {"get-default-sink": name, "list sinks": TWO_SINKS})

    assert bs.default_sink() is None


def test_a_device_without_a_description_goes_by_its_name(monkeypatch):
    _pactl(monkeypatch, {"get-default-sink": "usb_box\n", "list sinks": None})

    assert bs.default_sink() == "usb_box"


def test_a_hung_command_is_killed_and_says_after_how_long(monkeypatch):
    def hang(cmd, **kwargs):
        raise bs.subprocess.TimeoutExpired(cmd, kwargs["timeout"])

    monkeypatch.setattr(bs.subprocess, "run", hang)

    with pytest.raises(
        bs.PlaybackHungError, match="Відтворення зависло - програвач зупинено через 60 с"
    ):
        bs._run_audio("paplay", "x.wav", limit=60)


def test_the_player_gets_the_length_of_the_recording_and_twenty_seconds(
    audio, monkeypatch, tmp_path
):
    monkeypatch.setattr(bs, "_wav_seconds", lambda path: 40.0)

    bs.play_announcement_audio(SPEECH, chime=False)

    limits = {c[0]: limit for c, limit in zip(audio.calls, audio.limits, strict=True)}
    assert limits["paplay"] == 60
    assert limits["ffmpeg"] == bs.COMMAND_LIMIT_S == 30


def test_the_length_is_read_out_of_the_decoded_file(tmp_path):
    path = tmp_path / "two.wav"
    with bs.wave.open(str(path), "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(8000)
        out.writeframes(b"\0\0" * 16000)

    assert bs._wav_seconds(path) == 2.0
    assert bs._wav_seconds(tmp_path / "none.wav") == bs.UNKNOWN_LENGTH_S


def test_a_hung_player_fails_the_play_and_the_radio_comes_back(audio, monkeypatch):
    plain = audio.__call__

    def hang(*cmd, limit=bs.COMMAND_LIMIT_S):
        plain(*cmd, limit=limit)
        if cmd[0] == "paplay":
            raise bs.PlaybackHungError(limit)
        return 0

    monkeypatch.setattr(bs, "_run_audio", hang)

    with pytest.raises(bs.PlaybackError, match="Відтворення зависло"):
        bs.play_announcement_audio(SPEECH)

    assert audio.calls[-2] == ("pactl", "set-sink-input-volume", "7", "65536")
    assert audio.calls[-1] == ("pactl", "set-sink-input-volume", "9", "40000")


def test_a_hang_while_the_radio_is_restored_costs_neither_the_play_nor_the_next_stream(
    audio, monkeypatch
):
    plain = audio.__call__

    def hang(*cmd, limit=bs.COMMAND_LIMIT_S):
        plain(*cmd, limit=limit)
        if cmd[1:] == ("set-sink-input-volume", "7", "65536"):
            raise bs.PlaybackHungError(limit)
        return 0

    monkeypatch.setattr(bs, "_run_audio", hang)

    assert bs.play_announcement_audio(SPEECH) == "Sync Speaker"
    assert audio.calls[-1] == ("pactl", "set-sink-input-volume", "9", "40000")


def test_a_hang_while_the_radio_is_turned_down_does_not_cancel_the_announcement(audio, monkeypatch):
    plain = audio.__call__

    def hang(*cmd, limit=bs.COMMAND_LIMIT_S):
        plain(*cmd, limit=limit)
        if cmd[1:] == ("set-sink-input-volume", "7", "10%"):
            raise bs.PlaybackHungError(limit)
        return 0

    monkeypatch.setattr(bs, "_run_audio", hang)

    assert bs.play_announcement_audio(SPEECH, duck_percent=10) == "Sync Speaker"
    assert ("pactl", "set-sink-input-volume", "9", "10%") in audio.calls
    assert any(c[0] == "paplay" for c in audio.calls)


def test_a_list_that_hangs_costs_its_answer_and_nothing_else(monkeypatch):
    def ask(*args):
        if args[0] == "list":
            raise bs.PlaybackHungError(bs.COMMAND_LIMIT_S)
        return "bluez_output.F4_4E.1\n"

    monkeypatch.setattr(bs, "_ask_pactl", ask)

    assert bs.default_sink() == "bluez_output.F4_4E.1"
    assert bs._sink_input_volumes() == {}


def test_a_hung_sound_server_is_a_red_row_and_not_a_crash(audio, monkeypatch):
    def hang(*cmd, limit=bs.COMMAND_LIMIT_S):
        raise bs.PlaybackHungError(limit)

    monkeypatch.setattr(bs, "_run_audio", hang)

    rows = _by_name(bs.audio_selfcheck())

    assert rows[bs.CHECK_SINK]["ok"] is False


# --- the self-check, which is the panel's only diagnosis --------------------


def _by_name(rows: list[dict]) -> dict[str, dict]:
    return {row["name"]: row for row in rows}


def test_a_healthy_server_reports_all_four_green(audio):
    rows = _by_name(bs.audio_selfcheck())

    assert len(rows) == 4
    assert all(row["ok"] for row in rows.values())
    assert rows[bs.CHECK_SPEECH]["detail"]


def test_the_decoder_row_asks_the_binary_that_actually_decodes(audio):
    """The self-check has to follow `_play_mp3`, not the binary it used to use.

    A row that probes mpg123 while playback runs ffmpeg is worse than no row:
    it goes green on an image where announcements cannot play, and — the way
    round this actually landed — it would go red for good on an image where
    they play fine, once mpg123 is eventually dropped.
    """
    rows = _by_name(bs.audio_selfcheck())

    assert rows[bs.CHECK_DECODER]["ok"] is True
    assert "ffmpeg" in rows[bs.CHECK_DECODER]["detail"]
    # `--version` is an unknown option to ffmpeg; one dash is the right ask.
    assert ("ffmpeg", "-version") in audio.calls


def test_a_missing_decoder_is_the_row_that_says_deploy(audio):
    audio.rules = {"ffmpeg": 127}

    rows = _by_name(bs.audio_selfcheck())

    assert rows[bs.CHECK_DECODER]["ok"] is False
    assert "образі бекенда" in rows[bs.CHECK_DECODER]["detail"]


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


def test_no_speaker_is_a_red_row_even_when_the_sound_system_answers(audio, monkeypatch):
    """Every announcement fails without a device, so a green row here was a lie."""
    assert "Sync Speaker" in _by_name(bs.audio_selfcheck())[bs.CHECK_SINK]["detail"]

    monkeypatch.setattr(bs, "default_sink", lambda: None)
    row = _by_name(bs.audio_selfcheck())[bs.CHECK_SINK]
    assert row["ok"] is False
    assert "увімкніть колонку" in row["detail"]

    def hang():
        raise bs.PlaybackHungError(bs.COMMAND_LIMIT_S)

    monkeypatch.setattr(bs, "default_sink", hang)
    assert _by_name(bs.audio_selfcheck())[bs.CHECK_SINK]["ok"] is False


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
