import hashlib
import hmac
import logging
import os
import secrets
from datetime import UTC, datetime, timedelta
from typing import Literal, NamedTuple, TypedDict, cast

import jwt
from fastapi import Cookie, Depends, HTTPException, Request, Response
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select

# Hashing lives in a separate, dependency-free module shared by the application
# and the Telegram bot. The re-export stays for call-site compatibility.
from core.errors import PromotionPendingError
from core.passwords import hash_secret, verify_secret

# The rights themselves live in core.permissions and the bundles that hold them
# in core.role_registry; both are re-exported here, because every call site in
# the repository says `from core.security import Permission`.
from core.permissions import PERMISSION_LABELS, Permission, ordered_permissions  # noqa: F401
from core.ratelimit import client_ip
from core.role_registry import (
    BUILTIN_ROLES,
    FULL_AUTHORITY_RANK,
    OFFICE_KEY_PERMISSIONS,
    SUPERVISOR_RANK,
    external_only_dropped,
    hard_requires_dropped,
    is_external_role,
    password_2fa_roles,
    permissions_for_role,
    role_label,
    role_rank,
)
from core.sessions import (
    adopt_legacy_cookie,
    extend_session,
    live_session,
    proved_today,
    session_id_for_cookie,
    touch_session,
)
from core.spec_registry import spec_label
from core.worker_status import INTERNSHIP_FAILED
from database.config import get_db
from database.models import KioskSettings, Worker

# The token signing key. This used to have a default value right there in the code --
# so anyone with access to the repository could forge a token for any payroll
# number. The application now refuses to start at all without JWT_SECRET_KEY.
SECRET_KEY = os.getenv("JWT_SECRET_KEY", "").strip()
if not SECRET_KEY:
    raise RuntimeError(
        "КРИТИЧНА ПОМИЛКА: змінна JWT_SECRET_KEY не задана. "
        "Згенеруйте ключ (`openssl rand -hex 32`) і додайте його в GitHub Secrets."
    )
if len(SECRET_KEY) < 32:
    raise RuntimeError(
        "КРИТИЧНА ПОМИЛКА: JWT_SECRET_KEY закороткий - потрібно щонайменше 32 символи."
    )

logger = logging.getLogger("prometheya.security")

ALGORITHM = "HS256"
# The `typ` claim of a home cookie (core/home_session.py), refused by both verifiers here.
HOME_TOKEN_TYPE = "home"  # noqa: S105 — a claim value, not a secret

# Worker session lifetime. It was 30 days for everyone -- far too long for an
# account that grants access to payroll data; a worker re-scans the QR anyway.
ACCESS_TOKEN_EXPIRE_MINUTES = int(os.getenv("ACCESS_TOKEN_EXPIRE_MINUTES", 60 * 12))

# Password + Telegram 2FA holders keep their session much longer (owner
# decision, 2026-08-15): the director and foremen had to log in again every
# single morning. Their credential is strong, and token_version still revokes
# every outstanding cookie the moment a role changes.
#
# Seven days, not thirty (owner decision, 22.08.2026). While the plant runs on
# plain HTTP the cookie crosses the factory network in clear text on every
# request, and thirty days is how long a copy of it would have been worth
# something. Nobody signs in weekly because of it: `session_renewal` below
# pushes the expiry back on activity, so the number that actually changed is
# how long a login FORGOTTEN on a tablet survives — a week instead of a month.
MANAGEMENT_SESSION_EXPIRE_MINUTES = int(os.getenv("MANAGEMENT_SESSION_EXPIRE_MINUTES", 60 * 24 * 7))

# A session is renewed once less than this share of its life is left. Half is
# the cheap end of the trade: a manager who opens the panel at any point in the
# second half of the week never notices the limit, and the cookie is re-minted
# at most once per half-window instead of on every request.
SESSION_RENEW_BELOW_FRACTION = 0.5


def parse_cookie_secure(raw: str) -> bool:
    """The one reading of the COOKIE_SECURE variable (core/e2e_two_factor.py
    refuses on a superset of it; tests/test_e2e_two_factor.py pins that)."""
    return raw.lower() in ("1", "true", "yes")


# Cookie flags. secure=True is switched on with a single variable once the plant
# has HTTPS; for now it stays off deliberately.
COOKIE_SECURE = parse_cookie_secure(os.getenv("COOKIE_SECURE", "false"))
# cast, not validation: whatever is configured goes to Starlette exactly as it
# does today. The annotation exists so `**COOKIE_PARAMS` type-checks against
# set_cookie — a plain dict of mixed values unpacks as `object` into every
# parameter, which is how a cookie could have been set with the wrong flags
# and nothing would have said so.
COOKIE_SAMESITE = cast(Literal["lax", "strict", "none"], os.getenv("COOKIE_SAMESITE", "lax"))


class CookieDeleteParams(TypedDict):
    """Every flag a session cookie carries except its name.

    Deleting a cookie means sending the same flags it was set with, or the
    browser does not recognise it as the same cookie and leaves it in place.
    Splitting the shape in two rather than dropping "key" from a copy is what
    makes that a rule the type checker holds: add a flag above and the delete
    side stops compiling until it carries it too.
    """

    httponly: bool
    secure: bool
    samesite: Literal["lax", "strict", "none"]
    path: str


class CookieParams(CookieDeleteParams):
    """The flags every session cookie is set with, unpacked at five call sites.

    One shape, one definition. The four login routes and the sliding renewal in
    `get_current_user` all set the SAME cookie, and a flag that drifted between
    them — `secure` on one path and not another — would be invisible until a
    browser silently stopped sending it.
    """

    key: str


COOKIE_PARAMS: CookieParams = {
    "key": "worker_code",
    "httponly": True,
    "secure": COOKIE_SECURE,
    "samesite": COOKIE_SAMESITE,
    "path": "/",
}

COOKIE_DELETE_PARAMS: CookieDeleteParams = {
    "httponly": COOKIE_PARAMS["httponly"],
    "secure": COOKIE_PARAMS["secure"],
    "samesite": COOKIE_PARAMS["samesite"],
    "path": COOKIE_PARAMS["path"],
}

# «СК-30»: the phone's own cookie, which outlives every session on it. 400 days
# is the browsers' cap, and each login renews it, so a phone in daily use never
# reaches it. Strictly `lax` whatever COOKIE_SAMESITE says: the login arrives from
# a link opened by a scan, and a stricter setting would make every phone new.
DEVICE_COOKIE_MAX_AGE = 400 * 24 * 60 * 60
DEVICE_COOKIE_PARAMS: CookieParams = {
    "key": "worker_device",
    "httponly": True,
    "secure": COOKIE_SECURE,
    "samesite": "lax",
    "path": "/",
}

# The kiosk cookie. The LAN gate keeps the internet out of the QR flow, but
# inside the plant nothing tied the kiosk to a *registered* device: anyone on
# the factory wifi could open /tablet on their own phone, show a genuine QR to
# a worker, and print under that worker's payroll number from their pocket.
# TABLET_KIOSK_PASSWORD is what a wall tablet trades for this cookie; it is
# read through kiosk_password_is_set() / kiosk_password_matches() below rather
# than captured here, so the secret never sits in a module attribute.
#
# A year: a wall tablet must not start asking the shift for a password because
# a cookie quietly aged out overnight.
KIOSK_SESSION_EXPIRE_MINUTES = int(os.getenv("KIOSK_SESSION_EXPIRE_MINUTES", 60 * 24 * 365))
# A development stack's way past the locked gate (M2-21a): `kiosk_open_without_password`.
KIOSK_OPEN_FLAG = "KIOSK_OPEN_WITHOUT_PASSWORD"

KIOSK_COOKIE_PARAMS: CookieParams = {
    "key": "kiosk_token",
    "httponly": True,
    "secure": COOKIE_SECURE,
    "samesite": COOKIE_SAMESITE,
    "path": "/",
}

# Above this, a session that rides an unencrypted network is worth saying out
# loud about. Seven days is both the shipped default and the number the runbook
# proposes, so the line below stays silent unless a plant raises the variable.
LONG_SESSION_WARNING_DAYS = 7


