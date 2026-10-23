"""Materials, their movements, the warehouses, and the bill of materials.

Since «Ж-4a» (23.10.2026) every movement here goes through
`services/warehouse_ledger.apply` — the one writer of the shelf and the total.
This module decides what a person asked for (which warehouse, who took it,
which order a receipt is for) and leaves the arithmetic to it.
"""

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from typing import Any

from fastapi import BackgroundTasks, HTTPException
from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from core.errors import NotFoundError, ValidationError
from core.schemas import (
    BatterySpecCreate,
    MaterialCreate,
    MaterialTxCreate,
    TransferCreate,
    WarehouseCreate,
    WarehouseUpdate,
)
from core.timeutils import KYIV_TZ, today_kyiv
from database.models import (
    AdminActionLog,
    BatteryConfig,
    BatterySpec,
    BatteryUnit,
    Material,
    MaterialKind,
    MaterialStock,
    MaterialTransaction,
    ProductionOrder,
    Warehouse,
    Worker,
)
from services import catalog_media_service, warehouse_ledger
from services.admin_authority import has_supervisor_authority
from services.notification_prefs import filter_chat_ids
from services.spec_order import spec_priority_map, spec_rank, worker_sort_key
from services.telegram_service import send_warehouse_confirmation

# The history's window («Ж-4a», decision 6): two weeks unless asked, a quarter
# at most, a thousand rows a page at most (invariant 20).
HISTORY_DEFAULT_DAYS = 14
HISTORY_MAX_DAYS = 92
HISTORY_MAX_LIMIT = 1000
HISTORY_DEFAULT_LIMIT = 200

JOURNAL_ACTION = "Склад"

RETURN_NEEDS_PERSON = "Вкажіть, хто повертає"
NO_PERSON = "Людину не знайдено — оновіть список і оберіть її ще раз"
PERSON_ARCHIVED = "{name} в архіві — оберіть того, хто працює зараз"
# What stands in for a hidden person's name for a viewer below the stealth
# gate. The repo has no mask for a hidden NAME (lists simply omit hidden
# people), and a ledger cannot omit the row, so the word says what happened.
HIDDEN_NAME = "приховано"
BAD_DAY = "Дата «{value}» не розпізнана — оберіть її в календарі"
BAD_PERIOD = "Початок періоду пізніше за його кінець"
TOO_LONG = "Період не більше 92 днів"
DEFAULT_CANNOT_UNSET = "Основний склад не можна зняти — зробіть основним інший склад"
DEFAULT_CANNOT_SWITCH_OFF = "Основний склад не можна вимкнути — спершу зробіть основним інший"
DEFAULT_MUST_BE_ON = "Вимкнений склад не може бути основним — спершу увімкніть його"
STILL_STOCKED = (
    "На «{name}» ще лежить матеріал ({count} поз.) — перемістіть його на інший склад, "
    "перш ніж вимикати"
)
NO_WAREHOUSE_ROW = "Склад не знайдено — оновіть сторінку"


def _number(value: Decimal | None) -> float:
    """A stored quantity as a JSON number (invariant 5: never a string)."""
    return float(Decimal(value or 0).quantize(Decimal("0.0001")))


async def get_all_materials(db: AsyncSession):
    """The shelf, with the «Ж-2» cache keys of each material's picture.

    Dicts and no longer ORM rows, and the shape on the wire is unchanged: what
    FastAPI's encoder made of a `Material` was these five columns, `current_stock`
    among them as a JSON NUMBER (test_schema_contract's
    `test_warehouse_quantities_stay_json_numbers` is what pins that, and it is
    still what happens — `float()` here is the same conversion the encoder was
    doing, made explicit). The sixth key is new.

    `stocks` («Ж-4a») is the material on each warehouse's shelf, numbers too;
    a warehouse with no shelf for it is simply absent and means zero.

    Three queries and not one per material. `media` carries sixteen hex
    characters per file and never a byte of one: this route is read by every
    warehouse screen, and the whole reason `catalog_media` is a table of its
    own is that a list like this one must not drag a connector's photograph
    across the wire a hundred times.
    """
    res = await db.execute(
        select(Material).order_by(Material.id).execution_options(populate_existing=True)
    )
    materials = list(res.scalars().all())
    versions = await catalog_media_service.versions_for(
        db, "material", [material.id for material in materials]
    )
    shelves: dict[int, list[dict[str, Any]]] = {}
    for material_id, warehouse_id, quantity in (
        await db.execute(
            select(
                MaterialStock.material_id, MaterialStock.warehouse_id, MaterialStock.quantity
            ).order_by(MaterialStock.material_id, MaterialStock.warehouse_id)
        )
    ).all():
        shelves.setdefault(material_id, []).append(
            {"warehouse_id": warehouse_id, "quantity": _number(quantity)}
        )
    return [
        {
            "id": material.id,
            "name": material.name,
            "unit": material.unit,
            "kind": material.kind,
            "current_stock": float(material.current_stock),
            "stocks": shelves.get(material.id, []),
            "media": catalog_media_service.media_block(versions, material.id),
        }
        for material in materials
    ]


