"""Making an announcement that can be heard over a radio and a workshop.

The problem this exists to solve, measured rather than guessed. The mp3s the
owner had been generating sat at -13.4 LUFS; the radio stream they play over is
commercial broadcast audio, compressed to within a decibel of the ceiling and
loud all the way through. Ducking the radio to 35 % was not enough of a gap, so
the words were lost — and the workaround, raising the file's volume by a factor
of ten, took it to +29 LUFS with a true peak of +51 dBTP. That is not loud, it
is clipped: every sample past full scale is a flat line, and a flat line is the
«звук как из бочки» the owner described on 25.08.2026.

The fix is loudness normalisation, not an equaliser. ffmpeg's `loudnorm`
implements EBU R128: measure the whole file, then apply the one gain that puts
its integrated loudness on target while a limiter guarantees the true peak
never crosses -1.5 dBTP. The result is as loud as anything on the radio with no
clipped samples in it at all.

Two passes, because the single-pass form is a live compressor and pumps audibly
on speech: pass one measures and prints JSON, pass two applies exact numbers.
It costs about a second on a ten-second announcement.

Everything here is either an HTTP call or a subprocess. `synthesize` is async;
`normalize_loudness` is synchronous and callers hand it to `asyncio.to_thread`
(invariant 21).
"""

import json
import os
import subprocess
import tempfile
from pathlib import Path
from typing import Literal, TypedDict

from core import http
from core.logger import logger
from core.redis_client import redis_client, redis_get_str

ELEVENLABS_BASE = "https://api.elevenlabs.io/v1"

# The multilingual model is the one that speaks Ukrainian; the English-only
# models read «перекур» with English phonetics.
ELEVENLABS_MODEL = "eleven_multilingual_v2"

# 128 kbit/s at 44.1 kHz. What follows is mp3 -> WAV -> PulseAudio -> a speaker
# bolted to a workshop wall; nothing finer than this survives the trip.
ELEVENLABS_FORMAT = "mp3_44100_128"

# Synthesis is slower than an ordinary API call and worth waiting for: it
# happens while an administrator watches a spinner, never while a shift waits.
SYNTHESIS_TIMEOUT_S = 60.0

# EBU R128 targets. -14 LUFS is the streaming convention and sits about where
# broadcast radio does; -1.5 dBTP leaves the mp3 encoder headroom, its output
# being able to peak a little above what the samples say.
TARGET_LUFS = -14.0
TARGET_TRUE_PEAK = -1.5
TARGET_LRA = 11.0

FFMPEG_TIMEOUT_S = 120

# How fast the voice reads, in percent of the synthesiser's natural pace.
# ElevenLabs has no tempo control at all — the only knobs on the API call are
# stability and similarity — so the owner's «очень бистро читает»
# (29.08.2026) is answered here, with ffmpeg's `atempo`. Doing it in the
# pipeline rather than at the synthesiser is what makes it apply to the gTTS
# fallback too, and it costs nothing extra: pass two is already running.
#
# The bounds are ck_audio_settings_speech_tempo's. They also keep the filter
# to a single `atempo` stage — ffmpeg accepts 0.5..2.0 in one, and chaining
# two of them to reach further would be a slower voice nobody asked for.
DEFAULT_TEMPO = 100
MIN_TEMPO = 60
MAX_TEMPO = 110

# What every voice says when auditioned. Fixed, and short on purpose: it is
# read to decide «is this voice understandable over the machines», and a
# paragraph would only make the list slower to work through. Changing it
# invalidates every cached preview without saying so — see the VoicePreview
# docstring.
PREVIEW_TEXT = "Увага. Це перевірка голосу оголошень."

# ElevenLabs labels its voices in English; the panel is Ukrainian. Anything
# outside these two is dropped rather than guessed at — «no answer» is a
# better column than a wrong one.
GENDER_LABELS = {"male": "чоловічий", "female": "жіночий"}


