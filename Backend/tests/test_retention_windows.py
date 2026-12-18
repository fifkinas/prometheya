"""«Зберігання даних» as a choice per kind, «назавжди» a value, rank 5 and up («Ш-5»).

The owner, 16.10.2026 ≈ 12:25: a finer setting per kind, the card for the shift
lead, the director and the programmer only, and «не удалять никогда» a value a
person can pick. His answer of ≈ 12:30: «назавжди» is the business default,
so nothing is deleted after the deploy until somebody chooses; of ≈ 12:50: only
what was ever purged gets a kind.

Pinned here: the registry; the three routes and their refusals; the journal
line; the rank door; the 03:10 job -- nothing business at the defaults (the
«Ш-1» cases, kept), each kind by its window, a failing kind not stopping the
next; and that each kind's count is the number its purge removes.
"""

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import delete, func, select
from stock_helpers import default_warehouse_id

from core.timeutils import KYIV_TZ, now_kyiv, today_kyiv
from database.models import (
    AdminActionLog,
    Attendance,
    AttendanceAudit,
    AttendanceHistory,
    Material,
    MaterialTransaction,
    PrintAgent,
    RetentionWindow,
    Shift,
    StationDevice,
    WorkerJournalEntry,
    WorkerSession,
    WorkLog,
)
from main import CONSTRAINT_MESSAGES
from services import retention_job, retention_windows
from services.retention_windows import RETENTION_KINDS

# asyncio_mode is `auto` (pytest.ini); two tests here are synchronous.
pytestmark = pytest.mark.db

ROUTE = "/api/v1/director/retention-windows"
PREVIEW = f"{ROUTE}/preview"
REFUSAL = "Вікна зберігання даних змінюють керівник зміни, директор і програміст"
BUSINESS = ("exported_shifts", "attendance_history", "worker_journal", "cosmetic_journal")
TECHNICAL = ("sessions", "absent_devices")


class _Handle:
    """Hands the job the test's session instead of opening its own."""

    def __init__(self, session):
        self._session = session

    async def __aenter__(self):
        return self._session

    async def __aexit__(self, *exc):
        return False


@pytest.fixture
def run_job(db, monkeypatch):
    """The job inside the test's transaction: `commit()` only releases a savepoint."""
    monkeypatch.setattr(retention_job, "AsyncSessionLocal", lambda: _Handle(db))
    return retention_job.apply_retention_windows


@pytest_asyncio.fixture(autouse=True)
async def fresh_redis_connections():
    """See test_ui_settings.py: the PUT and the preview go through the rate limiter."""
    from core.redis_client import redis_client

    await redis_client.connection_pool.disconnect()
    yield
    await redis_client.connection_pool.disconnect()


@pytest_asyncio.fixture
async def no_rows(db):
    """Every kind at its default: the migration's two technical rows removed."""
    await db.execute(delete(RetentionWindow))
    await db.flush()


async def choose(db, kind: str, days: int | None) -> None:
    db.add(RetentionWindow(kind=kind, days=days))
    await db.flush()


async def system_lines(db) -> list[str]:
    return list(
        (
            await db.execute(
                select(AdminActionLog.description)
                .where(AdminActionLog.action_type == "Система")
                .order_by(AdminActionLog.id)
            )
        ).scalars()
    )


# ---------------------------------------------------------------------------
# Data the purges reach
# ---------------------------------------------------------------------------


async def old_journal_rows(db, person, days_old: int, now: datetime | None = None) -> None:
    stamp = (now or now_kyiv()) - timedelta(days=days_old)
    db.add(
        WorkerJournalEntry(
            worker_id=person.id,
            actor_name="Директор",
            action_type="other",
            details=f"{days_old} днів тому",
            created_at=stamp,
        )
    )
    db.add(
        AttendanceHistory(
            worker_id=person.id,
            work_date=stamp.astimezone(KYIV_TZ).date(),
            actor_name="Директор",
            action="reset",
            details="скинув явку",
            created_at=stamp,
        )
    )
    for action, description in (
        ("Явка", f"Виправлено явку {days_old}"),
        ("Фото", f"Замінено фото {days_old}"),
    ):
        db.add(
            AdminActionLog(
                admin_name="Директор",
                action_type=action,
                description=description,
                timestamp=stamp,
            )
        )
    await db.flush()


