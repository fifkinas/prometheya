"""A senior's production reads are his reach («КЯ-16», P-4 ★ b, 30.10.2026).

What the TV leaderboard shows -- names and counts -- stays the floor's; the
board's people, «За період», the balance column, the charts' named series,
the refusals and the names on a pack's timeline are narrowed to
`production_reads.person_scope`: his trade and its trainees for a senior, the
plant for a LEAD_EVERYONE holder. The plant-wide figures (the refusal total,
the per-table totals, the flow) stay the plant's for both.
"""

import io
import uuid
from datetime import timedelta

import openpyxl
import pytest
from sqlalchemy import select
from sqlalchemy import text as sa_text

from api.routers.production_reads import REFUSALS_OUTSIDE_SCOPE
from core.serials import mint_serial
from core.stealth import HIDDEN_NAME
from core.timeutils import now_kyiv, start_of_day_kyiv, today_kyiv
from database.models import (
    BatteryConfig,
    BatteryUnit,
    ProductionOrder,
    ScanRefusal,
    Specialization,
    StageEvent,
    StageEventCorrection,
    Workplace,
)
from services import order_reads, production_reads

pytestmark = pytest.mark.db

API = "/api/v1/production"
WELDING = "Зварювання"


def _at(seconds: int):
    return start_of_day_kyiv(today_kyiv()) + timedelta(minutes=1, seconds=seconds)


@pytest.fixture
async def floor(db, make_worker):
    """A senior welder, his welder and trainee, a solderer of another trade, the readers."""
    trainee_post = Specialization(
        code=f"trainee_weld_{uuid.uuid4().hex[:6]}",
        label_uk="Стажер-зварник",
        display_order=901,
        is_trainee=True,
        trainee_next_posts=["welder"],
    )
    db.add(trainee_post)
    await db.flush()
    senior = await make_worker(
        "senior", specialization="senior_welder", full_name="Старший Зварник"
    )
    welder = await make_worker(specialization="welder", full_name="Зварник Андрій")
    trainee = await make_worker(specialization=trainee_post.code, full_name="Стажер Богдан")
    solderer = await make_worker(specialization="solderer", full_name="Паяльник Василь")
    lead = await make_worker("shift_lead", tg_chat_id="7160101")
    card = BatteryConfig(name=f"PRO-SC-{uuid.uuid4().hex[:8]}", norm=2, norm_weld=2)
    table = Workplace(code=f"sc_{uuid.uuid4().hex[:10]}", station_kind="welding", label_uk="Стіл С")
    db.add_all([card, table])
    await db.flush()

    units = []
    for _ in range(3):
        n = (await db.execute(sa_text("SELECT nextval('battery_unit_serial_seq')"))).scalar_one()
        unit = BatteryUnit(
            serial=mint_serial(int(n)),
            battery_id=card.id,
            current_stage="soldered",
            created_at=_at(0),
        )
        db.add(unit)
        units.append(unit)
    await db.flush()

    def scan(unit, stage, worker, second, **extra):
        db.add(
            StageEvent(
                unit_id=unit.id,
                stage=stage,
                pass_no=1,
                worker_id=worker.id,
                specialization_code=worker.specialization,
                workplace_id=table.id,
                scanned_at=_at(second),
                source="station",
                **extra,
            )
        )

    scan(units[0], "welded", welder, 10)
    scan(units[0], "soldered", solderer, 20)
    scan(units[1], "welded", trainee, 30)
    scan(units[1], "soldered", solderer, 40)
    scan(units[2], "welded", welder, 50)
    scan(units[2], "tested_defect", lead, 60, defect_reason="Обрив", defect_stage=WELDING)
    for who in (welder, trainee, solderer, solderer):
        db.add(
            ScanRefusal(
                at=now_kyiv(),
                workplace_id=table.id,
                workplace_code=table.code,
                worker_id=who.id,
                worker_name=who.full_name,
                route="scan",
                reason="stage",
                detail="Речення станції",
                source="station",
            )
        )
    # A refusal at a free table names nobody: everybody reads it.
    db.add(
        ScanRefusal(
            at=now_kyiv(),
            workplace_id=table.id,
            workplace_code=table.code,
            route="scan",
            reason="stage",
            detail="Речення станції",
            source="station",
        )
    )
    await db.flush()
    weld = (
        await db.execute(
            select(StageEvent).where(
                StageEvent.unit_id == units[0].id, StageEvent.stage == "welded"
            )
        )
    ).scalar_one()
    db.add(
        StageEventCorrection(
            event_id=weld.id,
            from_worker_id=solderer.id,
            from_worker_name=solderer.full_name,
            to_worker_id=welder.id,
            to_worker_name=welder.full_name,
            reason="Зварював він, а не паяльник",
            corrected_by_id=lead.id,
            corrected_by_name=lead.full_name,
        )
    )
    await db.commit()
    return {
        "senior": senior,
        "welder": welder,
        "trainee": trainee,
        "solderer": solderer,
        "lead": lead,
        "table": table,
        "units": units,
    }


