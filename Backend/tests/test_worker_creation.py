"""
Manual «табельний номер» on the dashboard registration path (Phase 6).

The payroll number doubles as the JWT `sub`, so the manual field is strict:
digits only, normalized to the auto path's zero-padded form («7» → «007» —
otherwise a number and its zero-padded twin could coexist as two different
strings naming one person), and checked for uniqueness under the same
advisory lock the QR auto-assignment takes. An empty field keeps the old
behavior: the next free number is assigned automatically.
"""

import uuid

import pytest

from services.auth_service import get_next_worker_code_async

pytestmark = [pytest.mark.asyncio, pytest.mark.db]


def _payload(**over):
    # Two cards of one test are different people. The random tail lives in the
    # surname and is eight characters long, so two surnames are never one
    # letter apart: «Тест Табельний <tail>» was «likely one person» to the
    # «ДЛ-1a» rule whenever two tails began alike, one run in sixteen (run 434).
    payload = {
        "full_name": f"Табельний{uuid.uuid4().hex[:8]} Тест",
        "specialization": "handyman",
    }
    payload.update(over)
    return payload


async def test_a_manual_number_is_normalized_and_assigned(client, db, make_worker, auth_cookie):
    foreman = await make_worker("sub_admin")
    # The next code the auto path WOULD hand out — free by definition, so the
    # test does not depend on which numbers the database already holds.
    free_code = await get_next_worker_code_async(db)

    res = await client.post(
        "/api/v1/admin/workers",
        # Unpadded on purpose: «7», not «007» — the server must normalize.
        json=_payload(unique_code=str(int(free_code))),
        headers=auth_cookie(foreman),
    )

    assert res.status_code == 201, res.text
    assert res.json()["worker"]["unique_code"] == free_code, (
        "ручний номер має зберігатися у доповненому нулями вигляді"
    )


async def test_a_zero_padded_twin_is_refused(client, db, make_worker, auth_cookie):
    foreman = await make_worker("sub_admin")
    free_code = await get_next_worker_code_async(db)

    first = await client.post(
        "/api/v1/admin/workers",
        json=_payload(unique_code=free_code),
        headers=auth_cookie(foreman),
    )
    assert first.status_code == 201, first.text

    # The same number written without the leading zeros must collide, not
    # slip in as a distinct string.
    twin = await client.post(
        "/api/v1/admin/workers",
        json=_payload(unique_code=str(int(free_code))),
        headers=auth_cookie(foreman),
    )
    assert twin.status_code == 409, twin.text
    assert "вже зайнятий" in twin.json()["detail"]


async def test_the_auto_path_skips_a_manually_taken_number(client, db, make_worker, auth_cookie):
    foreman = await make_worker("sub_admin")
    free_code = await get_next_worker_code_async(db)

    manual = await client.post(
        "/api/v1/admin/workers",
        json=_payload(unique_code=free_code),
        headers=auth_cookie(foreman),
    )
    assert manual.status_code == 201, manual.text

    auto = await client.post("/api/v1/admin/workers", json=_payload(), headers=auth_cookie(foreman))
    assert auto.status_code == 201, auto.text
    auto_code = auto.json()["worker"]["unique_code"]
    assert auto_code != free_code, "авто-номер видано поверх ручного"
    assert auto_code.isdigit()


async def test_non_digit_and_zero_numbers_are_refused(client, make_worker, auth_cookie):
    foreman = await make_worker("sub_admin")

    letters = await client.post(
        "/api/v1/admin/workers",
        json=_payload(unique_code="12a"),
        headers=auth_cookie(foreman),
    )
    assert letters.status_code == 422, letters.text
    assert "лише з цифр" in letters.json()["detail"]

    zero = await client.post(
        "/api/v1/admin/workers",
        json=_payload(unique_code="000"),
        headers=auth_cookie(foreman),
    )
    assert zero.status_code == 422, zero.text


async def test_an_empty_field_still_auto_assigns(client, make_worker, auth_cookie):
    foreman = await make_worker("sub_admin")

    res = await client.post(
        "/api/v1/admin/workers",
        json=_payload(unique_code=""),
        headers=auth_cookie(foreman),
    )

    assert res.status_code == 201, res.text
    assert res.json()["worker"]["unique_code"].isdigit()


# --- a person may arrive without a post ------------------------------------


async def test_somebody_can_be_added_on_a_name_alone(client, make_worker, auth_cookie):
    # The owner, 21.08.2026: «можно без посады».
    # Just the name, and the number is still assigned by the system.
    foreman = await make_worker("sub_admin")

    res = await client.post(
        "/api/v1/admin/workers",
        json={"full_name": f"Без Посади {uuid.uuid4().hex[:6]}"},
        headers=auth_cookie(foreman),
    )

    assert res.status_code == 201, res.text
    worker = res.json()["worker"]
    assert worker["unique_code"].isdigit()
    assert worker["specialization"] is None


async def test_an_empty_post_is_stored_as_no_post_rather_than_an_empty_string(
    client, make_worker, auth_cookie
):
    # Two shapes of «нічого» must not both end up in the column: every reader
    # tests the value for truthiness, and only one of them survives a round
    # trip through the exports.
    foreman = await make_worker("sub_admin")

    res = await client.post(
        "/api/v1/admin/workers",
        json=_payload(specialization="   "),
        headers=auth_cookie(foreman),
    )

    assert res.status_code == 201, res.text
    assert res.json()["worker"]["specialization"] is None


async def test_a_post_that_is_given_is_still_checked(client, make_worker, auth_cookie):
    # Optional is not unvalidated: a typo must still be refused rather than
    # quietly stored as a post nobody can filter by.
    foreman = await make_worker("sub_admin")

    res = await client.post(
        "/api/v1/admin/workers",
        json=_payload(specialization="не-існує-така-посада"),
        headers=auth_cookie(foreman),
    )

    assert res.status_code == 422, res.text
