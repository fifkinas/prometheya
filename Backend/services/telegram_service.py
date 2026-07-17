import os
import httpx
from dotenv import load_dotenv

load_dotenv()
BOT_TOKEN = os.getenv("AUTH_BOT_TOKEN")
FRONTEND_URL = os.getenv("FRONTEND_URL", "http://192.168.0.208:3000")

async def send_tg_alert(chat_id: str):
    """Сповіщення про спробу підбору PIN-коду на планшеті"""
    if not chat_id or not BOT_TOKEN: return
    message = "⚠️ <b>КРИТИЧНА УВАГА!</b>\n\nХтось щойно тричі ввів невірний PIN-код для вашого акаунту на планшеті!\n\nВхід тимчасово <b>заблоковано на 15 хвилин</b>. <i>Якщо це були не ви, повідомте адміністратора!</i>"
    tg_api_url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage"
    async with httpx.AsyncClient() as client:
        try: await client.post(tg_api_url, json={"chat_id": chat_id, "text": message, "parse_mode": "HTML"})
        except Exception as e: print(f"[TG ERROR] Помилка відправки тривоги: {e}")

async def send_tg_confirmation(chat_id: str, session_id: str):
    """Надсилання кнопки 2FA-підтвердження"""
    if not chat_id or not BOT_TOKEN: return
    safe_url = FRONTEND_URL.replace("localhost", "192.168.0.208")
    confirm_url = f"{safe_url}/foreman-confirm?session={session_id}"
    message = "🔒 Запит на вхід у панель бригадира!\n\nНатисніть кнопку нижче для підтвердження:"
    reply_markup = {"inline_keyboard": [[{"text": "✅ Підтвердити вхід", "url": confirm_url}]]}
    tg_api_url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage"
    async with httpx.AsyncClient() as client:
        try: await client.post(tg_api_url, json={"chat_id": chat_id, "text": message, "reply_markup": reply_markup})
        except Exception as e: print(f"[TG ERROR] Помилка відправки 2FA: {e}")

async def notify_admins_about_shift(foreman_name: str, shift_id: int, submitted_at, other_admins):
    """Рассылка уведомлений о закрытии смены"""
    if not BOT_TOKEN: return
    safe_url = FRONTEND_URL.replace("localhost", "192.168.0.208")
    report_link = f"{safe_url}/read-only-shift/{shift_id}"
    time_str = submitted_at.strftime("%H:%M")

    message = (
        f"📝 <b>Бригадир {foreman_name} щойно здав звіт!</b> (о {time_str})\n\n"
        f"Переглянути його відмітки в режимі читання можна за посиланням нижче:"
    )
    reply_markup = {"inline_keyboard": [[{"text": "👀 Переглянути звіт", "url": report_link}]]}
    tg_api_url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage"

    async with httpx.AsyncClient() as client:
        for admin in other_admins:
            if admin.tg_chat_id:
                try: await client.post(tg_api_url, json={"chat_id": admin.tg_chat_id, "text": message, "parse_mode": "HTML", "reply_markup": reply_markup})
                except: pass

async def send_complaint_to_tg(author_chat_id: str, complainer_name: str, shift_id: int, text: str):
    """Отправка жалобы автору отчета"""
    if not BOT_TOKEN: return
    message = (
        f"⚠️ <b>СКАРГА НА ВАШ ЗВІТ!</b>\n\n"
        f"Бригадир <b>{complainer_name}</b> знайшов розбіжності у вашому звіті №{shift_id}.\n\n"
        f"💬 <b>Причина:</b>\n<i>{text}</i>\n\n"
        f"Натисніть кнопку нижче, щоб подати апеляцію."
    )
    reply_markup = {
        "inline_keyboard": [[{"text": "✍️ Подати апеляцію", "url": f"https://t.me/prometeya_auth_Bot?start=appeal_{shift_id}"}]]
    }
    tg_api_url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage"
    async with httpx.AsyncClient() as client:
        try: await client.post(tg_api_url, json={"chat_id": author_chat_id, "text": message, "parse_mode": "HTML", "reply_markup": reply_markup})
        except: pass