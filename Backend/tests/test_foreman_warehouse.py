"""The foreman's phone takes from and returns to the warehouse («Ж-4b», 23.10.2026).

What these pin, in the order the design decided it:

* «Взяв зі складу» is an OUT and «Повернув на склад» a RETURN, written by the
  one writer with the foreman on both sides of the row, on the default
  warehouse unless he names another;
* an overdraw is refused with the shelf's own sentence and moves nothing;
* the same request again within a minute is the same movement — the phone's
  retry after a lost answer — and a different quantity is a new one;
* the storekeepers are asked to confirm each new movement in Telegram, the
  actor never, a hidden actor named only above the stealth gate; and the bot's
  «[ПІДТВЕРДЖЕНО]» stamp is what «Мої рухи» reads as confirmed;
* a note cannot carry that stamp, or a foreman could confirm his own take;
* a return is capped at what is out on him from that warehouse, the
  storekeeper's issues to him included, and refused with his own number;
* once the row is committed, nothing after it answers with an error;
* the picker carries names and units and no stock; «Мої рухи» is his own last
  twenty, newest first;
* SUBMIT_REPORTS opens all five routes and nothing else does.
"""

import logging
import uuid
from datetime import timedelta
from decimal import Decimal

import pytest
from sqlalchemy import select, update
from stock_helpers import default_warehouse_id, shelf, shelve

from database.models import Material, MaterialTransaction, Warehouse
from services import foreman_warehouse, order_service, warehouse_ledger

pytestmark = pytest.mark.db

TAKE = "/api/v1/foreman/warehouse/take"
RETURN = "/api/v1/foreman/warehouse/return"
MATERIALS = "/api/v1/foreman/warehouse/materials"
WAREHOUSES = "/api/v1/foreman/warehouse/warehouses"
MY_MOVES = "/api/v1/foreman/warehouse/my-moves"
# The storekeeper's own form on the panel.
PANEL_TX = "/api/v1/director/transaction"


def a_chat() -> str:
    """A chat id nobody else in the database holds — the fixtures share «1000000»."""
    return f"9{uuid.uuid4().int % 10**9:09d}"


async def a_material(db, stock: str = "10", unit: str = "м") -> Material:
    material = Material(
        name=f"Провід {uuid.uuid4().hex[:6]}", unit=unit, current_stock=Decimal(stock)
    )
    db.add(material)
    await db.flush()
    if Decimal(stock):
        await shelve(db, material)
    return material


async def rows_of(db, material_id: int) -> list[MaterialTransaction]:
    return list(
        (
            await db.execute(
                select(MaterialTransaction)
                .where(MaterialTransaction.material_id == material_id)
                .order_by(MaterialTransaction.id)
                .execution_options(populate_existing=True)
            )
        ).scalars()
    )


async def total(db, material_id: int) -> Decimal:
    return Decimal(
        await db.scalar(
            select(Material.current_stock)
            .where(Material.id == material_id)
            .execution_options(populate_existing=True)
        )
    )


@pytest.fixture
async def foreman(make_worker):
    return await make_worker(
        "sub_admin", full_name=f"Бригадир {uuid.uuid4().hex[:4]}", tg_chat_id=a_chat()
    )


@pytest.fixture
async def keeper(make_worker):
    """MANAGE_WAREHOUSE lives in the shift lead's bundle (and the director's)."""
    return await make_worker(
        "shift_lead", full_name=f"Комірник {uuid.uuid4().hex[:4]}", tg_chat_id=a_chat()
    )


@pytest.fixture
def telegram(monkeypatch):
    """Every message composed, by chat — instead of the autouse stub's silence."""
    import services.telegram_service as tg

    sent: list[dict] = []

    async def record(chat_id, text, *args, **kwargs):
        sent.append({"chat": str(chat_id), "text": text, "markup": kwargs.get("reply_markup")})
        return True

    monkeypatch.setattr(tg, "send_message", record)

    def to(chat: str) -> list[dict]:
        return [message for message in sent if message["chat"] == chat]

    return to


def body(material: Material, quantity, **extra) -> dict:
    return {"material_id": material.id, "quantity": quantity, **extra}


