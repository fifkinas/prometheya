"""The director's digest («АВ-3», P-78, 06.11.2026).

One Telegram message at 18:00 Monday to Saturday, and the week on Monday at
08:00: output, the norm median, defects, refused scans, attendance, the idle and
quality signals, the stock that runs short -- each figure read where the panel
reads it. Sent once per period and day (Redis NX), to the weekly defect
report's pair of rights, and sent anyway when Redis is down.

The days are fixed far from today, so nothing else in the database falls on
them; every test runs in the fixture's rolled-back transaction.
"""

import uuid
from datetime import date, datetime, time
from decimal import Decimal

import pytest
import pytest_asyncio
from sqlalchemy import text as sa_text

import services.day_digest as day_digest
import services.stock_prediction as stock_prediction
from core.redis_client import redis_client
from core.serials import mint_serial
from core.timeutils import KYIV_TZ
from database.models import (
    Attendance,
    BatteryConfig,
    BatteryUnit,
    Material,
    QualityAlert,
    ScanRefusal,
    StageEvent,
    Workplace,
)
from services import idle_watch

pytestmark = pytest.mark.db

TUESDAY = date(2026, 3, 10)
MONDAY = date(2026, 3, 9)
NEXT_MONDAY = date(2026, 3, 16)
EMPTY_TUESDAY = date(2026, 2, 3)


@pytest_asyncio.fixture(autouse=True)
async def fresh_keys():
    for pattern in ("digest:*", "idle_notice:count:2026-0[23]-*"):
        async for key in redis_client.scan_iter(pattern):
            await redis_client.delete(key)


@pytest.fixture
def sent(monkeypatch):
    """Every digest sent: (chats, text, keyboard). No FRONTEND_URL, so no button."""
    import services.telegram_service as tg

    monkeypatch.setattr(tg, "FRONTEND_URL", "")
    messages: list[tuple[set[str], str, dict | None]] = []

    async def record(chat_ids, text, document=None, *, reply_markup=None):
        messages.append((set(chat_ids), text, reply_markup))

    monkeypatch.setattr(day_digest, "notify_chats", record)
    return messages


def at(day: date, hour: int, minute: int = 0) -> datetime:
    return datetime.combine(day, time(hour, minute), tzinfo=KYIV_TZ)


def line(text: str, head: str) -> str:
    found = [row for row in text.splitlines() if row.startswith(head)]
    assert len(found) == 1, text
    return found[0]


async def make_table(db, kind: str = "welding") -> Workplace:
    table = Workplace(
        code=f"dg_{uuid.uuid4().hex[:10]}",
        station_kind=kind,
        label_uk=f"Стіл {uuid.uuid4().hex[:4]}",
        is_active=True,
    )
    db.add(table)
    await db.flush()
    return table


async def make_battery(db, **norms) -> BatteryConfig:
    battery = BatteryConfig(name=f"PRO-DG-{uuid.uuid4().hex[:8]}", **norms)
    db.add(battery)
    await db.flush()
    return battery


async def scan(db, battery, worker, table, stage, moment, unit=None) -> BatteryUnit:
    """One scan of `stage`; a new pack unless `unit` is given."""
    if unit is None:
        n = (await db.execute(sa_text("SELECT nextval('battery_unit_serial_seq')"))).scalar_one()
        unit = BatteryUnit(
            serial=mint_serial(int(n)),
            battery_id=battery.id,
            current_stage=stage,
            rework_pass=1,
            created_at=moment,
        )
        db.add(unit)
        await db.flush()
    db.add(
        StageEvent(
            unit_id=unit.id,
            stage=stage,
            pass_no=1,
            worker_id=worker.id if worker is not None else None,
            specialization_code=worker.specialization if worker is not None else None,
            workplace_id=table.id,
            scanned_at=moment,
            source="station",
            defect_stage="Зварювання" if stage == "tested_defect" else None,
        )
    )
    unit.current_stage = {"tested_defect": "defect", "tested_ok": "ready"}.get(stage, stage)
    await db.flush()
    return unit


async def refusal(db, table, moment) -> None:
    db.add(
        ScanRefusal(
            workplace_id=table.id,
            workplace_code=table.code,
            route="scan",
            reason="duplicate",
            detail=f"Виріб уже відскановано {uuid.uuid4().hex[:4]}",
            at=moment,
        )
    )
    await db.flush()


