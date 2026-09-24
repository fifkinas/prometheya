"""The battery card once its name became five facts («Ж-1»).

A card used to be a name somebody typed, a norm and a weight. Since 05.09.2026
the name is also the card's identity — S, P, the form factor, the cell and the
revision — derived by the server from the string on every write. That turns four
ordinary edits into decisions the plant has to live with, and each of them is
what a test below exists to hold:

- **The article does not change inside the card** (owner, 05.09.2026). Every
  work log, print row and report joins output by `battery_configs.name`, so a
  save that quietly rewrote it would split one product's history in two with
  nothing recording that it had happened. The one door out is «Перейменувати»,
  which repoints the bill of material, writes the old name down and leaves the
  output already recorded exactly where it is.
- **A card the grammar cannot read is still a card.** The twelve cards the plant
  had were typed before any scheme existed, and one naming a cell the directory
  has never heard of has to print, count and pay as it always did: five NULL
  parts and a name that comes back byte for byte.
- **Twenty-seven characters is the roll and not a preference.** The form factor
  widened to `[A-Z0-9]{3,8}` for the prismatic band on 05.09.2026, and with it
  the arithmetic that used to bound a composed article disappeared — so the
  refusal has to happen where a name is written rather than be assumed.
- **Components and bonuses are replaced wholesale.** A line left out of the list
  is a line deleted, which is the only contract under which «я прибрав конектор»
  can be expressed at all without a second call the screen has no reason to make.

Everything here goes through `services/director_batteries` rather than the
routes, except where the route IS the subject: the `code` the panel branches on
instead of matching Ukrainian text, and the resolver that reads a three-digit
revision off a shop-floor sheet onto the card that already exists.
"""

import uuid
from decimal import Decimal

import pytest
from fastapi import HTTPException
from pydantic import ValidationError as PayloadRefused
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from api.routers.director import (
    BatteryBonusPayload,
    BatteryComponentPayload,
    BatteryConfigPayload,
    BatteryLabelLinePayload,
)
from core.battery_article import SPEC_TITLE_MAX, parse
from core.errors import ValidationError
from database.models import (
    AdminActionLog,
    BatteryCell,
    BatteryConfig,
    BatteryRename,
    BatteryRoleBonus,
    BatterySpec,
    Material,
    MaterialKind,
    Specialization,
    WorkLog,
)
from services import director_batteries

pytestmark = pytest.mark.db

# The plant's own article, on the cell `e8b3d5f2a7c4` seeds. Written out rather
# than composed from `ArticleParts`, because half of what these tests check is
# that the string and the five columns say the same thing — and a test that
# spelled the string with the code under test could not tell.
CARD = "PRO-6S3P-21700-EVE50E-01"

# A code the migration deliberately does NOT seed (plan B4): it is on no live
# card, and `scripts/check_migration_repairs.py` uses it as the unknown cell that
# proves the capture path. So it is also the honest way to write «a card naming a
# cell the directory has never heard of» here.
UNKNOWN_CELL = "P42A"
UNKNOWN_CELL_CARD = "PRO-6S3P-21700-P42A-01"

# The prismatic band, whose form factor is neither four digits nor five
# (owner, 05.09.2026). Six characters, which is the whole point of B3.
PRISMATIC = "PRO-6S1P-SHP320-35AH-01"


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def make_cell(db):
    """A row in the cell directory — the seeded one, or written if it is absent.

    `EVE50E` and `50S` ship with `e8b3d5f2a7c4`, so on a migrated database this
    hands back the plant's own rows and the articles below are the plant's own
    articles. It writes a row only where no seed reaches: the prismatic cells
    arrive in `battery_cells` when a card naming one is captured, and nothing in
    this suite has captured anything.

    Get-or-create rather than a plain insert, because `uq_battery_cells_code`
    would refuse the second kind on the database the first kind runs against.
    """

    async def _make(code: str, form_factor: str = "21700", **fields) -> BatteryCell:
        found = (
            await db.execute(select(BatteryCell).where(BatteryCell.code == code))
        ).scalar_one_or_none()
        if found is not None:
            return found
        cell = BatteryCell(code=code, form_factor=form_factor, is_active=True, **fields)
        db.add(cell)
        await db.flush()
        return cell

    return _make


@pytest.fixture
def make_material(db):
    """A shelf, with a name no other test in the run can be holding.

    `ix_materials_name` is unique, and the suite is one transaction per test
    against a database that other people's rows also live in.
    """

    async def _make(label: str, **fields) -> Material:
        material = Material(
            name=f"{label} {uuid.uuid4().hex[:6]}",
            unit=fields.pop("unit", "шт"),
            current_stock=fields.pop("current_stock", Decimal("100")),
            **fields,
        )
        db.add(material)
        await db.flush()
        return material

    return _make