async def a_finished_session(db, person, quiet_days: int) -> None:
    stamp = now_kyiv() - timedelta(days=quiet_days)
    db.add(
        WorkerSession(
            worker_id=person.id,
            jti=uuid4().hex,
            device_label=f"Телефон {quiet_days}",
            expires_at=stamp,
            last_seen_at=stamp,
            revoked_at=stamp,
        )
    )
    await db.flush()


async def an_absent_device(db, absent_days: int) -> StationDevice:
    now = datetime.now(UTC)
    agent = PrintAgent(
        label_uk="",
        hostname=f"station-{uuid4().hex[:6]}",
        registered_at=now,
        registered_by_name="Тест Директор",
    )
    db.add(agent)
    await db.flush()
    row = StationDevice(
        agent_id=agent.id,
        kind="hid",
        device_key=f"usb:{uuid4().hex[:12]}",
        bus_path="1-1.3",
        vendor_id="0c2e",
        product_id="0001",
        manufacturer="Honeywell",
        product="Voyager",
        serial=None,
        label_uk="",
        present=False,
        first_seen_at=now - timedelta(days=absent_days + 1),
        last_seen_at=now - timedelta(days=absent_days),
        absent_since=now - timedelta(days=absent_days),
    )
    db.add(row)
    await db.flush()
    return row


async def a_day(db, make_worker, make_shift, status: str, days_old: int) -> Shift:
    """A shift with one attendance (and its audit row) and one output line."""
    foreman = await make_worker("sub_admin")
    person = await make_worker("worker")
    shift = await make_shift(foreman, status=status, date=today_kyiv() - timedelta(days=days_old))
    mark = Attendance(shift_id=shift.id, worker_id=person.id, is_present=True, hours=9, minutes=0)
    db.add(mark)
    db.add(WorkLog(shift_id=shift.id, worker_id=person.id, task_type="assembly", amount=3))
    await db.flush()
    db.add(AttendanceAudit(attendance_id=mark.id, old_is_present=False, new_is_present=True))
    await db.flush()
    return shift


async def count(db, model, *where) -> int:
    return int(
        (await db.execute(select(func.count()).select_from(model).where(*where))).scalar_one()
    )


# ---------------------------------------------------------------------------
# The registry
# ---------------------------------------------------------------------------


def test_the_registry_holds_the_six_kinds_the_owner_answered():
    codes = [kind.code for kind in RETENTION_KINDS]
    assert codes == [*BUSINESS, *TECHNICAL]
    assert len(set(codes)) == len(codes)
    for kind in RETENTION_KINDS:
        assert callable(kind.count) and callable(kind.purge), kind.code
        assert 1 <= kind.floor < kind.ceiling <= 3650, kind.code
        assert kind.label_uk and kind.explain_uk, kind.code
        assert len(kind.counted) == len(kind.unit) == len(kind.unit_acc) == 3, kind.code
    defaults = {kind.code: kind.default_days for kind in RETENTION_KINDS}
    assert [defaults[code] for code in BUSINESS] == [None] * 4
    assert [defaults[code] for code in TECHNICAL] == [30, 30]
    assert {kind.code: kind.group for kind in RETENTION_KINDS} == {
        **dict.fromkeys(BUSINESS, "business"),
        **dict.fromkeys(TECHNICAL, "technical"),
    }


def test_every_kind_fits_inside_the_one_check():
    """The CHECK is 1-3650 or NULL; every kind's own bounds must lie inside it,
    or the service would accept a value the database then refuses as a 500."""
    assert (
        CONSTRAINT_MESSAGES["ck_retention_windows_days"]
        == "Вікно зберігання - від 1 до 3650 днів або назавжди"
    )
    assert all(k.floor >= 1 and k.ceiling <= 3650 for k in RETENTION_KINDS)
    assert not any(name.startswith("ck_retention_settings_") for name in CONSTRAINT_MESSAGES)


