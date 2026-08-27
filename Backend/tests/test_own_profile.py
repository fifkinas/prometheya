"""«Мій профіль»: the two fields a person owns, and the three they do not.

The owner's rule, 26.08.2026: a person may correct their own phone and email at
any time; name, surname and payroll number go through whoever registers people.

The strongest test of that is the shape of `ProfileEdit` -- it has two fields on
it, so there is no way to send a name -- but shape is not something a reader of
the API can see, so it is asserted here as behaviour: sending one changes
nothing, and the profile that comes back says which fields were ever editable.
"""

import pytest
import pytest_asyncio

pytestmark = pytest.mark.db


@pytest_asyncio.fixture(autouse=True)
async def fresh_redis_connections():
    """Same medicine as test_worker_sessions.py -- these routes are limited."""
    from core.redis_client import redis_client

    await redis_client.connection_pool.disconnect()
    yield
    await redis_client.connection_pool.disconnect()


async def test_the_profile_says_what_it_holds_and_what_is_yours(client, make_worker, auth_cookie):
    worker = await make_worker(
        "worker", phone="0501112200", email="ivan@example.com", specialization="solderer"
    )

    body = (await client.get("/api/v1/auth/profile", headers=auth_cookie(worker))).json()

    assert body["profile"]["full_name"] == worker.full_name
    assert body["profile"]["unique_code"] == worker.unique_code
    assert body["profile"]["phone"] == "0501112200"
    assert body["profile"]["email"] == "ivan@example.com"
    # Travels with the data rather than being decided again on the screen: a
    # form that works out for itself which fields are its to write is how an
    # edit the server will refuse ends up being offered.
    assert body["profile"]["editable"] == ["phone", "email"]


async def test_a_worker_may_correct_their_own_phone(client, db, make_worker, auth_cookie):
    """Stored as it dials, whichever way it was typed (27.08.2026).

    `+380` and nine digits is one shape, and the column had four: the plant
    types «066 660 00 07», pastes «+38 (066) 660-00-07» and dictates
    «0666600007», all for the same handset. `/auth/identify` already searched
    every shape to sign anybody in — normalising here is what stops the list of
    shapes from growing.
    """
    worker = await make_worker("worker", phone="0501112201")

    resp = await client.patch(
        "/api/v1/auth/profile", json={"phone": "050 999 88 77"}, headers=auth_cookie(worker)
    )

    assert resp.status_code == 200, resp.text
    assert resp.json()["profile"]["phone"] == "+380509998877"
    await db.refresh(worker)
    assert worker.phone == "+380509998877"


async def test_re_saving_the_number_already_on_the_card_changes_nothing(
    client, db, make_worker, auth_cookie
):
    """The old shapes in the database are left exactly where they are.

    Half the plant's numbers were written down before normalisation existed.
    If «Зберегти» on an untouched card rewrote every one of them, the journal
    would fill with lines saying somebody changed their phone to the number it
    already was — and the audit trail on a credential is the one place that
    must not be noise.
    """
    from sqlalchemy import func, select

    from database.models import AdminActionLog

    worker = await make_worker("worker", phone="0501112207")
    before = (
        await db.execute(
            select(func.count(AdminActionLog.id)).where(AdminActionLog.action_type == "Профіль")
        )
    ).scalar_one()

    resp = await client.patch(
        "/api/v1/auth/profile", json={"phone": "+380501112207"}, headers=auth_cookie(worker)
    )

    assert resp.status_code == 200, resp.text
    assert resp.json()["profile"]["changed"] is False
    await db.refresh(worker)
    assert worker.phone == "0501112207"
    after = (
        await db.execute(
            select(func.count(AdminActionLog.id)).where(AdminActionLog.action_type == "Профіль")
        )
    ).scalar_one()
    assert after == before


async def test_an_email_is_stored_lowercase(client, db, make_worker, auth_cookie):
    """Whoever types it decides the capitals; `/auth/identify` does not care,
    and two rows differing only in case would both satisfy the unique index."""
    worker = await make_worker("worker")

    await client.patch(
        "/api/v1/auth/profile",
        json={"email": "Ivan.Petrenko@Example.COM"},
        headers=auth_cookie(worker),
    )

    await db.refresh(worker)
    assert worker.email == "ivan.petrenko@example.com"


