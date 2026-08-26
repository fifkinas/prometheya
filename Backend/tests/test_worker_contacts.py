"""
The worker card the HR manager edits: contacts and the payroll number.

The owner, 21.08.2026: «hr мог смотреть изменять номера почту, уник код».
Two of those three fields had no place in the update payload at all, and the
third was written only under full authority — so the person who now enters
everybody could not correct a number she had typed herself a minute earlier.

What keeps her off a foreman's card is the rank ladder (_assert_can_manage),
not the list of editable fields. That distinction is what these tests pin.
"""

import uuid

import pytest

from services.auth_service import get_next_worker_code_async

pytestmark = [pytest.mark.asyncio, pytest.mark.db]


def _card(**over) -> dict:
    """A worker-card save: the post, carried back unchanged, plus the edit."""
    payload = {"specialization": "solderer"}
    payload.update(over)
    return payload


async def test_hr_writes_a_phone_a_mail_and_a_payroll_number(db, client, make_worker, auth_cookie):
    hr = await make_worker("hr")
    worker = await make_worker("worker")
    free_code = await get_next_worker_code_async(db)

    response = await client.put(
        f"/api/v1/admin/worker/{worker.id}/specialization",
        headers=auth_cookie(hr),
        json=_card(
            phone="+380501234567",
            email="  Ivan@Example.COM ",
            # Unpadded on purpose: the card must normalize the way registration
            # does, or «7» and «007» become two rows and one person.
            unique_code=str(int(free_code)),
        ),
    )

    assert response.status_code == 200, response.text
    await db.refresh(worker)
    assert worker.phone == "+380501234567"
    assert worker.email == "ivan@example.com", "a mail is stored folded to lower case"
    assert worker.unique_code == free_code


async def test_a_contact_already_in_use_says_whose_it_is(db, client, make_worker, auth_cookie):
    """«вже зайнятий» alone is unanswerable — the number is on somebody's card,
    and the only useful answer names that card."""
    hr = await make_worker("hr")
    holder = await make_worker("worker", full_name="Петренко Іван", phone="+380509999999")
    worker = await make_worker("worker")

    response = await client.put(
        f"/api/v1/admin/worker/{worker.id}/specialization",
        headers=auth_cookie(hr),
        json=_card(phone="+380509999999"),
    )

    assert response.status_code == 409, response.text
    assert holder.full_name in response.json()["detail"]
    await db.refresh(worker)
    assert worker.phone is None, "a refused contact must not be half-written"


async def test_a_post_only_save_leaves_the_contacts_alone(db, client, make_worker, auth_cookie):
    """The HR calendar's «Змінити посаду» sends the post and nothing else. An
    omitted field means «не чіпати» — the same contract the stealth pair keeps,
    and the reason it exists: a partial payload once silently un-hid people."""
    hr = await make_worker("hr")
    worker = await make_worker("worker", phone="+380507654321", email="keep@example.com")

    response = await client.put(
        f"/api/v1/admin/worker/{worker.id}/specialization",
        headers=auth_cookie(hr),
        json=_card(specialization="welder"),
    )

    assert response.status_code == 200, response.text
    await db.refresh(worker)
    assert worker.phone == "+380507654321"
    assert worker.email == "keep@example.com"
    assert worker.specialization == "welder"


async def test_a_contact_sent_as_null_is_cleared(db, client, make_worker, auth_cookie):
    """And null is the other half of that contract: a number that turns out to
    belong to somebody else has to be removable, not merely overwritable."""
    hr = await make_worker("hr")
    worker = await make_worker("worker", phone="+380501112233")

    response = await client.put(
        f"/api/v1/admin/worker/{worker.id}/specialization",
        headers=auth_cookie(hr),
        json=_card(phone=None),
    )

    assert response.status_code == 200, response.text
    await db.refresh(worker)
    assert worker.phone is None


async def test_hr_may_not_edit_a_foremans_card(db, client, make_worker, auth_cookie):
    """The ladder, not the field list, is what bounds her: «Бригадир» stands
    above «HR-Менеджер», so his card is not hers to rewrite."""
    hr = await make_worker("hr")
    foreman = await make_worker("sub_admin", phone="+380504445566")

    response = await client.put(
        f"/api/v1/admin/worker/{foreman.id}/specialization",
        headers=auth_cookie(hr),
        json=_card(phone="+380500000000"),
    )

    assert response.status_code == 403, response.text
    await db.refresh(foreman)
    assert foreman.phone == "+380504445566"


async def test_letters_are_refused_as_a_payroll_number(db, client, make_worker, auth_cookie):
    hr = await make_worker("hr")
    worker = await make_worker("worker")

    response = await client.put(
        f"/api/v1/admin/worker/{worker.id}/specialization",
        headers=auth_cookie(hr),
        json=_card(unique_code="ABC"),
    )

    assert response.status_code == 422, response.text
    assert "лише з цифр" in response.json()["detail"]


# --- Where the contacts come from -------------------------------------------