class SynthesisError(Exception):
    """Nothing was produced. The text survives; the caller offers a retry."""


def api_key() -> str:
    """Read at call time, not at import.

    The key arrives in `Backend/.env` written by the deploy workflow, and tests
    set and clear it around themselves — a module-level constant would freeze
    whatever was true when the first test imported this file.
    """
    return os.getenv("ELEVENLABS_API_KEY", "")


def is_configured() -> bool:
    """Whether there is a key at all — the panel asks before offering to synthesise."""
    return bool(api_key())


async def list_voices() -> list[dict[str, str]]:
    """The voices on the plant's ElevenLabs account: id, name, and gender if stated.

    The gender comes out of ElevenLabs' own `labels` and is not always there.
    It earns its place because the list runs to dozens of names that say
    nothing about how they sound, and «жіночий» narrows it before a single
    audition is paid for.
    """
    key = api_key()
    if not key:
        raise SynthesisError(
            "Не налаштовано ключ ElevenLabs - зверніться до адміністратора системи."
        )
    try:
        response = await http.get_client().get(
            f"{ELEVENLABS_BASE}/voices",
            headers={"xi-api-key": key},
            timeout=SYNTHESIS_TIMEOUT_S,
        )
        response.raise_for_status()
    except Exception as exc:
        logger.error(f"[ЗВУК] Не вдалося отримати список голосів: {exc}")
        raise SynthesisError("Сервіс синтезу мовлення недоступний.") from exc

    voices = response.json().get("voices", [])
    listed: list[dict[str, str]] = []
    for voice in voices:
        if not voice.get("voice_id"):
            continue
        labels = voice.get("labels") or {}
        entry = {
            "voice_id": voice["voice_id"],
            "name": voice.get("name", voice["voice_id"]),
        }
        # Absent rather than empty: the panel draws the badge only when there
        # is something to put in it.
        gender = GENDER_LABELS.get(str(labels.get("gender", "")).lower())
        if gender:
            entry["gender"] = gender
        listed.append(entry)
    return listed


# --- The character quota («К-N14», 11.09.2026) ---------------------------------
#
# ElevenLabs bills by characters synthesised against a monthly allowance, and
# when the allowance runs out every «Озвучити» fails until the reset. The owner
# wants to see that coming. Characters, not money: nothing in this repository
# knows the price per character, so nothing here converts one into the other.

QUOTA_CACHE_KEY = "elevenlabs:quota"
# Five minutes: the panel asks on every visit to «Звук», and a figure that
# moves only when somebody presses «Озвучити» does not need a call each time.
QUOTA_CACHE_TTL_S = 300
QUOTA_TIMEOUT_S = 10.0

# The owner's thresholds (question 17): amber at 80 % of the allowance used,
# red at 95 %.
QUOTA_WARNING_PERCENT = 80.0
QUOTA_CRITICAL_PERCENT = 95.0

QuotaLevel = Literal["ok", "warning", "critical"]


class Quota(TypedDict):
    """The three fields of `GET /v1/user/subscription` the panel draws from."""

    character_count: int
    character_limit: int
    next_character_count_reset_unix: int | None


def _whole(value: object) -> int | None:
    """An int that is really an int — JSON's `true` is one to Python."""
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value


def _parse_quota(body: object) -> Quota | None:
    """The answer's figures, or None when any of them is not a figure at all.

    A limit of zero is refused rather than drawn as «100 % used»: it is an
    account that cannot synthesise anything, or a field that changed meaning,
    and either way the honest answer is «unknown», not an invented percent.
    """
    if not isinstance(body, dict):
        return None
    count = _whole(body.get("character_count"))
    limit = _whole(body.get("character_limit"))
    reset = body.get("next_character_count_reset_unix")
    if count is None or limit is None or count < 0 or limit <= 0:
        return None
    return {
        "character_count": count,
        "character_limit": limit,
        # The reset date is decoration; a missing one does not make the
        # figures above it any less true.
        "next_character_count_reset_unix": _whole(reset),
    }


