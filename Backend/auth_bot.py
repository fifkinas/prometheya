# auth_bot.py
import sys
import os
import html
import asyncio
from dotenv import load_dotenv
from telebot.async_telebot import AsyncTeleBot
from telebot.types import InlineKeyboardMarkup, InlineKeyboardButton, BotCommand
from sqlalchemy.future import select

# Додаємо корінь проекту до шляху для імпортів
sys.path.append(os.path.dirname(os.path.abspath(__file__)))

from database.config import AsyncSessionLocal
from database.models import Worker, Shift, MaterialTransaction
from core.logger import logger
from core.passwords import verify_and_upgrade_secret
from services.broadcast_service import play_factory_announcement

# ==========================================
# ⚙️ ІНІЦІАЛІЗАЦІЯ ТА КОНФІГУРАЦІЯ
# ==========================================
load_dotenv()
BOT_TOKEN = os.getenv("AUTH_BOT_TOKEN")
FRONTEND_URL = os.getenv("FRONTEND_URL", "http://192.168.0.109:3000")

if not BOT_TOKEN:
    logger.critical("[BOT] ФАТАЛЬНА ПОМИЛКА: Токен AUTH_BOT_TOKEN не знайдено в .env!")
    sys.exit(1)

bot = AsyncTeleBot(BOT_TOKEN)

# Стан користувачів (In-memory сховище)
user_states = {}

# ==========================================
# 0. ЕКСТРЕНЕ ГОЛОСОВЕ СПОВІЩЕННЯ (/shout)
# ==========================================
@bot.message_handler(commands=['shout'])
async def handle_shout(message):
    chat_id = message.chat.id
    text_to_shout = message.text.replace('/shout', '').strip()

    async with AsyncSessionLocal() as db:
        res = await db.execute(select(Worker).where(Worker.tg_chat_id == str(chat_id)))
        worker = res.scalar_one_or_none()
        if not worker or worker.system_role not in ["sub_admin", "super_admin", "shift_supervisor"]:
            await bot.send_message(chat_id, "❌ <b>Відмова в доступі:</b> У вас немає прав для використання гучномовця заводу!", parse_mode="HTML")
            return

    if not text_to_shout:
        await bot.send_message(
            chat_id,
            "⚠️ <b>Вкажіть текст повідомлення.</b>\nНаприклад:\n<code>/shout Усі бригадири, терміново збір на складі!</code>",
            parse_mode="HTML"
        )
        return

    await bot.send_message(chat_id, f"🔊 Відправлено на колонки заводу:\n<i>«{html.escape(text_to_shout)}»</i>", parse_mode="HTML")

    # 🔥 Запускаємо озвучку в окремому потоці, щоб асинхронний бот не "зависав"
    asyncio.create_task(asyncio.to_thread(play_factory_announcement, text_to_shout))


# ==========================================
# 1. ОБРОБКА КОМАНД (/start) ТА АПЕЛЯЦІЙ
# ==========================================
@bot.message_handler(commands=['start'])
async def handle_start(message):
    try:
        chat_id = message.chat.id
        args = message.text.split()

        # Підтримка глибоких посилань (Deep-linking) для апеляцій
        if len(args) > 1 and args[1].startswith('appeal_'):
            shift_id = args[1].split('_')[1]
            user_states[chat_id] = {'action': 'appeal', 'shift_id': shift_id}
            msg = await bot.send_message(
                chat_id,
                f"✍️ <b>Подання апеляції (Звіт #{shift_id})</b>\n\nНапишіть текст апеляції одним повідомленням нижче. Я перешлю його керівництву для вирішення конфлікту:",
                parse_mode="HTML"
            )
            bot.register_next_step_handler(msg, process_appeal_step)
            return

        user_states[chat_id] = {'attempts': 0}
        msg = await bot.send_message(
            chat_id,
            "🔒 <b>Вітаємо в системі Prometheya!</b>\n\nВведіть ваш табельний номер (ID):",
            parse_mode="HTML"
        )
        bot.register_next_step_handler(msg, process_id_step)
    except Exception as e:
        logger.error(f"[BOT] Помилка ініціалізації /start: {e}")
        await bot.send_message(message.chat.id, "⚠️ Системна помилка. Спробуйте пізніше.")


