# auth_bot.py
import asyncio
import html
import json
import os
import sys
from pathlib import Path

from dotenv import load_dotenv
from fastapi import HTTPException
from sqlalchemy import update
from sqlalchemy.future import select
from telebot.async_telebot import AsyncTeleBot
from telebot.types import BotCommand, InlineKeyboardButton, InlineKeyboardMarkup

# Add the project root to the import path
sys.path.append(str(Path(__file__).resolve().parent))

from core.logger import logger
from core.passwords import verify_and_upgrade_secret
from core.permissions import Permission
from core.redis_client import redis_client, redis_get_str
from core.role_registry import ensure_roles_fresh, password_2fa_roles
from core.security import permissions_for
from database.config import AsyncSessionLocal
from database.models import MaterialTransaction, Shift, Worker
from services.announce_service import speak_text
from services.auth_service import resolve_telegram_ticket
from services.foreman_service import confirm_session, deny_session
from services.role_service import workers_with_permission
from services.telegram_service import escape_html, public_button_url

# ==========================================
# ⚙️ INITIALISATION AND CONFIGURATION
# ==========================================
load_dotenv()
BOT_TOKEN = os.getenv("AUTH_BOT_TOKEN")
FRONTEND_URL = os.getenv("FRONTEND_URL", "http://192.168.0.109:3000")

if not BOT_TOKEN:
    logger.critical("[BOT] ФАТАЛЬНА ПОМИЛКА: Токен AUTH_BOT_TOKEN не знайдено в .env!")
    sys.exit(1)

bot = AsyncTeleBot(BOT_TOKEN)

# User state (in-memory store)
user_states: dict[int, dict] = {}

# Fire-and-forget tasks must be referenced until done: asyncio keeps only a weak
# reference, so an unreferenced task can be garbage-collected mid-flight and its
# exception silently lost.
_background_tasks: set[asyncio.Task] = set()


def _spawn_background(coro) -> None:
    task = asyncio.create_task(coro)
    _background_tasks.add(task)
    task.add_done_callback(_background_tasks.discard)


# ==========================================
# 0. EMERGENCY VOICE ANNOUNCEMENT (/shout)
# ==========================================
@bot.message_handler(commands=["shout"])
async def handle_shout(message):
    chat_id = message.chat.id
    text_to_shout = message.text.replace("/shout", "").strip()

    async with AsyncSessionLocal() as db:
        if not await _brigade_leader(db, chat_id):
            await bot.send_message(
                chat_id,
                "❌ <b>Відмова в доступі:</b> У вас немає прав для використання гучномовця заводу!",
                parse_mode="HTML",
            )
            return

    if not text_to_shout:
        await bot.send_message(
            chat_id,
            "⚠️ <b>Вкажіть текст повідомлення.</b>\nНаприклад:\n<code>/shout Усі бригадири, терміново збір на складі!</code>",
            parse_mode="HTML",
        )
        return

    await bot.send_message(
        chat_id,
        f"🔊 Відправлено на колонки заводу:\n<i>«{html.escape(text_to_shout)}»</i>",
        parse_mode="HTML",
    )

    # Synthesis and playback both block; speak_text puts each on a thread, so
    # what is spawned here is only the waiting. Its own session, because the
    # one above is closed by the time this runs.
    _spawn_background(_shout_to_the_floor(text_to_shout))


async def _shout_to_the_floor(text: str) -> None:
    async with AsyncSessionLocal() as db:
        await speak_text(db, text)


async def _brigade_leader(db, chat_id) -> Worker | None:
    """Who is speaking in this chat, if they run a brigade — otherwise None.

    By the right, not by the role code (audit 26.08.2026, finding M-8).
    `system_role not in ["sub_admin", "super_admin"]` is a hand-kept list in a
    system where the owner builds permission bundles at runtime: a bundle
    holding every right a foreman holds would be turned away, and a legacy
    holder of `sub_admin` stripped of every right would be let through.

    SUBMIT_REPORTS is «runs a brigade», which is who all three callers have
    always been for — the plant's loudspeaker, and both doors into an appeal
    against a shift report. It is held by exactly «Керівник» and «Бригадир»
    today, so no audience moves; widening or narrowing one is the owner's call,
    not a side effect of a repair.

    A separate process from the API, so it learns about new bundles through the
    cache TTL, exactly as the login handlers do.
    """
    await ensure_roles_fresh(db)
    res = await db.execute(select(Worker).where(Worker.tg_chat_id == str(chat_id)))
    worker: Worker | None = res.scalar_one_or_none()
    if not worker or Permission.SUBMIT_REPORTS not in permissions_for(worker):
        return None
    return worker


