import sys
import os
import html  # 🔥 Для безпеки (захист від ламання розмітки Telegram)
import hashlib
from dotenv import load_dotenv

sys.path.append(os.path.dirname(os.path.abspath(__file__)))

import telebot
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from database.models import Worker
from core.logger import logger  # 🔥 Використовуємо наш єдиний логер

import os
from telebot.types import InlineKeyboardMarkup, InlineKeyboardButton

load_dotenv()
BOT_TOKEN = os.getenv("AUTH_BOT_TOKEN")
# Беремо IP з .env, щоб не хардкодити
FRONTEND_URL = os.getenv("FRONTEND_URL", "http://192.168.0.109:3000")

if not BOT_TOKEN:
    logger.critical("Токен AUTH_BOT_TOKEN не знайдено в .env!")
    sys.exit(1)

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
        args = message.text.split()

        # 🔥 СИСТЕМА АПЕЛЯЦІЙ
        if len(args) > 1 and args[1].startswith('appeal_'):
            shift_id = args[1].split('_')[1]
            user_states[chat_id] = {'action': 'appeal', 'shift_id': shift_id}

            msg = bot.send_message(
                chat_id,
                f"✍️ <b>Подання апеляції (Звіт #{shift_id})</b>\n\nНапишіть текст апеляції одним повідомленням нижче. Я перешлю його керівництву для вирішення конфлікту:",
                parse_mode="HTML"
            )
            bot.register_next_step_handler(msg, process_appeal_step)
            return

        # 🔥 СТАНДАРТНИЙ ВХІД (2FA)
        user_states[chat_id] = {'attempts': 0}
        msg = bot.send_message(
            chat_id,
            "🔒 <b>Вітаємо в системі Prometheya!</b>\n\nВведіть ваш табельний номер (ID):",
            parse_mode="HTML"
        )
        bot.register_next_step_handler(msg, process_id_step)
    except Exception as e:
        logger.error(f"[BOT] Помилка ініціалізації start: {e}")
        bot.send_message(message.chat.id, "⚠️ Системна помилка. Спробуйте пізніше.")


def process_appeal_step(message):
    try:
        chat_id = message.chat.id
        state = user_states.get(chat_id)

        if not state or state.get('action') != 'appeal':
            return

        shift_id = state['shift_id']
        # 🔥 БЕЗПЕКА: Екрануємо текст, щоб символи < та > не зламали HTML-розмітку бота
        appeal_text = html.escape(message.text)

        with BotSessionLocal() as db:
            sender = db.query(Worker).filter(Worker.tg_chat_id == str(chat_id)).first()
            sender_name = sender.full_name if sender else "Невідомий бригадир"

            # Шукаємо ВСІХ інших керівників
            admins = db.query(Worker).filter(
                Worker.system_role.in_(["sub_admin", "super_admin"]),
                Worker.tg_chat_id.isnot(None),
                Worker.tg_chat_id != str(chat_id)
            ).all()

            # Розсилаємо їм апеляцію
            for admin in admins:
                try:
                    bot.send_message(
                        admin.tg_chat_id,
                        f"⚖️ <b>АПЕЛЯЦІЯ ВІД {html.escape(sender_name.upper())} (Звіт #{shift_id})</b>\n\n"
                        f"💬 <i>«{appeal_text}»</i>\n\n"
                        f"Будь ласка, узгодьте дані та внесіть виправлення в панелі.",
                        parse_mode="HTML"
                    )
                except Exception as e:
                    logger.warning(f"[BOT] Не вдалося відправити апеляцію адміну {admin.id}: {e}")

        bot.send_message(chat_id, "✅ Вашу апеляцію успішно надіслано керівництву!")
        user_states.pop(chat_id, None)
    except Exception as e:
        logger.error(f"[BOT] Помилка відправки апеляції: {e}")
        bot.send_message(message.chat.id, "⚠️ Помилка обробки апеляції.")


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
                bot.send_message(chat_id, "❌ Доступ заборонено!\n\nЦей бот призначений лише для керівництва заводу.")
                user_states.pop(chat_id, None)
                return

            user_states[chat_id] = {'unique_code': unique_code, 'attempts': 0}
            msg = bot.send_message(chat_id, "🔑 <b>Тепер введіть ваш 4-значний PIN-код:</b>", parse_mode="HTML")
            bot.register_next_step_handler(msg, process_pin_step)

    except Exception as e:
        logger.error(f"[BOT] Помилка БД при перевірці ID: {e}")


def process_pin_step(message):
    try:
        chat_id = message.chat.id
        input_pin = message.text.strip()

        if input_pin == '/start':
            handle_start(message)
            return

        if chat_id not in user_states:
            bot.send_message(chat_id, "⏳ Час очікування вичерпано. Натисніть /start для нової спроби.")
            return

        state = user_states[chat_id]
        unique_code = state['unique_code']

        with BotSessionLocal() as db:
            worker = db.query(Worker).filter(Worker.unique_code == unique_code).first()
            if not worker:
                bot.send_message(chat_id, "❌ Помилка синхронізації з БД. Спробуйте знову: /start")
                user_states.pop(chat_id, None)
                return

            hashed_input_pin = hashlib.sha256(input_pin.encode()).hexdigest()
            if worker.pin_code != hashed_input_pin and worker.pin_code != input_pin:
                state['attempts'] += 1
                if state['attempts'] >= 3:
                    bot.send_message(chat_id, "❌ <b>Невірний PIN-код 3 рази!</b>\n\nПрив'язку скасовано. Натисніть /start.", parse_mode="HTML")
                    user_states.pop(chat_id, None)
                else:
                    user_states[chat_id] = state
                    msg = bot.send_message(chat_id, f"❌ <b>Невірний PIN-код!</b>\nСпробуйте ще раз (спроба {state['attempts']}/3):", parse_mode="HTML")
                    bot.register_next_step_handler(msg, process_pin_step)
                return

            worker.tg_chat_id = str(chat_id)
            db.commit()

            role_disp = worker.specialization if worker.specialization else worker.system_role

            markup = InlineKeyboardMarkup()
            btn = InlineKeyboardButton(text="🌐 Відкрити систему", url=FRONTEND_URL)
            markup.add(btn)

            bot.send_message(
                chat_id,
                f"✅ <b>Успішно прив'язано!</b>\n\n"
                f"👤 <b>Користувач:</b> {html.escape(worker.full_name)}\n"
                f"🪪 <b>ID:</b> {worker.unique_code}\n"
                f"🛠 <b>Посада:</b> {html.escape(role_disp)}\n\n"
                f"🛡 Ваш Telegram успішно підключено до системи.",
                reply_markup=markup,
                parse_mode="HTML"
            )

        user_states.pop(chat_id, None)

    except Exception as e:
        logger.error(f"[BOT] Помилка збереження PIN-коду: {e}")
        bot.send_message(message.chat.id, "⚠️ Системна помилка збереження даних.")


if __name__ == "__main__":
    logger.info("[BOT] Бот авторизації та сповіщень запущений...")
    bot.infinity_polling(timeout=10, long_polling_timeout=5)