def session_security_warnings() -> list[str]:
    """
    What the session settings cost right now, in words, once per start.

    `COOKIE_SECURE=false` is the CORRECT setting while the plant runs on plain
    HTTP: a `secure` cookie is never sent over HTTP at all, so switching it on
    early locks every manager out of the panel. It is also the setting under
    which every management cookie crosses the factory network in clear text on
    every request, and both of those are true at the same time.

    So this is not a lint and not an error — it is the runtime saying which
    trade it is currently making, in the deploy log, where the person who can
    change it will see it. The whole switch is one variable and step 4 of
    `docs/https-runbook.md`.

    Returns the lines rather than logging them so a test can read them.
    """
    if COOKIE_SECURE:
        return []

    lines = [
        "[БЕЗПЕКА] COOKIE_SECURE вимкнено - сесійна кука йде мережею заводу "
        "відкритим текстом. Так і має бути, поки сайт працює по HTTP; "
        "вмикати разом із сертифікатом (docs/https-runbook.md, крок 4).",
    ]
    days = MANAGEMENT_SESSION_EXPIRE_MINUTES // (60 * 24)
    if days > LONG_SESSION_WARNING_DAYS:
        lines.append(
            f"[БЕЗПЕКА] Управлінська сесія живе {days} дн. без шифрування. "
            f"Перехопленої куки вистачить на {days} дн. - поки немає HTTPS, "
            f"варто зменшити MANAGEMENT_SESSION_EXPIRE_MINUTES."
        )
    return lines


# The access map as it ships in the image. Since batch 10 the live one is a
# pair of tables the director edits (core/role_registry.py); these three names
# are the fallback that table falls back TO, and they are what the migration
# seeds it from. Production code must read the registry — `permissions_for`,
# `password_2fa_roles()`, `management_roles()` — or a bundle created this
# morning grants nothing. Structural tests read these to pin what ships.
ROLE_PERMISSIONS = {code: list(role.permissions) for code, role in BUILTIN_ROLES.items()}

# Roles for which a linked Telegram account is mandatory (the second factor).
MANAGEMENT_ROLES = tuple(code for code, role in BUILTIN_ROLES.items() if role.is_management)

# Roles that hold a password + Telegram 2FA and may work off the factory LAN.
# `senior` («старший зварник/паяльщик») is deliberately here but NOT in
# MANAGEMENT_ROLES: seniors log in like management, yet they stay line workers
# everywhere else — «авто-явка» default rows, no elite/control-panel, absent from
# «Статуси бригадирів» and management broadcasts.
PASSWORD_2FA_ROLES = tuple(code for code, role in BUILTIN_ROLES.items() if role.long_session)


def session_expire_minutes(system_role: str) -> int:
    """
    How long a freshly minted session lives, by role.

    Only plain workers get the short lifetime («щоб тільки worker викидало»):
    their sole credential is a QR scan on the factory floor, so the cookie is
    cheap to reissue and dangerous to keep. Everyone who logged in with a
    password + Telegram keeps the long session. Both the JWT expiry and the
    cookie max_age MUST come from here, or the browser and the token disagree
    about when the login died.
    """
    if system_role in password_2fa_roles():
        return MANAGEMENT_SESSION_EXPIRE_MINUTES
    return ACCESS_TOKEN_EXPIRE_MINUTES


def payroll_number(user: "Worker") -> str:
    """The person's payroll number, refusing a card that has none.

    `workers.unique_code` is nullable in the schema and every caller here needs
    a string: it goes into a Redis key, onto the tablet over the socket, and
    into the print log. Whatever it is passed, it must never be NULL --
    `Worker.unique_code == None` renders as IS NULL, so a card with no number
    silently matches whichever other card also has none.

    Signed-in users cannot trip this: `get_current_user` resolves the row BY
    the number in the cookie. The paths that find somebody by phone or e-mail
    can, and for them a card with no number is a card nobody can be signed in
    as, which is what this says out loud.
    """
    if user.unique_code is None:
        raise HTTPException(
            status_code=409,
            detail="Картка співробітника без табельного номера. Зверніться до керівника.",
        )
    return user.unique_code


def _overlay(user: "Worker", column: str) -> set[Permission]:
    """One of the two per-person arrays, decoded. Unknown codes are skipped
    with a warning rather than refused — the same rule `_read_roles` applies
    to role_permissions rows, and for the same reason: a right removed from
    the code leaves values behind, and a person must still be able to sign in.

    getattr with a default, because tests build bare Worker objects that never
    touched the database and hold None where the schema holds `'{}'`.
    """
    decoded: set[Permission] = set()
    for code in getattr(user, column, None) or []:
        try:
            decoded.add(Permission(code))
        except ValueError:
            logger.warning(f"[ПРАВА] Невідоме право «{code}» у {column} працівника {user.id}")
    return decoded


def permissions_for(user: "Worker") -> list[Permission]:
    """The single place effective permissions are computed.

    The bundle's grants, plus the person's own granted_permissions, minus
    their revoked_permissions — in that order, so a revocation beats a bundle
    row and a grant never resurrects what was revoked (the CHECK constraint
    keeps the two arrays disjoint anyway). Then the external-only drop, and
    since «БХ-2c» the one hard pair (`permissions.HARD_REQUIRES`). Every
    consumer - route guards, the WebSocket subscribe check, session
    responses - must call this rather than
    reading a role map, or the per-person overlay silently stops applying
    there. The old is_elite override lives on as an ordinary
    ACCESS_CONTROL_PANEL row in granted_permissions.

    Synchronous, and it must stay that way: half its callers hold no database
    session. The bundle comes from the registry cache, which the API refreshes
    after every edit and on a 60 s timer; the two arrays are columns of the
    Worker row already in hand.
    """
    # «БХ-2c»: the one enforced dependency (`permissions.HARD_REQUIRES`).
    # `manage_pay_rates` does not act while `export_salary` is absent, so a
    # personal revoke of the payroll takes the pay rules with it everywhere.
    held = hard_requires_dropped(_switched_on(user))
    return list(ordered_permissions(held))


def _switched_on(user: "Worker") -> list[Permission]:
    """What the stored state switches on: the bundle, the overlay, the external-only drop.

    Everything `permissions_for` does except the hard pairs, so the two
    agree by construction on every right no pair holds back.
    """
    perms = set(permissions_for_role(user.system_role))
    perms |= _overlay(user, "granted_permissions")
    perms -= _overlay(user, "revoked_permissions")
    # «ЗВ-4»: an external-only right counts on an outside partner's bundle
    # only, so a `granted_permissions` row written past the service on a staff
    # card opens nothing (`role_registry.EXTERNAL_ONLY_PERMISSIONS`).
    return external_only_dropped(perms, is_external_role(user.system_role))


def held_back_by_hard_pairs(user: "Worker") -> list[Permission]:
    """The rights this person's stored state switches on that a hard pair holds back.

    «БХ-2c» review: the dossier's «Права» tab draws a row from what acts, so
    `manage_pay_rates` stored on beside a revoked `export_salary` read as
    switched off, and pressing it «on» journalled a grant over nothing. The
    tab draws these rows as on, and its hint says what they wait for.
    `permissions_for` stays the only answer to what acts. Synchronous like
    it, in declaration order, empty for almost everybody.
    """
    acting = set(permissions_for(user))
    return list(ordered_permissions(p for p in _switched_on(user) if p not in acting))


def verify_password(plain_password: str, hashed_password: str) -> bool:
    return verify_secret(plain_password, hashed_password)


def get_password_hash(password: str) -> str:
    return hash_secret(password)


def create_access_token(data: dict, expires_delta: timedelta | None = None) -> str:
    to_encode = data.copy()
    # timezone.utc rather than datetime.utcnow(): the latter returns a naive time
    # and is deprecated as of Python 3.12.
    expire = datetime.now(UTC) + (expires_delta if expires_delta else timedelta(minutes=15))
    to_encode.update({"exp": expire})
    return jwt.encode(to_encode, SECRET_KEY, algorithm=ALGORITHM)


