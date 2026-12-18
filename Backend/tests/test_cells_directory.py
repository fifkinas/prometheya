"""The cell directory: what ships in it, what it refuses, and what retiring means.

Two of the five fields of «PRO-6S3P-21700-EVE50E-01» are rows in a dictionary
rather than characters somebody typed into a text field, and that is the whole
subject of this file. Before «Ж-1» the cell was part of one free-text name, and
the foreman tablet's brand filter was three string literals compiled into
`BatteryPicker.tsx` — one of which matched no card at all, so a chip that looked
like a filter emptied the picker instead. The chips are now the makers of the
cells the active cards are really built on, which is why the route test below
insists the answer is still a bare array: the tablet has read it that way since
it existed, and «Ж-1» adds fields inside the rows and nothing around them.

The rules pinned here, and where each of them comes from:

- **A cell's code never changes and its row is retired rather than deleted.**
  The code is spelled into every article built on it and `battery_configs.name`
  is the join key of every report, so the panel refuses a new code in one
  sentence and `fk_battery_configs_cell` refuses a DELETE underneath it.
- **`Li-ion` is a chemistry and never a manufacturer** (owner, 05.09.2026).
  Every cell this plant uses is lithium-ion, so a maker spelled that way would
  give every battery two manufacturers at once and the directory would stop
  answering the one question it exists for. Two tests hold that line: the makers
  directory is the owner's three, and a prismatic cell carries the chemistry in
  its own column with no maker at all.
- **A missing manufacturer is a state the plant is in, not a gap to fill in.**
  Three real cards name cells whose factory nobody here has written down, and the
  migration's capture path lifts an unknown code out of a legacy article with
  nothing to attach it to either. Both list as «Виробник не вказано».

The makers and the kinds are asserted as equality — three rows and seven, the
owner's decisions 11 and 12 of 05.09.2026 — because a fourth seeded row is
exactly the kind of change that should have to be argued for rather than
discovered. The cells are asserted by presence instead: that directory is meant
to grow on any database somebody opens the panel on, the P42A the plant buys
from Molicel being the first row expected to arrive.
"""

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from api.routers.director import BatteryCellPayload
from core.battery_article import ArticleParts, compose
from core.errors import ConflictError, ValidationError
from database.models import BatteryCell, BatteryConfig, CellManufacturer, MaterialKind
from services import director_cells
from services.director_cells import MANUFACTURER_UNKNOWN

pytestmark = pytest.mark.db

# What the migration seeds, spelled out here rather than imported from it. The
# migration's constants and the database it produced would agree with each other
# whatever either of them said; these three tuples are the owner's decisions of
# 05.09.2026, and they are what the rows are actually being checked against.
SEEDED_MANUFACTURERS = (("eve", "EVE"), ("samsung", "Samsung"), ("molicel", "Molicel"))
SEEDED_CELLS = (("EVE50E", "eve", "EVE", "21700"), ("50S", "samsung", "Samsung", "21700"))
SEEDED_KINDS = (
    ("connector", "Конектор"),
    ("balancer", "Балансир"),
    ("wire", "Провід"),
    ("weld_strip", "Стрічка для зварювання"),
    ("insulation", "Ізоляція"),
    ("heat_shrink", "Термоусадка"),
    ("holder", "Холдер"),
)
# The three that «Ж-1» added to the plan's four (owner, decision 12). Each has
# its own sheet in all seventeen preparation workbooks, its own instruction
# workbook, or its own geometry in the 3D model — parts the plant fits, not
# categories somebody imagined.
KINDS_THE_CONSTRUCTOR_ADDED = (
    ("insulation", "Ізоляція"),
    ("heat_shrink", "Термоусадка"),
    ("holder", "Холдер"),
)

# Names a maker must never be spelled with, in the shape the directory would
# store them in. All of them are chemistries: what the reference workbook bands
# its rows by, because nobody wrote the factory down.
CHEMISTRIES = {"li-ion", "liion", "li ion", "lifepo4"}


