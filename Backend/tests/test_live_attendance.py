"""
The live attendance board and «Бригадир в процесі» autosave visibility.

Identity: rows carry worker_id, not just a display name -- two people sharing
a full name (nothing prevents that; ix_workers_full_name_lower is not unique)
used to collapse into one card, with one person's marks under the other's
profile (A-36 tail).

Activity: every tablet edit (attendance PUT, work-log POST/DELETE, a sync
replay) stamps Shift.last_activity_at. The status board turns that into
«Бригадир в процесі: остання дія HH:MM» -- which is all management sees of a
shift in progress.

Visibility: the marks themselves stay with the foreman until he presses
«Зберегти зміну». The board reads submitted statements by default; `drafts=true`
is the explicit ask behind «Показати чернетки», and only then do marks come
back flagged is_preliminary.

Date: both panels sit under one «Дані за день» picker, and both take the day as
`?date=`. «Статуси бригадирів» did not until 03.09.2026 — it answered about
today whatever the picker said, so a director reading last Friday was told
nobody had started.
"""

from datetime import datetime, time, timedelta

import pytest
from sqlalchemy import select

from core.timeutils import KYIV_TZ, now_kyiv, today_kyiv
from database.models import Attendance, Shift
from services import director_live, director_service
from services.employment_dates import had_left_before
from services.production_service import ensure_settings

pytestmark = [pytest.mark.asyncio, pytest.mark.db]


async def test_same_named_workers_stay_separate_rows(db, make_worker, make_shift):
    foreman = await make_worker(role="sub_admin")
    first = await make_worker(role="worker", full_name="Коваль Іван Тезка")
    double = await make_worker(role="worker", full_name="Коваль Іван Тезка")
    shift = await make_shift(foreman, status="closed")

    db.add(Attendance(shift_id=shift.id, worker_id=first.id, is_present=True, hours=9, minutes=0))
    db.add(
        Attendance(
            shift_id=shift.id,
            worker_id=double.id,
            is_present=False,
            hours=0,
            minutes=0,
            absence_reason="sick",
        )
    )
    await db.flush()

    is_empty, rows = await director_service.get_live_attendance_board(db, today_kyiv())

    assert not is_empty
    ours = [r for r in rows if r["worker_name"] == "Коваль Іван Тезка"]
    assert {r["worker_id"] for r in ours} == {first.id, double.id}, (
        "two workers sharing a name must stay two distinguishable rows"
    )
    # The two rows must not have bled into each other: one is present, the
    # other is on sick leave, and each mark stays with its own worker id.
    by_id = {r["worker_id"]: r for r in ours}
    assert by_id[first.id]["marks"][0]["is_present"] is True
    assert by_id[double.id]["marks"][0]["absence_reason"] == "sick"


async def _board(client, headers, drafts=False):
    params = {"date": today_kyiv().isoformat()}
    if drafts:
        params["drafts"] = "true"
    response = await client.get(
        "/api/v1/director/shifts/live-attendance",
        headers=headers,
        params=params,
    )
    assert response.status_code == 200, response.text
    return response.json()["data"]


async def _status_rows(client, headers, date_str: str | None = None) -> dict[int, dict]:
    """«Статуси бригадирів», keyed by foreman. No `date` means today, which is
    what both the panel's default view and the /tv screen ask for."""
    response = await client.get(
        "/api/v1/director/shifts/live",
        headers=headers,
        params={"date": date_str} if date_str else None,
    )
    assert response.status_code == 200, response.text
    return {row["foreman_id"]: row for row in response.json()["data"]}


async def _last_activity(db, shift_id):
    res = await db.execute(select(Shift.last_activity_at).where(Shift.id == shift_id))
    return res.scalar_one()


