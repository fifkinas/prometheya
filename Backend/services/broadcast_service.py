import html
import math
import subprocess
import tempfile
from pathlib import Path

from gtts import gTTS
from sqlalchemy.ext.asyncio import AsyncSession

from core.logger import logger
from core.permissions import Permission
from services import telegram_service
from services.notification_prefs import filter_chats
from services.role_service import workers_with_permission


def _run_audio(*cmd: str) -> int:
    """subprocess without a shell, replacing os.system (ruff S605): the paths
    here are code-owned, but the announcement text is user input one refactor
    away from a command line — better the whole class is impossible."""
    try:
        return subprocess.run(cmd, check=False, capture_output=True).returncode  # noqa: S603 — fixed argv, no user input
    except FileNotFoundError:
        return 127


def _sink_input_volumes() -> dict[str, str]:
    """Every stream already playing on the host, and how loud it is.

    The radio, in practice — MPD appears here as "Music Player Daemon". The
    volume comes back as PulseAudio's own integer (65536 is 100 %), which is
    what `set-sink-input-volume` takes, so restoring afterwards is exact rather
    than a rounded percentage.

    `pactl list sink-inputs` prints a block per stream:

        Sink Input #42
            ...
            Volume: front-left: 65536 /  100% / 0.00 dB,  front-right: ...

    Anything unreadable answers an empty dict: an announcement over an unducked
    radio is worse than one over a quiet radio, and far better than none.
    """
    try:
        res = subprocess.run(
            ("pactl", "list", "sink-inputs"),
            check=False,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
    except OSError:
        return {}
    if res.returncode != 0:
        return {}

    volumes: dict[str, str] = {}
    current: str | None = None
    for line in (res.stdout or "").splitlines():
        stripped = line.strip()
        if stripped.startswith("Sink Input #"):
            candidate = stripped.removeprefix("Sink Input #").strip()
            current = candidate if candidate.isdigit() else None
        elif current and stripped.startswith("Volume:"):
            # The first number on the line is the first channel's raw value.
            # Both channels are set together below, so one is all we need.
            for token in stripped.replace(":", " ").replace(",", " ").split():
                if token.isdigit():
                    volumes[current] = token
                    break
            current = None
    return volumes


# What the plant's announcements play at, in percent of the recording. Mirrors
# `audio_settings.announce_gain`'s server default: the settings row is the
# truth, and this is what a caller that did not read it should sound like —
# too quiet is the defect this whole knob exists to fix.
DEFAULT_ANNOUNCE_GAIN = 250

# Just under full scale, in ffmpeg's 0..1 sample units. The limiter is what
# makes a gain of 250 % safe: without it, +8 dB on a file mastered to -1.5 dBTP
# is a square wave, which is precisely the «звук как из бочки» of 25.08.2026.
LIMITER_CEILING = 0.97


def default_gong_path() -> Path:
    """The two-tone chime that ships inside the image.

    The gong the plant has always used, and the fallback for
    `audio_settings.gong_audio` being NULL. Exported rather than inlined at its
    one call site because the route that plays «Прослухати» for the current
    gong has to read the same file, and two copies of a path into the image is
    how one of them ends up pointing at nothing after a directory moves.
    """
    return Path(__file__).resolve().parent.parent / "public" / "sounds" / "ding_dong.mp3"


def _gain_filter(gain_percent: int) -> str:
    """The ffmpeg filter chain for «play this N percent louder».

    Percent is what the panel shows and what a person standing in the workshop
    can reason about — «вдвічі гучніше» is 200. Decibels are what the filter
    takes, and the two are not the same scale: 200 % is +6 dB, not +100.

    The limiter is unconditional even at 100 %, where it has nothing to do:
    one filter chain means one thing to get wrong, and the recordings sit at
    -1.5 dBTP, so at unity it never engages.
    """
    ratio = max(gain_percent, 1) / 100
    return f"volume={20 * math.log10(ratio):+.1f}dB,alimiter=limit={LIMITER_CEILING}"


def _play_mp3(mp3_path: Path, gain_percent: int = 100) -> None:
    """
    Decode the mp3 to WAV with ffmpeg, applying the gain, then hand it to paplay.

    Two steps on purpose: `paplay` talks the native PulseAudio protocol over the
    socket mounted from the host (PULSE_SERVER), which is the ONLY way out of the
    container to the workshop speakers — the sink lives in the host's audio
    session, not in the container. Playing through ffmpeg directly would depend
    on its pulse output being available; decoding needs no audio backend at all.

    ffmpeg replaced mpg123 here on 28.08.2026, and the reason is the gain: the
    decode step is the only place in the chain where the bytes can be made
    louder without re-buying the recording, and mpg123 has no limiter to make
    that safe. ffmpeg was already in the image for `loudnorm`. mpg123 stays
    installed for now so this is one line to revert.

    `--volume=65536` is PA_VOLUME_NORM, the full scale for this stream alone.
    It makes the announcement independent of whatever per-stream volume the
    sink was last left at — the point is to be heard over a running line.

    The WAV goes into a temporary directory of its own, never beside the mp3
    (06.10.2026). The chime in the image lives in /app/public/sounds, which
    belongs to root since the backend stopped running as root (M2-20i): ffmpeg
    could not write ding_dong.wav there, and every announcement with the chime
    failed with «Не вдалося декодувати». A directory per playback also keeps two
    announcements from writing one ding_dong.wav at the same time.
    """
    with tempfile.TemporaryDirectory(prefix="announce-") as tmp:
        wav_path = Path(tmp) / "decoded.wav"
        res = _run_audio(
            "ffmpeg",
            "-hide_banner",
            "-nostdin",
            "-y",
            "-i",
            str(mp3_path),
            "-af",
            _gain_filter(gain_percent),
            str(wav_path),
        )
        if res == 127:
            raise RuntimeError(
                "Утиліту ffmpeg не встановлено в образі бекенда — потрібен деплой з оновленим образом."
            )
        if res != 0:
            raise RuntimeError("Не вдалося декодувати звуковий файл для відтворення.")

        res = _run_audio("paplay", "--volume=65536", str(wav_path))
        if res == 127:
            raise RuntimeError(
                "Утиліту paplay не встановлено в образі бекенда — потрібен деплой з оновленим образом."
            )
        if res != 0:
            raise RuntimeError(
                "Аудіосистема сервера відхилила відтворення. "
                "Перевірте колонки та звук на сервері (docs/audio-runbook.md)."
            )


# What a self-check row is called, so a test asserts a code and the screen
# renders the Ukrainian. Order is the order they are checked in, which is also
# the order they fail in: nothing below matters while the socket is missing.
CHECK_SINK = "sink"
CHECK_DECODER = "decoder"
CHECK_PLAYER = "player"
CHECK_SPEECH = "speech"


def audio_selfcheck() -> list[dict]:
    """The four things an announcement needs, each answered separately.

    The code path for announcements is fine; what breaks is the server around
    it — the host PulseAudio socket is not mounted, or not readable from the
    container (docs/audio-runbook.md). That failure reached the director as one
    503 and a single sentence, so «рассылка не работает» was as much as anyone
    could say about it (owner, 21.08.2026).

    This is the diagnosis, on screen, in the panel: which of the four is
    missing and what to do about it. Touches subprocesses and the network —
    callers hand it to `asyncio.to_thread` (invariant 21).
    """
    results: list[dict] = []

    if _run_audio("pactl", "info") == 0:
        results.append(
            {"name": CHECK_SINK, "ok": True, "detail": "Аудіосистема сервера відповідає."}
        )
    else:
        results.append(
            {
                "name": CHECK_SINK,
                "ok": False,
                "detail": "PulseAudio-сокет не змонтовано або недоступний з контейнера. "
                "Налаштування — docs/audio-runbook.md.",
            }
        )

    # Each binary is asked for its version its own way: ffmpeg answers
    # `-version` with one dash, and asking it the other way is an unknown
    # option, which is a non-zero exit that looks nothing like «not installed»
    # but would still be the wrong thing to report.
    for name, binary, flag, label in (
        (CHECK_DECODER, "ffmpeg", "-version", "Декодер ffmpeg"),
        (CHECK_PLAYER, "paplay", "--version", "Програвач paplay"),
    ):
        if _run_audio(binary, flag) == 127:
            results.append(
                {
                    "name": name,
                    "ok": False,
                    "detail": f"{label} не встановлено в образі бекенда — потрібен деплой "
                    "з оновленим образом.",
                }
            )
        else:
            results.append({"name": name, "ok": True, "detail": f"{label} на місці."})

    # gTTS needs outbound internet, which the plant's server does not always
    # have. Synthesised into a temporary file and thrown away: the question is
    # whether Google answers, not what it said.
    try:
        with tempfile.NamedTemporaryFile(suffix=".mp3", delete=False) as handle:
            probe_path = Path(handle.name)
        try:
            gTTS(text="Перевірка", lang="uk").save(str(probe_path))
            ok = probe_path.stat().st_size > 0
        finally:
            probe_path.unlink(missing_ok=True)
        if ok:
            results.append(
                {"name": CHECK_SPEECH, "ok": True, "detail": "Синтез мовлення доступний."}
            )
        else:
            results.append(
                {
                    "name": CHECK_SPEECH,
                    "ok": False,
                    "detail": "Сервіс синтезу повернув порожній файл.",
                }
            )
    except Exception as e:
        logger.warning(f"[AUDIO] Самоперевірка синтезу не пройшла: {e}")
        results.append(
            {
                "name": CHECK_SPEECH,
                "ok": False,
                "detail": "Немає доступу до сервісу синтезу мовлення — "
                "перевірте вихідний інтернет на сервері.",
            }
        )

    return results


# 🔥 SHOP-FLOOR ANNOUNCEMENT
def play_announcement_audio(
    mp3: bytes,
    chime: bool = True,
    duck_percent: int = 10,
    announce_gain: int = DEFAULT_ANNOUNCE_GAIN,
    gong: bytes | None = None,
) -> None:
    """Turn the radio down, say the thing at full volume, put the radio back.

    It used to duck `@DEFAULT_SINK@` to 20 % — the whole output. The
    announcement leaves through that same output, so it was turned down to
    20 % along with the radio, which is both halves of what the owner reported
    on 21.08.2026 from one line:
    «оно затихает, но ничего не говорит… или говорит, но очень тихо».

    Ducking the individual streams is what that should have been. The snapshot
    is taken BEFORE playback starts, so the announcement — which does not exist
    yet — cannot end up ducking itself, and the sink's own volume is never
    touched: the old restore wrote a flat 100 % over whatever the server had
    been set to, on every announcement.

    `duck_percent` and not a mute, which is what the code did between then and
    now. The owner chose it on 25.08.2026 for the scheduled announcements and
    it is one setting for both paths; 0 is still a mute for anyone who wants
    one. There is no fade in or out — the old systemd announcer ramped MPD's
    volume over half a second, and reproducing that here would be ten
    subprocesses in each direction for something nobody has asked to have back.

    The bytes are played, not synthesised: by the time anything reaches this
    function the mp3 exists and has been through `audio_pipeline`, which is
    what makes it loud enough to be heard over the radio it is ducking.

    `announce_gain` is the second half of that, added on 28.08.2026. The
    recording is correct at -14 LUFS and the workshop is still a workshop —
    machines, and a room with nothing soft in it. The gain is applied to the
    bytes on the way out, so turning it down tomorrow costs nothing, and it
    covers the chime too: an announcement whose ding-dong is quieter than the
    words it introduces is a ding-dong that stops making anybody look up.

    `gong` is the chime as bytes, when the plant has uploaded one of its own
    (29.08.2026). None falls back to the ding-dong in the image, which is what
    every announcement used until then. The bytes are passed in rather than
    read here for the reason nothing in this module touches the database: it
    plays sound, and `announce_service` — which has the session open anyway —
    decides what sound.
    """
    snapshot: dict[str, str] = {}
    try:
        # Pre-flight: without the host PulseAudio socket nothing below can reach
        # the speakers — fail with the actionable message, not a playback error.
        if _run_audio("pactl", "info") != 0:
            raise RuntimeError(
                "Аудіосистема сервера недоступна з контейнера: PulseAudio-сокет "
                "не змонтовано або недоступний. Кроки налаштування — docs/audio-runbook.md."
            )

        # 1. Turn down whatever is already playing. Return codes are
        # deliberately ignored: a stream that refuses to duck must not cancel
        # the announcement, and one that ended on its own needs no ducking.
        snapshot = _sink_input_volumes()
        for stream in snapshot:
            _run_audio("pactl", "set-sink-input-volume", stream, f"{duck_percent}%")

        # 2. The attention chime, when this announcement asked for one.
        if chime:
            if gong:
                # An uploaded gong, written out for the same reason the speech
                # below is: ffmpeg reads a path, and a temporary file per
                # playback is what keeps two announcements from sharing one.
                with tempfile.NamedTemporaryFile(suffix=".mp3", delete=False) as handle:
                    handle.write(gong)
                    gong_path = Path(handle.name)
                try:
                    _play_mp3(gong_path, announce_gain)
                finally:
                    gong_path.unlink(missing_ok=True)
            else:
                ding_dong_path = default_gong_path()
                if ding_dong_path.exists():
                    _play_mp3(ding_dong_path, announce_gain)
                else:
                    logger.warning(f"[AUDIO] Файл не знайдено: {ding_dong_path}")

        # 3. The words themselves, from a temporary file: ffmpeg reads a path,
        # and this way two announcements can never share one on disk.
        if not mp3:
            # A truncated answer from a synthesiser used to «play» silently and
            # report success — the radio went quiet, nothing was said, and the
            # panel showed a green toast. Zero bytes is a failure.
            raise RuntimeError("Порожній аудіофайл — оголошення не озвучено.")

        with tempfile.NamedTemporaryFile(suffix=".mp3", delete=False) as handle:
            handle.write(mp3)
            speech_path = Path(handle.name)
        try:
            _play_mp3(speech_path, announce_gain)
        finally:
            speech_path.unlink(missing_ok=True)

    except Exception as e:
        logger.error(f"[AUDIO] Помилка відтворення: {e}")
        raise Exception(str(e))  # 🔥 Re-raise the error!
    finally:
        # Exactly the streams that were playing before, at exactly the volume
        # they were at — even when the announcement died half way, because a
        # radio left turned down is a silent shop floor until somebody notices.
        for stream, volume in snapshot.items():
            _run_audio("pactl", "set-sink-input-volume", stream, volume)


def gtts_mp3(text: str) -> bytes:
    """Ukrainian speech from Google Translate's synthesiser, as bytes.

    The fallback, and only that. ElevenLabs is what the plant's announcements
    are made with (owner decision, 25.08.2026); this is what answers when the
    key is missing or the service is down, because a break announced in a
    worse voice is better than a break not announced. It needs outbound
    internet just the same.
    """
    with tempfile.NamedTemporaryFile(suffix=".mp3", delete=False) as handle:
        path = Path(handle.name)
    try:
        gTTS(text=text, lang="uk").save(str(path))
        data = path.read_bytes()
    finally:
        path.unlink(missing_ok=True)

    if not data:
        raise RuntimeError(
            "Сервіс синтезу мовлення повернув порожній файл — оголошення не озвучено. "
            "Перевірте вихідний інтернет на сервері."
        )
    return data


# 🔥 TELEGRAM BROADCAST
async def send_telegram_broadcast(sender_name: str, text: str, db: AsyncSession) -> int:
    """
    Sends a management announcement to everyone who runs a brigade; returns
    how many were delivered.

    Goes through telegram_service.send_message on purpose — this used to be its
    own single-attempt httpx call with no raise_for_status, so a refused send
    (bot blocked, wrong chat id, 5xx) was silently dropped without even a log
    line, and the call bypassed the test stub that guards the factory's live
    bot token (ledger A-19).
    """
    # By the right, not by the role code (audit 26.08.2026, finding M-7): the
    # hand-kept pair could not see a bundle a director builds at runtime.
    # SUBMIT_REPORTS is «runs a brigade», which is who this message is for —
    # «Директор», «Програміст», «Керівник зміни», «Бригадир» and «Старший»
    # today, plus every post bundle cloned from one of them. The list is
    # derived and nobody maintains it, which is why «Ж-1b» (05.09.2026) put a
    # new bundle on the plant and this line did not have to be opened: the
    # shift lead's phone joined the announcement because his bundle holds the
    # right. The helper carries the same three filters this query did: a chat
    # to send to, nobody in stealth (it promises «розсилки» among what it
    # hides), and nobody who no longer works here.
    foremen = await workers_with_permission(db, Permission.SUBMIT_REPORTS)

    # Escaping is mandatory: parse_mode="HTML" plus user-supplied text.
    message = (
        f"📢 <b>УВАГА! ПОВІДОМЛЕННЯ ВІД КЕРІВНИЦТВА</b>\n"
        f"Відправник: <b>{html.escape(sender_name)}</b>\n\n💬 <i>{html.escape(text)}</i>"
    )

    delivered = 0
    # «К-N17»: the audience is still «runs a brigade», minus whoever turned
    # this kind off. The helper drops a NULL chat id on the way, which is what
    # the comprehension here used to be for; sorted so that a test counting
    # deliveries reads the same order twice.
    for chat_id in sorted(await filter_chats(db, "broadcast", foremen)):
        if await telegram_service.send_message(chat_id, message, context="TG BROADCAST"):
            delivered += 1
    return delivered
