"""A truck is a row and carries its waybill («ЗВ-6», P-183 T1–T7).

Pinned here: the truck numbered per order and never reused, the waybill number
typed at sending (journal and Telegram) or added, changed and cleared later
(journal only), the scans hung on the truck -- three of them, outside the
order's ten, reached only through the truck -- the refusals in their sentences,
the old whole-order act making a truck too, a fully voided truck keeping its
waybill, «без ТТН» counting only live trucks with no paper, and the two rights.
«ЗВ-16»: a scan up to 10 MiB, one byte more refused in words, and a scan taken
off with its reason: kept, listed struck through, out of the three and the clip,
but still one of the twelve a truck may ever carry (two at once are raced in
`test_concurrency.py`).
"""

import os
import uuid
from datetime import timedelta

import pytest
import pytest_asyncio
from sqlalchemy import select, text

import services.telegram_service as tg
from core.serials import mint_serial
from core.timeutils import now_kyiv
from database.models import AdminActionLog, BatteryConfig, BatteryUnit, ProductionOrderTruck

pytestmark = [pytest.mark.asyncio, pytest.mark.db]

ORDERS = "/api/v1/orders"
PDF_BYTES = b"%PDF-1.4\n1 0 obj << >> endobj\ntrailer << >>\n%%EOF\n"


def _clear_order_budgets() -> None:
    import redis as redis_sync

    client = redis_sync.from_url(os.getenv("REDIS_URL", "redis://localhost:6379/0"))
    try:
        for key in client.scan_iter("rl:orders_*"):
            client.delete(key)
        for key in client.scan_iter("rl:order_files*"):
            client.delete(key)
    finally:
        client.close()


@pytest.fixture(autouse=True)
def an_order_write_budget():
    """Every truck and every scan is a write; the budget is emptied around each test."""
    _clear_order_budgets()
    yield
    _clear_order_budgets()


@pytest.fixture
def sent(monkeypatch):
    """Every Telegram fan-out the routes schedule, as (chat ids, text)."""
    captured: list[tuple[set[str], str]] = []

    async def capture(chat_ids, text, document=None):
        captured.append((set(chat_ids), text))

    monkeypatch.setattr(tg, "notify_chats", capture)
    return captured


@pytest_asyncio.fixture
async def partner(db, make_worker):
    from core.role_registry import refresh_roles

    code = (
        await db.execute(
            text("SELECT default_role_code FROM specializations WHERE code = 'order_manager'")
        )
    ).scalar_one()
    await refresh_roles(db)
    return await make_worker(
        code,
        full_name="Офіс Накладних",
        specialization="order_manager",
        tg_chat_id="4600001",
        first_password_open_until=now_kyiv() + timedelta(hours=1),
    )


@pytest_asyncio.fixture
async def lead(make_worker):
    return await make_worker("super_admin", full_name="Директор Машин", tg_chat_id="4600003")


async def a_card(db, prefix: str = "3S4P") -> BatteryConfig:
    card = BatteryConfig(name=f"{prefix}-{uuid.uuid4().hex[:6]}", norm=1)
    db.add(card)
    await db.flush()
    return card


async def ready_units(db, order_id: int, card: BatteryConfig, count: int) -> None:
    for _ in range(count):
        n = (await db.execute(text("SELECT nextval('battery_unit_serial_seq')"))).scalar_one()
        db.add(
            BatteryUnit(
                serial=mint_serial(n), battery_id=card.id, current_stage="ready", order_id=order_id
            )
        )
    await db.flush()


async def an_order(db, client, auth_cookie, who, quantity: int = 5, ready: int = 5):
    card = await a_card(db)
    answer = await client.post(
        ORDERS,
        json={
            "customer": "ТОВ «Дніпро-Енерго»",
            "items": [{"battery_id": card.id, "quantity": quantity}],
        },
        headers=auth_cookie(who),
    )
    assert answer.status_code == 200, answer.text
    order = answer.json()["data"]
    await ready_units(db, order["id"], card, ready)
    return order, card, order["items"][0]["item_id"]


