"""
Registration cannot be used to climb the ladder.

The post decides the rights, and since D1 the post OWNS them: every entry in
«Довідник посад» carries its own bundle, born as a clone of «Працівник» and
raised only from «Права посади» (MANAGE_SYSTEM). That closed the old
two-step climb — HR keeps the dictionary, so she could once add a post armed
with a big bundle and register onto it a minute later. Now the post she adds
grants nothing, and the door that arms it is not hers.

What remains at the registration desk is `assert_registrable_bundle`,
checked against the REGISTRAR rather than against whoever armed the post:
the dictionary outlives the director who filled it in.
"""

import uuid

import pytest

pytestmark = pytest.mark.asyncio


async def _new_post(client, headers):
    return await client.post(
        "/api/v1/admin/specializations",
        json={"name": f"Посада {uuid.uuid4().hex[:6]}"},
        headers=headers,
    )


async def _arm(client, headers, spec_id: int, **payload):
    """Raise the post's own bundle — the «Права посади» route."""
    return await client.put(
        f"/api/v1/admin/specializations/{spec_id}/permissions",
        json=payload,
        headers=headers,
    )


async def _register(client, headers, specialization: str, **extra):
    return await client.post(
        "/api/v1/admin/workers",
        json={
            "full_name": f"Новенький {uuid.uuid4().hex[:6]}",
            "specialization": specialization,
            **extra,
        },
        headers=headers,
    )


async def test_hr_cannot_register_onto_a_post_that_outranks_her(
    db, client, make_worker, auth_cookie
):
    """Rank 5, not 3: HR rose from 2 to 4 on 27.08.2026, so rank 3 stopped
    being above her. The rule under test did not change — «at or above the
    registrar's own rank» — only which number satisfies it."""
    director = await make_worker("super_admin")
    hr = await make_worker("hr")
    created = await _new_post(client, auth_cookie(director))
    assert created.status_code == 201, created.text
    post = created.json()["data"]

    armed = await _arm(client, auth_cookie(director), post["id"], rank=5)
    assert armed.status_code == 200, armed.text

    resp = await _register(client, auth_cookie(hr), post["value"])

    assert resp.status_code == 403, resp.text


async def test_hr_cannot_arm_such_a_post_either(db, client, make_worker, auth_cookie):
    """
    The other half of the old two-step climb. HR still keeps the dictionary
    (MANAGE_POSTS), and adding a post is harmless now — it is born granting
    what «Працівник» grants. The step that would make it dangerous, arming
    it, sits behind MANAGE_SYSTEM, which she has been refused since
    21.08.2026.
    """
    hr = await make_worker("hr")

    created = await _new_post(client, auth_cookie(hr))
    assert created.status_code == 201, created.text
    post = created.json()["data"]

    armed = await _arm(client, auth_cookie(hr), post["id"], rank=5)
    assert armed.status_code == 403, armed.text

    # And the post she DID add hires like any other — refusing the climb must
    # not refuse the dictionary work that is genuinely hers.
    resp = await _register(client, auth_cookie(hr), post["value"])
    assert resp.status_code == 201, resp.text


async def test_ordinary_hiring_is_untouched(db, client, make_worker, auth_cookie):
    """The guard must refuse a climb, not registration. HR hires all day."""
    director = await make_worker("super_admin")
    hr = await make_worker("hr")
    created = await _new_post(client, auth_cookie(director))
    assert created.status_code == 201, created.text

    resp = await _register(client, auth_cookie(hr), created.json()["data"]["value"])

    assert resp.status_code == 201, resp.text


async def test_a_password_post_demands_a_contact_at_registration(
    db, client, make_worker, auth_cookie
):
    """
    A long-session bundle signs in with a password, and the login is found by
    phone or e-mail — an account with neither is an account nobody can ever
    sign into. Before D1 this refused such bundles as post defaults outright
    (which is why «Старший зварник» could not carry its own rights); now the
    senior posts carry their clones honestly and the wall stands at the one
    place it was ever about: the registration form, for the director too.
    """
    director = await make_worker("super_admin")
    created = await _new_post(client, auth_cookie(director))
    assert created.status_code == 201, created.text
    post = created.json()["data"]

    armed = await _arm(client, auth_cookie(director), post["id"], long_session=True)
    assert armed.status_code == 200, armed.text

    contactless = await _register(client, auth_cookie(director), post["value"])
    assert contactless.status_code == 422, contactless.text
    assert "вкажіть телефон або пошту" in contactless.json()["detail"]

    with_phone = await _register(
        client, auth_cookie(director), post["value"], phone="+380671234567"
    )
    assert with_phone.status_code == 201, with_phone.text