# One sentence for every door into the appeal stage. An appeal is broadcast to
# every foreman in the plant over somebody's name, and until 04.09.2026 a chat
# belonging to nobody could send one: the deep link opened the stage without
# asking who was typing, and the broadcast signed whatever came back
# «АПЕЛЯЦІЯ ВІД НЕВІДОМИЙ БРИГАДИР» (M2-19-8). The sentence names the repair,
# because the likeliest person to meet it is a foreman whose Telegram is not
# linked yet rather than a stranger.
_APPEAL_REFUSAL = (
    "❌ <b>Апеляцію може подати лише бригадир.</b>\n\n"
    "Якщо ви бригадир — спершу прив'яжіть Telegram до свого акаунта: "
    "натисніть /start і введіть табельний номер."
)


# ==========================================
# 1. COMMAND HANDLING (/start) AND APPEALS
# ==========================================
@bot.message_handler(commands=["start"])
async def handle_start(message):
    try:
        chat_id = message.chat.id
        args = message.text.split()

        # Deep-linking support for appeals.
        #
        # `shift_id` here is whatever followed «appeal_» in a /start the person
        # typed — not the number our own callback_data carries — and it is
        # kept in `user_states` and quoted again in the appeal that goes out to
        # every brigade leader. Escaped at both compositions, so a hand-written
        # /start cannot put markup into somebody else's private chat.
        #
        # The whole argument is hand-written, which is why the chat has to earn
        # the stage before it gets one. The branch is gated rather than deleted
        # — the link may be in circulation somewhere outside this repository,
        # and a foreman following one should meet a sentence, not silence.
        if len(args) > 1 and args[1].startswith("appeal_"):
            shift_id = args[1].split("_")[1]
            async with AsyncSessionLocal() as db:
                if not await _brigade_leader(db, chat_id):
                    await bot.send_message(chat_id, _APPEAL_REFUSAL, parse_mode="HTML")
                    return
            user_states[chat_id] = {"stage": "appeal", "shift_id": shift_id}
            await bot.send_message(
                chat_id,
                f"✍️ <b>Подання апеляції (Звіт #{escape_html(shift_id)})</b>\n\nНапишіть текст апеляції одним повідомленням нижче. Я перешлю його керівництву для вирішення конфлікту:",
                parse_mode="HTML",
            )
            return

        # The one-tap link from the login screen. The person typed a phone
        # number there, so the payroll number the next step would ask for is
        # already known to the server and does not have to be known to them.
        if len(args) > 1 and args[1].startswith("lnk_"):
            await _open_login_link(chat_id, args[1][4:])
            return

        await _ask_for_payroll_number(chat_id)
    except Exception as e:
        logger.error(f"[BOT] Помилка ініціалізації /start: {e}")
        await bot.send_message(message.chat.id, "⚠️ Системна помилка. Спробуйте пізніше.")


async def _ask_for_payroll_number(chat_id):
    """The ordinary opening move, and the fallback for a link that led nowhere."""
    user_states[chat_id] = {"stage": "id", "attempts": 0}
    await bot.send_message(
        chat_id,
        "🔒 <b>Вітаємо в системі Prometheya!</b>\n\nВведіть ваш табельний номер (ID):",
        parse_mode="HTML",
    )