async def _get(client, auth_cookie, who, path, **params):
    resp = await client.get(f"{API}{path}", params=params, headers=auth_cookie(who))
    assert resp.status_code == 200, resp.text
    return resp


async def test_the_scope_is_his_trade_its_trainees_and_himself(db, floor):
    scope = await production_reads.person_scope(db, floor["senior"])

    assert scope is not None
    assert {floor["senior"].id, floor["welder"].id, floor["trainee"].id} <= scope
    assert floor["solderer"].id not in scope
    assert await production_reads.person_scope(db, floor["lead"]) is None


async def test_the_board_people_are_his_trade_and_the_lead_reads_everybody(
    client, auth_cookie, floor
):
    day = today_kyiv().isoformat()
    mine = (await _get(client, auth_cookie, floor["senior"], "/dashboard", date=day)).json()
    all_ = (await _get(client, auth_cookie, floor["lead"], "/dashboard", date=day)).json()

    ids = {p["worker_id"] for p in mine["data"]["people"]}
    assert floor["welder"].id in ids and floor["trainee"].id in ids
    assert floor["solderer"].id not in ids
    every = {p["worker_id"] for p in all_["data"]["people"]}
    assert {floor["welder"].id, floor["trainee"].id, floor["solderer"].id} <= every
    # The plant's figures beside the people are the same for both readers.
    for key in ("wip", "ready_today", "unattributed", "defects_unattributed"):
        assert mine["data"][key] == all_["data"][key]


async def test_the_period_table_and_its_workbook_are_his_people(client, auth_cookie, floor):
    day = today_kyiv().isoformat()
    rows = (
        await _get(client, auth_cookie, floor["senior"], "/people/productivity", start=day, end=day)
    ).json()["data"]
    sheet = await _get(
        client,
        auth_cookie,
        floor["senior"],
        "/people/productivity",
        start=day,
        end=day,
        format="xlsx",
    )
    lead_rows = (
        await _get(client, auth_cookie, floor["lead"], "/people/productivity", start=day, end=day)
    ).json()["data"]

    assert floor["solderer"].id not in {r["worker_id"] for r in rows}
    assert floor["welder"].id in {r["worker_id"] for r in rows}
    names = {
        c.value
        for line in openpyxl.load_workbook(io.BytesIO(sheet.content)).active.iter_rows(min_row=2)
        for c in line[:1]
    }
    assert "Паяльник Василь" not in names and "Зварник Андрій" in names
    assert floor["solderer"].id in {r["worker_id"] for r in lead_rows}


async def test_the_balance_column_is_his_people(client, auth_cookie, floor):
    day = today_kyiv().isoformat()
    mine = (
        await _get(client, auth_cookie, floor["senior"], "/people/norm-balance", date=day)
    ).json()["data"]["people"]

    assert floor["solderer"].id not in {p["worker_id"] for p in mine}