async def quality_signal(db, moment) -> None:
    db.add(
        QualityAlert(
            at=moment,
            kind="person",
            defects=2,
            total=20,
            percent=Decimal("10.0"),
            threshold=10,
            text="Частка браку перевищила поріг",
            recipients=1,
        )
    )
    await db.flush()


async def statement(db, make_worker, make_shift, day, present, absent) -> None:
    """A submitted shift of `day` marking `present` and `absent`."""
    foreman = await make_worker("sub_admin")
    shift = await make_shift(foreman, status="closed", date=day)
    for worker in present:
        db.add(Attendance(shift_id=shift.id, worker_id=worker.id, is_present=True, hours=9))
    for worker in absent:
        db.add(Attendance(shift_id=shift.id, worker_id=worker.id, is_present=False, hours=0))
    await db.flush()


async def a_day_of_work(db, make_worker, make_shift, day) -> list:
    """Four packs welded, two soldered, one passed, one in defect; two refusals,
    a statement of two present out of three, three idle notices, one signal."""
    welder = await make_worker("worker", specialization="welder")
    solderer = await make_worker("worker", specialization="welder")
    away = await make_worker("worker", specialization="welder")
    battery = await make_battery(db, norm_weld=4)
    welding, soldering = await make_table(db), await make_table(db, "soldering")
    testing = await make_table(db, "testing")
    units = [await scan(db, battery, welder, welding, "welded", at(day, 9, n)) for n in range(4)]
    for unit in units[:2]:
        await scan(db, battery, solderer, soldering, "soldered", at(day, 11), unit)
    await scan(db, battery, None, testing, "tested_ok", at(day, 14), units[0])
    await scan(db, battery, None, testing, "tested_defect", at(day, 14, 5), units[1])
    await refusal(db, welding, at(day, 10))
    await refusal(db, welding, at(day, 10, 30))
    await quality_signal(db, at(day, 12))
    await statement(db, make_worker, make_shift, day, [welder, solderer], [away])
    await redis_client.set(idle_watch.count_key(day.isoformat()), "3")
    return [welder, solderer, away]


# --------------------------------------------------------------------------
# The text
# --------------------------------------------------------------------------


async def test_the_day_reads_every_figure_from_its_reader(db, make_worker, make_shift):
    await a_day_of_work(db, make_worker, make_shift, TUESDAY)
    # Noise the day must not read: a refusal and a signal the day before.
    other = await make_table(db)
    await refusal(db, other, at(MONDAY, 10))
    await quality_signal(db, at(MONDAY, 12))
    out = Material(name=f"Нікель {uuid.uuid4().hex[:6]}", unit="м", current_stock=Decimal(0))
    full = Material(name=f"Термоусадка {uuid.uuid4().hex[:6]}", unit="м", current_stock=Decimal(50))
    db.add_all([out, full])
    await db.flush()

    text = await day_digest.compose(db, TUESDAY)

    assert text.splitlines()[0] == "<b>Підсумок 10.03</b>"
    assert len(text.splitlines()) <= 14
    assert (
        line(text, "Виготовлено:")
        == "Виготовлено: 4 пакети - зібрано 0, зварено 4, запаяно 2, перевірено 1"
    )
    # One defect over seven work scans and itself: 1 of 8, `defect_rate`'s rule.
    assert line(text, "Брак:") == "Брак: 1 (12,5 %)"
    assert line(text, "Відмови сканів:") == "Відмови сканів: 2"
    assert line(text, "Явка:") == "Явка: 2 з 3"
    assert line(text, "Простої:") == "Простої: 3 сигнали, сигнали якості: 1"
    assert line(text, "Норма:").startswith("Норма: медіана ")
    stock = line(text, "Склад:")
    assert out.name in stock
    assert full.name not in stock


async def test_the_norm_is_the_median_over_people_with_the_normless_apart(db, make_worker):
    """4, 2 and 6 welds against a norm of 4: 100, 50 and 150 %, the median 100."""
    battery = await make_battery(db, norm_weld=4)
    normless = await make_battery(db)
    table = await make_table(db)
    for count in (4, 2, 6):
        welder = await make_worker("worker", specialization="welder")
        for n in range(count):
            await scan(db, battery, welder, table, "welded", at(TUESDAY, 9, n))
    stray = await make_worker("worker", specialization="welder")
    await scan(db, normless, stray, table, "welded", at(TUESDAY, 10))

    text = await day_digest.compose(db, TUESDAY)

    assert line(text, "Норма:") == "Норма: медіана 100 % по 3 людях, нижче 80 %: 1, без норми: 1"


