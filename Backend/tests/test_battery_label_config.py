"""What a battery card may say about its big label, and about its box.

`battery_configs` held a name, a norm, a weight and a flag. The extended label
needs the items the owner invents («Конфігурація», «Ємність», «Напруга»…) and
the box label needs to know how many fit in a box — neither of which is a
column anybody could have guessed in advance.

Two rules matter more than the shape:

- **An empty value means the line is not printed.** That is «з елементами / без елементів»
  with no second setting to keep in sync, and it is the reason `value` is NOT NULL
  with a default of `''` rather than nullable: «nobody typed anything» and
  «somebody cleared it» are the same instruction to the printer.
- **A newline in either field is a command to the printer.** EZPL is a line
  protocol; the CHECK is in the schema and not only in the router, because the
  graphic renderer will not be the last thing to read these rows.
"""

import pytest
from fastapi import HTTPException
from pydantic import ValidationError as PydanticValidationError
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError

from api.routers.director import BatteryConfigPayload
from database.models import (
    AdminActionLog,
    BatteryConfig,
    BatteryLabelLine,
    BatteryNorm,
    BatterySpec,
    Material,
    WeightUnit,
    WorkLog,
)
from services import director_service


class Line:
    """What the router's payload looks like to the service."""

    def __init__(self, label: str, value: str = ""):
        self.label = label
        self.value = value


class Payload:
    # «Ж-1» widened the card without changing one line of what is checked below:
    # a welding norm beside the soldering one, two more weights under the same
    # unit, and the six description fields a director types by hand. They are
    # here as keywords defaulting to None because the service reads the whole
    # card off the payload on every write -- a stub missing one of them raises
    # AttributeError in the middle of a test about label lines, which names the
    # wrong thing to whoever reads the failure. None is also what the panel
    # sends for a field nobody has filled in, and nobody has filled in any of
    # these: the six description columns ship empty (owner, 05.09.2026), and a
    # welding norm the plant has not timed is «не задана», never a number.
    def __init__(self, name="PRO-6S3P", norm=10, weight="1,32", is_active=True, **kw):
        self.name = name
        self.norm = norm
        self.norm_weld = kw.get("norm_weld")
        self.norm_assemble = kw.get("norm_assemble")
        self.norm_test = kw.get("norm_test")
        self.weight = weight
        self.weight_gross = kw.get("weight_gross")
        self.weight_box = kw.get("weight_box")
        # A weight always arrives with its unit -- ck_battery_configs_weight_unit
        # refuses the pair the other way round, and the router's own validator
        # refuses it before that. One unit serves all three weights, so it is
        # dropped only when net, gross and box are all empty.
        self.weight_unit = kw.get("weight_unit", "кг")
        self.is_active = is_active
        self.units_per_box = kw.get("units_per_box")
        self.display_name = kw.get("display_name")
        self.modification = kw.get("modification")
        self.options = kw.get("options")
        self.geometry = kw.get("geometry")
        self.cell_layout = kw.get("cell_layout")
        self.video_url = kw.get("video_url")
        # And «Ж-3» widened it again, for the same reason and with the same
        # answer: three bench facts of the pack that nothing derives -- the two
        # lead lengths in millimetres and the weld strip -- default to None
        # here because a card nobody has put a tape measure to has not got them.
        self.wire_length_mm = kw.get("wire_length_mm")
        self.balancer_length_mm = kw.get("balancer_length_mm")
        self.weld_strip = kw.get("weld_strip")
        # «Р-19»: which sticker the print tab offers first; None = not chosen.
        self.preferred_label_kind = kw.get("preferred_label_kind")
        # «Ж-1f»: the card's own layout for its article; None is «Автоматично».
        self.label_title_break = kw.get("label_title_break")
        self.label_title_font = kw.get("label_title_font")
        self.label_lines = kw.get("label_lines", [])


@pytest.mark.asyncio
async def test_a_box_that_holds_nobody_knows_how_many(db, make_worker):
    director = await make_worker(role="super_admin")
    created = await director_service.create_battery_config(db, Payload(), director)

    # NULL, not 0: the print form asks rather than dividing an order into
    # infinitely many boxes.
    assert created["units_per_box"] is None