async def test_the_charts_name_his_people_and_count_the_plant(client, auth_cookie, floor):
    day = today_kyiv().isoformat()
    mine = (await _get(client, auth_cookie, floor["senior"], "/charts", start=day, end=day)).json()[
        "data"
    ]
    all_ = (await _get(client, auth_cookie, floor["lead"], "/charts", start=day, end=day)).json()[
        "data"
    ]

    named = {p["worker_id"] for p in mine["norm_by_person_by_day"]}
    assert floor["welder"].id in named and floor["solderer"].id not in named
    assert floor["solderer"].id in {p["worker_id"] for p in all_["norm_by_person_by_day"]}
    assert all(p["top"] for p in mine["norm_by_person_by_day"])
    assert {p["worker_id"] for p in mine["defects_by_producer"]["people"]} <= {
        floor["welder"].id,
        floor["trainee"].id,
    }
    assert mine["output_by_day"] == all_["output_by_day"]
    assert mine["defects_by_reason"] == all_["defects_by_reason"]


async def test_the_refusals_are_his_people_and_the_totals_the_plant(client, auth_cookie, floor):
    day = today_kyiv().isoformat()
    params = {"start": day, "end": day, "workplace_id": floor["table"].id}
    mine = (await _get(client, auth_cookie, floor["senior"], "/refusals", **params)).json()["data"]
    all_ = (await _get(client, auth_cookie, floor["lead"], "/refusals", **params)).json()["data"]

    people = {r["worker_id"] for r in mine["rows"]}
    assert people == {floor["welder"].id, floor["trainee"].id, None}
    assert floor["solderer"].id not in {p["worker_id"] for p in mine["by_person"]}
    assert "Паяльник" not in str(mine["rows"]) and "Паяльник" not in str(mine["by_person"])
    assert (mine["total"], mine["rows_total"]) == (5, 3)
    assert mine["by_table"] == all_["by_table"]
    assert (all_["total"], all_["rows_total"], len(all_["rows"])) == (5, 5, 5)
    assert floor["solderer"].id in {r["worker_id"] for r in all_["rows"]}


async def test_the_refusals_workbook_holds_his_rows_only(client, auth_cookie, floor):
    day = today_kyiv().isoformat()
    sheet = await _get(
        client,
        auth_cookie,
        floor["senior"],
        "/refusals.xlsx",
        start=day,
        end=day,
        workplace_id=floor["table"].id,
    )

    book = openpyxl.load_workbook(io.BytesIO(sheet.content))["Відмови сканування"]
    people = sorted(str(book.cell(row=r, column=3).value) for r in range(2, book.max_row + 1))
    assert len(people) == 3
    assert "Паяльник Василь" not in people
    assert {"Зварник Андрій", "Стажер Богдан"} <= set(people)


async def test_one_persons_refusals_outside_his_people_are_refused_in_ukrainian(
    client, auth_cookie, floor
):
    day = today_kyiv().isoformat()
    headers = auth_cookie(floor["senior"])

    outside = await client.get(
        f"{API}/refusals",
        params={"start": day, "end": day, "worker_id": floor["solderer"].id},
        headers=headers,
    )
    sheet = await client.get(
        f"{API}/refusals.xlsx",
        params={"start": day, "end": day, "worker_id": floor["solderer"].id},
        headers=headers,
    )
    inside = await client.get(
        f"{API}/refusals",
        params={"start": day, "end": day, "worker_id": floor["trainee"].id},
        headers=headers,
    )
    lead = await client.get(
        f"{API}/refusals",
        params={"start": day, "end": day, "worker_id": floor["solderer"].id},
        headers=auth_cookie(floor["lead"]),
    )

    assert outside.status_code == 403
    assert outside.json()["detail"] == REFUSALS_OUTSIDE_SCOPE
    assert sheet.status_code == 403
    assert inside.status_code == 200, inside.text
    assert [r["worker_id"] for r in inside.json()["data"]["rows"]] == [floor["trainee"].id]
    assert lead.status_code == 200, lead.text


