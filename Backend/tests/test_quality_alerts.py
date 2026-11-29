"""Quality that signals itself («АВ-1», P-78, 06.11.2026).

A defect's maker over the window, the pack's article over the window, and a
table's refused scans in a row -- each told at the moment of its event, once,
to whoever reaches the person (or runs production), and kept as a
`quality_alerts` row «Якість» lists. The thresholds live on
`production_settings` and are journaled when they move.

The checks are called here with the test's own session: in the application
they run detached in a session of their own, which the autouse
`quality_checks_scheduled` fixture stands in for.
"""

import contextlib
import sys
import uuid
from datetime import timedelta

import pytest
import pytest_asyncio
from sqlalchemy import select
from sqlalchemy import text as sa_text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

import services.production_service as production
import services.quality_alerts as quality_alerts
from core.errors import ValidationError
from core.redis_client import redis_client
from core.serials import mint_serial
from core.stealth import HIDDEN_NAME
from core.timeutils import now_kyiv
from database.models import (
    AdminActionLog,
    BatteryConfig,
    BatteryUnit,
    QualityAlert,
    ScanRefusal,
    StageEvent,
    Workplace,
)
from services import scan_refusals
from services.ws_manager import manager

pytestmark = pytest.mark.db

DIRECTOR = "/api/v1/director"
WELDING = "Зварювання"


@pytest.fixture(autouse=True)
def quiet_topics(monkeypatch):
    async def swallow(topic: str, reason: str) -> None:
        return None

    monkeypatch.setattr(manager, "notify_topic", swallow)


@pytest_asyncio.fixture(autouse=True)
async def fresh_keys():
    for prefix in ("quality_alert:*", "refusal_streak:*"):
        async for key in redis_client.scan_iter(prefix):
            await redis_client.delete(key)


@pytest.fixture
def told(monkeypatch):
    """Every message a check would send: (chats, text, keyboard).

    No FRONTEND_URL, so the text is the line alone; the test about the button
    sets one.
    """
    import services.telegram_service as tg

    monkeypatch.setattr(tg, "FRONTEND_URL", "")
    messages: list[tuple[set[str], str, dict | None]] = []

    async def record(chat_ids, text, document=None, *, reply_markup=None):
        messages.append((set(chat_ids), text, reply_markup))

    monkeypatch.setattr(quality_alerts, "notify_chats", record)
    return messages


def to(messages, chat: str) -> list[str]:
    return [body for chats, body, _ in messages if chat in chats]


@pytest_asyncio.fixture
async def thresholds(db):
    settings = await production.ensure_settings(db)
    settings.defect_alert_percent = 10
    settings.defect_alert_window_days = 7
    settings.refusal_streak = 3
    await db.flush()
    return settings


async def make_workplace(db, kind: str = "welding") -> Workplace:
    workplace = Workplace(
        code=f"av_{uuid.uuid4().hex[:10]}",
        station_kind=kind,
        label_uk=f"Стіл {uuid.uuid4().hex[:4]}",
        is_active=True,
    )
    db.add(workplace)
    await db.flush()
    return workplace


async def make_battery(db) -> BatteryConfig:
    battery = BatteryConfig(name=f"PRO-AV-{uuid.uuid4().hex[:8]}", norm=4)
    db.add(battery)
    await db.flush()
    return battery


async def welded(db, battery, worker, table, *, minutes_ago: int = 60) -> BatteryUnit:
    """A pack welded at `table` by `worker` (None: nobody was bound)."""
    n = (await db.execute(sa_text("SELECT nextval('battery_unit_serial_seq')"))).scalar_one()
    unit = BatteryUnit(
        serial=mint_serial(int(n)),
        battery_id=battery.id,
        current_stage="welded",
        rework_pass=1,
        created_at=now_kyiv(),
    )
    db.add(unit)
    await db.flush()
    db.add(
        StageEvent(
            unit_id=unit.id,
            stage="welded",
            pass_no=1,
            worker_id=worker.id if worker is not None else None,
            specialization_code=worker.specialization if worker is not None else None,
            workplace_id=table.id,
            scanned_at=now_kyiv() - timedelta(minutes=minutes_ago),
            source="station",
        )
    )
    await db.flush()
    return unit


