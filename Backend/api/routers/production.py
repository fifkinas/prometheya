"""
The shop floor's QR routes, the writing half («З-4», 11.09.2026).

Three kinds of caller, three gates:

- **STATION** — the PC at a table. Nobody is signed in on it, so its
  authority is where it stands and what it holds: the factory LAN AND a valid
  `kiosk_token` cookie, the way the /ws `print` action has always been gated.
  The sentences are core.netpolicy's, shared with the /ws `subscribe` action.
  One route takes the LAN half alone (`station_lan_gate`, «О-4c»): the beat of
  a PC page that has no table, and therefore no cookie, yet.
- **BIND** — a worker's own phone, after scanning a table's QR. The factory LAN
  AND the worker's signed cookie; the LAN is asked first, so an internet
  client learns nothing about the cookie.
  Since «М-5» (17.09.2026) the same gate carries the `my-table` family: the
  phone mints, reprints and finishes a run at the table its holder is bound
  to, and names no table in any body.
- **VIEW / MANAGE** — the panel, by permission.

The board (dashboard, reconciliation, per-worker scans and norms) is the other
half, in its own module under the same prefix. Everything here answers the
house envelope `{"status": "success", "data": ...}` except the QR sheet, which
is a PNG.
"""

from collections.abc import AsyncIterator
from datetime import date, datetime
from typing import Any, Literal
from uuid import UUID

from fastapi import APIRouter, Cookie, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from core import geo_signal
from core.errors import DomainError
from core.netpolicy import (
    STATION_LOCKED_DETAIL,
    STATION_OFF_LAN_DETAIL,
    STATION_STALE_COOKIE_DETAIL,
    connection_on_factory_lan,
)
from core.permissions import Permission
from core.ratelimit import RateLimit, client_ip
from core.security import (
    FLOOR_PROOF_REFUSAL,
    KIOSK_COOKIE_PARAMS,
    KIOSK_SESSION_EXPIRE_MINUTES,
    RequireAnyPermission,
    RequirePermission,
    RequireProgrammer,
    cookie_session_subject,
    create_kiosk_token,
    floor_proof_required,
    get_current_user,
    kiosk_device_id,
    kiosk_password_is_set,
    kiosk_table,
    kiosk_token_is_valid,
    permissions_for,
    require_floor_proof,
    session_id_of,
)
from core.sessions import prove_device
from core.timeutils import today_kyiv
from database.config import get_db
from database.models import Worker, Workplace
from services import (
    canvas_service,
    contact_losses,
    device_admin,
    label_run,
    norm_balance,
    order_reads,
    production_reads,
    scan_refusals,
    scan_replay,
    station_day_feed,
    station_pages,
    station_tablets,
    station_touches,
    table_login,
    tablet_shell,
    unit_article,
)
from services import production_service as production
from services.presence import NOT_PRESENT_REFUSAL, present_today

router = APIRouter(prefix="/api/v1/production", tags=["production"])


def station_gate(request: Request, kiosk_token: str | None = Cookie(None)) -> None:
    """The STATION gate: factory LAN, then a kiosk cookie that still authorises.

    With no kiosk password in force `kiosk_token_is_valid` answers no to every
    caller (M2-21a), exactly as the tablet's socket does, and the page shows its
    lock screen.
    """
    if not connection_on_factory_lan(request):
        raise HTTPException(status_code=403, detail=STATION_OFF_LAN_DETAIL)
    if kiosk_token_is_valid(kiosk_token):
        return
    raise HTTPException(
        status_code=401,
        detail=STATION_STALE_COOKIE_DETAIL if kiosk_token else STATION_LOCKED_DETAIL,
    )


def bench_tid(kiosk_token: str | None, code: object) -> str | None:
    """The kiosk cookie's `tid`: the device the server knows, for the bench time («СК-27»).

    The page's `device_id` is its own word; this is minted by the server at
    the unlock and cannot be forged. None without a cookie, for one that no
    longer authorises, and on a stack with no kiosk password at all -- a
    development stack's opt-in lets every device through there, so no bench
    time is believed.

    «СК-28»: and None unless the cookie is bound to THIS table (`tbl`, written
    by the server at the lock card or by the beat that delivered a move). The
    table a beat or a scan names is the page's word; the bond is not, so a
    cookie unlocked at one table cannot become first-seen at another, and a
    cookie minted before the claim (the wall tablet's, a legacy one) declares
    and backdates nothing anywhere.
    """
    if not kiosk_password_is_set() or not kiosk_token_is_valid(kiosk_token):
        return None
    if not isinstance(code, str) or not code.strip():
        return None
    if kiosk_table(kiosk_token) != code.strip().lower():
        return None
    return kiosk_device_id(kiosk_token)


def _body_code(body: object) -> object:
    """The table a station body names, for `bench_tid` -- whatever the page put there."""
    return body.get("workplace_code") if isinstance(body, dict) else None


async def bind_gate(user: Worker = Depends(require_floor_proof)) -> Worker:
    """The BIND gate: a worker's cookie on a device proved at a table today («СК-24»).

    It was the factory LAN before the cookie; since P-10/P-11 the phones are
    off the LAN by design, and the proof is a fresh table code this device
    took at a live station screen today (`require_floor_proof`). A stolen
    cookie off the plant therefore opens no table, takes none and prints
    nothing, unless its owner proved the device at a table that day.
    """
    return user


async def bind_subject(request: Request) -> str:
    """Count a bind against the table code it carries, else the device, else the address.

    «СК-24» (D2.5): the hall's Wi-Fi is one address for everybody, so the
    working limit is per code (`qr:<session_id>`, minted per scan) or per
    device (`sid:<jti>` from the cookie); the address ceiling stacked under it
    only bounds the key space. Starlette caches the body, so reading it here
    costs the route nothing.
    """
    try:
        body = await request.json()
    except Exception:
        body = None
    session_id = body.get("session_id") if isinstance(body, dict) else None
    if isinstance(session_id, str) and session_id:
        return f"qr:{session_id}"
    return cookie_session_subject(request)


async def workplace_scan_subject(request: Request) -> str:
    """Count a scan against the TABLE it names, and only then the address.

    The body twin of the auth router's `body_session_subject`, and it exists
    for the same reason: the plant reaches the network through one NAT hairpin,
    so an address counter is one counter for the whole shop. Since «П-1»
    (20.09.2026) a pack is scanned once more than before — at assembly, on the
    filled holder — so three stages became four, and the one bucket the whole
    floor shared would fill half a day sooner. A table is the right unit: a
    station scans as fast as a person can pick a pack up, and a bench that runs
    away is one bench, named in the log line rather than hidden among ten.

    Reading the body in a dependency is safe and not a trick: Starlette caches
    it on the Request, and the route's own pydantic parsing reads that same
    cache. Anything unreadable falls back to the address — a malformed body is
    the caller's problem to hear about from the route, not a 500 from here.
    """
    try:
        body = await request.json()
    except Exception:
        return client_ip(request)
    code = body.get("workplace_code") if isinstance(body, dict) else None
    return f"wp:{code}" if isinstance(code, str) and code else client_ip(request)


async def _refused(request: Request, status: int, detail: object) -> None:
    """Count the refusal for its table and keep it as a row («СК-2», «КЯ-2»).

    Two writes, each of which swallows its own failure: Redis down still keeps
    the row, the database down still counts it, and neither changes what the
    station is answered.
    """
    reason = scan_refusals.classify(status, detail)
    if reason is None:
        return
    try:
        body = await request.json()
    except Exception:
        return
    code = body.get("workplace_code") if isinstance(body, dict) else None
    if isinstance(code, str):
        await scan_refusals.count(code, reason)
    route = scan_refusals.route_of(request.url.path)
    if route is not None:
        await scan_refusals.keep(
            route,
            reason,
            detail,
            body,
            client_ip(request),
            status,
            tid=bench_tid(request.cookies.get("kiosk_token"), code),
        )


async def _kept_waiting(request: Request, waiting: scan_replay.ChainWaitError) -> None:
    """The fifth «retry» of one beep, kept once as a refusal row («СК-20», 31.10.2026).

    Without the body's `client_id`: the row is the office's record of the
    waiting, and the beep's next retry must still wait or land, not replay it.
    """
    try:
        body = await request.json()
    except Exception:
        return
    if not await scan_replay.chain_wait_row_due(body, waiting.extra.get("attempts")):
        return
    route = scan_refusals.route_of(request.url.path)
    if route is None:
        return
    anonymous = {key: value for key, value in body.items() if key != "client_id"}
    await scan_refusals.keep(
        route,
        scan_refusals.STAGE,
        scan_replay.CHAIN_WAIT_KEPT,
        anonymous,
        client_ip(request),
        waiting.status_code,
        tid=bench_tid(request.cookies.get("kiosk_token"), _body_code(body)),
    )


async def count_refusals(request: Request) -> AsyncIterator[None]:
    """Count every refusal of a station door for its table («СК-2», 05.10.2026).

    Listed after the STATION gate and before the rate limiters, so a device
    off the plant network or a locked kiosk is never counted (the gate refuses
    before this is entered) while a burst the limiter stops is. The refusal
    itself passes through untouched: the station reads the same answer.
    """
    try:
        yield
    except HTTPException as exc:
        await _refused(request, exc.status_code, exc.detail)
        raise
    except scan_replay.ChainWaitError as waiting:
        # «СК-20»: a queued scan told to retry is no refusal yet -- until its
        # fifth wait, which is kept once on the shelf.
        await _kept_waiting(request, waiting)
        raise
    except scan_replay.ReplayedRefusalError:
        # A replayed refusal was counted and kept the first time it was refused.
        raise
    except DomainError as exc:
        await _refused(request, exc.status_code, exc.detail)
        raise


