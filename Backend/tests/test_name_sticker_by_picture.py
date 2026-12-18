"""A name sticker never falls back to the printer's font unnoticed («НЛ-4», plan P-182 F1, F2).

F1: a server card whose first sticker is a name kind is born on «Малюнок»
with that kind's «Малюнком» on; a table printer is born as it always was.
F2: where a name kind printed by the font overflows, the printers page offers
«Друкувати малюнком», one request that sets the printer's mode and the kinds'
switch together and journals both; a saved «П-9» layout in the way is said,
and nothing is offered.
"""

import uuid

import pytest
from sqlalchemy import select

from core import label_layout_registry as layouts
from core import printer_registry as registry
from core.errors import ValidationError
from database.models import AdminActionLog, BatteryConfig, LabelKind, Printer, Workplace
from services import printer_admin_service, printer_service
from services.label_render import AUTO_TITLE
from tests.test_printer_admin import PrinterDraft

pytestmark = pytest.mark.asyncio

LONG = "PRO-3S4P-21700-EVE50PL-01"
LAYOUT_WINS = "Діє збережений макет - він друкується шрифтом принтера."


async def _journal(db, who) -> list[str]:
    return list(
        (
            await db.execute(
                select(AdminActionLog.description)
                .where(AdminActionLog.admin_name == who.full_name)
                .order_by(AdminActionLog.id)
            )
        ).scalars()
    )


async def _printer(db, code: str) -> Printer:
    return (
        await db.execute(
            select(Printer).where(Printer.code == code).execution_options(populate_existing=True)
        )
    ).scalar_one()


async def _drawn(db, code: str) -> bool:
    row = (
        await db.execute(
            select(LabelKind)
            .where(LabelKind.code == code)
            .execution_options(populate_existing=True)
        )
    ).scalar_one()
    return bool(row.drawn)


# ── F1: the birth ─────────────────────────────────────────────────────────────


async def test_a_server_card_whose_first_sticker_is_a_name_kind_is_born_drawing_it(db, make_worker):
    director = await make_worker(role="super_admin")
    await printer_admin_service.create_printer(db, PrinterDraft(code="spare"), director)
    assert (await _printer(db, "spare")).print_mode == "text"

    await printer_admin_service.assign_label_kind(db, "box", "spare", director)

    assert (await _printer(db, "spare")).print_mode == "picture"
    assert await _drawn(db, "box") is True
    assert printer_service.drawn_kind("box", registry.printer_for("spare")) is True
    lines = await _journal(db, director)
    assert "Наклейки «Коробка» тепер друкуються на «Запасний» (було batteries)" in lines
    assert "Змінив принтер «Запасний» (spare): print_mode: text -> picture" in lines
    assert "Наклейки «Коробка» на «Запасний» тепер друкуються малюнком" in lines


async def test_a_card_that_already_carries_a_sticker_is_not_born_again(db, make_worker):
    director = await make_worker(role="super_admin")
    await printer_admin_service.create_printer(db, PrinterDraft(code="spare"), director)
    await printer_admin_service.assign_label_kind(db, "people", "spare", director)
    assert (await _printer(db, "spare")).print_mode == "text", "people's stickers: as today"

    await printer_admin_service.assign_label_kind(db, "box", "spare", director)

    assert (await _printer(db, "spare")).print_mode == "text"
    assert await _drawn(db, "box") is False


@pytest.mark.parametrize("table", ["agent", "tcp", "owned"])
async def test_a_table_printer_is_born_on_the_printer_font(db, make_worker, table):
    director = await make_worker(role="super_admin")
    await printer_admin_service.create_printer(db, PrinterDraft(code="bench"), director)
    card = await _printer(db, "bench")
    if table == "agent":
        card.transport = "agent"
    elif table == "tcp":
        card.transport = "tcp"
        card.address = "192.0.2.41"
    else:
        db.add(
            Workplace(
                code=f"b_{uuid.uuid4().hex[:8]}",
                station_kind="assembly",
                label_uk="Збирання проби",
                printer_id=card.id,
            )
        )
    await db.flush()

    await printer_admin_service.assign_label_kind(db, "battery_small", "bench", director)

    assert (await _printer(db, "bench")).print_mode == "text"
    assert await _drawn(db, "battery_small") is False


async def test_a_saved_layout_keeps_the_born_kind_on_the_font(db, make_worker, monkeypatch):
    director = await make_worker(role="super_admin")
    await printer_admin_service.create_printer(
        db, PrinterDraft(code="spare", width_mm=65, height_mm=20), director
    )
    monkeypatch.setitem(layouts._layouts, ("box", 65, 20), layouts.LayoutRecord(3, ()))

    await printer_admin_service.assign_label_kind(db, "box", "spare", director)

    assert (await _printer(db, "spare")).print_mode == "picture"
    assert await _drawn(db, "box") is False


# ── F2: the line names the cure ──────────────────────────────────────────────


async def _long_card(db) -> BatteryConfig:
    card = BatteryConfig(name=LONG, norm=1)
    db.add(card)
    await db.flush()
    return card


