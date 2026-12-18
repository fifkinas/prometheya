import asyncio
import base64
from collections.abc import Callable
from typing import TypeVar

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from core import urlfetch
from core.errors import ValidationError
from core.logger import logger
from core.ratelimit import RateLimit
from core.schemas import (
    BatterySpecCreate,
    MaterialCreate,
    MaterialTxCreate,
    TransferCreate,
    WarehouseCreate,
    WarehouseUpdate,
)
from core.security import Permission, RequirePermission
from core.timeutils import content_disposition
from database.config import get_db
from database.models import Material, Worker
from services import (
    catalog_media_service,
    order_service,
    order_stock,
    scan_write_off,
    warehouse_export,
    warehouse_ledger,
    warehouse_service,
)
from services.ws_manager import manager

router = APIRouter(tags=["Warehouse"])

T = TypeVar("T")


class WarehouseSettingsIn(BaseModel):
    auto_spend_by_scan: bool


class MaterialUpdate(BaseModel):
    name: str
    unit: str
    # Absent means «leave the kind alone», null means «clear it», and the two
    # are told apart by `model_fields_set` rather than by the value. That
    # distinction is load-bearing for exactly one release: the warehouse modal
    # on the plant today sends name and unit only, and a plain
    # `kind: str | None = None` would make every edit of an existing material
    # erase the kind somebody had just chosen for it. When every writer sends
    # the field the distinction stops mattering; until then it is the whole
    # reason the field is not a simple default.
    kind: str | None = Field(default=None, max_length=40)


@router.get("/materials")
async def get_materials(
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.VIEW_WAREHOUSE)),
):
    return await warehouse_service.get_all_materials(db)


# Every WRITE operation requires MANAGE_WAREHOUSE.
# They used to be protected by a READ permission (VIEW_ALL_LOGS), which the shift
# supervisor also holds -- meaning they could edit warehouse stock.


@router.post("/materials")
async def create_material(
    data: MaterialCreate,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.MANAGE_WAREHOUSE)),
):
    new_mat = await warehouse_service.create_new_material(db, data, current_user)
    await warehouse_ledger.announce(db)
    return {"status": "success", "data": new_mat}


# --- «Ж-4d»: a new material from a link to the product ----------------------
#
# The storekeeper pastes the shop's link, presses «Заповнити з сайту», and the
# create form fills its name, shows the page's description and a preview of the
# photo; he corrects what he likes and saves. The photo is fetched again and
# stored only if he kept the box ticked, after the material exists. Nothing is
# fetched on a paste alone. Every fetch goes through `core/urlfetch.py`, which
# is the whole of the SSRF guard (docs/warehouse.md, «Smart registration by URL»).
#
# Both doors take the right first and the bucket second — in the parameters,
# not `dependencies=[…]`, which FastAPI resolves before them — so somebody
# else's refused calls never spend the storekeeper's budget (docs/auth.md).
# One bucket for both: a material with its photo is two calls.
_urlfetch_rate = RateLimit("urlfetch", limit=30, window=600)

# The wait for one fetch: a second past its own deadline, because the name
# lookup is the one step the standard library cannot time out.
_FETCH_WAIT_SECONDS = urlfetch.DEADLINE_SECONDS + 1
# `MaterialCreate.name`'s ceiling: a title longer than the field would be a
# prefill the save then refuses.
_NAME_MAX_CHARS = 120


class UrlIn(BaseModel):
    # A plain string: pydantic's own refusals are English, and what a link has
    # to look like is told in Ukrainian by `_refusal`.
    url: str


# One answer for a refused address and for a name that does not resolve.
_NOT_OPENED = "Адресу не вдалося відкрити - перевірте посилання"
# The two classes that answer it.
_ORACLE_CLASSES = (urlfetch.RefusedError, urlfetch.LookupFailedError)


