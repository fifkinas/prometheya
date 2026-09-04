"""The battery catalogue: what a card says, and what its label prints.

A card carries a name, a daily norm, a weight, whether it is still in use, how
many fit in a box, and a list of label lines the director invents («Ємність»,
«Напруга»…). An empty value means the line is not printed — that is
«з елементами / без елементів» with no second setting to keep in sync.
"""

from fastapi import HTTPException
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from database.models import (
    AdminActionLog,
    BatteryConfig,
    BatteryLabelLine,
    BatterySpec,
    WeightUnit,
    Worker,
)


def _battery_dict(bat: BatteryConfig, lines: list[BatteryLabelLine]) -> dict:
    return {
        "id": bat.id,
        "name": bat.name,
        "norm": bat.norm,
        "weight": bat.weight,
        "weight_unit": bat.weight_unit,
        "is_active": bat.is_active,
        "units_per_box": bat.units_per_box,
        "label_lines": [{"label": ln.label, "value": ln.value} for ln in lines],
    }


async def list_weight_units(db: AsyncSession) -> list[dict]:
    """The units a weight may be given in, for the selector beside the number.

    Retired ones are left out for the same reason retired battery cards are: the
    screen is filling a card in, and a unit the plant stopped using is a wrong
    sticker waiting in a dropdown. Cards already carrying it keep printing it —
    the FK on `battery_configs.weight_unit` is what guarantees that, not this.
    """
    res = await db.execute(
        select(WeightUnit).where(WeightUnit.is_active.isnot(False)).order_by(WeightUnit.id)
    )
    return [{"id": unit.id, "code": unit.code} for unit in res.scalars().all()]


async def create_weight_unit(db: AsyncSession, code: str, director: Worker) -> dict:
    """Add a unit from inside the battery card, without leaving it.

    The owner asked for «или добавить свое новое» (04.09.2026) next to the
    chooser, so this is deliberately not behind a separate dictionary screen:
    the moment somebody needs a unit is the moment they are typing a weight.

    A retired unit typed again is revived rather than refused. The alternative
    is telling a director that a unit «already exists» while it is nowhere in
    the list they are looking at.
    """
    cleaned = code.strip()
    existing = (
        await db.execute(select(WeightUnit).where(WeightUnit.code == cleaned))
    ).scalar_one_or_none()
    if existing:
        if existing.is_active:
            raise HTTPException(status_code=400, detail=f"Одиниця «{cleaned}» вже є у списку")
        existing.is_active = True
        unit = existing
    else:
        unit = WeightUnit(code=cleaned, is_active=True)
        db.add(unit)

    db.add(
        AdminActionLog(
            admin_name=director.full_name,
            action_type="Створення",
            description=f"Додав одиницю виміру ваги «{cleaned}»",
        )
    )
    try:
        await db.commit()
        await db.refresh(unit)
    except Exception:
        await db.rollback()
        raise
    return {"id": unit.id, "code": unit.code}


async def _replace_label_lines(db: AsyncSession, battery_id: int, payload_lines) -> None:
    """Rewrite one battery's label lines from the list the screen sent.

    Wholesale, and flushed between the delete and the inserts: the rows carry
    uq(battery_id, position), so a reorder that reuses a position would collide
    with the row still holding it if both statements reached the database in one
    flush. Replacing also makes «I deleted the third line» expressible at all —
    a per-row PATCH would need a separate delete call the screen has no reason
    to make.
    """
    await db.execute(delete(BatteryLabelLine).where(BatteryLabelLine.battery_id == battery_id))
    await db.flush()
    for position, line in enumerate(payload_lines, start=1):
        db.add(
            BatteryLabelLine(
                battery_id=battery_id,
                position=position,
                label=line.label.strip(),
                value=line.value.strip(),
            )
        )


async def list_battery_configs(db: AsyncSession) -> list[dict]:
    res = await db.execute(select(BatteryConfig).order_by(BatteryConfig.name))
    batteries = list(res.scalars().all())

    # One query for every battery's lines rather than one per battery: the print
    # screen loads this list on open, and the catalogue is not small.
    grouped: dict[int, list[BatteryLabelLine]] = {}
    if batteries:
        lines = await db.execute(
            select(BatteryLabelLine)
            .where(BatteryLabelLine.battery_id.in_([b.id for b in batteries]))
            .order_by(BatteryLabelLine.battery_id, BatteryLabelLine.position)
        )
        for line in lines.scalars().all():
            grouped.setdefault(line.battery_id, []).append(line)

    return [_battery_dict(b, grouped.get(b.id, [])) for b in batteries]


