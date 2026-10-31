"""A nobody's scan is credited by a senior only as his trade's work («КЯ-17», 31.10.2026).

The push review of `f1c3be57` (finding 2, MEDIUM; plan P-47, card «В-68» ★ a):
`_recredit_refusal` asks `_assert_reached` about the sides it has, and a
nobody's scan has no «before» side -- so a senior with a trade reach could
credit a welded scan nobody signed for to one of his solderers, and the
packs assembled or checked at «ВТК» (no post of their own) to anybody he leads.
The rule: a nobody's scan is the trade's only by its stage. What would go
wrong without each part:

- a senior solderer could hand a nobody's weld to his own people;
- a senior of either trade could credit assembly or «ВТК», which only the
  shift lead or the director sees whole;
- a run of nobody's scans with one stray stage would be half-credited, the
  stray one quietly listed while the rest went through;
- one of the two routes («Зарахувати іншому», «Нічиї скани») could skip the
  rule if it stopped asking `_recredit_refusal`.
"""

import inspect
import uuid
from datetime import timedelta

import pytest
from sqlalchemy import select
from sqlalchemy import text as sa_text

import services.production_service as production
from core.serials import mint_serial
from core.timeutils import KYIV_TZ, now_kyiv
from database.models import (
    AdminActionLog,
    BatteryConfig,
    BatteryUnit,
    StageEvent,
    StageEventCorrection,
    Workplace,
)

pytestmark = pytest.mark.db

API = "/api/v1/production"
REASON = "Працював за столом без входу"
STAGES = ("welded", "soldered", "assembled", "tested_ok")
# The pack's own stage after a verdict is not the event's name.
UNIT_STAGE = {"tested_ok": "ready"}


@pytest.fixture(autouse=True)
def quiet_topics(monkeypatch):
    async def swallow(topic: str, reason: str) -> None:
        return None

    monkeypatch.setattr(production.manager, "notify_topic", swallow)


async def make_table(db) -> Workplace:
    table = Workplace(code=f"n_{uuid.uuid4().hex[:10]}", station_kind="welding", label_uk="n1_0")
    db.add(table)
    await db.flush()
    return table


async def nobodys(db, table, stage: str, minutes_ago: int = 60) -> StageEvent:
    card = BatteryConfig(name=f"NOB-{uuid.uuid4().hex[:8]}", norm=2, norm_weld=2)
    db.add(card)
    await db.flush()
    n = (await db.execute(sa_text("SELECT nextval('battery_unit_serial_seq')"))).scalar_one()
    when = now_kyiv() - timedelta(minutes=minutes_ago)
    unit = BatteryUnit(
        serial=mint_serial(int(n)),
        battery_id=card.id,
        current_stage=UNIT_STAGE.get(stage, stage),
        created_at=when,
    )
    db.add(unit)
    await db.flush()
    event = StageEvent(
        unit_id=unit.id,
        stage=stage,
        pass_no=1,
        worker_id=None,
        specialization_code=None,
        workplace_id=table.id,
        scanned_at=when,
        source="station",
    )
    db.add(event)
    await db.flush()
    return event


async def recredit(client, headers, event: StageEvent, person):
    return await client.post(
        f"{API}/events/{event.id}/recredit",
        json={"worker_id": person.id, "reason": REASON},
        headers=headers,
    )


async def corrections_of(db, events) -> list[StageEventCorrection]:
    rows = await db.execute(
        select(StageEventCorrection).where(
            StageEventCorrection.event_id.in_([e.id for e in events])
        )
    )
    return list(rows.scalars().all())


# --------------------------------------------------------------------------
# One scan, «Зарахувати іншому»
# --------------------------------------------------------------------------


async def test_a_welding_senior_credits_a_nobodys_weld(client, db, make_worker, auth_cookie):
    senior = await make_worker("senior", specialization="senior_welder")
    welder = await make_worker(specialization="welder")
    event = await nobodys(db, await make_table(db), "welded")
    await db.commit()

    resp = await recredit(client, auth_cookie(senior), event, welder)

    assert resp.status_code == 200, resp.text
    await db.refresh(event)
    assert event.worker_id == welder.id


async def test_a_welding_senior_is_refused_a_nobodys_solder(client, db, make_worker, auth_cookie):
    senior = await make_worker("senior", specialization="senior_welder")
    welder = await make_worker(specialization="welder")
    event = await nobodys(db, await make_table(db), "soldered")
    await db.commit()

    resp = await recredit(client, auth_cookie(senior), event, welder)

    assert resp.status_code == 403, resp.text
    assert resp.json()["detail"] == production.RECREDIT_NOBODYS_OTHER_TRADE
    await db.refresh(event)
    assert event.worker_id is None
    assert await corrections_of(db, [event]) == []


