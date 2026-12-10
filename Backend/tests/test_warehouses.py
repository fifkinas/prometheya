"""Several warehouses («Ж-4a», 23.10.2026).

A material's stock lies on shelves, one per warehouse; `current_stock` is their
sum, and `warehouse_ledger.apply` is the one writer that moves both. What these
pin, in the order the design decided it:

* an issue is refused when ITS shelf is short, even if the total would cover
  it, and the refusal names the shelf;
* a return must say who brought it back; an issue says who took it;
* a transfer is two rows of one group and moves no total;
* a client cannot write a scan's write-off or a transfer through the movement
  route;
* the warehouses are added, renamed, switched off and made default — never
  deleted — each change one journal line;
* «Рухи» is two weeks unless asked, 92 days at most, newest first, with its
  count; the file is two sheets;
* Σ shelves = total after any sequence of movements (the property test).
"""

import io
import random
import uuid
from datetime import datetime, timedelta
from decimal import Decimal
from urllib.parse import unquote

import openpyxl
import pytest
from fastapi import BackgroundTasks
from sqlalchemy import func, select, update
from stock_helpers import default_warehouse_id, shelf, shelve

from core.errors import InsufficientStockError, ValidationError
from core.schemas import MaterialTxCreate, TransferCreate
from core.timeutils import KYIV_TZ, now_kyiv, today_kyiv
from database.models import (
    AdminActionLog,
    Material,
    MaterialStock,
    MaterialTransaction,
    Warehouse,
)
from services import stock_prediction, warehouse_export, warehouse_ledger, warehouse_service
from services.ws_manager import manager

pytestmark = pytest.mark.db

TX = "/api/v1/director/transaction"
TRANSFER = "/api/v1/director/transfer"
WAREHOUSES = "/api/v1/director/warehouses"
HISTORY = "/api/v1/director/warehouse/transactions"
PEOPLE = "/api/v1/director/warehouse/people"
MATERIALS = "/api/v1/director/materials"
EXPORT = "/api/v1/director/export/warehouse.xlsx"


async def a_material(db, stock: str = "0", unit: str = "шт") -> Material:
    material = Material(
        name=f"Конектор {uuid.uuid4().hex[:6]}", unit=unit, current_stock=Decimal(stock)
    )
    db.add(material)
    await db.flush()
    if Decimal(stock):
        await shelve(db, material)
    return material


async def a_warehouse(db, name: str | None = None, active: bool = True) -> Warehouse:
    row = Warehouse(name=name or f"Склад {uuid.uuid4().hex[:6]}", is_active=active)
    db.add(row)
    await db.flush()
    return row


async def total(db, material_id: int) -> Decimal:
    return Decimal(
        await db.scalar(
            select(Material.current_stock)
            .where(Material.id == material_id)
            .execution_options(populate_existing=True)
        )
    )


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


@pytest.fixture
async def keeper(make_worker):
    """MANAGE_WAREHOUSE lives in the shift lead's bundle (and the director's)."""
    return await make_worker("shift_lead", full_name=f"Комірник {uuid.uuid4().hex[:4]}")


@pytest.fixture
def signals(monkeypatch):
    """What the socket said, instead of saying it."""
    said: list[str] = []

    async def record(reason: str) -> None:
        said.append(reason)

    monkeypatch.setattr(manager, "notify_dashboard", record)
    return said


def tx(material: Material, amount: str, tx_type: str, **extra) -> MaterialTxCreate:
    return MaterialTxCreate(
        material_id=material.id, amount=Decimal(amount), tx_type=tx_type, **extra
    )


# --- the shelf, not the total ---------------------------------------------------


class TestTheShelf:
    async def test_an_issue_short_on_its_shelf_is_refused_though_the_total_covers_it(
        self, db, keeper
    ):
        other = await a_warehouse(db)
        material = await a_material(db)
        here = await default_warehouse_id(db)
        await warehouse_ledger.apply(
            db,
            material_id=material.id,
            warehouse_id=here,
            delta=Decimal("12"),
            tx_type="IN",
            actor=keeper,
        )
        await warehouse_ledger.apply(
            db,
            material_id=material.id,
            warehouse_id=other.id,
            delta=Decimal("88"),
            tx_type="IN",
            actor=keeper,
        )

        with pytest.raises(InsufficientStockError) as refused:
            await warehouse_service.process_transaction(
                db, tx(material, "50", "OUT"), BackgroundTasks(), keeper
            )

        assert refused.value.status_code == 409
        name = (await db.get(Warehouse, here)).name
        assert refused.value.detail == f"Недостатньо на «{name}»: залишок 12 шт, потрібно 50"
        assert await total(db, material.id) == Decimal("100"), "the total moved on a refusal"
        assert await shelf(db, material.id, here) == Decimal("12")
        assert await shelf(db, material.id, other.id) == Decimal("88")
        assert len(await rows_of(db, material.id)) == 2, "the refusal wrote a ledger row"

    async def test_a_receipt_lands_on_the_warehouse_it_names(self, db, keeper):
        other = await a_warehouse(db)
        material = await a_material(db)

        moved = await warehouse_service.process_transaction(
            db, tx(material, "7.5", "IN", warehouse_id=other.id), BackgroundTasks(), keeper
        )

        assert moved["warehouse_id"] == other.id
        assert moved["shelf"] == Decimal("7.5")
        assert await shelf(db, material.id, other.id) == Decimal("7.5")
        assert await shelf(db, material.id) == Decimal("0")
        [row] = await rows_of(db, material.id)
        assert (row.warehouse_id, row.actor_id, row.actor_name) == (
            other.id,
            keeper.id,
            keeper.full_name,
        )

    async def test_a_switched_off_warehouse_takes_nothing(self, db, keeper):
        off = await a_warehouse(db, active=False)
        material = await a_material(db)

        with pytest.raises(ValidationError) as refused:
            await warehouse_service.process_transaction(
                db, tx(material, "5", "IN", warehouse_id=off.id), BackgroundTasks(), keeper
            )

        assert f"«{off.name}» вимкнено" in refused.value.detail
        assert await total(db, material.id) == Decimal("0")


