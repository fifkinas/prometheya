"""«Принтери та формати» — the screen that moves a label to another machine.

The point of the table is that a roll change or a third printer stops being a
deploy. The point of these tests is that the same screen cannot quietly send
battery labels to the roll of worker stickers, which is what every guard here
is really about.
"""

import pytest

from core.errors import ConflictError, NotFoundError, ValidationError
from core.printer_registry import printer_for_kind
from services import printer_admin_service, printer_service


class PrinterDraft:
    """What create_printer reads. A stand-in for the Pydantic request model."""

    def __init__(self, **kwargs):
        self.values = {
            "code": "spare",
            "label_uk": "Запасний",
            "usb_serial": "AAAA1111",
            "device_fallback": "MOCK",
            "width_mm": 58,
            "height_mm": 40,
            "gap_mm": 3,
            "darkness": 12,
            "speed": 4,
            "is_active": True,
            "graphic_invert": False,
        }
        self.values.update(kwargs)
        for key, value in self.values.items():
            setattr(self, key, value)

    def model_dump(self):
        return dict(self.values)


class PrinterPatch:
    """A partial edit: only what was passed is sent."""

    FIELDS = (
        "label_uk",
        "usb_serial",
        "device_fallback",
        "width_mm",
        "height_mm",
        "gap_mm",
        "darkness",
        "speed",
        "is_active",
        "graphic_invert",
    )

    def __init__(self, **kwargs):
        self.values = {field: kwargs.get(field) for field in self.FIELDS}
        for key, value in self.values.items():
            setattr(self, key, value)

    def model_dump(self):
        return dict(self.values)


@pytest.mark.asyncio
async def test_the_panel_shows_every_machine_and_what_prints_on_it(db):
    data = await printer_admin_service.list_printers(db)

    codes = {p["code"] for p in data["printers"]}
    assert {"people", "batteries", "spec"} <= codes

    spec = next(p for p in data["printers"] if p["code"] == "spec")
    assert spec["width_mm"] == 58 and spec["height_mm"] == 40, "the roll the owner measured"
    assert spec["is_builtin"] is True

    # Named rather than counted, and named on the machine it is actually on:
    # the box label moved to the long roll on 22.08.2026, and this list is
    # where a director looks to find out which machine to load.
    batteries = next(p for p in data["printers"] if p["code"] == "batteries")
    assert "Коробка" in batteries["label_kinds"]
    assert "Батарея (мала)" in batteries["label_kinds"]
    assert "Коробка" not in spec["label_kinds"]


@pytest.mark.asyncio
async def test_a_roll_change_is_an_edit_rather_than_a_deploy(db, make_worker):
    director = await make_worker(role="super_admin")

    await printer_admin_service.update_printer(
        db, "spec", PrinterPatch(width_mm=100, height_mm=60), director
    )

    # The registry, not the row: this is what the next print job will read.
    printer = printer_for_kind("battery_spec")
    assert (printer.width_mm, printer.height_mm) == (100, 60)


@pytest.mark.asyncio
async def test_the_change_says_what_it_was_before(db, make_worker):
    # A roll that suddenly prints 30 mm wide is a question of who changed what,
    # and the answer has to survive the person not remembering.
    from sqlalchemy import select

    from database.models import AdminActionLog

    director = await make_worker(role="super_admin", full_name="Директор Тест")
    await printer_admin_service.update_printer(db, "spec", PrinterPatch(darkness=15), director)

    logged = (
        await db.execute(select(AdminActionLog).order_by(AdminActionLog.id.desc()).limit(1))
    ).scalar_one()
    assert logged.admin_name == "Директор Тест"
    assert "darkness: 12 -> 15" in logged.description


@pytest.mark.asyncio
async def test_a_label_kind_moves_to_another_machine_without_a_deploy(db, make_worker):
    # «Выбирать принтер, на который это печатать» — the owner, 19.08.2026.
    director = await make_worker(role="super_admin")

    # Back onto the big roll, which is where it lived until 22.08.2026: the
    # point is that a director can move a sticker between machines at all, and
    # the direction that proves it is the one the shipped map does not already
    # agree with.
    await printer_admin_service.assign_label_kind(db, "box", "spec", director)

    assert printer_for_kind("box").code == "spec"
    assert printer_for_kind("battery_small").code == "batteries", "only the one kind moved"