@pytest.mark.asyncio
async def test_a_box_of_zero_is_refused_by_the_database(db):
    db.add(BatteryConfig(name="PRO-ZERO", norm=1, units_per_box=0))
    with pytest.raises(IntegrityError):
        await db.flush()
    await db.rollback()


# ---------------------------------------------------------------------------
# The weight, and the unit that belongs beside it rather than inside it
#
# On 04.09.2026 the plant's small stickers read «Вага: 1,95 кг кг» -- the
# renderer appends the unit and two cards had it typed into the number as well.
# Nothing refused it anywhere: free-text column, no pattern on the payload, and
# a field labelled «Вага» that never said what unit it wanted. These four pin
# each layer that now does.
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_the_database_refuses_a_unit_typed_into_the_number(db):
    db.add(BatteryConfig(name="PRO-КГКГ", norm=1, weight="1,95 кг", weight_unit="кг"))
    with pytest.raises(IntegrityError):
        await db.flush()
    await db.rollback()


@pytest.mark.asyncio
async def test_the_database_refuses_a_number_with_nothing_to_measure_it_in(db):
    # A weight the sticker cannot name is a number the sticker would have to
    # guess a unit for, and guessing is what printed «кг кг».
    db.add(BatteryConfig(name="PRO-БЕЗОДИНИЦІ", norm=1, weight="1,95"))
    with pytest.raises(IntegrityError):
        await db.flush()
    await db.rollback()


@pytest.mark.asyncio
async def test_a_card_carries_its_unit_back_out_again(db, make_worker):
    director = await make_worker(role="super_admin")
    created = await director_service.create_battery_config(
        db, Payload(name="PRO-ГРАМИ", weight="950", weight_unit="г"), director
    )

    assert created["weight"] == "950"
    assert created["weight_unit"] == "г"


@pytest.mark.asyncio
async def test_clearing_the_weight_takes_its_unit_with_it(db, make_worker):
    """Otherwise the next person to fill this field in inherits a unit nobody
    chose — and «г» left over from a correction is how 1,95 kg becomes 1,95 g."""
    director = await make_worker(role="super_admin")
    created = await director_service.create_battery_config(
        db, Payload(name="PRO-ОЧИЩЕННЯ", weight="1,32", weight_unit="кг"), director
    )

    await director_service.update_battery_config(
        db,
        created["id"],
        Payload(name="PRO-ОЧИЩЕННЯ", weight=None, weight_unit="кг"),
        director,
    )

    fresh = (
        await db.execute(select(BatteryConfig).where(BatteryConfig.id == created["id"]))
    ).scalar_one()
    assert fresh.weight is None
    assert fresh.weight_unit is None


# ---------------------------------------------------------------------------
# Which sticker the card prints first («Р-19», owner 20.09.2026)
#
# Two tabs on the print screen became one «Батареї» tab, and the size the tab
# offers first is a fact of the card. None is «не задано»: the tab then asks,
# and nothing on the server guesses for it.
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_new_card_has_no_sticker_until_somebody_chooses(db, make_worker):
    director = await make_worker(role="super_admin")
    created = await director_service.create_battery_config(
        db, Payload(name="PRO-БЕЗРОЗМІРУ"), director
    )

    assert created["preferred_label_kind"] is None


@pytest.mark.asyncio
async def test_the_chosen_sticker_is_kept_changed_and_cleared_by_the_card(db, make_worker):
    director = await make_worker(role="super_admin")
    created = await director_service.create_battery_config(
        db, Payload(name="PRO-РОЗМІР", preferred_label_kind="battery_small"), director
    )
    assert created["preferred_label_kind"] == "battery_small"

    async def stored() -> str | None:
        return (
            await db.execute(
                select(BatteryConfig.preferred_label_kind).where(BatteryConfig.id == created["id"])
            )
        ).scalar_one()

    await director_service.update_battery_config(
        db, created["id"], Payload(name="PRO-РОЗМІР", preferred_label_kind="battery_spec"), director
    )
    assert await stored() == "battery_spec"

    # The whole card every time: an edit that sends None is «не задано» again,
    # the one reading a missing value has anywhere on this payload.
    await director_service.update_battery_config(
        db, created["id"], Payload(name="PRO-РОЗМІР"), director
    )
    assert await stored() is None