async def create_battery_config(db: AsyncSession, data, director: Worker) -> dict:
    exists = await db.execute(select(BatteryConfig).where(BatteryConfig.name == data.name))
    if exists.scalar_one_or_none():
        raise HTTPException(status_code=400, detail=f"Батарея «{data.name}» вже існує")

    bat = BatteryConfig(
        name=data.name,
        norm=data.norm,
        weight=data.weight,
        # Cleared together with the number: ck_battery_configs_weight_unit lets
        # a unit stand alone, but a unit with nothing to measure is a leftover
        # that the next person to fill the weight in would silently inherit.
        weight_unit=data.weight_unit if data.weight else None,
        is_active=data.is_active,
        units_per_box=data.units_per_box,
    )
    db.add(bat)
    # The lines need the battery's id, which only exists after a flush.
    await db.flush()
    await _replace_label_lines(db, bat.id, data.label_lines)

    db.add(
        AdminActionLog(
            admin_name=director.full_name,
            action_type="Створення",
            description=f"Додав батарею «{data.name}» (норма {data.norm} шт.)",
        )
    )
    try:
        await db.commit()
        await db.refresh(bat)
    except Exception:
        await db.rollback()
        raise
    return _battery_dict(bat, await _read_label_lines(db, bat.id))


async def _read_label_lines(db: AsyncSession, battery_id: int) -> list[BatteryLabelLine]:
    res = await db.execute(
        select(BatteryLabelLine)
        .where(BatteryLabelLine.battery_id == battery_id)
        .order_by(BatteryLabelLine.position)
    )
    return list(res.scalars().all())


async def update_battery_config(db: AsyncSession, battery_id: int, data, director: Worker) -> None:
    res = await db.execute(select(BatteryConfig).where(BatteryConfig.id == battery_id))
    bat = res.scalar_one_or_none()
    if not bat:
        raise HTTPException(status_code=404, detail="Батарею не знайдено")

    clash = await db.execute(
        select(BatteryConfig).where(BatteryConfig.name == data.name, BatteryConfig.id != battery_id)
    )
    if clash.scalar_one_or_none():
        raise HTTPException(status_code=400, detail=f"Назва «{data.name}» вже зайнята")

    bat.name = data.name
    bat.norm = data.norm
    bat.weight = data.weight
    bat.weight_unit = data.weight_unit if data.weight else None
    bat.is_active = data.is_active
    bat.units_per_box = data.units_per_box
    await _replace_label_lines(db, battery_id, data.label_lines)

    box_note = (
        f", у коробці {data.units_per_box} шт."
        if data.units_per_box
        else ", кількість у коробці не вказана"
    )
    db.add(
        AdminActionLog(
            admin_name=director.full_name,
            action_type="Редагування",
            description=f"Змінив батарею «{bat.name}» (норма {data.norm} шт., "
            f"активна={data.is_active}{box_note}, рядків на наклейці: {len(data.label_lines)})",
        )
    )
    try:
        await db.commit()
    except Exception:
        await db.rollback()
        raise


async def delete_battery_config(db: AsyncSession, battery_id: int, director: Worker) -> dict:
    """Remove a battery card outright — «а удалить ее не могу? А?» (owner).

    The card already had an on/off switch («Активна/Архів»), which is the right
    answer for a model the plant has simply stopped building. What it is not is
    a delete, and a catalogue that only ever grows is a dropdown a foreman has
    to read past every shift.

    **Past output is not touched, and cannot be.** `work_logs.battery_name` is
    a string with no foreign key behind it (models.py), so shifts already
    recorded keep the name they were recorded under, and payroll for them is
    unchanged. That is what makes deleting safe here.

    **The warehouse specification goes with it.** `battery_specs` rows are
    keyed by the same name string, so leaving them would leave a material
    write-off rule attached to a battery nothing can show — reachable by
    `_consumption_for_output` and invisible on every screen. Orphan rules are
    exactly the class of defect this repository keeps records about.

    Returns what was removed, so the confirmation the director already accepted
    can be checked against what actually happened.
    """
    res = await db.execute(select(BatteryConfig).where(BatteryConfig.id == battery_id))
    bat = res.scalar_one_or_none()
    if not bat:
        raise HTTPException(status_code=404, detail="Батарею не знайдено")

    name = str(bat.name)

    lines = await db.execute(
        select(func.count(BatteryLabelLine.id)).where(BatteryLabelLine.battery_id == battery_id)
    )
    line_count = int(lines.scalar_one() or 0)

    specs = await db.execute(
        select(func.count(BatterySpec.id)).where(BatterySpec.battery_name == name)
    )
    spec_count = int(specs.scalar_one() or 0)

    # The label lines ride the relationship's delete-orphan cascade; the
    # specification is keyed by name and has to be named explicitly.
    await db.execute(delete(BatterySpec).where(BatterySpec.battery_name == name))
    await db.delete(bat)

    db.add(
        AdminActionLog(
            admin_name=director.full_name,
            action_type="Видалення",
            description=f"Видалив батарею «{name}» (рядків наклейки: {line_count}, "
            f"позицій у складській специфікації: {spec_count}). "
            f"Виробіток за минулі зміни збережено.",
        )
    )
    try:
        await db.commit()
    except Exception:
        await db.rollback()
        raise
    return {"name": name, "label_lines": line_count, "specs": spec_count}
