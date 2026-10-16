"""The battery catalogue: what a card says, and what its label prints.

A card carries a name, a daily norm, a weight, whether it is still in use, how
many fit in a box, and a list of label lines the director invents («Ємність»,
«Напруга»…). An empty value means the line is not printed — that is
«з елементами / без елементів» with no second setting to keep in sync.

Since «Ж-1» the name is also five facts. `PRO-6S3P-21700-EVE50E-01` says six
groups in series, three cells in parallel, the 21700 form factor, the cell
`EVE50E` and revision 01, and this module is where those parts are derived —
from the name, by the server, on every write, never from the browser. Three
rules run through everything below and are worth reading before changing any
of it:

- **The article is immutable in the card** (owner, 05.09.2026). A different
  part is a new revision, which is a new card; a typo is `rename_battery_config`,
  which repoints the bill of material, records the old name and says out loud
  that past output stays under it.
- **The name and its parts are written together**, by `_apply_article` and
  nowhere else, because `ck_battery_configs_article_parts` refuses a row in
  which they disagree.
- **Components and bonuses are replaced wholesale**, like the label lines: a
  line left out of the list is a line deleted, and there is no second meaning
  for an omitted row anywhere on this card.
"""

from fastapi import HTTPException
from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from core.battery_article import SPEC_TITLE_MAX, parse, title_fits
from core.errors import ValidationError
from database.models import (
    AdminActionLog,
    BatteryCell,
    BatteryConfig,
    BatteryLabelLine,
    BatteryRename,
    BatteryRoleBonus,
    BatterySpec,
    Instruction,
    Material,
    WeightUnit,
    Worker,
    WorkLog,
)
from services import catalog_media_service


def _battery_dict(
    bat: BatteryConfig,
    lines: list[BatteryLabelLine],
    media: dict[str, str | None] | None = None,
) -> dict:
    return {
        "id": bat.id,
        "name": bat.name,
        "norm": bat.norm,
        "norm_weld": bat.norm_weld,
        "norm_assemble": bat.norm_assemble,
        "norm_test": bat.norm_test,
        "weight": bat.weight,
        "weight_gross": bat.weight_gross,
        "weight_box": bat.weight_box,
        "weight_unit": bat.weight_unit,
        "is_active": bat.is_active,
        "units_per_box": bat.units_per_box,
        # The article in parts. All five NULL together means the card was named
        # by hand and does not follow the scheme -- the panel says so instead of
        # drawing a builder over five empty fields.
        "cells_series": bat.cells_series,
        "cells_parallel": bat.cells_parallel,
        "form_factor": bat.form_factor,
        "cell_code": bat.cell_code,
        "revision": bat.revision,
        "display_name": bat.display_name,
        "modification": bat.modification,
        "options": bat.options,
        "geometry": bat.geometry,
        "cell_layout": bat.cell_layout,
        "video_url": bat.video_url,
        # Millimetres, as stored. The panel divides by ten and the importer
        # multiplies -- one unit crosses the wire, and «7,5 см» is 75 with
        # nothing to round.
        "wire_length_mm": bat.wire_length_mm,
        "balancer_length_mm": bat.balancer_length_mm,
        "weld_strip": bat.weld_strip,
        # «Р-19»: the sticker the print tab offers first; None = not chosen.
        "preferred_label_kind": bat.preferred_label_kind,
        "label_lines": [{"label": ln.label, "value": ln.value} for ln in lines],
        # Cache keys, never bytes («Ж-2»). Sixteen hex characters of each
        # file's own digest, which the panel appends as `?v=` to the URL it
        # draws the picture from; None means there is no such file on this
        # card and the panel shows the article instead of a broken frame. The
        # whole reason `catalog_media` is a table of its own is that this list
        # runs on the print screen and on every foreman's battery picker, and
        # the optimised model is 4.6 MB per card.
        "media": media or {"photo": None, "model3d": None, "model3d_thumb": None},
    }


