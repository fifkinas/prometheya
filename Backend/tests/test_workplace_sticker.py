"""One table's own card, and the panel route that reprints it («М-4», 17.09.2026).

A sticker is handled every shift and wears out one at a time, so the card has
to say the same thing the sheet said: the QR of `<base>/w/<code>`, that table's
name, that table's code. What is new here is the base — a sticker lives on a
table for years, so it carries the public name whatever `FRONTEND_URL` happens
to hold that day — and the audit row every render leaves.

The symbol is read back the way `test_workplace_qr.py` reads the sheet's: a
decoder when one is importable, else module by module against the matrix the
same library builds for the URL.
"""

import io
import uuid

import pytest
from PIL import Image
from sqlalchemy import select

from database.models import LabelRun, Workplace
from services.label_render import qr_matrix
from services.production_service import qr_base_url
from services.workplace_qr import (
    CARD_AIR_MM,
    CARD_BORDER_MM,
    CARD_CODE_MM,
    CARD_LABEL_MM,
    CARD_MM,
    CARD_PADDING_MM,
    ELLIPSIS,
    QUIET_MODULES,
    _px,
    fit_text,
    line_height,
    render_qr_card,
)

API = "/api/v1/production"
BASE = "https://svarog.net.ua"
CODE = "asm_1"
LABEL = "Складання 1"


def _open(png: bytes) -> Image.Image:
    return Image.open(io.BytesIO(png))


def _decoder():
    try:
        from pyzbar.pyzbar import decode  # type: ignore[import-not-found]
    except Exception:
        return None
    return lambda image: [symbol.data.decode() for symbol in decode(image)]


def _layout(code: str, label: str) -> tuple[int, int, int, int]:
    """(padding, top band, bottom band, room) — the renderer's own arithmetic."""
    side = _px(CARD_MM)
    padding = _px(CARD_BORDER_MM) + _px(CARD_PADDING_MM)
    inner = side - 2 * padding
    air = _px(CARD_AIR_MM)
    label_font, label_lines = fit_text(label, True, _px(CARD_LABEL_MM), inner)
    code_font, code_lines = fit_text(code, True, _px(CARD_CODE_MM), inner)
    top = len(label_lines) * line_height(label_font) + air
    bottom = len(code_lines) * line_height(code_font) + air
    return padding, top, bottom, inner - top - bottom


def _symbol_box(code: str, label: str) -> tuple[int, int, int, int]:
    side = _px(CARD_MM)
    padding, top, _bottom, room = _layout(code, label)
    return padding, padding + top, side - padding, padding + top + room