# ---------------------------------------------------------------------------
# GET and the preview
# ---------------------------------------------------------------------------


async def test_with_no_rows_every_kind_shows_its_default(client, make_worker, auth_cookie, no_rows):
    boss = await make_worker("super_admin")

    answer = await client.get(ROUTE, headers=auth_cookie(boss))

    assert answer.status_code == 200, answer.text
    data = answer.json()["data"]
    assert data["night_at"] == "03:10"
    kinds = {kind["code"]: kind for kind in data["kinds"]}
    assert list(kinds) == [*BUSINESS, *TECHNICAL]
    for code in BUSINESS:
        assert kinds[code]["days"] is None
        assert kinds[code]["tonight"] is None
        assert kinds[code]["changed_by"] is None and kinds[code]["changed_at"] is None
    for code in TECHNICAL:
        assert kinds[code]["days"] == 30
        assert kinds[code]["tonight"]["rows"] == 0
    exported = kinds["exported_shifts"]
    assert exported["label"] == "Експортовані зміни з явкою і виробітком"
    assert exported["group"] == "business"
    assert (exported["floor"], exported["ceiling"], exported["default_days"]) == (30, 3650, None)
    assert exported["unit"] == ["зміна", "зміни", "змін"]
    assert exported["unit_acc"] == ["зміну", "зміни", "змін"]


async def test_a_chosen_window_says_who_and_counts_tonight(
    client, db, make_worker, make_shift, auth_cookie, no_rows
):
    boss = await make_worker("super_admin", full_name="Директор Тестовий")
    await a_day(db, make_worker, make_shift, "exported", days_old=100)
    await a_day(db, make_worker, make_shift, "draft", days_old=100)
    db.add(RetentionWindow(kind="exported_shifts", days=60, changed_by_id=boss.id))
    await db.flush()

    answer = await client.get(ROUTE, headers=auth_cookie(boss))

    exported = next(k for k in answer.json()["data"]["kinds"] if k["code"] == "exported_shifts")
    assert exported["days"] == 60
    assert exported["changed_by"] == "Директор Тестовий"
    assert exported["changed_at"]
    assert exported["tonight"] == {
        "rows": 1,
        "oldest": (today_kyiv() - timedelta(days=100)).isoformat(),
        "until": (today_kyiv() - timedelta(days=60)).isoformat(),
    }


async def test_the_preview_counts_a_window_not_yet_saved(
    client, db, make_worker, auth_cookie, no_rows
):
    boss = await make_worker("super_admin")
    person = await make_worker("worker")
    await old_journal_rows(db, person, days_old=200)
    await old_journal_rows(db, person, days_old=10)

    answer = await client.get(
        PREVIEW, params={"kind": "worker_journal", "days": 90}, headers=auth_cookie(boss)
    )

    assert answer.status_code == 200, answer.text
    data = answer.json()["data"]
    assert data["rows"] == 1
    assert data["oldest"] == (now_kyiv() - timedelta(days=200)).date().isoformat()
    # Nothing was saved by asking.
    assert await count(db, RetentionWindow, RetentionWindow.kind == "worker_journal") == 0


async def test_the_preview_refuses_a_window_outside_the_kind(client, make_worker, auth_cookie):
    boss = await make_worker("super_admin")

    below = await client.get(
        PREVIEW, params={"kind": "sessions", "days": 6}, headers=auth_cookie(boss)
    )
    unknown = await client.get(
        PREVIEW, params={"kind": "print_logs", "days": 60}, headers=auth_cookie(boss)
    )

    assert below.status_code == 422
    assert below.json()["detail"] == "„Історія сеансів“ - від 7 до 365 днів або назавжди"
    assert unknown.status_code == 422
    assert unknown.json()["detail"] == "Невідоме налаштування зберігання: print_logs"