async def handed_over(db, keeper, person, material: Material, amount: str) -> None:
    """An issue the storekeeper booked to `person` — the writer, with no message."""
    await warehouse_ledger.apply(
        db,
        material_id=material.id,
        warehouse_id=await default_warehouse_id(db),
        delta=-Decimal(amount),
        tx_type="OUT",
        actor=keeper,
        counterparty=person,
    )


# --- the row the phone writes ---------------------------------------------------


class TestTheRow:
    async def test_a_take_is_an_issue_the_foreman_records_about_himself(
        self, client, db, auth_cookie, foreman
    ):
        material = await a_material(db, "10")

        res = await client.post(
            TAKE, json=body(material, 2.5, note="на стіл 3"), headers=auth_cookie(foreman)
        )

        assert res.status_code == 200, res.text
        answer = res.json()
        default = await default_warehouse_id(db)
        assert answer["tx_type"] == "OUT"
        assert answer["amount"] == -2.5, "a JSON number, signed as the ledger stores it"
        assert answer["warehouse"]["id"] == default
        assert answer["material"] == {"id": material.id, "name": material.name, "unit": "м"}
        assert (answer["note"], answer["confirmed"]) == ("на стіл 3", False)

        (row,) = await rows_of(db, material.id)
        assert (row.tx_type, row.amount, row.warehouse_id) == ("OUT", Decimal("-2.5"), default)
        assert (row.actor_id, row.counterparty_id) == (foreman.id, foreman.id)
        assert row.actor_name == row.counterparty_name == foreman.full_name
        assert await shelf(db, material.id) == Decimal("7.5")
        assert await total(db, material.id) == Decimal("7.5")

    async def test_a_return_puts_it_back_on_the_shelf(
        self, client, db, auth_cookie, foreman, keeper
    ):
        material = await a_material(db, "10")
        await handed_over(db, keeper, foreman, material, "2")

        res = await client.post(RETURN, json=body(material, "1.5"), headers=auth_cookie(foreman))

        assert res.status_code == 200, res.text
        assert res.json()["tx_type"] == "RETURN"
        assert res.json()["amount"] == 1.5
        _issued, row = await rows_of(db, material.id)
        assert (row.tx_type, row.counterparty_id) == ("RETURN", foreman.id)
        assert await shelf(db, material.id) == Decimal("9.5")

    async def test_an_overdraw_is_refused_with_the_shelfs_sentence_and_nothing_moves(
        self, client, db, auth_cookie, foreman, keeper, telegram
    ):
        # The «Бригадир» bundle holds VIEW_WAREHOUSE, so the remainder is his to read.
        material = await a_material(db, "1")

        res = await client.post(TAKE, json=body(material, 5), headers=auth_cookie(foreman))

        assert res.status_code == 409
        assert res.json()["detail"].startswith("Недостатньо на «"), res.text
        assert "залишок 1 м, потрібно 5" in res.json()["detail"]
        assert await rows_of(db, material.id) == []
        assert await shelf(db, material.id) == Decimal("1")
        assert telegram(keeper.tg_chat_id) == []

    async def test_an_overdraw_tells_nobody_the_stock_who_may_not_read_it(
        self, client, db, auth_cookie, make_worker
    ):
        # «Ж-4b» security amendment: a senior opens this door with
        # SUBMIT_REPORTS alone, and the shelf's sentence names what lies there.
        senior = await make_worker("senior", tg_chat_id=a_chat())
        material = await a_material(db, "1")

        res = await client.post(TAKE, json=body(material, 5), headers=auth_cookie(senior))

        assert res.status_code == 409
        detail = res.json()["detail"]
        assert detail == f"Недостатньо «{material.name}» на складі - зверніться до комірника"
        leftover = detail.replace(material.name, "")
        assert not any(ch.isdigit() for ch in leftover), "no remainder, no request"
        assert await rows_of(db, material.id) == []
        assert await shelf(db, material.id) == Decimal("1")

    async def test_a_named_warehouse_is_the_one_that_moves(self, client, db, auth_cookie, foreman):
        other = Warehouse(name=f"Склад {uuid.uuid4().hex[:6]}")
        db.add(other)
        await db.flush()
        material = await a_material(db, "0")
        await warehouse_ledger.apply(
            db,
            material_id=material.id,
            warehouse_id=other.id,
            delta=Decimal("4"),
            tx_type="IN",
            actor=foreman,
        )

        res = await client.post(
            TAKE, json=body(material, 3, warehouse_id=other.id), headers=auth_cookie(foreman)
        )

        assert res.status_code == 200, res.text
        assert res.json()["warehouse"] == {"id": other.id, "name": other.name}
        assert await shelf(db, material.id, other.id) == Decimal("1")

    async def test_a_switched_off_warehouse_is_refused_by_name(
        self, client, db, auth_cookie, foreman
    ):
        off = Warehouse(name=f"Склад {uuid.uuid4().hex[:6]}", is_active=False)
        db.add(off)
        await db.flush()
        material = await a_material(db, "5")

        res = await client.post(
            RETURN, json=body(material, 1, warehouse_id=off.id), headers=auth_cookie(foreman)
        )

        assert res.status_code == 422
        assert res.json()["detail"].startswith(f"Склад «{off.name}» вимкнено")
        assert await rows_of(db, material.id) == []

    async def test_a_missing_material_is_named(self, client, auth_cookie, foreman):
        res = await client.post(
            TAKE, json={"material_id": 999_999_999, "quantity": 1}, headers=auth_cookie(foreman)
        )

        assert res.status_code == 404
        assert res.json()["detail"] == foreman_warehouse.NO_MATERIAL


