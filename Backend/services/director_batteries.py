"""The battery catalogue: what a card says, and what its label prints.

A card carries a name, a daily norm, a weight, whether it is still in use, how
many fit in a box, and a list of label lines the director invents («Ємність»,
«Напруга»…). An empty value means the line is not printed — that is
«з елементами / без елементів» with no second setting to keep in sync.

Since «Ж-1» the card also carries five parts. `PRO-6S3P-21700-EVE50E-01`
says six groups in series, three cells in parallel, the 21700 form factor, the
cell `EVE50E` and revision 01. Since «Ж-1e» (the owner, 28.10.2026) the name is
any text and the parts are the card's own fields: read off a name spelled by
the scheme when the request carries none, kept as given when it does — even
when the name says otherwise, which the card then reports as `by_scheme: false`
and nothing refuses. Three rules run through everything below and are worth
reading before changing any of it:

- **The article is immutable in the card** (owner, 05.09.2026). A different
  part is a new revision, which is a new card; a typo is `rename_battery_config`,
  which repoints the bill of material, records the old name and says out loud
  that past output stays under it.
- **The name and its parts are written together**, by `_apply_article` and
  nowhere else, so the rule for which parts a card keeps lives in one place.
- **Components and bonuses are replaced wholesale**, like the label lines: a
  line left out of the list is a line deleted, and there is no second meaning
  for an omitted row anywhere on this card.
"""

from datetime import date

from fastapi import HTTPException
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from core.battery_article import ArticleParts, parse
from core.battery_colors import color_of
from core.errors import ForbiddenError, ValidationError
from core.norms import NormedTask
from core.permissions import Permission
from core.printer_registry import printer_for_kind
from core.security import permissions_for
from core.stealth import copied_name
from database.models import (
    AdminActionLog,
    BatteryCell,
    BatteryConfig,
    BatteryLabelLine,
    BatteryNorm,
    BatteryRename,
    BatteryRoleBonus,
    BatterySpec,
    Instruction,
    Material,
    WeightUnit,
    Worker,
    WorkLog,
)
from services import battery_norms, catalog_media_service
from services.label_render import LabelOverflowError, TitleSetting, plan_label

# «БХ-2c» review: what a post earns per unit above the norm is a pay rule by
# the same test as the norm itself, so writing it asks for the pay rules too.
BONUS_RIGHT_REFUSAL = (
    "Надбавку за одиницю понад норму задає лише той, хто має право «Ставки та правила "
    "оплати». Попросіть директора або керівника зміни."
)


def assert_may_set_bonuses(actor: Worker) -> None:
    """Refuse a per-post bonus write to anybody without the pay rules («БХ-2c»).

    The shape of `battery_norms.assert_may_set`, with its own sentence: the
    route stays on `manage_system`, and this runs before the first delete.
    """
    if Permission.MANAGE_PAY_RATES not in permissions_for(actor):
        raise ForbiddenError(BONUS_RIGHT_REFUSAL)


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
        # «Ж-1e»: whether the name is spelled by the scheme and the parts agree
        # with it. False is a legal card, never a refusal; the panel says
        # «Не за схемою — дозволено».
        "by_scheme": _by_scheme(bat),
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
        # «Ж-8»: the colour the card is drawn in, and what it is made of. The
        # group rides the card's own SELECT (`lazy="joined"`), so the list
        # stays three queries however many cards carry a colour.
        "color": color_of(bat),
        "color_group": (
            {"id": bat.color_group.id, "name": bat.color_group.name}
            if bat.color_group is not None
            else None
        ),
        "color_override": bat.color_override,
        # «Ж-1f»: the card's own layout for its article, and how many lines the
        # article takes on the big label with it (None: the label refuses).
        "label_title_break": bat.label_title_break,
        "label_title_font": bat.label_title_font,
        "label_title_lines": _spec_title_lines(bat),
    }


def _spec_title_lines(bat: BatteryConfig) -> int | None:
    """How many lines the article takes on the 58 x 40 spec label, for the list's note.

    Laid out by `plan_label` itself on the roll the kind goes to today, with
    the card's own setting; None when that label would refuse the name.
    """
    try:
        plan = plan_label(
            bat.name,
            [],
            printer_for_kind("battery_spec"),
            TitleSetting(bat.label_title_break, bat.label_title_font),
        )
    except (LabelOverflowError, KeyError):
        return None
    return 2 if plan.title_cont else 1


