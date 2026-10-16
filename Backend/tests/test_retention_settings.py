"""How long the plant remembers its technical records, and who decides it.

«К-N5» (owner, 11.09.2026) put four retention windows on one row so a
director could change them without a deploy. «Ш-1» (owner, 16.10.2026: nothing
on the site is deleted) took three of them away: shifts with attendance and
output, the dossier's journal and the action journal's cosmetic lines are kept
for all time. One window is left, `session_history_days`.

What is pinned here: the one window still measures the sessions purge from the
row at run time; the three old keys are refused by name, by the service and by
the route; the card is served one field and its bounds; and with the window at
its floor and both night jobs run, no business record moves.
"""

from datetime import timedelta
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import select, text

from core.errors import ValidationError
from core.timeutils import now_kyiv, today_kyiv
from database.models import (
    AdminActionLog,
    AttendanceHistory,
    Shift,
    WorkerJournalEntry,
    WorkerSession,
)
from main import CONSTRAINT_MESSAGES
from services import retention_settings, session_cleanup, unexported_shifts

pytestmark = [pytest.mark.asyncio, pytest.mark.db]

ROUTE = "/api/v1/director/retention-settings"

# The three windows «Ш-1» removed. Their columns stay in the table, unread.
BUSINESS_WINDOWS = ("shift_days", "worker_journal_days", "cosmetic_journal_days")


class _Handle:
    """Hands a job the test's session instead of opening its own."""

    def __init__(self, session):
        self._session = session

    async def __aenter__(self):
        return self._session

    async def __aexit__(self, *exc):
        return False


@pytest.fixture
def job_sessions(db, monkeypatch):
    """Both night jobs run inside the test's transaction.

    Each opens its own `AsyncSessionLocal`, which would commit outside the
    rollback fixture; pointing both at the test's session keeps that honest,
    and `commit()` there only releases a savepoint.
    """
    for module in (unexported_shifts, session_cleanup):
        monkeypatch.setattr(module, "AsyncSessionLocal", lambda: _Handle(db))


@pytest_asyncio.fixture(autouse=True)
async def fresh_redis_connections():
    """See test_ui_settings.py: the PUT goes through the rate limiter, so this
    file dirties the module-level pool, and the next file to run would open on
    connections bound to a loop that has already closed — which is exactly the
    error `test_worker_journal.py` raises in its own fixture when it happens."""
    from core.redis_client import redis_client

    await redis_client.connection_pool.disconnect()
    yield
    await redis_client.connection_pool.disconnect()


async def _set(db, actor, **changes: int) -> None:
    await retention_settings.set_windows(db, changes, actor)
    await db.flush()


# ---------------------------------------------------------------------------
# The row, and what a database without one falls back to
# ---------------------------------------------------------------------------


async def test_the_window_falls_back_to_the_constant_the_code_ran_on(db):
    """A missing row must not stop the sessions purge, and must not invent a
    number: it falls back to the constant the migration seeded the row FROM."""
    await db.execute(text("DELETE FROM retention_settings"))
    await db.flush()

    assert await retention_settings.windows(db) == retention_settings.RetentionWindows(
        session_history_days=session_cleanup.HISTORY.days,
    )


def test_one_window_is_left():
    """«Ш-1»: the three business windows left the service; the columns stay unread."""
    assert set(retention_settings.FIELD_BOUNDS) == {"session_history_days"}
    assert set(retention_settings.FIELD_LABELS) == {"session_history_days"}
    assert retention_settings.FIELD_BOUNDS["session_history_days"] == (
        7,
        365,
        "Історія сеансів — від 7 до 365 днів",
    )


async def test_the_refusal_is_the_sentence_the_constraint_carries():
    """The service refuses before PostgreSQL gets the chance, and the person
    reading the refusal must not be able to tell which of the two answered."""
    for field, (_, _, message) in retention_settings.FIELD_BOUNDS.items():
        assert CONSTRAINT_MESSAGES[f"ck_retention_settings_{field}"] == message


async def test_a_setting_this_row_does_not_own_is_refused_by_name(db, make_worker):
    """`backup_days` is the window that stayed an environment variable.

    The backup job runs before the application is up and cannot read this table
    (question 10), so there is no column for it here. The route's model cannot
    offer the name at all — this guard is for a caller that is not the route,
    and pinning its sentence keeps it from being text nothing ever reaches.
    """
    boss = await make_worker("super_admin", tg_chat_id="7100012")

    with pytest.raises(ValidationError) as refusal:
        await retention_settings.set_windows(db, {"backup_days": 30}, boss)

    assert refusal.value.detail == "Невідоме налаштування зберігання: backup_days"


