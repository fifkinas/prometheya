"""
The table printer's not-ready sentence («ПГ-1», P-168 D1–D2, 26.11.2026).

On 26.11.2026 the a1_1 tablet named its printer card twice, gave a clock
without a date for a PC switched off two days earlier, and both places that
drew the sentence cut it before the repair. These
pin the sentence per cause -- the card's label once, the PC named, a date, the
repair -- and the short form the station's header strip draws instead.
"""

import uuid
from datetime import UTC, datetime, timedelta

import pytest

import services.print_agent_service as agents
import services.printer_service as ps
import services.production_service as production
from core import printer_registry as registry
from core.printer_registry import PrinterRecord
from core.timeutils import KYIV_TZ
from database.models import PrintAgent, Printer, Workplace
from database.models import WorkplaceBinding as Binding
from services import station_watch

LABEL = "Принтер столу «Місце Збирання 1_1»"
# 26.11.2026 21:00 Kyiv, the evening the plant found it.
NOW = datetime(2026, 11, 26, 21, 0, tzinfo=KYIV_TZ)
SEEN_24_11 = datetime(2026, 11, 24, 17, 41, 55, tzinfo=KYIV_TZ)


@pytest.fixture
def no_bench(monkeypatch):
    """The plant: emulation is not allowed, so a MOCK agent is a refusal."""
    monkeypatch.delenv("PRINT_EMULATION_ALLOWED", raising=False)


def a_pc(**fields) -> PrintAgent:
    agent = PrintAgent(
        label_uk="",
        hostname="station-3",
        registered_by_name="Тест",
        key_hash="a" * 64,
        enrolled_at=SEEN_24_11 - timedelta(days=7),
    )
    for name, value in fields.items():
        setattr(agent, name, value)
    return agent


def silent() -> PrintAgent:
    return a_pc(last_seen_at=SEEN_24_11, last_report={"present": True})


def never() -> PrintAgent:
    return a_pc(last_seen_at=None)


def revoked() -> PrintAgent:
    return a_pc(
        last_seen_at=datetime(2026, 11, 20, 15, 32, tzinfo=KYIV_TZ),
        revoked_at=datetime(2026, 11, 21, 14, 54, tzinfo=KYIV_TZ),
        revoked_by_name="Тест",
    )


def pending() -> PrintAgent:
    return a_pc(key_hash=None, enrolled_at=None)


def blind() -> PrintAgent:
    return a_pc(last_seen_at=datetime.now(UTC), last_report={"present": False})


def mock() -> PrintAgent:
    return a_pc(last_seen_at=datetime.now(UTC), last_report={"present": True, "device": "MOCK"})


# (name, the PC, the probe state agent_state gives it, words the sentence must carry)
CAUSES = [
    ("silent", silent, agents.PROBE_AGENT_OFFLINE, "вимкнений або без мережі з 24.11 о 17:41"),
    ("never", never, agents.PROBE_AGENT_OFFLINE, "ще жодного разу не вийшов на зв'язок"),
    ("revoked", revoked, agents.PROBE_AGENT_OFFLINE, "прибрано з системи 21.11"),
    ("pending", pending, agents.PROBE_AGENT_PENDING, "ще не зареєстровано"),
    ("no_device", blind, agents.PROBE_AGENT_NO_DEVICE, "не бачить принтер"),
    ("no_pc", lambda: None, agents.PROBE_AGENT_PENDING, "не прикріплено до жодного ПК"),
    ("mock", mock, agents.PROBE_AGENT_MOCK, "працює в емуляції"),
]


@pytest.mark.parametrize(("name", "make", "state", "words"), CAUSES, ids=[c[0] for c in CAUSES])
def test_each_cause_says_the_printer_once_and_names_its_errand(no_bench, name, make, state, words):
    agent = make()
    assert agents.agent_state(agent)["state"] == state

    sentence = agents.not_ready_detail(LABEL, agent, state, now=NOW)

    assert sentence is not None
    assert sentence.count("Принтер столу") == 1
    assert sentence.startswith(LABEL)
    assert words in sentence
    assert agents.not_ready_cause(agent, state) == name


