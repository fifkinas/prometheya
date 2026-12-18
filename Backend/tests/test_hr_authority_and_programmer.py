"""HR rises to rank 4, and «Програміст» arrives at the top.

Two decisions of the owner, 27.08.2026, that are one change to the ladder.

The complaint behind the first: HR could not open a foreman's card. Nothing
was broken — «Груп лідер» and the senior solderer hold `sub_admin` (rank 3),
HR held rank 2, and the strictly-below rule did exactly what it says. But from
the office side there is no difference between those cards and any other, so
the refusal read as the system failing rather than as a rule, and the
photographs went unfixed.

Raising her is one number and four consequences, and the tests below are the
four:

1.  rank 3 becomes hers to edit, rank 6 does not;
2.  a raise to 4 would ALSO have made her a supervisor of shifts, because
    SUPERVISOR_RANK stood at 4 — so that number moved to 5 and nobody's alerts
    changed;
3.  the raise buys nothing without a way to hand out a bundle, which used to
    mean `manage_system` — the audit log and the printer registry included.
    Hence `assign_roles`, split off;
4.  and «Програміст» is the one bundle she may hand out ABOVE herself, once,
    with no way back.
"""

import pytest
from fastapi import HTTPException

from core.permissions import Permission
from core.role_registry import (
    BUILTIN_ROLES,
    FULL_AUTHORITY_RANK,
    SUPERVISOR_RANK,
    permissions_for_role,
    refresh_roles,
    role_rank,
    supervisor_roles,
)
from database.models import Role
from services.admin_authority import (
    PLAIN_POST_REFUSAL,
    PROGRAMMER_ONLY_REFUSAL,
    assert_can_manage,
    post_grant_refusal,
    role_grant_refusal,
)

pytestmark = pytest.mark.asyncio


def refused(actor, target) -> bool:
    """True when the ladder stops `actor` editing `target`'s card."""
    try:
        assert_can_manage(actor, target)
    except HTTPException as e:
        assert e.status_code == 403
        return True
    return False


async def a_post_base_at_rank(db, code: str, label: str, rank: int) -> str:
    """The hidden clone a post has owned since D1, live in the registry.

    `role_rank` reads the registry and answers 0 for a code it has never seen,
    so a bundle invented for a test has to be refreshed into it — otherwise the
    ladder would be measured against a rank nobody holds.
    """
    db.add(
        Role(
            code=code,
            label_uk=label,
            rank=rank,
            display_order=95,
            is_builtin=False,
            is_management=True,
            long_session=True,
            is_post_base=True,
        )
    )
    await db.flush()
    await refresh_roles(db)
    return code


class TestWhoseCardIsHersNow:
    async def test_a_foreman_is(self, make_worker):
        hr = await make_worker(role="hr")
        foreman = await make_worker(role="sub_admin")

        assert not refused(hr, foreman)

    async def test_and_so_is_a_senior_on_the_foreman_bundle(self, make_worker):
        # A senior appointed before D1, still wearing the builtin «Бригадир»
        # rather than his post's own base. The census of 14.09.2026 found none
        # of these left on the plant, but rank 3 is rank 3: whoever wears that
        # bundle is a card HR may open.
        hr = await make_worker(role="hr")
        senior_solderer = await make_worker(role="sub_admin", specialization="senior_solderer")

        assert not refused(hr, senior_solderer)

    async def test_but_not_a_group_leader_on_the_posts_own_base(self, make_worker, db):
        # The price of owner decision A, stated as a test: «c7e3a1d9b620» put
        # «Груп лідер»'s own base at rank 4, and rank 4 does not clear rank 4.
        # HR keeps every other card on the plant and loses this one.
        base = await a_post_base_at_rank(db, "post_9612", "Груп лідер", 4)
        hr = await make_worker(role="hr")
        lead = await make_worker(role=base, specialization="group_leader")

        assert refused(hr, lead)
        # And she may not hand the bundle out either, which is the other half
        # of the same rule: a peer's rights are not hers to give.
        assert role_grant_refusal(hr, lead, base) is not None

    async def test_the_owner_is_not(self, make_worker):
        hr = await make_worker(role="hr")
        owner = await make_worker(role="super_admin")

        assert refused(hr, owner)

    async def test_and_neither_is_another_hr_manager(self, make_worker):
        # Equal rank below the top tier: the carve-out that lets one «Директор»
        # correct another is for full authority only, and two HR managers
        # rewriting each other's rights is not what it was written for.
        one = await make_worker(role="hr")
        other = await make_worker(role="hr")

        assert refused(one, other)

    async def test_the_foreman_cannot_look_back_up(self, make_worker):
        foreman = await make_worker(role="sub_admin")
        hr = await make_worker(role="hr")

        assert refused(foreman, hr)


