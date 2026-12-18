"""The orders from Dnipro («У-2», 02.10.2026): placed, corrected, shipped, with papers.

The owner asked that everyone hear who placed it, how many, and which number
changed to which, with the invoices attached. What is pinned here: the number
an order gets, revision 0 and every correction after it as words, the three
audiences that hear it and the placer who does not, the refusals that read the
scan log (a quantity below what is made, a placer cancelling an order in work,
a shipment short of «ВТК»), and the files -- typed by their bytes, never their
names, capped by size and count, served as attachments.
"""

import io
import uuid
import zipfile
from datetime import timedelta

import pytest
import pytest_asyncio
from sqlalchemy import select, text

import services.telegram_service as tg
from core.serials import mint_serial
from core.timeutils import now_kyiv, today_kyiv
from database.models import (
    AdminActionLog,
    BatteryConfig,
    BatteryUnit,
    ProductionOrderFile,
)
from services.order_service import ORDER_FILES_MAX, safe_filename, sniff

pytestmark = [pytest.mark.asyncio, pytest.mark.db]

ORDERS = "/api/v1/orders"
PDF_BYTES = b"%PDF-1.4\n1 0 obj << >> endobj\ntrailer << >>\n%%EOF\n"


def office_file(part: str) -> bytes:
    """The smallest zip an OOXML sniff accepts: the manifest and one part folder."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("[Content_Types].xml", "<Types/>")
        archive.writestr(f"{part}/document.xml", "<x/>")
    return buffer.getvalue()


@pytest.fixture
def sent(monkeypatch):
    """Every Telegram fan-out the routes schedule, as (chat ids, text)."""
    captured: list[tuple[set[str], str]] = []

    async def capture(chat_ids, text, document=None):
        captured.append((set(chat_ids), text))

    monkeypatch.setattr(tg, "notify_chats", capture)
    return captured


@pytest_asyncio.fixture
async def bundle(db) -> str:
    from core.role_registry import refresh_roles

    code = (
        await db.execute(
            text("SELECT default_role_code FROM specializations WHERE code = 'order_manager'")
        )
    ).scalar_one()
    await refresh_roles(db)
    return code


async def a_partner(make_worker, bundle, chat: str, name: str = "Партнер Із Дніпра"):
    return await make_worker(
        bundle,
        full_name=name,
        specialization="order_manager",
        tg_chat_id=chat,
        first_password_open_until=now_kyiv() + timedelta(hours=1),
    )


@pytest_asyncio.fixture
async def partner(make_worker, bundle):
    return await a_partner(make_worker, bundle, "4400001")


@pytest_asyncio.fixture
async def director(make_worker):
    return await make_worker("super_admin", full_name="Директор Заводу", tg_chat_id="4400003")


async def a_card(db, prefix: str = "3S4P") -> BatteryConfig:
    card = BatteryConfig(name=f"{prefix}-{uuid.uuid4().hex[:6]}", norm=1)
    db.add(card)
    await db.flush()
    return card


async def units(db, order_id: int, card: BatteryConfig, stage: str, count: int) -> None:
    for _ in range(count):
        n = (await db.execute(text("SELECT nextval('battery_unit_serial_seq')"))).scalar_one()
        unit = BatteryUnit(
            serial=mint_serial(n), battery_id=card.id, current_stage=stage, order_id=order_id
        )
        if stage == "discarded":
            unit.discarded_at = now_kyiv()
            unit.discarded_by_name = "Тест"
        db.add(unit)
    await db.flush()


async def place(client, auth_cookie, who, items, **fields):
    body = {"customer": "ТОВ «Дніпро-Енерго»", "items": items, **fields}
    return await client.post(ORDERS, json=body, headers=auth_cookie(who))


# ---------------------------------------------------------------------------
# Placing and correcting
# ---------------------------------------------------------------------------


async def test_placing_numbers_the_order_and_tells_three_audiences_not_the_placer(
    db, client, auth_cookie, make_worker, partner, director, sent
):
    await make_worker("sub_admin", tg_chat_id="4400002")
    await make_worker("worker", tg_chat_id="4400004")
    card = await a_card(db)
    due = (today_kyiv() + timedelta(days=10)).isoformat()

    answer = await place(
        client,
        auth_cookie,
        partner,
        [{"battery_id": card.id, "quantity": 1500}],
        external_number="DN-77",
        due_date=due,
    )

    assert answer.status_code == 200, answer.text
    order = answer.json()["data"]
    assert order["order_number"] == f"ORD-{order['id']:05d}"
    assert order["status"] == "placed"
    assert order["placed_by_name"] == "Партнер Із Дніпра"
    assert [r["revision"] for r in order["revisions"]] == [0]
    assert order["items"][0]["quantity"] == 1500
    assert order["items"][0]["made"] == 0
    assert order["acts"] == {
        "may_edit": True,
        "may_cancel": True,
        "may_ship": False,
        "ship_refusal": None,
        # «ЗВ-1»: the partner neither sends nor voids; he reads the shipments.
        "may_send": False,
        "send_refusal": None,
        "may_void": False,
        # «ЗВ-6»: the office attaches a truck's waybill with MANAGE_ORDERS alone.
        "may_waybill": True,
        "may_delete_waybill_file": True,
        # «ЗВ-7»: only a shipped order is continued.
        "may_continue": False,
        # «ЗВ-9»: the close by hand is the plant's, and only a closed order is archived.
        "may_close": False,
        "close_refusal": None,
        "may_archive": False,
        "may_unarchive": False,
    }
    assert order["shipments"] == []
    assert (order["shipped"], order["remaining"]) == (0, 1500)

    assert len(sent) == 1
    chats, words = sent[0]
    assert {"4400002", "4400003"} <= chats
    assert "4400001" not in chats
    assert "4400004" not in chats
    assert f"Нове замовлення № {order['id']}" in words
    assert f"{card.name} × 1500" in words
    assert "Партнер Із Дніпра" in words

    journal = (
        (await db.execute(select(AdminActionLog).where(AdminActionLog.action_type == "Замовлення")))
        .scalars()
        .all()
    )
    assert any(f"№ {order['id']}" in row.description for row in journal)


async def test_a_new_order_is_told_to_the_seniors_and_above_and_to_nobody_below(
    client, auth_cookie, make_worker, bundle, director, sent, db
):
    """The owner, 14.12.2026: «тільки керівництву, старшим і вище» — a right given by hand is not enough."""
    await make_worker("senior", tg_chat_id="4400011")
    await make_worker("shift_lead", tg_chat_id="4400012")
    await make_worker("worker", tg_chat_id="4400013", granted_permissions=["submit_reports"])
    await a_partner(make_worker, bundle, "4400014", name="Інший Партнер")
    card = await a_card(db)

    answer = await place(client, auth_cookie, director, [{"battery_id": card.id, "quantity": 10}])

    assert answer.status_code == 200, answer.text
    chats, _ = sent[0]
    assert {"4400011", "4400012"} <= chats
    assert not {"4400013", "4400014"} & chats


async def test_a_correction_is_a_numbered_difference_in_words(
    db, client, auth_cookie, partner, director, sent
):
    first, second = await a_card(db, "3S4P"), await a_card(db, "8S4P")
    placed = (
        await place(client, auth_cookie, partner, [{"battery_id": first.id, "quantity": 10}])
    ).json()["data"]
    sent.clear()
    due = today_kyiv() + timedelta(days=5)

    answer = await client.put(
        f"{ORDERS}/{placed['id']}",
        json={
            "customer": placed["customer"],
            "due_date": due.isoformat(),
            "items": [
                {"battery_id": first.id, "quantity": 12},
                {"battery_id": second.id, "quantity": 4},
            ],
            "change_note": "Дніпро додав 8S4P",
        },
        headers=auth_cookie(partner),
    )

    assert answer.status_code == 200, answer.text
    order = answer.json()["data"]
    assert [r["revision"] for r in order["revisions"]] == [1, 0]
    latest = order["revisions"][0]
    assert latest["note"] == "Дніпро додав 8S4P"
    assert f"{first.name}: 10 → 12 шт" in latest["lines"]
    assert f"{second.name}: додано 4 шт" in latest["lines"]
    assert f"термін: - → {due.strftime('%d.%m.%Y')}" in latest["lines"]
    assert [i["article"] for i in order["items"]] == [first.name, second.name]

    assert len(sent) == 1
    assert f"{first.name}: 10 → 12 шт" in sent[0][1]
    assert "Партнер Із Дніпра" in sent[0][1]

    same = await client.put(
        f"{ORDERS}/{placed['id']}",
        json={
            "customer": placed["customer"],
            "due_date": due.isoformat(),
            "items": [
                {"battery_id": first.id, "quantity": 12},
                {"battery_id": second.id, "quantity": 4},
            ],
        },
        headers=auth_cookie(partner),
    )
    assert same.status_code == 422
    assert same.json()["detail"].startswith("Нічого не змінено")


async def test_the_form_is_refused_in_sentences(db, client, auth_cookie, partner):
    card = await a_card(db)
    cases = [
        ([], {}, "Додайте хоча б один виріб"),
        (
            [{"battery_id": card.id, "quantity": 1}, {"battery_id": card.id, "quantity": 2}],
            {},
            "Цей виріб уже є в замовленні - змініть кількість у його рядку",
        ),
        ([{"battery_id": card.id, "quantity": 0}], {}, "Кількість у позиції - від 1 до 100 000"),
        (
            [{"battery_id": card.id, "quantity": 1}],
            {"due_date": (today_kyiv() - timedelta(days=1)).isoformat()},
            "Термін не може бути в минулому",
        ),
        (
            [{"battery_id": card.id, "quantity": 1}],
            {"customer": "  "},
            "Вкажіть замовника - від кого це замовлення",
        ),
    ]
    for items, fields, sentence in cases:
        answer = await place(client, auth_cookie, partner, items, **fields)
        assert answer.status_code == 422, (sentence, answer.text)
        assert answer.json()["detail"] == sentence

    missing = await place(client, auth_cookie, partner, [{"battery_id": 9_999_999, "quantity": 1}])
    assert missing.status_code == 404
    assert missing.json()["detail"] == "Виріб не знайдено - оновіть сторінку і оберіть його ще раз"


async def test_a_quantity_cannot_drop_below_what_is_made(db, client, auth_cookie, partner):
    card, other = await a_card(db), await a_card(db)
    placed = (
        await place(
            client,
            auth_cookie,
            partner,
            [{"battery_id": card.id, "quantity": 10}, {"battery_id": other.id, "quantity": 5}],
        )
    ).json()["data"]
    await units(db, placed["id"], card, "assembled", 2)
    await units(db, placed["id"], card, "ready", 1)
    # Neither a discarded label nor a pack at «Брак» is made.
    await units(db, placed["id"], card, "discarded", 4)
    await units(db, placed["id"], other, "welded", 1)

    def body(quantity: int, keep_other: bool = True) -> dict:
        items = [{"battery_id": card.id, "quantity": quantity}]
        if keep_other:
            items.append({"battery_id": other.id, "quantity": 5})
        return {"customer": placed["customer"], "items": items}

    below = await client.put(f"{ORDERS}/{placed['id']}", json=body(2), headers=auth_cookie(partner))
    assert below.status_code == 409
    assert below.json()["detail"] == f"Для {card.name} вже виготовлено 3 - менше вказати не можна"

    removed = await client.put(
        f"{ORDERS}/{placed['id']}", json=body(10, keep_other=False), headers=auth_cookie(partner)
    )
    assert removed.status_code == 409
    assert "прибрати виріб із замовлення не можна" in removed.json()["detail"]

    exactly = await client.put(
        f"{ORDERS}/{placed['id']}", json=body(3), headers=auth_cookie(partner)
    )
    assert exactly.status_code == 200, exactly.text
    item = exactly.json()["data"]["items"][0]
    assert (item["made"], item["ready"]) == (3, 1)


# ---------------------------------------------------------------------------
# Cancelling and shipping
# ---------------------------------------------------------------------------


async def test_the_placer_cancels_only_while_nothing_is_made(
    db, client, auth_cookie, make_worker, bundle, partner, director, sent
):
    second_partner = await a_partner(make_worker, bundle, "4400005", name="Другий Партнер")
    card = await a_card(db)
    first = (
        await place(client, auth_cookie, partner, [{"battery_id": card.id, "quantity": 5}])
    ).json()["data"]
    second = (
        await place(client, auth_cookie, partner, [{"battery_id": card.id, "quantity": 5}])
    ).json()["data"]
    await units(db, second["id"], card, "assembled", 1)

    no_reason = await client.post(
        f"{ORDERS}/{first['id']}/cancel", json={"reason": " "}, headers=auth_cookie(partner)
    )
    assert no_reason.status_code == 422

    not_his = await client.post(
        f"{ORDERS}/{first['id']}/cancel",
        json={"reason": "Помилка"},
        headers=auth_cookie(second_partner),
    )
    assert not_his.status_code == 403

    sent.clear()
    cancelled = await client.post(
        f"{ORDERS}/{first['id']}/cancel", json={"reason": "Дубль"}, headers=auth_cookie(partner)
    )
    assert cancelled.status_code == 200, cancelled.text
    assert cancelled.json()["data"]["status"] == "cancelled"
    assert cancelled.json()["data"]["cancel_reason"] == "Дубль"
    assert "скасовано" in sent[0][1]

    in_work = await client.post(
        f"{ORDERS}/{second['id']}/cancel",
        json={"reason": "Передумали"},
        headers=auth_cookie(partner),
    )
    assert in_work.status_code == 409
    assert "уже виготовлено 1 шт" in in_work.json()["detail"]
    assert (await client.get(f"{ORDERS}/{second['id']}", headers=auth_cookie(partner))).json()[
        "data"
    ]["acts"]["may_cancel"] is False

    by_the_plant = await client.post(
        f"{ORDERS}/{second['id']}/cancel",
        json={"reason": "Замовник відмовився"},
        headers=auth_cookie(director),
    )
    assert by_the_plant.status_code == 200

    edit = await client.put(
        f"{ORDERS}/{second['id']}",
        json={"customer": "x", "items": [{"battery_id": card.id, "quantity": 5}]},
        headers=auth_cookie(partner),
    )
    assert edit.status_code == 409
    assert edit.json()["detail"] == "Замовлення скасовано - зміни неможливі, оформіть нове"


async def test_shipping_is_the_plants_act_and_needs_every_pack_through_vtk(
    db, client, auth_cookie, partner, director, sent
):
    card = await a_card(db)
    placed = (
        await place(client, auth_cookie, partner, [{"battery_id": card.id, "quantity": 3}])
    ).json()["data"]
    await units(db, placed["id"], card, "ready", 2)
    await units(db, placed["id"], card, "soldered", 1)

    partner_try = await client.post(f"{ORDERS}/{placed['id']}/ship", headers=auth_cookie(partner))
    assert partner_try.status_code == 403

    page = (await client.get(f"{ORDERS}/{placed['id']}", headers=auth_cookie(director))).json()
    refusal = f"{card.name}: готово 2 з 3 - відвантажити можна після ВТК решти"
    assert page["data"]["acts"]["may_ship"] is False
    assert page["data"]["acts"]["ship_refusal"] == refusal

    short = await client.post(f"{ORDERS}/{placed['id']}/ship", headers=auth_cookie(director))
    assert short.status_code == 409
    assert short.json()["detail"] == refusal

    await db.execute(
        text("UPDATE battery_units SET current_stage = 'ready' WHERE order_id = :o"),
        {"o": placed["id"]},
    )
    sent.clear()
    shipped = await client.post(f"{ORDERS}/{placed['id']}/ship", headers=auth_cookie(director))
    assert shipped.status_code == 200, shipped.text
    data = shipped.json()["data"]
    assert data["status"] == "shipped"
    assert data["shipped_by_name"] == "Директор Заводу"
    assert "відвантажено" in sent[0][1]
    assert "4400001" in sent[0][0]
    assert "4400003" not in sent[0][0]

    edit = await client.put(
        f"{ORDERS}/{placed['id']}",
        json={"customer": "x", "items": [{"battery_id": card.id, "quantity": 3}]},
        headers=auth_cookie(partner),
    )
    # «ЗВ-7»: a shipped order goes on only by a correction that leaves something owed.
    assert edit.status_code == 422
    assert (
        edit.json()["detail"] == "Щоб продовжити замовлення, збільште кількість або додайте виріб"
    )


# ---------------------------------------------------------------------------
# The list, the rights, the foreman's read
# ---------------------------------------------------------------------------


async def test_the_list_is_one_status_at_a_time_due_first(
    db, client, auth_cookie, make_worker, partner, director
):
    card = await a_card(db)
    later = (
        await place(
            client,
            auth_cookie,
            partner,
            [{"battery_id": card.id, "quantity": 1}],
            due_date=(today_kyiv() + timedelta(days=20)).isoformat(),
        )
    ).json()["data"]
    sooner = (
        await place(
            client,
            auth_cookie,
            partner,
            [{"battery_id": card.id, "quantity": 1}],
            due_date=(today_kyiv() + timedelta(days=2)).isoformat(),
        )
    ).json()["data"]
    gone = (
        await place(client, auth_cookie, partner, [{"battery_id": card.id, "quantity": 1}])
    ).json()["data"]
    await client.post(
        f"{ORDERS}/{gone['id']}/cancel", json={"reason": "Дубль"}, headers=auth_cookie(partner)
    )

    placed = (await client.get(ORDERS, headers=auth_cookie(partner))).json()["data"]
    ids = [o["id"] for o in placed]
    assert ids.index(sooner["id"]) < ids.index(later["id"])
    assert gone["id"] not in ids

    cancelled = (
        await client.get(f"{ORDERS}?status=cancelled", headers=auth_cookie(partner))
    ).json()["data"]
    assert [o["id"] for o in cancelled if o["id"] == gone["id"]] == [gone["id"]]

    foreman = await make_worker("sub_admin")
    active = await client.get("/api/v1/foreman/orders/active", headers=auth_cookie(foreman))
    assert active.status_code == 200
    active_ids = [o["id"] for o in active.json()]
    assert {sooner["id"], later["id"]} <= set(active_ids)
    assert gone["id"] not in active_ids

    worker = await make_worker("worker")
    refused = await client.get(ORDERS, headers=auth_cookie(worker))
    assert refused.status_code == 403
    assert (await client.get(ORDERS, headers=auth_cookie(foreman))).status_code == 403


# ---------------------------------------------------------------------------
# Files
# ---------------------------------------------------------------------------


async def test_files_are_typed_by_their_bytes_capped_and_served_as_attachments(
    db, client, auth_cookie, partner
):
    card = await a_card(db)
    order = (
        await place(client, auth_cookie, partner, [{"battery_id": card.id, "quantity": 1}])
    ).json()["data"]
    url = f"{ORDERS}/{order['id']}/files"
    headers = auth_cookie(partner)

    invoice = await client.post(
        url, files={"file": ("накладна.pdf", PDF_BYTES, "application/pdf")}, headers=headers
    )
    assert invoice.status_code == 200, invoice.text
    assert invoice.json()["data"]["kind"] == "invoice"
    assert invoice.json()["data"]["content_type"] == "application/pdf"

    disguised = await client.post(
        url,
        files={"file": ("рахунок.exe", office_file("xl"), "application/octet-stream")},
        params={"kind": "other"},
        headers=headers,
    )
    assert disguised.status_code == 200, disguised.text
    assert disguised.json()["data"]["filename"] == "рахунок.exe.xlsx"

    for name, body in (
        ("notes.txt", b"just text"),
        ("archive.zip", b"PK\x03\x04" + b"\x00" * 40),
        ("fake.pdf", b"MZ\x90\x00 an executable"),
    ):
        refused = await client.post(
            url, files={"file": (name, body, "application/pdf")}, headers=headers
        )
        assert refused.status_code == 422, name
        assert refused.json()["detail"] == "Файл має бути PDF, зображенням або документом Office"

    too_big = await client.post(
        url,
        files={"file": ("big.pdf", b"%PDF-" + b"0" * (10 * 1024 * 1024), "application/pdf")},
        headers=headers,
    )
    assert too_big.status_code == 413
    # An order's own paper is no waybill to photograph («ЗВ-16»).
    assert too_big.json()["detail"] == "Файл більший за 10 МБ. Зменшіть його або зробіть PDF."

    file_id = invoice.json()["data"]["id"]
    download = await client.get(f"{url}/{file_id}", headers=headers)
    assert download.status_code == 200
    assert download.content == PDF_BYTES
    assert download.headers["content-type"] == "application/pdf"
    assert download.headers["content-disposition"].startswith("attachment;")

    page = (await client.get(f"{ORDERS}/{order['id']}", headers=headers)).json()["data"]
    assert [f["kind"] for f in page["files"]] == ["invoice", "other"]
    assert "data" not in page["files"][0]

    gone = await client.delete(f"{url}/{file_id}", headers=headers)
    assert gone.status_code == 200
    assert (await client.get(f"{url}/{file_id}", headers=headers)).status_code == 404


async def test_an_order_carries_at_most_ten_files(db, client, auth_cookie, partner):
    card = await a_card(db)
    order = (
        await place(client, auth_cookie, partner, [{"battery_id": card.id, "quantity": 1}])
    ).json()["data"]
    for n in range(ORDER_FILES_MAX):
        db.add(
            ProductionOrderFile(
                order_id=order["id"],
                kind="other",
                filename=f"{n}.pdf",
                content_type="application/pdf",
                size_bytes=len(PDF_BYTES),
                sha256="0" * 64,
                data=PDF_BYTES,
            )
        )
    await db.flush()

    eleventh = await client.post(
        f"{ORDERS}/{order['id']}/files",
        files={"file": ("one-more.pdf", PDF_BYTES, "application/pdf")},
        headers=auth_cookie(partner),
    )
    assert eleventh.status_code == 409
    assert eleventh.json()["detail"].startswith("До замовлення можна прикріпити до 10 файлів")


async def test_the_picker_reads_active_cards_without_the_catalogue_right(
    db, client, auth_cookie, partner
):
    live = await a_card(db, "3S4P")
    retired = await a_card(db, "8S4P")
    retired.is_active = False
    await db.flush()

    assert (
        await client.get("/api/v1/director/batteries", headers=auth_cookie(partner))
    ).status_code == 403
    answer = await client.get(f"{ORDERS}/articles", headers=auth_cookie(partner))
    assert answer.status_code == 200
    rows = {row["id"]: row for row in answer.json()["data"]}
    assert live.id in rows and retired.id not in rows
    assert set(rows[live.id]) == {
        "id",
        "name",
        "display_name",
        "cell_code",
        "manufacturer",
        "cells_series",
        "cells_parallel",
        "media",
        # «Ж-8»: the colour the picker draws the card in.
        "color",
    }


async def test_the_sniff_and_the_name_follow_the_bytes():
    assert sniff(PDF_BYTES) == "application/pdf"
    assert sniff(b"\x89PNG\r\n\x1a\n....") == "image/png"
    assert sniff(b"\xff\xd8\xff\xe0....") == "image/jpeg"
    assert sniff(office_file("word")).endswith("wordprocessingml.document")
    assert sniff(office_file("ppt")) is None
    assert sniff(b"<html>") is None

    assert safe_filename("C:\\Users\\x\\Накладна 12.pdf", "application/pdf") == "Накладна 12.pdf"
    assert safe_filename("../../etc/passwd", "application/pdf") == "passwd.pdf"
    assert safe_filename("", "image/png") == "файл.png"
    assert safe_filename("photo.JPEG", "image/jpeg") == "photo.JPEG"
    long = safe_filename("a" * 400 + ".pdf", "application/pdf")
    assert len(long) == 160 and long.endswith(".pdf")
