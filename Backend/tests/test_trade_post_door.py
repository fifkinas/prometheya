"""Who may change somebody's post from the shop floor, and what he is refused.

«Р-15», the owner 20.09.2026: a senior should be able to make his own welder a
welder without walking to the foreman. Until this the post editor asked for
REGISTER_WORKERS — the right that opens the whole plant, the dossier and every
post in the dictionary — and a senior rightly does not hold it, so the whole
act was somebody else's.

The right that opens the narrow door is deliberately not that one cut smaller.
It opens ONE field, for the people already inside `foreman_service.reaches`,
and only onto the posts his own section of the floor is worked under. Four
refusals guard it, and each is asserted here by its exact sentence, because
the sentence IS the repair: one says «you are changing more than the post»,
one «your post leads no section», one names the person who is not yours, and
two name the post — «this one is above you» and «these are the ones you may
assign». A 403 that says only «немає прав» would send a senior to the director
for a right he is not supposed to have.

The wide door is asserted unchanged in the same file, because the danger of a
second door is that the first one quietly narrows.

Since d4a8f2c6e917 («Х-7», 07.10.2026) the senior bundles no longer hold the
right — the owner: «старшие не должны иметь возможности изменять профессию и специальность». The door is unchanged for whoever holds it, so the seniors
below carry it as a personal tick on their own card, which is how a director
hands it to one senior; a senior without the tick is asserted refused.
"""

import pytest
from sqlalchemy import delete, select

from core.permissions import Permission
from core.role_registry import refresh_roles
from database.models import Role, RolePermission, Specialization, Worker
from services.admin_posts import (
    TRADE_DOOR_NO_TRADE,
    TRADE_DOOR_OFF_SECTION,
    TRADE_DOOR_ONLY_POST,
    TRADE_DOOR_OTHER_POST,
    TRADE_DOOR_SENIOR_POST,
    trade_line_posts,
)

# asyncio_mode is `auto` (pytest.ini), so async tests need no marker of their own.
pytestmark = pytest.mark.db

CARD = "/api/v1/admin/worker/{id}/specialization"


async def save_post(client, auth_cookie, actor, target, **body):
    """The one call this file is about: the post field of somebody's card."""
    return await client.put(CARD.format(id=target.id), json=body, headers=auth_cookie(actor))


async def fresh(db, worker_id: int) -> Worker:
    db.expire_all()
    row = await db.execute(select(Worker).where(Worker.id == worker_id))
    return row.scalar_one()


async def ticked_senior(make_worker, specialization: str) -> Worker:
    """A «Старший» wearer with ASSIGN_TRADE_POSTS ticked on his own card —
    the bundle stopped carrying it in «Х-7»."""
    return await make_worker(
        "senior",
        specialization=specialization,
        granted_permissions=[Permission.ASSIGN_TRADE_POSTS.value],
    )


async def welders_trainee(db, make_worker) -> Worker:
    """Somebody on a welder trainee post — the trainee a senior welder leads.

    A plain «Стажер» with no next post was on every senior's roster until
    «Х-5» (07.10.2026) and is the group leader's since, so the door's happy
    path needs a trainee whose trade is decided.
    """
    await db.execute(delete(Specialization).where(Specialization.code == "trainee_welder"))
    db.add(
        Specialization(
            code="trainee_welder",
            label_uk="Стажер зварник",
            is_trainee=True,
            trainee_next_posts=["welder"],
        )
    )
    await db.flush()
    return await make_worker("worker", specialization="trainee_welder")


async def bundle_with_the_narrow_right(db, code: str = "post_9101") -> str:
    """A bundle a director could build: the new right and nothing else near it.

    Not `long_session`, so `get_current_user` asks it for no Telegram link —
    this file is about the post editor, not the second factor. Rank 2 is above
    a line worker, which is what `assert_can_manage` needs before the narrow
    door is ever consulted.
    """
    db.add(
        Role(
            code=code,
            label_uk="Призначення посад",
            rank=2,
            display_order=95,
            is_builtin=False,
            is_management=False,
            long_session=False,
            is_post_base=False,
        )
    )
    db.add(RolePermission(role_code=code, permission_code=Permission.ASSIGN_TRADE_POSTS.value))
    await db.flush()
    await refresh_roles(db)
    return code