async def create_new_material(db: AsyncSession, data: MaterialCreate, actor: Worker):
    res = await db.execute(select(Material).where(Material.name == data.name))
    if res.scalar_one_or_none():
        raise HTTPException(status_code=400, detail="Такий матеріал вже існує")

    warehouse = await warehouse_ledger.usable_warehouse(db, data.warehouse_id)
    new_mat = Material(
        name=data.name,
        unit=data.unit,
        # `MaterialCreate` has carried this field since «Ж-1» and nothing ever
        # wrote it: the constructor was left as it was when the column was
        # added, so the API accepted a kind, answered 200 and stored NULL. A
        # write path that silently drops a field is worse than one that refuses
        # it — the operator is told the material was saved and it still has no
        # kind at all on the next screen.
        kind=data.kind,
        # Zero, and the opening stock arrives through the writer below: a
        # total set here would be a total no shelf holds («Ж-4a»).
        current_stock=Decimal(0),
    )
    db.add(new_mat)
    try:
        await db.flush()
    except IntegrityError as error:
        await db.rollback()
        # Two people adding the same material at once. The check above lost the
        # race; the unique index did not. Same answer either way.
        #
        # Only for THAT constraint, though. A kind that is not in the dictionary
        # trips `fk_materials_kind`, and answering it «такий матеріал вже існує»
        # sends the operator looking for a duplicate that does not exist. Every
        # other constraint goes back up to the handler in `main.py`, which reads
        # the name psycopg reports and answers with that constraint's own
        # sentence.
        if _constraint_of(error) == "ix_materials_name":
            raise HTTPException(status_code=400, detail="Такий матеріал вже існує") from None
        raise
    if data.initial_stock:
        await warehouse_ledger.apply(
            db,
            material_id=new_mat.id,
            warehouse_id=warehouse.id,
            delta=abs(data.initial_stock),
            tx_type="IN",
            actor=actor,
            comment="Початковий залишок",
        )
    await db.commit()
    await db.refresh(new_mat)
    return new_mat


def _constraint_of(error: IntegrityError) -> str:
    """Which constraint the database refused on, or the empty string.

    Same reading as `main.py`'s handler — psycopg puts the name in `diag`, and
    SQLAlchemy keeps the driver error on `.orig` — kept here rather than
    imported so a service does not depend on the application module.
    """
    return getattr(getattr(error.orig, "diag", None), "constraint_name", None) or ""


def sees_hidden(viewer: Worker | None) -> bool:
    """The stealth gate: whether this viewer may see who is hidden.

    The rank the stealth switches open at (`has_supervisor_authority`,
    «Керівник зміни» and up) — «the papers follow the switches», as the
    leaderboard puts it. Anybody below reads a hidden person's name as
    «приховано» and cannot name them on a movement.
    """
    return viewer is not None and has_supervisor_authority(viewer)


async def _person(db: AsyncSession, worker_id: int | None, *, viewer: Worker) -> Worker | None:
    """The counterparty or keeper a storekeeper picked: somebody who exists and works here.

    A hidden person is answered to a viewer below the stealth gate exactly as
    a missing id is — the same 404 and sentence — so the refusal never
    confirms that the id belongs to somebody. The module's rule: every person
    id a client sends comes through here BEFORE it is compared with anything
    stored, or the comparison answers what the 404 hides.
    """
    if worker_id is None:
        return None
    person = await db.get(Worker, worker_id)
    if person is None or (person.is_hidden is True and not sees_hidden(viewer)):
        raise NotFoundError(NO_PERSON)
    if person.archived_at is not None:
        raise ValidationError(PERSON_ARCHIVED.format(name=person.full_name))
    return person


