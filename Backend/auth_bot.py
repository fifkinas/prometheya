# auth_bot.py
import asyncio
import html
import json
import os
import sys
import time
from pathlib import Path

from dotenv import load_dotenv
from fastapi import HTTPException
from sqlalchemy import func, or_, update
from sqlalchemy.future import select
from telebot.async_telebot import AsyncTeleBot
from telebot.types import BotCommand, InlineKeyboardButton, InlineKeyboardMarkup

# Add the project root to the import path
sys.path.append(str(Path(__file__).resolve().parent))

from core import door_budget
from core.logger import logger
from core.passwords import burn_verification_time, verify_and_upgrade_secret
from core.permissions import Permission
from core.quarantine import QUARANTINE_BANNER, is_quarantined
from core.redis_client import redis_client, redis_get_str
from core.role_registry import ensure_roles_fresh, password_2fa_roles, role_label
from core.schemas import post_label
from core.security import permissions_for
from core.spec_registry import ensure_specs_fresh
from core.timeutils import now_kyiv
from database.config import AsyncSessionLocal
from database.models import MaterialTransaction, Shift, Worker
from services import home_login, telegram_binding, worker_devices
from services.announce_service import speak_text
from services.auth_service import resolve_telegram_ticket
from services.foreman_service import confirm_session, deny_session, undo_promotion_password
from services.foreman_warehouse import CONFIRMED_STAMP
from services.notification_prefs import filter_workers
from services.removed_numbers import resolve_typed_number
from services.role_service import workers_with_permission
from services.telegram_service import (
    escape_html,
    public_button_url,
    send_detached,
    tell_the_keepers_of_a_closed_bot_door,
)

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
    against a shift report. Who holds it is the owner's call and moves when he
    makes one: «Ж-1b» (05.09.2026) put «Керівник зміни» on the list, and that is
    the bundle joining the audience, not a repair quietly widening it.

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

        # «СК-51»: a locked chat hears its lock first and is asked nothing, and
        # a chat bound to a locked account hears the account's — the one chat
        # it may be said to without telling a stranger anything.
        if await _say_the_chat_lock(chat_id) or await _say_the_bound_accounts_lock(chat_id):
            return

        # The one-tap link: from the login screen for management, where the
        # person typed a phone number and the payroll number is already known to
        # the server, and from the cabinet for a worker («СК-32»).
        if len(args) > 1 and args[1].startswith("lnk_"):
            await _open_login_link(chat_id, args[1][4:])
            return

        await _ask_for_payroll_number(chat_id)
    except Exception as e:
        logger.error(f"[BOT] Помилка ініціалізації /start: {e}")
        await bot.send_message(message.chat.id, "⚠️ Системна помилка. Спробуйте пізніше.")


async def _say_the_bound_accounts_lock(chat_id) -> bool:
    """At /start: the lock of the account this chat is bound to, if it has one.

    `first()`, not `scalar_one_or_none()`: `_bind_chat` keeps a chat on one
    account, but a /start must not die on a second row if one ever appears.
    """
    async with AsyncSessionLocal() as db:
        bound = (
            (await db.execute(select(Worker).where(Worker.tg_chat_id == str(chat_id))))
            .scalars()
            .first()
        )
    return await _say_the_account_lock(bound, chat_id)


async def _ask_for_payroll_number(chat_id):
    """The ordinary opening move, and the fallback for a link that led nowhere."""
    user_states[chat_id] = {"stage": "id", "attempts": 0}
    await bot.send_message(
        chat_id,
        "🔒 <b>Вітаємо в системі Prometheya!</b>\n\nВведіть ваш табельний номер (ID):",
        parse_mode="HTML",
    )


async def _open_login_link(chat_id, ticket):
    """Redeem a `?start=lnk_…` ticket.

    A plain worker is bound here and now, and only by a ticket minted in the
    cabinet («СК-32», `POST /auth/profile/telegram-link`): a signed-in session on
    a device proved today, so there is nothing left to prove to the bot. Until
    02.11.2026 `/auth/identify` minted one from a phone number and a live code,
    and a photo of a screen sent home was worth somebody's second factor.

    Management is NOT bound by any ticket. Theirs saves them typing a payroll
    number and nothing else — the password step below still happens, exactly as
    it would after «/start 007». A manager's phone number is in every workers
    export, and a second factor that binds itself to whoever follows a link
    built from one is not a second factor.

    A ticket that has expired, been spent or never existed drops through to the
    ordinary prompt, and so does a login-screen ticket on a plain worker's row.
    """
    link = await resolve_telegram_ticket(ticket)
    if link is None:
        await _ask_for_payroll_number(chat_id)
        return

    async with AsyncSessionLocal() as db:
        # A separate process from the API: it learns about new permission
        # bundles through the cache TTL, exactly as process_id_step does.
        await ensure_roles_fresh(db)
        res = await db.execute(select(Worker).where(Worker.id == link.worker_id))
        worker = res.scalar_one_or_none()
        if not worker or worker.archived_at is not None:
            await _ask_for_payroll_number(chat_id)
            return

        if worker.system_role in password_2fa_roles():
            # An account promoted but never issued a password used to be told
            # exactly that here, out loud. That is the same one bit
            # process_id_step refuses to hand out at the other door, arriving
            # by this one: a ticket is minted from a phone number, and a
            # manager's phone number is in every workers export. The dialog
            # goes to the password step either way now, and `real` carries the
            # verdict silently into process_pin_step — where an account that
            # has never had a password is still charged for nothing.
            real = bool(worker.password_hash or worker.pin_code)
            if real and await _say_the_account_lock(worker, chat_id):
                return
            user_states[chat_id] = {
                "stage": "pin",
                "unique_code": worker.unique_code,
                "attempts": 0,
                "real": real,
            }
            await bot.send_message(
                chat_id,
                "🔑 <b>Введіть ваш пароль:</b>",
                parse_mode="HTML",
            )
            return

        # A cabinet ticket names its phone («СК-35»). One that does not binds
        # nothing: the chat would have no phone to go with.
        if not link.from_cabinet or link.device_id is None:
            await _ask_for_payroll_number(chat_id)
            return

        user_states.pop(chat_id, None)
        await _link_and_congratulate(db, worker, chat_id, device_id=link.device_id)


