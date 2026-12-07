"""The door from home and what a home session reads; there is nothing else («СК-45»).

P-125 D6-D7. Every read here calls the service behind the cabinet's own route
with the session's worker id, and the service layer drops any field that
names another person. No instructions, no requests, no attendance mark, no
badge, no PIN, no table, no print, no device list, no socket.

This router depends on `get_home_user` and on nothing that identifies a floor
session; `tests/test_home_login.py` walks it to hold that.
"""

from datetime import date, timedelta
from typing import Any

from fastapi import APIRouter, Cookie, Depends, Query, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from core.home_session import (
    HOME_COOKIE,
    HomeUser,
    clear_home_cookie,
    clear_login_nonce_cookie,
    get_home_user,
    set_home_cookie,
    set_login_nonce_cookie,
    verify_home_token,
)
from core.ratelimit import RateLimit, client_ip
from core.timeutils import as_aware, today_kyiv
from database.config import get_db
from services import home_login, productivity

router = APIRouter(prefix="/api/v1/home", tags=["home"])


def _home_subject(request: Request) -> str:
    """Count a home read against the session, then the address."""
    claims = verify_home_token(request.cookies.get(HOME_COOKIE))
    if claims is None:
        return client_ip(request)
    return f"home-sid:{claims.session_id}"


def _poll_subject(request: Request) -> str:
    return f"home-poll:{request.path_params.get('poll_token', '')}"


class HomeLoginBody(BaseModel):
    contact: str = Field(min_length=3, max_length=120)
    password: str = Field(min_length=1, max_length=200)


@router.post(
    "/login",
    dependencies=[Depends(RateLimit("home_login", limit=20, window=600))],
)
async def home_login_route(
    data: HomeLoginBody,
    request: Request,
    response: Response,
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """The number and the home password; the press in Telegram follows (D6). Public.

    The answer carries this browser's nonce cookie: the poll is refused without it.
    """
    started = await home_login.login(db, data.contact, data.password, request)
    set_login_nonce_cookie(response, started.nonce, home_login.TOKEN_TTL_SECONDS)
    return {"status": "pending", "poll_token": started.poll_token}


@router.post(
    "/login-status/{poll_token}",
    dependencies=[
        Depends(RateLimit("home_login_status", limit=240, window=600, key_by=_poll_subject)),
        Depends(RateLimit("home_login_status_ip", limit=3000, window=600)),
    ],
)
async def home_login_status(
    poll_token: str,
    request: Request,
    response: Response,
    db: AsyncSession = Depends(get_db),
    home_login_nonce: str | None = Cookie(None),
) -> dict[str, Any]:
    """`pending`, `denied`, `expired` or `success`; success sets the cookie once.

    Only for the browser that started the login (its nonce cookie). The cookie
    is cleared only by `success` and `denied`, the two answers reached after the
    nonce matched this poll: an `expired` answer (a stale tab, a record past its
    300 s, another browser's nonce) leaves it to the newer login it may belong to.
    """
    answer = await home_login.login_status(db, poll_token, request, home_login_nonce)
    if answer.status in ("success", "denied"):
        clear_login_nonce_cookie(response)
    if answer.status == "success" and answer.opened is not None:
        set_home_cookie(response, answer.opened.token)
        return {
            "status": "success",
            "expires_at": as_aware(answer.opened.row.expires_at).isoformat(),
        }
    if answer.status == "denied":
        return {"status": "denied", "detail": home_login.DENIED}
    if answer.status == "expired":
        return {"status": "expired", "detail": home_login.EXPIRED}
    return {"status": "pending"}


@router.get(
    "/check",
    dependencies=[Depends(RateLimit("home_read", limit=240, window=600, key_by=_home_subject))],
)
async def home_check(user: HomeUser = Depends(get_home_user)) -> dict[str, Any]:
    return {"status": "success", **home_login.home_check(user)}


@router.get(
    "/profile",
    dependencies=[Depends(RateLimit("home_read", limit=240, window=600, key_by=_home_subject))],
)
async def home_profile(
    user: HomeUser = Depends(get_home_user), db: AsyncSession = Depends(get_db)
) -> dict[str, Any]:
    return {"status": "success", "profile": await home_login.home_profile(db, user)}


@router.get(
    "/pay",
    dependencies=[Depends(RateLimit("home_read", limit=240, window=600, key_by=_home_subject))],
)
async def home_pay(
    month: date | None = None,
    user: HomeUser = Depends(get_home_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    data = await home_login.home_pay(db, user, month or today_kyiv())
    return {"status": "success", "data": data}


@router.get(
    "/requests",
    dependencies=[Depends(RateLimit("home_read", limit=240, window=600, key_by=_home_subject))],
)
async def home_requests(
    user: HomeUser = Depends(get_home_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """«ЗК-2» D3: your own «Звернення» with their answers — reading only.

    Writing one is done at the plant; an upload from an internet-facing door
    is exactly the surface this router exists without.
    """
    return {"status": "success", "requests": await home_login.home_requests(db, user)}


@router.get(
    "/production",
    dependencies=[Depends(RateLimit("home_read", limit=240, window=600, key_by=_home_subject))],
)
async def home_production(
    day: date | None = Query(None, alias="date"),
    user: HomeUser = Depends(get_home_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    data = await home_login.home_production(db, user, day or today_kyiv())
    return {"status": "success", "data": data}


@router.get(
    "/production/days",
    dependencies=[Depends(RateLimit("home_read", limit=240, window=600, key_by=_home_subject))],
)
async def home_scan_days(
    first: date | None = Query(None, alias="from"),
    last: date | None = Query(None, alias="to"),
    user: HomeUser = Depends(get_home_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    end = last or today_kyiv()
    start, end = productivity.bounded(first or end - timedelta(days=91), end)
    return {"status": "success", "data": await home_login.home_scan_days(db, user, start, end)}


@router.post(
    "/logout",
    dependencies=[Depends(RateLimit("home_logout", limit=60, window=600))],
)
async def home_logout(
    response: Response,
    home_code: str | None = Cookie(None),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """End this home session and drop its cookie. Public: a dead cookie must still leave."""
    await home_login.logout(db, home_code)
    clear_home_cookie(response)
    return {"status": "success"}