class TestWhoTookIt:
    async def test_a_return_must_say_who_brought_it_back(self, db, keeper):
        material = await a_material(db, "10")

        with pytest.raises(ValidationError) as refused:
            await warehouse_service.process_transaction(
                db, tx(material, "3", "RETURN"), BackgroundTasks(), keeper
            )

        assert refused.value.detail == "Вкажіть, хто повертає"
        assert await total(db, material.id) == Decimal("10")

    async def test_a_return_adds_and_names_who_brought_it(self, db, keeper, make_worker):
        solderer = await make_worker("worker", full_name="Паяльщик Повернення")
        material = await a_material(db, "10")

        await warehouse_service.process_transaction(
            db,
            tx(material, "3", "RETURN", counterparty_id=solderer.id, comment="зайве"),
            BackgroundTasks(),
            keeper,
        )

        assert await total(db, material.id) == Decimal("13")
        assert await shelf(db, material.id) == Decimal("13")
        [row] = await rows_of(db, material.id)
        assert (row.tx_type, row.amount) == ("RETURN", Decimal("3"))
        assert (row.counterparty_id, row.counterparty_name) == (solderer.id, "Паяльщик Повернення")

    async def test_an_issue_reads_the_old_field_as_who_took_it(self, db, keeper, make_worker):
        """The modal on the plant sends `target_foreman_id` until the new one ships."""
        foreman = await make_worker("sub_admin", full_name="Бригадир Видачі")
        material = await a_material(db, "10")

        await warehouse_service.process_transaction(
            db, tx(material, "4", "OUT", target_foreman_id=foreman.id), BackgroundTasks(), keeper
        )

        [row] = await rows_of(db, material.id)
        assert (row.amount, row.counterparty_id, row.counterparty_name) == (
            Decimal("-4"),
            foreman.id,
            "Бригадир Видачі",
        )

    async def test_an_archived_person_cannot_be_named(self, db, keeper, make_worker):
        gone = await make_worker("worker", full_name="Звільнений Працівник")
        gone.archived_at = datetime.now(KYIV_TZ)
        await db.flush()
        material = await a_material(db, "10")

        with pytest.raises(ValidationError) as refused:
            await warehouse_service.process_transaction(
                db, tx(material, "1", "OUT", counterparty_id=gone.id), BackgroundTasks(), keeper
            )

        assert "в архіві" in refused.value.detail

    async def test_the_schema_refuses_a_return_without_a_name(self, db, keeper):
        """`ck_material_transactions_return_counterparty`: not only the service says so."""
        material = await a_material(db, "1")
        db.add(
            MaterialTransaction(
                material_id=material.id,
                warehouse_id=await default_warehouse_id(db),
                amount=Decimal("1"),
                tx_type="RETURN",
                actor_name="Хтось",
            )
        )
        with pytest.raises(Exception, match="ck_material_transactions_return_counterparty"):
            async with db.begin_nested():
                await db.flush()


class TestTransfer:
    async def test_a_transfer_moves_two_shelves_and_no_total(self, db, keeper):
        target = await a_warehouse(db)
        material = await a_material(db, "40")

        result = await warehouse_service.record_transfer(
            db,
            TransferCreate(
                material_id=material.id,
                from_warehouse_id=await default_warehouse_id(db),
                to_warehouse_id=target.id,
                amount=Decimal("15"),
                comment="на дільницю",
            ),
            keeper,
        )

        assert (result["from_quantity"], result["to_quantity"]) == (Decimal("25"), Decimal("15"))
        assert await total(db, material.id) == Decimal("40")
        legs = await rows_of(db, material.id)
        assert [(leg.tx_type, leg.amount) for leg in legs] == [
            ("TRANSFER", Decimal("-15")),
            ("TRANSFER", Decimal("15")),
        ]
        assert legs[0].transfer_group == legs[1].transfer_group is not None
        assert str(legs[0].transfer_group) == result["transfer_group"]

    async def test_a_transfer_of_more_than_lies_there_moves_nothing(self, db, keeper):
        target = await a_warehouse(db)
        material = await a_material(db, "5")

        with pytest.raises(InsufficientStockError):
            await warehouse_service.record_transfer(
                db,
                TransferCreate(
                    material_id=material.id,
                    from_warehouse_id=await default_warehouse_id(db),
                    to_warehouse_id=target.id,
                    amount=Decimal("6"),
                ),
                keeper,
            )

        assert await shelf(db, material.id) == Decimal("5")
        assert await shelf(db, material.id, target.id) == Decimal("0")
        assert await rows_of(db, material.id) == []

    async def test_a_transfer_to_the_same_warehouse_is_refused(self, db, keeper):
        material = await a_material(db, "5")
        here = await default_warehouse_id(db)

        with pytest.raises(ValidationError) as refused:
            await warehouse_service.record_transfer(
                db,
                TransferCreate(
                    material_id=material.id,
                    from_warehouse_id=here,
                    to_warehouse_id=here,
                    amount=Decimal("1"),
                ),
                keeper,
            )

        assert refused.value.detail == warehouse_ledger.SAME_WAREHOUSE