def _card_spec_rows(bat: BatteryConfig):
    """Which `battery_specs` rows belong to this card — by id OR by name.

    The id is the join key from «Ж-1» on and the name is what was there before it,
    and both have to be read for as long as `battery_name` exists («Ж-4» drops it).
    A row can carry the name and no id in exactly one way: the warehouse screen
    writes a bill-of-material line for a battery whose card does not exist yet,
    and somebody creates that card afterwards. Read by id alone, such a row is
    invisible in the card editor and still collides with the insert when the
    same material is added there — an orphan write-off rule reachable by
    `_consumption_for_output` and shown on no screen, which is the defect class
    `delete_battery_config` was written for.
    """
    return or_(BatterySpec.battery_id == bat.id, BatterySpec.battery_name == bat.name)


async def _apply_article(bat: BatteryConfig, name: str, db: AsyncSession) -> None:
    """Write the article onto the card: the name, and the five parts it spells.

    The name is written HERE and nowhere else, and that is not tidiness.
    `ck_battery_configs_article_parts` is evaluated per row, so a flush that
    carried a new name beside the parts of the old one is refused by the
    database in the middle of a rename — with a sentence about article parts,
    at the far end of an operation nobody would connect to it. One function
    writes both halves of the fact, so they cannot get out of step.

    Five NULLs is a legal and meaningful answer: the card was named by hand,
    or it names a cell the directory has never heard of. Such a card prints,
    counts and pays exactly as it always did; what it does not do is offer the
    label lines the constructor derives from a cell's electrical values.
    """
    # A14, the deploy window. Between the backend push and the frontend one, a
    # browser nobody has refreshed still PUTs a card in yesterday's shape — no
    # parts in the payload, because that field did not exist when the tab was
    # opened. The parts are therefore derived here, from the name, by the same
    # rule the migration used on the twelve cards that were already in the
    # plant, so a stale tab saves a card that comes out correctly linked and
    # un-links nothing that was linked before it.
    #
    # `parse()` and never `resolve()`: what is STORED is canonical or it has no
    # parts at all. `resolve()` reads «-001» off a shop-floor sheet onto the
    # card that already exists (`core/battery_article.py`), and letting it write
    # would mean two spellings of one article both claiming the same five parts.
    parts = parse(name)
    cell = None
    if parts is not None:
        found = await db.execute(select(BatteryCell).where(BatteryCell.code == parts.cell_code))
        cell = found.scalar_one_or_none()

    if parts is not None and cell is not None and cell.form_factor != parts.form_factor:
        raise ValidationError(
            f"Форм-фактор {parts.form_factor} в артикулі не збігається з елементом {cell.code} ({cell.form_factor}). Виправте форм-фактор елемента в довіднику або створіть ревізію на іншому елементі"
        )

    bat.name = name
    if parts is None or cell is None:
        bat.cells_series = None
        bat.cells_parallel = None
        bat.form_factor = None
        bat.cell_code = None
        bat.revision = None
        return

    bat.cells_series = parts.cells_series
    bat.cells_parallel = parts.cells_parallel
    bat.form_factor = parts.form_factor
    bat.cell_code = parts.cell_code
    bat.revision = parts.revision