def _refusal(error: urlfetch.UrlFetchError, *, image: bool) -> HTTPException:
    """One Ukrainian sentence per refusal class.

    A refused address and a name that does not resolve are ONE answer — the
    same status, the same sentence, nothing of the host, the address or the
    reason in the body (security amendment to «Ж-4d», 23.10.2026). Told
    apart, they would let a person who may paste a link learn which of our
    own network's names exist, one guess at a time. The reason goes to the
    log (`_fetched`). A timeout or a read error from a public address keeps
    its own sentence: the guard already passed, so it says nothing about the
    inside.
    """
    if isinstance(error, urlfetch.BadUrlError):
        return HTTPException(422, "Посилання має починатися з http:// або https://")
    if isinstance(error, _ORACLE_CLASSES):
        return HTTPException(422, _NOT_OPENED)
    # The page's two sentences name the way out; the photo's do not, because
    # whoever shows a photo refusal adds its own («…в картці матеріалу»).
    repair = "" if image else " - спробуйте пізніше або заповніть картку вручну"
    if isinstance(error, urlfetch.FetchTimeoutError):
        return HTTPException(504, f"Сайт не відповів за 10 секунд{repair}")
    if isinstance(error, urlfetch.TooLargeError):
        return HTTPException(
            413, "Фото завелике (понад 5 МБ)" if image else "Сторінка завелика (понад 1 МБ)"
        )
    if isinstance(error, urlfetch.WrongTypeError):
        return HTTPException(
            415, "За посиланням не зображення" if image else "За посиланням не сторінка сайту"
        )
    if isinstance(error, urlfetch.BadStatusError):
        return HTTPException(502, f"Сайт відповів помилкою {error.status}{repair}")
    if isinstance(error, urlfetch.TooManyRedirectsError):
        return HTTPException(
            502, "Сайт переадресовує більше ніж 3 рази - вставте кінцеве посилання на товар"
        )
    if isinstance(error, urlfetch.UnreachableError):
        return HTTPException(502, "Не вдалося з'єднатися із сайтом - перевірте посилання")
    return HTTPException(502, "Сайт надіслав відповідь, яку не вдалося прочитати")


async def _fetched(fetch: Callable[[str], T], url: str, who: Worker) -> T:
    """One guarded fetch in a worker thread (invariant 21), bounded as a whole."""
    try:
        return await asyncio.wait_for(asyncio.to_thread(fetch, url), _FETCH_WAIT_SECONDS)
    except TimeoutError:
        raise urlfetch.FetchTimeoutError("wait") from None
    except _ORACLE_CLASSES as error:
        # The refusals worth a warning: a link that resolves inside the
        # network, or names nothing, is either a mistake or somebody mapping
        # it. Which of the two, the host and the address are here and never
        # in the answer (`_refusal`).
        logger.warning(
            "[URLFETCH] %s: %s for %r (%s)", who.full_name, type(error).__name__, url, error
        )
        raise


@router.post("/materials/fetch-info")
async def fetch_material_info(
    data: UrlIn,
    current_user: Worker = Depends(RequirePermission(Permission.MANAGE_WAREHOUSE)),
    _rate: None = Depends(_urlfetch_rate),
):
    """The title, the description and a preview of the photo of a product page.

    The preview is the photo's own 512-pixel WebP as a `data:` URL, made the way
    a stored photo's thumbnail is made: the panel's CSP admits images from this
    site and `data:` only, so a picture on the shop's server could not be shown
    at all — and a picture that does not decode as JPEG, PNG or WebP is told
    here, before the box to keep it is ever offered. A failed photo never fails
    the page: `image_note` says why, and the name and description still arrive.
    """
    try:
        info = await _fetched(urlfetch.fetch_page_info, data.url, current_user)
    except urlfetch.UrlFetchError as error:
        raise _refusal(error, image=False) from None

    image_url = image_preview = image_note = ""
    if info.image_url:
        try:
            raw = await _fetched(urlfetch.fetch_image, info.image_url, current_user)
            prepared = await catalog_media_service.prepare_photo_async(raw)
        except urlfetch.UrlFetchError as error:
            reason = str(_refusal(error, image=True).detail)
            image_note = (
                f"Фото з сайту не підійшло: {reason[:1].lower()}{reason[1:]}. "
                "Його можна додати вручну в картці матеріалу."
            )
        except ValidationError:
            image_note = (
                "Фото з сайту не підійшло: його не вдалося прочитати як JPEG, PNG чи WebP. "
                "Його можна додати вручну в картці матеріалу."
            )
        else:
            image_url = info.image_url
            encoded = base64.b64encode(prepared.thumb).decode("ascii")
            image_preview = f"data:image/webp;base64,{encoded}"
    return {
        "status": "success",
        "data": {
            "title": info.title[:_NAME_MAX_CHARS].rstrip(),
            "description": info.description,
            "image_url": image_url,
            "image_preview": image_preview,
            "image_note": image_note,
            "source": info.source,
        },
    }