async def _open_login_link(chat_id, ticket):
    """Redeem a `?start=lnk_…` ticket minted by the web login screen.

    A worker is bound here and now: the ticket is only ever issued to somebody
    who scanned the tablet QR on the plant LAN, which is the whole of a
    worker's credential everywhere else in this system, so there is nothing
    left for them to prove to the bot.

    Management is NOT. Their ticket saves them typing a payroll number and
    nothing else — the password step below still happens, exactly as it would
    after «/start 007». A manager's phone number is in every workers export,
    and a second factor that binds itself to whoever follows a link built from
    one is not a second factor.

    A ticket that has expired, been spent, or never existed drops through to
    the ordinary prompt. That is also what a link minted for a contact
    belonging to nobody does — the login screen issues one either way, so that
    a button appearing on screen never answers «that person works here».
    """
    worker_id = await resolve_telegram_ticket(ticket)
    if worker_id is None:
        await _ask_for_payroll_number(chat_id)
        return

    async with AsyncSessionLocal() as db:
        # A separate process from the API: it learns about new permission
        # bundles through the cache TTL, exactly as process_id_step does.
        await ensure_roles_fresh(db)
        res = await db.execute(select(Worker).where(Worker.id == worker_id))
        worker = res.scalar_one_or_none()
        if not worker:
            await _ask_for_payroll_number(chat_id)
            return

        if worker.system_role in password_2fa_roles():
            if not worker.password_hash and not worker.pin_code:
                # Promoted, no password issued yet. Three inevitable wrong
                # guesses would lock the account of somebody who was never
                # given anything to type — the same trap process_id_step
                # refuses to walk them into.
                await bot.send_message(
                    chat_id,
                    "🔑 <b>Пароля ще немає.</b>\n\nВідкрийте сторінку входу, введіть свій "
                    "номер телефону й придумайте пароль — а тоді поверніться сюди.",
                    parse_mode="HTML",
                )
                return
            user_states[chat_id] = {
                "stage": "pin",
                "unique_code": worker.unique_code,
                "attempts": 0,
            }
            await bot.send_message(
                chat_id,
                "🔑 <b>Введіть ваш пароль:</b>",
                parse_mode="HTML",
            )
            return

        user_states.pop(chat_id, None)
        await _link_and_congratulate(db, worker, chat_id)


# ==========================================
# 2. INTERACTIVE BUTTONS (CALLBACKS)
# ==========================================
@bot.callback_query_handler(func=lambda call: call.data.startswith("reject_shift_"))
async def callback_reject_shift(call):
    """Only somebody who may reopen a day may press 'Reject report'.

    Which is «Керівник» and nobody else today, hence the alert text -- but the
    check below asks for the right rather than for the name.
    """
    try:
        shift_id = int(call.data.split("_")[2])
        admin_tg_id = str(call.message.chat.id)

        async with AsyncSessionLocal() as db:
            try:
                # By the right (audit 26.08.2026, M-8). Rejecting a submitted
                # report is the bot's twin of `POST /director/timesheet/{date}/
                # reopen`, which is gated on MANAGE_SYSTEM — and MANAGE_SYSTEM
                # is held by «Керівник» alone today, so the code this replaces
                # named the same one person. The difference is that a bundle
                # built next month is now included by holding the right rather
                # than by somebody remembering to edit this line.
                await ensure_roles_fresh(db)
                res_adm = await db.execute(select(Worker).where(Worker.tg_chat_id == admin_tg_id))
                candidate = res_adm.scalar_one_or_none()
                admin = (
                    candidate
                    if candidate is not None
                    and Permission.MANAGE_SYSTEM in permissions_for(candidate)
                    else None
                )

                if not admin:
                    await bot.answer_callback_query(
                        call.id,
                        "❌ Тільки Керівник може відхиляти звіт!",
                        show_alert=True,
                    )
                    return

                res_shift = await db.execute(select(Shift).where(Shift.id == shift_id))
                shift = res_shift.scalar_one_or_none()
                if not shift or shift.status != "closed":
                    await bot.answer_callback_query(
                        call.id,
                        "⚠️ Звіт вже оброблено, експортовано або не знайдено.",
                        show_alert=True,
                    )
                    return

                # Move the report's status back to draft
                shift.status = "draft"
                await db.commit()

                res_foreman = await db.execute(select(Worker).where(Worker.id == shift.foreman_id))
                foreman = res_foreman.scalar_one_or_none()

                # Edit the message, removing the button.
                #
                # `original_text` is Telegram's own HTML for the message it
                # already accepted, so it is markup and must NOT be escaped.
                # The name appended to it is the opposite: somebody typed it,
                # and a «<» in it would make this edit 400 and leave the
                # «Відхилити» button live under a report already in drafts.
                original_text = (
                    call.message.html_text if call.message.html_text else call.message.text
                )
                await bot.edit_message_text(
                    chat_id=call.message.chat.id,
                    message_id=call.message.message_id,
                    text=original_text + f"\n\n❌ <b>ВІДХИЛЕНО: {escape_html(admin.full_name)}</b>",
                    parse_mode="HTML",
                )
                await bot.answer_callback_query(call.id, "✅ Звіт успішно повернуто в чернетки!")

                # Notify the report's author
                if foreman and foreman.tg_chat_id:
                    await bot.send_message(
                        foreman.tg_chat_id,
                        f"⚠️ <b>УВАГА!</b>\n\nКерівництво (<b>{escape_html(admin.full_name)}</b>) відхилило ваш звіт за сьогодні!\nВін знову переведений у статус <b>Чернетка</b>. Будь ласка, виправте дані у Панелі Бригадира.",
                        parse_mode="HTML",
                    )
            except Exception as db_e:
                await db.rollback()
                logger.error(f"[BOT] Помилка БД при відхиленні звіту: {db_e}")
                await bot.answer_callback_query(call.id, "⚠️ Помилка бази даних.", show_alert=True)

    except Exception as e:
        logger.error(f"[BOT] Помилка відхилення звіту: {e}")
        await bot.answer_callback_query(call.id, "⚠️ Виникла непередбачувана помилка.")


