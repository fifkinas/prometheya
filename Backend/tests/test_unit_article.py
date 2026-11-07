"""«Змінити виріб»: packs moved to another article by hand («КЯ-14», 30.10.2026).

The owner, 28.10.2026: a group leader and above opens a person's day, picks
the packs scanned under the wrong article and changes it, with a reason. That
day thirteen packs were made under PRO-3S6P-21700-50S-01 instead of 6S3P, and
a programmer put them right by SQL; nothing in the application could. The
change repoints `battery_units.battery_id`, writes one `unit_corrections` row
per pack and one journal line per batch; everything else follows by the read.
"""

import uuid
from dataclasses import replace
from datetime import date, datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import select
from sqlalchemy import text as sa_text
from sqlalchemy.exc import IntegrityError

import services.unit_article as unit_article
from core.serials import mint_serial
from core.timeutils import now_kyiv, start_of_day_kyiv
from database.models import (
    AdminActionLog,
    BatteryConfig,
    BatteryUnit,
    Material,
    MaterialTransaction,
    PaidDay,
    Payout,
    PremiumPaidDay,
    PremiumPayout,
    Printer,
    ProductionOrder,
    ProductionOrderItem,
    StageEvent,
    UnitCorrection,
)
from services import credit_reads, norms_service, premium, production_reads, unit_labels
from services.production_service import CORRECTION_OFF_SECTION
from services.warehouse_ledger import default_warehouse_id
from services.ws_manager import manager

pytestmark = pytest.mark.db

API = "/api/v1/production/units/change-battery"
DAY = date(2026, 10, 28)
REASON = "Працівник обрав не той виріб"


@pytest.fixture(autouse=True)
def quiet_topics(monkeypatch):
    async def swallow(topic: str, reason: str) -> None:
        return None

    monkeypatch.setattr(manager, "notify_topic", swallow)


def at(minute: int, day: date = DAY) -> datetime:
    return start_of_day_kyiv(day) + timedelta(hours=8, minutes=minute)


async def make_card(db, scheme: str, norm_weld: int) -> BatteryConfig:
    card = BatteryConfig(
        name=f"PRO-{scheme}-21700-{uuid.uuid4().hex[:6]}", norm=norm_weld, norm_weld=norm_weld
    )
    db.add(card)
    await db.flush()
    return card


async def make_pack(
    db,
    card: BatteryConfig,
    makers: list[tuple[str, object]],
    stage: str = "welded",
    minute=0,
    **fields,
) -> BatteryUnit:
    """A pack with one work scan per (stage, person), a minute apart, on DAY."""
    n = (await db.execute(sa_text("SELECT nextval('battery_unit_serial_seq')"))).scalar_one()
    unit = BatteryUnit(
        serial=mint_serial(int(n)),
        battery_id=card.id,
        current_stage=stage,
        created_at=at(minute),
        **fields,
    )
    db.add(unit)
    await db.flush()
    for i, (event_stage, person) in enumerate(makers):
        db.add(
            StageEvent(
                unit_id=unit.id,
                stage=event_stage,
                pass_no=1,
                worker_id=person.id if person is not None else None,
                specialization_code=getattr(person, "specialization", None),
                scanned_at=at(minute + i + 1),
                source="station",
            )
        )
    await db.flush()
    return unit


async def battery_of(db, unit_id: int) -> int:
    """The article the row has now -- a column read, past the session's own copy."""
    return (
        await db.execute(select(BatteryUnit.battery_id).where(BatteryUnit.id == unit_id))
    ).scalar_one()


async def change(client, headers, serials, to_id: int, *, preview=False, reason=REASON):
    return await client.post(
        API,
        json={"serials": serials, "to_battery_id": to_id, "reason": reason, "preview": preview},
        headers=headers,
    )


async def journal_lines(db, needle: str) -> list[str]:
    return [
        line
        for (line,) in (
            await db.execute(
                select(AdminActionLog.description).where(
                    AdminActionLog.description.contains(needle)
                )
            )
        ).all()
    ]