def _refuse_a_name_the_label_cannot_hold(name: str) -> None:
    """The 27-character limit, on every path that writes a name.

    It used to be arithmetic: S and P at two digits, a five-digit form factor
    and a seven-character cell code composed at most 27 characters, so the parts
    CHECKs bounded a composed article by themselves. The form factor widened to
    `[A-Z0-9]{3,8}` on 05.09.2026 for the prismatic band, and the worst case a
    legal composition can now produce is 30. So the check is here, in front of
    the composed article as well as the typed one, and the builder shows the
    same count beside the article before anybody presses save.
    """
    if title_fits(name):
        return
    # A card may be named by hand and never parse as an article («Р-3»,
    # 24.09.2026) — calling that name «артикул» in the refusal sends the person
    # looking for a cell code and a form factor that the name does not have.
    if parse(name) is None:
        raise ValidationError(
            f"Назва «{name}» має {len(name)} символів, а на велику наклейку 58×40 вміщується {SPEC_TITLE_MAX}. Скоротіть назву"
        )
    raise ValidationError(
        f"Артикул «{name}» має {len(name)} символів, а на велику наклейку 58×40 вміщується {SPEC_TITLE_MAX}. Скоротіть артикул — наприклад, код елемента або форм-фактор"
    )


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
    media: dict[int, dict[str, str | None]] = {}
    if batteries:
        battery_ids = [b.id for b in batteries]
        lines = await db.execute(
            select(BatteryLabelLine)
            .where(BatteryLabelLine.battery_id.in_(battery_ids))
            .order_by(BatteryLabelLine.battery_id, BatteryLabelLine.position)
        )
        for line in lines.scalars().all():
            grouped.setdefault(line.battery_id, []).append(line)
        # A THIRD query, and it is a third query on purpose («Ж-2»). The rule
        # this list is held to is "not one query per battery", and that is what
        # the two above are about; the alternative here was three correlated
        # subqueries hung off the first SELECT, which reads worse and measures
        # the same. What must never happen is fetching the files — this reads
        # `sha256` and `thumb_sha256` and nothing else, so a card's 4.6 MB
        # model stays where it is.
        media = await catalog_media_service.versions_for(db, "battery", battery_ids)

    return [
        _battery_dict(b, grouped.get(b.id, []), catalog_media_service.media_block(media, b.id))
        for b in batteries
    ]


def _weight_unit_for(data) -> str | None:
    """The unit, kept only while there is a weight for it to measure.

    One unit serves all three weights (`ck_battery_configs_weight_unit`), so it
    is cleared only when net, gross and box are all empty. A unit left standing
    alone is a leftover the next person to fill a weight in would inherit
    silently — and a wrong unit on a sticker is the «кг кг» month again.
    """
    unit: str | None = data.weight_unit
    return unit if (data.weight or data.weight_gross or data.weight_box) else None


# How the journal names the sticker a card prints first («Р-19»). The sizes
# are the rolls', so a reader of the log knows which machine that means.
_STICKER_NOTES = {
    "battery_small": "наклейка мала 65×20",
    "battery_spec": "наклейка велика 58×40",
}


def _sticker_note(kind: str | None) -> str:
    return _STICKER_NOTES.get(kind or "", "наклейка не задана")


def _weld_note(norm_weld: int | None) -> str:
    """«норма зварювання 90 шт.», or that nobody has timed it.

    NULL is not zero and not one. `norm` reads 1 on every live card because
    that is what the form shipped with, and the owner's own measured figures
    are nothing like it, so a journal line that printed a number for an unset
    welding norm would be inventing a measurement in the plant's own record.
    """
    return f"норма зварювання {norm_weld} шт." if norm_weld else "норма зварювання не задана"


def _stage_norms_note(norm_assemble: int | None, norm_test: int | None) -> str:
    """The assembly and testing norms for the journal line, under `_weld_note`'s rule."""
    assemble = (
        f"норма збирання {norm_assemble} шт." if norm_assemble else "норма збирання не задана"
    )
    test = f"норма ВТК {norm_test} шт." if norm_test else "норма ВТК не задана"
    return f"{assemble}, {test}"


async def _load_card(db: AsyncSession, battery_id: int) -> BatteryConfig:
    res = await db.execute(select(BatteryConfig).where(BatteryConfig.id == battery_id))
    bat = res.scalar_one_or_none()
    if not bat:
        raise HTTPException(status_code=404, detail="Батарею не знайдено")
    return bat