class TestTheProgrammerAtTheTop:
    async def test_stands_level_with_the_owner(self):
        assert role_rank("programmer") == FULL_AUTHORITY_RANK
        assert role_rank("super_admin") == FULL_AUTHORITY_RANK

    async def test_the_programmer_corrects_the_director_and_not_the_other_way(self, make_worker):
        # Until 07.10.2026 the two corrected each other: the bundle was put at
        # 6 and not above it so the person paying for the plant could remove
        # the programmer. «Х-3» reverses that on the owner's words — «самая главная роль это программист, после программиста идет директор» —
        # without a seventh rank: the rank stays 6, and the card is the
        # programmer's alone to edit.
        owner = await make_worker(role="super_admin")
        programmer = await make_worker(role="programmer")

        assert not refused(programmer, owner)
        with pytest.raises(HTTPException) as e:
            assert_can_manage(owner, programmer)
        assert e.value.status_code == 403
        assert e.value.detail == PROGRAMMER_ONLY_REFUSAL

    async def test_two_directors_still_correct_each_other(self, make_worker):
        # The peer carve-out the top tier was given so a plant with two
        # directors is never stuck holds for everybody but the programmer.
        one = await make_worker(role="super_admin")
        other = await make_worker(role="super_admin")

        assert not refused(one, other)

    async def test_and_two_programmers_too(self, make_worker):
        one = await make_worker(role="programmer")
        other = await make_worker(role="programmer")

        assert not refused(one, other)

    async def test_the_bundle_is_granted_and_taken_by_a_programmer_alone(self, make_worker):
        owner = await make_worker(role="super_admin")
        programmer = await make_worker(role="programmer")
        engineer = await make_worker(role="worker", pin_code="1234", tg_chat_id="900001")
        colleague = await make_worker(role="programmer")

        # Onto a card, and off one: a director re-posting the programmer onto
        # «Директор» by the role door would undo the card rule above.
        assert role_grant_refusal(owner, engineer, "programmer") == PROGRAMMER_ONLY_REFUSAL
        assert role_grant_refusal(owner, colleague, "super_admin") == PROGRAMMER_ONLY_REFUSAL
        assert role_grant_refusal(programmer, engineer, "programmer") is None
        assert role_grant_refusal(programmer, colleague, "super_admin") is None
        # The director still hands out his own bundle.
        assert role_grant_refusal(owner, engineer, "super_admin") is None

    async def test_the_shift_lead_reaches_neither(self, make_worker):
        # Rank 5 holds the director's rights since «Х-1», over people strictly
        # below it: the two at rank 6 stay out of his reach.
        lead = await make_worker(role="shift_lead")
        owner = await make_worker(role="super_admin")
        programmer = await make_worker(role="programmer")

        assert refused(lead, owner)
        assert refused(lead, programmer)

    async def test_holds_the_journal_key_alone(self):
        holders = [
            code
            for code in BUILTIN_ROLES
            if Permission.DELETE_ACTION_LOGS in permissions_for_role(code)
        ]

        # Not «Директор», deliberately: the journal is the record of what
        # management did, and a record its subjects can edit is not a record.
        assert holders == ["programmer"]

    async def test_and_otherwise_everything_the_owner_holds(self):
        owner_rights = set(permissions_for_role("super_admin"))
        programmer_rights = set(permissions_for_role("programmer"))

        assert owner_rights - programmer_rights == set()
        # VIEW_AS_OTHER joined it on 11.09.2026 («К-N15», f1b3c5e7a802) and left
        # again on the evening of 12.09.2026 («К-N15b», the owner's question 7).
        # It was never the journal's case: erasing a line is a right the
        # journal's own subject may not hold, while wearing a screen read-only
        # writes nothing at all — and the director is who gets told
        # «у мене цього не видно». So the journal key separated these two
        # bundles alone until 02.10.2026, when the order partner's post («У-1»)
        # was given to the programmer and nobody else. «ДЛ-1b» (25.11.2026,
        # P-159) added the merge of duplicate cards, programmer-only until
        # «ДЛ-2» (06.12.2026) gave it to the director and the keepers. «ЗК-1»
        # (07.12.2026, P-180 D4) added the bug reports, the programmer's alone.
        assert programmer_rights - owner_rights == {
            Permission.DELETE_ACTION_LOGS,
            Permission.ASSIGN_EXTERNAL_POSTS,
            Permission.ANSWER_BUG_REPORTS,
        }