@pytest.fixture
async def case(db, make_worker):
    """28.10.2026: thirteen packs welded by one person under 3S6P that were 6S3P."""
    welder = await make_worker(specialization="welder")
    director = await make_worker("super_admin", tg_chat_id=f"64{uuid.uuid4().int % 10**8}")
    wrong = await make_card(db, "3S6P", 13)
    right = await make_card(db, "6S3P", 26)
    packs = [await make_pack(db, wrong, [("welded", welder)], minute=2 * i) for i in range(13)]
    return {"welder": welder, "director": director, "wrong": wrong, "right": right, "packs": packs}


def _wip(board: dict, battery_id: int) -> int:
    return sum(row["welded"] for row in board["wip"] if row["battery_id"] == battery_id)


async def _percents(db, worker_id: int) -> tuple[float | None, float | None]:
    """The board's bar for the person and the person's own day percent, side by side."""
    board = await production_reads.dashboard(db, DAY)
    [row] = [p for p in board["people"] if p["worker_id"] == worker_id]
    own, _ = norms_service.day_percent(await norms_service.worker_norms(db, worker_id, DAY))
    return row["norm"]["percent"], own


async def test_the_28_10_case_moves_thirteen_packs_and_everything_follows_by_the_read(
    client, db, auth_cookie, case
):
    serials = [p.serial for p in case["packs"]]
    before_board = await production_reads.dashboard(db, DAY)
    before = await _percents(db, case["welder"].id)
    assert before[0] == before[1]
    assert _wip(before_board, case["wrong"].id) == 13

    resp = await change(client, auth_cookie(case["director"]), serials, case["right"].id)

    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["changed"] == 13
    assert all(row["ok"] for row in data["rows"])
    units = (
        (await db.execute(select(BatteryUnit).where(BatteryUnit.serial.in_(serials))))
        .scalars()
        .all()
    )
    assert {u.battery_id for u in units} == {case["right"].id}
    records = (
        (
            await db.execute(
                select(UnitCorrection).where(UnitCorrection.unit_id.in_([u.id for u in units]))
            )
        )
        .scalars()
        .all()
    )
    assert len(records) == 13
    assert {(r.from_battery_name, r.to_battery_name) for r in records} == {
        (case["wrong"].name, case["right"].name)
    }
    assert {r.reason for r in records} == {REASON}
    assert {r.corrected_by_name for r in records} == {case["director"].full_name}
    [line] = await journal_lines(db, "Змінено виріб 13 шт")
    assert f"з «{case['wrong'].name}» на «{case['right'].name}»" in line
    assert line.endswith(f"причина: {REASON}")
    assert "…" in line  # five serials named, then the ellipsis

    after_board = await production_reads.dashboard(db, DAY)
    assert _wip(after_board, case["wrong"].id) == 0
    assert _wip(after_board, case["right"].id) == 13
    after = await _percents(db, case["welder"].id)
    # «КЯ-6»'s day percent and the board agree on both sides of the change,
    # and the change moved them: 13 of 13 → 13 of 26.
    assert after[0] == after[1]
    assert (before[0], after[0]) == (100, 50)


async def test_the_preview_answers_every_pack_and_writes_nothing(client, db, auth_cookie, case):
    serials = [p.serial for p in case["packs"][:3]]

    resp = await change(
        client, auth_cookie(case["director"]), serials, case["right"].id, preview=True
    )

    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["preview"] is True
    assert data["changed"] == 0
    assert [row["serial"] for row in data["rows"]] == serials
    assert all(row["ok"] and row["detail"] is None for row in data["rows"])
    assert {await battery_of(db, x.id) for x in case["packs"]} == {case["wrong"].id}
    assert (await db.execute(select(UnitCorrection))).first() is None
    assert await journal_lines(db, "Змінено виріб") == []