def _cell_form(code: str, form_factor: str = "21700", **typed: object) -> BatteryCellPayload:
    """The cell form as the panel posts it, with only the fields a test is about.

    The router's own request model rather than a stand-in class: every length on
    it is a request bound and the refusals that matter are the service's, so a
    hand-rolled payload here would be a fourth opinion about what the form may
    carry.
    """
    return BatteryCellPayload(code=code, form_factor=form_factor, **typed)


async def _card_on(
    db: AsyncSession, cell: dict, *, series: int = 6, parallel: int = 3
) -> BatteryConfig:
    """A battery card built on this cell, spelled the way the schema demands.

    Through `compose()` and not an f-string, because
    `ck_battery_configs_article_parts` compares the stored name against exactly
    that composition in SQL: a fixture spelling it by hand would either be
    refused by the database or stop being right the day the grammar moves.
    """
    parts = ArticleParts(
        cells_series=series,
        cells_parallel=parallel,
        form_factor=cell["form_factor"],
        cell_code=cell["code"],
        revision=1,
    )
    card = BatteryConfig(
        name=compose(parts),
        norm=1,
        cells_series=parts.cells_series,
        cells_parallel=parts.cells_parallel,
        form_factor=parts.form_factor,
        cell_code=parts.cell_code,
        revision=parts.revision,
    )
    db.add(card)
    await db.flush()
    return card


# ---------------------------------------------------------------------------
# What the migration put in the three dictionaries
# ---------------------------------------------------------------------------


async def test_the_two_cells_the_live_cards_are_built_on_are_in_the_directory(db):
    """Both seeds, with the maker resolved the way the panel prints it.

    `manufacturer` and `manufacturer_code` are two different answers: the code is
    what the form preselects, the name is what a person reads. Both are checked
    because the outer join that produces the name is the half that can silently
    go missing — and a cell listed under the wrong maker is a filter chip on the
    tablet pointing at somebody else's batteries.
    """
    listed = {row["code"]: row for row in await director_cells.list_cells(db)}

    for code, maker_code, maker_name, form_factor in SEEDED_CELLS:
        assert code in listed, f"{code} is one of the two cells the migration seeds"
        assert listed[code]["manufacturer_code"] == maker_code
        assert listed[code]["manufacturer"] == maker_name
        assert listed[code]["form_factor"] == form_factor


async def test_the_makers_directory_is_the_owners_three_and_never_names_a_chemistry(db):
    """Decision 11 of 05.09.2026, in the table it was decided about.

    The owner first answered that «Li-ion» was a manufacturer, then asked what
    «chemistry» meant; once it was spelled out — every cell this plant uses is
    lithium-ion, so a maker of that name would give every battery two
    manufacturers at once and the directory would stop answering «чиї це елементи»
    — he took the other option. The reference workbook still bands its fourth
    group by chemistry, and an importer or a director reading that band as a
    factory is the way the wrong answer comes back, so the refusal is checked over
    the whole table rather than over the seeds.

    Molicel is named on its own line because it is the seed that looks like a
    mistake: it arrives with no cell under it. That is correct — the directory
    answers whose cells these are, and the P42A the plant buys is a row the
    director types in with its electrical values, not one a migration invents.
    """
    rows = (
        (
            await db.execute(
                select(CellManufacturer).order_by(
                    CellManufacturer.display_order, CellManufacturer.id
                )
            )
        )
        .scalars()
        .all()
    )

    assert [(maker.code, maker.name) for maker in rows] == list(SEEDED_MANUFACTURERS), (
        "the makers directory should hold exactly what the migration seeded -- a fourth row "
        "is either a seed nobody argued for or a maker typed into this database by hand"
    )
    assert "Molicel" in {maker.name for maker in rows}

    smuggled = [
        maker.name
        for maker in rows
        if maker.name.casefold() in CHEMISTRIES or maker.code.casefold() in CHEMISTRIES
    ]
    assert not smuggled, (
        f"a chemistry became a manufacturer: {smuggled}. Every cell here is lithium-ion, so "
        "such a row gives every battery two makers at once -- chemistry is a column on the cell"
    )


