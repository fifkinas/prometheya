"""Opening one archived person and reading everything the plant still holds.

The owner, 28.08.2026: an archived person was listed and could not be opened,
so the archive was the one screen in the product where a name led nowhere.

The card is a route of its own rather than more columns on the list, and these
tests pin the reason: the list is fetched whole every time «Архів» is opened,
and a phone number on every row of it would ship the contacts of everybody who
has ever left the plant to a browser that draws four of them.
"""

import pytest
from fastapi import HTTPException

from services.admin_service import archived_worker_card, list_archived_workers, remove_worker

pytestmark = pytest.mark.db


async def test_the_card_carries_what_the_list_deliberately_leaves_out(db, make_worker):
    boss = await make_worker(role="super_admin")
    leaver = await make_worker(
        role="worker",
        full_name="Пішов Петро",
        unique_code="A-101",
        phone="+380671112233",
        email="petro@example.com",
        employment_kind="official",
    )
    leaver_id = leaver.id
    await remove_worker(db, leaver_id, boss, mode="archive")

    card = await archived_worker_card(db, leaver_id, boss)

    assert card["full_name"] == "Пішов Петро"
    assert card["unique_code"] == "A-101"
    assert card["phone"] == "+380671112233"
    assert card["email"] == "petro@example.com"
    assert card["employment_kind"] == "official"
    assert card["archived_at"] is not None
    assert card["archived_by"] == boss.full_name

    # And the list still does not carry any of it.
    row = next(p for p in await list_archived_workers(db) if p["id"] == leaver_id)
    assert "phone" not in row
    assert "email" not in row
    assert "employment_kind" not in row


async def test_somebody_who_still_works_here_has_no_archived_card(db, make_worker):
    boss = await make_worker(role="super_admin")
    staying = await make_worker(role="worker", full_name="Лишився Левко")

    with pytest.raises(HTTPException) as exc:
        await archived_worker_card(db, staying.id, boss)

    # 404 rather than a card: this route must not become a second reader for
    # the live roster with a different permission on it.
    assert exc.value.status_code == 404


async def test_an_id_nobody_owns_is_a_404_too(db, make_worker):
    boss = await make_worker(role="super_admin")

    with pytest.raises(HTTPException) as exc:
        await archived_worker_card(db, 987654321, boss)

    assert exc.value.status_code == 404


async def test_the_rank_ladder_decides_who_may_read_the_contacts(db, make_worker):
    boss = await make_worker(role="super_admin")
    foreman = await make_worker(role="sub_admin")
    # An archived DIRECTOR. A foreman may not read a director's contacts from
    # the dossier, and leaving here would not be what changes that.
    ex_boss = await make_worker(role="super_admin", full_name="Пішов Керівник")
    ex_boss_id = ex_boss.id
    await remove_worker(db, ex_boss_id, boss, mode="archive")

    with pytest.raises(HTTPException) as exc:
        await archived_worker_card(db, ex_boss_id, foreman)

    assert exc.value.status_code == 403

    # The same row, read from above, opens.
    assert (await archived_worker_card(db, ex_boss_id, boss))["full_name"] == "Пішов Керівник"


async def test_a_card_says_which_photograph_is_current(db, make_worker):
    boss = await make_worker(role="super_admin")
    leaver = await make_worker(role="worker", full_name="Без Фото")
    leaver_id = leaver.id
    await remove_worker(db, leaver_id, boss, mode="archive")

    card = await archived_worker_card(db, leaver_id, boss)

    # None, not an absent key: the avatar falls back to the initials circle,
    # and a missing field would be a schema failure in the browser instead.
    assert card["photo_version"] is None


async def test_how_a_person_was_employed_is_the_offices_to_read(db, make_worker):
    """M2-21a, F14: the two fields go with `EXPORT_SALARY`, not with the rank ladder."""
    boss = await make_worker(role="super_admin")
    foreman = await make_worker(role="sub_admin")
    office = await make_worker(role="hr")
    leaver = await make_worker(role="worker", employment_kind="official")
    leaver_id = leaver.id
    await remove_worker(db, leaver_id, boss, mode="archive")

    below = await archived_worker_card(db, leaver_id, foreman)
    assert "employment_kind" not in below
    assert "employed_since" not in below
    assert below["archived_at"] is not None

    for reader in (boss, office):
        card = await archived_worker_card(db, leaver_id, reader)
        assert card["employment_kind"] == "official"
        assert "employed_since" in card
