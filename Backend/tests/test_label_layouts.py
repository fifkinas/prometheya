"""The label editor («П-9»): templates, the rules of the roll, versions that come back.

What these tests hold:

- **nothing saved, nothing changed** -- every print path spells the code
  builder's bytes until somebody saves a layout, so no pinned test moves;
- **«Як у коді» is honest** -- the code's layout read back as a template and
  filled with the same values is the builder's own list again;
- **the rules measure the widest value** -- the 27-character article, not the
  sample on the screen -- and keep text out of the QR's quiet zone;
- **the history is append-only** -- a save is the next version, a restore is a
  copy, a stale save is refused with who saved the newer one.
"""

import base64
import io

import pytest
from PIL import Image
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from core import label_layout_registry
from core.errors import ValidationError
from core.printer_registry import printer_for
from database.models import AdminActionLog, LabelLayout
from services import label_layout_admin, printer_service
from services.label_layouts import (
    BATTERY_SMALL_KIND,
    BOX_KIND,
    clean_items,
    fill_layout,
    validate_layout,
)
from services.label_render import (
    UNIT_QR_NATIVE,
    LabelOverflowError,
    TextItem,
    ezpl_items,
    unit_qr_items,
)

UNIT = "unit_qr"
ARTICLE = label_layout_admin.SAMPLE_ARTICLE


def qr(x=16, y=48, mul=8):
    return {"kind": "qr", "field": "qr", "x": x, "y": y, "mul": mul}


def text(field, x, y, mult=1, **extra):
    return {"kind": "text", "field": field, "x": x, "y": y, "font": "D", "mult": mult, **extra}


def refusal(kind, items, w, h):
    with pytest.raises(ValidationError) as caught:
        validate_layout(kind, clean_items(kind, items), w, h)
    return caught.value.detail


async def boss(make_worker, chat="3190001"):
    return await make_worker(role="super_admin", tg_chat_id=chat)


# ==========================================
# the code's own layout
# ==========================================


def test_nothing_saved_spells_the_builders_bytes():
    spec = printer_for("spec")
    job = printer_service.build_unit_qr_job("0000000000", ARTICLE, "10.10.2026", spec)
    assert job == ezpl_items(
        [unit_qr_items("0000000000", ARTICLE, "10.10.2026", spec)], spec, trailer=False
    )
    battery = printer_service.generate_battery_ezpl_command("PRO-6S3P", "1,95", "10.2026", 2)
    assert battery == ezpl_items(
        [printer_service.battery_small_items("PRO-6S3P", "1,95", "10.2026")] * 2,
        printer_for("batteries"),
        extra="^I8\r\n",
    )


@pytest.mark.parametrize(
    ("kind", "printer_code"),
    [
        (UNIT, "spec"),
        (UNIT, "batteries"),
        (UNIT, "people"),
        (BATTERY_SMALL_KIND, "batteries"),
        (BOX_KIND, "batteries"),
    ],
)
def test_the_code_layout_comes_back_as_the_builder_made_it(kind, printer_code):
    printer = printer_for(printer_code)
    data = label_layout_admin.sample_data(kind)
    template = label_layout_admin.code_layout(kind, printer)
    assert template is not None
    built = label_layout_admin._code_items(kind, printer, data)
    assert fill_layout(kind, template, data, UNIT_QR_NATIVE) == built


@pytest.mark.parametrize(
    ("kind", "printer_code"),
    [(UNIT, "spec"), (UNIT, "batteries"), (UNIT, "people"), (BATTERY_SMALL_KIND, "batteries")],
)
def test_the_code_layout_passes_the_editors_own_rules(kind, printer_code):
    printer = printer_for(printer_code)
    template = label_layout_admin.code_layout(kind, printer)
    validate_layout(kind, clean_items(kind, template), printer.width_mm, printer.height_mm)