async def premium_paid(db, worker, day: date) -> date:
    """A live premium receipt settling `day` («ПР-1»), paid that evening; its date."""
    paid_at = start_of_day_kyiv(day) + timedelta(hours=19)
    payout = PremiumPayout(
        worker_id=worker.id,
        date_from=day,
        date_to=day,
        base_amount=Decimal(100),
        coefficient=Decimal("1.30"),
        amount=Decimal(130),
        percent=Decimal("110.0"),
        days_count=1,
        paid_at=paid_at,
    )
    db.add(payout)
    await db.flush()
    db.add(
        PremiumPaidDay(
            payout_id=payout.id,
            worker_id=worker.id,
            day=day,
            hours=Decimal(8),
            rate_amount=Decimal(150),
            delta_amount=Decimal(100),
        )
    )
    await db.flush()
    return day


async def test_a_premium_paid_day_refuses_the_change_of_its_pack(
    client, db, auth_cookie, make_worker, case
):
    tester = await make_worker()
    pack = await make_pack(
        db, case["wrong"], [("welded", case["welder"]), ("tested_ok", tester)], "ready", 40
    )
    receipt = await premium_paid(db, tester, DAY)

    resp = await change(client, auth_cookie(case["director"]), [pack.serial], case["right"].id)

    # The only pack refused: nothing changed, and the reason is the premium's.
    assert resp.status_code == 409, resp.text
    assert resp.json()["detail"].endswith(premium.paid_day_refusal(DAY, receipt, tester.full_name))
    assert await battery_of(db, pack.id) == case["wrong"].id


async def test_each_refusal_refuses_its_own_pack_and_the_rest_are_changed(
    client, db, auth_cookie, make_worker, case
):
    welder, wrong, right = case["welder"], case["wrong"], case["right"]
    ok_pack = case["packs"][0]
    # (1) a day of the pack already paid -- the tester's, not the welder's.
    tester = await make_worker()
    paid = await make_pack(db, wrong, [("welded", welder), ("tested_ok", tester)], "ready", 40)
    payout = Payout(worker_id=tester.id, worker_name=tester.full_name, total_amount=Decimal("1"))
    db.add(payout)
    await db.flush()
    db.add(
        PaidDay(
            payout_id=payout.id,
            worker_id=tester.id,
            work_date=DAY,
            hours=Decimal("8"),
            amount=Decimal("1"),
        )
    )
    # (2) in an order with no line for the new article.
    other = await make_card(db, "4S2P", 4)
    order = ProductionOrder(customer="ТОВ «Дніпро»", status="placed")
    db.add(order)
    await db.flush()
    db.add(ProductionOrderItem(order_id=order.id, battery_id=wrong.id, quantity=5))
    db.add(ProductionOrderItem(order_id=order.id, battery_id=other.id, quantity=5, position=1))
    ordered = await make_pack(db, wrong, [("welded", welder)], minute=50)
    ordered.order_id = order.id
    # (3) its components written off the shelf under the old article.
    spent = await make_pack(db, wrong, [("welded", welder)], minute=60)
    material = Material(name=f"Стрічка {uuid.uuid4().hex[:6]}", unit="м", current_stock=10)
    db.add(material)
    await db.flush()
    db.add(
        MaterialTransaction(
            material_id=material.id,
            warehouse_id=await default_warehouse_id(db),
            amount=Decimal("-1"),
            tx_type="AUTO_SPEND",
            unit_id=spent.id,
            actor_name="Система",
        )
    )
    # (4) a binned label, and a pack of a shipped order.
    binned = await make_pack(
        db, wrong, [], "discarded", 70, discarded_at=at(71), discarded_by_name="Іваненко"
    )
    shipped_order = ProductionOrder(
        customer="ТОВ «Дніпро»", status="shipped", shipped_at=at(90), shipped_by_name="Партнер"
    )
    db.add(shipped_order)
    await db.flush()
    db.add(ProductionOrderItem(order_id=shipped_order.id, battery_id=right.id, quantity=1))
    shipped = await make_pack(db, wrong, [("welded", welder)], minute=80)
    shipped.order_id = shipped_order.id
    # (5) already the article it is being moved to.
    same = await make_pack(db, right, [("welded", welder)], minute=100)
    # (6) a pack with a test verdict may move.
    tested = await make_pack(db, wrong, [("welded", welder), ("tested_ok", None)], "ready", 110)
    await db.flush()

    serials = [p.serial for p in (ok_pack, paid, ordered, spent, binned, shipped, same, tested)]
    resp = await change(client, auth_cookie(case["director"]), serials, right.id)

    assert resp.status_code == 200, resp.text
    verdicts = {row["serial"]: row["detail"] for row in resp.json()["data"]["rows"]}
    assert verdicts[ok_pack.serial] is None
    assert verdicts[tested.serial] is None
    assert verdicts[paid.serial] == unit_article.UNIT_CHANGE_PAID_DAY.format(
        day=f"{DAY:%d.%m.%Y}", name=tester.full_name
    )
    assert verdicts[ordered.serial] == unit_article.UNIT_CHANGE_ORDER.format(
        n=order.id, names=f"{wrong.name}, {other.name}"
    )
    assert verdicts[spent.serial] == unit_article.UNIT_CHANGE_WRITTEN_OFF
    assert verdicts[binned.serial] == unit_article.UNIT_CHANGE_DISCARDED.format(
        date=f"{DAY:%d.%m.%Y}"
    )
    assert verdicts[shipped.serial] == unit_article.UNIT_CHANGE_SHIPPED.format(n=shipped_order.id)
    assert verdicts[same.serial] == unit_article.UNIT_CHANGE_SAME
    assert resp.json()["data"]["changed"] == 2

    for pack in (paid, ordered, spent, binned, shipped):
        assert await battery_of(db, pack.id) == wrong.id
    for pack in (ok_pack, tested):
        assert await battery_of(db, pack.id) == right.id
    [line] = await journal_lines(db, "Змінено виріб 2 шт")
    assert ok_pack.serial in line and tested.serial in line


