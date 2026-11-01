# api/routers/websocket.py
import asyncio
import json
import re
import secrets
import time

from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from pydantic import ValidationError
from sqlalchemy.future import select

from core.crud import create_print_log
from core.log_context import log_context
from core.logger import logger
from core.netpolicy import STATION_LOCKED_DETAIL as _STATION_LOCKED
from core.netpolicy import STATION_OFF_LAN_DETAIL as _STATION_OFF_LAN
from core.netpolicy import STATION_STALE_COOKIE_DETAIL as _STATION_STALE_COOKIE
from core.netpolicy import connection_on_factory_lan
from core.origin import foreign_origin
from core.ratelimit import client_ip
from core.schemas import PrintRequest
from core.security import (
    VIEW_AS_COOKIE_PARAMS,
    Permission,
    kiosk_device_id,
    kiosk_table,
    kiosk_token_is_valid,
    permissions_for,
    resolved_session_id,
    session_matches,
    verify_token_safe,
    view_as_target,
)
from core.sessions import session_still_open
from database.config import AsyncSessionLocal
from database.models import Worker
from services.changes import app_version
from services.ws_manager import (
    TABLE_QR_REFRESH_MS,
    TABLE_QR_TTL,
    WS_MAX_MESSAGE_BYTES,
    WS_MAX_MESSAGES_PER_MINUTE,
    manager,
)

# The server's keep-alive, which since «СК-21» also carries the running build.
PING_SECONDS = 20.0

router = APIRouter()


async def _may_watch_dashboard(websocket: WebSocket) -> bool:
    """
    Whether this socket's owner is allowed to see dashboard updates.

    The signal itself carries no data, but even the fact that "the timesheet just
    changed" is not for outside eyes, so we check the same cookie and the same
    permission as the HTTP routes the client re-fetches afterwards.

    Depends() does not work here: a WebSocket has no standard FastAPI dependency
    chain for cookie authentication, so the check is done by hand.
    """
    decoded = verify_token_safe(websocket.cookies.get("worker_code"))
    if not decoded:
        return False

    async with AsyncSessionLocal() as db:
        res = await db.execute(select(Worker).where(Worker.unique_code == decoded.code))
        worker = res.scalar_one_or_none()

        if not worker:
            return False

        # The same revocation rule as HTTP: a demoted manager's old cookie must
        # not keep a dashboard subscription alive either.
        if not session_matches(worker, decoded.version):
            return False

        # And the same per-device rule. Read inside the session block because
        # it queries — a subscription outliving «вийти з цього пристрою» would
        # go on pushing change signals to a browser that was signed out.
        if not await session_still_open(db, decoded.session_id, worker.id):
            return False

    return Permission.VIEW_ALL_LOGS in permissions_for(worker)


async def _wearing_somebody_elses_screen(websocket: WebSocket) -> bool:
    """Whether this socket carries a LIVE view-as mode («К-N15»).

    The same four questions `view_as_target` asks over HTTP, and asking fewer
    was a defect: a cookie naming another actor, another device, or a right
    since taken away is IGNORED on every HTTP route, so a socket that refused
    on the signature alone would go on killing the connection of whoever sits
    down at that browser next — silently, before accept(), on a kiosk path
    where nothing can clear a httponly cookie and no screen says why label
    printing stopped. Ignored there must mean ignored here.

    Its own database session for the reason `_may_watch_dashboard` has one: a
    WebSocket has no FastAPI dependency chain, so the cookie work is done by
    hand.
    """
    token = websocket.cookies.get(VIEW_AS_COOKIE_PARAMS["key"])
    worker_code = websocket.cookies.get("worker_code")
    if not token or not worker_code:
        return False

    decoded = verify_token_safe(worker_code)
    if not decoded:
        return False

    async with AsyncSessionLocal() as db:
        res = await db.execute(select(Worker).where(Worker.unique_code == decoded.code))
        real_user = res.scalar_one_or_none()
        if real_user is None or not session_matches(real_user, decoded.version):
            return False
        sid = resolved_session_id(decoded.session_id, real_user.system_role, worker_code)
        return await view_as_target(db, token, real_user, sid) is not None


