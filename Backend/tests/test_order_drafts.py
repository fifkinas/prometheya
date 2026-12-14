"""The orders begun and not placed («ЗВ-8», P-211).

Pinned here: a draft saved twice is one row with the newer fields; another
person's token reads, saves and deletes like one that never existed; the 51st
draft of one person is refused while an old one is still written over; what
the payload may hold (unknown keys, the order's text limits, the lines, the
size, the key); the list's one line of articles with a retired card named as
the form names it; the placement takes the draft away and a refused one
leaves it; a late save does not bring it back; the right; the schema's floor
and its sentences.
"""

import json
import uuid

import pytest
import pytest_asyncio
from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError

from database.models import AdminActionLog, BatteryConfig, ProductionOrderDraft
from main import CONSTRAINT_MESSAGES
from services import order_drafts

pytestmark = [pytest.mark.asyncio, pytest.mark.db]

DRAFTS = "/api/v1/order-drafts"
ORDERS = "/api/v1/orders"


@pytest_asyncio.fixture
async def lead(make_worker):
    return await make_worker("super_admin", full_name="Директор Чернеток")


@pytest_asyncio.fixture
async def second(make_worker):
    return await make_worker("super_admin", full_name="Друга Людина")


async def a_card(db, prefix: str = "3S4P", **fields) -> BatteryConfig:
    card = BatteryConfig(name=f"{prefix}-{uuid.uuid4().hex[:6]}", norm=1, **fields)
    db.add(card)
    await db.flush()
    return card


def line(card: BatteryConfig, quantity: str = "1 500") -> dict:
    return {
        "battery_id": card.id,
        "article": card.name,
        "display_name": None,
        "color": {"bg": "#112233", "fg": "#ffffff"},
        "media": {"image": "abc"},
        "quantity": quantity,
        "made": 0,
    }


def fields(token: str, **changed) -> dict:
    return {
        "customer": "ТОВ «Дніпро-Енерго»",
        "external_number": "",
        "due": "",
        "note": "",
        "lines": [],
        "token": token,
        "files": 0,
        **changed,
    }


async def save(client, headers, token: str, **changed):
    return await client.put(f"{DRAFTS}/{token}", json=fields(token, **changed), headers=headers)


async def listed(client, headers) -> list[dict]:
    answer = await client.get(DRAFTS, headers=headers)
    assert answer.status_code == 200, answer.text
    return answer.json()["data"]


# ---------------------------------------------------------------------------
# A draft and its list
# ---------------------------------------------------------------------------


async def test_saving_twice_is_one_row_with_the_newer_fields(db, client, auth_cookie, lead):
    card = await a_card(db)
    token, headers = str(uuid.uuid4()), auth_cookie(lead)
    assert (await save(client, headers, token, note="перша")).status_code == 200
    again = await save(client, headers, token, note="друга", lines=[line(card)], due="2027-01-15")
    assert again.status_code == 200, again.text
    assert again.json()["data"]["token"] == token

    rows = await db.execute(
        select(func.count())
        .select_from(ProductionOrderDraft)
        .where(ProductionOrderDraft.owner_id == lead.id)
    )
    assert rows.scalar_one() == 1
    stored = (await client.get(f"{DRAFTS}/{token}", headers=headers)).json()["data"]
    assert stored == fields(token, note="друга", lines=[line(card)], due="2027-01-15")

    [row] = await listed(client, headers)
    assert row["token"] == token
    assert row["customer"] == "ТОВ «Дніпро-Енерго»"
    assert (row["items"], row["total"], row["due"]) == (f"{card.name} × 1 500", 1500, "2027-01-15")
    assert row["updated_at"] == again.json()["data"]["updated_at"]
    # Scratch, not the plant's record: nobody's journal says a word about it.
    said = await db.execute(
        select(func.count())
        .select_from(AdminActionLog)
        .where(AdminActionLog.admin_name == lead.full_name)
    )
    assert said.scalar_one() == 0


async def test_the_list_is_newest_change_first_and_names_a_retired_card(
    db, client, auth_cookie, lead
):
    live, retired = await a_card(db), await a_card(db, "8S4P", is_active=False)
    headers = auth_cookie(lead)
    old, new = str(uuid.uuid4()), str(uuid.uuid4())
    gone = {**line(live), "battery_id": 2_000_000_000, "article": "16S1P-зникла"}
    await save(
        client, headers, old, lines=[line(live, "20"), line(retired, "5"), gone, line(live, "")]
    )
    await save(client, headers, new)
    assert [row["token"] for row in await listed(client, headers)] == [new, old]
    # A change of the older one brings it to the top.
    await save(client, headers, old, lines=[line(live, "20"), line(retired, "5"), gone])
    rows = await listed(client, headers)
    assert [row["token"] for row in rows] == [old, new]
    assert rows[0]["items"] == (
        f"{live.name} × 20, {retired.name} більше не замовляється, "
        "16S1P-зникла більше не замовляється"
    )
    assert rows[0]["total"] == 20
    assert (rows[1]["items"], rows[1]["total"], rows[1]["due"]) == ("", 0, None)


