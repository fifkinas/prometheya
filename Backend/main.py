from contextlib import asynccontextmanager

from services.scheduler_service import daily_reminder_task
import asyncio
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from contextlib import asynccontextmanager

from api.routers.auth import router as auth_router
from api.routers.admin import router as admin_router
from api.routers.websocket import router as ws_router
from api.routers.print import router as print_router
from api.routers.foreman import router as foreman_router

from services.printer_service import print_worker
from services.scheduler_service import start_scheduler
from core.logger import logger

@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info("Запуск фоновых задач...")
    printer_task = asyncio.create_task(print_worker())


    # 🔥 ЗАПУСКАЄМО ПЛАНУВАЛЬНИК
    start_scheduler()

    yield

    logger.info("[СИСТЕМА] Остановка сервера...")
    printer_task.cancel()
    try:
        await printer_task
    except asyncio.CancelledError:
        pass

app = FastAPI(title="Заводской Сервер Печати", lifespan=lifespan)

# CORS
app.add_middleware(
    CORSMiddleware, #type: ignore
    allow_origins=["http://localhost:3000", "http://192.168.0.208:3000"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# ПОДКЛЮЧАЕМ РОУТЕРЫ
app.include_router(auth_router)
app.include_router(admin_router)
app.include_router(ws_router)
app.include_router(print_router)
app.include_router(foreman_router)

@app.get("/")
def health_check():
    return {"status": "online"}