# ==========================================
# 2. ІНТЕРАКТИВНІ КНОПКИ (CALLBACKS)
# ==========================================
@bot.callback_query_handler(func=lambda call: call.data.startswith('reject_shift_'))
async def callback_reject_shift(call):
    """Тільки Директор або Керівник зміни натиснув 'Відхилити звіт'"""
    try:
        shift_id = int(call.data.split('_')[2])
        admin_tg_id = str(call.message.chat.id)

        async with AsyncSessionLocal() as db:
            try:
                res_adm = await db.execute(select(Worker).where(Worker.tg_chat_id == admin_tg_id, Worker.system_role.in_(['super_admin', 'shift_supervisor'])))
                admin = res_adm.scalar_one_or_none()

                if not admin:
                    await bot.answer_callback_query(call.id, "❌ Тільки Директор або Керівник зміни може відхиляти звіт!", show_alert=True)
                    return

                res_shift = await db.execute(select(Shift).where(Shift.id == shift_id))
                shift = res_shift.scalar_one_or_none()
                if not shift or shift.status != 'closed':
                    await bot.answer_callback_query(call.id, "⚠️ Звіт вже оброблено, експортовано або не знайдено.", show_alert=True)
                    return

                # Змінюємо статус звіту назад на чернетку
                shift.status = 'draft'
                await db.commit()

                res_foreman = await db.execute(select(Worker).where(Worker.id == shift.foreman_id))
                foreman = res_foreman.scalar_one_or_none()

                # Редагуємо повідомлення, прибираючи кнопку
                original_text = call.message.html_text if call.message.html_text else call.message.text
                await bot.edit_message_text(
                    chat_id=call.message.chat.id,
                    message_id=call.message.message_id,
                    text=original_text + f"\n\n❌ <b>ВІДХИЛЕНО: {admin.full_name}</b>",
                    parse_mode="HTML"
                )
                await bot.answer_callback_query(call.id, "✅ Звіт успішно повернуто в чернетки!")

                # Сповіщення автору звіту
                if foreman and foreman.tg_chat_id:
                    await bot.send_message(
                        foreman.tg_chat_id,
                        f"⚠️ <b>УВАГА!</b>\n\nКерівництво (<b>{admin.full_name}</b>) відхилило ваш звіт за сьогодні!\nВін знову переведений у статус <b>Чернетка</b>. Будь ласка, виправте дані у Панелі Бригадира.",
                        parse_mode="HTML"
                    )
            except Exception as db_e:
                await db.rollback()
                logger.error(f"[BOT] Помилка БД при відхиленні звіту: {db_e}")
                await bot.answer_callback_query(call.id, "⚠️ Помилка бази даних.", show_alert=True)

    except Exception as e:
        logger.error(f"[BOT] Помилка відхилення звіту: {e}")
        await bot.answer_callback_query(call.id, "⚠️ Виникла непередбачувана помилка.")

@bot.callback_query_handler(func=lambda call: call.data.startswith('appeal_'))
async def callback_appeal(call):
    """Бригадир натиснув 'Подати апеляцію' під повідомленням про скаргу"""
    shift_id = call.data.split('_')[1]
    chat_id = call.message.chat.id

    # Видаляємо кнопку, щоб не натиснули двічі
    await bot.edit_message_reply_markup(chat_id, call.message.message_id, reply_markup=None)

    user_states[chat_id] = {'action': 'appeal', 'shift_id': shift_id}
    msg = await bot.send_message(
        chat_id,
        f"✍️ <b>Подання апеляції (Звіт #{shift_id})</b>\n\nНапишіть текст апеляції одним повідомленням нижче. Я перешлю його керівництву:",
        parse_mode="HTML"
    )
    bot.register_next_step_handler(msg, process_appeal_step)
    await bot.answer_callback_query(call.id)