@pytest.fixture
def make_post(db):
    """A post in «Довідник посад», which a bonus row points at.

    `fk_battery_role_bonuses_specialization` is RESTRICT, so a bonus needs a real
    dictionary row and not a string. A generated code, for the reason the
    materials above get one.
    """

    async def _make(label: str) -> Specialization:
        post = Specialization(
            code=f"post_{uuid.uuid4().hex[:8]}",
            label_uk=label,
            display_order=900,
        )
        db.add(post)
        await db.flush()
        return post

    return _make


def _card(name: str, **fields) -> BatteryConfigPayload:
    """The payload both card routes hand the service, with only the article set.

    The real request model rather than a stand-in: everything below then edits a
    card through the same object the browser fills in, and a field that gains a
    default or a validator reaches these tests instead of a private copy of the
    shape it used to have.
    """
    return BatteryConfigPayload(name=name, **fields)


def _lines(*pairs: tuple[str, str]) -> list[BatteryLabelLinePayload]:
    return [BatteryLabelLinePayload(label=label, value=value) for label, value in pairs]


async def _stored(db, name: str) -> BatteryConfig | None:
    return (
        await db.execute(select(BatteryConfig).where(BatteryConfig.name == name))
    ).scalar_one_or_none()


async def _parts_of(db, name: str) -> tuple:
    """The five identity columns of a stored card, in the order the name spells."""
    card = await _stored(db, name)
    assert card is not None, name
    return (
        card.cells_series,
        card.cells_parallel,
        card.form_factor,
        card.cell_code,
        card.revision,
    )


async def _the_directory_has_no(db, code: str) -> None:
    """Stated as a precondition, so its absence fails legibly.

    A cell left behind by something else would turn «the constructor cannot read
    this card» into «the constructor read it fine», and the assertion that failed
    would be about NULL columns rather than about the row that should not exist.
    """
    found = (
        await db.execute(select(BatteryCell).where(BatteryCell.code == code))
    ).scalar_one_or_none()
    assert found is None, (
        f"{code} is in battery_cells, and these tests need it absent -- it is seeded by "
        "nothing and is the unknown code check_migration_repairs.py captures"
    )


# ---------------------------------------------------------------------------
# The article, and the five columns that are the same fact written twice
# ---------------------------------------------------------------------------


async def test_a_composed_article_is_stored_beside_the_parts_it_spells(db, make_worker, make_cell):
    """The name and the five parts are written together or not at all.

    `ck_battery_configs_article_parts` refuses a row in which they disagree, and
    the browser never sends the parts — the server derives them from the name on
    every write. So this is the whole of the create path in one assertion: what
    the director typed into the builder came back out of the columns a report
    will later group by.
    """
    director = await make_worker(role="super_admin")
    await make_cell("EVE50E")

    created = await director_batteries.create_battery_config(db, _card(CARD), director)

    assert created["name"] == CARD
    assert (
        created["cells_series"],
        created["cells_parallel"],
        created["form_factor"],
        created["cell_code"],
        created["revision"],
    ) == (6, 3, "21700", "EVE50E", 1)
    assert await _parts_of(db, CARD) == (6, 3, "21700", "EVE50E", 1)


async def test_a_card_naming_a_cell_nobody_has_entered_keeps_its_name_and_gets_no_parts(
    db, make_worker
):
    """Five NULLs is a legal answer, and the name is not touched to make it neater.

    The plant had twelve cards before any scheme existed and three of them are
    the prismatic band; a card the constructor cannot take apart still has to
    print, still has to count and still has to pay. The name is compared byte for
    byte on purpose — it is the join key of every report, and «tidying» it here
    would be this write inventing a second product.
    """
    director = await make_worker(role="super_admin")
    await _the_directory_has_no(db, UNKNOWN_CELL)

    created = await director_batteries.create_battery_config(db, _card(UNKNOWN_CELL_CARD), director)

    assert created["name"] == UNKNOWN_CELL_CARD
    assert await _parts_of(db, UNKNOWN_CELL_CARD) == (None, None, None, None, None)


async def test_a_form_factor_that_contradicts_the_cell_is_refused_before_the_card_exists(
    db, make_worker, make_cell
):
    """«PRO-6S3P-18650-EVE50E-01» names one cell and two form factors.

    The article would parse and the parts would round-trip — the grammar has no
    opinion about which cell is which shape — so the only reader that can catch
    it is the one holding the directory. Refused rather than stored with the
    name's spelling, because `battery_cells.form_factor` is what the label lines
    and «Ж-4»'s stock deduction will read, and a card claiming a shape its own
    cell does not have is two answers to one question.

    The refusal names both shapes and the cell, because the repair is a choice
    between two rows and the director has to be told which two.
    """
    director = await make_worker(role="super_admin")
    await make_cell("EVE50E")
    contradiction = "PRO-6S3P-18650-EVE50E-01"

    with pytest.raises(ValidationError) as refusal:
        await director_batteries.create_battery_config(db, _card(contradiction), director)

    assert refusal.value.status_code == 422
    assert "18650" in refusal.value.detail
    assert "EVE50E" in refusal.value.detail
    assert "21700" in refusal.value.detail
    assert await _stored(db, contradiction) is None, "the card was half-built and then abandoned"


