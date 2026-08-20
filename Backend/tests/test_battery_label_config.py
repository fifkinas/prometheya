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
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from database.models import BatteryConfig, BatteryLabelLine, BatterySpec, Material, WorkLog
from services import director_service


class Line:
    """What the router's payload looks like to the service."""

    def __init__(self, label: str, value: str = ""):
        self.label = label
        self.value = value


class Payload:
    def __init__(self, name="PRO-6S3P", norm=10, weight="1,32", is_active=True, **kw):
        self.name = name
        self.norm = norm
        self.weight = weight
        self.is_active = is_active
        self.units_per_box = kw.get("units_per_box")
        self.label_lines = kw.get("label_lines", [])


@pytest.mark.asyncio
async def test_a_box_that_holds_nobody_knows_how_many(db, make_worker):
    director = await make_worker(role="director")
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


@pytest.mark.asyncio
async def test_the_five_lines_from_the_photographs_survive_a_round_trip(db, make_worker):
    director = await make_worker(role="director")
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
    director = await make_worker(role="director")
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
    director = await make_worker(role="director")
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
    director = await make_worker(role="director")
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
    director = await make_worker(role="director")
    created = await director_service.create_battery_config(
        db, Payload(label_lines=[Line("Ємність", "15 Ah")]), director
    )
    battery = (
        await db.execute(select(BatteryConfig).where(BatteryConfig.id == created["id"]))
    ).scalar_one()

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
    db.add(BatterySpec(battery_name=name, material_id=cell.id, quantity_per_unit=18))
    await db.flush()
    return created


@pytest.mark.asyncio
async def test_deleting_a_card_takes_its_lines_and_its_write_off_rule(db, make_worker):
    # «Почему я могу сейчас добавить батарею, а удалить ее не могу?» (owner,
    # 20.08.2026). The specification has to go in the same breath: it is keyed
    # by the name, not by the id, so a card removed on its own would leave a
    # material write-off rule that no screen can show and every shift obeys.
    director = await make_worker(role="director")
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
        (await db.execute(select(BatterySpec).where(BatterySpec.battery_name == "PRO-6S3P")))
        .scalars()
        .all()
    )
    assert left_specs == [], "an orphan bill of materials writes off stock for nothing"


@pytest.mark.asyncio
async def test_deleting_a_card_leaves_the_output_already_recorded_alone(
    db, make_worker, make_shift
):
    # This is what makes the delete safe at all: `work_logs.battery_name` is a
    # string with no foreign key, so a shift keeps the name it was paid under.
    director = await make_worker(role="director")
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

    await director_service.delete_battery_config(db, created["id"], director)

    logs = (await db.execute(select(WorkLog).where(WorkLog.shift_id == shift.id))).scalars().all()
    assert [(log.battery_name, log.amount) for log in logs] == [("PRO-6S3P", 7)]


@pytest.mark.asyncio
async def test_deleting_a_card_that_is_already_gone_is_a_404(db, make_worker):
    director = await make_worker(role="director")

    with pytest.raises(HTTPException) as excinfo:
        await director_service.delete_battery_config(db, 999_999, director)

    assert excinfo.value.status_code == 404