# --- Σ shelves = total, whatever happens ----------------------------------------


@pytest.mark.parametrize("seed", [7, 23, 2026])
async def test_shelves_add_up_to_the_total_after_any_run_of_movements(db, keeper, seed):
    """A property test: two hundred random movements, the invariant after each.

    A model of the shelves is kept beside the database; every movement the
    model says is possible must succeed, every one it says is short must be
    refused, and after each the shelves must match the model and add up to
    the total — `totals_mismatch` (the gate's own reading) must not name it.
    """
    rng = random.Random(seed)  # noqa: S311 — a reproducible sequence, not a secret
    material = await a_material(db)
    houses = [await default_warehouse_id(db)] + [(await a_warehouse(db)).id for _ in range(2)]
    model = dict.fromkeys(houses, Decimal(0))
    person = keeper

    for _ in range(200):
        kind = rng.choice(["IN", "OUT", "RETURN", "TRANSFER", "AUTO_SPEND"])
        amount = Decimal(rng.randint(1, 4000)) / Decimal(100)
        source = rng.choice(houses)
        if kind == "TRANSFER":
            target = rng.choice([h for h in houses if h != source])
            try:
                await warehouse_ledger.transfer(
                    db,
                    material_id=material.id,
                    from_warehouse_id=source,
                    to_warehouse_id=target,
                    amount=amount,
                    actor=person,
                )
            except InsufficientStockError:
                assert model[source] < amount, "a possible transfer was refused"
            else:
                assert model[source] >= amount, "an impossible transfer went through"
                model[source] -= amount
                model[target] += amount
        else:
            delta = amount if kind in ("IN", "RETURN") else -amount
            try:
                await warehouse_ledger.apply(
                    db,
                    material_id=material.id,
                    warehouse_id=source,
                    delta=delta,
                    tx_type=kind,
                    actor=person,
                    counterparty=person if kind == "RETURN" else None,
                )
            except InsufficientStockError:
                assert model[source] + delta < 0, "a possible movement was refused"
            else:
                assert model[source] + delta >= 0, "an impossible movement went through"
                model[source] += delta

        for house in houses:
            assert await shelf(db, material.id, house) == model[house]
        assert await total(db, material.id) == sum(model.values())
        assert material.id not in {m for m, *_ in await warehouse_ledger.totals_mismatch(db)}

    groups = await db.execute(
        select(func.count(), func.sum(MaterialTransaction.amount))
        .where(
            MaterialTransaction.material_id == material.id,
            MaterialTransaction.transfer_group.is_not(None),
        )
        .group_by(MaterialTransaction.transfer_group)
    )
    assert all(legs == 2 and balance == 0 for legs, balance in groups.all())


# --- the routes -----------------------------------------------------------------


class TestTheMovementRoute:
    @pytest.mark.parametrize("tx_type", ["AUTO_SPEND", "TRANSFER"])
    async def test_a_client_cannot_write_what_only_the_server_writes(
        self, client, db, auth_cookie, keeper, tx_type
    ):
        material = await a_material(db, "10")

        res = await client.post(
            TX,
            json={"material_id": material.id, "amount": 1, "tx_type": tx_type},
            headers=auth_cookie(keeper),
        )

        assert res.status_code == 422, res.text
        assert await total(db, material.id) == Decimal("10")

    async def test_a_return_without_a_person_answers_why(self, client, db, auth_cookie, keeper):
        material = await a_material(db, "10")

        res = await client.post(
            TX,
            json={"material_id": material.id, "amount": 2, "tx_type": "RETURN"},
            headers=auth_cookie(keeper),
        )

        assert res.status_code == 422
        assert res.json()["detail"] == "Вкажіть, хто повертає"

    async def test_a_movement_answers_the_shelf_and_the_total_and_says_so_on_the_socket(
        self, client, db, auth_cookie, keeper, signals
    ):
        material = await a_material(db, "10")

        res = await client.post(
            TX,
            json={"material_id": material.id, "amount": 2.5, "tx_type": "OUT"},
            headers=auth_cookie(keeper),
        )

        assert res.status_code == 200, res.text
        body = res.json()
        assert (body["new_stock"], body["shelf"]) == (7.5, 7.5)
        assert body["warehouse_id"] == await default_warehouse_id(db)
        assert signals.count("warehouse") == 1

    async def test_the_materials_list_carries_each_shelf_as_a_number(
        self, client, db, auth_cookie, keeper
    ):
        other = await a_warehouse(db)
        material = await a_material(db, "3")
        await warehouse_ledger.apply(
            db,
            material_id=material.id,
            warehouse_id=other.id,
            delta=Decimal("1.25"),
            tx_type="IN",
            actor=keeper,
        )

        res = await client.get(MATERIALS, headers=auth_cookie(keeper))

        [row] = [m for m in res.json() if m["id"] == material.id]
        assert row["current_stock"] == 4.25
        assert sorted(row["stocks"], key=lambda s: s["warehouse_id"]) == [
            {"warehouse_id": await default_warehouse_id(db), "quantity": 3.0},
            {"warehouse_id": other.id, "quantity": 1.25},
        ]

    async def test_a_transfer_through_the_route(self, client, db, auth_cookie, keeper, signals):
        target = await a_warehouse(db)
        material = await a_material(db, "9")

        res = await client.post(
            TRANSFER,
            json={
                "material_id": material.id,
                "from_warehouse_id": await default_warehouse_id(db),
                "to_warehouse_id": target.id,
                "amount": 4,
            },
            headers=auth_cookie(keeper),
        )

        assert res.status_code == 200, res.text
        assert (res.json()["from_quantity"], res.json()["to_quantity"]) == (5, 4)
        assert signals.count("warehouse") == 1

    async def test_a_new_material_puts_its_opening_stock_on_a_shelf(
        self, client, db, auth_cookie, keeper
    ):
        other = await a_warehouse(db)

        res = await client.post(
            MATERIALS,
            json={
                "name": f"Нікель {uuid.uuid4().hex[:6]}",
                "unit": "м",
                "initial_stock": 20,
                "warehouse_id": other.id,
            },
            headers=auth_cookie(keeper),
        )

        assert res.status_code == 200, res.text
        made = res.json()["data"]["id"]
        assert await total(db, made) == Decimal("20")
        assert await shelf(db, made, other.id) == Decimal("20")
        [row] = await rows_of(db, made)
        assert (row.tx_type, row.comment, row.actor_id) == ("IN", "Початковий залишок", keeper.id)