async def send(client, auth_cookie, who, order_id, item_id, quantity, **extra):
    body = {"lines": [{"item_id": item_id, "quantity": quantity}], "note": None, **extra}
    return await client.post(f"{ORDERS}/{order_id}/shipments", json=body, headers=auth_cookie(who))


async def journal(db, name: str) -> list[str]:
    rows = await db.execute(
        select(AdminActionLog.description)
        .where(AdminActionLog.admin_name == name)
        .order_by(AdminActionLog.id)
    )
    return list(rows.scalars().all())


async def test_a_truck_is_numbered_and_carries_the_waybill_typed_at_sending(
    db, client, auth_cookie, partner, lead, sent
):
    order, card, item = await an_order(db, client, auth_cookie, partner)
    sent.clear()
    first = await send(
        client, auth_cookie, lead, order["id"], item, 2, waybill_number="  АБ-1203  "
    )
    assert first.status_code == 200, first.text
    body = first.json()
    assert body["truck"]["number"] == 1
    page = body["data"]
    [truck] = page["trucks"]
    assert truck["id"] == body["truck"]["id"]
    assert (truck["number"], truck["waybill_number"], truck["waybill_by_name"]) == (
        1,
        "АБ-1203",
        "Директор Машин",
    )
    assert truck["sent_by_name"] == "Директор Машин"
    assert [row["quantity"] for row in truck["rows"]] == [2]
    assert page["shipments"][0]["truck_number"] == 1
    assert page["without_waybill"] == 0

    assert (await journal(db, "Директор Машин"))[-1] == (
        f"Замовлення № {order['id']} (ТОВ «Дніпро-Енерго»), відправка № 1: відправлено "
        f"2 × {card.name} (залишилось 3); ТТН № АБ-1203"
    )
    [(_, words)] = sent
    assert words.startswith(f"<b>Відправка № 1 за замовленням № {order['id']}</b>")
    assert "ТТН № АБ-1203" in words

    # The second truck has no paper yet: the block counts it.
    second = await send(client, auth_cookie, lead, order["id"], item, 1)
    assert second.status_code == 200, second.text
    page = second.json()["data"]
    assert second.json()["truck"]["number"] == 2
    assert [t["number"] for t in page["trucks"]] == [2, 1]
    assert page["trucks"][0]["waybill_number"] is None
    assert page["without_waybill"] == 1
    assert "ТТН" not in sent[-1][1]


async def test_the_waybill_number_added_later_writes_the_journal_only(
    db, client, auth_cookie, partner, lead, sent
):
    order, _, item = await an_order(db, client, auth_cookie, partner)
    truck = (await send(client, auth_cookie, lead, order["id"], item, 2)).json()["truck"]
    url = f"{ORDERS}/{order['id']}/trucks/{truck['id']}/waybill"
    head = f"Замовлення № {order['id']} (ТОВ «Дніпро-Енерго»), відправка № 1"
    sent.clear()

    added = await client.put(url, json={"number": "ТТН-77"}, headers=auth_cookie(partner))
    assert added.status_code == 200, added.text
    assert added.json()["data"]["trucks"][0]["waybill_number"] == "ТТН-77"
    assert added.json()["data"]["trucks"][0]["waybill_by_name"] == "Офіс Накладних"
    assert added.json()["data"]["without_waybill"] == 0
    assert (await journal(db, "Офіс Накладних"))[-1] == f"{head}: ТТН № «ТТН-77»"

    again = await client.put(url, json={"number": "ТТН-77"}, headers=auth_cookie(partner))
    assert again.status_code == 200
    changed = await client.put(url, json={"number": "ТТН-78"}, headers=auth_cookie(partner))
    assert changed.status_code == 200
    cleared = await client.put(url, json={"number": "  "}, headers=auth_cookie(partner))
    assert cleared.status_code == 200
    assert cleared.json()["data"]["trucks"][0]["waybill_number"] is None
    assert cleared.json()["data"]["without_waybill"] == 1
    lines = await journal(db, "Офіс Накладних")
    assert lines[-3:] == [
        f"{head}: ТТН № «ТТН-77»",
        f"{head}: ТТН: «ТТН-77» → «ТТН-78»",
        f"{head}: ТТН: «ТТН-78» → —",
    ]
    assert sent == [], "a waybill added later is housekeeping, not news"

    too_long = await client.put(url, json={"number": "9" * 41}, headers=auth_cookie(partner))
    assert too_long.status_code == 422
    assert too_long.json()["detail"] == "Номер ТТН - до 40 символів"
    long_at_sending = await send(
        client, auth_cookie, lead, order["id"], item, 1, waybill_number="9" * 41
    )
    assert long_at_sending.status_code == 422
    assert long_at_sending.json()["detail"] == "Номер ТТН - до 40 символів"


