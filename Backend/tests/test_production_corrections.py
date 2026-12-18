"""«Зарахувати іншому» and the defect shelf behind CORRECT_PRODUCTION («КЯ-4», 25.10.2026).

The owner: whoever is «груп лидер, управляющий и выше» may put the production
book right. A re-credit is a new row in `stage_event_corrections` plus the
event repointed at the person who did the work — the scan itself is never
deleted and its time, stage, table and pass never move. Each one is a journal
line, and the pack's timeline lists it under its scan.
"""

import importlib.util
import uuid
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from sqlalchemy import select
from sqlalchemy import text as sa_text
from sqlalchemy.exc import IntegrityError

import services.production_service as production
from core.permissions import Permission
from core.security import permissions_for
from core.serials import mint_serial
from core.timeutils import now_kyiv, start_of_day_kyiv, today_kyiv
from database.models import (
    AdminActionLog,
    BatteryConfig,
    BatteryUnit,
    DefectReason,
    PaidDay,
    Payout,
    PremiumPaidDay,
    PremiumPayout,
    Role,
    RolePermission,
    StageEvent,
    StageEventCorrection,
)
from services import norms_service, premium

pytestmark = pytest.mark.db

API = "/api/v1/production"
DAY = date(2026, 9, 9)
REASON = "сканував чужий бейдж за другим столом"


def at(minute: int, day: date = DAY) -> datetime:
    return start_of_day_kyiv(day) + timedelta(hours=8, minutes=minute)


async def make_card(db) -> BatteryConfig:
    card = BatteryConfig(name=f"PRO-FIX-{uuid.uuid4().hex[:8]}", norm=2, norm_weld=2)
    db.add(card)
    await db.flush()
    return card


async def make_unit(db, card: BatteryConfig, stage: str = "welded") -> BatteryUnit:
    n = (await db.execute(sa_text("SELECT nextval('battery_unit_serial_seq')"))).scalar_one()
    unit = BatteryUnit(
        serial=mint_serial(int(n)), battery_id=card.id, current_stage=stage, created_at=at(0)
    )
    db.add(unit)
    await db.flush()
    return unit


async def make_event(db, unit, stage: str, worker, when: datetime | None = None) -> StageEvent:
    event = StageEvent(
        unit_id=unit.id,
        stage=stage,
        pass_no=1,
        worker_id=worker.id if worker is not None else None,
        specialization_code=worker.specialization if worker is not None else None,
        scanned_at=when or at(5),
        source="station",
    )
    db.add(event)
    await db.flush()
    return event


@pytest.fixture
async def weld(db, make_worker):
    """A weld scanned under the wrong person: who it says, who did it, the event."""
    scanned_as = await make_worker(specialization="welder")
    did_it = await make_worker(specialization="welder")
    card = await make_card(db)
    unit = await make_unit(db, card)
    event = await make_event(db, unit, "welded", scanned_as)
    return {"scanned_as": scanned_as, "did_it": did_it, "card": card, "unit": unit, "event": event}


async def recredit(client, headers, event_id: int, worker_id: int, reason: str = REASON):
    return await client.post(
        f"{API}/events/{event_id}/recredit",
        json={"worker_id": worker_id, "reason": reason},
        headers=headers,
    )


async def test_a_senior_credits_a_weld_to_the_person_who_did_it(
    client, db, make_worker, auth_cookie, weld
):
    senior = await make_worker("senior", specialization="senior_welder")

    resp = await recredit(client, auth_cookie(senior), weld["event"].id, weld["did_it"].id)

    assert resp.status_code == 200, resp.text
    await db.refresh(weld["event"])
    assert weld["event"].worker_id == weld["did_it"].id
    assert weld["event"].specialization_code == weld["did_it"].specialization
    # The scan's own facts do not move.
    assert (weld["event"].stage, weld["event"].pass_no, weld["event"].scanned_at) == (
        "welded",
        1,
        at(5),
    )
    [row] = (
        (
            await db.execute(
                select(StageEventCorrection).where(
                    StageEventCorrection.event_id == weld["event"].id
                )
            )
        )
        .scalars()
        .all()
    )
    assert (row.from_worker_id, row.from_worker_name) == (
        weld["scanned_as"].id,
        weld["scanned_as"].full_name,
    )
    assert (row.to_worker_id, row.to_worker_name) == (weld["did_it"].id, weld["did_it"].full_name)
    assert row.from_specialization_code == weld["scanned_as"].specialization
    assert row.to_specialization_code == weld["did_it"].specialization
    assert row.reason == REASON
    assert (row.corrected_by_id, row.corrected_by_name) == (senior.id, senior.full_name)