async def create_battery_config(db: AsyncSession, data, director: Worker) -> dict:
    _refuse_a_name_the_label_cannot_hold(data.name)

    exists = await db.execute(select(BatteryConfig).where(BatteryConfig.name == data.name))
    if exists.scalar_one_or_none():
        raise HTTPException(status_code=400, detail=f"Батарея «{data.name}» вже існує")

    bat = BatteryConfig(
        norm=data.norm,
        norm_weld=data.norm_weld,
        norm_assemble=data.norm_assemble,
        norm_test=data.norm_test,
        weight=data.weight,
        weight_gross=data.weight_gross,
        weight_box=data.weight_box,
        weight_unit=_weight_unit_for(data),
        is_active=data.is_active,
        units_per_box=data.units_per_box,
        display_name=data.display_name,
        modification=data.modification,
        options=data.options,
        geometry=data.geometry,
        cell_layout=data.cell_layout,
        video_url=data.video_url,
        wire_length_mm=data.wire_length_mm,
        balancer_length_mm=data.balancer_length_mm,
        weld_strip=data.weld_strip,
        preferred_label_kind=data.preferred_label_kind,
    )
    # Before the row is added to the session, so a form factor that contradicts
    # the cell is refused with a sentence instead of leaving a half-built card
    # for the request's rollback to clean up.
    await _apply_article(bat, data.name, db)
    db.add(bat)
    # The lines need the battery's id, which only exists after a flush.
    await db.flush()
    await _replace_label_lines(db, bat.id, data.label_lines)

    if bat.cell_code:
        identity = f"елемент {bat.cell_code}, {bat.cells_series}S{bat.cells_parallel}P, ревізія {bat.revision:02d}"
    else:
        identity = "артикул введено вручну"
    db.add(
        AdminActionLog(
            admin_name=director.full_name,
            action_type="Створення",
            description=f"Додав батарею «{data.name}» ({identity}; норма паяння {data.norm} шт., {_weld_note(data.norm_weld)}, {_stage_norms_note(data.norm_assemble, data.norm_test)}, {_sticker_note(data.preferred_label_kind)})",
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
    bat = await _load_card(db, battery_id)

    # The article is the card's identity and does not change inside it (owner,
    # 05.09.2026): every work log, print row and report joins output by that
    # string, so an edit that quietly rewrote it would split one product's
    # history in two with nothing recording that it had happened. There is no
    # name clash to check for below any more — the only name this card can be
    # saved under is the one it already has.
    #
    # `code` travels beside the sentence so the panel can offer the two ways
    # out by name instead of matching Ukrainian text (core/errors.py).
    if data.name != bat.name:
        raise ValidationError(
            "Артикул не змінюється в картці. Помилку виправляє «Перейменувати», варіант створює «Нова ревізія»",
            code="article_immutable",
        )

    bat.norm = data.norm
    bat.norm_weld = data.norm_weld
    bat.norm_assemble = data.norm_assemble
    bat.norm_test = data.norm_test
    bat.weight = data.weight
    bat.weight_gross = data.weight_gross
    bat.weight_box = data.weight_box
    bat.weight_unit = _weight_unit_for(data)
    bat.is_active = data.is_active
    bat.units_per_box = data.units_per_box
    bat.display_name = data.display_name
    bat.modification = data.modification
    bat.options = data.options
    bat.geometry = data.geometry
    bat.cell_layout = data.cell_layout
    bat.video_url = data.video_url
    bat.wire_length_mm = data.wire_length_mm
    bat.balancer_length_mm = data.balancer_length_mm
    bat.weld_strip = data.weld_strip
    bat.preferred_label_kind = data.preferred_label_kind
    # Re-derived even though the name cannot have moved: a card named by hand
    # before its cell existed in the directory becomes structured on its next
    # save, without anybody being told to retype anything.
    await _apply_article(bat, bat.name, db)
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
            description=f"Змінив батарею «{bat.name}» (норма паяння {data.norm} шт., {_weld_note(data.norm_weld)}, {_stage_norms_note(data.norm_assemble, data.norm_test)}, активна={data.is_active}{box_note}, рядків на наклейці: {len(data.label_lines)}, {_sticker_note(data.preferred_label_kind)})",
        )
    )
    try:
        await db.commit()
    except Exception:
        await db.rollback()
        raise


