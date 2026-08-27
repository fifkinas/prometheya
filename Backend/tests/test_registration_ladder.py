"""
Registration cannot be used to climb the ladder.

Since batch 10 the post decides the rights: register somebody onto
«Керівник зміни»-like post and they come out holding that post's bundle. Both
people who may register — the shift supervisor and the HR manager — therefore
had a way to mint an account above themselves, if the dictionary happened to
contain such a post or if they could add one.

`_assert_usable_as_post_default` is the guard, and it is applied twice on
purpose: once where the post is created, and again at every registration,
against the REGISTRAR rather than against whoever built the dictionary. These
tests pin both halves, because either one alone leaves the door open — the
dictionary outlives the director who filled it in.
"""

import uuid
from types import SimpleNamespace

import pytest

from services import role_service

pytestmark = pytest.mark.asyncio


async def _a_bundle_above_hr(db, director, rank: int = 5) -> str:
    """
    A bundle HR must not be able to hand out, built the way a director builds
    one. Deliberately NOT long_session: that is a separate refusal in the same
    guard (a password bundle is never a post default), and a test that tripped
    over it would pass without ever reaching the rank rule.

    Rank 5, not 3: HR rose from 2 to 4 on 27.08.2026 so that a foreman's card
    would be hers to keep, and rank 3 stopped being above her in the same
    breath. The rule under test did not change — «at or above the setter's own
    rank» — only which number satisfies it.
    """
    code = f"nachalnik_{uuid.uuid4().hex[:6]}"
    await role_service.create_role(
        db,
        SimpleNamespace(
            code=code,
            label="Начальник дільниці",
            rank=rank,
            permissions=["view_all_logs", "view_own_logs"],
            is_management=False,
            long_session=False,
        ),
        director,
    )
    return code


async def _new_post(client, headers, default_role_code: str | None = None):
    body: dict = {"name": f"Посада {uuid.uuid4().hex[:6]}"}
    if default_role_code is not None:
        body["default_role_code"] = default_role_code
    return await client.post("/api/v1/admin/specializations", json=body, headers=headers)


async def _register(client, headers, specialization: str):
    return await client.post(
        "/api/v1/admin/workers",
        json={"full_name": f"Новенький {uuid.uuid4().hex[:6]}", "specialization": specialization},
        headers=headers,
    )


async def test_hr_cannot_register_onto_a_post_that_outranks_her(
    db, client, make_worker, auth_cookie
):
    director = await make_worker("super_admin")
    hr = await make_worker("hr")
    bundle = await _a_bundle_above_hr(db, director)
    created = await _new_post(client, auth_cookie(director), bundle)
    assert created.status_code == 201, created.text
    post = created.json()["data"]["value"]

    resp = await _register(client, auth_cookie(hr), post)

    assert resp.status_code == 403, resp.text


async def test_hr_cannot_build_such_a_post_either(db, client, make_worker, auth_cookie):
    """
    The other half. HR keeps the posts dictionary (MANAGE_POSTS, batch 16), so
    without this check she could simply add the post first and register onto it
    second — the same climb in two steps.
    """
    director = await make_worker("super_admin")
    hr = await make_worker("hr")
    bundle = await _a_bundle_above_hr(db, director)

    resp = await _new_post(client, auth_cookie(hr), bundle)

    assert resp.status_code == 403, resp.text


async def test_ordinary_hiring_is_untouched(db, client, make_worker, auth_cookie):
    """The guard must refuse a climb, not registration. HR hires all day."""
    director = await make_worker("super_admin")
    hr = await make_worker("hr")
    created = await _new_post(client, auth_cookie(director))
    assert created.status_code == 201, created.text

    resp = await _register(client, auth_cookie(hr), created.json()["data"]["value"])

    assert resp.status_code == 201, resp.text


async def test_a_password_bundle_is_never_a_posts_default(db, client, make_worker, auth_cookie):
    """
    The first refusal in the same guard, and it applies to the director too.
    A long-session bundle signs in with a password and a linked Telegram
    account; a new hire has neither, so registering somebody onto such a post
    would produce an account that cannot log in at all.
    """
    director = await make_worker("super_admin")

    resp = await _new_post(client, auth_cookie(director), "sub_admin")

    assert resp.status_code == 422, resp.text