async def process_transaction(
    db: AsyncSession, data: MaterialTxCreate, background_tasks: BackgroundTasks, actor: Worker
) -> dict[str, Any]:
    """
    Records one receipt, issue or return and answers the shelf and the total.

    The arithmetic happens in the database, not in Python, and since «Ж-4a» in
    one place: `warehouse_ledger.apply`. It used to read current_stock into a
    variable, add to it and write the result back, which loses an update
    whenever two movements commit at the same time: both read 100, one writes
    90, the other writes 95, and five kilogrammes are gone from the shelf with
    two transaction rows saying otherwise.

    The "is there enough" test sits in the same statement for the same reason.
    Checked in Python it tested a number already stale by the time it
    committed, so both of two concurrent issues could pass it and still
    overdraw the shelf. PostgreSQL re-evaluates the `WHERE` against the
    committed row after it waits for the other writer's lock, so exactly one of
    them wins and the loser is told why — naming the shelf it was short on.
    """
    res = await db.execute(select(Material).where(Material.id == data.material_id))
    mat = res.scalar_one_or_none()
    if not mat:
        raise NotFoundError("Матеріал не знайдено")

    if data.amount == 0:
        raise ValidationError("Кількість не може дорівнювати нулю")

    if data.order_id is not None:
        if data.tx_type != "IN":
            raise ValidationError("До замовлення можна лише оприбуткувати")
        status = (
            await db.execute(
                select(ProductionOrder.status).where(ProductionOrder.id == data.order_id)
            )
        ).scalar_one_or_none()
        if status is None:
            raise NotFoundError("Замовлення не знайдено — оновіть список і оберіть його ще раз")
        if status != "placed":
            raise ValidationError(
                f"Замовлення № {data.order_id} вже відвантажено або скасовано — "
                "оприбуткуйте без замовлення"
            )

    # Who took it or brought it back. `target_foreman_id` is the field the
    # modal on the plant sends today («Кому видаємо? (Telegram запит)»), read
    # as the counterparty of an issue until every client sends the new one.
    counterparty_id = data.counterparty_id
    if counterparty_id is None and data.tx_type == "OUT":
        counterparty_id = data.target_foreman_id
    if data.tx_type == "RETURN" and counterparty_id is None:
        raise ValidationError(RETURN_NEEDS_PERSON)
    counterparty = await _person(db, counterparty_id, viewer=actor)
    warehouse = await warehouse_ledger.usable_warehouse(db, data.warehouse_id)

    # The sign is decided by the server from the operation type, not by the client.
    # The amount used to be added as-is, so an "issue" with a positive amount INCREASED the stock.
    quantity = abs(data.amount)
    delta = quantity if data.tx_type in ("IN", "RETURN") else -quantity
    material_name = mat.name

    # A refusal from the writer (a short shelf) leaves nothing moved and the
    # transaction healthy — the total it touched is put back — so there is
    # nothing to roll back; only a failed commit is rolled back.
    tx = await warehouse_ledger.apply(
        db,
        material_id=data.material_id,
        warehouse_id=warehouse.id,
        delta=delta,
        tx_type=data.tx_type,
        actor=actor,
        counterparty=counterparty,
        comment=data.comment,
        order_id=data.order_id,
    )
    tx_id = tx.id
    try:
        await db.commit()
    except Exception:
        await db.rollback()
        raise

    # «К-N17»: the prompt is addressed to one person, so their own
    # preference is the whole audience question here.
    if (
        data.tx_type == "OUT"
        and counterparty is not None
        and counterparty.tg_chat_id
        and await filter_chat_ids(db, "warehouse_confirm", {counterparty.tg_chat_id})
    ):
        background_tasks.add_task(
            send_warehouse_confirmation,
            counterparty.tg_chat_id,
            tx_id,
            material_name,
            quantity,
        )

    total = await db.scalar(
        select(Material.current_stock)
        .where(Material.id == data.material_id)
        .execution_options(populate_existing=True)
    )
    shelf = await warehouse_ledger.shelf_quantity(db, data.material_id, warehouse.id)
    return {"new_stock": total, "shelf": shelf, "warehouse_id": warehouse.id}


