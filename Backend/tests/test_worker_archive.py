"""Archiving a person instead of deleting them, and what that does to a number.

The owner, 20.08.2026: «помещаешь в архив — номер закрепляется за человеком».
And, in the same breath: «за этим номером уже нельзя поставить никого другого».

Two behaviours make that true, and they pull in opposite directions:

- the archived row STAYS, so the unique index on `unique_code` keeps the number
  out of circulation and `get_next_worker_code_async` — which reads the table
  unfiltered — never offers it to a new hire;
- every roster stops showing the person, while reports and payroll do not,
  because a person who left in March is still owed for March.

The third is the message. «Табельний номер 101 вже зайнятий» is unanswerable
when the holder is on no list anybody can look at, so the refusal names them
and says where they went.
"""

from datetime import date, timedelta

import pytest
from fastapi import HTTPException
from sqlalchemy.future import select

from core.errors import ConflictError
from core.timeutils import now_kyiv, today_kyiv
from core.worker_status import DUPLICATE
from database.models import (
    AdminActionLog,
    Attendance,
    PrintLog,
    Specialization,
    Worker,
    WorkerJournalEntry,
    WorkerPhoto,
    WorkLog,
)
from services.admin_archive import DUPLICATE_LINE, PEOPLE_ARE_NOT_DELETED
from services.admin_service import (
    archived_worker_card,
    create_worker_manually,
    get_leaderboard_data,
    get_public_leaderboard,
    list_archived_workers,
    remove_worker,
    restore_worker,
    update_worker_profile,
)
from services.auth_service import get_next_worker_code_async
from services.foreman_service import get_allowed_workers

pytestmark = pytest.mark.db


class NewWorker:
    """What the router's payload looks like to `create_worker_manually`."""

    def __init__(self, full_name="Новий Микола", specialization="solderer", unique_code=None):
        self.full_name = full_name
        self.specialization = specialization
        self.phone = None
        self.email = None
        self.unique_code = unique_code


class SpecUpdate:
    def __init__(
        self, specialization="solderer", unique_code=None, full_name=None, starts_on=None, sent=()
    ):
        self.specialization = specialization
        # The start date and the contacts are the fields whose real contract is
        # `model_fields_set` — omitted is «не чіпати» and null is a value — so
        # the stub carries one. Empty by default, which is what every test that
        # does not name a field means.
        self.starts_on = starts_on
        self.model_fields_set = set(sent)
        # None is «не чіпати» — the flags' contract, not the contacts'. There
        # is no null here: a card with no name is not a state the plant has.
        self.full_name = full_name
        self.unique_code = unique_code
        self.hourly_rate = 0
        self.rate_solder = 0
        self.rate_weld = 0
        self.rate_assemble = 0
        self.is_hidden = None
        self.is_hidden_from_status = None
        self.show_in_status_when_hidden = None
        self.is_hidden_from_rating = None
        self.stealth_until = None
        self.stealth_reason = None
        # Read unconditionally by the save, so a stub without it turns any test
        # that reaches the end of `update_worker_profile` into an AttributeError
        # instead of an answer. Every test here used to stop at a conflict
        # before that line; the start-date pair below is the first that does not.
        self.can_mark_self = None


# --- the number stays theirs ----------------------------------------------


async def test_archiving_keeps_the_row_and_the_payroll_number(db, make_worker):
    boss = await make_worker(role="super_admin")
    leaver = await make_worker(role="worker", full_name="Пішов Петро", unique_code="101")
    # Plain values up front: expire_all() below empties the held instances, and
    # a later attribute access would lazy-load synchronously (MissingGreenlet).
    boss_id = boss.id

    result = await remove_worker(db, leaver.id, boss, mode="archive")
    db.expire_all()

    assert result == {"mode": "archive", "full_name": "Пішов Петро", "unique_code": "101"}
    still_there = (
        await db.execute(select(Worker).where(Worker.unique_code == "101"))
    ).scalar_one_or_none()
    assert still_there is not None, "рядок мав лишитися — саме він тримає номер"
    assert still_there.archived_at is not None
    assert still_there.archived_by_id == boss_id