def quota_used_percent(quota: Quota) -> float:
    return round(quota["character_count"] / quota["character_limit"] * 100, 1)


def quota_level(used_percent: float) -> QuotaLevel:
    if used_percent >= QUOTA_CRITICAL_PERCENT:
        return "critical"
    if used_percent >= QUOTA_WARNING_PERCENT:
        return "warning"
    return "ok"


async def subscription() -> Quota | None:
    """How many characters are used of the account's allowance, or None for unknown.

    Fail-open to UNKNOWN, never to a figure: no key, ElevenLabs down, a
    restricted key that may synthesise but not read the account, an answer
    missing a field — every one of those is None, and the panel says
    «Немає зв'язку з ElevenLabs — залишок невідомий». A failure is not cached,
    so the next visit asks again; a
    success is cached for `QUOTA_CACHE_TTL_S` and never served past it, so the
    oldest figure this function returns is five minutes old — never «the last
    one we happened to get», which after an outage could be a month stale. The
    panel holds its own copy for a minute only (`QuotaMeter.tsx`): the two
    windows add up rather than overlap, and a longer one there would put a
    figure approaching ten minutes old under a five-minute promise.

    Redis is a convenience here, not a dependency: unreachable on read means
    ask ElevenLabs, unreachable on write means answer without caching.
    """
    key = api_key()
    if not key:
        return None

    try:
        cached = await redis_get_str(QUOTA_CACHE_KEY)
    except Exception as exc:
        logger.warning(f"[ЗВУК] Кеш залишку символів недоступний: {exc}")
        cached = None
    if cached:
        try:
            from_cache = _parse_quota(json.loads(cached))
        except ValueError:
            from_cache = None
        if from_cache is not None:
            return from_cache

    try:
        response = await http.get_client().get(
            f"{ELEVENLABS_BASE}/user/subscription",
            headers={"xi-api-key": key},
            timeout=QUOTA_TIMEOUT_S,
        )
        response.raise_for_status()
        body = response.json()
    except Exception as exc:
        logger.warning(f"[ЗВУК] Не вдалося дізнатися залишок символів ElevenLabs: {exc}")
        return None

    quota = _parse_quota(body)
    if quota is None:
        logger.warning("[ЗВУК] ElevenLabs повернув залишок символів без потрібних полів")
        return None

    try:
        await redis_client.set(QUOTA_CACHE_KEY, json.dumps(quota), ex=QUOTA_CACHE_TTL_S)
    except Exception as exc:
        logger.warning(f"[ЗВУК] Не вдалося закешувати залишок символів: {exc}")
    return quota


async def synthesize(text: str, voice_id: str, tempo: int = DEFAULT_TEMPO) -> bytes:
    """Ukrainian speech as mp3 bytes, normalised and ready to play.

    The normalisation is not a separate step a caller might forget: an
    un-normalised announcement is the defect this module was written for, and
    nothing in the plant wants one. `tempo` rides along with it for the same
    reason — a caller that forgot it would quietly ship the fast voice the
    owner complained about.
    """
    key = api_key()
    if not key:
        raise SynthesisError(
            "Не налаштовано ключ ElevenLabs - зверніться до адміністратора системи."
        )
    if not voice_id:
        raise SynthesisError("Не обрано голос для озвучення.")

    try:
        response = await http.get_client().post(
            f"{ELEVENLABS_BASE}/text-to-speech/{voice_id}",
            headers={"xi-api-key": key, "Accept": "audio/mpeg"},
            params={"output_format": ELEVENLABS_FORMAT},
            json={
                "text": text,
                "model_id": ELEVENLABS_MODEL,
                # Stable rather than expressive: this is a public-address
                # announcement read the same way every day, not a performance.
                "voice_settings": {"stability": 0.5, "similarity_boost": 0.75},
            },
            timeout=SYNTHESIS_TIMEOUT_S,
        )
    except Exception as exc:
        logger.error(f"[ЗВУК] Запит до ElevenLabs не вдався: {exc}")
        raise SynthesisError("Сервіс синтезу мовлення недоступний.") from exc

    if response.status_code == 401:
        raise SynthesisError("ElevenLabs відхилив ключ доступу.")
    if response.status_code == 422:
        raise SynthesisError("ElevenLabs не прийняв текст або обраний голос.")
    if response.status_code >= 400:
        logger.error(f"[ЗВУК] ElevenLabs {response.status_code}: {response.text[:200]}")
        raise SynthesisError(f"Сервіс синтезу відповів помилкою {response.status_code}.")

    raw = response.content
    if not raw:
        # A truncated answer used to "play" silently and report success; zero
        # bytes is a failure here exactly as it is in broadcast_service.
        raise SynthesisError("Сервіс синтезу повернув порожній файл.")

    return normalize_loudness(raw, tempo)


