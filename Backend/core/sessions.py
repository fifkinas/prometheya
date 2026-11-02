"""The devices a person is signed in on, and how one of them is signed out.

`workers.token_version` is the revocation this system was born with: bump it
and every cookie the person holds dies at once. It is the right answer to a
demotion and the wrong answer to «я заходив з чужого телефона» — ending that
one phone should not also sign the foreman out of the tablet in his hand.

So the cookie carries a `sid` and `worker_sessions` holds one row per signed-in
device. Everything here is about that table: writing a row at login, keeping it
honest about when it was last used, listing it in words the person recognises,
and ending one, the others, or all of them.

Three rules the rest of the code depends on:

* **A token without a `sid` is still valid.** Every cookie the plant held on
  deploy day was minted before the claim existed. They are governed by
  `token_version` as before and are invisible here — see `a9f4d21e6b70`.
* **A row is never deleted to end a session.** `revoked_at` is stamped instead,
  because «цей телефон вийшов о 14:20» is the answer somebody asking about a
  strange device actually needs. `prune_expired` deletes a row only once the
  session is over and a month has passed since it was last used.
* **The label is computed once, at login.** It is what a person recognises
  their own device by, and it must not change under them because the parser
  improved.
"""

from __future__ import annotations

import hashlib
import secrets
from datetime import UTC, datetime, timedelta
from typing import Any, cast

from fastapi import Request
from sqlalchemy import ColumnElement, CursorResult, and_, delete, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from core.geo_signal import Geo, place_line
from core.netpolicy import ip_on_factory_lan
from core.ratelimit import client_ip
from core.timeutils import now_kyiv, start_of_day_kyiv, to_kyiv
from database.models import Worker, WorkerSession

# How stale `last_seen_at` is allowed to get before a request pays for a write.
# Every authenticated request could stamp it, and on a plant where the panel
# polls every few seconds that is a write per poll for a field nobody reads
# more precisely than «сьогодні о 14:20».
SEEN_THROTTLE = timedelta(minutes=5)

# The cap on rows per person. Not a security limit -- a device is only added by
# a successful login -- but a list nobody can read is a list nobody checks, and
# a shared tablet that is scanned at fifty times a day would otherwise bury the
# one line that matters. The oldest live rows are ended to make room, with the
# reason saying so.
MAX_LIVE_SESSIONS = 20

# The hour the station day starts («СК-24»): a proof from before it is
# yesterday's. The same number as `production_service.SHIFT_STARTS_HOUR`.
STATION_DAY_STARTS_HOUR = 6


def _now() -> datetime:
    return datetime.now(UTC)


def _aware(value: datetime | None) -> datetime | None:
    """A timestamp that can be compared with `_now()`.

    Every column here is `TIMESTAMP WITH TIME ZONE`, so psycopg hands back an
    aware value -- but a row built in memory by a test, or read back through a
    driver configured otherwise, is naive, and comparing the two raises
    TypeError somewhere far from the cause. UTC is the right assumption: it is
    what every writer in this module stores.
    """
    if value is None or value.tzinfo is not None:
        return value
    return value.replace(tzinfo=UTC)


def new_session_id() -> str:
    """The `sid` claim. Random and meaningless on purpose.

    It travels in a cookie that crosses the plant network in clear text while
    the factory is still on HTTP, so it must not be derived from the payroll
    number, the login time or anything else worth learning from a copy of it.
    """
    return secrets.token_hex(16)


# --- What the person reads in the list -------------------------------------
#
# Order matters in both lists: the first match wins, so the more specific
# string has to come first. Every Chrome on Android also says "Mobile Safari",
# and every Edge also says "Chrome".
_SYSTEMS: tuple[tuple[str, str], ...] = (
    ("android", "Android"),
    ("iphone", "iPhone"),
    ("ipad", "iPad"),
    ("windows", "Windows"),
    ("macintosh", "Mac"),
    ("mac os", "Mac"),
    ("cros", "ChromeOS"),
    ("linux", "Linux"),
)