class TokenClaims(NamedTuple):
    """What a session cookie says about itself.

    A named tuple rather than three loose returns: `session_id` was added in
    batch 21 and every call site had to be visited anyway, so this is the last
    time adding a claim means rewriting an unpacking somewhere.
    """

    code: str
    version: int
    # The `worker_sessions` row this cookie belongs to, or None for a cookie
    # minted before that table existed. None is not an error and must never be
    # treated as one — see core/sessions.py.
    session_id: str | None


def create_session_token(
    worker: "Worker", expires_delta: timedelta, session_id: str | None = None
) -> str:
    """
    The session cookie payload: identity, the revocation counter, the device.

    Every login path must mint its cookie here. A call site assembling its own
    {"sub": …} would issue version-less tokens — they read as version 0 and
    die on the holder's first role change, which is correct, but they would
    also never carry a bumped version, locking the person out forever.

    `session_id` is the `worker_sessions` row that lets ONE device be signed
    out. It is optional because two callers legitimately have no new device to
    record: re-minting a cookie after a role change keeps the device it was
    already on, and passes the id it read off the old cookie.
    """
    payload: dict[str, object] = {"sub": worker.unique_code, "ver": worker.token_version or 0}
    if session_id:
        payload["sid"] = session_id
    return create_access_token(payload, expires_delta)


def session_renewal(
    worker: "Worker", token: str, session_id: str | None = None
) -> tuple[str, int] | None:
    """
    A fresh (token, minutes) for a session worth pushing back, else None.

    The week-long management session is short enough to be safe on a plain-HTTP
    network only because it is also renewed: a director working every day must
    never be signed out mid-week, while a login left on a tablet in the office
    must die on its own. Those two are the same setting once the clock restarts
    on activity, which is what this does — called from `get_current_user`, so
    any authenticated request counts as activity, not just a visit to the panel.

    Deliberately NOT for plain workers. Their whole credential is a QR scan on
    the factory floor and the tablet they scan at is shared, so a session that
    kept sliding forward would end the shift belonging to whoever touched it
    last. Twelve fixed hours, then scan again.

    Two cases renew. Past halfway is the ordinary one. Longer than a full
    lifetime is the other, and it is what carries the fleet over this change:
    a cookie minted under the old thirty-day setting is trimmed to a week the
    first time its holder does anything, instead of outliving the decision by
    three weeks.

    `session_id` is carried straight through. A renewal is the SAME device
    still being used, not a new sign-in: minting a fresh row here would fill
    the list with a line per half-week and none of them would be the phone the
    person is holding.
    """
    if worker.system_role not in password_2fa_roles():
        return None
    minutes = session_expire_minutes(worker.system_role)

    try:
        payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
    except jwt.PyJWTError:
        return None
    exp = payload.get("exp")
    if not isinstance(exp, int | float):
        return None

    full = timedelta(minutes=minutes)
    remaining = datetime.fromtimestamp(float(exp), UTC) - datetime.now(UTC)
    if full * (1 - SESSION_RENEW_BELOW_FRACTION) < remaining <= full:
        return None

    return create_session_token(worker, full, session_id=session_id), minutes


def token_expiry(token: str) -> datetime | None:
    """When this cookie dies, or None if it does not say.

    A second decode of a token `verify_token` has already checked, and worth
    it: the only caller is the legacy-cookie adoption below, which runs for
    cookies minted before 26.08.2026 and for nothing else. Widening TokenClaims
    would have put the field on the hot path of every request in the plant to
    serve a case that ages out within the week.
    """
    try:
        payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
    except jwt.PyJWTError:
        return None
    exp = payload.get("exp")
    if not isinstance(exp, int | float):
        return None
    return datetime.fromtimestamp(float(exp), UTC)


_long_session_flag_warned: set[str] = set()


def warn_if_long_session_flag_cleared(system_role: str) -> None:
    """Say so when a role that ships long-lived has had the flag taken off it.

    `password_2fa_roles()` is read live from `roles.long_session`, so clearing
    that tick in «Системні ролі» switches session adoption off for a whole
    management bundle without a line of code changing. Everybody holding the
    role then finds «Пристрої» empty and no cause anywhere: adoption is not
    failing, it is not being attempted.

    Once per role per process. The condition is true on every request such a
    person makes -- their cookie never gains a `sid`, because that is the very
    thing being skipped -- and a dashboard fires dozens on load.
    """
    code = system_role or ""
    if code in _long_session_flag_warned:
        return
    record = BUILTIN_ROLES.get(code)
    if record is None or not record.long_session:
        return
    _long_session_flag_warned.add(code)
    logger.warning(
        "Role %s ships with long_session but the roles table has it cleared: "
        "no device is being recorded for anybody holding it",
        code,
    )


def verify_token(token: str) -> TokenClaims:
    """Strict check: raises 401.

    A token minted before the "ver" claim existed reads as version 0 — exactly
    the backfilled column value, so nothing breaks until a deliberate bump. One
    minted before "sid" reads as None, which is a cookie from before the device
    list and is honoured on the strength of "ver" alone.
    """
    try:
        payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
    except jwt.ExpiredSignatureError:
        raise HTTPException(status_code=401, detail="Час дії токена вичерпано")
    except jwt.PyJWTError:
        raise HTTPException(status_code=401, detail="Недійсний токен")

    sub = payload.get("sub")
    # A home cookie is signed with another key and never decodes here; the
    # `typ` test is the belt to that, should the keys ever be confused («СК-45»).
    if not sub or not isinstance(sub, str) or payload.get("typ") == HOME_TOKEN_TYPE:
        raise HTTPException(status_code=401, detail="Недійсний токен")
    return TokenClaims(sub, int(payload.get("ver", 0) or 0), _session_claim(payload))


def _session_claim(payload: dict) -> str | None:
    """The `sid`, if the cookie carries one that is the right shape.

    Shape-checked here rather than at the query: the value goes into a WHERE
    on an indexed column, and a claim that is a list or a number would be a
    type error deep inside SQLAlchemy instead of an ordinary «no such session».
    """
    sid = payload.get("sid")
    return sid if isinstance(sid, str) and sid else None


def verify_token_safe(token: str | None) -> TokenClaims | None:
    """
    Soft check: returns None instead of raising.

    Needed where an expired or forged cookie must not lock a user out forever: the
    caller gets the chance to clear the cookie and show the login form.
    verify_token used to raise in those places, which made the cookie-clearing
    branch unreachable and meant the registration form never appeared again.
    """
    if not token:
        return None
    try:
        payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
    except jwt.PyJWTError:
        return None
    sub = payload.get("sub")
    if not sub or not isinstance(sub, str) or payload.get("typ") == HOME_TOKEN_TYPE:
        return None
    return TokenClaims(sub, int(payload.get("ver", 0) or 0), _session_claim(payload))


def session_matches(worker: "Worker", token_version: int) -> bool:
    """One comparison, one home: does this token still govern this account?"""
    return token_version == (worker.token_version or 0)


# The kiosk password's home moved from the TABLET_KIOSK_PASSWORD variable to
# the `kiosk_settings` row on 28.08.2026, so the owner can change it from the
# panel instead of asking for a GitHub secret and a deploy. This snapshot is
# `core/printer_registry.py`'s trade a third time, with one addition: until
# the first successful read, every function below answers from the variable
# exactly as it did before the table existed. That floor is what keeps every
# existing test that monkeypatches the variable behaving as before, and it is
# why none of the signatures here changed. It no longer opens anything: since
# M2-21a (F9, F18) an empty floor is «no password in force», which locks.
class KioskSnapshot(NamedTuple):
    """What the kiosk checks run on once the database has spoken."""

    # bcrypt, or None for «no password set» — every gate locked (M2-21a).
    password_hash: str | None
    # The value a valid cookie must carry as `kiosk_ver`. Compared, never
    # derived: a random tag says nothing about the password, and replacing it
    # is how a password change revokes every year-long cookie at once.
    version_tag: str


_kiosk_snapshot: KioskSnapshot | None = None


