"""Synthesis and loudness, with the network and ffmpeg both faked.

CI never reaches api.elevenlabs.io — the same rule as the Telegram stub
(docs/testing.md), and here it also protects a billable account. The ffmpeg
runs are faked for speed and because a CI image is not guaranteed to carry it;
what is pinned instead is the shape of the filter that gets built, which is
where the two defects found on 25.08.2026 both were.
"""

import subprocess

import pytest

import services.audio_pipeline as ap

# What ffmpeg prints for a normal announcement: quiet, no clipping.
NORMAL = {
    "input_i": "-13.40",
    "input_tp": "-1.20",
    "input_lra": "5.10",
    "input_thresh": "-24.10",
    "target_offset": "-0.10",
}

# What it prints for the owner's «×10» files: past full scale in both senses.
CLIPPED = {
    "input_i": "4.91",
    "input_tp": "14.51",
    "input_lra": "0.00",
    "input_thresh": "-5.20",
    "target_offset": "0.00",
}


def _stderr_around(measurement: dict[str, str]) -> str:
    """ffmpeg's stderr: the JSON, and then more output after it.

    The trailing lines are the point. Parsing from the last `{` to the end of
    the stream raises on them, `_measure` answered None, and every announcement
    silently shipped at its original loudness.
    """
    body = ",\n".join(f'\t"{k}" : "{v}"' for k, v in measurement.items())
    return (
        "Input #0, mp3, from 'in.mp3':\n"
        "[Parsed_loudnorm_0 @ 0x7f] \n"
        "{\n" + body + "\n}\n"
        "[out#0/null @ 0x65] video:0KiB audio:1368KiB muxing overhead: unknown\n"
        "size=N/A time=00:00:01.82 bitrate=N/A speed=45.6x\n"
    )


class FakeFfmpeg:
    """Stands in for both passes; records the argv of each."""

    def __init__(self, measurement: dict[str, str] | None, out: bytes = b"normalised"):
        self.measurement = measurement
        self.out = out
        self.calls: list[tuple[str, ...]] = []

    def __call__(self, argv, **kwargs):
        self.calls.append(tuple(argv))
        measuring = "-f" in argv and "null" in argv
        if measuring:
            stderr = _stderr_around(self.measurement) if self.measurement else "no filter\n"
            return subprocess.CompletedProcess(argv, 0, "", stderr)
        # Pass two writes the file the caller then reads back.
        from pathlib import Path

        Path(argv[-1]).write_bytes(self.out)
        return subprocess.CompletedProcess(argv, 0, b"", b"")

    @property
    def applied_filter(self) -> str:
        argv = self.calls[-1]
        return argv[argv.index("-af") + 1]


def test_the_measurement_survives_the_output_that_follows_it(monkeypatch, tmp_path):
    """The defect: ffmpeg keeps talking after printing its JSON."""
    fake = FakeFfmpeg(NORMAL)
    monkeypatch.setattr(ap.subprocess, "run", fake)

    probe = tmp_path / "in.mp3"
    probe.write_bytes(b"x")

    assert ap._measure(probe) == NORMAL


def test_a_normal_file_is_normalised_in_two_passes(monkeypatch):
    fake = FakeFfmpeg(NORMAL)
    monkeypatch.setattr(ap.subprocess, "run", fake)

    assert ap.normalize_loudness(b"original") == b"normalised"

    assert len(fake.calls) == 2, "measure, then apply"
    assert "measured_I=-13.4" in fake.applied_filter
    # `linear=true` is one constant gain and a limiter. Without it loudnorm is
    # a compressor riding the level, which on speech pumps audibly.
    assert "linear=true" in fake.applied_filter


def test_a_clipped_file_is_still_brought_down(monkeypatch):
    """ffmpeg refuses `measured_I` above 0, and +4.9 LUFS is the real case.

    The owner's own workaround produced exactly this file. Passing the
    measurement through would make ffmpeg fail and the audio come back
    untouched — the one input that most needs fixing, left alone.
    """
    fake = FakeFfmpeg(CLIPPED)
    monkeypatch.setattr(ap.subprocess, "run", fake)

    assert ap.normalize_loudness(b"original") == b"normalised"

    assert "measured_I" not in fake.applied_filter, "single pass, which accepts any input"
    assert f"I={ap.TARGET_LUFS}" in fake.applied_filter


def test_an_unreadable_measurement_still_normalises(monkeypatch):
    fake = FakeFfmpeg(None)
    monkeypatch.setattr(ap.subprocess, "run", fake)

    assert ap.normalize_loudness(b"original") == b"normalised"
    assert "measured_I" not in fake.applied_filter


def test_the_target_is_the_r128_one():
    """-14 LUFS is about where broadcast radio sits; -1.5 dBTP never clips."""
    assert ap.TARGET_LUFS == -14.0
    assert ap.TARGET_TRUE_PEAK == -1.5


def test_an_image_without_ffmpeg_keeps_the_audio(monkeypatch):
    """A quiet announcement is a complaint; no announcement is a missed break."""

    def missing(*a, **k):
        raise FileNotFoundError("ffmpeg")

    monkeypatch.setattr(ap.subprocess, "run", missing)

    assert ap.normalize_loudness(b"original") == b"original"


def test_a_failing_second_pass_keeps_the_audio(monkeypatch):
    def refuse(argv, **kwargs):
        if "null" in argv:
            return subprocess.CompletedProcess(argv, 0, "", _stderr_around(NORMAL))
        return subprocess.CompletedProcess(argv, 1, b"", b"boom")

    monkeypatch.setattr(ap.subprocess, "run", refuse)

    assert ap.normalize_loudness(b"original") == b"original"


