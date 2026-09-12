"""How long the plant remembers, and who gets to decide it.

Until «К-N5» (owner, 11.09.2026) every one of the four windows was a Python
constant or an environment variable, so shortening the journal by a fortnight
was a deploy — and `SHIFT_RETENTION_DAYS` was an environment variable a runbook
still told people to set, which by then did nothing on its own.

What is pinned here is the consequence rather than the plumbing: each of the
four nightly cleanups measures its cutoff from the row, at run time, so a
window changed in «Система» applies on the next pass. And the floors hold —
what the database keeps forever has no column on that row, so nothing typed
into the card can put payroll or attendance in range.
"""

from datetime import timedelta
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import select, text

from core.errors import ValidationError
from core.journal_policy import COSMETIC_RETENTION_DAYS, WORKER_JOURNAL_RETENTION_DAYS
from core.timeutils import now_kyiv, today_kyiv
from database.models import (
    AdminActionLog,
    AttendanceHistory,
    Shift,
    WorkerJournalEntry,
    WorkerSession,
)
from main import CONSTRAINT_MESSAGES
from services import (
    journal_retention,
    retention_settings,
    session_cleanup,
    shift_cleanup,
    worker_journal,
)

pytestmark = [pytest.mark.asyncio, pytest.mark.db]

ROUTE = "/api/v1/director/retention-settings"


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
    """All four cleanups run inside the test's transaction.

    Each opens its own `AsyncSessionLocal`, which would commit outside the
    rollback fixture; pointing every one of them at the test's session keeps
    that honest, and `commit()` there only releases a savepoint.
    """
    for module in (shift_cleanup, journal_retention, worker_journal, session_cleanup):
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


async def test_the_windows_fall_back_to_the_constants_the_code_ran_on(db):
    """A missing row must not stop a cleanup, and must not invent a number.

    It falls back to the constants the migration seeded the row FROM, so a
    database built straight from the models — a test stack, an empty one —
    forgets exactly what the plant forgets.
    """
    await db.execute(text("DELETE FROM retention_settings"))
    await db.flush()

    assert await retention_settings.windows(db) == retention_settings.RetentionWindows(
        shift_days=shift_cleanup.SHIFT_RETENTION_DAYS,
        worker_journal_days=WORKER_JOURNAL_RETENTION_DAYS,
        cosmetic_journal_days=COSMETIC_RETENTION_DAYS,
        session_history_days=session_cleanup.HISTORY.days,
    )


async def test_the_refusals_are_the_sentences_the_constraints_carry():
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


# ---------------------------------------------------------------------------
# Each cleanup measures from the row
# ---------------------------------------------------------------------------


async def test_a_shorter_shift_window_deletes_what_the_old_one_kept(
    db, make_worker, make_shift, job_sessions
):
    """At the shipped sixty days both of these shifts would still be here."""
    boss = await make_worker("super_admin", tg_chat_id="7100001")
    foreman = await make_worker("sub_admin")
    old = await make_shift(foreman, status="exported", date=today_kyiv() - timedelta(days=31))
    young = await make_shift(foreman, status="exported", date=today_kyiv() - timedelta(days=29))
    await _set(db, boss, shift_days=30)

    await shift_cleanup.cleanup_old_shifts()

    left = (await db.execute(select(Shift.id))).scalars().all()
    assert old.id not in left
    assert young.id in left


async def test_a_shorter_worker_journal_window_forgets_both_tables(db, make_worker, job_sessions):
    """One screen, one clock: `attendance_history` moves with the journal."""
    boss = await make_worker("super_admin", tg_chat_id="7100002")
    person = await make_worker("worker")
    for details, age in (("давня подія", 31), ("свіжа подія", 29)):
        db.add(
            WorkerJournalEntry(
                worker_id=person.id,
                actor_name="Директор",
                action_type="other",
                details=details,
                created_at=now_kyiv() - timedelta(days=age),
            )
        )
    db.add(
        AttendanceHistory(
            worker_id=person.id,
            work_date=today_kyiv() - timedelta(days=31),
            actor_name="Директор",
            action="reset",
            details="скинув явку",
            created_at=now_kyiv() - timedelta(days=31),
        )
    )
    await _set(db, boss, worker_journal_days=30)

    await worker_journal.purge_worker_journal()

    left = (await db.execute(select(WorkerJournalEntry.details))).scalars().all()
    assert left == ["свіжа подія"]
    assert (await db.execute(select(AttendanceHistory.id))).scalars().all() == []


async def test_a_shorter_cosmetic_window_takes_last_week_s_photograph(
    db, make_worker, job_sessions
):
    boss = await make_worker("super_admin", tg_chat_id="7100003")
    for description, age in (("Замінено старе фото", 8), ("Замінено нове фото", 6)):
        db.add(
            AdminActionLog(
                admin_name="Директор",
                action_type="Фото",
                description=description,
                timestamp=now_kyiv() - timedelta(days=age),
            )
        )
    await _set(db, boss, cosmetic_journal_days=7)

    await journal_retention.purge_cosmetic_entries()

    left = (
        (
            await db.execute(
                select(AdminActionLog.description).where(AdminActionLog.action_type == "Фото")
            )
        )
        .scalars()
        .all()
    )
    assert left == ["Замінено нове фото"]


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