async def test_an_attendance_edit_stamps_the_shift(
    db, client, make_worker, make_shift, auth_cookie
):
    foreman = await make_worker("sub_admin")
    worker = await make_worker("worker")
    shift = await make_shift(foreman, status="draft")
    assert await _last_activity(db, shift.id) is None

    response = await client.put(
        f"/api/v1/foreman/shift/{shift.id}/attendance/{worker.id}",
        headers=auth_cookie(foreman),
        json={"is_present": True, "hours": 8, "minutes": 0, "absence_reason": None},
    )
    assert response.status_code == 200, response.text

    assert await _last_activity(db, shift.id) is not None, (
        "marking attendance left no activity stamp -- the panel cannot say «Бригадир в процесі»"
    )


async def test_work_log_writes_and_deletes_stamp_the_shift(
    db, client, make_worker, make_shift, auth_cookie
):
    foreman = await make_worker("sub_admin")
    worker = await make_worker("worker")
    shift = await make_shift(foreman, status="draft")

    created = await client.post(
        f"/api/v1/foreman/shift/{shift.id}/log",
        headers=auth_cookie(foreman),
        json={
            "worker_id": worker.id,
            "battery_name": "Тест-АКБ",
            "order_id": None,
            "task_type": "Паяння",
            "amount": 3,
            "time_period": "MORNING",
        },
    )
    assert created.status_code == 200, created.text
    first_stamp = await _last_activity(db, shift.id)
    assert first_stamp is not None

    log_id = created.json()["log_id"]
    deleted = await client.delete(
        f"/api/v1/foreman/shift/log/{log_id}", headers=auth_cookie(foreman)
    )
    assert deleted.status_code == 200, deleted.text
    assert await _last_activity(db, shift.id) >= first_stamp


async def test_the_status_board_reports_the_last_activity_time(
    db, client, make_worker, make_shift, auth_cookie
):
    director = await make_worker("super_admin")
    busy = await make_worker("sub_admin")
    idle = await make_worker("sub_admin")
    busy_shift = await make_shift(busy, status="draft")
    await make_shift(idle, status="draft")

    worker = await make_worker("worker")
    marked = await client.put(
        f"/api/v1/foreman/shift/{busy_shift.id}/attendance/{worker.id}",
        headers=auth_cookie(busy),
        json={"is_present": True, "hours": 9, "minutes": 0, "absence_reason": None},
    )
    assert marked.status_code == 200, marked.text

    rows = await _status_rows(client, auth_cookie(director))

    assert rows[busy.id]["last_activity"] != "-", "the edit is invisible on the status board"
    assert rows[idle.id]["last_activity"] == "-", "an untouched draft claims activity"


async def test_the_status_board_follows_the_date_picker(
    client, make_worker, make_shift, auth_cookie
):
    """«хто здав зміну і коли» has to follow «Дані за день», not the wall clock.

    Until 03.09.2026 the route took no date at all: the attendance board beside
    it moved with the picker while this one kept answering about today, so a
    director reading a past day was told every foreman was «Не починав» on a day
    they had all handed in.
    """
    director = await make_worker("super_admin")
    foreman = await make_worker("sub_admin")
    yesterday = today_kyiv() - timedelta(days=1)
    await make_shift(foreman, status="closed", date=yesterday)

    today_rows = await _status_rows(client, auth_cookie(director))
    assert today_rows[foreman.id]["status"] == "not_started", (
        "yesterday's shift is being reported as today's"
    )

    then_rows = await _status_rows(client, auth_cookie(director), yesterday.isoformat())
    assert then_rows[foreman.id]["status"] == "closed", "the board ignored the date it was given"


async def test_the_status_board_refuses_a_date_it_cannot_read(client, make_worker, auth_cookie):
    """Mirrors /shifts/live-attendance beside it, in Ukrainian: one picker feeds
    both routes, so a caller that sends the day in the wrong shape must not get
    silently answered about today by one of them."""
    director = await make_worker("super_admin")

    response = await client.get(
        "/api/v1/director/shifts/live",
        headers=auth_cookie(director),
        params={"date": "03.09.2026"},
    )

    assert response.status_code == 422, response.text
    assert "Невірний формат дати" in response.json()["detail"]