async def test_nobody_changes_a_pack_he_made_himself(client, db, auth_cookie, make_worker):
    senior = await make_worker("senior", specialization="senior_welder")
    wrong = await make_card(db, "3S6P", 13)
    right = await make_card(db, "6S3P", 26)
    pack = await make_pack(db, wrong, [("welded", senior)])

    resp = await change(client, auth_cookie(senior), [pack.serial], right.id)

    assert resp.status_code == 409
    assert resp.json()["detail"] == unit_article.UNIT_CHANGE_NONE_PASSED.format(
        first=unit_article.UNIT_CHANGE_SELF
    )
    assert await battery_of(db, pack.id) == wrong.id


async def test_a_senior_changes_his_trades_packs_and_not_another_trades(
    client, db, auth_cookie, make_worker
):
    senior = await make_worker("senior", specialization="senior_welder")
    welder = await make_worker(specialization="welder")
    solderer = await make_worker(specialization="solderer")
    wrong = await make_card(db, "3S6P", 13)
    right = await make_card(db, "6S3P", 26)
    his = await make_pack(db, wrong, [("welded", welder)])
    theirs = await make_pack(db, wrong, [("welded", welder), ("soldered", solderer)], "soldered")

    resp = await change(client, auth_cookie(senior), [his.serial, theirs.serial], right.id)

    assert resp.status_code == 200, resp.text
    verdicts = {row["serial"]: row["detail"] for row in resp.json()["data"]["rows"]}
    assert verdicts[his.serial] is None
    assert verdicts[theirs.serial] == CORRECTION_OFF_SECTION.format(name=solderer.full_name)
    assert await battery_of(db, theirs.id) == wrong.id