async def _handle_get_qr(websocket: WebSocket) -> None:
    """Issue a fresh QR session for this tablet and show it the code."""
    # This used to be uuid4()[:8] -- 8 hexadecimal characters.
    # The QR session id is now the only thing standing between a
    # stranger and an unlocked tablet, so it has to be
    # cryptographically random, not a truncated UUID.
    new_session_id = secrets.token_urlsafe(12)
    await manager.assign_session(new_session_id, websocket)
    await websocket.send_json({"type": "new_qr", "session_id": new_session_id})


# «СК-23»: the station has no table to draw a code for -- its cookie is bound
# to none and the socket subscribed to no station, or the page named another.
TABLE_QR_NO_TABLE = "Станція не знає свого стола — оновіть сторінку або прив'яжіть її в «Пристроях»"
TABLE_QR_OTHER_TABLE = "Ця станція прив'язана до іншого стола — оновіть сторінку"


def _table_of_socket(websocket: WebSocket, kiosk_cookie: str | None) -> str | None:
    """The table a station socket draws codes for: the server's word, never the page's.

    The kiosk cookie's `tbl` first («СК-28»: written by the server at the lock
    card or by a delivered move); for a cookie minted before that claim, the
    one `station:<code>` topic this socket subscribed to through the STATION
    gate. None when neither names exactly one table.
    """
    bound = kiosk_table(kiosk_cookie)
    if bound:
        return bound.strip().lower()
    topics = sorted(
        topic.removeprefix("station:")
        for topic in manager.topics_by_socket.get(websocket, set())
        if topic.startswith("station:")
    )
    return topics[0] if len(topics) == 1 else None


async def _handle_get_table_qr(
    websocket: WebSocket, payload: dict, kiosk_cookie: str | None
) -> None:
    """Issue the table's one code: it signs a phone in AND seats it there («СК-23», D1).

    The table comes from `_table_of_socket`; a `workplace_code` in the frame
    is only checked against it, so a page can never mint a code for a table it
    is not. The code lives `TABLE_QR_TTL` seconds unscanned and the page asks
    again every `refresh_ms` -- and at once on `qr_claimed`.
    """
    table = _table_of_socket(websocket, kiosk_cookie)
    if table is None:
        await websocket.send_json({"type": "table_qr_error", "message": TABLE_QR_NO_TABLE})
        return
    named = payload.get("workplace_code")
    if isinstance(named, str) and named.strip() and named.strip().lower() != table:
        await websocket.send_json({"type": "table_qr_error", "message": TABLE_QR_OTHER_TABLE})
        return
    new_session_id = secrets.token_urlsafe(12)
    await manager.assign_session(new_session_id, websocket, workplace_code=table)
    await websocket.send_json(
        {
            "type": "new_table_qr",
            "session_id": new_session_id,
            "workplace_code": table,
            "ttl": TABLE_QR_TTL,
            "refresh_ms": TABLE_QR_REFRESH_MS,
        }
    )


async def _handle_subscribe_dashboard(websocket: WebSocket) -> None:
    """Subscribe a management screen to change signals, or refuse."""
    if not await _may_watch_dashboard(websocket):
        await websocket.send_json(
            {
                "type": "subscribe_error",
                "message": "Потрібен вхід керівника.",
            }
        )
        return
    manager.subscribe_dashboard(websocket)
    await websocket.send_json({"type": "subscribed", "topic": "dashboard"})


# The topics a socket may ask for (batch «З», 11.09.2026): one per workplace
# code, and the plant-wide production panel. Matched with `fullmatch`, so a
# trailing newline or a valid name with more after it is not quietly accepted.
_TOPIC_RE = re.compile(r"station:[0-9a-z_]{1,16}|production")

