"""The three dictionaries a battery article is assembled from («Ж-1»).

A card's name is five facts. «PRO-6S3P-21700-EVE50E-01» is six groups in series,
three cells in parallel, the form factor, the cell code and the revision — and
two of those five are rows in a dictionary here rather than characters somebody
typed into a text field. That is the whole point of the tables below: a cell
code typed twice in two spellings is two batteries in every report.

- `battery_cells` — one kind of cell and what it can do. Its `code` is the third
  field of every article built on it, which is why the code is immutable from
  the moment the row exists.
- `cell_manufacturers` — whose cells they are. The foreman tablet filters the
  battery list by this, and until «Ж-1» those chips were three string literals
  in the frontend, one of which matched no card at all.
- `material_kinds` — what kind of part a warehouse material is, so the card's
  components picker can group one flat run of names into `<optgroup>`s.

Three refusals run through the module, and each of them is here rather than only
in the panel, because the panel is not the only thing that will ever write:

1. **A cell's code never changes.** It is spelled into every article built on
   it, and `battery_configs.name` is the join key of every report. It is also
   why `fk_battery_configs_cell` carries no ON UPDATE at all: a cascade would
   move `cell_code` while `name` still spelled the old one, and
   `ck_battery_configs_article_parts` would then refuse the very UPDATE the
   cascade was performing — a cell rename failing with a sentence about article
   parts. The edit route says no in one sentence instead.
2. **A cell some card is built on cannot be deleted.** The FK is RESTRICT, so
   that holds against a hand-written DELETE too; what this module adds is a
   sentence naming the way out — retirement, which takes the cell out of the
   constructor and leaves every card already naming it exactly as it was.
3. **A retired maker is revived rather than refused.** Typing one that exists
   but is out of use brings it back, the way `create_weight_unit` does and for
   the same reason. Typing a retired CELL does not, and the comment on
   `create_cell` says why the two dictionaries part company there.

`Li-ion` is a chemistry and never a manufacturer (owner, 05.09.2026). Every cell
this plant uses is lithium-ion, so a maker spelled that way would give every
battery two manufacturers at once and the directory would stop answering the one
question it exists for. Nothing below invites it: the chemistry is a free-text
column on the cell, the manufacturer is a foreign key into a dictionary, and no
input feeds both.
"""

from typing import Protocol

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from core.battery_article import ArticleParts, compose, parse
from core.errors import ConflictError, NotFoundError, ValidationError
from core.spec_registry import slugify_post_code
from database.models import (
    AdminActionLog,
    BatteryCell,
    BatteryConfig,
    CellManufacturer,
    Material,
    MaterialKind,
    Worker,
)
from services import catalog_media_service

# What the panel prints in the manufacturer slot of a cell that has none, and
# the reason that key is never null on the wire. Two real groups of rows are in
# that state: the three prismatic cards, whose maker nobody at the plant has
# written down, and any cell the migration lifted out of a legacy article, which
# arrives with no maker to attach it to either. The label is composed here and
# not in the panel because two screens print this slot — the directory and the
# card's cell picker — and a nullable field invites each of them to invent its
# own wording for the same fact.
MANUFACTURER_UNKNOWN = "Виробник не вказано"

# The journal's word for a cell bought onto no shelf («Ж-10»).
NOT_LINKED = "не прив'язано"

# A cell's code and its form factor are two fields of the article grammar, and
# that grammar is already frozen in four places which have to agree byte for
# byte (`docs/database.md`). So this module refuses a bad one by COMPOSING an
# article out of it and asking `parse()` whether the result reads back, instead
# of carrying a fifth copy of the character classes for the other four to drift
# from. It is exact rather than approximate: `ck_battery_cells_code` is the same
# class as the article's cell group and `ck_battery_cells_form_factor` the same
# as its form-factor group — and the form factor already widened once, three
# weeks after it was written down as frozen.
#
# One probe per field, each holding the other at a value known to be legal, so a
# refusal can name which of the two the director actually has to fix.
_PROBE_CODE = "X"
_PROBE_FORM_FACTOR = "21700"


def _reads_back(*, code: str, form_factor: str) -> bool:
    """Whether a cell spelled this way could appear in an article at all."""
    parts = ArticleParts(
        cells_series=1,
        cells_parallel=1,
        form_factor=form_factor,
        cell_code=code,
        revision=1,
    )
    return parse(compose(parts)) is not None


