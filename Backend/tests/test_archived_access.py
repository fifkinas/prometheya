"""Archiving somebody ends their access, and changing a number ends their session.

Both were found by the full-site audit of 26.08.2026 (`docs/site-audit-2026-08-26.md`,
findings H-1 and M-1) and neither had a test, because neither had the behaviour.

**H-1.** `archived_at` was a roster filter and nothing more. Every screen in the
plant hid the person — `get_allowed_workers`, the leaderboard, the HR calendar —
and no authentication path read the column at all. So somebody the plant had
parted with kept a working account, and because the geo-split lets management
work from anywhere, an archived manager's password and Telegram went on opening
the door over the internet, indefinitely.

**M-1.** The payroll number is the cookie's `sub`. Changing it therefore killed
every cookie the person held, silently: 401 on every request mid-shift while
«Пристрої» went on listing the device as live.

The shape of both fixes is the same and it is the one `admin_roles.py` already
uses for a role change and a password reset — bump `token_version`, revoke the
session rows with a reason. Neither half is redundant: the bump is what reaches
the cookies minted before `sid` existed, the rows are what make the device list
tell the truth.
"""

from datetime import timedelta

import pytest
import pytest_asyncio
from fastapi import BackgroundTasks, HTTPException
from sqlalchemy import select
from starlette.requests import Request

from core.security import create_session_token, session_expire_minutes
from core.sessions import open_session
from database.models import Worker, WorkerSession
from services.admin_archive import remove_worker, restore_worker
from services.admin_people import update_worker_profile
from services.auth_service import identify_contact, process_login
from services.foreman_service import process_auth_request

pytestmark = pytest.mark.db


CHROME_ANDROID = (
    "Mozilla/5.0 (Linux; Android 13; SM-A536B) AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/120.0.0.0 Mobile Safari/537.36"
)


class SpecUpdate:
    """What the router's payload looks like to `update_worker_profile`.

    `model_fields_set` is the real contract for the contact and start-date
    fields, so the stub has to carry one — an ordinary object would make every
    omitted key look sent.
    """

    def __init__(self, **kwargs):
        self.specialization = kwargs.pop("specialization", "solderer")
        # None is «не чіпати» — the flags' contract, not the contacts'.
        self.full_name = kwargs.pop("full_name", None)
        self.unique_code = kwargs.pop("unique_code", None)
        self.hourly_rate = 0
        self.rate_solder = 0
        self.rate_weld = 0
        self.rate_assemble = 0
        self.is_hidden = None
        self.is_hidden_from_status = None
        self.show_in_status_when_hidden = None
        self.is_hidden_from_rating = None
        self.stealth_until = None
        self.stealth_reason = None
        self.can_mark_self = None
        self.model_fields_set = set(kwargs.pop("sent", ()))


def fake_request(ip: str = "192.168.0.55") -> Request:
    return Request(
        {
            "type": "http",
            "http_version": "1.1",
            "method": "GET",
            "scheme": "http",
            "path": "/",
            "raw_path": b"/",
            "query_string": b"",
            "root_path": "",
            "headers": [(b"user-agent", CHROME_ANDROID.encode())],
            "client": (ip, 51234),
            "server": ("testserver", 80),
        }
    )


@pytest_asyncio.fixture(autouse=True)
async def fresh_redis_connections():
    """The same medicine as test_worker_sessions.py and test_role_changes.py.

    The module-level redis client pools connections bound to whichever event
    loop used them first, and every test gets its own loop. One test here goes
    through a rate-limited route, so this file dirties the pool -- and
    `test_audio_schedule.py`, the next file alphabetically, opens with a
    `disconnect()` that then raises «Event loop is closed» before its first
    test has run. Found exactly that way.
    """
    from core.redis_client import redis_client

    await redis_client.connection_pool.disconnect()
    yield
    await redis_client.connection_pool.disconnect()


@pytest_asyncio.fixture
def sign_in(db):
    """Open a device for somebody and hand back its id and its cookie header."""

    async def _sign_in(worker: Worker):
        minutes = session_expire_minutes(worker.system_role)
        jti = await open_session(db, worker, fake_request(), timedelta(minutes=minutes))
        await db.flush()
        token = create_session_token(worker, timedelta(minutes=minutes), session_id=jti)
        return jti, {"Cookie": f"worker_code={token}"}

    return _sign_in