@bot.callback_query_handler(func=lambda call: call.data.startswith("appeal_"))
async def callback_appeal(call):
    """The foreman pressed 'Submit appeal' under a complaint message.

    The message this button hangs under was sent to one particular chat, so the
    press is nearly always the person it was meant for. Nearly is not a check:
    the same gate process_appeal_step applies to the broadcast is applied here
    too, so nobody is invited to type an appeal that would then be refused.
    """
    shift_id = call.data.split("_")[1]
    chat_id = call.message.chat.id

    async with AsyncSessionLocal() as db:
        if not await _brigade_leader(db, chat_id):
            await bot.answer_callback_query(
                call.id, "❌ Апеляцію може подати лише бригадир.", show_alert=True
            )
            return

    # Remove the button so it cannot be pressed twice
    await bot.edit_message_reply_markup(chat_id, call.message.message_id, reply_markup=None)

    user_states[chat_id] = {"stage": "appeal", "shift_id": shift_id}
    await bot.send_message(
        chat_id,
        f"✍️ <b>Подання апеляції (Звіт #{escape_html(shift_id)})</b>\n\nНапишіть текст апеляції одним повідомленням нижче. Я перешлю його керівництву:",
        parse_mode="HTML",
    )
    await bot.answer_callback_query(call.id)


async def _foreign_2fa_press(confirm_token: str, chat_id: int) -> str | None:
    """A Ukrainian refusal if this chat does not own the login request, else None.

    The HTTP confirm route trusts the token's secrecy alone; here we can do
    better for free. The token was delivered to exactly one chat, so a press
    arriving from any other chat means the message was forwarded and must
    change nothing.

    A token that cannot be resolved is deliberately let through: the message
    for that case («час підтвердження минув») belongs to confirm_session /
    deny_session, and answering it here would tell a stranger whether a token
    is live.
    """
    poll_token = await redis_get_str(f"auth_confirm:{confirm_token}")
    if not poll_token:
        return None

    data = await redis_client.get(f"auth_session:{poll_token}")
    if not data:
        return None

    foreman_id = json.loads(data).get("foreman_id")
    async with AsyncSessionLocal() as db:
        res = await db.execute(select(Worker).where(Worker.id == foreman_id))
        worker = res.scalar_one_or_none()

    if not worker or worker.tg_chat_id != str(chat_id):
        return "❌ Цей запит на вхід належить іншому акаунту."
    return None