async def _read_components(db: AsyncSession, bat: BatteryConfig) -> list[dict]:
    """This card's bill of material, with the shelf each line points at.

    One join rather than a query per line, the shape `get_all_specs` already
    uses. `kind` comes along because the editor groups the picker by it and a
    line whose kind is NULL is «вид не вказано», not a line without a material.
    """
    res = await db.execute(
        select(BatterySpec, Material)
        .outerjoin(Material, BatterySpec.material_id == Material.id)
        .where(_card_spec_rows(bat))
        .order_by(Material.name)
    )
    return [
        {
            "material_id": spec.material_id,
            "material_name": mat.name if mat else "Видалений матеріал",
            "unit": mat.unit if mat else "",
            "kind": mat.kind if mat else None,
            "quantity_per_unit": spec.quantity_per_unit,
        }
        for spec, mat in res.all()
    ]


async def _read_bonuses(db: AsyncSession, battery_id: int) -> list[dict]:
    res = await db.execute(
        select(BatteryRoleBonus)
        .where(BatteryRoleBonus.battery_id == battery_id)
        .order_by(BatteryRoleBonus.specialization_code)
    )
    return [
        {"specialization_code": row.specialization_code, "bonus_kopecks": row.bonus_kopecks}
        for row in res.scalars().all()
    ]


async def replace_components(
    db: AsyncSession, battery_id: int, components, director: Worker
) -> list[dict]:
    """Rewrite this card's bill of material from the list the editor sent.

    Full replacement, like the label lines and for the same reason: the card is
    edited as one thing, and «I deleted the connector» has to be expressible
    without a second call the screen has no reason to make. A line left out of
    the list is a line deleted, and nothing else about the card is touched —
    which is why components stopped being part of the card's own PUT (A1). One
    payload with two omission semantics is unreadable from the client side.

    **Nothing is deducted from the warehouse by any of this yet.** The rows are
    stored and shown; the per-warehouse write-off is «Ж-4», and the editor says so
    in as many words rather than letting a director assume the stock is moving.
    """
    bat = await _load_card(db, battery_id)

    material_ids = [line.material_id for line in components]
    if len(set(material_ids)) != len(material_ids):
        raise ValidationError(
            "Один і той самий матеріал названо в списку двічі — залиште один рядок із потрібною кількістю"
        )

    # Wider than the read on purpose: the delete also takes a line the
    # warehouse screen typed under this card's name before the card existed
    # (see `_card_spec_rows`). Flushed before the inserts so the deleted rows
    # have released uq(battery_name, material_id) by the time the new ones
    # claim it.
    await db.execute(delete(BatterySpec).where(_card_spec_rows(bat)))
    await db.flush()
    for line in components:
        db.add(
            BatterySpec(
                battery_id=bat.id,
                # Both columns, on every write, until «Ж-4» drops the name: the
                # warehouse still reads its bills of material by the string.
                battery_name=bat.name,
                material_id=line.material_id,
                quantity_per_unit=line.quantity_per_unit,
            )
        )

    db.add(
        AdminActionLog(
            admin_name=director.full_name,
            action_type="Редагування",
            description=f"Змінив комплектуючі батареї «{bat.name}» (позицій: {len(components)})",
        )
    )
    try:
        await db.commit()
    except Exception:
        await db.rollback()
        raise
    return await _read_components(db, bat)


async def replace_bonuses(
    db: AsyncSession, battery_id: int, bonuses, director: Worker
) -> list[dict]:
    """Rewrite what each post earns per unit above the norm on this battery.

    Full replacement, the same contract as the components above.

    **Nothing computes with these rows yet** — the payroll that reads them is
    «З-7». They are stored, shown on the card and journalled, and the editor says
    that plainly, because a field that looks like it changes pay and does not is
    worse than no field at all.
    """
    bat = await _load_card(db, battery_id)

    posts = [line.specialization_code for line in bonuses]
    if len(set(posts)) != len(posts):
        raise ValidationError(
            "Одну й ту саму посаду названо в списку двічі — залиште один рядок із потрібною надбавкою"
        )

    await db.execute(delete(BatteryRoleBonus).where(BatteryRoleBonus.battery_id == bat.id))
    await db.flush()
    for line in bonuses:
        db.add(
            BatteryRoleBonus(
                battery_id=bat.id,
                specialization_code=line.specialization_code,
                bonus_kopecks=line.bonus_kopecks,
            )
        )

    db.add(
        AdminActionLog(
            admin_name=director.full_name,
            action_type="Редагування",
            description=f"Змінив надбавки батареї «{bat.name}» (посад: {len(bonuses)})",
        )
    )
    try:
        await db.commit()
    except Exception:
        await db.rollback()
        raise
    return await _read_bonuses(db, bat.id)


