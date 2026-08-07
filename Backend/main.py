import asyncio
import os
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from api.routers import (
    auth, admin, websocket, print as print_router,
    foreman, director, warehouse, stats, public,
)
from services.printer_service import print_worker
from services.scheduler_service import start_scheduler, scheduler
from core.logger import logger
from core.observability import init_sentry

# Ініціалізуємо до створення застосунку, щоб уловити й помилки старту.
init_sentry()

@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info("[СИСТЕМА] Запуск фонових задач...")

    # Схему готує prestart.sh (alembic upgrade head) ще до старту застосунку.
    # Раніше тут стояв Base.metadata.create_all(): він створює лише нові
    # таблиці й не вміє додавати колонки до наявних, тому зміни моделей
    # мовчки не доїжджали до продакшена, а помилка тільки логувалася —
    # сервер піднімався з несумісною схемою.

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

@app.exception_handler(Exception)
async def global_exception_handler(request: Request, exc: Exception):
    logger.error(f"Необроблена помилка сервера: {exc}", exc_info=True)
    return JSONResponse(
        status_code=500,
        content={"detail": "Внутрішня помилка сервера. Команда вже сповіщена."},
    )

# Список дозволених origin береться з оточення (CORS_ORIGINS, через кому).
# Значення за замовчуванням покривають локальну розробку (Vite віддає 5173,
# зібраний фронтенд у Docker — 3000) та бойовий сервер заводу.
DEFAULT_CORS_ORIGINS = [
    "http://localhost:5173",
    "http://127.0.0.1:5173",
    "http://localhost:3000",
    "http://192.168.0.109:3000",
]
_cors_env = os.getenv("CORS_ORIGINS", "")
CORS_ORIGINS = [o.strip() for o in _cors_env.split(",") if o.strip()] or DEFAULT_CORS_ORIGINS

logger.info(f"[CORS] Дозволені origin: {', '.join(CORS_ORIGINS)}")

app.add_middleware(
    CORSMiddleware,
    allow_origins=CORS_ORIGINS,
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
app.include_router(stats.router)
app.include_router(public.router)
app.include_router(warehouse.router, prefix="/api/v1/director")

@app.get("/")
def health_check():
    return {"status": "online"}