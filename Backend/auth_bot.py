import os
import telebot
from dotenv import load_dotenv

# Подключаем твою текущую базу данных
from database.config import SessionLocal
from database.models import Worker

load_dotenv()
BOT_TOKEN = os.getenv("AUTH_BOT_TOKEN")

if not BOT_TOKEN:
    raise ValueError("Токен AUTH_BOT_TOKEN не знайдено в .env!")

bot = telebot.TeleBot(BOT_TOKEN)

@bot.message_handler(commands=['start'])
def handle_start(message):
    # Бригадир должен отправить команду: /start 1234
    parts = message.text.split()
    if len(parts) != 2:
        bot.reply_to(message, "🔒 Вітаємо в системі авторизації!\n\nЩоб прив'язати свій акаунт, відправте команду у форматі:\n`/start ВАШ_КОД`", parse_mode="Markdown")
        return

    unique_code = parts[1]
    chat_id = str(message.chat.id)

    # Открываем сессию базы данных
    with SessionLocal() as db:
        worker = db.query(Worker).filter(Worker.unique_code == unique_code).first()
        if not worker:
            bot.reply_to(message, "❌ Співробітника з таким кодом не знайдено.")
            return

        # Сохраняем chat_id в базу
        worker.tg_chat_id = chat_id
        db.commit()

        bot.reply_to(message, f"✅ Вітаємо, {worker.full_name}!\n\nВаш Telegram успішно прив'язано до системи. Тепер ви будете отримувати сюди запити на вхід у панель керування.")

if __name__ == "__main__":
    print("[BOT] Бот авторизації запущено...")
    bot.infinity_polling()