async def test_an_empty_day_says_so_instead_of_zeros(db):
    text = await day_digest.compose(db, EMPTY_TUESDAY)

    assert line(text, "Виготовлено:") == "Виготовлено: сканів виробітку не було"
    assert line(text, "Норма:") == "Норма: виробітку з нормою не було"
    assert line(text, "Брак:") == "Брак: 0"
    assert line(text, "Відмови сканів:") == "Відмови сканів: 0"
    assert line(text, "Явка:") == "Явка: зданих відомостей немає"
    assert line(text, "Простої:") == "Простої: 0 сигналів, сигнали якості: 0"


async def test_the_idle_line_says_when_redis_cannot_count(db, monkeypatch):
    async def down(*args, **kwargs):
        raise ConnectionError("redis down")

    monkeypatch.setattr(redis_client, "get", down)

    text = await day_digest.compose(db, EMPTY_TUESDAY)

    assert line(text, "Простої:") == "Простої: лічильник недоступний, сигнали якості: 0"


def test_the_stock_line_escapes_names_and_counts_past_five():
    alerts = [
        stock_prediction.StockAlert(name, "м", Decimal(0), None, Decimal(0))
        for name in ("Кабель <2.5>", "Мідь", "Нікель", "Олово", "Припій", "Стрічка", "Термоусадка")
    ]

    stock = day_digest._stock_line(alerts)

    assert stock.startswith("Склад: 7 матеріалів на ≤ 3 дні: ")
    assert "Кабель &lt;2.5&gt;" in stock
    assert stock.endswith(" і ще 2")
    assert day_digest._stock_line([]) == "Склад: нічого не закінчується в найближчі 3 дні"


async def test_the_week_sums_monday_to_saturday_and_heads_with_its_dates(
    db, make_worker, make_shift
):
    await a_day_of_work(db, make_worker, make_shift, MONDAY)
    await a_day_of_work(db, make_worker, make_shift, TUESDAY)
    # The Monday the week digest is sent on is not in the week it reads.
    await a_day_of_work(db, make_worker, make_shift, NEXT_MONDAY)

    text = await day_digest.compose(db, TUESDAY, period="week")

    assert text.splitlines()[0] == "<b>Підсумок тижня 09.03-14.03</b>"
    assert (
        line(text, "Виготовлено:")
        == "Виготовлено: 8 пакетів - зібрано 0, зварено 8, запаяно 4, перевірено 2"
    )
    assert line(text, "Брак:") == "Брак: 2 (12,5 %)"
    assert line(text, "Відмови сканів:") == "Відмови сканів: 4"
    assert line(text, "Явка:") == "Явка: 4 з 6 людино-днів"
    assert line(text, "Простої:") == "Простої: 6 сигналів, сигнали якості: 2"
    assert "людино-днях" in line(text, "Норма:")


def test_the_period_is_the_day_or_monday_to_saturday():
    assert day_digest.period_days(TUESDAY, "day") == (TUESDAY, TUESDAY)
    assert day_digest.period_days(TUESDAY, "week") == (MONDAY, date(2026, 3, 14))
    # A digest sent on Monday at 08:00 is about the week before.
    assert day_digest.digest_day(at(NEXT_MONDAY, 8), "week") == MONDAY
    assert day_digest.digest_day(at(TUESDAY, 18), "day") == TUESDAY


# --------------------------------------------------------------------------
# The sending
# --------------------------------------------------------------------------


async def test_the_digest_goes_to_the_weekly_reports_pair_of_rights(db, make_worker, sent):
    director = await make_worker("super_admin", tg_chat_id="7820001")
    lead = await make_worker("shift_lead", tg_chat_id="7820002")
    foreman = await make_worker("sub_admin", tg_chat_id="7820003")
    senior = await make_worker("senior", specialization="senior_welder", tg_chat_id="7820004")
    welder = await make_worker("worker", specialization="welder", tg_chat_id="7820005")

    told = await day_digest.send_digest(db, now=at(TUESDAY, 18))

    assert len(sent) == 1
    chats, text, _ = sent[0]
    assert told == len(chats)
    assert {director.tg_chat_id, lead.tg_chat_id} <= chats
    # VIEW_ALL_LOGS without the panel, the panel without VIEW_ALL_LOGS, neither.
    assert not {foreman.tg_chat_id, senior.tg_chat_id, welder.tg_chat_id} & chats
    assert text.startswith("<b>Підсумок 10.03</b>")


