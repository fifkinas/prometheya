"""
Universal visibility and the three-level stealth switch.

The old roster hardcoded an exclusion for management roles, so a group leader
could not mark a director present at all. Now everyone is visible to everyone,
and hiding a person is an explicit per-person decision made in the director
panel. The levels climb with how much they hide:

- level 1 (`is_hidden_from_status`) -- hidden only from the board named
  «Статуси бригадирів»; still in rosters, reports and exports;
- level 2 (`is_hidden` + `show_in_status_when_hidden`) -- hidden everywhere
  level 3 hides, with one carve-out: still visible on «Статуси бригадирів».
  Their shift's crew marks export normally; their own surname never does;
- level 3 (`is_hidden`) -- hidden everywhere and unmarkable.

Levels 2 and 3 traded numbers in batch 10 on the owner's instruction, so that
a bigger number means more hidden. No column moved: a level is a name for a
combination of flags and was never stored.

Management roles get no auto-created 'present 9h' row when a shift opens
(owner decision): they appear on «Явка» only when someone deliberately marks
them, or via their own submit-generated auto row.

The stealth levels decide who is REMOVED from «Статуси бригадирів». Who is on
it in the first place is the other half of the same question, and it is asked
by capability since 03.09.2026: whoever may hand a shift in (SUBMIT_REPORTS),
plus the four legacy management job titles no bundle grants. The tests for that
audience live here beside the levels, because a person missing from the board
looks identical whichever of the two answers it.
"""

import pytest
from sqlalchemy import select

from core.permissions import Permission
from core.role_registry import BUILTIN_ROLES, refresh_roles
from core.timeutils import now_kyiv, today_kyiv
from database.models import Attendance, Role, RolePermission, Shift, WorkLog

pytestmark = pytest.mark.asyncio


async def _roster_ids(client, headers) -> set[int]:
    response = await client.get("/api/v1/foreman/workers", headers=headers)
    assert response.status_code == 200, response.text
    return {w["id"] for w in response.json()}


async def _status_board_ids(client, headers) -> set[int]:
    """Whom «Статуси бригадирів» lists — the ids, which is all this file reads."""
    response = await client.get("/api/v1/director/shifts/live", headers=headers)
    assert response.status_code == 200, response.text
    return {row["foreman_id"] for row in response.json()["data"]}


async def _post_bundle(db, code: str = "post_999", permissions=None) -> str:
    """A post's own bundle, the shape «Довідник посад» creates: `post_{id}`,
    flagged is_post_base, carrying whatever rights the post was given.

    Written straight into the tables and pushed into the registry, the same
    shortcut test_role_registry.py takes: the machinery that seeds these is
    tested in test_post_rights.py, and all that matters here is that the code
    sitting in `workers.system_role` is one nobody could have hardcoded.
    """
    db.add(
        Role(
            code=code,
            label_uk="Старший зварник",
            rank=3,
            display_order=90,
            is_builtin=False,
            is_management=False,
            long_session=True,
            is_post_base=True,
        )
    )
    for permission in permissions or BUILTIN_ROLES["sub_admin"].permissions:
        db.add(RolePermission(role_code=code, permission_code=permission.value))
    await db.flush()
    await refresh_roles(db)
    return code


def _capture_shift_notice(monkeypatch) -> list[str]:
    """Collects the names the shift-submitted notice would have gone out to.

    The notice is queued as a background task, which httpx runs before the
    response is handed back, so the list is filled by the time the POST returns.
    """
    import services.foreman_service as foreman_service

    told: list[str] = []

    async def record(_foreman_name, _shift_id, _submitted_at, other_admins):
        told.extend(admin.full_name for admin in other_admins)

    monkeypatch.setattr(foreman_service, "notify_admins_about_shift", record)
    return told


async def test_management_is_visible_in_a_foremans_roster(client, make_worker, auth_cookie):
    """The hardcoded management exclusion is gone: a director can be marked."""
    foreman = await make_worker("sub_admin")
    director = await make_worker("super_admin", full_name="Директор Видимий")
    hr = await make_worker("hr")

    ids = await _roster_ids(client, auth_cookie(foreman))

    assert director.id in ids, "the director is still excluded from the roster"
    assert hr.id in ids