async def test_a_change_made_meanwhile_loses_in_the_where(
    client, db, auth_cookie, case, monkeypatch
):
    """The article read is re-tested in the UPDATE: a concurrent move is listed, not recorded."""
    first, second = case["packs"][:2]
    third = await make_card(db, "7S1P", 7)
    real = unit_article._refusal

    async def meanwhile(session, ctx, unit):
        verdict = await real(session, ctx, unit)
        if unit.id == second.id:
            # Somebody else's change lands between this read and the write.
            await session.execute(
                sa_text("UPDATE battery_units SET battery_id = :b WHERE id = :id"),
                {"b": third.id, "id": second.id},
            )
        return verdict

    monkeypatch.setattr(unit_article, "_refusal", meanwhile)
    resp = await change(
        client, auth_cookie(case["director"]), [first.serial, second.serial], case["right"].id
    )

    assert resp.status_code == 200, resp.text
    verdicts = {row["serial"]: row["detail"] for row in resp.json()["data"]["rows"]}
    assert verdicts == {first.serial: None, second.serial: unit_article.UNIT_CHANGE_RACED}
    assert await battery_of(db, second.id) == third.id
    assert (
        await db.execute(select(UnitCorrection).where(UnitCorrection.unit_id == second.id))
    ).first() is None


async def test_the_whole_request_is_refused_for_a_bad_reason_or_card(client, db, auth_cookie, case):
    headers = auth_cookie(case["director"])
    serial = case["packs"][0].serial

    short = await change(client, headers, [serial], case["right"].id, reason=" ой ")
    assert short.status_code == 422
    assert short.json()["detail"] == unit_article.UNIT_CHANGE_REASON_SHORT
    case["right"].is_active = False
    await db.flush()
    inactive = await change(client, headers, [serial], case["right"].id)
    assert inactive.status_code == 409
    nothing = await change(client, headers, [], case["right"].id)
    assert nothing.status_code == 422
    assert nothing.json()["detail"] == unit_article.UNIT_CHANGE_NOTHING


async def test_a_worker_without_the_right_meets_the_door(client, db, auth_cookie, case):
    resp = await change(client, auth_cookie(case["welder"]), [case["packs"][0].serial], 1)
    assert resp.status_code == 403
    options = await client.get(f"{API}/options", headers=auth_cookie(case["welder"]))
    assert options.status_code == 403


async def test_the_options_mark_the_plant_current_card(client, db, auth_cookie, case):
    from services.production_service import ensure_settings

    settings = await ensure_settings(db)
    settings.current_battery_id = case["right"].id
    await db.flush()

    resp = await client.get(f"{API}/options", headers=auth_cookie(case["director"]))

    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["current_battery_id"] == case["right"].id
    assert case["right"].id in {card["id"] for card in data["batteries"]}
    assert data["reasons"] == list(unit_article.UNIT_CHANGE_REASONS)


async def test_the_reprint_queues_the_labels_under_the_new_name(
    client, db, auth_cookie, case, monkeypatch
):
    packs = case["packs"][:2]
    queued: list[tuple[list[str], str, date]] = []

    async def fake_queue(session, serials, battery, made_on, printer=None):
        queued.append((list(serials), battery.name, made_on))
        return unit_labels.LabelRun(
            printer_code="batteries",
            printer_label="Батареї",
            printed=None,
            unprinted=[],
            detail=None,
        )

    monkeypatch.setattr(unit_labels, "queue_unit_labels", fake_queue)
    headers = auth_cookie(case["director"])
    serials = [p.serial for p in packs]
    changed = await change(client, headers, serials, case["right"].id)
    assert changed.status_code == 200, changed.text
    # The packs' first table has no printer of its own: the plant's machine.
    assert changed.json()["data"]["default_printer_id"] is None

    resp = await client.post(
        f"{API}/labels", json={"serials": serials, "printer_id": None}, headers=headers
    )

    assert resp.status_code == 200, resp.text
    assert resp.json()["data"]["printer_label"] == "Батареї"
    assert queued == [(serials, case["right"].name, DAY)]
    reprints = (
        (
            await db.execute(
                select(StageEvent).where(
                    StageEvent.unit_id.in_([p.id for p in packs]), StageEvent.stage == "reprint"
                )
            )
        )
        .scalars()
        .all()
    )
    assert len(reprints) == 2
    assert {(e.worker_id, e.source, e.workplace_id) for e in reprints} == {(None, "manual", None)}
    [line] = await journal_lines(db, "Передруковано етикетки після зміни виробу")
    assert f"«{case['right'].name}»" in line


