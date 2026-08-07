import os
from dotenv import load_dotenv
from sqlalchemy.ext.asyncio import create_async_engine, AsyncSession, async_sessionmaker
from sqlalchemy.orm import declarative_base

load_dotenv()

DATABASE_URL = os.getenv("DATABASE_URL")
if not DATABASE_URL:
    raise ValueError("КРИТИЧНА ПОМИЛКА: Змінна DATABASE_URL не задана!")

# Приводимо URL до асинхронного драйвера psycopg3 (пакет psycopg[binary] у requirements.txt).
# Раніше тут стояв asyncpg, якого немає в залежностях — будь-який URL виду
# postgresql:// призводив до ModuleNotFoundError під час старту.
ASYNC_DB_URL = DATABASE_URL
if ASYNC_DB_URL.startswith("postgresql://"):
    ASYNC_DB_URL = ASYNC_DB_URL.replace("postgresql://", "postgresql+psycopg://", 1)
elif ASYNC_DB_URL.startswith("postgresql+psycopg2://"):
    ASYNC_DB_URL = ASYNC_DB_URL.replace("postgresql+psycopg2://", "postgresql+psycopg://", 1)

engine = create_async_engine(
    ASYNC_DB_URL,
    pool_size=20,
    max_overflow=10,
    pool_pre_ping=True,
    pool_recycle=3600
)

AsyncSessionLocal = async_sessionmaker(
    bind=engine,
    class_=AsyncSession,
    expire_on_commit=False,
    autocommit=False,
    autoflush=False
)

Base = declarative_base()

async def get_db():
    """
    Сесія на один запит.

    rollback при винятку обов'язковий: без нього незавершена транзакція
    поверталася в пул як є. Наступний запит, який брав те саме з'єднання,
    міг або успадкувати чужі незакомічені зміни, або одразу отримати
    InFailedSqlTransaction — і помилка виглядала так, ніби зламався
    зовсім інший, ні в чому не винний маршрут.
    """
    async with AsyncSessionLocal() as session:
        try:
            yield session
        except Exception:
            await session.rollback()
            raise
        finally:
            await session.close()