_station = Depends(station_gate)
_refusals = Depends(count_refusals)


async def tablet_beat_subject(request: Request) -> str:
    """Count a beat against the TABLET that sends it, as a scan counts per table.

    The plant reaches the server through one NAT hairpin, so an address
    counter would be one counter for every tablet on the floor.
    """
    try:
        body = await request.json()
    except Exception:
        return client_ip(request)
    device = body.get("device_id") if isinstance(body, dict) else None
    return f"tablet:{device}" if isinstance(device, str) and device else client_ip(request)


async def pc_beat_subject(request: Request) -> str:
    """The PC page's beat counts per page, for the tablet's reason («О-4b»)."""
    try:
        body = await request.json()
    except Exception:
        return client_ip(request)
    device = body.get("device_id") if isinstance(body, dict) else None
    return f"page:{device}" if isinstance(device, str) and device else client_ip(request)


# A beat a minute, and one more at every command nudge: sixty in ten minutes
# is six times what a working page sends.
_beat_rate = Depends(RateLimit("tablet_beat", limit=60, window=600, key_by=tablet_beat_subject))
# The PC page beats once a minute and once on every load -- a move is a load.
_pc_beat_rate = Depends(RateLimit("pc_beat", limit=60, window=600, key_by=pc_beat_subject))
_units_rate = Depends(RateLimit("production_units", limit=60, window=600))
_scan_rate = Depends(
    RateLimit("production_scan", limit=600, window=600, key_by=workplace_scan_subject)
)
# The address ceiling underneath, kept loose on purpose: it is the backstop
# against a table code invented to spread the load, never the working limit.
_scan_addr_rate = Depends(RateLimit("production_scan_addr", limit=3000, window=600))
_bind_rate = Depends(RateLimit("production_bind", limit=30, window=600, key_by=bind_subject))
# The address ceiling under the per-code key: a whole hall on one Wi-Fi.
_bind_ip_rate = Depends(RateLimit("production_bind_ip", limit=600, window=600))
_card_rate = Depends(RateLimit("workplace_qr", limit=60, window=600))
# A foreman seating people from the panel («Р-18»): a whole brigade at the
# start of a shift is twenty taps, so 120 per ten minutes is room to spare and
# still a stop for a script.
_seat_rate = Depends(RateLimit("production_seat", limit=120, window=600))
_my_table_rate = Depends(RateLimit("my_table_units", limit=30, window=600))


def table_labels_subject(request: Request) -> str:
    """Count the pane's reads per TABLE, as a scan counts («ДР-6»): one NAT address is the hall.

    The code is normalised as the table lookup normalises it (stripped,
    lower-cased), so «A1_1» and «a1_1 » are one bucket, as they are one table.
    """
    code = (request.query_params.get("workplace_code") or "").strip().lower()
    return f"wp:{code}" if code else client_ip(request)


# «ДР-6»: the pane is read on opening, every 30 s while open, after every scan
# of the table and once per digit of a search. A scan is limited to 600 in ten
# minutes per table, so the read after it gets the same room; a phone, whose
# table scans nothing of its own, gets less.
_table_labels_rate = Depends(
    RateLimit("table_labels", limit=600, window=600, key_by=table_labels_subject)
)
# The address ceiling under the per-table key, as `_scan_addr_rate` backs the
# scan: a caller rotating invented table codes never fills a table's bucket,
# and this one bounds it anyway. Loose on purpose -- the hall is one address.
_table_labels_addr_rate = Depends(RateLimit("table_labels_addr", limit=3000, window=600))
_my_table_labels_rate = Depends(
    RateLimit("my_table_labels", limit=240, window=600, key_by=cookie_session_subject)
)


def station_path_subject(request: Request) -> str:
    """Count a station read per TABLE named in its path, as «ДР-6» counts per table.

    The hall reaches the server through one NAT, so an address key would be
    one bucket for every screen. Normalised as the table lookup normalises.
    """
    code = str(request.path_params.get("code") or "").strip().lower()
    return f"wp:{code}" if code else client_ip(request)


# «Мій день» («Р-27w-1», P-217 W8): read on opening, on every «Раніше» or
# «Пізніше», and again while the pane stays open: tens of reads in ten
# minutes at one table. The neighbouring «Передрукувати» read's room, per table,
# with the same loose address ceiling under it.
_station_day_rate = Depends(
    RateLimit("station_day", limit=600, window=600, key_by=station_path_subject)
)
_station_day_addr_rate = Depends(RateLimit("station_day_addr", limit=3000, window=600))
_labels_panel_rate = Depends(RateLimit("labels_panel", limit=60, window=600))
# Five an hour. Erasing is the one act here nobody can undo, and nobody has
# a reason to empty six bins in an hour — a sixth attempt is a mistake or a
# script, and either is better stopped than served.
_labels_erase_rate = Depends(RateLimit("labels_erase", limit=5, window=3600))
# The hall plan is saved by a person pressing «Зберегти схему», not by a timer:
# sixty saves in ten minutes is somebody arranging the whole hall, and more is
# a loop.
_hall_save_rate = Depends(RateLimit("hall_save", limit=60, window=600))


def workplace_view_subject(request: Request) -> str:
    """`api.routers.auth.cookie_worker_subject`, imported at call time.

    The auth router imports this module for its gates, so a module-level
    import the other way would be a cycle.
    """
    from api.routers.auth import cookie_worker_subject

    return cookie_worker_subject(request)


# One table's read from a phone («И-6j», «В-29»): the station page and the
# phone poll one table a few times a minute, a foreman walking the hall opens
# perhaps thirty in ten minutes, and 240 is four times that. Per person, not
# per address -- the hall arrives through one NAT. It stops one account
# scraping the hall's seating; it does not hide one table from the LAN.
_workplace_view_rate = Depends(
    RateLimit(
        "workplace_view",
        limit=240,
        window=600,
        key_by=workplace_view_subject,
        message="Забагато запитів до столів - зачекайте {seconds} с",
    )
)
_view = RequirePermission(Permission.VIEW_PRODUCTION)
_manage = RequirePermission(Permission.MANAGE_PRODUCTION)
# «Я-20»: what stands on each table is read by the table's card on «Розподіл»
# and «Столи» and by the picker on «Пристрої» -- three doors, one read.
_table_devices = RequireAnyPermission(
    Permission.VIEW_PRODUCTION, Permission.MANAGE_PRODUCTION, Permission.MANAGE_DEVICES
)
# «КЯ-4»: the corrections of the book — the defect shelf's three acts and
# «Зарахувати іншому». «Старший» holds this one and not `_manage`.
_correct = RequirePermission(Permission.CORRECT_PRODUCTION)
# «БХ-2a» review: the norm-balance reset moves the premium, so it needs the rules' right too.
_pay_rules = RequirePermission(Permission.MANAGE_PAY_RATES)
_erase = RequirePermission(Permission.ERASE_LABELS)
# «КЯ-8» (25.10.2026): a test pack is deleted by the programmer alone -- the
# «И-1» role door, not a right. The director meets this sentence by typing
# the URL; the button is not drawn for anybody else.
TEST_UNIT_DELETE_REFUSAL = "Тестовий виріб видаляє назавжди лише програміст"
_programmer = RequireProgrammer(TEST_UNIT_DELETE_REFUSAL)
# Ten an hour: one pack at a time, typed twice, is minutes per pack; more is
# a loop, and nothing here can be undone.
_unit_delete_rate = Depends(RateLimit("test_unit_delete", limit=10, window=3600))


def _ok(data: object) -> dict:
    return {"status": "success", "data": data}


# --- Bodies. Kept loose on purpose: the service refuses in Ukrainian, while a
# pydantic range error would reach the station as an English list. ---


class UnitsBody(BaseModel):
    workplace_code: str
    battery_id: int | None = None
    quantity: int
    # The sitting the station screen drew at this table. A table that changed
    # hands since is answered, not credited to the newcomer («О-9»). The person's
    # id is what a page from before «Ж-15c» sends; it goes not before 08.01.2027.
    expected_seat_id: int | None = None
    expected_worker_id: int | None = None
    # The pick by order («У-4»): the run's units carry it. Absent = «За виробом».
    order_id: int | None = None
    # «ДР-1»: the run card's opt-in. True = answer at once with the run and
    # print in the background; absent = wait for the run, today's answer.
    follow: bool = False


class RunWallBody(BaseModel):
    """Stop / continue / close a run at the wall («ДР-1»).

    `uncertain_printed` answers «Наклейка № … вийшла цілою?» for the label that
    was in the printer when it stopped; None = not answered.
    """

    workplace_code: str
    uncertain_printed: bool | None = None


class RunPhoneBody(BaseModel):
    """The phone's twin: the caller's binding is the table."""

    uncertain_printed: bool | None = None


class RunReprintPhoneBody(BaseModel):
    """«Вийшли не всі» («ДР-4»): two labels of the run; every pickable one between them.

    The same label twice is that one label.
    """

    first: str
    last: str


class RunReprintWallBody(RunReprintPhoneBody):
    workplace_code: str


class PanelRunBody(BaseModel):
    """«Продовжити друк» / «Не друкувати решту» from «Запуски друку» («ДР-4»)."""

    uncertain_printed: bool | None = None


class PickModeBody(BaseModel):
    mode: str


class ReprintBody(BaseModel):
    workplace_code: str