async def record_transfer(db: AsyncSession, data: TransferCreate, actor: Worker) -> dict[str, Any]:
    """«Перемістити»: one material from one warehouse to another, both legs or neither."""
    if await db.scalar(select(Material.id).where(Material.id == data.material_id)) is None:
        raise NotFoundError("Матеріал не знайдено")
    # Locked in id order, so two transfers between the same pair queue the
    # same way whichever direction each of them goes.
    first, second = sorted((data.from_warehouse_id, data.to_warehouse_id))
    await warehouse_ledger.usable_warehouse(db, first)
    if second != first:
        await warehouse_ledger.usable_warehouse(db, second)
    # Both legs inside one SAVEPOINT: whatever fails in the second leg takes
    # the first one with it, whoever the caller is and whatever it does next.
    async with db.begin_nested():
        group = await warehouse_ledger.transfer(
            db,
            material_id=data.material_id,
            from_warehouse_id=data.from_warehouse_id,
            to_warehouse_id=data.to_warehouse_id,
            amount=data.amount,
            actor=actor,
            comment=data.comment,
        )
    try:
        await db.commit()
    except Exception:
        await db.rollback()
        raise
    return {
        "transfer_group": str(group),
        "from_quantity": await warehouse_ledger.shelf_quantity(
            db, data.material_id, data.from_warehouse_id
        ),
        "to_quantity": await warehouse_ledger.shelf_quantity(
            db, data.material_id, data.to_warehouse_id
        ),
    }


# --------------------------------------------------------------------------
# The warehouses themselves («Склади»)
# --------------------------------------------------------------------------


def warehouse_view(row: Warehouse, *, keeper_hidden: bool, sees_hidden: bool) -> dict[str, Any]:
    """One warehouse for the screen; a hidden keeper is masked below the stealth gate.

    `keeper_hidden` is the keeper's flag read now, by id — never inferred from
    the denormalised name, which outlives the person.
    """
    masked = keeper_hidden and not sees_hidden
    return {
        "id": row.id,
        "name": row.name,
        "is_default": row.is_default,
        "is_active": row.is_active,
        "keeper_worker_id": None if masked else row.keeper_worker_id,
        "keeper_name": HIDDEN_NAME if masked else row.keeper_name,
        "created_at": row.created_at.isoformat() if row.created_at else None,
    }


async def list_warehouses(db: AsyncSession, viewer: Worker) -> list[dict[str, Any]]:
    """Every warehouse, switched-off ones too, in the order they were added —
    the order of the columns on «Залишки»."""
    rows = await db.execute(
        select(Warehouse, Worker.is_hidden)
        .outerjoin(Worker, Worker.id == Warehouse.keeper_worker_id)
        .order_by(Warehouse.id)
        .execution_options(populate_existing=True)
    )
    sees = sees_hidden(viewer)
    return [
        warehouse_view(row, keeper_hidden=hidden is True, sees_hidden=sees)
        for row, hidden in rows.all()
    ]


async def _keeper_view(db: AsyncSession, row: Warehouse, viewer: Worker) -> dict[str, Any]:
    hidden = (
        row.keeper_worker_id is not None
        and await db.scalar(select(Worker.is_hidden).where(Worker.id == row.keeper_worker_id))
        is True
    )
    return warehouse_view(row, keeper_hidden=hidden, sees_hidden=sees_hidden(viewer))


def _journal(actor: Worker, text: str) -> AdminActionLog:
    return AdminActionLog(
        admin_name=actor.full_name, action_type=JOURNAL_ACTION, description=text[:1000]
    )


async def create_warehouse(db: AsyncSession, data: WarehouseCreate, actor: Worker) -> dict:
    keeper = await _person(db, data.keeper_worker_id, viewer=actor)
    row = Warehouse(
        name=data.name,
        is_default=False,
        is_active=True,
        keeper_worker_id=keeper.id if keeper else None,
        keeper_name=keeper.full_name if keeper else None,
    )
    db.add(row)
    # `uq_warehouses_name` answers a duplicate through CONSTRAINT_MESSAGES.
    await db.flush()
    text = f"Додано склад «{row.name}»"
    if keeper is not None:
        text += f", комірник — {keeper.full_name}"
    db.add(_journal(actor, text))
    await db.commit()
    await db.refresh(row)
    return await _keeper_view(db, row, actor)


