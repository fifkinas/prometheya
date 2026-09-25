"""
«Повідомити про розбіжність»: the second foreman tells the first at once («Р-23»).

Two foremen mark the same people. Until 25.09.2026 the second one saw nothing
of the first one's marks on the tablet, and the disagreement surfaced at the
17:00 job -- six identical messages an evening. Now the tablet carries what the
other foremen have already handed in (`others_marks`), compares it with its own
unsaved draft, and offers a button that tells them now. These tests pin what the
tablet is given, who hears the notice, and the ten-minute window that keeps a
second press from becoming a second message.
"""

import pytest
from sqlalchemy import select

from database.models import AdminActionLog, Attendance
from services import conflict_watch, foreman_service

pytestmark = [pytest.mark.asyncio, pytest.mark.db]


@pytest.fixture
def sent(monkeypatch):
    """What the notice put on the wire, instead of Telegram."""
    calls = []

    async def capture(chat_ids, text, document=None):
        calls.append((set(chat_ids), text))

    monkeypatch.setattr(conflict_watch, "notify_chats", capture)
    return calls


async def _a_handed_in_mark(db, make_worker, make_shift):
    """The first foreman's closed shift says present, nine hours; the second's is a draft."""
    first = await make_worker(role="sub_admin", full_name="Бригадир Здав", tg_chat_id="111")
    second = await make_worker(role="sub_admin", full_name="Бригадир Пише", tg_chat_id="222")
    person = await make_worker(role="worker", full_name="Спірна Людина")
    closed = await make_shift(first, status="closed")
    draft = await make_shift(second, status="draft")
    db.add(Attendance(shift_id=closed.id, worker_id=person.id, is_present=True, hours=9, minutes=0))
    await db.flush()
    return first, second, person, closed, draft


async def test_the_tablet_is_given_what_others_handed_in_and_never_their_drafts(
    db, make_worker, make_shift
):
    _first, _second, person, closed, draft = await _a_handed_in_mark(db, make_worker, make_shift)
    # The second foreman's draft about the same person: not a claim yet.
    db.add(
        Attendance(
            shift_id=draft.id,
            worker_id=person.id,
            is_present=False,
            hours=0,
            minutes=0,
            absence_reason="sick",
        )
    )
    await db.flush()

    seen_by_second = await foreman_service._shift_state(db, draft)
    assert seen_by_second["others_marks"] == [
        {
            "worker_id": person.id,
            "foreman_name": "Бригадир Здав",
            "shift_status": "closed",
            "is_present": True,
            "hours": 9,
            "minutes": 0,
            "absence_reason": None,
        }
    ]

    seen_by_first = await foreman_service._shift_state(db, closed)
    assert seen_by_first["others_marks"] == [], "a draft must never be shown as a claim"


async def test_the_notice_reaches_the_other_foreman_and_not_the_sender(
    db, client, make_worker, make_shift, auth_cookie, sent
):
    _first, second, person, _closed, draft = await _a_handed_in_mark(db, make_worker, make_shift)

    response = await client.post(
        f"/api/v1/foreman/shift/{draft.id}/conflict-notice",
        headers=auth_cookie(second),
        json={"worker_id": person.id, "is_present": False, "absence_reason": "sick"},
    )

    assert response.status_code == 200, response.text
    assert response.json()["message"] == "Повідомлено: Бригадир Здав."
    assert len(sent) == 1
    chat_ids, text = sent[0]
    assert chat_ids == {"111"}, "the sender already knows; only the other foreman is told"
    assert "Спірна Людина" in text
    assert "Присутній (9г 0хв)" in text and "Бригадир Здав" in text
    assert "Лікарняний" in text and "Бригадир Пише" in text

    journal = (
        (
            await db.execute(
                select(AdminActionLog).where(AdminActionLog.admin_name == "Бригадир Пише")
            )
        )
        .scalars()
        .all()
    )
    assert [row.action_type for row in journal] == ["Явка"]
    assert journal[0].description.startswith("Повідомив про розбіжність щодо Спірна Людина за ")
    assert journal[0].description.endswith(
        "відсутній, лікарняний проти Бригадир Здав: присутній 9 год 0 хв"
    )


async def test_a_second_press_inside_ten_minutes_says_when_the_first_went(
    client, db, make_worker, make_shift, auth_cookie, sent
):
    _first, second, person, _closed, draft = await _a_handed_in_mark(db, make_worker, make_shift)
    body = {"worker_id": person.id, "is_present": True, "hours": 7, "minutes": 30}
    url = f"/api/v1/foreman/shift/{draft.id}/conflict-notice"

    assert (await client.post(url, headers=auth_cookie(second), json=body)).status_code == 200
    again = await client.post(url, headers=auth_cookie(second), json=body)

    assert again.status_code == 429, again.text
    assert again.json()["detail"] == "Про цю розбіжність уже повідомлено менше хвилини тому"
    assert len(sent) == 1, "the second press must not become a second message"


async def test_a_matching_draft_is_not_a_disagreement(
    client, db, make_worker, make_shift, auth_cookie, sent
):
    _first, second, person, _closed, draft = await _a_handed_in_mark(db, make_worker, make_shift)

    response = await client.post(
        f"/api/v1/foreman/shift/{draft.id}/conflict-notice",
        headers=auth_cookie(second),
        json={"worker_id": person.id, "is_present": True, "hours": 9, "minutes": 0},
    )

    assert response.status_code == 409, response.text
    assert "розбіжності немає" in response.json()["detail"]
    assert sent == []


async def test_nobody_else_handed_in_means_nothing_to_compare(
    client, db, make_worker, make_shift, auth_cookie, sent
):
    lone = await make_worker(role="sub_admin")
    person = await make_worker(role="worker")
    draft = await make_shift(lone, status="draft")

    response = await client.post(
        f"/api/v1/foreman/shift/{draft.id}/conflict-notice",
        headers=auth_cookie(lone),
        json={"worker_id": person.id, "is_present": True, "hours": 9, "minutes": 0},
    )

    assert response.status_code == 409, response.text
    assert "порівнювати нема з чим" in response.json()["detail"]


async def test_only_from_ones_own_shift(client, db, make_worker, make_shift, auth_cookie, sent):
    first, _second, person, _closed, draft = await _a_handed_in_mark(db, make_worker, make_shift)

    response = await client.post(
        f"/api/v1/foreman/shift/{draft.id}/conflict-notice",
        headers=auth_cookie(first),
        json={"worker_id": person.id, "is_present": False, "absence_reason": "truancy"},
    )

    assert response.status_code == 403, response.text
    assert response.json()["detail"] == "Повідомити про розбіжність можна лише зі своєї зміни"
    assert sent == []
