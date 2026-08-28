"""A cookie from before the device list, taken onto it.

`worker_sessions` shipped on 26.08.2026. Every cookie older than that carries
no `sid`, and `a9f4d21e6b70` promised those would keep working — a deploy that
signs the whole shift out at six in the morning is not a security improvement.
They do keep working. What nobody thought about is that they are also
INVISIBLE: «Пристрої» lists rows in that table, and there is no row for a
cookie minted before it existed.

The person most likely to still hold one is whoever has not had to sign in,
because a management session lasts a week and renews itself on activity. That
is the owner. He opened his own device list on 27.08.2026 and found it empty,
which is the worst possible answer from a screen you visit BECAUSE you suspect
a session you did not open.

So `get_current_user` adopts such a cookie: it writes the row from the request
in hand and re-mints the cookie carrying its id. The tests here are the three
things that make that safe, the one thing it must not touch, and — since it
did all of that in complete silence, success and failure alike — the line it
now leaves behind whichever way it went.
"""

from datetime import UTC, datetime, timedelta

import jwt
import pytest
import pytest_asyncio
from sqlalchemy import func, select

from core.security import (
    ALGORITHM,
    MANAGEMENT_SESSION_EXPIRE_MINUTES,
    SECRET_KEY,
    _long_session_flag_warned,
    create_access_token,
    create_session_token,
    session_expire_minutes,
    warn_if_long_session_flag_cleared,
)
from core.sessions import session_id_for_cookie
from database.models import Worker, WorkerSession

pytestmark = pytest.mark.asyncio

# Any authenticated route would do; this one is cheap, self-scoped and is the
# screen the whole change exists for.
DEVICES = "/api/v1/auth/sessions"

CHROME_WINDOWS = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/120.0.0.0 Safari/537.36"
)

# A management cookie with MOST of its week still ahead of it — the one state
# in which `session_renewal` leaves it alone. Anything shorter is past halfway
# and gets re-minted for a fresh week, which is behaviour that predates this
# file and would hide what the adoption does on its own.
UNTOUCHED_MINUTES = int(MANAGEMENT_SESSION_EXPIRE_MINUTES * 0.9)


@pytest_asyncio.fixture(autouse=True)
async def fresh_redis_connections():
    """See test_worker_sessions.py: the routes here go through the limiter, and
    the module-level pool binds its connections to the first event loop that
    used them."""
    from core.redis_client import redis_client

    await redis_client.connection_pool.disconnect()
    yield
    await redis_client.connection_pool.disconnect()


def old_cookie(worker: Worker, minutes: int | None = None) -> dict:
    """Exactly what the plant was holding the day before sessions shipped.

    Built through `create_access_token` rather than `create_session_token`, so
    there is no `sid` claim at all — not an empty one, absent.
    """
    minutes = minutes if minutes is not None else session_expire_minutes(worker.system_role)
    token = create_access_token(
        {"sub": worker.unique_code}, expires_delta=timedelta(minutes=minutes)
    )
    return {"Cookie": f"worker_code={token}", "User-Agent": CHROME_WINDOWS}


def token_from(response) -> str:
    """The cookie the server just set, if it set one."""
    raw = response.headers.get("set-cookie")
    assert raw is not None, "очікували Set-Cookie у відповіді"
    return raw.split("worker_code=", 1)[1].split(";", 1)[0]


def claims_of(token: str) -> dict:
    return jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])


async def rows_for(db, worker: Worker) -> int:
    return (
        await db.execute(
            select(func.count(WorkerSession.id)).where(WorkerSession.worker_id == worker.id)
        )
    ).scalar_one()