async def _battery_usage(db: AsyncSession, bat: BatteryConfig) -> dict:
    """What already refers to this card, in the four numbers the dialogs quote.

    Read before anything is written, and read for the rename and the delete
    alike: both ask a director to accept a consequence, and a confirmation that
    does not quote the real figures is a confirmation nobody reads twice.

    Output is counted by NAME, which is the only key `work_logs` has ever had
    (`work_logs.battery_name` is a string with no foreign key behind it), and
    in shifts rather than in rows — «виробіток за 12 змін» is what the person
    deciding recognises. The units beside it include scrap, because both were
    recorded under this name and the rename leaves both where they are.
    """
    output = (
        await db.execute(
            select(
                func.count(func.distinct(WorkLog.shift_id)),
                func.coalesce(func.sum(WorkLog.amount), 0),
            ).where(WorkLog.battery_name == bat.name)
        )
    ).one()
    specs = (
        await db.execute(select(func.count(BatterySpec.id)).where(_card_spec_rows(bat)))
    ).scalar_one()
    lines = (
        await db.execute(
            select(func.count(BatteryLabelLine.id)).where(BatteryLabelLine.battery_id == bat.id)
        )
    ).scalar_one()
    return {
        "work_log_shifts": int(output[0] or 0),
        "work_log_units": int(output[1] or 0),
        "specs": int(specs or 0),
        "label_lines": int(lines or 0),
    }


async def get_battery_details(db: AsyncSession, battery_id: int) -> dict:
    """Everything the card editor needs that the catalogue list does not carry.

    One route rather than three: the modal opens on a card and needs its bill
    of material, its bonuses, what it used to be called and what already refers
    to it, and four round trips on open is what made the print screen slow
    before `list_battery_configs` was rewritten into two queries.

    `renames` is newest first: what the editor prints above the article is
    «Раніше: …», and the name immediately before this one is the answer to that.
    """
    bat = await _load_card(db, battery_id)
    renames = await db.execute(
        select(BatteryRename)
        .where(BatteryRename.battery_id == battery_id)
        .order_by(BatteryRename.renamed_at.desc(), BatteryRename.id.desc())
    )
    return {
        "components": await _read_components(db, bat),
        "bonuses": await _read_bonuses(db, battery_id),
        "renames": [
            {
                "old_name": row.old_name,
                "new_name": row.new_name,
                "renamed_at": row.renamed_at,
                "renamed_by_name": row.renamed_by_name,
            }
            for row in renames.scalars().all()
        ],
        "usage": await _battery_usage(db, bat),
    }