class TestTheWarehouses:
    async def test_adding_one_writes_a_journal_line(self, client, db, auth_cookie, keeper):
        name = f"Склад {uuid.uuid4().hex[:6]}"

        res = await client.post(
            WAREHOUSES, json={"name": f"  {name} "}, headers=auth_cookie(keeper)
        )

        assert res.status_code == 200, res.text
        data = res.json()["data"]
        assert (data["name"], data["is_default"], data["is_active"]) == (name, False, True)
        journal = await db.scalar(
            select(func.count())
            .select_from(AdminActionLog)
            .where(
                AdminActionLog.action_type == "Склад",
                AdminActionLog.description == f"Додано склад «{name}»",
            )
        )
        assert journal == 1

    async def test_a_duplicate_name_is_refused_in_ukrainian(self, client, db, auth_cookie, keeper):
        existing = await a_warehouse(db)

        res = await client.post(
            WAREHOUSES, json={"name": existing.name}, headers=auth_cookie(keeper)
        )

        assert res.status_code in (409, 422)
        assert res.json()["detail"] == "Склад з такою назвою вже є"

    async def test_making_one_default_unmakes_the_other(self, client, db, auth_cookie, keeper):
        old = await default_warehouse_id(db)
        new = await a_warehouse(db)

        res = await client.put(
            f"{WAREHOUSES}/{new.id}", json={"is_default": True}, headers=auth_cookie(keeper)
        )

        assert res.status_code == 200, res.text
        assert res.json()["data"]["is_default"] is True
        defaults = (
            await db.execute(
                select(Warehouse.id)
                .where(Warehouse.is_default.is_(True))
                .execution_options(populate_existing=True)
            )
        ).scalars()
        assert list(defaults) == [new.id]
        assert await default_warehouse_id(db) != old

    async def test_the_default_cannot_be_unset_or_switched_off(
        self, client, db, auth_cookie, keeper
    ):
        here = await default_warehouse_id(db)

        unset = await client.put(
            f"{WAREHOUSES}/{here}", json={"is_default": False}, headers=auth_cookie(keeper)
        )
        off = await client.put(
            f"{WAREHOUSES}/{here}", json={"is_active": False}, headers=auth_cookie(keeper)
        )

        assert unset.status_code == 422
        assert unset.json()["detail"] == warehouse_service.DEFAULT_CANNOT_UNSET
        assert off.status_code == 422
        assert off.json()["detail"] == warehouse_service.DEFAULT_CANNOT_SWITCH_OFF

    async def test_a_warehouse_with_stock_on_it_cannot_be_switched_off(
        self, client, db, auth_cookie, keeper
    ):
        row = await a_warehouse(db)
        material = await a_material(db)
        await warehouse_ledger.apply(
            db,
            material_id=material.id,
            warehouse_id=row.id,
            delta=Decimal("1"),
            tx_type="IN",
            actor=keeper,
        )

        res = await client.put(
            f"{WAREHOUSES}/{row.id}", json={"is_active": False}, headers=auth_cookie(keeper)
        )

        assert res.status_code == 422
        assert "ще лежить матеріал" in res.json()["detail"]

    async def test_an_empty_one_is_switched_off_renamed_and_never_deleted(
        self, client, db, auth_cookie, keeper
    ):
        row = await a_warehouse(db)
        name = f"Перейменований {uuid.uuid4().hex[:4]}"

        res = await client.put(
            f"{WAREHOUSES}/{row.id}",
            json={"name": name, "is_active": False, "keeper_worker_id": keeper.id},
            headers=auth_cookie(keeper),
        )
        delete = await client.delete(f"{WAREHOUSES}/{row.id}", headers=auth_cookie(keeper))

        assert res.status_code == 200, res.text
        data = res.json()["data"]
        assert (data["name"], data["is_active"], data["keeper_name"]) == (
            name,
            False,
            keeper.full_name,
        )
        assert delete.status_code == 405
        lines = (
            await db.execute(
                select(AdminActionLog.description).where(
                    AdminActionLog.action_type == "Склад",
                    AdminActionLog.description.contains(name),
                )
            )
        ).scalars()
        assert len(list(lines)) == 3, "rename, keeper and switch-off are a line each"