async def refresh_kiosk_settings(db: AsyncSession) -> None:
    """
    Pull the kiosk password row into the in-process snapshot.

    Called at startup, after every write to the row, and on a timer
    (`kiosk_service.reload_kiosk_settings`, M2-21a): the timer is how a startup
    read that failed recovers without a restart. A failed read keeps the last
    snapshot, or the env floor if there never was one, because a database
    hiccup must not flip every wall tablet in the plant between locked and
    unlocked. With no snapshot and an empty floor the gates stay locked until a
    read succeeds. One backend replica, same as the role and printer caches.
    """
    global _kiosk_snapshot
    try:
        res = await db.execute(select(KioskSettings).where(KioskSettings.id == 1))
        row = res.scalar_one_or_none()
    except Exception as e:  # any read failure means "keep the floor"
        logger.warning("[KIOSK] the kiosk password row was not read: %s", e)
        return
    if row is None:
        # The table exists and is empty: the migration has not seeded it.
        # The env floor is still the truth, so leave the snapshot alone.
        return
    _kiosk_snapshot = KioskSnapshot(row.password_hash, row.version_tag)


def kiosk_password_is_set() -> bool:
    """
    Whether the plant configured a kiosk password at all.

    Read through a function, not captured at import, so the tests can set the
    variable without reimporting half the application — and so the database
    snapshot can take over from the variable without call sites noticing.
    """
    if _kiosk_snapshot is not None:
        return _kiosk_snapshot.password_hash is not None
    return bool(os.getenv("TABLET_KIOSK_PASSWORD", "").strip())


def kiosk_open_without_password() -> bool:
    """
    Whether this stack opted out of the kiosk gate while no password is in force.

    A developer's stack, by `KIOSK_OPEN_WITHOUT_PASSWORD=1`. Refused under
    `APP_ENV=production`, which deploy.yml writes on every deploy: the flag then
    does nothing but make the boot say so (`kiosk_gate_report`). It never
    widens a stack that has a password: `kiosk_token_is_valid` asks this only
    after `kiosk_password_is_set` said no.
    """
    if os.getenv(KIOSK_OPEN_FLAG, "").strip() != "1":
        return False
    return os.getenv("APP_ENV", "").strip().lower() != "production"


def kiosk_gate_report() -> tuple[int, str] | None:
    """
    What the boot says about the kiosk gate: (log level, line), or None for nothing.

    Asked after the database has spoken: at import time only the env floor is
    visible, and since the password moved into `kiosk_settings` an empty
    variable is the normal state, not an alarm. A flag refused in production is
    a line and a locked gate, never a dead backend: stopping the boot would take
    the whole plant down over a setting that opens nothing.
    """
    flag_set = os.getenv(KIOSK_OPEN_FLAG, "").strip() == "1"
    if flag_set and not kiosk_open_without_password():
        return (
            logging.CRITICAL,
            f"[KIOSK] {KIOSK_OPEN_FLAG}=1 is refused under APP_ENV=production: the flag "
            "is ignored. Remove it from the environment.",
        )
    if kiosk_password_is_set():
        return None
    if flag_set:
        return (
            logging.WARNING,
            f"[KIOSK] no kiosk password in force and {KIOSK_OPEN_FLAG}=1: every device on "
            "the LAN acts as a kiosk. A development stack only.",
        )
    return (
        logging.CRITICAL,
        "[KIOSK] no kiosk password in force: every kiosk and station gate is locked. "
        "Set one in the panel: «Система» → «Пароль планшетів».",
    )


def kiosk_password_matches(candidate: str) -> bool:
    """
    Whether this is the kiosk password currently in force.

    The secret stays inside this module — call sites pass a candidate and get
    a yes or no, so it never has to be read into a router to be checked.

    Against the database it is a bcrypt check (`core/passwords`). Against the
    env floor it is compared as UTF-8 bytes, for the reason `core.passwords`
    already carries: `compare_digest` on `str` accepts ASCII only and raises
    TypeError on anything else. So one Cyrillic character typed on a wall
    tablet answered 500 instead of «невірний пароль» — and a kiosk password
    SET in Cyrillic would have made every unlock attempt in the plant fail
    that way, with no device ever able to show a QR again.
    """
    if _kiosk_snapshot is not None:
        return verify_secret(candidate, _kiosk_snapshot.password_hash)
    expected = os.getenv("TABLET_KIOSK_PASSWORD", "").strip()
    if not expected:
        return False
    return secrets.compare_digest(candidate.encode("utf-8"), expected.encode("utf-8"))


def kiosk_password_fingerprint() -> str:
    """
    Which kiosk password a token was minted against.

    The tokens last a year, so changing the password used to revoke nothing at
    all. Every tablet unlocked before the change kept working, which meant a
    leaked password could not be taken back — the one thing changing a
    password is supposed to do.

    From the database this is the stored `version_tag`: random, replaced on
    every password write, carrying nothing about the password itself. The
    migration seeds it with the env floor's value below, which is what keeps
    the tablets' existing cookies alive across the cutover.

    The env floor derives it instead of storing it: a keyed hash rather than a
    counter, so there is nothing for the owner to remember to bump. Keyed with
    the JWT secret, so a stolen cookie cannot be used to guess the password
    offline: without that secret the fingerprint is not reproducible. And if
    the JWT secret itself is rotated, every kiosk token fails on its signature
    anyway, which is the same answer by a different road.

    Sixteen hex characters — enough to tell two passwords apart, short enough
    to be worth nobody's time as a target. The seeding migration
    (`kiosk password moves to the database`) replicates this derivation
    byte for byte; change one and you have changed both.
    """
    if _kiosk_snapshot is not None:
        return _kiosk_snapshot.version_tag
    secret = os.getenv("TABLET_KIOSK_PASSWORD", "").strip()
    digest = hmac.new(SECRET_KEY.encode("utf-8"), secret.encode("utf-8"), hashlib.sha256)
    return digest.hexdigest()[:16]


def create_kiosk_token(tid: str | None = None, table: str | None = None) -> str:
    """
    Mint the cookie a wall tablet keeps in exchange for the password.

    `tid` is this device's identity, and it is minted here rather than accepted
    from the client for one reason: it is what `send_auth_success` addresses. A
    tablet id a device could name for itself would let any device on the LAN
    claim a neighbour's id and receive the unlock meant for it. It is passed in
    only by the server re-minting a cookie it already read (`pc_beat`, «СК-28»;
    `tablet_beat` and `tablet_home_beat`, «СК-38»), so the identity a device had
    survives the re-mint.

    `tbl` («СК-28») is the table this cookie is bound to: the code the lock
    card was typed at, or the table a move from «Пристрої» sent the page to.
    Absent for the wall tablet, for a table tablet unlocked on the bare
    `/station` and not yet put on a table, and for every cookie minted before
    the claim.

    `kiosk_ver` is which password this was bought with — see above.
    """
    claims = {
        "sub": "kiosk",
        "typ": "kiosk",
        "tid": tid or secrets.token_urlsafe(9),
        "kiosk_ver": kiosk_password_fingerprint(),
    }
    if table:
        claims["tbl"] = table.strip().lower()
    return create_access_token(
        claims, expires_delta=timedelta(minutes=KIOSK_SESSION_EXPIRE_MINUTES)
    )


def kiosk_token_is_valid(token: str | None) -> bool:
    """
    Whether this cookie authorises a device to act as a kiosk.

    `typ` is checked explicitly. The cookie names differ already
    (`worker_code` vs `kiosk_token`), but a worker's token must never widen
    into a kiosk grant just because someone copies one cookie into the other's
    name — the claim is what decides, not where the string was found.

    `kiosk_ver` must name the password in force right now. That is what makes
    changing the kiosk password mean something: these cookies last a year, so
    without it a device unlocked in January still showed QR codes in December
    on a password that had been changed in between, and a leak could not be
    taken back. The cost is that changing the password asks every tablet in
    the plant for it once — which is exactly what changing it should do.

    With no password in force every gate is locked (M2-21a, F9 + F18): never
    set, cleared, or a startup read that failed with an empty floor. A device
    on the LAN must not become a kiosk because a setting is missing. The one
    exception is a development stack's explicit opt-in
    (`kiosk_open_without_password`), refused in production.
    """
    if not kiosk_password_is_set():
        return kiosk_open_without_password()
    if not token:
        return False
    try:
        payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
    except jwt.PyJWTError:
        return False
    if payload.get("typ") != "kiosk":
        return False
    # compare_digest on two str: both sides are hex from hexdigest(), so ASCII
    # is guaranteed here in a way it is not for a password (A-20, C-4).
    return secrets.compare_digest(str(payload.get("kiosk_ver", "")), kiosk_password_fingerprint())


