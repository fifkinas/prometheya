"""«Нічиї скани»: a run of nobody's scans credited to one person at once («КЯ-13», 30.10.2026).

The owner, 28.10.2026: somebody worked at table w1_0 from 08:51 to 09:56
without signing in, and thirteen welds went to nobody; crediting them one
scan at a time («КЯ-4») is thirteen dialogs. The batch is the same rule
thirteen times -- every scan gets the single route's verdict -- in one act:
one correction row per scan, one journal line, the refused rows listed and
left nobody's.
"""

import uuid
from datetime import date, datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import select
from sqlalchemy import text as sa_text

import services.production_service as production
from core.serials import mint_serial
from core.stealth import HIDDEN_NAME
from core.timeutils import KYIV_TZ, start_of_day_kyiv, today_kyiv
from database.models import (
    AdminActionLog,
    BatteryConfig,
    BatteryUnit,
    PaidDay,
    Payout,
    StageEvent,
    StageEventCorrection,
    Workplace,
)
from services import production_reads

pytestmark = pytest.mark.db

API = "/api/v1/production"
DAY = date(2026, 10, 28)
REASON = "Людина працювала за столом без входу"


def at(hour: int, minute: int, day: date = DAY) -> datetime:
    return start_of_day_kyiv(day) + timedelta(hours=hour, minutes=minute)


def naive(moment: datetime) -> str:
    """How the dialog sends a bound: the plant's wall clock, no offset."""
    return moment.astimezone(KYIV_TZ).replace(tzinfo=None).isoformat()


@pytest.fixture(autouse=True)
def quiet_topics(monkeypatch):
    signals: list[tuple[str, str]] = []

    async def record(topic: str, reason: str) -> None:
        signals.append((topic, reason))

    monkeypatch.setattr(production.manager, "notify_topic", record)
    return signals


async def make_table(db) -> Workplace:
    table = Workplace(code=f"w_{uuid.uuid4().hex[:10]}", station_kind="welding", label_uk="w1_0")
    db.add(table)
    await db.flush()
    return table


async def make_card(db) -> BatteryConfig:
    card = BatteryConfig(name=f"RUN-{uuid.uuid4().hex[:8]}", norm=2, norm_weld=2)
    db.add(card)
    await db.flush()
    return card


async def scan(db, card, table, when: datetime, worker=None, stage="welded") -> StageEvent:
    n = (await db.execute(sa_text("SELECT nextval('battery_unit_serial_seq')"))).scalar_one()
    unit = BatteryUnit(
        serial=mint_serial(int(n)), battery_id=card.id, current_stage=stage, created_at=when
    )
    db.add(unit)
    await db.flush()
    event = StageEvent(
        unit_id=unit.id,
        stage=stage,
        pass_no=1,
        worker_id=worker.id if worker is not None else None,
        specialization_code=worker.specialization if worker is not None else None,
        workplace_id=table.id,
        scanned_at=when,
        source="station",
    )
    db.add(event)
    await db.flush()
    return event


async def owners_run(db) -> tuple[Workplace, list[StageEvent]]:
    """Thirteen nobody's welds at w1_0, 08:51 to 09:56, five minutes or ten apart."""
    table = await make_table(db)
    card = await make_card(db)
    minutes = [51 + 5 * i for i in range(12)] + [116]
    events = [await scan(db, card, table, at(8, m)) for m in minutes]
    await db.commit()
    return table, events


def body(table, person, *, preview: bool, start=None, end=None, reason=REASON) -> dict:
    return {
        "workplace_id": table.id,
        "start": naive(start or at(8, 51)),
        "end": naive(end or at(9, 56)) + ".999",
        "to_worker_id": person.id,
        "reason": reason,
        "preview": preview,
    }


async def runs_at(client, headers, table, day: date = DAY) -> list[dict]:
    resp = await client.get(f"{API}/unattributed", params={"day": day.isoformat()}, headers=headers)
    assert resp.status_code == 200, resp.text
    tables = [t for t in resp.json()["data"]["tables"] if t["workplace_id"] == table.id]
    return tables[0]["runs"] if tables else []