async def test_a_reserved_number_is_refused_by_name(db, make_worker):
    boss = await make_worker(role="super_admin")
    leaver = await make_worker(role="worker", full_name="Пішов Петро", unique_code="101")
    await remove_worker(db, leaver.id, boss, mode="archive")

    with pytest.raises(HTTPException) as exc:
        await create_worker_manually(db, NewWorker(unique_code="101"), boss)

    assert exc.value.status_code == 409
    # All three facts, because the number is on no list anybody can look at.
    assert "101" in exc.value.detail
    assert "Пішов Петро" in exc.value.detail
    assert "архів" in exc.value.detail


async def test_a_number_held_by_somebody_working_names_them_too(db, make_worker):
    boss = await make_worker(role="super_admin")
    await make_worker(role="worker", full_name="Працює Павло", unique_code="102")

    with pytest.raises(HTTPException) as exc:
        await create_worker_manually(db, NewWorker(unique_code="102"), boss)

    assert exc.value.status_code == 409
    assert "Працює Павло" in exc.value.detail
    assert "архів" not in exc.value.detail, "він не в архіві — не треба вигадувати"


async def test_moving_a_number_onto_a_reserved_one_is_refused(db, make_worker):
    # The dossier's own code field: the same refusal, from the other door.
    boss = await make_worker(role="super_admin")
    leaver = await make_worker(role="worker", full_name="Пішов Петро", unique_code="101")
    other = await make_worker(role="worker", full_name="Інший Іван", unique_code="105")
    await remove_worker(db, leaver.id, boss, mode="archive")

    with pytest.raises(HTTPException) as exc:
        await update_worker_profile(db, other.id, SpecUpdate(unique_code="101"), boss)

    assert exc.value.status_code == 409
    assert "Пішов Петро" in exc.value.detail


async def _three_in_a_row(make_worker, db) -> tuple[str, object, str]:
    """Three consecutive payroll numbers, whichever three are free.

    The allocator answers with the lowest unused code in the WHOLE table, so a
    test that writes 001 is a test that only runs against an empty plant --
    against a database restored from the plant's own dump it collides on the
    insert and never reaches its assertion. Returns the middle number, the
    person holding it, and the number that follows the third.
    """
    first = await get_next_worker_code_async(db)
    await make_worker(role="worker", unique_code=first)
    middle = await get_next_worker_code_async(db)
    leaver = await make_worker(role="worker", unique_code=middle)
    third = await get_next_worker_code_async(db)
    await make_worker(role="worker", unique_code=third)
    return middle, leaver, await get_next_worker_code_async(db)


async def test_the_code_allocator_walks_past_a_reserved_number(db, make_worker):
    boss = await make_worker(role="super_admin")
    _, leaver, after_the_third = await _three_in_a_row(make_worker, db)

    await remove_worker(db, leaver.id, boss, mode="archive")

    # The middle number is not a gap: the archived row is still holding it.
    assert await get_next_worker_code_async(db) == after_the_third


async def test_deleting_outright_is_refused_and_the_number_stays_reserved(db, make_worker):
    """«Ш-3»: the other half of the owner's choice of 20.08.2026 is gone — the
    service refuses the word by name and the number is never handed back."""
    boss = await make_worker(role="super_admin")
    _middle, leaver, after_the_third = await _three_in_a_row(make_worker, db)

    with pytest.raises(HTTPException) as exc:
        await remove_worker(db, leaver.id, boss, mode="delete")

    assert exc.value.status_code == 422
    assert exc.value.detail == PEOPLE_ARE_NOT_DELETED
    assert await get_next_worker_code_async(db) == after_the_third


# --- who still sees them ---------------------------------------------------


async def test_an_archived_person_is_off_every_roster(db, make_worker):
    boss = await make_worker(role="super_admin")
    foreman = await make_worker(role="sub_admin")
    staying = await make_worker(role="worker", full_name="Лишився Левко")
    leaver = await make_worker(role="worker", full_name="Пішов Петро")

    await remove_worker(db, leaver.id, boss, mode="archive")

    crew = await get_allowed_workers(db, foreman)
    assert staying.full_name in [w.full_name for w in crew], "решта штату лишається на місці"
    assert "Пішов Петро" not in [w.full_name for w in crew], "бригадир не може його відмітити"

    roster = await get_leaderboard_data(db)
    assert "Пішов Петро" not in [r["full_name"] for r in roster]

    board = await get_public_leaderboard(db)
    assert "Пішов Петро" not in [r["full_name"] for r in board]