async def _check_title_setting(name: str, data) -> None:
    """Refuse an article setting the stickers cannot print («Ж-1f»), in their words.

    Asked of the label builders on the rolls the kinds go to today
    (`printer_service.title_setting_refusal`), so the refusal says the count
    the print would: «Перший рядок 28 символів, на наклейці 58×40 входить 27».
    """
    from services import printer_service

    setting = TitleSetting(data.label_title_break, data.label_title_font)
    refusal = printer_service.title_setting_refusal(name, setting)
    if refusal is not None:
        raise ValidationError(refusal)


def _title_note(data) -> str:
    """The article setting for the journal line."""
    parts = []
    if data.label_title_break:
        parts.append(f"артикул переноситься після {data.label_title_break}-го слова")
    if data.label_title_font:
        # «Ж-1g»: the stored letter is where the ladder starts, not the face
        # every sticker prints in, so the journal says what was chosen.
        parts.append(
            "артикул дрібнішим шрифтом"
            if data.label_title_break
            else "артикул дрібнішим шрифтом в один рядок"
        )
    return ", ".join(parts) if parts else "артикул автоматично"


def _card_spec_rows(bat: BatteryConfig):
    """Which `battery_specs` rows belong to this card — by its id, the one key.

    Until «Ж-4e» this read by id OR by name, because a line could carry the
    name and no id: the warehouse screen wrote by the string, for a battery
    whose card might not exist yet. Migration d6a2f8c4b519 linked every such
    line to its card (refusing a name no card answered to) and dropped the
    column, so a line without a card can no longer be written at all.
    """
    return BatterySpec.battery_id == bat.id


def _stored_parts(bat: BatteryConfig) -> ArticleParts | None:
    """The five part columns as one value, or None when the card has none."""
    if (
        bat.cells_series is None
        or bat.cells_parallel is None
        or bat.form_factor is None
        or bat.cell_code is None
        or bat.revision is None
    ):
        return None
    return ArticleParts(
        cells_series=bat.cells_series,
        cells_parallel=bat.cells_parallel,
        form_factor=bat.form_factor,
        cell_code=bat.cell_code,
        revision=bat.revision,
    )


def _by_scheme(bat: BatteryConfig) -> bool:
    """The name is spelled by the scheme, and the parts (if any) are what it spells."""
    parsed = parse(bat.name)
    if parsed is None:
        return False
    stored = _stored_parts(bat)
    return stored is None or stored == parsed


def given_parts(data) -> ArticleParts | None:
    """The parts a request carries, or None when it carries none.

    The payload's model validator has already refused a half-filled set, so
    four of the five present means all of them; the form factor may still be
    None, and `_apply_article` takes it off the cell.
    """
    if getattr(data, "cell_code", None) is None:
        return None
    return ArticleParts(
        cells_series=data.cells_series,
        cells_parallel=data.cells_parallel,
        form_factor=data.form_factor or "",
        cell_code=data.cell_code,
        revision=data.revision,
    )


async def _apply_article(
    bat: BatteryConfig,
    name: str,
    db: AsyncSession,
    given: ArticleParts | None = None,
    keep_stored: bool = False,
) -> None:
    """Write the name onto the card, and the five parts it keeps beside it.

    The name is written HERE and nowhere else, so which parts a card ends up
    with is decided in one place. Three sources, in this order:

    1. **Parts the request carries** win, as given, whatever the name says
       («Ж-1e», the owner, 28.10.2026: the same pack for another customer is
       «PRO-6S3P-21700-EVE50E-01 (стрлк)», and its parts are those of -01). The
       cell must be in the directory; the form factor comes off the cell when
       the request leaves it out, and is refused when it contradicts the cell.
    2. **A name spelled by the scheme** prefills them, as every request did
       before «Ж-1e» — which is also what keeps a browser tab opened before the
       deploy saving cards that come out correctly linked (A14). `parse()` and
       never `resolve()`: «-001» is legible, not the scheme's spelling.
    3. **Otherwise** the parts stay as they are when `keep_stored` (an edit or
       a rename of a card whose name is not by the scheme must not wipe what
       the director gave it), and are NULL on a new card.

    Five NULLs is a legal and meaningful answer: the card prints, counts and
    pays exactly as it always did; what it does not do is offer the label lines
    the constructor derives from a cell's electrical values.
    """
    parts = given if given is not None else parse(name)
    cell = None
    if parts is not None:
        found = await db.execute(select(BatteryCell).where(BatteryCell.code == parts.cell_code))
        cell = found.scalar_one_or_none()

    if given is not None and cell is None:
        raise ValidationError(
            f"Елемента {given.cell_code} немає в довіднику. Додайте його в «Елементи» або оберіть інший"
        )
    if parts is not None and cell is not None and parts.form_factor not in ("", cell.form_factor):
        raise ValidationError(
            f"Форм-фактор {parts.form_factor} не збігається з елементом {cell.code} ({cell.form_factor}). Виправте форм-фактор елемента в довіднику або оберіть інший елемент"
        )

    bat.name = name
    if parts is None or cell is None:
        if keep_stored:
            return
        bat.cells_series = None
        bat.cells_parallel = None
        bat.form_factor = None
        bat.cell_code = None
        bat.revision = None
        return

    bat.cells_series = parts.cells_series
    bat.cells_parallel = parts.cells_parallel
    bat.form_factor = cell.form_factor
    bat.cell_code = parts.cell_code
    bat.revision = parts.revision