async def test_the_line_offers_the_press_where_the_font_overflows(db):
    long = await _long_card(db)
    found, cures = await printer_admin_service.name_fit_report(db)
    assert long.id in {entry["id"] for entry in found["spec"]}
    assert cures["spec"] == printer_admin_service.CURE_DRAW
    assert "batteries" not in cures, "both 65 x 20 stickers take the name in one line"


async def test_a_saved_layout_in_the_way_is_said_and_nothing_is_offered(monkeypatch):
    monkeypatch.setattr(
        printer_admin_service, "name_fit_line", lambda *_args: ("warn", "Приблизно: …")
    )
    spec = registry.printer_for("spec")
    monkeypatch.setitem(
        layouts._layouts,
        ("battery_spec", spec.width_mm, spec.height_mm),
        layouts.LayoutRecord(2, ()),
    )
    plan = {"spec": ["battery_spec"]}
    cards = [(1, LONG, AUTO_TITLE)]
    found, cures = printer_admin_service._overflow_names(plan, cards, {})
    assert found == {"spec": [{"id": 1, "name": LONG}]}
    assert cures == {"spec": printer_admin_service.CURE_LAYOUT}


async def test_a_drawn_kind_that_still_overflows_offers_no_switch(monkeypatch):
    monkeypatch.setattr(
        printer_admin_service, "name_fit_line", lambda *_args: ("refused", "Не вміщається")
    )
    monkeypatch.setattr(printer_admin_service, "drawn_kind", lambda *_args: True)
    found, cures = printer_admin_service._overflow_names(
        {"spec": ["battery_spec"]}, [(1, LONG, AUTO_TITLE)], {}
    )
    assert found["spec"] and cures == {}


# ── F2: the press ─────────────────────────────────────────────────────────────


async def test_the_press_sets_the_mode_and_both_switches_in_one_commit(
    db, make_worker, monkeypatch
):
    director = await make_worker(role="super_admin")
    commits = 0
    real_commit = db.commit

    async def counting_commit():
        nonlocal commits
        commits += 1
        await real_commit()

    monkeypatch.setattr(db, "commit", counting_commit)

    answer = await printer_admin_service.draw_names(db, "batteries", director)

    assert commits == 1, "the printer's mode and the kinds' switch land together"
    assert answer["print_mode"] == "picture"
    assert answer["drawn_kinds"] == ["battery_small", "box"]
    printer = await _printer(db, "batteries")
    assert printer.print_mode == "picture"
    assert await _drawn(db, "box") is True and await _drawn(db, "battery_small") is True
    label = printer.label_uk
    names = dict(
        (
            await db.execute(
                select(LabelKind.code, LabelKind.label_uk).where(
                    LabelKind.code.in_(("battery_small", "box"))
                )
            )
        ).all()
    )
    small, box = names["battery_small"], names["box"]
    lines = await _journal(db, director)
    assert lines[0] == f"Змінив принтер «{label}» (batteries): print_mode: text -> picture"
    assert sorted(lines[1:]) == sorted(
        [
            f"Наклейки «{small}» на «{label}» тепер друкуються малюнком",
            f"Наклейки «{box}» на «{label}» тепер друкуються малюнком",
        ]
    )
    _found, cures = await printer_admin_service.name_fit_report(db)
    assert "batteries" not in cures


async def test_the_press_is_refused_with_the_layout_sentence_and_changes_nothing(
    db, make_worker, monkeypatch
):
    director = await make_worker(role="super_admin")
    spec = registry.printer_for("spec")
    for kind in ("battery_spec", "unit_qr"):
        monkeypatch.setitem(
            layouts._layouts, (kind, spec.width_mm, spec.height_mm), layouts.LayoutRecord(2, ())
        )

    with pytest.raises(ValidationError) as refused:
        await printer_admin_service.draw_names(db, "spec", director)

    assert str(refused.value) == LAYOUT_WINS
    assert (await _printer(db, "spec")).print_mode == "text"
    assert await _journal(db, director) == []


async def test_the_press_needs_manage_printers(client, make_worker, auth_cookie):
    worker = await make_worker(role="sub_admin", tg_chat_id="3100031")
    forbidden = await client.post(
        "/api/v1/admin/printers/batteries/draw-names", headers=auth_cookie(worker)
    )
    assert forbidden.status_code == 403

    boss = await make_worker(role="super_admin", tg_chat_id="3100032")
    done = await client.post(
        "/api/v1/admin/printers/batteries/draw-names", headers=auth_cookie(boss)
    )
    assert done.status_code == 200, done.text
    assert done.json()["data"]["print_mode"] == "picture"
    again = await client.post(
        "/api/v1/admin/printers/batteries/draw-names", headers=auth_cookie(boss)
    )
    assert again.status_code == 422
    assert again.json()["detail"] == printer_admin_service.DRAW_NAMES_NOTHING

    fit = await client.get("/api/v1/admin/printers/name-fit", headers=auth_cookie(boss))
    assert fit.status_code == 200
    assert set(fit.json()) == {"status", "data", "cure"}