# --------------------------------------------------------------------------
# The door opens
# --------------------------------------------------------------------------


class TestTheNarrowDoorOpens:
    async def test_a_senior_welder_makes_a_trainee_a_welder(
        self, client, db, make_worker, auth_cookie
    ):
        """The act the owner asked for, end to end.

        A welder trainee is on the senior welder's roster (`_trade_posts`),
        and «Зварник» is the one post a senior welder's section is worked
        under. The bundle moves with the post, as it has since D1 — the
        narrow door changes who may do it, not what it does.
        """
        senior = await ticked_senior(make_worker, "senior_welder")
        trainee = await welders_trainee(db, make_worker)

        res = await save_post(client, auth_cookie, senior, trainee, specialization="welder")

        assert res.status_code == 200, res.text
        after = await fresh(db, trainee.id)
        assert after.specialization == "welder"

    async def test_a_senior_solderer_moves_his_man_to_the_other_solderer_post(
        self, client, db, make_worker, auth_cookie
    ):
        """«Паяльщик конекторів» was split off «Паяльщик» for the pay tier, not
        because the trade changed — so both are his to assign, and this is the
        move a senior solderer actually makes."""
        senior = await ticked_senior(make_worker, "senior_solderer")
        worker = await make_worker("worker", specialization="solderer")

        res = await save_post(
            client, auth_cookie, senior, worker, specialization="connector_solderer"
        )

        assert res.status_code == 200, res.text
        assert (await fresh(db, worker.id)).specialization == "connector_solderer"

    async def test_the_answer_about_overrides_travels_with_the_post(
        self, client, db, make_worker, auth_cookie
    ):
        """`keep_overrides` is «К-N6»'s answer to «Змінити посаду?» and is part
        of the same act, so it is the one other key the door admits."""
        senior = await ticked_senior(make_worker, "senior_welder")
        trainee = await welders_trainee(db, make_worker)

        res = await save_post(
            client, auth_cookie, senior, trainee, specialization="welder", keep_overrides=True
        )

        assert res.status_code == 200, res.text
        assert (await fresh(db, trainee.id)).specialization == "welder"


# --------------------------------------------------------------------------
# The four refusals, each by its own sentence
# --------------------------------------------------------------------------