def _measure(path: Path) -> dict[str, str] | None:
    """Pass one: what this file's loudness actually is.

    `loudnorm` prints its measurements as JSON on stderr, in the middle of
    everything else ffmpeg has to say — the muxing summary comes after it. So
    the object is cut out between the last `{` and the last `}` rather than
    read to the end of the stream: parsing from the brace to the end of stderr
    is a JSONDecodeError on trailing data, and this function answering None
    means every announcement quietly ships at its original loudness, which is
    the whole defect this module exists to fix.
    """
    result = subprocess.run(  # noqa: S603 — fixed argv, the path is ours
        (
            "ffmpeg",
            "-hide_banner",
            "-nostdin",
            "-i",
            str(path),
            "-af",
            f"loudnorm=I={TARGET_LUFS}:TP={TARGET_TRUE_PEAK}:LRA={TARGET_LRA}:print_format=json",
            "-f",
            "null",
            "-",
        ),
        check=False,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=FFMPEG_TIMEOUT_S,
    )
    stderr = result.stderr or ""
    start = stderr.rfind("{")
    end = stderr.rfind("}")
    if result.returncode != 0 or start < 0 or end < start:
        logger.warning(f"[ЗВУК] Вимірювання гучності не вдалося: {stderr[-300:]}")
        return None
    try:
        measured: dict[str, str] = json.loads(stderr[start : end + 1])
    except json.JSONDecodeError:
        logger.warning(f"[ЗВУК] Не вдалося прочитати замір гучності: {stderr[start:][:200]}")
        return None
    return measured


def _filter_from(measured: dict[str, str] | None) -> str:
    """The `loudnorm` invocation for pass two, given what pass one found.

    With a usable measurement it is `linear=true`: one constant gain and a
    limiter, which is what keeps speech from pumping.

    Without one it is the single-pass form, which measures as it goes. That is
    the worse filter and the important fallback — ffmpeg refuses a
    `measured_I` above 0 LUFS ("out of range [-99 - 0]"), and a file above 0
    LUFS is precisely the thing this module was written about: the owner's
    ×10 announcements measure +4.9 LUFS. Returning those untouched would mean
    the one input that most needs fixing is the one input nothing is done to.
    """
    common = f"loudnorm=I={TARGET_LUFS}:TP={TARGET_TRUE_PEAK}:LRA={TARGET_LRA}"
    if measured is None:
        return f"{common}:print_format=summary"

    try:
        input_i = float(measured["input_i"])
        input_thresh = float(measured["input_thresh"])
        input_lra = float(measured["input_lra"])
        input_tp = float(measured["input_tp"])
        offset = float(measured["target_offset"])
    except (KeyError, ValueError):
        return f"{common}:print_format=summary"

    # The ranges ffmpeg itself enforces on the measured_* options.
    if not (-99 <= input_i <= 0 and -99 <= input_thresh <= 0 and 0 <= input_lra <= 99):
        logger.info(f"[ЗВУК] Замір поза межами (I={input_i}) - нормалізуємо в один прохід")
        return f"{common}:print_format=summary"

    return (
        f"{common}"
        f":measured_I={input_i}"
        f":measured_TP={input_tp}"
        f":measured_LRA={input_lra}"
        f":measured_thresh={input_thresh}"
        f":offset={offset}"
        ":linear=true:print_format=summary"
    )


