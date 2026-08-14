import html
import subprocess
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


# 🔥 SHOP-FLOOR ANNOUNCEMENT
def play_factory_announcement(text: str):
    try:
        # 1. Duck the background music (amixer only works on Linux)
        _run_audio("amixer", "-D", "pulse", "sset", "Master", "20%")

        sounds_dir = Path(__file__).resolve().parent.parent / "public" / "sounds"

        # 2. Play the attention chime
        ding_dong_path = sounds_dir / "ding_dong.mp3"
        if ding_dong_path.exists():
            res = _run_audio("mpg123", "-q", str(ding_dong_path))
            if res != 0:
                raise RuntimeError("Утиліта mpg123 не встановлена або сталася апаратна помилка.")
        else:
            logger.warning(f"[AUDIO] Файл не знайдено: {ding_dong_path}")

        # 3. Synthesise the voice
        tts = gTTS(text=text, lang="uk")
        speech_path = sounds_dir / "announcement.mp3"
        speech_path.parent.mkdir(parents=True, exist_ok=True)
        tts.save(str(speech_path))

        # 4. Play the synthesised voice
        res = _run_audio("mpg123", "-q", str(speech_path))
        if res != 0:
            raise RuntimeError("Не вдалося озвучити текст. Перевірте аудіосистему сервера.")

        # Delete the temporary file
        speech_path.unlink(missing_ok=True)

    except Exception as e:
        logger.error(f"[AUDIO] Помилка відтворення: {e}")
        raise Exception(str(e))  # 🔥 Re-raise the error!
    finally:
        _run_audio("amixer", "-D", "pulse", "sset", "Master", "100%")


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
        )
    )
    foremen = res.scalars().all()

    # Escaping is mandatory: parse_mode="HTML" plus user-supplied text.
    message = (
        f"📢 <b>УВАГА! ПОВІДОМЛЕННЯ ВІД КЕРІВНИЦТВА</b>\n"
        f"Відправник: <b>{html.escape(sender_name)}</b>\n\n💬 <i>{html.escape(text)}</i>"
    )

    delivered = 0
    for foreman in foremen:
        if await telegram_service.send_message(foreman.tg_chat_id, message, context="TG BROADCAST"):
            delivered += 1
    return delivered