async def test_full_stealth_removes_the_worker_from_rosters(client, make_worker, auth_cookie):
    """Level 3 is the old is_hidden: out of every list, nobody can mark them."""
    foreman = await make_worker("sub_admin")
    ghost = await make_worker("super_admin", is_hidden=True)
    visible = await make_worker("worker")

    ids = await _roster_ids(client, auth_cookie(foreman))

    assert ghost.id not in ids, "a fully hidden worker leaked into the roster"
    assert visible.id in ids


async def test_level_one_stealth_hides_only_from_the_status_board(client, make_worker, auth_cookie):
    """
    Level 1 removes the person from «Статуси бригадирів» and nothing else:
    they stay in rosters, so their day can still be marked by anyone.
    """
    director = await make_worker("super_admin")
    foreman = await make_worker("sub_admin")
    shy_foreman = await make_worker("sub_admin", is_hidden_from_status=True)

    # Still in a colleague's roster...
    ids = await _roster_ids(client, auth_cookie(foreman))
    assert shy_foreman.id in ids, "level-1 stealth must not touch rosters"

    # ...but gone from the live status board.
    board_ids = await _status_board_ids(client, auth_cookie(director))

    assert shy_foreman.id not in board_ids, "level-1 stealth leaked onto the status board"
    assert foreman.id in board_ids


async def test_a_director_persists_both_stealth_levels(db, client, make_worker, auth_cookie):
    """
    Stealth used to sit inside the super_admin-only branch, so a director's
    toggle was silently dropped -- the switch looked flipped and did nothing.
    """
    director = await make_worker("super_admin")
    worker = await make_worker("worker")

    response = await client.put(
        f"/api/v1/admin/worker/{worker.id}/specialization",
        headers=auth_cookie(director),
        json={
            "specialization": "solderer",
            "is_hidden_from_status": True,
            "stealth_reason": "Перевірка",
        },
    )
    assert response.status_code == 200, response.text
    await db.refresh(worker)
    assert worker.is_hidden_from_status is True
    assert worker.is_hidden is False, "level 1 must not switch level 3 on"

    response = await client.put(
        f"/api/v1/admin/worker/{worker.id}/specialization",
        headers=auth_cookie(director),
        json={"specialization": "solderer", "is_hidden": True, "is_hidden_from_status": False},
    )
    assert response.status_code == 200, response.text
    await db.refresh(worker)
    assert worker.is_hidden is True
    assert worker.is_hidden_from_status is False


async def test_a_foreman_cannot_touch_stealth(db, client, make_worker, auth_cookie):
    """A sub_admin may edit a worker's post, but hiding people is not his call."""
    foreman = await make_worker("sub_admin")
    worker = await make_worker("worker")

    response = await client.put(
        f"/api/v1/admin/worker/{worker.id}/specialization",
        headers=auth_cookie(foreman),
        json={"specialization": "solderer", "is_hidden": True},
    )

    assert response.status_code == 403, response.text
    # The refusal names the bundle, and since «Ж-1b» (05.09.2026) the bundle is
    # called «Директор» — the same code, the same rank, the same break-glass
    # protection, under the word the owner reads at the head of the org chart.
    assert "«Директор»" in response.json()["detail"]
    await db.refresh(worker)
    assert worker.is_hidden is False, "the refused write still landed"


async def test_an_omitted_stealth_field_is_left_alone(db, client, make_worker, auth_cookie):
    """
    The old payload model defaulted the flag to False, so ANY partial profile
    edit silently un-hid the worker. None now means "not in this payload".
    """
    director = await make_worker("super_admin")
    ghost = await make_worker("worker", is_hidden=True)

    response = await client.put(
        f"/api/v1/admin/worker/{ghost.id}/specialization",
        headers=auth_cookie(director),
        json={"specialization": "welder"},
    )

    assert response.status_code == 200, response.text
    await db.refresh(ghost)
    assert ghost.is_hidden is True, "a rates/post-only edit un-hid the worker again"