@pytest.mark.parametrize("field", BUSINESS_WINDOWS)
async def test_a_business_window_is_refused_by_name_since_sh1(db, make_worker, field):
    """The three windows «Ш-1» removed: no value for them is a setting any more."""
    boss = await make_worker("super_admin", tg_chat_id="7100014")

    with pytest.raises(ValidationError) as refusal:
        await retention_settings.set_windows(db, {field: 3650}, boss)

    assert refusal.value.detail == f"Невідоме налаштування зберігання: {field}"


# ---------------------------------------------------------------------------
# The sessions purge measures from the row; nothing business moves
# ---------------------------------------------------------------------------


async def test_a_shorter_session_window_forgets_the_quieter_device(db, make_worker, job_sessions):
    boss = await make_worker("super_admin", tg_chat_id="7100004")
    person = await make_worker("worker")
    for label, quiet_days in (("Старий телефон", 8), ("Свіжий телефон", 6)):
        stamp = now_kyiv() - timedelta(days=quiet_days)
        db.add(
            WorkerSession(
                worker_id=person.id,
                jti=uuid4().hex,
                device_label=label,
                expires_at=stamp,
                last_seen_at=stamp,
                revoked_at=stamp,
            )
        )
    await _set(db, boss, session_history_days=7)

    await session_cleanup.cleanup_old_sessions()

    left = (await db.execute(select(WorkerSession.device_label))).scalars().all()
    assert left == ["Свіжий телефон"]


async def test_no_window_reaches_a_business_record(db, make_worker, make_shift, job_sessions):
    """The window at its floor, both night jobs run, and nothing business moves.

    A year-old exported shift, a year-old dossier line, a year-old attendance
    edit, a year-old cosmetic «Фото» line and year-old «Явка» and «Оплати»
    lines all stand — the promise the card prints above its one field.
    """
    boss = await make_worker("super_admin", tg_chat_id="7100005")
    foreman = await make_worker("sub_admin")
    person = await make_worker("worker")
    year_ago = now_kyiv() - timedelta(days=365)
    shift = await make_shift(foreman, status="exported", date=today_kyiv() - timedelta(days=365))
    db.add(
        WorkerJournalEntry(
            worker_id=person.id,
            actor_name="Директор",
            action_type="other",
            details="Рік тому",
            created_at=year_ago,
        )
    )
    db.add(
        AttendanceHistory(
            worker_id=person.id,
            work_date=today_kyiv() - timedelta(days=365),
            actor_name="Директор",
            action="reset",
            details="скинув явку",
            created_at=year_ago,
        )
    )
    for action, description in (
        ("Явка", "Виправлено явку"),
        ("Оплати", "Змінено ставки ЗП"),
        ("Фото", "Замінено фото"),
    ):
        db.add(
            AdminActionLog(
                admin_name="Директор",
                action_type=action,
                description=description,
                timestamp=year_ago,
            )
        )
    await _set(db, boss, session_history_days=7)

    await unexported_shifts.remind_unexported_shifts()
    await session_cleanup.cleanup_old_sessions()

    assert shift.id in (await db.execute(select(Shift.id))).scalars().all()
    journal = (
        await db.execute(
            select(WorkerJournalEntry.id).where(WorkerJournalEntry.worker_id == person.id)
        )
    ).scalars()
    assert journal.all()
    history = (
        await db.execute(
            select(AttendanceHistory.id).where(AttendanceHistory.worker_id == person.id)
        )
    ).scalars()
    assert history.all()
    kept = (
        (
            await db.execute(
                select(AdminActionLog.action_type).where(
                    AdminActionLog.description.in_(
                        ["Виправлено явку", "Змінено ставки ЗП", "Замінено фото"]
                    )
                )
            )
        )
        .scalars()
        .all()
    )
    assert sorted(kept) == ["Оплати", "Фото", "Явка"]


# ---------------------------------------------------------------------------
# The two routes
# ---------------------------------------------------------------------------


async def test_a_foreman_may_neither_read_nor_change_how_long_the_plant_remembers(
    client, make_worker, auth_cookie
):
    """MANAGE_SYSTEM, like every other card in «Система»: this setting decides
    when a record stops existing, and «Бригадир» does not hold it."""
    foreman = await make_worker("sub_admin", tg_chat_id="7100006")

    assert (await client.get(ROUTE, headers=auth_cookie(foreman))).status_code == 403
    refused = await client.put(
        ROUTE, json={"session_history_days": 90}, headers=auth_cookie(foreman)
    )
    assert refused.status_code == 403