async def defect(
    db, unit, testing, *, stage: str | None = WELDING, reason: str | None = None
) -> StageEvent:
    event = StageEvent(
        unit_id=unit.id,
        stage="tested_defect",
        pass_no=1,
        workplace_id=testing.id,
        scanned_at=now_kyiv() - timedelta(minutes=1),
        source="station",
        defect_reason=reason,
        defect_stage=stage,
    )
    db.add(event)
    unit.current_stage = "defect"
    await db.flush()
    return event


async def run(db, units, defects: int, testing, **fields) -> StageEvent:
    """Put `defects` of the packs in defect; the last one's row is returned."""
    last = None
    for unit in units[:defects]:
        last = await defect(db, unit, testing, **fields)
    assert last is not None
    return last


async def alerts_of(db, kind: str, **where) -> list[QualityAlert]:
    clauses = [QualityAlert.kind == kind]
    clauses += [getattr(QualityAlert, field) == value for field, value in where.items()]
    return list((await db.execute(select(QualityAlert).where(*clauses))).scalars().all())


# --------------------------------------------------------------------------
# The person
# --------------------------------------------------------------------------


async def test_the_person_share_at_the_threshold_tells_the_foreman_once_a_day(
    db, make_worker, thresholds, told
):
    """18 welded, 2 of them in defect: 2 of 20, 10,0 % against a 10 % threshold."""
    foreman = await make_worker("sub_admin", tg_chat_id="7810001")
    welder = await make_worker("worker", specialization="welder")
    table, testing = await make_workplace(db), await make_workplace(db, "testing")
    # One card a pack, so the article's own share stays under the floor.
    batteries = [await make_battery(db) for _ in range(18)]
    units = [await welded(db, battery, welder, table) for battery in batteries]
    event = await run(db, units, 2, testing, reason="Пробій")

    assert await quality_alerts.check_defect(event.id, db=db) == 1
    third = await defect(db, units[2], testing)
    assert await quality_alerts.check_defect(third.id, db=db) == 0

    lines = [body for body in to(told, foreman.tg_chat_id) if welder.full_name in body]
    assert len(lines) == 1
    assert "за 7 дн.: 2 з 20 (10,0 %), поріг 10 %." in lines[0]
    assert f"Останній: {batteries[1].name}, Пробій, стіл «{testing.label_uk}», " in lines[0]
    [row] = await alerts_of(db, "person", worker_id=welder.id)
    assert (row.defects, row.total, float(row.percent), row.threshold) == (2, 20, 10.0, 10)
    assert row.recipients == 1
    assert row.window_days == 7


async def test_below_twenty_packs_nothing_is_said(db, make_worker, thresholds, told):
    """17 welded, 2 in defect: 10,5 % -- but 19 packs, under the floor."""
    await make_worker("sub_admin", tg_chat_id="7810002")
    welder = await make_worker("worker", specialization="welder")
    table, testing = await make_workplace(db), await make_workplace(db, "testing")
    units = [await welded(db, await make_battery(db), welder, table) for _ in range(17)]
    event = await run(db, units, 2, testing)

    assert await quality_alerts.check_defect(event.id, db=db) == 0
    assert to(told, "7810002") == []
    assert await alerts_of(db, "person", worker_id=welder.id) == []


async def test_below_the_percent_nothing_is_said(db, make_worker, thresholds, told):
    await make_worker("sub_admin", tg_chat_id="7810003")
    welder = await make_worker("worker", specialization="welder")
    table, testing = await make_workplace(db), await make_workplace(db, "testing")
    units = [await welded(db, await make_battery(db), welder, table) for _ in range(30)]
    event = await run(db, units, 2, testing)

    assert await quality_alerts.check_defect(event.id, db=db) == 0
    assert to(told, "7810003") == []


async def test_a_scan_outside_the_window_is_not_counted(
    db, make_worker, thresholds, told, monkeypatch
):
    """A one-day window: yesterday's welds do not make today's twenty."""
    # A one-day window is one calendar day, and the helpers place the fresh
    # welds an hour back: between 00:00 and 01:00 Kyiv they fell into
    # yesterday and the test failed (deploy run 426, 17.11.2026 00:19). The
    # whole case runs at a fixed noon of a past day instead of the real clock.
    moment = (now_kyiv() - timedelta(days=1)).replace(hour=12, minute=0, second=0, microsecond=0)
    monkeypatch.setattr(sys.modules[__name__], "now_kyiv", lambda: moment)
    thresholds.defect_alert_window_days = 1
    await db.flush()
    await make_worker("sub_admin", tg_chat_id="7810004")
    welder = await make_worker("worker", specialization="welder")
    table, testing = await make_workplace(db), await make_workplace(db, "testing")
    old = [
        await welded(db, await make_battery(db), welder, table, minutes_ago=60 * 48)
        for _ in range(16)
    ]
    fresh = [await welded(db, await make_battery(db), welder, table) for _ in range(2)]
    await defect(db, fresh[0], testing)
    event = await defect(db, fresh[1], testing)

    defects, total, share = await quality_alerts.person_share(
        db, welder.id, *quality_alerts._window(moment, 1)[1:]
    )
    assert (defects, total) == (2, 4)
    assert share == 50.0
    assert await quality_alerts.check_defect(event.id, db=db, now=moment) == 0
    assert old


