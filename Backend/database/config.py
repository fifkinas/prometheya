import os
from dotenv import load_dotenv
from sqlalchemy.ext.asyncio import create_async_engine, AsyncSession, async_sessionmaker
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker, declarative_base

load_dotenv()

DATABASE_URL = os.getenv("DATABASE_URL")
if not DATABASE_URL:
    raise ValueError("КРИТИЧНА ПОМИЛКА: Змінна DATABASE_URL не задана!")

# ==========================================
# 1. АСИНХРОННИЙ РУШІЙ (ДЛЯ НОВИХ РОУТЕРІВ)
# ==========================================
ASYNC_DB_URL = DATABASE_URL
if ASYNC_DB_URL.startswith("postgresql://"):
    ASYNC_DB_URL = ASYNC_DB_URL.replace("postgresql://", "postgresql+asyncpg://", 1)
elif ASYNC_DB_URL.startswith("postgresql+psycopg2://"):
    ASYNC_DB_URL = ASYNC_DB_URL.replace("postgresql+psycopg2://", "postgresql+asyncpg://", 1)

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

async def get_db():
    async with AsyncSessionLocal() as session:
        try:
            yield session
        finally:
            await session.close()

# ==========================================
# 2. СИНХРОННИЙ РУШІЙ (РЯТУВАЛЬНИЙ КРУГ СТАРОГО КОДУ)
# ==========================================
SYNC_DB_URL = DATABASE_URL
if SYNC_DB_URL.startswith("postgresql+asyncpg://"):
    SYNC_DB_URL = SYNC_DB_URL.replace("postgresql+asyncpg://", "postgresql://", 1)

sync_engine = create_engine(
    SYNC_DB_URL,
    pool_size=20,
    max_overflow=10,
    pool_pre_ping=True
)

SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=sync_engine)

def get_sync_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()

Base = declarative_base()