class TestRights:
    """A foreman reads the warehouse; only MANAGE_WAREHOUSE moves it."""

    async def test_a_foreman_reads_and_is_refused_every_write(
        self, client, db, auth_cookie, make_worker
    ):
        foreman = await make_worker("sub_admin")
        material = await a_material(db, "5")
        here = await default_warehouse_id(db)
        other = await a_warehouse(db)
        headers = auth_cookie(foreman)

        reads = [
            await client.get(MATERIALS, headers=headers),
            await client.get(WAREHOUSES, headers=headers),
            await client.get(HISTORY, headers=headers),
        ]
        writes = [
            await client.post(
                TX,
                json={"material_id": material.id, "amount": 1, "tx_type": "OUT"},
                headers=headers,
            ),
            await client.post(
                TRANSFER,
                json={
                    "material_id": material.id,
                    "from_warehouse_id": here,
                    "to_warehouse_id": other.id,
                    "amount": 1,
                },
                headers=headers,
            ),
            await client.post(WAREHOUSES, json={"name": "Ще один"}, headers=headers),
            await client.put(f"{WAREHOUSES}/{other.id}", json={"name": "Х"}, headers=headers),
            await client.get(PEOPLE, headers=headers),
        ]

        assert [r.status_code for r in reads] == [200, 200, 200]
        assert [r.status_code for r in writes] == [403, 403, 403, 403, 403]
        assert await total(db, material.id) == Decimal("5")

    async def test_hr_neither_reads_nor_moves_the_warehouse(
        self, client, db, auth_cookie, make_worker
    ):
        """HR's bundle holds neither VIEW_WAREHOUSE nor MANAGE_WAREHOUSE: every door is shut."""
        hr = await make_worker("hr")
        material = await a_material(db, "5")
        here = await default_warehouse_id(db)
        other = await a_warehouse(db)
        headers = auth_cookie(hr)

        reads = [
            await client.get(MATERIALS, headers=headers),
            await client.get(WAREHOUSES, headers=headers),
            await client.get(HISTORY, headers=headers),
            await client.get(EXPORT, headers=headers),
        ]
        writes = [
            await client.post(
                TX,
                json={"material_id": material.id, "amount": 1, "tx_type": "OUT"},
                headers=headers,
            ),
            await client.post(
                TRANSFER,
                json={
                    "material_id": material.id,
                    "from_warehouse_id": here,
                    "to_warehouse_id": other.id,
                    "amount": 1,
                },
                headers=headers,
            ),
            await client.post(WAREHOUSES, json={"name": "Ще один"}, headers=headers),
            await client.put(f"{WAREHOUSES}/{other.id}", json={"name": "Х"}, headers=headers),
            await client.get(PEOPLE, headers=headers),
        ]

        assert [r.status_code for r in reads] == [403, 403, 403, 403]
        assert [r.status_code for r in writes] == [403, 403, 403, 403, 403]
        assert await total(db, material.id) == Decimal("5")
        assert (await db.get(Warehouse, other.id, populate_existing=True)).name == other.name

    async def test_the_shift_lead_moves_it(self, client, db, auth_cookie, keeper):
        material = await a_material(db, "5")

        issue = await client.post(
            TX,
            json={"material_id": material.id, "amount": 1, "tx_type": "OUT"},
            headers=auth_cookie(keeper),
        )
        add = await client.post(
            WAREHOUSES, json={"name": f"Склад {uuid.uuid4().hex[:6]}"}, headers=auth_cookie(keeper)
        )
        people = await client.get(PEOPLE, headers=auth_cookie(keeper))

        assert [issue.status_code, add.status_code, people.status_code] == [200, 200, 200]
        assert keeper.id in {p["id"] for p in people.json()["data"]}


# --- the morning forecast ----------------------------------------------------------


async def test_the_forecast_nets_returns_against_issues_and_ignores_transfers(db, keeper):
    here = await default_warehouse_id(db)
    other = await a_warehouse(db)
    cable = await a_material(db, "20")
    tape = await a_material(db, "20")
    group = uuid.uuid4()
    moves = [
        (cable, here, "-10", "OUT"),
        (cable, here, "4", "RETURN"),
        (cable, here, "-5", "TRANSFER"),
        (cable, other.id, "5", "TRANSFER"),
        (tape, here, "-2", "OUT"),
        (tape, here, "3", "RETURN"),
    ]
    for material, warehouse_id, delta, tx_type in moves:
        await warehouse_ledger.apply(
            db,
            material_id=material.id,
            warehouse_id=warehouse_id,
            delta=Decimal(delta),
            tx_type=tx_type,
            actor=keeper,
            counterparty=keeper if tx_type == "RETURN" else None,
            transfer_group=group if tx_type == "TRANSFER" else None,
        )

    used = await stock_prediction.weekly_consumption(db, datetime.now(KYIV_TZ) - timedelta(days=7))

    assert used[cable.id] == Decimal("6"), "a return still counted as use, or a transfer did"
    assert used[tape.id] == Decimal("0"), "more returned than taken is no use, never negative"


# --- «Рухи» -----------------------------------------------------------------------


async def stamp(db, row_ids: list[int], at: datetime) -> None:
    await db.execute(
        update(MaterialTransaction)
        .where(MaterialTransaction.id.in_(row_ids))
        .values(timestamp=at)
        .execution_options(synchronize_session=False)
    )
    await db.flush()