@pytest.mark.asyncio
async def test_the_journal_names_the_sticker_the_card_prints_first(db, make_worker):
    director = await make_worker(role="super_admin")
    created = await director_service.create_battery_config(
        db, Payload(name="PRO-ЖУРНАЛ", preferred_label_kind="battery_spec"), director
    )
    await director_service.update_battery_config(
        db, created["id"], Payload(name="PRO-ЖУРНАЛ"), director
    )

    lines = (
        (
            await db.execute(
                select(AdminActionLog.description)
                .where(AdminActionLog.description.contains("PRO-ЖУРНАЛ"))
                .order_by(AdminActionLog.id)
            )
        )
        .scalars()
        .all()
    )
    assert "наклейка велика 58×40" in lines[0]
    assert "наклейка не задана" in lines[1]


@pytest.mark.asyncio
async def test_the_database_refuses_a_sticker_that_is_not_a_battery_label(db):
    db.add(BatteryConfig(name="PRO-КОРОБКА", norm=1, preferred_label_kind="box"))
    with pytest.raises(IntegrityError):
        await db.flush()
    await db.rollback()


def test_the_payload_takes_only_the_two_battery_stickers():
    assert BatteryConfigPayload(name="PRO-6S3P").preferred_label_kind is None
    assert (
        BatteryConfigPayload(
            name="PRO-6S3P", preferred_label_kind="battery_small"
        ).preferred_label_kind
        == "battery_small"
    )
    with pytest.raises(PydanticValidationError):
        BatteryConfigPayload(name="PRO-6S3P", preferred_label_kind="box")


@pytest.mark.asyncio
async def test_the_five_lines_from_the_photographs_survive_a_round_trip(db, make_worker):
    director = await make_worker(role="super_admin")
    lines = [
        Line("Конфігурація", "6S3P"),
        Line("Ємність", "15 Ah"),
        Line("Напруга", "22,2 В"),
        Line("Струмовіддача", "45 А"),
        Line("Елементи", "EVE 50E"),
    ]
    created = await director_service.create_battery_config(
        db, Payload(units_per_box=9, label_lines=lines), director
    )

    assert created["units_per_box"] == 9
    assert [ln["label"] for ln in created["label_lines"]] == [
        "Конфігурація",
        "Ємність",
        "Напруга",
        "Струмовіддача",
        "Елементи",
    ]
    assert created["label_lines"][0]["value"] == "6S3P"


@pytest.mark.asyncio
async def test_an_empty_value_is_kept_as_a_line_nobody_prints(db, make_worker):
    director = await make_worker(role="super_admin")
    created = await director_service.create_battery_config(
        db,
        Payload(label_lines=[Line("Конфігурація", "6S3P"), Line("Елементи", "")]),
        director,
    )

    # The wording stays on the card so it is not lost; the renderer drops it.
    assert len(created["label_lines"]) == 2
    assert created["label_lines"][1] == {"label": "Елементи", "value": ""}


@pytest.mark.asyncio
async def test_reordering_the_lines_does_not_collide_with_itself(db, make_worker):
    # uq(battery_id, position): a reorder that reuses position 1 would clash
    # with the row still holding it if the delete and the inserts reached the
    # database in one flush. The service flushes between them.
    director = await make_worker(role="super_admin")
    created = await director_service.create_battery_config(
        db, Payload(label_lines=[Line("Ємність", "15 Ah"), Line("Напруга", "22,2 В")]), director
    )

    await director_service.update_battery_config(
        db,
        created["id"],
        Payload(label_lines=[Line("Напруга", "22,2 В"), Line("Ємність", "15 Ah")]),
        director,
    )

    rows = (
        (
            await db.execute(
                select(BatteryLabelLine)
                .where(BatteryLabelLine.battery_id == created["id"])
                .order_by(BatteryLabelLine.position)
            )
        )
        .scalars()
        .all()
    )
    assert [(r.position, r.label) for r in rows] == [(1, "Напруга"), (2, "Ємність")]