async def test_the_shifts_they_worked_are_untouched(db, make_worker, make_shift):
    # This is what makes the archive safe rather than convenient: payroll for
    # a month somebody worked cannot depend on whether they still work here.
    boss = await make_worker(role="super_admin")
    foreman = await make_worker(role="sub_admin")
    leaver = await make_worker(role="worker", full_name="Пішов Петро")
    shift = await make_shift(foreman, status="closed")
    db.add(Attendance(shift_id=shift.id, worker_id=leaver.id, is_present=True, hours=9, minutes=0))
    db.add(
        WorkLog(
            shift_id=shift.id,
            worker_id=leaver.id,
            battery_name="PRO-6S3P",
            task_type="Паяння",
            amount=5,
            time_period="MORNING",
            is_defect=False,
        )
    )
    await db.flush()
    leaver_id, shift_id = leaver.id, shift.id

    await remove_worker(db, leaver_id, boss, mode="archive")
    db.expire_all()

    atts = (
        (await db.execute(select(Attendance).where(Attendance.shift_id == shift_id)))
        .scalars()
        .all()
    )
    assert [a.worker_id for a in atts] == [leaver_id], "явка за відпрацьовану зміну лишається"
    logs = (await db.execute(select(WorkLog).where(WorkLog.shift_id == shift_id))).scalars().all()
    assert [log.amount for log in logs] == [5]


# --- the way back ----------------------------------------------------------


async def test_the_archive_lists_who_and_when_and_by_whom(db, make_worker):
    boss = await make_worker(role="super_admin", full_name="Директор Дмитро")
    leaver = await make_worker(role="worker", full_name="Пішов Петро", unique_code="101")

    await remove_worker(db, leaver.id, boss, mode="archive")
    listed = await list_archived_workers(db)

    assert len(listed) == 1
    assert listed[0]["full_name"] == "Пішов Петро"
    assert listed[0]["unique_code"] == "101"
    assert listed[0]["archived_by"] == "Директор Дмитро"
    assert listed[0]["archived_at"]


async def test_restoring_puts_them_back_on_the_roster(db, make_worker):
    # Without this the archive is a trap: the number is reserved by the very
    # row that has to be revived to release it.
    boss = await make_worker(role="super_admin")
    foreman = await make_worker(role="sub_admin")
    leaver = await make_worker(role="worker", full_name="Повернувся Роман")
    await remove_worker(db, leaver.id, boss, mode="archive")

    await restore_worker(db, leaver.id, boss)

    crew = await get_allowed_workers(db, foreman)
    assert "Повернувся Роман" in [w.full_name for w in crew]
    assert await list_archived_workers(db) == []


async def test_restoring_somebody_who_is_not_in_the_archive_is_refused(db, make_worker):
    boss = await make_worker(role="super_admin")
    working = await make_worker(role="worker")

    with pytest.raises(HTTPException) as exc:
        await restore_worker(db, working.id, boss)

    assert exc.value.status_code == 409


# --- the other ending, and the other way back («К-N16b») -------------------


async def _failed_trainee(db, make_worker, post: str, *, trial: bool, name: str) -> int:
    """Somebody whose trial ended badly, on a post that is or is not a trial post."""
    db.add(
        Specialization(
            code=post,
            label_uk=f"Посада {post}",
            display_order=880,
            is_trainee=trial,
        )
    )
    await db.flush()
    person = await make_worker(role="worker", specialization=post, full_name=name)
    person.internship_started_on = date(2026, 9, 1)
    person.internship_ended_on = today_kyiv()
    person.archived_at = now_kyiv()
    person.archive_reason = "internship_failed"
    await db.flush()
    return person.id


async def test_restoring_a_failed_trainee_puts_the_trial_back_on(db, make_worker):
    # One door, and the stored reason decides which restore this is. The stamp
    # saying the internship ended comes off, because it is running again — and
    # the day it STARTED does not move: the counter floors on the previous
    # trial's last day, so the next question falls five qualifying days after
    # THAT day rather than five days from today.
    boss = await make_worker(role="super_admin")
    trainee_id = await _failed_trainee(
        db, make_worker, "trial_back", trial=True, name="Стажер Степан"
    )

    answer = await restore_worker(db, trainee_id, boss)

    person = (await db.execute(select(Worker).where(Worker.id == trainee_id))).scalar_one()
    assert person.archived_at is None
    assert person.archive_reason is None
    assert person.internship_ended_on is None
    assert person.internship_started_on == date(2026, 9, 1)
    assert answer["restored_to"] == "internship"
    assert answer["is_trial_post"] is True


