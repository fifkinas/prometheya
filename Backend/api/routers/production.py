"""
The shop floor's QR routes, the writing half («З-4», 11.09.2026).

Three kinds of caller, three gates:

- **STATION** — the PC at a table. Nobody is signed in on it, so its
  authority is where it stands and what it holds: the factory LAN AND a valid
  `kiosk_token` cookie, the way the /ws `print` action has always been gated.
  The sentences are core.netpolicy's, shared with the /ws `subscribe` action.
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

from typing import Literal

from fastapi import APIRouter, Cookie, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from core.netpolicy import (
    BIND_OFF_LAN_DETAIL,
    STATION_LOCKED_DETAIL,
    STATION_OFF_LAN_DETAIL,
    STATION_STALE_COOKIE_DETAIL,
    connection_on_factory_lan,
)
from core.permissions import Permission
from core.ratelimit import RateLimit
from core.security import RequirePermission, get_current_user, kiosk_token_is_valid
from database.config import get_db
from database.models import Worker
from services import production_service as production

router = APIRouter(prefix="/api/v1/production", tags=["production"])


def station_gate(request: Request, kiosk_token: str | None = Cookie(None)) -> None:
    """The STATION gate: factory LAN, then a kiosk cookie that still authorises.

    `kiosk_token_is_valid` is also what keeps a plant with no kiosk password
    configured working (it answers yes to any caller then), exactly as the
    tablet's socket does.
    """
    if not connection_on_factory_lan(request):
        raise HTTPException(status_code=403, detail=STATION_OFF_LAN_DETAIL)
    if kiosk_token_is_valid(kiosk_token):
        return
    raise HTTPException(
        status_code=401,
        detail=STATION_STALE_COOKIE_DETAIL if kiosk_token else STATION_LOCKED_DETAIL,
    )


def _bind_lan(request: Request) -> None:
    if not connection_on_factory_lan(request):
        raise HTTPException(status_code=403, detail=BIND_OFF_LAN_DETAIL)


async def bind_gate(
    _on_lan: None = Depends(_bind_lan), user: Worker = Depends(get_current_user)
) -> Worker:
    """The BIND gate. Sub-dependencies resolve in order: the LAN before the cookie."""
    return user


_station = Depends(station_gate)
_units_rate = Depends(RateLimit("production_units", limit=60, window=600))
_scan_rate = Depends(RateLimit("production_scan", limit=600, window=600))
_bind_rate = Depends(RateLimit("production_bind", limit=30, window=600))
_card_rate = Depends(RateLimit("workplace_qr", limit=60, window=600))
_my_table_rate = Depends(RateLimit("my_table_units", limit=30, window=600))
_view = RequirePermission(Permission.VIEW_PRODUCTION)
_manage = RequirePermission(Permission.MANAGE_PRODUCTION)


def _ok(data: object) -> dict:
    return {"status": "success", "data": data}


# --- Bodies. Kept loose on purpose: the service refuses in Ukrainian, while a
# pydantic range error would reach the station as an English list. ---


class UnitsBody(BaseModel):
    workplace_code: str
    battery_id: int | None = None
    quantity: int
    # Whom the station screen drew as holding this table. A table that changed
    # hands since is answered, not credited to the newcomer («О-9»).
    expected_worker_id: int | None = None


class ReprintBody(BaseModel):
    workplace_code: str


class ScanBody(BaseModel):
    serial: str
    workplace_code: str
    source: Literal["station", "handheld", "manual"] = "station"


class TestResultBody(BaseModel):
    serial: str
    workplace_code: str
    verdict: Literal["ok", "defect"]
    defect_reason: str | None = None
    defect_stage: str | None = None


class MyUnitsBody(BaseModel):
    """The phone's mint. No `workplace_code`: the caller's binding is the table."""

    battery_id: int | None = None
    quantity: int


class BindBody(BaseModel):
    workplace_code: str
    displace: bool = False
    # The occupant the phone showed before «Пересісти сюди». With displace, a
    # different person at the table by now is answered `occupied`, not released.
    expected_occupant_id: int | None = None


class WorkplaceCreateBody(BaseModel):
    code: str
    station_kind: str | None = None
    label_uk: str
    display_order: int | None = None
    # Empty or absent both mean «anyone», which is what a new table is.
    allowed_posts: list[str] | None = None


class WorkplaceUpdateBody(BaseModel):
    station_kind: str | None = None
    label_uk: str | None = None
    is_active: bool | None = None
    display_order: int | None = None
    # Null is a real answer here and not «не чіпати»: the key's presence is what
    # the route reads (`model_fields_set`), so sending null detaches the table's
    # own printer and sends its labels back to the plant's machine.
    printer_id: int | None = None
    # Null and [] both open the table to anyone again -- the same key's presence
    # rule as `printer_id`, and the one way to undo a restriction.
    allowed_posts: list[str] | None = None


class CurrentBatteryBody(BaseModel):
    battery_id: int | None = None


class DefectBody(BaseModel):
    defect_reason: str | None = None
    defect_stage: str | None = None


# =============================================================================
# STATION
# =============================================================================


@router.get("/station/{code}", dependencies=[_station])
async def get_station(code: str, db: AsyncSession = Depends(get_db)) -> dict:
    return _ok(await production.station_view(db, code))


@router.get("/batteries", dependencies=[_station])
async def get_station_batteries(db: AsyncSession = Depends(get_db)) -> dict:
    return _ok(await production.station_batteries(db))


@router.get("/defect-reasons", dependencies=[_station])
async def get_station_defect_reasons(db: AsyncSession = Depends(get_db)) -> dict:
    return _ok(await production.station_defect_reasons(db))


@router.post("/units", dependencies=[_station, _units_rate])
async def create_units(body: UnitsBody, db: AsyncSession = Depends(get_db)) -> dict:
    return _ok(
        await production.create_units(
            db,
            body.workplace_code,
            body.battery_id,
            body.quantity,
            expected_worker_id=body.expected_worker_id,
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


@router.post("/scan", dependencies=[_station, _scan_rate])
async def scan(body: ScanBody, db: AsyncSession = Depends(get_db)) -> dict:
    return _ok(await production.record_scan(db, body.serial, body.workplace_code, body.source))


@router.post("/test-result", dependencies=[_station, _scan_rate])
async def test_result(body: TestResultBody, db: AsyncSession = Depends(get_db)) -> dict:
    return _ok(
        await production.record_test_result(
            db,
            body.serial,
            body.workplace_code,
            body.verdict,
            body.defect_reason,
            body.defect_stage,
        )
    )


# =============================================================================
# BIND (a worker's phone)
# =============================================================================


@router.get("/workplace/{code}")
async def get_workplace_for_phone(
    code: str, db: AsyncSession = Depends(get_db), user: Worker = Depends(bind_gate)
) -> dict:
    return _ok(await production.phone_workplace(db, user, code))


@router.post("/bind", dependencies=[_bind_rate])
async def bind(
    body: BindBody, db: AsyncSession = Depends(get_db), user: Worker = Depends(bind_gate)
) -> dict:
    return _ok(
        await production.bind_worker(
            db, user, body.workplace_code, body.displace, body.expected_occupant_id
        )
    )


@router.post("/release", dependencies=[_bind_rate])
async def release(db: AsyncSession = Depends(get_db), user: Worker = Depends(bind_gate)) -> dict:
    return _ok(await production.release_binding(db, user, "left"))


# --- The phone's own table («М-5», 17.09.2026). Same BIND gate, and the
# binding itself is the authorisation: no table travels in a body, so no
# request can name a table the caller is not standing at. ---


@router.get("/my-table/batteries")
async def get_my_table_batteries(
    db: AsyncSession = Depends(get_db), user: Worker = Depends(bind_gate)
) -> dict:
    return _ok(await production.my_table_batteries(db, user))


@router.post("/my-table/units", dependencies=[_my_table_rate])
async def create_my_table_units(
    body: MyUnitsBody, db: AsyncSession = Depends(get_db), user: Worker = Depends(bind_gate)
) -> dict:
    return _ok(await production.my_table_units(db, user, body.battery_id, body.quantity))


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


# =============================================================================
# VIEW / MANAGE (the panel)
# =============================================================================


@router.get("/workplaces", dependencies=[Depends(_view)])
async def get_workplaces(db: AsyncSession = Depends(get_db)) -> dict:
    return _ok(await production.list_workplaces(db))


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
    return _ok(
        await production.create_workplace(
            db,
            user,
            body.code,
            body.station_kind,
            body.label_uk,
            body.display_order,
            body.allowed_posts,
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
    """
    png = await production.qr_card_png(db, workplace_id, user)
    return Response(content=png, media_type="image/png", headers={"Cache-Control": "no-store"})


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
    user: Worker = Depends(_manage),
) -> dict:
    return _ok(
        await production.mark_defect(db, serial, body.defect_reason, body.defect_stage, user)
    )


@router.post("/units/{serial}/rework")
async def rework_unit(
    serial: str, db: AsyncSession = Depends(get_db), user: Worker = Depends(_manage)
) -> dict:
    return _ok(await production.rework_unit(db, serial, user))


@router.post("/units/{serial}/scrap")
async def scrap_unit(
    serial: str, db: AsyncSession = Depends(get_db), user: Worker = Depends(_manage)
) -> dict:
    return _ok(await production.scrap_unit(db, serial, user))