async def update_warehouse(
    db: AsyncSession, warehouse_id: int, data: WarehouseUpdate, actor: Worker
) -> dict:
    """Rename, the keeper, on/off, «Зробити основним» — one journal line each.

    No delete, ever (owner rule «Ш»): a warehouse nobody uses is switched off,
    which hides it from every picker while its rows stay. Switching one off
    needs its shelves empty — a shelf nobody can pick is stock nobody can
    issue — and the default one is never switched off or unset, only replaced.
    """
    row = (
        await db.execute(select(Warehouse).where(Warehouse.id == warehouse_id).with_for_update())
    ).scalar_one_or_none()
    if row is None:
        raise NotFoundError(NO_WAREHOUSE_ROW)
    sent = data.model_fields_set
    lines: list[str] = []
    old_name = row.name

    if "name" in sent and data.name is not None and data.name != row.name:
        row.name = data.name
        lines.append(f"Склад «{old_name}» перейменовано на «{data.name}»")

    # The id is resolved BEFORE it is compared with the stored keeper: compared
    # first, the current hidden keeper's own id short-circuited to a no-op while
    # any other hidden id answered 404 — an oracle for who keeps the warehouse
    # (security review of «Ж-4a»). Every person id a client sends is resolved
    # through `_person` first; None (no keeper) needs no resolving.
    keeper = (
        await _person(db, data.keeper_worker_id, viewer=actor)
        if "keeper_worker_id" in sent
        else None
    )
    if "keeper_worker_id" in sent and data.keeper_worker_id != row.keeper_worker_id:
        row.keeper_worker_id = keeper.id if keeper else None
        row.keeper_name = keeper.full_name if keeper else None
        lines.append(
            f"Склад «{row.name}»: комірник — {keeper.full_name}"
            if keeper
            else f"Склад «{row.name}»: комірника знято"
        )

    if "is_active" in sent and data.is_active is not None and data.is_active != row.is_active:
        if not data.is_active:
            if row.is_default:
                raise ValidationError(DEFAULT_CANNOT_SWITCH_OFF)
            stocked = await db.scalar(
                select(func.count())
                .select_from(MaterialStock)
                .where(MaterialStock.warehouse_id == row.id, MaterialStock.quantity > 0)
            )
            if stocked:
                raise ValidationError(STILL_STOCKED.format(name=row.name, count=stocked))
        row.is_active = data.is_active
        lines.append(
            f"Склад «{row.name}» увімкнено" if data.is_active else f"Склад «{row.name}» вимкнено"
        )

    if "is_default" in sent and data.is_default is not None and data.is_default != row.is_default:
        if not data.is_default:
            raise ValidationError(DEFAULT_CANNOT_UNSET)
        if not row.is_active:
            raise ValidationError(DEFAULT_MUST_BE_ON)
        await db.flush()
        # Two statements in this order: the partial unique index allows one
        # default at a time and is checked per statement, never deferred.
        await db.execute(
            update(Warehouse)
            .where(Warehouse.is_default.is_(True), Warehouse.id != row.id)
            .values(is_default=False)
            .execution_options(synchronize_session=False)
        )
        await db.execute(
            update(Warehouse)
            .where(Warehouse.id == row.id)
            .values(is_default=True)
            .execution_options(synchronize_session=False)
        )
        lines.append(f"Основним складом став «{row.name}»")

    for line in lines:
        db.add(_journal(actor, line))
    await db.commit()
    fresh = (
        await db.execute(
            select(Warehouse)
            .where(Warehouse.id == warehouse_id)
            .execution_options(populate_existing=True)
        )
    ).scalar_one()
    return await _keeper_view(db, fresh, actor)


async def warehouse_people(db: AsyncSession) -> list[dict[str, Any]]:
    """Who a storekeeper may name as taking or returning, and as a keeper.

    Everybody who works here (not archived, not stealth — invariant 4), in
    the canonical order «посада → прізвище → id» (invariant 28): `spec_order`
    rides along so the screen sorts with `compareWorkers` and agrees.
    """
    rows = await db.execute(
        select(Worker).where(Worker.archived_at.is_(None), Worker.is_hidden.isnot(True))
    )
    people = list(rows.scalars().all())
    ranks = await spec_priority_map(db)
    people.sort(key=lambda w: worker_sort_key(ranks, w))
    return [
        {"id": w.id, "full_name": w.full_name, "spec_order": spec_rank(ranks, w)} for w in people
    ]


