"""Changing your own password, from the curtain and from «Мій профіль».

`POST /foreman/change-pin` was written for the forced-change gate a director's
issued password raises, and until «Р-10» (the owner, 20.09.2026, item #15) that
gate was the only screen in the plant that reached it. The card in «Мій профіль»
→ «Налаштування» calls the same route rather than a second one, and the two gaps
the route carried while only a curtain used it are closed here:

* **the other devices stayed signed in** on the credential being replaced, which
  is usually the reason somebody is replacing it;
* **nothing was written down**, so the journal read as though passwords only
  ever moved by management's hand.

The device asking is the one thing that must survive, and it is the first test:
changing a password must never sign somebody out of the screen they changed it
on, by their own act, with no explanation.
"""

from datetime import timedelta

import pytest
import pytest_asyncio
from sqlalchemy import select
from starlette.requests import Request

from core.passwords import hash_secret, verify_secret
from core.security import create_session_token, session_expire_minutes
from core.sessions import open_session
from database.models import AdminActionLog, Worker, WorkerSession

pytestmark = [pytest.mark.asyncio, pytest.mark.db]

ROUTE = "/api/v1/foreman/change-pin"
OLD = "стара-таємниця"
NEW = "нова-таємниця"


def _request(ip: str = "192.168.0.55") -> Request:
    """A real Request: `open_session` reads the User-Agent and `client_ip`."""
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
            "headers": [(b"user-agent", b"Mozilla/5.0 (Windows NT 10.0) Chrome/120.0.0.0")],
            "client": (ip, 51234),
            "server": ("testserver", 80),
        }
    )


@pytest_asyncio.fixture
def sign_in(db):
    """Open a device for somebody and hand back its id and its cookie."""

    async def _sign_in(worker: Worker, ip: str = "192.168.0.55"):
        minutes = session_expire_minutes(worker.system_role)
        jti = await open_session(db, worker, _request(ip), timedelta(minutes=minutes))
        await db.flush()
        token = create_session_token(worker, timedelta(minutes=minutes), session_id=jti)
        return jti, {"Cookie": f"worker_code={token}"}

    return _sign_in


async def _rows(db, worker: Worker) -> list[WorkerSession]:
    res = await db.execute(
        select(WorkerSession).where(WorkerSession.worker_id == worker.id).order_by(WorkerSession.id)
    )
    return list(res.scalars().all())


async def _password_lines(db) -> list[AdminActionLog]:
    res = await db.execute(
        select(AdminActionLog)
        .where(AdminActionLog.action_type == "Паролі")
        .order_by(AdminActionLog.id)
    )
    return list(res.scalars().all())


# ---------------------------------------------------------------------------
# The device asking
# ---------------------------------------------------------------------------


async def test_the_person_stays_signed_in_on_the_screen_they_changed_it_on(
    client, db, make_worker, sign_in
):
    """The response carries a cookie at the new `token_version`.

    Without it the bump below would lock the caller out of their own panel a
    second after they pressed «Зберегти», which is the one outcome a password
    change must never produce.
    """
    boss = await make_worker("super_admin", password_hash=hash_secret(OLD))
    _, headers = await sign_in(boss)

    res = await client.post(ROUTE, json={"current_pin": OLD, "new_pin": NEW}, headers=headers)

    assert res.status_code == 200, res.text
    assert res.cookies.get("worker_code"), "no fresh cookie on the response"
    after = {"Cookie": f"worker_code={res.cookies['worker_code']}"}
    still_in = await client.get("/api/v1/auth/profile", headers=after)
    assert still_in.status_code == 200, still_in.text


async def test_the_other_devices_are_ended_and_the_list_says_why(client, db, make_worker, sign_in):
    boss = await make_worker("super_admin", password_hash=hash_secret(OLD))
    here_jti, headers = await sign_in(boss)
    gone_jti, _ = await sign_in(boss, ip="192.168.0.77")

    res = await client.post(ROUTE, json={"current_pin": OLD, "new_pin": NEW}, headers=headers)

    assert res.status_code == 200, res.text
    assert res.json()["ended"] == 1
    rows = {row.jti: row for row in await _rows(db, boss)}
    assert rows[gone_jti].revoked_at is not None
    assert rows[gone_jti].revoked_reason == "Змінено власний пароль"
    assert rows[here_jti].revoked_at is None, "the device asking was ended too"