def kiosk_device_id(token: str | None) -> str | None:
    """
    Which wall tablet this kiosk cookie belongs to, or None if it is not one.

    Tokens minted before `tid` existed fall back to a hash of the cookie itself.
    That is stable across reconnects, which is the whole point, and it means the
    plant does not have to walk round every tablet re-entering the password on
    the day this ships. Two tablets that unlocked in the same second hold
    identical legacy cookies and would therefore share an id — re-unlocking
    either one mints a real `tid` and separates them.
    """
    if not token:
        return None
    try:
        payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
    except jwt.PyJWTError:
        return None
    if payload.get("typ") != "kiosk":
        return None
    tid = payload.get("tid")
    if isinstance(tid, str) and tid:
        return tid
    return "legacy-" + hashlib.sha256(token.encode()).hexdigest()[:16]


def kiosk_table(token: str | None) -> str | None:
    """
    The table this kiosk cookie is bound to («СК-28»), or None.

    The claim is the server's own word: written at the lock card from the
    station's code, or re-written by the beat that delivers a move from
    «Пристрої». None for a cookie that is not a valid kiosk token (signature,
    expiry, `typ`), for the wall tablet's, and for one minted before the claim.
    Whether the cookie still authorises is `kiosk_token_is_valid`'s question.
    """
    if not token:
        return None
    try:
        payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
    except jwt.PyJWTError:
        return None
    if payload.get("typ") != "kiosk":
        return None
    table = payload.get("tbl")
    return table if isinstance(table, str) and table else None


# --------------------------------------------------------------------------
# «Дивитися сайт очима іншого» — the second cookie («К-N15», owner, 11.09.2026,
# question 18a)
# --------------------------------------------------------------------------
#
# A SECOND cookie beside the worker one, never a replacement for it. Putting
# the target's payroll number into the session cookie is the obvious shape and
# it is wrong twice over: `sid` names a `worker_sessions` row that belongs to
# the actor, so the device check in `get_current_user` would refuse the
# re-minted cookie — and if a write ever did get through, the journal would
# sign it with the target's name. Here the real cookie is untouched, every
# write is refused below, and both journal lines are signed by the actor.

# Thirty minutes (owner, question 18a). Long enough to walk through somebody's
# screens, short enough that a cookie left behind on a laptop is not a way
# into another person's view of the plant tomorrow morning.
VIEW_AS_EXPIRE_MINUTES = int(os.getenv("VIEW_AS_EXPIRE_MINUTES", 30))

VIEW_AS_COOKIE_PARAMS: CookieParams = {
    "key": "view_as",
    "httponly": True,
    "secure": COOKIE_SECURE,
    "samesite": COOKIE_SAMESITE,
    "path": "/",
}

VIEW_AS_COOKIE_DELETE_PARAMS: CookieDeleteParams = {
    "httponly": VIEW_AS_COOKIE_PARAMS["httponly"],
    "secure": VIEW_AS_COOKIE_PARAMS["secure"],
    "samesite": VIEW_AS_COOKIE_PARAMS["samesite"],
    "path": VIEW_AS_COOKIE_PARAMS["path"],
}

# Said to a request that tried to change something while wearing somebody
# else's screen. It names the repair as well as the cause: the banner has by
# then been on screen for minutes, and the first thing a person does with a
# refusal is look for the way out of it.
VIEW_AS_WRITE_REFUSAL = (
    "Режим перегляду очима іншого: змінювати дані в ньому не можна. Вийдіть із режиму і повторіть."
)

# The one route a request in the mode may reach with a method other than GET.
# Without the exception the way OUT of the mode would be refused by the mode
# itself, and the only escape from a httponly cookie would be the browser's
# own settings.
VIEW_AS_EXIT_PATH = "/api/v1/admin/view-as"


class ViewAsClaims(NamedTuple):
    """What a `view_as` cookie says: whose screen, whose session, until when."""

    # The payroll number being looked AT.
    target: str
    # The payroll number doing the looking — checked against the real cookie's
    # owner on every request, so the cookie is worth nothing in anybody else's
    # browser.
    actor: str
    # The actor's device, or None for a cookie minted on a pre-sessions login.
    session_id: str | None
    expires_at: datetime


def create_view_as_token(actor: Worker, target: Worker, session_id: str | None) -> str:
    """Mint the thirty-minute second cookie.

    `typ` is checked on the way back in. The cookie names differ already
    (`view_as` vs `worker_code`), but a session cookie must never widen into a
    view-as grant just because somebody copied one string into the other's
    name — the claim decides, not where the string was found. The kiosk cookie
    above carries `typ` for exactly this reason.
    """
    payload: dict[str, object] = {
        "sub": target.unique_code,
        "typ": "view_as",
        "act": actor.unique_code,
    }
    if session_id:
        payload["sid"] = session_id
    return create_access_token(payload, expires_delta=timedelta(minutes=VIEW_AS_EXPIRE_MINUTES))


def read_view_as_claims(token: str | None) -> ViewAsClaims | None:
    """The cookie's claims, or None for anything that is not a live view-as token.

    Soft like `verify_token_safe`, and it has to be: this cookie rides beside a
    perfectly good session, and an expired or forged one must cost the person
    the MODE, never the session. Every caller treats None as «there is no mode
    here» and carries on with the real user.
    """
    if not token:
        return None
    try:
        payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
    except jwt.PyJWTError:
        return None
    if payload.get("typ") != "view_as":
        return None
    target = payload.get("sub")
    actor = payload.get("act")
    exp = payload.get("exp")
    if not isinstance(target, str) or not target:
        return None
    if not isinstance(actor, str) or not actor:
        return None
    if not isinstance(exp, int | float):
        return None
    return ViewAsClaims(
        target=target,
        actor=actor,
        session_id=_session_claim(payload),
        expires_at=datetime.fromtimestamp(float(exp), UTC),
    )


def wearable_rights(user: "Worker") -> set[Permission]:
    """What another person's screen may show this one: what they hold, plus
    what their key gives.

    A right of `OFFICE_KEY_PERMISSIONS` («Ж-16b») sits on HR's bundle and on
    nobody's above her. Read as a right the director lacks, it would shut HR's
    screen to the director and to the programmer. At FULL_AUTHORITY_RANK the
    ladder gives them the same act on every card, so nothing on that screen is
    refused to them. Below it the ladder does refuse: a shift lead holds the
    key too, and would read the director's source photograph through a foreman
    he had ticked the right for.
    """
    held = set(permissions_for(user))
    if (
        Permission.ASSIGN_OFFICE_POSTS in held
        and role_rank(user.system_role) >= FULL_AUTHORITY_RANK
    ):
        held |= set(OFFICE_KEY_PERMISSIONS)
    return held


async def view_as_target(
    db: AsyncSession, token: str | None, real_user: Worker, session_id: str | None
) -> tuple[Worker, ViewAsClaims] | None:
    """The person this request is looking at, or None when there is no live mode.

    Six questions, asked in this order on every request, and none of them is
    answered once at the door:

    - the cookie is a real, unexpired view-as token;
    - it names THIS person and THIS device, so a copy taken from one browser
      into another buys nothing — the thief would have to hold the actor's
      session cookie as well, and then they are the actor;
    - the actor still holds `view_as_other`. Taking the right away ends every
      mode in flight on the holder's next request, which is what makes one
      tick in «Системні ролі» an actual revocation;
    - the actor's bundle still stands at SUPERVISOR_RANK or above («К-N15b»,
      owner 12.09.2026 — rank 6 until «Х-2» of 07.10.2026). `role_service`
      will not put this key any lower, but a personal grant survives a
      demotion and a post change can carry the overlay across, so the rank is
      re-read rather than assumed;
    - the target is somebody who can be looked at at all: not archived, and
      not the actor themselves;
    - the target holds no right the actor does not. Rank is not a superset
      relation over rights, and this is the question that stops a screen from
      handing over what the wearer's own bundle refuses him — re-asked here
      because either side's rights can change while the cookie is alive.

    A mode that fails any of them dies quietly: this returns None, the caller
    clears the cookie, and the actor goes on working. Losing the mode must
    never cost somebody their session.

    Shared by `get_current_user` and by the two session routes that read the
    cookie without going through it, so the mode cannot be live on one and
    absent on the other.
    """
    claims = read_view_as_claims(token)
    if claims is None:
        return None
    if claims.actor != real_user.unique_code or claims.session_id != session_id:
        return None
    actor_rights = set(permissions_for(real_user))
    if Permission.VIEW_AS_OTHER not in actor_rights:
        return None
    if role_rank(real_user.system_role) < SUPERVISOR_RANK:
        return None
    res = await db.execute(select(Worker).where(Worker.unique_code == claims.target))
    target = res.scalar_one_or_none()
    if target is None or target.archived_at is not None or target.id == real_user.id:
        return None
    if not set(permissions_for(target)) <= wearable_rights(real_user):
        return None
    return target, claims