async def test_a_defect_that_names_no_maker_is_nobodys_signal(db, make_worker, thresholds, told):
    """«ВТК» names nobody (`producer_stage`), so no person is told about."""
    await make_worker("sub_admin", tg_chat_id="7810005")
    welder = await make_worker("worker", specialization="welder")
    table, testing = await make_workplace(db), await make_workplace(db, "testing")
    units = [await welded(db, await make_battery(db), welder, table) for _ in range(18)]
    event = await run(db, units, 2, testing, stage="ВТК")

    assert await quality_alerts.check_defect(event.id, db=db) == 0
    assert await alerts_of(db, "person", worker_id=welder.id) == []


async def test_redis_down_sends_nothing(db, make_worker, thresholds, told, monkeypatch):
    await make_worker("sub_admin", tg_chat_id="7810006")
    welder = await make_worker("worker", specialization="welder")
    table, testing = await make_workplace(db), await make_workplace(db, "testing")
    units = [await welded(db, await make_battery(db), welder, table) for _ in range(18)]
    event = await run(db, units, 2, testing)

    async def broken(*args, **kwargs):
        raise ConnectionError("redis is down")

    monkeypatch.setattr(quality_alerts.redis_client, "set", broken)

    assert await quality_alerts.check_defect(event.id, db=db) == 0
    assert to(told, "7810006") == []
    assert await alerts_of(db, "person", worker_id=welder.id) == []


async def test_a_senior_hears_about_his_own_trade_only(db, make_worker, thresholds, told):
    await make_worker("senior", specialization="senior_welder", tg_chat_id="7810011")
    await make_worker("senior", specialization="senior_solderer", tg_chat_id="7810012")
    maker = await make_worker("worker", specialization="welder")
    table, testing = await make_workplace(db), await make_workplace(db, "testing")
    units = [await welded(db, await make_battery(db), maker, table) for _ in range(18)]
    event = await run(db, units, 2, testing)

    await quality_alerts.check_defect(event.id, db=db)

    assert [body for body in to(told, "7810011") if maker.full_name in body]
    assert not [body for body in to(told, "7810012") if maker.full_name in body]


async def test_nobody_is_told_about_himself(db, make_worker, thresholds, told):
    """A production holder hears about everybody -- except his own defects."""
    await make_worker("sub_admin", tg_chat_id="7810015")
    maker = await make_worker("sub_admin", specialization="welder", tg_chat_id="7810016")
    table, testing = await make_workplace(db), await make_workplace(db, "testing")
    units = [await welded(db, await make_battery(db), maker, table) for _ in range(18)]
    event = await run(db, units, 2, testing)

    await quality_alerts.check_defect(event.id, db=db)

    assert [body for body in to(told, "7810015") if maker.full_name in body]
    assert not [body for body in to(told, "7810016") if maker.full_name in body]


async def test_the_line_carries_the_panel_button_or_the_address(
    db, make_worker, thresholds, told, monkeypatch
):
    import services.telegram_service as tg

    monkeypatch.setattr(tg, "FRONTEND_URL", "https://erp.example.org")
    await make_worker("sub_admin", tg_chat_id="7810014")
    welder = await make_worker("worker", specialization="welder")
    table, testing = await make_workplace(db), await make_workplace(db, "testing")
    units = [await welded(db, await make_battery(db), welder, table) for _ in range(18)]
    event = await run(db, units, 2, testing)

    await quality_alerts.check_defect(event.id, db=db)

    [keyboard] = {str(markup) for chats, _, markup in told if "7810014" in chats}
    assert "Відкрити панель" in keyboard
    assert "https://erp.example.org/control-panel" in keyboard

    # A private address: Telegram refuses it in a button, so it rides in the text.
    monkeypatch.setattr(tg, "FRONTEND_URL", "http://192.168.0.109:3000")
    await redis_client.delete(f"quality_alert:person:{welder.id}:{now_kyiv().date()}")
    told.clear()
    await quality_alerts.check_defect(event.id, db=db)

    [(_, body, markup)] = [entry for entry in told if "7810014" in entry[0]]
    assert markup is None
    assert body.endswith("\n\n<code>http://192.168.0.109:3000/control-panel</code>")