# ==========================================
# 2. INTERACTIVE BUTTONS (CALLBACKS)
# ==========================================
@bot.callback_query_handler(func=lambda call: call.data.startswith("reject_shift_"))
async def callback_reject_shift(call):
    """Only somebody who may reopen a day may press 'Reject report'.

    Which is «Директор» and «Програміст» today, and the alert names the first
    of them because it is the one a foreman on the shop floor would go and
    find -- but the check below asks for the right rather than for the name.
    """
    try:
        shift_id = int(call.data.split("_")[2])
        admin_tg_id = str(call.message.chat.id)

        async with AsyncSessionLocal() as db:
            try:
                # By the right (audit 26.08.2026, M-8). Rejecting a submitted
                # report is the bot's twin of `POST /director/timesheet/{date}/
                # reopen`, which is gated on MANAGE_SYSTEM — and MANAGE_SYSTEM
                # is held by «Директор» and «Програміст» today, so the code
                # this replaces named the same people. The difference is that
                # a bundle built next month is now included by holding the
                # right rather than by somebody remembering to edit this line.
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
                        "❌ Тільки Директор може відхиляти звіт!",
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


@bot.callback_query_handler(func=lambda call: call.data.startswith("devc:"))
async def callback_device_request(call):
    """The person answered «Хтось входить у ваш кабінет з нового телефону» («СК-30»).

    `services/worker_devices.answer_from_chat` decides and says what to do; this
    only draws it. maxsplit=2: the request id is the rest of the payload.
    """
    try:
        parts = call.data.split(":", 2)
        if len(parts) != 3 or parts[1] not in worker_devices.CHAT_ACTIONS:
            await bot.answer_callback_query(call.id, "Невідома дія.", show_alert=True)
            return
        async with AsyncSessionLocal() as db:
            done = await worker_devices.answer_from_chat(
                db, parts[2], parts[1], str(call.message.chat.id)
            )
        try:
            if done.keyboard is not None:
                markup = InlineKeyboardMarkup()
                for row in done.keyboard:
                    markup.row(*[InlineKeyboardButton(text=t, callback_data=d) for t, d in row])
                await bot.edit_message_reply_markup(
                    chat_id=call.message.chat.id,
                    message_id=call.message.message_id,
                    reply_markup=markup,
                )
            elif done.stamp is not None:
                # Plain text, as it was sent. The keyboard goes with the edit, so
                # the same request cannot be pressed twice.
                await bot.edit_message_text(
                    chat_id=call.message.chat.id,
                    message_id=call.message.message_id,
                    text=f"{call.message.text}\n\n{done.stamp}",
                )
        except Exception as edit_e:
            # The answer is already recorded; a failed edit must not undo it.
            logger.warning(f"[BOT] Відповідь про телефон збережено, але не показано: {edit_e}")
        await bot.answer_callback_query(call.id, done.toast, show_alert=done.alert)
    except Exception as e:
        logger.error(f"[BOT] Помилка підтвердження телефону: {e}")
        await bot.answer_callback_query(call.id, "Виникла помилка.", show_alert=True)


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


_BINDING_STALE = "Запит застарів — нічого не змінилося."


def _pressed_by(call, chat: str) -> bool:
    """The chat holding the message and the person pressing are both this chat.

    A private chat's id is its user's id, and a callback's data is whatever the
    client sends, so a token alone says nothing about who pressed.
    """
    return str(call.message.chat.id) == chat and str(call.from_user.id) == chat


async def _stamp_the_message(call, stamp: str) -> None:
    """Strip the keyboard and say what happened. A failed edit undoes nothing."""
    try:
        original_text = call.message.html_text if call.message.html_text else call.message.text
        await bot.edit_message_text(
            chat_id=call.message.chat.id,
            message_id=call.message.message_id,
            text=f"{original_text}\n\n{stamp}",
            parse_mode="HTML",
        )
    except Exception as edit_e:
        logger.warning(f"[BOT] Рішення збережено, але повідомлення не оновилось: {edit_e}")