class TestWhatMayBeTyped:
    @pytest.mark.parametrize(
        ("quantity", "note", "sentence"),
        [
            (0, None, foreman_warehouse.QUANTITY_NOT_POSITIVE),
            (-2, None, foreman_warehouse.QUANTITY_NOT_POSITIVE),
            ("1.00001", None, foreman_warehouse.QUANTITY_PLACES),
            ("100000000000000", None, foreman_warehouse.QUANTITY_TOO_BIG),
            (1, "х" * 501, foreman_warehouse.NOTE_TOO_LONG),
            # The bot's stamp, typed by the foreman, would read as the
            # storekeeper's confirmation of his own take.
            (1, "[ПІДТВЕРДЖЕНО] сам собі", foreman_warehouse.NOTE_STAMP),
        ],
    )
    async def test_a_refusal_is_one_sentence_and_writes_nothing(
        self, client, db, auth_cookie, foreman, quantity, note, sentence
    ):
        material = await a_material(db, "10")

        res = await client.post(
            TAKE, json=body(material, quantity, note=note), headers=auth_cookie(foreman)
        )

        assert res.status_code == 422
        assert res.json()["detail"] == sentence
        assert await rows_of(db, material.id) == []

    async def test_four_places_and_trailing_zeros_are_fine(self, client, db, auth_cookie, foreman):
        material = await a_material(db, "10")

        res = await client.post(TAKE, json=body(material, "1.25000"), headers=auth_cookie(foreman))

        assert res.status_code == 200, res.text
        assert await shelf(db, material.id) == Decimal("8.75")


# --- a return is capped at what is out on him -------------------------------


