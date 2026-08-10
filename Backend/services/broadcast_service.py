import html
import os
from pathlib import Path

import httpx
from gtts import gTTS
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from core.logger import logger
from database.models import Worker


# 🔥 SHOP-FLOOR ANNOUNCEMENT
def play_factory_announcement(text: str):
    try:
        # 1. Duck the background music (amixer only works on Linux)
        os.system("amixer -D pulse sset Master 20% > /dev/null 2>&1")

        sounds_dir = Path(__file__).resolve().parent.parent / "public" / "sounds"

        # 2. Play the attention chime
        ding_dong_path = sounds_dir / "ding_dong.mp3"
        if ding_dong_path.exists():
            res = os.system(f'mpg123 -q "{ding_dong_path}"')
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
        res = os.system(f'mpg123 -q "{speech_path}"')
        if res != 0:
            raise RuntimeError("Не вдалося озвучити текст. Перевірте аудіосистему сервера.")

        # Delete the temporary file
        speech_path.unlink(missing_ok=True)

    except Exception as e:
        logger.error(f"[AUDIO] Помилка відтворення: {e}")
        raise Exception(str(e))  # 🔥 Re-raise the error!
    finally:
        os.system("amixer -D pulse sset Master 100% > /dev/null 2>&1")


# 🔥 TELEGRAM BROADCAST
async def send_telegram_broadcast(sender_name: str, text: str, db: AsyncSession):
    bot_token = os.getenv("AUTH_BOT_TOKEN")
    if not bot_token:
        return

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
    tg_api_url = f"https://api.telegram.org/bot{bot_token}/sendMessage"

    async with httpx.AsyncClient(timeout=10.0) as client:
        for foreman in foremen:
            try:
                await client.post(
                    tg_api_url,
                    json={"chat_id": foreman.tg_chat_id, "text": message, "parse_mode": "HTML"},
                )
            except Exception as e:
                logger.error(f"[TG BROADCAST] Помилка: {e}")