class TestTheDoorRefusesByName:
    async def test_a_second_field_in_the_payload_closes_the_door(
        self, client, db, make_worker, auth_cookie
    ):
        """One field, and the refusal says which. A senior who could rename a
        person by attaching `full_name` to a post change would be holding
        REGISTER_WORKERS by the back door."""
        senior = await ticked_senior(make_worker, "senior_welder")
        trainee = await make_worker("worker", specialization="trainee")

        res = await save_post(
            client,
            auth_cookie,
            senior,
            trainee,
            specialization="welder",
            full_name="Інше Імʼя Людини",
        )

        assert res.status_code == 403, res.text
        assert res.json()["detail"] == TRADE_DOOR_ONLY_POST
        after = await fresh(db, trainee.id)
        assert after.specialization == "trainee"
        assert after.full_name == trainee.full_name

    async def test_clearing_the_post_is_not_this_doors_business(
        self, client, db, make_worker, auth_cookie
    ):
        """«Без посади» is an act of the card, not of the section: it takes a
        person off every roster, including the one that let the caller in."""
        senior = await ticked_senior(make_worker, "senior_welder")
        trainee = await make_worker("worker", specialization="trainee")

        res = await save_post(client, auth_cookie, senior, trainee, specialization=None)

        assert res.status_code == 403, res.text
        assert res.json()["detail"] == TRADE_DOOR_ONLY_POST
        assert (await fresh(db, trainee.id)).specialization == "trainee"

    async def test_a_post_that_leads_no_section_assigns_nothing(
        self, client, db, make_worker, auth_cookie
    ):
        """The right is not the authority: it opens the door for whoever leads
        a section, and a packer leads none however the bundle was ticked."""
        code = await bundle_with_the_narrow_right(db)
        stranger = await make_worker(code, specialization="packer", tg_chat_id="1000000")
        trainee = await make_worker("worker", specialization="trainee")

        res = await save_post(client, auth_cookie, stranger, trainee, specialization="welder")

        assert res.status_code == 403, res.text
        assert res.json()["detail"] == TRADE_DOOR_NO_TRADE
        assert (await fresh(db, trainee.id)).specialization == "trainee"

    async def test_somebody_elses_section_is_refused_by_name(
        self, client, db, make_worker, auth_cookie
    ):
        """Asked before the post, and that order is the design: telling a senior
        welder that «Зварник» is not his to assign would be a lie about the
        post when the real answer is that the person is not his."""
        senior = await ticked_senior(make_worker, "senior_welder")
        solderer = await make_worker("worker", specialization="solderer")

        res = await save_post(client, auth_cookie, senior, solderer, specialization="welder")

        assert res.status_code == 403, res.text
        assert res.json()["detail"] == TRADE_DOOR_OFF_SECTION.format(name=solderer.full_name)
        assert (await fresh(db, solderer.id)).specialization == "solderer"

    async def test_the_post_above_his_own_gets_its_own_sentence(
        self, client, db, make_worker, auth_cookie
    ):
        """«Старший зварник» IS on his section, so «не ваша ділянка» would send
        him looking through a list for a post that is on it. The rank ladder
        would refuse this too, one step later and with no repair in it."""
        senior = await ticked_senior(make_worker, "senior_welder")
        welder = await make_worker("worker", specialization="welder")

        res = await save_post(client, auth_cookie, senior, welder, specialization="senior_welder")

        assert res.status_code == 403, res.text
        assert res.json()["detail"] == TRADE_DOOR_SENIOR_POST.format(label="Старший зварник")
        assert (await fresh(db, welder.id)).specialization == "welder"

    async def test_a_post_off_his_section_names_what_he_may_assign(
        self, client, db, make_worker, auth_cookie
    ):
        """Ordered as the post dictionary is ordered, because the refusal above
        reads the labels out and a list in row-id order reads as a dump."""
        senior = await ticked_senior(make_worker, "senior_welder")
        welder = await make_worker("worker", specialization="welder")

        res = await save_post(client, auth_cookie, senior, welder, specialization="packer")

        assert res.status_code == 403, res.text
        assert res.json()["detail"] == TRADE_DOOR_OTHER_POST.format(labels="Зварник")
        assert (await fresh(db, welder.id)).specialization == "welder"


# --------------------------------------------------------------------------
# The wide door, and the gate in front of both
# --------------------------------------------------------------------------


class TestTheWideDoorIsUntouched:
    async def test_a_register_workers_holder_still_edits_the_whole_card(
        self, client, db, make_worker, auth_cookie
    ):
        """A foreman holds REGISTER_WORKERS, so the narrow door's rules are
        never consulted for him: another trade, another field, same save."""
        foreman = await make_worker("sub_admin")
        solderer = await make_worker("worker", specialization="solderer")

        res = await save_post(
            client,
            auth_cookie,
            foreman,
            solderer,
            specialization="packer",
            full_name="Перейменований Тест Людина",
        )

        assert res.status_code == 200, res.text
        after = await fresh(db, solderer.id)
        assert after.specialization == "packer"
        assert after.full_name == "Перейменований Тест Людина"

    async def test_a_caller_holding_neither_right_never_reaches_the_service(
        self, client, db, make_worker, auth_cookie
    ):
        """The gate admits either right and names both when it refuses — a
        person told «потрібне право: register_workers» when the narrower one
        would also have done goes and asks for the wrong one."""
        nobody = await make_worker("worker", specialization="welder")
        welder = await make_worker("worker", specialization="welder")

        res = await save_post(client, auth_cookie, nobody, welder, specialization="packer")

        assert res.status_code == 403, res.text
        detail = res.json()["detail"]
        assert Permission.REGISTER_WORKERS.value in detail
        assert Permission.ASSIGN_TRADE_POSTS.value in detail
        assert " або " in detail
        assert (await fresh(db, welder.id)).specialization == "welder"

    async def test_a_senior_without_the_tick_changes_no_post(
        self, client, db, make_worker, auth_cookie
    ):
        """«Х-7»: the senior's own bundle no longer opens the door, so the
        owner's «старший не меняет посады» holds until somebody ticks it on
        that one person's card."""
        senior = await make_worker("senior", specialization="senior_welder")
        trainee = await make_worker("worker", specialization="trainee")

        res = await save_post(client, auth_cookie, senior, trainee, specialization="welder")

        assert res.status_code == 403, res.text
        assert Permission.ASSIGN_TRADE_POSTS.value in res.json()["detail"]
        assert (await fresh(db, trainee.id)).specialization == "trainee"


