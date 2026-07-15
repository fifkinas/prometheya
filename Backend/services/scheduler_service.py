import asyncio
import os
import httpx
from datetime import datetime
from zoneinfo import ZoneInfo
from database.config import SessionLocal
from database.models import Worker
from core.logger import logger

BOT_TOKEN = os.getenv("AUTH_BOT_TOKEN")

async def send_reminders_to_foremen():
    """Дістає всіх бригадирів з бази і розсилає їм повідомлення"""
    if not BOT_TOKEN:
        logger.error("[НАГАДУВАННЯ] Токен бота не знайдено!")
        return

    db = SessionLocal()
    try:
        # Шукаємо всіх, хто має права керівника і прив'язаний Telegram
        foremen = db.query(Worker).filter(
            Worker.system_role.in_(["sub_admin", "super_admin"]),
            Worker.tg_chat_id.isnot(None)
        ).all()

        if not foremen:
            return

        message = (
            "⏰ <b>Увага! Кінець робочої зміни!</b>\n\n"
            "Час зафіксувати виробіток та зберегти зміну в Панелі Бригадира. "
            "Будь ласка, перевірте всі дані перед відправкою."
        )

        tg_api_url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage"

        async with httpx.AsyncClient() as client:
            for foreman in foremen:
                try:
                    await client.post(
                        tg_api_url,
                        json={
                            "chat_id": foreman.tg_chat_id,
                            "text": message,
                            "parse_mode": "HTML"
                        }
                    )
                    logger.info(f"[НАГАДУВАННЯ] Відправлено бригадиру: {foreman.full_name}")
                except Exception as e:
                    logger.error(f"[НАГАДУВАННЯ] Помилка відправки для {foreman.full_name}: {e}")
    finally:
        db.close()

async def daily_reminder_task():
    """Фоновий цикл, який чекає 18:00 за Києвом"""
    kyiv_tz = ZoneInfo("Europe/Kyiv")
    logger.info("[СИСТЕМА] Планувальник нагадувань запущено (Ціль: 18:00 Київ).")

    while True:
        now = datetime.now(kyiv_tz)

        # Перевіряємо, чи зараз рівно 18:00
        if now.hour == 18 and now.minute == 0:
            await send_reminders_to_foremen()
            # Засинаємо на 61 секунду, щоб не відправити повідомлення двічі за ту саму хвилину
            await asyncio.sleep(61)
        else:
            # Засинаємо до початку наступної хвилини для економії ресурсів процесора
            seconds_until_next_minute = 60 - now.second
            await asyncio.sleep(seconds_until_next_minute)