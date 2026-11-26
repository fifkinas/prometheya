"""
The table's printer is not ready and somebody is told («ПГ-1», P-168 D3).

The alert follows the need, not the silence: a seat, a refused print, and ten
minutes past the start of shift. One message per table and cause in two hours,
to the system and production holders, one chat once; and nothing it does can
fail the seat or the print answer that called it.
"""

import uuid
from datetime import UTC, datetime, time, timedelta

import pytest
from fastapi import HTTPException

import services.print_agent_service as agents
import services.printer_service as ps
import services.production_service as production
import services.telegram_service as tg
from core import printer_registry as registry
from core.printer_registry import PrinterRecord
from core.redis_client import redis_client
from core.timeutils import KYIV_TZ, now_kyiv
from database.models import CanvasDocument, PrintAgent, Printer, Workplace
from database.models import WorkplaceBinding as Binding
from services import day_plan, device_inventory, table_printer_alert, unit_labels

pytestmark = pytest.mark.db

LABEL = "Принтер столу «Місце Збирання 1_1»"
# Thursday 26.11.2026; the shift starts at 08:00 in these tests.
THURSDAY = datetime(2026, 11, 26, 8, 10, tzinfo=KYIV_TZ)
SUNDAY = datetime(2026, 11, 29, 8, 10, tzinfo=KYIV_TZ)


class _Handle:
    def __init__(self, session):
        self._session = session

    async def __aenter__(self):
        return self._session

    async def __aexit__(self, *exc):
        return False


@pytest.fixture(autouse=True)
async def clean_keys():
    """Redis is not rolled back with the test's transaction."""

    async def wipe() -> None:
        async for key in redis_client.scan_iter(f"{table_printer_alert.KEY_PREFIX}:*"):
            await redis_client.delete(key)

    await wipe()
    yield
    await wipe()


@pytest.fixture
def sent(db, monkeypatch):
    """The module reads in the test's session; every Telegram send is kept here."""
    calls: list[tuple[set[str], str]] = []

    async def capture(chats, text):
        calls.append((set(chats), text))

    monkeypatch.setattr(table_printer_alert, "AsyncSessionLocal", lambda: _Handle(db))
    monkeypatch.setattr(tg, "notify_chats", capture)
    return calls


async def settle() -> None:
    await device_inventory.wait_for_deliveries()


async def a_table(
    db, *, seen: datetime | None = None, label: str = "Місце Збирання 1_1", kind: str = "assembly"
) -> tuple[Workplace, PrintAgent, PrinterRecord]:
    """An assembly table with its own station printer; its PC last heard at `seen`."""
    agent = PrintAgent(
        label_uk="",
        hostname=f"station-{uuid.uuid4().hex[:4]}",
        registered_at=datetime.now(UTC) - timedelta(days=5),
        registered_by_name="Тест",
        key_hash=agents._hash_key(agents.new_key()),
        enrolled_at=datetime.now(UTC) - timedelta(days=5),
        last_seen_at=seen if seen is not None else datetime.now(UTC) - timedelta(days=2),
        last_report={"present": True},
    )
    db.add(agent)
    await db.flush()
    code = f"st_{uuid.uuid4().hex[:8]}"
    card = Printer(
        code=code,
        label_uk=LABEL,
        usb_serial="",
        device_fallback="MOCK",
        width_mm=30,
        height_mm=20,
        gap_mm=2,
        darkness=12,
        speed=5,
        transport=ps.TRANSPORT_AGENT,
        agent_id=agent.id,
    )
    db.add(card)
    await db.flush()
    record = PrinterRecord(
        code, LABEL, "", "MOCK", 30, 20, 2, 12, 5, transport=ps.TRANSPORT_AGENT, agent_id=agent.id
    )
    registry._printers[code] = record
    table = Workplace(
        code=f"pg_{uuid.uuid4().hex[:8]}", station_kind=kind, label_uk=label, printer_id=card.id
    )
    db.add(table)
    await db.flush()
    return table, agent, record


async def holders(make_worker):
    """A director (both rights) and a foreman (production only), each with a chat."""
    director = await make_worker("super_admin", tg_chat_id=f"88{uuid.uuid4().int % 10**8}")
    foreman = await make_worker("sub_admin", tg_chat_id=f"89{uuid.uuid4().int % 10**8}")
    return director, foreman