async def test_the_journal_says_what_moved_from_whom_to_whom_and_why(
    client, db, make_worker, auth_cookie, weld
):
    lead = await make_worker("shift_lead")

    resp = await recredit(client, auth_cookie(lead), weld["event"].id, weld["did_it"].id)

    assert resp.status_code == 200, resp.text
    lines = (
        (
            await db.execute(
                select(AdminActionLog.description).where(
                    AdminActionLog.admin_name == lead.full_name
                )
            )
        )
        .scalars()
        .all()
    )
    assert lines == [
        f"Зараховано іншому: виріб {weld['unit'].serial} («{weld['card'].name}»), "
        f"етап «Зварено» {at(5):%d.%m.%Y %H:%M} - "
        f"з {weld['scanned_as'].full_name} на {weld['did_it'].full_name}, причина: {REASON}"
    ]


async def test_an_unbound_scan_is_credited_from_nobody(client, db, make_worker, auth_cookie):
    lead = await make_worker("shift_lead")
    did_it = await make_worker()
    unit = await make_unit(db, await make_card(db))
    event = await make_event(db, unit, "welded", None)

    resp = await recredit(client, auth_cookie(lead), event.id, did_it.id)

    assert resp.status_code == 200, resp.text
    [line] = (
        (
            await db.execute(
                select(AdminActionLog.description).where(
                    AdminActionLog.admin_name == lead.full_name
                )
            )
        )
        .scalars()
        .all()
    )
    assert f"- з нікого на {did_it.full_name}," in line


async def test_the_timeline_lists_the_correction_under_its_scan(
    client, db, make_worker, auth_cookie, weld
):
    senior = await make_worker("senior", specialization="senior_welder")
    await recredit(client, auth_cookie(senior), weld["event"].id, weld["did_it"].id)

    resp = await client.get(
        f"{API}/units/{weld['unit'].serial}/timeline", headers=auth_cookie(senior)
    )

    assert resp.status_code == 200, resp.text
    [event] = resp.json()["data"]["events"]
    assert event["id"] == weld["event"].id
    assert event["worker_name"] == weld["did_it"].full_name
    [correction] = event["corrections"]
    assert correction["from_worker_name"] == weld["scanned_as"].full_name
    assert correction["to_worker_name"] == weld["did_it"].full_name
    assert correction["reason"] == REASON
    assert correction["corrected_by_name"] == senior.full_name
    assert correction["corrected_at"]


async def test_the_norm_follows_the_correction(client, db, make_worker, auth_cookie, weld):
    """Every reader counts `stage_events.worker_id`: the pack moves with it («КЯ-3»)."""
    senior = await make_worker("senior", specialization="senior_welder")
    who = [weld["scanned_as"].id, weld["did_it"].id]

    before = await norms_service.day_norms(db, DAY, who)
    await recredit(client, auth_cookie(senior), weld["event"].id, weld["did_it"].id)
    after = await norms_service.day_norms(db, DAY, who)

    def welds(day: norms_service.NormDay) -> int:
        return sum(
            a["count"] for t in day["tasks"] if t["task"] == "welding" for a in t["articles"]
        )

    assert (welds(before[who[0]]), welds(before[who[1]])) == (1, 0)
    assert (welds(after[who[0]]), welds(after[who[1]])) == (0, 1)


@pytest.mark.parametrize("role", ["worker", "hr"])
async def test_a_line_worker_and_hr_are_refused_and_nothing_moves(
    client, db, make_worker, auth_cookie, weld, role
):
    person = await make_worker(role)

    resp = await recredit(client, auth_cookie(person), weld["event"].id, weld["did_it"].id)

    assert resp.status_code == 403, resp.text
    await db.refresh(weld["event"])
    assert weld["event"].worker_id == weld["scanned_as"].id
    assert (
        await db.execute(
            select(StageEventCorrection).where(StageEventCorrection.event_id == weld["event"].id)
        )
    ).first() is None


