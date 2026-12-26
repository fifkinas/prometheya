"""«Замовлення» — the orders from Dnipro («У-2», 02.10.2026).

Every route here is behind MANAGE_ORDERS, the partner's one right and the
director's; «Відвантажено», a shipment and its void («ЗВ-1») and the close by
hand («ЗВ-9») need APPROVE_ORDERS, the plant's acts. A truck's waybill number and scans
(«ЗВ-6») open for either right: the director sends, the office attaches. The
partner reaches these from the public internet by password + Telegram, the
chain that already exists -- nothing here is LAN-bound and nothing here opens
anything a cookie without the right could read.

After every write the plant's panels are told on the socket they hold
(`notify_dashboard("orders")`) and the station pickers on `production`; the
partner's tab polls, because the socket handshake refuses a holder without
`view_all_logs` off the plant's network (`websocket.py`).
"""

from datetime import date
from typing import Literal

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    File,
    HTTPException,
    Query,
    Response,
    UploadFile,
)
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from core.permissions import Permission
from core.ratelimit import RateLimit
from core.security import RequireAnyPermission, RequirePermission
from core.stealth import authors_for
from core.timeutils import content_disposition
from database.config import get_db
from database.models import Worker
from services import excel_service, order_reads, order_service
from services.order_reads import file_view
from services.ws_manager import manager

router = APIRouter(prefix="/api/v1/orders", tags=["orders"])

_orders_read = Depends(RateLimit("orders_read", limit=240, window=600))
_orders_write = Depends(RateLimit("orders_write", limit=60, window=600))
_order_files = Depends(RateLimit("order_files", limit=30, window=600))

_may_order = RequirePermission(Permission.MANAGE_ORDERS)
_may_ship = RequirePermission(Permission.APPROVE_ORDERS)
_may_waybill = RequireAnyPermission(Permission.APPROVE_ORDERS, Permission.MANAGE_ORDERS)


class OrderItemDraft(BaseModel):
    battery_id: int
    quantity: int


class RouteDraft(BaseModel):
    """«Етапи зі сканером» of one order («ЗВ-5», P-183): five ticks in the line's order.

    None ticked is the service's sentence at the block, not a 422."""

    assembly: bool = False
    welding: bool = False
    soldering: bool = False
    testing: bool = False
    packing: bool = False


def _route(draft: RouteDraft | None) -> dict[str, bool] | None:
    return draft.model_dump() if draft is not None else None


class OrderDraft(BaseModel):
    """The order as the form holds it. The real bounds are the service's sentences;
    these only stop a body nobody typed."""

    customer: str = Field(default="", max_length=400)
    external_number: str | None = Field(default=None, max_length=200)
    due_date: date | None = None
    note: str | None = Field(default=None, max_length=4000)
    items: list[OrderItemDraft] = Field(default_factory=list, max_length=200)
    # «ЗВ-5»: absent from an older tab -- a new order then takes the four work
    # stages, a correction keeps the stored ticks.
    route: RouteDraft | None = None


class NewOrder(OrderDraft):
    # «Розмістити попри нестачу»: the partner read the short lines and places
    # the order anyway; without it a short answer refuses the placement.
    acknowledge_short: bool = False
    # «У-9b»: the UUID the form minted when it opened -- one press, one order.
    client_token: str | None = Field(default=None, max_length=36)


class OrderCorrection(OrderDraft):
    change_note: str | None = Field(default=None, max_length=1000)


class StockDraft(BaseModel):
    items: list[OrderItemDraft] = Field(default_factory=list, max_length=200)
    # «У-9b»: the term as typed, and the order being corrected («Виправити»).
    due_date: date | None = None
    order_id: int | None = None
    # «ЗВ-5»: the form's ticks as they stand -- the date follows them.
    route: RouteDraft | None = None


class ShortageDraft(BaseModel):
    note: str | None = Field(default=None, max_length=1000)
    eta: date | None = None


