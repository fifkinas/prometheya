from decimal import Decimal

from fastapi import BackgroundTasks, HTTPException
from sqlalchemy import update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select

from core.errors import InsufficientStockError, NotFoundError, ValidationError
from core.schemas import BatterySpecCreate, MaterialCreate, MaterialTxCreate
from database.models import BatterySpec, Material, MaterialTransaction, ProductionOrder, Worker
from services import catalog_media_service
from services.notification_prefs import filter_chat_ids
from services.telegram_service import send_warehouse_confirmation


async def get_all_materials(db: AsyncSession):
    """The shelf, with the «Ж-2» cache keys of each material's picture.

    Dicts and no longer ORM rows, and the shape on the wire is unchanged: what
    FastAPI's encoder made of a `Material` was these five columns, `current_stock`
    among them as a JSON NUMBER (test_schema_contract's
    `test_warehouse_quantities_stay_json_numbers` is what pins that, and it is
    still what happens — `float()` here is the same conversion the encoder was
    doing, made explicit). The sixth key is new.

    Two queries and not one per material. `media` carries sixteen hex characters
    per file and never a byte of one: this route is read by every warehouse
    screen, and the whole reason `catalog_media` is a table of its own is that a
    list like this one must not drag a connector's photograph across the wire
    a hundred times.
    """
    res = await db.execute(select(Material))
    materials = list(res.scalars().all())
    versions = await catalog_media_service.versions_for(
        db, "material", [material.id for material in materials]
    )
    return [
        {
            "id": material.id,
            "name": material.name,
            "unit": material.unit,
            "kind": material.kind,
            "current_stock": float(material.current_stock),
            "media": catalog_media_service.media_block(versions, material.id),
        }
        for material in materials
    ]


async def create_new_material(db: AsyncSession, data: MaterialCreate):
    res = await db.execute(select(Material).where(Material.name == data.name))
    if res.scalar_one_or_none():
        raise HTTPException(status_code=400, detail="Такий матеріал вже існує")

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
        current_stock=data.initial_stock,
    )
    db.add(new_mat)
    try:
        await db.commit()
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
            raise HTTPException(status_code=400, detail="Такий матеріал вже існує")
        raise
    await db.refresh(new_mat)
    return new_mat


def _constraint_of(error: IntegrityError) -> str:
    """Which constraint the database refused on, or the empty string.

    Same reading as `main.py`'s handler — psycopg puts the name in `diag`, and
    SQLAlchemy keeps the driver error on `.orig` — kept here rather than
    imported so a service does not depend on the application module.
    """
    return getattr(getattr(error.orig, "diag", None), "constraint_name", None) or ""


async def process_transaction(
    db: AsyncSession, data: MaterialTxCreate, background_tasks: BackgroundTasks
) -> Decimal:
    """
    Records one warehouse movement and returns the resulting stock.

    The arithmetic happens in the database, not in Python. It used to read
    current_stock into a variable, add to it and write the result back, which
    loses an update whenever two movements commit at the same time: both read
    100, one writes 90, the other writes 95, and five kilogrammes are gone from
    the shelf with two transaction rows saying otherwise.

    The "is there enough" test moved into the same statement for the same
    reason. Checked in Python it tested a number already stale by the time it
    committed, so both of two concurrent issues could pass it and still overdraw
    the shelf. `WHERE current_stock + :delta >= 0` is re-evaluated by PostgreSQL
    against the committed row after it waits for the other writer's lock, so
    exactly one of them wins and the loser is told why.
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

    # The sign is decided by the server from the operation type, not by the client.
    # The amount used to be added as-is, so an "issue" with a positive amount INCREASED the stock.
    delta = abs(data.amount) if data.tx_type == "IN" else -abs(data.amount)
    material_name, material_unit = mat.name, mat.unit

    updated = await db.execute(
        update(Material)
        .where(Material.id == data.material_id, Material.current_stock + delta >= 0)
        .values(current_stock=Material.current_stock + delta)
        .returning(Material.current_stock)
        # The new value is read from RETURNING, so there is nothing for the ORM
        # to synchronise. Left on 'auto' it tries to evaluate `current_stock +
        # delta` against the objects already in the session, which fails
        # outright when one of them was built in Python with a float.
        .execution_options(synchronize_session=False)
    )
    new_stock = updated.scalar_one_or_none()

    if new_stock is None:
        # No row matched. The row exists -- it was read two statements ago -- so
        # the only condition that can have failed is the balance one. Nothing has
        # been written and the transaction is healthy, so there is nothing to
        # roll back; re-read instead, and quote the stock as it actually stands
        # rather than the value this request happened to see first.
        current = (
            await db.execute(select(Material.current_stock).where(Material.id == data.material_id))
        ).scalar_one_or_none() or Decimal(0)
        raise InsufficientStockError(
            f"Недостатньо на складі: залишок {current:.2f} {material_unit}, потрібно {abs(delta):.2f}"
        )

    tx = MaterialTransaction(
        material_id=data.material_id,
        amount=delta,
        tx_type=data.tx_type,
        comment=data.comment,
        order_id=data.order_id,
    )
    db.add(tx)
    try:
        await db.commit()
        await db.refresh(tx)
    except Exception:
        await db.rollback()
        raise

    if data.tx_type == "OUT" and data.target_foreman_id:
        f_res = await db.execute(select(Worker).where(Worker.id == data.target_foreman_id))
        foreman = f_res.scalar_one_or_none()
        # «К-N17»: the prompt is addressed to one person, so their own
        # preference is the whole audience question here.
        if (
            foreman
            and foreman.tg_chat_id
            and await filter_chat_ids(db, "warehouse_confirm", {foreman.tg_chat_id})
        ):
            background_tasks.add_task(
                send_warehouse_confirmation,
                foreman.tg_chat_id,
                tx.id,
                material_name,
                abs(data.amount),
            )

    # From RETURNING, not from the ORM object: `mat` was loaded before the UPDATE
    # and its current_stock is one version behind whatever the database now holds.
    return new_stock


async def get_all_specs(db: AsyncSession) -> list[dict]:
    # One join instead of a separate query per material for each bill of material:
    # the list of bills is opened in the warehouse panel, and at 50 items that was
    # 51 round trips to the database.
    res = await db.execute(
        select(BatterySpec, Material)
        .outerjoin(Material, BatterySpec.material_id == Material.id)
        .order_by(BatterySpec.battery_name)
    )
    return [
        {
            "id": spec.id,
            "battery_name": spec.battery_name,
            "material_name": mat.name if mat else "Видалений матеріал",
            "unit": mat.unit if mat else "",
            "quantity_per_unit": spec.quantity_per_unit,
        }
        for spec, mat in res.all()
    ]


async def create_or_update_spec(db: AsyncSession, data: BatterySpecCreate):
    """
    One line of a battery's bill of materials, inserted or updated.

    A single statement rather than "look, then insert or update". Two of those
    racing left two rows for the same pair, and _consumption_for_output sums per
    row -- so the duplicate silently doubled the material charged against every
    shift building that battery, with nothing anywhere reporting an error.
    """
    stmt = pg_insert(BatterySpec).values(
        battery_name=data.battery_name,
        material_id=data.material_id,
        quantity_per_unit=data.quantity_per_unit,
    )
    await db.execute(
        stmt.on_conflict_do_update(
            constraint="uq_battery_specs_name_material",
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
