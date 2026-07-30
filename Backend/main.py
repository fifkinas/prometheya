import asyncio
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import text

# 🔥 ІМПОРТИ РОУТЕРІВ
from api.routers import auth, admin, websocket, print as print_router, foreman, director, warehouse

from services.printer_service import print_worker
from services.scheduler_service import start_scheduler, scheduler
from core.logger import logger

# 🔥 ІМПОРТ ДЛЯ АВТОМАТИЧНОГО СТВОРЕННЯ ТАБЛИЦЬ
from database.config import SessionLocal, engine, Base
import database.models  # Обов'язково імпортуємо, щоб Base побачив усі схеми!

@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info("[СИСТЕМА] Запуск фонових задач та перевірка БД...")

    # ========================================================
    # 1. АВТОМАТИЧНЕ СТВОРЕННЯ ВІДСУТНІХ ТАБЛИЦЬ (Склад 2.0 та Аудит)
    # ========================================================
    # ORM сама знайде всі таблиці з models.py, яких ще немає в Postgres,
    # і створить їх з ідеальними типами (SERIAL тощо).
    # Це замінює портянки сирих CREATE TABLE.
    try:
        Base.metadata.create_all(bind=engine)
        logger.info("[БД] Базові таблиці успішно перевірені/створені ORM.")
    except Exception as e:
        logger.error(f"[БД КРИТИЧНО] Помилка створення таблиць ORM: {e}")

    # ========================================================
    # 2. МІГРАЦІЇ: ДОДАВАННЯ НОВИХ КОЛОНОК ДО ІСНУЮЧИХ ТАБЛИЦЬ
    # ========================================================
    migration_queries = [
        # Фікс друку
        "ALTER TABLE print_logs ADD COLUMN printed_by_id INTEGER REFERENCES workers(id) ON DELETE SET NULL;",

        # Фікс табеля (Ось причина, чому падав "Відсутній")
        "ALTER TABLE attendances ADD COLUMN edited_by_id INTEGER REFERENCES workers(id) ON DELETE SET NULL;",
        "ALTER TABLE attendances ADD COLUMN absence_reason VARCHAR;",

        # Фікс логів роботи
        "ALTER TABLE work_logs ADD COLUMN time_period VARCHAR DEFAULT 'MORNING';",
        "ALTER TABLE work_logs ADD COLUMN is_defect BOOLEAN DEFAULT FALSE;",
        "ALTER TABLE work_logs ADD COLUMN battery_name VARCHAR DEFAULT 'Невідомо';"
    ]

    with SessionLocal() as db:
        for query in migration_queries:
            try:
                db.execute(text(query))
                db.commit()
            except Exception:
                # Нормальна поведінка: ігноруємо помилки, якщо колонка вже існує
                db.rollback()

    logger.info("[БД] Перевірка міграцій завершена!")

    # ========================================================
    # 3. ЗАПУСК ФОНОВИХ ПРОЦЕСІВ
    # ========================================================
    printer_task = asyncio.create_task(print_worker())
    start_scheduler()

    yield  # Додаток працює тут

    logger.info("[СИСТЕМА] Зупинка сервера...")
    if scheduler.running:
        scheduler.shutdown(wait=False)
    printer_task.cancel()
    try:
        await printer_task
    except asyncio.CancelledError:
        pass

# ========================================================
# ІНІЦІАЛІЗАЦІЯ ДОДАТКУ FASTAPI
# ========================================================
app = FastAPI(title="Prometheya API", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:3000", "http://192.168.0.109:3000"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(auth.router)
app.include_router(admin.router)
app.include_router(websocket.router)
app.include_router(print_router.router)
app.include_router(foreman.router)
app.include_router(director.router)
app.include_router(warehouse.router, prefix="/api/v1/director")

@app.get("/")
def health_check():
    return {"status": "online"}