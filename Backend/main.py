import asyncio
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from api.routers import auth, admin, websocket, print as print_router, foreman, director, warehouse
from services.printer_service import print_worker
from services.scheduler_service import start_scheduler, scheduler
from core.logger import logger
from database.config import engine, Base
import database.models

@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info("[СИСТЕМА] Запуск фонових задач та перевірка БД...")

    # 🔥 ПРАВИЛЬНЕ АСИНХРОННЕ СТВОРЕННЯ ТАБЛИЦЬ
    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        logger.info("[БД] Базові таблиці успішно перевірені/створені ORM.")
    except Exception as e:
        logger.error(f"[БД КРИТИЧНО] Помилка створення таблиць ORM: {e}")

    printer_task = asyncio.create_task(print_worker())
    start_scheduler()

    yield

    logger.info("[СИСТЕМА] Зупинка сервера...")
    if scheduler.running:
        scheduler.shutdown(wait=False)
    printer_task.cancel()
    try:
        await printer_task
    except asyncio.CancelledError:
        pass

app = FastAPI(title="Prometheya API", lifespan=lifespan)

# 🔥 Глобальний обробник помилок (Щоб сервер ніколи не падав 500-ю з білим екраном)
@app.exception_handler(Exception)
async def global_exception_handler(request: Request, exc: Exception):
    logger.error(f"Необроблена помилка сервера: {exc}", exc_info=True)
    return JSONResponse(
        status_code=500,
        content={"detail": "Внутрішня помилка сервера. Команда вже сповіщена."},
    )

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