async def test_waybill_scans_hang_on_the_truck_three_at_most_outside_the_ten(
    db, client, auth_cookie, partner, lead
):
    order, _, item = await an_order(db, client, auth_cookie, partner)
    truck = (await send(client, auth_cookie, lead, order["id"], item, 2)).json()["truck"]
    files = f"{ORDERS}/{order['id']}/trucks/{truck['id']}/files"
    headers = auth_cookie(partner)

    first = await client.post(
        files, files={"file": ("ттн.pdf", PDF_BYTES, "application/pdf")}, headers=headers
    )
    assert first.status_code == 200, first.text
    scan = first.json()["data"]
    assert (scan["kind"], scan["truck_id"]) == ("waybill", truck["id"])
    head = f"Замовлення № {order['id']} (ТОВ «Дніпро-Енерго»), відправка № 1"
    assert (await journal(db, "Офіс Накладних"))[-1] == f"{head}: додано файл ТТН «ттн.pdf»"

    page = (await client.get(f"{ORDERS}/{order['id']}", headers=headers)).json()["data"]
    assert page["files"] == []
    assert [f["filename"] for f in page["trucks"][0]["files"]] == ["ттн.pdf"]
    assert page["without_waybill"] == 0

    # The truck's own route opens it; the order's file route does not reach it.
    download = await client.get(f"{files}/{scan['id']}", headers=headers)
    assert download.status_code == 200
    assert download.content == PDF_BYTES
    assert download.headers["content-disposition"].startswith("attachment;")
    elsewhere = await client.get(f"{ORDERS}/{order['id']}/files/{scan['id']}", headers=headers)
    assert elsewhere.status_code == 404

    for name in ("2.pdf", "3.pdf"):
        more = await client.post(
            files, files={"file": (name, PDF_BYTES, "application/pdf")}, headers=headers
        )
        assert more.status_code == 200, more.text
    fourth = await client.post(
        files, files={"file": ("4.pdf", PDF_BYTES, "application/pdf")}, headers=headers
    )
    assert fourth.status_code == 409
    assert fourth.json()["detail"] == "До однієї відправки можна додати не більше трьох файлів ТТН"

    # The order's own ten are untouched by the three scans.
    invoice = await client.post(
        f"{ORDERS}/{order['id']}/files",
        files={"file": ("накладна.pdf", PDF_BYTES, "application/pdf")},
        headers=headers,
    )
    assert invoice.status_code == 200, invoice.text

    not_a_file = await client.post(
        files, files={"file": ("notes.txt", b"just text", "text/plain")}, headers=headers
    )
    assert not_a_file.status_code == 422
    assert not_a_file.json()["detail"] == "Файл має бути PDF, зображенням або документом Office"

    # «ЗВ-16»: the delete is gone; «Прибрати» is a status with its reason.
    gone = await client.delete(f"{files}/{scan['id']}", headers=headers)
    assert gone.status_code == 405
    off = await client.post(
        f"{files}/{scan['id']}/void", json={"reason": "Не та накладна"}, headers=headers
    )
    assert off.status_code == 200, off.text
    assert (await journal(db, "Офіс Накладних"))[-1] == (
        f"{head}: прибрано файл ТТН «ттн.pdf»: Не та накладна"
    )