class TestSupervisionDidNotMoveWithHer:
    """Authority over people and authority over shifts are different axes.

    `SUPERVISOR_RANK` decides who may edit any brigade's closed shift, recall
    another foreman's, dispute a report on a day they never worked, and who is
    told about the last two. Left at 4, the raise above would have handed HR
    all of it silently — in five places nobody was editing.
    """

    async def test_the_threshold_moved_out_of_her_way(self):
        assert SUPERVISOR_RANK == 5
        assert role_rank("hr") == 4

    async def test_so_she_hears_nothing_about_shifts(self):
        assert "hr" not in supervisor_roles()

    async def test_and_the_audience_never_picked_her_up(self):
        # Before the move: every bundle at rank >= 4, which was «Директор»
        # alone. After: every bundle at rank >= 5 — «Директор», «Програміст»
        # beside it, and since «Ж-1b» (05.09.2026) «Керівник зміни» standing on
        # the threshold itself, which is the job the number was written for.
        #
        # What the move was ABOUT is unchanged and is the point of this class:
        # rank 4 is hers, rank 4 is below the line, and she has never been in
        # this audience for one day of it.
        assert set(supervisor_roles()) == {"super_admin", "programmer", "shift_lead"}


class TestHandingOutABundle:
    """The ladder, asked about a bundle.

    Every test here passes a target, because the carve-out — and only the
    carve-out — now asks who is receiving. Where the answer comes off the rank
    ladder the target is inert, and `somebody` says so by being anonymous.
    """

    async def test_hr_may_grant_beneath_herself(self, make_worker):
        hr = await make_worker(role="hr")
        somebody = await make_worker(role="worker")

        assert role_grant_refusal(hr, somebody, "sub_admin") is None
        assert role_grant_refusal(hr, somebody, "senior") is None

    async def test_but_not_her_own_bundle(self, make_worker):
        hr = await make_worker(role="hr")
        somebody = await make_worker(role="worker")

        assert role_grant_refusal(hr, somebody, "hr") is not None

    async def test_nor_the_owner_s(self, make_worker):
        hr = await make_worker(role="hr")
        somebody = await make_worker(role="worker")

        assert role_grant_refusal(hr, somebody, "super_admin") is not None

    async def test_the_programmer_is_no_exception_any_more(self, make_worker):
        # The owner's decision of 27.08.2026 let HR onboard whoever keeps the
        # system running. His word of 18.12.2026 («Ж-13», P-239) replaces it:
        # she gives plain posts only, `UPWARD_GRANTABLE_ROLES` is empty, and
        # an engineer who already signs in as himself is refused like anybody.
        hr = await make_worker(role="hr")
        engineer = await make_worker(role="worker", pin_code="1234", tg_chat_id="900001")

        assert role_grant_refusal(hr, engineer, "programmer") is not None
        assert (
            post_grant_refusal(hr, engineer, new_post=None, new_role="programmer")
            == PLAIN_POST_REFUSAL
        )

    async def test_but_not_onto_a_card_that_cannot_sign_in_as_itself(self, make_worker):
        # The hole the carve-out's three original arguments all missed. They
        # are about who holds the bundle AFTERWARDS; none of them noticed that
        # HR can create the card first. An account with no credential and no
        # chat is not a person yet — the only way in is the phone number on it,
        # and the person who typed that number in is the one making the grant.
        # She gave away authority she does not hold, one way, to herself.
        hr = await make_worker(role="hr")
        fresh = await make_worker(role="worker")

        refusal = role_grant_refusal(hr, fresh, "programmer")

        assert refusal is not None
        # Since «Ж-13» the exception this guarded is gone, so the ladder
        # answers before the sign-in precondition does; the precondition's
        # own sentence is still asserted for the office key's reach
        # (`test_office_posts.py`, SIGN_IN_FIRST_REFUSAL).
        assert "рівну вашій або вищу" in refusal

    async def test_nor_onto_one_that_has_a_password_but_no_telegram(self, make_worker):
        # Both halves are load-bearing, and the second is the one that actually
        # blocks the escalation: `get_current_user` refuses a password bundle
        # whose chat is unbound, so an account with a password and no Telegram
        # is still an account whose second factor is unclaimed — and the
        # binding link is minted from a payroll number HR can read.
        hr = await make_worker(role="hr")
        half = await make_worker(role="worker", pin_code="1234")

        refusal = role_grant_refusal(hr, half, "programmer")

        assert refusal is not None
        # The ladder's sentence since «Ж-13», for the reason given above.
        assert "рівну вашій або вищу" in refusal

    async def test_and_it_is_hers_alone(self, make_worker):
        # Named by code rather than derived from a rank comparison, so it
        # cannot spread: a foreman does not get the same door.
        foreman = await make_worker(role="sub_admin")
        engineer = await make_worker(role="worker", pin_code="1234", tg_chat_id="900001")

        assert role_grant_refusal(foreman, engineer, "programmer") is not None