# --------------------------------------------------------------------------
# What the session says the control may offer
# --------------------------------------------------------------------------


class TestTheSessionShipsTheList:
    """The cabinet draws the «Посада» control from the session and from nothing
    else, so the list it offers and the list the save accepts are one list."""

    async def test_a_senior_is_shipped_his_own_trades_posts(self, client, make_worker, auth_cookie):
        senior = await ticked_senior(make_worker, "senior_welder")

        res = await client.get("/api/v1/foreman/check-session", headers=auth_cookie(senior))

        assert res.status_code == 200, res.text
        assert res.json()["assignable_posts"] == [{"code": "welder", "label_uk": "Зварник"}]

    async def test_a_holder_whose_post_leads_no_section_is_shipped_nothing(
        self, client, make_worker, auth_cookie
    ):
        """«Старший» on a packer's card holds the right and leads nobody — the
        same shape `print_for` answers «nobody» for. A control drawn on an
        empty list is a control that can only refuse."""
        no_trade = await ticked_senior(make_worker, "packer")

        res = await client.get("/api/v1/foreman/check-session", headers=auth_cookie(no_trade))

        assert res.status_code == 200, res.text
        assert res.json()["assignable_posts"] == []

    async def test_a_senior_without_the_tick_is_shipped_nothing(
        self, client, make_worker, auth_cookie
    ):
        """The control is drawn from the right, and since «Х-7» the bundle
        does not carry it — no «Посада» control on an untouched senior."""
        senior = await make_worker("senior", specialization="senior_welder")

        res = await client.get("/api/v1/foreman/check-session", headers=auth_cookie(senior))

        assert res.status_code == 200, res.text
        assert res.json()["assignable_posts"] == []

    async def test_a_register_workers_holder_is_shipped_nothing_on_purpose(
        self, client, make_worker, auth_cookie
    ):
        """He edits the whole card from the panel; a control offering four
        posts would understate what he may do, not protect anybody."""
        foreman = await make_worker("sub_admin")

        res = await client.get("/api/v1/foreman/check-session", headers=auth_cookie(foreman))

        assert res.status_code == 200, res.text
        assert res.json()["assignable_posts"] == []


# --------------------------------------------------------------------------
# What the section is worked under
# --------------------------------------------------------------------------


class TestWhatHeMayAssign:
    async def test_a_senior_welder_may_assign_one_post_and_it_is_his_trades(self, db, make_worker):
        senior = await ticked_senior(make_worker, "senior_welder")

        assert await trade_line_posts(db, senior) == {"welder": "Зварник"}

    async def test_a_senior_solderer_may_assign_both_solderer_posts_in_the_directors_order(
        self, db, make_worker
    ):
        """Ordered by `display_order`, because the refusal above reads them out
        and a list in row-id order reads as a dump."""
        senior = await ticked_senior(make_worker, "senior_solderer")

        assert list((await trade_line_posts(db, senior)).items()) == [
            ("solderer", "Паяльщик"),
            ("connector_solderer", "Паяльщик конекторів"),
        ]

    async def test_a_post_that_leads_no_trade_may_assign_nothing(self, db, make_worker):
        """And the empty answer is what the NO_TRADE refusal is raised on —
        never an empty list offered to somebody as a choice."""
        packer = await make_worker("worker", specialization="packer")

        assert await trade_line_posts(db, packer) == {}

    async def test_the_senior_post_itself_is_not_on_the_list(self, db, make_worker):
        """Rank 0 is the whole filter: a senior makes somebody a welder and not
        a senior welder, and the post above his own is the foreman's to hand
        out."""
        senior = await ticked_senior(make_worker, "senior_welder")

        assert "senior_welder" not in await trade_line_posts(db, senior)