def test_the_compact_unit_label_is_warned_about_not_refused():
    # 65 x 20 at module 6 leaves 17 dots above and below the symbol where the
    # scanner is promised 24: the code has printed it that way since «З-0», so
    # the editor says so and lets it stand.
    batteries = printer_for("batteries")
    template = label_layout_admin.code_layout(UNIT, batteries)
    warnings = validate_layout(UNIT, clean_items(UNIT, template), 65, 20)
    assert warnings == ["До краю наклейки менше ніж 4 модулі тихої зони — сканер може читати гірше"]


# ==========================================
# the rules of the roll
# ==========================================


def test_a_name_field_is_not_refused_by_the_count_of_its_characters():
    """«Ж-1e»: a name longer than its line goes on a second, so 25 a line is a layout.

    Until 28.10.2026 this layout was refused: the article field was measured at
    27 characters and 25 fit from x=40. Now the box is the room the line has,
    and what a name longer than that does is `fill_layout`'s second line.
    """
    items = clean_items(UNIT, [qr(), text("article", 40, 248)])
    assert not any("Артикул" in warning for warning in validate_layout(UNIT, items, 58, 40))

    filled = fill_layout(
        UNIT,
        items,
        {"serial": "0000000018", "date": "", "article": "PRO-6S3P-21700-EVE50E-01 (стрлк)"},
        UNIT_QR_NATIVE,
        roll=(58, 40),
    )
    lines = [(item.x, item.y, item.text) for item in filled if isinstance(item, TextItem)]
    assert lines == [(40, 248, "PRO-6S3P-21700-EVE50E-01"), (40, 278, "(стрлк)")]


def test_a_name_field_with_no_room_for_a_second_line_says_so():
    items = clean_items(BATTERY_SMALL_KIND, [text("name", 40, 20), text("date", 40, 60)])
    [warning] = validate_layout(BATTERY_SMALL_KIND, items, 65, 20)
    assert warning.startswith("«Назва»: до 29 символів — 1 рядок. Довша назва друкується")

    with pytest.raises(LabelOverflowError) as refused:
        fill_layout(
            BATTERY_SMALL_KIND,
            items,
            {"name": "PRO-6S3P-21700-EVE50E-01 ДЛЯ ЗАМОВНИКА", "date": "08.2026"},
            roll=(65, 20),
        )
    assert "другому рядку «ЗАМОВНИКА» на макеті немає місця" in refused.value.args[0]


def test_text_stays_out_of_the_quiet_zone():
    items = [qr(), text("serial", 200, 105)]
    assert refusal(UNIT, items, 58, 40) == (
        "Рядок «Серійний номер» заходить у тиху зону QR-коду — відсуньте його на 4 мм від коду."
    )


def test_two_lines_may_not_overlap_at_their_widest():
    items = [qr(), text("serial", 216, 105), text("date", 230, 120)]
    assert refusal(UNIT, items, 58, 40) == (
        "Рядки «Серійний номер» і «Дата» накладаються — розсуньте їх"
    )


def test_the_badge_roll_says_there_is_no_room_beside_the_symbol():
    items = [qr(x=67, y=27, mul=5), text("serial", 192, 40)]
    assert refusal(UNIT, items, 30, 20) == (
        "Рядок «Серійний номер» (до 10 символів) не вміщається на рулоні 30 × 20: входить 2 "
        "символи. Посуньте його ліворуч або зменшіть розмір. На рулоні 30 × 20 поруч із "
        "QR-кодом місця немає — приберіть поле або оберіть ширший рулон."
    )


def test_the_symbol_stays_inside_the_printable_area():
    assert refusal(UNIT, [qr(x=8, y=48)], 58, 40) == (
        "QR-код виходить за край рулону 58 × 40 — посуньте його або зменшіть модуль"
    )