async def test_a_form_factor_six_characters_wide_round_trips_and_stores_its_parts(
    db, make_worker, make_cell
):
    """Amendment B3: the prismatic band, which the old shape could not spell.

    `ck_battery_*_form_factor` read `^[0-9]{4,5}$` until 05.09.2026, and three of
    the plant's own cards are «PRO-6S1P-330-29AH-01», «PRO-6S1P-SHP320-35AH-01»
    and «PRO-6S1P-SY330-29AH-01». Because the migration lifts a cell code out of
    a name only when the WHOLE name parses, the narrow shape would have kept
    cells `29AH` and `35AH` out of the directory and left those three cards
    without parts for good — not for a release, but permanently.

    Both halves are asserted: the grammar reads it, and the card stores what the
    grammar read. A widening that reached `core/battery_article.py` and not the
    CHECK would pass the first and fail the second on an IntegrityError.
    """
    director = await make_worker(role="super_admin")
    await make_cell("35AH", form_factor="SHP320", chemistry="Li-ion")

    parts = parse(PRISMATIC)
    assert parts is not None and parts.form_factor == "SHP320"
    assert len(parts.form_factor) == 6

    created = await director_batteries.create_battery_config(db, _card(PRISMATIC), director)

    assert created["form_factor"] == "SHP320"
    assert await _parts_of(db, PRISMATIC) == (6, 1, "SHP320", "35AH", 1)


async def test_an_article_one_character_too_long_for_the_roll_is_refused_by_the_service(
    db, make_worker
):
    """Twenty-eight characters, refused in the sentence that names the label.

    The bound used to be arithmetic — two digits of S, two of P, five of form
    factor, seven of cell code and two of revision compose at most 27, which is
    what `plan_label` accepts for the 58×40 title. Widening the form factor took
    that guarantee away and nothing in the constructor moved: the longest article
    the grammar now allows is thirty characters. So the guard sits in front of
    every write of a name, composed or typed, and it says which roll refused and
    by how much rather than reporting that a field is invalid.

    `model_construct` because the request model's own `max_length` is the outer
    floor and would answer first, in pydantic's English. The service's refusal
    has to exist under it for everything that does not come through that model —
    a script, a psql session, «Ж-3»'s importer.
    """
    director = await make_worker(role="super_admin")
    too_long = "PRO-9S9P-ABCDEFGH-ABCDEFG-01"
    assert len(too_long) == SPEC_TITLE_MAX + 1
    assert parse(too_long) is not None, "the grammar is happy with it -- the roll is not"

    with pytest.raises(ValidationError) as refusal:
        await director_batteries.create_battery_config(
            db, BatteryConfigPayload.model_construct(name=too_long), director
        )

    assert refusal.value.status_code == 422
    assert "28 символів" in refusal.value.detail
    assert "58×40" in refusal.value.detail
    assert str(SPEC_TITLE_MAX) in refusal.value.detail
    assert await _stored(db, too_long) is None

    with pytest.raises(PayloadRefused):
        BatteryConfigPayload(name=too_long)


@pytest.mark.asyncio
async def test_a_card_named_by_hand_is_refused_as_a_name_not_as_an_article(db, make_worker):
    """«Р-3», 24.09.2026: the refusal has to name what the person actually typed.

    A card may be named by hand and never parse as an article — that door has
    been open since the constructor shipped, and «Five NULLs is a legal and
    meaningful answer» is what `_apply_article` says about it. The refusal did
    not know that. A thirty-character hand-typed name used to be answered with
    «Скоротіть артикул — наприклад, код елемента або форм-фактор», which sends the
    person looking for a cell code and a form factor the name does not contain.
    """
    director = await make_worker(role="super_admin")
    too_long = "Літій-іонний-акумулятор-3S4P"
    assert len(too_long) == SPEC_TITLE_MAX + 1
    assert parse(too_long) is None, "this is a name, not an article"

    with pytest.raises(ValidationError) as refusal:
        await director_batteries.create_battery_config(
            db, BatteryConfigPayload.model_construct(name=too_long), director
        )

    assert refusal.value.status_code == 422
    assert refusal.value.detail.startswith("Назва")
    assert "Артикул" not in refusal.value.detail
    assert "28 символів" in refusal.value.detail
    assert "58×40" in refusal.value.detail
    assert await _stored(db, too_long) is None


