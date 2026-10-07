"""
The paperwork around stealth, and the axis that is not stealth at all.

Batch 10 gave hiding a person three things it never had: a reason, an author
and an end date. A hidden worker vanishes from every roster, timesheet, export
and broadcast, so the only trace of the decision is what this paperwork keeps.
The reason was mandatory until batch 13 and is now optional (a4e7c2b9f513) --
the author and the moment are still stamped on every stealth change, which is
what actually answers «хто цю людину сховав».

«Поза рейтингом» arrived alongside them and is deliberately not a fourth
level: it keeps a name off the shop-floor TV board and leaves the person
visible everywhere that pays them.
"""

from datetime import timedelta

import pytest
from sqlalchemy import select

from core.timeutils import today_kyiv
from database.models import AdminActionLog, Worker
from services import stealth_expiry
from services.admin_service import get_public_leaderboard

pytestmark = pytest.mark.asyncio


class _Handle:
    """Hands the job the test's session instead of opening its own."""

    def __init__(self, session):
        self._session = session

    async def __aenter__(self):
        return self._session

    async def __aexit__(self, *exc):
        return False


@pytest.fixture
def sent(db, monkeypatch):
    """Wire the expiry job to the test's session and capture its report."""
    messages = []

    async def capture(chat_ids, text, document=None):
        messages.append((set(chat_ids), text))

    monkeypatch.setattr(stealth_expiry, "AsyncSessionLocal", lambda: _Handle(db))
    monkeypatch.setattr(stealth_expiry, "notify_chats", capture)
    return messages


def _stealth_payload(**extra) -> dict:
    """A profile update that changes nothing but the stealth fields given."""
    return {"specialization": "solderer", **extra}


# --- «Поза рейтингом» -------------------------------------------------------


async def test_out_of_the_rating_is_not_out_of_the_plant(db, client, make_worker, auth_cookie):
    """The TV board is the one list the whole shop reads from the floor. Being
    kept off it must not cost the person their place in the rosters that decide
    their pay."""
    foreman = await make_worker("sub_admin")
    quiet = await make_worker("worker", full_name="Поза Рейтингом", is_hidden_from_rating=True)
    await make_worker("worker", full_name="У Рейтингу")

    board = await get_public_leaderboard(db)
    names = [row["full_name"] for row in board]
    assert "У Рейтингу" in names
    assert "Поза Рейтингом" not in names, "«поза рейтингом» still reached the shop-floor TV"

    response = await client.get("/api/v1/foreman/workers", headers=auth_cookie(foreman))
    assert response.status_code == 200, response.text
    assert quiet.id in {w["id"] for w in response.json()}, (
        "«поза рейтингом» is not stealth — the foreman must still be able to mark them"
    )


async def test_the_rating_flag_needs_no_reason(db, client, make_worker, auth_cookie):
    """It is not stealth, so it does not carry stealth's paperwork."""
    director = await make_worker("super_admin")
    worker = await make_worker("worker")

    response = await client.put(
        f"/api/v1/admin/worker/{worker.id}/specialization",
        headers=auth_cookie(director),
        json=_stealth_payload(is_hidden_from_rating=True),
    )

    assert response.status_code == 200, response.text
    await db.refresh(worker)
    assert worker.is_hidden_from_rating is True
    assert worker.is_hidden is False


# --- The reason -------------------------------------------------------------


async def test_hiding_somebody_without_a_reason_goes_through(db, client, make_worker, auth_cookie):
    """«причина в стелсе НЕ ДОЛЖНА БЫТЬ ОБЯЗАТЕЛЬНОЙ» -- the owner, 19.08.2026.

    What the reason was standing in for stays: the author, the moment, and a
    line in the action log. Those are recorded whether anybody typed a word or
    not, which is why the field could stop being a gate."""
    director = await make_worker("super_admin", full_name="Директор Перший")
    worker = await make_worker("worker")

    response = await client.put(
        f"/api/v1/admin/worker/{worker.id}/specialization",
        headers=auth_cookie(director),
        json=_stealth_payload(is_hidden=True),
    )

    assert response.status_code == 200, response.text
    await db.refresh(worker)
    assert worker.is_hidden is True
    assert worker.stealth_reason is None
    assert worker.stealth_set_by_id == director.id
    assert worker.stealth_set_at is not None

    logged = (
        (await db.execute(select(AdminActionLog).where(AdminActionLog.action_type == "Профіль")))
        .scalars()
        .all()
    )
    assert any("стелс-режим" in row.description for row in logged), (
        "hiding somebody left no trace at all"
    )


