import logging
from datetime import datetime
from zoneinfo import ZoneInfo

from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy import func, or_, text
from fastapi import HTTPException

from database.models import Worker, PrintLog
from core.schemas import WorkerRegistration
from services.ws_manager import manager

logger = logging.getLogger("auth_service")

# Ключ консультативного блокування Postgres. Значення довільне, головне —
# однакове в усіх процесах: бекенд працює кількома воркерами, тому блокування
# на рівні Python нічого б не дало.
_WORKER_CODE_LOCK_KEY = 0x70726F6D  # "prom"


# 🔥 Асинхронна генерація коду (перенесена сюди для ізоляції та швидкості)
async def get_next_worker_code_async(db: AsyncSession) -> str:
    # Пошук вільного номера і вставка запису мають бути неподільними.
    # Без цього дві одночасні реєстрації читали однаковий стан таблиці,
    # отримували однаковий код, і друга падала на унікальному індексі —
    # людина бачила «Помилка БД» на рівному місці.
    # Блокування тримається до кінця транзакції й знімається на commit/rollback.
    await db.execute(
        text("SELECT pg_advisory_xact_lock(:key)"),
        {"key": _WORKER_CODE_LOCK_KEY},
    )

    stmt = select(Worker.unique_code)
    result = await db.execute(stmt)
    existing_codes = [int(c) for c in result.scalars().all() if c and c.isdigit()]

    next_code = 1
    for code in sorted(existing_codes):
        if code == next_code:
            next_code += 1
        elif code > next_code:
            break
    return f"{next_code:03d}"

# 🔥 Підрахунок статистики друку за сьогодні (Асинхронно)
async def get_today_prints(db: AsyncSession, worker_id: int) -> dict:
    today_start = datetime.now(ZoneInfo("Europe/Kyiv")).replace(hour=0, minute=0, second=0, microsecond=0)

    stmt = select(PrintLog.role, func.sum(PrintLog.amount)) \
        .where(PrintLog.worker_id == worker_id, PrintLog.timestamp >= today_start) \
        .group_by(PrintLog.role)

    result = await db.execute(stmt)
    # Відфільтровуємо порожні ролі (на всякий випадок)
    return {role: (amount or 0) for role, amount in result.all() if role}

async def process_registration(data: WorkerRegistration, db: AsyncSession) -> Worker:
    # 1. Перевіряємо, чи немає вже такого телефону або email у ІНШОЇ людини
    stmt_conflict = select(Worker).where(or_(Worker.email == data.email, Worker.phone == data.phone))
    res_conflict = await db.execute(stmt_conflict)

    if res_conflict.scalar_one_or_none():
        raise HTTPException(status_code=400, detail="Співробітник з такою поштою або телефоном вже існує")

    # 2. SMART MERGE: Шукаємо точний збіг по ПІБ (без урахування регістру)
    stmt_existing = select(Worker).where(func.lower(Worker.full_name) == data.full_name.strip().lower())
    res_existing = await db.execute(stmt_existing)
    existing_worker = res_existing.scalar_one_or_none()

    try:
        if existing_worker:
            # Якщо людина є (додана бригадиром), але контакти порожні -> ОНОВЛЮЄМО (Злиття)
            if not existing_worker.phone and not existing_worker.email:
                existing_worker.phone = data.phone
                existing_worker.email = data.email
                existing_worker.specialization = data.role
                existing_worker.unique_code = await get_next_worker_code_async(db)
                existing_worker.pin_code = None  # Ліквідація паролів для роботяг

                await db.commit()
                await db.refresh(existing_worker)

                if data.session_id:
                    today_prints = await get_today_prints(db, existing_worker.id)
                    # Запис уже збережено, тож збій доставки на планшет не
                    # скасовує реєстрацію — лише лишає планшет на екрані QR.
                    if not await manager.send_auth_success(data.session_id, existing_worker.unique_code, existing_worker.full_name, today_prints):
                        logger.warning("Планшет не отримав auth_success для %s", existing_worker.unique_code)

                return existing_worker
            else:
                # Контакти вже є -> це або однофамілець, або він вже зареєстрований
                raise HTTPException(status_code=400, detail="Співробітник з таким ім'ям вже має обліковий запис.")

        # 3. Якщо такого ПІБ немає -> СТВОРЮЄМО НОВОГО
        new_code = await get_next_worker_code_async(db)
        new_worker = Worker(
            full_name=data.full_name.strip(),
            email=data.email,
            phone=data.phone,
            unique_code=new_code,
            specialization=data.role,
            system_role="worker",
            pin_code=None  # Ліквідація паролів
        )
        db.add(new_worker)
        await db.commit()
        await db.refresh(new_worker)

        if data.session_id:
            today_prints = await get_today_prints(db, new_worker.id)
            if not await manager.send_auth_success(data.session_id, new_worker.unique_code, new_worker.full_name, today_prints):
                logger.warning("Планшет не отримав auth_success для %s", new_worker.unique_code)

        return new_worker

    except IntegrityError:
        await db.rollback()
        raise HTTPException(status_code=400, detail="Помилка БД: порушення унікальності")

async def process_login(contact_info: str, db: AsyncSession, session_id: str = None) -> Worker:
    stmt = select(Worker).where(or_(Worker.phone == contact_info, Worker.email == contact_info))
    result = await db.execute(stmt)
    worker = result.scalar_one_or_none()

    if not worker:
        raise HTTPException(status_code=404, detail="Користувача не знайдено")

    if session_id:
        today_prints = await get_today_prints(db, worker.id)
        # Раніше тут ловився будь-який виняток і текст помилки віддавався
        # клієнту в detail — це витік внутрішніх подробиць назовні.
        if not await manager.send_auth_success(session_id, worker.unique_code, worker.full_name, today_prints):
            raise HTTPException(
                status_code=409,
                detail="Планшет не відповідає або QR-код застарів. Оновіть код на планшеті."
            )

    return worker