# --------------------------------------------------------------------------
# A seat
# --------------------------------------------------------------------------


async def test_a_seat_at_a_dark_table_tells_both_audiences_once(db, make_worker, sent):
    director, foreman = await holders(make_worker)
    table, _, _ = await a_table(db)
    worker = await make_worker("worker")

    seat = await production.bind_worker(db, worker, table.code)
    await settle()

    assert seat["result"] == "bound"
    assert len(sent) == 1
    chats, text = sent[0]
    # The director holds both rights and is one chat, told once.
    assert {director.tg_chat_id, foreman.tg_chat_id} <= chats
    assert "Стіл «Місце Збирання 1_1»: за столом працюють, а принтер не готовий" in text
    assert "Увімкніть ПК столу і перевірте мережевий кабель" in text
    assert text.count("Принтер столу") == 1
    # No person is named: the errand is the table.
    assert worker.full_name not in text


async def test_a_second_seat_within_two_hours_tells_nothing(db, make_worker, sent):
    await holders(make_worker)
    table, _, _ = await a_table(db)
    first = await make_worker("worker")
    second = await make_worker("worker")

    await production.bind_worker(db, first, table.code)
    await production.bind_worker(db, second, table.code, displace=True)
    await settle()

    assert len(sent) == 1


async def test_another_cause_at_the_same_table_is_its_own_message(db, make_worker, sent):
    await holders(make_worker)
    table, agent, _ = await a_table(db)
    first = await make_worker("worker")
    second = await make_worker("worker")

    await production.bind_worker(db, first, table.code)
    agent.revoked_at = datetime.now(UTC)
    agent.revoked_by_name = "Тест"
    await db.flush()
    await production.bind_worker(db, second, table.code, displace=True)
    await settle()

    assert len(sent) == 2
    assert "прибрано з системи" in sent[1][1]


async def test_a_ready_table_tells_nothing(db, make_worker, sent):
    await holders(make_worker)
    table, _, _ = await a_table(db, seen=datetime.now(UTC))

    await production.bind_worker(db, await make_worker("worker"), table.code)
    await settle()

    assert sent == []


async def test_a_table_with_no_printer_of_its_own_tells_nothing(db, make_worker, sent):
    await holders(make_worker)
    table = Workplace(code=f"pg_{uuid.uuid4().hex[:8]}", station_kind="assembly", label_uk="Т")
    db.add(table)
    await db.flush()

    await production.bind_worker(db, await make_worker("worker"), table.code)
    await settle()

    assert sent == []


async def test_a_redis_failure_leaves_the_seat_whole(db, make_worker, sent, monkeypatch):
    await holders(make_worker)
    table, _, _ = await a_table(db)

    async def down(*args, **kwargs):
        raise ConnectionError("redis is down")

    monkeypatch.setattr(table_printer_alert.redis_client, "set", down)

    seat = await production.bind_worker(db, await make_worker("worker"), table.code)
    await settle()

    assert seat["result"] == "bound"
    assert sent == []


async def test_a_telegram_failure_leaves_the_seat_whole(db, make_worker, sent, monkeypatch):
    await holders(make_worker)
    table, _, _ = await a_table(db)

    async def refused(chats, text):
        raise RuntimeError("telegram is down")

    monkeypatch.setattr(tg, "notify_chats", refused)

    seat = await production.bind_worker(db, await make_worker("worker"), table.code)
    await settle()

    assert seat["result"] == "bound"


# --------------------------------------------------------------------------
# A refused print
# --------------------------------------------------------------------------


async def test_a_refused_unit_run_tells_and_still_refuses(db, make_worker, sent):
    await holders(make_worker)
    _, _, record = await a_table(db)

    with pytest.raises(HTTPException) as refused:
        await unit_labels.refuse_unless_printable(db, record)
    await settle()

    assert refused.value.status_code == 503
    assert "вимкнений або без мережі" in refused.value.detail
    assert len(sent) == 1
    assert "за столом працюють, а принтер не готовий" in sent[0][1]


async def test_a_refused_test_print_tells_too(db, make_worker, sent):
    await holders(make_worker)
    _, _, record = await a_table(db)

    with pytest.raises(HTTPException):
        await ps.refuse_unless_ready(db, record)
    await settle()

    assert len(sent) == 1