async def test_the_kinds_of_part_are_the_seven_the_plant_actually_fits(db):
    """Decision 12 of 05.09.2026: seven kinds, not the four the plan was written with.

    The three that joined are checked by name as well as by count, because they
    are the ones with evidence behind them rather than a taxonomy: insulation and
    heat shrink have a sheet of their own in all seventeen preparation workbooks,
    the holder has its own instruction workbook and its own group in the 3D
    model. A count alone would pass if all three were replaced by three others.
    """
    rows = (
        (
            await db.execute(
                select(MaterialKind).order_by(MaterialKind.display_order, MaterialKind.id)
            )
        )
        .scalars()
        .all()
    )
    seeded = [(kind.code, kind.label_uk) for kind in rows]

    assert seeded == list(SEEDED_KINDS), (
        "the kinds directory should hold exactly what the migration seeded -- an eighth row "
        "is either a seed nobody argued for or a kind added on this database by hand"
    )
    for kind in KINDS_THE_CONSTRUCTOR_ADDED:
        assert kind in seeded


# ---------------------------------------------------------------------------
# What the directory refuses
# ---------------------------------------------------------------------------


async def test_a_lowercase_cell_code_is_refused_by_the_panel_and_by_the_schema(db, make_worker):
    """«eve50e» is not «EVE50E», and one card under each name is two in every report.

    Twice over, deliberately (invariant 9). The panel's refusal is the sentence a
    director can act on; `ck_battery_cells_code` is the floor under it, and the
    floor is what holds against the script or the psql session that will
    eventually write here without going through the form.
    """
    director = await make_worker(role="super_admin")
    typed = _cell_form("eve50e")

    with pytest.raises(ValidationError) as refusal:
        await director_cells.create_cell(db, typed, director)

    assert refusal.value.status_code == 422
    assert refusal.value.detail.startswith("Код елемента")
    stored = await db.execute(select(BatteryCell).where(BatteryCell.code == "eve50e"))
    assert stored.scalar_one_or_none() is None, "a refused create must write nothing"

    db.add(BatteryCell(code="eve50e", form_factor="21700"))
    with pytest.raises(IntegrityError):
        await db.flush()
    await db.rollback()


async def test_a_cells_code_never_changes_and_the_rest_of_the_form_is_not_half_saved(
    db, make_worker
):
    """The code is part of every article built on the cell, so the edit says no.

    Refused rather than ignored, and the second half of the test is why that
    distinction is worth a test: a director who typed a new code is trying to do
    something, and saving the other eight fields while silently keeping the old
    code would leave them believing the rename worked. Nothing on the form lands.
    """
    director = await make_worker(role="super_admin")
    created = await director_cells.create_cell(
        db, _cell_form("TSTCELL", manufacturer_code="eve", model="INR21700-50E"), director
    )

    renamed = _cell_form("TSTCEL2", manufacturer_code="eve", model="INR21700-50G")
    with pytest.raises(ValidationError) as refusal:
        await director_cells.update_cell(db, created["id"], renamed, director)

    assert refusal.value.detail == "Код елемента не змінюється: він є частиною артикулів"
    row = (
        await db.execute(select(BatteryCell).where(BatteryCell.id == created["id"]))
    ).scalar_one()
    assert row.code == "TSTCELL"
    assert row.model == "INR21700-50E"