@pytest.mark.parametrize("reason", ["", "    ", "ок", "a  b ", "x" * 301])
async def test_a_reason_is_five_to_three_hundred_characters(
    client, db, make_worker, auth_cookie, weld, reason
):
    senior = await make_worker("senior", specialization="senior_welder")

    resp = await recredit(client, auth_cookie(senior), weld["event"].id, weld["did_it"].id, reason)

    assert resp.status_code == 422, resp.text
    assert resp.json()["detail"] in (
        production.RECREDIT_REASON_SHORT,
        production.RECREDIT_REASON_LONG,
    )
    await db.refresh(weld["event"])
    assert weld["event"].worker_id == weld["scanned_as"].id


async def test_the_schema_refuses_a_reason_under_five_characters(db, weld):
    db.add(
        StageEventCorrection(
            event_id=weld["event"].id,
            to_worker_name="Хтось",
            reason="  ок  ",
            corrected_at=now_kyiv(),
            corrected_by_name="Хтось",
        )
    )

    with pytest.raises(IntegrityError, match="ck_stage_event_corrections_reason"):
        await db.flush()


async def test_a_reprint_is_not_work_and_is_refused(client, db, make_worker, auth_cookie, weld):
    senior = await make_worker("senior", specialization="senior_welder")
    reprint = await make_event(db, weld["unit"], "reprint", weld["scanned_as"], at(30))

    resp = await recredit(client, auth_cookie(senior), reprint.id, weld["did_it"].id)

    assert resp.status_code == 422, resp.text
    assert resp.json()["detail"] == production.RECREDIT_NOT_WORK


async def test_an_unknown_scan_is_a_404(client, make_worker, auth_cookie, weld):
    senior = await make_worker("senior", specialization="senior_welder")

    resp = await recredit(client, auth_cookie(senior), 2_000_000_000, weld["did_it"].id)

    assert resp.status_code == 404, resp.text
    assert resp.json()["detail"] == production.RECREDIT_EVENT_NOT_FOUND


@pytest.mark.parametrize(
    "card",
    [
        {"archived_at": "now"},
        {"is_hidden": True},
        {"starts_on": "tomorrow"},
    ],
)
async def test_a_person_off_the_floor_cannot_be_credited(
    client, db, make_worker, auth_cookie, weld, card
):
    senior = await make_worker("senior", specialization="senior_welder")
    fields = {
        key: now_kyiv()
        if value == "now"
        else today_kyiv() + timedelta(days=1)
        if value == "tomorrow"
        else value
        for key, value in card.items()
    }
    gone = await make_worker(**fields)

    resp = await recredit(client, auth_cookie(senior), weld["event"].id, gone.id)

    assert resp.status_code == 422, resp.text
    assert resp.json()["detail"] == production.RECREDIT_PERSON_NOT_FOUND


async def test_the_person_it_already_counts_for_is_refused(client, make_worker, auth_cookie, weld):
    senior = await make_worker("senior", specialization="senior_welder")

    resp = await recredit(client, auth_cookie(senior), weld["event"].id, weld["scanned_as"].id)

    assert resp.status_code == 409, resp.text
    assert resp.json()["detail"] == production.RECREDIT_SAME_PERSON


async def test_the_picker_offers_the_floor_with_the_trade_and_not_the_archived(
    client, db, make_worker, auth_cookie
):
    senior = await make_worker("senior", specialization="senior_welder")
    welder = await make_worker(specialization="welder")
    archived = await make_worker(archived_at=now_kyiv())

    resp = await client.get(f"{API}/creditable", headers=auth_cookie(senior))

    assert resp.status_code == 200, resp.text
    rows = {row["worker_id"]: row for row in resp.json()["data"]}
    assert archived.id not in rows
    assert set(rows[welder.id]) == {"worker_id", "full_name", "post_label", "production_role"}
    assert rows[welder.id]["production_role"] == "welding"


async def test_a_senior_marks_a_defect_and_sends_it_for_rework_at_the_desk(
    client, db, make_worker, auth_cookie, weld
):
    """The defect shelf's acts moved off MANAGE_PRODUCTION: a senior holds them now."""
    senior = await make_worker("senior", specialization="senior_welder")
    reason = DefectReason(code=f"Обрив {uuid.uuid4().hex[:6]}")
    db.add(reason)
    await db.flush()

    options = await client.get(f"{API}/defect-options", headers=auth_cookie(senior))
    marked = await client.post(
        f"{API}/units/{weld['unit'].serial}/defect",
        json={"defect_reason": reason.code, "defect_stage": "Зварювання"},
        headers=auth_cookie(senior),
    )
    reopened = await client.post(
        f"{API}/units/{weld['unit'].serial}/rework", headers=auth_cookie(senior)
    )

    assert options.status_code == 200, options.text
    assert reason.code in {r["code"] for r in options.json()["data"]["reasons"]}
    assert "Зварювання" in options.json()["data"]["stages"]
    assert marked.status_code == 200, marked.text
    assert reopened.status_code == 200, reopened.text
    await db.refresh(weld["unit"])
    assert weld["unit"].rework_pass == 2


