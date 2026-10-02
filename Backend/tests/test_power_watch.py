"""New power in the system, said out loud («M2-20f», 03.10.2026).

The census compares who stands at rank 4 or holds a watched key with the last
minute's answer; the acts (a kiosk password, a view-as session, somebody else's
password) are said by their writers. Both reach the journal's readers at rank 5
and above, and nobody can switch them off.
"""

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select

from core.notification_kinds import is_eligible, kind
from core.permissions import PERMISSION_LABELS, Permission
from core.redis_client import redis_client
from database.models import AdminActionLog
from services import admin_roles, kiosk_service, power_watch, view_as_service, worker_journal
from services.notification_prefs import catalogue
from services.power_watch import Gain, Power, gains

T0 = datetime(2026, 10, 3, 9, 0, tzinfo=UTC)


# ---------------------------------------------------------------- pure


def test_a_new_holder_at_rank_four_is_a_gain():
    found = gains({}, {7: Power(4, frozenset())})

    assert found == [Gain(worker_id=7, rank_from=None, rank_to=4, rights=frozenset())]


def test_a_rise_inside_the_top_is_a_gain():
    found = gains({7: Power(4, frozenset())}, {7: Power(6, frozenset())})

    assert [(g.rank_from, g.rank_to) for g in found] == [(4, 6)]


def test_a_new_key_is_a_gain_and_a_lost_one_is_not():
    before = {7: Power(6, frozenset({"manage_system"}))}

    assert gains(before, {7: Power(6, frozenset({"manage_system", "view_as_other"}))}) == [
        Gain(worker_id=7, rank_from=None, rank_to=None, rights=frozenset({"view_as_other"}))
    ]
    assert gains(before, {7: Power(5, frozenset())}) == []
    assert gains(before, {}) == []


def test_a_key_below_rank_four_is_still_a_gain():
    found = gains({}, {7: Power(0, frozenset({"erase_labels"}))})

    assert found == [
        Gain(worker_id=7, rank_from=None, rank_to=None, rights=frozenset({"erase_labels"}))
    ]


def test_the_snapshot_survives_its_round_trip():
    snapshot = {3: Power(5, frozenset()), 9: Power(0, frozenset({"manage_devices"}))}

    restored, at = power_watch._decode(power_watch._encode(snapshot, T0))

    assert restored == snapshot
    assert at == T0


# ---------------------------------------------------------------- the kind


def test_the_kind_is_fixed_and_offered_from_rank_five():
    entry = kind("security_admin_change")

    assert entry is not None
    assert entry.mutable is False
    readers = {Permission.VIEW_ACTION_LOGS}
    assert is_eligible(entry, readers, 5)
    assert not is_eligible(entry, readers, 4)
    assert not is_eligible(entry, set(), 6)


def test_the_screen_does_not_promise_it_to_rank_four():
    rows = {r["code"]: r for r in catalogue({Permission.VIEW_ACTION_LOGS}, 4)}

    assert rows["security_admin_change"]["eligible"] is False
    assert rows["security_admin_change"]["mutable"] is False


# ---------------------------------------------------------------- the census


@pytest.fixture
def t0():
    """Now: a journal line is stamped by the database's clock, never a test's."""
    return datetime.now(UTC)


@pytest.fixture
async def census_key(monkeypatch):
    """A key of this test's own: the census must never read another test's answer."""
    key = f"test_power_census:{uuid.uuid4().hex}"
    monkeypatch.setattr(power_watch, "CENSUS_KEY", key)
    yield key
    await redis_client.delete(key)


@pytest.fixture
def sent(monkeypatch):
    """What reached Telegram: (chats, text) per send."""
    import services.telegram_service as tg

    box: list[tuple[set[str], str]] = []

    async def capture(chat_ids, text, *args, **kwargs):
        box.append((set(chat_ids), text))

    monkeypatch.setattr(tg, "notify_chats", capture)
    return box


async def _told(sent) -> list[tuple[set[str], str]]:
    await power_watch.wait_for_deliveries()
    return sent


@pytest.mark.asyncio
async def test_the_first_look_is_silent_and_remembered(db, census_key, sent, make_worker, t0):
    await make_worker("programmer", tg_chat_id="5001")

    assert await power_watch.census(db, now=t0) == []
    assert await redis_client.get(census_key) is not None
    assert await _told(sent) == []