async def test_stealth_two_stays_on_the_status_board_but_out_of_rosters(
    client, make_worker, auth_cookie
):
    """Level 2 is level 3 with one carve-out: every roster keeps hiding the
    person, but «Статуси бригадирів» still shows them."""
    director = await make_worker("super_admin")
    foreman = await make_worker("sub_admin")
    covert = await make_worker("sub_admin", is_hidden=True, show_in_status_when_hidden=True)

    ids = await _roster_ids(client, auth_cookie(foreman))
    assert covert.id not in ids, "level-2 stealth leaked into a roster"

    board_ids = await _status_board_ids(client, auth_cookie(director))
    assert covert.id in board_ids, "level-2 stealth vanished from the one board it belongs on"
    assert foreman.id in board_ids


# --------------------------------------------------------------------------
# Who «Статуси бригадирів» is about at all
# --------------------------------------------------------------------------


async def test_a_post_bundle_that_may_submit_is_on_the_status_board(
    db, client, make_worker, auth_cookie
):
    """The board's audience used to be a hand-written
    `system_role IN ('sub_admin', 'super_admin')`, written before posts became
    data. Post assignment then started repointing `system_role` at `post_{id}`
    bundles, and a senior welder with tablet rights fell off
    «Статуси бригадирів» while her shifts kept arriving — the one screen that
    would have shown they had not (the Ulinets bug, 03.09.2026).

    Nothing about her rights changed, so nothing but the question the query asks
    can put her back: whoever may SUBMIT a shift belongs on the board of who
    has submitted one.
    """
    director = await make_worker("super_admin")
    code = await _post_bundle(db)
    ulinets = await make_worker(code, full_name="Улінець Тестова")

    board_ids = await _status_board_ids(client, auth_cookie(director))

    assert ulinets.id in board_ids, (
        "a bundle the posts dictionary invented is invisible to the board again"
    )


async def test_a_post_bundle_without_the_right_stays_off_the_board(
    db, client, make_worker, auth_cookie
):
    """`post_` is a naming convention, not an admission ticket. A post whose
    base rights stop at printing labels has no shift to hand in, and a row for
    its holder would read «Не починав» every day forever."""
    director = await make_worker("super_admin")
    code = await _post_bundle(db, permissions=(Permission.PRINT_LABELS,))
    packer = await make_worker(code, full_name="Пакувальник Тестовий")

    board_ids = await _status_board_ids(client, auth_cookie(director))

    assert packer.id not in board_ids


async def test_a_senior_is_on_the_status_board(client, make_worker, auth_cookie):
    """«Старший зварник» is a foreman of one trade: he marks it and closes its
    shift, which is what SUBMIT_REPORTS says and what the board asks about. The
    owner confirmed on 03.09.2026 that this is the point, here and on the /tv
    copy of the same list."""
    director = await make_worker("super_admin")
    senior = await make_worker("senior", full_name="Старший Зварник")
    plain = await make_worker("worker")

    board_ids = await _status_board_ids(client, auth_cookie(director))

    assert senior.id in board_ids, "a senior may submit a shift and is not on the board of them"
    assert plain.id not in board_ids, "the board is not a roster"


async def test_hr_is_not_on_the_status_board(client, make_worker, auth_cookie):
    """Being management is not the question. «HR-Менеджер» is management by
    every other measure in the system and holds no SUBMIT_REPORTS, so she has
    no shift for anyone to be waiting on."""
    director = await make_worker("super_admin")
    hr = await make_worker("hr")

    board_ids = await _status_board_ids(client, auth_cookie(director))

    assert hr.id not in board_ids


