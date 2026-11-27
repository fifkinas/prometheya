"""«Надрукувати наклейку на ПК» («ПГ-4», P-168 D5).

What is pinned: the bytes sent to the machine and the preview shown before
are built from one list of placed items; the line is one line, at the largest
multiplier the roll holds, in cp1251 text commands; a roll too narrow is a 422
with the sentence; an unknown PC or printer is a 404; a machine that is not
ready refuses before anything is queued and nothing is journaled; the page's
right guards both routes.
"""

import base64
from datetime import UTC, datetime

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from core.printer_registry import BUILTIN_PRINTERS
from database.models import AdminActionLog, PrintAgent
from services import pc_sticker, printer_service
from services.label_render import (
    CELL_W,
    DOTS_PER_MM,
    MARGIN_MM,
    MAX_MULTIPLIER,
    ezpl_items,
    label_png,
    render_items,
    to_cp1251,
)

SPEC = BUILTIN_PRINTERS["spec"]  # 58 x 40
PEOPLE = BUILTIN_PRINTERS["people"]  # 30 x 20


def url(agent_id: int) -> str:
    return f"/api/v1/admin/devices/pcs/{agent_id}/sticker"


class Sent:
    def __init__(self) -> None:
        self.runs: list[tuple[str, str, str, bytes]] = []
        self.refusal: HTTPException | None = None


@pytest.fixture
def sent(monkeypatch) -> Sent:
    seen = Sent()

    async def ready(db, printer):
        if seen.refusal is not None:
            raise seen.refusal
        return {"state": "serial", "device": "/dev/usb/lp0"}

    async def wait(printer, ezpl_bytes, title, label_kind, probe):
        seen.runs.append((printer.code, title, label_kind, ezpl_bytes))

    monkeypatch.setattr(printer_service, "refuse_unless_ready", ready)
    monkeypatch.setattr(printer_service, "print_and_wait", wait)
    return seen


async def a_pc(db, hostname: str = "station-1", label: str = "") -> PrintAgent:
    agent = PrintAgent(
        label_uk=label,
        hostname=hostname,
        registered_at=datetime.now(UTC),
        registered_by_name="Тест Директор",
    )
    db.add(agent)
    await db.flush()
    return agent


async def journal(db) -> list[str]:
    return list(
        (
            await db.execute(
                select(AdminActionLog.description)
                .where(AdminActionLog.action_type == "Пристрої")
                .order_by(AdminActionLog.id)
            )
        ).scalars()
    )


def test_one_line_at_the_largest_multiplier_the_roll_holds():
    [item] = pc_sticker.sticker_items("station-1", SPEC)
    assert item.text == "ПК столу · station-1"
    avail = (SPEC.width_mm - 2 * MARGIN_MM) * DOTS_PER_MM
    assert len(item.text) * CELL_W * item.mult <= avail
    assert item.mult == MAX_MULTIPLIER or len(item.text) * CELL_W * (item.mult + 1) > avail
    # A short name grows: the size follows the roll, not a constant.
    [short] = pc_sticker.sticker_items("1", SPEC)
    assert short.mult > item.mult


def test_the_bytes_are_cp1251_text_commands_of_the_same_items():
    items = pc_sticker.sticker_items("Збирання 1_1", SPEC)
    job = ezpl_items([items], SPEC)
    assert to_cp1251("ПК столу · Збирання 1_1") in job
    # One `^L…E` block for the sticker, then the trailer every one-off job ends with.
    assert job.count(b"^L\r\n") == 2


def test_a_roll_too_narrow_for_one_line_is_refused_in_a_sentence():
    with pytest.raises(pc_sticker.ValidationError) as caught:
        pc_sticker.sticker_items("station-1", PEOPLE)
    assert caught.value.detail == (
        "Наклейка «ПК столу · station-1» не вміщається в один рядок на рулоні 30 × 20 мм. "
        "Оберіть принтер із ширшою наклейкою."
    )