def resolved_session_id(session_id: str | None, role: str, worker_code: str) -> str | None:
    """The device id `get_current_user` would read from this very cookie.

    For a routine cookie this is just its own `sid`. It exists for the other
    kind: a pre-26.08 cookie carries no `sid` and is ADOPTED on sight, under an
    id derived from the cookie itself (`session_id_for_cookie`), so it is that
    ADOPTED id the mode was minted with and that `get_current_user` compares
    against. A route reading `worker_code` by hand would compare against the raw
    `None`, find no mode, and report `viewing_as: null` — every screen in the
    panel answering as somebody else while the one strip that says so stays
    dark, which is precisely the failure the banner exists to prevent.

    The role condition is the same one adoption itself applies: a worker's cookie
    is never adopted, so for them a missing `sid` really is None.
    """
    if session_id is not None:
        return session_id
    if role in password_2fa_roles():
        return session_id_for_cookie(worker_code)
    return None


class ViewAsState(NamedTuple):
    """`request.state.viewing_as`: who is looking, at whom, until when."""

    actor: Worker
    target: Worker
    expires_at: datetime


def viewing_as_of(request: Request) -> ViewAsState | None:
    """The view-as mode this request is being served under, or None.

    `getattr` with a default for the same reason as `session_id_of`: the state
    is set by one dependency, and a route reached another way must read None
    rather than raise AttributeError.
    """
    return getattr(request.state, "viewing_as", None)


# Said to somebody holding a cookie for an account that has been archived.
#
# Deliberately NOT reused by the two login doors. Both of those answer an
# archived account exactly as they answer an unknown one, because a login
# screen that can tell «цей номер був, але він в архіві» from «такого немає» is
# a directory of who left. Here the person has already proved who they are
# with a signed cookie, so there is nothing left to disclose and every reason
# to say what happened.
ARCHIVED_ACCOUNT_DETAIL = "Обліковий запис переведено в архів. Зверніться до кадровика."

# The same refusal for somebody whose trial ended badly, and it exists because
# the word above may not be written about them (the owner, 12.09.2026, «К-N16b»).
# This was the last door still writing it: every screen learned the rule and
# this one did not, so the person read «в архіві» about themselves at the only
# moment the system speaks to them directly. It carries what the other sentence
# carries — what happened, and who can undo it.
TRIAL_ENDED_ACCOUNT_DETAIL = "Стажування не пройдено, доступ закрито. Зверніться до кадровика."


# «Х-4»: the routes a person with a promotion pending may reach — the
# promotion screen's own two, and the role notice it is drawn over. Every
# other route answers PromotionPendingError (`get_current_user`).
PROMOTION_PATHS = frozenset(
    {
        "/api/v1/auth/profile/promotion",
        "/api/v1/auth/profile/promotion/password",
        "/api/v1/auth/role-notice",
        "/api/v1/auth/role-notice/ack",
    }
)


def promotion_step(user: Worker) -> Literal["password", "telegram"] | None:
    """What a password + Telegram wearer still lacks, or None when nothing.

    The password first: the bot asks for it when it links an account, so
    Telegram cannot come before it. A PIN still waiting to be upgraded to a
    hash counts as a password — it is one, typed before `password_hash`
    existed. Outside those bundles nothing is pending, whatever the columns
    say: a worker signs in by the floor, not by either.
    """
    if user.system_role not in password_2fa_roles():
        return None
    if not user.password_hash and not user.pin_code:
        return "password"
    if not user.tg_chat_id:
        return "telegram"
    return None


def promotion_post_label(user: Worker) -> str:
    """The post the screen names — the dictionary's word for it, the bundle's
    when the person wears a bundle with no post (a builtin)."""
    spec = user.specialization
    label = spec_label(spec) if spec else None
    return label or role_label(user.system_role)


def promotion_pending_detail(user: Worker, step: str) -> str:
    """The sentence a client that cannot draw the screen shows instead of it."""
    post = promotion_post_label(user)
    if step == "password":
        return f"Вас підвищено до «{post}»: придумайте пароль і підключіть Telegram."
    return f"Посада «{post}» входить через Telegram: підключіть бота, щоб продовжити."


class RequestReader(NamedTuple):
    """`request.state.reader`: whom this request answers, for the floor on the wire.

    A copy of the three fields and not the row: a refusal rolls the session
    back, and an expired row cannot be read once the route is over.
    """

    id: int
    full_name: str
    system_role: str | None