async def test_restoring_onto_a_post_that_is_no_longer_a_trial_post_says_staff(db, make_worker):
    # The director edited «Довідник посад» while the person was off the floor.
    # Nothing restarts, and the answer says so — otherwise the screen promises
    # a question that will never be asked and the card sits unfinished.
    boss = await make_worker(role="super_admin")
    trainee_id = await _failed_trainee(
        db, make_worker, "packer_back", trial=False, name="Пакувальник Павло"
    )

    answer = await restore_worker(db, trainee_id, boss)

    assert answer["restored_to"] == "staff"
    assert answer["is_trial_post"] is False


async def test_the_second_restore_of_a_failed_trainee_never_says_archive(db, make_worker):
    # Two people pressing «Повернути на стажування» on the same row, or one
    # pressing it twice: the second call lands after the first has already
    # emptied the columns, and its refusal is read by somebody who is looking
    # at a failed trainee. The guard cannot name the ending — the restore it is
    # racing has cleared the reason — so the one sentence it prints has to be
    # safe for a leaver, a restored trainee and a future hire alike.
    boss = await make_worker(role="super_admin")
    trainee_id = await _failed_trainee(
        db, make_worker, "trial_twice", trial=True, name="Стажер Тарас"
    )
    await restore_worker(db, trainee_id, boss)

    with pytest.raises(HTTPException) as exc:
        await restore_worker(db, trainee_id, boss)

    assert exc.value.status_code == 409
    assert "архів" not in exc.value.detail.lower()
    # A refusal that names no repair is how a person presses the same button a
    # third time, so the sentence is pinned to say what to do, not only what is.
    assert "Оновіть сторінку" in exc.value.detail


async def test_the_card_of_a_restored_trainee_refuses_without_saying_archive(db, make_worker):
    # The row stays on screen for the second it takes the list to refetch, and
    # tapping the name opens the card. This 404 is what the card's empty state
    # prints word for word, which is why it is the sentence and not the status
    # that matters here.
    boss = await make_worker(role="super_admin")
    trainee_id = await _failed_trainee(
        db, make_worker, "trial_card", trial=True, name="Стажер Остап"
    )
    await restore_worker(db, trainee_id, boss)

    with pytest.raises(HTTPException) as exc:
        await archived_worker_card(db, trainee_id, boss)

    assert exc.value.status_code == 404
    assert "архів" not in exc.value.detail.lower()


async def test_archiving_a_failed_trainee_again_names_the_ending_they_had(db, make_worker):
    # «Архівувати» pressed on a tab opened before the trial ended. Here the
    # person is still off the roster, so the reason is still readable — and
    # this guard, unlike the two above, can and must say which ending it was
    # rather than reaching for the word the owner forbade about these people.
    boss = await make_worker(role="super_admin")
    trainee_id = await _failed_trainee(
        db, make_worker, "trial_stale", trial=True, name="Стажер Юрій"
    )

    with pytest.raises(HTTPException) as exc:
        await remove_worker(db, trainee_id, boss, mode="archive")

    assert exc.value.status_code == 409
    assert "архів" not in exc.value.detail.lower()
    assert "стажування не пройдено" in exc.value.detail.lower()


async def test_the_restore_is_filed_under_posts_and_never_says_archive(db, make_worker):
    boss = await make_worker(role="super_admin")
    trainee_id = await _failed_trainee(
        db, make_worker, "trial_filed", trial=True, name="Стажер Сергій"
    )

    await restore_worker(db, trainee_id, boss)

    lines = (
        (
            await db.execute(
                select(AdminActionLog).where(AdminActionLog.description.contains("Стажер Сергій"))
            )
        )
        .scalars()
        .all()
    )
    assert len(lines) == 1
    # Under the category the trial's own endings are written, so a reader
    # asking how somebody's internship went finds the whole story in one place.
    assert lines[0].action_type == "Посади"
    assert "архів" not in lines[0].description.lower()