class CancelDraft(BaseModel):
    reason: str = Field(default="", max_length=1000)
    # «ЗВ-9»: the reason off the list. An older tab sends none: «Інше».
    kind: str = Field(default=order_service.CANCEL_OTHER, max_length=40)


class CloseDraft(BaseModel):
    reason: str = Field(default="", max_length=1000)


class ShipmentLine(BaseModel):
    item_id: int
    quantity: int


class ShipmentDraft(BaseModel):
    """One truck («ЗВ-1»). The bounds are the service's sentences; these stop a body
    nobody typed."""

    lines: list[ShipmentLine] = Field(default_factory=list, max_length=200)
    note: str | None = Field(default=None, max_length=1000)
    # «ЗВ-6»: the waybill's number, optional; its file follows to the truck the answer names.
    waybill_number: str | None = Field(default=None, max_length=200)


class WaybillDraft(BaseModel):
    """A truck's waybill number; null or blank clears it («ЗВ-6»)."""

    number: str | None = Field(default=None, max_length=200)


class VoidDraft(BaseModel):
    reason: str = Field(default="", max_length=1000)


async def _told(reason: str = "orders") -> None:
    await manager.notify_dashboard(reason)
    await manager.notify_topic("production", reason)


OrderList = Literal["placed", "shipped", "cancelled", "archived"]


@router.get("", dependencies=[_orders_read])
async def list_orders(
    status: OrderList = "placed",
    q: str | None = Query(default=None, max_length=200),
    date_from: date | None = None,
    date_to: date | None = None,
    limit: int = Query(default=order_reads.LIST_PAGE, ge=1, le=order_reads.LIST_LIMIT),
    offset: int = Query(default=0, ge=0, le=100_000),
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(_may_order),
) -> dict:
    """One list at a time: in work by due date, the rest newest first.

    «ЗВ-9»: `archived` is the archive of both closed statuses; the search, the
    period and the page are the three closed lists', the orders in work are
    always answered whole."""
    orders = await order_reads.list_orders(
        db, status, q=q, date_from=date_from, date_to=date_to, limit=limit, offset=offset
    )
    return {"status": "success", "data": await authors_for(db, current_user, orders)}


@router.get("/counts", dependencies=[_orders_read])
async def count_orders(
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(_may_order),
) -> dict:
    """The numbers on the tabs («ЗВ-9»); `drafts` is the caller's own.

    Declared before `/{order_id}`, for the reason `export.xlsx` is."""
    return {"status": "success", "data": await order_reads.order_counts(db, current_user)}


@router.get("/articles", dependencies=[_orders_read])
async def list_articles(
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(_may_order),
) -> dict:
    """The batteries a new order may name -- the catalogue's list is not his to read."""
    return {"status": "success", "data": await order_reads.articles(db)}


@router.get("/customers", dependencies=[_orders_read])
async def list_customers(
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(_may_order),
) -> dict:
    """«Замовник»'s suggestions: the names of the orders not cancelled, newest first («У-9b»).

    Declared before `/{order_id}`, for the reason `export.xlsx` is."""
    return {"status": "success", "data": await order_reads.customers(db)}


@router.get("/export.xlsx", dependencies=[_orders_read])
async def export_orders(
    status: OrderList = "placed",
    q: str | None = Query(default=None, max_length=200),
    date_from: date | None = None,
    date_to: date | None = None,
    limit: int = Query(default=order_reads.LIST_LIMIT, ge=1, le=order_reads.LIST_LIMIT),
    offset: int = Query(default=0, ge=0, le=100_000),
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(_may_order),
) -> StreamingResponse:
    """«Завантажити xlsx»: one line an order × an article, with the bar and the date («У-3»).

    Declared before `/{order_id}`: that path would otherwise take this one and
    answer 422 for a number that is not one. The list's own selector («ЗВ-9»),
    with the whole bound by default: a sheet has no second page to press for.
    """
    orders = await order_reads.list_orders(
        db, status, q=q, date_from=date_from, date_to=date_to, limit=limit, offset=offset
    )
    headers, lines = order_reads.sheet_rows(orders)
    return await excel_service.table_response("Замовлення", headers, lines, "Замовлення")


