import os
from collections.abc import AsyncIterator

from dotenv import load_dotenv
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import declarative_base

load_dotenv()

DATABASE_URL = os.getenv("DATABASE_URL")
if not DATABASE_URL:
    raise ValueError("КРИТИЧНА ПОМИЛКА: Змінна DATABASE_URL не задана!")

# Normalise the URL onto the async psycopg3 driver (the psycopg[binary] package in requirements.txt).
# This used to say asyncpg, which is not among the dependencies -- so any URL of
# the form postgresql:// caused a ModuleNotFoundError during startup.
ASYNC_DB_URL = DATABASE_URL
if ASYNC_DB_URL.startswith("postgresql://"):
    ASYNC_DB_URL = ASYNC_DB_URL.replace("postgresql://", "postgresql+psycopg://", 1)
elif ASYNC_DB_URL.startswith("postgresql+psycopg2://"):
    ASYNC_DB_URL = ASYNC_DB_URL.replace("postgresql+psycopg2://", "postgresql+psycopg://", 1)

engine = create_async_engine(
    ASYNC_DB_URL, pool_size=20, max_overflow=10, pool_pre_ping=True, pool_recycle=3600
)

AsyncSessionLocal = async_sessionmaker(
    bind=engine, class_=AsyncSession, expire_on_commit=False, autocommit=False, autoflush=False
)

Base = declarative_base()


async def get_db() -> AsyncIterator[AsyncSession]:
    """
    One session per request.

    The rollback on exception is mandatory: without it an unfinished transaction was
    returned to the pool as-is. The next request to pick up that connection could
    either inherit someone else's uncommitted changes or immediately get an
    InFailedSqlTransaction -- and the error then looked as though some entirely
    different, blameless route had broken.
    """
    async with AsyncSessionLocal() as session:
        try:
            yield session
        except Exception:
            await session.rollback()
            raise
        finally:
            await session.close()