async def test_another_persons_draft_is_a_draft_that_does_not_exist(
    client, auth_cookie, lead, second
):
    token = str(uuid.uuid4())
    await save(client, auth_cookie(lead), token, note="моя")
    theirs = auth_cookie(second)
    assert await listed(client, theirs) == []
    foreign = await client.get(f"{DRAFTS}/{token}", headers=theirs)
    missing = await client.get(f"{DRAFTS}/{uuid.uuid4()}", headers=theirs)
    assert foreign.status_code == missing.status_code == 404
    assert foreign.json() == missing.json() == {"detail": order_drafts.DRAFT_NOT_FOUND}
    assert (await client.delete(f"{DRAFTS}/{token}", headers=theirs)).status_code == 404

    # The same token saved by the second person is the second person's own row.
    assert (await save(client, theirs, token, note="чужа")).status_code == 200
    mine = (await client.get(f"{DRAFTS}/{token}", headers=auth_cookie(lead))).json()["data"]
    assert mine["note"] == "моя"


async def test_a_delete_is_real_and_the_second_one_finds_nothing(db, client, auth_cookie, lead):
    token, headers = str(uuid.uuid4()), auth_cookie(lead)
    await save(client, headers, token)
    assert (await client.delete(f"{DRAFTS}/{token}", headers=headers)).status_code == 200
    again = await client.delete(f"{DRAFTS}/{token}", headers=headers)
    assert (again.status_code, again.json()["detail"]) == (404, order_drafts.DRAFT_NOT_FOUND)
    left = await db.execute(select(func.count()).select_from(ProductionOrderDraft))
    assert left.scalar_one() == 0


async def test_the_fifty_first_is_refused_and_an_old_one_is_still_saved(
    db, client, auth_cookie, lead, second
):
    tokens = [str(uuid.uuid4()) for _ in range(order_drafts.DRAFTS_MAX)]
    db.add_all(
        ProductionOrderDraft(owner_id=lead.id, token=token, payload=fields(token))
        for token in tokens
    )
    await db.flush()
    headers = auth_cookie(lead)
    refused = await save(client, headers, str(uuid.uuid4()))
    assert refused.status_code == 409
    assert refused.json()["detail"] == "Чернеток уже 50. Видаліть зайві, щоб зберегти нову."
    assert (await save(client, headers, tokens[0], note="ще")).status_code == 200
    # The cap is one person's: somebody else begins theirs.
    assert (await save(client, auth_cookie(second), str(uuid.uuid4()))).status_code == 200


# ---------------------------------------------------------------------------
# What a payload may hold
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("changed", "sentence"),
    [
        ({"customer": "я" * 121}, "Замовник: до 120 символів"),
        ({"external_number": "7" * 41}, "Номер замовника: до 40 символів"),
        ({"note": "я" * 1001}, "Примітка: до 1000 символів"),
        ({"due": "2027-02-31"}, order_drafts.DRAFT_BAD_DUE),
        ({"token": "інший-ключ"}, order_drafts.OTHER_KEY),
    ],
)
async def test_a_payload_over_the_orders_own_limits_is_refused_in_a_sentence(
    client, auth_cookie, lead, changed, sentence
):
    token = str(uuid.uuid4())
    body = {**fields(token), **changed}
    answer = await client.put(f"{DRAFTS}/{token}", json=body, headers=auth_cookie(lead))
    assert (answer.status_code, answer.json()["detail"]) == (422, sentence)