@bot.callback_query_handler(
    func=lambda call: call.data.startswith(telegram_binding.REBIND_CALLBACK)
)
async def callback_allow_rebind(call):
    """The bound chat said «Так»: the binding moves to the chat that asked («СК-32», F2)."""
    try:
        token = call.data.removeprefix(telegram_binding.REBIND_CALLBACK)
        request = await telegram_binding.read_rebind_request(token)
        if request is None:
            await bot.answer_callback_query(call.id, _BINDING_STALE, show_alert=True)
            return
        if not _pressed_by(call, request.old_chat):
            logger.warning(f"[BOT] Чужий дотик до кнопки прив'язки з чату {call.message.chat.id}")
            await bot.answer_callback_query(call.id, CONFIRM_NOT_YOURS, show_alert=True)
            return
        if not await telegram_binding.spend_rebind_request(token):
            await bot.answer_callback_query(call.id, _BINDING_STALE, show_alert=True)
            return

        async with AsyncSessionLocal() as db:
            await ensure_roles_fresh(db)
            res = await db.execute(select(Worker).where(Worker.id == request.worker_id))
            worker = res.scalar_one_or_none()
            # The chat that said «Так» has to be the one with the say right now:
            # a keeper's clear or a second request may have moved things on.
            still_bound = (
                worker is not None
                and worker.archived_at is None
                and await _chat_with_the_say(worker) == request.old_chat
            )
            if not still_bound or worker is None:
                await bot.answer_callback_query(call.id, _BINDING_STALE, show_alert=True)
                return
            if not await _bind_chat(db, worker, request.new_chat, device_id=request.device_id):
                await bot.answer_callback_query(call.id, _BINDING_STALE, show_alert=True)
                return

        await _stamp_the_message(call, "✅ <b>ДОЗВОЛЕНО</b>")
        await bot.answer_callback_query(call.id, "✅ Акаунт прив'язано до іншого Telegram.")
    except Exception as e:
        logger.error(f"[BOT] Помилка дозволу на прив'язку: {e}")
        await bot.answer_callback_query(call.id, "⚠️ Виникла помилка.", show_alert=True)


@bot.callback_query_handler(func=lambda call: call.data.startswith(telegram_binding.UNDO_CALLBACK))
async def callback_undo_promotion_password(call):
    """«Це не я» under the notice about a password set on the promotion screen («Х-4b»)."""
    try:
        token = call.data.removeprefix(telegram_binding.UNDO_CALLBACK)
        request = await telegram_binding.read_undo(token)
        if request is None:
            await bot.answer_callback_query(call.id, _BINDING_STALE, show_alert=True)
            return
        if not _pressed_by(call, request.chat):
            logger.warning(f"[BOT] Чужий дотик до «Це не я» з чату {call.message.chat.id}")
            await bot.answer_callback_query(call.id, CONFIRM_NOT_YOURS, show_alert=True)
            return
        if not await telegram_binding.spend_undo(token):
            await bot.answer_callback_query(call.id, _BINDING_STALE, show_alert=True)
            return

        async with AsyncSessionLocal() as db:
            undone = await undo_promotion_password(db, request.worker_id, request.chat)
        if not undone:
            await bot.answer_callback_query(call.id, _BINDING_STALE, show_alert=True)
            return
        await _stamp_the_message(call, "🚫 <b>ПАРОЛЬ ЗНЯТО</b>")
        await bot.answer_callback_query(call.id, "🚫 Пароль знято, Telegram прив'язано назад.")
    except Exception as e:
        logger.error(f"[BOT] Помилка відхилення пароля: {e}")
        await bot.answer_callback_query(call.id, "⚠️ Виникла помилка.", show_alert=True)


# «СК-45»: the door from home. The bot only draws; what a press means is
# `services/home_login.py`, which also checks the press against `tg_chat_id`.
HOME_STALE = "Запит застарів — нічого не змінилося."


def _home_presser(call) -> str | None:
    """The chat that holds the message, when the presser is that same chat; else None."""
    chat = str(call.message.chat.id)
    return chat if str(call.from_user.id) == chat else None


@bot.callback_query_handler(
    func=lambda call: call.data.startswith((home_login.CALLBACK_OK, home_login.CALLBACK_NO))
)
async def callback_home_login(call):
    """«Так, це я» / «Ні, це не я» under a login from home («СК-45», D6)."""
    try:
        approve = call.data.startswith(home_login.CALLBACK_OK)
        token = call.data.removeprefix(
            home_login.CALLBACK_OK if approve else home_login.CALLBACK_NO
        )
        async with AsyncSessionLocal() as db:
            outcome = await home_login.answer_home_press(db, token, _home_presser(call), approve)
        if outcome == "not_yours":
            logger.warning("[BOT] a home login button pressed from chat %s", call.message.chat.id)
            await bot.answer_callback_query(call.id, CONFIRM_NOT_YOURS, show_alert=True)
            return
        if outcome == "stale":
            await bot.answer_callback_query(call.id, HOME_STALE, show_alert=True)
            return
        if outcome == "approved":
            await _stamp_the_message(call, "<b>ВХІД ПІДТВЕРДЖЕНО</b>")
            await bot.answer_callback_query(call.id, "Вхід підтверджено. Поверніться на сайт.")
            return
        await _stamp_the_message(call, "<b>ВХІД ВІДХИЛЕНО, ПАРОЛЬ СКИНУТО</b>")
        await bot.answer_callback_query(call.id, "Спробу входу відхилено.")
        await bot.send_message(call.message.chat.id, home_login.BURNED_NOTICE)
    except Exception as e:
        logger.error("[BOT] home login press failed: %s", e)
        await bot.answer_callback_query(call.id, "Виникла помилка.", show_alert=True)