@pytest.mark.asyncio
async def test_a_battery_without_an_article_saves_under_the_name_it_was_given(db, make_worker):
    """«Р-3»: «нельзя создать батарею без артикула» — you can, and here it is.

    The owner reported it as impossible because of what the only door was called.
    «Ввести артикул вручну» reads as «type the article yourself», not as «this
    card may have no article at all». The button says so now; what the server
    does has not changed, and this test is what says it did not.
    """
    director = await make_worker(role="super_admin")
    name = f"Li-ion-3S4P-{uuid.uuid4().hex[:6]}"
    assert parse(name) is None

    await director_batteries.create_battery_config(
        db, BatteryConfigPayload(name=name, norm=4), director
    )

    card = await _stored(db, name)
    assert card is not None
    assert card.name == name
    # Five NULLs together: the card has no article, and nothing was invented.
    assert await _parts_of(db, name) == (None, None, None, None, None)


# ---------------------------------------------------------------------------
# The article is the card's identity, and identities do not get edited
# ---------------------------------------------------------------------------


async def test_the_article_cannot_be_edited_inside_the_card(db, make_worker, make_cell):
    """A different name in the card payload is refused, not applied.

    The catalogue's edit form carried the name as an ordinary field until
    05.09.2026, so correcting a typo there rewrote the join key of every report
    silently: output submitted yesterday stayed under the old string and nothing
    in the database could say the two were one product. The refusal names both
    ways out, because a director who typed a new article wants one of them.
    """
    director = await make_worker(role="super_admin")
    await make_cell("EVE50E")
    created = await director_batteries.create_battery_config(db, _card(CARD), director)

    with pytest.raises(ValidationError) as refusal:
        await director_batteries.update_battery_config(
            db, created["id"], _card("PRO-6S3P-21700-EVE50E-02"), director
        )

    assert refusal.value.code == "article_immutable"
    assert "Перейменувати" in refusal.value.detail
    assert "Нова ревізія" in refusal.value.detail
    card = await _stored(db, CARD)
    assert card is not None and card.id == created["id"], "the name moved anyway"


async def test_the_refusal_travels_with_the_code_the_panel_branches_on(
    db, client, make_worker, auth_cookie, make_cell
):
    """`code` beside `detail`, over HTTP, because that is where it is read.

    The panel offers «Перейменувати» and «Нова ревізія» on this refusal and has
    to recognise it to do so. Matching the Ukrainian sentence is what the
    registration form used to do, and it turns every wording fix into a silent
    behaviour change — so the tag is asserted on the wire rather than on the
    exception, which is the only place a browser can see it.
    """
    director = await make_worker(role="super_admin")
    await make_cell("EVE50E")
    created = await director_batteries.create_battery_config(db, _card(CARD), director)

    answer = await client.put(
        f"/api/v1/director/batteries/{created['id']}",
        json=_card("PRO-6S3P-21700-EVE50E-07").model_dump(),
        headers=auth_cookie(director),
    )

    assert answer.status_code == 422
    body = answer.json()
    assert body["code"] == "article_immutable"
    assert body["detail"], "a tag without a sentence is a refusal nobody can read"


async def test_the_same_parts_under_another_revision_are_a_second_card(db, make_worker, make_cell):
    """A variant is a new card, which is the other half of the immutability rule.

    Identity is S, P, the form factor, the cell and the revision — so the same
    four parts at revision 02 is a different battery and gets its own row, its
    own norm and its own output total. If this were refused as a duplicate, the
    rule «a different part is a new revision» would have nowhere to land.
    """
    director = await make_worker(role="super_admin")
    await make_cell("EVE50E")
    second = "PRO-6S3P-21700-EVE50E-02"

    first_card = await director_batteries.create_battery_config(db, _card(CARD), director)
    second_card = await director_batteries.create_battery_config(db, _card(second), director)

    assert first_card["id"] != second_card["id"]
    assert await _parts_of(db, CARD) == (6, 3, "21700", "EVE50E", 1)
    assert await _parts_of(db, second) == (6, 3, "21700", "EVE50E", 2)


async def test_the_same_article_twice_is_refused_in_ukrainian_naming_the_article(
    db, make_worker, make_cell
):
    """One article, one card. The pre-check answers; the index covers the race.

    `ix_battery_configs_name` is unique and has its own sentence in
    CONSTRAINT_MESSAGES, so two directors pressing save in the same second are
    still refused — this is the answer for the ordinary case, and it quotes the
    article so the director knows which of the two they are looking at.
    """
    director = await make_worker(role="super_admin")
    await make_cell("EVE50E")
    await director_batteries.create_battery_config(db, _card(CARD), director)

    with pytest.raises(HTTPException) as refusal:
        await director_batteries.create_battery_config(db, _card(CARD), director)

    assert refusal.value.status_code == 400
    assert CARD in refusal.value.detail
    assert "вже існує" in refusal.value.detail