async def get_current_user(
    request: Request,
    response: Response,
    worker_code: str = Cookie(None),
    db: AsyncSession = Depends(get_db),
) -> Worker:
    """
    The only way to identify a user is the signed cookie.

    An `admin-code` header carrying a raw payroll number used to be accepted too.
    Numbers are handed out sequentially (001, 002, ...), so `curl -H 'admin-code: 001'`
    granted full super_admin rights with no password at all, bypassing JWT, the PIN
    and Telegram 2FA. That path is gone entirely.
    """
    if not worker_code:
        raise HTTPException(status_code=401, detail="Потрібна авторизація")

    claims = verify_token(worker_code)

    stmt = select(Worker).where(Worker.unique_code == claims.code)
    result = await db.execute(stmt)
    user = result.scalar_one_or_none()

    if not user:
        raise HTTPException(status_code=401, detail="Сесія недійсна")

    # Somebody the plant has parted with is not somebody the plant is signed in
    # as. `admin_archive.archive` revokes the sessions, bumps `token_version`
    # and closes the table they were standing at, so a live cookie is already
    # refused two checks below — this is the belt to that braces, and it is
    # what makes `archived_at` mean something to authentication at all. Until
    # it was added the column was a roster filter and nothing else: every
    # screen hid the person, and their password and Telegram went on working
    # from anywhere.
    if user.archived_at is not None:
        # Which of the two endings, because they are not one fact and the word
        # «архів» belongs to only one of them. A NULL reason is somebody
        # archived before the column existed: «Звільнений» is the truth about
        # them, so they read the sentence they have always read.
        if user.archive_reason == INTERNSHIP_FAILED:
            raise HTTPException(status_code=403, detail=TRIAL_ENDED_ACCOUNT_DETAIL)
        raise HTTPException(status_code=403, detail=ARCHIVED_ACCOUNT_DETAIL)

    # A role change bumps token_version, so a cookie minted before the change
    # dies here — a demoted director does not keep director access for the
    # rest of the cookie's 12 h just because the browser still holds it.
    if not session_matches(user, claims.version):
        raise HTTPException(status_code=401, detail="Сесія недійсна")

    # The per-device half of the same question. A cookie naming a session the
    # person has ended is refused here and nowhere else, so the «Вийти» button
    # on one device takes effect on that device's very next request.
    #
    # `sid is None` is NOT a failure: every cookie the plant held before
    # a9f4d21e6b70 has no claim, and refusing those would have signed the whole
    # shift out on deploy morning. They are governed by `ver`, as they always
    # were, and disappear on their own within the week.
    device = None
    if claims.session_id is not None:
        device = await live_session(db, claims.session_id)
        if device is None:
            raise HTTPException(status_code=401, detail="Сесія недійсна")
        if device.worker_id != user.id:
            # The cookie is signed, so this cannot happen by tampering -- only
            # by a session row being re-pointed, which nothing does. Refused
            # rather than trusted, because the alternative to checking is
            # letting one person's device stamp another person's list.
            raise HTTPException(status_code=401, detail="Сесія недійсна")

    # The live bundle list, not the shipped constant: a role created this
    # morning with long_session must demand Telegram like the rest of them.
    long_session_roles = password_2fa_roles()

    # «Х-4» (08.10.2026): a person promoted into a password + Telegram post
    # keeps the session they were signed in with — the owner's «не выкидывать»
    # — and holds none of the new post's rights until both are in place. Every
    # route but the promotion screen's own answers PromotionPendingError, which
    # is what the old «БЕЗПЕКА: Профіль керівника має бути в Telegram!» became:
    # a director who unlinked the bot lands on the same screen at step two.
    #
    # Two refusals come first. A table session (a PIN or a badge at a station)
    # is a shared screen, and a password is never set there — the seat stays,
    # the session does not. And a person with no password yet is still holding
    # the worker's cookie they were promoted with, whose only credential was
    # the plant floor: setting the password from anywhere else is refused the
    # way a worker's cookie is.
    pending = promotion_step(user)
    if pending is not None:
        if device is not None and device.station_code is not None:
            raise HTTPException(status_code=401, detail="Сесія недійсна")
        # «СК-24»: the plant floor was the LAN; since P-10/P-11 it is a fresh
        # table code spent today on this very device.
        if pending == "password" and not proved_today(device.proved_at if device else None):
            raise HTTPException(status_code=403, detail=FLOOR_PROOF_REFUSAL)
        if request.url.path not in PROMOTION_PATHS:
            raise PromotionPendingError(
                promotion_pending_detail(user, pending),
                step=pending,
                post=promotion_post_label(user),
                reset=bool(user.password_reset_required),
            )

    # The geo-split that lived here — a plain worker's cookie honoured only from
    # the factory LAN — left with «СК-24» (P-10/P-11, the owner on «В-63»): the
    # phones are off the plant's network by design, so the network can no
    # longer be the proof. A worker's cookie now READS its own cabinet from
    # anywhere for its twelve hours, and every route that ACTS on the floor
    # asks `require_floor_proof` below for a fresh table code spent today on
    # this device instead.

    # A cookie from before the device list, taken onto it.
    #
    # Sessions shipped on 26.08.2026 and every cookie older than that carries
    # no `sid`. Those keep working — that is the promise a9f4d21e6b70 made and
    # the `sid is None` branch above keeps — but they are invisible in
    # «Пристрої», and the people most likely to still hold one are exactly the
    # people who have not had to sign in: the owner opened his own device list
    # and found it empty (report, 27.08.2026). «Перезайдіть» is a workaround,
    # and a poor one for a screen you visit BECAUSE you suspect a session you
    # did not open.
    #
    # Three things make writing the row here safe:
    #
    # - the clock does not move. The cookie is re-minted for the time it had
    #   left, so an upgrade is not a quiet extension of a week-long session.
    # - the id is derived from the cookie rather than random, so the burst of
    #   requests a dashboard fires on load all compute the same one and the
    #   insert collapses to a single row (see `session_id_for_cookie`).
    # - it is after every refusal above, so a request that is about to be 401'd
    #   or 403'd never leaves a device behind.
    #
    # Long-session roles only. A worker's cookie is twelve fixed hours from a
    # QR scan, they have no device list to appear in, and re-issuing their
    # cookie on a shared tablet is the one thing `session_renewal` refuses to
    # do for good reason.
    #
    # Nor a promotion still pending: the cookie is the worker's, and adopting
    # or renewing it here would hand the person a management session's month
    # before they have a password to sign in with.
    stamped = False
    session_id = claims.session_id
    adopted_until: datetime | None = None
    if session_id is None and user.system_role in long_session_roles and pending is None:
        expires_at = token_expiry(worker_code)
        if expires_at is None:
            # A signed cookie with no readable `exp`. There is no honest row to
            # write -- the column says when the session dies -- so the cookie
            # goes on working and stays off the list. Logged because the only
            # symptom is a device list that is emptier than it should be, and
            # a screen you visit to check for a session you did not open is a
            # poor place to find out something was skipped in silence.
            logger.warning(
                "Session adoption skipped for %s: the cookie carries no readable expiry",
                user.unique_code,
            )
        else:
            device = await adopt_legacy_cookie(db, user, request, worker_code, expires_at)
            if device is None:
                # Only a rolled-back concurrent insert reaches here. Harmless
                # once -- the next request adopts the same cookie to the same
                # derived id -- and a real defect if it repeats.
                logger.warning(
                    "Session adoption failed for %s: the row could not be established",
                    user.unique_code,
                )
            else:
                session_id = device.jti
                adopted_until = expires_at
                logger.info(
                    "Adopted a pre-sessions cookie for %s onto device %s",
                    user.unique_code,
                    device.jti,
                )
    elif session_id is None:
        warn_if_long_session_flag_cleared(user.system_role)

    # Activity pushes a management session back (see `session_renewal`). It
    # happens here, after every check above has passed, so a cookie that is
    # about to be refused is never re-issued on the way out — a demoted
    # director does not leave with a fresh week of the role they just lost.
    #
    # `session_id`, not `claims.session_id`: a cookie adopted a moment ago has
    # one now, and a renewal that dropped it would undo the adoption in the
    # same response.
    renewed = None if pending is not None else session_renewal(user, worker_code, session_id)
    if renewed is not None:
        token, minutes = renewed
        response.set_cookie(value=token, max_age=minutes * 60, **COOKIE_PARAMS)
        if device is not None:
            # The row has to move with the cookie, or the device list says the
            # session died on Tuesday while the browser goes on working until
            # Friday — and the nightly prune deletes the row out from under a
            # live login.
            extend_session(device, timedelta(minutes=minutes))
            stamped = True
    elif adopted_until is not None:
        # Nothing was due to be renewed, so the adoption hands the cookie back
        # itself — for exactly the time the old one had left. One Set-Cookie
        # per response either way: a renewal already carries the new `sid`,
        # and a second header for the same name would be two answers to one
        # question.
        left = adopted_until - datetime.now(UTC)
        response.set_cookie(
            value=create_session_token(user, left, session_id=session_id),
            max_age=max(int(left.total_seconds()), 0),
            **COOKIE_PARAMS,
        )
        stamped = True

    if device is not None:
        stamped = touch_session(device) or stamped

    # Committed here rather than left for the route, because most routes that
    # reach this point are GETs that never commit anything and the stamp would
    # be dropped on the floor. Rare by construction: `touch_session` writes at
    # most once per SEEN_THROTTLE per device, and a renewal at most once per
    # half a session. `expire_on_commit=False`, so nothing loaded above is
    # invalidated by it.
    if stamped:
        await db.commit()

    # Published for the two routes that re-mint a cookie for somebody already
    # signed in (a role change, a bundle edit that reaches the actor). They
    # must carry the SAME `sid` through, or every role change would leave a
    # phantom device in the list and the real one dead.
    request.state.session_id = session_id
    # «Т-1»: the table a PIN or a badge opened this device at, or None. Read
    # by `refuse_table_session`, which keeps money off a shared screen.
    request.state.station_code = device.station_code if device is not None else None
    # «СК-24»: when a fresh table code last proved this device, for
    # `require_floor_proof`. None for a cookie that names no device.
    request.state.proved_at = device.proved_at if device is not None else None

    # «Дивитися сайт очима іншого» («К-N15»), and deliberately the last thing
    # this dependency does. By here the REAL user has passed the archive check,
    # the version check, the device check, the Telegram rule and the LAN rule,
    # so the mode can only ever be worn by a session that was already good —
    # and the substitution is a return value, never a different `sub` fed back
    # through the checks above.
    view_as_cookie = request.cookies.get(VIEW_AS_COOKIE_PARAMS["key"])
    if view_as_cookie:
        seen = await view_as_target(db, view_as_cookie, user, session_id)
        if seen is None:
            # Expired, forged, carried in from another session, or the right
            # has been taken away since it was minted. Losing the mode must
            # never cost somebody their session, so the real user goes on
            # working — and the dead cookie leaves the browser instead of
            # being asked about on every request for the next half hour.
            response.delete_cookie(key=VIEW_AS_COOKIE_PARAMS["key"], **VIEW_AS_COOKIE_DELETE_PARAMS)
        else:
            target, view_claims = seen
            # The exit route is the single exception: it is a DELETE, and it
            # is what turns the mode off.
            exiting = request.method == "DELETE" and request.url.path == VIEW_AS_EXIT_PATH
            if request.method != "GET" and not exiting:
                raise HTTPException(status_code=403, detail=VIEW_AS_WRITE_REFUSAL)
            request.state.viewing_as = ViewAsState(
                actor=user, target=target, expires_at=view_claims.expires_at
            )
            user = target

    # «Ж-15c»: the person the answer is drawn for, the viewed one in the mode.
    request.state.reader = RequestReader(user.id, user.full_name, user.system_role)
    return user