async def test_the_timeline_lists_the_change(client, db, auth_cookie, case):
    pack = case["packs"][0]
    resp = await change(client, auth_cookie(case["director"]), [pack.serial], case["right"].id)
    assert resp.status_code == 200, resp.text

    timeline = await production_reads.unit_timeline(db, pack.serial)

    assert timeline["unit"]["battery_id"] == case["right"].id
    [row] = timeline["article_changes"]
    assert (row["from_battery_name"], row["to_battery_name"], row["reason"]) == (
        case["wrong"].name,
        case["right"].name,
        REASON,
    )
    assert row["corrected_by_name"] == case["director"].full_name


async def test_the_schema_wants_a_reason(db, case):
    db.add(
        UnitCorrection(
            unit_id=case["packs"][0].id,
            from_battery_name="A",
            to_battery_name="B",
            reason="  ой  ",
            corrected_at=now_kyiv(),
            corrected_by_name="Тест",
        )
    )
    with pytest.raises(IntegrityError, match="ck_unit_corrections_reason"):
        await db.flush()


# The review of 31.10.2026: the reach fails closed, the reprint takes the same gate.


async def test_a_pack_nobody_is_named_on_is_refused_to_a_trade_reach(
    client, db, auth_cookie, make_worker
):
    senior = await make_worker("senior", specialization="senior_welder")
    wrong = await make_card(db, "3S6P", 13)
    right = await make_card(db, "6S3P", 26)
    nobodys = await make_pack(db, wrong, [("welded", None)])

    resp = await change(client, auth_cookie(senior), [nobodys.serial], right.id)

    assert resp.status_code == 409
    assert resp.json()["detail"] == unit_article.UNIT_CHANGE_NONE_PASSED.format(
        first=unit_article.UNIT_CHANGE_NO_MAKER
    )
    assert await battery_of(db, nobodys.id) == wrong.id


async def test_a_pack_nobody_is_named_on_is_changed_by_a_plant_reach(client, db, auth_cookie, case):
    nobodys = await make_pack(db, case["wrong"], [("welded", None)], minute=90)

    resp = await change(client, auth_cookie(case["director"]), [nobodys.serial], case["right"].id)

    assert resp.status_code == 200, resp.text
    assert resp.json()["data"]["changed"] == 1
    assert await battery_of(db, nobodys.id) == case["right"].id


async def test_a_maker_whose_card_cannot_be_read_counts_as_nobody(
    client, db, auth_cookie, make_worker, monkeypatch
):
    senior = await make_worker("senior", specialization="senior_welder")
    welder = await make_worker(specialization="welder")
    wrong = await make_card(db, "3S6P", 13)
    right = await make_card(db, "6S3P", 26)
    pack = await make_pack(db, wrong, [("welded", welder)])
    real = credit_reads.unit_history

    async def with_a_lost_maker(session, unit_id):
        history = await real(session, unit_id)
        # A worker id no card answers: the key would SET NULL, a stale read would not.
        return [replace(e, worker_id=10**9) if e.worker_id == welder.id else e for e in history]

    monkeypatch.setattr(credit_reads, "unit_history", with_a_lost_maker)

    resp = await change(client, auth_cookie(senior), [pack.serial], right.id, preview=True)

    assert resp.status_code == 200, resp.text
    assert resp.json()["data"]["rows"][0]["detail"] == unit_article.UNIT_CHANGE_NO_MAKER