async def test_no_window_reaches_a_line_the_database_keeps_forever(db, make_worker, job_sessions):
    """Every window at its floor, and a year-old «Явка» line still stands.

    `keep_forever` is computed by PostgreSQL from the action type, so no value
    written on this row can put payroll, attendance or a rights change in range
    — which is the promise the card prints under its four fields.
    """
    boss = await make_worker("super_admin", tg_chat_id="7100005")
    for action, description in (("Явка", "Виправлено явку"), ("Оплати", "Змінено ставки ЗП")):
        db.add(
            AdminActionLog(
                admin_name="Директор",
                action_type=action,
                description=description,
                timestamp=now_kyiv() - timedelta(days=365),
            )
        )
    await _set(
        db,
        boss,
        shift_days=30,
        worker_journal_days=30,
        cosmetic_journal_days=7,
        session_history_days=7,
    )

    # All four, not the cosmetic pass alone: the promise the card prints is
    # about every cleanup on the row, and three of them left unrun would be
    # three quarters of the claim untested.
    await shift_cleanup.cleanup_old_shifts()
    await worker_journal.purge_worker_journal()
    await journal_retention.purge_cosmetic_entries()
    await session_cleanup.cleanup_old_sessions()

    kept = (
        (
            await db.execute(
                select(AdminActionLog.action_type).where(
                    AdminActionLog.description.in_(["Виправлено явку", "Змінено ставки ЗП"])
                )
            )
        )
        .scalars()
        .all()
    )
    assert sorted(kept) == ["Оплати", "Явка"]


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
    refused = await client.put(ROUTE, json={"shift_days": 90}, headers=auth_cookie(foreman))
    assert refused.status_code == 403


async def test_a_window_outside_its_range_is_refused_before_the_check_sees_it(
    client, make_worker, auth_cookie
):
    boss = await make_worker("super_admin", tg_chat_id="7100007")

    for payload, message in (
        ({"shift_days": 29}, "Зміни зберігаються щонайменше 30 днів"),
        ({"worker_journal_days": 29}, "Журнал працівника зберігається щонайменше 30 днів"),
        ({"cosmetic_journal_days": 6}, "Косметичні записи журналу — щонайменше 7 днів"),
        ({"session_history_days": 366}, "Історія сеансів — від 7 до 365 днів"),
    ):
        answer = await client.put(ROUTE, json=payload, headers=auth_cookie(boss))
        assert answer.status_code == 422, answer.text
        assert message in answer.text


async def test_the_windows_are_the_same_four_numbers_for_everybody(
    client, make_worker, auth_cookie
):
    boss = await make_worker("super_admin", tg_chat_id="7100008")
    # A second person at a second browser, not a second role: what is pinned
    # here is that the windows are one row for the plant rather than a setting
    # each screen keeps its own copy of.
    other = await make_worker("super_admin", tg_chat_id="7100009")

    saved = await client.put(ROUTE, json={"shift_days": 90}, headers=auth_cookie(boss))
    assert saved.status_code == 200, saved.text

    read = await client.get(ROUTE, headers=auth_cookie(other))
    assert read.status_code == 200, read.text
    assert read.json()["data"]["shift_days"] == 90


async def test_the_card_is_told_the_floors_instead_of_keeping_a_copy(
    client, make_worker, auth_cookie
):
    """The bounds travel with the values, in both answers.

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
    saved = await client.put(ROUTE, json={"shift_days": 120}, headers=auth_cookie(boss))

    assert read.status_code == 200, read.text
    assert read.json()["data"]["bounds"] == expected
    # The PUT too: the card writes this answer straight into its cache, and one
    # without the bounds would blank every range the moment somebody saved.
    assert saved.status_code == 200, saved.text
    assert saved.json()["data"]["bounds"] == expected


async def test_changing_a_window_names_both_numbers_in_the_journal(db, make_worker):
    """What it was is the half the card cannot answer afterwards, and the half
    somebody asking «чому цього немає» in three months needs."""
    boss = await make_worker("super_admin", tg_chat_id="7100010")
    before = await retention_settings.windows(db)

    await _set(
        db,
        boss,
        shift_days=before.shift_days + 30,
        session_history_days=before.session_history_days + 30,
    )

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
    assert f"зміни {before.shift_days} → {before.shift_days + 30} дн." in entry.description
    assert (
        f"історія сеансів {before.session_history_days} → "
        f"{before.session_history_days + 30} дн." in entry.description
    )


async def test_saving_the_same_window_writes_no_journal_line(db, make_worker):
    boss = await make_worker("super_admin", tg_chat_id="7100011")
    current = (await retention_settings.windows(db)).shift_days
    before = len(
        (await db.execute(select(AdminActionLog).where(AdminActionLog.action_type == "Система")))
        .scalars()
        .all()
    )

    result = await retention_settings.set_windows(db, {"shift_days": current}, boss)
    await db.flush()

    assert result["changed"] is False
    after = len(
        (await db.execute(select(AdminActionLog).where(AdminActionLog.action_type == "Система")))
        .scalars()
        .all()
    )
    assert after == before
