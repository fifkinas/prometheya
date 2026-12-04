"""The door from home: its cookie, its session rows and the one test of «open» («СК-45»).

A second door, separate from the floor's by construction (P-125 D1). The home
cookie `home_code` is a JWT signed with a key DERIVED from the house key, so
`core.security.verify_token` cannot read it and the verifier here cannot read
a worker cookie; it is scoped to `/api/v1/home`, so a browser never sends it
to a route that acts. Only `api/routers/home.py` depends on `get_home_user`.

Every condition is asked at every request (D3, D8): the switch on «Система»,
the account, its bundle, the password and its chat. A password change, a
switch-off, «Ні», a changed or cleared chat, an archive or a move onto a
management post therefore ends every home session at its next request with
no hook anywhere else. The explicit revokes in `services/home_login.py` keep
the phone's list truthful; they are not what shuts the door.

A session lives `HOME_SESSION_DAYS` from its birth and is never renewed by
use (P-151 A1): a session that renews itself never ends on a computer
somebody forgot.
"""

from __future__ import annotations

import hashlib
import hmac
from datetime import datetime, timedelta
from typing import Literal, NamedTuple

import jwt
from fastapi import Cookie, Depends, HTTPException, Request, Response
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from core import security
from core.ratelimit import client_ip
from core.role_registry import password_2fa_roles
from core.sessions import SEEN_THROTTLE, device_label_from, new_session_id
from core.timeutils import as_aware, now_kyiv
from database.config import get_db
from database.models import AuthSettings, HomeSession, Worker

HOME_SESSION_DAYS = 90
HOME_SESSION_LIFE = timedelta(days=HOME_SESSION_DAYS)
# At most three phones or computers signed in from home per person; the oldest ends.
MAX_LIVE_HOME_SESSIONS = 3

HOME_COOKIE = "home_code"
HOME_COOKIE_PATH = "/api/v1/home"
# The single-use nonce that binds a pending login's poll to the browser that typed the password.
HOME_NONCE_COOKIE = "home_login_nonce"
HOME_TOKEN_TYPE = security.HOME_TOKEN_TYPE
# The label the home key is derived under. A new label is a new key: every home
# cookie in the world dies at once, and no worker cookie is touched.
HOME_KEY_LABEL = b"home-session-v1"

# What a home request reads when its session no longer opens anything. One
# sentence for every reason but the plain end of the ninety days: the person
# on the other side may not be the person, and why the door shut (a new
# password, a lost chat) is nothing a stranger with a stale cookie needs.
HOME_SESSION_ENDED = "Вхід з дому закінчився. Увійдіть ще раз."
HOME_SESSION_EXPIRED = (
    "Вхід з дому діяв 90 днів — введіть пароль ще раз. Забули пароль — задайте новий "
    "на заводі: «Мій профіль» → «Вхід з дому»."
)
HOME_NO_COOKIE = "Потрібна авторизація"

REASON_TRIMMED = "Автоматично (забагато входів з дому)"

ClosedReason = Literal[
    "switch_off",
    "archived",
    "management",
    "promotion",
    "no_password",
    "no_chat",
    "chat_changed",
]


def _home_key() -> bytes:
    """HMAC-SHA256 of the house key over the label: one secret, two doors that cannot meet."""
    return hmac.new(security.SECRET_KEY.encode("utf-8"), HOME_KEY_LABEL, hashlib.sha256).digest()


class HomeClaims(NamedTuple):
    worker_id: int
    version: int
    session_id: str


def create_home_token(worker: Worker, session_id: str, expires_at: datetime) -> str:
    payload: dict[str, object] = {
        "typ": HOME_TOKEN_TYPE,
        "sub": str(worker.id),
        "ver": worker.token_version or 0,
        "sid": session_id,
        "exp": expires_at,
    }
    return jwt.encode(payload, _home_key(), algorithm=security.ALGORITHM)


def verify_home_token(token: str | None) -> HomeClaims | None:
    """The home cookie's claims, or None. A worker cookie fails here twice: key and `typ`.

    `exp` is carried but not enforced here: the row's `expires_at` is the same
    instant and every caller that admits anybody reads the row, so on day 90
    the person reads `HOME_SESSION_EXPIRED` («діяв 90 днів») instead of the
    generic sentence a refused signature would give. The signature, the key
    and the claim's presence are still checked.
    """
    if not token:
        return None
    try:
        payload = jwt.decode(
            token,
            _home_key(),
            algorithms=[security.ALGORITHM],
            options={"verify_exp": False, "require": ["exp"]},
        )
    except jwt.PyJWTError:
        return None
    if payload.get("typ") != HOME_TOKEN_TYPE:
        return None
    sub, sid = payload.get("sub"), payload.get("sid")
    if not isinstance(sub, str) or not sub.isdigit() or not isinstance(sid, str) or not sid:
        return None
    try:
        version = int(payload.get("ver", 0) or 0)
    except (TypeError, ValueError):
        return None
    return HomeClaims(int(sub), version, sid)


