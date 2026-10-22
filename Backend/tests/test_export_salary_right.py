"""Who may download the payroll workbook, and who may read the action journal.

Two gates the audit of 26.08.2026 tightened:

* **M-4** — «Зарплата» was gated on VIEW_ALL_LOGS, the least-gated export in
  its file: one notch below the attendance sheet beside it, and held by every
  foreman. So every foreman could download what every colleague earns.
  DOWNLOAD_EXCEL would not have fixed it — «Бригадир» holds that too — so the
  workbook got its own right, `export_salary`, granted to «Директор» and the
  HR manager. The right is an ordinary editable row in «Системні ролі»: the
  owner can hand it to a foreman without a deploy, which is exactly why these
  tests pin the DEFAULT and not a ceiling.

* **L-1** — the journal (`/action-logs`) was on VIEW_ALL_LOGS as well, and it
  carries temporary passwords, role changes, stealth reasons and edited
  contacts in plain text. It was MANAGE_SYSTEM from the audit until
  24.09.2026, and is its own right, VIEW_ACTION_LOGS, since («Р-16»): the
  group leader reads it without the settings, and every former holder was
  seeded the new right. It never moved back onto VIEW_ALL_LOGS.
"""

import pytest

pytestmark = pytest.mark.db


# --- the payroll workbook (M-4) ---------------------------------------------


async def test_a_foreman_is_refused_the_payroll_workbook(client, make_worker, auth_cookie):
    foreman = await make_worker(role="sub_admin")

    res = await client.get(
        "/api/v1/director/export/salary",
        params={"start_date": "2026-08-01", "end_date": "2026-08-31"},
        headers=auth_cookie(foreman),
    )

    assert res.status_code == 403, res.text


async def test_the_hr_manager_keeps_the_payroll_export(client, make_worker, auth_cookie):
    """Past the gate: an empty period answers 404/400, never 403 — the refusal
    this test guards against is about the person, not the period."""
    hr = await make_worker(role="hr")

    res = await client.get(
        "/api/v1/director/export/salary",
        params={"start_date": "2026-08-01", "end_date": "2026-08-31"},
        headers=auth_cookie(hr),
    )

    assert res.status_code != 403, res.text


async def test_the_run_history_sits_behind_the_same_right(client, make_worker, auth_cookie):
    """What the last workbook was priced with is payroll information too —
    the list must not be one gate looser than the workbook it describes."""
    foreman = await make_worker(role="sub_admin")
    hr = await make_worker(role="hr")

    refused = await client.get("/api/v1/director/salary/runs", headers=auth_cookie(foreman))
    allowed = await client.get("/api/v1/director/salary/runs", headers=auth_cookie(hr))

    assert refused.status_code == 403, refused.text
    assert allowed.status_code == 200, allowed.text
    assert allowed.json()["data"] == []


async def test_one_persons_pay_sheet_sits_behind_the_same_right(client, make_worker, auth_cookie):
    """«Ж-6», decision 4: one person's days and rates are the workbook's row
    taken apart — the same door, never one gate looser. Past the gate an empty
    period answers 404, never 403."""
    foreman = await make_worker(role="sub_admin")
    hr = await make_worker(role="hr")
    worker = await make_worker(role="worker")
    url = f"/api/v1/director/export/salary/worker/{worker.id}"
    params = {"start_date": "2019-08-01", "end_date": "2019-08-31"}

    refused = await client.get(url, params=params, headers=auth_cookie(foreman))
    allowed = await client.get(url, params=params, headers=auth_cookie(hr))

    assert refused.status_code == 403, refused.text
    assert allowed.status_code != 403, allowed.text


# --- the action journal (L-1) ------------------------------------------------


async def test_a_foreman_no_longer_reads_the_journal(client, make_worker, auth_cookie):
    """«Бригадир» holds VIEW_ALL_LOGS for the attendance calendar; the plant's
    security journal is a different document and asks for VIEW_ACTION_LOGS."""
    foreman = await make_worker(role="sub_admin")

    res = await client.get("/api/v1/director/action-logs", headers=auth_cookie(foreman))

    assert res.status_code == 403, res.text


async def test_neither_does_the_hr_manager(client, make_worker, auth_cookie):
    hr = await make_worker(role="hr")

    res = await client.get("/api/v1/director/action-logs", headers=auth_cookie(hr))

    assert res.status_code == 403, res.text


async def test_the_shift_lead_reads_it_since_it_has_a_right_of_its_own(
    client, make_worker, auth_cookie
):
    """«Р-16», 24.09.2026. «Керівник зміни» never held MANAGE_SYSTEM, so the
    journal was shut to him; the split gave the three rank-5+ builtins the new
    right by the batch's own rule, and this is the one reader it adds among
    them. Not a foreman: that key is VIEW_ALL_LOGS, pinned above."""
    lead = await make_worker(role="shift_lead")

    res = await client.get("/api/v1/director/action-logs", headers=auth_cookie(lead))

    assert res.status_code == 200, res.text


async def test_the_owner_still_reads_it(client, make_worker, auth_cookie):
    boss = await make_worker(role="super_admin")

    res = await client.get("/api/v1/director/action-logs", headers=auth_cookie(boss))

    assert res.status_code == 200, res.text