async def test_a_cell_a_card_is_built_on_cannot_be_deleted(db, make_worker):
    """409 and a sentence naming retirement, not a constraint name.

    Both halves are here because the refusal has to be a rule and not an
    accident: a cell nothing is built on is deleted without ceremony — that is
    the code typed wrong on Monday and noticed on Tuesday, and the only case
    deletion exists for — while the one a card spells is refused, and the card
    that refused it keeps its article. `fk_battery_configs_cell` is RESTRICT and
    would refuse it anyway; what the service adds is the way out.
    """
    director = await make_worker(role="super_admin")
    free = await director_cells.create_cell(
        db, _cell_form("TSTFREE", manufacturer_code="eve"), director
    )
    used = await director_cells.create_cell(
        db, _cell_form("TSTUSED", manufacturer_code="eve"), director
    )
    card = await _card_on(db, used)

    gone = await director_cells.delete_cell(db, free["id"], director)
    assert gone["code"] == "TSTFREE"

    with pytest.raises(ConflictError) as refusal:
        await director_cells.delete_cell(db, used["id"], director)

    assert refusal.value.status_code == 409
    assert refusal.value.detail == (
        "Елемент використовується в картках батарей - виведіть його з ужитку"
    )
    survivor = await db.execute(select(BatteryCell).where(BatteryCell.code == "TSTUSED"))
    assert survivor.scalar_one_or_none() is not None
    await db.refresh(card)
    assert card.cell_code == "TSTUSED"


# ---------------------------------------------------------------------------
# Retirement, and the two ways a cell can have no maker
# ---------------------------------------------------------------------------


async def test_retiring_a_cell_takes_it_out_of_the_constructor_and_leaves_the_cards_alone(
    db, make_worker
):
    """The repair the delete refusal points at, and the reason it is safe.

    Retirement touches nothing that already exists: the code is inside the card's
    name, so the card keeps its article, keeps printing and keeps counting, and
    the cell simply stops being offered for new ones. The directory screen asks
    for the retired rows explicitly, because retirement is reversible and a row
    has to be reachable to be reversed.
    """
    director = await make_worker(role="super_admin")
    created = await director_cells.create_cell(
        db, _cell_form("TSTCELL", manufacturer_code="eve"), director
    )
    card = await _card_on(db, created)

    retired = await director_cells.set_cell_active(db, created["id"], False, director)
    assert retired["is_active"] is False

    offered = {row["code"] for row in await director_cells.list_cells(db)}
    assert "TSTCELL" not in offered, "the constructor's picker reads this list"
    whole = {row["code"] for row in await director_cells.list_cells(db, include_retired=True)}
    assert "TSTCELL" in whole, "«Довідник елементів» has to be able to bring it back"

    await db.refresh(card)
    assert card.name == "PRO-6S3P-21700-TSTCELL-01"
    assert card.cell_code == "TSTCELL"
    assert card.is_active is True


async def test_a_cell_captured_out_of_a_legacy_name_is_listed_with_no_maker(db):
    """What the migration's capture path leaves behind, seen from the panel.

    An unknown cell code lifted out of a legacy article arrives as a row with no
    manufacturer and `is_active = false`: evidence that such a cell existed,
    never permission to build new cards on it. It is invisible in the
    constructor and present in the directory, and its maker slot says so in
    words instead of leaving a renderer to invent its own wording for a null.
    """
    db.add(BatteryCell(code="P42A", manufacturer_code=None, form_factor="21700", is_active=False))
    await db.flush()

    offered = {row["code"] for row in await director_cells.list_cells(db)}
    assert "P42A" not in offered

    listed = {row["code"]: row for row in await director_cells.list_cells(db, include_retired=True)}
    assert listed["P42A"]["manufacturer_code"] is None
    assert listed["P42A"]["manufacturer"] == MANUFACTURER_UNKNOWN
    # Pinned as text once: two screens print this slot — the directory and the
    # card's cell picker — and `docs/database.md` quotes the same sentence.
    assert MANUFACTURER_UNKNOWN == "Виробник не вказано"