async def test_a_personal_grant_puts_someone_on_the_board(client, make_worker, auth_cookie):
    """The per-person overlays decide rights everywhere else (permissions_for),
    and the board now reads the same rule in SQL: a solderer handed the right
    by hand is a person whose statement management is waiting for."""
    director = await make_worker("super_admin")
    stand_in = await make_worker(
        "worker",
        full_name="Заміна Тестова",
        granted_permissions=[Permission.SUBMIT_REPORTS.value],
    )

    board_ids = await _status_board_ids(client, auth_cookie(director))

    assert stand_in.id in board_ids, "a granted right did not reach the board"


async def test_a_personal_revocation_takes_a_foreman_off_the_board(
    client, make_worker, auth_cookie
):
    """The direction a list of bundle codes cannot express at all: the right
    taken back from ONE foreman leaves «Бригадир» on his card, and leaves the
    board nothing to wait for."""
    director = await make_worker("super_admin")
    stood_down = await make_worker(
        "sub_admin",
        full_name="Відсторонений Бригадир",
        revoked_permissions=[Permission.SUBMIT_REPORTS.value],
    )
    keeps_it = await make_worker("sub_admin")

    board_ids = await _status_board_ids(client, auth_cookie(director))

    assert stood_down.id not in board_ids, "a revoked right still put him on the board"
    assert keeps_it.id in board_ids, "the revocation reached the wrong people"


async def test_the_two_top_job_titles_are_on_the_board_through_their_bundle(
    client, make_worker, auth_cookie
):
    """The audience is SUBMIT_REPORTS, and now it is that alone.

    A second OR arm used to sit beside it, matching the strings «director» and
    «shift_supervisor» in the POST column, because those two job titles
    predated «Довідник посад» and their holders belonged on this board with no
    bundle saying so. «Ж-1b» (05.09.2026) gave both a dictionary row and a real
    `post_{id}` bundle cut from «Директор» and «Керівник зміни», so the right
    the person actually holds answers the question the string was standing in
    for — and the arm went, along with the last place in the codebase where
    authority was read out of free text.

    Both directions are asserted, because dropping the arm changes one of them:
    a person on the «Працівник» bundle whose post string still reads
    'shift_supervisor' is off this board now, and rightly — «Працівник» grants
    no SUBMIT_REPORTS, so there is no shift of his for anybody to wait on."""
    director = await make_worker("super_admin", specialization="director")
    shift_lead = await make_worker("shift_lead", specialization="shift_supervisor")
    post_string_only = await make_worker("worker", specialization="shift_supervisor")

    board_ids = await _status_board_ids(client, auth_cookie(director))

    assert director.id in board_ids, "the holder of the post «Директор» fell off the board"
    assert shift_lead.id in board_ids, "the holder of the post «Керівник зміни» fell off the board"
    assert post_string_only.id not in board_ids, "a job title alone still put him on the board"


async def test_an_archived_foreman_is_off_the_board(client, make_worker, auth_cookie):
    """Unlike the stealth flags there is no carve-out here: a foreman who no
    longer works at the plant has no shift to be in the middle of, and his
    permanent «Не починав» is a question somebody would eventually ask."""
    director = await make_worker("super_admin")
    leaver = await make_worker("sub_admin", archived_at=now_kyiv())
    working = await make_worker("sub_admin")

    board_ids = await _status_board_ids(client, auth_cookie(director))

    assert leaver.id not in board_ids, "a person who left is still on the board"
    assert working.id in board_ids


async def test_a_hidden_foremans_auto_self_row_is_suppressed(db, client, make_worker, auth_cookie):
    """The auto-self row was the one path that put a fully hidden foreman's
    surname into «Явка» — nobody can mark him, but his own submit could."""
    ghost_foreman = await make_worker("sub_admin", is_hidden=True)

    submit = await client.post(
        "/api/v1/foreman/sync-shift",
        headers=auth_cookie(ghost_foreman),
        json={
            "shift_date": today_kyiv().isoformat(),
            "foreman_code": "ignored",
            "attendances": [],
            "work_logs": [],
        },
    )
    assert submit.status_code == 200, submit.text

    res = await db.execute(select(Attendance).where(Attendance.worker_id == ghost_foreman.id))
    assert res.scalars().all() == [], "a hidden foreman's submit leaked his auto-self row"