def test_the_silent_sentence_is_the_designed_one_whole():
    sentence = agents.not_ready_detail(LABEL, silent(), agents.PROBE_AGENT_OFFLINE, now=NOW)

    assert sentence == (
        "Принтер столу «Місце Збирання 1_1» не друкує: ПК столу «station-3» вимкнений або без "
        "мережі з 24.11 о 17:41. Увімкніть ПК столу і перевірте мережевий кабель - друк "
        "запрацює за хвилину."
    )


def test_a_silence_that_began_today_is_told_by_the_clock_alone():
    agent = a_pc(last_seen_at=datetime(2026, 11, 26, 17, 41, tzinfo=KYIV_TZ))

    sentence = agents.not_ready_detail(LABEL, agent, agents.PROBE_AGENT_OFFLINE, now=NOW)

    assert "вимкнений або без мережі з 17:41." in sentence
    assert "26.11" not in sentence


def test_a_revoked_pc_is_said_as_revoked_with_its_day_and_never_as_silent():
    agent = revoked()

    sentence = agents.not_ready_detail(LABEL, agent, agents.PROBE_AGENT_OFFLINE, now=NOW)

    assert sentence == (
        "Принтер столу «Місце Збирання 1_1» не друкує: ПК столу «station-3» прибрано з системи "
        "21.11. Покличте адміністратора: Панель → Пристрої → ПК «station-3» → "
        "«Повернути ПК»."
    )
    # «ПГ-2»: the last step is the one press, no longer a sudo at the box.
    assert "Зареєструвати знову" not in sentence
    assert "не на зв'язку" not in sentence
    assert "вимкнений" not in sentence
    # The wire keeps the closed enum's word; only the sentence differs.
    assert agents.agent_state(agent)["state"] == agents.PROBE_AGENT_OFFLINE


def test_a_card_with_another_label_is_wrapped_once():
    sentence = agents.not_ready_detail("Godex 3", silent(), agents.PROBE_AGENT_OFFLINE, now=NOW)

    assert sentence.startswith("Принтер столу «Godex 3» не друкує: ПК столу «station-3»")
    assert sentence.count("Принтер столу") == 1


def test_the_pc_is_named_by_its_site_name_before_its_hostname():
    agent = silent()
    agent.label_uk = "Збирання 1_1"

    sentence = agents.not_ready_detail(LABEL, agent, agents.PROBE_AGENT_OFFLINE, now=NOW)

    assert "ПК столу «Збирання 1_1»" in sentence
    assert "station-3" not in sentence


SHORTS = {
    "silent": "Принтер: ПК вимкнений з 24.11 о 17:41",
    "never": "Принтер: ПК не виходив на зв'язок",
    "revoked": "Принтер: ПК прибрано з системи",
    "pending": "Принтер: ПК не зареєстровано",
    "no_device": "Принтер: ПК не бачить принтер",
    "no_pc": "Принтер: не прикріплено до ПК",
    "mock": "Принтер: емуляція, папір не вийде",
}


@pytest.mark.parametrize(("name", "make", "state", "words"), CAUSES, ids=[c[0] for c in CAUSES])
def test_each_cause_has_its_short_form(no_bench, name, make, state, words):
    assert agents.not_ready_short(make(), state, now=NOW) == SHORTS[name]


FOLDED = {
    "silent": "ПК столу вимкнений з 24.11 о 17:41 - увімкніть ПК, друк запрацює за хвилину",
    "never": "ПК столу не виходив на зв'язок - увімкніть ПК і перевірте кабель",
    "revoked": "ПК столу прибрано з системи 21.11 - покличте адміністратора",
    "pending": "ПК столу не зареєстровано - код агента: Принтери → Принтери столів",
    "no_device": "ПК столу не бачить принтер - перевірте кабель USB і живлення",
    "no_pc": "Принтер не прикріплено до ПК - прикріпіть: Принтери → Принтери столів",
    "mock": "Емуляція (MOCK), папір не вийде - підключіть Godex до ПК столу",
}


