"""
Public routes for the shop-floor screen.

The TV hangs in a public place and has no session at all, so the responses here
are deliberately cut down: name and today's counter, nothing else.
The TV used to call /api/v1/admin/leaderboard with an admin-code header hardcoded
into the bundle, and received payroll numbers and hourly rates.
"""

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from core.ratelimit import RateLimit
from database.config import get_db
from services import admin_service, defect_service, director_service, production_reads

router = APIRouter(prefix="/api/v1/public", tags=["public"])

# No session means no other brake: these two endpoints were the only
# unauthenticated, unlimited queries in the API — an internet client (they are
# reachable through the public name) could hammer the database freely. The TV
# polls once a minute, so 120/min per address is generous headroom.
_public_rate = Depends(RateLimit("public_read", limit=120, window=60))


@router.get("/leaderboard", dependencies=[_public_rate])
async def public_leaderboard(db: AsyncSession = Depends(get_db)):
    data = await admin_service.get_public_leaderboard(db)
    return {"status": "success", "data": data}


@router.get("/shifts/live", dependencies=[_public_rate])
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


@router.get("/quality/today", dependencies=[_public_rate])
async def public_quality_today(db: AsyncSession = Depends(get_db)):
    """Today's scrap share for the shop-floor screen -- three numbers, no names.

    Quality that only management sees is quality nobody on the floor can act on,
    which is why this tile exists at all. It carries no worker names for the
    same reason the leaderboard carries no payroll numbers.
    """
    totals = await defect_service.today_quality_totals(db)
    return {"status": "success", "data": totals}


@router.get("/production-today", dependencies=[_public_rate])
async def public_production_today(db: AsyncSession = Depends(get_db)):
    """Today's scanned floor for the TV -- four counts, no names, no ids.

    Assembled, welded, soldered and ready today. A percent league on a wall
    would be a ranking of named people, which is the one thing this screen is
    never given (plan, batch «З», item «З-8»).
    """
    data = await production_reads.production_today(db)
    return {"status": "success", "data": data}