# The STATION gate's sentences come from core.netpolicy, shared with the
# station's HTTP routes, so the tablet shows one wording whichever door turned
# it away.

# Past WS_MAX_TOPICS_PER_SOCKET. No screen of ours gets here, since each one
# opens a socket per topic; a reload starts a fresh socket with an empty count.
_TOO_MANY_TOPICS = "Забагато каналів на одному з'єднанні. Оновіть сторінку."


def _station_refusal(on_factory_lan: bool, kiosk_cookie: str | None) -> str | None:
    """
    Why this socket may not act as a station, or None when it may.

    The same two questions the print action asks, network first. A missing
    cookie and a refused one get different sentences because the repairs
    differ: the first is the tablet's own password screen, the second means
    the password was rotated and a foreman has to bring the new one.
    """
    if not on_factory_lan:
        return _STATION_OFF_LAN
    if kiosk_token_is_valid(kiosk_cookie):
        return None
    return _STATION_STALE_COOKIE if kiosk_cookie else _STATION_LOCKED


async def _handle_subscribe(
    websocket: WebSocket, payload: dict, on_factory_lan: bool, kiosk_cookie: str | None
) -> None:
    """
    Subscribe a station or the production panel to a topic, or refuse.

    A refusal is a frame and never a close. The socket is still the kiosk's
    line for everything else, the screen keeps its slow poll, and
    `useStationChannel` simply stays not-live until an ack arrives.
    """
    topic = payload.get("topic")
    if not isinstance(topic, str) or not _TOPIC_RE.fullmatch(topic):
        await websocket.send_json(
            {"type": "subscribe_error", "topic": topic, "message": "Невідомий канал"}
        )
        return

    refusal = _station_refusal(on_factory_lan, kiosk_cookie)
    # The production panel is watched from two places: the station PCs, which
    # pass the station gate, and a manager's browser, which passes the
    # dashboard's own check. The in-memory gate is asked first, so a station
    # never costs a database round trip.
    if refusal is not None and topic == "production" and await _may_watch_dashboard(websocket):
        refusal = None
    if refusal is not None:
        await websocket.send_json({"type": "subscribe_error", "topic": topic, "message": refusal})
        return

    if not manager.subscribe_topic(websocket, topic):
        await websocket.send_json(
            {"type": "subscribe_error", "topic": topic, "message": _TOO_MANY_TOPICS}
        )
        return
    # «СК-21»: the running build, so a station page left open across a deploy
    # learns it is out of date from the channel it already holds.
    await websocket.send_json({"type": "subscribed", "topic": topic, "build_id": app_version()})


async def _handle_print(websocket: WebSocket, payload: dict) -> None:
    """Validate a print request, log it and queue the labels."""
    try:
        print_req = PrintRequest(**payload)
    except ValidationError:
        await websocket.send_json({"type": "print_error", "message": "Помилка даних."})
        return

    # Printing is allowed only to whoever just scanned the QR.
    # There was no check at all: anyone on the plant network could
    # open /ws and queue a thousand labels under someone else's name.
    if not manager.use_print_grant(print_req.print_token, print_req.worker_id):
        await websocket.send_json(
            {
                "type": "print_error",
                "message": "Сесію втрачено. Відскануйте QR-код ще раз.",
            }
        )
        return

    # 🔥 Fully asynchronous, no thread pool
    async with AsyncSessionLocal() as db:
        worker, new_log = await create_print_log(
            db, print_req.worker_id, print_req.role, print_req.amount
        )

    if not worker or not new_log:
        await websocket.send_json({"type": "print_error", "message": "Номер не знайдено"})
        return

    from services.printer_service import print_queue

    await print_queue.put(
        {
            "worker_name": worker.full_name,
            "unique_code": worker.unique_code,
            "role": print_req.role,
            "amount": print_req.amount,
            "start_from": print_req.start_from,
            "log_id": new_log.id,
            "websocket": websocket,
        }
    )

    await websocket.send_json(
        {"type": "print_processing", "message": f"Друк для {worker.full_name}"}
    )