async def test_stealth_two_crew_exports_without_the_foremans_surname(
    db, client, make_worker, auth_cookie
):
    """The shift DATA belongs to the plant, the surname belongs to the secret:
    a stealth-2 foreman's marks of his crew reach the export, he does not."""
    from services.admin_service import get_daily_shift_data

    covert = await make_worker(
        "sub_admin",
        full_name="Таємний Бригадир",
        is_hidden=True,
        show_in_status_when_hidden=True,
    )
    worker = await make_worker("worker", full_name="Видимий Робітник")

    submit = await client.post(
        "/api/v1/foreman/sync-shift",
        headers=auth_cookie(covert),
        json={
            "shift_date": today_kyiv().isoformat(),
            "foreman_code": "ignored",
            "attendances": [
                {"worker_id": worker.id, "is_present": True, "hours": 8, "minutes": 30}
            ],
            "work_logs": [],
        },
    )
    assert submit.status_code == 200, submit.text

    attendance_rows, _logs = await get_daily_shift_data(db, today_kyiv())
    names = [r["Працівник"] for r in attendance_rows]
    assert "Видимий Робітник" in names, "the stealth foreman's crew mark fell out of the export"
    assert "Таємний Бригадир" not in names, "the stealth-2 foreman's own surname leaked"


async def test_stealth_two_flags_persist_and_switching_back_clears(
    db, client, make_worker, auth_cookie
):
    """The dossier writes level 2 as two flags; climbing to plain level 3 must
    clear the carve-out, not leave a phantom board entry."""
    director = await make_worker("super_admin")
    worker = await make_worker("worker")

    response = await client.put(
        f"/api/v1/admin/worker/{worker.id}/specialization",
        headers=auth_cookie(director),
        json={
            "specialization": "solderer",
            "is_hidden": True,
            "show_in_status_when_hidden": True,
            "stealth_reason": "Перевірка",
        },
    )
    assert response.status_code == 200, response.text
    await db.refresh(worker)
    assert worker.is_hidden is True
    assert worker.show_in_status_when_hidden is True

    response = await client.put(
        f"/api/v1/admin/worker/{worker.id}/specialization",
        headers=auth_cookie(director),
        json={"specialization": "solderer", "is_hidden": True, "show_in_status_when_hidden": False},
    )
    assert response.status_code == 200, response.text
    await db.refresh(worker)
    assert worker.is_hidden is True, "moving up to level 3 must not un-hide"
    assert worker.show_in_status_when_hidden is False


async def test_a_stealth_foreman_is_not_told_that_a_report_was_submitted(
    client, make_worker, auth_cookie, monkeypatch
):
    """The dossier lists «розсилки» among what stealth hides, and this was the
    broadcast that ignored it: the recipient query filtered by role and Telegram
    link only, so a hidden foreman's phone buzzed every time somebody else
    saved a report."""
    told = _capture_shift_notice(monkeypatch)

    submitter = await make_worker("sub_admin", full_name="Бригадир Зміни")
    await make_worker("sub_admin", full_name="Видимий Бригадир")
    await make_worker("sub_admin", full_name="Прихований Бригадир", is_hidden=True)

    response = await client.post(
        "/api/v1/foreman/sync-shift",
        headers=auth_cookie(submitter),
        json={
            "shift_date": today_kyiv().isoformat(),
            "foreman_code": "ignored",
            "attendances": [],
            "work_logs": [],
        },
    )
    assert response.status_code == 200, response.text

    assert "Видимий Бригадир" in told, "the notice stopped reaching visible management"
    assert "Прихований Бригадир" not in told, "the stealth foreman was notified anyway"
    assert "Бригадир Зміни" not in told, "the submitter notified himself"