@pytest.mark.asyncio
async def test_a_switched_off_machine_cannot_be_assigned_work(db, make_worker):
    director = await make_worker(role="super_admin")
    await printer_admin_service.update_printer(
        db, "batteries", PrinterPatch(is_active=False), director
    )

    with pytest.raises(ValidationError):
        await printer_admin_service.assign_label_kind(db, "box", "batteries", director)


@pytest.mark.asyncio
async def test_a_switched_off_machine_refuses_the_job_instead_of_ignoring_the_switch(
    db, make_worker, monkeypatch
):
    # Without this the «Активний» switch changes nothing at all, which is worse
    # than having no switch: it reads as an assurance nobody is honouring.
    director = await make_worker(role="super_admin")
    # The machine the box label is on since 22.08.2026 — switching off the one
    # it used to be on would leave this test passing for the wrong reason.
    await printer_admin_service.update_printer(
        db, "batteries", PrinterPatch(is_active=False), director
    )

    sent = []
    monkeypatch.setattr(
        printer_service, "_attempt_print", lambda *args, **kwargs: sent.append(args)
    )

    await printer_service._run_one_job({"label_kind": "box", "ezpl": b"^L\r\nE\r\n"})

    assert sent == [], "nothing reached the machine"


@pytest.mark.asyncio
async def test_a_new_roll_size_can_be_added(db, make_worker):
    # «Размеры наклеек должны быть добавляемыми» — a new card, not a migration.
    director = await make_worker(role="super_admin")

    created = await printer_admin_service.create_printer(
        db, PrinterDraft(code="wide", label_uk="Широкий", width_mm=100), director
    )

    assert created["code"] == "wide"
    assert created["is_builtin"] is False, "nothing in the image falls back to it"
    listed = await printer_admin_service.list_printers(db)
    assert "wide" in {p["code"] for p in listed["printers"]}


@pytest.mark.asyncio
async def test_two_machines_cannot_share_a_code(db, make_worker):
    director = await make_worker(role="super_admin")

    with pytest.raises(ConflictError):
        await printer_admin_service.create_printer(db, PrinterDraft(code="people"), director)


@pytest.mark.parametrize("code", ["Людини", "P", "people-2", ""])
def test_a_code_that_is_not_a_key_is_refused(code):
    assert printer_admin_service.CODE_PATTERN.match(code) is None


@pytest.mark.asyncio
async def test_geometry_that_would_ruin_a_roll_is_refused(db, make_worker):
    # ^W300 on a 30 mm roll does not fail — it prints one label across ten.
    director = await make_worker(role="super_admin")

    with pytest.raises(ValidationError):
        await printer_admin_service.update_printer(
            db, "people", PrinterPatch(width_mm=900), director
        )


@pytest.mark.asyncio
async def test_a_machine_something_still_prints_on_cannot_be_deleted(db, make_worker):
    director = await make_worker(role="super_admin")
    await printer_admin_service.create_printer(db, PrinterDraft(code="spare"), director)
    await printer_admin_service.assign_label_kind(db, "box", "spare", director)

    with pytest.raises(ConflictError) as excinfo:
        await printer_admin_service.delete_printer(db, "spare", director)

    assert "Коробка" in str(excinfo.value), "it names what has to move first"


@pytest.mark.asyncio
async def test_a_builtin_machine_can_be_switched_off_but_not_deleted(db, make_worker):
    # Deleting it would not remove it: `printer_for` falls back to the map in
    # the image, so the row would reappear as a card nobody can edit.
    director = await make_worker(role="super_admin")

    with pytest.raises(ConflictError):
        await printer_admin_service.delete_printer(db, "people", director)


@pytest.mark.asyncio
async def test_a_machine_nothing_points_at_is_removed(db, make_worker):
    director = await make_worker(role="super_admin")
    await printer_admin_service.create_printer(db, PrinterDraft(code="spare"), director)

    await printer_admin_service.delete_printer(db, "spare", director)

    listed = await printer_admin_service.list_printers(db)
    assert "spare" not in {p["code"] for p in listed["printers"]}


@pytest.mark.asyncio
async def test_editing_a_machine_that_is_gone_is_a_404(db, make_worker):
    director = await make_worker(role="super_admin")

    with pytest.raises(NotFoundError):
        await printer_admin_service.update_printer(db, "nosuch", PrinterPatch(speed=5), director)
