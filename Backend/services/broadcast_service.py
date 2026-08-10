import html
import os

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

        base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

        # 2. Play the attention chime
        ding_dong_path = os.path.join(base_dir, "public", "sounds", "ding_dong.mp3")
        if os.path.exists(ding_dong_path):
            res = os.system(f'mpg123 -q "{ding_dong_path}"')
            if res != 0:
                raise RuntimeError("Утиліта mpg123 не встановлена або сталася апаратна помилка.")
        else:
            logger.warning(f"[AUDIO] Файл не знайдено: {ding_dong_path}")

        # 3. Synthesise the voice
        tts = gTTS(text=text, lang="uk")
        speech_path = os.path.join(base_dir, "public", "sounds", "announcement.mp3")
        os.makedirs(os.path.dirname(speech_path), exist_ok=True)
        tts.save(speech_path)

        # 4. Play the synthesised voice
        res = os.system(f'mpg123 -q "{speech_path}"')
        if res != 0:
            raise RuntimeError("Не вдалося озвучити текст. Перевірте аудіосистему сервера.")

        # Delete the temporary file
        if os.path.exists(speech_path):
            os.remove(speech_path)

    except Exception as e:
        logger.error(f"[AUDIO] Помилка відтворення: {e}")
        raise Exception(str(e))  # 🔥 Re-raise the error!
    finally:
        os.system("amixer -D pulse sset Master 100% > /dev/null 2>&1")


# 🔥 TELEGRAM BROADCAST
async def send_telegram_broadcast(sender_name: str, text: str, db: AsyncSession):
    BOT_TOKEN = os.getenv("AUTH_BOT_TOKEN")
    if not BOT_TOKEN:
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
    tg_api_url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage"

    async with httpx.AsyncClient(timeout=10.0) as client:
        for foreman in foremen:
            try:
                await client.post(
                    tg_api_url,
                    json={"chat_id": foreman.tg_chat_id, "text": message, "parse_mode": "HTML"},
                )
            except Exception as e:
                logger.error(f"[TG BROADCAST] Помилка: {e}")