@pytest.mark.parametrize(
    ("kind", "items", "sentence"),
    [
        (UNIT, [text("serial", 216, 105)], "На етикетці виробу має бути QR-код"),
        (UNIT, [qr(), qr(x=200)], "Поле «QR-код» у макеті двічі"),
        (BATTERY_SMALL_KIND, [qr()], "Поля «qr» на наклейці батареї немає"),
        (UNIT, [qr(), text("weight", 216, 105)], "Поля «weight» на етикетці виробу немає"),
        (UNIT, [qr(), text("serial", 216, 105, mult=5)], "Розмір поля «Серійний номер» — від 1"),
        (UNIT, [qr(mul=9)], "Модуль QR-коду — від 4 до 8 точок"),
        (UNIT, [qr(), {**text("serial", 216, 105), "font": "G"}], "Розмір шрифту G ще не"),
        (UNIT, [qr(), text("free", 216, 105, text="два\nрядки")], "Вільний рядок — один рядок"),
        (UNIT, [qr(), text("free", 216, 105, text="   ")], "Вільний рядок порожній"),
        (UNIT, [qr(), text("serial", 216.5, 105)], "Положення поля «Серійний номер» — цілі"),
        (UNIT, "not a list", "Макет має бути списком полів"),
    ],
)
def test_every_refusal_is_one_sentence(kind, items, sentence):
    with pytest.raises(ValidationError) as caught:
        clean_items(kind, items)
    assert caught.value.detail.startswith(sentence)


def test_a_free_line_is_a_line_somebody_typed():
    items = clean_items(UNIT, [qr(), text("free", 216, 200, text="  Партія для Дніпра ")])
    assert items[1]["text"] == "Партія для Дніпра"
    filled = fill_layout(UNIT, items, label_layout_admin.sample_data(UNIT))
    assert filled[1] == TextItem("D", 216, 200, 1, "Партія для Дніпра", False)


def test_a_card_without_a_weight_prints_no_weight_line():
    items = clean_items(
        BATTERY_SMALL_KIND, [text("name", 40, 20), text("weight", 40, 60), text("date", 40, 100)]
    )
    filled = fill_layout(
        BATTERY_SMALL_KIND, items, {"name": "PRO-6S3P", "weight": None, "unit": None, "date": "1"}
    )
    assert [item.text for item in filled] == ["PRO-6S3P", "Дата виробництва: 1"]


# ==========================================
# the registry and the print path
# ==========================================


class _FailingSession:
    async def execute(self, *args, **kwargs):
        raise RuntimeError("database went away")


@pytest.mark.asyncio
async def test_a_failed_read_keeps_the_layouts_that_were_printing():
    label_layout_registry._layouts[(UNIT, 58, 40)] = label_layout_registry.LayoutRecord(3, (qr(),))
    await label_layout_registry.refresh_label_layouts(_FailingSession())  # type: ignore[arg-type]
    assert label_layout_registry.active_layout(UNIT, 58, 40).version == 3


@pytest.mark.asyncio
async def test_a_saved_layout_is_what_the_unit_label_spells(db, make_worker):
    actor = await boss(make_worker)
    items = [qr(16, 16, 8), text("serial", 216, 40, bold=True)]
    await label_layout_admin.save_layout(db, actor, UNIT, 58, 40, items, None, 0)

    spec = printer_for("spec")
    job = printer_service.build_unit_qr_job("0000000123", ARTICLE, "10.10.2026", spec)
    assert b"W16,16,1,2,M,8,8,10,0\r\n0000000123\r\n" in job
    # «З-12»: the text element prints the short form, the symbol the ten digits.
    assert b"AD,216,40,1,1,0,0," + "№ 123".encode("cp1251") + b"\r\n" in job
    assert ARTICLE.encode("ascii") not in job, "the article was switched off"

    # Another roll keeps the code's own layout: the key is the roll.
    batteries = printer_for("batteries")
    assert printer_service.build_unit_qr_job(
        "0000000123", ARTICLE, "10.10.2026", batteries
    ) == ezpl_items(
        [unit_qr_items("0000000123", ARTICLE, "10.10.2026", batteries)],
        batteries,
        trailer=False,
    )