class CellDraft(Protocol):
    """What the create and edit routes read off their request model.

    A Protocol rather than the Pydantic class from `api/routers/director.py`:
    routers import services, so a service importing a router would close the
    circle (`printer_admin_service.PrinterDraft`, same reason).

    `is_active` is deliberately absent. Retirement has a route of its own,
    because a cell is retired for reasons that have nothing to do with its
    capacity — and an edit payload carrying the switch would let a checkbox
    somebody forgot to tick take a cell out of the constructor while they were
    only correcting a datasheet link.

    `material_id` is absent too, and passed beside the draft instead
    («Ж-10»): an edit that does not name the shelf leaves the link as it was,
    so a form that predates the field cannot unlink a cell by saving it.
    """

    code: str
    manufacturer_code: str | None
    model: str | None
    form_factor: str
    chemistry: str | None
    capacity_mah: int | None
    nominal_voltage_mv: int | None
    max_discharge_ma: int | None
    datasheet_url: str | None


def _text(value: str | None, limit: int, title: str) -> str | None:
    """One typed line, or None when the field was left empty.

    Whitespace is collapsed the way the posts and defect-reason dictionaries
    collapse it: a name differing from another only by a double space is two
    rows nobody meant to have. The length is checked here rather than left to
    the column, because a `String(60)` overflowing raises a DataError and not an
    IntegrityError — it would reach the browser as a 500 with no sentence in it,
    while every other refusal on this screen names its own field.
    """
    cleaned = " ".join((value or "").split())
    if not cleaned:
        return None
    if len(cleaned) > limit:
        raise ValidationError(f"{title} — не більше {limit} символів")
    return cleaned


def _positive(value: int | None, refusal: str) -> int | None:
    """An electrical value, or None. Zero is not a measurement, it is a blank.

    The same rule as `ck_battery_cells_capacity` and its two siblings; this side
    of it exists so the director is told which of the three numbers is wrong
    instead of being told that the row is.
    """
    if value is not None and value <= 0:
        raise ValidationError(refusal)
    return value


def _datasheet(value: str | None) -> str | None:
    """The link the panel renders as an anchor, or None.

    Refused unless it starts with a scheme a browser will merely navigate to.
    The directory prints this straight into an `href`, so a `javascript:` link
    stored here is a script the director runs by clicking their own dictionary —
    and the write is the cheapest place in the system to say no to it.
    """
    link = _text(value, 500, "Посилання на datasheet")
    if link is None:
        return None
    if not link.startswith(("http://", "https://")):
        raise ValidationError("Посилання на datasheet має починатися з «http://» або «https://»")
    return link


def _value_or_blank(value: int | None, unit: str) -> str:
    """A measured number with its unit, or the fact that nobody typed one in."""
    return f"{value} {unit}" if value is not None else "не вказано"


def _electrical_note(cell: BatteryCell) -> str:
    """The three electrical values as the journal states them.

    «не вказано» rather than a zero or a dash, and it is not filler: an empty
    electrical column is exactly why the card editor offers no derived label
    lines for this cell, so the journal has to say which of the three is still
    missing rather than hide it behind a punctuation mark.
    """
    return (
        f"ємність {_value_or_blank(cell.capacity_mah, 'мАг')}, "
        f"напруга {_value_or_blank(cell.nominal_voltage_mv, 'мВ')}, "
        f"струмовіддача {_value_or_blank(cell.max_discharge_ma, 'мА')}"
    )


def _cell_dict(
    cell: BatteryCell,
    manufacturer_name: str | None,
    media: dict[str, str | None] | None = None,
    material: tuple[str, str] | None = None,
) -> dict:
    """One row as both screens that read it need it.

    `manufacturer_code` is the raw column — what the form edits and what the
    dropdown preselects — while `manufacturer` is what gets printed, and is
    never null: a cell with no maker is a state the plant is really in, not a
    gap for a renderer to guess at.

    `media` is the «Ж-2» cache keys — sixteen hex characters of each stored
    file's digest, never the file. Absent means «this caller did not ask», and
    it answers with three nulls rather than omitting the key: a panel that has
    to test whether the field exists before testing whether the picture does
    is a panel with two ways of saying the same thing.

    `material_id` is the shelf the cell is bought onto («Ж-10»), and
    `material_name` / `material_unit` what the card and the battery's
    «Комплектуючі» print for it — null together when the cell is not linked.
    """
    return {
        "id": cell.id,
        "code": cell.code,
        "manufacturer_code": cell.manufacturer_code,
        "manufacturer": manufacturer_name or MANUFACTURER_UNKNOWN,
        "model": cell.model,
        "form_factor": cell.form_factor,
        "chemistry": cell.chemistry,
        "capacity_mah": cell.capacity_mah,
        "nominal_voltage_mv": cell.nominal_voltage_mv,
        "max_discharge_ma": cell.max_discharge_ma,
        "datasheet_url": cell.datasheet_url,
        "is_active": cell.is_active,
        "material_id": cell.material_id if material else None,
        "material_name": material[0] if material else None,
        "material_unit": material[1] if material else None,
        "media": media or {"photo": None, "model3d": None, "model3d_thumb": None},
    }