async def corrections_of(db, events) -> list[StageEventCorrection]:
    return list(
        (
            await db.execute(
                select(StageEventCorrection).where(
                    StageEventCorrection.event_id.in_([e.id for e in events])
                )
            )
        ).scalars()
    )


async def journal_of(db, actor) -> list[str]:
    return list(
        (
            await db.execute(
                select(AdminActionLog.description)
                .where(AdminActionLog.admin_name == actor.full_name)
                .order_by(AdminActionLog.id)
            )
        ).scalars()
    )


async def pay(db, worker, day: date) -> None:
    payout = Payout(worker_id=worker.id, worker_name=worker.full_name, total_amount=Decimal("800"))
    db.add(payout)
    await db.flush()
    db.add(
        PaidDay(
            payout_id=payout.id,
            worker_id=worker.id,
            work_date=day,
            hours=Decimal("8"),
            amount=Decimal("800"),
        )
    )
    await db.commit()


async def test_the_owners_run_is_one_run_and_is_credited_in_one_act(
    client, db, make_worker, auth_cookie, quiet_topics
):
    lead = await make_worker("shift_lead")
    welder = await make_worker(specialization="welder")
    table, events = await owners_run(db)
    headers = auth_cookie(lead)

    [run] = await runs_at(client, headers, table)
    assert run["count"] == 13
    assert run["stages"] == {"welded": 13}
    assert run["event_ids"] == [e.id for e in events]
    assert datetime.fromisoformat(run["start"]) == at(8, 51)
    assert datetime.fromisoformat(run["end"]) == at(9, 56)

    resp = await client.post(
        f"{API}/unattributed/recredit", json=body(table, welder, preview=False), headers=headers
    )

    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert (data["credited"], data["refused"]) == (13, 0)
    assert [row["refusal"] for row in data["rows"]] == [None] * 13
    rows = await corrections_of(db, events)
    assert len(rows) == 13
    assert {(r.from_worker_id, r.from_worker_name) for r in rows} == {(None, None)}
    assert {(r.to_worker_id, r.to_specialization_code) for r in rows} == {(welder.id, "welder")}
    assert len({r.corrected_at for r in rows}) == 1
    assert {r.reason for r in rows} == {REASON}
    for event in events:
        await db.refresh(event)
        assert (event.worker_id, event.scanned_at.minute) == (welder.id, event.scanned_at.minute)
    [line] = await journal_of(db, lead)
    assert line.startswith("Зараховано 13 сканів столу «w1_0» 08:51-09:56 28.10.2026: вироби ")
    assert line.endswith(f", з нікого на {welder.full_name}; причина: {REASON}")
    assert quiet_topics == [("production", "recredit")]
    # Nothing at the table is nobody's any more.
    assert await runs_at(client, headers, table) == []


async def test_the_preview_gives_every_verdict_and_writes_nothing(
    client, db, make_worker, auth_cookie, quiet_topics
):
    lead = await make_worker("shift_lead")
    welder = await make_worker(specialization="welder")
    table, events = await owners_run(db)

    resp = await client.post(
        f"{API}/unattributed/recredit",
        json=body(table, welder, preview=True),
        headers=auth_cookie(lead),
    )

    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert (data["preview"], data["credited"], data["refused"]) == (True, 13, 0)
    assert data["to_worker_name"] == welder.full_name
    assert await corrections_of(db, events) == []
    assert await journal_of(db, lead) == []
    assert quiet_topics == []
    for event in events:
        await db.refresh(event)
        assert event.worker_id is None


async def test_a_paid_day_inside_the_run_refuses_that_scan_and_credits_the_rest(
    client, db, make_worker, auth_cookie
):
    """One weld's fault was found the next day, and that day is paid to the welder."""
    lead = await make_worker("shift_lead")
    welder = await make_worker(specialization="welder")
    table, events = await owners_run(db)
    found = DAY + timedelta(days=1)
    db.add(
        StageEvent(
            unit_id=events[4].unit_id,
            stage="tested_defect",
            pass_no=1,
            scanned_at=at(10, 0, found),
            source="station",
            defect_stage="Зварювання",
        )
    )
    await db.flush()
    await pay(db, welder, found)

    resp = await client.post(
        f"{API}/unattributed/recredit",
        json=body(table, welder, preview=False),
        headers=auth_cookie(lead),
    )

    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert (data["credited"], data["refused"]) == (12, 1)
    paid = production.RECREDIT_PAID_DAY.format(day="29.10.2026", name=welder.full_name)
    refused = [row for row in data["rows"] if row["refusal"] is not None]
    assert [(r["event_id"], r["refusal"]) for r in refused] == [(events[4].id, paid)]
    await db.refresh(events[4])
    assert events[4].worker_id is None
    assert len(await corrections_of(db, events)) == 12
    [line] = await journal_of(db, lead)
    assert line.startswith("Зараховано 12 сканів столу «w1_0» 08:51-09:56 28.10.2026")
    assert line.endswith(f"; не зараховано 1: {data['rows'][4]['serial']} - {paid}")