class TestHistory:
    async def test_two_weeks_unless_asked_newest_first_with_the_count(
        self, client, db, auth_cookie, keeper
    ):
        material = await a_material(db)
        here = await default_warehouse_id(db)
        ids = []
        for amount in ("1", "2", "3"):
            row = await warehouse_ledger.apply(
                db,
                material_id=material.id,
                warehouse_id=here,
                delta=Decimal(amount),
                tx_type="IN",
                actor=keeper,
            )
            ids.append(row.id)
        old = datetime.combine(today_kyiv() - timedelta(days=20), datetime.min.time(), KYIV_TZ)
        await stamp(db, [ids[0]], old)

        res = await client.get(
            HISTORY, params={"material_id": material.id}, headers=auth_cookie(keeper)
        )

        assert res.status_code == 200, res.text
        body = res.json()
        assert body["date_to"] == today_kyiv().isoformat()
        assert body["date_from"] == (today_kyiv() - timedelta(days=13)).isoformat()
        assert body["total"] == 2
        assert [r["amount"] for r in body["rows"]] == [3.0, 2.0]
        first = body["rows"][0]
        assert first["type_label"] == "Прихід"
        assert first["actor"] == {"id": keeper.id, "name": keeper.full_name}
        assert first["material"]["name"] == material.name
        assert set(first["material"]["media"]) == {"photo", "model3d", "model3d_thumb"}

    async def test_ninety_three_days_is_too_long_and_a_reversed_period_is_refused(
        self, client, auth_cookie, keeper
    ):
        long = await client.get(
            HISTORY,
            params={"date_from": "2026-01-01", "date_to": "2026-04-03"},
            headers=auth_cookie(keeper),
        )
        reversed_ = await client.get(
            HISTORY,
            params={"date_from": "2026-02-01", "date_to": "2026-01-01"},
            headers=auth_cookie(keeper),
        )
        ninety_two = await client.get(
            HISTORY,
            params={"date_from": "2026-01-01", "date_to": "2026-04-02"},
            headers=auth_cookie(keeper),
        )

        assert long.status_code == 413
        assert long.json()["detail"] == "Період не більше 92 днів"
        assert reversed_.status_code == 422
        assert ninety_two.status_code == 200

    async def test_filters_and_the_limit(self, client, db, auth_cookie, keeper, make_worker):
        material = await a_material(db, "50")
        other = await a_warehouse(db)
        taker = await make_worker("worker", full_name="Отримувач Рухів")
        await warehouse_service.process_transaction(
            db, tx(material, "5", "OUT", counterparty_id=taker.id), BackgroundTasks(), keeper
        )
        await warehouse_service.record_transfer(
            db,
            TransferCreate(
                material_id=material.id,
                from_warehouse_id=await default_warehouse_id(db),
                to_warehouse_id=other.id,
                amount=Decimal("10"),
            ),
            keeper,
        )
        headers = auth_cookie(keeper)

        issues = (
            await client.get(
                HISTORY, params={"material_id": material.id, "tx_type": "OUT"}, headers=headers
            )
        ).json()
        at_other = (
            await client.get(
                HISTORY,
                params={"material_id": material.id, "warehouse_id": other.id},
                headers=headers,
            )
        ).json()
        one = (
            await client.get(
                HISTORY, params={"material_id": material.id, "limit": 1}, headers=headers
            )
        ).json()
        huge = (await client.get(HISTORY, params={"limit": 5000}, headers=headers)).json()
        bad_type = await client.get(HISTORY, params={"tx_type": "ВКРАСТИ"}, headers=headers)

        assert [r["counterparty"]["name"] for r in issues["rows"]] == ["Отримувач Рухів"]
        [leg] = at_other["rows"]
        assert leg["amount"] == 10.0
        assert leg["transfer"]["to"]["id"] == other.id
        assert leg["transfer"]["from"]["id"] == await default_warehouse_id(db)
        assert (one["total"], len(one["rows"]), one["limit"]) == (3, 1, 1)
        assert huge["limit"] == 1000
        assert bad_type.status_code == 422


# --- the file -----------------------------------------------------------------------


def sheets(content: bytes) -> dict[str, list[tuple]]:
    book = openpyxl.load_workbook(io.BytesIO(content))
    return {ws.title: list(ws.iter_rows(values_only=True)) for ws in book.worksheets}


class TestTheFile:
    async def test_two_sheets_named_and_headed_in_ukrainian(self, client, db, auth_cookie, keeper):
        other = await a_warehouse(db)
        material = await a_material(db, "8")
        await warehouse_service.record_transfer(
            db,
            TransferCreate(
                material_id=material.id,
                from_warehouse_id=await default_warehouse_id(db),
                to_warehouse_id=other.id,
                amount=Decimal("3"),
            ),
            keeper,
        )
        day = today_kyiv().isoformat()

        res = await client.get(
            EXPORT, params={"date_from": day, "date_to": day}, headers=auth_cookie(keeper)
        )

        assert res.status_code == 200, res.text
        name = unquote(res.headers["content-disposition"].split("filename*=UTF-8''")[1])
        assert name == f"Склад_{day}_{day}.xlsx"
        book = sheets(res.content)
        assert list(book) == ["Залишки", "Рухи"]
        stock_header = book["Залишки"][2]
        assert stock_header[:3] == ("Матеріал", "Вид", "Од.")
        assert other.name in stock_header and stock_header[-1] == "Разом"
        [line] = [r for r in book["Залишки"][3:] if r[0] == material.name]
        assert line[-1] == 8
        assert book["Рухи"][2] == tuple(warehouse_export.MOVES_HEADERS)
        legs = [r for r in book["Рухи"][3:] if r[3] == material.name]
        assert [leg[2] for leg in legs] == ["Переміщення", "Переміщення"]
        assert {leg[7] for leg in legs} == {
            f"{(await db.get(Warehouse, await default_warehouse_id(db))).name} → {other.name}"
        }

    async def test_one_warehouse_is_its_column_and_the_total(self, client, db, auth_cookie, keeper):
        other = await a_warehouse(db)
        day = today_kyiv().isoformat()

        res = await client.get(
            EXPORT,
            params={"date_from": day, "date_to": day, "warehouse_id": other.id},
            headers=auth_cookie(keeper),
        )

        assert res.status_code == 200, res.text
        assert sheets(res.content)["Залишки"][2] == ("Матеріал", "Вид", "Од.", other.name, "Разом")

    async def test_the_period_is_required_and_bounded(self, client, auth_cookie, keeper):
        missing = await client.get(
            EXPORT, params={"date_from": "2026-01-01"}, headers=auth_cookie(keeper)
        )
        long = await client.get(
            EXPORT,
            params={"date_from": "2026-01-01", "date_to": "2026-04-03"},
            headers=auth_cookie(keeper),
        )

        assert missing.status_code == 422
        assert missing.json()["detail"] == warehouse_export.NEED_BOTH_DAYS
        assert long.status_code == 413

    async def test_past_the_row_cap_it_is_refused_before_loading(
        self, client, db, auth_cookie, keeper, monkeypatch
    ):
        material = await a_material(db)
        here = await default_warehouse_id(db)
        for _ in range(2):
            await warehouse_ledger.apply(
                db,
                material_id=material.id,
                warehouse_id=here,
                delta=Decimal("1"),
                tx_type="IN",
                actor=keeper,
            )
        monkeypatch.setattr(warehouse_export, "MAX_EXPORT_ROWS", 1)
        day = today_kyiv().isoformat()

        res = await client.get(
            EXPORT, params={"date_from": day, "date_to": day}, headers=auth_cookie(keeper)
        )

        assert res.status_code == 413
        assert "забагато для одного файлу" in res.json()["detail"]