_BROWSERS: tuple[tuple[str, str], ...] = (
    ("edg/", "Edge"),
    ("opr/", "Opera"),
    ("yabrowser", "Yandex"),
    ("samsungbrowser", "Samsung Internet"),
    ("firefox", "Firefox"),
    ("chrome", "Chrome"),
    ("safari", "Safari"),
)

UNKNOWN_DEVICE = "Невідомий пристрій"


def device_label_from(user_agent: str | None) -> str:
    """«Chrome на Android», or the honest admission that we cannot tell.

    Deliberately crude. A full user-agent library would be a dependency on the
    auth path for a string whose whole job is to let somebody recognise their
    own phone in a list of two. What it must never do is guess confidently and
    wrongly: «Невідомий пристрій» beside a login time is more useful than the
    name of a browser that was never there.
    """
    if not user_agent:
        return UNKNOWN_DEVICE
    ua = user_agent.lower()

    system = next((label for needle, label in _SYSTEMS if needle in ua), None)
    browser = next((label for needle, label in _BROWSERS if needle in ua), None)

    if browser and system:
        return f"{browser} на {system}"
    if browser:
        return browser
    if system:
        return system
    return UNKNOWN_DEVICE


async def open_session(
    db: AsyncSession,
    worker: Worker,
    request: Request | None,
    lifetime: timedelta,
    *,
    proved: bool = False,
    proved_station_code: str | None = None,
    geo: Geo | None = None,
    device_id: int | None = None,
) -> str:
    """Record a device and return the `sid` its cookie will carry.

    Called by every login path, before the token is minted, because the token
    has to carry the id of a row that already exists -- a cookie naming a
    session that was never written is a cookie `get_current_user` refuses, and
    the person would be handed a login that does not work.

    `proved` («СК-24»): the login spent a fresh code at a live screen, so the
    device is proved at the plant from this moment (`mark_proved`).
    `device_id` («СК-30»): the known phone behind this session, so forgetting
    the phone can end it.
    """
    user_agent = request.headers.get("user-agent") if request is not None else None
    address = client_ip(request) if request is not None else None

    session = WorkerSession(
        worker_id=worker.id,
        jti=new_session_id(),
        device_label=device_label_from(user_agent),
        # The column is 400 wide and a hostile client can send far more.
        user_agent=(user_agent or "")[:400] or None,
        ip_address=(address or "")[:45] or None,
        expires_at=_now() + lifetime,
        device_id=device_id,
    )
    if proved:
        mark_proved(session, proved_station_code)
    if geo is not None:
        record_geo(session, geo)
    db.add(session)
    await db.flush()
    await _trim_to_cap(db, worker.id, keep_jti=session.jti)
    return session.jti


def mark_proved(
    session: WorkerSession, station_code: str | None, at: datetime | None = None
) -> None:
    """A fresh code from a screen proved this device at the plant («СК-24»).

    `station_code` is the table whose screen showed the code, or None for the
    wall kiosk. No flush -- the caller's write and this one land together.
    """
    session.proved_at = at or _now()
    session.proved_station_code = station_code


def record_geo(session: WorkerSession, geo: Geo) -> None:
    """The position the phone reported with its claim («СК-25»): the latest wins."""
    session.geo_state = geo.state
    session.geo_lat = geo.lat
    session.geo_lon = geo.lon
    session.geo_accuracy_m = geo.accuracy_m


async def prove_device(
    db: AsyncSession,
    jti: str | None,
    station_code: str | None,
    geo: Geo | None = None,
) -> None:
    """Stamp an existing device row proved now, with the position it sent («СК-24», «СК-25»).

    The UPDATE twin of `mark_proved` + `record_geo` for a device that already
    exists -- a live cookie scanning a table's code. No flush, no commit: it
    lands with the caller's write. A cookie that names no row changes nothing.
    """
    if not jti:
        return
    values: dict[str, object] = {"proved_at": _now(), "proved_station_code": station_code}
    if geo is not None:
        values.update(
            geo_state=geo.state, geo_lat=geo.lat, geo_lon=geo.lon, geo_accuracy_m=geo.accuracy_m
        )
    await db.execute(
        update(WorkerSession)
        .where(WorkerSession.jti == jti)
        .values(**values)
        .execution_options(synchronize_session=False)
    )