def _manufacturer_dict(maker: CellManufacturer) -> dict:
    return {
        "id": maker.id,
        "code": maker.code,
        "name": maker.name,
        "display_order": maker.display_order,
        "is_active": maker.is_active,
    }


def _kind_dict(kind: MaterialKind) -> dict:
    return {
        "id": kind.id,
        "code": kind.code,
        "label_uk": kind.label_uk,
        "display_order": kind.display_order,
        "is_active": kind.is_active,
    }


async def _load_cell(db: AsyncSession, cell_id: int) -> BatteryCell:
    """The row itself, because every caller below edits or deletes it."""
    row = (
        await db.execute(select(BatteryCell).where(BatteryCell.id == cell_id))
    ).scalar_one_or_none()
    if row is None:
        raise NotFoundError("Елемент не знайдено")
    return row


async def _manufacturer(db: AsyncSession, code: str | None) -> CellManufacturer | None:
    """The dictionary row behind a code, or None when the cell names no maker.

    An unknown code is refused here with the code in the sentence rather than
    being left to `fk_battery_cells_manufacturer`, whose message cannot say
    which one was sent. Read on every path that writes a cell anyway, because
    the journal line names the maker and not its slug.
    """
    if code is None:
        return None
    row = (
        await db.execute(select(CellManufacturer).where(CellManufacturer.code == code))
    ).scalar_one_or_none()
    if row is None:
        raise ValidationError(
            f"Виробника «{code}» немає в довіднику — додайте його або оберіть іншого"
        )
    return row


async def _cards_using(db: AsyncSession, code: str) -> int:
    """How many battery cards spell this cell in their article."""
    found = await db.execute(
        select(func.count(BatteryConfig.id)).where(BatteryConfig.cell_code == code)
    )
    return int(found.scalar_one() or 0)


async def _cell_media(db: AsyncSession, cell_id: int) -> dict[str, str | None]:
    """The «Ж-2» cache keys of one cell, for the answers a write route returns.

    One indexed lookup on a path that has just committed a row, and it is worth
    it: the panel replaces the row it holds with what the write answered, so a
    saved edit that came back with three nulls would blank the photograph of a
    cell nobody touched the photograph of.
    """
    versions = await catalog_media_service.versions_for(db, "cell", [cell_id])
    return catalog_media_service.media_block(versions, cell_id)


async def _material(db: AsyncSession, material_id: int | None) -> tuple[str, str] | None:
    """The shelf's name and unit, or None when the cell is not linked."""
    if material_id is None:
        return None
    row = (
        await db.execute(select(Material.name, Material.unit).where(Material.id == material_id))
    ).one_or_none()
    return (row[0], row[1]) if row else None


async def _link_material(
    db: AsyncSession, cell: BatteryCell, material_id: int | None
) -> str | None:
    """«Матеріал складу» («Ж-10»): link the cell to a shelf, or unlink it.

    The writer `battery_cells.material_id` never had. Once a cell is linked,
    every card built on it counts «the material × S·P» among its needs
    (`card_needs`) — nothing is stored on the cards. Answers the journal clause
    when the link changed, None when it did not.
    """
    if material_id == cell.material_id:
        return None
    was = await _material(db, cell.material_id)
    now = await _material(db, material_id)
    if material_id is not None and now is None:
        raise ValidationError("Такого матеріалу немає на складі")
    cell.material_id = material_id
    return f"матеріал складу: {was[0] if was else NOT_LINKED} → {now[0] if now else NOT_LINKED}"


