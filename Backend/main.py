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

from api.routers import auth, admin, tablet, print_service, director, foreman, logs, auth_bot, auto_print, system, warehouse

@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info("[СИСТЕМА] Запуск фоновых задач...")

    # 🔥 БРОНЬОВАНА АВТО-МІГРАЦІЯ
    # Кожну колонку додаємо окремо, щоб помилка однієї не блокувала інші.
    migration_queries = [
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
                                                                                                                );""",
        "ALTER TABLE work_logs ADD COLUMN time_period VARCHAR DEFAULT 'MORNING';",
        "ALTER TABLE work_logs ADD COLUMN is_defect BOOLEAN DEFAULT FALSE;",
        "CREATE TABLE IF NOT EXISTS materials (id INTEGER PRIMARY KEY AUTOINCREMENT, name VARCHAR UNIQUE NOT NULL, unit VARCHAR NOT NULL, current_stock FLOAT DEFAULT 0.0);",
        "CREATE TABLE IF NOT EXISTS material_transactions (id INTEGER PRIMARY KEY AUTOINCREMENT, material_id INTEGER REFERENCES materials(id), amount FLOAT NOT NULL, tx_type VARCHAR NOT NULL, comment VARCHAR, timestamp DATETIME DEFAULT CURRENT_TIMESTAMP);",
        "CREATE TABLE IF NOT EXISTS battery_specs (id INTEGER PRIMARY KEY AUTOINCREMENT, battery_name VARCHAR NOT NULL, material_id INTEGER REFERENCES materials(id), quantity_per_unit FLOAT NOT NULL);",
        "ALTER TABLE work_logs ADD COLUMN time_period VARCHAR DEFAULT 'MORNING';",
        "ALTER TABLE work_logs ADD COLUMN is_defect BOOLEAN DEFAULT FALSE;",
        "ALTER TABLE work_logs ADD COLUMN battery_name VARCHAR DEFAULT 'Невідомо';",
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
app.include_router(warehouse.router, prefix="/api/v1/director")

@app.get("/")
def health_check():
    return {"status": "online"}