async def device_proved_today(db: AsyncSession, jti: str | None) -> bool:
    """Whether this device's row carries a proof from the current station day."""
    if not jti:
        return False
    stamp = (
        await db.execute(select(WorkerSession.proved_at).where(WorkerSession.jti == jti))
    ).scalar_one_or_none()
    return proved_today(stamp)


def station_day_start(at: datetime | None = None) -> datetime:
    """The start of the station day `at` falls in: 06:00 Kyiv, the floor's own boundary.

    `production_service.SHIFT_STARTS_HOUR` is the plant's one number for it;
    spelled here as `STATION_DAY_STARTS_HOUR` because `core` does not import
    `services`, and `tests/test_floor_proof.py` holds the two equal.
    """
    moment = to_kyiv(at) if at is not None else now_kyiv()
    start = start_of_day_kyiv(moment.date()) + timedelta(hours=STATION_DAY_STARTS_HOUR)
    return start if moment >= start else start - timedelta(days=1)


def proved_today(proved_at: datetime | None, at: datetime | None = None) -> bool:
    """Whether a session's proof belongs to the current station day."""
    stamp = _aware(proved_at)
    if stamp is None:
        return False
    return stamp >= station_day_start(at)


def session_id_for_cookie(token: str) -> str:
    """The `sid` a pre-sessions cookie is adopted under. Derived, not random.

    The one place in this module where an id is not random, and the reason is
    concurrency rather than cryptography. A dashboard fires ten requests the
    moment it loads, all carrying the same old cookie; ten random ids would
    write ten identical device rows, and MAX_LIVE_SESSIONS would then revoke
    real devices to make room for the duplicates. Derived from the cookie, all
    ten compute the same value and the insert collapses to one row.

    Unkeyed on purpose: the input is the token, which the holder already has,
    so the digest tells an attacker nothing they could not compute anyway — and
    keying it would mean importing SECRET_KEY from core.security, which imports
    this module.
    """
    return hashlib.blake2s(token.encode("utf-8"), digest_size=16).hexdigest()


async def adopt_legacy_cookie(
    db: AsyncSession,
    worker: Worker,
    request: Request | None,
    token: str,
    expires_at: datetime,
) -> WorkerSession | None:
    """Put a cookie that predates this table onto it, without moving its clock.

    Called from `get_current_user` for a valid cookie carrying no `sid`. Such
    a cookie works — that is the promise at the top of this module — but it is
    invisible in «Пристрої», and the person most likely to hold one is whoever
    has not had to sign in recently: the owner, whose week-long cookie left his
    own device list empty while he was reading it (report, 27.08.2026).

    `expires_at` is the cookie's own expiry, passed in rather than derived from
    the role, so the row says when the session actually dies. The caller
    re-mints the cookie for the time it had left, so being adopted is not a
    quiet extension of anybody's week.

    Returns None when the row could not be established — a concurrent
    transaction that rolled back is the only way — and None means «carry on as
    before», which is exactly what the cookie was already doing.
    """
    user_agent = request.headers.get("user-agent") if request is not None else None
    address = client_ip(request) if request is not None else None
    jti = session_id_for_cookie(token)

    # ON CONFLICT DO NOTHING against uq/unique jti, then read the row back:
    # the parallel requests described in `session_id_for_cookie` all arrive
    # here at once, and whichever wins, every one of them must come away with
    # the same row. Insert-then-select rather than RETURNING because DO NOTHING
    # returns no row precisely in the case that matters.
    await db.execute(
        pg_insert(WorkerSession)
        .values(
            worker_id=worker.id,
            jti=jti,
            device_label=device_label_from(user_agent),
            user_agent=(user_agent or "")[:400] or None,
            ip_address=(address or "")[:45] or None,
            expires_at=expires_at,
        )
        .on_conflict_do_nothing(index_elements=["jti"])
    )
    session = (
        await db.execute(select(WorkerSession).where(WorkerSession.jti == jti))
    ).scalar_one_or_none()
    if session is None:
        return None
    await _trim_to_cap(db, worker.id, keep_jti=jti)
    return session