@pytest.fixture
def fake_labels(monkeypatch):
    queued: list[list[str]] = []

    async def fake_queue(session, serials, battery, made_on, printer=None):
        queued.append(list(serials))
        return unit_labels.LabelRun(
            printer_code="batteries",
            printer_label="Батареї",
            printed=None,
            unprinted=[],
            detail=None,
        )

    monkeypatch.setattr(unit_labels, "queue_unit_labels", fake_queue)
    return queued


async def reprint(client, headers, serials, printer_id=None):
    return await client.post(
        f"{API}/labels", json={"serials": serials, "printer_id": printer_id}, headers=headers
    )


async def test_the_reprint_refuses_a_pack_nobody_changed(
    client, db, auth_cookie, case, fake_labels
):
    pack = case["packs"][0]

    resp = await reprint(client, auth_cookie(case["director"]), [pack.serial])

    assert resp.status_code == 409
    assert resp.json()["detail"] == unit_article.REPRINT_NOT_CHANGED.format(serial=pack.serial)
    assert fake_labels == []


async def test_the_reprint_refuses_a_change_another_person_made(
    client, db, auth_cookie, case, make_worker, fake_labels
):
    pack = case["packs"][0]
    changed = await change(client, auth_cookie(case["director"]), [pack.serial], case["right"].id)
    assert changed.status_code == 200, changed.text
    other = await make_worker("super_admin", tg_chat_id=f"65{uuid.uuid4().int % 10**8}")

    resp = await reprint(client, auth_cookie(other), [pack.serial])

    assert resp.status_code == 409
    assert resp.json()["detail"] == unit_article.REPRINT_NOT_YOURS.format(serial=pack.serial)
    assert fake_labels == []


async def test_the_reprint_refuses_a_printer_switched_off(
    client, db, auth_cookie, case, fake_labels
):
    pack = case["packs"][0]
    headers = auth_cookie(case["director"])
    changed = await change(client, headers, [pack.serial], case["right"].id)
    assert changed.status_code == 200, changed.text
    off = Printer(
        code="kya14_off",
        label_uk="Вимкнений",
        usb_serial="KYA14OFF",
        device_fallback="MOCK",
        width_mm=58,
        height_mm=40,
        gap_mm=3,
        darkness=12,
        speed=4,
        is_active=False,
    )
    db.add(off)
    await db.flush()

    resp = await reprint(client, headers, [pack.serial], off.id)

    assert resp.status_code == 409
    assert resp.json()["detail"] == unit_article.REPRINT_PRINTER_INACTIVE.format(label="Вимкнений")
    assert fake_labels == []


async def test_the_reprint_refuses_a_pack_out_of_the_actors_reach(
    client, db, auth_cookie, case, make_worker, fake_labels
):
    # A senior's own change, and then the pack is found to carry a solderer's
    # step too: the reprint asks the reach again, as the change did.
    senior = await make_worker("senior", specialization="senior_welder")
    solderer = await make_worker(specialization="solderer")
    pack = case["packs"][0]
    changed = await change(client, auth_cookie(senior), [pack.serial], case["right"].id)
    assert changed.status_code == 200, changed.text
    db.add(
        StageEvent(
            unit_id=pack.id,
            stage="soldered",
            pass_no=1,
            worker_id=solderer.id,
            specialization_code="solderer",
            scanned_at=at(200),
            source="station",
        )
    )
    await db.flush()

    resp = await reprint(client, auth_cookie(senior), [pack.serial])

    assert resp.status_code == 409
    assert resp.json()["detail"] == unit_article.REPRINT_REFUSED.format(
        serial=pack.serial,
        detail=CORRECTION_OFF_SECTION.format(name=solderer.full_name),
    )
    assert fake_labels == []
