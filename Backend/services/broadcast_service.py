import html
import subprocess
import tempfile
from pathlib import Path

from gtts import gTTS
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from core.logger import logger
from database.models import Worker
from services import telegram_service


def _run_audio(*cmd: str) -> int:
    """subprocess without a shell, replacing os.system (ruff S605): the paths
    here are code-owned, but the announcement text is user input one refactor
    away from a command line — better the whole class is impossible."""
    try:
        return subprocess.run(cmd, check=False, capture_output=True).returncode  # noqa: S603 — fixed argv, no user input
    except FileNotFoundError:
        return 127


def _sink_inputs() -> list[str]:
    """Ids of the streams already playing on the host — the radio, in practice.

    `pactl list short sink-inputs` prints one row per stream, tab separated,
    the id first. Anything unreadable answers an empty list: an announcement
    over an unducked radio is worse than one over a muted radio, and far better
    than no announcement at all.
    """
    try:
        res = subprocess.run(
            ("pactl", "list", "short", "sink-inputs"),
            check=False,
            capture_output=True,
            text=True,
        )
    except OSError:
        return []
    if res.returncode != 0:
        return []
    heads = (line.split("\t", 1)[0].strip() for line in res.stdout.splitlines())
    return [head for head in heads if head.isdigit()]


def _play_mp3(mp3_path: Path) -> None:
    """
    Decode the mp3 to WAV with mpg123, then hand the WAV to paplay.

    Two steps on purpose: `paplay` talks the native PulseAudio protocol over the
    socket mounted from the host (PULSE_SERVER), which is the ONLY way out of the
    container to the Bluetooth speakers — the sink lives in the host's audio
    session, not in the container. Playing through mpg123 directly would depend
    on its pulse output module being compiled in; decoding needs no audio
    backend at all.

    `--volume=65536` is PA_VOLUME_NORM, the full scale for this stream alone.
    It makes the announcement independent of whatever per-stream volume the
    sink was last left at — the point is to be heard over a running line.
    """
    wav_path = mp3_path.with_suffix(".wav")
    try:
        res = _run_audio("mpg123", "-q", "-w", str(wav_path), str(mp3_path))
        if res == 127:
            raise RuntimeError(
                "Утиліту mpg123 не встановлено в образі бекенда — потрібен деплой з оновленим образом."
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
                "Перевірте, чи підключені Bluetooth-колонки (docs/audio-runbook.md)."
            )
    finally:
        wav_path.unlink(missing_ok=True)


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

    for name, binary, label in (
        (CHECK_DECODER, "mpg123", "Декодер mpg123"),
        (CHECK_PLAYER, "paplay", "Програвач paplay"),
    ):
        if _run_audio(binary, "--version") == 127:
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
def play_factory_announcement(text: str):
    """Mute the radio, say the thing at full volume, put the radio back.

    It used to duck `@DEFAULT_SINK@` to 20 % — the whole output. The
    announcement leaves through that same output, so it was turned down to
    20 % along with the radio, which is both halves of what the owner reported
    on 21.08.2026 from one line:
    «оно затихает, но ничего не говорит… или говорит, но очень тихо».

    Muting the individual streams is what ducking should have been. The list is
    taken BEFORE playback starts, so the announcement — which does not exist
    yet — cannot end up muting itself, and the sink's own volume is never
    touched: the old restore wrote a flat 100 % and overwrote whatever the
    server had been set to, on every announcement.
    """
    muted: list[str] = []
    try:
        # Pre-flight: without the host PulseAudio socket nothing below can reach
        # the speakers — fail with the actionable message, not a playback error.
        if _run_audio("pactl", "info") != 0:
            raise RuntimeError(
                "Аудіосистема сервера недоступна з контейнера: PulseAudio-сокет "
                "не змонтовано або недоступний. Кроки налаштування — docs/audio-runbook.md."
            )

        # 1. Silence whatever is already playing. Return codes are deliberately
        # ignored: a stream that refuses to mute must not cancel the
        # announcement, and one that ended on its own needs no muting.
        muted = _sink_inputs()
        for stream in muted:
            _run_audio("pactl", "set-sink-input-mute", stream, "1")

        sounds_dir = Path(__file__).resolve().parent.parent / "public" / "sounds"

        # 2. Play the attention chime
        ding_dong_path = sounds_dir / "ding_dong.mp3"
        if ding_dong_path.exists():
            _play_mp3(ding_dong_path)
        else:
            logger.warning(f"[AUDIO] Файл не знайдено: {ding_dong_path}")

        # 3. Synthesise the voice (gTTS needs outbound internet)
        tts = gTTS(text=text, lang="uk")
        speech_path = sounds_dir / "announcement.mp3"
        speech_path.parent.mkdir(parents=True, exist_ok=True)
        tts.save(str(speech_path))

        # 4. Play the synthesised voice
        try:
            # A truncated answer from the synthesiser used to «play» silently
            # and report success — the radio went quiet, nothing was said, and
            # the panel showed a green toast. Zero bytes is a failure.
            if speech_path.stat().st_size == 0:
                raise RuntimeError(
                    "Сервіс синтезу мовлення повернув порожній файл — оголошення не озвучено. "
                    "Перевірте вихідний інтернет на сервері."
                )
            _play_mp3(speech_path)
        finally:
            speech_path.unlink(missing_ok=True)

    except Exception as e:
        logger.error(f"[AUDIO] Помилка відтворення: {e}")
        raise Exception(str(e))  # 🔥 Re-raise the error!
    finally:
        # Exactly the streams that were playing before, and nothing else — even
        # when the announcement died half way, because a radio left muted is a
        # silent shop floor until somebody notices.
        for stream in muted:
            _run_audio("pactl", "set-sink-input-mute", stream, "0")


# 🔥 TELEGRAM BROADCAST
async def send_telegram_broadcast(sender_name: str, text: str, db: AsyncSession) -> int:
    """
    Sends a management announcement to every foreman's Telegram; returns how
    many were delivered.

    Goes through telegram_service.send_message on purpose — this used to be its
    own single-attempt httpx call with no raise_for_status, so a refused send
    (bot blocked, wrong chat id, 5xx) was silently dropped without even a log
    line, and the call bypassed the test stub that guards the factory's live
    bot token (ledger A-19).
    """
    res = await db.execute(
        select(Worker).where(
            Worker.system_role.in_(["sub_admin", "shift_supervisor", "super_admin"]),
            Worker.tg_chat_id.isnot(None),
            Worker.is_hidden.isnot(True),  # Equally, do not spam anyone in stealth mode
            Worker.archived_at.is_(None),  # And nobody who no longer works here
        )
    )
    foremen = res.scalars().all()

    # Escaping is mandatory: parse_mode="HTML" plus user-supplied text.
    message = (
        f"📢 <b>УВАГА! ПОВІДОМЛЕННЯ ВІД КЕРІВНИЦТВА</b>\n"
        f"Відправник: <b>{html.escape(sender_name)}</b>\n\n💬 <i>{html.escape(text)}</i>"
    )

    delivered = 0
    # The query already excludes a NULL chat id; the comprehension is what
    # says so to the type checker.
    for chat_id in [f.tg_chat_id for f in foremen if f.tg_chat_id]:
        if await telegram_service.send_message(chat_id, message, context="TG BROADCAST"):
            delivered += 1
    return delivered