async def test_a_prismatic_cell_is_lithium_ion_with_no_maker_at_all(db, make_worker):
    """The other half of decision 11, from the director's side of the form.

    Three cards the plant already builds — «PRO-6S1P-330-29AH-01» and its two
    siblings — are the prismatic band, and the workbook labels that band by
    chemistry because nobody wrote the factory down. So the cell is entered with
    its chemistry and without a maker, which has to be possible at all
    (`battery_cells.manufacturer_code` is nullable for exactly these rows) and
    has to leave the makers directory alone: naming the factory later is a row
    typed into «Виробники комірок», not a chemistry quietly becoming one.
    """
    director = await make_worker(role="super_admin")

    created = await director_cells.create_cell(
        db, _cell_form("35AH", form_factor="SHP320", chemistry="Li-ion"), director
    )

    assert created["manufacturer_code"] is None
    assert created["chemistry"] == "Li-ion"
    assert created["manufacturer"] == MANUFACTURER_UNKNOWN

    listed = {row["code"]: row for row in await director_cells.list_cells(db)}
    assert listed["35AH"]["manufacturer"] == MANUFACTURER_UNKNOWN
    makers = {maker["code"] for maker in await director_cells.list_cell_manufacturers(db)}
    assert not makers & CHEMISTRIES, "the chemistry stays a column and never becomes a maker"


async def test_typing_a_retired_maker_again_brings_the_row_back(db, make_worker):
    """A revive, like `create_weight_unit`, and for the same reason.

    A retired maker is on no screen in «Ж-1», so refusing it as a duplicate would
    name a row the director has no way to reach. What comes back is the stored
    row and the stored spelling: a revive is not a rename, that name is what
    every cell under this code already renders as, and `uq_cell_manufacturers_name`
    is what stops two spellings of one maker splitting a filter chip into two
    piles on the tablet.
    """
    director = await make_worker(role="super_admin")
    planted = CellManufacturer(code="lishen", name="Lishen", is_active=False)
    db.add(planted)
    await db.flush()

    revived = await director_cells.create_cell_manufacturer(db, "lishen", director)

    assert revived["id"] == planted.id, "a second row would collide with uq_cell_manufacturers_code"
    assert revived["is_active"] is True
    assert revived["name"] == "Lishen"
    assert "lishen" in {maker["code"] for maker in await director_cells.list_cell_manufacturers(db)}


# ---------------------------------------------------------------------------
# What the tablet gets
# ---------------------------------------------------------------------------


async def test_the_foreman_picker_gets_a_bare_array_that_now_names_the_maker(
    db, client, make_worker, auth_cookie
):
    """The route the whole dictionary was built for, in the shape it has to keep.

    A bare array and not `{"status": ..., "data": ...}`: `foreman.api.ts` hands
    the body straight to `validateList` and the tablet has read it that way since
    it existed, so «Ж-1» adds fields inside the rows and nothing around them.

    The second card is the one that matters more than the first. Its cell has no
    maker, and an inner join would drop it — invariant 3 in a smaller table —
    which is to say it would take that battery off the picker and out of the
    shift being recorded, silently. Null is a real answer here and the tablet
    draws «Інші» for it.
    """
    director = await make_worker(role="super_admin")
    foreman = await make_worker(role="sub_admin")
    known = await director_cells.create_cell(
        db, _cell_form("TSTCELL", manufacturer_code="eve"), director
    )
    nameless = await director_cells.create_cell(db, _cell_form("TSTNONE"), director)
    with_maker = await _card_on(db, known)
    without_maker = await _card_on(db, nameless)

    res = await client.get("/api/v1/foreman/batteries/active", headers=auth_cookie(foreman))

    assert res.status_code == 200, res.text
    body = res.json()
    assert isinstance(body, list), "the tablet parses this as a list and always has"
    rows = {row["name"]: row for row in body}

    assert rows[with_maker.name]["manufacturer"] == "EVE"
    assert rows[with_maker.name]["cell_code"] == "TSTCELL"
    assert rows[without_maker.name]["manufacturer"] is None
    assert rows[without_maker.name]["cell_code"] == "TSTNONE"