@pytest.mark.asyncio
async def test_the_partial_index_refuses_a_second_printing_version(db):
    db.add(LabelLayout(label_kind=BOX_KIND, roll_w_mm=65, roll_h_mm=20, version=1, items=[]))
    db.add(
        LabelLayout(
            label_kind=BOX_KIND, roll_w_mm=65, roll_h_mm=20, version=2, items=[], is_active=True
        )
    )
    await db.flush()
    db.add(
        LabelLayout(
            label_kind=BOX_KIND, roll_w_mm=65, roll_h_mm=20, version=3, items=[], is_active=True
        )
    )
    with pytest.raises(IntegrityError, match="uq_label_layouts_active"):
        await db.flush()
    await db.rollback()


# ==========================================
# the routes
# ==========================================


@pytest.mark.asyncio
async def test_the_layouts_open_on_manage_printers(db, client, make_worker, auth_cookie):
    foreman = await make_worker(role="sub_admin", tg_chat_id="3190002")
    refused = await client.get("/api/v1/admin/label-layouts", headers=auth_cookie(foreman))
    assert refused.status_code == 403

    director = await boss(make_worker)
    listed = await client.get("/api/v1/admin/label-layouts", headers=auth_cookie(director))
    assert listed.status_code == 200
    rows = listed.json()["data"]
    unit = next(row for row in rows if row["kind"] == UNIT)
    assert unit["roll"] == {"w": 58, "h": 40}
    assert unit["printers"] == [{"code": "spec", "label_uk": "Великі наклейки"}]
    assert unit["active"] is None and unit["versions"] == 0
    assert {row["kind"] for row in rows} == {UNIT, BATTERY_SMALL_KIND, BOX_KIND}


@pytest.mark.asyncio
async def test_the_editor_opens_on_the_codes_layout(db, client, make_worker, auth_cookie):
    director = await boss(make_worker)
    answer = await client.get(
        "/api/v1/admin/label-layouts/unit_qr?w=58&h=40", headers=auth_cookie(director)
    )
    assert answer.status_code == 200
    data = answer.json()["data"]
    assert data["code_items"][0] == qr(16, 48, 8)
    assert data["active_items"] is None and data["newest_version"] == 0
    assert data["measured_fonts"] == ["D"] and data["qr_modules"] == 21
    assert [field["name"] for field in data["fields"]] == [
        "qr",
        "serial",
        "date",
        "article",
        "free",
    ]

    unknown = await client.get(
        "/api/v1/admin/label-layouts/people?w=30&h=20", headers=auth_cookie(director)
    )
    assert unknown.status_code == 404


@pytest.mark.asyncio
async def test_the_preview_is_the_servers_picture_of_the_draft(
    db, client, make_worker, auth_cookie
):
    director = await boss(make_worker)
    drawn = await client.post(
        "/api/v1/admin/label-layouts/unit_qr/preview",
        json={"w": 58, "h": 40, "items": [qr(), text("serial", 216, 105)]},
        headers=auth_cookie(director),
    )
    assert drawn.status_code == 200
    data = drawn.json()["data"]
    with Image.open(io.BytesIO(base64.b64decode(data["png"]))) as image:
        assert image.size == (58 * 8 * 3, 40 * 8 * 3)
    assert data["warnings"] == [
        "До краю наклейки менше ніж 4 модулі тихої зони — сканер може читати гірше"
    ]

    refused = await client.post(
        "/api/v1/admin/label-layouts/unit_qr/preview",
        json={"w": 58, "h": 40, "items": [qr(), text("serial", 200, 105)]},
        headers=auth_cookie(director),
    )
    assert refused.status_code == 422
    assert refused.json()["detail"].startswith("Рядок «Серійний номер» заходить у тиху зону")


