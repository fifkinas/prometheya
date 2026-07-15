import os
from dotenv import load_dotenv
from sqlalchemy import create_engine, event # <-- Добавили event
from sqlalchemy.orm import sessionmaker, declarative_base

load_dotenv()

DATABASE_URL = os.getenv("DATABASE_URL")

if not DATABASE_URL:
    raise ValueError("КРИТИЧЕСКАЯ ОШИБКА: Переменная DATABASE_URL не задана!")

engine = create_engine(DATABASE_URL)

# --- ЖЕСТКАЯ БЛОКИРsОВКА ЗАПИСИ (READ ONLY MODE) ---
#@event.listens_for(engine, "connect")
#def set_readonly(dbapi_connection, connection_record):
#    cursor = dbapi_connection.cursor()
#    # Указываем PostgreSQL, что любые INSERT/UPDATE/DELETE запрещены
#    cursor.execute("SET default_transaction_read_only = 'on';")
#    cursor.close()
# ---------------------------------------------------

SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()

Base = declarative_base()