async def _two_marks_one_draft_one_closed(db, make_worker, make_shift):
    """One worker marked by two foremen: one still drafting, one submitted.

    The draft's row carries its foreman's stamp: he saved it («Х-10»). An
    unstamped row would be the panel's prefill, which «ДФ-6» keeps off the
    board even with the drafts shown (the tests at the end of this file).
    """
    drafting = await make_worker("sub_admin")
    finished = await make_worker("sub_admin")
    worker = await make_worker("worker", full_name="Робітник Попередній")

    draft_shift = await make_shift(drafting, status="draft")
    closed_shift = await make_shift(finished, status="closed")
    db.add_all(
        [
            Attendance(
                shift_id=draft_shift.id,
                worker_id=worker.id,
                is_present=True,
                hours=9,
                minutes=0,
                edited_by_id=drafting.id,
            ),
            Attendance(
                shift_id=closed_shift.id,
                worker_id=worker.id,
                is_present=True,
                hours=9,
                minutes=0,
            ),
        ]
    )
    await db.flush()
    return drafting, finished, worker


async def test_the_board_shows_submitted_statements_and_not_drafts(
    db, client, make_worker, make_shift, auth_cookie
):
    """
    The default view is what management is entitled to: shifts their foremen
    have actually handed in. A draft is still being typed -- its numbers move
    under the reader, and «Зберегти зміну» would decide nothing if they were
    already upstairs.
    """
    director = await make_worker("super_admin")
    drafting, finished, worker = await _two_marks_one_draft_one_closed(db, make_worker, make_shift)

    board = await _board(client, auth_cookie(director))
    row = next(r for r in board if r["worker_id"] == worker.id)
    foremen = {m["foreman"] for m in row["marks"]}

    assert finished.full_name in foremen, "a submitted statement is missing from the board"
    assert drafting.full_name not in foremen, "an unsubmitted draft reached the board"
    assert all(m["is_preliminary"] is False for m in row["marks"])


async def test_drafts_true_brings_them_back_flagged_preliminary(
    db, client, make_worker, make_shift, auth_cookie
):
    """«Показати чернетки»: the director asks for the day in progress on purpose."""
    director = await make_worker("super_admin")
    drafting, finished, worker = await _two_marks_one_draft_one_closed(db, make_worker, make_shift)

    board = await _board(client, auth_cookie(director), drafts=True)
    row = next(r for r in board if r["worker_id"] == worker.id)
    flags = {m["foreman"]: m["is_preliminary"] for m in row["marks"]}

    assert flags[drafting.full_name] is True, "a draft mark is not flagged preliminary"
    assert flags[finished.full_name] is False, "a submitted mark is wrongly preliminary"