async def test_a_leavers_start_date_is_frozen(db, make_worker):
    # A future date on somebody who has left makes `on_the_books()` true again:
    # they reappear in «Штат» beside the people who start next Monday, and the
    # 00:05 job then clears the reason they left without a word to anybody.
    boss = await make_worker(role="super_admin")
    leaver = await make_worker(role="worker")
    await remove_worker(db, leaver.id, boss, mode="archive")

    with pytest.raises(ConflictError) as refusal:
        await update_worker_profile(
            db,
            leaver.id,
            SpecUpdate(
                specialization=leaver.specialization,
                starts_on=today_kyiv() + timedelta(days=7),
                sent=("starts_on",),
            ),
            boss,
        )

    # The repair is the button that exists for it, named in the sentence.
    assert "Повернути" in refusal.value.detail


async def test_a_future_hire_may_still_have_their_start_date_moved(db, make_worker):
    # The same two columns and the case the field exists for: a hire entered
    # for next Monday waits in the archive with no reason on them.
    boss = await make_worker(role="super_admin")
    hire = await make_worker(role="worker")
    hire.archived_at = now_kyiv()
    hire.starts_on = today_kyiv() + timedelta(days=7)
    await db.flush()
    later = today_kyiv() + timedelta(days=14)

    await update_worker_profile(
        db,
        hire.id,
        SpecUpdate(specialization=hire.specialization, starts_on=later, sent=("starts_on",)),
        boss,
    )

    person = (await db.execute(select(Worker).where(Worker.id == hire.id))).scalar_one()
    assert person.starts_on == later


async def test_archiving_twice_is_refused(db, make_worker):
    boss = await make_worker(role="super_admin")
    leaver = await make_worker(role="worker")
    await remove_worker(db, leaver.id, boss, mode="archive")

    with pytest.raises(HTTPException) as exc:
        await remove_worker(db, leaver.id, boss, mode="archive")

    assert exc.value.status_code == 409


# --- the guards do not move ------------------------------------------------


async def test_the_rank_ladder_applies_to_archiving_too(db, make_worker):
    # Otherwise «В архів» would be a way around every check on «Видалити».
    foreman = await make_worker(role="sub_admin")
    director = await make_worker(role="super_admin")

    with pytest.raises(HTTPException) as exc:
        await remove_worker(db, director.id, foreman, mode="archive")

    assert exc.value.status_code == 403


async def test_nobody_archives_themselves(db, make_worker):
    director = await make_worker(role="super_admin")

    with pytest.raises(HTTPException) as exc:
        await remove_worker(db, director.id, director, mode="archive")

    assert exc.value.status_code == 400


async def test_an_unknown_mode_is_refused_rather_than_guessed(db, make_worker):
    boss = await make_worker(role="super_admin")
    leaver = await make_worker(role="worker")

    with pytest.raises(HTTPException) as exc:
        await remove_worker(db, leaver.id, boss, mode="hide")

    assert exc.value.status_code == 422


async def test_both_reasons_are_written_down(db, make_worker):
    boss = await make_worker(role="super_admin")
    archived = await make_worker(role="worker", full_name="Архів Андрій", unique_code="201")
    twice = await make_worker(role="worker", full_name="Двічі Дмитро", unique_code="202")

    await remove_worker(db, archived.id, boss, mode="archive")
    await remove_worker(db, twice.id, boss, mode="archive", reason=DUPLICATE)

    logs = (await db.execute(select(AdminActionLog))).scalars().all()
    texts = [log.description for log in logs]
    assert any("Архів Андрій" in t and "закріплено" in t for t in texts)
    assert any("Двічі Дмитро" in t and t.startswith(DUPLICATE_LINE) for t in texts)


# --- batch «Г5»: archiving splits off deletion -------------------------------
#
# «This person has left» lands on the HR manager's desk first, so she holds
# ARCHIVE_WORKERS now — and NOT delete_workers, because the archive is
# reversible and the deletion frees the payroll number for good. The route
# checks the right by mode, and the ladder still keeps management out of her
# reach in both directions.