# --------------------------------------------------------------------------
# Whose pay a correction touches (the security review of 25.10.2026)
#
# Three refusals, each one about pay: nobody credits a scan to himself; a
# corrector acts only on his own people (`foreman_service.reaches`, the one
# answer to «чиї це люди»); and a paid day is frozen («В-43»).
# --------------------------------------------------------------------------


@pytest.fixture
async def solder(db, make_worker):
    """A pack welded by a welder and soldered under the wrong solderer."""
    welder = await make_worker(specialization="welder")
    scanned_as = await make_worker(specialization="solderer")
    did_it = await make_worker(specialization="solderer")
    card = await make_card(db)
    unit = await make_unit(db, card, stage="soldered")
    await make_event(db, unit, "welded", welder, at(5))
    event = await make_event(db, unit, "soldered", scanned_as, at(20))
    return {
        "welder": welder,
        "scanned_as": scanned_as,
        "did_it": did_it,
        "unit": unit,
        "event": event,
    }


async def pay(db, worker, day: date, voided: bool = False) -> None:
    """One receipt line for `day`, live or voided («Ш-6»: a void is a stamp)."""
    stamp = now_kyiv() if voided else None
    payout = Payout(
        worker_id=worker.id,
        worker_name=worker.full_name,
        total_amount=Decimal("800"),
        voided_at=stamp,
    )
    db.add(payout)
    await db.flush()
    db.add(
        PaidDay(
            payout_id=payout.id,
            worker_id=worker.id,
            work_date=day,
            hours=Decimal("8"),
            amount=Decimal("800"),
            voided_at=stamp,
        )
    )
    await db.flush()


async def assert_untouched(db, case) -> None:
    await db.refresh(case["event"])
    assert case["event"].worker_id == case["scanned_as"].id
    assert (
        await db.execute(
            select(StageEventCorrection).where(StageEventCorrection.event_id == case["event"].id)
        )
    ).first() is None


@pytest.mark.parametrize("role", ["senior", "sub_admin", "shift_lead", "super_admin"])
async def test_nobody_credits_a_scan_to_himself_at_any_rank(
    client, db, make_worker, auth_cookie, weld, role
):
    actor = await make_worker(role, specialization="senior_welder")

    resp = await recredit(client, auth_cookie(actor), weld["event"].id, actor.id)

    assert resp.status_code == 409, resp.text
    assert resp.json()["detail"] == production.RECREDIT_SELF
    await assert_untouched(db, weld)


async def test_the_picker_never_offers_the_corrector_himself(client, make_worker, auth_cookie):
    lead = await make_worker("shift_lead")

    resp = await client.get(f"{API}/creditable", headers=auth_cookie(lead))

    assert resp.status_code == 200, resp.text
    assert lead.id not in {row["worker_id"] for row in resp.json()["data"]}


async def test_a_paid_day_of_the_person_it_counts_for_is_frozen(
    client, db, make_worker, auth_cookie, weld
):
    lead = await make_worker("shift_lead")
    await pay(db, weld["scanned_as"], DAY)

    resp = await recredit(client, auth_cookie(lead), weld["event"].id, weld["did_it"].id)

    assert resp.status_code == 409, resp.text
    assert resp.json()["detail"] == production.RECREDIT_PAID_DAY.format(
        day="09.09.2026", name=weld["scanned_as"].full_name
    )
    await assert_untouched(db, weld)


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


async def test_a_premium_paid_day_is_frozen_as_a_salary_paid_one(
    client, db, make_worker, auth_cookie, weld
):
    lead = await make_worker("shift_lead")
    receipt = await premium_paid(db, weld["scanned_as"], DAY)

    resp = await recredit(client, auth_cookie(lead), weld["event"].id, weld["did_it"].id)

    assert resp.status_code == 409, resp.text
    assert resp.json()["detail"] == premium.paid_day_refusal(
        DAY, receipt, weld["scanned_as"].full_name
    )
    assert resp.json()["detail"].startswith("День уже оплачено премією (квитанція від 09.09)")
    await assert_untouched(db, weld)