async def _name_clash(
    db: AsyncSession, name: str, other_than: int | None = None
) -> BatteryConfig | None:
    """The card already called this, ignoring case — the one a new name may not repeat.

    `lower()` on both sides in SQL. The schema's unique index matches exactly
    and no more (see `core/battery_article.py` for why there is no case-blind
    one), so this is the whole of the case rule, and the refusal names the card.
    """
    query = select(BatteryConfig).where(func.lower(BatteryConfig.name) == func.lower(name))
    if other_than is not None:
        query = query.where(BatteryConfig.id != other_than)
    return (await db.execute(query.limit(1))).scalar_one_or_none()


def _clash_detail(name: str, clash: BatteryConfig) -> str:
    """The refusal for a taken name, naming the card that took it."""
    if clash.name == name:
        return f"Батарея «{name}» вже існує"
    return (
        f"Батарея «{clash.name}» вже існує - «{name}» відрізняється від неї лише великими "
        "й малими літерами. Відкрийте наявну картку або змініть назву"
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


async def _load_card(db: AsyncSession, battery_id: int) -> BatteryConfig:
    res = await db.execute(select(BatteryConfig).where(BatteryConfig.id == battery_id))
    bat = res.scalar_one_or_none()
    if not bat:
        raise HTTPException(status_code=404, detail="Батарею не знайдено")
    return bat


# The routes' name for it: `GET /batteries/{id}/norms` answers 404 the same way.
load_card = _load_card


# The payload's norm field and its «діє з» field, per task («КЯ-18»). Two
# tasks since «У-5b» (13.11.2026): assembly and testing have no norm.
_NORM_FIELDS: tuple[tuple[NormedTask, str, str], ...] = (
    ("soldering", "norm", "norm_valid_from"),
    ("welding", "norm_weld", "norm_weld_valid_from"),
)


async def _write_norms(
    db: AsyncSession, bat: BatteryConfig, data, director: Worker, created: bool
) -> list[str]:
    """Every changed norm through `battery_norms.set_norm`; the journal lines of the changes.

    A new card writes a row for each norm it is given (none for one
    «не задана»). An edit writes only the norms whose number moved; the date
    beside an unchanged norm writes nothing. A typed date is kept; with none,
    `set_norm` picks it -- the floor of the record for a task's first row, so a
    new card's norms run «від початку обліку» and a correction typed later
    reaches today, and today after that («КЯ-18c»). Every typed date is checked
    before any row is written, so a future one refuses the whole save rather
    than half of it.
    """
    planned: list[tuple[NormedTask, int | None, int | None, date | None]] = []
    for task, field, from_field in _NORM_FIELDS:
        new = getattr(data, field)
        old = None if created else getattr(bat, battery_norms.TASK_COLUMN[task])
        if created and new is None:
            continue
        if not created and new == old:
            continue
        starts = getattr(data, from_field, None)
        if starts is not None:
            battery_norms.check_valid_from(starts)
        planned.append((task, old, new, starts))
    # «БХ-2c»: a norm is a pay rule. Asked once, before the first row, and only
    # when a norm really moves; `update_battery_config` calls this before any
    # field of the card is assigned, so a refusal saves none of the payload.
    if planned:
        battery_norms.assert_may_set(director)
    lines: list[str] = []
    for task, old, new, starts in planned:
        written = await battery_norms.set_norm(db, bat, task, new, starts, director)
        if not created:
            lines.append(battery_norms.journal_line(bat.name, task, old, new, written))
    return lines


async def create_battery_config(db: AsyncSession, data, director: Worker) -> dict:
    # «БХ-2c»: a card is born with its norms, and a norm is a pay rule, so a
    # new card carrying one asks for the pay rules before anything is written.
    if data.norm is not None or data.norm_weld is not None:
        battery_norms.assert_may_set(director)
    # No length-on-the-label refusal any more («Ж-1e»): a name longer than one
    # line of the roll prints on two (`label_render.title_lines`), and the card
    # editor says how before anybody saves (`title_fit_report`).
    clash = await _name_clash(db, data.name)
    if clash is not None:
        raise HTTPException(status_code=400, detail=_clash_detail(data.name, clash))

    # The two norms are written as dated rows by `_write_norms` once the card
    # has an id; the columns are set here too, as the INSERT needs `norm`.
    bat = BatteryConfig(
        norm=data.norm,
        norm_weld=data.norm_weld,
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
        label_title_break=data.label_title_break,
        label_title_font=data.label_title_font,
    )
    await _check_title_setting(data.name, data)
    # Before the row is added to the session, so a form factor that contradicts
    # the cell is refused with a sentence instead of leaving a half-built card
    # for the request's rollback to clean up.
    await _apply_article(bat, data.name, db, given_parts(data))
    db.add(bat)
    # The lines need the battery's id, which only exists after a flush.
    await db.flush()
    await _replace_label_lines(db, bat.id, data.label_lines)
    await _write_norms(db, bat, data, director, created=True)

    if bat.cell_code:
        identity = f"елемент {bat.cell_code}, {bat.cells_series}S{bat.cells_parallel}P, ревізія {bat.revision:02d}"
        if not _by_scheme(bat):
            identity += ", назва не за схемою"
    else:
        identity = "артикул введено вручну"
    db.add(
        AdminActionLog(
            admin_name=director.full_name,
            action_type="Створення",
            description=f"Додав батарею «{data.name}» ({identity}; норма паяння {data.norm} шт., {_weld_note(data.norm_weld)}, {_sticker_note(data.preferred_label_kind)}, {_title_note(data)})",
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

    # «КЯ-18»: a changed norm is a dated row, and the column follows it.
    norm_lines = await _write_norms(db, bat, data, director, created=False)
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
    await _check_title_setting(bat.name, data)
    bat.label_title_break = data.label_title_break
    bat.label_title_font = data.label_title_font
    # Re-derived even though the name cannot have moved: a card named by hand
    # before its cell existed in the directory becomes structured on its next
    # save, without anybody being told to retype anything. Parts the request
    # carries win; none, and a name off the scheme, keeps what the card has.
    await _apply_article(bat, bat.name, db, given_parts(data), keep_stored=True)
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
            description=f"Змінив батарею «{bat.name}» (норма паяння {data.norm} шт., {_weld_note(data.norm_weld)}, активна={data.is_active}{box_note}, рядків на наклейці: {len(data.label_lines)}, {_sticker_note(data.preferred_label_kind)}, {_title_note(data)})",
        )
    )
    for line in norm_lines:
        db.add(
            AdminActionLog(
                admin_name=director.full_name, action_type="Редагування", description=line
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

    These rows are what the foreman book's write-off and the scan write-off
    («У-7») read — both by this card's id («Ж-4e») — and what «У-6» counts an
    order's components from.
    """
    bat = await _load_card(db, battery_id)

    material_ids = [line.material_id for line in components]
    if len(set(material_ids)) != len(material_ids):
        raise ValidationError(
            "Один і той самий матеріал названо в списку двічі - залиште один рядок із потрібною кількістю"
        )

    # Flushed before the inserts so the deleted rows have released
    # uq(battery_id, material_id) by the time the new ones claim it.
    await db.execute(delete(BatterySpec).where(_card_spec_rows(bat)))
    await db.flush()
    for line in components:
        db.add(
            BatterySpec(
                battery_id=bat.id,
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

    Full replacement, the same contract as the components above. Asks for
    `manage_pay_rates` beside the route's `manage_system` («БХ-2c»), checked
    before anything is deleted, so a refused list leaves the stored one.

    **Nothing computes with these rows yet** — the payroll that reads them is
    «З-7». They are stored and journalled; the panel has no editor for them
    yet.
    """
    assert_may_set_bonuses(director)
    bat = await _load_card(db, battery_id)

    posts = [line.specialization_code for line in bonuses]
    if len(set(posts)) != len(posts):
        raise ValidationError(
            "Одну й ту саму посаду названо в списку двічі - залиште один рядок із потрібною надбавкою"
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
                "renamed_by_name": copied_name(row.renamed_by_name, row.renamed_by_id),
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
    `ck_battery_configs_article_parts`). The bill of material goes with the
    card without being touched: it is keyed by the card's id alone since
    «Ж-4e», and the book's write-off finds the card under the old name too,
    through the `battery_renames` row written here
    (`card_ids_for_names`).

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
    clash = await _name_clash(db, new_name, other_than=battery_id)
    if clash is not None:
        # The same answer the create path gives for the same condition; the
        # unique index behind `name` covers the race with its own sentence.
        raise HTTPException(status_code=400, detail=_clash_detail(new_name, clash))

    # One transaction from here down: the card's new name and the record of
    # its old one land together, or the old name stops leading anywhere. The
    # bill of material is keyed by the card's id and has nothing to repoint;
    # `usage["specs"]` is the number of lines that stay with the card.
    # A name off the scheme keeps the card's parts: «-01» renamed to
    # «-01 (стрлк)» is still the same pack.
    await _apply_article(bat, new_name, db, keep_stored=True)
    # «Ж-1f»: a break counts the OLD name's words, so it goes back to
    # «Автоматично» rather than splitting the new name somewhere nobody chose.
    # The face is about the whole article and stays.
    break_note = ""
    if bat.label_title_break is not None:
        bat.label_title_break = None
        break_note = " Перенесення артикула на наклейці скинуто на «Автоматично»."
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
            description=f"Перейменував батарею «{old_name}» → «{new_name}» (позицій специфікації перенесено: {usage['specs']}). Виробіток за минулі зміни лишається під «{old_name}».{break_note}",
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
    """The card an article names right now, or None if there is no card.

    Its caller is the article builder's resolve route, which answers
    «такої картки ще немає» with None — a legal answer and not an error.
    """
    res = await db.execute(select(BatteryConfig.id).where(BatteryConfig.name == battery_name))
    return res.scalar_one_or_none()


async def card_ids_for_names(db: AsyncSession, names) -> dict[str, int]:
    """The card each recorded battery name stands for: {name: battery_id}.

    The foreman book records output by the battery's NAME
    (`work_logs.battery_name`, deliberately never rewritten by a rename),
    while a bill of material is keyed by the card's id («Ж-4e»). So the
    book's write-off asks this, once per report, which card each name is.

    A card's current name wins. A name no card carries any more is looked
    up in `battery_renames` — the newest rename away from it whose card still
    exists — because a report recorded before a rename and replayed after it
    (the tablet retries until the server answers) must charge the same
    materials it charged the first time. Read by the current name alone, the
    replay would compute zero for that battery and hand its materials back to
    the shelf as a «Коригування авто-списання» nobody made. A name that
    leads nowhere is simply absent from the answer.
    """
    wanted = {name for name in names if name}
    if not wanted:
        return {}
    current = await db.execute(
        select(BatteryConfig.name, BatteryConfig.id).where(BatteryConfig.name.in_(wanted))
    )
    found: dict[str, int] = dict(current.tuples().all())
    missing = wanted - set(found)
    if missing:
        renamed = await db.execute(
            select(BatteryRename.old_name, BatteryRename.battery_id)
            .where(BatteryRename.old_name.in_(missing), BatteryRename.battery_id.is_not(None))
            .order_by(BatteryRename.renamed_at.desc(), BatteryRename.id.desc())
        )
        for old_name, battery_id in renamed.tuples().all():
            if battery_id is not None:
                found.setdefault(old_name, battery_id)
    return found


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
    keyed by the card (`fk_battery_specs_battery` CASCADE), and the delete
    below names them explicitly so the count it returns is the count removed.
    Orphan rules — a material write-off attached to a battery nothing can
    show — are exactly the class of defect this repository keeps records about.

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
            detail=f"Картку «{name}» не можна видалити: до неї прив'язані інструкції без посади - "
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
    # explicitly by id, which `fk_battery_specs_battery` would cascade anyway
    # — explicit so `spec_count` is what left. `battery_renames` deliberately
    # survives — its `battery_id` is SET NULL and both names are stored, so
    # deleting the card does not delete the record that it was renamed.
    await db.execute(delete(BatterySpec).where(_card_spec_rows(bat)))
    # «КЯ-18»: `fk_battery_norms_battery` is RESTRICT, so a card's norm rows
    # are removed by name. Only here, and only because nothing was recorded
    # against this card: its norms never priced a day.
    norm_rows = (
        await db.execute(
            delete(BatteryNorm)
            .where(BatteryNorm.battery_id == battery_id)
            .returning(BatteryNorm.id)
        )
    ).all()
    await db.delete(bat)

    db.add(
        AdminActionLog(
            admin_name=director.full_name,
            action_type="Видалення",
            description=f"Видалив батарею «{name}» (рядків наклейки: {line_count}, "
            f"позицій у складській специфікації: {spec_count}, записів норм: {len(norm_rows)}). "
            f"Записів виробітку за нею не було.",
        )
    )
    try:
        await db.commit()
    except Exception:
        await db.rollback()
        raise
    return {"name": name, "label_lines": line_count, "specs": spec_count}