@router.post("/check", dependencies=[_orders_read])
async def check_stock(
    data: StockDraft,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(_may_order),
) -> dict:
    """«Завод відповідає»: the rows as typed against the shelf, the date and the queue.

    A read: nothing is placed and nothing is reserved -- the placement checks
    again, because the shelf may move between the two presses. `eta` and
    `queue` («У-9b») are the draft's date and its place among the orders.
    """
    answer = await order_service.check_draft(
        db,
        [(i.battery_id, i.quantity) for i in data.items],
        due_date=data.due_date,
        order_id=data.order_id,
        route=_route(data.route),
    )
    return {"status": "success", "data": answer}


@router.get("/{order_id}", dependencies=[_orders_read])
async def get_order(
    order_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(_may_order),
) -> dict:
    """The order page: rows with stage counts, corrections, files, what this viewer may do."""
    return {
        "status": "success",
        "data": await order_reads.order_detail(db, order_id, current_user),
    }


UnitStage = Literal[
    "printed",
    "assembled",
    "welded",
    "soldered",
    "ready",
    "packed",
    "defect",
    "scrapped",
    "discarded",
]


@router.get("/{order_id}/units", dependencies=[_orders_read])
async def list_order_units(
    order_id: int,
    item_id: int,
    stage: UnitStage | None = None,
    page: int = Query(default=1, ge=1, le=10_000),
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(_may_order),
) -> dict:
    """The packs behind one article line of the board «В роботі» («ЗВ-2»), 200 a page.

    Serial, stage and the last scan's moment for every reader of the orders;
    the person only for `VIEW_PRODUCTION` -- the partner reads no names.
    """
    return {
        "status": "success",
        "data": await order_reads.order_units(
            db, order_id, item_id, current_user, stage=stage, page=page
        ),
    }


@router.post("", dependencies=[_orders_write])
async def place_order(
    data: NewOrder,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(_may_order),
) -> dict:
    """«Розмістити замовлення»; the same `client_token` again returns the first order."""
    order = await order_service.place_order(
        db,
        current_user,
        customer=data.customer,
        external_number=data.external_number,
        due_date=data.due_date,
        note=data.note,
        items=[(i.battery_id, i.quantity) for i in data.items],
        acknowledge_short=data.acknowledge_short,
        client_token=data.client_token,
        route=_route(data.route),
        background_tasks=background_tasks,
    )
    await _told()
    return {
        "status": "success",
        "data": await order_reads.order_detail(db, order.id, current_user),
    }


@router.put("/{order_id}", dependencies=[_orders_write])
async def correct_order(
    order_id: int,
    data: OrderCorrection,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(_may_order),
) -> dict:
    """«Зберегти зміни»: a numbered correction with the difference in words."""
    order = await order_service.update_order(
        db,
        order_id,
        current_user,
        customer=data.customer,
        external_number=data.external_number,
        due_date=data.due_date,
        note=data.note,
        items=[(i.battery_id, i.quantity) for i in data.items],
        change_note=data.change_note,
        route=_route(data.route),
        background_tasks=background_tasks,
    )
    await _told()
    return {
        "status": "success",
        "data": await order_reads.order_detail(db, order.id, current_user),
    }


@router.put("/{order_id}/shortage", dependencies=[_orders_write])
async def set_shortage(
    order_id: int,
    data: ShortageDraft,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(_may_order),
) -> dict:
    """«Довеземо до»: when the missing parts arrive, in the placer's words."""
    order = await order_service.set_shortage(
        db, order_id, current_user, note=data.note, eta=data.eta
    )
    await _told()
    return {
        "status": "success",
        "data": await order_reads.order_detail(db, order.id, current_user),
    }