class TestTheUpgradeItself:
    async def test_the_first_request_puts_the_device_on_the_list(
        self, client, db, make_worker, auth_cookie
    ):
        owner = await make_worker(role="super_admin")
        await db.commit()

        res = await client.get(DEVICES, headers=old_cookie(owner))

        assert res.status_code == 200
        # And the answer to the very request that created it already shows it,
        # rather than the person having to reload to see their own laptop.
        sessions = res.json()["sessions"]
        assert len(sessions) == 1
        assert sessions[0]["device"] == "Chrome на Windows"
        assert sessions[0]["is_current"] is True

    async def test_and_hands_back_a_cookie_that_names_it(self, client, db, make_worker):
        owner = await make_worker(role="super_admin")
        await db.commit()
        headers = old_cookie(owner)

        res = await client.get(DEVICES, headers=headers)

        minted = claims_of(token_from(res))
        assert minted["sid"] == session_id_for_cookie(headers["Cookie"].split("worker_code=", 1)[1])

    async def test_without_moving_the_clock(self, client, db, make_worker):
        """Being adopted is not a quiet week's extension.

        The re-minted cookie carries the time its predecessor had left, and the
        row says the same. Getting this wrong would make the upgrade a way to
        keep a session alive forever by never signing in.
        """
        owner = await make_worker(role="super_admin")
        await db.commit()
        headers = old_cookie(owner, minutes=UNTOUCHED_MINUTES)
        before = claims_of(headers["Cookie"].split("worker_code=", 1)[1])["exp"]

        res = await client.get(DEVICES, headers=headers)

        after = claims_of(token_from(res))["exp"]
        # One second of slack: the two are computed on either side of a request.
        assert abs(after - before) <= 1

    async def test_the_row_expires_with_the_cookie_it_came_from(self, client, db, make_worker):
        owner = await make_worker(role="super_admin")
        await db.commit()
        headers = old_cookie(owner, minutes=UNTOUCHED_MINUTES)

        await client.get(DEVICES, headers=headers)

        row = (
            await db.execute(select(WorkerSession).where(WorkerSession.worker_id == owner.id))
        ).scalar_one()
        expected = datetime.now(UTC) + timedelta(minutes=UNTOUCHED_MINUTES)
        assert abs((row.expires_at - expected).total_seconds()) < 60


class TestOneDeviceAndNotTen:
    async def test_the_same_cookie_used_again_adds_nothing(self, client, db, make_worker):
        """The reason the `sid` is derived from the cookie instead of random.

        A dashboard fires a handful of requests the moment it loads, all with
        the same cookie and none of them yet holding the answer to the others.
        Random ids would have written a row each — and MAX_LIVE_SESSIONS would
        then have revoked the person's REAL devices to make room for the
        duplicates.
        """
        owner = await make_worker(role="super_admin")
        await db.commit()
        headers = old_cookie(owner)

        for _ in range(5):
            assert (await client.get(DEVICES, headers=headers)).status_code == 200

        assert await rows_for(db, owner) == 1

    async def test_a_second_browser_is_a_second_device(self, client, db, make_worker):
        # Different cookies, so different ids: the point is one row per cookie,
        # not one row per person.
        owner = await make_worker(role="super_admin")
        await db.commit()

        await client.get(DEVICES, headers=old_cookie(owner))
        await client.get(DEVICES, headers=old_cookie(owner, minutes=UNTOUCHED_MINUTES))

        assert await rows_for(db, owner) == 2


class TestWhatItMustNotTouch:
    async def test_a_plain_worker_is_left_alone(self, client, db, make_worker):
        """Their cookie is twelve fixed hours from a QR scan on a shared tablet.

        They have no device list to appear in, and re-issuing the cookie is the
        one thing `session_renewal` refuses to do for them — a session that
        kept sliding forward would end the shift belonging to whoever touched
        the tablet last.
        """
        worker = await make_worker(role="worker")
        await db.commit()

        res = await client.get(
            "/api/v1/auth/sessions",
            headers={**old_cookie(worker), "X-Forwarded-For": "192.168.0.55"},
        )

        assert res.status_code == 200
        assert await rows_for(db, worker) == 0
        assert res.headers.get("set-cookie") is None

    async def test_a_revoked_account_writes_no_row(self, client, db, make_worker):
        """Every refusal in `get_current_user` comes first, on purpose.

        A cookie killed by a `token_version` bump must die exactly as before —
        and must not leave a device behind on its way out, which would be this
        change inventing evidence of a login that never happened.
        """
        owner = await make_worker(role="super_admin")
        await db.commit()
        headers = old_cookie(owner)
        owner.token_version = (owner.token_version or 0) + 1
        await db.commit()

        res = await client.get(DEVICES, headers=headers)

        assert res.status_code == 401
        assert await rows_for(db, owner) == 0

    async def test_an_archived_person_writes_no_row(self, client, db, make_worker):
        owner = await make_worker(role="super_admin")
        await db.commit()
        headers = old_cookie(owner)
        owner.archived_at = datetime.now(UTC)
        await db.commit()

        res = await client.get(DEVICES, headers=headers)

        assert res.status_code == 403
        assert await rows_for(db, owner) == 0

    async def test_a_cookie_that_already_names_a_device_is_untouched(self, client, db, make_worker):
        # The ordinary path since 26.08.2026, and the adoption must be invisible
        # to it: no second row, and the id in the cookie unchanged.
        from core.sessions import open_session
        from tests.test_worker_sessions import fake_request

        owner = await make_worker(role="super_admin")
        minutes = session_expire_minutes(owner.system_role)
        jti = await open_session(
            db, owner, fake_request(CHROME_WINDOWS), timedelta(minutes=minutes)
        )
        await db.commit()
        token = create_session_token(owner, timedelta(minutes=minutes), session_id=jti)

        res = await client.get(DEVICES, headers={"Cookie": f"worker_code={token}"})

        assert res.status_code == 200
        assert await rows_for(db, owner) == 1
        assert [s["is_current"] for s in res.json()["sessions"]] == [True]