async def test_hr_archives_and_restores_a_worker_from_the_panel(
    client, db, make_worker, auth_cookie
):
    hr = await make_worker(role="hr", tg_chat_id="2000001")
    leaver = await make_worker(role="worker", full_name="Сезонний Семен")
    leaver_id = leaver.id

    archived = await client.delete(
        f"/api/v1/admin/worker/{leaver_id}?mode=archive", headers=auth_cookie(hr)
    )
    assert archived.status_code == 200, archived.text
    assert archived.json()["data"]["mode"] == "archive"

    listed = await client.get("/api/v1/admin/workers/archived", headers=auth_cookie(hr))
    assert listed.status_code == 200, listed.text
    assert any(row["full_name"] == "Сезонний Семен" for row in listed.json()["data"])

    restored = await client.post(
        f"/api/v1/admin/worker/{leaver_id}/restore", headers=auth_cookie(hr)
    )
    assert restored.status_code == 200, restored.text
    db.expire_all()
    row = (await db.execute(select(Worker).where(Worker.id == leaver_id))).scalar_one()
    assert row.archived_at is None


async def test_hr_may_not_delete_outright(client, db, make_worker, auth_cookie):
    hr = await make_worker(role="hr", tg_chat_id="2000002")
    worker = await make_worker(role="worker", full_name="Цілий Прокіп")
    worker_id = worker.id

    res = await client.delete(
        f"/api/v1/admin/worker/{worker_id}?mode=delete", headers=auth_cookie(hr)
    )

    assert res.status_code == 422, res.text
    assert res.json()["detail"] == PEOPLE_ARE_NOT_DELETED
    db.expire_all()
    row = (await db.execute(select(Worker).where(Worker.id == worker_id))).scalar_one()
    assert row.archived_at is None


# --- «Ш-3»: a person is archived, never deleted -------------------------------


async def test_mode_delete_answers_the_rule_and_touches_nothing(
    client, db, make_worker, auth_cookie
):
    """Even the director: the row, its print journal and its photograph stay."""
    director = await make_worker(role="super_admin", tg_chat_id="2000010")
    person = await make_worker(role="worker", full_name="Лишається Лука")
    person_id = person.id
    db.add(PrintLog(worker_id=person_id, role="solderer", amount=3))
    db.add(WorkerPhoto(worker_id=person_id, full=b"f", thumb=b"t", version=1))
    await db.flush()

    res = await client.delete(
        f"/api/v1/admin/worker/{person_id}?mode=delete", headers=auth_cookie(director)
    )

    assert res.status_code == 422, res.text
    assert res.json()["detail"] == (
        "Людей не видаляють — архівуйте з причиною. Архівна картка зберігає всю історію людини"
    )
    db.expire_all()
    row = (await db.execute(select(Worker).where(Worker.id == person_id))).scalar_one()
    assert row.archived_at is None
    prints = (await db.execute(select(PrintLog).where(PrintLog.worker_id == person_id))).all()
    assert len(prints) == 1
    photos = (await db.execute(select(WorkerPhoto).where(WorkerPhoto.worker_id == person_id))).all()
    assert len(photos) == 1


async def test_no_mode_archives(client, db, make_worker, auth_cookie):
    """The default used to be the hard delete; a client that sends nothing archives."""
    director = await make_worker(role="super_admin", tg_chat_id="2000011")
    person = await make_worker(role="worker")
    person_id = person.id
    db.add(PrintLog(worker_id=person_id, role="solderer", amount=1))
    await db.flush()

    res = await client.delete(f"/api/v1/admin/worker/{person_id}", headers=auth_cookie(director))

    assert res.status_code == 200, res.text
    assert res.json()["data"]["mode"] == "archive"
    db.expire_all()
    row = (await db.execute(select(Worker).where(Worker.id == person_id))).scalar_one()
    assert row.archived_at is not None
    assert row.archive_reason == "dismissed"
    prints = (await db.execute(select(PrintLog).where(PrintLog.worker_id == person_id))).all()
    assert len(prints) == 1