async def test_the_timeline_keeps_every_step_and_names_another_trade_other_section(
    client, auth_cookie, floor
):
    serial = floor["units"][0].serial
    mine = (await _get(client, auth_cookie, floor["senior"], f"/units/{serial}/timeline")).json()
    all_ = (await _get(client, auth_cookie, floor["lead"], f"/units/{serial}/timeline")).json()

    weld, solder = mine["data"]["events"]
    assert (weld["worker_id"], weld["worker_name"]) == (floor["welder"].id, "Зварник Андрій")
    assert (solder["worker_id"], solder["worker_name"]) == (None, production_reads.OTHER_SECTION)
    [correction] = weld["corrections"]
    assert correction["from_worker_name"] == production_reads.OTHER_SECTION
    assert correction["to_worker_name"] == "Зварник Андрій"
    names = {e["worker_name"] for e in all_["data"]["events"]}
    assert names == {"Зварник Андрій", "Паяльник Василь"}


async def test_the_stealth_mask_stays_above_the_scope(client, db, auth_cookie, floor):
    floor["trainee"].is_hidden = True
    await db.commit()
    day = today_kyiv().isoformat()

    mine = (
        await _get(
            client,
            auth_cookie,
            floor["senior"],
            "/refusals",
            start=day,
            end=day,
            workplace_id=floor["table"].id,
        )
    ).json()["data"]

    assert floor["trainee"].id not in {r["worker_id"] for r in mine["rows"]}
    assert HIDDEN_NAME in {r["worker_name"] for r in mine["rows"]}
    assert "Стажер" not in str(mine)


async def test_the_tv_leaderboard_is_unchanged(client, floor):
    resp = await client.get("/api/v1/public/leaderboard")

    assert resp.status_code == 200, resp.text


# --------------------------------------------------------------------------
# Free text: a correction's reason and a refusal's sentence name people too
# --------------------------------------------------------------------------


async def _name_in_reason(db, floor) -> None:
    correction = (await db.execute(select(StageEventCorrection))).scalars().all()
    for row in correction:
        if row.to_worker_id == floor["welder"].id:
            row.reason = f"з {floor['solderer'].full_name} на {floor['welder'].full_name}"
    await db.commit()


async def test_a_reason_naming_another_trade_reads_other_section(client, db, auth_cookie, floor):
    await _name_in_reason(db, floor)
    serial = floor["units"][0].serial

    mine = (await _get(client, auth_cookie, floor["senior"], f"/units/{serial}/timeline")).json()
    lead = (await _get(client, auth_cookie, floor["lead"], f"/units/{serial}/timeline")).json()

    [correction] = mine["data"]["events"][0]["corrections"]
    assert correction["reason"] == f"з {production_reads.OTHER_SECTION} на Зварник Андрій"
    [shown] = lead["data"]["events"][0]["corrections"]
    assert shown["reason"] == "з Паяльник Василь на Зварник Андрій"


async def test_a_station_sentence_naming_another_trade_reads_other_section(
    client, db, auth_cookie, floor
):
    sentence = "Цей пакет зібрали 30.10 о 10:14, {name}."
    row = (
        await db.execute(select(ScanRefusal).where(ScanRefusal.worker_id == floor["welder"].id))
    ).scalar_one()
    row.detail = sentence.format(name=floor["solderer"].full_name)
    await db.commit()
    day = today_kyiv().isoformat()
    params = {"start": day, "end": day, "workplace_id": floor["table"].id}

    mine = (await _get(client, auth_cookie, floor["senior"], "/refusals", **params)).json()
    sheet = await _get(client, auth_cookie, floor["senior"], "/refusals.xlsx", **params)
    lead = (await _get(client, auth_cookie, floor["lead"], "/refusals", **params)).json()

    [own] = [r for r in mine["data"]["rows"] if r["worker_id"] == floor["welder"].id]
    assert own["detail"] == sentence.format(name=production_reads.OTHER_SECTION)
    cells = [
        str(c.value)
        for line in openpyxl.load_workbook(io.BytesIO(sheet.content))[
            "Відмови сканування"
        ].iter_rows()
        for c in line
    ]
    assert not any("Паяльник" in cell for cell in cells)
    assert sentence.format(name=production_reads.OTHER_SECTION) in cells
    assert sentence.format(name="Паяльник Василь") in {r["detail"] for r in lead["data"]["rows"]}