async def test_another_orders_truck_and_a_cancelled_order_are_refused(
    db, client, auth_cookie, partner, lead
):
    mine, _, my_item = await an_order(db, client, auth_cookie, partner)
    theirs, _, their_item = await an_order(db, client, auth_cookie, partner)
    their_truck = (await send(client, auth_cookie, lead, theirs["id"], their_item, 1)).json()[
        "truck"
    ]
    await send(client, auth_cookie, lead, mine["id"], my_item, 1)

    wrong = await client.put(
        f"{ORDERS}/{mine['id']}/trucks/{their_truck['id']}/waybill",
        json={"number": "1"},
        headers=auth_cookie(partner),
    )
    assert wrong.status_code == 404
    assert wrong.json()["detail"] == "Відправку не знайдено в цьому замовленні"
    wrong_file = await client.post(
        f"{ORDERS}/{mine['id']}/trucks/{their_truck['id']}/files",
        files={"file": ("ттн.pdf", PDF_BYTES, "application/pdf")},
        headers=auth_cookie(partner),
    )
    assert wrong_file.status_code == 404

    cancel = await client.post(
        f"{ORDERS}/{theirs['id']}/cancel",
        json={"reason": "Замовник відмовився"},
        headers=auth_cookie(lead),
    )
    assert cancel.status_code == 200, cancel.text
    page = cancel.json()["data"]
    assert page["acts"]["may_waybill"] is False
    refused = await client.put(
        f"{ORDERS}/{theirs['id']}/trucks/{their_truck['id']}/waybill",
        json={"number": "1"},
        headers=auth_cookie(lead),
    )
    assert refused.status_code == 409
    assert refused.json()["detail"] == "Замовлення скасовано - ТТН до нього не додаються"


async def test_a_shipped_order_takes_a_waybill_but_keeps_its_scans(
    db, client, auth_cookie, partner, lead
):
    order, _, item = await an_order(db, client, auth_cookie, partner, quantity=2, ready=2)
    first = await send(client, auth_cookie, lead, order["id"], item, 2)
    page, truck = first.json()["data"], first.json()["truck"]
    assert page["status"] == "shipped"
    assert page["acts"]["may_waybill"] is True
    assert page["acts"]["may_delete_waybill_file"] is False
    files = f"{ORDERS}/{order['id']}/trucks/{truck['id']}/files"
    scan = await client.post(
        files, files={"file": ("ттн.pdf", PDF_BYTES, "application/pdf")}, headers=auth_cookie(lead)
    )
    assert scan.status_code == 200, scan.text
    number = await client.put(
        f"{ORDERS}/{order['id']}/trucks/{truck['id']}/waybill",
        json={"number": "ТТН-1"},
        headers=auth_cookie(lead),
    )
    assert number.status_code == 200
    kept = await client.post(
        f"{files}/{scan.json()['data']['id']}/void",
        json={"reason": "Помилково"},
        headers=auth_cookie(lead),
    )
    assert kept.status_code == 409
    assert kept.json()["detail"] == "Замовлення вже відвантажено - зміни неможливі, оформіть нове"