async def test_a_day_of_only_drafts_reads_as_an_empty_board(
    db, client, make_worker, make_shift, auth_cookie
):
    """Nobody has submitted yet, so as far as management is concerned the day
    has not started -- and asking for the drafts fills it in."""
    director = await make_worker("super_admin")
    foreman = await make_worker("sub_admin")
    worker = await make_worker("worker")
    shift = await make_shift(foreman, status="draft")
    # A saved draft: the foreman's stamp makes the row his answer («ДФ-6»).
    db.add(
        Attendance(
            shift_id=shift.id,
            worker_id=worker.id,
            is_present=True,
            hours=9,
            minutes=0,
            edited_by_id=foreman.id,
        )
    )
    await db.flush()

    response = await client.get(
        "/api/v1/director/shifts/live-attendance",
        headers=auth_cookie(director),
        params={"date": today_kyiv().isoformat()},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["is_empty"] is True, "an unsubmitted day is not an empty board"
    assert body["data"] == []

    with_drafts = await _board(client, auth_cookie(director), drafts=True)
    assert any(r["worker_id"] == worker.id for r in with_drafts)


async def test_somebody_archived_after_the_morning_marks_leaves_the_board(
    db, make_worker, make_shift
):
    """«Р-8», owner 20.09.2026.

    A person marked at nine and archived at noon stayed on the conflict board as
    a tile that opened an archived dossier: a disagreement nobody could act on,
    about somebody who no longer works here. The rule now matches the foremen
    filter beside it — the archive is a fact about employment.
    """
    foreman = await make_worker(role="sub_admin")
    stays = await make_worker(role="worker")
    leaves = await make_worker(role="worker")
    shift = await make_shift(foreman, status="closed")
    for worker in (stays, leaves):
        db.add(
            Attendance(shift_id=shift.id, worker_id=worker.id, is_present=True, hours=9, minutes=0)
        )
    await db.flush()

    _, before = await director_service.get_live_attendance_board(db, today_kyiv())
    assert {leaves.id, stays.id} <= {row["worker_id"] for row in before}

    leaves.archived_at = datetime.now(KYIV_TZ)
    await db.flush()

    _, after = await director_service.get_live_attendance_board(db, today_kyiv())
    ids = {row["worker_id"] for row in after}
    assert stays.id in ids
    assert leaves.id not in ids


async def test_that_mornings_hours_are_still_owed_and_still_exported(db, make_worker, make_shift):
    """The board is management's live view; the export is the record.

    `had_left_before` excludes only somebody archived BEFORE the work date, so
    the hours of the morning somebody was dismissed are still merged, still in
    the workbook and still paid. Taking the tile off the board must not be read
    as taking the day off the payroll.
    """
    worker = await make_worker(role="worker")
    worker.archived_at = datetime.now(KYIV_TZ)
    await db.flush()

    assert not had_left_before(worker, today_kyiv()), "dismissed today is not «left before today»"
    assert had_left_before(worker, today_kyiv() + timedelta(days=1)), "and gone from tomorrow"


async def test_todays_hours_count_from_the_shift_start_on_the_settings(
    db, make_worker, make_shift, monkeypatch
):
    """The board caps today's hours by the time since the shift began.

    That start was a constant 08:45 in `director_live`, while the plant's
    start is a setting on «Система» (`production_settings.shift_start`). At
    08:00 a nine-hour mark read as zero hours so far whatever the setting said;
    with the start moved to 07:00 it is one hour in.
    """
    foreman = await make_worker(role="sub_admin")
    worker = await make_worker(role="worker")
    shift = await make_shift(foreman, status="closed")
    db.add(Attendance(shift_id=shift.id, worker_id=worker.id, is_present=True, hours=9, minutes=0))
    settings = await ensure_settings(db)
    settings.shift_start = time(8, 45)
    await db.flush()

    eight = datetime.combine(today_kyiv(), time(8, 0), tzinfo=KYIV_TZ)
    monkeypatch.setattr(director_live, "now_kyiv", lambda: eight)

    async def live_hours() -> tuple[int, int]:
        _, rows = await director_service.get_live_attendance_board(db, today_kyiv())
        mark = next(r for r in rows if r["worker_id"] == worker.id)["marks"][0]
        return mark["live_hours"], mark["live_minutes"]

    assert await live_hours() == (0, 0), "before an 08:45 start nobody has worked yet"

    settings.shift_start = time(7, 0)
    await db.flush()
    assert await live_hours() == (1, 0), "the board ignored «Початок зміни» from the settings"


# «ДФ-6» (plan P-200, D1): with the drafts shown, a draft's row nobody touched
# is not a mark. The owner, 11.12.2026: with «Показати чернетки» on, «Відсутні»
# on «Огляд» read 0 while the submitted statements held ten absences. Three
# accounts that lead no crew had each opened a draft holding the whole plant as
# «був» with no author, and that default stood beside every absence as a
# present mark - so nobody was «every mark: не був», and each of those people
# read «Бригадири не згодні» besides.


async def _absent_beside_a_draft(db, make_worker, make_shift, *, saved=False):
    """A submitted «не був» and a draft's «був» about the same person.

    `saved` stamps the draft row with its foreman, as his «Зберегти зміну»
    does («Х-10»); without it the row is the panel's untouched prefill.
    """
    submitting = await make_worker("sub_admin")
    drafting = await make_worker("sub_admin")
    worker = await make_worker("worker")
    closed_shift = await make_shift(submitting, status="closed")
    draft_shift = await make_shift(drafting, status="draft")
    db.add_all(
        [
            Attendance(
                shift_id=closed_shift.id,
                worker_id=worker.id,
                is_present=False,
                hours=0,
                minutes=0,
                absence_reason="sick",
                edited_by_id=submitting.id,
            ),
            Attendance(
                shift_id=draft_shift.id,
                worker_id=worker.id,
                is_present=True,
                hours=9,
                minutes=0,
                edited_by_id=drafting.id if saved else None,
            ),
        ]
    )
    await db.flush()
    return submitting, drafting, worker


async def _row_of(db, worker_id, *, drafts=True):
    _, rows = await director_live.get_live_attendance_board(db, today_kyiv(), include_drafts=drafts)
    return next((r for r in rows if r["worker_id"] == worker_id), None)


async def test_an_untouched_draft_row_does_not_hide_a_submitted_absence(
    db, make_worker, make_shift
):
    submitting, _, worker = await _absent_beside_a_draft(db, make_worker, make_shift)

    row = await _row_of(db, worker.id)

    assert row is not None, "the submitted absence fell off the board"
    assert [m["foreman"] for m in row["marks"]] == [submitting.full_name], (
        "the draft's untouched prefill was read as a mark"
    )
    assert row["has_conflict"] is False, "a prefill raised «Бригадири не згодні»"
    assert row["merged"]["is_present"] is False, "the person does not read as absent"
    assert row["merged"]["absence_reason"] == "sick"


async def test_a_saved_draft_row_is_a_real_disagreement(db, make_worker, make_shift):
    """The foreman's save stamps every row of his statement («Х-10»): his «був»
    is an answer, and it disagrees with the submitted absence."""
    _, _, worker = await _absent_beside_a_draft(db, make_worker, make_shift, saved=True)

    row = await _row_of(db, worker.id)

    assert row is not None
    assert len(row["marks"]) == 2, "a saved draft row was left off the board"
    assert {m["is_preliminary"] for m in row["marks"]} == {True, False}
    assert row["has_conflict"] is True, "two foremen who disagree read as agreeing"


async def test_a_locked_draft_row_with_no_author_stays_a_mark(db, make_worker, make_shift):
    """A lock is a manager's decision whoever the row names as its author."""
    director = await make_worker("super_admin")
    foreman = await make_worker("sub_admin")
    worker = await make_worker("worker")
    draft_shift = await make_shift(foreman, status="draft")
    db.add(
        Attendance(
            shift_id=draft_shift.id,
            worker_id=worker.id,
            is_present=False,
            hours=0,
            minutes=0,
            absence_reason="vacation",
            locked_at=now_kyiv(),
            locked_by_id=director.id,
        )
    )
    await db.flush()

    row = await _row_of(db, worker.id)

    assert row is not None, "a locked draft row was read as a prefill"
    assert len(row["marks"]) == 1
    assert row["marks"][0]["is_preliminary"] is True
    assert row["is_locked"] is True
    assert row["merged"]["is_present"] is False


async def test_a_person_only_in_an_untouched_draft_is_not_on_the_board(db, make_worker, make_shift):
    submitting = await make_worker("sub_admin")
    drafting = await make_worker("sub_admin")
    handed_in = await make_worker("worker")
    only_prefilled = await make_worker("worker")
    closed_shift = await make_shift(submitting, status="closed")
    draft_shift = await make_shift(drafting, status="draft")
    db.add_all(
        [
            Attendance(
                shift_id=closed_shift.id,
                worker_id=handed_in.id,
                is_present=True,
                hours=9,
                minutes=0,
                edited_by_id=submitting.id,
            ),
            *(
                Attendance(
                    shift_id=draft_shift.id,
                    worker_id=person.id,
                    is_present=True,
                    hours=9,
                    minutes=0,
                )
                for person in (handed_in, only_prefilled)
            ),
        ]
    )
    await db.flush()

    is_empty, rows = await director_live.get_live_attendance_board(
        db, today_kyiv(), include_drafts=True
    )
    ids = {r["worker_id"] for r in rows}

    assert is_empty is False
    assert only_prefilled.id not in ids, "a person nobody marked is on the board as present"
    assert handed_in.id in ids
    assert len(next(r for r in rows if r["worker_id"] == handed_in.id)["marks"]) == 1


async def test_a_day_of_only_untouched_drafts_reads_empty_with_the_drafts_shown(
    db, client, make_worker, make_shift, auth_cookie
):
    """A draft that was only opened adds nothing: with «Показати чернетки» the
    day reads as it does without it - `is_empty` true, no rows. The panel
    reads `data` only (`getLiveAttendance`); the digest asks without drafts."""
    director = await make_worker("super_admin")
    foreman = await make_worker("sub_admin")
    worker = await make_worker("worker")
    shift = await make_shift(foreman, status="draft")
    db.add(Attendance(shift_id=shift.id, worker_id=worker.id, is_present=True, hours=9, minutes=0))
    await db.flush()

    for drafts in ("false", "true"):
        response = await client.get(
            "/api/v1/director/shifts/live-attendance",
            headers=auth_cookie(director),
            params={"date": today_kyiv().isoformat(), "drafts": drafts},
        )
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["is_empty"] is True, f"drafts={drafts}: an opened draft filled the day"
        assert body["data"] == [], f"drafts={drafts}: a prefill reached the board"


# The prefill is judged by `own_shift._touched()`, the test the panel's own
# hand-in prune uses: anything but «був», 9 hours, no note, no author, no lock
# and not automatic is somebody's answer, stamped or not. A narrower test
# (an author or a lock) dropped these rows from the board with the drafts shown.


async def _draft_row_of(db, make_worker, make_shift, *, own=False, **values):
    """One unstamped, unlocked row in a draft, and the person it is about."""
    foreman = await make_worker("sub_admin")
    person = foreman if own else await make_worker("worker")
    draft_shift = await make_shift(foreman, status="draft")
    db.add(Attendance(shift_id=draft_shift.id, worker_id=person.id, minutes=0, **values))
    await db.flush()
    return person


async def test_an_automatic_self_mark_in_a_draft_stays_a_mark(db, make_worker, make_shift):
    """The holder's own row his submit wrote (`is_auto_self`) carries no author;
    a recall turns its shift back into a draft and the row stays there."""
    person = await _draft_row_of(
        db, make_worker, make_shift, own=True, is_present=True, hours=9, is_auto_self=True
    )

    row = await _row_of(db, person.id)

    assert row is not None, "the holder's own automatic row was read as a prefill"
    assert len(row["marks"]) == 1
    assert row["marks"][0]["is_auto"] is True
    assert row["marks"][0]["is_preliminary"] is True


async def test_an_unstamped_absence_in_a_draft_stays_a_mark(db, make_worker, make_shift):
    """«Не був» is never the prefill, whoever wrote it: a row marked before the
    stamp existed (29.10.2026) has no author and is still an answer."""
    person = await _draft_row_of(
        db, make_worker, make_shift, is_present=False, hours=0, absence_reason="personal"
    )

    row = await _row_of(db, person.id)

    assert row is not None, "an absence in a draft was read as a prefill"
    assert len(row["marks"]) == 1
    assert row["merged"]["is_present"] is False
    assert row["merged"]["absence_reason"] == "personal"


@pytest.mark.parametrize(
    "values",
    [
        {"is_present": True, "hours": 6},
        {"is_present": True, "hours": 9, "comment": "пішов о 15:00"},
    ],
    ids=["other-hours", "a-note"],
)
async def test_a_draft_row_with_other_hours_or_a_note_stays_a_mark(
    db, make_worker, make_shift, values
):
    person = await _draft_row_of(db, make_worker, make_shift, **values)

    row = await _row_of(db, person.id)

    assert row is not None, f"{values} in a draft was read as a prefill"
    assert len(row["marks"]) == 1