async def test_unknown_keys_too_many_lines_and_a_huge_payload_are_refused(
    db, client, auth_cookie, lead
):
    card = await a_card(db)
    token, headers = str(uuid.uuid4()), auth_cookie(lead)
    assert (await save(client, headers, token, price=100)).status_code == 422
    odd = {**line(card), "price": 1}
    assert (await save(client, headers, token, lines=[odd])).status_code == 422
    plain = {**line(card), "media": None, "color": None}
    many = await save(client, headers, token, lines=[plain] * 201)
    assert (many.status_code, many.json()["detail"]) == (422, "У чернетці до 200 виробів")
    assert (await save(client, headers, token, lines=[plain] * 200)).status_code == 200
    huge = {**line(card), "media": "x" * (64 * 1024)}
    answer = await save(client, headers, token, lines=[huge])
    assert (answer.status_code, answer.json()["detail"]) == (422, order_drafts.DRAFT_TOO_LARGE)
    blank = await client.put(f"{DRAFTS}/%20", json=fields(" "), headers=headers)
    assert (blank.status_code, blank.json()["detail"]) == (422, order_drafts.NO_KEY)
    long = "a" * 37
    over = await client.put(f"{DRAFTS}/{long}", json=fields(long), headers=headers)
    assert (over.status_code, over.json()["detail"]) == (422, order_drafts.NO_KEY)


async def test_the_browsers_copy_is_taken_whole(client, auth_cookie, lead):
    """What the form keeps in the browser today, its ticks and its `saved_at` included."""
    token, headers = str(uuid.uuid4()), auth_cookie(lead)
    ticks = dict.fromkeys(("assembly", "welding", "soldering", "testing", "packing"), True)
    body = fields(token, route=ticks, saved_at="2026-12-14T12:00:00.000Z", files=2)
    answer = await client.put(f"{DRAFTS}/{token}", json=body, headers=headers)
    assert answer.status_code == 200, answer.text
    assert (await client.get(f"{DRAFTS}/{token}", headers=headers)).json()["data"] == body


# ---------------------------------------------------------------------------
# The placement and the draft
# ---------------------------------------------------------------------------


async def test_a_placement_takes_the_draft_and_a_refused_one_leaves_it(
    db, client, auth_cookie, lead, second
):
    card = await a_card(db)
    token, headers = str(uuid.uuid4()), auth_cookie(lead)
    await save(client, headers, token, lines=[line(card, "5")])
    await save(client, auth_cookie(second), token, note="чужа під тим самим ключем")
    order = {
        "customer": "",
        "items": [{"battery_id": card.id, "quantity": 5}],
        "client_token": token,
    }
    refused = await client.post(ORDERS, json=order, headers=headers)
    assert refused.status_code == 422
    assert [row["token"] for row in await listed(client, headers)] == [token]

    placed = await client.post(ORDERS, json={**order, "customer": "ТОВ «Тест»"}, headers=headers)
    assert placed.status_code == 200, placed.text
    assert await listed(client, headers) == []
    assert len(await listed(client, auth_cookie(second))) == 1

    # An autosave that lost the race to the press does not bring the draft back.
    late = await save(client, headers, token, lines=[line(card, "5")])
    assert (late.status_code, late.json()["detail"]) == (409, order_drafts.DRAFT_PLACED)
    assert await listed(client, headers) == []


async def test_only_who_may_place_an_order_keeps_drafts(client, auth_cookie, make_worker):
    worker = await make_worker("worker")
    token = str(uuid.uuid4())
    headers = auth_cookie(worker)
    assert (await client.get(DRAFTS, headers=headers)).status_code == 403
    assert (await client.get(f"{DRAFTS}/{token}", headers=headers)).status_code == 403
    assert (await save(client, headers, token)).status_code == 403
    assert (await client.delete(f"{DRAFTS}/{token}", headers=headers)).status_code == 403


# ---------------------------------------------------------------------------
# The schema
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("token", "payload", "constraint"),
    [
        ("ключ", [1], "ck_production_order_drafts_payload_object"),
        (" ", {}, "ck_production_order_drafts_token"),
        ("зайнятий", {}, "uq_production_order_drafts_owner_token"),
    ],
)
async def test_the_schema_holds_the_floor(db, lead, token, payload, constraint):
    insert = text(
        "INSERT INTO production_order_drafts (owner_id, token, payload) "
        "VALUES (:o, :t, CAST(:p AS jsonb))"
    )
    await db.execute(insert, {"o": lead.id, "t": "зайнятий", "p": "{}"})
    with pytest.raises(IntegrityError) as caught:
        async with db.begin_nested():
            await db.execute(insert, {"o": lead.id, "t": token, "p": json.dumps(payload)})
    diag = getattr(caught.value.orig, "diag", None)
    assert getattr(diag, "constraint_name", None) == constraint
    assert CONSTRAINT_MESSAGES.get(constraint), constraint


async def test_every_draft_constraint_has_its_sentence():
    assert CONSTRAINT_MESSAGES.get("fk_production_order_drafts_owner")