async def live_rows(db, worker_id: int) -> list[WorkerSession]:
    res = await db.execute(
        select(WorkerSession).where(
            WorkerSession.worker_id == worker_id, WorkerSession.revoked_at.is_(None)
        )
    )
    return list(res.scalars().all())


# ---------------------------------------------------------------------------
# H-1 — archiving ends access
# ---------------------------------------------------------------------------


async def test_archiving_revokes_every_device_and_bumps_the_token_version(db, make_worker, sign_in):
    boss = await make_worker(role="super_admin")
    leaver = await make_worker(role="worker", full_name="Пішов Петро")
    leaver_id = leaver.id
    before = leaver.token_version or 0
    await sign_in(leaver)
    await sign_in(leaver)
    assert len(await live_rows(db, leaver_id)) == 2

    await remove_worker(db, leaver_id, boss, mode="archive")
    db.expire_all()

    assert await live_rows(db, leaver_id) == []
    still = (await db.execute(select(Worker).where(Worker.id == leaver_id))).scalar_one()
    assert (still.token_version or 0) == before + 1


async def test_the_ended_device_says_why_it_ended(db, make_worker, sign_in):
    """«Переведено в архів» is what the person reads if they ever see the list
    again — and what whoever is looking into a strange login reads today."""
    boss = await make_worker(role="super_admin")
    leaver = await make_worker(role="worker")
    leaver_id = leaver.id
    jti, _ = await sign_in(leaver)

    await remove_worker(db, leaver_id, boss, mode="archive")
    db.expire_all()

    row = (await db.execute(select(WorkerSession).where(WorkerSession.jti == jti))).scalar_one()
    assert row.revoked_at is not None
    assert row.revoked_reason == "Переведено в архів"


async def test_an_archived_persons_cookie_is_refused_and_told_why(client, db, make_worker, sign_in):
    """The third layer. The bump above already kills this cookie — this proves
    the column itself now means something to authentication, so a row archived
    by hand in the database is refused too."""
    hand = await make_worker(role="worker")
    _, cookie = await sign_in(hand)
    await db.commit()

    ok = await client.get("/api/v1/auth/profile", headers=cookie)
    assert ok.status_code == 200

    # Archived directly, deliberately skipping the service that would revoke.
    from core.timeutils import now_kyiv

    hand.archived_at = now_kyiv()
    await db.commit()

    refused = await client.get("/api/v1/auth/profile", headers=cookie)
    assert refused.status_code == 403
    assert "архів" in refused.json()["detail"]


async def test_a_failed_trainee_is_refused_without_the_word_archive(
    client, db, make_worker, sign_in
):
    """The last door that still said «архів» about somebody who did not pass.

    Every screen learned the owner's rule of 12.09.2026 and this refusal had
    not — and it is the one sentence such a person ever reads about themselves,
    because they are refused at the door rather than shown a screen.
    """
    from core.timeutils import now_kyiv
    from core.worker_status import INTERNSHIP_FAILED

    trainee = await make_worker(role="worker")
    _, cookie = await sign_in(trainee)
    await db.commit()

    trainee.archived_at = now_kyiv()
    trainee.archive_reason = INTERNSHIP_FAILED
    await db.commit()

    refused = await client.get("/api/v1/auth/profile", headers=cookie)
    assert refused.status_code == 403
    detail = refused.json()["detail"]
    assert "архів" not in detail.lower(), "про стажера так не пишуть"
    assert "Стажування не пройдено" in detail
    assert "кадровика" in detail


async def test_an_archived_worker_cannot_log_in_and_is_told_nothing_extra(db, make_worker):
    """Same answer as an unknown number: the login screen must not become a
    list of who has left."""
    boss = await make_worker(role="super_admin")
    leaver = await make_worker(role="worker", phone="+380501112233")
    leaver_id = leaver.id
    await remove_worker(db, leaver_id, boss, mode="archive")
    db.expire_all()

    with pytest.raises(HTTPException) as archived:
        await process_login("+380501112233", db)
    with pytest.raises(HTTPException) as unknown:
        await process_login("+380509998877", db)

    assert archived.value.status_code == unknown.value.status_code == 404
    assert archived.value.detail == unknown.value.detail