# ---------------------------------------------------------------------------
# PUT
# ---------------------------------------------------------------------------


async def test_an_unknown_kind_is_refused_and_nothing_is_written(
    client, db, make_worker, auth_cookie, no_rows
):
    boss = await make_worker("super_admin")

    answer = await client.put(
        ROUTE,
        json={"changes": [{"kind": "sessions", "days": 90}, {"kind": "print_logs", "days": 30}]},
        headers=auth_cookie(boss),
    )

    assert answer.status_code == 422
    assert answer.json()["detail"] == "Невідоме налаштування зберігання: print_logs"
    assert await count(db, RetentionWindow) == 0


async def test_below_the_floor_is_refused_in_the_kinds_own_words(
    client, db, make_worker, auth_cookie, no_rows
):
    boss = await make_worker("super_admin")

    answer = await client.put(
        ROUTE,
        json={"changes": [{"kind": "worker_journal", "days": 29}]},
        headers=auth_cookie(boss),
    )

    assert answer.status_code == 422
    assert answer.json()["detail"] == "„Журнал працівника“ - від 30 до 3650 днів або назавжди"
    assert await count(db, RetentionWindow) == 0


async def test_forever_is_accepted_for_every_kind(client, db, make_worker, auth_cookie):
    boss = await make_worker("super_admin")

    answer = await client.put(
        ROUTE,
        json={"changes": [{"kind": kind.code, "days": None} for kind in RETENTION_KINDS]},
        headers=auth_cookie(boss),
    )

    assert answer.status_code == 200, answer.text
    data = answer.json()["data"]
    assert all(kind["days"] is None and kind["tonight"] is None for kind in data["kinds"])
    # The two technical kinds moved (30 → «назавжди»); the four business ones
    # were at their default already, so only two rows say who chose.
    assert data["changed"] is True
    rows = (await db.execute(select(RetentionWindow.kind, RetentionWindow.changed_by_id))).all()
    assert sorted(rows) == [("absent_devices", boss.id), ("sessions", boss.id)]


async def test_the_journal_names_old_and_new_with_forever_as_a_word(db, make_worker, no_rows):
    boss = await make_worker("super_admin")

    data = await retention_windows.set_windows(
        db, [("sessions", 90), ("exported_shifts", 60)], boss
    )

    assert data["changed"] is True
    # Registry order, not payload order.
    assert await system_lines(db) == [
        "Зберігання даних: «Експортовані зміни з явкою і виробітком» назавжди → 60 днів; "
        "«Історія сеансів» 30 → 90 днів"
    ]

    await retention_windows.set_windows(db, [("exported_shifts", None)], boss)

    assert (await system_lines(db))[-1] == (
        "Зберігання даних: «Експортовані зміни з явкою і виробітком» 60 днів → назавжди"
    )


async def test_a_change_back_to_the_default_still_writes_a_row(db, make_worker, no_rows):
    boss = await make_worker("super_admin")
    await retention_windows.set_windows(db, [("sessions", 90)], boss)

    await retention_windows.set_windows(db, [("sessions", 30)], boss)

    row = await db.get(RetentionWindow, "sessions")
    assert row is not None and row.days == 30 and row.changed_by_id == boss.id
    assert (await system_lines(db))[-1] == "Зберігання даних: «Історія сеансів» 90 → 30 днів"


async def test_nothing_moved_writes_nothing(db, make_worker, no_rows):
    boss = await make_worker("super_admin")

    data = await retention_windows.set_windows(
        db, [("sessions", 30), ("exported_shifts", None)], boss
    )

    assert data["changed"] is False
    assert await count(db, RetentionWindow) == 0
    assert await system_lines(db) == []


async def test_the_put_answers_the_get_shape(client, make_worker, auth_cookie):
    boss = await make_worker("super_admin")

    answer = await client.put(
        ROUTE,
        json={"changes": [{"kind": "cosmetic_journal", "days": 365}]},
        headers=auth_cookie(boss),
    )

    assert answer.status_code == 200, answer.text
    data = answer.json()["data"]
    assert data["changed"] is True and data["night_at"] == "03:10"
    cosmetic = next(k for k in data["kinds"] if k["code"] == "cosmetic_journal")
    assert cosmetic["days"] == 365 and cosmetic["tonight"]["rows"] == 0


