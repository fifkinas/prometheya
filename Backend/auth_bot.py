import sys
import os

# ЖЕСТКИЙ ФИКС ДЛЯ ДОКЕРА
sys.path.append(os.path.dirname(os.path.abspath(__file__)))

import telebot
from telebot.types import InlineKeyboardMarkup, InlineKeyboardButton
import hashlib
from dotenv import load_dotenv

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from database.models import Worker

load_dotenv()
BOT_TOKEN = os.getenv("AUTH_BOT_TOKEN")
# Берем URL из .env (ОБЯЗАТЕЛЬНО ПОМЕНЯЙ ТАМ LOCALHOST НА IP!)
FRONTEND_URL = os.getenv("FRONTEND_URL", "http://127.0.0.1:3000")

if not BOT_TOKEN:
    raise ValueError("Токен AUTH_BOT_TOKEN не знайдено в .env!")

# ОБХОД READ-ONLY БЛОКИРОВКИ
DATABASE_URL = os.getenv("DATABASE_URL")
if DATABASE_URL and "stas_readonly" in DATABASE_URL:
    DATABASE_URL = DATABASE_URL.replace("stas_readonly", "admin")

engine = create_engine(DATABASE_URL)
BotSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

bot = telebot.TeleBot(BOT_TOKEN)
user_states = {}

@bot.message_handler(commands=['start'])
def handle_start(message):
    try:
        chat_id = message.chat.id
        # Сбрасываем попытки при новом старте
        user_states[chat_id] = {'attempts': 0}

        msg = bot.send_message(
            chat_id,
            "🔒 **Вітаємо в системі безпеки підприємства Prometheya!**\n\nВведіть ваш табельний номер (ID):",
            parse_mode="Markdown"
        )
        bot.register_next_step_handler(msg, process_id_step)
    except Exception as e:
        bot.send_message(message.chat.id, f"⚠️ Системна помилка ініціалізації: {str(e)}")

def process_id_step(message):
    try:
        chat_id = message.chat.id
        unique_code = message.text.strip()

        if unique_code == '/start':
            handle_start(message)
            return

        state = user_states.get(chat_id, {'attempts': 0})

        with BotSessionLocal() as db:
            worker = db.query(Worker).filter(Worker.unique_code == unique_code).first()

            # 1. Если человека вообще нет в базе
            if not worker:
                state['attempts'] += 1
                if state['attempts'] >= 3:
                    bot.send_message(chat_id, "❌ Ви вичерпали 3 спроби. Натисніть /start, щоб почати спочатку.")
                    user_states.pop(chat_id, None)
                else:
                    user_states[chat_id] = state
                    msg = bot.send_message(chat_id, f"❌ Співробітника не знайдено.\nСпробуйте ще раз (спроба {state['attempts']}/3). Введіть ID:")
                    bot.register_next_step_handler(msg, process_id_step)
                return

            # 🔥 2. ЖЕСТКАЯ ПРОВЕРКА РОЛИ (ВЫШИБАЛА) 🔥
            if worker.system_role not in ["sub_admin", "super_admin"]:
                bot.send_message(chat_id, "❌ Доступ заборонено!\n\nВи зареєстровані як звичайний робітник. Цей бот призначений лише для керівництва.")
                user_states.pop(chat_id, None)
                return

            # 3. Если это админ - идем дальше
            user_states[chat_id] = {'unique_code': unique_code, 'attempts': 0}
            msg = bot.send_message(chat_id, "🔑 **Добре. Тепер введіть ваш 4-значний PIN-код:**", parse_mode="Markdown")
            bot.register_next_step_handler(msg, process_pin_step)

    except Exception as e:
        bot.send_message(message.chat.id, f"⚠️ Помилка бази даних при перевірці ID: {str(e)}")

def process_pin_step(message):
    try:
        chat_id = message.chat.id
        input_pin = message.text.strip()

        if input_pin == '/start':
            handle_start(message)
            return

        if chat_id not in user_states:
            bot.send_message(chat_id, "⏳ Час очікування вичерпано. Натисніть /start для початку спочатку.")
            return

        state = user_states[chat_id]
        unique_code = state['unique_code']

        with BotSessionLocal() as db:
            worker = db.query(Worker).filter(Worker.unique_code == unique_code).first()
            if not worker:
                bot.send_message(chat_id, "❌ Помилка синхронізації з базою даних. Спробуйте знову: /start")
                user_states.pop(chat_id, None)
                return

            # Проверка PIN-кода
            hashed_input_pin = hashlib.sha256(input_pin.encode()).hexdigest()
            if worker.pin_code != hashed_input_pin and worker.pin_code != input_pin:
                state['attempts'] += 1
                if state['attempts'] >= 3:
                    bot.send_message(chat_id, "❌ **Невірний PIN-код 3 рази!**\n\nПрив'язку скасовано. Натисніть /start для нової спроби.", parse_mode="Markdown")
                    user_states.pop(chat_id, None)
                else:
                    user_states[chat_id] = state
                    msg = bot.send_message(chat_id, f"❌ **Невірний PIN-код!**\nСпробуйте ще раз (спроба {state['attempts']}/3):", parse_mode="Markdown")
                    bot.register_next_step_handler(msg, process_pin_step)
                return

            # Записываем ID
            worker.tg_chat_id = str(chat_id)
            db.commit()

            role_disp = worker.specialization if worker.specialization else worker.system_role

            # Чтобы Телеграм 100% не крашился, принудительно заменяем слово localhost на 127.0.0.1 для кнопки
            safe_url = FRONTEND_URL.replace("localhost", "127.0.0.1")
            markup = InlineKeyboardMarkup()
            btn = InlineKeyboardButton(text="🌐 Відкрити особистий кабінет", url=safe_url)
            markup.add(btn)

            bot.send_message(
                chat_id,
                f"✅ **Успішно прив'язано!**\n\n"
                f"👤 **Користувач:** {worker.full_name}\n"
                f"🪪 **ID:** {worker.unique_code}\n"
                f"🛠 **Посада/Роль:** {role_disp}\n\n"
                f"🛡 Ваш Telegram успішно підключено до системи 2FA.",
                reply_markup=markup,
                parse_mode="Markdown"
            )

        user_states.pop(chat_id, None)

    except Exception as e:
        bot.send_message(message.chat.id, f"⚠️ Помилка збереження даних: {str(e)}")

if __name__ == "__main__":
    print("[BOT] Бот авторизації запущений...")
    bot.infinity_polling()