@bot.callback_query_handler(func=lambda call: call.data.startswith(home_login.CALLBACK_OFF))
async def callback_home_off(call):
    """«Вимкнути» under the notice that the door from home was switched on («СК-45», D5)."""
    try:
        token = call.data.removeprefix(home_login.CALLBACK_OFF)
        async with AsyncSessionLocal() as db:
            outcome = await home_login.switch_off_from_chat(db, token, _home_presser(call))
        if outcome == "not_yours":
            logger.warning("[BOT] a home switch-off pressed from chat %s", call.message.chat.id)
            await bot.answer_callback_query(call.id, CONFIRM_NOT_YOURS, show_alert=True)
            return
        if outcome == "stale":
            await bot.answer_callback_query(call.id, HOME_STALE, show_alert=True)
            return
        await _stamp_the_message(call, "<b>ВХІД З ДОМУ ВИМКНЕНО</b>")
        await bot.answer_callback_query(call.id, home_login.SWITCHED_OFF_NOTICE)
    except Exception as e:
        logger.error("[BOT] home switch-off press failed: %s", e)
        await bot.answer_callback_query(call.id, "Виникла помилка.", show_alert=True)


# The two sentences a press on a warehouse confirmation can be refused with.
# The stamp itself is `foreman_warehouse.CONFIRMED_STAMP`, which «Мої рухи» reads.
CONFIRM_NOT_YOURS = "Це підтвердження не для вас"
CONFIRM_ALREADY = "Вже підтверджено"


async def _confirm_presser(db, user_id) -> Worker | None:
    """The one live person whose Telegram pressed the button, or None.

    By `from_user`, not by the chat: the button can be pressed from wherever the
    message was forwarded to. Two live rows on one chat id answer None — an
    ambiguous presser confirms nothing.
    """
    found = (
        (
            await db.execute(
                select(Worker).where(
                    Worker.tg_chat_id == str(user_id), Worker.archived_at.is_(None)
                )
            )
        )
        .scalars()
        .all()
    )
    return found[0] if len(found) == 1 else None


def _may_confirm(presser: Worker, tx: MaterialTransaction) -> bool:
    """Who may stamp this row («Ж-4b» security amendment, 23.10.2026).

    Until then the button stamped any `confirm_tx_<id>` it was handed, and a
    callback's data is whatever the client sends: anybody holding one message
    from this bot could confirm every movement in the ledger.

    * A take or a return the foreman recorded about himself on the phone
      (`actor_id == counterparty_id`) is checked by somebody who may book the
      warehouse — and never by its own author.
    * The storekeeper's issue is confirmed by the person it was issued to,
      the one the message went to.

    Nothing else carries the button, so nothing else may be stamped.
    """
    if tx.actor_id is not None and tx.actor_id == tx.counterparty_id:
        return presser.id != tx.actor_id and Permission.MANAGE_WAREHOUSE in permissions_for(presser)
    return (
        tx.tx_type == "OUT"
        and tx.counterparty_id is not None
        and (tx.counterparty_id == presser.id)
    )