async def test_the_card_reads_the_contacts_from_a_route_of_their_own(
    db, client, make_worker, auth_cookie
):
    """One card at a time, never the whole plant.

    /admin/leaderboard is refetched every two minutes on every management
    screen, and it once carried four pay rates to browsers that drew none of
    them. Personal contacts are not going the same way."""
    hr = await make_worker("hr")
    mail = f"{uuid.uuid4().hex[:8]}@example.com"
    worker = await make_worker("worker", phone="+380503334455", email=mail)

    card = await client.get(f"/api/v1/admin/worker/{worker.id}/contacts", headers=auth_cookie(hr))
    assert card.status_code == 200, card.text
    assert card.json()["data"] == {"phone": "+380503334455", "email": mail}

    roster = await client.get("/api/v1/admin/leaderboard", headers=auth_cookie(hr))
    assert roster.status_code == 200, roster.text
    row = next(r for r in roster.json()["data"] if r["id"] == worker.id)
    assert "phone" not in row and "email" not in row


async def test_a_stranger_cannot_read_somebody_elses_contacts(client, make_worker, auth_cookie):
    ordinary = await make_worker("worker")
    other = await make_worker("worker", phone="+380506667788")

    response = await client.get(
        f"/api/v1/admin/worker/{other.id}/contacts", headers=auth_cookie(ordinary)
    )

    assert response.status_code == 403, response.text


# --------------------------------------------------------------------------
# Pay rates and the partial save (audit 26.08.2026, finding L-2)
#
# The four rate fields were `float = 0.0` on the payload model, so a save
# that did not mention pay -- which is what a card edit about a phone number
# or a post looks like -- asked for four zeroes, and the service wrote them.
# Nothing hit it in production because both clients carry the rates back
# untouched, and one of them says in a comment that it does so for exactly
# this reason. A rule every caller has to remember is a rule the contract
# should be keeping, and the card above is the very screen that would have
# fired it the day somebody wrote a third client.
# --------------------------------------------------------------------------


async def _rates(db, worker_id: int) -> tuple:
    from database.models import Worker

    fresh = await db.get(Worker, worker_id)
    await db.refresh(fresh)
    return (fresh.hourly_rate, fresh.rate_solder, fresh.rate_weld, fresh.rate_assemble)


async def test_a_save_that_never_mentions_pay_leaves_pay_alone(
    db, client, make_worker, auth_cookie
):
    boss = await make_worker("super_admin")
    worker = await make_worker(
        "worker", hourly_rate=90, rate_solder=12, rate_weld=15, rate_assemble=8
    )

    response = await client.put(
        f"/api/v1/admin/worker/{worker.id}/specialization",
        headers=auth_cookie(boss),
        json=_card(phone="+380509998877"),
    )

    assert response.status_code == 200, response.text
    assert await _rates(db, worker.id) == (90, 12, 15, 8)


async def test_zero_is_still_a_rate_somebody_can_be_given(db, client, make_worker, auth_cookie):
    """«Leave unchanged» must not swallow a deliberate nil. A worker moved off
    piece rate is set to zero, and the save has to reach the column."""
    boss = await make_worker("super_admin")
    worker = await make_worker("worker", hourly_rate=90, rate_solder=12)

    response = await client.put(
        f"/api/v1/admin/worker/{worker.id}/specialization",
        headers=auth_cookie(boss),
        json=_card(rate_solder=0),
    )

    assert response.status_code == 200, response.text
    hourly, solder, _, _ = await _rates(db, worker.id)
    assert solder == 0, "нуль надіслано — нуль і записано"
    assert hourly == 90, "а те, чого не надсилали, не зачеплено"


async def test_raising_one_rate_alone_still_reaches_the_journal(
    db, client, make_worker, auth_cookie
):
    """The journal line was decided by comparing two of the four columns, so
    raising only the welding rate changed somebody's pay and left no trace."""
    from sqlalchemy import select

    from database.models import AdminActionLog

    boss = await make_worker("super_admin")
    worker = await make_worker("worker", hourly_rate=90, rate_solder=12, rate_weld=15)

    response = await client.put(
        f"/api/v1/admin/worker/{worker.id}/specialization",
        headers=auth_cookie(boss),
        json=_card(rate_weld=40),
    )

    assert response.status_code == 200, response.text
    assert (await _rates(db, worker.id))[2] == 40

    rows = await db.execute(
        select(AdminActionLog.description).where(
            AdminActionLog.description.contains(worker.full_name)
        )
    )
    written = "\n".join(rows.scalars().all())
    assert "фінансові ставки" in written


async def test_an_hr_manager_cannot_set_a_rate_through_the_same_card(
    db, client, make_worker, auth_cookie
):
    """Unchanged by L-2, and worth pinning beside it: the gate on writing pay
    is full authority, and loosening the payload contract must not loosen it."""
    hr = await make_worker("hr")
    worker = await make_worker("worker", hourly_rate=90)

    response = await client.put(
        f"/api/v1/admin/worker/{worker.id}/specialization",
        headers=auth_cookie(hr),
        json=_card(hourly_rate=999),
    )

    assert response.status_code == 200, response.text
    assert (await _rates(db, worker.id))[0] == 90