class BenchFields(BaseModel):
    """The record at the bench («СК-20», `services/scan_replay.py`): all optional.

    `client_id` is the station's id for one beep, sent again with every retry;
    `scanned_at` the station's clock at the beep and `sent_at` at this send,
    ISO with an offset. A body with none of the three is today's path.
    `device_id` («СК-20c») is the id the page beats with: a backdated time is
    believed only for a scan that device declared, so a scan without it never is.
    `tid` («СК-27») is never a body field: the route reads it off the kiosk cookie.
    """

    client_id: UUID | None = None
    scanned_at: datetime | None = None
    sent_at: datetime | None = None
    device_id: str | None = Field(default=None, min_length=8, max_length=64)

    async def clock(
        self, workplace_code: str, tid: str | None = None
    ) -> scan_replay.BenchClock | None:
        return await scan_replay.read_clock(
            workplace_code,
            self.client_id,
            self.scanned_at,
            self.sent_at,
            device_id=self.device_id,
            tid=tid,
        )


class ScanBody(BenchFields):
    serial: str
    workplace_code: str
    source: Literal["station", "handheld", "manual"] = "station"


class TestResultBody(BenchFields):
    serial: str
    workplace_code: str
    verdict: Literal["ok", "defect"]
    defect_reason: str | None = None
    defect_stage: str | None = None


class FloorDefectBody(BaseModel):
    """«Брак» at a work table («КЯ-1»): the pack, the table, and the two optional fields."""

    serial: str
    workplace_code: str
    defect_reason: str | None = None
    defect_stage: str | None = None


class MyTableDefectBody(BaseModel):
    """The phone's «Брак». No `workplace_code`: the caller's binding is the table."""

    serial: str
    defect_reason: str | None = None
    defect_stage: str | None = None


class MyUnitsBody(BaseModel):
    """The phone's mint. No `workplace_code`: the caller's binding is the table."""

    battery_id: int | None = None
    quantity: int
    # «ДР-1»: the run card's opt-in, as on the wall's `UnitsBody`.
    follow: bool = False


class BindBody(BaseModel):
    workplace_code: str
    displace: bool = False
    # The sitting the phone showed before «Пересісти сюди». With displace, a
    # different person at the table by now is answered `occupied`, not released.
    # The person's id is what a page from before «Ж-15c» sends; on every door it
    # goes not before 08.01.2027.
    expected_seat_id: int | None = None
    expected_occupant_id: int | None = None
    # «СК-23»: the table's code this device took with its scan. With it the
    # code is the proof (taken by this device, at a live screen, for this
    # table); without it the device must be proved today already.
    session_id: str | None = Field(default=None, max_length=64)
    # «СК-25»: the position, as `/auth/login` takes it. Never a gate.
    geo: dict | None = None


class SeatBody(BaseModel):
    """A foreman seats somebody at a table («Р-18»); the phone's own shape plus who."""

    worker_id: int
    displace: bool = False
    expected_seat_id: int | None = None
    expected_occupant_id: int | None = None


class IdleThresholdBody(BaseModel):
    minutes: int


class WorkplaceCreateBody(BaseModel):
    """A new table and its place on the scheme («Я-19» D7); every key may be left out.

    The zone is named by its item id, or read from the code's letter when only
    a code is sent («Столи»). Without `x`/`y` the table takes the zone's first
    free cell; without a code the zone's letter suggests one; a `station_kind`
    sent (null included) overrides the stage the letter gives. `version` is the
    scheme version the caller drew over.
    """

    zone_item_id: str | None = None
    x: int | None = None
    y: int | None = None
    code: str | None = None
    label_uk: str | None = None
    station_kind: str | None = None
    # Empty or absent both mean «anyone», which is what a new table is.
    allowed_posts: list[str] | None = None
    version: int | None = None


class WorkplacePlaceBody(BaseModel):
    """«Повернути на схему» («Я-20» D4): the zone, and the scheme version the page read."""

    zone_item_id: str
    version: int | None = None


class WorkplaceUpdateBody(BaseModel):
    # «Я-19» D1: only until the table first works.
    code: str | None = None
    station_kind: str | None = None
    label_uk: str | None = None
    is_active: bool | None = None
    # Null is a real answer here and not «не чіпати»: the key's presence is what
    # the route reads (`model_fields_set`), so sending null detaches the table's
    # own printer and sends its labels back to the plant's machine.
    printer_id: int | None = None
    # Null and [] both open the table to anyone again -- the same key's presence
    # rule as `printer_id`, and the one way to undo a restriction.
    allowed_posts: list[str] | None = None


class HallBody(BaseModel):
    """The whole drawing and the version it was drawn over («О-5»).

    `items` is loose on purpose: the service checks every item and refuses in
    Ukrainian, naming the item, where pydantic would answer in English.
    """

    version: int
    items: Any


class SeedBody(BaseModel):
    """«Перезаповнити зі схеми заводу» («Я-2»): replace a drawing that is not empty.

    Without a body the seed fills an empty plan only, as before.
    """

    replace: bool = False
    version: int | None = None


class MintBody(BaseModel):
    """«Створити всі заготовки» («Я-7»): the version of the saved scheme the press was made over."""

    version: int


class LabelDiscardBody(BaseModel):
    """The panel's sweep. `worker_id` names one person, the unattributed bucket, or everyone."""

    start: date
    end: date
    worker_id: int | Literal["unattributed"] | None = None
    # The count the confirm showed. A bin that changed since is answered, not
    # swept to whatever it holds now («П-8»).
    expected: int


class LabelRestoreBody(BaseModel):
    serials: list[str]


class LabelEraseBody(BaseModel):
    """The range is on the discard clock, both ends: the bin's own calendar, not the printer's."""

    discarded_from: date
    discarded_to: date
    worker_id: int | Literal["unattributed"] | None = None
    expected: int


class TestUnitDeleteBody(BaseModel):
    """«КЯ-8»: the ten digits typed again, so a slip of the path deletes nothing."""

    confirm_serial: str = ""


class CurrentBatteryBody(BaseModel):
    battery_id: int | None = None


class DefectBody(BaseModel):
    defect_reason: str | None = None
    defect_stage: str | None = None


class RecreditBody(BaseModel):
    worker_id: int
    reason: str | None = None


class RecreditRunBody(BaseModel):
    """«КЯ-13»: a run of nobody's scans at one table; a bound without an offset is Kyiv time."""

    workplace_id: int
    start: datetime
    end: datetime
    to_worker_id: int
    reason: str | None = None
    preview: bool = True


class NormBalanceResetBody(BaseModel):
    reset_from: date
    reason: str | None = None


class ChangeBatteryBody(BaseModel):
    """«КЯ-14»: the packs by serial, the card they move to, one reason, and whether to write."""

    serials: list[str] = Field(default_factory=list, max_length=500)
    to_battery_id: int
    reason: str | None = None
    preview: bool = False


class ChangedReprintBody(BaseModel):
    serials: list[str] = Field(default_factory=list, max_length=500)
    # None prints on the plant-wide machine, as a table without its own does.
    printer_id: int | None = None


# =============================================================================
# STATION
# =============================================================================


@router.get("/station/{code}", dependencies=[_station])
async def get_station(code: str, db: AsyncSession = Depends(get_db)) -> dict:
    return _ok(await production.station_view(db, code))


# Half a day, private: the permission behind this read is today's plan, so a
# face must not outlive the day in a cache the way `/workers/{id}/photo`'s
# month-long immutable answer may. The `?v=` (photo_version) still changes the
# URL when the photo does.
_STATION_PHOTO_CACHE = "private, max-age=43200"


@router.get("/station/{code}/people/{worker_id}/photo", dependencies=[_station])
async def get_station_person_photo(
    code: str,
    worker_id: int,
    size: Literal["thumb", "full"] = "full",
    db: AsyncSession = Depends(get_db),
    kiosk_token: str | None = Cookie(None),
) -> Response:
    """The free table's planned person, large («Р-27n», P-165 D3).

    Only a person in today's plan for this table or seated at it; anything
    else is the same 404 (`production.station_person_photo`). `media_type` is
    stated exactly: every answer carries `nosniff`.
    """
    data = await production.station_person_photo(
        db, code, worker_id, size, bound_table=kiosk_table(kiosk_token)
    )
    return Response(
        content=data,
        media_type="image/jpeg",
        headers={"Cache-Control": _STATION_PHOTO_CACHE},
    )


class TabletBeat(BaseModel):
    """What a station page knows about the tablet it runs on («Т-2b»).

    Every field but the id may be missing: a page outside Fully Kiosk reads
    the charge from the browser where it can and the rest not at all.
    """

    device_id: str = Field(min_length=8, max_length=64)
    model: str | None = Field(default=None, max_length=200)
    app: str | None = Field(default=None, max_length=100)
    battery: int | None = None
    plugged: bool | None = None
    # The wedge meter's bursts since the last beat («СК-3»). Entries are read
    # loosely by `pilot_meter.clean_bursts` — a malformed one is dropped, never
    # the beat; the ceiling is ten times what the page ever queues.
    bursts: list[Any] = Field(default_factory=list, max_length=600)
    # «Т-6a»: `pointerdown` on the page since the last beat; clamped by the
    # service, never refused -- a strange count must not cost the beat.
    touches: int = 0
    # «Т-13a»: the screen as the page reads it; None when it cannot tell.
    screen_on: bool | None = None
    # «Т-14», P-154 D1.3: the shell's `info.screen_lock` and when it cleared one
    # (epoch ms). A word the shell does not say is read as nothing, never refused.
    screen_lock: str | None = Field(default=None, max_length=16)
    screen_lock_cleared_at: int | None = None
    # P-143a: the page under Fully beat three times in a row in the dark.
    dark_proven: bool | None = None
    # «СК-56»: the scans the page still holds, clamped by the service, never
    # refused; and the browser's answer to `persist()` (P-236a D3).
    outbox: int = 0
    storage_persisted: bool | None = None
    # «Т-17a»: what the shell says of its battery and of its Wi-Fi access point.
    # Taken in any shape and kept nowhere before «Т-17b»: a change of either is one log line.
    battery_status: Any | None = None
    ap: Any | None = None