async def test_a_paid_day_of_the_person_it_would_count_for_is_frozen(
    client, db, make_worker, auth_cookie, weld
):
    lead = await make_worker("shift_lead")
    await pay(db, weld["did_it"], DAY)

    resp = await recredit(client, auth_cookie(lead), weld["event"].id, weld["did_it"].id)

    assert resp.status_code == 409, resp.text
    assert resp.json()["detail"] == production.RECREDIT_PAID_DAY.format(
        day="09.09.2026", name=weld["did_it"].full_name
    )
    await assert_untouched(db, weld)


async def test_an_unpaid_day_moves_whatever_else_was_paid(
    client, db, make_worker, auth_cookie, weld
):
    """Another day paid, and this day's receipt voided: the scan's own day is a debt."""
    lead = await make_worker("shift_lead")
    await pay(db, weld["scanned_as"], DAY - timedelta(days=1))
    await pay(db, weld["did_it"], DAY, voided=True)

    resp = await recredit(client, auth_cookie(lead), weld["event"].id, weld["did_it"].id)

    assert resp.status_code == 200, resp.text
    await db.refresh(weld["event"])
    assert weld["event"].worker_id == weld["did_it"].id


async def test_a_senior_solderer_corrects_a_solder_between_his_solderers(
    client, db, make_worker, auth_cookie, solder
):
    senior = await make_worker("senior", specialization="senior_solderer")

    resp = await recredit(client, auth_cookie(senior), solder["event"].id, solder["did_it"].id)

    assert resp.status_code == 200, resp.text
    await db.refresh(solder["event"])
    assert solder["event"].worker_id == solder["did_it"].id


async def test_a_senior_solderer_is_refused_a_welders_scan(
    client, db, make_worker, auth_cookie, weld
):
    senior = await make_worker("senior", specialization="senior_solderer")

    resp = await recredit(client, auth_cookie(senior), weld["event"].id, weld["did_it"].id)

    assert resp.status_code == 403, resp.text
    assert resp.json()["detail"] == production.CORRECTION_OFF_SECTION.format(
        name=weld["scanned_as"].full_name
    )
    await assert_untouched(db, weld)


async def test_a_senior_solderer_cannot_hand_a_solder_to_a_welder(
    client, db, make_worker, auth_cookie, solder
):
    senior = await make_worker("senior", specialization="senior_solderer")

    resp = await recredit(client, auth_cookie(senior), solder["event"].id, solder["welder"].id)

    assert resp.status_code == 403, resp.text
    assert resp.json()["detail"] == production.CORRECTION_OFF_SECTION.format(
        name=solder["welder"].full_name
    )
    await assert_untouched(db, solder)


async def test_a_lead_everyone_holder_corrects_every_trade(
    client, db, make_worker, auth_cookie, weld, solder
):
    lead = await make_worker("shift_lead")
    assert Permission.LEAD_EVERYONE in permissions_for(lead)

    welded = await recredit(client, auth_cookie(lead), weld["event"].id, weld["did_it"].id)
    soldered = await recredit(client, auth_cookie(lead), solder["event"].id, solder["did_it"].id)

    assert (welded.status_code, soldered.status_code) == (200, 200), (welded.text, soldered.text)


async def test_the_picker_offers_a_senior_his_own_people_only(client, make_worker, auth_cookie):
    senior = await make_worker("senior", specialization="senior_solderer")
    solderer = await make_worker(specialization="solderer")
    welder = await make_worker(specialization="welder")
    lead = await make_worker("shift_lead")

    mine = await client.get(f"{API}/creditable", headers=auth_cookie(senior))
    plant = await client.get(f"{API}/creditable", headers=auth_cookie(lead))

    assert mine.status_code == 200, mine.text
    offered = {row["worker_id"] for row in mine.json()["data"]}
    assert solderer.id in offered
    assert welder.id not in offered
    assert senior.id not in offered
    everyone = {row["worker_id"] for row in plant.json()["data"]}
    assert {solderer.id, welder.id, senior.id} <= everyone


async def mark(client, headers, serial: str, stage: str):
    return await client.post(
        f"{API}/units/{serial}/defect",
        json={"defect_reason": None, "defect_stage": stage},
        headers=headers,
    )


