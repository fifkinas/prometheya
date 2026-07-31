import os
from dotenv import load_dotenv
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker, declarative_base

load_dotenv()

DATABASE_URL = os.getenv("DATABASE_URL")

if not DATABASE_URL:
    raise ValueError("КРИТИЧЕСКАЯ ОШИБКА: Переменная DATABASE_URL не задана!")

# 🔥 BIG TECH FIX: Пул з'єднань з перевіркою життя
engine = create_engine(
    DATABASE_URL,
    pool_size=20,          # Одночасно тримаємо 20 з'єднань
    max_overflow=10,       # Ще 10 про запас під час пікових навантажень
    pool_pre_ping=True,    # Завжди перевіряємо, чи живе з'єднання, перед запитом!
    pool_recycle=3600      # Перезапускаємо з'єднання щогодини
)

SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()

Base = declarative_base()