"""«Р-16» as amended 25.09.2026: below rank 5 a post is retired by request.

The owner's answer of that day, both halves taken as recommended: an accepted
request RETIRES the post (nothing is ever deleted -- «Повернути» undoes it),
and only rank 5 and above retire one directly, so the HR manager asks exactly
as the group leader does. Beside it, the ladder the group leader lives by: a
post at or above your own rank is not yours to edit, whatever the field.
"""

import uuid

import pytest
from fastapi import BackgroundTasks
from sqlalchemy import select

from core.permissions import Permission
from core.role_registry import BUILTIN_ROLES
from database.models import AdminActionLog, PostDeletionRequest, Specialization
from services import post_requests
from services.admin_posts import RETIRE_REFUSAL

# asyncio_mode is `auto` (pytest.ini), so async tests need no marker of their own.
pytestmark = pytest.mark.db


async def _spec(db, code: str) -> Specialization:
    return (
        await db.execute(select(Specialization).where(Specialization.code == code))
    ).scalar_one()


async def _new_post(client, auth_cookie, boss) -> dict:
    """A fresh rank-0 post, so no two tests ask about the same one."""
    res = await client.post(
        "/api/v1/admin/specializations",
        json={"name": f"Посада {uuid.uuid4().hex[:6]}"},
        headers=auth_cookie(boss),
    )
    assert res.status_code == 201, res.text
    return res.json()["data"]


async def _ask(client, auth_cookie, who, spec_id: int, reason: str = "Дубль іншої посади"):
    return await client.post(
        f"/api/v1/admin/specializations/{spec_id}/deletion-request",
        json={"reason": reason},
        headers=auth_cookie(who),
    )


async def _decide(client, auth_cookie, who, request_id: int, accept: bool, note=None):
    return await client.post(
        f"/api/v1/admin/post-requests/{request_id}/decide",
        json={"accept": accept, "note": note},
        headers=auth_cookie(who),
    )


class TestWhoRetiresAPost:
    async def test_the_hr_manager_asks_instead_of_retiring(
        self, client, db, make_worker, auth_cookie
    ):
        director = await make_worker("super_admin")
        hr = await make_worker("hr")
        post = await _new_post(client, auth_cookie, director)

        res = await client.put(
            f"/api/v1/admin/specializations/{post['id']}",
            json={"is_retired": True},
            headers=auth_cookie(hr),
        )

        assert res.status_code == 403, res.text
        assert res.json()["detail"] == RETIRE_REFUSAL
        assert (await _spec(db, post["value"])).is_retired is False

    async def test_but_still_rates_a_post_below_her(
        self, client, make_worker, auth_cookie, pay_rate
    ):
        director = await make_worker("super_admin")
        hr = await make_worker("hr")
        post = await _new_post(client, auth_cookie, director)

        res = await client.put(
            f"/api/v1/admin/specializations/{post['id']}",
            json={"pay_rate_id": await pay_rate(high=True)},
            headers=auth_cookie(hr),
        )

        assert res.status_code == 200, res.text

    async def test_a_post_level_with_her_is_not_hers_to_edit(
        self, client, db, make_worker, auth_cookie, pay_rate
    ):
        """«Лише ті, до яких має доступ»: rank 4 edits the posts of ranks 0–3."""
        hr = await make_worker("hr")
        own = await _spec(db, "hr_manager")

        res = await client.put(
            f"/api/v1/admin/specializations/{own.id}",
            json={"pay_rate_id": await pay_rate(high=True)},
            headers=auth_cookie(hr),
        )

        assert res.status_code == 403, res.text
        assert "не нижче за ваш" in res.json()["detail"]

    async def test_the_shift_lead_retires_directly(self, client, db, make_worker, auth_cookie):
        director = await make_worker("super_admin")
        lead = await make_worker("shift_lead")
        post = await _new_post(client, auth_cookie, director)

        res = await client.put(
            f"/api/v1/admin/specializations/{post['id']}",
            json={"is_retired": True},
            headers=auth_cookie(lead),
        )

        assert res.status_code == 200, res.text
        assert (await _spec(db, post["value"])).is_retired is True

    async def test_but_not_a_post_above_him(self, client, db, make_worker, auth_cookie):
        lead = await make_worker("shift_lead")
        director_post = await _spec(db, "director")

        res = await client.put(
            f"/api/v1/admin/specializations/{director_post.id}",
            json={"is_retired": True},
            headers=auth_cookie(lead),
        )

        assert res.status_code == 403, res.text
        assert "не нижче за ваш" in res.json()["detail"]

    def test_the_shift_lead_holds_the_dictionary(self):
        """Rank 5 decides the requests, and the dictionary is where they wait."""
        assert Permission.MANAGE_POSTS in BUILTIN_ROLES["shift_lead"].permissions