# ---------------------------------------------------------------------------
# The door is a rank
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("role", ["sub_admin", "hr"])
async def test_below_rank_5_a_ticked_right_does_not_open_the_card(
    client, db, make_worker, auth_cookie, role
):
    person = await make_worker(role, granted_permissions=["manage_system"])
    before = await db.scalar(select(RetentionWindow.days).where(RetentionWindow.kind == "sessions"))

    reads = await client.get(ROUTE, headers=auth_cookie(person))
    peeks = await client.get(
        PREVIEW, params={"kind": "sessions", "days": 60}, headers=auth_cookie(person)
    )
    writes = await client.put(
        ROUTE, json={"changes": [{"kind": "sessions", "days": 60}]}, headers=auth_cookie(person)
    )

    for answer in (reads, peeks, writes):
        assert answer.status_code == 403, answer.text
        assert answer.json()["detail"] == REFUSAL
    after = await db.scalar(select(RetentionWindow.days).where(RetentionWindow.kind == "sessions"))
    assert after == before != 60


@pytest.mark.parametrize("role", ["shift_lead", "super_admin", "programmer"])
async def test_the_three_posts_open_it(client, make_worker, auth_cookie, role):
    person = await make_worker(role)

    reads = await client.get(ROUTE, headers=auth_cookie(person))
    writes = await client.put(
        ROUTE, json={"changes": [{"kind": "sessions", "days": 60}]}, headers=auth_cookie(person)
    )

    assert reads.status_code == 200, reads.text
    assert writes.status_code == 200, writes.text


async def test_under_view_as_the_door_reads_the_viewed_person(client, make_worker, device_cookie):
    boss = await make_worker("super_admin")
    foreman = await make_worker("sub_admin", full_name="Бригадир Тестовий")
    lead = await make_worker("shift_lead", full_name="Керівник Тестовий")
    headers = await device_cookie(boss)

    async def as_(person) -> int:
        entered = await client.post(f"/api/v1/admin/view-as/{person.id}", headers=headers)
        assert entered.status_code == 200, entered.text
        token = entered.cookies.get("view_as")
        both = {"Cookie": f"{headers['Cookie']}; view_as={token}"}
        return (await client.get(ROUTE, headers=both)).status_code

    assert await as_(foreman) == 403
    assert await as_(lead) == 200


# ---------------------------------------------------------------------------
# The 03:10 job
# ---------------------------------------------------------------------------


async def test_at_the_defaults_nothing_business_moves(
    db, make_worker, make_shift, run_job, no_rows
):
    """«Ш-1»'s promise kept as the default: a year-old exported day, dossier
    line, attendance edit and cosmetic «Фото» line all stand, while the two
    technical kinds are purged at their 30 days."""
    person = await make_worker("worker")
    shift = await a_day(db, make_worker, make_shift, "exported", days_old=365)
    await old_journal_rows(db, person, days_old=365)
    await a_finished_session(db, person, quiet_days=31)
    await a_finished_session(db, person, quiet_days=29)
    old_device = await an_absent_device(db, absent_days=31)
    new_device = await an_absent_device(db, absent_days=29)
    old_id, new_id = old_device.id, new_device.id

    removed = await run_job()

    assert removed == {"sessions": 1, "absent_devices": 1}
    assert await count(db, Shift, Shift.id == shift.id) == 1
    assert await count(db, Attendance, Attendance.shift_id == shift.id) == 1
    assert await count(db, WorkLog, WorkLog.shift_id == shift.id) == 1
    assert await count(db, WorkerJournalEntry, WorkerJournalEntry.worker_id == person.id) == 1
    assert await count(db, AttendanceHistory, AttendanceHistory.worker_id == person.id) == 1
    assert await count(db, AdminActionLog, AdminActionLog.description == "Замінено фото 365") == 1
    sessions = (await db.execute(select(WorkerSession.device_label))).scalars().all()
    assert sessions == ["Телефон 29"]
    db.expunge_all()
    assert await db.get(StationDevice, old_id) is None
    assert await db.get(StationDevice, new_id) is not None
    # Technical kinds log only: no journal line at all.
    assert await system_lines(db) == []