async def test_a_second_pass_inside_the_grace_sends_nothing(db, make_worker, sent):
    await make_worker("super_admin", tg_chat_id="7820011")

    assert await day_digest.send_digest(db, now=at(TUESDAY, 18)) >= 1
    assert await day_digest.send_digest(db, now=at(TUESDAY, 18, 3)) == 0
    assert len(sent) == 1
    # The week has a key of its own: the day's send does not silence it.
    assert await day_digest.send_digest(db, now=at(NEXT_MONDAY, 8), period="week") >= 1
    assert sent[1][1].startswith("<b>Підсумок тижня 09.03-14.03</b>")


async def test_redis_down_sends_the_digest_anyway(db, make_worker, sent, monkeypatch):
    await make_worker("super_admin", tg_chat_id="7820021")

    async def down(*args, **kwargs):
        raise ConnectionError("redis down")

    monkeypatch.setattr(redis_client, "set", down)

    assert await day_digest.send_digest(db, now=at(TUESDAY, 18)) >= 1
    assert len(sent) == 1


async def test_the_panel_button_opens_the_control_panel(db, make_worker, sent, monkeypatch):
    import services.telegram_service as tg

    monkeypatch.setattr(tg, "FRONTEND_URL", "https://svarog.net.ua")
    await make_worker("super_admin", tg_chat_id="7820031")

    await day_digest.send_digest(db, now=at(TUESDAY, 18))

    _, _, markup = sent[0]
    assert markup is not None
    button = markup["inline_keyboard"][0][0]
    assert button["text"] == "Відкрити панель"
    assert button["url"].endswith("/control-panel")


async def test_a_failure_is_re_raised_for_job_guard(monkeypatch):
    """Invariant 22: the scheduler's own entry opens a session and re-raises."""

    class Handle:
        async def __aenter__(self):
            return object()

        async def __aexit__(self, *exc):
            return False

    async def explode(db, moment, period):
        raise RuntimeError("digest exploded")

    monkeypatch.setattr(day_digest, "AsyncSessionLocal", Handle)
    monkeypatch.setattr(day_digest, "_send", explode)

    with pytest.raises(RuntimeError, match="digest exploded"):
        await day_digest.send_day_digest()


# --------------------------------------------------------------------------
# The 08:45 forecast, split so the digest reads its list
# --------------------------------------------------------------------------


async def test_the_morning_forecast_keeps_its_words(db, make_worker, monkeypatch):
    director = await make_worker("super_admin", tg_chat_id="7820041")
    out = Material(name=f"Нікель {uuid.uuid4().hex[:6]}", unit="м", current_stock=Decimal(0))
    db.add(out)
    await db.flush()
    messages: list[tuple[set[str], str]] = []

    async def record(chat_ids, text, document=None, *, reply_markup=None):
        messages.append((set(chat_ids), text))

    monkeypatch.setattr(stock_prediction, "notify_chats", record)

    await stock_prediction.analyze_stock_and_predict(db)

    assert len(messages) == 1
    chats, text = messages[0]
    assert director.tg_chat_id in chats
    assert text.startswith(
        "🤖 <b>AI ПРОГНОЗ СКЛАДУ</b> 🤖\n\nЧас робити закупівлі! "
        "Наступні матеріали критично закінчуються:\n\n"
    )
    assert f"🚨 <b>{out.name}</b>: ПОВНІСТЮ ЗАКІНЧИВСЯ НА СКЛАДІ!" in text
    assert text.endswith(
        "\n\n<i>Згенеровано автоматично на основі аналізу витрат за останні 7 днів.</i>"
    )
    # The digest reads the same list the morning message is built from.
    names = {alert.name for alert in await stock_prediction.stock_alerts(db)}
    assert out.name in names


def test_a_short_materials_paragraph_reads_as_it_always_did():
    alert = stock_prediction.StockAlert(
        "Кабель <2.5>", "м", Decimal("2"), Decimal("1.5"), Decimal("1.3333")
    )

    assert stock_prediction.alert_line(alert) == (
        "⚠️ <b>Кабель &lt;2.5&gt;</b>: Залишок 2.0 м.\n"
        "📉 Вистачить на <b>1.5 днів</b> (Витрата: 1.3 м/день)."
    )