async def test_a_blank_reason_is_stored_as_none(db, client, make_worker, auth_cookie):
    """«   » is not a reason. It used to be refused; now it is simply NULL, so
    the card reads «причини не вказано» instead of an empty pair of quotes."""
    director = await make_worker("super_admin")
    worker = await make_worker("worker")

    response = await client.put(
        f"/api/v1/admin/worker/{worker.id}/specialization",
        headers=auth_cookie(director),
        json=_stealth_payload(is_hidden=True, stealth_reason="   "),
    )

    assert response.status_code == 200, response.text
    await db.refresh(worker)
    assert worker.is_hidden is True
    assert worker.stealth_reason is None


async def test_the_reason_the_author_and_the_moment_are_recorded(
    db, client, make_worker, auth_cookie
):
    director = await make_worker("super_admin", full_name="Директор Перший")
    worker = await make_worker("worker")

    response = await client.put(
        f"/api/v1/admin/worker/{worker.id}/specialization",
        headers=auth_cookie(director),
        json=_stealth_payload(is_hidden=True, stealth_reason="Перевірка служби безпеки"),
    )

    assert response.status_code == 200, response.text
    await db.refresh(worker)
    assert worker.stealth_reason == "Перевірка служби безпеки"
    assert worker.stealth_set_by_id == director.id
    assert worker.stealth_set_at is not None


async def test_lifting_the_stealth_clears_its_paperwork(db, client, make_worker, auth_cookie):
    """The reason answers «чому цю людину сховано». Once she is not, it answers
    nothing — and a stale reason on a visible worker reads as a live one."""
    director = await make_worker("super_admin")
    worker = await make_worker("worker", is_hidden=True, stealth_reason="Стара причина")

    response = await client.put(
        f"/api/v1/admin/worker/{worker.id}/specialization",
        headers=auth_cookie(director),
        json=_stealth_payload(is_hidden=False),
    )

    assert response.status_code == 200, response.text
    await db.refresh(worker)
    assert worker.stealth_reason is None
    assert worker.stealth_until is None
    assert worker.stealth_set_by_id is None
    assert worker.stealth_set_at is None


async def test_the_schema_lets_a_hidden_row_stand_without_a_reason(db):
    """The other half of a4e7c2b9f513: dropping the rule from the service while
    ck_workers_stealth_reason still stood would have turned a 422 into a 500."""
    db.add(
        Worker(
            full_name="Прихований Без Причини",
            unique_code="STEALTH-NO-REASON",
            system_role="worker",
            is_hidden=True,
        )
    )
    await db.flush()


# --- The deadline -----------------------------------------------------------


async def test_a_deadline_already_past_is_refused(db, client, make_worker, auth_cookie):
    """It would hide the person until 03:00 and then un-hide them by itself."""
    director = await make_worker("super_admin")
    worker = await make_worker("worker")

    response = await client.put(
        f"/api/v1/admin/worker/{worker.id}/specialization",
        headers=auth_cookie(director),
        json=_stealth_payload(
            is_hidden=True,
            stealth_reason="Перевірка",
            stealth_until=(today_kyiv() - timedelta(days=1)).isoformat(),
        ),
    )

    assert response.status_code == 422, response.text
    assert "Термін" in response.json()["detail"]
    await db.refresh(worker)
    assert worker.is_hidden is False, "the refused write still landed"


