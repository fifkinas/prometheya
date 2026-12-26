"""«Пристрої»: every station PC and what hangs on it («С-2», 27.09.2026).

Its own router rather than more handlers in `admin.py`: the page is one screen
with one right (`MANAGE_DEVICES`, the director and the programmer), and its two
printer acts -- «Додати ПК» and «Прикріпити» -- sit on `MANAGE_PRINTERS` so a
person who could add a station printer yesterday keeps it without the page.

The writes share the `printer_admin` bucket of «Принтери столів» (60 in ten
minutes), because they are the same kind of act on the same machines. The read
has a bucket of its own: the page polls every 30 seconds and repaints on every
device change, and a shared ceiling would turn a busy morning of plugging in
scanners into a 429 on the screen meant to watch it.
"""

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from core.errors import NotFoundError
from core.permissions import Permission
from core.ratelimit import RateLimit, client_ip
from core.security import RequirePermission
from core.stealth import authors_for, is_masked_for
from database.config import get_db
from database.models import PrintAgent, Worker, WorkerDevice
from services import (
    agent_release,
    device_admin,
    pc_sticker,
    pc_wake,
    station_commands,
    station_tablets,
    station_touches,
    tablet_screen,
    tablet_shell,
    worker_devices,
)
from services.admin_authority import assert_can_manage

router = APIRouter(prefix="/api/v1/admin", tags=["admin"])

_devices_read = Depends(RateLimit("devices_read", limit=240, window=600))
_devices_write = Depends(RateLimit("printer_admin", limit=60, window=600))


class PcDraft(BaseModel):
    """«Додати ПК»: an optional name, and nothing else to get wrong."""

    label_uk: str = Field(default="", max_length=80)


class PcName(BaseModel):
    label_uk: str = Field(default="", max_length=80)


class ScannerName(BaseModel):
    """«XB-D30 № 3» -- the scanner a tablet's table scans with («СК-4»)."""

    scanner_label: str = Field(default="", max_length=80)


class DevicePatch(BaseModel):
    """A device's name, or «Це сканер» and back. Either may be left out."""

    label_uk: str | None = Field(default=None, max_length=80)
    kind: Literal["scanner", "hid", "other"] | None = None


class CommandDraft(BaseModel):
    """«Перезапустити екран» or «Перезавантажити ПК» («С-4») -- and no third."""

    kind: Literal["restart_kiosk", "reboot"]


def _command_subject(request: Request) -> str:
    """Per PC, not per person: two people pressing at one machine share its three."""
    return "pc:" + str(request.path_params.get("agent_id", ""))


class TabletCommandDraft(BaseModel):
    """«Перезапустити сторінку» or «Перезавантажити планшет» («Т-2b»); a move has its own route.

    «Т-14», P-154 D2.2: «Відкрити планшет на 10 хвилин» and «Зняти кіоск» come
    the same way, and like a move they name the kiosk identity the row showed.
    """

    kind: Literal["reload_page", "reboot_tablet", "open_tablet", "retire_kiosk"]
    kiosk_id: str | None = Field(default=None, max_length=64)


class SwapDraft(BaseModel):
    """«Поміняти місцями з «…»» («Щ-8»): this device, the one at `to_code`, and the table."""

    kind: Literal["tablet", "pc"]
    # A tablet's row id or a PC page's device id, as the table read answers them.
    device_id: str = Field(min_length=1, max_length=64)
    with_id: str = Field(min_length=1, max_length=64)
    to_code: str = Field(min_length=1, max_length=16, pattern=r"^[0-9a-z_]{1,16}$")
    # «СК-29»: the identity the moved device's row showed; see `MoveDraft`.
    kiosk_id: str | None = Field(default=None, max_length=64)


def _tablet_command_subject(request: Request) -> str:
    """Per tablet, as the PC's three are per PC."""
    return "tablet:" + str(request.path_params.get("tablet_id", ""))


class AttachDraft(BaseModel):
    """«Прикріпити»: the table and the roll. The serial is the device's own."""

    workplace_id: int
    roll: str = "30x20"