class TestTheDictionarySaysWhatIsYours:
    async def test_the_hr_manager_reads_her_limits(self, client, make_worker, auth_cookie):
        director = await make_worker("super_admin")
        hr = await make_worker("hr")
        post = await _new_post(client, auth_cookie, director)

        res = await client.get("/api/v1/admin/specializations/manage", headers=auth_cookie(hr))

        assert res.status_code == 200, res.text
        body = res.json()
        rows = {row["value"]: row for row in body["data"]}
        assert body["may_retire"] is False
        assert rows[post["value"]]["may_edit"] is True
        assert rows["hr_manager"]["may_edit"] is False
        assert rows["director"]["may_edit"] is False

    async def test_the_director_edits_everything(self, client, make_worker, auth_cookie):
        director = await make_worker("super_admin")

        res = await client.get(
            "/api/v1/admin/specializations/manage", headers=auth_cookie(director)
        )

        body = res.json()
        assert body["may_retire"] is True
        assert all(row["may_edit"] for row in body["data"])


class TestTheRequest:
    async def test_a_post_is_asked_about_once(self, client, db, make_worker, auth_cookie):
        director = await make_worker("super_admin")
        hr = await make_worker("hr")
        other = await make_worker("hr")
        post = await _new_post(client, auth_cookie, director)
        # Read before the refusal: the service rolls the shared test session
        # back, and a row read after it would be a lazy load outside await.
        hr_name = hr.full_name

        first = await _ask(client, auth_cookie, hr, post["id"])
        second = await _ask(client, auth_cookie, other, post["id"], "Ніхто її не носить")

        assert first.status_code == 201, first.text
        assert first.json()["data"]["status"] == "open"
        assert first.json()["data"]["requested_by_name"] == hr_name
        assert second.status_code == 409, second.text
        assert second.json()["detail"] == "Запит на видалення цієї посади вже відкрито"
        journal = (
            await db.execute(
                select(AdminActionLog.description).where(AdminActionLog.admin_name == hr_name)
            )
        ).scalars()
        assert any("Запит на видалення посади" in line for line in journal)

    async def test_a_request_says_why(self, client, make_worker, auth_cookie):
        director = await make_worker("super_admin")
        hr = await make_worker("hr")
        post = await _new_post(client, auth_cookie, director)

        res = await _ask(client, auth_cookie, hr, post["id"], "   ")

        assert res.status_code == 422, res.text
        assert "чому посаду варто прибрати" in res.json()["detail"]

    async def test_a_retired_post_is_not_asked_about(self, client, make_worker, auth_cookie):
        director = await make_worker("super_admin")
        hr = await make_worker("hr")
        post = await _new_post(client, auth_cookie, director)
        await client.put(
            f"/api/v1/admin/specializations/{post['id']}",
            json={"is_retired": True},
            headers=auth_cookie(director),
        )

        res = await _ask(client, auth_cookie, hr, post["id"])

        assert res.status_code == 422, res.text
        assert res.json()["detail"] == "Посаду вже виведено з ужитку"

    async def test_a_foreman_cannot_ask(self, client, make_worker, auth_cookie):
        """No `manage_posts`, no dictionary -- and nothing to ask about."""
        director = await make_worker("super_admin")
        foreman = await make_worker("sub_admin")
        post = await _new_post(client, auth_cookie, director)

        res = await _ask(client, auth_cookie, foreman, post["id"])

        assert res.status_code == 403, res.text

    async def test_the_deciders_are_told_and_the_asker_is_not(
        self, client, db, make_worker, auth_cookie
    ):
        director = await make_worker("super_admin", tg_chat_id="chat-director")
        await make_worker("shift_lead", tg_chat_id="chat-lead")
        hr = await make_worker("hr", tg_chat_id="chat-asker")
        await make_worker("hr", tg_chat_id="chat-peer")
        post = await _new_post(client, auth_cookie, director)

        background = BackgroundTasks()
        await post_requests.open_request(
            db, post["id"], reason="Дубль", actor=hr, background_tasks=background
        )

        assert len(background.tasks) == 1
        chats, text = background.tasks[0].args
        assert {"chat-director", "chat-lead"} <= chats
        # Rank 4 keeps the dictionary and does not decide: the other HR manager
        # hears nothing, and neither does the person who asked.
        assert "chat-asker" not in chats
        assert "chat-peer" not in chats
        assert post["label"] in text


