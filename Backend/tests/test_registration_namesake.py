"""
Two people called «Петренко» is ordinary; a dead end is not.

`ix_workers_full_name_lower` is deliberately NOT unique — the plant genuinely
has namesakes, and the panel says so. The service refused every one of them
anyway, with a message that named the existing person and offered nothing to do
about it: the foreman standing in front of the second one could not register him
at all. The refusal stays, because a name typed twice by accident is the
commoner mistake; what it gains is an answer.

The flag lifts the NAME check and nothing else. A namesake is a second person,
not a second card for the same phone.
"""

import uuid

import pytest

pytestmark = [pytest.mark.asyncio, pytest.mark.db]

TWIN = "Петренко Іван"


def _payload(**over):
    payload = {"full_name": f"Тезка Перший {uuid.uuid4().hex[:6]}"}
    payload.update(over)
    return payload


async def _register(client, headers, **over):
    return await client.post("/api/v1/admin/workers", json=_payload(**over), headers=headers)


async def test_a_namesake_is_refused_by_name_and_the_refusal_carries_a_tag(
    client, make_worker, auth_cookie
):
    """
    The tag is what lets the panel offer a way out. Without it the form had to
    look for a substring in the Ukrainian sentence, so rewording the message
    silently changed which field the error landed under.
    """
    foreman = await make_worker("sub_admin")
    name = f"{TWIN} {uuid.uuid4().hex[:6]}"
    first = await _register(client, auth_cookie(foreman), full_name=name)
    assert first.status_code == 201, first.text

    second = await _register(client, auth_cookie(foreman), full_name=name)

    assert second.status_code == 409, second.text
    body = second.json()
    assert body["code"] == "duplicate_name"
    # And it names WHO — the number is the half the foreman acts on.
    assert first.json()["worker"]["unique_code"] in body["detail"]


async def test_the_answer_creates_the_second_person_with_their_own_number(
    client, make_worker, auth_cookie
):
    foreman = await make_worker("sub_admin")
    name = f"{TWIN} {uuid.uuid4().hex[:6]}"
    first = await _register(client, auth_cookie(foreman), full_name=name)
    assert first.status_code == 201, first.text

    second = await _register(
        client, auth_cookie(foreman), full_name=name, allow_duplicate_name=True
    )

    assert second.status_code == 201, second.text
    assert second.json()["worker"]["unique_code"] != first.json()["worker"]["unique_code"]


async def test_the_answer_lifts_the_name_check_and_nothing_else(client, make_worker, auth_cookie):
    """A namesake still may not take somebody's payroll number or their phone."""
    foreman = await make_worker("sub_admin")
    name = f"{TWIN} {uuid.uuid4().hex[:6]}"
    phone = f"+38050{uuid.uuid4().int % 10_000_000:07d}"
    first = await _register(client, auth_cookie(foreman), full_name=name, phone=phone)
    assert first.status_code == 201, first.text

    same_phone = await _register(
        client,
        auth_cookie(foreman),
        full_name=name,
        phone=phone,
        allow_duplicate_name=True,
    )
    same_code = await _register(
        client,
        auth_cookie(foreman),
        full_name=name,
        unique_code=first.json()["worker"]["unique_code"],
        allow_duplicate_name=True,
    )

    assert same_phone.status_code == 409, same_phone.text
    assert same_code.status_code == 409, same_code.text


async def test_a_taken_contact_says_whose_it_is(client, make_worker, auth_cookie):
    """
    «Такий телефон або пошта вже зайняті» — and whose, go and look. The function
    that names the holder was already sitting in the same module, used by the
    dossier; registration was the one caller that did not reach for it.
    """
    foreman = await make_worker("sub_admin")
    holder_name = f"Власник Номера {uuid.uuid4().hex[:6]}"
    phone = f"+38050{uuid.uuid4().int % 10_000_000:07d}"
    holder = await _register(client, auth_cookie(foreman), full_name=holder_name, phone=phone)
    assert holder.status_code == 201, holder.text

    clash = await _register(client, auth_cookie(foreman), phone=phone)

    assert clash.status_code == 409, clash.text
    assert holder_name in clash.json()["detail"]


async def test_a_one_word_name_is_refused_the_way_the_form_refuses_it(
    client, make_worker, auth_cookie
):
    """
    The form asked for two words and the service asked for three characters, so
    «Іван» was refused on screen and accepted through the API — and the row it
    made has no surname on any timesheet the plant prints. One rule now, and it
    lives here.
    """
    foreman = await make_worker("sub_admin")

    resp = await _register(client, auth_cookie(foreman), full_name="Іван")

    assert resp.status_code == 422, resp.text
    assert "прізвище" in resp.json()["detail"]


async def test_a_name_typed_with_extra_spaces_is_the_same_name(client, make_worker, auth_cookie):
    """Inner whitespace is collapsed, so the duplicate check cannot be walked past."""
    foreman = await make_worker("sub_admin")
    name = f"{TWIN} {uuid.uuid4().hex[:6]}"
    first = await _register(client, auth_cookie(foreman), full_name=name)
    assert first.status_code == 201, first.text

    spaced = await _register(client, auth_cookie(foreman), full_name=name.replace(" ", "   "))

    assert spaced.status_code == 409, spaced.text
    assert spaced.json()["code"] == "duplicate_name"