class TestGivingItAndNotTakingItBack:
    ROUTE = "/api/v1/admin/worker/{id}/role"

    async def test_hr_cannot_make_somebody_the_programmer(
        self, client, db, make_worker, auth_cookie
    ):
        """Asserted the opposite from 27.08.2026 until «Ж-13» (P-239, 18.12):
        ASSIGN_ROLES left her bundle and the exception left the ladder."""
        hr = await make_worker(role="hr")
        # A credential as well as the chat, since 04.09.2026: the route refuses
        # an upward grant onto a card that cannot sign in as itself. `pin_code`
        # rather than a hash only because it is the cheaper of the two to mint
        # — what the check reads is «either».
        person = await make_worker(role="worker", tg_chat_id="900001", pin_code="1234")
        await db.commit()

        res = await client.put(
            self.ROUTE.format(id=person.id),
            json={"system_role": "programmer"},
            headers=auth_cookie(hr),
        )

        assert res.status_code == 403, res.text
        await db.refresh(person)
        assert person.system_role == "worker"

    async def test_but_not_a_card_she_has_just_minted(self, client, db, make_worker, auth_cookie):
        """The escalation the carve-out's own comment did not see (M2-19-1).

        HR creates a card, puts «Програміст» on it, and walks away from a rank-6
        account with no password and no chat. The only way into it is the phone
        number written on it, and she is the one who wrote it — so she signs in
        as the programmer, binds her own Telegram, and the one-way grant has
        come back to her with full authority attached. The window scheme D put
        on the first password bounds that to an hour; it does not close it,
        because she is the one who started the clock.
        """
        hr = await make_worker(role="hr")
        just_minted = await make_worker(role="worker")
        await db.commit()

        res = await client.put(
            self.ROUTE.format(id=just_minted.id),
            json={"system_role": "programmer"},
            headers=auth_cookie(hr),
        )

        assert res.status_code == 403, res.text
        await db.refresh(just_minted)
        assert just_minted.system_role == "worker"
        # And nothing was opened on the way out: the refusal happens before the
        # writer, so there is no hour standing on a card nobody promoted.
        assert just_minted.first_password_open_until is None

    async def test_and_then_cannot_take_it_back(self, client, db, make_worker, auth_cookie):
        # The whole safety of the carve-out is that it points one way. The
        # moment the bundle lands the person is rank 6, and the ladder refuses
        # her their role, their post, their card and their deletion.
        hr = await make_worker(role="hr")
        programmer = await make_worker(role="programmer")
        await db.commit()

        res = await client.put(
            self.ROUTE.format(id=programmer.id),
            json={"system_role": "worker"},
            headers=auth_cookie(hr),
        )

        assert res.status_code == 403
        await db.refresh(programmer)
        assert programmer.system_role == "programmer"

    async def test_she_cannot_promote_herself(self, client, db, make_worker, auth_cookie):
        hr = await make_worker(role="hr")
        await db.commit()

        res = await client.put(
            self.ROUTE.format(id=hr.id),
            json={"system_role": "programmer"},
            headers=auth_cookie(hr),
        )

        assert res.status_code == 403
        await db.refresh(hr)
        assert hr.system_role == "hr"

    async def test_a_foreman_cannot_reach_the_route_at_all(
        self, client, db, make_worker, auth_cookie
    ):
        # `assign_roles` was seeded to the bundles that held manage_system and
        # to HR, and to nobody else. Without it the request never reaches the
        # ladder.
        foreman = await make_worker(role="sub_admin")
        person = await make_worker(role="worker")
        await db.commit()

        res = await client.put(
            self.ROUTE.format(id=person.id),
            json={"system_role": "senior"},
            headers=auth_cookie(foreman),
        )

        assert res.status_code == 403