@pytest.mark.parametrize("stage", ["assembled", "tested_ok"])
@pytest.mark.parametrize("senior_post", ["senior_welder", "senior_solderer"])
async def test_no_senior_credits_a_nobodys_assembly_or_vtk_scan(
    client, db, make_worker, auth_cookie, stage, senior_post
):
    senior = await make_worker("senior", specialization=senior_post)
    person = await make_worker(specialization=senior_post.removeprefix("senior_"))
    event = await nobodys(db, await make_table(db), stage)
    await db.commit()

    resp = await recredit(client, auth_cookie(senior), event, person)

    assert resp.status_code == 403, resp.text
    assert resp.json()["detail"] == production.RECREDIT_NOBODYS_SHARED_STAGE
    await db.refresh(event)
    assert event.worker_id is None


@pytest.mark.parametrize("role", ["shift_lead", "super_admin"])
async def test_the_plant_reach_credits_a_nobodys_scan_of_every_stage(
    client, db, make_worker, auth_cookie, role
):
    lead = await make_worker(role)
    welder = await make_worker(specialization="welder")
    table = await make_table(db)
    events = [await nobodys(db, table, stage) for stage in STAGES]
    await db.commit()

    answers = [await recredit(client, auth_cookie(lead), event, welder) for event in events]

    assert [r.status_code for r in answers] == [200] * len(STAGES), [r.text for r in answers]
    for event in events:
        await db.refresh(event)
        assert event.worker_id == welder.id


async def test_a_named_scan_keeps_the_two_sided_reach(client, db, make_worker, auth_cookie):
    # A named weld between two welders: a senior welder credits it as before
    # «КЯ-17»; the new rule asks only about a nobody's scan.
    senior = await make_worker("senior", specialization="senior_welder")
    scanned_as = await make_worker(specialization="welder")
    did_it = await make_worker(specialization="welder")
    event = await nobodys(db, await make_table(db), "welded")
    event.worker_id, event.specialization_code = scanned_as.id, "welder"
    await db.commit()

    resp = await recredit(client, auth_cookie(senior), event, did_it)

    assert resp.status_code == 200, resp.text


# --------------------------------------------------------------------------
# A run, «Нічиї скани» («КЯ-13»)
# --------------------------------------------------------------------------


@pytest.mark.parametrize("preview", [True, False])
async def test_a_run_with_one_stray_stage_is_refused_whole(
    client, db, make_worker, auth_cookie, preview
):
    senior = await make_worker("senior", specialization="senior_welder")
    welder = await make_worker(specialization="welder")
    table = await make_table(db)
    events = [
        await nobodys(db, table, "welded", 40),
        await nobodys(db, table, "soldered", 35),
        await nobodys(db, table, "welded", 30),
        await nobodys(db, table, "welded", 25),
    ]
    await db.commit()
    start = (now_kyiv() - timedelta(minutes=45)).astimezone(KYIV_TZ).replace(tzinfo=None)
    end = (now_kyiv() - timedelta(minutes=20)).astimezone(KYIV_TZ).replace(tzinfo=None)

    resp = await client.post(
        f"{API}/unattributed/recredit",
        json={
            "workplace_id": table.id,
            "start": start.isoformat(),
            "end": end.isoformat(),
            "to_worker_id": welder.id,
            "reason": REASON,
            "preview": preview,
        },
        headers=auth_cookie(senior),
    )

    assert resp.status_code == 403, resp.text
    assert resp.json()["detail"] == f"{production.RECREDIT_NOBODYS_OTHER_TRADE}: скан 2 з 4"
    assert await corrections_of(db, events) == []
    for event in events:
        await db.refresh(event)
        assert event.worker_id is None
    journal = await db.execute(
        select(AdminActionLog.description).where(AdminActionLog.admin_name == senior.full_name)
    )
    assert list(journal.scalars()) == []


# --------------------------------------------------------------------------
# Structure: both routes ask the one rule
# --------------------------------------------------------------------------


def test_both_routes_reach_the_one_refusal_and_only_it_asks_the_trade():
    for route in (production.recredit_event, production.recredit_unattributed):
        assert "_recredit_refusal(" in inspect.getsource(route), route.__name__
    source = inspect.getsource(production)
    calls = source.count("_nobodys_scan_refusal(")
    # The definition and the one call inside `_recredit_refusal`.
    assert calls == 2
    assert "_nobodys_scan_refusal(" in inspect.getsource(production._recredit_refusal)
