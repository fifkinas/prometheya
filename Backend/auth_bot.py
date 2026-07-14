import sys
import os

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
FRONTEND_URL = os.getenv("FRONTEND_URL", "http://192.168.0.208:3000")

if not BOT_TOKEN:
    raise ValueError("Токен AUTH_BOT_TOKEN не знайдено в .env!")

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
        user_states[chat_id] = {'attempts': 0}

        msg = bot.send_message(
            chat_id,
            "🔒 <b>Вітаємо в системі безпеки підприємства Prometheya!</b>\n\nВведіть ваш табельний номер (ID):",
            parse_mode="HTML"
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

            if worker.system_role not in ["sub_admin", "super_admin"]:
                bot.send_message(chat_id, "❌ Доступ заборонено!\n\nВи зареєстровані як звичайний робітник. Цей бот призначений лише для керівництва.")
                user_states.pop(chat_id, None)
                return

            user_states[chat_id] = {'unique_code': unique_code, 'attempts': 0}
            msg = bot.send_message(chat_id, "🔑 <b>Добре. Тепер введіть ваш 4-значний PIN-код:</b>", parse_mode="HTML")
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

            hashed_input_pin = hashlib.sha256(input_pin.encode()).hexdigest()
            if worker.pin_code != hashed_input_pin and worker.pin_code != input_pin:
                state['attempts'] += 1
                if state['attempts'] >= 3:
                    bot.send_message(chat_id, "❌ <b>Невірний PIN-код 3 рази!</b>\n\nПрив'язку скасовано. Натисніть /start для нової спроби.", parse_mode="HTML")
                    user_states.pop(chat_id, None)
                else:
                    user_states[chat_id] = state
                    msg = bot.send_message(chat_id, f"❌ <b>Невірний PIN-код!</b>\nСпробуйте ще раз (спроба {state['attempts']}/3):", parse_mode="HTML")
                    bot.register_next_step_handler(msg, process_pin_step)
                return

            worker.tg_chat_id = str(chat_id)
            db.commit()

            role_disp = worker.specialization if worker.specialization else worker.system_role

            safe_url = FRONTEND_URL.replace("localhost", "192.168.0.208")
            markup = InlineKeyboardMarkup()
            btn = InlineKeyboardButton(text="🌐 Повернутися на сайт", url=safe_url)
            markup.add(btn)

            bot.send_message(
                chat_id,
                f"✅ <b>Успішно прив'язано!</b>\n\n"
                f"👤 <b>Користувач:</b> {worker.full_name}\n"
                f"🪪 <b>ID:</b> {worker.unique_code}\n"
                f"🛠 <b>Посада/Роль:</b> {role_disp}\n\n"
                f"🛡 Ваш Telegram успішно підключено до системи 2FA.",
                reply_markup=markup,
                parse_mode="HTML"
            )

        user_states.pop(chat_id, None)

    except Exception as e:
        bot.send_message(message.chat.id, f"⚠️ Помилка збереження даних: {str(e)}")

if __name__ == "__main__":
    print("[BOT] Бот авторизації запущений...")
    bot.infinity_polling()