async def test_a_voided_truck_keeps_its_number_and_waybill_and_is_not_a_debt(
    db, client, auth_cookie, partner, lead
):
    order, _, item = await an_order(db, client, auth_cookie, partner)
    await send(client, auth_cookie, lead, order["id"], item, 1, waybill_number="ТТН-1")
    second = (await send(client, auth_cookie, lead, order["id"], item, 1)).json()
    row = next(s for s in second["data"]["shipments"] if s["truck_number"] == 2)
    voided = await client.post(
        f"{ORDERS}/{order['id']}/shipments/{row['id']}/void",
        json={"reason": "Машина не поїхала"},
        headers=auth_cookie(lead),
    )
    assert voided.status_code == 200, voided.text
    page = voided.json()["data"]
    by_number = {t["number"]: t for t in page["trucks"]}
    assert by_number[2]["voided"] is True
    assert by_number[1]["voided"] is False
    assert page["without_waybill"] == 0, "a voided truck owes no paper"

    third = await send(client, auth_cookie, lead, order["id"], item, 1)
    assert third.json()["truck"]["number"] == 3, "a truck's number is never reused"


async def test_the_old_whole_order_act_is_a_truck_too(db, client, auth_cookie, partner, lead, sent):
    order, _, item = await an_order(db, client, auth_cookie, partner, quantity=3, ready=3)
    await send(client, auth_cookie, lead, order["id"], item, 1)
    sent.clear()
    shipped = await client.post(f"{ORDERS}/{order['id']}/ship", headers=auth_cookie(lead))
    assert shipped.status_code == 200, shipped.text
    page = shipped.json()["data"]
    assert [t["number"] for t in page["trucks"]] == [2, 1]
    assert [r["quantity"] for r in page["trucks"][0]["rows"]] == [2]
    assert (await journal(db, "Директор Машин"))[-1] == (
        f"Відвантажив замовлення № {order['id']} (ТОВ «Дніпро-Енерго»), відправка № 2: 3 шт"
    )
    assert "відправка № 2" in sent[0][1]
    stored = (
        await db.execute(
            select(ProductionOrderTruck.number).where(ProductionOrderTruck.order_id == order["id"])
        )
    ).scalars()
    assert sorted(stored) == [1, 2]


async def test_the_waybill_opens_for_either_order_right_and_no_one_else(
    db, client, auth_cookie, partner, lead, make_worker
):
    order, _, item = await an_order(db, client, auth_cookie, partner)
    truck = (await send(client, auth_cookie, lead, order["id"], item, 1)).json()["truck"]
    stranger = await make_worker("hr", full_name="Кадри Без Замовлень")
    base = f"{ORDERS}/{order['id']}/trucks/{truck['id']}"
    put = await client.put(f"{base}/waybill", json={"number": "1"}, headers=auth_cookie(stranger))
    assert put.status_code == 403
    post = await client.post(
        f"{base}/files",
        files={"file": ("ттн.pdf", PDF_BYTES, "application/pdf")},
        headers=auth_cookie(stranger),
    )
    assert post.status_code == 403

    # The partner holds MANAGE_ORDERS alone: the office attaches the scan.
    page = (await client.get(f"{ORDERS}/{order['id']}", headers=auth_cookie(partner))).json()
    assert page["data"]["acts"]["may_waybill"] is True
    assert page["data"]["acts"]["may_send"] is False


async def test_a_waybill_scan_of_ten_mib_is_taken_and_one_byte_more_is_refused(
    db, client, auth_cookie, partner, lead
):
    """«ЗВ-16»: a phone photo of the paper or a PDF of several sheets fits."""
    order, _, item = await an_order(db, client, auth_cookie, partner)
    truck = (await send(client, auth_cookie, lead, order["id"], item, 2)).json()["truck"]
    files = f"{ORDERS}/{order['id']}/trucks/{truck['id']}/files"
    limit = 10 * 1024 * 1024
    whole = PDF_BYTES + b"0" * (limit - len(PDF_BYTES))

    taken = await client.post(
        files, files={"file": ("ттн.pdf", whole, "application/pdf")}, headers=auth_cookie(partner)
    )
    assert taken.status_code == 200, taken.text[:300]
    assert taken.json()["data"]["size_bytes"] == limit

    over = await client.post(
        files,
        files={"file": ("ттн-2.pdf", whole + b"0", "application/pdf")},
        headers=auth_cookie(partner),
    )
    assert over.status_code == 413
    assert over.json()["detail"] == "Файл більший за 10 МБ. Зменшіть його або сфотографуйте ТТН."

    # The type is read from the bytes, not from the name a phone gave it.
    renamed = await client.post(
        files,
        files={"file": ("фото.jpg", b"MZ\x90\x00 not a photo", "image/jpeg")},
        headers=auth_cookie(partner),
    )
    assert renamed.status_code == 422
    assert renamed.json()["detail"] == "Файл має бути PDF, зображенням або документом Office"


