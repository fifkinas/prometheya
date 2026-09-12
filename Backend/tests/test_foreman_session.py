"""What `/foreman/check-session` tells a phone about itself.

Every field here exists because a screen used to work the answer out from a
role code, and two screens then disagreed about the same person. `print_for`
was the first of them («Л-1»); `may_end_trial` is the second.

«К-N16b», owner 12.09.2026: «бригадир и выше» may press the tablet's
«Не пройшов стажування». The rank rule lives in
`trainee_promotions.may_end_a_trial`, so the tablet door (SUBMIT_REPORTS) and
the office door (REGISTER_WORKERS) cannot disagree about it. What is pinned here is that the phone is TOLD that rule
rather than guessing it: a button drawn from a guess is a button that answers
403 in somebody's hand, in front of a trainee, on the shop floor.
"""

import pytest

pytestmark = pytest.mark.db

SESSION = "/api/v1/foreman/check-session"


async def session_of(client, auth_cookie, worker) -> dict:
    res = await client.get(SESSION, headers=auth_cookie(worker))
    assert res.status_code == 200, res.text
    return res.json()


async def test_a_foreman_is_told_he_may_end_a_trial(client, make_worker, auth_cookie):
    foreman = await make_worker("sub_admin")

    assert (await session_of(client, auth_cookie, foreman))["may_end_trial"] is True


async def test_a_senior_is_told_he_may_not(client, make_worker, auth_cookie):
    # Rank 1, and the reversal the owner asked for on 12.09.2026: the senior
    # keeps the promoting half of the tablet's question and loses the other.
    # He is the reason the field exists — his screen must offer «Пізніше»
    # instead of a button the service would refuse.
    senior = await make_worker("senior")

    assert (await session_of(client, auth_cookie, senior))["may_end_trial"] is False


async def test_a_shift_lead_stands_above_the_line(client, make_worker, auth_cookie):
    # «бригадир и выше» — the rule is a floor, not an equality, and everybody
    # above the foreman answers the question too.
    lead = await make_worker("shift_lead")

    assert (await session_of(client, auth_cookie, lead))["may_end_trial"] is True