async def test_the_same_silence_holds_when_a_shift_is_closed(
    client, make_worker, make_shift, auth_cookie, monkeypatch
):
    """That recipient list is built by two separate queries: «Зберегти» goes
    through sync-shift, «Закрити зміну» through its own copy — and a fix to one
    of them leaves the other one leaking."""
    told = _capture_shift_notice(monkeypatch)

    submitter = await make_worker("sub_admin", full_name="Бригадир Закриття")
    await make_worker("sub_admin", full_name="Видимий Наглядач")
    await make_worker("sub_admin", full_name="Прихований Наглядач", is_hidden=True)
    shift = await make_shift(submitter)

    response = await client.post(
        f"/api/v1/foreman/shift/{shift.id}/close", headers=auth_cookie(submitter)
    )
    assert response.status_code == 200, response.text

    assert "Видимий Наглядач" in told, "the notice stopped reaching visible management"
    assert "Прихований Наглядач" not in told, "the stealth foreman was notified anyway"


async def test_a_hidden_worker_cannot_be_marked_by_editing_the_url(
    db, client, make_worker, auth_cookie
):
    """
    The roster is filtered, the write routes were not: `worker_id` came
    straight from the URL and was never checked against the list, so the
    stealth switch undid itself for anyone willing to type an id.
    """
    foreman = await make_worker("sub_admin")
    ghost = await make_worker("worker", is_hidden=True)

    state = await client.get("/api/v1/foreman/shift/current", headers=auth_cookie(foreman))
    shift_id = state.json()["shift_id"]

    marked = await client.put(
        f"/api/v1/foreman/shift/{shift_id}/attendance/{ghost.id}",
        headers=auth_cookie(foreman),
        json={"is_present": True, "hours": 9, "minutes": 0},
    )
    assert marked.status_code == 403, marked.text
    assert "немає у вашому списку" in marked.json()["detail"]

    res = await db.execute(select(Attendance).where(Attendance.worker_id == ghost.id))
    assert res.scalars().all() == [], "the refused mark still landed"


async def test_output_cannot_be_logged_against_a_hidden_worker(client, make_worker, auth_cookie):
    """Same hole on the output route — and this one reaches payroll."""
    foreman = await make_worker("sub_admin")
    ghost = await make_worker("worker", is_hidden=True)

    state = await client.get("/api/v1/foreman/shift/current", headers=auth_cookie(foreman))
    shift_id = state.json()["shift_id"]

    logged = await client.post(
        f"/api/v1/foreman/shift/{shift_id}/log",
        headers=auth_cookie(foreman),
        json={
            "worker_id": ghost.id,
            "battery_name": "6СТ-190",
            "task_type": "Паяння",
            "amount": 10,
        },
    )
    assert logged.status_code == 403, logged.text


async def test_an_offline_replay_cannot_mark_people_off_the_roster(
    db, client, make_worker, auth_cookie
):
    """The third door into «Явка», and the one that had no guard on it at all.

    The two live routes above check the roster; POST /sync-shift took the
    payload's ids and upserted them, so the stealth switch and the archive
    undid themselves for anyone willing to edit a queued request body. Dropped
    rather than refused, because this endpoint is the offline queue: one stale
    id must not fail a whole shift's replay.
    """
    foreman = await make_worker("sub_admin")
    real = await make_worker("worker", full_name="Справжній Робітник")
    ghost = await make_worker("worker", is_hidden=True, full_name="Прихований Робітник")
    gone = await make_worker("worker", archived_at=now_kyiv(), full_name="Звільнений Робітник")

    replay = await client.post(
        "/api/v1/foreman/sync-shift",
        headers=auth_cookie(foreman),
        json={
            "shift_date": today_kyiv().isoformat(),
            "foreman_code": "ignored",
            "attendances": [
                {"worker_id": real.id, "is_present": True, "hours": 8, "minutes": 30},
                {"worker_id": ghost.id, "is_present": True, "hours": 9, "minutes": 0},
                {"worker_id": gone.id, "is_present": True, "hours": 9, "minutes": 0},
            ],
            "work_logs": [],
        },
    )
    assert replay.status_code == 200, replay.text

    marked = {
        row.worker_id: row
        for row in (await db.execute(select(Attendance))).scalars().all()
        if row.worker_id in (real.id, ghost.id, gone.id)
    }
    assert ghost.id not in marked, "a replay marked a hidden worker"
    assert gone.id not in marked, "a replay marked somebody who no longer works here"
    # The legitimate mark in the same payload is untouched -- a shift's replay
    # must not be lost over the ids it had no business carrying.
    assert real.id in marked, "the honest mark was dropped along with the forged ones"
    assert (marked[real.id].hours, marked[real.id].minutes) == (8, 30)

    shift_row = (await db.execute(select(Shift).where(Shift.foreman_id == foreman.id))).scalar_one()
    assert shift_row.status == "closed", "the shift itself must still have been handed in"


