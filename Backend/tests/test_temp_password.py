"""
Handing somebody the first password of their management life.

Nothing in the system could do this before: `change_own_pin` demands the
current password and `create_worker` writes `password_hash=None`, so every
manager on the plant got theirs typed straight into the database. A newly
promoted HR manager had no way in at all — the bot asks for a password to prove
who you are before it will link the Telegram account that is the second factor.

The route that fixed it hands out a credential, so what it refuses matters as
much as what it does, and none of it had a test. Four refusals and four
side effects are pinned here:

  refuses   yourself · a superior or a peer · a QR-only worker · a stranger
  performs  a new hash · the legacy column cleared · the session revoked ·
            the plaintext returned exactly once and written down nowhere
"""

import pytest
from sqlalchemy import select

from core.passwords import verify_secret
from database.models import AdminActionLog, Worker
from services.admin_service import issue_temp_password

pytestmark = pytest.mark.db


async def _log_lines(db) -> list[str]:
    rows = await db.execute(select(AdminActionLog.description))
    return list(rows.scalars().all())


class TestWhoMayBeGivenOne:
    async def test_a_manager_gets_a_six_digit_password_that_actually_verifies(
        self, db, make_worker
    ):
        director = await make_worker("super_admin")
        manager = await make_worker("hr")

        code = await issue_temp_password(db, manager.id, director)

        assert len(code) == 6 and code.isdigit()
        assert verify_secret(code, manager.password_hash), (
            "the hash does not match what was handed out"
        )

    async def test_nobody_mints_their_own_credential(self, db, make_worker):
        """Own passwords change in your own cabinet, where the old one is asked
        for. Here it would let anyone with MANAGE_SYSTEM skip that proof."""
        director = await make_worker("super_admin")

        with pytest.raises(Exception) as refused:
            await issue_temp_password(db, director.id, director)

        assert getattr(refused.value, "status_code", None) == 400

    async def test_a_foreman_cannot_reset_a_directors_password(self, db, make_worker):
        foreman = await make_worker("sub_admin")
        director = await make_worker("super_admin")

        with pytest.raises(Exception) as refused:
            await issue_temp_password(db, director.id, foreman)

        assert getattr(refused.value, "status_code", None) == 403
        assert director.password_hash is None

    async def test_a_qr_only_worker_is_refused_rather_than_given_a_dead_credential(
        self, db, make_worker
    ):
        # A plain worker signs in by scanning the tablet. A password written
        # onto that row is a credential nothing ever checks.
        director = await make_worker("super_admin")
        worker = await make_worker("worker")

        with pytest.raises(Exception) as refused:
            await issue_temp_password(db, worker.id, director)

        assert getattr(refused.value, "status_code", None) == 409
        assert worker.password_hash is None

    async def test_a_missing_person_is_a_404_not_a_silent_no_op(self, db, make_worker):
        director = await make_worker("super_admin")

        with pytest.raises(Exception) as refused:
            await issue_temp_password(db, 10_000_000, director)

        assert getattr(refused.value, "status_code", None) == 404


class TestWhatIssuingOneDoes:
    async def test_the_old_credential_stops_working_in_both_columns(self, db, make_worker):
        """`pin_code` is where an unsalted SHA-256 or an outright plaintext may
        still be sitting. A fresh password must not leave it usable beside."""
        director = await make_worker("super_admin")
        manager = await make_worker("hr", pin_code="1234")

        await issue_temp_password(db, manager.id, director)

        assert manager.pin_code is None
        assert manager.must_change_password is True

    async def test_it_revokes_whatever_session_is_already_open(self, db, make_worker):
        # A reset is usually asked for because somebody else got in. Leaving
        # their cookie alive would make the reset theatre.
        director = await make_worker("super_admin")
        manager = await make_worker("hr")
        before = manager.token_version or 0

        await issue_temp_password(db, manager.id, director)

        assert (manager.token_version or 0) == before + 1

    async def test_the_plaintext_is_written_down_nowhere(self, db, make_worker):
        director = await make_worker("super_admin")
        manager = await make_worker("hr", full_name="Кадровик Ольга")

        code = await issue_temp_password(db, manager.id, director)

        lines = await _log_lines(db)
        issued = [line for line in lines if "тимчасовий пароль" in line]
        assert issued, "the journal must record that a password was issued"
        assert all(code not in line for line in lines), "the password reached the audit log"
        # For whom, and by whom — both, because the reason to read this line
        # later is that somebody is asking who handed out the credential.
        assert manager.full_name in issued[0]
        authors = await db.execute(select(AdminActionLog.admin_name))
        assert director.full_name in list(authors.scalars().all())

    async def test_two_issues_in_a_row_do_not_hand_out_the_same_password(self, db, make_worker):
        director = await make_worker("super_admin")
        manager = await make_worker("hr")

        first = await issue_temp_password(db, manager.id, director)
        second = await issue_temp_password(db, manager.id, director)

        assert first != second
        assert not verify_secret(first, manager.password_hash), "the first one still opens the door"


class TestThroughTheRoute:
    async def test_the_answer_carries_the_password_and_nothing_worth_caching(
        self, client, db, make_worker, auth_cookie
    ):
        director = await make_worker("super_admin")
        manager = await make_worker("hr")

        res = await client.post(
            f"/api/v1/admin/worker/{manager.id}/temp-password",
            headers=auth_cookie(director),
        )

        assert res.status_code == 200, res.text
        body = res.json()
        assert set(body) == {"status", "temp_password"}
        assert len(body["temp_password"]) == 6

        fresh = (await db.execute(select(Worker).where(Worker.id == manager.id))).scalar_one()
        assert verify_secret(body["temp_password"], fresh.password_hash)

    async def test_a_foreman_does_not_reach_the_route_at_all(
        self, client, make_worker, auth_cookie
    ):
        """MANAGE_SYSTEM, not the rank ladder: the ladder is the second gate."""
        foreman = await make_worker("sub_admin")
        manager = await make_worker("hr")

        res = await client.post(
            f"/api/v1/admin/worker/{manager.id}/temp-password",
            headers=auth_cookie(foreman),
        )

        assert res.status_code == 403, res.text