async def _cell_answer(db: AsyncSession, cell: BatteryCell) -> dict:
    """One saved row, with the maker's name and the shelf resolved for the panel."""
    maker = await _manufacturer(db, cell.manufacturer_code)
    return _cell_dict(
        cell,
        maker.name if maker else None,
        await _cell_media(db, cell.id),
        await _material(db, cell.material_id),
    )


def _apply_cell_fields(cell: BatteryCell, data: CellDraft) -> None:
    """Write the editable half of a draft onto a row, refusing what cannot be.

    Everything except `code` — immutable, see the module docstring — and
    `manufacturer_code`, whose row has to be read from the database anyway.
    """
    form_factor = " ".join((data.form_factor or "").split())
    if not _reads_back(code=_PROBE_CODE, form_factor=form_factor):
        raise ValidationError(
            "Форм-фактор — 3–8 великих латинських літер і цифр, наприклад «21700» або «SHP320»"
        )
    cell.form_factor = form_factor
    cell.model = _text(data.model, 60, "Модель елемента")
    # The chemistry is a column and never a row in `cell_manufacturers`: every
    # cell this plant buys is lithium-ion, so «Li-ion» entered as a maker would
    # hand every battery in the catalogue two manufacturers at once and the
    # dictionary would stop answering «чиї це елементи» — the one question it
    # exists for. Nothing here reads this field into the manufacturer FK, and
    # nothing may start to; a band in a workbook labelled by chemistry is not a
    # factory, it is a factory nobody has written down yet.
    cell.chemistry = _text(data.chemistry, 20, "Хімія елемента")
    cell.capacity_mah = _positive(
        data.capacity_mah, "Ємність елемента — ціле число мАг, більше за нуль"
    )
    cell.nominal_voltage_mv = _positive(
        data.nominal_voltage_mv, "Напруга елемента — ціле число мВ, більше за нуль"
    )
    cell.max_discharge_ma = _positive(
        data.max_discharge_ma, "Струмовіддача елемента — ціле число мА, більше за нуль"
    )
    cell.datasheet_url = _datasheet(data.datasheet_url)


async def list_cells(db: AsyncSession, include_retired: bool = False) -> list[dict]:
    """The cell directory, ordered by the code the article spells.

    `outerjoin`, never `join` (invariant 3, for a smaller table and the same
    reason): `manufacturer_code` is nullable on purpose, and an inner join would
    drop exactly the rows this list has to show — the three prismatic cells and
    every code the migration captured out of a legacy article. Those are the
    rows a director opens this screen to finish filling in.

    Retired cells are left out by default because the constructor's picker reads
    the same list and a cell the plant stopped buying is a wrong article waiting
    in a dropdown. The directory screen asks for them explicitly: retirement is
    reversible and the row has to be reachable to be reversed.
    """
    stmt = (
        select(BatteryCell, CellManufacturer.name, Material.name, Material.unit)
        .outerjoin(CellManufacturer, CellManufacturer.code == BatteryCell.manufacturer_code)
        .outerjoin(Material, Material.id == BatteryCell.material_id)
        .order_by(BatteryCell.code)
    )
    if not include_retired:
        stmt = stmt.where(BatteryCell.is_active.isnot(False))
    rows = (await db.execute(stmt)).all()
    # One query for the whole page's media, never one per cell and never the
    # bytes: this list is what the constructor's picker reads, and a cell's
    # photograph is a file, not a column («Ж-2»).
    versions = await catalog_media_service.versions_for(db, "cell", [cell.id for cell, *_ in rows])
    return [
        _cell_dict(
            cell,
            maker_name,
            catalog_media_service.media_block(versions, cell.id),
            (material_name, material_unit) if material_name is not None else None,
        )
        for cell, maker_name, material_name, material_unit in rows
    ]