@bot.callback_query_handler(func=lambda call: call.data.startswith("tg2fa_"))
async def callback_login_2fa(call):
    """The account owner answered the login request sent to their chat.

    The second factor is completed INSIDE Telegram. It used to be a URL button
    to /foreman-confirm, which made the login depend on FRONTEND_URL being a
    public address — see send_tg_confirmation. The web route still exists as a
    fallback; this is the path people actually use.
    """
    try:
        # maxsplit=2 matters: secrets.token_urlsafe emits [A-Za-z0-9_-], so the
        # token itself CONTAINS underscores. A bare split("_")[2] truncates it
        # at the first one and every confirmation answers «запит не знайдено».
        parts = call.data.split("_", 2)
        if len(parts) != 3 or parts[1] not in ("ok", "no"):
            await bot.answer_callback_query(call.id, "⚠️ Невідома дія.", show_alert=True)
            return

        approve = parts[1] == "ok"
        confirm_token = parts[2]

        refusal = await _foreign_2fa_press(confirm_token, call.message.chat.id)
        if refusal:
            logger.warning(f"[BOT] Чужий дотик до 2FA-кнопки з чату {call.message.chat.id}")
            await bot.answer_callback_query(call.id, refusal, show_alert=True)
            return

        try:
            if approve:
                await confirm_session(confirm_token)
            else:
                await deny_session(confirm_token)
        except HTTPException as e:
            await bot.answer_callback_query(call.id, f"⚠️ {e.detail}", show_alert=True)
            return

        stamp = "✅ <b>ВХІД ПІДТВЕРДЖЕНО</b>" if approve else "🚫 <b>ВХІД ВІДХИЛЕНО</b>"
        # Strip the keyboard so the same request cannot be answered twice, the
        # way callback_reject_shift does. Both tokens are single-use anyway;
        # this is what the person sees.
        try:
            original_text = call.message.html_text if call.message.html_text else call.message.text
            await bot.edit_message_text(
                chat_id=call.message.chat.id,
                message_id=call.message.message_id,
                text=f"{original_text}\n\n{stamp}",
                parse_mode="HTML",
            )
        except Exception as edit_e:
            # The decision is already recorded in Redis; a failed edit must not
            # turn a completed login into an error.
            logger.warning(f"[BOT] Рішення 2FA збережено, але повідомлення не оновилось: {edit_e}")

        await bot.answer_callback_query(
            call.id,
            "✅ Вхід підтверджено. Поверніться на сайт."
            if approve
            else "🚫 Спробу входу відхилено.",
        )

    except Exception as e:
        logger.error(f"[BOT] Помилка підтвердження входу: {e}")
        await bot.answer_callback_query(call.id, "⚠️ Виникла помилка.", show_alert=True)


@bot.callback_query_handler(func=lambda call: call.data.startswith("confirm_tx_"))
async def callback_confirm_tx(call):
    """The foreman pressed 'I received the material'"""
    try:
        tx_id = int(call.data.split("_")[2])

        async with AsyncSessionLocal() as db:
            res_tx = await db.execute(
                select(MaterialTransaction).where(MaterialTransaction.id == tx_id)
            )
            tx = res_tx.scalar_one_or_none()

            if not tx:
                await bot.answer_callback_query(
                    call.id, "⚠️ Транзакцію не знайдено.", show_alert=True
                )
                return

            # Stamp it in the database
            if not tx.comment or "[ПІДТВЕРДЖЕНО]" not in tx.comment:
                tx.comment = f"[ПІДТВЕРДЖЕНО] {tx.comment or ''}"
                await db.commit()

            # Edit the Telegram message (drop the button, add a tick)
            original_text = call.message.html_text if call.message.html_text else call.message.text
            await bot.edit_message_text(
                chat_id=call.message.chat.id,
                message_id=call.message.message_id,
                text=original_text + "\n\n✅ <b>ВИ ПІДТВЕРДИЛИ ОТРИМАННЯ!</b>",
                parse_mode="HTML",
            )
            await bot.answer_callback_query(call.id, "✅ Успішно підтверджено!")

    except Exception as e:
        logger.error(f"[BOT] Помилка підтвердження складу: {e}")
        await bot.answer_callback_query(call.id, "⚠️ Виникла помилка.")


# ==========================================
# 3. REGISTRATION AND APPEAL STEPS
# ==========================================
async def process_appeal_step(message):
    try:
        chat_id = message.chat.id
        state = user_states.get(chat_id)

        if not state or state.get("stage") != "appeal":
            return

        shift_id = state["shift_id"]
        appeal_text = html.escape(message.text)

        async with AsyncSessionLocal() as db:
            # The last gate before the broadcast, and the one that matters:
            # both doors into the `appeal` stage are gated now, so arriving
            # here as nobody means either that the chat lost the right while
            # the person was typing, or that a third door was added without
            # one. What goes out is a message to every foreman in the plant
            # over somebody's name — until 04.09.2026 over the name «Невідомий
            # бригадир», which is what an unresolved chat used to be given
            # (M2-19-8).
            sender = await _brigade_leader(db, chat_id)
            if sender is None:
                logger.warning(f"[BOT] Апеляція з чату {chat_id} без прав бригадира — відхилено")
                await bot.send_message(chat_id, _APPEAL_REFUSAL, parse_mode="HTML")
                user_states.pop(chat_id, None)
                return
            sender_name = sender.full_name

            # By the right (audit 26.08.2026, M-8 and M-7 — this one is both:
            # a hand-kept recipient list, and one that never filtered
            # `archived_at`, so an appeal was posted to people who had left).
            # SUBMIT_REPORTS is «runs a brigade», the same audience the pair of
            # codes named, and `workers_with_permission` brings the three
            # filters every other recipient list already has.
            admins = [
                admin
                for admin in await workers_with_permission(db, Permission.SUBMIT_REPORTS)
                if admin.tg_chat_id != str(chat_id)
            ]

            for admin in admins:
                admin_chat_id = admin.tg_chat_id
                if admin_chat_id is None:  # already excluded by the query
                    continue
                try:
                    await bot.send_message(
                        admin_chat_id,
                        f"⚖️ <b>АПЕЛЯЦІЯ ВІД {html.escape(sender_name.upper())} "
                        f"(Звіт #{escape_html(shift_id)})</b>\n\n"
                        f"💬 <i>«{appeal_text}»</i>\n\n"
                        f"Будь ласка, узгодьте дані та внесіть виправлення в панелі.",
                        parse_mode="HTML",
                    )
                except Exception as e:
                    logger.warning(f"[BOT] Не вдалося відправити апеляцію адміну {admin.id}: {e}")

        await bot.send_message(chat_id, "✅ Вашу апеляцію успішно надіслано керівництву!")
        user_states.pop(chat_id, None)
    except Exception as e:
        logger.error(f"[BOT] Помилка відправки апеляції: {e}")
        await bot.send_message(message.chat.id, "⚠️ Помилка обробки апеляції.")