@router.post("/{order_id}/cancel", dependencies=[_orders_write])
async def cancel_order(
    order_id: int,
    data: CancelDraft,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(_may_order),
) -> dict:
    """«Скасувати замовлення»: the placer while nothing is made, the plant any time."""
    order = await order_service.cancel_order(
        db, order_id, current_user, data.reason, background_tasks, cancel_kind=data.kind
    )
    await _told()
    return {
        "status": "success",
        "data": await order_reads.order_detail(db, order.id, current_user),
    }


@router.post("/{order_id}/close", dependencies=[_orders_write])
async def close_order(
    order_id: int,
    data: CloseDraft,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(_may_ship),
) -> dict:
    """«Закрити замовлення»: by hand and with its reason, the rest left unsent («ЗВ-9»)."""
    order = await order_service.close_order(
        db, order_id, current_user, data.reason, background_tasks
    )
    await _told()
    return {
        "status": "success",
        "data": await order_reads.order_detail(db, order.id, current_user),
    }


@router.post("/{order_id}/archive", dependencies=[_orders_write])
async def archive_order(
    order_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(_may_order),
) -> dict:
    """«В архів»: a shipped or a cancelled order out of its list («ЗВ-9»)."""
    order = await order_service.archive_order(db, order_id, current_user)
    await _told()
    return {
        "status": "success",
        "data": await order_reads.order_detail(db, order.id, current_user),
    }


@router.post("/{order_id}/unarchive", dependencies=[_orders_write])
async def unarchive_order(
    order_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(_may_order),
) -> dict:
    """«Повернути з архіву»: back to the list of its status («ЗВ-9»)."""
    order = await order_service.unarchive_order(db, order_id, current_user)
    await _told()
    return {
        "status": "success",
        "data": await order_reads.order_detail(db, order.id, current_user),
    }


@router.post("/{order_id}/ship", dependencies=[_orders_write])
async def ship_order(
    order_id: int,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(_may_ship),
) -> dict:
    """The old «Відвантажено»: the whole remainder at once, kept for an old tab («ЗВ-1»)."""
    order = await order_service.ship_order(db, order_id, current_user, background_tasks)
    await _told()
    return {
        "status": "success",
        "data": await order_reads.order_detail(db, order.id, current_user),
    }


@router.post("/{order_id}/shipments", dependencies=[_orders_write])
async def send_shipment(
    order_id: int,
    data: ShipmentDraft,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(_may_ship),
) -> dict:
    """«Відправити»: one truck, a count per article, capped by the shelf («ЗВ-1»).

    The answer names the truck («ЗВ-6») so the form sends the waybill's file to it."""
    order, truck = await order_service.send_shipment(
        db,
        order_id,
        current_user,
        lines=[(line.item_id, line.quantity) for line in data.lines],
        note=data.note,
        waybill_number=data.waybill_number,
        background_tasks=background_tasks,
    )
    await _told()
    return {
        "status": "success",
        "data": await order_reads.order_detail(db, order.id, current_user),
        "truck": {"id": truck.id, "number": truck.number},
    }


@router.post("/{order_id}/shipments/{shipment_id}/void", dependencies=[_orders_write])
async def void_shipment(
    order_id: int,
    shipment_id: int,
    data: VoidDraft,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(_may_ship),
) -> dict:
    """«Скасувати» a shipment with its reason; a closed order owed something reopens."""
    order = await order_service.void_shipment(
        db,
        order_id,
        shipment_id,
        current_user,
        data.reason,
        background_tasks=background_tasks,
    )
    await _told()
    return {
        "status": "success",
        "data": await order_reads.order_detail(db, order.id, current_user),
    }