@router.get("/devices", dependencies=[_devices_read])
async def list_devices(
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.MANAGE_DEVICES)),
) -> dict:
    """The server's printers, then every PC with its printers and devices."""
    data = await device_admin.list_devices(db)
    # «ПГ-3a»: each PC's readiness for a wake, its last wake, and the yellow line.
    data["waker"] = await pc_wake.annotate(db, data["pcs"])
    # «ПГ-6b»: each PC's update line, and the strip above the PCs.
    data["agent_release"] = await agent_release.annotate(db, data["pcs"])
    return {"status": "success", "data": data}


class PhoneAnswer(BaseModel):
    """«Замінити телефон», «Додати другий» or «Відхилити»."""

    answer: Literal["replace", "add", "deny"]


@router.get("/devices/phones", dependencies=[_devices_read])
async def list_phones(
    worker_id: int | None = Query(default=None),
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.MANAGE_DEVICES)),
) -> dict[str, object]:
    """«Нові телефони» and the known phones («СК-30»): people the reader may manage and see."""
    return {
        "status": "success",
        "requests": await worker_devices.chief_requests(db, current_user),
        "phones": await worker_devices.plant_phones(db, current_user, worker_id),
    }


@router.get("/devices/not-from-plant", dependencies=[_devices_read])
async def logins_not_from_plant(
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.MANAGE_DEVICES)),
) -> dict[str, object]:
    """«Не з заводу» («СК-33»): `list_phones`' right and bucket, its rank and stealth filter."""
    return {"status": "success", **await worker_devices.logins_not_from_plant(db, current_user)}


@router.post("/devices/phones/requests/{request_id}", dependencies=[_devices_write])
async def answer_phone_request(
    request_id: str,
    data: PhoneAnswer,
    request: Request,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.MANAGE_DEVICES)),
) -> dict[str, object]:
    """«Це він/вона» or «Відхилити»: the right, the rank, the stealth rule and the hand."""
    pending, _ = await worker_devices.load_for_chief(
        db, current_user, request_id, worker_devices.cookie_of(request)
    )
    done = await worker_devices.answer_request(
        db,
        pending,
        data.answer,
        by=f"chief:{current_user.id}",
        actor_name=current_user.full_name,
        actor_id=current_user.id,
    )
    return {"status": "success", "result": done.result, "replaced": done.replaced}


@router.delete("/devices/phones/{phone_id}", dependencies=[_devices_write])
async def forget_phone(
    phone_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.MANAGE_DEVICES)),
) -> dict[str, object]:
    """«Забути пристрій» from «Пристрої»: the phone and its sessions, by the same gates."""
    row = await db.get(WorkerDevice, phone_id)
    owner = await db.get(Worker, row.worker_id) if row is not None else None
    if row is None or owner is None or is_masked_for(current_user, owner):
        raise HTTPException(status_code=404, detail=worker_devices.DEVICE_NOT_FOUND)
    assert_can_manage(current_user, owner)
    await worker_devices.forget_device(
        db,
        row,
        owner,
        reason=worker_devices.REASON_FORGOTTEN_BY_CHIEF,
        actor_name=current_user.full_name,
        acting_device_id=None,
        actor_id=current_user.id,
    )
    return {"status": "success"}


@router.get("/devices/touches", dependencies=[_devices_read])
async def list_touches(
    days: int = Query(default=14, ge=1, le=station_touches.DAYS_MAX),
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.MANAGE_DEVICES)),
) -> dict:
    """«Дотики за 14 днів» («Т-6a»): touches and phone opens per table, per Kyiv day."""
    return {"status": "success", "data": await device_admin.touch_days(db, days)}


class ScreenPlanDraft(BaseModel):
    """«Екрани планшетів» («Т-13a»): the switch, the two times, the days.

    Loose on purpose: the service refuses in Ukrainian, a pydantic range error
    would reach the block as an English list.
    """

    by_schedule: bool
    on_at: str = Field(max_length=8)
    off_at: str = Field(max_length=8)
    weekdays: int