# --------------------------------------------------------------------------
# «Рухи» — the ledger read back («Ж-4a», decision 6)
# --------------------------------------------------------------------------


def parse_day(value: str | None) -> date | None:
    if not value:
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise ValidationError(BAD_DAY.format(value=value)) from None


def period(start: date | None, end: date | None) -> tuple[date, date]:
    """The two days a history or a file covers: two weeks unless asked, 92 at most."""
    if start is None and end is None:
        end = today_kyiv()
    if end is None:
        end = today_kyiv()
    if start is None:
        start = end - timedelta(days=HISTORY_DEFAULT_DAYS - 1)
    if start > end:
        raise ValidationError(BAD_PERIOD)
    if (end - start).days + 1 > HISTORY_MAX_DAYS:
        raise HTTPException(status_code=413, detail=TOO_LONG)
    return start, end


def _bounds(start: date, end: date) -> tuple[datetime, datetime]:
    return (
        datetime.combine(start, time.min, tzinfo=KYIV_TZ),
        datetime.combine(end + timedelta(days=1), time.min, tzinfo=KYIV_TZ),
    )


def ledger_filters(
    start: date,
    end: date,
    warehouse_id: int | None = None,
    material_id: int | None = None,
    tx_type: str | None = None,
) -> list[Any]:
    lower, upper = _bounds(start, end)
    # Warehouse first, then the time: the column order of
    # ix_material_transactions_warehouse_ts (invariant 20).
    where: list[Any] = []
    if warehouse_id is not None:
        where.append(MaterialTransaction.warehouse_id == warehouse_id)
    where += [MaterialTransaction.timestamp >= lower, MaterialTransaction.timestamp < upper]
    if material_id is not None:
        where.append(MaterialTransaction.material_id == material_id)
    if tx_type is not None:
        where.append(MaterialTransaction.tx_type == tx_type)
    return where


async def count_ledger(db: AsyncSession, where: list[Any]) -> int:
    return int(
        await db.scalar(select(func.count()).select_from(MaterialTransaction).where(*where)) or 0
    )


@dataclass(frozen=True)
class LedgerRead:
    """The ledger rows as plain tuples, and what names their other leg and pictures.

    Tuples and no ORM rows, so that `shape_ledger` is a pure function a worker
    thread may run: the file reads up to `MAX_EXPORT_ROWS` of them, and
    shaping 200 000 dicts on the event loop would stall every request the
    server is answering meanwhile (invariant 21).
    """

    rows: list[tuple[Any, ...]]
    legs: dict[Any, list[tuple[int, int, str]]]
    versions: dict[int, dict[str, str | None]]


async def ledger_read(
    db: AsyncSession,
    where: list[Any],
    limit: int,
    *,
    newest_first: bool = True,
    with_media: bool = True,
) -> LedgerRead:
    """The rows (newest first for the screen) and the other leg of each transfer.

    A transfer leg names both warehouses: its own (where the shelf moved) and
    the other leg's, read by `transfer_group` in one more query. The file
    reads them oldest first and without the pictures' cache keys. Hidden is
    read now, by `outerjoin(Worker)` on the ids (invariant 3): a deleted
    person keeps the name the row stored.
    """
    actor_w = aliased(Worker)
    party_w = aliased(Worker)
    order = (
        (MaterialTransaction.timestamp.desc(), MaterialTransaction.id.desc())
        if newest_first
        else (MaterialTransaction.timestamp, MaterialTransaction.id)
    )
    rows = [
        tuple(row)
        for row in (
            await db.execute(
                select(
                    MaterialTransaction.id,
                    MaterialTransaction.timestamp,
                    MaterialTransaction.tx_type,
                    MaterialTransaction.amount,
                    MaterialTransaction.comment,
                    MaterialTransaction.actor_id,
                    MaterialTransaction.actor_name,
                    MaterialTransaction.counterparty_id,
                    MaterialTransaction.counterparty_name,
                    MaterialTransaction.transfer_group,
                    MaterialTransaction.order_id,
                    Material.id,
                    Material.name,
                    Material.unit,
                    Warehouse.id,
                    Warehouse.name,
                    BatteryUnit.serial,
                    actor_w.is_hidden,
                    party_w.is_hidden,
                )
                .select_from(MaterialTransaction)
                .outerjoin(Material, Material.id == MaterialTransaction.material_id)
                .join(Warehouse, Warehouse.id == MaterialTransaction.warehouse_id)
                .outerjoin(BatteryUnit, BatteryUnit.id == MaterialTransaction.unit_id)
                .outerjoin(actor_w, actor_w.id == MaterialTransaction.actor_id)
                .outerjoin(party_w, party_w.id == MaterialTransaction.counterparty_id)
                .where(*where)
                .order_by(*order)
                .limit(limit)
            )
        ).all()
    ]
    groups = {row[9] for row in rows if row[9] is not None}
    legs: dict[Any, list[tuple[int, int, str]]] = {}
    if groups:
        other = aliased(Warehouse)
        for group, tx_id, w_id, w_name in (
            await db.execute(
                select(
                    MaterialTransaction.transfer_group,
                    MaterialTransaction.id,
                    other.id,
                    other.name,
                )
                .join(other, other.id == MaterialTransaction.warehouse_id)
                .where(MaterialTransaction.transfer_group.in_(groups))
            )
        ).all():
            legs.setdefault(group, []).append((tx_id, w_id, w_name))
    versions = (
        await catalog_media_service.versions_for(
            db, "material", sorted({row[11] for row in rows if row[11] is not None})
        )
        if with_media
        else {}
    )
    return LedgerRead(rows, legs, versions)