async def test_a_hidden_person_in_a_reason_reads_hidden_not_other_section(
    client, db, auth_cookie, floor
):
    floor["solderer"].is_hidden = True
    await _name_in_reason(db, floor)
    serial = floor["units"][0].serial

    mine = (await _get(client, auth_cookie, floor["senior"], f"/units/{serial}/timeline")).json()

    [correction] = mine["data"]["events"][0]["corrections"]
    assert correction["reason"] == f"з {HIDDEN_NAME} на Зварник Андрій"


async def test_the_defect_shelf_names_another_trades_maker_other_section(
    client, db, auth_cookie, floor
):
    unit = floor["units"][1]
    unit.current_stage = "defect"
    unit.rework_pass = 1
    unit.defect_stage = "Паяння"
    db.add(
        StageEvent(
            unit_id=unit.id,
            stage="tested_defect",
            pass_no=1,
            worker_id=floor["welder"].id,
            workplace_id=floor["table"].id,
            scanned_at=_at(70),
            source="station",
            defect_reason="Обрив",
            defect_stage="Паяння",
        )
    )
    await db.commit()
    day = today_kyiv().isoformat()

    mine = (await _get(client, auth_cookie, floor["senior"], "/dashboard", date=day)).json()
    lead = (await _get(client, auth_cookie, floor["lead"], "/dashboard", date=day)).json()

    [row] = [r for r in mine["data"]["defect_shelf"] if r["serial"] == unit.serial]
    assert row["made_by_name"] == production_reads.OTHER_SECTION
    assert row["found_by_name"] == "Зварник Андрій"
    [shown] = [r for r in lead["data"]["defect_shelf"] if r["serial"] == unit.serial]
    assert shown["made_by_name"] == "Паяльник Василь"


# --------------------------------------------------------------------------
# M2-21a, F12 + F20: the mask holds on the period reads and the person's card
# --------------------------------------------------------------------------


def _first_column(content: bytes) -> set:
    sheet = openpyxl.load_workbook(io.BytesIO(content)).active
    return {line[0].value for line in sheet.iter_rows(min_row=2)}


async def test_the_period_table_masks_a_hidden_person_below_the_gate(
    client, db, auth_cookie, floor
):
    floor["welder"].is_hidden = True
    await db.commit()
    day = today_kyiv().isoformat()

    rows = (
        await _get(client, auth_cookie, floor["senior"], "/people/productivity", start=day, end=day)
    ).json()["data"]

    assert floor["welder"].id not in {r["worker_id"] for r in rows}
    masked = [r for r in rows if r["full_name"] == HIDDEN_NAME]
    assert len(masked) == 1
    assert masked[0]["worker_id"] is None
    assert masked[0]["post_label"] is None
    # His figures stay: the output is the plant's, only the person is masked.
    assert masked[0]["stages"][0]["packs"] == 1
    assert "Зварник Андрій" not in str(rows)


async def test_the_period_workbook_masks_a_hidden_person_too(client, db, auth_cookie, floor):
    floor["welder"].is_hidden = True
    await db.commit()
    day = today_kyiv().isoformat()

    sheet = await _get(
        client,
        auth_cookie,
        floor["senior"],
        "/people/productivity",
        start=day,
        end=day,
        format="xlsx",
    )

    names = _first_column(sheet.content)
    assert HIDDEN_NAME in names
    assert "Зварник Андрій" not in names


async def test_the_gate_reads_the_period_table_by_name(client, db, auth_cookie, floor):
    floor["welder"].is_hidden = True
    await db.commit()
    day = today_kyiv().isoformat()

    rows = (
        await _get(client, auth_cookie, floor["lead"], "/people/productivity", start=day, end=day)
    ).json()["data"]

    assert "Зварник Андрій" in {r["full_name"] for r in rows}


async def test_a_hidden_reader_reads_himself(client, db, auth_cookie, floor):
    floor["senior"].is_hidden = True
    floor["welder"].is_hidden = True
    await db.commit()
    day = today_kyiv().isoformat()
    db.add(
        StageEvent(
            unit_id=floor["units"][1].id,
            stage="tested_ok",
            pass_no=1,
            worker_id=floor["senior"].id,
            specialization_code="senior_welder",
            workplace_id=floor["table"].id,
            scanned_at=_at(70),
            source="station",
        )
    )
    await db.commit()

    rows = (
        await _get(client, auth_cookie, floor["senior"], "/people/productivity", start=day, end=day)
    ).json()["data"]

    assert floor["senior"].id in {r["worker_id"] for r in rows}