class ScreenPress(BaseModel):
    """«Увімкнути всі екрани» or «Вимкнути всі екрани»."""

    action: str = Field(max_length=8)


# Declared before `/devices/tablets/{tablet_id}`: a PUT to «screens» must not be
# read as a tablet id.
@router.get("/devices/tablets/screens", dependencies=[_devices_read])
async def get_tablet_screens(
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.MANAGE_DEVICES)),
) -> dict:
    """The block «Екрани планшетів»: the plan, the state in words, who can be reached."""
    return {
        "status": "success",
        "data": await authors_for(db, current_user, await tablet_screen.read(db)),
    }


@router.put("/devices/tablets/screens", dependencies=[_devices_write])
async def put_tablet_screens(
    data: ScreenPlanDraft,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.MANAGE_DEVICES)),
) -> dict:
    """«Зберегти розклад»: one journal line, and every seated tablet takes it in seconds."""
    return {
        "status": "success",
        "data": await tablet_screen.write(
            db,
            by_schedule_on=data.by_schedule,
            on_at=data.on_at,
            off_at=data.off_at,
            weekdays=data.weekdays,
            actor=current_user,
        ),
    }


@router.post("/devices/tablets/screens/override", dependencies=[_devices_write])
async def press_tablet_screens(
    data: ScreenPress,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.MANAGE_DEVICES)),
) -> dict:
    """«Увімкнути всі екрани» / «Вимкнути всі екрани», with a result line that names the reach."""
    return {
        "status": "success",
        "data": await tablet_screen.press(db, data.action, current_user),
    }


class PinDraft(BaseModel):
    """«Новий PIN (щонайменше 12 цифр)» and «Ще раз»; the rules are `tablet_shell.refuse_pin`'s."""

    pin: str = Field(max_length=64)
    again: str = Field(max_length=64)


@router.get("/devices/tablets/pin", dependencies=[_devices_read])
async def get_tablet_pin(
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.MANAGE_SYSTEM)),
) -> dict:
    """«Сервісний PIN планшетів» (P-154 D5): when it was set and by whom -- never the record."""
    return {"status": "success", "data": await tablet_shell.pin_state(db)}


@router.put("/devices/tablets/pin", dependencies=[_devices_write])
async def put_tablet_pin(
    data: PinDraft,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.MANAGE_SYSTEM)),
) -> dict:
    """«Зберегти PIN»: kept as its PBKDF2 record, journaled; the shells take it on their next ask."""
    return {
        "status": "success",
        "data": await tablet_shell.set_pin(db, data.pin, data.again, current_user),
    }


@router.put("/devices/tablets/{tablet_id}", dependencies=[_devices_write])
async def rename_tablet(
    tablet_id: int,
    data: PcName,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.MANAGE_DEVICES)),
) -> dict:
    """The tablet's name on the site; empty shows the model."""
    return {
        "status": "success",
        "data": await station_tablets.rename_tablet(db, tablet_id, data.label_uk, current_user),
    }


@router.put("/devices/tablets/{tablet_id}/scanner", dependencies=[_devices_write])
async def set_tablet_scanner(
    tablet_id: int,
    data: ScannerName,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.MANAGE_DEVICES)),
) -> dict:
    """The scanner register: a tablet cannot see its own wedge, so a person names it."""
    return {
        "status": "success",
        "data": await station_tablets.set_scanner(db, tablet_id, data.scanner_label, current_user),
    }


@router.post(
    "/devices/tablets/{tablet_id}/command",
    dependencies=[
        _devices_write,
        Depends(RateLimit("tablet_command", limit=3, window=60, key_by=_tablet_command_subject)),
    ],
)
async def command_tablet(
    tablet_id: int,
    data: TabletCommandDraft,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.MANAGE_DEVICES)),
) -> dict:
    """Reload the station page or reboot the tablet; the page takes it on its next beat.

    The two shell acts are refused unless the tablet runs our shell, is on the
    line, and still shows the kiosk identity the row did; the shell fetches them.
    """
    if data.kind in station_tablets.SHELL_KINDS:
        result = await device_admin.shell_act(
            db, tablet_id, data.kind, current_user, _said_kiosk(data)
        )
    else:
        result = await station_tablets.send(db, tablet_id, data.kind, current_user)
    return {"status": "success", "data": result}