async def test_an_archived_manager_cannot_reach_the_password_door(db, make_worker):
    """The door that matters most: management is exempt from the LAN check, so
    this is the one an ex-foreman could knock on from anywhere."""
    boss = await make_worker(role="super_admin")
    gone = await make_worker(role="sub_admin", unique_code="777", password_hash="x")
    gone_id = gone.id
    await remove_worker(db, gone_id, boss, mode="archive")
    db.expire_all()

    # A real BackgroundTasks rather than a stub: the refusal happens long
    # before anything is queued on it, and a stub would have to imitate an
    # interface this test is not about.
    tasks = BackgroundTasks()
    with pytest.raises(HTTPException) as archived:
        await process_auth_request("777", "whatever", db, tasks)
    with pytest.raises(HTTPException) as unknown:
        await process_auth_request("no-such-number", "whatever", db, tasks)

    assert archived.value.status_code == unknown.value.status_code == 404
    assert archived.value.detail == unknown.value.detail


async def test_identify_treats_an_archived_contact_as_a_stranger(db, make_worker):
    """This outcome decides whether the screen offers the Telegram bot link,
    and redeeming that link binds a chat and greets it by payroll number."""
    boss = await make_worker(role="super_admin")
    leaver = await make_worker(role="sub_admin", phone="+380501112244", password_hash="x")
    leaver_id = leaver.id
    await remove_worker(db, leaver_id, boss, mode="archive")
    db.expire_all()

    outcome, found = await identify_contact("+380501112244", db)

    assert outcome == "unknown"
    assert found is None


async def test_coming_back_from_the_archive_means_logging_in_again(db, make_worker, sign_in):
    """`restore_worker` un-archives and nothing else. The old cookies stay dead,
    which is the right answer for a seasonal hand returning in spring."""
    boss = await make_worker(role="super_admin")
    boss_id = boss.id
    seasonal = await make_worker(role="worker")
    seasonal_id = seasonal.id
    await sign_in(seasonal)
    await remove_worker(db, seasonal_id, boss, mode="archive")
    db.expire_all()
    # Re-read rather than reuse: the commit inside `remove_worker` plus the
    # expire_all above leave every held instance empty, and `assert_can_manage`
    # reads `boss.system_role` synchronously (MissingGreenlet).
    boss = (await db.execute(select(Worker).where(Worker.id == boss_id))).scalar_one()
    bumped = (
        (await db.execute(select(Worker).where(Worker.id == seasonal_id)))
        .scalar_one()
        .token_version
    )

    await restore_worker(db, seasonal_id, boss)
    db.expire_all()

    back = (await db.execute(select(Worker).where(Worker.id == seasonal_id))).scalar_one()
    assert back.archived_at is None
    assert back.token_version == bumped
    assert await live_rows(db, seasonal_id) == []


# ---------------------------------------------------------------------------
# M-1 — changing the payroll number ends the session it identified
# ---------------------------------------------------------------------------


async def test_changing_the_payroll_number_revokes_the_devices_it_named(db, make_worker, sign_in):
    boss = await make_worker(role="super_admin")
    person = await make_worker(role="worker", unique_code="301")
    person_id = person.id
    before = person.token_version or 0
    jti, _ = await sign_in(person)

    await update_worker_profile(db, person_id, SpecUpdate(unique_code="302"), boss)
    db.expire_all()

    row = (await db.execute(select(WorkerSession).where(WorkerSession.jti == jti))).scalar_one()
    assert row.revoked_reason == "Змінено табельний номер"
    moved = (await db.execute(select(Worker).where(Worker.id == person_id))).scalar_one()
    assert moved.unique_code == "302"
    assert (moved.token_version or 0) == before + 1


async def test_a_save_that_leaves_the_number_alone_signs_nobody_out(db, make_worker, sign_in):
    """The edit that matters is the number, not the save. A rates-only or
    posts-only edit must not throw the person off the tablet mid-shift."""
    boss = await make_worker(role="super_admin")
    person = await make_worker(role="worker", unique_code="303")
    person_id = person.id
    before = person.token_version or 0
    await sign_in(person)

    await update_worker_profile(
        db, person_id, SpecUpdate(specialization="welder", unique_code="303"), boss
    )
    db.expire_all()

    assert len(await live_rows(db, person_id)) == 1
    same = (await db.execute(select(Worker).where(Worker.id == person_id))).scalar_one()
    assert (same.token_version or 0) == before
