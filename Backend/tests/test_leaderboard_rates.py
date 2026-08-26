"""Who gets to see what a person is paid.

`/admin/leaderboard` is the roster every management screen is built from, and
it is gated on VIEW_ALL_LOGS — which the HR manager holds, because the
attendance calendar is built on the same list. It also carried `hourly_rate`
and the three piece rates, to everybody holding that right.

No screen drew them below director level, so nothing looked wrong. But a field
nobody draws is still a field in the browser: open the network tab, and there
is the payroll. The fix is that the four keys are ABSENT rather than zeroed —
a zero would be rendered as a rate, and «0 грн/год» is a worse answer than no
answer at all.
"""

import pytest

pytestmark = pytest.mark.db

RATE_FIELDS = ("hourly_rate", "rate_solder", "rate_weld", "rate_assemble")


async def test_hr_reads_the_roster_and_none_of_the_pay(client, make_worker, auth_cookie):
    hr = await make_worker(role="hr")
    await make_worker(role="worker", full_name="Оплачений Олег", hourly_rate=120)

    res = await client.get("/api/v1/admin/leaderboard", headers=auth_cookie(hr))

    assert res.status_code == 200
    rows = res.json()["data"]
    assert any(r["full_name"] == "Оплачений Олег" for r in rows), "штат вона бачить"
    for row in rows:
        for field in RATE_FIELDS:
            assert field not in row, f"{field} не має покидати сервер для HR"


async def test_a_director_still_gets_every_rate(client, make_worker, auth_cookie):
    boss = await make_worker(role="super_admin")
    await make_worker(role="worker", full_name="Оплачений Олег", hourly_rate=120)

    res = await client.get("/api/v1/admin/leaderboard", headers=auth_cookie(boss))

    assert res.status_code == 200
    paid = next(r for r in res.json()["data"] if r["full_name"] == "Оплачений Олег")
    assert paid["hourly_rate"] == 120
    for field in RATE_FIELDS:
        assert field in paid


async def test_management_below_full_authority_is_below_the_line_too(
    client, make_worker, auth_cookie
):
    # Rank 2: management, holds VIEW_ALL_LOGS, is not full authority. The rule
    # is the rank ladder, not a list of role codes -- which is why this test
    # survived «Керівник зміни» being retired by simply changing which bundle
    # stands in the same place on it.
    supervisor = await make_worker(role="hr")
    await make_worker(role="worker", hourly_rate=120)

    res = await client.get("/api/v1/admin/leaderboard", headers=auth_cookie(supervisor))

    assert res.status_code == 200
    for row in res.json()["data"]:
        assert "hourly_rate" not in row