class TestTheReturnCap:
    """The review of 23.10.2026: without a ceiling a phone could put any amount
    of a material its holder never took on a shelf, before a storekeeper saw
    it, and turn short orders green on it."""

    async def test_a_return_of_everything_out_on_him_is_written(
        self, client, db, auth_cookie, foreman
    ):
        material = await a_material(db, "10")
        await client.post(TAKE, json=body(material, "2.5"), headers=auth_cookie(foreman))

        res = await client.post(RETURN, json=body(material, "2.5"), headers=auth_cookie(foreman))

        assert res.status_code == 200, res.text
        assert await shelf(db, material.id) == Decimal("10")

    async def test_one_unit_over_is_refused_with_his_own_number_and_asks_nobody(
        self, client, db, auth_cookie, foreman, keeper, telegram
    ):
        material = await a_material(db, "10")
        await client.post(TAKE, json=body(material, "2.5"), headers=auth_cookie(foreman))

        res = await client.post(RETURN, json=body(material, "3.5"), headers=auth_cookie(foreman))

        assert res.status_code == 409
        assert res.json()["detail"] == (
            "Повернути можна не більше, ніж узято на вас: 2,5 м з цього складу"
        )
        assert [row.tx_type for row in await rows_of(db, material.id)] == ["OUT"]
        assert await shelf(db, material.id) == Decimal("7.5")
        assert len(telegram(keeper.tg_chat_id)) == 1, "the take asked; the refusal did not"

    async def test_the_storekeepers_issue_from_the_panel_counts_toward_the_cap(
        self, client, db, auth_cookie, foreman, keeper
    ):
        material = await a_material(db, "10")
        issued = await client.post(
            PANEL_TX,
            json={
                "material_id": material.id,
                "amount": 4,
                "tx_type": "OUT",
                "counterparty_id": foreman.id,
            },
            headers=auth_cookie(keeper),
        )
        await client.post(TAKE, json=body(material, 1), headers=auth_cookie(foreman))

        over = await client.post(RETURN, json=body(material, 6), headers=auth_cookie(foreman))
        res = await client.post(RETURN, json=body(material, 5), headers=auth_cookie(foreman))

        assert issued.status_code == 200, issued.text
        assert over.status_code == 409
        assert ": 5 м з цього складу" in over.json()["detail"]
        assert res.status_code == 200, res.text
        assert await shelf(db, material.id) == Decimal("10")

    async def test_a_second_return_after_the_first_used_it_up_is_refused(
        self, client, db, auth_cookie, foreman
    ):
        material = await a_material(db, "10")
        await client.post(TAKE, json=body(material, 2), headers=auth_cookie(foreman))
        first = await client.post(RETURN, json=body(material, 2), headers=auth_cookie(foreman))

        second = await client.post(RETURN, json=body(material, 1), headers=auth_cookie(foreman))

        assert first.status_code == 200, first.text
        assert second.status_code == 409
        assert second.json()["detail"] == (
            "Повернути можна не більше, ніж узято на вас: 0 м з цього складу"
            " - повернення оформлює комірник"
        )
        assert [row.tx_type for row in await rows_of(db, material.id)] == ["OUT", "RETURN"]

    async def test_the_retry_of_the_return_that_used_it_up_is_still_its_row(
        self, client, db, auth_cookie, foreman
    ):
        material = await a_material(db, "10")
        await client.post(TAKE, json=body(material, 2), headers=auth_cookie(foreman))
        first = await client.post(RETURN, json=body(material, 2), headers=auth_cookie(foreman))

        again = await client.post(RETURN, json=body(material, 2), headers=auth_cookie(foreman))

        assert again.status_code == 200, again.text
        assert again.json()["id"] == first.json()["id"]

    async def test_a_take_from_one_warehouse_is_not_a_return_to_another(
        self, client, db, auth_cookie, foreman
    ):
        other = Warehouse(name=f"Склад {uuid.uuid4().hex[:6]}")
        db.add(other)
        await db.flush()
        material = await a_material(db, "10")
        await client.post(TAKE, json=body(material, 2), headers=auth_cookie(foreman))

        res = await client.post(
            RETURN, json=body(material, 1, warehouse_id=other.id), headers=auth_cookie(foreman)
        )

        assert res.status_code == 409
        assert ": 0 м з цього складу" in res.json()["detail"]

    async def test_material_issued_before_zh4a_comes_back_over_the_panel_only(
        self, client, db, auth_cookie, foreman, keeper
    ):
        """A row from before «Ж-4a» names the person but carries no id."""
        material = await a_material(db, "10")
        await handed_over(db, keeper, foreman, material, "3")
        await db.execute(
            update(MaterialTransaction)
            .where(MaterialTransaction.material_id == material.id)
            .values(counterparty_id=None)
        )

        res = await client.post(RETURN, json=body(material, 1), headers=auth_cookie(foreman))

        assert res.status_code == 409
        assert res.json()["detail"].endswith("- повернення оформлює комірник")


# --- after the commit -------------------------------------------------------