@bot.callback_query_handler(func=lambda call: call.data.startswith('confirm_tx_'))
async def callback_confirm_tx(call):
    """Бригадир натиснув 'Я отримав матеріал'"""
    try:
        tx_id = int(call.data.split('_')[2])

        async with AsyncSessionLocal() as db:
            res_tx = await db.execute(select(MaterialTransaction).where(MaterialTransaction.id == tx_id))
            tx = res_tx.scalar_one_or_none()

            if not tx:
                await bot.answer_callback_query(call.id, "⚠️ Транзакцію не знайдено.", show_alert=True)
                return

            # Ставимо печатку в БД
            if not tx.comment or "[ПІДТВЕРДЖЕНО]" not in tx.comment:
                tx.comment = f"[ПІДТВЕРДЖЕНО] {tx.comment or ''}"
                await db.commit()

            # Редагуємо повідомлення в ТГ (прибираємо кнопку і ставимо галочку)
            original_text = call.message.html_text if call.message.html_text else call.message.text
            await bot.edit_message_text(
                chat_id=call.message.chat.id,
                message_id=call.message.message_id,
                text=original_text + "\n\n✅ <b>ВИ ПІДТВЕРДИЛИ ОТРИМАННЯ!</b>",
                parse_mode="HTML"
            )
            await bot.answer_callback_query(call.id, "✅ Успішно підтверджено!")

    except Exception as e:
        logger.error(f"[BOT] Помилка підтвердження складу: {e}")
        await bot.answer_callback_query(call.id, "⚠️ Виникла помилка.")

# ==========================================
# 3. КРОКИ РЕЄСТРАЦІЇ ТА АПЕЛЯЦІЙ
# ==========================================
async def process_appeal_step(message):
    try:
        chat_id = message.chat.id
        state = user_states.get(chat_id)

        if not state or state.get('action') != 'appeal':
            return

        shift_id = state['shift_id']
        appeal_text = html.escape(message.text)

        async with AsyncSessionLocal() as db:
            res_s = await db.execute(select(Worker).where(Worker.tg_chat_id == str(chat_id)))
            sender = res_s.scalar_one_or_none()
            sender_name = sender.full_name if sender else "Невідомий бригадир"

            res_adm = await db.execute(select(Worker).where(Worker.system_role.in_(["sub_admin", "super_admin"]), Worker.tg_chat_id.isnot(None), Worker.tg_chat_id != str(chat_id)))
            admins = res_adm.scalars().all()

            for admin in admins:
                try:
                    await bot.send_message(
                        admin.tg_chat_id,
                        f"⚖️ <b>АПЕЛЯЦІЯ ВІД {html.escape(sender_name.upper())} (Звіт #{shift_id})</b>\n\n"
                        f"💬 <i>«{appeal_text}»</i>\n\n"
                        f"Будь ласка, узгодьте дані та внесіть виправлення в панелі.",
                        parse_mode="HTML"
                    )
                except Exception as e:
                    logger.warning(f"[BOT] Не вдалося відправити апеляцію адміну {admin.id}: {e}")

        await bot.send_message(chat_id, "✅ Вашу апеляцію успішно надіслано керівництву!")
        user_states.pop(chat_id, None)
    except Exception as e:
        logger.error(f"[BOT] Помилка відправки апеляції: {e}")
        await bot.send_message(message.chat.id, "⚠️ Помилка обробки апеляції.")


async def process_id_step(message):
    try:
        chat_id = message.chat.id
        unique_code = message.text.strip()

        if unique_code == '/start':
            await handle_start(message)
            return

        state = user_states.get(chat_id, {'attempts': 0})

        async with AsyncSessionLocal() as db:
            res_w = await db.execute(select(Worker).where(Worker.unique_code == unique_code))
            worker = res_w.scalar_one_or_none()

            if not worker:
                state['attempts'] += 1
                if state['attempts'] >= 3:
                    await bot.send_message(chat_id, "❌ Ви вичерпали 3 спроби. Натисніть /start, щоб почати спочатку.")
                    user_states.pop(chat_id, None)
                else:
                    user_states[chat_id] = state
                    msg = await bot.send_message(chat_id, f"❌ Співробітника не знайдено.\nСпробуйте ще раз (спроба {state['attempts']}/3). Введіть ID:")
                    bot.register_next_step_handler(msg, process_id_step)
                return

            if worker.system_role not in ["sub_admin", "super_admin", "shift_supervisor"]:
                await bot.send_message(chat_id, "❌ Доступ заборонено!\n\nЦей бот призначений лише для керівництва заводу.")
                user_states.pop(chat_id, None)
                return

            user_states[chat_id] = {'unique_code': unique_code, 'attempts': 0}
            msg = await bot.send_message(chat_id, "🔑 <b>Тепер введіть ваш 4-значний PIN-код:</b>", parse_mode="HTML")
            bot.register_next_step_handler(msg, process_pin_step)

    except Exception as e:
        logger.error(f"[BOT] Помилка БД при перевірці ID: {e}")


