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

from core.logger import logger
from core.permissions import Permission
from core.quarantine import QUARANTINE_BANNER, is_quarantined
from core.redis_client import redis_client, redis_get_str
from core.role_registry import ensure_roles_fresh, password_2fa_roles, role_label
from core.schemas import post_label
from core.security import permissions_for
from core.spec_registry import ensure_specs_fresh
from core.timeutils import now_kyiv
from database.config import AsyncSessionLocal
from database.models import AdminActionLog, MaterialTransaction, Shift, Worker
from services import home_login, power_watch, telegram_binding, worker_devices, worker_journal
from services.announce_service import speak_text
from services.auth_service import resolve_telegram_ticket
from services.foreman_service import (
    approve_bound_sign_in,
    confirm_session,
    deny_session,
    undo_promotion_password,
)
from services.foreman_warehouse import CONFIRMED_STAMP
from services.notification_prefs import filter_workers
from services.role_service import workers_with_permission
from services.telegram_service import (
    escape_html,
    public_button_url,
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
    "Якщо ви бригадир - спершу підключіть Telegram: увійдіть на сайті "
    "зі своїм номером і паролем, сайт дасть кнопку."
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

        # Any other /start ends a half-typed appeal: the next text is not one.
        user_states.pop(chat_id, None)

        # «СК-53»: the site's button for a management account whose password
        # the door has just checked. The bot asks nothing: the ticket is the proof.
        if len(args) > 1 and args[1].startswith(telegram_binding.BIND_START_PREFIX):
            await _redeem_bind_ticket(
                message, args[1].removeprefix(telegram_binding.BIND_START_PREFIX)
            )
            return

        # The cabinet's one-tap link for a worker («СК-32»).
        if len(args) > 1 and args[1].startswith("lnk_"):
            await _open_login_link(chat_id, args[1][4:])
            return

        await _greet(chat_id)
    except Exception as e:
        logger.error(f"[BOT] Помилка ініціалізації /start: {e}")
        await bot.send_message(message.chat.id, "⚠️ Системна помилка. Спробуйте пізніше.")


# «СК-53» (P-187.3): the bot takes no password any more. These are its whole
# vocabulary about binding, said as written in the plan.
BIND_DEAD = (
    "Посилання вже не діє: воно живе 10 хвилин і спрацьовує один раз. "
    "Увійдіть на сайті ще раз - він дасть нове."
)
BIND_FOREIGN_CHAT = (
    "Цей Telegram уже підключено до іншого облікового запису. Перенести його сюди може "
    "керівник зміни або директор: він відключить Telegram у тому записі."
)
BIND_OLD_CHAT_ASKED = (
    "Старий Telegram цього запису має підтвердити заміну. Немає до нього доступу - "
    "керівник зміни або директор відключить його."
)
BIND_DONE = "✅ Telegram підключено до Prometheya. Вхід підтверджено."
# The sign-in the ticket was minted for is gone (ten minutes are the same for
# both, so this is the rare race); the binding stands and the site asks again.
BIND_DONE_SIGN_IN_GONE = "✅ Telegram підключено до Prometheya. Увійдіть на сайті ще раз."
GREETING = (
    "Вітаємо в Prometheya. Щоб підключити Telegram, увійдіть на сайті {url}: "
    "введіть свій номер і пароль, сайт дасть кнопку."
)
GREETING_BOUND = "Цей Telegram підключено до Prometheya: {name}. Запити на вхід приходитимуть сюди."


async def _greet(chat_id) -> None:
    """`/start` with nothing after it, or a link that led nowhere: where to go, and nothing asked.

    A chat that is bound hears whose it is; any other hears the site's address.
    `first()`: `_bind_chat` keeps a chat on one account, but a greeting must
    not die on a second row if one ever appears.
    """
    async with AsyncSessionLocal() as db:
        bound = (
            (await db.execute(select(Worker).where(Worker.tg_chat_id == str(chat_id))))
            .scalars()
            .first()
        )
    if bound is not None:
        await bot.send_message(chat_id, GREETING_BOUND.format(name=bound.full_name))
        return
    await bot.send_message(chat_id, GREETING.format(url=FRONTEND_URL))


def _telegram_name(user) -> str:
    """How the binding names a chat to people: «@handle», else the profile's name."""
    if user is None:
        return "без імені"
    if getattr(user, "username", None):
        return f"@{user.username}"
    name = " ".join(
        part
        for part in (getattr(user, "first_name", None), getattr(user, "last_name", None))
        if part
    )
    return name or "без імені"


async def _redeem_bind_ticket(message, ticket: str) -> None:
    """`?start=bind_…`: bind this chat to the account whose password the site just checked («СК-53»).

    The ticket is spent first (GETDEL), so it binds at most once, whatever the
    answer. Then, in order: a ticket that is gone, or whose account no longer
    signs in by a password, is the dead-link sentence; a chat bound to another
    account is refused (a keeper moves it); a chat that is not the one with the
    say is asked about through the old chat's «Так», which approves the waiting
    sign-in when pressed; otherwise the chat is bound and the sign-in the site
    is polling is approved, as «Підтвердити вхід» would.
    """
    chat_id = message.chat.id
    redeemed = await telegram_binding.spend_bind_ticket(ticket)
    if redeemed is None:
        await bot.send_message(chat_id, BIND_DEAD)
        return
    name = _telegram_name(getattr(message, "from_user", None))
    async with AsyncSessionLocal() as db:
        await ensure_roles_fresh(db)
        worker = (
            await db.execute(select(Worker).where(Worker.id == redeemed.worker_id))
        ).scalar_one_or_none()
        if (
            worker is None
            or worker.archived_at is not None
            or worker.system_role not in password_2fa_roles()
            or not (worker.password_hash or worker.pin_code)
        ):
            await bot.send_message(chat_id, BIND_DEAD)
            return
        foreign = (
            (
                await db.execute(
                    select(Worker.id).where(
                        Worker.tg_chat_id == str(chat_id), Worker.id != worker.id
                    )
                )
            )
            .scalars()
            .first()
        )
        if foreign is not None:
            await bot.send_message(chat_id, BIND_FOREIGN_CHAT)
            return
        holder = await _chat_with_the_say(worker)
        if holder and holder != str(chat_id):
            await _ask_the_bound_chat(
                worker, holder, chat_id, poll=redeemed.poll, new_chat_name=name
            )
            return
        if not await _bind_chat(db, worker, chat_id, tg_name=name, congratulate=False):
            return
    approved = await approve_bound_sign_in(redeemed.poll, worker.id, name)
    await bot.send_message(chat_id, BIND_DONE if approved else BIND_DONE_SIGN_IN_GONE)


async def _open_login_link(chat_id, ticket):
    """Redeem a `?start=lnk_…` ticket: the cabinet's, for a plain worker («СК-32»).

    A plain worker is bound here and now, and only by a ticket minted in the
    cabinet (`POST /auth/profile/telegram-link`): a signed-in session on a device
    proved today, so there is nothing left to prove to the bot. Until 02.11.2026
    `/auth/identify` minted one from a phone number and a live code, and a photo
    of a screen sent home was worth somebody's second factor.

    **Why this is not the hole.** A management chat was bound by no ticket,
    because that ticket was minted from a phone number, and a manager's phone
    number is in every workers export. A management account binds by a
    different ticket now (`bind_…`, `_redeem_bind_ticket`, «СК-53»), and that
    one is minted only after the bcrypt check at the site's door, the same proof
    the bot's typed dialog used to ask for. What changed is where the password
    is typed: in a TLS form, and no longer into a chat's history. A login-screen
    `lnk_` ticket on a management row binds nothing and earns the greeting.

    A ticket that has expired, been spent or never existed earns the greeting too.
    """
    link = await resolve_telegram_ticket(ticket)
    if link is None:
        await _greet(chat_id)
        return

    async with AsyncSessionLocal() as db:
        # A separate process from the API: it learns about new permission
        # bundles through the cache TTL.
        await ensure_roles_fresh(db)
        res = await db.execute(select(Worker).where(Worker.id == link.worker_id))
        worker = res.scalar_one_or_none()
        if not worker or worker.archived_at is not None:
            await _greet(chat_id)
            return

        if worker.system_role in password_2fa_roles():
            await _greet(chat_id)
            return

        # A cabinet ticket names its phone («СК-35»). One that does not binds
        # nothing: the chat would have no phone to go with.
        if not link.from_cabinet or link.device_id is None:
            await _greet(chat_id)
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
            if not await _bind_chat(
                db,
                worker,
                request.new_chat,
                device_id=request.device_id,
                tg_name=request.new_chat_name,
                congratulate=request.poll is None,
            ):
                await bot.answer_callback_query(call.id, _BINDING_STALE, show_alert=True)
                return

        if request.poll is not None:
            # «СК-53»: a bind ticket asked; its sign-in is approved by this «Так».
            approved = await approve_bound_sign_in(
                request.poll, request.worker_id, request.new_chat_name or "без імені"
            )
            try:
                await bot.send_message(
                    request.new_chat, BIND_DONE if approved else BIND_DONE_SIGN_IN_GONE
                )
            except Exception as e:
                logger.warning("[BOT] the bound chat %s was not told: %s", request.new_chat, e)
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
    worker,
    old_chat: str,
    new_chat,
    device_id: int | None = None,
    *,
    poll: str | None = None,
    new_chat_name: str | None = None,
) -> None:
    """The question to the chat that holds the binding, and the answer to the one asking.

    A bind ticket («СК-53») passes the sign-in it was minted for and the new
    chat's name: the old chat's «Так» approves that sign-in, and the new chat
    reads the plan's own sentence while it waits.
    """
    token = await telegram_binding.open_rebind_request(
        worker.id, str(new_chat), old_chat, device_id, poll=poll, new_chat_name=new_chat_name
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
    if poll is not None:
        await bot.send_message(new_chat, BIND_OLD_CHAT_ASKED)
        return
    await bot.send_message(
        new_chat,
        "⏳ <b>Цей акаунт уже прив'язаний до іншого Telegram.</b>\n\n"
        "Туди надіслано запит: прив'язка зміниться, лише коли в тому чаті натиснуть «Так» "
        "(10 хвилин).\n"
        f"{telegram_binding.ASK_A_KEEPER}",
        parse_mode="HTML",
    )


async def _bind_chat(
    db,
    worker,
    chat_id,
    device_id: int | None = None,
    *,
    tg_name: str | None = None,
    congratulate: bool = True,
) -> bool:
    """Write the binding and confirm it to the chat; False when the phone is gone.

    A password account's new binding is written down three times («СК-53»,
    P-187.3): the «Паролі» line of `AdminActionLog`, the person's journal, and
    `power_watch.announce` to the keepers:
    «До запису {ПІБ} підключено Telegram {name}».
    A worker's cabinet binding stays as it was. `congratulate=False`
    leaves the message to the caller, which says whether the sign-in went through.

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
    newly_bound = worker.tg_chat_id != str(chat_id)
    if newly_bound:
        # A chat that becomes this account's ends every older home password
        # and session, even when the same id comes back after a clear.
        worker.tg_bound_at = now_kyiv()
    worker.tg_chat_id = str(chat_id)
    worker.tg_bound_device_id = device_id
    bound_line = None
    if newly_bound and worker.system_role in password_2fa_roles():
        bound_line = f"До запису {worker.full_name} підключено Telegram {tg_name or 'без імені'}"
        db.add(
            AdminActionLog(
                admin_name=worker.full_name,
                action_type="Паролі",
                description=f"{bound_line} (№{worker.unique_code})",
            )
        )
        worker_journal.record(
            db,
            worker_id=worker.id,
            actor_name=worker.full_name,
            action_type="rights",
            details=f"Підключено Telegram {tg_name or 'без імені'}",
        )
    await db.commit()
    await telegram_binding.forget_previous_chat(worker.id)
    if bound_line is not None:
        await power_watch.announce(db, None, bound_line)
    if not congratulate:
        return True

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


# Registered LAST on purpose: pyTelegramBotAPI walks handlers in registration
# order, so /start and /shout above keep winning even mid-dialog. This router
# exists because AsyncTeleBot has no register_next_step_handler (that is a
# sync-TeleBot feature) — every dialog step used to raise AttributeError, the
# person saw «Системна помилка», and no reply was ever handled: linking an
# account through the bot was impossible.
@bot.message_handler(content_types=["text"], func=lambda message: message.chat.id in user_states)
async def route_dialog_reply(message):
    stage = user_states.get(message.chat.id, {}).get("stage")
    if stage == "appeal":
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