class TabletAck(BaseModel):
    device_id: str = Field(min_length=8, max_length=64)
    # `declined` and `expired` are the shell's answers to «Зняти кіоск» (P-154 D2.3).
    status: Literal["done", "failed", "declined", "expired"]
    error: str = Field(default="", max_length=300)


def _bind_cookie(response: Response, identity: str, table: str) -> None:
    """Re-mint the kiosk cookie for the table a delivered move sends it to («СК-28»)."""
    response.set_cookie(
        value=create_kiosk_token(tid=identity, table=table),
        max_age=KIOSK_SESSION_EXPIRE_MINUTES * 60,
        **KIOSK_COOKIE_PARAMS,
    )


def _follow_tablet_move(response: Response, identity: str | None, commands: list[dict]) -> None:
    """A tablet's beat that took a move re-mints its cookie, as `pc_beat`'s does («СК-38»)."""
    for command in commands:
        if command["kind"] == station_tablets.MOVE_TABLE and identity is not None:
            _bind_cookie(response, identity, command["to_code"])


@router.post("/station/{code}/tablet", dependencies=[_station, _beat_rate])
async def tablet_beat(
    code: str,
    data: TabletBeat,
    request: Request,
    response: Response,
    db: AsyncSession = Depends(get_db),
    kiosk_token: str | None = Cookie(None),
) -> dict:
    """The tablet's heartbeat: its row on «Пристрої», and its command if one waits.

    «СК-38»: a page at a table beats here whatever its cookie's bond says, so
    an old start URL `/station/<code>` keeps working as it did.
    """
    identity = kiosk_device_id(kiosk_token)
    result, beat = await station_tablets.record_beat(
        db,
        code,
        device_id=data.device_id,
        model=data.model,
        app=data.app,
        battery=data.battery,
        plugged=data.plugged,
        address=client_ip(request),
        bursts=data.bursts,
        kid=identity,
        screen_on=data.screen_on,
        screen_lock=data.screen_lock,
        screen_lock_cleared_at=data.screen_lock_cleared_at,
        dark_proven=data.dark_proven,
        outbox=data.outbox,
        storage_persisted=data.storage_persisted,
    )
    _follow_tablet_move(response, identity, result["commands"])
    tablet_shell.note_access_point(data.device_id, data.ap, data.battery_status)
    # After the row: `record_beat` has proved the table exists («Т-6a»).
    await station_touches.add_touches(code, data.touches)
    # The server's record of contact with this table («СК-20», the evidence).
    await scan_replay.record_contact(code)
    await contact_losses.record(db, beat)
    return _ok(result)


@router.post("/station/tablet-beat", dependencies=[_station, _beat_rate])
async def tablet_home_beat(
    data: TabletBeat,
    request: Request,
    response: Response,
    db: AsyncSession = Depends(get_db),
    kiosk_token: str | None = Cookie(None),
) -> dict:
    """The beat of a tablet on the bare `/station`: which table is mine («СК-38»)?

    The answer's `bound` is the table its kiosk cookie is bound to, or None:
    the server's word, never the page's. The page opens that table, or says
    its name and keeps beating until «Пристрої» gives it one. A move taken by
    this beat comes in `commands`, and the page goes there rather than to `bound`.
    """
    identity = kiosk_device_id(kiosk_token)
    result, beat = await station_tablets.record_home_beat(
        db,
        kiosk_table(kiosk_token),
        device_id=data.device_id,
        model=data.model,
        app=data.app,
        battery=data.battery,
        plugged=data.plugged,
        address=client_ip(request),
        kid=identity,
        screen_on=data.screen_on,
        screen_lock=data.screen_lock,
        screen_lock_cleared_at=data.screen_lock_cleared_at,
        dark_proven=data.dark_proven,
        outbox=data.outbox,
        storage_persisted=data.storage_persisted,
    )
    _follow_tablet_move(response, identity, result["commands"])
    tablet_shell.note_access_point(data.device_id, data.ap, data.battery_status)
    await contact_losses.record(db, beat)
    return _ok(result)


class ShellAsk(BaseModel):
    """The shell's own request for its orders («Т-14», P-154 D2.2)."""

    device_id: str = Field(min_length=8, max_length=64)
    # «Т-17a»: the access point by the second road, for a tablet whose page is dead.
    ap: Any | None = None


# The shell asks every five minutes while lit and at once on a new mark, not
# oftener than once in 20 s: thirty in ten minutes is room for a busy hour.
_shell_rate = Depends(RateLimit("tablet_shell", limit=30, window=600, key_by=tablet_beat_subject))


@router.post("/station/tablet-shell", dependencies=[_station, _shell_rate])
async def tablet_shell_orders(
    data: ShellAsk,
    db: AsyncSession = Depends(get_db),
    kiosk_token: str | None = Cookie(None),
) -> dict:
    """What our shell is to do, asked by its own native request, never by the page.

    `commands` holds a shell act waiting under this kiosk identity, handed
    once; `pin` the service PIN's record or null; `shell` the APK offer or
    null. A device the site does not know answers 404, which the shell reads
    as «no orders».
    """
    result = await tablet_shell.orders(db, data.device_id, kiosk_device_id(kiosk_token))
    tablet_shell.note_access_point(data.device_id, data.ap)
    return _ok(result)


class PcBeat(BaseModel):
    """A station page on a PC says which table it shows («О-4b», door 2)."""

    device_id: str = Field(min_length=8, max_length=64)
    # «Т-6a»: `pointerdown` on the page since the last beat; clamped by the
    # service, never refused -- a strange count must not cost the beat.
    touches: int = 0
    # «СК-20»: the scans the page still holds for the server, and its clock
    # minus the server's (read off the scan answers). Clamped, never refused.
    outbox: int = 0
    clock_drift_seconds: int = 0
    # «СК-20c»: the held scans' `client_id`s, FIFO, while the outbox holds any.
    # The page never sends more than its cap: a longer list is a foreign client.
    outbox_ids: list[UUID] = Field(default_factory=list, max_length=500)
    # «СК-56», P-236a D3: the browser's answer to `persist()`; None when not said.
    storage_persisted: bool | None = None


@router.post("/station/{code}/pc-beat", dependencies=[_station, _pc_beat_rate])
async def pc_beat(
    code: str,
    data: PcBeat,
    request: Request,
    response: Response,
    db: AsyncSession = Depends(get_db),
    kiosk_token: str | None = Cookie(None),
) -> dict:
    """The PC page's heartbeat: its table on «Пристрої», and the move waiting for it.

    «СК-27»: the declaration is kept under the kiosk cookie's `tid` too, and
    the beat notes the first time that device beat for this table.

    «СК-28»: the `tid` is handed down only when the cookie is bound to this
    table, and the line says which table the cookie is bound to. A beat whose
    answer carries a move re-mints the cookie for the table the server itself
    sends the page to, under the same identity -- a legacy cookie's
    `legacy-<hash>` becomes its `tid` claim, so the QR sessions and the
    «Пристрої» rows keyed by it survive. A request with no kiosk identity at
    all (a stack with no password) gets no cookie.

    «СК-29»: the line keeps the beat's kiosk identity, a move is taken only
    by a beat under the identity it is addressed to, and the answer carries
    `kiosk_id` for the station's corner. The re-mint follows a delivered
    command only.
    """
    identity = kiosk_device_id(kiosk_token)
    result, beat = await station_pages.beat(
        db,
        code,
        data.device_id,
        client_ip(request),
        data.touches,
        outbox=data.outbox,
        clock_drift_seconds=data.clock_drift_seconds,
        declared=data.outbox_ids,
        tid=bench_tid(kiosk_token, code),
        bound=kiosk_table(kiosk_token),
        kid=identity,
        storage_persisted=data.storage_persisted,
    )
    command = result.get("command")
    move_to = command.get("move_to") if isinstance(command, dict) else None
    if isinstance(move_to, str) and move_to and identity is not None:
        _bind_cookie(response, identity, move_to)
    await contact_losses.record(db, beat)
    return _ok(result)


def station_lan_gate(request: Request) -> None:
    """The factory LAN alone, for the one route a PC calls before it has a table («О-4c»).

    No kiosk cookie is asked, because none can exist yet: the cookie is typed
    in at a table's lock card, and a PC out of the box shows the bare
    `/station`. What the route may do is narrow enough to need no more: it
    keeps a three-minute page line under an id the page minted, and answers
    only the move waiting for that id. It sets no cookie, reads no table and
    says nothing about any other page; the kiosk password stays the only door
    into work.
    """
    if not connection_on_factory_lan(request):
        raise HTTPException(status_code=403, detail=STATION_OFF_LAN_DETAIL)


# The cookie-less beat's second ceiling, per address (the security review of
# 24.10.2026): a LAN caller mints device ids for free, so the per-page class
# alone bounds nothing. Sixty in ten minutes is a handful of unseated PCs
# beating at once -- the hairpin makes the floor one address -- and a PC is
# unseated for minutes, not shifts.
_pc_beat_unseated_addr_rate = Depends(RateLimit("pc_beat_unseated_addr", limit=60, window=600))