async def create_cell(
    db: AsyncSession,
    data: CellDraft,
    director: Worker,
    material_id: int | None = None,
) -> dict:
    """Add a cell the constructor may build articles on, linked to a shelf or not."""
    code = " ".join((data.code or "").split())
    if not _reads_back(code=code, form_factor=_PROBE_FORM_FACTOR):
        raise ValidationError(
            "Код елемента — до 7 великих латинських літер і цифр, наприклад «EVE50E»"
        )

    # Unlike `create_weight_unit`, a retired row here is NOT quietly revived,
    # and the difference is what the two retirements mean. A retired unit is
    # invisible — telling a director it «already exists» while it is nowhere in
    # the list they are looking at is the refusal that helps nobody. A retired
    # cell is on this very screen, with a «Повернути» button beside it, and it
    # may be there because the migration captured its code out of a legacy
    # article: such a row is evidence that the cell existed, never permission to
    # build new cards on it. So the refusal names the row and points at the
    # button rather than pressing it on the director's behalf.
    existing = (
        await db.execute(select(BatteryCell).where(BatteryCell.code == code))
    ).scalar_one_or_none()
    if existing is not None:
        if existing.is_active:
            raise ConflictError(f"Елемент «{code}» уже є в довіднику")
        raise ConflictError(
            f"Елемент «{code}» уже є в довіднику, але виведений з ужитку — поверніть його"
        )

    maker = await _manufacturer(db, _text(data.manufacturer_code, 40, "Код виробника"))
    cell = BatteryCell(code=code, is_active=True)
    _apply_cell_fields(cell, data)
    cell.manufacturer_code = maker.code if maker else None
    await _link_material(db, cell, material_id)
    db.add(cell)

    db.add(
        AdminActionLog(
            admin_name=director.full_name,
            action_type="Створення",
            description=f"Додав елемент «{code}» "
            f"({maker.name if maker else MANUFACTURER_UNKNOWN}, {cell.form_factor})",
        )
    )
    # A race between two directors lands on uq_battery_cells_code and the
    # central IntegrityError handler answers in Ukrainian (invariant 9).
    await db.commit()
    await db.refresh(cell)
    # No media lookup here and nowhere else in this function: the row was
    # created a line ago, so nothing can be hanging on it yet, and `_cell_dict`
    # answers with the three nulls a card with no picture has.
    return _cell_dict(
        cell, maker.name if maker else None, material=await _material(db, cell.material_id)
    )


async def update_cell(
    db: AsyncSession,
    cell_id: int,
    data: CellDraft,
    director: Worker,
    material: tuple[int | None] | None = None,
) -> dict:
    """Edit a cell. Everything but its code, which is part of every article.

    `material` is `(material_id,)` when the form named the shelf — `(None,)`
    unlinks — and None when it did not, which leaves the link as it was.
    """
    cell = await _load_cell(db, cell_id)

    if " ".join((data.code or "").split()) != cell.code:
        # Refused rather than ignored: a director who typed a new code is
        # trying to do something, and silently saving the rest of the form
        # would leave them believing it worked. The way to a different code is
        # a new cell, and the cards already built stay on the old one.
        raise ValidationError("Код елемента не змінюється: він є частиною артикулів")

    was_form_factor = str(cell.form_factor)
    was_maker_code = cell.manufacturer_code
    maker = await _manufacturer(db, _text(data.manufacturer_code, 40, "Код виробника"))
    _apply_cell_fields(cell, data)
    cell.manufacturer_code = maker.code if maker else None

    clauses = [f"Змінив елемент «{cell.code}» ({_electrical_note(cell)})"]
    if was_maker_code != cell.manufacturer_code:
        was_maker = await _manufacturer(db, was_maker_code)
        clauses.append(
            f"виробник: {was_maker.name if was_maker else MANUFACTURER_UNKNOWN} → "
            f"{maker.name if maker else MANUFACTURER_UNKNOWN}"
        )
    if material is not None:
        linked = await _link_material(db, cell, material[0])
        if linked:
            clauses.append(linked)
    if was_form_factor != cell.form_factor:
        # Counted and written down because this edit is the one that reaches
        # outside the dictionary. A card's article spells the form factor it
        # was composed with, and the card cannot be recomposed — `name` is the
        # join key of every report. So those cards keep the old spelling, and
        # the next attempt to save one of them is refused by the article check
        # with a sentence about a form-factor contradiction. Whoever reads that
        # refusal needs this line to understand where it came from.
        used = await _cards_using(db, str(cell.code))
        clauses.append(
            f"форм-фактор: {was_form_factor} → {cell.form_factor}, "
            f"карток із цим елементом: {used} — їхні артикули лишаються зі старим форм-фактором"
        )

    db.add(
        AdminActionLog(
            admin_name=director.full_name,
            action_type="Редагування",
            description=". ".join(clauses),
        )
    )
    await db.commit()
    await db.refresh(cell)
    return await _cell_answer(db, cell)