@router.post("/materials/{material_id}/photo-from-url")
async def material_photo_from_url(
    material_id: int,
    data: UrlIn,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.MANAGE_WAREHOUSE)),
    _rate: None = Depends(_urlfetch_rate),
):
    """The photo the person kept, fetched through the guard and stored the way an
    uploaded material photo is (`catalog_media`, re-encoded to WebP); answers
    what the upload route answers.

    The material is looked up before anything leaves the server, so a wrong id
    costs no fetch. The decode is `photo_service._decode` through
    `prepare_photo`: JPEG, PNG and WebP and nothing else («M2-25»); a GIF or a
    TIFF is refused with the upload's own sentence.
    """
    if await db.scalar(select(Material.id).where(Material.id == material_id)) is None:
        raise HTTPException(404, "Матеріал не знайдено")
    try:
        raw = await _fetched(urlfetch.fetch_image, data.url, current_user)
    except urlfetch.UrlFetchError as error:
        raise _refusal(error, image=True) from None
    prepared = await catalog_media_service.prepare_photo_async(raw)
    row = await catalog_media_service.store(
        db,
        owner_kind="material",
        owner_id=material_id,
        kind="photo",
        prepared=prepared,
        actor_name=current_user.full_name,
    )
    return {"status": "success", "data": catalog_media_service.stored_view(row)}


@router.post("/transaction")
async def add_transaction(
    data: MaterialTxCreate,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.MANAGE_WAREHOUSE)),
):
    """«Прихід», «Видати», «Повернення» on one warehouse («Ж-4a»).

    The warehouse defaults to the default one; an issue names who took it, a
    return must name who brought it back (422 «Вкажіть, хто повертає»).
    """
    moved = await warehouse_service.process_transaction(db, data, background_tasks, current_user)
    # Stock levels are visible on the director's dashboard -- let it refresh without waiting.
    await warehouse_ledger.announce(db)
    # An arrival (or a return) may cover an order's shortage («У-6»): the
    # orders stored short are read again, and one that turned green is said once.
    if data.tx_type in ("IN", "RETURN") and await order_service.recheck_short(
        db, current_user, background_tasks
    ):
        await manager.notify_dashboard("orders")
    return {
        "status": "success",
        "new_stock": moved["new_stock"],
        "shelf": moved["shelf"],
        "warehouse_id": moved["warehouse_id"],
    }


@router.post("/transfer")
async def add_transfer(
    data: TransferCreate,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.MANAGE_WAREHOUSE)),
):
    """«Перемістити»: two ledger rows with one group, both shelves or neither."""
    result = await warehouse_service.record_transfer(db, data, current_user)
    await warehouse_ledger.announce(db)
    return {"status": "success", **result}


@router.get("/warehouses")
async def get_warehouses(
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.VIEW_WAREHOUSE)),
):
    """Every warehouse, switched-off ones too — the columns of «Залишки»."""
    return {
        "status": "success",
        "data": await warehouse_service.list_warehouses(db, current_user),
    }


@router.post("/warehouses")
async def add_warehouse(
    data: WarehouseCreate,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.MANAGE_WAREHOUSE)),
):
    row = await warehouse_service.create_warehouse(db, data, current_user)
    await manager.notify_dashboard("warehouse")
    return {"status": "success", "data": row}