async def _trim_to_cap(db: AsyncSession, worker_id: int, keep_jti: str) -> None:
    """End the oldest live sessions once there are more than the cap.

    Two details that are easy to get wrong, and were:

    * The tie is broken on `id`. Postgres answers `now()` with the
      transaction's start time, so rows written close together carry the
      identical `last_seen_at` and «oldest» is otherwise whatever order the
      planner felt like. Insertion order is the honest tiebreak.
    * The device just opened is taken out of the count, not skipped inside the
      loop. Skipping it left the cap exceeded by one every time the tie put it
      last -- which, given the point above, is the ordinary case.
    """
    live = (
        (
            await db.execute(
                select(WorkerSession)
                .where(
                    WorkerSession.worker_id == worker_id,
                    WorkerSession.revoked_at.is_(None),
                    WorkerSession.expires_at > _now(),
                )
                .order_by(WorkerSession.last_seen_at.desc(), WorkerSession.id.desc())
            )
        )
        .scalars()
        .all()
    )
    others = [row for row in live if row.jti != keep_jti]
    for stale in others[MAX_LIVE_SESSIONS - 1 :]:
        stale.revoked_at = _now()
        stale.revoked_reason = "Автоматично (забагато пристроїв)"


async def live_session(db: AsyncSession, jti: str) -> WorkerSession | None:
    """The row a cookie names, if it is still one this server would honour."""
    return (
        await db.execute(
            select(WorkerSession).where(
                WorkerSession.jti == jti,
                WorkerSession.revoked_at.is_(None),
                WorkerSession.expires_at > _now(),
            )
        )
    ).scalar_one_or_none()


def touch_session(session: WorkerSession) -> bool:
    """Stamp `last_seen_at` if it has gone stale. True when it wrote.

    Synchronous and returning a flag rather than committing for itself: the
    caller is `get_current_user`, on every authenticated request, and it is the
    only place that can tell whether anything is worth a COMMIT at all.
    """
    seen = _aware(session.last_seen_at)
    if seen is not None and _now() - seen < SEEN_THROTTLE:
        return False
    session.last_seen_at = _now()
    return True


def extend_session(session: WorkerSession, lifetime: timedelta) -> None:
    """Push `expires_at` out to match a cookie that was just re-minted.

    `session_renewal` slides a management cookie forward on activity. Without
    this the row would say the session died on Tuesday while the cookie in the
    browser keeps working until Friday, and the nightly prune would delete the
    row out from under a live login.
    """
    session.expires_at = _now() + lifetime