async def _register_failed_attempt(chat_id, state, retry_text, final_text, parse_mode=None):
    """Count a failed try; the third one resets the dialog instead of retrying.

    `retry_text` may carry an `{attempts}` placeholder — it is formatted after
    the increment, so the number shown is the attempt just spent. The pending
    stage stays in `user_states`, so the router keeps sending replies here.
    """
    state["attempts"] += 1
    if state["attempts"] >= 3:
        await bot.send_message(chat_id, final_text, parse_mode=parse_mode)
        user_states.pop(chat_id, None)
    else:
        user_states[chat_id] = state
        await bot.send_message(
            chat_id, retry_text.format(attempts=state["attempts"]), parse_mode=parse_mode
        )


# Brute-force protection shared with the web login: these are the very keys
# services/foreman_service.py writes, so the budget belongs to the ACCOUNT and
# a fresh Telegram chat does not buy a new one. The bot used to count attempts
# in the in-process user_states dict — which /start resets, and the failure
# message literally told the person to press /start. Unlimited PIN guesses
# against sequential payroll numbers, with tg_chat_id moving to the guesser's
# chat as the prize: their takeover completed AND the real owner locked out.
_LOCKOUT_SECONDS = 900
_MAX_PIN_FAILS = 3


async def _account_is_locked(worker_id) -> bool:
    return bool(await redis_client.get(f"lockout:{worker_id}"))


async def _register_pin_failure(worker) -> int:
    """Count a wrong PIN against the account; returns the failure count.

    At the limit the account is locked for 15 minutes and, if it already has a
    Telegram channel, its real owner is told — the guessing happens in someone
    else's chat, so this is the only warning they would ever get.
    """
    fails_key = f"fails:{worker.id}"
    fails = await redis_client.incr(fails_key)
    if fails == 1:
        await redis_client.expire(fails_key, _LOCKOUT_SECONDS)

    if fails < _MAX_PIN_FAILS:
        return fails

    await redis_client.setex(f"lockout:{worker.id}", _LOCKOUT_SECONDS, "1")
    await redis_client.delete(fails_key)

    if worker.tg_chat_id:
        try:
            await bot.send_message(
                worker.tg_chat_id,
                "⚠️ <b>КРИТИЧНА УВАГА!</b>\n\nХтось тричі ввів невірний PIN-код "
                "до вашого акаунта в боті.\nВхід <b>заблоковано на 15 хвилин</b>.",
                parse_mode="HTML",
            )
        except Exception as e:
            logger.warning(f"[BOT] Не вдалося попередити власника акаунта {worker.id}: {e}")
    return fails