@router.delete("/devices/tablets/{tablet_id}", dependencies=[_devices_write])
async def forget_tablet(
    tablet_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.MANAGE_DEVICES)),
) -> dict:
    """«Забути планшет»: only one that has gone silent."""
    await station_tablets.forget_tablet(db, tablet_id, current_user)
    return {"status": "success"}


@router.post("/devices/agents", dependencies=[_devices_write])
async def create_pc(
    data: PcDraft,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.MANAGE_PRINTERS)),
) -> dict:
    """«Додати ПК»: the row and the enrolment code, shown once in this answer."""
    return {
        "status": "success",
        "data": await device_admin.create_pc(db, data.label_uk, current_user),
    }


@router.put("/devices/agents/{agent_id}", dependencies=[_devices_write])
async def rename_pc(
    agent_id: int,
    data: PcName,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.MANAGE_DEVICES)),
) -> dict:
    """The PC's name on the site. The hostname is left alone."""
    return {
        "status": "success",
        "data": await device_admin.rename_agent(db, agent_id, data.label_uk, current_user),
    }


@router.post(
    "/devices/agents/{agent_id}/command",
    dependencies=[
        _devices_write,
        Depends(RateLimit("station_command", limit=3, window=60, key_by=_command_subject)),
    ],
)
async def command_pc(
    agent_id: int,
    data: CommandDraft,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.MANAGE_DEVICES)),
) -> dict:
    """Restart the table's screen or reboot the PC; the PC takes it on its next poll."""
    return {
        "status": "success",
        "data": await station_commands.send(db, agent_id, data.kind, current_user),
    }


class UpdateHoldDraft(BaseModel):
    """«Не оновлювати цей ПК» («ПГ-6b», D10)."""

    held: bool


class AgentUpdatesDraft(BaseModel):
    """The switch and the canary («ПГ-6b», D8/D10). Either may be left out.

    `canary_id: null` sent on purpose means «the PC with the lowest number»;
    a field left out leaves the canary as it is.
    """

    auto: bool | None = None
    canary_id: int | None = None


@router.post(
    "/devices/agents/{agent_id}/update",
    dependencies=[
        _devices_write,
        Depends(RateLimit("agent_update", limit=3, window=60, key_by=_command_subject)),
    ],
)
async def update_agent(
    agent_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.MANAGE_DEVICES)),
) -> dict:
    """«Оновити зараз» (D9): offered on the PC's next poll, or a 409 with the guard's sentence."""
    return {"status": "success", "data": await agent_release.press(db, agent_id, current_user)}


@router.put("/devices/agents/{agent_id}/update-hold", dependencies=[_devices_write])
async def hold_agent_update(
    agent_id: int,
    data: UpdateHoldDraft,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.MANAGE_DEVICES)),
) -> dict:
    """«Не оновлювати цей ПК» on or off."""
    return {
        "status": "success",
        "data": await agent_release.set_hold(db, agent_id, data.held, current_user),
    }


@router.put("/devices/agent-updates", dependencies=[_devices_write])
async def put_agent_updates(
    data: AgentUpdatesDraft,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.MANAGE_DEVICES)),
) -> dict:
    """«Оновлювати агентів самостійно, коли стіл вільний» and which PC goes first."""
    return {
        "status": "success",
        "data": await agent_release.set_settings(
            db,
            current_user,
            auto=data.auto,
            canary_id=data.canary_id,
            canary_given="canary_id" in data.model_fields_set,
        ),
    }