class TestTheDecision:
    async def test_accepting_retires_the_post_and_answers_the_asker(
        self, client, db, make_worker, auth_cookie
    ):
        director = await make_worker("super_admin", tg_chat_id="chat-director")
        hr = await make_worker("hr", tg_chat_id="chat-asker")
        post = await _new_post(client, auth_cookie, director)
        asked = (await _ask(client, auth_cookie, hr, post["id"])).json()["data"]

        background = BackgroundTasks()
        row = await post_requests.decide_request(
            db, asked["id"], accept=True, note=None, actor=director, background_tasks=background
        )

        assert row["status"] == "accepted"
        assert row["decided_by_name"] == director.full_name
        spec = await _spec(db, post["value"])
        await db.refresh(spec)
        assert spec.is_retired is True
        chats, text = background.tasks[0].args
        assert chats == {"chat-asker"}
        assert "прийнято" in text

    async def test_a_decline_needs_a_line_and_keeps_the_post(
        self, client, db, make_worker, auth_cookie
    ):
        director = await make_worker("super_admin")
        hr = await make_worker("hr")
        post = await _new_post(client, auth_cookie, director)
        asked = (await _ask(client, auth_cookie, hr, post["id"])).json()["data"]

        bare = await _decide(client, auth_cookie, director, asked["id"], False)
        said = await _decide(
            client, auth_cookie, director, asked["id"], False, "Посада ще потрібна на складі"
        )

        assert bare.status_code == 422, bare.text
        assert "чому запит відхилено" in bare.json()["detail"]
        assert said.status_code == 200, said.text
        assert said.json()["data"]["status"] == "declined"
        assert said.json()["data"]["decision_note"] == "Посада ще потрібна на складі"
        assert (await _spec(db, post["value"])).is_retired is False

    async def test_rank_four_does_not_decide(self, client, make_worker, auth_cookie):
        director = await make_worker("super_admin")
        hr = await make_worker("hr")
        other = await make_worker("hr")
        post = await _new_post(client, auth_cookie, director)
        asked = (await _ask(client, auth_cookie, hr, post["id"])).json()["data"]

        res = await _decide(client, auth_cookie, other, asked["id"], True)

        assert res.status_code == 403, res.text
        assert res.json()["detail"] == post_requests.DECIDE_REFUSAL

    async def test_a_request_is_decided_once(self, client, make_worker, auth_cookie):
        director = await make_worker("super_admin")
        lead = await make_worker("shift_lead")
        hr = await make_worker("hr")
        post = await _new_post(client, auth_cookie, director)
        asked = (await _ask(client, auth_cookie, hr, post["id"])).json()["data"]

        first = await _decide(client, auth_cookie, lead, asked["id"], True)
        second = await _decide(client, auth_cookie, director, asked["id"], False, "Ні")

        assert first.status_code == 200, first.text
        assert second.status_code == 409, second.text
        assert "Запит уже вирішено" in second.json()["detail"]

    async def test_accepting_a_post_above_you_is_refused_and_leaves_it_open(
        self, client, db, make_worker, auth_cookie
    ):
        """A shift lead does not retire «Директор» by answering somebody's ask."""
        lead = await make_worker("shift_lead")
        hr = await make_worker("hr")
        director_post = await _spec(db, "director")
        asked = (await _ask(client, auth_cookie, hr, director_post.id)).json()["data"]

        res = await _decide(client, auth_cookie, lead, asked["id"], True)

        assert res.status_code == 403, res.text
        req = (
            await db.execute(
                select(PostDeletionRequest).where(PostDeletionRequest.id == asked["id"])
            )
        ).scalar_one()
        await db.refresh(req)
        assert req.status == "open"
        await db.refresh(director_post)
        assert director_post.is_retired is False

    async def test_the_list_shows_open_and_answered(self, client, make_worker, auth_cookie):
        director = await make_worker("super_admin")
        hr = await make_worker("hr")
        kept = await _new_post(client, auth_cookie, director)
        gone = await _new_post(client, auth_cookie, director)
        await _ask(client, auth_cookie, hr, kept["id"])
        asked = (await _ask(client, auth_cookie, hr, gone["id"])).json()["data"]
        await _decide(client, auth_cookie, director, asked["id"], True)

        res = await client.get("/api/v1/admin/post-requests", headers=auth_cookie(hr))

        assert res.status_code == 200, res.text
        data = res.json()["data"]
        assert kept["value"] in {row["spec_code"] for row in data["open"]}
        assert gone["value"] in {row["spec_code"] for row in data["decided"]}