# --------------------------------------------------------------------------
# The article
# --------------------------------------------------------------------------


async def test_the_article_share_goes_to_production_with_its_two_causes(
    db, make_worker, thresholds, told
):
    foreman = await make_worker("sub_admin", tg_chat_id="7810021")
    senior = await make_worker("senior", specialization="senior_welder", tg_chat_id="7810022")
    battery = await make_battery(db)
    table, testing = await make_workplace(db), await make_workplace(db, "testing")
    # Nobody was bound for the welds: the article's signal, and no person's.
    units = [await welded(db, battery, None, table) for _ in range(17)]
    await defect(db, units[0], testing, stage="ВТК", reason="Пробій")
    await defect(db, units[1], testing, stage="ВТК", reason="Пробій")
    event = await defect(db, units[2], testing, stage="ВТК", reason=None)

    assert await quality_alerts.check_defect(event.id, db=db) == 1

    [line] = [body for body in to(told, foreman.tg_chat_id) if battery.name in body]
    assert f"Брак по {battery.name} за 7 дн.: 3 з 20 (15,0 %), поріг 10 %." in line
    assert "Причини: Пробій — 2, не вказано — 1." in line
    assert not [body for body in to(told, senior.tg_chat_id) if battery.name in body]
    [row] = await alerts_of(db, "article", battery_id=battery.id)
    assert (row.defects, row.total, row.worker_id) == (3, 20, None)

    again = await defect(db, units[3], testing, stage="ВТК")
    assert await quality_alerts.check_defect(again.id, db=db) == 0


async def test_three_scans_of_one_pack_are_one_pack_built(db, make_worker, thresholds):
    battery = await make_battery(db)
    table = await make_workplace(db)
    unit = await welded(db, battery, None, table)
    for stage in ("assembled", "soldered"):
        db.add(
            StageEvent(
                unit_id=unit.id,
                stage=stage,
                pass_no=1,
                workplace_id=table.id,
                scanned_at=now_kyiv() - timedelta(minutes=30),
                source="station",
            )
        )
    await db.flush()

    _, start, end = quality_alerts._window(now_kyiv(), 7)
    defects, total, share, reasons = await quality_alerts.article_share(db, battery.id, start, end)

    assert (defects, total, share, reasons) == (0, 1, 0.0, [])


# --------------------------------------------------------------------------
# The streak
# --------------------------------------------------------------------------


@pytest.fixture
def at_noon(monkeypatch):
    """The streak cases run at a fixed noon of a past day, not the real clock.

    A streak never runs over midnight, and the helpers place the refusals minutes
    back: between 00:00 and 00:10 Kyiv the early ones fell into yesterday and the
    count came up short (dev gate 629, 18.11.2026 00:08). The helpers here and
    the service both read the pinned moment.
    """
    moment = (now_kyiv() - timedelta(days=1)).replace(hour=12, minute=0, second=0, microsecond=0)
    monkeypatch.setattr(sys.modules[__name__], "now_kyiv", lambda: moment)
    monkeypatch.setattr(quality_alerts, "now_kyiv", lambda: moment)
    return moment


async def refused(
    db, table, holder=None, *, route="scan", reason="duplicate", minutes_ago=1, detail=None
):
    db.add(
        ScanRefusal(
            workplace_id=table.id,
            workplace_code=table.code,
            worker_id=holder.id if holder is not None else None,
            worker_name=holder.full_name if holder is not None else None,
            route=route,
            reason=reason,
            detail=detail or f"Виріб уже відскановано {uuid.uuid4().hex[:4]}",
            at=now_kyiv() - timedelta(minutes=minutes_ago),
        )
    )
    await db.flush()