async def process_id_step(message):
    try:
        chat_id = message.chat.id
        unique_code = message.text.strip()

        state = user_states.get(chat_id, {"stage": "id", "attempts": 0})

        # One answer for «no such number» and «not a management account».
        # Telling them apart turned sequential payroll numbers into a directory
        # of every manager, and the payroll numbers are 001, 002, 003…
        unknown_retry = (
            "❌ Цей номер не підходить для входу в бот.\n"
            "Спробуйте ще раз (спроба {attempts}/3). Введіть ID:"
        )
        unknown_final = "❌ Ви вичерпали 3 спроби. Натисніть /start, щоб почати спочатку."

        async with AsyncSessionLocal() as db:
            res_w = await db.execute(select(Worker).where(Worker.unique_code == unique_code))
            worker = res_w.scalar_one_or_none()

            # Everyone whose login NEEDS the second factor must be able to link
            # it. This list used to be three hardcoded roles, which locked out
            # directors, HR and seniors: send_message auto-unlinks tg_chat_id
            # on a Telegram 403, and the bot then refused to re-link them —
            # a dead end only a manual database edit could undo.
            # A separate process: it never sees the API's writes, so it
            # catches up on the bundle list through the cache TTL.
            await ensure_roles_fresh(db)
            if not worker or worker.system_role not in password_2fa_roles():
                await _register_failed_attempt(chat_id, state, unknown_retry, unknown_final)
                return

            # An account with no credential at all — somebody just promoted
            # into a password role, before their director issued them one. It
            # gets the SAME generic answer as «not a management account», and
            # deliberately so: a distinguishable reply here would tell anyone
            # walking the sequential payroll numbers which of them are
            # management, which is the whole reason the two cases share one
            # message. What matters is what does NOT happen — the dialog never
            # reaches the `pin` stage, so three inevitable wrong guesses can no
            # longer lock an account whose owner was never given anything to
            # type. The honest explanation lives on the web login screen, which
            # is where their director sends them (process_auth_request).
            if not worker.password_hash and not worker.pin_code:
                await _register_failed_attempt(chat_id, state, unknown_retry, unknown_final)
                return

            user_states[chat_id] = {"stage": "pin", "unique_code": unique_code, "attempts": 0}
            await bot.send_message(
                chat_id, "🔑 <b>Тепер введіть ваш 4-значний PIN-код:</b>", parse_mode="HTML"
            )

    except Exception as e:
        logger.error(f"[BOT] Помилка БД при перевірці ID: {e}")


async def _link_and_congratulate(db, worker, chat_id):
    """Bind this chat as the account's 2FA channel and confirm it to the user."""
    # Moving the second factor to a different chat is exactly what an account
    # takeover looks like, and it is silent: the old chat simply stops getting
    # login requests. Whoever holds the account now hears about it. The PIN was
    # already correct at this point, so this is a notification, not a gate.
    previous_chat = worker.tg_chat_id
    if previous_chat and previous_chat != str(chat_id):
        try:
            await bot.send_message(
                previous_chat,
                "⚠️ <b>УВАГА!</b>\n\nВаш акаунт щойно прив'язали до ІНШОГО Telegram-чату.\n"
                "Тепер підтвердження входу приходитимуть туди.\n\n"
                "Якщо це були не ви — негайно повідомте керівництво та змініть PIN-код.",
                parse_mode="HTML",
            )
        except Exception as e:
            logger.warning(f"[BOT] Не вдалося попередити попередній чат {previous_chat}: {e}")

    # One chat backs exactly one account: every handler that resolves the
    # sender does it by tg_chat_id with scalar_one_or_none, so leaving the
    # same chat on a second row would crash them all. A re-link moves the
    # chat onto the account being linked.
    await db.execute(
        update(Worker)
        .where(Worker.tg_chat_id == str(chat_id), Worker.id != worker.id)
        .values(tg_chat_id=None)
    )
    worker.tg_chat_id = str(chat_id)
    await db.commit()

    role_disp = worker.specialization if worker.specialization else worker.system_role
    text = (
        f"✅ <b>Успішно прив'язано!</b>\n\n"
        f"👤 <b>Користувач:</b> {html.escape(worker.full_name)}\n"
        f"🪪 <b>ID:</b> {worker.unique_code}\n"
        f"🛠 <b>Посада:</b> {html.escape(role_disp)}\n\n"
        f"🛡 Ваш Telegram успішно підключено до системи 2FA."
    )

    # The link above is already saved; the congratulation is decoration.
    # Telegram validates inline-button URLs and refuses non-public ones
    # (BUTTON_URL_INVALID when FRONTEND_URL is a LAN address) — that must not
    # turn a successful link into «Системна помилка збереження даних». The
    # button is only offered when the address can pass; the try/except stays
    # as the last line of defence.
    site_url = public_button_url()
    try:
        markup = None
        if site_url:
            markup = InlineKeyboardMarkup()
            markup.add(InlineKeyboardButton(text="🌐 Повернутися на сайт", url=site_url))
        else:
            text += f"\n\n🌐 Сайт: <code>{html.escape(FRONTEND_URL)}</code>"
        await bot.send_message(chat_id, text, reply_markup=markup, parse_mode="HTML")
    except Exception as e:
        logger.error(f"[BOT] Прив'язку збережено, але привітання з кнопкою не пройшло: {e}")
        await bot.send_message(chat_id, text, parse_mode="HTML")