async def set_cell_active(db: AsyncSession, cell_id: int, active: bool, director: Worker) -> dict:
    """Take a cell out of the constructor, or put it back.

    Retirement touches nothing that already exists. Cards built on this cell
    keep their article, keep printing and keep counting — the code is inside
    their name — and the cell simply stops being offered for new ones. That is
    what makes it, and not deletion, the answer for a cell the plant has stopped
    buying, and it is the repair the delete refusal below points at.
    """
    cell = await _load_cell(db, cell_id)

    if bool(cell.is_active) != active:
        cell.is_active = active
        description = (
            f"Повернув елемент «{cell.code}» в ужиток"
            if active
            else f"Вивів елемент «{cell.code}» з ужитку"
        )
        db.add(
            AdminActionLog(
                admin_name=director.full_name,
                action_type="Редагування",
                description=description,
            )
        )
        await db.commit()
        await db.refresh(cell)
    return await _cell_answer(db, cell)


async def delete_cell(db: AsyncSession, cell_id: int, director: Worker) -> dict:
    """Drop a cell out of the dictionary outright.

    For a code typed wrong on Monday and noticed on Tuesday, and for nothing
    else: a cell any card is built on may not go, because its code is spelled
    into that card's name and into every work log and print row that names the
    card. `fk_battery_configs_cell` is RESTRICT and would refuse this anyway —
    what happens here is that the director is told which way out exists instead
    of reading a constraint name.

    Returns what went, so the confirmation the director accepted can be checked
    against what actually happened.
    """
    cell = await _load_cell(db, cell_id)
    code = str(cell.code)

    if await _cards_using(db, code):
        raise ConflictError("Елемент використовується в картках батарей — виведіть його з ужитку")

    await db.delete(cell)
    db.add(
        AdminActionLog(
            admin_name=director.full_name,
            action_type="Видалення",
            description=f"Видалив елемент «{code}» з довідника",
        )
    )
    await db.commit()
    return {"id": cell_id, "code": code}


async def list_cell_manufacturers(db: AsyncSession) -> list[dict]:
    """Whose cells the plant buys, in the order the dictionary keeps them.

    Retired makers are left out for the reason retired weight units are: this
    list is read inside a form choosing the maker of a NEW cell, and one the
    plant stopped buying from is a wrong answer waiting in a dropdown. Cells
    already pointing at such a row keep pointing at it — that is
    `fk_battery_cells_manufacturer` being RESTRICT, not this filter.
    """
    res = await db.execute(
        select(CellManufacturer)
        .where(CellManufacturer.is_active.isnot(False))
        .order_by(CellManufacturer.display_order, CellManufacturer.id)
    )
    return [_manufacturer_dict(maker) for maker in res.scalars().all()]


async def create_cell_manufacturer(db: AsyncSession, name: str, director: Worker) -> dict:
    """Add a maker from inside the cell form, without leaving it.

    Not behind a dictionary screen of its own, for the reason the weight unit is
    not: the moment somebody needs a maker is the moment they are typing a cell,
    and «Molicel» has to be addable in the two seconds before the cell is saved.

    A retired maker typed again is revived rather than refused. The alternative
    is telling a director that a maker «already exists» while it is nowhere in
    the list they are looking at — and unlike a cell, a retired maker has no row
    of its own on any screen in «Ж-1» to go and restore.

    The revive keeps the stored spelling and does not adopt the one just typed.
    A revive is not a rename: that name is what every cell under this code
    already renders as, and `uq_cell_manufacturers_name` is what stops two
    spellings of one maker from splitting a filter chip into two piles.
    """
    typed = _text(name, 60, "Назва виробника")
    if typed is None or len(typed) < 2:
        raise ValidationError("Вкажіть назву виробника елементів")

    # The same transliteration the posts dictionary uses, and it is the right
    # one rather than a convenient one: all three code columns in this module
    # are `^[a-z0-9_]+$`, which is exactly what `slugify_post_code` produces,
    # and the database stores no Cyrillic codes anywhere.
    code = slugify_post_code(typed)
    if not code:
        raise ValidationError("Назва виробника має містити літери або цифри")
    if len(code) > 40:
        # Transliteration lengthens — «щ» becomes four characters — so a name
        # inside its own 60-character limit can still overflow `String(40)`.
        raise ValidationError(
            "Назва виробника задовга: з неї утворюється код, а він не може бути довшим "
            "за 40 символів"
        )

    existing = (
        await db.execute(select(CellManufacturer).where(CellManufacturer.code == code))
    ).scalar_one_or_none()
    if existing is not None:
        if existing.is_active:
            raise ConflictError(f"Виробник «{existing.name}» уже є в довіднику")
        existing.is_active = True
        maker = existing
        # Said as what it was, not as «Додав»: a journal line claiming a row was
        # created when it was brought back is the one entry a reader cannot
        # check against the table afterwards.
        description = f"Повернув виробника елементів «{maker.name}» в довідник"
    else:
        # New makers append to the end of the list; the three seeded ones hold
        # places 1..3. A race between two directors can duplicate a position,
        # which is harmless — id breaks the tie.
        last = (
            await db.execute(select(func.coalesce(func.max(CellManufacturer.display_order), 0)))
        ).scalar_one()
        maker = CellManufacturer(code=code, name=typed, is_active=True, display_order=last + 1)
        db.add(maker)
        description = f"Додав виробника елементів «{typed}»"

    db.add(
        AdminActionLog(
            admin_name=director.full_name,
            action_type="Створення",
            description=description,
        )
    )
    # A race between two directors lands on uq_cell_manufacturers_code or
    # uq_cell_manufacturers_name, both of which have a sentence in
    # CONSTRAINT_MESSAGES (invariant 9).
    await db.commit()
    await db.refresh(maker)
    return _manufacturer_dict(maker)