async def test_three_refusals_in_a_row_tell_the_holders_foremen_once(
    db, make_worker, thresholds, told, at_noon
):
    senior = await make_worker("senior", specialization="senior_welder", tg_chat_id="7810031")
    other = await make_worker("senior", specialization="senior_solderer", tg_chat_id="7810032")
    welder = await make_worker("worker", specialization="welder")
    table = await make_workplace(db)
    await refused(db, table, welder, minutes_ago=5)
    await refused(db, table, welder, reason="stage", minutes_ago=4)
    assert await quality_alerts.check_streak(table.id, db=db) == 0
    await refused(db, table, welder, minutes_ago=3)

    assert await quality_alerts.check_streak(table.id, db=db) >= 1
    await refused(db, table, welder, minutes_ago=2)
    assert await quality_alerts.check_streak(table.id, db=db) == 0

    [line] = to(told, senior.tg_chat_id)
    assert line.startswith(f"Стіл «{table.label_uk}»: 3 відмови поспіль (дублікат — 2, ")
    assert "не той етап — 1). Остання: «Виріб уже відскановано" in line
    assert line.endswith("». Підійдіть.")
    assert to(told, other.tg_chat_id) == []
    [row] = await alerts_of(db, "streak", workplace_id=table.id)
    assert (row.defects, row.threshold, row.worker_id, row.total) == (3, 3, welder.id, None)


async def test_the_streak_counts_the_scan_door_only_and_never_rate(
    db, make_worker, thresholds, told, at_noon
):
    await make_worker("sub_admin", tg_chat_id="7810033")
    table = await make_workplace(db)
    await refused(db, table, minutes_ago=5)
    await refused(db, table, route="test-result", minutes_ago=4)
    await refused(db, table, route="station-badge", reason="badge", minutes_ago=3)
    await refused(db, table, reason="rate", minutes_ago=2)
    await refused(db, table, minutes_ago=1)

    assert await quality_alerts.check_streak(table.id, db=db) == 0
    assert to(told, "7810033") == []


async def test_an_accepted_scan_starts_the_count_again(db, make_worker, thresholds, told, at_noon):
    await make_worker("sub_admin", tg_chat_id="7810034")
    welder = await make_worker("worker", specialization="welder")
    table = await make_workplace(db)
    await refused(db, table, minutes_ago=10)
    await refused(db, table, minutes_ago=9)
    await welded(db, await make_battery(db), welder, table, minutes_ago=8)
    await refused(db, table, minutes_ago=7)
    await refused(db, table, minutes_ago=6)

    assert await quality_alerts.check_streak(table.id, db=db) == 0

    await refused(db, table, minutes_ago=5)
    assert await quality_alerts.check_streak(table.id, db=db) >= 1
    assert len(to(told, "7810034")) == 1


async def test_a_free_table_is_told_to_production(db, make_worker, thresholds, told, at_noon):
    foreman = await make_worker("sub_admin", tg_chat_id="7810035")
    senior = await make_worker("senior", specialization="senior_welder", tg_chat_id="7810036")
    table = await make_workplace(db)
    for minutes in (3, 2, 1):
        await refused(db, table, minutes_ago=minutes)

    await quality_alerts.check_streak(table.id, db=db)

    assert len(to(told, foreman.tg_chat_id)) == 1
    assert to(told, senior.tg_chat_id) == []


async def test_a_refused_scan_schedules_the_streak_check_and_a_rate_does_not(
    db, quality_checks_scheduled, monkeypatch
):
    table = await make_workplace(db)

    @contextlib.asynccontextmanager
    async def same_connection():
        session = AsyncSession(
            bind=db.bind, expire_on_commit=False, join_transaction_mode="create_savepoint"
        )
        try:
            yield session
        finally:
            await session.close()

    monkeypatch.setattr(scan_refusals, "open_session", same_connection)
    body = {"workplace_code": table.code, "serial": "0000000001"}

    await scan_refusals.keep(scan_refusals.ROUTE_SCAN, scan_refusals.DUPLICATE, "так", body)
    await scan_refusals.keep(scan_refusals.ROUTE_TEST, scan_refusals.DUPLICATE, "так", body)
    await scan_refusals.keep(scan_refusals.ROUTE_SCAN, scan_refusals.RATE, "так", body)

    assert [entry for entry in quality_checks_scheduled if entry[0] == "streak"] == [
        ("streak", table.id)
    ]