@pytest.mark.parametrize(("name", "make", "state", "words"), CAUSES, ids=[c[0] for c in CAUSES])
def test_each_cause_folds_to_one_line_with_its_repair(no_bench, name, make, state, words):
    """«Р-27t»: the short station screen's line -- the cause, a dash, the hand that repairs it."""
    line = agents.not_ready_folded(make(), state, now=NOW)

    assert line == FOLDED[name]
    # The silent line is the longest, and it is what the 1024-px strip was measured with.
    assert len(line) <= len(FOLDED["silent"])


def test_a_ready_printer_has_no_sentence_and_no_short():
    agent = a_pc(last_seen_at=datetime.now(UTC), last_report={"present": True})
    state = agents.agent_state(agent)["state"]

    assert state == ps.PROBE_SERIAL
    assert agents.not_ready_detail(LABEL, agent, state) is None
    assert agents.not_ready_short(agent, state) is None
    assert agents.not_ready_folded(agent, state) is None
    assert agents.not_ready_cause(agent, state) is None


def test_the_watch_and_the_sentence_share_one_clock():
    """`station_watch.silent_since` stays importable and says the same words."""
    assert station_watch.silent_since(SEEN_24_11, NOW) == "24.11 о 17:41"
    assert agents.offline_since(silent(), NOW) == "24.11 о 17:41"


def test_a_network_printer_is_named_once_too():
    sentence = ps.unreachable_sentence("Принтер столу «Збирання 2»", "192.168.0.60")

    assert sentence.startswith("Принтер столу «Збирання 2» (192.168.0.60)")
    assert sentence.count("Принтер столу") == 1


# --------------------------------------------------------------------------
# The two payloads: the station screen and the phone's «Стіл» tab
# --------------------------------------------------------------------------


async def a_table_with_a_silent_pc(db) -> tuple[Workplace, PrintAgent]:
    agent = PrintAgent(
        label_uk="",
        hostname="station-3",
        registered_at=datetime.now(UTC),
        registered_by_name="Тест",
        key_hash=agents._hash_key(agents.new_key()),
        enrolled_at=datetime.now(UTC) - timedelta(days=3),
        last_seen_at=datetime.now(UTC) - timedelta(days=2),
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
    registry._printers[code] = PrinterRecord(
        code, LABEL, "", "MOCK", 30, 20, 2, 12, 5, transport=ps.TRANSPORT_AGENT, agent_id=agent.id
    )
    table = Workplace(
        code=f"pg_{uuid.uuid4().hex[:8]}",
        station_kind="assembly",
        label_uk="Місце Збирання 1_1",
        printer_id=card.id,
    )
    db.add(table)
    await db.flush()
    return table, agent


@pytest.mark.db
async def test_the_station_payload_carries_the_short_form(db):
    table, _ = await a_table_with_a_silent_pc(db)

    printer = (await production.station_view(db, table.code))["printer"]

    assert printer["state"] == agents.PROBE_AGENT_OFFLINE
    assert printer["short"].startswith("Принтер: ПК вимкнений з ")
    assert printer["detail"].count("Принтер столу") == 1
    assert "Увімкніть ПК столу" in printer["detail"]
    assert printer["folded"].startswith("ПК столу вимкнений з ")
    assert printer["folded"].endswith(" - увімкніть ПК, друк запрацює за хвилину")


@pytest.mark.db
async def test_the_phone_payload_carries_the_short_form(db, make_worker):
    table, _ = await a_table_with_a_silent_pc(db)
    worker = await make_worker("worker")
    db.add(Binding(worker_id=worker.id, workplace_id=table.id, bound_at=datetime.now(UTC)))
    await db.flush()

    printer = (await production.my_table(db, worker))["printer"]

    assert printer["short"].startswith("Принтер: ПК вимкнений з ")
    assert "ПК столу «station-3»" in printer["detail"]


@pytest.mark.db
async def test_a_ready_table_printer_answers_short_none(db):
    table, agent = await a_table_with_a_silent_pc(db)
    agent.last_seen_at = datetime.now(UTC)
    await db.flush()

    printer = await production.printer_state(db, table)

    assert (printer["state"], printer["detail"], printer["short"]) == ("ok", None, None)
    assert printer["folded"] is None