def session_id_of(request: Request) -> str | None:
    """The device this request arrived on, as `get_current_user` read it.

    `getattr` with a default rather than a bare attribute: the state is only
    set by that dependency, and a route reached another way (or a unit test
    calling the function directly) must get None rather than AttributeError.
    """
    return getattr(request.state, "session_id", None)


# «СК-24» (P-10/P-11, decided on Fable 30.10.2026): the refusal of a route that
# acts on the floor to a worker's session no fresh table code has proved today.
FLOOR_PROOF_REFUSAL = "Спочатку відскануйте код зі столу - так завод бачить, що ви тут"


def floor_proof_required(user: Worker) -> bool:
    """Whether this person's acts on the floor need a fresh table code today.

    Exactly the people the LAN rule used to hold: everybody whose bundle does
    not sign in with a password and Telegram, and a promoted person who has no
    password yet (the cookie is still the worker's). Management keeps working
    from anywhere, as it always has — its credential never was the floor.
    """
    return user.system_role not in password_2fa_roles() or promotion_step(user) is not None


async def require_floor_proof(
    request: Request, current_user: Worker = Depends(get_current_user)
) -> Worker:
    """`get_current_user`, refused unless a fresh table code proved this device today («СК-24»).

    The proof is the session row's `proved_at`, stamped when a code drawn on a
    table's screen (or the wall kiosk's) is spent or claimed at a live station
    socket — the kiosk side is still LAN-only and kiosk-cookie-only, so the
    code IS presence. «Today» is the station day: from 06:00 Kyiv. A stolen
    cookie off the plant therefore reads its owner's cabinet and acts nowhere,
    unless the owner already proved the session at a table today.
    """
    if floor_proof_required(current_user) and not proved_today(
        getattr(request.state, "proved_at", None)
    ):
        raise HTTPException(status_code=403, detail=FLOOR_PROOF_REFUSAL)
    return current_user


def cookie_session_subject(request: Request) -> str:
    """Count an ask against the DEVICE asking, then the person, then the address («СК-24»).

    The `sid` signed into the worker cookie, so two phones of one person are
    two counters and a shared hall Wi-Fi address is none of them; a cookie
    from before the device list falls back to its payroll number, and no
    cookie at all to the address. `verify_token_safe`: the limiter runs before
    `get_current_user`, which answers a bad cookie better.
    """
    claims = verify_token_safe(request.cookies.get("worker_code"))
    if claims is None:
        return client_ip(request)
    return f"sid:{claims.session_id}" if claims.session_id else f"worker:{claims.code}"


# «Т-1» (owner, 27.09.2026): «деньги — только на своём телефоне».
TABLE_SESSION_NO_PAY = "Виплати відкриваються лише на вашому телефоні."
TABLE_SESSION_NO_PROFILE = "Профіль і контакти відкриваються лише на вашому телефоні."


def is_table_session(request: Request) -> bool:
    """Whether this request's session was opened at a table by a PIN or a badge («Т-1»).

    Read after `get_current_user` has run: it is what puts the session's
    `station_code` on the request.
    """
    return bool(getattr(request.state, "station_code", None))


async def refuse_table_session(
    request: Request, current_user: Worker = Depends(get_current_user)
) -> Worker:
    """`get_current_user`, refused on a device a table PIN or a badge opened («Т-1»).

    A table's screen is shared: the person who badged in at 07:00 may have
    walked off, and whoever stands there next reads what is open. So the reads
    that show hryvnias take their user through this, and a table session is
    answered with one sentence that names where the money is.
    """
    if is_table_session(request):
        raise HTTPException(status_code=403, detail=TABLE_SESSION_NO_PAY)
    return current_user


async def refuse_table_session_profile(
    request: Request, current_user: Worker = Depends(get_current_user)
) -> Worker:
    """The same door for the profile: a phone number and an e-mail stay off a shared screen."""
    if is_table_session(request):
        raise HTTPException(status_code=403, detail=TABLE_SESSION_NO_PROFILE)
    return current_user


class RequirePermission:
    def __init__(self, required_permission: Permission):
        self.required_permission = required_permission

    async def __call__(self, user: Worker = Depends(get_current_user)) -> Worker:
        user_permissions = permissions_for(user)
        if self.required_permission not in user_permissions:
            raise HTTPException(
                status_code=403,
                detail=f"Відмова в доступі. Потрібне право: {self.required_permission.value}",
            )
        return user


class RequireAnyPermission:
    """One route, two doors: hold any one of these rights and you are let in.

    Added for «Р-15» (24.09.2026), where the post editor gained a narrow right
    beside the wide one it always had. The alternative -- a second route for the
    narrow right -- would have been two URLs writing the same column, and the
    service would still have had to tell them apart to know which rules to
    apply. So the gate admits both and the service asks which door this was.

    The refusal names every right that would have opened it, because a person
    who is told «потрібне право: X» when Y would also have done goes and asks
    the director for the wrong one.
    """

    def __init__(self, *required: Permission):
        if not required:
            raise ValueError("a gate that requires nothing is not a gate")
        self.required = required

    async def __call__(self, user: Worker = Depends(get_current_user)) -> Worker:
        held = permissions_for(user)
        if not any(permission in held for permission in self.required):
            names = " або ".join(permission.value for permission in self.required)
            raise HTTPException(
                status_code=403,
                detail=f"Відмова в доступі. Потрібне право: {names}",
            )
        return user


class RequireRank:
    """A door by rank, not by a right: «И-6», 08.10.2026.

    For a page that belongs to whoever stands at a rung of the ladder and to
    nobody below it, whatever is ticked on their card -- the personnel board
    is the shift lead's, the director's and the programmer's (batch «Х», the
    owner's answer of 07.10.2026). A right would be one more tick in
    «Права посади» that must never be ticked below rank 5; a rank cannot be
    ticked.

    Under view-as `get_current_user` answers the viewed person, so the door
    reads the viewed person's rank -- the same rule as every other door.
    """

    def __init__(self, rank: int, refusal: str):
        self.rank = rank
        self.refusal = refusal

    async def __call__(self, user: Worker = Depends(get_current_user)) -> Worker:
        if role_rank(user.system_role) < self.rank:
            raise HTTPException(status_code=403, detail=self.refusal)
        return user


class RequireProgrammer:
    """A door for the «Програміст» card alone: «И-1», 18.10.2026.

    «Директор» and «Програміст» share rank 6, so `RequireRank` cannot tell them
    apart; the programmer stands above by role code only («Х-3»,
    `services.admin_authority.wears_programmer`), and this door asks exactly
    that. A right was the alternative and was rejected in the design: a tick in
    the matrix that only one bundle may ever hold, seeded by a migration of its
    own, to serve one card (the backup card in «Система»).

    Under view-as `get_current_user` answers the viewed person, so a programmer
    looking through a director's screen meets the director's refusal -- the
    same rule as every other door.
    """

    def __init__(self, refusal: str):
        self.refusal = refusal

    async def __call__(self, user: Worker = Depends(get_current_user)) -> Worker:
        # Imported here: services.admin_authority imports this module.
        from services.admin_authority import wears_programmer

        if not wears_programmer(user):
            raise HTTPException(status_code=403, detail=self.refusal)
        return user