@router.post(
    "/devices/pcs/{agent_id}/wake",
    dependencies=[
        _devices_write,
        Depends(RateLimit("pc_wake", limit=3, window=60, key_by=_command_subject)),
    ],
)
async def wake_pc(
    agent_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.MANAGE_DEVICES)),
) -> dict:
    """«Увімкнути ПК» («ПГ-3a»): the magic packet from the server and a neighbour.

    No confirmation: a wake harms nothing. A refusal is a 409 whose detail is
    the sentence the row shows.
    """
    agent = await db.get(PrintAgent, agent_id)
    if agent is None:
        raise NotFoundError(station_commands.NO_SUCH_PC)
    shown = await pc_wake.wake(db, agent, pc_wake.SOURCE_PANEL, current_user)
    return {"status": "success", "data": shown}


class StickerDraft(BaseModel):
    """«Надрукувати наклейку на ПК» («ПГ-4»): the machine the person picked."""

    printer_code: str = Field(min_length=1, max_length=50)


@router.get("/devices/pcs/{agent_id}/sticker", dependencies=[_devices_read])
async def pc_sticker_preview(
    agent_id: int,
    printer_code: str = Query(min_length=1, max_length=50),
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.MANAGE_DEVICES)),
) -> dict:
    """The sticker «ПК столу · {pc}» as the chosen machine would print it (a PNG)."""
    return {"status": "success", "data": await pc_sticker.preview(db, agent_id, printer_code)}


@router.post("/devices/pcs/{agent_id}/sticker", dependencies=[_devices_write])
async def pc_sticker_print(
    agent_id: int,
    data: StickerDraft,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.MANAGE_DEVICES)),
) -> dict:
    """One sticker on the chosen machine; a refusal is the machine's own sentence."""
    return {
        "status": "success",
        "data": await pc_sticker.print_sticker(db, agent_id, data.printer_code, current_user),
    }


class MoveDraft(BaseModel):
    """«Перенести на стіл…» («О-4b», door 2): the table the page goes to."""

    to_code: str = Field(min_length=1, max_length=16, pattern=r"^[0-9a-z_]{1,16}$")
    # «СК-29»: the kiosk identity the row showed; null when it showed none.
    # Left out (a tab from before «СК-29»), the press is refused («В-76»).
    kiosk_id: str | None = Field(default=None, max_length=64)


class BindDraft(BaseModel):
    """«Закріпити за столом» («СК-29»): what the row showed when the button was pressed."""

    kiosk_id: str | None = Field(default=None, max_length=64)
    # The table the button named.
    code: str | None = Field(default=None, max_length=16)


def _said_kiosk(
    data: MoveDraft | BindDraft | TabletCommandDraft | SwapDraft | None,
) -> str | device_admin.Unsaid | None:
    """The identity the press named: an explicit null counts, a missing field does not."""
    if data is None or "kiosk_id" not in data.model_fields_set:
        return device_admin.UNSAID
    return data.kiosk_id


def _page_subject(request: Request) -> str:
    """A page no PC row matched counts its three on its own id."""
    return "page:" + str(request.path_params.get("device_id", ""))


@router.post(
    "/devices/agents/{agent_id}/move",
    dependencies=[
        _devices_write,
        Depends(RateLimit("station_command", limit=3, window=60, key_by=_command_subject)),
    ],
)
async def move_pc(
    agent_id: int,
    data: MoveDraft,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.MANAGE_DEVICES)),
) -> dict:
    """Move the PC's page to another table; the page goes on its next beat."""
    return {
        "status": "success",
        "data": await device_admin.move_pc(
            db, agent_id, data.to_code, current_user, _said_kiosk(data)
        ),
    }


@router.post(
    "/devices/pages/{device_id}/move",
    dependencies=[
        _devices_write,
        Depends(RateLimit("station_command", limit=3, window=60, key_by=_page_subject)),
    ],
)
async def move_page(
    device_id: str,
    data: MoveDraft,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.MANAGE_DEVICES)),
) -> dict:
    """The same move for a page listed under «Сторінки без ПК у списку»."""
    return {
        "status": "success",
        "data": await device_admin.move_page(
            db, device_id, data.to_code, current_user, _said_kiosk(data)
        ),
    }


