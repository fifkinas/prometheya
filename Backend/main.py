import asyncio
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import text

from api.routers.auth import router as auth_router
from api.routers.admin import router as admin_router
from api.routers.websocket import router as ws_router
from api.routers.print import router as print_router
from api.routers.foreman import router as foreman_router
from api.routers.director import router as director_router

from services.printer_service import print_worker
from services.scheduler_service import start_scheduler, scheduler
from core.logger import logger
from database.config import SessionLocal

@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info("[СИСТЕМА] Запуск фоновых задач...")

    # 🔥 БРОНЬОВАНА АВТО-МІГРАЦІЯ
    # Кожну колонку додаємо окремо, щоб помилка однієї не блокувала інші.
    migration_queries = [
        "ALTER TABLE attendances ADD COLUMN minutes INTEGER DEFAULT 0;",
        "ALTER TABLE workers ADD COLUMN hourly_rate INTEGER DEFAULT 0;",
        "ALTER TABLE workers ADD COLUMN rate_solder INTEGER DEFAULT 0;",
        "ALTER TABLE workers ADD COLUMN rate_weld INTEGER DEFAULT 0;",
        "ALTER TABLE workers ADD COLUMN rate_assemble INTEGER DEFAULT 0;",
        "ALTER TABLE workers ADD COLUMN is_hidden BOOLEAN DEFAULT FALSE;",
        # 🔥 НОВІ МІГРАЦІЇ ДЛЯ HR-МОДУЛЯ:
        "ALTER TABLE attendances ADD COLUMN absence_reason VARCHAR;",
        "ALTER TABLE attendances ADD COLUMN edited_by_id INTEGER REFERENCES workers(id) ON DELETE SET NULL;",
        """CREATE TABLE IF NOT EXISTS attendance_audit (
                                                           id SERIAL PRIMARY KEY,
                                                           attendance_id INTEGER REFERENCES attendances(id) ON DELETE CASCADE,
            director_id INTEGER REFERENCES workers(id) ON DELETE SET NULL,
            old_is_present BOOLEAN,
            new_is_present BOOLEAN,
            old_hours INTEGER,
            new_hours INTEGER,
            old_reason VARCHAR,
            new_reason VARCHAR,
            changed_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP
                                                                                                                );"""
    ]

    with SessionLocal() as db:
        for query in migration_queries:
            try:
                db.execute(text(query))
                db.commit()
            except Exception:
                db.rollback() # Відкочуємо транзакцію, якщо колонка вже є, і йдемо далі

    logger.info("[БД] Перевірка фінансових колонок завершена!")

    printer_task = asyncio.create_task(print_worker())
    start_scheduler()
    yield
    logger.info("[СИСТЕМА] Остановка сервера...")
    if scheduler.running:
        scheduler.shutdown(wait=False)
    printer_task.cancel()
    try:
        await printer_task
    except asyncio.CancelledError:
        pass

app = FastAPI(title="Prometheya API", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:3000", "http://192.168.0.109:3000"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(auth_router)
app.include_router(admin_router)
app.include_router(ws_router)
app.include_router(print_router)
app.include_router(foreman_router)
app.include_router(director_router)

@app.get("/")
def health_check():
    return {"status": "online"}