@router.post("/{order_id}/files", dependencies=[_order_files])
async def attach_file(
    order_id: int,
    file: UploadFile = File(...),
    # A query parameter, not a form field: the panel's upload helper sends the
    # file alone, the same way every other upload on the site does.
    kind: str = Query("invoice"),
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(_may_order),
) -> dict:
    """An invoice or another paper. Read with a ceiling: `limit + 1` bytes, never
    the whole body -- an unbounded read is a way to fill the disk with one request."""
    limit = order_service.ORDER_FILE_MAX_BYTES
    raw = await file.read(limit + 1)
    if len(raw) > limit:
        raise HTTPException(status_code=413, detail=order_service.PAPER_TOO_BIG)
    row = await order_service.add_file(
        db,
        order_id,
        current_user,
        filename=file.filename,
        data=raw,
        file_kind=kind,
    )
    await _told()
    return {"status": "success", "data": file_view(row)}


@router.get("/{order_id}/files/{file_id}", dependencies=[_orders_read])
async def download_file(
    order_id: int,
    file_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(_may_order),
) -> Response:
    """Always an attachment, never rendered in the page; `nosniff` is global."""
    row = await order_service.file_bytes(db, order_id, file_id)
    headers = content_disposition(row.filename)
    headers["Cache-Control"] = "private, no-store"
    return Response(content=row.data, media_type=row.content_type, headers=headers)


@router.delete("/{order_id}/files/{file_id}", dependencies=[_orders_write])
async def delete_file(
    order_id: int,
    file_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(_may_order),
) -> dict:
    """While the order is in work; a shipped order keeps its papers."""
    await order_service.delete_file(db, order_id, file_id, current_user)
    await _told()
    return {"status": "success"}


@router.put("/{order_id}/trucks/{truck_id}/waybill", dependencies=[_orders_write])
async def set_waybill(
    order_id: int,
    truck_id: int,
    data: WaybillDraft,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(_may_waybill),
) -> dict:
    """«Додати ТТН» / «Змінити номер»: the truck's waybill number («ЗВ-6»)."""
    order = await order_service.set_waybill(db, order_id, truck_id, current_user, data.number)
    await _told()
    return {
        "status": "success",
        "data": await order_reads.order_detail(db, order.id, current_user),
    }


@router.post("/{order_id}/trucks/{truck_id}/files", dependencies=[_order_files])
async def attach_truck_file(
    order_id: int,
    truck_id: int,
    file: UploadFile = File(...),
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(_may_waybill),
) -> dict:
    """«Додати файл»: a scan of the truck's waybill, read with the same ceiling as an order's paper."""
    limit = order_service.ORDER_FILE_MAX_BYTES
    raw = await file.read(limit + 1)
    if len(raw) > limit:
        raise HTTPException(status_code=413, detail=order_service.FILE_TOO_BIG)
    row = await order_service.add_truck_file(
        db, order_id, truck_id, current_user, filename=file.filename, data=raw
    )
    await _told()
    return {"status": "success", "data": file_view(row)}


@router.get("/{order_id}/trucks/{truck_id}/files/{file_id}", dependencies=[_orders_read])
async def download_truck_file(
    order_id: int,
    truck_id: int,
    file_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(_may_waybill),
) -> Response:
    """Always an attachment, never rendered in the page; `nosniff` is global."""
    row = await order_service.truck_file_bytes(db, order_id, truck_id, file_id)
    headers = content_disposition(row.filename)
    headers["Cache-Control"] = "private, no-store"
    return Response(content=row.data, media_type=row.content_type, headers=headers)


@router.post("/{order_id}/trucks/{truck_id}/files/{file_id}/void", dependencies=[_orders_write])
async def void_truck_file(
    order_id: int,
    truck_id: int,
    file_id: int,
    data: VoidDraft,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(_may_waybill),
) -> dict:
    """«Прибрати» with its reason («ЗВ-16»): the file stays, struck through, never deleted.

    It replaces the delete of «ЗВ-6»; the same rights, while the order is in work.
    """
    row = await order_service.void_truck_file(
        db, order_id, truck_id, file_id, current_user, data.reason
    )
    await _told()
    return {"status": "success", "data": file_view(row)}