async def test_a_window_on_exported_shifts_takes_the_day_with_it(
    db, make_worker, make_shift, run_job, no_rows
):
    material = Material(name=f"Нікель {uuid4().hex[:6]}", unit="м")
    db.add(material)
    await db.flush()
    gone = await a_day(db, make_worker, make_shift, "exported", days_old=100)
    draft = await a_day(db, make_worker, make_shift, "draft", days_old=100)
    closed = await a_day(db, make_worker, make_shift, "closed", days_old=100)
    recent = await a_day(db, make_worker, make_shift, "exported", days_old=10)
    db.add(
        MaterialTransaction(
            material_id=material.id,
            warehouse_id=await default_warehouse_id(db),
            amount=Decimal("-2"),
            tx_type="AUTO_SPEND",
            shift_id=gone.id,
            actor_name="Бригадир",
        )
    )
    await db.flush()
    gone_id = gone.id
    marks = list(
        (await db.execute(select(Attendance.id).where(Attendance.shift_id == gone_id))).scalars()
    )
    await choose(db, "exported_shifts", 60)

    removed = await run_job()

    assert removed["exported_shifts"] == 1
    db.expunge_all()
    assert await count(db, Shift, Shift.id == gone_id) == 0
    assert await count(db, Attendance, Attendance.shift_id == gone_id) == 0
    assert await count(db, WorkLog, WorkLog.shift_id == gone_id) == 0
    assert await count(db, AttendanceAudit, AttendanceAudit.attendance_id.in_(marks)) == 0
    for kept in (draft, closed, recent):
        assert await count(db, Shift, Shift.id == kept.id) == 1
        assert await count(db, Attendance, Attendance.shift_id == kept.id) == 1
    # The ledger keeps its row and loses only the link.
    ledger = (
        await db.execute(
            select(MaterialTransaction.shift_id).where(
                MaterialTransaction.material_id == material.id
            )
        )
    ).scalars()
    assert ledger.all() == [None]
    until = (today_kyiv() - timedelta(days=60)).strftime("%d.%m.%Y")
    assert await system_lines(db) == [
        f"Нічне очищення за вікнами зберігання: 1 експортована зміна до {until} "
        "(з явкою і виробітком)"
    ]


# The night job's clock: the wall clock, and two fixed moments either side of
# midnight whose 60-day cutoff reaches back across the 25.10.2026 DST change.
# The window is 60 x 24 h of real time, so at 23:30 Kyiv (+02:00) the cutoff
# lands at 00:30 (+03:00) of the next calendar day -- the line prints that day.
JOB_CLOCKS = [
    pytest.param(None, None, id="wall-clock"),
    pytest.param(datetime(2026, 10, 31, 23, 30, tzinfo=KYIV_TZ), "02.09.2026", id="23:30-kyiv"),
    pytest.param(datetime(2026, 11, 1, 0, 30, tzinfo=KYIV_TZ), "02.09.2026", id="00:30-kyiv"),
]