# --- hidden people and the stealth gate ------------------------------------------


@pytest.fixture
async def below_the_gate(make_worker):
    """A foreman handed MANAGE_WAREHOUSE personally: he moves stock, but his
    rank is below the stealth switches, so hidden people stay hidden from him."""
    return await make_worker(
        "sub_admin",
        full_name=f"Бригадир {uuid.uuid4().hex[:4]}",
        granted_permissions=["manage_warehouse"],
    )


async def a_hidden_row(db, make_worker) -> tuple[Material, str, str]:
    """A movement a hidden person recorded and another hidden person received."""
    material = await a_material(db)
    recorder = await make_worker(
        "shift_lead", full_name=f"Тінь {uuid.uuid4().hex[:6]}", is_hidden=True
    )
    taker = await make_worker(
        "worker", full_name=f"Невидимий {uuid.uuid4().hex[:6]}", is_hidden=True
    )
    db.add(
        MaterialTransaction(
            material_id=material.id,
            warehouse_id=await default_warehouse_id(db),
            amount=Decimal("-1"),
            tx_type="OUT",
            actor_id=recorder.id,
            actor_name=recorder.full_name,
            counterparty_id=taker.id,
            counterparty_name=taker.full_name,
            comment=f"Видано: {taker.full_name}",
        )
    )
    await db.flush()
    return material, recorder.full_name, taker.full_name