@pytest.mark.asyncio
async def test_a_save_is_the_next_version_and_a_stale_one_is_refused(
    db, client, make_worker, auth_cookie
):
    director = await boss(make_worker)
    url = "/api/v1/admin/label-layouts/unit_qr"
    first = await client.post(
        url,
        json={"w": 58, "h": 40, "items": [qr()], "note": "Лише QR", "over_version": 0},
        headers=auth_cookie(director),
    )
    assert first.status_code == 200, first.text
    assert first.json()["data"]["active_version"] == 1

    second = await client.post(
        url,
        json={
            "w": 58,
            "h": 40,
            "items": [qr(), text("serial", 216, 105)],
            "over_version": 1,
        },
        headers=auth_cookie(director),
    )
    assert second.status_code == 200
    versions = second.json()["data"]["versions"]
    assert [(v["version"], v["is_active"]) for v in versions] == [(2, True), (1, False)]

    stale = await client.post(
        url,
        json={"w": 58, "h": 40, "items": [qr(x=20)], "over_version": 1},
        headers=auth_cookie(director),
    )
    assert stale.status_code == 409
    assert stale.json()["code"] == "stale_version"
    assert stale.json()["detail"].startswith(f"{director.full_name} вже зберіг версію 2 о ")

    same = await client.post(
        url,
        json={"w": 58, "h": 40, "items": [qr(), text("serial", 216, 105)], "over_version": 2},
        headers=auth_cookie(director),
    )
    assert same.status_code == 422
    assert same.json()["detail"] == "Макет такий самий, як чинна версія 2 — зберігати нічого"

    rows = (await db.execute(select(LabelLayout.version))).scalars().all()
    assert sorted(rows) == [1, 2], "the refused saves wrote nothing"
    journal = (
        (
            await db.execute(
                select(AdminActionLog.description).where(
                    AdminActionLog.description.like("Зберіг макет%")
                )
            )
        )
        .scalars()
        .all()
    )
    assert journal == [
        "Зберіг макет «Етикетка виробу» 58 × 40: версія 1. Лише QR",
        "Зберіг макет «Етикетка виробу» 58 × 40: версія 2",
    ]


@pytest.mark.asyncio
async def test_a_restore_is_a_copy_and_as_in_the_code_hands_the_roll_back(db, make_worker):
    actor = await boss(make_worker)
    await label_layout_admin.save_layout(db, actor, UNIT, 58, 40, [qr()], None, 0)
    await label_layout_admin.save_layout(db, actor, UNIT, 58, 40, [qr(x=20)], None, 1)

    restored = await label_layout_admin.restore_layout(db, actor, UNIT, 58, 40, 1)
    assert restored["active_version"] == 3
    assert restored["active_items"] == [qr()]
    assert restored["versions"][0]["note"] == "Повернуто версію 1"

    code = await label_layout_admin.restore_layout(db, actor, UNIT, 58, 40, 0)
    assert code["active_version"] is None and len(code["versions"]) == 3
    spec = printer_for("spec")
    assert printer_service.build_unit_qr_job(
        "0000000123", ARTICLE, "10.10.2026", spec
    ) == ezpl_items(
        [unit_qr_items("0000000123", ARTICLE, "10.10.2026", spec)], spec, trailer=False
    ), "with no version printing, the code's own bytes again"

    with pytest.raises(ValidationError, match="і так друкується як у коді"):
        await label_layout_admin.restore_layout(db, actor, UNIT, 58, 40, 0)


@pytest.mark.asyncio
async def test_a_test_print_sends_the_draft_with_the_diagnostic_serial(
    db, make_worker, monkeypatch
):
    actor = await boss(make_worker)
    sent: list[tuple[str, bytes, str]] = []

    async def ready(_db, printer):
        return {"state": "mock", "device": "MOCK"}

    async def take(printer, job, title, kind, probe):
        sent.append((printer.code, job, kind))

    monkeypatch.setattr(printer_service, "refuse_unless_ready", ready)
    monkeypatch.setattr(printer_service, "print_and_wait", take)

    answer = await label_layout_admin.test_print_layout(
        db, actor, UNIT, 58, 40, [qr(), text("serial", 216, 105)], "spec"
    )
    assert answer == {"state": "mock", "device": "MOCK"}
    [(code, job, kind)] = sent
    assert code == "spec" and kind == UNIT
    assert b"AD,216,105,1,1,0,0,0000000000\r\n" in job
    assert not job.endswith(b"^L\r\nAD,1,1,1,1,0,0, \r\nE\r\n"), "no trailing blank"

    with pytest.raises(ValidationError, match="рулон 65 × 20, а макет — для 58 × 40"):
        await label_layout_admin.test_print_layout(db, actor, UNIT, 58, 40, [qr()], "batteries")