async def test_a_duplicate_is_archived_with_its_reason_and_a_named_line(
    client, db, make_worker, auth_cookie
):
    """Since «Ш-6» `ck_workers_archive_reason` knows `duplicate`, so the reason
    is stored, and the journal line still says why in words."""
    director = await make_worker(role="super_admin", tg_chat_id="2000012")
    twice = await make_worker(role="worker", full_name="Двічі Записаний", unique_code="303")
    twice_id = twice.id

    res = await client.delete(
        f"/api/v1/admin/worker/{twice_id}?mode=archive&reason=duplicate",
        headers=auth_cookie(director),
    )

    assert res.status_code == 200, res.text
    db.expire_all()
    row = (await db.execute(select(Worker).where(Worker.id == twice_id))).scalar_one()
    assert row.archived_at is not None
    assert row.archive_reason == "duplicate"
    lines = (
        (
            await db.execute(
                select(WorkerJournalEntry).where(WorkerJournalEntry.worker_id == twice_id)
            )
        )
        .scalars()
        .all()
    )
    assert any(line.details.startswith("Архівовано як дубль реєстрації") for line in lines)
    plant = (await db.execute(select(AdminActionLog))).scalars().all()
    assert any(
        "Архівовано як дубль реєстрації" in log.description and "Двічі Записаний" in log.description
        for log in plant
    )


async def test_an_unknown_reason_is_refused(client, make_worker, auth_cookie):
    director = await make_worker(role="super_admin", tg_chat_id="2000013")
    person = await make_worker(role="worker")

    res = await client.delete(
        f"/api/v1/admin/worker/{person.id}?reason=whatever", headers=auth_cookie(director)
    )

    assert res.status_code == 422, res.text


async def test_delete_workers_alone_opens_nothing(client, db, make_worker, auth_cookie):
    """The dormant key: held without ARCHIVE_WORKERS it neither deletes nor archives."""
    holder = await make_worker(
        role="hr",
        tg_chat_id="2000014",
        granted_permissions=["delete_workers"],
        revoked_permissions=["archive_workers"],
    )
    person = await make_worker(role="worker")
    person_id = person.id

    deleting = await client.delete(
        f"/api/v1/admin/worker/{person_id}?mode=delete", headers=auth_cookie(holder)
    )
    archiving = await client.delete(
        f"/api/v1/admin/worker/{person_id}", headers=auth_cookie(holder)
    )

    assert deleting.status_code == 422, deleting.text
    assert archiving.status_code == 403, archiving.text
    assert "archive_workers" in archiving.json()["detail"]
    db.expire_all()
    row = (await db.execute(select(Worker).where(Worker.id == person_id))).scalar_one()
    assert row.archived_at is None


async def test_a_foreman_still_archives_his_leavers(client, db, make_worker, auth_cookie):
    """The split follows the capability: whoever could archive yesterday still can."""
    foreman = await make_worker(role="sub_admin", tg_chat_id="2000003")
    leaver = await make_worker(role="worker")

    res = await client.delete(
        f"/api/v1/admin/worker/{leaver.id}?mode=archive", headers=auth_cookie(foreman)
    )

    assert res.status_code == 200, res.text


async def test_hr_may_not_archive_management(client, make_worker, auth_cookie):
    """The ladder holds: the right opens the door, not the foremen behind it."""
    hr = await make_worker(role="hr", tg_chat_id="2000004")
    foreman = await make_worker(role="sub_admin", tg_chat_id="2000005")

    res = await client.delete(
        f"/api/v1/admin/worker/{foreman.id}?mode=archive", headers=auth_cookie(hr)
    )

    assert res.status_code == 403, res.text
    assert "архівувати керівництво" in res.json()["detail"]


async def test_hr_may_not_restore_management_either(client, db, make_worker, auth_cookie):
    """Restoring re-arms an account: the mirror of the guard on archiving."""
    boss = await make_worker(role="super_admin")
    hr = await make_worker(role="hr", tg_chat_id="2000006")
    foreman = await make_worker(role="sub_admin", tg_chat_id="2000007")
    foreman_id = foreman.id
    await remove_worker(db, foreman_id, boss, mode="archive")

    refused = await client.post(
        f"/api/v1/admin/worker/{foreman_id}/restore", headers=auth_cookie(hr)
    )
    assert refused.status_code == 403, refused.text
    assert "повертати керівництво" in refused.json()["detail"]

    allowed = await client.post(
        f"/api/v1/admin/worker/{foreman_id}/restore", headers=auth_cookie(boss)
    )
    assert allowed.status_code == 200, allowed.text
