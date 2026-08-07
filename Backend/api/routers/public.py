"""
Публічні маршрути для екрана в цеху.

Телевізор висить у загальнодоступному місці й не має жодної сесії, тому
відповіді тут навмисно урізані: лише ім'я та лічильник за сьогодні.
Раніше ТВ ходив у /api/v1/admin/leaderboard із захардкодженим у бандлі
заголовком admin-code і отримував табельні номери та ставки зарплати.
"""

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from database.config import get_db
from services import admin_service, director_service

router = APIRouter(prefix="/api/v1/public", tags=["public"])


@router.get("/leaderboard")
async def public_leaderboard(db: AsyncSession = Depends(get_db)):
    data = await admin_service.get_public_leaderboard(db)
    return {"status": "success", "data": data}


@router.get("/shifts/live")
async def public_shifts_live(db: AsyncSession = Depends(get_db)):
    """Статус здачі змін — лише ім'я бригадира, статус і час, без id."""
    rows = await director_service.get_live_shifts_status(db)
    return {
        "status": "success",
        "data": [
            {"foreman_name": r["foreman_name"], "status": r["status"], "submitted_at": r["submitted_at"]}
            for r in rows
        ],
    }