async def test_the_reconciliation_masks_a_hidden_person(client, db, auth_cookie, floor):
    floor["welder"].is_hidden = True
    await db.commit()
    day = today_kyiv().isoformat()

    mine = (await _get(client, auth_cookie, floor["senior"], "/reconcile", date=day)).json()["data"]
    masked = [r for r in mine["rows"] if r["full_name"] == HIDDEN_NAME]
    assert masked, "the row stays, with its figures, and names nobody"
    assert {r["worker_id"] for r in masked} == {None}
    assert "Зварник Андрій" not in str(mine["rows"])

    lead = (await _get(client, auth_cookie, floor["lead"], "/reconcile", date=day)).json()["data"]
    assert "Зварник Андрій" in {r["full_name"] for r in lead["rows"]}


@pytest.mark.parametrize(
    "path",
    [
        "/people/{id}/productivity",
        "/people/{id}/productivity?format=xlsx",
        "/people/{id}/norm-balance",
        "/worker/{id}/foreman-lines",
        "/norms/{id}",
    ],
)
async def test_a_hidden_persons_card_is_answered_as_a_missing_one(
    client, db, make_worker, auth_cookie, floor, path
):
    """Not «hidden» but «there is no such card»: the same status and the same body."""
    foreman = await make_worker("sub_admin", tg_chat_id="7160202")
    floor["welder"].is_hidden = True
    await db.commit()
    headers = auth_cookie(foreman)

    hidden = await client.get(f"{API}{path.format(id=floor['welder'].id)}", headers=headers)
    missing = await client.get(f"{API}{path.format(id=2_000_000_000)}", headers=headers)

    assert hidden.status_code == 404, hidden.text
    assert hidden.status_code == missing.status_code
    assert hidden.json() == missing.json()


async def test_a_bad_range_cannot_tell_hidden_from_missing(
    client, db, make_worker, auth_cookie, floor
):
    foreman = await make_worker("sub_admin", tg_chat_id="7160203")
    floor["welder"].is_hidden = True
    await db.commit()
    headers = auth_cookie(foreman)
    params = {"start": "2020-01-01", "end": "2026-01-01"}

    hidden = await client.get(
        f"{API}/people/{floor['welder'].id}/productivity", params=params, headers=headers
    )
    missing = await client.get(
        f"{API}/people/2000000000/productivity", params=params, headers=headers
    )

    assert hidden.status_code == missing.status_code
    assert hidden.json() == missing.json()


async def test_the_gate_opens_the_hidden_persons_card(client, db, auth_cookie, floor):
    floor["welder"].is_hidden = True
    await db.commit()

    card = await client.get(
        f"{API}/people/{floor['welder'].id}/productivity", headers=auth_cookie(floor["lead"])
    )

    assert card.status_code == 200, card.text
    assert card.json()["data"]["full_name"] == "Зварник Андрій"


async def test_an_orders_people_mask_a_hidden_person(db, make_worker, floor):
    """«Хто робив» on the order page is the same list."""
    order = ProductionOrder(
        order_number=f"ORD-{uuid.uuid4().hex[:8]}",
        customer="Замовник",
        status="placed",
        placed_by_name="Бригадир",
    )
    db.add(order)
    await db.flush()
    floor["units"][0].order_id = order.id
    floor["welder"].is_hidden = True
    await db.flush()
    reader = await make_worker("sub_admin", tg_chat_id="7160204")

    below = await order_reads.order_detail(db, order.id, reader)
    above = await order_reads.order_detail(db, order.id, floor["lead"])

    assert HIDDEN_NAME in {p["full_name"] for p in below["people"]}
    assert "Зварник Андрій" not in str(below["people"])
    assert "Зварник Андрій" in {p["full_name"] for p in above["people"]}