async def test_the_actor_as_the_person_refuses_every_scan_and_writes_nothing(
    client, db, make_worker, auth_cookie, quiet_topics
):
    lead = await make_worker("shift_lead", specialization="welder")
    table, events = await owners_run(db)

    resp = await client.post(
        f"{API}/unattributed/recredit",
        json=body(table, lead, preview=False),
        headers=auth_cookie(lead),
    )

    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert (data["credited"], data["refused"]) == (0, 13)
    assert {row["refusal"] for row in data["rows"]} == {production.RECREDIT_SELF}
    assert await corrections_of(db, events) == []
    assert await journal_of(db, lead) == []
    assert quiet_topics == []


async def test_a_senior_is_refused_a_person_outside_his_trade(client, db, make_worker, auth_cookie):
    senior = await make_worker("senior", specialization="senior_solderer")
    welder = await make_worker(specialization="welder")
    # His own trade's stage («КЯ-17»): only the person is outside his reach.
    table = await make_table(db)
    card = await make_card(db)
    for minute in (51, 56, 61):
        await scan(db, card, table, at(8, minute), stage="soldered")
    await db.commit()

    resp = await client.post(
        f"{API}/unattributed/recredit",
        json=body(table, welder, preview=True),
        headers=auth_cookie(senior),
    )

    assert resp.status_code == 200, resp.text
    off = production.CORRECTION_OFF_SECTION.format(name=welder.full_name)
    assert {row["refusal"] for row in resp.json()["data"]["rows"]} == {off}


async def test_a_scan_credited_meanwhile_is_listed_and_not_taken(
    client, db, make_worker, auth_cookie
):
    """The preview is advice: the commit re-reads every scan under its lock."""
    lead = await make_worker("shift_lead")
    welder = await make_worker(specialization="welder")
    other = await make_worker(specialization="welder")
    table, events = await owners_run(db)
    single = await client.post(
        f"{API}/events/{events[0].id}/recredit",
        json={"worker_id": other.id, "reason": REASON},
        headers=auth_cookie(lead),
    )
    assert single.status_code == 200, single.text

    resp = await client.post(
        f"{API}/unattributed/recredit",
        json=body(table, welder, preview=False),
        headers=auth_cookie(lead),
    )

    assert resp.status_code == 200, resp.text
    assert resp.json()["data"]["credited"] == 12
    await db.refresh(events[0])
    assert events[0].worker_id == other.id


async def test_over_two_hundred_scans_are_refused_whole(client, db, make_worker, auth_cookie):
    lead = await make_worker("shift_lead")
    welder = await make_worker(specialization="welder")
    table = await make_table(db)
    card = await make_card(db)
    start = at(6, 0)
    for i in range(production.RECREDIT_BATCH_MAX + 1):
        await scan(db, card, table, start + timedelta(seconds=30 * i))
    await db.commit()

    resp = await client.post(
        f"{API}/unattributed/recredit",
        json=body(table, welder, preview=True, start=start, end=at(8, 0)),
        headers=auth_cookie(lead),
    )

    assert resp.status_code == 422, resp.text
    assert resp.json()["detail"] == production.RECREDIT_BATCH_TOO_MANY.format(n=201)
    assert "не більше 200" in resp.json()["detail"]