@pytest.mark.asyncio
async def test_deleting_a_line_actually_deletes_it(db, make_worker):
    director = await make_worker(role="super_admin")
    created = await director_service.create_battery_config(
        db, Payload(label_lines=[Line("Ємність", "15 Ah"), Line("Елементи", "EVE")]), director
    )

    await director_service.update_battery_config(
        db, created["id"], Payload(label_lines=[Line("Ємність", "15 Ah")]), director
    )

    remaining = (
        (
            await db.execute(
                select(BatteryLabelLine).where(BatteryLabelLine.battery_id == created["id"])
            )
        )
        .scalars()
        .all()
    )
    assert len(remaining) == 1, "the whole list is replaced, so a removed line is gone"


@pytest.mark.asyncio
async def test_the_database_refuses_a_newline_in_a_label_line(db):
    # Not the router's pattern — the schema. A \r here would end the text
    # command and start a new EZPL one, which is a free hand over the printer.
    battery = BatteryConfig(name="PRO-INJECT", norm=1)
    db.add(battery)
    await db.flush()

    db.add(
        BatteryLabelLine(
            battery_id=battery.id, position=1, label="Ємність", value="15 Ah\r\n^Q100,3,0"
        )
    )
    with pytest.raises(IntegrityError):
        await db.flush()
    await db.rollback()


@pytest.mark.asyncio
async def test_losing_the_battery_takes_its_lines_with_it(db, make_worker):
    director = await make_worker(role="super_admin")
    created = await director_service.create_battery_config(
        db, Payload(label_lines=[Line("Ємність", "15 Ah")]), director
    )
    battery = (
        await db.execute(select(BatteryConfig).where(BatteryConfig.id == created["id"]))
    ).scalar_one()
    # «КЯ-18»: the card's norm rows are RESTRICT and leave by name, as the
    # service's delete removes them; the label lines are what this pins.
    await db.execute(delete(BatteryNorm).where(BatteryNorm.battery_id == created["id"]))

    await db.delete(battery)
    await db.flush()

    left = (
        (
            await db.execute(
                select(BatteryLabelLine).where(BatteryLabelLine.battery_id == created["id"])
            )
        )
        .scalars()
        .all()
    )
    assert left == [], "a label line without its battery is meaningless — ON DELETE CASCADE"


# --- taking a card away ----------------------------------------------------


async def _card_with_a_specification(db, director, name="PRO-6S3P"):
    """A card the plant actually uses: label lines and a write-off rule."""
    created = await director_service.create_battery_config(
        db,
        Payload(name=name, label_lines=[Line("Ємність", "15 Ah"), Line("Напруга", "22,2 В")]),
        director,
    )
    cell = Material(name=f"EVE 50E для {name}", unit="шт", current_stock=100)
    db.add(cell)
    await db.flush()
    db.add(BatterySpec(battery_id=created["id"], material_id=cell.id, quantity_per_unit=18))
    await db.flush()
    return created


@pytest.mark.asyncio
async def test_deleting_a_card_takes_its_lines_and_its_write_off_rule(db, make_worker):
    # «Почему я могу сейчас добавить батарею, а удалить ее не могу?» (owner,
    # 20.08.2026). The specification has to go in the same breath: a card
    # removed on its own would leave a material write-off rule that no screen
    # can show and every shift obeys. Keyed by the card's id since «Ж-4e».
    director = await make_worker(role="super_admin")
    created = await _card_with_a_specification(db, director)

    removed = await director_service.delete_battery_config(db, created["id"], director)

    assert removed == {"name": "PRO-6S3P", "label_lines": 2, "specs": 1}
    assert (
        await db.execute(select(BatteryConfig).where(BatteryConfig.id == created["id"]))
    ).scalar_one_or_none() is None
    left_lines = (
        (
            await db.execute(
                select(BatteryLabelLine).where(BatteryLabelLine.battery_id == created["id"])
            )
        )
        .scalars()
        .all()
    )
    assert left_lines == []
    left_specs = (
        (await db.execute(select(BatterySpec).where(BatterySpec.battery_id == created["id"])))
        .scalars()
        .all()
    )
    assert left_specs == [], "an orphan bill of materials writes off stock for nothing"