def shape_ledger(read: LedgerRead, *, sees_hidden: bool = False) -> list[dict[str, Any]]:
    """Each row with what a person needs to read it. Pure: no session, no I/O.

    Below the stealth gate (`sees_hidden` False — the default, so a caller
    that forgets it leaks nothing) a hidden recorder or counterparty is
    «приховано» without an id, and their name is cut out of the comment too
    (the foreman book writes «бригадир: {name}» there).
    """
    out: list[dict[str, Any]] = []
    for (
        tx_id,
        at,
        tx_type,
        amount,
        comment,
        actor_id,
        actor_name,
        party_id,
        party_name,
        group,
        order_id,
        material_id,
        material_name,
        material_unit,
        warehouse_id,
        warehouse_name,
        serial,
        actor_hidden,
        party_hidden,
    ) in read.rows:
        hide_actor = actor_hidden is True and not sees_hidden
        hide_party = party_hidden is True and not sees_hidden
        for hidden, name in ((hide_actor, actor_name), (hide_party, party_name)):
            if hidden and comment and name:
                comment = comment.replace(name, HIDDEN_NAME)
        other_leg = next(
            (
                (w_id, w_name)
                for leg_id, w_id, w_name in read.legs.get(group, [])
                if leg_id != tx_id
            ),
            None,
        )
        transfer = None
        if tx_type == "TRANSFER":
            here = {"id": warehouse_id, "name": warehouse_name}
            there = {"id": other_leg[0], "name": other_leg[1]} if other_leg else None
            transfer = {"from": here, "to": there} if amount < 0 else {"from": there, "to": here}
        out.append(
            {
                "id": tx_id,
                "at": at.isoformat() if at else None,
                "tx_type": tx_type,
                "type_label": warehouse_ledger.TX_WORDS.get(tx_type, tx_type),
                "material": {
                    "id": material_id,
                    "name": material_name if material_id is not None else "Видалений матеріал",
                    "unit": material_unit if material_id is not None else "",
                    "media": catalog_media_service.media_block(read.versions, material_id)
                    if material_id is not None
                    else catalog_media_service.media_block({}, 0),
                },
                "amount": _number(amount),
                "warehouse": {"id": warehouse_id, "name": warehouse_name},
                "transfer": transfer,
                "actor": (
                    {"id": None, "name": HIDDEN_NAME}
                    if hide_actor
                    else {"id": actor_id, "name": actor_name}
                ),
                "counterparty": (
                    None
                    if not party_name
                    else {"id": None, "name": HIDDEN_NAME}
                    if hide_party
                    else {"id": party_id, "name": party_name}
                ),
                "comment": comment,
                "order_id": order_id,
                "unit_serial": serial,
            }
        )
    return out


async def ledger_rows(
    db: AsyncSession,
    where: list[Any],
    limit: int,
    *,
    sees_hidden: bool = False,
) -> list[dict[str, Any]]:
    """The screen's page: at most `HISTORY_MAX_LIMIT` rows, shaped where they are read."""
    return shape_ledger(await ledger_read(db, where, limit), sees_hidden=sees_hidden)