async def list_for_worker(
    db: AsyncSession, worker_id: int, current_jti: str | None
) -> list[dict[str, object]]:
    """Every device, live ones first, newest first within each group.

    Revoked and expired rows are included on purpose. «Вийшов о 14:20» is
    exactly what somebody asking about a strange device needs to read, and a
    list that quietly drops those rows answers a different question.
    """
    now = _now()
    rows = (
        (
            await db.execute(
                select(WorkerSession)
                .where(WorkerSession.worker_id == worker_id)
                .order_by(WorkerSession.last_seen_at.desc())
            )
        )
        .scalars()
        .all()
    )

    def as_dict(row: WorkerSession) -> dict[str, object]:
        expires = _aware(row.expires_at)
        is_live = row.revoked_at is None and expires is not None and expires > now
        return {
            "id": row.id,
            "device": row.device_label,
            "ip": row.ip_address,
            "created_at": row.created_at.isoformat() if row.created_at else None,
            "last_seen_at": row.last_seen_at.isoformat() if row.last_seen_at else None,
            "is_live": is_live,
            # The one line the person must be able to find: which of these is
            # the browser they are reading the list in.
            "is_current": current_jti is not None and row.jti == current_jti,
            "ended_at": row.revoked_at.isoformat() if row.revoked_at else None,
            "ended_reason": row.revoked_reason
            or (None if is_live or row.revoked_at else "Час дії вичерпано"),
            # «СК-24», «СК-25»: when a table's code last proved the device,
            # at which table, whether the address it signed in from is the
            # plant's network, and what the position says:
            # «вхід не з заводу (≈ 3,2 км)», «геопозиція: відмовлено», or nothing.
            "proved_at": row.proved_at.isoformat() if row.proved_at else None,
            "proved_station_code": row.proved_station_code,
            "off_plant_network": bool(row.ip_address)
            and not ip_on_factory_lan(row.ip_address or ""),
            "geo_state": row.geo_state,
            "place_line": place_line(row.geo_state, row.geo_lat, row.geo_lon, row.geo_accuracy_m),
        }

    listed = [as_dict(row) for row in rows]
    listed.sort(key=lambda item: (not item["is_current"], not item["is_live"]))
    return listed


async def session_still_open(db: AsyncSession, session_id: str | None, worker_id: int) -> bool:
    """False only when the cookie names a device that has been signed out.

    `None` answers True on purpose: a cookie minted before a9f4d21e6b70 names
    no device, and there is nothing about it that could have been revoked
    per-device. `token_version` still governs it, as it always did.

    The soft counterpart of what `get_current_user` does inline. It exists
    because three places read the cookie without going through that dependency
    — `/auth/check`, `/foreman/check-session` and the WebSocket handshake —
    and a device that was signed out must not keep answering «доступ є» or
    holding a dashboard subscription open.
    """
    if session_id is None:
        return True
    row = await live_session(db, session_id)
    return row is not None and row.worker_id == worker_id


async def revoke_by_jti(db: AsyncSession, session_id: str | None, reason: str) -> bool:
    """End the device a cookie names. What signing out actually does now.

    False when there is nothing to end: a cookie from before the device list,
    or one whose session somebody has already closed from another screen.
    Not an error either way — the caller is `POST /auth/logout`, and the cookie
    is being deleted regardless.
    """
    if session_id is None:
        return False
    row = (
        await db.execute(select(WorkerSession).where(WorkerSession.jti == session_id))
    ).scalar_one_or_none()
    if row is None or row.revoked_at is not None:
        return False
    row.revoked_at = _now()
    row.revoked_reason = reason
    return True


async def revoke_one(
    db: AsyncSession, worker_id: int, session_id: int, reason: str
) -> WorkerSession | None:
    """End one device. Returns the row, or None when it is not this person's.

    Scoped by `worker_id` in the WHERE rather than checked after loading: the
    id comes off a URL, and «сесія не знайдена» is the same answer for
    somebody else's session as for one that never existed.
    """
    row = (
        await db.execute(
            select(WorkerSession).where(
                WorkerSession.id == session_id, WorkerSession.worker_id == worker_id
            )
        )
    ).scalar_one_or_none()
    if row is None:
        return None
    if row.revoked_at is None:
        row.revoked_at = _now()
        row.revoked_reason = reason
    return row


async def revoke_others(db: AsyncSession, worker_id: int, keep_jti: str | None, reason: str) -> int:
    """End every live device except the one asking. Returns how many."""
    return await _revoke_where(WorkerSession.worker_id == worker_id, db, keep_jti, reason)


async def revoke_table_sessions(db: AsyncSession, worker_id: int, reason: str) -> int:
    """End the person's table sessions — a PIN or a badge at a station — and
    nothing else. Returns how many.

    «Х-4» (08.10.2026): a promotion into a password + Telegram post no longer
    bumps `token_version`, so the phone the person holds stays signed in. A
    table session must not ride along with it: a shared screen is never signed
    in as a password post (the «З-5b» rule, `station_pin`), and before this the
    bump was what ended it.
    """
    return await _revoke_where(
        and_(WorkerSession.worker_id == worker_id, WorkerSession.station_code.is_not(None)),
        db,
        None,
        reason,
    )