async def test_a_senior_solderer_charges_his_solderer_and_not_the_welder(
    client, db, make_worker, auth_cookie, solder
):
    senior = await make_worker("senior", specialization="senior_solderer")
    serial = solder["unit"].serial

    welding = await mark(client, auth_cookie(senior), serial, "Зварювання")
    await db.refresh(solder["unit"])
    stage_after_refusal = solder["unit"].current_stage
    soldering = await mark(client, auth_cookie(senior), serial, "Паяння")
    reopened = await client.post(f"{API}/units/{serial}/rework", headers=auth_cookie(senior))

    assert welding.status_code == 403, welding.text
    assert welding.json()["detail"] == production.CORRECTION_OFF_SECTION.format(
        name=solder["welder"].full_name
    )
    assert stage_after_refusal == "soldered"
    assert soldering.status_code == 200, soldering.text
    assert reopened.status_code == 200, reopened.text


async def test_a_welders_defect_is_not_a_senior_solderers_to_reopen_or_scrap(
    client, db, make_worker, auth_cookie, weld
):
    lead = await make_worker("shift_lead")
    senior = await make_worker("senior", specialization="senior_solderer")
    serial = weld["unit"].serial
    marked = await mark(client, auth_cookie(lead), serial, "Зварювання")

    reopened = await client.post(f"{API}/units/{serial}/rework", headers=auth_cookie(senior))
    scrapped = await client.post(f"{API}/units/{serial}/scrap", headers=auth_cookie(senior))

    assert marked.status_code == 200, marked.text
    expected = production.CORRECTION_OFF_SECTION.format(name=weld["scanned_as"].full_name)
    assert (reopened.status_code, reopened.json()["detail"]) == (403, expected)
    assert (scrapped.status_code, scrapped.json()["detail"]) == (403, expected)
    await db.refresh(weld["unit"])
    assert (weld["unit"].current_stage, weld["unit"].rework_pass) == ("defect", 1)


async def test_a_defect_that_charges_nobody_is_open_to_every_corrector(
    client, db, make_worker, auth_cookie, weld
):
    """«ВТК» names no producer: there is nobody's pay to be outside of."""
    senior = await make_worker("senior", specialization="senior_solderer")
    serial = weld["unit"].serial

    marked = await mark(client, auth_cookie(senior), serial, "ВТК")
    scrapped = await client.post(f"{API}/units/{serial}/scrap", headers=auth_cookie(senior))

    assert marked.status_code == 200, marked.text
    assert scrapped.status_code == 200, scrapped.text


# The two gaps the second review found: a scan's −1 lives on the day its
# fault was found, and the defect shelf read a field a re-mark overwrites.


async def find_defect(db, unit, stage: str, when: datetime) -> StageEvent:
    """A fault «ВТК» found at the testing table, naming the stage that made it."""
    event = StageEvent(
        unit_id=unit.id,
        stage="tested_defect",
        pass_no=1,
        worker_id=None,
        specialization_code=None,
        scanned_at=when,
        source="station",
        defect_stage=stage,
    )
    db.add(event)
    await db.flush()
    return event


@pytest.mark.parametrize("side", ["scanned_as", "did_it"])
async def test_a_paid_find_day_freezes_the_scan_its_fault_is_charged_to(
    client, db, make_worker, auth_cookie, weld, side
):
    """The weld's own day is a debt, but its −1 lands on the day the fault was found."""
    lead = await make_worker("shift_lead")
    found = DAY + timedelta(days=1)
    await find_defect(db, weld["unit"], "Зварювання", at(30, found))
    await pay(db, weld[side], found)

    resp = await recredit(client, auth_cookie(lead), weld["event"].id, weld["did_it"].id)

    assert resp.status_code == 409, resp.text
    assert resp.json()["detail"] == production.RECREDIT_PAID_DAY.format(
        day="10.09.2026", name=weld[side].full_name
    )
    await assert_untouched(db, weld)


async def test_a_paid_find_day_of_another_stages_fault_leaves_the_scan_free(
    client, db, make_worker, auth_cookie, weld
):
    lead = await make_worker("shift_lead")
    found = DAY + timedelta(days=1)
    await find_defect(db, weld["unit"], "Паяння", at(30, found))
    await pay(db, weld["scanned_as"], found)

    resp = await recredit(client, auth_cookie(lead), weld["event"].id, weld["did_it"].id)

    assert resp.status_code == 200, resp.text