@router.post(
    "/station/pc-beat",
    dependencies=[Depends(station_lan_gate), _pc_beat_rate, _pc_beat_unseated_addr_rate],
)
async def unseated_pc_beat(
    data: PcBeat,
    request: Request,
    db: AsyncSession = Depends(get_db),
    kiosk_token: str | None = Cookie(None),
) -> dict:
    """The beat of a PC page that knows no table yet: seated from «Пристрої» («О-4c»).

    «СК-29»: whatever kiosk cookie came along (usually none) names the
    identity kept on the line and matched against a move's addressee.

    «ЗС-1a»: a PC that lost its table today still counts as heard.
    """
    address = client_ip(request)
    result = await station_pages.beat_unseated(
        data.device_id, address, data.touches, kid=kiosk_device_id(kiosk_token)
    )
    await contact_losses.heard_unseated(db, data.device_id, address)
    return _ok(result)


@router.post(
    "/station/{code}/tablet/commands/{command_id}/ack", dependencies=[_station, _beat_rate]
)
async def tablet_command_ack(
    code: str, command_id: str, data: TabletAck, db: AsyncSession = Depends(get_db)
) -> dict:
    """The page says what came of a command, before it acts on a reboot."""
    del code
    return await _answer_tablet_command(db, command_id, data)


@router.post("/station/tablet-beat/commands/{command_id}/ack", dependencies=[_station, _beat_rate])
async def tablet_home_command_ack(
    command_id: str, data: TabletAck, db: AsyncSession = Depends(get_db)
) -> dict:
    """The same answer from a page with no table to put in the address («СК-38»)."""
    return await _answer_tablet_command(db, command_id, data)


async def _answer_tablet_command(db: AsyncSession, command_id: str, data: TabletAck) -> dict:
    tablet = await station_tablets.load_by_device(db, data.device_id)
    if tablet is None or not await station_tablets.answer(
        db, tablet, command_id, data.status, data.error
    ):
        raise HTTPException(status_code=404, detail="Такої команди для цього планшета немає")
    return _ok(None)


_BEFORE = Query(None, max_length=64)


@router.get(
    "/station/{code}/day", dependencies=[_station, _station_day_rate, _station_day_addr_rate]
)
async def get_station_day(
    code: str,
    before: str | None = _BEFORE,
    limit: int = station_day_feed.FEED_LIMIT_DEFAULT,
    db: AsyncSession = Depends(get_db),
    kiosk_token: str | None = Cookie(None),
) -> dict:
    """«Мій день»: the day of the person seated at this table now («Р-27w-1», P-217 W8).

    Newest first, `limit` rows (1..20, clamped) strictly older than `before`.
    Only a kiosk cookie bound to THIS table may ask, as for the person's photo;
    nobody seated is `seat_id: null` and no rows. Read-only.
    """
    return _ok(
        await station_day_feed.day_feed(
            db, code, bound_table=kiosk_table(kiosk_token), before=before, limit=limit
        )
    )


@router.get("/station/{code}/orders", dependencies=[_station])
async def get_station_orders(code: str, db: AsyncSession = Depends(get_db)) -> dict:
    """The orders in work for the assembly picker («У-4»), with the pick mode.

    `code` names the screen asking; every assembly table reads the same queue,
    and the code only picks the printer the unit label's estimate is for («НЛ-3a»).
    """
    workplace = await production.workplace_or_none(db, code)
    return _ok(await order_reads.station_orders(db, workplace))


_FOR_TABLE = Query(None, alias="table", max_length=64)


@router.get("/batteries", dependencies=[_station])
async def get_station_batteries(
    table: str | None = _FOR_TABLE, db: AsyncSession = Depends(get_db)
) -> dict:
    """The picker's cards; `?table=<code>` names the printer the estimate is for («НЛ-3a»)."""
    workplace = await production.workplace_or_none(db, table)
    return _ok(await production.station_batteries(db, workplace))


@router.get("/defect-reasons", dependencies=[_station])
async def get_station_defect_reasons(db: AsyncSession = Depends(get_db)) -> dict:
    return _ok(await production.station_defect_reasons(db))


_SERIALS = Query("", alias="serials")


def _serial_list(serials: str) -> list[str]:
    return [part.strip() for part in serials.split(",") if part.strip()]


@router.get("/units", dependencies=[_station])
async def get_unit_states(serials: str = _SERIALS, db: AsyncSession = Depends(get_db)) -> dict:
    """What became of these serials — the run's own list, read back («П-1», 20.09.2026).

    The screen that printed them must be able to say which are packs and which
    are still paper, and it may not answer that from its own memory: a Chromium
    restart empties it, and a second screen at the same table never had it.
    Serials are comma-separated, at most 200; one that no longer exists is left
    out of the answer rather than refusing the whole list.
    """
    return _ok(await production_reads.unit_states(db, _serial_list(serials)))


_HISTORY = Query(0, ge=0, le=production_reads.TABLE_HISTORY_MAX)
_SEARCH = Query(None, max_length=32)


async def _table_labels_answer(
    db: AsyncSession, workplace: Workplace, history: int, q: str | None
) -> dict:
    """One read, two modes: the table's parts, or the search when `q` is given."""
    if q is not None:
        digits = production_reads.clean_search_digits(q)
        return _ok({"search": await production_reads.search_labels(db, workplace, digits)})
    return _ok(await production_reads.table_labels(db, workplace, history=history))


@router.get("/table-labels", dependencies=[_station, _table_labels_rate, _table_labels_addr_rate])
async def get_table_labels(
    workplace_code: str,
    history: int = _HISTORY,
    q: str | None = _SEARCH,
    db: AsyncSession = Depends(get_db),
) -> dict:
    """«Передрукувати» read from the database («ДР-6», P-169 F1–F4).

    The labels this table printed that are still paper, by run; how many it
    printed were scanned and, with `history`, the newest of those; with `q`,
    the live labels of the whole plant whose number holds those digits.
    """
    workplace = await production.labels_table(db, workplace_code=workplace_code)
    return await _table_labels_answer(db, workplace, history, q)


@router.post("/units", dependencies=[_station, _units_rate])
async def create_units(body: UnitsBody, db: AsyncSession = Depends(get_db)) -> dict:
    return _ok(
        await production.create_units(
            db,
            body.workplace_code,
            body.battery_id,
            body.quantity,
            expected_worker_id=body.expected_worker_id,
            order_id=body.order_id,
            follow=body.follow,
            expected_seat_id=body.expected_seat_id,
        )
    )


@router.post("/units/{serial}/reprint", dependencies=[_station, _units_rate])
async def reprint_unit(serial: str, body: ReprintBody, db: AsyncSession = Depends(get_db)) -> dict:
    return _ok(await production.reprint_unit(db, serial, body.workplace_code))


@router.post("/runs/{run_id}/finish", dependencies=[_station, _units_rate])
async def finish_run(run_id: int, body: ReprintBody, db: AsyncSession = Depends(get_db)) -> dict:
    """«Надрукувати решту» at the wall. One call for the whole remainder.

    Not k reprints («М-1», 17.09.2026): a reprint is an event in the person's
    own scan list, and a label that never came out has nothing to repeat.
    """
    return _ok(await production.finish_run(db, run_id, workplace_code=body.workplace_code))


@router.get("/table-run", dependencies=[_station])
async def get_table_run(workplace_code: str, db: AsyncSession = Depends(get_db)) -> dict:
    """The table's unfinished run («ДР-1», P-166 D3), asked when the station opens."""
    return _ok(await production.table_label_run(db, workplace_code=workplace_code))


@router.get("/runs/{run_id}", dependencies=[_station])
async def get_run(run_id: int, workplace_code: str, db: AsyncSession = Depends(get_db)) -> dict:
    """One run of this table, label by label -- asked every second while it prints."""
    return _ok(await production.label_run_card(db, run_id, workplace_code=workplace_code))


@router.post("/runs/{run_id}/stop", dependencies=[_station, _units_rate])
async def stop_run(run_id: int, body: RunWallBody, db: AsyncSession = Depends(get_db)) -> dict:
    return _ok(await production.stop_label_run(db, run_id, workplace_code=body.workplace_code))


@router.post("/runs/{run_id}/continue", dependencies=[_station, _units_rate])
async def continue_run(run_id: int, body: RunWallBody, db: AsyncSession = Depends(get_db)) -> dict:
    return _ok(
        await production.continue_label_run(
            db, run_id, body.uncertain_printed, workplace_code=body.workplace_code
        )
    )


@router.post("/runs/{run_id}/close", dependencies=[_station, _units_rate])
async def close_run(run_id: int, body: RunWallBody, db: AsyncSession = Depends(get_db)) -> dict:
    return _ok(
        await production.close_label_run(
            db, run_id, body.uncertain_printed, workplace_code=body.workplace_code
        )
    )


@router.post("/runs/{run_id}/reprint", dependencies=[_station, _units_rate])
async def reprint_run(
    run_id: int, body: RunReprintWallBody, db: AsyncSession = Depends(get_db)
) -> dict:
    """«Надрукувати вибрані ще раз» («ДР-4»): a reprint run of the chosen labels."""
    return _ok(
        await production.reprint_label_run(
            db, run_id, body.first, body.last, workplace_code=body.workplace_code
        )
    )


@router.post("/scan", dependencies=[_station, _refusals, _scan_rate, _scan_addr_rate])
async def scan(
    body: ScanBody,
    db: AsyncSession = Depends(get_db),
    kiosk_token: str | None = Cookie(None),
) -> dict:
    return _ok(
        await production.record_scan(
            db,
            body.serial,
            body.workplace_code,
            body.source,
            clock=await body.clock(
                body.workplace_code, bench_tid(kiosk_token, body.workplace_code)
            ),
        )
    )


@router.post("/test-result", dependencies=[_station, _refusals, _scan_rate, _scan_addr_rate])
async def test_result(
    body: TestResultBody,
    db: AsyncSession = Depends(get_db),
    kiosk_token: str | None = Cookie(None),
) -> dict:
    return _ok(
        await production.record_test_result(
            db,
            body.serial,
            body.workplace_code,
            body.verdict,
            body.defect_reason,
            body.defect_stage,
            clock=await body.clock(
                body.workplace_code, bench_tid(kiosk_token, body.workplace_code)
            ),
        )
    )