@router.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket):
    # One tablet connection = one tag (F-2). The QR session ids rotate every
    # 90 s on this socket, so the connection id, not a session id, is the
    # stable handle for one kiosk's story in the log. No reset: the tag dies
    # with this handler's task.
    log_context.set(f"ws:{secrets.token_hex(4)}")

    # «M2-20e»: a page of another site may not open this socket with the
    # cookies the browser holds for us (cross-site socket hijacking). A
    # browser always sends Origin on the handshake; the rule is the HTTP one.
    origin = websocket.headers.get("origin")
    if foreign_origin(origin, websocket.headers.get("host")):
        logger.warning("[WS] Відмовлено: Origin %s, Host %s", origin, websocket.headers.get("host"))
        await websocket.close(code=1008)
        return

    # «К-N15»: a socket carrying a live view-as cookie is refused outright.
    # The mode is GET-only and a socket is not a GET — it subscribes, it
    # prints and it stays open for a whole shift, so there is no version of it
    # that could be read-only. Refused before accept(), so the handshake
    # fails rather than a connection being half-granted; leaving the mode
    # gives the screen its socket back on the next reload.
    #
    # LIVE is the whole of it: a dead or foreign cookie is ignored here exactly
    # as it is ignored over HTTP, or the mode would outlive itself as a silent
    # socket outage in somebody else's browser.
    if await _wearing_somebody_elses_screen(websocket):
        await websocket.close(code=1008)
        return

    # The geo-split for the anonymous socket: kiosks live on the factory LAN
    # by definition, so an off-site connection is admitted only when it holds
    # a management cookie (an off-site director watching the dashboard).
    # Closing before accept() rejects the handshake outright.
    on_factory_lan = connection_on_factory_lan(websocket)
    if not on_factory_lan and not await _may_watch_dashboard(websocket):
        await websocket.close(code=1008)
        return

    # Capacity, asked after the gate above so that an off-site director is
    # refused for the right reason. 1013 rather than the gate's 1008: this
    # refusal is temporary and the client should come back, which is exactly
    # what the tablet does on its own.
    peer = client_ip(websocket)
    if not manager.has_room_for(peer):
        logger.warning("[WS] Відмовлено %s: досягнуто ліміт відкритих сокетів", peer)
        await websocket.close(code=1013)
        return

    # The second half of the kiosk question. The LAN gate above says the device
    # is inside the plant; this says it is one of OUR tablets and not a phone
    # somebody carried in. The handshake still succeeds without it — the socket
    # is how the kiosk learns it must ask for the password.
    #
    # The answer is NOT frozen here. `websocket.cookies` is parsed from the
    # handshake and cannot change, so what asking again buys is revocation on
    # our side: kiosk cookies last a year, and a socket that answered this
    # question at 08:00 went on printing at 18:00 on a password rotated at
    # noon. `kiosk_token_is_valid` reads the current fingerprint out of the
    # in-memory snapshot, so asking per action costs nothing.
    kiosk_cookie = websocket.cookies.get("kiosk_token")

    # The tablet's durable name, so its QR codes survive this socket. Read from
    # the signed kiosk cookie, never from the client — see manager.connect —
    # and only while that cookie still authorises: `kiosk_device_id` checks the
    # signature and the `typ` claim but not `kiosk_ver`, so a cookie minted
    # against a revoked password still names a real tablet. It could do nothing
    # else with the socket, and it displaced the live tablet in `tablet_to_ws`
    # anyway, taking delivery of unlocks meant for it.
    tablet_id = kiosk_device_id(kiosk_cookie) if kiosk_token_is_valid(kiosk_cookie) else None
    await manager.connect(websocket, tablet_id, client_ip=peer)

    async def keep_alive():
        try:
            while True:
                await asyncio.sleep(PING_SECONDS)
                await websocket.send_json({"type": "ping", "build_id": app_version()})
        except Exception:  # noqa: S110 — the socket died; the main loop reports the disconnect
            pass

    ping_task = asyncio.create_task(keep_alive())

    # Per-connection, so there is no shared dictionary to clean up when the
    # socket dies — a leak in the DOS defence would be a denial of service of
    # its own. A fixed window rather than a rolling one: the worst it allows is
    # two budgets across one boundary, and the budget is already twenty-five
    # times what a tablet sends.
    window_started = time.monotonic()
    frames_in_window = 0

    try:
        while True:
            data = await asyncio.wait_for(websocket.receive_text(), timeout=60.0)

            now = time.monotonic()
            if now - window_started >= 60.0:
                window_started = now
                frames_in_window = 0
            frames_in_window += 1

            # Charged before the parse, so a stream of malformed frames — the
            # cheapest thing there is to send — costs what a real one costs.
            # The loop below `continue`s past a JSONDecodeError for free.
            if frames_in_window > WS_MAX_MESSAGES_PER_MINUTE:
                logger.warning("[WS] Забагато кадрів із %s — сокет закрито", peer)
                await websocket.close(code=1008)
                return

            if len(data) > WS_MAX_MESSAGE_BYTES:
                # The application's own twin of uvicorn's `--ws-max-size`, so
                # the cap survives the process being started some other way: a
                # local `uvicorn --reload`, the tests, a future gunicorn
                # worker. The flag is set higher than this, so anything between
                # the two is refused here — where the reason can be logged
                # instead of vanishing into the protocol layer.
                logger.warning("[WS] Кадр на %s Б із %s — сокет закрито", len(data), peer)
                await websocket.close(code=1009)
                return

            try:
                payload = json.loads(data)
            except json.JSONDecodeError:
                continue
            # Valid JSON that is not an object (`[1]`, `"x"`) has no action to
            # read; skipping it keeps one odd frame from ending the connection.
            if not isinstance(payload, dict):
                continue

            action = payload.get("action")

            if action == "pong":
                continue
            elif action == "get_qr":
                # An off-site socket (a manager's dashboard) never gets a QR
                # session: issuing one would let a remote party start the
                # worker login flow the LAN gate exists to prevent.
                if not on_factory_lan:
                    pass
                elif not kiosk_token_is_valid(kiosk_cookie):
                    await websocket.send_json({"type": "kiosk_locked"})
                else:
                    await _handle_get_qr(websocket)
            elif action == "get_table_qr":
                # The same two doors as `get_qr`: the plant LAN and a kiosk
                # cookie that still authorises -- the kiosk side of «СК-24»
                # stays exactly as LAN-only as it was.
                if not on_factory_lan:
                    pass
                elif not kiosk_token_is_valid(kiosk_cookie):
                    await websocket.send_json({"type": "kiosk_locked"})
                else:
                    await _handle_get_table_qr(websocket, payload, kiosk_cookie)
            elif action == "subscribe_dashboard":
                await _handle_subscribe_dashboard(websocket)
            elif action == "subscribe":
                await _handle_subscribe(websocket, payload, on_factory_lan, kiosk_cookie)
            elif action == "print":
                if not on_factory_lan:
                    await websocket.send_json(
                        {
                            "type": "print_error",
                            "message": "Друк можливий лише з мережі підприємства.",
                        }
                    )
                elif not kiosk_token_is_valid(kiosk_cookie):
                    # Belt and braces: a socket without the kiosk cookie never
                    # got a QR, so it should hold no print grant either. Saying
                    # no here too means the grant check is not the only thing
                    # standing between a carried-in phone and the printers.
                    await websocket.send_json({"type": "kiosk_locked"})
                else:
                    await _handle_print(websocket, payload)

    except (TimeoutError, WebSocketDisconnect):
        pass
    finally:
        manager.disconnect(websocket)
        ping_task.cancel()