async def test_a_waybill_scan_is_taken_off_with_its_reason_and_never_deleted(
    db, client, auth_cookie, partner, lead
):
    """«ЗВ-16»: the bytes stay, the file stays listed, the three and the clip forget it."""
    from database.models import ProductionOrderFile

    order, _, item = await an_order(db, client, auth_cookie, partner)
    truck = (await send(client, auth_cookie, lead, order["id"], item, 2)).json()["truck"]
    files = f"{ORDERS}/{order['id']}/trucks/{truck['id']}/files"
    headers = auth_cookie(partner)
    ids = []
    for name in ("1.pdf", "2.pdf", "3.pdf"):
        added = await client.post(
            files, files={"file": (name, PDF_BYTES, "application/pdf")}, headers=headers
        )
        assert added.status_code == 200, added.text
        ids.append(added.json()["data"]["id"])

    blank = await client.post(f"{files}/{ids[0]}/void", json={"reason": "  "}, headers=headers)
    assert blank.status_code == 422
    assert blank.json()["detail"] == "Вкажіть, чому прибираєте файл ТТН"

    off = await client.post(
        f"{files}/{ids[0]}/void", json={"reason": "Фото розмите"}, headers=headers
    )
    assert off.status_code == 200, off.text
    view = off.json()["data"]
    assert (view["void_reason"], view["voided_by_name"]) == ("Фото розмите", "Офіс Накладних")
    assert view["voided_at"] is not None

    again = await client.post(f"{files}/{ids[0]}/void", json={"reason": "ще раз"}, headers=headers)
    assert again.status_code == 409
    assert again.json()["detail"].startswith("Цей файл уже прибрано: Офіс Накладних, ")

    row = (
        await db.execute(select(ProductionOrderFile).where(ProductionOrderFile.id == ids[0]))
    ).scalar_one()
    await db.refresh(row)
    assert row.voided_at is not None and row.size_bytes == len(PDF_BYTES)

    # Listed struck through on the order page; the bytes still open.
    page = (await client.get(f"{ORDERS}/{order['id']}", headers=headers)).json()["data"]
    listed = {f["id"]: f["void_reason"] for f in page["trucks"][0]["files"]}
    assert listed == {ids[0]: "Фото розмите", ids[1]: None, ids[2]: None}
    opened = await client.get(f"{files}/{ids[0]}", headers=headers)
    assert opened.status_code == 200 and opened.content == PDF_BYTES

    # Out of the three: a fourth live scan now fits.
    fourth = await client.post(
        files, files={"file": ("4.pdf", PDF_BYTES, "application/pdf")}, headers=headers
    )
    assert fourth.status_code == 200, fourth.text

    # Out of the register's clip: three live, each named so the clip opens it.
    register = await client.get(
        "/api/v1/shipments", params={"q": order["order_number"]}, headers=auth_cookie(lead)
    )
    assert register.status_code == 200, register.text
    mine = next(t for t in register.json()["data"]["trucks"] if t["id"] == truck["id"])
    assert mine["scans"] == 3
    assert [f["filename"] for f in mine["scan_files"]] == ["2.pdf", "3.pdf", "4.pdf"]