@router.post("/defect", dependencies=[_station, _refusals, _scan_rate, _scan_addr_rate])
async def floor_defect(body: FloorDefectBody, db: AsyncSession = Depends(get_db)) -> dict:
    """«Брак» at an assembly, welding or soldering table («КЯ-1», 25.10.2026).

    The scan's own doors -- the STATION gate, the refusal counter and the two
    rate limits -- because it is a scan of a pack in somebody's hand, at a table.
    """
    return _ok(
        await production.record_floor_defect(
            db, body.serial, body.workplace_code, body.defect_reason, body.defect_stage
        )
    )


# =============================================================================
# BIND (a worker's phone)
# =============================================================================


@router.get("/workplace/{code}", dependencies=[_workplace_view_rate])
async def get_workplace_for_phone(
    code: str, db: AsyncSession = Depends(get_db), user: Worker = Depends(bind_gate)
) -> dict:
    view = await production.phone_workplace(db, user, code)
    # «Т-6a»: the headless table's number -- how often a phone opens it.
    await station_touches.add_phone_open(user.id, view["workplace"]["code"])
    return _ok(view)


@router.post("/bind", dependencies=[_bind_rate, _bind_ip_rate])
async def bind(
    body: BindBody,
    request: Request,
    db: AsyncSession = Depends(get_db),
    user: Worker = Depends(get_current_user),
) -> dict:
    """Take a table from the phone («СК-23», «СК-24»): by a table's code, or by a proved device.

    With `session_id` the code is the proof, and it has to be the table's
    named in the body -- a code drawn at another table seats nobody here.
    Without it, the device must already be proved today, and «present today»
    still stands in front of the seat. The answer is the seat answer of
    `table_login` (`result` = bound / occupied / refused).
    """
    geo = geo_signal.parse(body.geo)
    if body.session_id:
        device = session_id_of(request)
        if not device:
            raise HTTPException(status_code=403, detail=FLOOR_PROOF_REFUSAL)
        code = await table_login.take_table_code(body.session_id, device)
        if (code.workplace_code or "") != body.workplace_code.strip().lower():
            raise HTTPException(status_code=409, detail=table_login.WRONG_TABLE)
        await prove_device(db, device, code.workplace_code, geo)
        table_login.note_place(db, user, code.workplace_code or "", geo)
        seat = await table_login.seat_at_code(
            db,
            user,
            code,
            displace=body.displace,
            expected_occupant_id=body.expected_occupant_id,
            expected_seat_id=body.expected_seat_id,
            raise_refusal=True,
        )
        if seat is None:
            raise HTTPException(status_code=403, detail=FLOOR_PROOF_REFUSAL)
        return _ok(seat)

    await require_floor_proof(request, user)
    presence: str | None = None
    if floor_proof_required(user):
        found = await present_today(db, user)
        if not found.ok:
            raise HTTPException(status_code=403, detail=NOT_PRESENT_REFUSAL)
        presence = found.by
    seat = await production.bind_worker(
        db,
        user,
        body.workplace_code,
        body.displace,
        body.expected_occupant_id,
        expected_seat_id=body.expected_seat_id,
    )
    return _ok({**seat, "presence": presence})


@router.post("/release", dependencies=[_bind_rate, _bind_ip_rate])
async def release(db: AsyncSession = Depends(get_db), user: Worker = Depends(bind_gate)) -> dict:
    return _ok(await production.release_binding(db, user, "left"))


# --- The phone's own table («М-5», 17.09.2026). Same BIND gate, and the
# binding itself is the authorisation: no table travels in a body, so no
# request can name a table the caller is not standing at. ---


@router.post("/my-table/defect", dependencies=[_my_table_rate])
async def my_table_defect(
    body: MyTableDefectBody, db: AsyncSession = Depends(get_db), user: Worker = Depends(bind_gate)
) -> dict:
    """The holder's «Брак» from the phone, for their own table only («КЯ-1»)."""
    return _ok(
        await production.my_table_defect(
            db, user, body.serial, body.defect_reason, body.defect_stage
        )
    )


@router.get("/my-table/defect-reasons")
async def get_my_table_defect_reasons(
    db: AsyncSession = Depends(get_db), _user: Worker = Depends(bind_gate)
) -> dict:
    """The reasons «Брак» offers on the holder's phone («КЯ-10»): the station's list.

    The station's own `/defect-reasons` sits behind the kiosk cookie, which a
    phone never carries -- the phone's dialog read it, got a 401, and the
    worker was thrown out of the cabinet. The same list behind the BIND gate.
    """
    return _ok(await production.station_defect_reasons(db))


@router.get("/my-table/batteries")
async def get_my_table_batteries(
    db: AsyncSession = Depends(get_db), user: Worker = Depends(bind_gate)
) -> dict:
    return _ok(await production.my_table_batteries(db, user))


@router.get("/my-table/units")
async def get_my_table_unit_states(
    serials: str = _SERIALS,
    db: AsyncSession = Depends(get_db),
    _user: Worker = Depends(bind_gate),
) -> dict:
    """The same read for the phone, behind its own gate: the bound worker's cookie."""
    return _ok(await production_reads.unit_states(db, _serial_list(serials)))


@router.get("/my-table/table-labels", dependencies=[_my_table_labels_rate, _table_labels_addr_rate])
async def get_my_table_labels(
    history: int = _HISTORY,
    q: str | None = _SEARCH,
    db: AsyncSession = Depends(get_db),
    user: Worker = Depends(bind_gate),
) -> dict:
    """The phone's twin of `/table-labels`: the table its holder is bound to."""
    workplace = await production.labels_table(db, actor=user)
    return await _table_labels_answer(db, workplace, history, q)


@router.post("/my-table/units", dependencies=[_my_table_rate])
async def create_my_table_units(
    body: MyUnitsBody, db: AsyncSession = Depends(get_db), user: Worker = Depends(bind_gate)
) -> dict:
    return _ok(
        await production.my_table_units(
            db, user, body.battery_id, body.quantity, follow=body.follow
        )
    )


@router.post("/my-table/units/{serial}/reprint", dependencies=[_my_table_rate])
async def reprint_my_table_unit(
    serial: str, db: AsyncSession = Depends(get_db), user: Worker = Depends(bind_gate)
) -> dict:
    return _ok(await production.my_table_reprint(db, user, serial))


@router.post("/my-table/runs/{run_id}/finish", dependencies=[_my_table_rate])
async def finish_my_table_run(
    run_id: int, db: AsyncSession = Depends(get_db), user: Worker = Depends(bind_gate)
) -> dict:
    """«Надрукувати решту» from the phone — the run's own author, at its own table."""
    return _ok(await production.finish_run(db, run_id, actor=user))


@router.get("/my-table/run")
async def get_my_table_run(
    db: AsyncSession = Depends(get_db), user: Worker = Depends(bind_gate)
) -> dict:
    """The phone's twin of `/table-run`: the people at that table see its run."""
    return _ok(await production.table_label_run(db, actor=user))


@router.get("/my-table/runs/{run_id}")
async def get_my_table_run_card(
    run_id: int, db: AsyncSession = Depends(get_db), user: Worker = Depends(bind_gate)
) -> dict:
    return _ok(await production.label_run_card(db, run_id, actor=user))


@router.post("/my-table/runs/{run_id}/stop", dependencies=[_my_table_rate])
async def stop_my_table_run(
    run_id: int, db: AsyncSession = Depends(get_db), user: Worker = Depends(bind_gate)
) -> dict:
    return _ok(await production.stop_label_run(db, run_id, actor=user))


@router.post("/my-table/runs/{run_id}/continue", dependencies=[_my_table_rate])
async def continue_my_table_run(
    run_id: int,
    body: RunPhoneBody,
    db: AsyncSession = Depends(get_db),
    user: Worker = Depends(bind_gate),
) -> dict:
    return _ok(await production.continue_label_run(db, run_id, body.uncertain_printed, actor=user))


@router.post("/my-table/runs/{run_id}/close", dependencies=[_my_table_rate])
async def close_my_table_run(
    run_id: int,
    body: RunPhoneBody,
    db: AsyncSession = Depends(get_db),
    user: Worker = Depends(bind_gate),
) -> dict:
    return _ok(await production.close_label_run(db, run_id, body.uncertain_printed, actor=user))


@router.post("/my-table/runs/{run_id}/reprint", dependencies=[_my_table_rate])
async def reprint_my_table_run(
    run_id: int,
    body: RunReprintPhoneBody,
    db: AsyncSession = Depends(get_db),
    user: Worker = Depends(bind_gate),
) -> dict:
    return _ok(await production.reprint_label_run(db, run_id, body.first, body.last, actor=user))


# =============================================================================
# VIEW / MANAGE (the panel)
# =============================================================================


@router.get("/label-runs", dependencies=[Depends(_manage)])
async def get_label_runs(
    day: date | None = Query(None), db: AsyncSession = Depends(get_db)
) -> dict:
    """«Запуски друку» («ДР-2»): the day's unit runs and every run still open."""
    return _ok(await label_run.runs_of_day(db, day or today_kyiv()))


@router.get("/label-runs/{run_id}", dependencies=[Depends(_manage)])
async def get_label_run(run_id: int, db: AsyncSession = Depends(get_db)) -> dict:
    """One run of «Запуски друку», label by label."""
    return _ok(await production.panel_label_run(db, run_id))