async def test_a_senior_cannot_re_mark_a_welders_defect_as_his_own_trades(
    client, db, make_worker, auth_cookie, solder
):
    lead = await make_worker("shift_lead")
    senior = await make_worker("senior", specialization="senior_solderer")
    serial = solder["unit"].serial
    marked = await mark(client, auth_cookie(lead), serial, "Зварювання")

    remarked = await mark(client, auth_cookie(senior), serial, "Паяння")
    reopened = await client.post(f"{API}/units/{serial}/rework", headers=auth_cookie(senior))

    assert marked.status_code == 200, marked.text
    expected = production.CORRECTION_OFF_SECTION.format(name=solder["welder"].full_name)
    assert (remarked.status_code, remarked.json()["detail"]) == (403, expected)
    assert (reopened.status_code, reopened.json()["detail"]) == (403, expected)
    await db.refresh(solder["unit"])
    unit = solder["unit"]
    assert (unit.current_stage, unit.defect_stage, unit.rework_pass) == ("defect", "Зварювання", 1)


async def test_the_shelf_reads_the_defect_events_and_not_the_packs_field(
    client, db, make_worker, auth_cookie, solder
):
    """Whatever `battery_units.defect_stage` says, the pass's events name whose pay it is."""
    lead = await make_worker("shift_lead")
    senior = await make_worker("senior", specialization="senior_solderer")
    serial = solder["unit"].serial
    marked = await mark(client, auth_cookie(lead), serial, "Зварювання")
    await db.refresh(solder["unit"])
    solder["unit"].defect_stage = "Паяння"
    await db.flush()

    reopened = await client.post(f"{API}/units/{serial}/rework", headers=auth_cookie(senior))
    scrapped = await client.post(f"{API}/units/{serial}/scrap", headers=auth_cookie(senior))

    assert marked.status_code == 200, marked.text
    expected = production.CORRECTION_OFF_SECTION.format(name=solder["welder"].full_name)
    assert (reopened.status_code, reopened.json()["detail"]) == (403, expected)
    assert (scrapped.status_code, scrapped.json()["detail"]) == (403, expected)


async def test_a_pack_in_defect_with_no_defect_event_is_read_from_its_field(
    client, db, make_worker, auth_cookie, solder
):
    """A repair or an import, not a mark: the field is all there is to go by."""
    senior = await make_worker("senior", specialization="senior_solderer")
    unit = solder["unit"]
    unit.current_stage, unit.defect_stage = "defect", "Зварювання"
    await db.flush()

    reopened = await client.post(f"{API}/units/{unit.serial}/rework", headers=auth_cookie(senior))

    expected = production.CORRECTION_OFF_SECTION.format(name=solder["welder"].full_name)
    assert (reopened.status_code, reopened.json()["detail"]) == (403, expected)


# --------------------------------------------------------------------------
# The seed: a running plant's bundles receive the right (c9e4a7d2f158)
# --------------------------------------------------------------------------

MIGRATION = (
    Path(__file__).resolve().parent.parent
    / "alembic"
    / "versions"
    / "c9e4a7d2f158_production_corrections.py"
)


@pytest.fixture(scope="module")
def migration():
    """`c9e4a7d2f158` as a module, read by path the way test_production_schema.py
    reads a3f7d1c5e982 — `alembic/versions` is not a package."""
    spec = importlib.util.spec_from_file_location("c9e4a7d2f158_production_corrections", MIGRATION)
    assert spec and spec.loader, MIGRATION
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


async def rights_of(db, code: str) -> set[str]:
    rows = await db.execute(
        sa_text("SELECT permission_code FROM role_permissions WHERE role_code = :c"), {"c": code}
    )
    return set(rows.scalars().all())


async def senior_bases(db) -> list[str]:
    rows = await db.execute(
        sa_text(
            "SELECT default_role_code FROM specializations "
            "WHERE code IN ('senior_welder', 'senior_solderer') AND default_role_code IS NOT NULL "
            "ORDER BY code"
        )
    )
    return list(rows.scalars().all())


@pytest.mark.parametrize("code", ["super_admin", "programmer", "shift_lead", "sub_admin", "senior"])
async def test_the_builtin_bundles_were_seeded_the_right(db, code):
    assert "correct_production" in await rights_of(db, code)


@pytest.mark.parametrize("code", ["hr", "worker"])
async def test_hr_and_a_line_worker_were_not(db, code):
    assert "correct_production" not in await rights_of(db, code)