# ==========================================
# a roll no card holds yet («П-9b»)
# ==========================================


@pytest.mark.asyncio
async def test_the_list_names_every_roll_the_plant_holds_by_its_machines(
    db, client, make_worker, auth_cookie
):
    director = await boss(make_worker)
    listed = await client.get("/api/v1/admin/label-layouts", headers=auth_cookie(director))
    assert listed.status_code == 200
    rolls = listed.json()["rolls"]
    by_size = {(roll["w"], roll["h"]): roll["printers"] for roll in rolls}
    assert {"code": "spec", "label_uk": "Великі наклейки"} in by_size[(58, 40)]
    assert {"code": "batteries", "label_uk": "Батареї"} in by_size[(65, 20)]
    # The worker sticker's roll: no editable kind prints there, and the band
    # still offers it -- every card, not only the kind's.
    assert {"code": "people", "label_uk": "Працівники"} in by_size[(30, 20)]
    assert [(roll["w"], roll["h"]) for roll in rolls] == sorted(by_size)


@pytest.mark.asyncio
async def test_a_roll_no_card_holds_opens_on_the_codes_layout(db, client, make_worker, auth_cookie):
    director = await boss(make_worker)
    for kind in (UNIT, BATTERY_SMALL_KIND, BOX_KIND):
        answer = await client.get(
            f"/api/v1/admin/label-layouts/{kind}?w=47&h=33", headers=auth_cookie(director)
        )
        assert answer.status_code == 200, answer.text
        data = answer.json()["data"]
        assert data["roll"] == {"w": 47, "h": 33}
        assert data["printers"] == []
        assert data["code_items"], f"{kind}: the code lays the stand-in roll out"
        assert data["newest_version"] == 0 and data["versions"] == []


@pytest.mark.asyncio
async def test_a_roll_the_kind_cannot_hold_is_refused_not_raised(
    db, client, make_worker, auth_cookie
):
    director = await boss(make_worker)
    answer = await client.get(
        "/api/v1/admin/label-layouts/unit_qr?w=20&h=10", headers=auth_cookie(director)
    )
    assert answer.status_code == 422
    assert answer.json()["detail"] == (
        "Наклейка занадто мала для друку. Перевірте розміри в картці принтера."
    )


@pytest.mark.asyncio
async def test_an_abandoned_roll_leaves_no_row_and_a_saved_one_outlives_as_in_the_code(
    db, make_worker
):
    actor = await boss(make_worker)

    def rows_on(listed, w, h):
        return [row for row in listed if row["kind"] == UNIT and row["roll"] == {"w": w, "h": h}]

    opened = await label_layout_admin.layout_detail(db, UNIT, 47, 33)
    assert rows_on(await label_layout_admin.list_layouts(db), 47, 33) == [], (
        "opening the editor writes nothing"
    )

    await label_layout_admin.save_layout(db, actor, UNIT, 47, 33, opened["code_items"], None, 0)
    [row] = rows_on(await label_layout_admin.list_layouts(db), 47, 33)
    assert row["printers"] == [] and row["active"]["version"] == 1

    await label_layout_admin.restore_layout(db, actor, UNIT, 47, 33, 0)
    [row] = rows_on(await label_layout_admin.list_layouts(db), 47, 33)
    assert row["active"] is None and row["versions"] == 1, "the history keeps the row"