async def read_auth_settings(db: AsyncSession) -> AuthSettings | None:
    """The plant's switch row. None reads as «off» everywhere (the migration writes it)."""
    # `populate_existing`: the switch is upserted around the identity map, and a
    # session that read the row before must see what is in force now.
    return (
        await db.execute(
            select(AuthSettings)
            .where(AuthSettings.id == 1)
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()


def home_login_enabled(settings: AuthSettings | None) -> bool:
    return bool(settings is not None and settings.home_login_enabled)


def home_door_open(worker: Worker, settings: AuthSettings | None) -> ClosedReason | None:
    """Why the home door is shut for this person, or None when it is open (D3).

    Asked by the login, by every home request and by the cabinet's state read.
    The last test is what makes the seven paths that empty `tg_chat_id`
    harmless: a chat that left, came back different or moved to a neighbour
    closes the door at the next request with no line in any of them. A chat
    cleared and bound again keeps its id (a private chat's id is the
    person's own), so the password must also be no older than `tg_bound_at`,
    which both bind sites stamp; NULL there means «bound before the column».

    The first condition is the plant's switch OR the person's own
    `entry_without_qr` («СК-49», P-179 A2): a floor person may be let in
    before the door opens to everybody. The other four stand as they were — a
    switched password post still reads the management sentence. Every caller
    reaches the switch through here, never by reading `home_login_enabled`.
    """
    # Imported here: core.security imports the registries the other way round.
    from core.security import promotion_step

    if not (home_login_enabled(settings) or worker.entry_without_qr):
        return "switch_off"
    if worker.archived_at is not None:
        return "archived"
    # The promotion before the bundle (P-154 A3): `promotion_step` answers only
    # inside the bundle, so asked second it could never be reached.
    if promotion_step(worker) is not None:
        return "promotion"
    if worker.system_role in password_2fa_roles():
        return "management"
    if not worker.home_password_hash:
        return "no_password"
    if not worker.tg_chat_id:
        return "no_chat"
    if worker.tg_chat_id != worker.home_password_chat_id:
        return "chat_changed"
    bound_at, set_at = as_aware(worker.tg_bound_at), as_aware(worker.home_password_set_at)
    if bound_at is not None and (set_at is None or set_at < bound_at):
        # The same chat id bound again after a clear: equal ids, a new binding.
        return "chat_changed"
    return None


def _trim(sessions: list[HomeSession], keep_jti: str, at: datetime) -> None:
    """End the oldest live rows beyond the cap; the row just made never counts against it."""
    others = [row for row in sessions if row.jti != keep_jti]
    # Newest first by birth, ties by insertion order: `now()` is one value per transaction.
    others.sort(key=lambda row: (as_aware(row.created_at), row.id or 0), reverse=True)
    for stale in others[MAX_LIVE_HOME_SESSIONS - 1 :]:
        stale.revoked_at = at
        stale.revoked_reason = REASON_TRIMMED


async def live_home_sessions(db: AsyncSession, worker_id: int) -> list[HomeSession]:
    now = now_kyiv()
    return list(
        (
            await db.execute(
                select(HomeSession)
                .where(
                    HomeSession.worker_id == worker_id,
                    HomeSession.revoked_at.is_(None),
                    HomeSession.expires_at > now,
                )
                .order_by(HomeSession.created_at.desc(), HomeSession.id.desc())
            )
        )
        .scalars()
        .all()
    )


class OpenedHomeSession(NamedTuple):
    row: HomeSession
    token: str


async def open_home_session(
    db: AsyncSession, worker: Worker, request: Request, at: datetime | None = None
) -> OpenedHomeSession:
    """Write one `home_sessions` row and mint the cookie that names it.

    The one road to a home session: the login-status success and the PUT that
    sets the password both come here. `at` lets the PUT stamp the row with the
    very clock value it stamped `home_password_set_at` with, so «the row is
    not older than the password» holds by equality (P-151 A1). The caller
    commits; the row is written before the cookie is set.
    """
    born = at or now_kyiv()
    user_agent = request.headers.get("user-agent")
    row = HomeSession(
        worker_id=worker.id,
        jti=new_session_id(),
        device_label=device_label_from(user_agent)[:80],
        user_agent=user_agent[:400] if user_agent else None,
        ip_address=client_ip(request)[:45],
        created_at=born,
        last_seen_at=born,
        expires_at=born + HOME_SESSION_LIFE,
    )
    db.add(row)
    await db.flush()
    _trim(await live_home_sessions(db, worker.id), row.jti, born)
    return OpenedHomeSession(row, create_home_token(worker, row.jti, row.expires_at))


def set_home_cookie(response: Response, token: str) -> None:
    response.set_cookie(
        key=HOME_COOKIE,
        value=token,
        max_age=int(HOME_SESSION_LIFE.total_seconds()),
        httponly=True,
        secure=security.COOKIE_SECURE,
        samesite="lax",
        path=HOME_COOKIE_PATH,
    )


def set_login_nonce_cookie(response: Response, nonce: str, max_age: int) -> None:
    """The browser's half of a pending login: the poll answers only the browser
    holding it. Strict, because nothing but this page's own poll ever needs it."""
    response.set_cookie(
        key=HOME_NONCE_COOKIE,
        value=nonce,
        max_age=max_age,
        httponly=True,
        secure=security.COOKIE_SECURE,
        samesite="strict",
        path=HOME_COOKIE_PATH,
    )


def clear_login_nonce_cookie(response: Response) -> None:
    response.delete_cookie(
        key=HOME_NONCE_COOKIE,
        httponly=True,
        secure=security.COOKIE_SECURE,
        samesite="strict",
        path=HOME_COOKIE_PATH,
    )


def clear_home_cookie(response: Response) -> None:
    response.delete_cookie(
        key=HOME_COOKIE,
        httponly=True,
        secure=security.COOKIE_SECURE,
        samesite="lax",
        path=HOME_COOKIE_PATH,
    )


async def revoke_home_sessions(
    db: AsyncSession, worker_id: int, reason: str, keep_jti: str | None = None
) -> int:
    """End every live home session of a person but `keep_jti`. The caller commits."""
    stmt = (
        update(HomeSession)
        .where(HomeSession.worker_id == worker_id, HomeSession.revoked_at.is_(None))
        .values(revoked_at=now_kyiv(), revoked_reason=reason[:120])
        .execution_options(synchronize_session=False)
    )
    if keep_jti is not None:
        stmt = stmt.where(HomeSession.jti != keep_jti)
    result = await db.execute(stmt)
    return int(getattr(result, "rowcount", 0) or 0)


class HomeUser(NamedTuple):
    worker: Worker
    session: HomeSession


async def get_home_user(
    home_code: str | None = Cookie(None),
    db: AsyncSession = Depends(get_db),
) -> HomeUser:
    """The person a home cookie stands for, asked in D8's order, or a 401.

    cookie → the home verifier → the worker → `ver` equals `token_version` →
    a live row of that worker → the row is not older than the password → the
    door is open (D3). `last_seen_at` moves on the five-minute throttle, the
    only write a home request makes besides `logout`.
    """
    if not home_code:
        raise HTTPException(status_code=401, detail=HOME_NO_COOKIE)
    claims = verify_home_token(home_code)
    if claims is None:
        raise HTTPException(status_code=401, detail=HOME_SESSION_ENDED)
    worker = await db.get(Worker, claims.worker_id)
    if worker is None or not security.session_matches(worker, claims.version):
        raise HTTPException(status_code=401, detail=HOME_SESSION_ENDED)
    row = (
        await db.execute(select(HomeSession).where(HomeSession.jti == claims.session_id))
    ).scalar_one_or_none()
    if row is None or row.worker_id != worker.id or row.revoked_at is not None:
        raise HTTPException(status_code=401, detail=HOME_SESSION_ENDED)
    now = now_kyiv()
    if as_aware(row.expires_at) <= now:
        raise HTTPException(status_code=401, detail=HOME_SESSION_EXPIRED)
    set_at = worker.home_password_set_at
    if set_at is None or as_aware(row.created_at) < as_aware(set_at):
        raise HTTPException(status_code=401, detail=HOME_SESSION_ENDED)
    if home_door_open(worker, await read_auth_settings(db)) is not None:
        raise HTTPException(status_code=401, detail=HOME_SESSION_ENDED)
    seen = as_aware(row.last_seen_at)
    if seen is None or now - seen >= SEEN_THROTTLE:
        row.last_seen_at = now
        await db.commit()
    return HomeUser(worker, row)