@pytest.mark.asyncio
async def test_the_preview_and_the_print_come_from_one_set_of_items(
    db, make_worker, client, auth_cookie, sent
):
    boss = await make_worker(role="super_admin", tg_chat_id="3691001")
    agent = await a_pc(db, label="Збирання 1_1")
    items = pc_sticker.sticker_items("Збирання 1_1", SPEC)

    shown = await client.get(
        url(agent.id), params={"printer_code": "spec"}, headers=auth_cookie(boss)
    )
    printed = await client.post(
        url(agent.id), json={"printer_code": "spec"}, headers=auth_cookie(boss)
    )

    assert shown.status_code == 200
    assert shown.json()["data"]["text"] == "ПК столу · Збирання 1_1"
    assert base64.b64decode(shown.json()["data"]["png"]) == label_png(render_items(items, SPEC))
    assert printed.status_code == 200
    [(code, title, kind, job)] = sent.runs
    assert (code, title, kind) == ("spec", "ПК столу · Збирання 1_1", "test")
    assert job == ezpl_items([items], SPEC)
    assert await journal(db) == [
        "Надрукував наклейку «ПК столу · Збирання 1_1» на принтері «Великі наклейки»"
    ]


@pytest.mark.asyncio
async def test_a_narrow_roll_is_a_422_on_both_routes_and_nothing_is_sent(
    db, make_worker, client, auth_cookie, sent
):
    boss = await make_worker(role="super_admin", tg_chat_id="3691002")
    agent = await a_pc(db)

    shown = await client.get(
        url(agent.id), params={"printer_code": "people"}, headers=auth_cookie(boss)
    )
    printed = await client.post(
        url(agent.id), json={"printer_code": "people"}, headers=auth_cookie(boss)
    )

    for answer in (shown, printed):
        assert answer.status_code == 422
        assert "не вміщається в один рядок" in answer.json()["detail"]
    assert sent.runs == []
    assert await journal(db) == []


@pytest.mark.asyncio
async def test_a_machine_that_is_not_ready_refuses_and_nothing_is_journaled(
    db, make_worker, client, auth_cookie, sent
):
    boss = await make_worker(role="super_admin", tg_chat_id="3691003")
    agent = await a_pc(db)
    sent.refusal = HTTPException(status_code=503, detail="Принтер не відповідає")

    answer = await client.post(
        url(agent.id), json={"printer_code": "spec"}, headers=auth_cookie(boss)
    )

    assert answer.status_code == 503
    assert answer.json()["detail"] == "Принтер не відповідає"
    assert sent.runs == []
    assert await journal(db) == []


@pytest.mark.asyncio
async def test_an_unknown_pc_or_printer_is_a_404(db, make_worker, client, auth_cookie, sent):
    boss = await make_worker(role="super_admin", tg_chat_id="3691004")
    agent = await a_pc(db)

    no_pc = await client.get(
        url(999999), params={"printer_code": "spec"}, headers=auth_cookie(boss)
    )
    no_printer = await client.post(
        url(agent.id), json={"printer_code": "nope"}, headers=auth_cookie(boss)
    )

    assert no_pc.status_code == 404
    assert no_printer.status_code == 404
    assert no_printer.json()["detail"] == "Такого принтера немає"
    assert sent.runs == []


@pytest.mark.asyncio
async def test_both_routes_need_the_pages_right(db, make_worker, client, auth_cookie, sent):
    reader = await make_worker(role="hr", tg_chat_id="3691005")
    agent = await a_pc(db)

    shown = await client.get(
        url(agent.id), params={"printer_code": "spec"}, headers=auth_cookie(reader)
    )
    printed = await client.post(
        url(agent.id), json={"printer_code": "spec"}, headers=auth_cookie(reader)
    )

    assert shown.status_code == 403
    assert printed.status_code == 403
    assert sent.runs == []