@pytest.mark.asyncio
async def test_a_card_with_recorded_output_is_retired_not_deleted(db, make_worker, make_shift):
    # «Ш-3» (the owner, 16.10.2026: «ничего не удаляется»): `work_logs.battery_name`
    # is a string with no foreign key, so the database would let the card go
    # under recorded output — the service refuses instead and names the switch.
    director = await make_worker(role="super_admin")
    foreman = await make_worker(role="senior")
    shift = await make_shift(foreman)
    created = await _card_with_a_specification(db, director)
    db.add(
        WorkLog(
            shift_id=shift.id,
            worker_id=foreman.id,
            battery_name="PRO-6S3P",
            amount=7,
            task_type="solder",
        )
    )
    await db.flush()

    with pytest.raises(HTTPException) as exc:
        await director_service.delete_battery_config(db, created["id"], director)

    assert exc.value.status_code == 409
    assert exc.value.detail == (
        "Є записи історії з батареєю «PRO-6S3P» (записів виробітку: 1): "
        "виведіть її з обігу кнопкою «В архів» замість видалення"
    )
    kept = await db.execute(select(BatteryConfig).where(BatteryConfig.id == created["id"]))
    assert kept.scalar_one_or_none() is not None
    logs = (await db.execute(select(WorkLog).where(WorkLog.shift_id == shift.id))).scalars().all()
    assert [(log.battery_name, log.amount) for log in logs] == [("PRO-6S3P", 7)]


@pytest.mark.asyncio
async def test_deleting_a_card_that_is_already_gone_is_a_404(db, make_worker):
    director = await make_worker(role="super_admin")

    with pytest.raises(HTTPException) as excinfo:
        await director_service.delete_battery_config(db, 999_999, director)

    assert excinfo.value.status_code == 404


# ---------------------------------------------------------------------------
# Reading the catalogue back.
#
# Every test above writes a card; none had ever read the list, which is the
# call the print screen makes on open and the only one a foreman's tablet ever
# sees. It also carries a quiet performance decision -- one query for all the
# label lines rather than one per battery -- and a decision like that is only
# as durable as the test that names it.
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_the_list_carries_each_card_with_its_own_lines(db, make_worker):
    director = await make_worker(role="super_admin")
    await director_service.create_battery_config(
        db,
        Payload(name="ALPHA-1", label_lines=[Line("Ємність", "50 А·год"), Line("Напруга", "48 В")]),
        director,
    )
    await director_service.create_battery_config(db, Payload(name="BETA-2"), director)

    listed = {row["name"]: row for row in await director_service.list_battery_configs(db)}

    assert [ln["label"] for ln in listed["ALPHA-1"]["label_lines"]] == ["Ємність", "Напруга"]
    assert listed["ALPHA-1"]["label_lines"][0]["value"] == "50 А·год"
    assert listed["BETA-2"]["label_lines"] == [], "lines belonging to another card leaked across"


@pytest.mark.asyncio
async def test_the_lines_come_back_in_the_order_they_are_printed(db, make_worker):
    """Position, not insertion order by id: the label is read top to bottom."""
    director = await make_worker(role="super_admin")
    created = await director_service.create_battery_config(
        db,
        Payload(
            name="GAMMA-3",
            label_lines=[Line("Перший", "1"), Line("Другий", "2"), Line("Третій", "3")],
        ),
        director,
    )

    listed = next(
        row for row in await director_service.list_battery_configs(db) if row["id"] == created["id"]
    )

    assert [ln["label"] for ln in listed["label_lines"]] == ["Перший", "Другий", "Третій"]


@pytest.mark.asyncio
async def test_retired_cards_stay_in_the_list_and_say_so(db, make_worker):
    """The catalogue is the director's screen, not the foreman's picker: a card
    taken out of use is still there to be put back."""
    director = await make_worker(role="super_admin")
    created = await director_service.create_battery_config(
        db, Payload(name="DELTA-4", is_active=False), director
    )

    listed = {row["id"]: row for row in await director_service.list_battery_configs(db)}

    assert listed[created["id"]]["is_active"] is False


