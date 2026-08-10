"""
Public routes for the shop-floor screen.

The TV hangs in a public place and has no session at all, so the responses here
are deliberately cut down: name and today's counter, nothing else.
The TV used to call /api/v1/admin/leaderboard with an admin-code header hardcoded
into the bundle, and received payroll numbers and hourly rates.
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
    """Shift submission status -- foreman name, status and time only, no ids."""
    rows = await director_service.get_live_shifts_status(db)
    return {
        "status": "success",
        "data": [
            {
                "foreman_name": r["foreman_name"],
                "status": r["status"],
                "submitted_at": r["submitted_at"],
            }
            for r in rows
        ],
    }