async def test_the_senior_bundles_open_the_one_section_they_correct_in(db):
    """The builtin «Старший» and the senior posts' own bases: the door, the
    floor's read and the corrections, and «Виробництво» as the only section —
    and never the tables."""
    codes = ["senior", *await senior_bases(db)]
    assert len(codes) == 3
    for code in codes:
        held = await rights_of(db, code)
        assert {"access_control_panel", "view_production", "correct_production"} <= held, code
        assert "manage_production" not in held, code
        sections = (
            await db.execute(
                sa_text("SELECT control_panel_sections FROM roles WHERE code = :c"), {"c": code}
            )
        ).scalar_one()
        assert sections == ["production"], code


async def test_a_bundle_that_marks_defects_today_still_can(db, migration):
    """The clones a director made — the group leader's base among them — held
    the three acts under MANAGE_PRODUCTION yesterday. A bundle that only reads
    the floor gains nothing."""
    db.add_all(
        [
            Role(code="post_t_runs", label_uk="post_t_runs", is_post_base=True),
            Role(code="post_t_reads", label_uk="post_t_reads", is_post_base=True),
        ]
    )
    await db.flush()
    db.add_all(
        [
            RolePermission(role_code="post_t_runs", permission_code="manage_production"),
            RolePermission(role_code="post_t_reads", permission_code="view_production"),
        ]
    )
    await db.flush()

    added = (
        await db.execute(
            sa_text(migration.HOLDERS_ARM),
            {"right": migration.CORRECT_PRODUCTION, "held": migration.MANAGE_PRODUCTION},
        )
    ).scalar_one()

    assert added == 1
    assert "correct_production" in await rights_of(db, "post_t_runs")
    assert "correct_production" not in await rights_of(db, "post_t_reads")


async def test_a_senior_base_gets_its_section_whatever_list_it_had(db, migration):
    """NULL becomes «production» alone; a list the director narrowed keeps
    what it had and gains «production»; a second run adds nothing."""
    base, other = await senior_bases(db)
    await db.execute(
        sa_text(
            "DELETE FROM role_permissions WHERE role_code = :c "
            "AND permission_code IN ('access_control_panel', 'view_production', "
            "'correct_production')"
        ),
        {"c": base},
    )
    await db.execute(
        sa_text("UPDATE roles SET control_panel_sections = NULL WHERE code = :c"), {"c": base}
    )
    await db.execute(
        sa_text("UPDATE roles SET control_panel_sections = ARRAY['print'] WHERE code = :c"),
        {"c": other},
    )
    params = {"posts": migration.SENIOR_POSTS, "senior": migration.SENIOR}

    added = []
    for _ in range(2):
        added.append(
            (
                await db.execute(
                    sa_text(migration.SENIOR_ARM), {**params, "rights": migration.SENIOR_EXTRAS}
                )
            ).scalar_one()
        )
        for sql in (migration.SENIOR_SECTIONS_SET, migration.SENIOR_SECTIONS_ADD):
            await db.execute(sa_text(sql), {**params, "section": migration.SECTION})

    assert added == [3, 0]
    assert set(migration.SENIOR_EXTRAS) <= await rights_of(db, base)
    rows = await db.execute(
        sa_text("SELECT code, control_panel_sections FROM roles WHERE code IN (:a, :b)"),
        {"a": base, "b": other},
    )
    assert dict(rows.tuples().all()) == {base: ["production"], other: ["print", "production"]}


async def test_a_card_ticked_by_hand_gets_the_same_tick(db, make_worker, migration):
    """A person given or refused MANAGE_PRODUCTION by name: given or refused
    the corrections the same way, once."""
    given = await make_worker("worker", granted_permissions=["manage_production"])
    refused = await make_worker("sub_admin", revoked_permissions=["manage_production"])
    untouched = await make_worker("worker", granted_permissions=["view_production"])

    for _ in range(2):
        for column in migration.CARD_COLUMNS:
            await db.execute(
                sa_text(migration.CARD_ARM.format(column=column)),
                {"right": migration.CORRECT_PRODUCTION, "held": migration.MANAGE_PRODUCTION},
            )

    rows = await db.execute(
        sa_text(
            "SELECT id, granted_permissions, revoked_permissions FROM workers "
            "WHERE id IN (:a, :b, :c)"
        ),
        {"a": given.id, "b": refused.id, "c": untouched.id},
    )
    arrays = {row[0]: (list(row[1] or []), list(row[2] or [])) for row in rows.all()}
    assert arrays[given.id] == (["manage_production", "correct_production"], [])
    assert arrays[refused.id] == ([], ["manage_production", "correct_production"])
    assert arrays[untouched.id] == (["view_production"], [])
