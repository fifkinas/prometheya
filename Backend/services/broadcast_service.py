import os
import asyncio
from gtts import gTTS
import httpx
from sqlalchemy.orm import Session

from database.models import Worker
from core.logger import logger

# 🔥 ФУНКЦІЯ ОЗВУЧКИ В ЦЕХУ
def play_factory_announcement(text: str):
    try:
        # 1. Приглушуємо фонову музику до 20% (працює через ALSA на Linux Mint)
        os.system("amixer -D pulse sset Master 20% > /dev/null 2>&1")

        # 🔥 Отримуємо абсолютний шлях до кореня папки Backend
        # __file__ вказує на broadcast_service.py, піднімаємось на рівень вище
        base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

        # 2. Граємо звук уваги з папки public/sounds
        ding_dong_path = os.path.join(base_dir, "public", "sounds", "ding_dong.mp3")

        if os.path.exists(ding_dong_path):
            os.system(f"mpg123 -q {ding_dong_path}")
        else:
            logger.warning(f"[AUDIO] Звуковий файл не знайдено за шляхом: {ding_dong_path}")

        # 3. Генеруємо голос (українською)
        tts = gTTS(text=text, lang='uk')

        # Зберігаємо згенеровану мову туди ж, у public/sounds
        speech_path = os.path.join(base_dir, "public", "sounds", "announcement.mp3")

        # Створюємо папку, якщо її раптом немає
        os.makedirs(os.path.dirname(speech_path), exist_ok=True)

        tts.save(speech_path)

        # 4. Програємо згенерований голос
        os.system(f"mpg123 -q {speech_path}")

        # Видаляємо тимчасовий файл, щоб не забивати диск
        if os.path.exists(speech_path):
            os.remove(speech_path)

    except Exception as e:
        logger.error(f"[AUDIO] Помилка відтворення: {e}")
    finally:
        # 5. Повертаємо гучність фонової музики назад на 100%
        os.system("amixer -D pulse sset Master 100% > /dev/null 2>&1")


# 🔥 ФУНКЦІЯ РОЗСИЛКИ В ТЕЛЕГРАМ БРИГАДИРАМ
async def send_telegram_broadcast(sender_name: str, text: str, db: Session):
    BOT_TOKEN = os.getenv("AUTH_BOT_TOKEN")
    if not BOT_TOKEN:
        return

    # Шукаємо всіх бригадирів (і керівників), у яких прив'язаний Telegram
    foremen = db.query(Worker).filter(
        Worker.system_role.in_(["sub_admin", "shift_supervisor", "super_admin"]),
        Worker.tg_chat_id.isnot(None)
    ).all()

    message = f"📢 <b>УВАГА! ПОВІДОМЛЕННЯ ВІД КЕРІВНИЦТВА</b>\nВідправник: <b>{sender_name}</b>\n\n💬 <i>{text}</i>"
    tg_api_url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage"

    async with httpx.AsyncClient(timeout=10.0) as client:
        for foreman in foremen:
            try:
                await client.post(tg_api_url, json={"chat_id": foreman.tg_chat_id, "text": message, "parse_mode": "HTML"})
            except Exception as e:
                logger.error(f"[TG BROADCAST] Помилка відправки для {foreman.full_name}: {e}")