async def process_pin_step(message):
    try:
        chat_id = message.chat.id
        input_pin = message.text.strip()

        if chat_id not in user_states:
            await bot.send_message(
                chat_id, "⏳ Час очікування вичерпано. Натисніть /start для нової спроби."
            )
            return

        state = user_states[chat_id]
        unique_code = state["unique_code"]

        async with AsyncSessionLocal() as db:
            try:
                res_w = await db.execute(select(Worker).where(Worker.unique_code == unique_code))
                worker = res_w.scalar_one_or_none()

                if not worker:
                    await bot.send_message(
                        chat_id, "❌ Помилка синхронізації з БД. Спробуйте знову: /start"
                    )
                    user_states.pop(chat_id, None)
                    return

                # The lockout is the account's and lives in Redis, so pressing
                # /start does not clear it — that was the whole hole.
                if await _account_is_locked(worker.id):
                    await bot.send_message(
                        chat_id,
                        "🔒 <b>Акаунт заблоковано на 15 хвилин</b> через підбір PIN-коду.",
                        parse_mode="HTML",
                    )
                    user_states.pop(chat_id, None)
                    return

                # The check shared with the backend (core/passwords.py): bcrypt, and a
                # legacy pin_code value exactly once, with an immediate
                # rehash. This used to hold its own copy of the comparison
                # against unsalted SHA-256 and plaintext.
                if not await verify_and_upgrade_secret(db, worker, input_pin):
                    fails = await _register_pin_failure(worker)
                    if fails >= _MAX_PIN_FAILS:
                        await bot.send_message(
                            chat_id,
                            "❌ <b>Невірний PIN-код 3 рази!</b>\n\n"
                            "Акаунт заблоковано на 15 хвилин.",
                            parse_mode="HTML",
                        )
                        user_states.pop(chat_id, None)
                    else:
                        await bot.send_message(
                            chat_id,
                            f"❌ <b>Невірний PIN-код!</b>\nЗалишилось спроб: {_MAX_PIN_FAILS - fails}",
                            parse_mode="HTML",
                        )
                    return

                # A clean login clears the shared counter, exactly as the web
                # path does — otherwise two typos today plus one tomorrow
                # would lock a manager out of their own account.
                await redis_client.delete(f"fails:{worker.id}")
                await _link_and_congratulate(db, worker, chat_id)

            except Exception as db_e:
                await db.rollback()
                logger.error(f"[BOT] Помилка збереження PIN-коду в БД: {db_e}")
                await bot.send_message(
                    chat_id, "⚠️ Системна помилка збереження даних. Спробуйте пізніше."
                )

        user_states.pop(chat_id, None)

    except Exception as e:
        logger.error(f"[BOT] Загальна помилка кроку PIN: {e}")
        await bot.send_message(message.chat.id, "⚠️ Системна помилка.")


# Registered LAST on purpose: pyTelegramBotAPI walks handlers in registration
# order, so /start and /shout above keep winning even mid-dialog. This router
# exists because AsyncTeleBot has no register_next_step_handler (that is a
# sync-TeleBot feature) — every dialog step used to raise AttributeError, the
# person saw «Системна помилка», and no reply was ever handled: linking an
# account through the bot was impossible.
@bot.message_handler(content_types=["text"], func=lambda message: message.chat.id in user_states)
async def route_dialog_reply(message):
    stage = user_states.get(message.chat.id, {}).get("stage")
    if stage == "id":
        await process_id_step(message)
    elif stage == "pin":
        await process_pin_step(message)
    elif stage == "appeal":
        await process_appeal_step(message)


async def set_commands():
    await bot.set_my_commands(
        [
            BotCommand("start", "🔐 Авторизація в системі"),
            BotCommand("shout", "📢 Екстрене сповіщення в цех (тільки Керівництво)"),
        ]
    )


if __name__ == "__main__":
    logger.info("[BOT] Асинхронний бот запущений...")
    asyncio.run(set_commands())
    asyncio.run(bot.polling(non_stop=True, request_timeout=20))