class TestItSaysWhatItDid:
    """The adoption used to succeed and fail in exactly the same silence.

    Its only symptom either way is a «Пристрої» list that is emptier than the
    person expected -- and that screen is visited precisely by somebody who
    already suspects the answer it gives. Every branch now leaves a line.
    """

    async def test_an_adoption_names_the_person_and_the_device(
        self, client, db, make_worker, caplog
    ):
        owner = await make_worker(role="super_admin")
        await db.commit()

        with caplog.at_level("INFO", logger="prometheya.security"):
            await client.get(DEVICES, headers=old_cookie(owner))

        assert f"Adopted a pre-sessions cookie for {owner.unique_code}" in caplog.text

    async def test_a_cookie_that_does_not_say_when_it_dies_says_why_it_was_skipped(
        self, client, db, make_worker, caplog
    ):
        """No `exp`, so there is no honest `expires_at` to write.

        The cookie keeps working -- that is the whole promise -- but it cannot
        be put on a list whose column says when the session ends, and until now
        nothing anywhere recorded that the attempt had been abandoned.
        """
        owner = await make_worker(role="super_admin")
        await db.commit()
        forever = jwt.encode(
            {"sub": owner.unique_code, "ver": owner.token_version or 0},
            SECRET_KEY,
            algorithm=ALGORITHM,
        )

        with caplog.at_level("WARNING", logger="prometheya.security"):
            res = await client.get(
                DEVICES, headers={"Cookie": f"worker_code={forever}", "User-Agent": CHROME_WINDOWS}
            )

        assert res.status_code == 200
        assert await rows_for(db, owner) == 0
        assert "no readable expiry" in caplog.text
        assert owner.unique_code in caplog.text


class TestTheFlagBehindItAll:
    """Adoption is gated on `roles.long_session`, read live from the table.

    Clearing that tick in «Системні ролі» switches the whole thing off for a
    management bundle without a line of code changing, and the only sign is
    every one of those people finding «Пристрої» empty. Nothing distinguished
    that from the adoption being broken.

    The four below await nothing -- they call the guard directly. They are
    `async` because this module is marked asyncio wholesale, and a plain `def`
    under that mark is collected with a warning.
    """

    async def test_a_builtin_long_session_role_that_lost_its_flag_is_reported(self, caplog):
        _long_session_flag_warned.discard("super_admin")

        with caplog.at_level("WARNING", logger="prometheya.security"):
            warn_if_long_session_flag_cleared("super_admin")

        assert "super_admin" in caplog.text
        assert "long_session" in caplog.text

    async def test_but_only_once_for_the_role(self, caplog):
        """The condition holds on every request such a person makes.

        Their cookie never gains a `sid`, because writing one is the very thing
        being skipped -- so a dashboard's load would file the same warning a
        dozen times and the next one a dozen more.
        """
        _long_session_flag_warned.discard("super_admin")

        with caplog.at_level("WARNING", logger="prometheya.security"):
            for _ in range(5):
                warn_if_long_session_flag_cleared("super_admin")

        assert len([r for r in caplog.records if "super_admin" in r.getMessage()]) == 1

    async def test_a_role_that_is_not_meant_to_last_a_week_is_not_reported(self, caplog):
        """A plain worker's twelve hours from a QR scan are correct, not a fault."""
        _long_session_flag_warned.discard("worker")

        with caplog.at_level("WARNING", logger="prometheya.security"):
            warn_if_long_session_flag_cleared("worker")

        assert caplog.records == []

    async def test_and_neither_is_a_bundle_the_director_invented(self, caplog):
        """«Системні ролі» can create a role this code has never heard of.

        Whether it should hold a long session is that role's own business,
        recorded nowhere but the table, so there is nothing here to compare it
        against and nothing to complain about.
        """
        _long_session_flag_warned.discard("night_watch")

        with caplog.at_level("WARNING", logger="prometheya.security"):
            warn_if_long_session_flag_cleared("night_watch")

        assert caplog.records == []