async def rename_battery_config(
    db: AsyncSession,
    battery_id: int,
    new_name: str,
    confirm_name: str | None,
    director: Worker,
) -> dict:
    """Correct a typo in an article, and say out loud what that costs.

    The article is immutable in the card, so this is the one door out of that
    rule and it is behind its own right (`manage_battery_articles`): a free-text
    article is a join key for every report, so the right to type one is narrower
    than the right to edit a card.

    **`work_logs` is not touched, and that is the whole point.** Output already
    recorded stays under the old name — it is what the foreman submitted and
    what payroll was computed from, and rewriting it would silently restate the
    plant's own history. The reports therefore legitimately carry two names for
    one product for a while; `battery_renames` is the row that can say they are
    the same product, and the sentence in the journal says so in Ukrainian.

    What does move: the card's name and its parts (together —
    `ck_battery_configs_article_parts`), and the bill of material, which is
    keyed by the card and describes what goes into the next one built.

    The retype is demanded only when there is output to lose. Making somebody
    copy 24 characters to fix a typo on a card nothing was ever built under is
    heavier than the typo, and a confirmation people learn to click through is
    not a confirmation (A12).
    """
    bat = await _load_card(db, battery_id)
    old_name = str(bat.name)

    # First, before anything is decided: the dialog quoted these numbers to the
    # director and the refusal below is chosen by them.
    usage = await _battery_usage(db, bat)

    if new_name == old_name:
        raise ValidationError(
            "Новий артикул збігається з поточним. Щоб перейменувати картку, введіть інший артикул"
        )
    # Stripped, because a trailing space out of a copy-paste is not a different
    # article and refusing it would only teach the director to distrust the field.
    if usage["work_log_shifts"] > 0 and (confirm_name or "").strip() != old_name:
        raise ValidationError(
            "Щоб перейменувати картку з виробітком, введіть поточний артикул повністю"
        )
    _refuse_a_name_the_label_cannot_hold(new_name)

    clash = await db.execute(
        select(BatteryConfig).where(BatteryConfig.name == new_name, BatteryConfig.id != battery_id)
    )
    if clash.scalar_one_or_none():
        # The same answer the create path gives for the same condition; the
        # unique index behind `name` covers the race with its own sentence.
        raise HTTPException(status_code=400, detail=f"Батарея «{new_name}» вже існує")

    # One transaction from here down. A card renamed with its specification
    # left pointing at the old string is a battery whose materials nothing can
    # find, and there is no screen on which that state would be visible.
    #
    # The predicate is built BEFORE the card moves: `_card_spec_rows` binds the
    # name as it reads right now, and `_apply_article` is about to replace it.
    # It is the same set of rows `usage` counted and the editor listed, so the
    # figure in the journal below is the number of lines that actually moved.
    # A line carrying the name and no id (see `_card_spec_rows`) moves with the
    # rest and keeps its NULL: taking the name away and leaving it behind would
    # strand it under a name no card carries any more, and linking it here
    # would be this transaction inventing a fact about the warehouse.
    spec_rows = _card_spec_rows(bat)
    await _apply_article(bat, new_name, db)
    await db.execute(update(BatterySpec).where(spec_rows).values(battery_name=new_name))
    db.add(
        BatteryRename(
            battery_id=battery_id,
            old_name=old_name,
            new_name=new_name,
            renamed_by_id=director.id,
            renamed_by_name=director.full_name,
        )
    )
    db.add(
        AdminActionLog(
            admin_name=director.full_name,
            action_type="Перейменування",
            description=f"Перейменував батарею «{old_name}» → «{new_name}» (позицій специфікації перенесено: {usage['specs']}). Виробіток за минулі зміни лишається під «{old_name}».",
        )
    )
    try:
        await db.commit()
    except Exception:
        await db.rollback()
        raise
    return {
        "old_name": old_name,
        "new_name": new_name,
        "specs_repointed": usage["specs"],
        "work_log_shifts": usage["work_log_shifts"],
    }


async def battery_id_for_name(db: AsyncSession, battery_name: str) -> int | None:
    """The card a bill-of-material line names, or None if there is no card.

    Its caller is `warehouse_service.create_or_update_spec`: the warehouse
    screen writes a specification line by battery NAME, which is the only key
    that screen has ever had, and a row written there with `battery_id` left
    NULL would be invisible to every reader that has moved to the id — the
    card editor among them.

    None is a legal answer and is not an error. `battery_specs.battery_name` is
    free text and always has been; a line typed for a battery whose card does
    not exist yet is the state the migration found and deliberately kept, and
    it links itself the moment the card is created and its components are saved.
    """
    res = await db.execute(select(BatteryConfig.id).where(BatteryConfig.name == battery_name))
    return res.scalar_one_or_none()