async def list_material_kinds(db: AsyncSession) -> list[dict]:
    """The kinds a warehouse material can be, in the warehouse's own order.

    Read by two screens: the material form, which sets `materials.kind`, and the
    battery card's components picker, which groups the flat list of names by it.
    NULL stays a real answer in both — there is no «інше» row, because a
    catch-all and a NULL are the same fact stored twice and the report that
    groups by kind would then have to merge them back together.
    """
    res = await db.execute(
        select(MaterialKind)
        .where(MaterialKind.is_active.isnot(False))
        .order_by(MaterialKind.display_order, MaterialKind.id)
    )
    return [_kind_dict(kind) for kind in res.scalars().all()]


async def create_material_kind(db: AsyncSession, label: str, director: Worker) -> dict:
    """Add a kind of part, from the warehouse screen or from a battery card.

    Seven kinds ship with the migration and they are what the plant's own
    preparation workbooks, instruction workbooks and 3D model name between them
    — not a taxonomy somebody invented. The eighth arrives the day somebody
    starts fitting a part nobody here has seen, and this is the route that lets
    that happen without a deploy, which is the whole reason the kinds are a
    table rather than a CHECK.

    Revives a retired kind for the reason `create_cell_manufacturer` does: it is
    on no screen in «Ж-1», so refusing it as a duplicate would name a row the
    director has no way to reach.
    """
    typed = _text(label, 60, "Назва виду комплектуючих")
    if typed is None or len(typed) < 2:
        raise ValidationError("Вкажіть назву виду комплектуючих")

    code = slugify_post_code(typed)
    if not code:
        raise ValidationError("Назва виду комплектуючих має містити літери або цифри")
    if len(code) > 40:
        raise ValidationError(
            "Назва виду комплектуючих задовга: з неї утворюється код, а він не може бути "
            "довшим за 40 символів"
        )

    existing = (
        await db.execute(select(MaterialKind).where(MaterialKind.code == code))
    ).scalar_one_or_none()
    if existing is not None:
        if existing.is_active:
            raise ConflictError(f"Вид комплектуючих «{existing.label_uk}» уже є в довіднику")
        existing.is_active = True
        kind = existing
        description = f"Повернув вид комплектуючих «{kind.label_uk}» в довідник"
    else:
        last = (
            await db.execute(select(func.coalesce(func.max(MaterialKind.display_order), 0)))
        ).scalar_one()
        kind = MaterialKind(code=code, label_uk=typed, is_active=True, display_order=last + 1)
        db.add(kind)
        description = f"Додав вид комплектуючих «{typed}»"

    db.add(
        AdminActionLog(
            admin_name=director.full_name,
            action_type="Створення",
            description=description,
        )
    )
    # A race lands on uq_material_kinds_code, which has its own sentence.
    await db.commit()
    await db.refresh(kind)
    return _kind_dict(kind)