@bot.callback_query_handler(func=lambda call: call.data.startswith("confirm_tx_"))
async def callback_confirm_tx(call):
    """«Я отримав матеріал» / «Підтверджую» — stamped once, and only by its addressee."""
    try:
        tx_id = int(call.data.split("_")[2])

        async with AsyncSessionLocal() as db:
            await ensure_roles_fresh(db)
            presser = await _confirm_presser(db, call.from_user.id)
            tx = await db.get(MaterialTransaction, tx_id) if presser is not None else None

            if presser is not None and tx is None:
                await bot.answer_callback_query(
                    call.id, "⚠️ Транзакцію не знайдено.", show_alert=True
                )
                return
            if presser is None or tx is None or not _may_confirm(presser, tx):
                # A forged press is a security event: the data of a callback is
                # the client's to write, and the button names any id it likes.
                logger.warning(
                    f"[BOT] Refused a warehouse confirmation: Telegram user "
                    f"{call.from_user.id} (worker {presser.id if presser else 'none'}) "
                    f"pressed confirm_tx_{tx_id}"
                )
                await bot.answer_callback_query(call.id, CONFIRM_NOT_YOURS, show_alert=True)
                return

            # The storekeeper confirms somebody else's movement, not a receipt.
            phone_move = tx.actor_id is not None and tx.actor_id == tx.counterparty_id
            # In SQL, so two storekeepers pressing at once stamp it once.
            stamped = (
                await db.execute(
                    update(MaterialTransaction)
                    .where(
                        MaterialTransaction.id == tx_id,
                        or_(
                            MaterialTransaction.comment.is_(None),
                            func.strpos(MaterialTransaction.comment, CONFIRMED_STAMP) == 0,
                        ),
                    )
                    .values(
                        comment=CONFIRMED_STAMP
                        + " "
                        + func.coalesce(MaterialTransaction.comment, "")
                    )
                    .returning(MaterialTransaction.id)
                    .execution_options(synchronize_session=False)
                )
            ).scalar_one_or_none()
            if stamped is None:
                await bot.answer_callback_query(call.id, CONFIRM_ALREADY)
                return
            await db.commit()

            # Edit the Telegram message (drop the button, add a tick).
            done = "ВИ ПІДТВЕРДИЛИ ЦЕЙ РУХ" if phone_move else "ВИ ПІДТВЕРДИЛИ ОТРИМАННЯ!"
            original_text = call.message.html_text if call.message.html_text else call.message.text
            await bot.edit_message_text(
                chat_id=call.message.chat.id,
                message_id=call.message.message_id,
                text=original_text + f"\n\n✅ <b>{done}</b>",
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
            # over somebody's name — until 04.09.2026 that name could come out
            # as «Невідомий бригадир», which is what an unresolved chat used to
            # be given (M2-19-8).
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
            #
            # «К-N17» (12.09.2026): the right still says who MAY be told, and
            # the filter removes whoever asked not to be. This is the fan-out
            # the first audit missed — it goes out through telebot rather than
            # `telegram_service`, so a grep for `send_message(` never saw it —
            # and it is precisely the plant-wide noise a foreman was supposed
            # to be able to decline.
            admins = await filter_workers(
                db,
                "appeal",
                [
                    admin
                    for admin in await workers_with_permission(db, Permission.SUBMIT_REPORTS)
                    if admin.tg_chat_id != str(chat_id)
                ],
            )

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


# Brute-force protection, in two budgets.
#
# Every wrong secret typed in a chat is charged to THAT CHAT and, when the number
# names an account that has a password, to THE ACCOUNT as well — the very key
# services/foreman_service.py writes, so a manager's own two typos here plus one
# at the web login still add up to three.
#
# The history, because this has moved twice. It was charged to the account alone,
# after the bot counted attempts in the in-process user_states dict, which /start
# resets: unlimited guesses, with tg_chat_id moving to the guesser's chat as the
# prize. Then to the chat alone (04.09.2026, M2-19-2), so that a stranger's guesses
# could not lock the owner out and the lockout could not answer «is 007
# management?». That left a stranger three fresh guesses for every Telegram
# account they could get (02.11.2026 scan, F2), with the second factor as the
# prize. So both budgets now («СК-32»), and the oracle stays shut a different way:
# a stranger's chat never reads the lockout, it hears the ordinary wrong-secret
# answer even for the right password (process_pin_step).
#
# What it costs, stated plainly: three guesses from anywhere lock the owner's
# password for fifteen minutes. The owner is told by name when it happens.
_LOCKOUT_SECONDS = 900
_MAX_PIN_FAILS = 3

# «СК-51» (plan P-187 wave 1a). The chat's lock is said to that chat at /start
# and at every step, before anything is asked or checked, with the minute it
# ends: the chat is the one typing, so the sentence speaks about it and about
# no account. Until 09.12.2026 it came only after the secret was typed, said
# «через 15 хвилин» every time, and each look cost three messages.
_CHAT_LOCKED = (
    "Вхід із цього чату закрито до {t} через невдалі спроби. "
    "Зачекайте до цього часу — зараз я не перевіряю ні номер, ні пароль."
)
# The account's lock, said only to a chat the account knows — bound to it, or
# the chat a new password cleared and that keeps its say (`_known_chat`). Any
# other chat would read out of it that the number has a real account with a
# real password behind it, so it hears what it always heard.
_ACCOUNT_LOCKED = (
    "Вхід для вашого запису закрито до {t} через невдалі спроби. Зачекайте до цього часу."
)


async def _chat_lock_clock(chat_id) -> str | None:
    """When this chat's lock ends («15:47»), or None when the chat is not locked."""
    return await door_budget.lock_clock(f"lockout:chat:{chat_id}", _LOCKOUT_SECONDS)


async def _account_lock_clock(worker) -> str | None:
    """When the account's own lock in the bot ends, or None.

    The web login has its own budget since M2-21 (`core/door_budget.py`, per
    address), so this one is about the bot alone. Only a chat the account knows
    hears it said (`_known_chat`).
    """
    return await door_budget.lock_clock(f"lockout:{worker.id}", _LOCKOUT_SECONDS)


async def _known_chat(worker, chat_id) -> bool:
    """Whether this chat is the account's own: bound to it, or remembered as its previous chat."""
    if worker.tg_chat_id and worker.tg_chat_id == str(chat_id):
        return True
    return await telegram_binding.previous_chat(worker.id) == str(chat_id)


async def _say_the_chat_lock(chat_id) -> bool:
    """Say this chat's lock and end its dialog; False when the chat is not locked."""
    clock = await _chat_lock_clock(chat_id)
    if clock is None:
        return False
    user_states.pop(chat_id, None)
    await bot.send_message(chat_id, _CHAT_LOCKED.format(t=clock))
    return True


async def _say_the_account_lock(worker, chat_id) -> bool:
    """Say the account's lock to a chat the account knows and end its dialog; False otherwise."""
    if worker is None:
        return False
    clock = await _account_lock_clock(worker)
    if clock is None or not await _known_chat(worker, chat_id):
        return False
    user_states.pop(chat_id, None)
    await bot.send_message(chat_id, _ACCOUNT_LOCKED.format(t=clock))
    return True


async def _register_pin_failure(chat_id, worker) -> int:
    """Charge a wrong secret to this chat and the account; returns what the chat has spent.

    `worker` is None whenever the number typed cannot lead anywhere — unknown,
    a plain worker's, or an account still waiting for its first password. Those
    cost this chat exactly what a real miss costs it and cost nobody else
    anything, which is what makes all four cases read alike.
    """
    fails_key = f"fails:chat:{chat_id}"
    fails = await redis_client.incr(fails_key)
    if fails == 1:
        await redis_client.expire(fails_key, _LOCKOUT_SECONDS)

    if worker is not None:
        account_key = f"fails:{worker.id}"
        account_fails = await redis_client.incr(account_key)
        if account_fails == 1:
            await redis_client.expire(account_key, _LOCKOUT_SECONDS)
        if account_fails >= _MAX_PIN_FAILS:
            await redis_client.setex(f"lockout:{worker.id}", _LOCKOUT_SECONDS, "1")
            await redis_client.delete(account_key)
            await _warn_the_owner(worker, chat_id)

    if fails >= _MAX_PIN_FAILS:
        await redis_client.setex(f"lockout:chat:{chat_id}", _LOCKOUT_SECONDS, "1")
        await redis_client.delete(fails_key)

    return fails


async def _warn_the_owner(worker, chat_id) -> None:
    """Tell an account's own chat that somebody else has been guessing at it.

    The guessing happens in a stranger's chat, so this is the only warning its
    owner would ever get, and it has to explain the lockout they are about to
    meet. An account with no chat has nobody to warn, so the keepers hear of it
    (M2-21c): detached, because the stranger's reply must not wait on their
    messages and must read the same whichever number was typed.
    """
    if worker is None:
        return
    if not worker.tg_chat_id:
        send_detached(tell_the_keepers_of_a_closed_bot_door(worker.full_name))
        return
    if worker.tg_chat_id == str(chat_id):
        return
    try:
        await bot.send_message(
            worker.tg_chat_id,
            "⚠️ <b>КРИТИЧНА УВАГА!</b>\n\nХтось тричі ввів невірний пароль до вашого "
            "акаунта в боті з чужого чату.\n\nВхід за паролем у боті заблоковано на 15 хвилин. "
            "Якщо це були не ви, змініть пароль і повідомте керівництво.",
            parse_mode="HTML",
        )
    except Exception as e:
        logger.warning(f"[BOT] Не вдалося попередити власника акаунта {worker.id}: {e}")


async def _refuse_the_secret(chat_id, worker) -> None:
    """The one answer to a wrong secret, whoever it was aimed at.

    Both callers share it on purpose: the reply a real account's wrong password
    earns and the reply a number belonging to nobody earns have to be the same
    bytes, and the surest way to keep them the same is to have one of them.
    """
    fails = await _register_pin_failure(chat_id, worker)
    # The miss that closes a lock is answered with that lock at once («СК-51»):
    # the chat's own to any chat, the account's only to a chat the account
    # knows. A locked account from a known chat never gets this far, so a lock
    # found here was closed by this very miss.
    if fails >= _MAX_PIN_FAILS and await _say_the_chat_lock(chat_id):
        return
    if await _say_the_account_lock(worker, chat_id):
        return
    await bot.send_message(
        chat_id,
        f"❌ <b>Невірний пароль!</b>\nЗалишилось спроб: {max(_MAX_PIN_FAILS - fails, 1)}",
        parse_mode="HTML",
    )


async def process_id_step(message):
    try:
        chat_id = message.chat.id
        unique_code = message.text.strip()

        # Before the number is looked up («СК-51»): a locked chat is told so
        # and asked nothing more.
        if await _say_the_chat_lock(chat_id):
            return

        async with AsyncSessionLocal() as db:
            # A merged duplicate's number names the card that stayed («ДЛ-1b»);
            # the PIN step then reads that card by its own number.
            worker = await resolve_typed_number(db, unique_code)
            if worker is not None and worker.unique_code:
                unique_code = str(worker.unique_code)

            # Everyone whose login NEEDS the second factor must be able to link
            # it. This list used to be three hardcoded roles, which locked out
            # directors, HR and seniors: send_message auto-unlinks tg_chat_id
            # on a Telegram 403, and the bot then refused to re-link them —
            # a dead end only a manual database edit could undo.
            # A separate process: it never sees the API's writes, so it
            # catches up on the bundle list through the cache TTL.
            await ensure_roles_fresh(db)
            real = (
                worker is not None
                and worker.system_role in password_2fa_roles()
                and bool(worker.password_hash or worker.pin_code)
            )

        # A locked account is named here, before the password is asked for,
        # but only to a chat the account knows; every other chat goes on to the
        # prompt below exactly as it would for any number (M2-19-2).
        if real and await _say_the_account_lock(worker, chat_id):
            return

        # Every payroll number reaches the password step, and the three kinds
        # that cannot possibly get past it are told nothing here (04.09.2026
        # audit, M2-19-2). An unknown number, a plain worker's, and a manager
        # still awaiting a first password used to be refused on this line with
        # one shared sentence. The sentence was shared; the SHAPE of the dialog
        # was not — a fourth kind of number asked for a PIN instead of asking
        # for an ID again. Payroll numbers run 001, 002, 003, so walking them
        # answered «which of these are management» one message at a time.
        #
        # `real` carries the verdict silently to process_pin_step, which is the
        # one place a wrong secret is charged for. The guarantee that nothing
        # is ever charged to an account that has never had a password has not
        # moved — only the place it is kept.
        #
        # The cost, stated plainly: a plain worker who tries the bot now meets
        # a prompt they can never satisfy instead of being told so. The bot is
        # management's second factor; a worker signs in by scanning the tablet,
        # and there was never a way in for them through this door.
        user_states[chat_id] = {
            "stage": "pin",
            "unique_code": unique_code,
            "attempts": 0,
            "real": real,
        }
        # «СК-48b»: the step checks the account's password (`verify_and_upgrade_secret`);
        # asking for a «4-значний PIN-код» sent a manager to guess digits into a lockout.
        await bot.send_message(chat_id, "🔑 <b>Тепер введіть ваш пароль:</b>", parse_mode="HTML")

    except Exception as e:
        logger.error(f"[BOT] Помилка БД при перевірці ID: {e}")


_PHONE_NO_LONGER_TRUSTED = (
    "⚠️ <b>Прив'язка не змінилась.</b>\n\n"
    "Телефон, з якого відкрито це посилання, більше не підтверджений. Увійдіть у кабінет "
    "і натисніть «Підключити Telegram» ще раз."
)


async def _chat_with_the_say(worker) -> str | None:
    """Whose agreement a move of this binding needs: the bound chat, or the one a
    promotion cleared and that keeps its say for a while («СК-32», `telegram_binding`)."""
    return worker.tg_chat_id or await telegram_binding.previous_chat(worker.id)


async def _link_and_congratulate(db, worker, chat_id, device_id: int | None = None):
    """Bind this chat as the account's 2FA channel, or ask the chat that holds it.

    A password or a cabinet link never moves a binding by itself («СК-32», F2):
    moving the second factor to a different chat is exactly what an account
    takeover looks like. The bound chat gets a single-use «Так», and the chat
    asking waits. A lost phone is the dossier's clear.

    `device_id` is the phone a cabinet link was minted on, and None from a password.
    """
    holder = await _chat_with_the_say(worker)
    if holder and holder != str(chat_id):
        await _ask_the_bound_chat(worker, holder, chat_id, device_id)
        return
    await _bind_chat(db, worker, chat_id, device_id=device_id)


async def _ask_the_bound_chat(
    worker, old_chat: str, new_chat, device_id: int | None = None
) -> None:
    """The question to the chat that holds the binding, and the answer to the one asking."""
    token = await telegram_binding.open_rebind_request(
        worker.id, str(new_chat), old_chat, device_id
    )
    markup = InlineKeyboardMarkup()
    markup.add(
        InlineKeyboardButton(text="Так", callback_data=f"{telegram_binding.REBIND_CALLBACK}{token}")
    )
    try:
        await bot.send_message(
            old_chat,
            f"⚠️ <b>{telegram_binding.REBIND_QUESTION}</b>\n\n"
            "Запит діє 10 хвилин. Якщо це не ви — нічого не натискайте, змініть пароль "
            "і повідомте керівництво.",
            reply_markup=markup,
            parse_mode="HTML",
        )
    except Exception as e:
        logger.warning(f"[BOT] Не вдалося запитати чат {old_chat}: {e}")
        await telegram_binding.spend_rebind_request(token)
        await bot.send_message(
            new_chat,
            "⚠️ <b>Прив'язка не змінилась.</b>\n\n"
            "Цей акаунт уже прив'язаний до іншого Telegram, і той чат не відповідає.\n"
            f"{telegram_binding.ASK_A_KEEPER}",
            parse_mode="HTML",
        )
        return
    await bot.send_message(
        new_chat,
        "⏳ <b>Цей акаунт уже прив'язаний до іншого Telegram.</b>\n\n"
        "Туди надіслано запит: прив'язка зміниться, лише коли в тому чаті натиснуть «Так» "
        "(10 хвилин).\n"
        f"{telegram_binding.ASK_A_KEEPER}",
        parse_mode="HTML",
    )


async def _bind_chat(db, worker, chat_id, device_id: int | None = None) -> bool:
    """Write the binding and confirm it to the chat; False when the phone is gone.

    The chat remembers the phone whose link bound it («СК-35»). That phone is
    locked first and the worker's row second, the order `_settle_chat` takes
    them in, so a bind and a forget of the same phone cannot both win: either the
    forget sees the bound phone and drops the chat, or this sees a revoked phone.
    """
    if device_id is not None and not await worker_devices.hold_live_phone(db, worker.id, device_id):
        await db.rollback()
        await bot.send_message(chat_id, _PHONE_NO_LONGER_TRUSTED, parse_mode="HTML")
        return False

    # One chat backs exactly one account: every handler that resolves the
    # sender does it by tg_chat_id with scalar_one_or_none, so leaving the
    # same chat on a second row would crash them all. A re-link moves the
    # chat onto the account being linked.
    await db.execute(
        update(Worker)
        .where(Worker.tg_chat_id == str(chat_id), Worker.id != worker.id)
        .values(tg_chat_id=None, tg_bound_device_id=None)
    )
    if worker.tg_chat_id != str(chat_id):
        # A chat that becomes this account's ends every older home password
        # and session, even when the same id comes back after a clear.
        worker.tg_bound_at = now_kyiv()
    worker.tg_chat_id = str(chat_id)
    worker.tg_bound_device_id = device_id
    await db.commit()
    await telegram_binding.forget_previous_chat(worker.id)

    # Both caches through their TTL helpers, because this is a separate
    # process from the API and never sees its writes: a post added this
    # morning, or the bundle «Ж-1b» renamed, would otherwise be named from a
    # snapshot taken before it.
    await ensure_roles_fresh(db)
    await ensure_specs_fresh(db)
    # The post as the plant writes it, through the two helpers every other
    # screen already answers this with. The line used to print whichever column
    # was filled in, raw: a manager whose job title is a legacy code read
    # «shift_supervisor» under «Посада», and somebody with no post at all read
    # their bundle code — `hr`, `senior`, and since D1 `post_31` as well. It is
    # the only message the bot ever sends about who the person is.
    role_disp = (
        post_label(worker.specialization)
        if worker.specialization
        else role_label(worker.system_role)
    )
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
    return True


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

        # This chat's own budget, and it survives /start — a chat id does not
        # change when somebody presses it, which is what the in-process counter
        # this replaced could never say. Nothing is counted inside the lock.
        if await _say_the_chat_lock(chat_id):
            return

        async with AsyncSessionLocal() as db:
            try:
                # `real` was decided at the door (process_id_step or
                # _open_login_link) and is not re-derived here: a number that
                # can lead nowhere is never looked up, so nothing about it is
                # read, written or counted. A director who issues the password
                # while this dialog is open changes nothing until the person
                # starts again — which is what they would do anyway.
                worker = None
                if state.get("real", True):
                    res_w = await db.execute(
                        select(Worker).where(Worker.unique_code == unique_code)
                    )
                    worker = res_w.scalar_one_or_none()

                # The account's own budget, said aloud only in a chat the
                # account knows — see _known_chat for why never in anyone
                # else's. Nothing is checked or counted there.
                if await _say_the_account_lock(worker, chat_id):
                    return
                locked = worker is not None and await _account_lock_clock(worker) is not None

                # In anybody else's chat a locked account takes no guess at all,
                # the right password included, and the answer is the ordinary
                # wrong-secret one: fresh chats buy no fresh guesses («СК-32»).
                if worker is None or locked:
                    # Nothing to check against — and «nothing to check against»
                    # has to cost what a check costs. bcrypt is a quarter of a
                    # second, so identical wording arriving instantly is the
                    # same one bit, read off a stopwatch instead of a screen.
                    #
                    # A row that vanished mid-dialog lands here too, and gets
                    # the ordinary wrong-secret answer rather than the
                    # «Помилка синхронізації з БД» it used to earn. That reply
                    # was a fourth distinguishable one, and an account deleted
                    # between two messages is not something the person typing
                    # can do anything about.
                    burn_verification_time(input_pin)
                    await _refuse_the_secret(chat_id, None)
                    return

                # `locked` above already sent every locked account away.
                #
                # The check shared with the backend (core/passwords.py): bcrypt, and a
                # legacy pin_code value exactly once, with an immediate
                # rehash. This used to hold its own copy of the comparison
                # against unsalted SHA-256 and plaintext.
                if not await verify_and_upgrade_secret(db, worker, input_pin):
                    await _refuse_the_secret(chat_id, worker)
                    return

                # A clean login clears both counters, and the account one for
                # the same reason the web path clears it — otherwise two typos
                # today plus one tomorrow would lock a manager out of their own
                # account.
                await redis_client.delete(f"fails:{worker.id}", f"fails:chat:{chat_id}")
                await _link_and_congratulate(db, worker, chat_id)

            except Exception as db_e:
                await db.rollback()
                logger.error(f"[BOT] Password step failed (database or Telegram): {db_e}")
                await bot.send_message(
                    chat_id, "⚠️ Системна помилка збереження даних. Спробуйте пізніше."
                )

        user_states.pop(chat_id, None)

    except Exception as e:
        logger.error(f"[BOT] Password step failed outside its session: {e}")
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


def _stay_dormant() -> None:
    """Hold the process without touching Telegram, for as long as it lives.

    Not an exit: the compose service restarts whatever exits, so an exit would
    be a restart loop writing the same CRITICAL line every second.
    """
    while True:
        time.sleep(3600)


# Telegram holds an idle getUpdates open for LONG_POLL_SECONDS; the client must
# wait longer than that. With both at 20 every quiet poll was cut at the second
# Telegram answered — about 21 TimeoutErrors an hour in the bot's log on
# 06.10.2026. No update was lost (the offset moves only on an answer), but the
# noise hid real failures.
LONG_POLL_SECONDS = 20
POLL_REQUEST_TIMEOUT_SECONDS = LONG_POLL_SECONDS + 10


def run() -> None:
    if is_quarantined():
        # «И-2a» (core/quarantine.py): a second poller on the plant's token
        # steals the plant's own updates, and its logins start failing at
        # random. The standby never starts this service; this is the floor
        # under a laptop that starts everything with the plant's `.env`.
        logger.critical(f"[BOT] {QUARANTINE_BANNER} — бот не опитує Telegram.")
        _stay_dormant()
        return
    logger.info("[BOT] Асинхронний бот запущений...")
    asyncio.run(set_commands())
    asyncio.run(
        bot.polling(
            non_stop=True,
            timeout=LONG_POLL_SECONDS,
            request_timeout=POLL_REQUEST_TIMEOUT_SECONDS,
        )
    )


if __name__ == "__main__":
    run()