async def process_pin_step(message):
    try:
        chat_id = message.chat.id
        input_pin = message.text.strip()

        if input_pin == '/start':
            await handle_start(message)
            return

        if chat_id not in user_states:
            await bot.send_message(chat_id, "⏳ Час очікування вичерпано. Натисніть /start для нової спроби.")
            return

        state = user_states[chat_id]
        unique_code = state['unique_code']

        async with AsyncSessionLocal() as db:
            try:
                res_w = await db.execute(select(Worker).where(Worker.unique_code == unique_code))
                worker = res_w.scalar_one_or_none()

                if not worker:
                    await bot.send_message(chat_id, "❌ Помилка синхронізації з БД. Спробуйте знову: /start")
                    user_states.pop(chat_id, None)
                    return

                # Спільна з бекендом перевірка (core/passwords.py): bcrypt, а
                # застаріле значення pin_code — рівно один раз, із негайним
                # перехешуванням. Раніше тут лежала власна копія порівняння
                # з несоленим SHA-256 і відкритим текстом.
                if not await verify_and_upgrade_secret(db, worker, input_pin):
                    state['attempts'] += 1
                    if state['attempts'] >= 3:
                        await bot.send_message(chat_id, "❌ <b>Невірний PIN-код 3 рази!</b>\n\nПрив'язку скасовано. Натисніть /start.", parse_mode="HTML")
                        user_states.pop(chat_id, None)
                    else:
                        user_states[chat_id] = state
                        msg = await bot.send_message(chat_id, f"❌ <b>Невірний PIN-код!</b>\nСпробуйте ще раз (спроба {state['attempts']}/3):", parse_mode="HTML")
                        bot.register_next_step_handler(msg, process_pin_step)
                    return

                worker.tg_chat_id = str(chat_id)
                await db.commit()

                role_disp = worker.specialization if worker.specialization else worker.system_role

                markup = InlineKeyboardMarkup()
                btn = InlineKeyboardButton(text="🌐 Повернутися на сайт", url=FRONTEND_URL)
                markup.add(btn)

                await bot.send_message(
                    chat_id,
                    f"✅ <b>Успішно прив'язано!</b>\n\n"
                    f"👤 <b>Користувач:</b> {html.escape(worker.full_name)}\n"
                    f"🪪 <b>ID:</b> {worker.unique_code}\n"
                    f"🛠 <b>Посада:</b> {html.escape(role_disp)}\n\n"
                    f"🛡 Ваш Telegram успішно підключено до системи 2FA.",
                    reply_markup=markup,
                    parse_mode="HTML"
                )

            except Exception as db_e:
                await db.rollback()
                logger.error(f"[BOT] Помилка збереження PIN-коду в БД: {db_e}")
                await bot.send_message(chat_id, "⚠️ Системна помилка збереження даних. Спробуйте пізніше.")

        user_states.pop(chat_id, None)

    except Exception as e:
        logger.error(f"[BOT] Загальна помилка кроку PIN: {e}")
        await bot.send_message(message.chat.id, "⚠️ Системна помилка.")

async def set_commands():
    await bot.set_my_commands([
        BotCommand("start", "🔐 Авторизація в системі"),
        BotCommand("shout", "📢 Екстрене сповіщення в цех (тільки Керівництво)")
    ])

if __name__ == "__main__":
    logger.info("[BOT] Асинхронний бот запущений...")
    asyncio.run(set_commands())
    asyncio.run(bot.polling(non_stop=True, request_timeout=20))