async def delete_battery_config(db: AsyncSession, battery_id: int, director: Worker) -> dict:
    """Remove a battery card outright — «а удалить ее не могу? А?» (owner).

    The card already had an on/off switch («Активна/Архів»), which is the right
    answer for a model the plant has simply stopped building. What it is not is
    a delete, and a catalogue that only ever grows is a dropdown a foreman has
    to read past every shift.

    **A card history names is not deleted («Ш-3», the owner, 16.10.2026:
    «ничего не удаляется»).** `work_logs.battery_name` is a string with no
    foreign key behind it (models.py), so the database would let the card go
    under recorded output; the refusal below is what stops it, and its sentence
    names the repair — the switch «Архів». A card with units, erased labels or
    order lines is refused by the RESTRICT keys and their sentences in
    `main.CONSTRAINT_MESSAGES`. What may still be deleted is a card nothing has
    been recorded against: a model typed wrong and noticed the same day.

    **The warehouse specification goes with it.** `battery_specs` rows are
    keyed by the same name string, so leaving them would leave a material
    write-off rule attached to a battery nothing can show — reachable by
    `_consumption_for_output` and invisible on every screen. Orphan rules are
    exactly the class of defect this repository keeps records about.

    Returns what was removed, so the confirmation the director already accepted
    can be checked against what actually happened.
    """
    bat = await _load_card(db, battery_id)
    name = str(bat.name)

    # An instruction filed under this card alone would lose its only address to
    # the SET NULL and be refused by ck_instructions_scope with the editor's
    # sentence, which names neither the instruction nor the way out. Name both.
    orphans = (
        (
            await db.execute(
                select(Instruction.title)
                .where(Instruction.battery_id == battery_id, Instruction.spec_code.is_(None))
                .order_by(Instruction.display_order, Instruction.id)
            )
        )
        .scalars()
        .all()
    )
    if orphans:
        shown = ", ".join(f"«{title}»" for title in orphans[:5])
        more = f" і ще {len(orphans) - 5}" if len(orphans) > 5 else ""
        raise HTTPException(
            status_code=409,
            detail=f"Картку «{name}» не можна видалити: до неї прив'язані інструкції без посади — "
            f"{shown}{more}. Прив'яжіть їх до посади або видаліть у розділі «Інструкції», "
            f"потім видаліть картку.",
        )

    recorded = int(
        (
            await db.execute(select(func.count(WorkLog.id)).where(WorkLog.battery_name == name))
        ).scalar_one()
        or 0
    )
    if recorded:
        raise HTTPException(
            status_code=409,
            detail=f"Є записи історії з батареєю «{name}» (записів виробітку: {recorded}): "
            "виведіть її з обігу кнопкою «В архів» замість видалення",
        )

    lines = await db.execute(
        select(func.count(BatteryLabelLine.id)).where(BatteryLabelLine.battery_id == battery_id)
    )
    line_count = int(lines.scalar_one() or 0)

    specs = await db.execute(select(func.count(BatterySpec.id)).where(_card_spec_rows(bat)))
    spec_count = int(specs.scalar_one() or 0)

    # The label lines ride the relationship's delete-orphan cascade, and the
    # bonuses ride fk_battery_role_bonuses_battery. The specification is named
    # explicitly by id AND by name: the id is what `fk_battery_specs_battery`
    # would cascade anyway, the name is what catches a line the warehouse
    # screen wrote before this card existed. `battery_renames` deliberately
    # survives — its `battery_id` is SET NULL and both names are stored, so
    # deleting the card does not delete the record that it was renamed.
    await db.execute(delete(BatterySpec).where(_card_spec_rows(bat)))
    await db.delete(bat)

    db.add(
        AdminActionLog(
            admin_name=director.full_name,
            action_type="Видалення",
            description=f"Видалив батарею «{name}» (рядків наклейки: {line_count}, "
            f"позицій у складській специфікації: {spec_count}). "
            f"Записів виробітку за нею не було.",
        )
    )
    try:
        await db.commit()
    except Exception:
        await db.rollback()
        raise
    return {"name": name, "label_lines": line_count, "specs": spec_count}