async def test_a_window_outside_its_range_is_refused_before_the_check_sees_it(
    client, make_worker, auth_cookie
):
    boss = await make_worker("super_admin", tg_chat_id="7100007")

    for payload in ({"session_history_days": 6}, {"session_history_days": 366}):
        answer = await client.put(ROUTE, json=payload, headers=auth_cookie(boss))
        assert answer.status_code == 422, answer.text
        assert "Історія сеансів — від 7 до 365 днів" in answer.text


@pytest.mark.parametrize("field", BUSINESS_WINDOWS)
async def test_the_route_refuses_a_business_window_by_name(client, make_worker, auth_cookie, field):
    """A stale card or a hand-made request naming a window «Ш-1» removed is told
    so, rather than answered 200 with the value silently dropped."""
    boss = await make_worker("super_admin", tg_chat_id="7100015")

    answer = await client.put(ROUTE, json={field: 3650}, headers=auth_cookie(boss))

    assert answer.status_code == 422, answer.text
    assert f"Невідоме налаштування зберігання: {field}" in answer.text


async def test_the_window_is_the_same_number_for_everybody(client, make_worker, auth_cookie):
    boss = await make_worker("super_admin", tg_chat_id="7100008")
    # A second person at a second browser, not a second role: what is pinned
    # here is that the window is one row for the plant rather than a setting
    # each screen keeps its own copy of.
    other = await make_worker("super_admin", tg_chat_id="7100009")

    saved = await client.put(ROUTE, json={"session_history_days": 90}, headers=auth_cookie(boss))
    assert saved.status_code == 200, saved.text

    read = await client.get(ROUTE, headers=auth_cookie(other))
    assert read.status_code == 200, read.text
    assert read.json()["data"]["session_history_days"] == 90


async def test_the_card_is_told_the_floor_instead_of_keeping_a_copy(
    client, make_worker, auth_cookie
):
    """The bounds travel with the value, in both answers.

    The card refuses before the request, and the only way that refusal can stay
    the same words as the CHECK's is for the range and the sentence to come from
    here. A floor moved by a later migration must reach the browser with the
    next GET rather than leave it refusing by yesterday's number.
    """
    boss = await make_worker("super_admin", tg_chat_id="7100013")
    expected = {
        field: {"min": low, "max": high, "message": message}
        for field, (low, high, message) in retention_settings.FIELD_BOUNDS.items()
    }

    read = await client.get(ROUTE, headers=auth_cookie(boss))
    saved = await client.put(ROUTE, json={"session_history_days": 120}, headers=auth_cookie(boss))

    assert read.status_code == 200, read.text
    assert read.json()["data"]["bounds"] == expected
    assert set(expected) == {"session_history_days"}
    # One field and its bounds: the three columns «Ш-1» stopped reading are not
    # served, so the card cannot draw them.
    assert set(read.json()["data"]) == {"session_history_days", "bounds"}
    # The PUT too: the card writes this answer straight into its cache, and one
    # without the bounds would blank the range the moment somebody saved.
    assert saved.status_code == 200, saved.text
    assert saved.json()["data"]["bounds"] == expected


async def test_changing_the_window_names_both_numbers_in_the_journal(db, make_worker):
    """What it was is the half the card cannot answer afterwards, and the half
    somebody asking «чому цього немає» in three months needs."""
    boss = await make_worker("super_admin", tg_chat_id="7100010")
    before = await retention_settings.windows(db)

    await _set(db, boss, session_history_days=before.session_history_days + 30)

    entry = (
        (
            await db.execute(
                select(AdminActionLog)
                .where(AdminActionLog.action_type == "Система")
                .order_by(AdminActionLog.id.desc())
            )
        )
        .scalars()
        .first()
    )
    assert entry is not None
    assert (
        f"історія сеансів {before.session_history_days} → "
        f"{before.session_history_days + 30} дн." in entry.description
    )


async def test_saving_the_same_window_writes_no_journal_line(db, make_worker):
    boss = await make_worker("super_admin", tg_chat_id="7100011")
    current = (await retention_settings.windows(db)).session_history_days
    before = len(
        (await db.execute(select(AdminActionLog).where(AdminActionLog.action_type == "Система")))
        .scalars()
        .all()
    )

    result = await retention_settings.set_windows(db, {"session_history_days": current}, boss)
    await db.flush()

    assert result["changed"] is False
    after = len(
        (await db.execute(select(AdminActionLog).where(AdminActionLog.action_type == "Система")))
        .scalars()
        .all()
    )
    assert after == before