def _tempo_stage(tempo: int) -> str:
    """The `atempo` prefix for the filter chain, or nothing at all.

    Nothing at all at 100, which is not only an optimisation: it keeps the
    filter string for the plant's default byte-for-byte what it was before the
    tempo existed, so an unchanged setting cannot produce a different-sounding
    recording. `atempo` is a time-stretch — it changes how long the speech
    takes, not how loud it is — so measuring the source and stretching in pass
    two leaves the loudness numbers honest.

    Clamped rather than refused: this is the last stage before the speakers,
    and a settings row that somehow holds 500 should slow the voice to the
    slowest sensible reading, not fail the announcement.
    """
    if tempo == DEFAULT_TEMPO:
        return ""
    bounded = min(max(tempo, MIN_TEMPO), MAX_TEMPO)
    return f"atempo={bounded / 100:.2f},"


def normalize_loudness(mp3: bytes, tempo: int = DEFAULT_TEMPO) -> bytes:
    """The same speech at a level that carries over a workshop, without clipping.

    Synchronous: two ffmpeg runs, a second or so. Returns the input unchanged
    if anything at all goes wrong — a quiet announcement is a complaint, no
    announcement is a break nobody hears about.

    `tempo` below 100 also reads it more slowly. It is applied here and not at
    playback because the alternative is decoding and re-stretching the file
    every time 10:20 comes round, for a number that changes about once.
    """
    with tempfile.TemporaryDirectory(prefix="loudnorm-") as tmp:
        source = Path(tmp) / "in.mp3"
        target = Path(tmp) / "out.mp3"
        source.write_bytes(mp3)

        try:
            measured = _measure(source)
            loudnorm = _tempo_stage(tempo) + _filter_from(measured)
            applied = subprocess.run(  # noqa: S603 — fixed argv, the paths are ours
                (
                    "ffmpeg",
                    "-hide_banner",
                    "-nostdin",
                    "-y",
                    "-i",
                    str(source),
                    "-af",
                    loudnorm,
                    # loudnorm resamples to 192 kHz internally, and the mp3
                    # encoder cannot write that rate.
                    "-ar",
                    "44100",
                    "-b:a",
                    "128k",
                    str(target),
                ),
                check=False,
                capture_output=True,
                timeout=FFMPEG_TIMEOUT_S,
            )
            if applied.returncode != 0 or not target.exists() or target.stat().st_size == 0:
                logger.warning(
                    "[ЗВУК] Нормалізація не вдалася, залишаємо як є: "
                    f"{applied.stderr.decode(errors='replace')[-300:]}"
                )
                return mp3

            normalized = target.read_bytes()
            was = measured.get("input_i", "?") if measured else "?"
            logger.info(
                f"[ЗВУК] Нормалізовано {was} → {TARGET_LUFS} LUFS "
                f"({len(mp3)} → {len(normalized)} байт)"
            )
            return normalized

        except (OSError, subprocess.SubprocessError, KeyError) as exc:
            # FileNotFoundError is the realistic one: an image built before
            # ffmpeg joined the Dockerfile. Same answer as everything else here
            # — keep the audio, say so in the log.
            logger.warning(f"[ЗВУК] Нормалізація недоступна ({type(exc).__name__}: {exc})")
            return mp3