async def test_the_job_lifts_an_expired_stealth_and_leaves_an_open_one(db, make_worker, sent):
    """`< today`, not `<=`: «до 20 серпня» means the twentieth is still hidden."""
    await make_worker("super_admin", full_name="Директор Слухач", tg_chat_id="777")
    expired = await make_worker(
        "worker",
        full_name="Термін Вийшов",
        is_hidden=True,
        stealth_reason="Тимчасово",
        stealth_until=today_kyiv() - timedelta(days=1),
    )
    last_day = await make_worker(
        "worker",
        full_name="Останній День",
        is_hidden=True,
        stealth_reason="Тимчасово",
        stealth_until=today_kyiv(),
    )
    forever = await make_worker(
        "worker", full_name="Назавжди", is_hidden=True, stealth_reason="Безстроково"
    )

    await stealth_expiry.expire_stealth()

    await db.refresh(expired)
    await db.refresh(last_day)
    await db.refresh(forever)
    assert expired.is_hidden is False
    assert expired.stealth_until is None
    assert expired.stealth_reason is None, "the paperwork outlived the stealth it described"
    assert last_day.is_hidden is True, "the deadline day itself is still a hidden day"
    assert forever.is_hidden is True, "an open-ended stealth was swept up by the deadline pass"

    assert sent, "nobody was told that a hidden worker became visible again"
    chat_ids, text = sent[0]
    assert "777" in chat_ids
    assert "Термін Вийшов" in text
    assert "Назавжди" not in text


async def test_the_job_says_nothing_when_nothing_expired(db, make_worker, sent):
    """A nightly job that reports every quiet night trains people to ignore it."""
    await make_worker("super_admin", tg_chat_id="777")
    await make_worker("worker", is_hidden=True, stealth_reason="Безстроково")

    await stealth_expiry.expire_stealth()

    assert sent == []


# --- Who may work the switches at all («Л-2d», fix 4) ------------------------


async def test_a_switch_the_caller_may_not_work_is_refused_in_the_sentence_the_phone_was_given(
    db, client, make_worker, auth_cookie
):
    """One rule, one wording.

    `/foreman/check-session` ships this sentence as `guards.stealth.refusal`
    and the dossier greys the switches with it; the save refuses with the same
    string, imported rather than retyped, so a person who somehow reaches the
    request is told exactly what the screen already said.
    """
    hr = await make_worker("hr")
    worker = await make_worker("worker")

    response = await client.put(
        f"/api/v1/admin/worker/{worker.id}/specialization",
        headers=auth_cookie(hr),
        json=_stealth_payload(is_hidden=True),
    )

    assert response.status_code == 403, response.text
    assert response.json()["detail"] == (
        "Стелс-режим змінюють лише керівник зміни, директор і програміст."
    )
    await db.refresh(worker)
    assert worker.is_hidden is False


async def test_a_refused_stealth_switch_takes_nothing_else_with_it(
    db, client, make_worker, auth_cookie
):
    """The reason the guard moved to the top of the save.

    It used to be asked at the stealth block far below — after a post change
    had already run `apply_post_rights`, which writes its own journal rows,
    bumps the token and ends the person's sessions. One payload carrying both
    a post change and a stealth flag therefore half-happened: the rights reset
    landed, the refusal came back, and the person was signed out of a save
    that «did not go through».
    """
    hr = await make_worker("hr")
    worker = await make_worker("worker", specialization="solderer")
    before = worker.token_version

    response = await client.put(
        f"/api/v1/admin/worker/{worker.id}/specialization",
        headers=auth_cookie(hr),
        json={"specialization": "welder", "is_hidden": True},
    )

    assert response.status_code == 403, response.text
    await db.refresh(worker)
    assert worker.specialization == "solderer", "the post change rode a refused save"
    assert worker.is_hidden is False
    # The half that cost the person their session. A refusal must leave them
    # signed in on the phone they are holding.
    assert worker.token_version == before


async def test_a_switch_that_rides_along_unchanged_refuses_nobody(
    db, client, make_worker, auth_cookie
):
    """«Changes stealth» is the question, not «mentions stealth».

    The guard is asked before anything is staged, so it is asked about the
    payload rather than about what the save would end up writing — and a
    payload that carries the card's current visibility back beside the field
    somebody did edit changes no switch. Judged by «mentions», this save would
    come back with the stealth sentence, which names a switch nobody touched
    and hides the edit that was actually refused: the ladder's own refusal, in
    `test_specializations.py`, was answered this way for a whole afternoon.
    """
    hr = await make_worker("hr")
    worker = await make_worker("worker", full_name="Шевченко Шевка")

    response = await client.put(
        f"/api/v1/admin/worker/{worker.id}/specialization",
        headers=auth_cookie(hr),
        json={"specialization": "welder", "full_name": "Шевченко Шевко", "is_hidden": False},
    )

    assert response.status_code == 200, response.text
    await db.refresh(worker)
    assert worker.full_name == "Шевченко Шевко"
    assert worker.is_hidden is False