class TestAfterTheCommit:
    @pytest.mark.parametrize(
        "broken",
        [
            (foreman_warehouse, "workers_with_permission"),  # the storekeepers' audience
            (warehouse_ledger, "announce"),  # the open panels' refresh
            (order_service, "recheck_short"),  # a return's orders read again
        ],
        ids=["audience", "announce", "recheck_short"],
    )
    async def test_a_failure_after_the_commit_still_answers_the_written_row(
        self, client, db, auth_cookie, foreman, monkeypatch, caplog, broken
    ):
        material = await a_material(db, "10")
        material_id = material.id
        cookie = auth_cookie(foreman)
        await client.post(TAKE, json=body(material, 2), headers=cookie)

        async def down(*args, **kwargs):
            raise RuntimeError("down")

        monkeypatch.setattr(*broken, down)
        with caplog.at_level(logging.WARNING, logger="prometheya"):
            res = await client.post(
                RETURN, json={"material_id": material_id, "quantity": 1}, headers=cookie
            )

        assert res.status_code == 200, "the row is written; a 5xx would invite a second"
        returned = [row.id for row in await rows_of(db, material_id) if row.tx_type == "RETURN"]
        assert returned == [res.json()["id"]]
        assert f"failed after movement {returned[0]} was written" in caplog.text


# --- a retry is the same movement -------------------------------------------------


class TestTheRetry:
    async def test_the_same_take_within_a_minute_is_the_same_row(
        self, client, db, auth_cookie, foreman, keeper, telegram
    ):
        material = await a_material(db, "10")

        first = await client.post(TAKE, json=body(material, 2), headers=auth_cookie(foreman))
        again = await client.post(TAKE, json=body(material, 2), headers=auth_cookie(foreman))

        assert (first.status_code, again.status_code) == (200, 200)
        assert again.json() == first.json(), "the retry answers the same body"
        assert len(await rows_of(db, material.id)) == 1
        assert await shelf(db, material.id) == Decimal("8")
        assert len(telegram(keeper.tg_chat_id)) == 1, "one movement, one question"

    async def test_a_different_quantity_is_a_new_row(self, client, db, auth_cookie, foreman):
        material = await a_material(db, "10")

        await client.post(TAKE, json=body(material, 2), headers=auth_cookie(foreman))
        res = await client.post(TAKE, json=body(material, 3), headers=auth_cookie(foreman))

        assert res.status_code == 200
        assert len(await rows_of(db, material.id)) == 2
        assert await shelf(db, material.id) == Decimal("5")

    async def test_a_take_and_a_return_of_the_same_amount_are_two_rows(
        self, client, db, auth_cookie, foreman
    ):
        material = await a_material(db, "10")

        await client.post(TAKE, json=body(material, 2), headers=auth_cookie(foreman))
        await client.post(RETURN, json=body(material, 2), headers=auth_cookie(foreman))

        assert [row.tx_type for row in await rows_of(db, material.id)] == ["OUT", "RETURN"]
        assert await shelf(db, material.id) == Decimal("10")

    async def test_after_the_window_the_same_take_is_a_new_row(
        self, client, db, auth_cookie, foreman
    ):
        material = await a_material(db, "10")
        await client.post(TAKE, json=body(material, 2), headers=auth_cookie(foreman))
        # A minute and a second ago — the test's transaction has one `now()`.
        await db.execute(
            update(MaterialTransaction)
            .where(MaterialTransaction.material_id == material.id)
            .values(timestamp=MaterialTransaction.timestamp - timedelta(seconds=61))
        )

        res = await client.post(TAKE, json=body(material, 2), headers=auth_cookie(foreman))

        assert res.status_code == 200
        assert len(await rows_of(db, material.id)) == 2
        assert await shelf(db, material.id) == Decimal("6")

    async def test_an_issue_he_wrote_from_the_panel_to_somebody_else_is_not_his_take(
        self, client, db, auth_cookie, keeper, make_worker
    ):
        # The shift lead holds both doors: he issues 2 to a solderer from the
        # panel, then takes 2 for himself on the phone. Two movements.
        solderer = await make_worker("worker")
        material = await a_material(db, "10")
        await client.post(
            "/api/v1/director/transaction",
            json={
                "material_id": material.id,
                "amount": 2,
                "tx_type": "OUT",
                "counterparty_id": solderer.id,
            },
            headers=auth_cookie(keeper),
        )

        res = await client.post(TAKE, json=body(material, 2), headers=auth_cookie(keeper))

        assert res.status_code == 200, res.text
        rows = await rows_of(db, material.id)
        assert [row.counterparty_id for row in rows] == [solderer.id, keeper.id]
        assert await shelf(db, material.id) == Decimal("6")