async def test_a_marked_defect_schedules_the_share_check(db, make_worker, quality_checks_scheduled):
    director = await make_worker("super_admin")
    welder = await make_worker("worker", specialization="welder")
    unit = await welded(db, await make_battery(db), welder, await make_workplace(db))

    await production.mark_defect(db, unit.serial, None, WELDING, director)

    event = (
        await db.execute(
            select(StageEvent).where(
                StageEvent.unit_id == unit.id, StageEvent.stage == "tested_defect"
            )
        )
    ).scalar_one()
    assert ("defect", event.id) in quality_checks_scheduled


# --------------------------------------------------------------------------
# The thresholds
# --------------------------------------------------------------------------


async def test_the_thresholds_are_stored_and_journaled_by_what_moved(db, make_worker, thresholds):
    foreman = await make_worker("sub_admin")

    view = await production.set_quality_alerts(db, 12, 7, 4, foreman)

    assert view == {
        "defect_alert_percent": 12,
        "defect_alert_window_days": 7,
        "refusal_streak": 4,
        "min_packs": quality_alerts.QUALITY_ALERT_MIN_PACKS,
    }
    lines = (
        (
            await db.execute(
                select(AdminActionLog.description).where(
                    AdminActionLog.admin_name == foreman.full_name
                )
            )
        )
        .scalars()
        .all()
    )
    assert lines == ["Сигнали якості: поріг браку 10 → 12 %; відмов поспіль 3 → 4"]

    await production.set_quality_alerts(db, 12, 7, 4, foreman)
    assert (
        len(
            (
                await db.execute(
                    select(AdminActionLog.id).where(AdminActionLog.admin_name == foreman.full_name)
                )
            ).all()
        )
        == 1
    )


@pytest.mark.parametrize(
    ("values", "sentence"),
    [
        ((0, 7, 3), production.DEFECT_ALERT_PERCENT_OUT_OF_RANGE),
        ((51, 7, 3), production.DEFECT_ALERT_PERCENT_OUT_OF_RANGE),
        ((10, 0, 3), production.DEFECT_ALERT_WINDOW_OUT_OF_RANGE),
        ((10, 32, 3), production.DEFECT_ALERT_WINDOW_OUT_OF_RANGE),
        ((10, 7, 1), production.REFUSAL_STREAK_OUT_OF_RANGE),
        ((10, 7, 11), production.REFUSAL_STREAK_OUT_OF_RANGE),
    ],
)
async def test_a_threshold_outside_its_range_is_refused_by_name(
    db, make_worker, thresholds, values, sentence
):
    foreman = await make_worker("sub_admin")

    with pytest.raises(ValidationError) as refusal:
        await production.set_quality_alerts(db, *values, foreman)

    assert str(refusal.value.detail) == sentence


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE production_settings SET defect_alert_percent = 0",
        "UPDATE production_settings SET defect_alert_percent = 51",
        "UPDATE production_settings SET defect_alert_window_days = 32",
        "UPDATE production_settings SET refusal_streak = 1",
        "UPDATE production_settings SET idle_after_minutes = 14",
    ],
)
async def test_the_schema_refuses_what_the_service_refuses(db, thresholds, statement):
    with pytest.raises(IntegrityError):
        async with db.begin_nested():
            await db.execute(sa_text(statement))


async def test_the_card_reads_and_saves_through_the_routes(
    db, client, make_worker, auth_cookie, thresholds
):
    foreman = await make_worker("sub_admin")
    senior = await make_worker("senior", specialization="senior_welder")
    db.add(QualityAlert(kind="streak", defects=3, threshold=3, text="Стіл «А»: 3 відмови"))
    await db.flush()

    read = await client.get(f"{DIRECTOR}/quality/alerts", headers=auth_cookie(foreman))
    saved = await client.put(
        f"{DIRECTOR}/quality/alerts",
        json={"defect_alert_percent": 15, "defect_alert_window_days": 14, "refusal_streak": 5},
        headers=auth_cookie(foreman),
    )
    bad = await client.put(
        f"{DIRECTOR}/quality/alerts",
        json={"defect_alert_percent": 60, "defect_alert_window_days": 14, "refusal_streak": 5},
        headers=auth_cookie(foreman),
    )
    refused_senior = await client.put(
        f"{DIRECTOR}/quality/alerts",
        json={"defect_alert_percent": 15, "defect_alert_window_days": 14, "refusal_streak": 5},
        headers=auth_cookie(senior),
    )

    assert read.status_code == 200, read.text
    data = read.json()["data"]
    assert data["settings"] == {
        "defect_alert_percent": 10,
        "defect_alert_window_days": 7,
        "refusal_streak": 3,
        "min_packs": 20,
    }
    assert any(row["text"] == "Стіл «А»: 3 відмови" for row in data["alerts"]["rows"])
    assert saved.status_code == 200, saved.text
    assert saved.json()["data"]["refusal_streak"] == 5
    assert bad.status_code == 422
    assert production.DEFECT_ALERT_PERCENT_OUT_OF_RANGE in bad.text
    assert refused_senior.status_code == 403