async def test_one_line_in_the_journal_under_the_persons_own_name(client, db, make_worker, sign_in):
    boss = await make_worker("super_admin", password_hash=hash_secret(OLD))
    _, headers = await sign_in(boss)
    await sign_in(boss, ip="192.168.0.77")

    await client.post(ROUTE, json={"current_pin": OLD, "new_pin": NEW}, headers=headers)

    [line] = await _password_lines(db)
    assert line.admin_name == boss.full_name
    assert boss.unique_code in line.description
    assert "завершено: 1" in line.description


# ---------------------------------------------------------------------------
# What it refuses
# ---------------------------------------------------------------------------


async def test_a_qr_only_worker_is_told_they_have_no_password(client, db, make_worker, auth_cookie):
    worker = await make_worker("worker")

    res = await client.post(
        ROUTE, json={"current_pin": OLD, "new_pin": NEW}, headers=auth_cookie(worker)
    )

    assert res.status_code == 403, res.text
    assert "керівництва" in res.json()["detail"]
    assert await _password_lines(db) == []


async def test_a_wrong_current_password_moves_nothing(client, db, make_worker, sign_in):
    """Not the hash, not the other devices, not the journal.

    The revocation and the journal line are written in the same transaction as
    the hash, after the verification, so a refusal cannot end somebody's phones
    on the strength of a guess.
    """
    boss = await make_worker("super_admin", password_hash=hash_secret(OLD))
    _, headers = await sign_in(boss)
    gone_jti, _ = await sign_in(boss, ip="192.168.0.77")

    res = await client.post(
        ROUTE, json={"current_pin": "не вгадав", "new_pin": NEW}, headers=headers
    )

    assert res.status_code == 403, res.text
    await db.refresh(boss)
    assert verify_secret(OLD, boss.password_hash)
    rows = {row.jti: row for row in await _rows(db, boss)}
    assert rows[gone_jti].revoked_at is None
    assert await _password_lines(db) == []


async def test_the_same_password_again_is_refused(client, make_worker, sign_in):
    boss = await make_worker("super_admin", password_hash=hash_secret(OLD))
    _, headers = await sign_in(boss)

    res = await client.post(ROUTE, json={"current_pin": OLD, "new_pin": OLD}, headers=headers)

    assert res.status_code == 400, res.text
    assert "відрізнятися" in res.json()["detail"]


async def test_a_four_character_password_still_works_and_cannot_be_chosen_again(
    client, db, make_worker, sign_in
):
    """«M2-20k»: eight at the next change, no forced reset. The old four
    characters still prove the account -- the change form verifies them -- and
    are refused as the new password with the sentence; eight pass."""
    boss = await make_worker("super_admin", password_hash=hash_secret("4821"))
    _, headers = await sign_in(boss)

    short = await client.post(
        ROUTE, json={"current_pin": "4821", "new_pin": "1234567"}, headers=headers
    )
    assert short.status_code == 400, short.text
    assert short.json()["detail"] == "Пароль має містити щонайменше 8 символів."
    await db.refresh(boss)
    assert verify_secret("4821", boss.password_hash)

    long_enough = await client.post(
        ROUTE, json={"current_pin": "4821", "new_pin": "12345678"}, headers=headers
    )
    assert long_enough.status_code == 200, long_enough.text


# ---------------------------------------------------------------------------
# Whether the card is drawn at all
# ---------------------------------------------------------------------------


async def test_the_profile_says_this_account_signs_in_with_a_password(
    client, make_worker, auth_cookie
):
    boss = await make_worker("super_admin")

    res = await client.get("/api/v1/auth/profile", headers=auth_cookie(boss))

    assert res.status_code == 200, res.text
    assert res.json()["profile"]["password_login"] is True


async def test_the_profile_says_a_qr_only_worker_has_none(client, make_worker, auth_cookie):
    """«Мій профіль» is mounted in the cabinet too, so the card must not be
    offered to somebody the route would refuse."""
    worker = await make_worker("worker")

    res = await client.get("/api/v1/auth/profile", headers=auth_cookie(worker))

    assert res.status_code == 200, res.text
    assert res.json()["profile"]["password_login"] is False
