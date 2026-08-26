"""Who gets to see what a person is paid, and who ordered them hidden.

`/admin/leaderboard` is the roster every management screen is built from, and
it is gated on VIEW_ALL_LOGS — which «Бригадир» and the HR manager both hold,
because the attendance calendar is built on the same list.

It carried two things it should not have. The **pay rates** went first, in two
steps. Below director level they stopped shipping when the audit found that a
field no screen draws is still a field in the browser — open the network tab
and there is the payroll. Then on 26.08.2026 they stopped shipping to anyone
(finding M-6): nothing read them. Payroll prices posts, not people, and the
only live `hourly_rate` in the plant was a monthly salary typed into an hourly
field. The columns stay in the database, unread, so a piece-rate feature can be
designed rather than inherited.

The **stealth paperwork** was found the same way by the full-site audit of
26.08.2026 (finding H-3) and is worse in kind: `stealth_reason` is free text
somebody in management typed about a named employee, and `stealth_set_by_id`
names who typed it. Every foreman was reading management's private notes about
their colleagues and about themselves.

The four stealth **flags** deliberately stay. `HRTab.tsx` filters its calendar
on `is_hidden`, so taking it away would put a deliberately hidden person back
on her screen — and a boolean saying somebody is hidden is not the disclosure
that the reason, the author and the deadline are.

In both cases the keys are ABSENT rather than zeroed or nulled: a zero is a
rate the frontend would draw, and a null reason reads as «hidden, with no
paperwork», which is a real state the dossier tells apart.
"""

import pytest

pytestmark = pytest.mark.db

RATE_FIELDS = ("hourly_rate", "rate_solder", "rate_weld", "rate_assemble")
# The paperwork: why, who, when, until when.
STEALTH_PAPERS = ("stealth_reason", "stealth_set_by_id", "stealth_set_at", "stealth_until")
# The flags every roster below full authority still renders from.
STEALTH_FLAGS = (
    "is_hidden",
    "is_hidden_from_status",
    "show_in_status_when_hidden",
    "is_hidden_from_rating",
)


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


async def test_not_even_a_director_is_sent_a_rate(client, make_worker, auth_cookie):
    """M-6: the last reader of these four columns was a form that wrote them
    back unchanged. The value is still in the row — it just stops here."""
    boss = await make_worker(role="super_admin")
    await make_worker(role="worker", full_name="Оплачений Олег", hourly_rate=120)

    res = await client.get("/api/v1/admin/leaderboard", headers=auth_cookie(boss))

    assert res.status_code == 200
    paid = next(r for r in res.json()["data"] if r["full_name"] == "Оплачений Олег")
    for field in RATE_FIELDS:
        assert field not in paid, f"{field} більше не покидає сервер узагалі"


async def test_management_below_full_authority_is_below_the_line_too(
    client, make_worker, auth_cookie
):
    # Rank 2: management, holds VIEW_ALL_LOGS, is not full authority. Kept
    # after M-6 took the rates off the payload for everyone: this is the row
    # that used to be one accidental `if` away from carrying them, and it is
    # the one a future "let management see the pay" change would touch first.
    supervisor = await make_worker(role="hr")
    await make_worker(role="worker", hourly_rate=120)

    res = await client.get("/api/v1/admin/leaderboard", headers=auth_cookie(supervisor))

    assert res.status_code == 200
    for row in res.json()["data"]:
        assert "hourly_rate" not in row


# --- the stealth paperwork (audit H-3) -------------------------------------


async def test_a_foreman_does_not_read_why_somebody_was_hidden(client, make_worker, auth_cookie):
    """«Бригадир» holds VIEW_ALL_LOGS, so this whole roster reaches him. The
    reason and its author must not."""
    foreman = await make_worker(role="sub_admin")
    await make_worker(
        role="worker",
        full_name="Прихований Павло",
        is_hidden=True,
        stealth_reason="Конфлікт з бригадою",
    )

    res = await client.get("/api/v1/admin/leaderboard", headers=auth_cookie(foreman))

    assert res.status_code == 200
    rows = res.json()["data"]
    hidden = next(r for r in rows if r["full_name"] == "Прихований Павло")
    for field in STEALTH_PAPERS:
        assert field not in hidden, f"{field} не має покидати сервер для бригадира"
    # Nowhere in the payload, not merely absent from the one row that has one.
    assert not any(field in row for row in rows for field in STEALTH_PAPERS)


async def test_the_hr_calendar_still_learns_who_is_hidden(client, make_worker, auth_cookie):
    """The flag stays, and it has to: HRTab filters the calendar on `is_hidden`,
    so gating it would put a deliberately hidden person back on her screen."""
    hr = await make_worker(role="hr")
    await make_worker(
        role="worker", full_name="Прихований Павло", is_hidden=True, stealth_reason="причина"
    )

    res = await client.get("/api/v1/admin/leaderboard", headers=auth_cookie(hr))

    assert res.status_code == 200
    hidden = next(r for r in res.json()["data"] if r["full_name"] == "Прихований Павло")
    assert hidden["is_hidden"] is True
    for field in STEALTH_FLAGS:
        assert field in hidden
    for field in STEALTH_PAPERS:
        assert field not in hidden


async def test_a_director_still_reads_the_whole_file(client, make_worker, auth_cookie):
    boss = await make_worker(role="super_admin")
    await make_worker(
        role="worker",
        full_name="Прихований Павло",
        is_hidden=True,
        stealth_reason="Конфлікт з бригадою",
    )

    res = await client.get("/api/v1/admin/leaderboard", headers=auth_cookie(boss))

    assert res.status_code == 200
    hidden = next(r for r in res.json()["data"] if r["full_name"] == "Прихований Павло")
    assert hidden["stealth_reason"] == "Конфлікт з бригадою"
    for field in STEALTH_PAPERS + STEALTH_FLAGS:
        assert field in hidden