async def test_a_truck_whose_only_scan_was_taken_off_owes_its_paper_again(
    db, client, auth_cookie, partner, lead
):
    order, _, item = await an_order(db, client, auth_cookie, partner)
    truck = (await send(client, auth_cookie, lead, order["id"], item, 2)).json()["truck"]
    files = f"{ORDERS}/{order['id']}/trucks/{truck['id']}/files"
    added = await client.post(
        files, files={"file": ("ттн.pdf", PDF_BYTES, "application/pdf")}, headers=auth_cookie(lead)
    )
    page = (await client.get(f"{ORDERS}/{order['id']}", headers=auth_cookie(lead))).json()["data"]
    assert page["without_waybill"] == 0

    off = await client.post(
        f"{files}/{added.json()['data']['id']}/void",
        json={"reason": "Не та відправка"},
        headers=auth_cookie(lead),
    )
    assert off.status_code == 200, off.text
    page = (await client.get(f"{ORDERS}/{order['id']}", headers=auth_cookie(lead))).json()["data"]
    assert page["without_waybill"] == 1


async def test_a_truck_carries_twelve_scans_in_all_the_ones_taken_off_included(
    db, client, auth_cookie, partner, lead
):
    """Upload, take off, upload again ends: a scan taken off keeps its bytes for good."""
    from database.models import ProductionOrderFile
    from services.order_service import TRUCK_FILES_SPENT

    order, _, item = await an_order(db, client, auth_cookie, partner)
    truck = (await send(client, auth_cookie, lead, order["id"], item, 2)).json()["truck"]
    files = f"{ORDERS}/{order['id']}/trucks/{truck['id']}/files"
    headers = auth_cookie(partner)
    live = []
    for name in ("1.pdf", "2.pdf"):
        added = await client.post(
            files, files={"file": (name, PDF_BYTES, "application/pdf")}, headers=headers
        )
        assert added.status_code == 200, added.text
        live.append(added.json()["data"]["id"])
    # Nine taken off before, as the press would have left them.
    for n in range(9):
        db.add(
            ProductionOrderFile(
                order_id=order["id"],
                truck_id=truck["id"],
                kind="waybill",
                filename=f"старий-{n}.pdf",
                content_type="application/pdf",
                size_bytes=len(PDF_BYTES),
                sha256="a" * 64,
                data=PDF_BYTES,
                uploaded_by_name="Офіс Накладних",
                voided_at=now_kyiv(),
                voided_by_name="Офіс Накладних",
                void_reason="Не та накладна",
            )
        )
    await db.flush()

    # Eleven in all, two live: the twelfth is taken and fills the live three.
    twelfth = await client.post(
        files, files={"file": ("12.pdf", PDF_BYTES, "application/pdf")}, headers=headers
    )
    assert twelfth.status_code == 200, twelfth.text
    fourth_live = await client.post(
        files, files={"file": ("13.pdf", PDF_BYTES, "application/pdf")}, headers=headers
    )
    assert fourth_live.status_code == 409
    assert fourth_live.json()["detail"] == TRUCK_FILES_SPENT

    # Taking one off frees a live place, not a place among the twelve.
    off = await client.post(
        f"{files}/{live[0]}/void", json={"reason": "Фото розмите"}, headers=headers
    )
    assert off.status_code == 200, off.text
    thirteenth = await client.post(
        files, files={"file": ("13.pdf", PDF_BYTES, "application/pdf")}, headers=headers
    )
    assert thirteenth.status_code == 409
    assert thirteenth.json()["detail"] == TRUCK_FILES_SPENT
    assert "12 файлів ТТН разом із прибраними" in TRUCK_FILES_SPENT

    # The number is still typed on the truck that is out of places.
    number = await client.put(
        f"{ORDERS}/{order['id']}/trucks/{truck['id']}/waybill",
        json={"number": "ТТН-12"},
        headers=headers,
    )
    assert number.status_code == 200, number.text
    count = (
        await db.execute(
            select(ProductionOrderFile.id).where(ProductionOrderFile.truck_id == truck["id"])
        )
    ).all()
    assert len(count) == 12