# --- synthesis --------------------------------------------------------------


class FakeResponse:
    def __init__(
        self, status_code: int = 200, content: bytes = b"mp3", payload: dict | None = None
    ):
        self.status_code = status_code
        self.content = content
        self.text = ""
        self._payload = payload or {}

    def json(self) -> dict:
        return self._payload

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise RuntimeError(str(self.status_code))


class FakeClient:
    def __init__(self, response: FakeResponse):
        self.response = response
        self.posted: dict = {}

    async def post(self, url, **kwargs):
        self.posted = {"url": url, **kwargs}
        return self.response

    async def get(self, url, **kwargs):
        self.posted = {"url": url, **kwargs}
        return self.response


@pytest.fixture
def no_normalisation(monkeypatch):
    """The loudness stage is tested above; here it would only be noise."""
    monkeypatch.setattr(ap, "normalize_loudness", lambda raw: raw)


@pytest.mark.asyncio
async def test_without_a_key_nothing_is_attempted(monkeypatch):
    monkeypatch.delenv("ELEVENLABS_API_KEY", raising=False)

    assert ap.is_configured() is False
    with pytest.raises(ap.SynthesisError, match="ключ ElevenLabs"):
        await ap.synthesize("Перерва", "voice")


@pytest.mark.asyncio
async def test_the_ukrainian_model_is_the_one_asked_for(monkeypatch, no_normalisation):
    monkeypatch.setenv("ELEVENLABS_API_KEY", "test-key")
    client = FakeClient(FakeResponse(content=b"speech"))
    monkeypatch.setattr(ap.http, "get_client", lambda: client)

    assert await ap.synthesize("Перерва п'ять хвилин", "voice-7") == b"speech"

    assert client.posted["url"].endswith("/text-to-speech/voice-7")
    assert client.posted["headers"]["xi-api-key"] == "test-key"
    # The English-only models read «перекур» with English phonetics.
    assert client.posted["json"]["model_id"] == "eleven_multilingual_v2"


@pytest.mark.asyncio
async def test_an_empty_answer_is_a_failure_not_a_silent_success(monkeypatch, no_normalisation):
    monkeypatch.setenv("ELEVENLABS_API_KEY", "test-key")
    monkeypatch.setattr(ap.http, "get_client", lambda: FakeClient(FakeResponse(content=b"")))

    with pytest.raises(ap.SynthesisError, match="порожній файл"):
        await ap.synthesize("Перерва", "voice")


@pytest.mark.asyncio
async def test_a_rejected_key_says_so_in_ukrainian(monkeypatch, no_normalisation):
    monkeypatch.setenv("ELEVENLABS_API_KEY", "wrong")
    monkeypatch.setattr(ap.http, "get_client", lambda: FakeClient(FakeResponse(status_code=401)))

    with pytest.raises(ap.SynthesisError, match="відхилив ключ"):
        await ap.synthesize("Перерва", "voice")


@pytest.mark.asyncio
async def test_a_dead_service_is_reported_as_unavailable(monkeypatch, no_normalisation):
    monkeypatch.setenv("ELEVENLABS_API_KEY", "test-key")

    class Dead:
        async def post(self, *a, **k):
            raise OSError("no route to host")

    monkeypatch.setattr(ap.http, "get_client", lambda: Dead())

    with pytest.raises(ap.SynthesisError, match="недоступний"):
        await ap.synthesize("Перерва", "voice")


@pytest.mark.asyncio
async def test_the_voice_list_comes_back_as_id_and_name(monkeypatch):
    monkeypatch.setenv("ELEVENLABS_API_KEY", "test-key")
    payload = {"voices": [{"voice_id": "abc", "name": "Оксана"}, {"name": "no id"}]}
    monkeypatch.setattr(ap.http, "get_client", lambda: FakeClient(FakeResponse(payload=payload)))

    assert await ap.list_voices() == [{"voice_id": "abc", "name": "Оксана"}]


@pytest.mark.asyncio
async def test_the_gender_label_is_translated(monkeypatch):
    monkeypatch.setenv("ELEVENLABS_API_KEY", "test-key")
    payload = {
        "voices": [
            {"voice_id": "a", "name": "Оксана", "labels": {"gender": "female"}},
            {"voice_id": "b", "name": "Тарас", "labels": {"gender": "MALE"}},
        ]
    }
    monkeypatch.setattr(ap.http, "get_client", lambda: FakeClient(FakeResponse(payload=payload)))

    assert await ap.list_voices() == [
        {"voice_id": "a", "name": "Оксана", "gender": "жіночий"},
        {"voice_id": "b", "name": "Тарас", "gender": "чоловічий"},
    ]


@pytest.mark.asyncio
async def test_a_voice_without_a_stated_gender_carries_none(monkeypatch):
    # Absent, not empty: the panel draws the badge only when it has something
    # to put in it, and «unknown» in a column is worse than no column.
    monkeypatch.setenv("ELEVENLABS_API_KEY", "test-key")
    payload = {
        "voices": [
            {"voice_id": "a", "name": "Голос", "labels": {"accent": "ukrainian"}},
            {"voice_id": "b", "name": "Інший", "labels": {"gender": "neutral"}},
            {"voice_id": "c", "name": "Третій"},
        ]
    }
    monkeypatch.setattr(ap.http, "get_client", lambda: FakeClient(FakeResponse(payload=payload)))

    assert [v.get("gender") for v in await ap.list_voices()] == [None, None, None]