async def test_a_hand_named_card_takes_its_parts_the_first_time_it_is_saved_after_its_cell_exists(
    db, make_worker, make_cell
):
    """The upgrade path nobody has to be told about.

    A card can be created naming a cell the directory does not hold — the
    prismatic cards are exactly that, and so is anything typed ahead of the
    dictionary. The parts are re-derived on every save rather than only on
    create, so the moment somebody adds «P42A» in «Елементи» the next ordinary
    save of that card links it, with no migration, no button and no instruction
    to retype the article.
    """
    director = await make_worker(role="super_admin")
    await _the_directory_has_no(db, UNKNOWN_CELL)
    created = await director_batteries.create_battery_config(db, _card(UNKNOWN_CELL_CARD), director)
    assert await _parts_of(db, UNKNOWN_CELL_CARD) == (None, None, None, None, None)

    await make_cell(UNKNOWN_CELL, form_factor="21700")
    await director_batteries.update_battery_config(
        db, created["id"], _card(UNKNOWN_CELL_CARD, norm=5), director
    )

    assert await _parts_of(db, UNKNOWN_CELL_CARD) == (6, 3, "21700", UNKNOWN_CELL, 1)


# ---------------------------------------------------------------------------
# Renaming: the one door out of the rule above
# ---------------------------------------------------------------------------


async def test_a_rename_repoints_the_bill_of_material_and_writes_the_old_name_down(
    db, make_worker, make_cell, make_material
):
    """What moves: the name, its parts, and the lines that describe the next one built.

    The specification is keyed by the card and says what goes into the battery
    that gets built tomorrow, so it follows the name. `battery_renames` is the
    only row in the database that can ever say the two names are one product —
    the reports legitimately carry both — and it cannot be reconstructed later
    from anything, which is why it is written here and not deferred with its
    reader.
    """
    director = await make_worker(role="super_admin", full_name="Директор Тест")
    await make_cell("EVE50E")
    typo = "PRO-6S3P-21700-EVE50E-11"
    created = await director_batteries.create_battery_config(db, _card(typo), director)
    connector = await make_material("Конектор XT60H-F")
    await director_batteries.replace_components(
        db,
        created["id"],
        [BatteryComponentPayload(material_id=connector.id, quantity_per_unit=Decimal("1"))],
        director,
    )

    moved = await director_batteries.rename_battery_config(db, created["id"], CARD, None, director)

    assert moved == {
        "old_name": typo,
        "new_name": CARD,
        "specs_repointed": 1,
        "work_log_shifts": 0,
    }
    assert await _parts_of(db, CARD) == (6, 3, "21700", "EVE50E", 1)

    spec = (
        await db.execute(select(BatterySpec).where(BatterySpec.battery_id == created["id"]))
    ).scalar_one()
    assert spec.battery_name == CARD, "the materials of this battery became unfindable"

    recorded = (
        await db.execute(select(BatteryRename).where(BatteryRename.battery_id == created["id"]))
    ).scalar_one()
    assert (recorded.old_name, recorded.new_name) == (typo, CARD)
    assert recorded.renamed_by_name == "Директор Тест"
    assert recorded.renamed_by_id == director.id


async def test_a_rename_is_journalled_saying_that_past_output_stays_behind(
    db, make_worker, make_cell
):
    """The journal line is the sentence a director is held to afterwards.

    A rename is the one edit whose consequence outlives the request: the reports
    carry two names until «Ж-1»'s deferred fold lands, and somebody reading the
    audit log in a fortnight has to find that written down rather than deduce it.
    """
    director = await make_worker(role="super_admin", full_name="Директор Тест")
    await make_cell("EVE50E")
    typo = "PRO-6S3P-21700-EVE50E-11"
    created = await director_batteries.create_battery_config(db, _card(typo), director)

    await director_batteries.rename_battery_config(db, created["id"], CARD, None, director)

    written = await db.execute(
        select(AdminActionLog).where(AdminActionLog.description.contains(f"«{typo}» → «{CARD}»"))
    )
    entry = written.scalars().one()
    assert entry.action_type == "Перейменування"
    assert entry.admin_name == "Директор Тест"
    assert "Виробіток за минулі зміни лишається" in entry.description


async def test_a_rename_leaves_the_output_already_recorded_under_the_old_name(
    db, make_worker, make_shift, make_cell
):
    """`work_logs` is not touched, and that is the whole point of the feature.

    Those rows are what the foreman submitted and what payroll was computed
    from. Rewriting them would silently restate the plant's own history — the
    shift that built «PRO-…-11» would come to say it built «PRO-…-01», and there
    would be no way to tell that from a shift that really did.
    """
    director = await make_worker(role="super_admin")
    foreman = await make_worker(role="senior")
    shift = await make_shift(foreman)
    await make_cell("EVE50E")
    typo = "PRO-6S3P-21700-EVE50E-11"
    created = await director_batteries.create_battery_config(db, _card(typo), director)
    db.add(
        WorkLog(
            shift_id=shift.id,
            worker_id=foreman.id,
            battery_name=typo,
            amount=7,
            task_type="solder",
        )
    )
    await db.flush()

    await director_batteries.rename_battery_config(db, created["id"], CARD, typo, director)

    logs = (await db.execute(select(WorkLog).where(WorkLog.shift_id == shift.id))).scalars().all()
    assert [(log.battery_name, log.amount) for log in logs] == [(typo, 7)]