@router.post("/label-runs/{run_id}/reprint", dependencies=[_units_rate])
async def panel_reprint_run(
    run_id: int,
    body: RunReprintPhoneBody,
    db: AsyncSession = Depends(get_db),
    user: Worker = Depends(_manage),
) -> dict:
    """«Вийшли не всі» from the panel («ДР-4»): on the printer of the run's own table."""
    return _ok(await production.panel_reprint_label_run(db, run_id, body.first, body.last, user))


@router.post("/label-runs/{run_id}/continue", dependencies=[Depends(_manage), _units_rate])
async def panel_continue_run(run_id: int, db: AsyncSession = Depends(get_db)) -> dict:
    """«Продовжити» from the panel («ДР-4»): the labels after the uncertain one only.

    No answer is read: the office never says whether a label it cannot see
    came out. An older page's `uncertain_printed` is ignored.
    """
    return _ok(await production.panel_continue_label_run(db, run_id))


@router.post("/label-runs/{run_id}/close", dependencies=[Depends(_manage), _units_rate])
async def panel_close_run(
    run_id: int, body: PanelRunBody, db: AsyncSession = Depends(get_db)
) -> dict:
    return _ok(await production.panel_close_label_run(db, run_id, body.uncertain_printed))


@router.get("/workplaces", dependencies=[Depends(_view)])
async def get_workplaces(
    db: AsyncSession = Depends(get_db), user: Worker = Depends(get_current_user)
) -> dict:
    return _ok(await production.list_workplaces(db, user))


@router.get("/workplaces/devices", dependencies=[Depends(_table_devices)])
async def get_table_devices(
    db: AsyncSession = Depends(get_db), user: Worker = Depends(get_current_user)
) -> dict:
    """Every table with its zone, what stands on it and its printer, in the scheme's order.

    «Я-20» / «Я-21»: the table's card, the list «Столи» and the picker
    «Поставити на стіл…» read this; the zones carry the code, name and stage a
    new table there starts with. A device's id is answered only to a holder
    of `MANAGE_DEVICES` (the P-161 amendment); every other reader gets None.
    """
    with_ids = Permission.MANAGE_DEVICES in permissions_for(user)
    return _ok(await device_admin.tables_with_devices(db, with_ids=with_ids))


@router.get("/printers", dependencies=[Depends(_manage)])
async def get_table_printers(db: AsyncSession = Depends(get_db)) -> dict:
    """The printers a table may be pointed at, for the «Столи» card's select.

    `manage_production`, not `manage_system`: choosing which machine a table
    prints on is a shop-floor decision, while enrolling and revoking its agent
    is not. The answer carries no key, no hostname and no heartbeat -- those
    live on «Принтери столів», behind the other right.
    """
    return _ok(await production.list_table_printers(db))


@router.get("/posts", dependencies=[Depends(_manage)])
async def get_post_options(db: AsyncSession = Depends(get_db)) -> dict:
    """The posts the «Хто працює за столом» control offers.

    Here and not in `admin.py` because every `/specializations` route is gated
    on `register_workers` or `manage_posts`, and a shift lead narrowing a table
    holds neither. Codes, labels and the trade -- nothing else about a post.
    """
    return _ok(await production.list_post_options(db))


@router.post("/workplaces")
async def create_workplace(
    body: WorkplaceCreateBody, db: AsyncSession = Depends(get_db), user: Worker = Depends(_manage)
) -> dict:
    """A new table, switched off, standing where the scheme puts it («Я-19» D7).

    Never refused for want of room: a full zone gives its corner and `notice`
    says so. Refused for a code already taken or a zone that is not there.
    """
    return _ok(
        await canvas_service.create_table(
            db,
            user,
            zone_item_id=body.zone_item_id,
            x=body.x,
            y=body.y,
            code=body.code,
            label_uk=body.label_uk,
            station_kind=body.station_kind,
            kind_given="station_kind" in body.model_fields_set,
            allowed_posts=body.allowed_posts,
            version=body.version,
        )
    )


@router.delete("/workplaces/{workplace_id}")
async def remove_workplace(
    workplace_id: int, db: AsyncSession = Depends(get_db), user: Worker = Depends(_manage)
) -> dict:
    """«Видалити стіл» or «Прибрати зі схеми» («Я-19» D8) -- the server picks by `first_on_at`.

    `deleted` says which happened. Refused while a device stands on the table,
    while a plan seats somebody there, or while somebody works at it.
    """
    return _ok(await canvas_service.remove_table(db, user, workplace_id))


@router.post("/workplaces/{workplace_id}/place")
async def place_workplace(
    workplace_id: int,
    body: WorkplacePlaceBody,
    db: AsyncSession = Depends(get_db),
    user: Worker = Depends(_manage),
) -> dict:
    """«Повернути на схему» («Я-20» D4): a table from «Прибрані» stands in the zone named."""
    return _ok(
        await canvas_service.place_table(
            db, user, workplace_id, body.zone_item_id, version=body.version
        )
    )


@router.get("/workplaces/qr-sheet.png", dependencies=[Depends(_manage)])
async def get_qr_sheet(page: int = Query(1, ge=1), db: AsyncSession = Depends(get_db)) -> Response:
    """The laminated sheet: not enveloped, and never cached — a table added a
    minute ago must be on the sheet printed now.

    A shop past 35 tables prints on several sheets («О-3»): `page` chooses one
    and `X-Page-Count` says how many there are, so a caller that did not count
    the tables itself still knows what it is holding.
    """
    png, pages = await production.qr_sheet_png(db, page)
    return Response(
        content=png,
        media_type="image/png",
        headers={"Cache-Control": "no-store", "X-Page-Count": str(pages)},
    )


@router.get("/workplaces/{workplace_id}/qr.png", dependencies=[_card_rate])
async def get_qr_card(
    workplace_id: int, db: AsyncSession = Depends(get_db), user: Worker = Depends(_manage)
) -> Response:
    """One table's card, for a sticker that wore out on the floor.

    Not enveloped and never cached, like the sheet: a name edited a minute ago
    must be on the card printed now. Rate-limited on its own bucket because
    every call renders a 100 mm page at 300 dpi and writes an audit row.

    A GET changes no table: one that is off is refused, and the page switches
    it on first with `POST /workplaces/{id}/switch-on-for-sticker`.
    """
    png = await production.qr_card_png(db, workplace_id, user)
    return Response(content=png, media_type="image/png", headers={"Cache-Control": "no-store"})


@router.post("/workplaces/{workplace_id}/switch-on-for-sticker")
async def switch_on_for_sticker(
    workplace_id: int, db: AsyncSession = Depends(get_db), user: Worker = Depends(_manage)
) -> dict:
    """«Я-19» D2: a sticker printed for a table that is off switches it on -- a write, not a GET.

    The foreign-Origin check covers it as it covers every write; the journal
    says the sticker turned the table on.
    """
    return _ok(await production.switch_on_for_sticker(db, user, workplace_id))


@router.put("/workplaces/{workplace_id}")
async def update_workplace(
    workplace_id: int,
    body: WorkplaceUpdateBody,
    db: AsyncSession = Depends(get_db),
    user: Worker = Depends(_manage),
) -> dict:
    # Only the keys the client sent: an absent key is «не чіпати».
    changes = body.model_dump(include=body.model_fields_set)
    return _ok(await production.update_workplace(db, user, workplace_id, changes))


@router.get("/hall", dependencies=[Depends(_view)])
async def get_hall(db: AsyncSession = Depends(get_db)) -> dict:
    """The hall plan («О-5»): whoever may read the floor may read where the tables stand."""
    return _ok(await canvas_service.load_document(db, canvas_service.HALL))


@router.put("/hall", dependencies=[_hall_save_rate])
async def save_hall(
    body: HallBody, db: AsyncSession = Depends(get_db), user: Worker = Depends(_manage)
) -> dict:
    """Replace the drawing. A save over an older version is a 409 that names who saved last."""
    return _ok(
        await canvas_service.save_document(db, user, canvas_service.HALL, body.version, body.items)
    )


@router.post("/hall/seed")
async def seed_hall(
    body: SeedBody | None = None,
    db: AsyncSession = Depends(get_db),
    user: Worker = Depends(_manage),
) -> dict:
    """Fill an empty plan from the workbook; every table it draws becomes a row, switched off.

    With `replace` and the version seen, a drawing that is not empty is
    replaced by the workbook's whole -- the confirm on the page says so.
    """
    seed = body or SeedBody()
    return _ok(await canvas_service.seed_hall(db, user, replace=seed.replace, version=seed.version))


@router.post("/hall/mint-paper")
async def mint_paper_tables(
    body: MintBody, db: AsyncSession = Depends(get_db), user: Worker = Depends(_manage)
) -> dict:
    """Kept one release for a page older than the server («Я-19»): nothing is on paper.

    The migration `d4a9e2c7b158` made every table on paper a row; the press
    answers the document unchanged. A press over an older version is still a
    409 naming who saved last. The release after «Я-19» removes the route.
    """
    return _ok(await canvas_service.mint_paper_tables(db, user, version=body.version))


@router.get("/seatable", dependencies=[Depends(_manage)])
async def get_seatable(db: AsyncSession = Depends(get_db)) -> dict:
    """Whom the seat dialog offers -- the same people the seat route accepts."""
    return _ok(await production.seatable_people(db))


@router.post("/workplaces/{code}/seat", dependencies=[_seat_rate])
async def seat_worker(
    code: str,
    body: SeatBody,
    db: AsyncSession = Depends(get_db),
    user: Worker = Depends(_manage),
) -> dict:
    """Put a person without a phone at a table («Р-18», 20.09.2026).

    The answer is `bind_worker`'s, word for word — an occupied table comes back
    as `occupied` with the person sitting there, and the panel asks before it
    displaces anybody, exactly as the phone does.
    """
    return _ok(
        await production.seat_worker(
            db,
            user,
            code,
            body.worker_id,
            body.displace,
            body.expected_occupant_id,
            body.expected_seat_id,
        )
    )