@pytest.mark.asyncio
async def test_a_promotion_is_told_with_who_did_it(db, census_key, sent, make_worker, t0):
    lead = await make_worker("shift_lead", tg_chat_id="5001")
    person = await make_worker("worker", full_name="Іваненко Іван")
    await power_watch.census(db, now=t0)

    person.system_role = "hr"
    worker_journal.record(
        db,
        worker_id=person.id,
        actor_name="Тест Директор",
        action_type="post",
        details="Посада: HR-менеджер",
    )
    await db.flush()
    found = await power_watch.census(db, now=t0 + timedelta(minutes=1))

    assert [(g.worker_id, g.rank_to) for g in found] == [(person.id, 4)]
    [(chats, text)] = await _told(sent)
    assert chats == {lead.tg_chat_id}
    assert "Іваненко Іван" in text
    assert "рівень 4" in text
    assert "Тест Директор: Посада: HR-менеджер" in text
    journal = (
        (await db.execute(select(AdminActionLog).where(AdminActionLog.action_type == "Безпека")))
        .scalars()
        .all()
    )
    assert len(journal) == 1
    assert "Іваненко Іван" in journal[0].description


@pytest.mark.asyncio
async def test_a_change_with_no_journal_line_is_called_out(db, census_key, sent, make_worker, t0):
    await make_worker("programmer", tg_chat_id="5001")
    person = await make_worker("worker")
    await power_watch.census(db, now=t0)

    person.granted_permissions = [Permission.MANAGE_SYSTEM.value]
    await db.flush()
    await power_watch.census(db, now=t0 + timedelta(minutes=1))

    [(_, text)] = await _told(sent)
    assert f"«{PERMISSION_LABELS[Permission.MANAGE_SYSTEM]}»" in text
    assert "в обхід панелі" in text


@pytest.mark.asyncio
async def test_an_unchanged_plant_says_nothing(db, census_key, sent, make_worker, t0):
    await make_worker("programmer", tg_chat_id="5001")
    await power_watch.census(db, now=t0)

    assert await power_watch.census(db, now=t0 + timedelta(minutes=1)) == []
    assert await _told(sent) == []


@pytest.mark.asyncio
async def test_an_archived_holder_is_not_counted(db, census_key, sent, make_worker, t0):
    await power_watch.census(db, now=t0)
    await make_worker("programmer", archived_at=t0)

    assert await power_watch.census(db, now=t0 + timedelta(minutes=1)) == []


# ---------------------------------------------------------------- the audience and the acts


@pytest.mark.asyncio
async def test_the_audience_is_the_journal_readers_from_rank_five(db, make_worker):
    lead = await make_worker("shift_lead", tg_chat_id="5001")
    hidden = await make_worker("programmer", tg_chat_id="5002", is_hidden=True)
    await make_worker("hr", tg_chat_id="5003")
    await make_worker("sub_admin", tg_chat_id="5004")

    chats = {w.tg_chat_id for w in await power_watch.audience(db)}

    assert {lead.tg_chat_id, hidden.tg_chat_id} <= chats
    assert not {"5003", "5004"} & chats


@pytest.mark.asyncio
async def test_a_kiosk_password_is_told_with_its_author(db, sent, make_worker):
    lead = await make_worker("shift_lead", tg_chat_id="5001")
    director = await make_worker("super_admin", full_name="Тест Директор", tg_chat_id="5002")

    await kiosk_service.change_kiosk_password(db, "", "planshet-2026", director)

    told = await _told(sent)
    assert len(told) == 1
    chats, text = told[0]
    assert lead.tg_chat_id in chats
    assert "Тест Директор встановив пароль планшетів" in text


@pytest.mark.asyncio
async def test_a_password_reset_is_told(db, sent, make_worker):
    await make_worker("shift_lead", tg_chat_id="5001")
    director = await make_worker("super_admin", full_name="Тест Директор", tg_chat_id="5002")
    foreman = await make_worker("sub_admin", full_name="Петренко Петро", tg_chat_id="5003")

    await admin_roles.reset_worker_password(db, foreman.id, director)

    [(_, text)] = await _told(sent)
    assert "Тест Директор скинув пароль «Петренко Петро»" in text


@pytest.mark.asyncio
async def test_a_view_as_session_is_told(db, sent, make_worker):
    await make_worker("shift_lead", tg_chat_id="5001")
    programmer = await make_worker("programmer", full_name="Тест Програміст", tg_chat_id="5002")
    target = await make_worker("worker", full_name="Сидоренко Сидір")

    await view_as_service.enter(db, programmer, target.id, None)

    [(_, text)] = await _told(sent)
    assert "Тест Програміст увійшов у режим перегляду очима «Сидоренко Сидір»" in text