async def test_a_card_with_output_demands_the_current_article_retyped(
    db, make_worker, make_shift, make_cell
):
    """A12: the confirmation weighs what the rename actually costs.

    With output behind it, the rename leaves a shift's work under a name the
    catalogue no longer carries — so the director retypes the current article to
    prove the dialog was read. The refusal has to come BEFORE anything is
    written, which is why the shift count is taken first and the same count is
    what the dialog quoted.
    """
    director = await make_worker(role="super_admin")
    foreman = await make_worker(role="senior")
    shift = await make_shift(foreman)
    await make_cell("EVE50E")
    typo = "PRO-6S3P-21700-EVE50E-11"
    created = await director_batteries.create_battery_config(db, _card(typo), director)
    db.add(
        WorkLog(
            shift_id=shift.id,
            worker_id=foreman.id,
            battery_name=typo,
            amount=4,
            task_type="weld",
        )
    )
    await db.flush()

    with pytest.raises(ValidationError) as refusal:
        await director_batteries.rename_battery_config(db, created["id"], CARD, None, director)

    assert refusal.value.status_code == 422
    assert "введіть поточний артикул повністю" in refusal.value.detail
    assert await _stored(db, CARD) is None

    moved = await director_batteries.rename_battery_config(db, created["id"], CARD, typo, director)

    assert moved["work_log_shifts"] == 1
    assert await _stored(db, typo) is None


async def test_a_card_nothing_was_ever_built_under_is_renamed_without_retyping_anything(
    db, make_worker, make_cell
):
    """The other half of A12, and the reason the rule is a count and not a flag.

    Copying twenty-four characters to fix a typo on a card that has produced
    nothing is heavier than the typo, and a confirmation people learn to click
    through has stopped being a confirmation. Nothing here is lost by renaming,
    so nothing is demanded.
    """
    director = await make_worker(role="super_admin")
    await make_cell("EVE50E")
    typo = "PRO-6S3P-21700-EVE50E-11"
    created = await director_batteries.create_battery_config(db, _card(typo), director)

    moved = await director_batteries.rename_battery_config(db, created["id"], CARD, None, director)

    assert moved["work_log_shifts"] == 0
    assert await _stored(db, CARD) is not None


# ---------------------------------------------------------------------------
# Taking the card away
# ---------------------------------------------------------------------------


async def test_deleting_a_card_removes_the_specification_by_id_and_by_name(
    db, make_worker, make_cell, make_material
):
    """Both keys, because `battery_specs` is written through two doors.

    The card's own editor writes `battery_id` and `battery_name` together; the
    warehouse screen writes the name alone, and it can do so for a battery whose
    card does not exist yet. A delete that read only the id would leave that
    second row behind — a material write-off rule attached to a battery no screen
    can show, reachable by `_consumption_for_output` and visible nowhere. Orphan
    rules are the defect class the delete was written for in the first place.
    """
    director = await make_worker(role="super_admin")
    await make_cell("EVE50E")
    created = await director_batteries.create_battery_config(db, _card(CARD), director)
    connector = await make_material("Конектор XT60H-F")
    await director_batteries.replace_components(
        db,
        created["id"],
        [BatteryComponentPayload(material_id=connector.id, quantity_per_unit=Decimal("1"))],
        director,
    )
    # The warehouse's own shape: the name, no id. Written after the components so
    # the wholesale replace above does not take it with it.
    strip = await make_material("Стрічка для зварювання")
    db.add(BatterySpec(battery_name=CARD, material_id=strip.id, quantity_per_unit=Decimal("2")))
    await db.flush()

    removed = await director_batteries.delete_battery_config(db, created["id"], director)

    assert removed["name"] == CARD
    assert removed["specs"] == 2, "one of the two doors into battery_specs was not read"
    left = (
        (await db.execute(select(BatterySpec).where(BatterySpec.battery_name == CARD)))
        .scalars()
        .all()
    )
    assert left == []
    assert await _stored(db, CARD) is None


# ---------------------------------------------------------------------------
# Components and bonuses: two lists, one contract
# ---------------------------------------------------------------------------