async def history(
    db: AsyncSession,
    *,
    warehouse_id: int | None,
    material_id: int | None,
    tx_type: str | None,
    date_from: str | None,
    date_to: str | None,
    limit: int | None,
    viewer: Worker,
) -> dict[str, Any]:
    """`GET /director/warehouse/transactions` — the page and the count behind it."""
    if tx_type is not None and tx_type not in warehouse_ledger.TX_TYPES:
        raise ValidationError("Невідомий тип руху складу")
    start, end = period(parse_day(date_from), parse_day(date_to))
    size = HISTORY_DEFAULT_LIMIT if limit is None else max(1, min(limit, HISTORY_MAX_LIMIT))
    where = ledger_filters(start, end, warehouse_id, material_id, tx_type)
    return {
        "date_from": start.isoformat(),
        "date_to": end.isoformat(),
        "total": await count_ledger(db, where),
        "limit": size,
        "rows": await ledger_rows(db, where, size, sees_hidden=sees_hidden(viewer)),
    }


async def kind_labels(db: AsyncSession) -> dict[str, str]:
    rows = await db.execute(select(MaterialKind.code, MaterialKind.label_uk))
    return dict(rows.tuples().all())


async def get_all_specs(db: AsyncSession) -> list[dict]:
    # One join instead of a separate query per material for each bill of material:
    # the list of bills is opened in the warehouse panel, and at 50 items that was
    # 51 round trips to the database. `battery_name` is the card's name as it
    # reads now («Ж-4e»): a line no longer carries a spelling of its own.
    res = await db.execute(
        select(BatterySpec, BatteryConfig.name, Material)
        .join(BatteryConfig, BatterySpec.battery_id == BatteryConfig.id)
        .outerjoin(Material, BatterySpec.material_id == Material.id)
        .order_by(BatteryConfig.name, BatterySpec.id)
    )
    return [
        {
            "id": spec.id,
            "battery_id": spec.battery_id,
            "battery_name": battery_name,
            "material_name": mat.name if mat else "Видалений матеріал",
            "unit": mat.unit if mat else "",
            "quantity_per_unit": spec.quantity_per_unit,
        }
        for spec, battery_name, mat in res.all()
    ]


# The id came in the body, so 422; the sentence says what to do about it.
UNKNOWN_CARD = "Картки батареї з таким id немає — оберіть батарею зі списку"


async def create_or_update_spec(db: AsyncSession, data: BatterySpecCreate):
    """
    One line of a battery's bill of materials, inserted or updated.

    A single statement rather than "look, then insert or update". Two of those
    racing left two rows for the same pair, and _consumption_for_output sums per
    row -- so the duplicate silently doubled the material charged against every
    shift building that battery, with nothing anywhere reporting an error.

    Keyed by the card («Ж-4e»). An id that names no card is refused here with a
    sentence; a card deleted between this read and the INSERT is refused by
    `fk_battery_specs_battery` with its own.
    """
    card = await db.execute(select(BatteryConfig.id).where(BatteryConfig.id == data.battery_id))
    if card.scalar_one_or_none() is None:
        raise ValidationError(UNKNOWN_CARD)
    stmt = pg_insert(BatterySpec).values(
        battery_id=data.battery_id,
        material_id=data.material_id,
        quantity_per_unit=data.quantity_per_unit,
    )
    await db.execute(
        stmt.on_conflict_do_update(
            constraint="uq_battery_specs_battery_material",
            set_={"quantity_per_unit": stmt.excluded.quantity_per_unit},
        )
    )
    await db.commit()


async def update_material_info(db: AsyncSession, material_id: int, data):
    res = await db.execute(select(Material).where(Material.id == material_id))
    mat = res.scalar_one_or_none()
    if not mat:
        raise HTTPException(status_code=404, detail="Матеріал не знайдено")

    mat.name = data.name
    mat.unit = data.unit
    # Only if the caller actually said something about it. See `MaterialUpdate`:
    # the modal on the plant today sends two fields, and treating a missing
    # `kind` as «clear it» would wipe the column on every ordinary rename.
    if "kind" in data.model_fields_set:
        mat.kind = data.kind
    await db.commit()