async def revoke_for_device(db: AsyncSession, device_id: int, reason: str) -> int:
    """End every session opened from this known phone («СК-30»). Returns how many."""
    return await _revoke_where(WorkerSession.device_id == device_id, db, None, reason)


async def revoke_for_role(
    db: AsyncSession, role_code: str, keep_jti: str | None, reason: str
) -> int:
    """End every live device belonging to anybody wearing this bundle.

    The companion to the `token_version` bump a bundle edit already does. The
    bump is what actually locks those cookies out; this is what stops the
    person's «Пристрої» list from insisting four phones are still signed in
    when every one of them 401s on its next request.
    """
    holders = select(Worker.id).where(Worker.system_role == role_code)
    return await _revoke_where(WorkerSession.worker_id.in_(holders), db, keep_jti, reason)


async def _revoke_where(
    condition: ColumnElement[bool], db: AsyncSession, keep_jti: str | None, reason: str
) -> int:
    """Stamp `revoked_at` on every live row matching `condition`.

    `synchronize_session=False` because the WHERE can hold a subquery, which
    the in-Python evaluator cannot read -- and nothing in these callers goes on
    using the ORM objects afterwards.
    """
    stmt = (
        update(WorkerSession)
        .where(
            condition,
            WorkerSession.revoked_at.is_(None),
            WorkerSession.expires_at > _now(),
        )
        .values(revoked_at=_now(), revoked_reason=reason)
        .execution_options(synchronize_session=False)
    )
    if keep_jti is not None:
        stmt = stmt.where(WorkerSession.jti != keep_jti)
    # An UPDATE always comes back as a CursorResult; the base `Result` the
    # session is declared to return is the one that has no rowcount.
    return int(cast("CursorResult[Any]", await db.execute(stmt)).rowcount or 0)


async def revoke_all(db: AsyncSession, worker_id: int, reason: str) -> int:
    """End every live device, this one included.

    The caller is expected to bump `token_version` as well, and the order is
    not interchangeable: only the bump reaches the cookies minted before `sid`
    existed, and only these rows make the list say what happened to the rest.
    """
    return await revoke_others(db, worker_id, keep_jti=None, reason=reason)


async def prune_expired(db: AsyncSession, older_than: timedelta = timedelta(days=30)) -> int:
    """Delete rows that are over AND have not been used for `older_than`.

    Both halves are load-bearing. **Over** — revoked, or past its own expiry —
    is written out as a predicate rather than left to follow from the dates: a
    live device must never be deleted from under the person reading the list on
    it, and «the cutoff is longer than any cookie we mint» was an argument, not
    a guarantee. **Not used since** counts from `last_seen_at`, because that is
    the date somebody asking «хто заходив з мого номера» has in mind. The old
    threshold counted from the cookie's death, which on a thirty-day management
    session lands in a different month than the last time anybody touched it.

    Not «delete as soon as it expires»: the list is a record too, and the
    answer «цей телефон вийшов о 14:20» has to survive being asked about later.
    """
    result = await db.execute(delete(WorkerSession).where(*prunable(_now(), older_than)))
    return int(cast("CursorResult[Any]", result).rowcount or 0)


def prunable(now: datetime, older_than: timedelta) -> tuple[Any, ...]:
    """The rows `prune_expired` deletes, as a WHERE clause.

    One predicate for the purge and for the count «Зберігання даних» shows
    before it («Ш-5», 16.10.2026): the card's «цієї ночі буде видалено: N» is
    only worth printing if it is the same N the 03:10 pass removes.
    """
    return (
        (WorkerSession.revoked_at.isnot(None)) | (WorkerSession.expires_at < now),
        WorkerSession.last_seen_at < now - older_than,
    )