# --- the storekeepers are asked ---------------------------------------------------


class TestTheConfirmation:
    async def test_a_take_asks_the_storekeeper_with_who_what_how_much_and_where(
        self, client, db, auth_cookie, foreman, keeper, telegram
    ):
        material = await a_material(db, "10")

        res = await client.post(
            TAKE, json=body(material, 2.5, note="стіл 3"), headers=auth_cookie(foreman)
        )

        (message,) = telegram(keeper.tg_chat_id)
        text = message["text"]
        warehouse = await db.get(Warehouse, await default_warehouse_id(db))
        assert foreman.full_name in text
        assert f"видачу зі складу «{warehouse.name}»" in text
        assert f"2,5 м {material.name}" in text
        assert "Примітка: стіл 3" in text
        (button,) = message["markup"]["inline_keyboard"][0]
        assert button["callback_data"] == f"confirm_tx_{res.json()['id']}"
        assert telegram(foreman.tg_chat_id) == [], "the foreman is not asked about himself"

    async def test_a_return_says_it_is_a_return(
        self, client, db, auth_cookie, foreman, keeper, telegram
    ):
        material = await a_material(db, "10")
        await handed_over(db, keeper, foreman, material, "1")

        await client.post(RETURN, json=body(material, 1), headers=auth_cookie(foreman))

        (message,) = telegram(keeper.tg_chat_id)
        assert "повернення на склад «" in message["text"]

    async def test_the_actor_is_never_asked_even_when_he_keeps_the_warehouse(
        self, client, db, auth_cookie, keeper, make_worker, telegram
    ):
        other = await make_worker("shift_lead", tg_chat_id=a_chat())
        material = await a_material(db, "10")

        await client.post(TAKE, json=body(material, 1), headers=auth_cookie(keeper))

        assert telegram(keeper.tg_chat_id) == []
        assert len(telegram(other.tg_chat_id)) == 1

    async def test_a_hidden_foreman_takes_and_is_named_only_above_the_stealth_gate(
        self, client, db, auth_cookie, make_worker, keeper, telegram
    ):
        hidden = await make_worker(
            "sub_admin", full_name=f"Прихований {uuid.uuid4().hex[:4]}", is_hidden=True
        )
        # A storekeeper below the gate: a foreman's bundle with the right granted.
        below = await make_worker(
            "sub_admin", granted_permissions=["manage_warehouse"], tg_chat_id=a_chat()
        )
        material = await a_material(db, "10")

        res = await client.post(TAKE, json=body(material, 1), headers=auth_cookie(hidden))

        assert res.status_code == 200, "a hidden person records his own take"
        (masked,) = telegram(below.tg_chat_id)
        assert hidden.full_name not in masked["text"]
        assert "приховано записує з телефону" in masked["text"]
        (named,) = telegram(keeper.tg_chat_id)
        assert hidden.full_name in named["text"]

    async def test_the_bots_stamp_is_what_my_moves_reads_as_confirmed(
        self, client, db, auth_cookie, foreman
    ):
        material = await a_material(db, "10")
        res = await client.post(
            TAKE, json=body(material, 1, note="стіл 3"), headers=auth_cookie(foreman)
        )
        # What `auth_bot.callback_confirm_tx` writes when the button is pressed.
        await db.execute(
            update(MaterialTransaction)
            .where(MaterialTransaction.id == res.json()["id"])
            .values(comment="[ПІДТВЕРДЖЕНО] стіл 3")
        )

        (row,) = (await client.get(MY_MOVES, headers=auth_cookie(foreman))).json()

        assert (row["confirmed"], row["note"]) == (True, "стіл 3")


# --- what the phone reads ----------------------------------------------------------