async def test_the_components_are_replaced_wholesale_so_a_line_left_out_is_deleted(
    db, make_worker, make_cell, make_material
):
    """The same contract the label lines have had since they existed (A1).

    It is the only shape under which «I removed the connector» is expressible at
    all without a second call the screen has no reason to make — which is why
    the list left the card's own PUT and became a resource of its own. Both
    columns are written on every row: the id is the join key from «Ж-1» on, and
    the name is what the warehouse still reads its bills of material by until
    «Ж-4» drops it.
    """
    director = await make_worker(role="super_admin")
    await make_cell("EVE50E")
    created = await director_batteries.create_battery_config(db, _card(CARD), director)
    connector = await make_material("Конектор XT60H-F")
    balancer = await make_material("Балансир JST XH2.54 7P")

    both = await director_batteries.replace_components(
        db,
        created["id"],
        [
            BatteryComponentPayload(material_id=connector.id, quantity_per_unit=Decimal("1")),
            BatteryComponentPayload(material_id=balancer.id, quantity_per_unit=Decimal("2.5")),
        ],
        director,
    )
    assert {line["material_id"] for line in both} == {connector.id, balancer.id}

    left = await director_batteries.replace_components(
        db,
        created["id"],
        [BatteryComponentPayload(material_id=connector.id, quantity_per_unit=Decimal("1"))],
        director,
    )

    assert [line["material_id"] for line in left] == [connector.id]
    rows = (
        (await db.execute(select(BatterySpec).where(BatterySpec.battery_id == created["id"])))
        .scalars()
        .all()
    )
    assert [(row.material_id, row.battery_name) for row in rows] == [(connector.id, CARD)]


async def test_a_component_carries_the_kind_the_picker_groups_it_by(
    db, make_worker, make_cell, make_material
):
    """`kind` travels with the line, and NULL is a real answer.

    The components editor groups one flat run of warehouse names into
    `<optgroup>`s, so the kind has to reach it — and every material the plant
    already has predates the dictionary, so «вид не вказано» is the state most
    of them are in and must not read as a line without a material.
    """
    director = await make_worker(role="super_admin")
    await make_cell("EVE50E")
    created = await director_batteries.create_battery_config(db, _card(CARD), director)
    kind = MaterialKind(code=f"kind_{uuid.uuid4().hex[:8]}", label_uk="Стяжка")
    db.add(kind)
    await db.flush()
    classified = await make_material("Стяжка нейлонова", unit="шт", kind=kind.code)
    unclassified = await make_material("Припій ПОС-61", unit="кг")

    listed = await director_batteries.replace_components(
        db,
        created["id"],
        [
            BatteryComponentPayload(material_id=classified.id, quantity_per_unit=Decimal("4")),
            BatteryComponentPayload(material_id=unclassified.id, quantity_per_unit=Decimal("0.05")),
        ],
        director,
    )

    by_id = {line["material_id"]: line for line in listed}
    assert by_id[classified.id]["kind"] == kind.code
    assert by_id[classified.id]["unit"] == "шт"
    assert by_id[unclassified.id]["kind"] is None


async def test_the_bonuses_are_replaced_wholesale_the_same_way(
    db, make_worker, make_cell, make_post
):
    """One premium per post per card, and the list is the whole answer.

    **Nothing computes with these rows yet** — the payroll that reads them is
    «З-7» — so what this pins is the storage contract, which is the part «З-7»
    will have to trust: a post dropped from the list is a post with no premium,
    not a post whose premium was left unchanged.
    """
    director = await make_worker(role="super_admin")
    await make_cell("EVE50E")
    created = await director_batteries.create_battery_config(db, _card(CARD), director)
    welder = await make_post("Зварник")
    solderer = await make_post("Паяльник")

    both = await director_batteries.replace_bonuses(
        db,
        created["id"],
        [
            BatteryBonusPayload(specialization_code=welder.code, bonus_kopecks=2050),
            BatteryBonusPayload(specialization_code=solderer.code, bonus_kopecks=1200),
        ],
        director,
    )
    assert {line["specialization_code"] for line in both} == {welder.code, solderer.code}

    left = await director_batteries.replace_bonuses(
        db,
        created["id"],
        [BatteryBonusPayload(specialization_code=welder.code, bonus_kopecks=2050)],
        director,
    )

    assert left == [{"specialization_code": welder.code, "bonus_kopecks": 2050}]
    rows = (
        (
            await db.execute(
                select(BatteryRoleBonus).where(BatteryRoleBonus.battery_id == created["id"])
            )
        )
        .scalars()
        .all()
    )
    assert [row.specialization_code for row in rows] == [welder.code]


def test_a_bonus_of_zero_is_refused_at_the_door_because_no_premium_is_an_absent_row():
    """Kopecks and `gt=0`: «no premium» is said by leaving the post out.

    A stored zero and a missing row would be two spellings of one fact, and
    «З-7» would have to decide which of them meant «this post earns nothing
    extra» — a decision nobody would ever have written down.
    """
    with pytest.raises(PayloadRefused):
        BatteryBonusPayload(specialization_code="welder", bonus_kopecks=0)


async def test_the_database_refuses_a_bonus_of_zero_however_it_arrives(
    db, make_worker, make_cell, make_post
):
    """The floor under the payload above, because the form is not the only writer.

    A rule about what the data may be belongs in the schema (invariant 9), and
    `ck_battery_role_bonuses_amount` has its own Ukrainian sentence in
    CONSTRAINT_MESSAGES so a script that reaches this is refused in words rather
    than with a 500.
    """
    director = await make_worker(role="super_admin")
    await make_cell("EVE50E")
    created = await director_batteries.create_battery_config(db, _card(CARD), director)
    post = await make_post("Зварник")

    db.add(
        BatteryRoleBonus(battery_id=created["id"], specialization_code=post.code, bonus_kopecks=0)
    )
    with pytest.raises(IntegrityError):
        await db.flush()
    await db.rollback()