@router.put("/warehouses/{warehouse_id}")
async def edit_warehouse(
    warehouse_id: int,
    data: WarehouseUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.MANAGE_WAREHOUSE)),
):
    """Rename, the keeper, on/off, «Зробити основним». There is no delete."""
    row = await warehouse_service.update_warehouse(db, warehouse_id, data, current_user)
    await manager.notify_dashboard("warehouse")
    return {"status": "success", "data": row}


@router.get("/warehouse/people")
async def get_warehouse_people(
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.MANAGE_WAREHOUSE)),
):
    """Who an issue or a return may name, and who may keep a warehouse.

    Its own list behind MANAGE_WAREHOUSE: the roster routes are gated by
    rights a storekeeper does not necessarily hold.
    """
    return {"status": "success", "data": await warehouse_service.warehouse_people(db)}


@router.get("/warehouse/transactions")
async def get_warehouse_transactions(
    warehouse_id: int | None = None,
    material_id: int | None = None,
    tx_type: str | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
    limit: int | None = Query(None, ge=1),
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.VIEW_WAREHOUSE)),
):
    """«Рухи»: the ledger newest first, two weeks unless asked, 92 days at most."""
    return await warehouse_service.history(
        db,
        warehouse_id=warehouse_id,
        material_id=material_id,
        tx_type=tx_type,
        date_from=date_from,
        date_to=date_to,
        limit=limit,
        viewer=current_user,
    )


@router.get("/export/warehouse.xlsx")
async def export_warehouse(
    date_from: str | None = None,
    date_to: str | None = None,
    warehouse_id: int | None = None,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.VIEW_WAREHOUSE)),
) -> StreamingResponse:
    """«Excel за період»: «Залишки» and «Рухи» in one file."""
    output, name = await warehouse_export.workbook(
        db, date_from, date_to, warehouse_id, viewer=current_user
    )
    return StreamingResponse(
        output,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers=content_disposition(name),
    )


@router.get("/arrival-orders")
async def get_arrival_orders(
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.MANAGE_WAREHOUSE)),
):
    """«До замовлення»: the orders in work, with what each is short of by material."""
    return {"status": "success", "data": await order_stock.arrival_orders(db)}


@router.get("/specs")
async def get_specs(
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.VIEW_WAREHOUSE)),
):
    data = await warehouse_service.get_all_specs(db)
    return {"status": "success", "data": data}


@router.post("/specs")
async def add_spec(
    data: BatterySpecCreate,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.MANAGE_WAREHOUSE)),
):
    await warehouse_service.create_or_update_spec(db, data)
    return {"status": "success"}


@router.put("/materials/{material_id}")
async def update_material(
    material_id: int,
    data: MaterialUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.MANAGE_WAREHOUSE)),
):
    await warehouse_service.update_material_info(db, material_id, data)
    return {"status": "success"}


@router.get("/warehouse-settings")
async def get_warehouse_settings(
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.VIEW_WAREHOUSE)),
):
    """«Списання за скануванням» — on or off («У-7»)."""
    return {"status": "success", "data": await scan_write_off.settings_view(db)}


@router.put("/warehouse-settings")
async def put_warehouse_settings(
    data: WarehouseSettingsIn,
    db: AsyncSession = Depends(get_db),
    # MANAGE_WAREHOUSE, not MANAGE_PRODUCTION: the switch decides where the
    # stock's truth comes from, and that is the warehouse's call, not the
    # foreman's (plan «У-7»).
    current_user: Worker = Depends(RequirePermission(Permission.MANAGE_WAREHOUSE)),
):
    result = await scan_write_off.set_auto_spend(db, data.auto_spend_by_scan, current_user)
    await manager.notify_dashboard("warehouse")
    return {"status": "success", "data": result}


@router.get("/scan-write-offs")
async def get_scan_write_offs(
    days: int = 7,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.VIEW_WAREHOUSE)),
):
    """«Списано за сканами»: per day, the packs and what they took off the shelf."""
    return {"status": "success", "data": await scan_write_off.write_off_days(db, days)}