async def test_the_list_route_is_bounded_like_the_analytics(client, make_worker, auth_cookie):
    foreman = await make_worker("sub_admin")

    reversed_ = await client.get(
        f"{DIRECTOR}/quality/alerts?start_date=2026-11-06&end_date=2026-11-01",
        headers=auth_cookie(foreman),
    )
    too_long = await client.get(
        f"{DIRECTOR}/quality/alerts?start_date=2025-01-01&end_date=2026-11-01",
        headers=auth_cookie(foreman),
    )

    assert reversed_.status_code == 422
    assert "Початок періоду пізніше за кінець" in reversed_.text
    assert too_long.status_code == 422
    assert "Період не може перевищувати рік" in too_long.text


# --------------------------------------------------------------------------
# Stealth: a hidden card is «приховано» below the gate («И-6j», «КЯ-10»)
# --------------------------------------------------------------------------


async def test_the_list_masks_a_maker_hidden_after_his_signal_below_the_gate(
    db, client, make_worker, auth_cookie, thresholds, told
):
    """VIEW_ALL_LOGS is granted by post («Ч»): a foreman holds it below the stealth gate.

    The kept sentence named the maker when it was sent; hidden since, he is
    «приховано» in the name and in the sentence, and his id is not in the row.
    """
    foreman = await make_worker("sub_admin", tg_chat_id="7810041")
    boss = await make_worker("shift_lead")
    welder = await make_worker("worker", specialization="welder", full_name="Тихий Остап АВ")
    table, testing = await make_workplace(db), await make_workplace(db, "testing")
    batteries = [await make_battery(db) for _ in range(18)]
    units = [await welded(db, battery, welder, table) for battery in batteries]
    event = await run(db, units, 2, testing, reason="Пробій")
    assert await quality_alerts.check_defect(event.id, db=db) >= 1
    [alert] = await alerts_of(db, "person", worker_id=welder.id)
    assert "Тихий Остап АВ" in alert.text
    welder.is_hidden = True
    await db.flush()

    masked = await client.get(f"{DIRECTOR}/quality/alerts", headers=auth_cookie(foreman))
    shown = await client.get(f"{DIRECTOR}/quality/alerts", headers=auth_cookie(boss))

    assert masked.status_code == 200, masked.text
    [row] = [r for r in masked.json()["data"]["alerts"]["rows"] if r["id"] == alert.id]
    assert row["full_name"] == HIDDEN_NAME
    assert row["text"].startswith(f"Брак у {HIDDEN_NAME} за 7 дн.")
    assert "Тихий" not in str(row)
    assert "worker_id" not in row
    assert shown.status_code == 200, shown.text
    [plain] = [r for r in shown.json()["data"]["alerts"]["rows"] if r["id"] == alert.id]
    assert plain["full_name"] == "Тихий Остап АВ"
    assert plain["text"] == alert.text


async def test_a_streak_whose_last_sentence_names_a_hidden_card_says_and_keeps_the_mask(
    db, make_worker, thresholds, told, at_noon
):
    foreman = await make_worker("sub_admin", tg_chat_id="7810042")
    await make_worker("worker", full_name="Тихий Остап АВ", is_hidden=True)
    welder = await make_worker("worker", specialization="welder")
    table = await make_workplace(db)
    await refused(db, table, welder, minutes_ago=5)
    await refused(db, table, welder, minutes_ago=4)
    await refused(
        db,
        table,
        welder,
        minutes_ago=3,
        detail="Цей номер уже відсканований на цьому етапі о 10:14, Тихий Остап АВ.",
    )

    assert await quality_alerts.check_streak(table.id, db=db) >= 1

    [line] = to(told, foreman.tg_chat_id)
    assert f"о 10:14, {HIDDEN_NAME}.»" in line
    assert "Тихий" not in line
    [row] = await alerts_of(db, "streak", workplace_id=table.id)
    assert "Тихий" not in row.text
    assert f"о 10:14, {HIDDEN_NAME}.»" in row.text