@pytest.mark.parametrize(("clock", "printed"), JOB_CLOCKS)
async def test_windows_on_the_three_journal_kinds(
    db, make_worker, run_job, no_rows, clock, printed
):
    # In UTC, as the scheduler's job reads its clock (`datetime.now(UTC)`).
    moment = (clock or datetime.now(UTC)).astimezone(UTC)
    person = await make_worker("worker")
    await old_journal_rows(db, person, days_old=100, now=moment)
    await old_journal_rows(db, person, days_old=10, now=moment)
    for code in ("attendance_history", "worker_journal", "cosmetic_journal"):
        await choose(db, code, 60)

    removed = await run_job(moment)

    assert removed["attendance_history"] == 1
    assert removed["worker_journal"] == 1
    assert removed["cosmetic_journal"] == 1
    assert await count(db, WorkerJournalEntry, WorkerJournalEntry.worker_id == person.id) == 1
    assert await count(db, AttendanceHistory, AttendanceHistory.worker_id == person.id) == 1
    # The cosmetic window reaches the cosmetic line only; «Явка» is kept forever.
    assert await count(db, AdminActionLog, AdminActionLog.description == "Замінено фото 100") == 0
    assert await count(db, AdminActionLog, AdminActionLog.description == "Виправлено явку 100") == 1
    # The printed day is the Kyiv date of the cutoff instant, never wall-clock hour arithmetic.
    until = printed or (moment - timedelta(days=60)).astimezone(KYIV_TZ).strftime("%d.%m.%Y")
    assert (await system_lines(db))[-1] == (
        "Нічне очищення за вікнами зберігання: "
        f"1 запис історії правок явки до {until}, "
        f"1 запис журналу працівника до {until}, "
        f"1 косметичний запис журналу дій до {until}"
    )


async def test_a_kind_set_back_to_forever_is_skipped(
    db, make_worker, make_shift, run_job, monkeypatch, no_rows
):
    shift = await a_day(db, make_worker, make_shift, "exported", days_old=400)
    await choose(db, "exported_shifts", None)
    await choose(db, "sessions", None)
    await choose(db, "absent_devices", None)

    async def must_not_run(*_):
        raise AssertionError("a kind kept forever was queried")

    forever = {"exported_shifts", "sessions", "absent_devices"}
    monkeypatch.setattr(
        retention_job,
        "RETENTION_KINDS",
        tuple(replace(k, purge=must_not_run) if k.code in forever else k for k in RETENTION_KINDS),
    )
    removed = await run_job()

    assert removed == {}
    assert await count(db, Shift, Shift.id == shift.id) == 1


async def test_a_failing_kind_does_not_stop_the_next_and_the_job_reraises(
    db, make_worker, run_job, monkeypatch, no_rows
):
    person = await make_worker("worker")
    await old_journal_rows(db, person, days_old=100)
    await choose(db, "attendance_history", 60)
    await choose(db, "worker_journal", 60)

    broken = next(k for k in RETENTION_KINDS if k.code == "attendance_history")

    async def explode(*_):
        raise RuntimeError("диск зайнятий")

    patched = tuple(k if k is not broken else replace(k, purge=explode) for k in RETENTION_KINDS)
    monkeypatch.setattr(retention_job, "RETENTION_KINDS", patched)

    with pytest.raises(retention_job.RetentionJobError) as failure:
        await run_job()

    assert "«Історія правок явки»" in str(failure.value)
    # The next kind still ran, and its line was still journaled.
    assert await count(db, WorkerJournalEntry, WorkerJournalEntry.worker_id == person.id) == 0
    assert await count(db, AttendanceHistory, AttendanceHistory.worker_id == person.id) == 1
    assert "1 запис журналу працівника" in (await system_lines(db))[-1]


@pytest.mark.parametrize("code", [kind.code for kind in RETENTION_KINDS])
async def test_the_count_is_what_the_purge_removes(db, make_worker, make_shift, code, no_rows):
    person = await make_worker("worker")
    for days_old in (200, 100, 10):
        await a_day(db, make_worker, make_shift, "exported", days_old=days_old)
        await old_journal_rows(db, person, days_old=days_old)
        await a_finished_session(db, person, quiet_days=days_old)
        await an_absent_device(db, absent_days=days_old)
    kind = retention_windows.KINDS_BY_CODE[code]
    days = max(kind.floor, 60)
    now = datetime.now(UTC)

    seen = await retention_windows.tally(db, kind, days, now)
    removed = await kind.purge(db, kind.cutoff(days, now))

    assert seen.rows == removed == 2
    assert (await retention_windows.tally(db, kind, days, now)).rows == 0