async def test_an_offline_replay_cannot_credit_output_to_people_off_the_roster(
    db, client, make_worker, auth_cookie
):
    """The same hole as above, one step further into payroll.

    `POST /shift/{id}/log` gates its `worker_id` through the roster; the replay
    path wrote whatever the payload said. Output is what «Виробіток» counts and
    what the warehouse is charged for, so an unguarded id credits production to
    somebody the foreman may not even mark. Dropped, not refused, for the same
    reason the attendance half is.
    """
    foreman = await make_worker("sub_admin")
    real = await make_worker("worker", full_name="Справжній Пакувальник")
    ghost = await make_worker("worker", is_hidden=True, full_name="Прихований Пакувальник")

    def made(worker_id: int, amount: int) -> dict:
        return {
            "worker_id": worker_id,
            "battery_name": "PRO-2S4P",
            "task_type": "Паяння",
            "amount": amount,
            "time_period": "MORNING",
        }

    replay = await client.post(
        "/api/v1/foreman/sync-shift",
        headers=auth_cookie(foreman),
        json={
            "shift_date": today_kyiv().isoformat(),
            "foreman_code": "ignored",
            "attendances": [{"worker_id": real.id, "is_present": True, "hours": 8, "minutes": 0}],
            "work_logs": [made(real.id, 40), made(ghost.id, 999)],
        },
    )
    assert replay.status_code == 200, replay.text

    logged = {
        row.worker_id: row.amount for row in (await db.execute(select(WorkLog))).scalars().all()
    }
    assert ghost.id not in logged, "a replay credited output to a hidden worker"
    assert logged.get(real.id) == 40, "the honest output was dropped along with the forged row"


async def test_a_senior_solderer_cannot_mark_a_welder(client, make_worker, auth_cookie):
    """The roster narrowing keys off the `senior_solderer` SPECIALIZATION: that
    foreman sees solderers only, so a welder is off his list either way.

    On «Старший», and since «Л-1» that is the whole point: the narrowing is
    what somebody without VIEW_ALL_LOGS gets. This fixture wore «Бригадир»,
    which holds that right, so it asserted the trade rule against a man the
    rest of the system was already handing the plant to.
    """
    senior = await make_worker("senior", specialization="senior_solderer")
    welder = await make_worker("worker", specialization="welder")
    solderer = await make_worker("worker", specialization="solderer")

    state = await client.get("/api/v1/foreman/shift/current", headers=auth_cookie(senior))
    shift_id = state.json()["shift_id"]

    marked = await client.put(
        f"/api/v1/foreman/shift/{shift_id}/attendance/{welder.id}",
        headers=auth_cookie(senior),
        json={"is_present": True, "hours": 9, "minutes": 0},
    )
    assert marked.status_code == 403, marked.text

    # His own trade is untouched.
    allowed = await client.put(
        f"/api/v1/foreman/shift/{shift_id}/attendance/{solderer.id}",
        headers=auth_cookie(senior),
        json={"is_present": True, "hours": 9, "minutes": 0},
    )
    assert allowed.status_code == 200, allowed.text