@pytest.mark.asyncio
async def test_the_catalogue_is_read_in_three_queries_however_many_cards_there_are(db, make_worker):
    """One query for the cards, one for every card's lines, one for their media.

    The number that matters is that it does not grow with the catalogue: the
    print screen loads this on open, and a query per battery is how that page
    got slow. «Ж-2» added the third -- `catalog_media.versions_for`, which
    fetches the `?v=` of each card's photo and model and never their bytes.
    Read it as «constant, whatever the catalogue holds», not as «three»."""
    director = await make_worker(role="super_admin")
    for n in range(4):
        await director_service.create_battery_config(
            db, Payload(name=f"EPS-{n}", label_lines=[Line("Ємність", "50")]), director
        )

    seen = []
    original = db.execute

    async def counting(statement, *args, **kwargs):
        seen.append(str(statement))
        return await original(statement, *args, **kwargs)

    db.execute = counting
    try:
        rows = await director_service.list_battery_configs(db)
    finally:
        db.execute = original

    assert len(rows) >= 4
    assert len(seen) == 3, f"expected three queries, ran {len(seen)}"


# ---------------------------------------------------------------------------
# The units dictionary
# ---------------------------------------------------------------------------


def test_the_payload_refuses_a_unit_typed_into_the_number():
    """The router's own answer, before the column ever sees the value.

    Refused rather than stripped. A server that quietly rewrites «1,95 кг» into
    «1,95» teaches nobody that the unit belongs in the selector, and the person
    goes on typing it -- which is precisely how it survived a month unnoticed.
    """
    with pytest.raises(PydanticValidationError) as refusal:
        BatteryConfigPayload(name="PRO-6S3P", weight="1,95 кг", weight_unit="кг")

    assert "Вага — саме число" in str(refusal.value)


def test_the_payload_refuses_a_number_with_no_unit_chosen():
    with pytest.raises(PydanticValidationError) as refusal:
        BatteryConfigPayload(name="PRO-6S3P", weight="1,95")

    assert "виберіть одиницю виміру" in str(refusal.value)


def test_a_dot_typed_out_of_habit_becomes_the_comma_the_sticker_prints():
    # Two cards printing «1.95» and «1,95» for the same quantity is drift the
    # roll shows and nobody catches.
    payload = BatteryConfigPayload(name="PRO-6S3P", weight="1.95", weight_unit="кг")

    assert payload.weight == "1,95"


def test_an_empty_weight_stays_empty_rather_than_demanding_a_unit():
    payload = BatteryConfigPayload(name="PRO-6S3P", weight="   ", weight_unit=None)

    assert payload.weight is None


@pytest.mark.asyncio
async def test_the_seeded_units_are_offered(db):
    codes = [unit["code"] for unit in await director_service.list_weight_units(db)]

    assert "кг" in codes
    assert "г" in codes
    assert "мг" in codes


@pytest.mark.asyncio
async def test_the_owner_can_add_a_unit_nobody_thought_of(db, make_worker):
    # «или добавить свое новое» (owner, 04.09.2026) -- the whole reason this is
    # a table rather than an enum.
    director = await make_worker(role="super_admin")
    created = await director_service.create_weight_unit(db, "фунт", director)

    assert created["code"] == "фунт"
    assert "фунт" in [unit["code"] for unit in await director_service.list_weight_units(db)]


@pytest.mark.asyncio
async def test_adding_a_unit_that_is_already_offered_is_refused(db, make_worker):
    director = await make_worker(role="super_admin")
    await director_service.create_weight_unit(db, "тонна", director)

    with pytest.raises(HTTPException) as refusal:
        await director_service.create_weight_unit(db, "тонна", director)

    assert refusal.value.status_code == 400


@pytest.mark.asyncio
async def test_a_unit_a_card_still_carries_cannot_be_deleted(db, make_worker):
    """RESTRICT, not SET NULL. A sticker that loses its unit prints a bare
    number, and a bare number on a battery is worse than no line at all."""
    director = await make_worker(role="super_admin")
    await director_service.create_weight_unit(db, "унція", director)
    await director_service.create_battery_config(
        db, Payload(name="PRO-УНЦІЯ", weight="3,5", weight_unit="унція"), director
    )

    with pytest.raises(IntegrityError):
        await db.execute(delete(WeightUnit).where(WeightUnit.code == "унція"))
    await db.rollback()