def _read_symbol(card: Image.Image, box: tuple[int, int, int, int], modules: int):
    zone = card.crop(box)
    dark = zone.point(lambda value: 255 if value < 128 else 0)
    bbox = dark.getbbox()
    assert bbox, "no symbol on the card"
    x0, y0, x1, y1 = bbox
    assert x1 - x0 == y1 - y0, "the symbol is square"
    assert (x1 - x0) % modules == 0, "whole pixels per module"
    module = (x1 - x0) // modules
    return [
        [
            zone.getpixel((x0 + c * module + module // 2, y0 + r * module + module // 2)) < 128
            for c in range(modules)
        ]
        for r in range(modules)
    ]


# --------------------------------------------------------------------------
# The card itself
# --------------------------------------------------------------------------


def test_the_card_is_a_100_mm_square_png_at_300_dpi():
    image = _open(render_qr_card(CODE, LABEL, BASE))

    assert image.format == "PNG"
    assert image.size == (_px(CARD_MM), _px(CARD_MM)) == (1181, 1181)
    x_dpi, y_dpi = image.info["dpi"]
    assert x_dpi == pytest.approx(300, abs=0.5)
    assert y_dpi == pytest.approx(300, abs=0.5)


def test_the_card_carries_its_own_table_url():
    # A trailing slash on the base must not become «//w/».
    card = _open(render_qr_card(CODE, LABEL, BASE + "/")).convert("L")
    url = f"{BASE}/w/{CODE}"
    decode = _decoder()

    if decode is not None:
        assert decode(card) == [url]
    else:
        expected = qr_matrix(url)
        assert _read_symbol(card, _symbol_box(CODE, LABEL), len(expected)) == expected


def test_the_name_is_above_the_symbol_and_the_code_below_it():
    card = _open(render_qr_card(CODE, LABEL, BASE)).convert("L")
    side = _px(CARD_MM)
    padding, top, bottom, _room = _layout(CODE, LABEL)

    # Ink above the symbol and ink below it, and nothing at all outside the
    # padding — a name that overran would be caught by the strips below.
    assert card.crop((padding, padding, side - padding, padding + top)).getextrema()[0] < 128
    assert (
        card.crop((padding, side - padding - bottom, side - padding, side - padding)).getextrema()[
            0
        ]
        < 128
    )
    # The code is the largest type on the card: it is what a person reads out
    # when a camera will not see the symbol.
    code_font, _lines = fit_text(CODE, True, _px(CARD_CODE_MM), side - 2 * padding)
    label_font, _lines = fit_text(LABEL, True, _px(CARD_LABEL_MM), side - 2 * padding)
    assert code_font.size > label_font.size


def test_the_symbol_is_larger_than_any_cell_of_the_sheet():
    # The reason a worn sticker is reprinted as a card and not as a one-table
    # sheet: 47 mm is the biggest symbol the sheet's largest grid gives.
    card = _open(render_qr_card(CODE, LABEL, BASE)).convert("L")
    zone = card.crop(_symbol_box(CODE, LABEL))
    x0, y0, x1, _y1 = zone.point(lambda value: 255 if value < 128 else 0).getbbox()

    # The bbox is the ink; the symbol is that plus its quiet zone on all sides.
    modules = len(qr_matrix(f"{BASE}/w/{CODE}", QUIET_MODULES))
    module = (x1 - x0) // (modules - 2 * QUIET_MODULES)
    assert modules * module * 25.4 / 300 > 47
    # And the quiet zone is inside the card, not cut off by the padding.
    assert x0 >= QUIET_MODULES * module
    assert y0 >= QUIET_MODULES * module


# A name at the column's 80-character limit, with spaces, and one without any.
LONGEST_NAME = ("Дільниця зварювання акумуляторних батарей номер " * 2)[:80].rstrip()
ONE_WORD_NAME = "Ж" * 80


@pytest.mark.parametrize("label", [LONGEST_NAME, ONE_WORD_NAME, LABEL])
def test_nothing_is_ever_drawn_outside_the_cut_line(label):
    code = "x" * 16
    card = _open(render_qr_card(code, label, BASE)).convert("L")
    side = _px(CARD_MM)
    padding, _top, _bottom, _room = _layout(code, label)
    border = _px(CARD_BORDER_MM)

    # The paper between the cut line and what the card carries: anything
    # darker than near-white there is ink that ran over.
    strips = [
        (border + 3, border + 3, padding, side - border - 3),
        (side - padding, border + 3, side - border - 3, side - border - 3),
        (border + 3, border + 3, side - border - 3, padding),
        (border + 3, side - padding, side - border - 3, side - border - 3),
    ]
    for strip in strips:
        assert card.crop(strip).getextrema()[0] >= 200, strip
    # And outside the cut line the card is blank paper.
    assert card.crop((0, 0, side, border - 1)).getextrema() == (255, 255)


def test_the_card_is_wide_enough_that_no_name_loses_its_tail():
    # A cell of the sheet cuts the longest names with an ellipsis; the card is
    # 100 mm wide, so the same names wrap to two lines and keep every letter.
    room = _px(CARD_MM) - 2 * _layout(CODE, LABEL)[0]

    for name in (LONGEST_NAME, ONE_WORD_NAME):
        _font, lines = fit_text(name, True, _px(CARD_LABEL_MM), room)
        assert len(lines) <= 2, name
        assert "".join(lines).replace(" ", "") == name.replace(" ", ""), lines
        assert not lines[-1].endswith(ELLIPSIS), lines
    # The code is 16 characters at most, so it always fits one line.
    _font, lines = fit_text("x" * 16, True, _px(CARD_CODE_MM), room)
    assert lines == ["x" * 16]


# --------------------------------------------------------------------------
# Where a sticker points
# --------------------------------------------------------------------------


def test_the_sticker_carries_the_public_name_whatever_frontend_url_holds(monkeypatch):
    # FRONTEND_URL is the LAN address on this plant and a public name in the
    # deploy's secret; a sticker may bake in neither by accident.
    monkeypatch.setenv("FRONTEND_URL", "http://192.168.0.109:3000")
    monkeypatch.delenv("PUBLIC_BASE_URL", raising=False)

    assert qr_base_url() == BASE

    monkeypatch.setenv("PUBLIC_BASE_URL", "https://example.test/")
    assert qr_base_url() == "https://example.test/"


# --------------------------------------------------------------------------
# The panel's route
# --------------------------------------------------------------------------


async def make_workplace(db, kind: str | None = "assembly", *, active: bool = True) -> Workplace:
    workplace = Workplace(
        code=f"s_{uuid.uuid4().hex[:10]}",
        station_kind=kind,
        label_uk=f"Стіл {uuid.uuid4().hex[:4]}",
        is_active=active,
    )
    db.add(workplace)
    await db.flush()
    return workplace


@pytest.mark.db
async def test_the_route_answers_a_png_that_is_never_cached(client, db, make_worker, auth_cookie):
    lead = await make_worker("shift_lead")
    table = await make_workplace(db)

    resp = await client.get(f"{API}/workplaces/{table.id}/qr.png", headers=auth_cookie(lead))

    assert resp.status_code == 200, resp.text
    assert resp.headers["content-type"] == "image/png"
    assert resp.headers["cache-control"] == "no-store"
    assert _open(resp.content).size == (_px(CARD_MM), _px(CARD_MM))


@pytest.mark.db
async def test_every_card_leaves_one_row_saying_who_printed_it(
    client, db, make_worker, auth_cookie
):
    lead = await make_worker("shift_lead")
    table = await make_workplace(db)

    await client.get(f"{API}/workplaces/{table.id}/qr.png", headers=auth_cookie(lead))

    row = (
        (await db.execute(select(LabelRun).where(LabelRun.workplace_id == table.id)))
        .scalars()
        .one()
    )
    assert row.label_kind == "workplace_qr"
    assert row.source == "panel"
    assert row.actor_worker_id == lead.id
    # One card rendered and handed over: that is the whole of what this path
    # knows. Whether the office printer put ink on paper it is never told.
    assert (row.requested, row.printed, row.unprinted) == (1, 1, None)
    assert row.printer_code == "browser"


@pytest.mark.db
async def test_a_table_that_does_not_exist_has_no_card(client, make_worker, auth_cookie):
    lead = await make_worker("shift_lead")

    resp = await client.get(f"{API}/workplaces/999999/qr.png", headers=auth_cookie(lead))

    assert resp.status_code == 404
    assert resp.json()["detail"] == "Стіл не знайдено. Оновіть сторінку."


@pytest.mark.db
async def test_the_card_is_behind_manage_production(client, db, make_worker, auth_cookie):
    table = await make_workplace(db)
    path = f"{API}/workplaces/{table.id}/qr.png"

    assert (await client.get(path)).status_code == 401

    senior = await make_worker("senior")
    refused = await client.get(path, headers=auth_cookie(senior))
    assert refused.status_code == 403
    # A refusal renders nothing, so it records nothing.
    rows = (await db.execute(select(LabelRun).where(LabelRun.workplace_id == table.id))).all()
    assert rows == []


@pytest.mark.db
async def test_a_table_that_is_switched_off_prints_no_sticker(client, db, make_worker, auth_cookie):
    """A code never changes, so an old sticker keeps working — but a laminated
    card for a table that answers `INACTIVE_WORKPLACE` to every scan is paper
    spent on a refusal («О-9», 19.09.2026). The sheet already skips such a
    table; the card now says why.
    """
    lead = await make_worker("shift_lead")
    table = await make_workplace(db, active=False)

    resp = await client.get(f"{API}/workplaces/{table.id}/qr.png", headers=auth_cookie(lead))

    assert resp.status_code == 409
    assert resp.json()["detail"] == "Стіл вимкнено - наклейка не друкується."
    rows = (await db.execute(select(LabelRun).where(LabelRun.workplace_id == table.id))).all()
    assert rows == []