class TestHiddenPeople:
    """Security finding on «Ж-4a»: the ledger named hidden people to every reader.

    Below the stealth gate (`has_supervisor_authority`) a hidden person is
    «приховано» without an id on «Рухи», in the file and as a keeper, and
    naming one on a movement is the 404 a missing id is.
    """

    async def test_a_hidden_counterparty_is_a_missing_one_below_the_gate(
        self, client, db, auth_cookie, make_worker, keeper, below_the_gate
    ):
        material = await a_material(db, "5")
        hidden = await make_worker("worker", is_hidden=True)

        def issue(person_id: int) -> dict:
            return {
                "material_id": material.id,
                "amount": 1,
                "tx_type": "OUT",
                "counterparty_id": person_id,
            }

        refused = await client.post(TX, json=issue(hidden.id), headers=auth_cookie(below_the_gate))
        missing = await client.post(TX, json=issue(987654321), headers=auth_cookie(below_the_gate))
        allowed = await client.post(TX, json=issue(hidden.id), headers=auth_cookie(keeper))

        assert refused.status_code == 404
        assert refused.json() == missing.json()
        assert refused.json()["detail"] == warehouse_service.NO_PERSON
        assert allowed.status_code == 200, allowed.text
        assert await total(db, material.id) == Decimal("4")

    async def test_the_history_masks_hidden_names_below_the_gate(
        self, client, db, auth_cookie, make_worker, keeper
    ):
        material, recorder, taker = await a_hidden_row(db, make_worker)
        foreman = await make_worker("sub_admin")

        def the_row(res) -> dict:
            assert res.status_code == 200, res.text
            [row] = [r for r in res.json()["rows"] if r["material"]["id"] == material.id]
            return row

        masked = the_row(
            await client.get(
                HISTORY, params={"material_id": material.id}, headers=auth_cookie(foreman)
            )
        )
        shown = the_row(
            await client.get(
                HISTORY, params={"material_id": material.id}, headers=auth_cookie(keeper)
            )
        )

        assert masked["actor"] == {"id": None, "name": "приховано"}
        assert masked["counterparty"] == {"id": None, "name": "приховано"}
        assert masked["comment"] == "Видано: приховано"
        assert recorder not in str(masked) and taker not in str(masked)
        assert shown["actor"]["name"] == recorder
        assert shown["counterparty"]["name"] == taker
        assert shown["comment"] == f"Видано: {taker}"

    async def test_the_file_masks_hidden_names_below_the_gate(
        self, client, db, auth_cookie, make_worker, keeper
    ):
        material, recorder, taker = await a_hidden_row(db, make_worker)
        foreman = await make_worker("sub_admin")
        day = today_kyiv().isoformat()

        def the_line(res) -> tuple:
            assert res.status_code == 200, res.text
            [line] = [r for r in sheets(res.content)["Рухи"][3:] if r[3] == material.name]
            return line

        params = {"date_from": day, "date_to": day}
        masked = the_line(await client.get(EXPORT, params=params, headers=auth_cookie(foreman)))
        shown = the_line(await client.get(EXPORT, params=params, headers=auth_cookie(keeper)))

        assert masked[8:11] == ("приховано", "приховано", "Видано: приховано")
        assert shown[8:11] == (recorder, taker, f"Видано: {taker}")

    async def test_a_hidden_keeper_is_masked_and_cannot_be_named_below_the_gate(
        self, client, db, auth_cookie, make_worker, keeper, below_the_gate
    ):
        hidden = await make_worker(
            "worker", full_name=f"Комірник-тінь {uuid.uuid4().hex[:6]}", is_hidden=True
        )
        row = await a_warehouse(db)
        foreman = await make_worker("sub_admin")

        refused = await client.put(
            f"{WAREHOUSES}/{row.id}",
            json={"keeper_worker_id": hidden.id},
            headers=auth_cookie(below_the_gate),
        )
        named = await client.put(
            f"{WAREHOUSES}/{row.id}",
            json={"keeper_worker_id": hidden.id},
            headers=auth_cookie(keeper),
        )

        def the_warehouse(res) -> dict:
            assert res.status_code == 200, res.text
            [view] = [w for w in res.json()["data"] if w["id"] == row.id]
            return view

        masked = the_warehouse(await client.get(WAREHOUSES, headers=auth_cookie(foreman)))
        shown = the_warehouse(await client.get(WAREHOUSES, headers=auth_cookie(keeper)))

        assert refused.status_code == 404
        assert refused.json()["detail"] == warehouse_service.NO_PERSON
        assert named.status_code == 200, named.text
        assert named.json()["data"]["keeper_name"] == hidden.full_name
        assert (masked["keeper_worker_id"], masked["keeper_name"]) == (None, "приховано")
        assert (shown["keeper_worker_id"], shown["keeper_name"]) == (hidden.id, hidden.full_name)

    async def test_the_hidden_keepers_own_id_is_no_oracle_below_the_gate(
        self, client, db, auth_cookie, make_worker, keeper, below_the_gate
    ):
        # Compared before it was resolved, the current hidden keeper's own id
        # was a silent no-op while any other hidden id answered 404.
        current = await make_worker("worker", is_hidden=True)
        other = await make_worker("worker", is_hidden=True)
        row = Warehouse(
            name=f"Склад {uuid.uuid4().hex[:6]}",
            keeper_worker_id=current.id,
            keeper_name=current.full_name,
        )
        db.add(row)
        await db.flush()

        async def name_keeper(person_id: int, who):
            return await client.put(
                f"{WAREHOUSES}/{row.id}",
                json={"keeper_worker_id": person_id},
                headers=auth_cookie(who),
            )

        own = await name_keeper(current.id, below_the_gate)
        another = await name_keeper(other.id, below_the_gate)
        allowed = await name_keeper(current.id, keeper)

        assert (own.status_code, another.status_code) == (404, 404)
        assert own.json() == another.json()
        assert allowed.status_code == 200, allowed.text
        assert allowed.json()["data"]["keeper_worker_id"] == current.id

    async def test_the_picker_lists_nobody_hidden(
        self, client, db, auth_cookie, make_worker, keeper
    ):
        hidden = await make_worker("worker", is_hidden=True)
        seen = await make_worker("worker")

        res = await client.get(PEOPLE, headers=auth_cookie(keeper))

        ids = {p["id"] for p in res.json()["data"]}
        assert seen.id in ids and hidden.id not in ids


# --- the gate ---------------------------------------------------------------------


class TestTheGate:
    async def test_a_total_no_shelf_holds_is_named(self, db):
        drifted = Material(name=f"Дрейф {uuid.uuid4().hex[:6]}", unit="м", current_stock=Decimal(7))
        db.add(drifted)
        await db.flush()

        named = {m for m, *_ in await warehouse_ledger.totals_mismatch(db)}
        assert drifted.id in named

        await shelve(db, drifted)
        named = {m for m, *_ in await warehouse_ledger.totals_mismatch(db)}
        assert drifted.id not in named

    async def test_the_shelf_rows_cascade_with_the_material_only(self, db):
        material = await a_material(db, "2")
        await db.delete(material)
        await db.flush()
        left = await db.scalar(
            select(func.count())
            .select_from(MaterialStock)
            .where(MaterialStock.material_id == material.id)
        )
        assert left == 0


def test_the_pack_column_is_the_short_number_as_a_number(monkeypatch):
    """«З-12»: «Виріб» is 2808, a number cell — what the label says, with no zeros to mangle."""

    def row(serial):
        return {
            "at": None,
            "type_label": "Списання",
            "material": {"name": "Комірка", "unit": "шт"},
            "amount": 1.0,
            "warehouse": {"name": "Склад"},
            "transfer": None,
            "actor": {"name": None},
            "counterparty": None,
            "comment": None,
            "order_id": None,
            "unit_serial": serial,
        }

    monkeypatch.setattr(
        warehouse_service, "shape_ledger", lambda *_a, **_k: [row("0000002808"), row(None)]
    )
    export = warehouse_export.Export(
        start=today_kyiv(),
        end=today_kyiv(),
        at=now_kyiv(),
        scope="усі склади",
        warehouses=[],
        stock=[],
        moves=warehouse_service.LedgerRead(rows=[], legs={}, versions={}),
        sees_hidden=False,
    )

    moves = sheets(warehouse_export.build(export).getvalue())["Рухи"]

    assert moves[2][12] == "Виріб"
    assert moves[3][12] == 2808
    assert moves[4][12] in (None, "")