async def test_a_redis_failure_leaves_the_print_answer_whole(db, make_worker, sent, monkeypatch):
    await holders(make_worker)
    _, _, record = await a_table(db)

    async def down(*args, **kwargs):
        raise ConnectionError("redis is down")

    monkeypatch.setattr(table_printer_alert.redis_client, "set", down)

    with pytest.raises(HTTPException) as refused:
        await unit_labels.refuse_unless_printable(db, record)

    assert refused.value.status_code == 503
    assert "Увімкніть ПК столу" in refused.value.detail
    assert sent == []


# --------------------------------------------------------------------------
# The start of shift
# --------------------------------------------------------------------------


async def at_eight(db) -> None:
    settings = await production.ensure_settings(db)
    settings.shift_start = time(8, 0)
    await db.flush()


async def plan(db, table: Workplace, worker_id: int) -> None:
    items = [{"kind": "workplace", "payload": {"workplace_id": table.id, "people": [worker_id]}}]
    db.add(
        CanvasDocument(
            doc_key=day_plan.day_key(THURSDAY.date()),
            items=items,
            version=1,
            updated_at=now_kyiv(),
        )
    )
    await db.flush()


async def test_the_shift_start_lists_planned_and_seated_dark_tables_once(db, make_worker, sent):
    await holders(make_worker)
    await at_eight(db)
    planned, _, _ = await a_table(db, label="Місце Збирання 1_0")
    seated, _, _ = await a_table(db, label="Місце Збирання 1_1")
    ready, _, _ = await a_table(db, label="Місце Збирання 1_2", seen=datetime.now(UTC))
    await a_table(db, label="Місце Збирання 1_3")  # dark, and nobody is there
    worker = await make_worker("worker")
    other = await make_worker("worker")
    await plan(db, planned, worker.id)
    db.add(Binding(worker_id=other.id, workplace_id=seated.id, bound_at=datetime.now(UTC)))
    db.add(Binding(worker_id=worker.id, workplace_id=ready.id, bound_at=datetime.now(UTC)))
    await db.flush()

    assert await table_printer_alert.check_shift_start(THURSDAY) == 1
    assert await table_printer_alert.check_shift_start(THURSDAY + timedelta(minutes=1)) == 0
    await settle()

    assert len(sent) == 1
    text = sent[0][1]
    assert "Зміна почалась: принтери 2 столів не готові" in text
    assert "• «Місце Збирання 1_0» — ПК вимкнений з " in text
    assert "• «Місце Збирання 1_1» — ПК вимкнений з " in text
    assert "1_2" not in text
    assert "1_3" not in text
    assert "Увімкніть ПК цих столів." in text
    assert worker.full_name not in text


async def test_the_shift_start_waits_ten_minutes(db, make_worker, sent):
    await at_eight(db)
    seated, _, _ = await a_table(db)
    worker = await make_worker("worker")
    db.add(Binding(worker_id=worker.id, workplace_id=seated.id, bound_at=datetime.now(UTC)))
    await db.flush()

    assert await table_printer_alert.check_shift_start(THURSDAY - timedelta(minutes=1)) == 0
    assert await redis_client.exists(table_printer_alert.shift_key(THURSDAY.date())) == 0


async def test_the_shift_start_sends_nothing_on_sunday(db, make_worker, sent):
    await at_eight(db)
    seated, _, _ = await a_table(db)
    worker = await make_worker("worker")
    db.add(Binding(worker_id=worker.id, workplace_id=seated.id, bound_at=datetime.now(UTC)))
    await db.flush()

    assert await table_printer_alert.check_shift_start(SUNDAY) == 0
    await settle()
    assert sent == []


async def test_the_shift_start_sends_nothing_when_every_table_is_fine(db, make_worker, sent):
    await holders(make_worker)
    await at_eight(db)
    await a_table(db)  # dark, but nobody is planned or seated there

    assert await table_printer_alert.check_shift_start(THURSDAY) == 0
    await settle()

    assert sent == []
    # The check was made for the day; a table planned at noon is the seat's errand.
    assert await redis_client.exists(table_printer_alert.shift_key(THURSDAY.date())) == 1


def test_the_kind_is_registered_beside_station_offline():
    from core.notification_kinds import kind
    from core.permissions import Permission

    entry = kind(table_printer_alert.KIND)

    assert entry is not None
    assert entry.mutable
    assert entry.offered_to == (Permission.MANAGE_SYSTEM, Permission.MANAGE_PRODUCTION)