class TestTheReads:
    async def test_the_picker_carries_names_and_units_and_no_stock(
        self, client, db, auth_cookie, foreman
    ):
        material = await a_material(db, "10", unit="шт")

        res = await client.get(MATERIALS, headers=auth_cookie(foreman))

        assert res.status_code == 200
        mine = [row for row in res.json() if row["id"] == material.id]
        assert mine == [{"id": material.id, "name": material.name, "unit": "шт"}]
        assert all(set(row) == {"id", "name", "unit"} for row in res.json())

    async def test_the_chooser_lists_the_switched_on_warehouses_the_default_first(
        self, client, db, auth_cookie, foreman
    ):
        on = Warehouse(name=f"Склад {uuid.uuid4().hex[:6]}")
        off = Warehouse(name=f"Склад {uuid.uuid4().hex[:6]}", is_active=False)
        db.add_all([on, off])
        await db.flush()

        listed = (await client.get(WAREHOUSES, headers=auth_cookie(foreman))).json()

        ids = [row["id"] for row in listed]
        assert ids[0] == await default_warehouse_id(db)
        assert on.id in ids and off.id not in ids
        assert set(listed[0]) == {"id", "name", "is_default"}

    async def test_my_moves_are_his_own_last_twenty_newest_first(
        self, client, db, auth_cookie, foreman, keeper
    ):
        material = await a_material(db, "100")
        default = await default_warehouse_id(db)
        for step in range(22):
            await warehouse_ledger.apply(
                db,
                material_id=material.id,
                warehouse_id=default,
                delta=Decimal(-1 if step % 2 else 1),
                tx_type="OUT" if step % 2 else "RETURN",
                actor=foreman,
                counterparty=foreman,
            )
        # Somebody else's take, and an issue the keeper made TO the foreman:
        # neither is a row the foreman recorded about himself.
        await warehouse_ledger.apply(
            db,
            material_id=material.id,
            warehouse_id=default,
            delta=Decimal(-1),
            tx_type="OUT",
            actor=keeper,
            counterparty=keeper,
        )
        await warehouse_ledger.apply(
            db,
            material_id=material.id,
            warehouse_id=default,
            delta=Decimal(-1),
            tx_type="OUT",
            actor=keeper,
            counterparty=foreman,
        )
        mine = [row.id for row in await rows_of(db, material.id) if row.actor_id == foreman.id]

        res = await client.get(MY_MOVES, headers=auth_cookie(foreman))

        assert res.status_code == 200
        listed = res.json()
        assert len(listed) == foreman_warehouse.MY_MOVES_LIMIT
        assert [row["id"] for row in listed] == sorted(mine, reverse=True)[:20]
        assert {row["tx_type"] for row in listed} == {"OUT", "RETURN"}

    async def test_a_new_take_is_on_top_of_my_moves(self, client, db, auth_cookie, foreman):
        material = await a_material(db, "10")

        res = await client.post(TAKE, json=body(material, 2), headers=auth_cookie(foreman))
        listed = (await client.get(MY_MOVES, headers=auth_cookie(foreman))).json()

        assert listed[0] == res.json()


# --- who may ---------------------------------------------------------------------


class TestRights:
    @pytest.mark.parametrize(
        ("role", "allowed"),
        [
            ("sub_admin", True),  # «Бригадир»
            ("senior", True),  # SUBMIT_REPORTS without VIEW_WAREHOUSE
            ("super_admin", True),  # the director holds SUBMIT_REPORTS too
            ("worker", False),
            ("hr", False),  # the attendance calendar, and not the stock
        ],
    )
    async def test_submit_reports_opens_all_five_routes(
        self, client, db, auth_cookie, make_worker, role, allowed
    ):
        person = await make_worker(role, tg_chat_id=a_chat() if role != "worker" else None)
        material = await a_material(db, "10")
        cookie = auth_cookie(person)

        answers = [
            (await client.get(MATERIALS, headers=cookie)).status_code,
            (await client.get(WAREHOUSES, headers=cookie)).status_code,
            (await client.get(MY_MOVES, headers=cookie)).status_code,
            (await client.post(TAKE, json=body(material, 1), headers=cookie)).status_code,
            (await client.post(RETURN, json=body(material, 1), headers=cookie)).status_code,
        ]

        assert answers == ([200] * 5 if allowed else [403] * 5)
        assert len(await rows_of(db, material.id)) == (2 if allowed else 0)
