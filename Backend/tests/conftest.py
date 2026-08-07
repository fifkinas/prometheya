# -*- coding: utf-8 -*-
"""
Спільні фікстури.

Головне правило цього файлу: **тест не має права нічого залишити в базі**.
Раніше перевірки писалися разовими скриптами, які створювали зміну, а потім
самі ж її видаляли. Це працює рівно доти, доки тест не впаде посередині —
далі в базі лишається сміття, а наступний запуск бачить чужі дані й може
пройти або впасти без жодного зв'язку зі змінами в коді.

Тому кожен тест виконується всередині зовнішньої транзакції, яку по
завершенні відкочують. Застосунок усередині запиту спокійно кличе
`db.commit()` — завдяки join_transaction_mode="create_savepoint" це знімає
SAVEPOINT, а не фіксує зовнішню транзакцію.
"""
import os
import uuid
from datetime import timedelta

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

# JWT_SECRET_KEY читається на імпорті core.security і без нього застосунок
# навмисно не стартує. У контейнері він приходить із .env; у CI бази даних
# і секретів немає, тому підставляємо тестовий — цим ключем підписуються
# лише токени всередині тестів.
os.environ.setdefault("JWT_SECRET_KEY", "test-key-" + "0" * 32)

from database.config import engine, get_db  # noqa: E402
from database.models import Worker  # noqa: E402
from core.security import create_access_token  # noqa: E402
from core.timeutils import today_kyiv  # noqa: E402
from main import app  # noqa: E402


@pytest_asyncio.fixture
async def db() -> AsyncSession:
    """Сесія в транзакції, яку буде відкочено."""
    connection = await engine.connect()
    transaction = await connection.begin()
    session = AsyncSession(
        bind=connection,
        expire_on_commit=False,
        join_transaction_mode="create_savepoint",
    )
    try:
        yield session
    finally:
        await session.close()
        await transaction.rollback()
        await connection.close()


@pytest_asyncio.fixture
async def client(db: AsyncSession) -> AsyncClient:
    """
    HTTP-клієнт до застосунку, що ділить транзакцію з тестом.

    ASGITransport навмисно не запускає lifespan: інакше кожен тест піднімав би
    планувальник нічних задач і робітника черги друку.
    """
    async def override_get_db():
        yield db

    app.dependency_overrides[get_db] = override_get_db
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
        ) as ac:
            yield ac
    finally:
        app.dependency_overrides.pop(get_db, None)


# --------------------------------------------------------------------------
# Фабрики
# --------------------------------------------------------------------------

@pytest_asyncio.fixture
def make_worker(db: AsyncSession):
    """
    Створює працівника з унікальним табельним номером.

    tg_chat_id проставляється керівним ролям не для краси: get_current_user
    віддає 403 керівнику без прив'язки до Telegram (другий фактор), тож без
    цього поля всі тести керівництва падали б на 403 замість перевірки суті.
    """
    async def _make(role: str = "worker", **kwargs) -> Worker:
        suffix = uuid.uuid4().hex[:8]
        management = role in ("sub_admin", "super_admin", "shift_supervisor", "director", "hr")
        worker = Worker(
            full_name=kwargs.pop("full_name", f"Тест {suffix}"),
            unique_code=kwargs.pop("unique_code", f"T{suffix}"),
            system_role=role,
            specialization=kwargs.pop("specialization", "solderer"),
            tg_chat_id=kwargs.pop("tg_chat_id", "1000000" if management else None),
            **kwargs,
        )
        db.add(worker)
        await db.flush()
        return worker

    return _make


@pytest.fixture
def auth_cookie():
    """
    Cookie сесії — рівно те, що ставить бекенд після входу.

    Повертається саме заголовок, а не параметр cookies=: у httpx per-request
    cookies оголошені застарілими, а тримати їх на клієнті не можна, бо в
    одному тесті ходять кілька різних людей.
    """
    def _headers(worker: Worker) -> dict:
        token = create_access_token(
            {"sub": worker.unique_code}, expires_delta=timedelta(minutes=30)
        )
        return {"Cookie": f"worker_code={token}"}
    return _headers


@pytest_asyncio.fixture
def make_shift(db: AsyncSession):
    from database.models import Shift

    async def _make(foreman: Worker, status: str = "draft", date=None) -> Shift:
        shift = Shift(foreman_id=foreman.id, date=date or today_kyiv(), status=status)
        db.add(shift)
        await db.flush()
        return shift

    return _make