async def test_a_gap_of_thirty_one_minutes_splits_a_run_in_two(
    client, db, make_worker, auth_cookie
):
    lead = await make_worker("shift_lead")
    table = await make_table(db)
    card = await make_card(db)
    for when in (at(8, 0), at(8, 30), at(9, 1), at(9, 10)):
        await scan(db, card, table, when)
    await db.commit()

    runs = await runs_at(client, auth_cookie(lead), table)

    assert [r["count"] for r in runs] == [2, 2]
    assert [datetime.fromisoformat(r["start"]) for r in runs] == [at(8, 0), at(9, 1)]


async def test_a_hidden_persons_scans_never_show_and_never_split_a_run(
    client, db, make_worker, auth_cookie
):
    """The runs read names nobody: a hidden welder's own scans at the table are not on it."""
    senior = await make_worker("senior", specialization="senior_welder")
    hidden = await make_worker(full_name="Тихий Остап", specialization="welder", is_hidden=True)
    table = await make_table(db)
    card = await make_card(db)
    await scan(db, card, table, at(8, 0))
    await scan(db, card, table, at(8, 10), worker=hidden)
    await scan(db, card, table, at(8, 20))
    await db.commit()

    resp = await client.get(
        f"{API}/unattributed", params={"day": DAY.isoformat()}, headers=auth_cookie(senior)
    )

    assert resp.status_code == 200, resp.text
    [mine] = [t for t in resp.json()["data"]["tables"] if t["workplace_id"] == table.id]
    assert [r["count"] for r in mine["runs"]] == [2]
    assert "Тихий" not in resp.text
    # Nor can a run be handed to him: the picker's floor leaves a hidden card out.
    preview = await client.post(
        f"{API}/unattributed/recredit",
        json=body(table, hidden, preview=True, start=at(8, 0), end=at(8, 20)),
        headers=auth_cookie(senior),
    )
    assert {row["refusal"] for row in preview.json()["data"]["rows"]} == {
        production.RECREDIT_PERSON_NOT_FOUND
    }
    assert "Тихий" not in preview.text


async def test_the_runs_total_is_the_boards_number(client, db, make_worker, auth_cookie):
    lead = await make_worker("shift_lead")
    await owners_run(db)

    resp = await client.get(
        f"{API}/unattributed", params={"day": DAY.isoformat()}, headers=auth_cookie(lead)
    )

    start, end = production_reads.day_bounds(DAY)
    _, unattributed = await production_reads._binding_totals(db, start, end)
    data = resp.json()["data"]
    assert data["total"] == unattributed
    assert data["total"] == sum(t["count"] for t in data["tables"]) + data["without_table"]


@pytest.mark.parametrize("role", ["worker", "hr"])
async def test_the_two_routes_are_behind_correct_production(
    client, db, make_worker, auth_cookie, role
):
    reader = await make_worker(role)
    welder = await make_worker(specialization="welder")
    table, events = await owners_run(db)

    read = await client.get(f"{API}/unattributed", headers=auth_cookie(reader))
    write = await client.post(
        f"{API}/unattributed/recredit",
        json=body(table, welder, preview=False),
        headers=auth_cookie(reader),
    )

    assert (read.status_code, write.status_code) == (403, 403)
    assert await corrections_of(db, events) == []


async def test_the_board_masks_a_hidden_person_below_the_stealth_gate(
    client, db, make_worker, auth_cookie
):
    """The board's `people` had no stealth mask: a senior read a hidden welder by name."""
    senior = await make_worker("senior", specialization="senior_welder")
    director = await make_worker("super_admin")
    hidden = await make_worker(full_name="Тихий Остап", specialization="welder", is_hidden=True)
    table = await make_table(db)
    await scan(db, await make_card(db), table, at(9, 0, today_kyiv()), worker=hidden)
    await db.commit()
    url = f"{API}/dashboard"

    masked = (await client.get(url, headers=auth_cookie(senior))).json()["data"]["people"]
    shown = (await client.get(url, headers=auth_cookie(director))).json()["data"]["people"]

    [row] = [p for p in masked if p["full_name"] == HIDDEN_NAME]
    assert (row["worker_id"], row["photo_version"], row["post_label"]) == (None, None, None)
    assert row["counts"]["welded"] == 1
    assert "Тихий" not in str(masked)
    assert hidden.id not in {p["worker_id"] for p in masked}
    [named] = [p for p in shown if p["worker_id"] == hidden.id]
    assert named["full_name"] == "Тихий Остап"