@router.post(
    "/devices/tablets/{tablet_id}/move",
    dependencies=[
        _devices_write,
        Depends(RateLimit("tablet_command", limit=3, window=60, key_by=_tablet_command_subject)),
    ],
)
async def move_tablet(
    tablet_id: int,
    data: MoveDraft,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.MANAGE_DEVICES)),
) -> dict:
    """«Поставити на стіл…» («СК-38»): the tablet goes on its next beat, its cookie bound there."""
    return {
        "status": "success",
        "data": await device_admin.move_tablet(
            db, tablet_id, data.to_code, current_user, _said_kiosk(data)
        ),
    }


def _swap_subject(request: Request) -> str:
    """The swap counts against the person's bucket of station commands, not a device's."""
    return "swap:" + client_ip(request)


@router.post(
    "/devices/swap",
    dependencies=[
        _devices_write,
        Depends(RateLimit("station_command", limit=3, window=60, key_by=_swap_subject)),
    ],
)
async def swap_devices(
    data: SwapDraft,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.MANAGE_DEVICES)),
) -> dict:
    """Swap two devices of one kind between their two tables («Щ-8», P-176 D6), all or nothing."""
    kiosk = _said_kiosk(data)
    if data.kind == "pc":
        swapped = await device_admin.swap_pages(
            db, data.device_id, data.with_id, data.to_code, current_user, kiosk
        )
    else:
        if not (data.device_id.isdigit() and data.with_id.isdigit()):
            raise NotFoundError(station_tablets.NO_SUCH_TABLET)
        swapped = await device_admin.swap_tablets(
            db, int(data.device_id), int(data.with_id), data.to_code, current_user, kiosk
        )
    return {"status": "success", "data": swapped}


@router.post(
    "/devices/pages/{device_id}/bind",
    dependencies=[
        _devices_write,
        Depends(RateLimit("station_command", limit=3, window=60, key_by=_page_subject)),
    ],
)
async def bind_page(
    device_id: str,
    data: BindDraft | None = None,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.MANAGE_DEVICES)),
) -> dict:
    """«Закріпити за столом» («СК-28»): the page's cookie is bound to its table on its next beat.

    The move route's gates exactly: `MANAGE_DEVICES`, the write bucket and the
    page's own `station_command` three a minute.

    «СК-29»: the body names the kiosk identity and the table the row showed;
    a line that has moved on since is refused (`device_admin.PAGE_CHANGED`).
    """
    return {
        "status": "success",
        "data": await device_admin.bind_page(
            db,
            device_id,
            current_user,
            _said_kiosk(data),
            data.code if data is not None else None,
        ),
    }


@router.delete("/devices/agents/{agent_id}", dependencies=[_devices_write])
async def forget_pc(
    agent_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.MANAGE_DEVICES)),
) -> dict:
    """«Забути ПК»: revoked or never enrolled, and carrying no printer card."""
    await device_admin.forget_agent(db, agent_id, current_user)
    return {"status": "success"}


@router.put("/devices/{device_id}", dependencies=[_devices_write])
async def update_device(
    device_id: int,
    data: DevicePatch,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.MANAGE_DEVICES)),
) -> dict:
    """Rename a device, or mark a keyboard-class one as the scanner it is."""
    return {
        "status": "success",
        "data": await device_admin.update_device(
            db, device_id, data.label_uk, data.kind, current_user
        ),
    }


@router.delete("/devices/{device_id}", dependencies=[_devices_write])
async def forget_device(
    device_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.MANAGE_DEVICES)),
) -> dict:
    """«Забути»: an absent device that no printer card depends on."""
    await device_admin.forget_device(db, device_id, current_user)
    return {"status": "success"}


@router.post("/devices/{device_id}/attach", dependencies=[_devices_write])
async def attach_printer(
    device_id: int,
    data: AttachDraft,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.MANAGE_PRINTERS)),
) -> dict:
    """«Прикріпити»: the Godex a PC reported becomes a table's printer."""
    return {
        "status": "success",
        "data": await device_admin.attach_printer_device(
            db, device_id, data.workplace_id, data.roll, current_user
        ),
    }