async def test_a_visible_worker_is_still_markable(db, client, make_worker, auth_cookie):
    """The guard must not cost the ordinary path anything."""
    foreman = await make_worker("sub_admin")
    worker = await make_worker("worker")

    state = await client.get("/api/v1/foreman/shift/current", headers=auth_cookie(foreman))
    shift_id = state.json()["shift_id"]

    marked = await client.put(
        f"/api/v1/foreman/shift/{shift_id}/attendance/{worker.id}",
        headers=auth_cookie(foreman),
        json={"is_present": False, "hours": 0, "minutes": 0, "absence_reason": "sick"},
    )
    assert marked.status_code == 200, marked.text

    res = await db.execute(select(Attendance).where(Attendance.worker_id == worker.id))
    assert res.scalars().first().is_present is False


async def test_management_gets_no_default_attendance_row(db, client, make_worker, auth_cookie):
    """
    Opening a shift auto-fills 'present 9h' for the crew -- but not for
    management: nobody decided a director was present just because a foreman
    opened his panel. They enter «Явка» only via a deliberate mark.
    """
    foreman = await make_worker("sub_admin")
    director = await make_worker("super_admin")
    worker = await make_worker("worker")

    response = await client.get("/api/v1/foreman/shift/current", headers=auth_cookie(foreman))
    assert response.status_code == 200, response.text
    shift_id = response.json()["shift_id"]

    res = await db.execute(select(Attendance.worker_id).where(Attendance.shift_id == shift_id))
    marked_ids = {row[0] for row in res}

    assert director.id not in marked_ids, "a director got an automatic presence row"
    assert worker.id in marked_ids, "the plain crew must still be auto-filled"


async def test_a_senior_can_still_mark_management(client, make_worker, auth_cookie):
    """The trade narrowing must not swallow the people it was never about.

    A «Старший зварник» is senior of welders, and a director is not a welder --
    so the narrowing dropped every manager out of his roster, and nobody could
    mark the director's attendance at all. That silently reversed the 2026-08
    decision to put management back on the list (owner report, 19.08.2026).

    On «Старший» since «Л-1», for the reason spelled out in
    test_a_senior_solderer_cannot_mark_a_welder above: a bundle holding
    VIEW_ALL_LOGS is not narrowed at all any more, so it could not show this.
    """
    senior = await make_worker("senior", specialization="senior_welder")
    director = await make_worker("super_admin", specialization="director")
    welder = await make_worker("worker", specialization="welder")
    solderer = await make_worker("worker", specialization="solderer")

    listed = await client.get("/api/v1/foreman/workers", headers=auth_cookie(senior))
    assert listed.status_code == 200, listed.text
    ids = {w["id"] for w in listed.json()}
    assert director.id in ids, "the director is off the senior welder's roster"
    assert welder.id in ids, "his own trade must still be there"
    assert solderer.id not in ids, "the narrowing must still hold for other trades"

    state = await client.get("/api/v1/foreman/shift/current", headers=auth_cookie(senior))
    shift_id = state.json()["shift_id"]

    marked = await client.put(
        f"/api/v1/foreman/shift/{shift_id}/attendance/{director.id}",
        headers=auth_cookie(senior),
        json={"is_present": True, "hours": 9, "minutes": 0},
    )
    assert marked.status_code == 200, marked.text


async def test_stealth_level_one_leaves_the_roster_alone(client, make_worker, auth_cookie):
    """Level 1 hides a person from «Статуси бригадирів» and from nothing else.

    The owner suspected it of the missing-from-attendance report; it is not
    guilty, and this pins that down so a future reader of `is_hidden_from_status`
    does not add the roster to its readers by accident.
    """
    foreman = await make_worker("sub_admin")
    quiet = await make_worker("super_admin", is_hidden_from_status=True, stealth_reason="перевірка")

    listed = await client.get("/api/v1/foreman/workers", headers=auth_cookie(foreman))
    assert quiet.id in {w["id"] for w in listed.json()}

    state = await client.get("/api/v1/foreman/shift/current", headers=auth_cookie(foreman))
    marked = await client.put(
        f"/api/v1/foreman/shift/{state.json()['shift_id']}/attendance/{quiet.id}",
        headers=auth_cookie(foreman),
        json={"is_present": True, "hours": 9, "minutes": 0},
    )
    assert marked.status_code == 200, marked.text