class TestTheDoorTheRaiseNeeded:
    async def test_assign_roles_is_held_by_exactly_three_bundles(self):
        holders = [
            code for code in BUILTIN_ROLES if Permission.ASSIGN_ROLES in permissions_for_role(code)
        ]

        # «Керівник зміни» joined on 07.10.2026 («Х-1», the director's set);
        # «hr» left on 18.12.2026 («Ж-13», migration f5a2c8e1d473).
        assert sorted(holders) == ["programmer", "shift_lead", "super_admin"]

    async def test_and_it_did_not_bring_manage_system_with_it(self):
        # The point of the split. MANAGE_SYSTEM was the audit log, the printer
        # registry and «скинути явку за день»; HR was refused all three on
        # 21.08.2026 and is refused them still — including after 24.09.2026,
        # when the journal and the printers each got a right of their own.
        assert Permission.MANAGE_SYSTEM not in permissions_for_role("hr")
        assert Permission.VIEW_ACTION_LOGS not in permissions_for_role("hr")
        assert Permission.MANAGE_PRINTERS not in permissions_for_role("hr")

    async def test_hr_no_longer_reads_the_list_of_bundles(
        self, client, db, make_worker, auth_cookie
    ):
        # GET /admin/roles moved to ASSIGN_ROLES on 27.08.2026 and HR read it
        # to fill her bundle Select. «Ж-13» took the right and the Select away
        # together: her card draws no bundle field, so nothing asks for this.
        hr = await make_worker(role="hr")
        await db.commit()

        res = await client.get("/api/v1/admin/roles", headers=auth_cookie(hr))

        assert res.status_code == 403

    async def test_a_foreman_still_cannot(self, client, db, make_worker, auth_cookie):
        foreman = await make_worker(role="sub_admin")
        await db.commit()

        res = await client.get("/api/v1/admin/roles", headers=auth_cookie(foreman))

        assert res.status_code == 403


class TestThePostStillGrantsWhatItAlwaysDid:
    async def test_programmer_post_base_grants_no_more_than_worker(self, db):
        """The one item of that plan that could not be built as written.

        «Посада programmer: default_role_code='programmer'» would have let a
        job title in a hiring form hand out delete_action_logs. Before D1 the
        post therefore defaulted to «Працівник»; since D1 it owns a hidden
        bundle like every post, and the promise moves with it: that bundle is
        a clone of «Працівник», not of the post's namesake. The «Програміст»
        BUNDLE is still granted from the dossier by a person, never by the
        dictionary.
        """
        from sqlalchemy import select

        from database.models import RolePermission, Specialization

        row = (
            await db.execute(select(Specialization).where(Specialization.code == "programmer"))
        ).scalar_one_or_none()

        # Skipped rather than failed where the dictionary row is absent: the
        # post is seeded by b4e9a1f2c703, and a database that predates it is a
        # database this assertion has nothing to say about.
        if row is None:
            pytest.skip("посада «programmer» ще не засіяна в цій базі")
        assert row.default_role_code == f"post_{row.id}"

        async def granted(code: str) -> set[str]:
            return set(
                (
                    await db.execute(
                        select(RolePermission.permission_code).where(
                            RolePermission.role_code == code
                        )
                    )
                )
                .scalars()
                .all()
            )

        assert await granted(row.default_role_code) == await granted("worker")