@router.post("/workplaces/{code}/release", dependencies=[_seat_rate])
async def release_table(
    code: str, db: AsyncSession = Depends(get_db), user: Worker = Depends(_manage)
) -> dict:
    return _ok(await production.release_table(db, user, code))


@router.put("/idle-threshold")
async def put_idle_threshold(
    body: IdleThresholdBody, db: AsyncSession = Depends(get_db), user: Worker = Depends(_manage)
) -> dict:
    return _ok(await production.set_idle_threshold(db, body.minutes, user))


@router.put("/pick-mode")
async def put_pick_mode(
    body: PickModeBody, db: AsyncSession = Depends(get_db), user: Worker = Depends(_manage)
) -> dict:
    """«Лише за замовленням» or both («У-4») — the owner's switch, the foreman's card."""
    return _ok(await production.set_pick_mode(db, body.mode, user))


@router.get("/settings", dependencies=[Depends(_view)])
async def get_settings(db: AsyncSession = Depends(get_db)) -> dict:
    return _ok(await production.settings_view(db))


@router.put("/current-battery")
async def put_current_battery(
    body: CurrentBatteryBody, db: AsyncSession = Depends(get_db), user: Worker = Depends(_manage)
) -> dict:
    return _ok(await production.set_current_battery(db, body.battery_id, user))


@router.post("/units/{serial}/defect")
async def mark_defect(
    serial: str,
    body: DefectBody,
    db: AsyncSession = Depends(get_db),
    user: Worker = Depends(_correct),
) -> dict:
    return _ok(
        await production.mark_defect(db, serial, body.defect_reason, body.defect_stage, user)
    )


@router.post("/units/{serial}/rework")
async def rework_unit(
    serial: str, db: AsyncSession = Depends(get_db), user: Worker = Depends(_correct)
) -> dict:
    return _ok(await production.rework_unit(db, serial, user))


@router.post("/units/{serial}/scrap")
async def scrap_unit(
    serial: str, db: AsyncSession = Depends(get_db), user: Worker = Depends(_correct)
) -> dict:
    return _ok(await production.scrap_unit(db, serial, user))


@router.get("/defect-options", dependencies=[Depends(_correct)])
async def get_defect_options(db: AsyncSession = Depends(get_db)) -> dict:
    """The desk «Позначити брак» picker: the testing table's reasons and stages («КЯ-4»).

    The station's own `/defect-reasons` sits behind the kiosk cookie, which a
    desk in the office does not carry.
    """
    return _ok(await production.station_defect_reasons(db))


@router.get("/creditable")
async def get_creditable(
    db: AsyncSession = Depends(get_db), user: Worker = Depends(_correct)
) -> dict:
    """Whom «Зарахувати іншому» offers this corrector -- the same people the route accepts."""
    return _ok(await production.creditable_people(db, user))


@router.post("/events/{event_id}/recredit")
async def recredit_event(
    event_id: int,
    body: RecreditBody,
    db: AsyncSession = Depends(get_db),
    user: Worker = Depends(_correct),
) -> dict:
    """Credit one work scan to the person who actually did it («КЯ-4», 25.10.2026)."""
    return _ok(await production.recredit_event(db, event_id, body.worker_id, body.reason, user))


@router.get("/unattributed")
async def get_unattributed(
    day: date | None = Query(None),
    db: AsyncSession = Depends(get_db),
    user: Worker = Depends(_correct),
) -> dict:
    """«Нічиї скани» («КЯ-13»): the day's «Не зараховано нікому» by table and by run.

    Plant-wide for every corrector: tables are not people, and no row here
    names anybody. Whom a run may go to is the picker's question
    (`/creditable`), and the commit asks the reach of every scan."""
    return _ok(await production_reads.unattributed_runs(db, day or today_kyiv()))


@router.post("/unattributed/recredit")
async def recredit_unattributed(
    body: RecreditRunBody,
    db: AsyncSession = Depends(get_db),
    user: Worker = Depends(_correct),
) -> dict:
    """Credit a run of nobody's scans to one person: a preview, or the commit («КЯ-13»)."""
    return _ok(
        await production.recredit_unattributed(
            db,
            body.workplace_id,
            body.start,
            body.end,
            body.to_worker_id,
            body.reason,
            user,
            body.preview,
        )
    )


@router.get("/units/change-battery/options")
async def get_change_battery_options(
    db: AsyncSession = Depends(get_db), user: Worker = Depends(_correct)
) -> dict:
    """«Змінити виріб» («КЯ-14»): the active cards, the reasons and the printers it offers."""
    return _ok(await unit_article.change_options(db))


@router.post("/units/change-battery")
async def change_battery(
    body: ChangeBatteryBody,
    db: AsyncSession = Depends(get_db),
    user: Worker = Depends(_correct),
) -> dict:
    """Move packs to another article, pack by pack, with a reason («КЯ-14», 30.10.2026).

    `preview: true` answers every pack's verdict and writes nothing.
    """
    return _ok(
        await unit_article.change_battery(
            db, user, body.serials, body.to_battery_id, body.reason, preview=body.preview
        )
    )


@router.post("/units/change-battery/labels")
async def reprint_changed(
    body: ChangedReprintBody,
    db: AsyncSession = Depends(get_db),
    user: Worker = Depends(_correct),
) -> dict:
    """The moved packs' labels printed again under the article they have now («КЯ-14»).

    Not `/units/{serial}/reprint`: that path is the station's, registered
    above, and would swallow a serial spelled «change-battery».
    """
    return _ok(await unit_article.reprint_changed(db, user, body.serials, body.printer_id))


@router.post("/people/{worker_id}/norm-balance/reset")
async def reset_norm_balance(
    worker_id: int,
    body: NormBalanceResetBody,
    db: AsyncSession = Depends(get_db),
    user: Worker = Depends(_correct),
    _rules: Worker = Depends(_pay_rules),
) -> dict:
    """«Скинути баланс з дати…» («КЯ-12», 30.10.2026): a correction of the production book.

    Since the «БХ-2a» review it also asks for `manage_pay_rates`: the premium
    counts a period from `max(start, reset_from)` (`premium._starts`), so a reset
    raises the premium -- it changes pay by rule. The reach rule (own people
    only) stays in `norm_balance.reset_balance`.
    """
    return _ok(await norm_balance.reset_balance(db, worker_id, body.reset_from, body.reason, user))


@router.delete("/units/{serial}")
async def delete_test_unit(
    serial: str,
    body: TestUnitDeleteBody,
    db: AsyncSession = Depends(get_db),
    user: Worker = Depends(_programmer),
    _limit: None = _unit_delete_rate,
) -> dict:
    """Delete one test pack for good, at any stage, leaving its tombstone («КЯ-8»).

    The bucket comes after the door, so nobody else's refused calls spend the
    programmer's ten an hour.
    """
    return _ok(await production.delete_test_unit(db, user, serial, body.confirm_serial))


# =============================================================================
# The bin and the tombstone: «П-8», 20.09.2026
# =============================================================================


_DISCARDED_FROM = Query(None, alias="discarded_from")
_DISCARDED_TO = Query(None, alias="discarded_to")


@router.get("/printed/erasable", dependencies=[_labels_panel_rate, Depends(_erase)])
async def get_erasable_labels(
    discarded_from: date | None = _DISCARDED_FROM,
    discarded_to: date | None = _DISCARDED_TO,
    worker_id: int | Literal["unattributed"] | None = None,
    db: AsyncSession = Depends(get_db),
) -> dict:
    """How many binned labels an erase would take, and what keeps the rest.

    Behind the erase right, because it answers a question only somebody who
    may erase has a reason to ask — but on the panel's own bucket: counting
    is not erasing, and a person moving a date picker must not spend the
    five attempts an hour the write is allowed.
    """
    return _ok(
        await production.erasable_labels(
            db,
            discarded_from=discarded_from,
            discarded_to=discarded_to,
            worker_id=worker_id,
        )
    )


@router.post("/printed/discard", dependencies=[_labels_panel_rate])
async def discard_printed_labels(
    body: LabelDiscardBody, db: AsyncSession = Depends(get_db), user: Worker = Depends(_manage)
) -> dict:
    """Bin the unused labels of a range — anyone's, including the rows nobody was credited with.

    The panel is the only door to the unattributed bucket: nobody holds those
    labels, so no phone can sweep them.
    """
    return _ok(
        await production.discard_labels(
            db,
            user,
            start_day=body.start,
            end_day=body.end,
            worker_id=body.worker_id,
            expected=body.expected,
        )
    )


@router.post("/printed/restore", dependencies=[_labels_panel_rate])
async def restore_printed_labels(
    body: LabelRestoreBody, db: AsyncSession = Depends(get_db), user: Worker = Depends(_manage)
) -> dict:
    """Take numbers back out of the bin, one serial or a whole sweep."""
    return _ok(await production.restore_labels(db, user, body.serials))


@router.post("/printed/erase", dependencies=[_labels_erase_rate])
async def erase_printed_labels(
    body: LabelEraseBody, db: AsyncSession = Depends(get_db), user: Worker = Depends(_erase)
) -> dict:
    """Delete binned labels for good. Its own right, held at rank 6 and nowhere lower."""
    return _ok(
        await production.erase_labels(
            db,
            user,
            discarded_from=body.discarded_from,
            discarded_to=body.discarded_to,
            worker_id=body.worker_id,
            expected=body.expected,
        )
    )