# Layer III bitrates in kbit/s by the header's index: MPEG-1, then MPEG-2 and 2.5.
_MP3_BITRATES = (
    (0, 32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320),
    (0, 8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160),
)
# Sample rates by the header's version bits: 3 is MPEG-1, 2 is MPEG-2, 0 is MPEG-2.5.
_MP3_RATES = {3: (44100, 48000, 32000), 2: (22050, 24000, 16000), 0: (11025, 12000, 8000)}


def mp3_seconds(mp3: bytes) -> int | None:
    """How long a stored recording is, in whole seconds, read off its first frame.

    For «Свій запис · N с» on «Звук» («ОГ-1», 24.12.2026). No subprocess: the
    schedule is listed with every slot's bytes already in hand, and an ffprobe
    per row would be eighteen processes a listing. The frame count the encoder
    wrote (`Xing` / `Info`) is exact; without it the length is the bytes over
    the bitrate, exact for the constant 128 kbit/s `normalize_loudness` makes.
    None for anything that is not an mp3 of layer III, which is what is stored
    when ffmpeg was missing and the upload was kept as it came.
    """
    start = 0
    if mp3[:3] == b"ID3" and len(mp3) > 10:
        size = 0
        for byte in mp3[6:10]:
            size = (size << 7) | (byte & 0x7F)
        start = 10 + size
    head = mp3[start : start + 4]
    if len(head) < 4 or head[0] != 0xFF or head[1] & 0xE0 != 0xE0 or (head[1] >> 1) & 3 != 1:
        return None
    version = (head[1] >> 3) & 3
    rate_index = (head[2] >> 2) & 3
    bitrate_index = head[2] >> 4
    if version not in _MP3_RATES or rate_index == 3 or bitrate_index in (0, 15):
        return None
    first = version == 3
    rate = _MP3_RATES[version][rate_index]
    mono = head[3] >> 6 == 3
    tag = start + 4 + ((17 if mono else 32) if first else (9 if mono else 17))
    if mp3[tag : tag + 4] in (b"Xing", b"Info") and mp3[tag + 7 : tag + 8] and mp3[tag + 7] & 1:
        frames = int.from_bytes(mp3[tag + 8 : tag + 12], "big")
        seconds = frames * (1152 if first else 576) / rate
    else:
        bitrate = _MP3_BITRATES[0 if first else 1][bitrate_index] * 1000
        seconds = (len(mp3) - start) * 8 / bitrate
    return max(1, round(seconds))


def has_audio_stream(raw: bytes) -> bool:
    """Whether these bytes are something the workshop can actually be played.

    Asked by decoding rather than by looking at the name or the declared
    content type, because both are whatever the browser felt like sending: a
    `.mp3` that is really a photograph would be stored happily, and the failure
    would surface at 10:20 as silence. ffprobe answering with an audio stream
    is the whole test.

    Synchronous, like everything else here; callers hand it to
    `asyncio.to_thread` (invariant 21).

    Raises `SynthesisError` when ffprobe itself cannot be run. That is not a
    verdict on the file — it is the server missing a tool — and the two must
    not come back as the same answer, or a broken image would read to whoever
    is uploading as «your recording is no good».
    """
    with tempfile.TemporaryDirectory(prefix="probe-") as tmp:
        path = Path(tmp) / "upload"
        path.write_bytes(raw)
        try:
            result = subprocess.run(  # noqa: S603 — fixed argv, the path is ours
                (
                    "ffprobe",
                    "-v",
                    "error",
                    "-select_streams",
                    "a:0",
                    "-show_entries",
                    "stream=codec_type",
                    "-of",
                    "csv=p=0",
                    str(path),
                ),
                check=False,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=FFMPEG_TIMEOUT_S,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            logger.error(f"[ЗВУК] ffprobe недоступний ({type(exc).__name__}: {exc})")
            raise SynthesisError(
                "Не вдалося перевірити файл: на сервері немає ffprobe - потрібен деплой "
                "з оновленим образом."
            ) from exc

    return result.returncode == 0 and "audio" in (result.stdout or "")