async def test_an_omitted_field_is_left_alone(client, db, make_worker, auth_cookie):
    """Saving the email must not wipe the phone. Null means «стерти», omitted
    means «не чіпати», and only `model_fields_set` separates the two."""
    worker = await make_worker("worker", phone="0501112202", email="keep@example.com")

    await client.patch(
        "/api/v1/auth/profile", json={"email": "new@example.com"}, headers=auth_cookie(worker)
    )

    await db.refresh(worker)
    assert worker.phone == "0501112202"
    assert worker.email == "new@example.com"


async def test_a_contact_can_be_cleared_on_purpose(client, db, make_worker, auth_cookie):
    """The state somebody reaches when the number on their card turns out to
    belong to whoever had the phone before them."""
    worker = await make_worker("worker", phone="0501112203")

    await client.patch("/api/v1/auth/profile", json={"phone": None}, headers=auth_cookie(worker))

    await db.refresh(worker)
    assert worker.phone is None


async def test_taking_somebody_elses_number_is_refused_by_name(client, make_worker, auth_cookie):
    """Both columns are UNIQUE, so the write fails either way. Naming the
    holder is the half that makes the refusal actionable -- a contact is
    almost always typed onto the wrong card, not invented."""
    other = await make_worker("worker", full_name="Петренко Іван", phone="0507654321")
    worker = await make_worker("worker")

    resp = await client.patch(
        "/api/v1/auth/profile", json={"phone": "0507654321"}, headers=auth_cookie(worker)
    )

    assert resp.status_code == 409
    assert other.full_name in resp.json()["detail"]


async def test_a_name_sent_to_this_route_changes_nothing(client, db, make_worker, auth_cookie):
    """The point of the whole route. Pydantic drops the unknown keys, the
    person keeps the name and the number the plant knows them by, and the
    request does not even fail -- there was never a field to fail on."""
    worker = await make_worker("worker", full_name="Шпак Олег")
    original_code = worker.unique_code

    resp = await client.patch(
        "/api/v1/auth/profile",
        json={"full_name": "Директор Заводу", "unique_code": "001", "phone": "0501112204"},
        headers=auth_cookie(worker),
    )

    assert resp.status_code == 200, resp.text
    await db.refresh(worker)
    assert worker.full_name == "Шпак Олег"
    assert worker.unique_code == original_code
    # And the field that IS theirs went through in the same request.
    assert worker.phone == "+380501112204"


async def test_the_change_lands_in_the_journal(client, db, make_worker, auth_cookie):
    """A phone is a credential here: `/auth/identify` finds a management
    account by number and offers it a password field. Nobody would think to
    look for a self-edit in «Журнал дій», which is why it must be there when
    they do."""
    from sqlalchemy import select

    from database.models import AdminActionLog

    worker = await make_worker("worker", phone="0501112205")

    await client.patch(
        "/api/v1/auth/profile", json={"phone": "0501119999"}, headers=auth_cookie(worker)
    )

    rows = (
        (await db.execute(select(AdminActionLog).where(AdminActionLog.action_type == "Профіль")))
        .scalars()
        .all()
    )
    mine = [row for row in rows if worker.unique_code in (row.description or "")]
    assert len(mine) == 1
    assert "0501119999" in mine[0].description


async def test_saving_nothing_writes_nothing(client, db, make_worker, auth_cookie):
    """A form saved without a change is the commonest press there is. It must
    not put a line in the journal saying somebody changed their phone to the
    number it already was."""
    from sqlalchemy import func, select

    from database.models import AdminActionLog

    worker = await make_worker("worker", phone="0501112206")
    before = (
        await db.execute(
            select(func.count(AdminActionLog.id)).where(AdminActionLog.action_type == "Профіль")
        )
    ).scalar_one()

    resp = await client.patch(
        "/api/v1/auth/profile", json={"phone": "0501112206"}, headers=auth_cookie(worker)
    )

    assert resp.json()["profile"]["changed"] is False
    after = (
        await db.execute(
            select(func.count(AdminActionLog.id)).where(AdminActionLog.action_type == "Профіль")
        )
    ).scalar_one()
    assert after == before


async def test_a_stranger_gets_nothing(client):
    assert (await client.get("/api/v1/auth/profile")).status_code == 401
    assert (
        await client.patch("/api/v1/auth/profile", json={"phone": "0501112207"})
    ).status_code == 401