# ---------------------------------------------------------------------------
# What already refers to the card — the numbers the dialogs quote
# ---------------------------------------------------------------------------


async def test_the_details_route_counts_what_already_refers_to_this_card(
    db, make_worker, make_shift, make_cell, make_material, make_post
):
    """Four numbers, read before anything is decided by them.

    The rename and delete dialogs quote these back at the director, and a
    confirmation that does not carry the real figures is a confirmation nobody
    reads twice. Output is counted in SHIFTS and by NAME — `work_logs.battery_name`
    is a string with no foreign key behind it and always has been — and the units
    beside it include scrap, because both were recorded under this name and the
    rename leaves both where they are.
    """
    director = await make_worker(role="super_admin", full_name="Директор Тест")
    foreman = await make_worker(role="senior")
    shift = await make_shift(foreman)
    await make_cell("EVE50E")
    typo = "PRO-6S3P-21700-EVE50E-11"
    created = await director_batteries.create_battery_config(
        db,
        _card(typo, label_lines=_lines(("Ємність", "15 Ah"), ("Напруга", "22,2 В"))),
        director,
    )
    connector = await make_material("Конектор XT60H-F")
    await director_batteries.replace_components(
        db,
        created["id"],
        [BatteryComponentPayload(material_id=connector.id, quantity_per_unit=Decimal("1"))],
        director,
    )
    post = await make_post("Зварник")
    await director_batteries.replace_bonuses(
        db,
        created["id"],
        [BatteryBonusPayload(specialization_code=post.code, bonus_kopecks=2050)],
        director,
    )
    # The typo is corrected before the shop builds anything, which is the case
    # A12 lets through without a retype — and it leaves a `renames` row for the
    # editor to print «Раніше: …» from.
    await director_batteries.rename_battery_config(db, created["id"], CARD, None, director)
    # Scrap included: both were recorded under this name, and neither moves.
    for amount, defect in ((9, False), (2, True)):
        db.add(
            WorkLog(
                shift_id=shift.id,
                worker_id=foreman.id,
                battery_name=CARD,
                amount=amount,
                task_type="weld",
                is_defect=defect,
            )
        )
    await db.flush()

    details = await director_batteries.get_battery_details(db, created["id"])

    assert details["usage"] == {
        "work_log_shifts": 1,
        "work_log_units": 11,
        "specs": 1,
        "label_lines": 2,
    }
    assert [line["material_id"] for line in details["components"]] == [connector.id]
    assert details["bonuses"] == [{"specialization_code": post.code, "bonus_kopecks": 2050}]
    assert [(row["old_name"], row["new_name"]) for row in details["renames"]] == [(typo, CARD)]
    assert details["renames"][0]["renamed_by_name"] == "Директор Тест"


# ---------------------------------------------------------------------------
# Reading an article somebody typed, without writing one
# ---------------------------------------------------------------------------


async def test_the_parse_route_reads_a_three_digit_revision_onto_the_card_that_exists(
    db, client, make_worker, auth_cookie, make_cell
):
    """B2 and owner decision 7: «-001» is the card that is already there.

    The catalog delivery of 05.09.2026 writes the same three batteries both
    ways — three article codes and five folder names carry three digits, while
    all twelve live cards and «Довідка акумулятори.xlsx» carry two — and the
    three-digit form is what sits inside the instruction workbooks a shop-floor
    sheet is printed from. Offering to CREATE a card for it would give one
    battery two rows, two norms and two output totals.

    Two claims, and the second is the one that could regress quietly: the answer
    is identical to the two-digit spelling's, and asking the question writes
    nothing. `resolve()` is deliberately not `parse()` — what is STORED stays
    canonical — so the route has to be the only place the leniency lives.
    """
    director = await make_worker(role="super_admin")
    await make_cell("EVE50E")
    created = await director_batteries.create_battery_config(db, _card(CARD), director)
    cards_before = (await db.execute(select(func.count(BatteryConfig.id)))).scalar_one()

    typed = await client.get(
        "/api/v1/director/batteries/parse",
        params={"name": "PRO-6S3P-21700-EVE50E-001"},
        headers=auth_cookie(director),
    )
    canonical = await client.get(
        "/api/v1/director/batteries/parse",
        params={"name": CARD},
        headers=auth_cookie(director),
    )

    assert typed.status_code == 200
    resolved = typed.json()["data"]
    assert resolved == canonical.json()["data"]
    assert resolved["name"] == CARD, "the canonical spelling is what the builder then saves"
    assert resolved["revision"] == 1
    assert resolved["battery_id"] == created["id"]
    assert (await db.execute(select(func.count(BatteryConfig.id)))).scalar_one() == cards_before
