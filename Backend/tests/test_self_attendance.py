"""«Моя явка»: the one timesheet write whose subject is the person writing it.

The rules being pinned here are the three the endpoint has no other way to
state — yourself, today, and only if the plant said so — plus the one thing
that decides whether any of it reaches payroll: the shift's status. The 17:40
export claims `closed` shifts and nothing else (services/export_job.py), so a
manager's day left in a draft nobody submits is a day that is never paid.
"""

import uuid

import pytest
from fastapi import BackgroundTasks
from sqlalchemy import select

from core.errors import ForbiddenError, ShiftStateError
from core.schemas import AttendanceItem, AttendanceUpdate, SyncShiftRequest
from core.timeutils import now_kyiv, today_kyiv
from database.models import AdminActionLog, Attendance, Shift, WorkerJournalEntry
from services import self_attendance
from services.foreman_service import get_or_create_shift, process_offline_sync, reopen_shift

pytestmark = pytest.mark.asyncio


def mark(hours: int = 7, minutes: int = 30, present: bool = True) -> AttendanceUpdate:
    return AttendanceUpdate(is_present=present, hours=hours, minutes=minutes)


async def own_row(db, worker):
    res = await db.execute(
        select(Attendance)
        .join(Shift, Shift.id == Attendance.shift_id)
        .where(Shift.foreman_id == worker.id, Attendance.worker_id == worker.id)
    )
    return res.scalar_one_or_none()


async def rows_in(db, shift_id: int) -> set[int]:
    res = await db.execute(select(Attendance.worker_id).where(Attendance.shift_id == shift_id))
    return {wid for wid in res.scalars().all() if wid is not None}


async def test_a_director_marking_himself_lands_in_a_shift_the_export_will_claim(db, make_worker):
    director = await make_worker("super_admin", can_mark_self=True)

    await self_attendance.mark_own_attendance(db, director, mark(hours=6, minutes=15))

    row = await own_row(db, director)
    assert row is not None
    assert (row.hours, row.minutes, row.is_present) == (6, 15, True)
    # Not an auto-self row: he decided, and the payroll merge must not let a
    # foreman's default nine hours quietly outrank what he said about himself.
    assert row.is_auto_self is False
    assert row.edited_by_id == director.id

    shift = (await db.execute(select(Shift).where(Shift.id == row.shift_id))).scalar_one()
    assert shift.date == today_kyiv()
    # The whole point: `draft` here would never reach the 17:40 export.
    assert shift.status == "closed"


async def test_marking_twice_corrects_the_day_rather_than_doubling_it(db, make_worker):
    senior = await make_worker("senior", can_mark_self=True)

    await self_attendance.mark_own_attendance(db, senior, mark(hours=4))
    state = await self_attendance.mark_own_attendance(db, senior, mark(hours=8))

    rows = (
        (await db.execute(select(Attendance).where(Attendance.worker_id == senior.id)))
        .scalars()
        .all()
    )
    assert len(rows) == 1
    assert rows[0].hours == 8
    assert state["hours"] == 8
    assert state["marked"] is True


async def test_a_foremans_own_shift_is_not_submitted_out_from_under_him(
    db, make_worker, make_shift
):
    """The case that decides the design: his crew's day is not his own.

    He has a draft open with people in it. Closing that shift because he said
    how long he was here would hand his whole statement in — hours before it is
    finished, and after that only a supervisor can reopen it.
    """
    foreman = await make_worker("sub_admin", can_mark_self=True)
    worker = await make_worker("worker")
    shift = await make_shift(foreman)
    # A row he actually marked («Х-10»: an untouched prefill is not a crew).
    db.add(
        Attendance(
            shift_id=shift.id,
            worker_id=worker.id,
            is_present=True,
            hours=9,
            edited_by_id=foreman.id,
        )
    )
    await db.flush()

    state = await self_attendance.mark_own_attendance(db, foreman, mark())

    await db.refresh(shift)
    assert shift.status == "draft"
    row = await own_row(db, foreman)
    assert row is not None and row.shift_id == shift.id
    assert state["crew_count"] == 1


async def test_a_self_marked_shift_takes_a_crew_only_through_reopen(db, make_worker):
    """The other half of the same rule, at the moment the two cases meet.

    He marks himself from the control panel at 08:00 with no crew entered yet,
    so the shift is closed and exportable. Until 02.10.2026 picking up the
    tablet put it back to draft and filled it with the whole roster — and a
    look that went no further left his mark hidden in a draft nobody handed in
    («ДФ-1»). Now a look changes nothing; the crew comes in through
    «Відкрити зміну для бригади», and the day goes back in with his mark.
    """
    foreman = await make_worker("sub_admin", can_mark_self=True, specialization="foreman")
    welder = await make_worker("worker", specialization="welder")

    await self_attendance.mark_own_attendance(db, foreman, mark())
    shift = (await db.execute(select(Shift).where(Shift.foreman_id == foreman.id))).scalar_one()
    shift_id = shift.id
    assert shift.status == "closed"

    # A look: the shift stays closed and holds his one row.
    await get_or_create_shift(foreman.unique_code, db)
    await db.refresh(shift)
    assert shift.status == "closed"
    assert await rows_in(db, shift_id) == {foreman.id}

    # The door: reopen, and the next look prefills the draft it leaves.
    await reopen_shift(db, shift_id, foreman, BackgroundTasks())
    await get_or_create_shift(foreman.unique_code, db)
    await db.refresh(shift)
    assert shift.status == "draft"
    assert await rows_in(db, shift_id) == {foreman.id, welder.id}
    log = (
        await db.execute(
            select(AdminActionLog.description).where(AdminActionLog.action_type == "Зміна")
        )
    ).scalar_one()
    assert log == f"Відкрито зміну для бригади після власної відмітки (зміна #{shift_id})"

    # His own mark is still his, and the submit takes the day with it.
    await process_offline_sync(
        SyncShiftRequest(
            shift_date=today_kyiv(),
            foreman_code=foreman.unique_code,
            attendances=[
                AttendanceItem(worker_id=foreman.id, is_present=True, hours=7, minutes=30),
                AttendanceItem(worker_id=welder.id, is_present=True, hours=9),
            ],
            work_logs=[],
        ),
        db,
        BackgroundTasks(),
        foreman,
    )
    await db.refresh(shift)
    assert shift.status == "closed" and shift.submitted_at is not None
    row = await own_row(db, foreman)
    assert row is not None and (row.hours, row.minutes) == (7, 30)


async def test_the_widget_is_told_when_the_mark_sits_in_a_draft(db, make_worker, make_shift):
    """«ДФ-1b»: a mark saved into a crew's draft is not on the board yet.

    The card used to say «saved» where the board said «unmarked». The shift's
    status rides with the state so the card can say why.
    """
    alone = await make_worker("super_admin", can_mark_self=True)
    state = await self_attendance.mark_own_attendance(db, alone, mark())
    assert state["shift_status"] == "closed"

    foreman = await make_worker("sub_admin", can_mark_self=True)
    shift = await make_shift(foreman)
    worker = await make_worker("worker")
    db.add(
        Attendance(
            shift_id=shift.id,
            worker_id=worker.id,
            is_present=False,
            hours=0,
            absence_reason="sick",
        )
    )
    await db.flush()
    state = await self_attendance.mark_own_attendance(db, foreman, mark())
    assert state["shift_status"] == "draft"
    assert state["crew_count"] == 1

    unmarked = await make_worker("super_admin", can_mark_self=True)
    assert (await self_attendance.own_attendance(db, unmarked))["shift_status"] is None


async def test_a_look_writes_nothing_into_an_exported_shift(db, make_worker, make_shift):
    """A worker registered after the export would otherwise gain nine hours in it."""
    foreman = await make_worker("sub_admin", specialization="foreman")
    shift = await make_shift(foreman, status="exported")
    shift_id = shift.id
    await make_worker("worker", specialization="welder")

    await get_or_create_shift(foreman.unique_code, db)

    await db.refresh(shift)
    assert shift.status == "exported"
    assert await rows_in(db, shift_id) == set()


async def test_a_submitted_shift_is_left_submitted(db, make_worker, make_shift):
    """`submitted_at` is what tells the two kinds of `closed` apart."""
    foreman = await make_worker("sub_admin", can_mark_self=True)
    from core.timeutils import now_kyiv

    shift = await make_shift(foreman, status="closed")
    shift.submitted_at = now_kyiv()
    await db.flush()

    await get_or_create_shift(foreman.unique_code, db)

    await db.refresh(shift)
    assert shift.status == "closed"


async def test_a_line_worker_is_refused_however_the_switch_is_set(db, make_worker):
    """Rank is the floor under the switch, not a second copy of it.

    A worker's day is recorded by whoever watched them work. `can_mark_self`
    exists to put somebody in their OWN roster, and on a `worker` card it was a
    control with nothing behind it (batch 2), and must not become a way in here.
    """
    worker = await make_worker("worker", can_mark_self=True)

    with pytest.raises(ForbiddenError):
        await self_attendance.mark_own_attendance(db, worker, mark())

    assert await own_row(db, worker) is None


async def test_a_manager_whose_switch_was_turned_off_is_refused(db, make_worker):
    senior = await make_worker("senior", can_mark_self=False)

    with pytest.raises(ForbiddenError):
        await self_attendance.mark_own_attendance(db, senior, mark())


async def test_hr_is_refused_however_the_switch_is_set(db, make_worker):
    """The one bundle above the floor that does not record its own day.

    `f1b6d3e9c257` turned the switch on for every rank at or above `senior`,
    which swept HR in with them. The owner drew the line by name on 28.08.2026
    («кроме ейчар менеджер»): HR keeps everybody else's calendar, and their own
    hours are not theirs to enter. Rank cannot express it — HR sits at 4,
    between the foreman at 3 and the director at 6, and both of those do mark
    themselves.
    """
    hr = await make_worker("hr", can_mark_self=True)

    with pytest.raises(ForbiddenError):
        await self_attendance.mark_own_attendance(db, hr, mark())

    assert await own_row(db, hr) is None


async def test_and_hr_is_told_so_rather_than_shown_a_form(db, make_worker):
    """Reading is not writing: the widget still says what the day holds.

    `allowed: false` with the real state, so «Моя явка» renders a sentence
    instead of a switch that would be refused on the way out.
    """
    hr = await make_worker("hr", can_mark_self=True)

    state = await self_attendance.own_attendance(db, hr)

    assert state["allowed"] is False
    assert state["marked"] is False


async def test_an_exported_day_is_refused_like_every_other_timesheet_write(
    db, make_worker, make_shift
):
    director = await make_worker("super_admin", can_mark_self=True)
    other = await make_worker("sub_admin")
    await make_shift(other, status="exported")

    with pytest.raises(ShiftStateError):
        await self_attendance.mark_own_attendance(db, director, mark())


async def test_the_mark_is_named_in_the_journal(db, make_worker):
    senior = await make_worker("senior", can_mark_self=True, full_name="Старший Олег")

    await self_attendance.mark_own_attendance(db, senior, mark(hours=5, minutes=0))

    logs = (
        (
            await db.execute(
                select(AdminActionLog).where(AdminActionLog.admin_name == senior.full_name)
            )
        )
        .scalars()
        .all()
    )
    assert len(logs) == 1
    assert logs[0].action_type == "Явка"
    assert "5 год" in logs[0].description


async def test_an_absent_day_records_no_hours(db, make_worker):
    senior = await make_worker("senior", can_mark_self=True)

    state = await self_attendance.mark_own_attendance(
        db, senior, mark(hours=9, minutes=0, present=False)
    )

    assert state["is_present"] is False
    row = await own_row(db, senior)
    assert row is not None and (row.hours, row.minutes) == (0, 0)


async def test_reading_the_day_says_what_is_allowed_without_writing_anything(db, make_worker):
    senior = await make_worker("senior", can_mark_self=False)

    state = await self_attendance.own_attendance(db, senior)

    assert state["allowed"] is False
    assert state["marked"] is False
    assert state["date"] == today_kyiv().isoformat()
    # Reading must not create the shift a write would have created.
    assert (
        await db.execute(select(Shift).where(Shift.foreman_id == senior.id))
    ).scalar_one_or_none() is None


async def test_somebody_elses_mark_for_me_is_not_mine_to_edit(db, make_worker, make_shift):
    """A foreman marked the director present. That row is the foreman's statement.

    It belongs to the foreman's shift, and «Моя явка» reads and writes only the
    row in the director's own — otherwise the widget would silently overwrite
    somebody's judgement about a colleague and call it a self-mark.
    """
    director = await make_worker("super_admin", can_mark_self=True)
    foreman = await make_worker("sub_admin")
    his_shift = await make_shift(foreman)
    db.add(Attendance(shift_id=his_shift.id, worker_id=director.id, is_present=True, hours=9))
    await db.flush()

    state = await self_attendance.own_attendance(db, director)
    assert state["marked"] is False

    await self_attendance.mark_own_attendance(db, director, mark(hours=3))

    theirs = (
        await db.execute(
            select(Attendance).where(
                Attendance.shift_id == his_shift.id, Attendance.worker_id == director.id
            )
        )
    ).scalar_one()
    assert theirs.hours == 9


async def test_the_route_writes_for_the_cookie_and_for_today(client, make_worker, auth_cookie):
    """No worker id and no date are expressible on the wire — that IS the guard."""
    senior = await make_worker("senior", can_mark_self=True)

    read = await client.get("/api/v1/auth/profile/attendance", headers=auth_cookie(senior))
    assert read.status_code == 200, read.text
    assert read.json()["attendance"] == {
        "date": today_kyiv().isoformat(),
        "allowed": True,
        "marked": False,
        "is_present": True,
        "hours": 9,
        "minutes": 0,
        "absence_reason": None,
        "locked": False,
        "marked_at": None,
        "shift_status": None,
        "crew_count": 0,
        # «ДФ-3»: a senior is below the supervisor rank — his own mark in the
        # book still goes with the hand-in.
        "own_never_waits": False,
        "draft_others": 0,
    }

    wrote = await client.put(
        "/api/v1/auth/profile/attendance",
        headers=auth_cookie(senior),
        json={
            "is_present": True,
            "hours": 8,
            "minutes": 15,
            "worker_id": 999,
            "date": "2020-01-01",
        },
    )
    assert wrote.status_code == 200, wrote.text
    body = wrote.json()["attendance"]
    assert (body["hours"], body["minutes"], body["marked"]) == (8, 15, True)
    assert body["date"] == today_kyiv().isoformat()


async def test_the_route_refuses_a_line_worker_with_a_sentence_he_can_act_on(
    client, make_worker, device_cookie
):
    worker = await make_worker("worker", can_mark_self=True)

    refused = await client.put(
        "/api/v1/auth/profile/attendance",
        headers=await device_cookie(worker),
        json={"is_present": True, "hours": 9, "minutes": 0},
    )

    assert refused.status_code == 403, refused.text
    assert "зверніться до керівництва" in refused.json()["detail"]


# ── «Ч-1»: the switch follows the post ──────────────────────────────────────
#
# The owner, 15.10.2026: a new senior solderer, senior welder or group leader
# starts with «Може відмічати себе» on; everybody else — the shift lead, HR,
# the brigadier, the line — starts with it off. The rule is one frozenset in
# `self_attendance`; what is pinned here is that every door onto a post reads
# it, and that the repair script touches exactly the rows it names.


class _NewCard:
    """What the router's payload looks like to `create_worker_manually`."""

    def __init__(self, full_name: str, specialization: str | None, phone: str | None = None):
        self.full_name = full_name
        self.specialization = specialization
        self.phone = phone
        self.email = None
        self.unique_code = None
        self.starts_on = None


def test_the_default_is_the_three_posts_the_owner_named():
    on = {"senior_solderer", "senior_welder", "group_leader"}
    off = {"shift_supervisor", "hr_manager", "solderer", "welder", "sub_admin", "director"}

    assert on == self_attendance.SELF_MARK_DEFAULT_POSTS
    assert all(self_attendance.default_can_mark_self(code) for code in on)
    assert not any(self_attendance.default_can_mark_self(code) for code in off)
    # No post at all is «Працівник», the line.
    assert self_attendance.default_can_mark_self(None) is False


@pytest.mark.parametrize(
    ("post", "expected"),
    [
        ("senior_solderer", True),
        ("senior_welder", True),
        ("group_leader", True),
        ("shift_supervisor", False),
        ("hr_manager", False),
        ("solderer", False),
        (None, False),
    ],
)
async def test_a_new_card_starts_with_its_posts_default(db, make_worker, post, expected):
    from services.admin_people import create_worker_manually

    registrar = await make_worker("programmer")
    suffix = str(post or "none").replace("_", " ").title().replace(" ", "")
    # A phone on every card: a password post refuses a card nobody could sign in to.
    phone = f"+38050{uuid.uuid4().int % 10_000_000:07d}"

    card = await create_worker_manually(
        db, _NewCard(f"Новий {suffix}", post, phone=phone), registrar
    )

    assert card.can_mark_self is expected


async def test_a_director_card_is_not_minted_at_the_door(db, make_worker):
    """«Директор» stood in the list above with False, and passed only on the
    «Працівник» floor an empty role snapshot gives every post bundle. Since
    «Ж-13» the door reads the bundles afresh, so post «Директор» is its real
    rank 6, which no registrar mints at the door, the programmer included. Its
    default stays covered by `test_the_default_is_the_three_posts_the_owner_named`."""
    from services.admin_people import create_worker_manually

    registrar = await make_worker("programmer")
    phone = f"+38050{uuid.uuid4().int % 10_000_000:07d}"

    with pytest.raises(ForbiddenError):
        await create_worker_manually(
            db, _NewCard("Новий Директор", "director", phone=phone), registrar
        )


async def test_hr_stays_refused_with_the_switch_on_whatever_its_post_says(db, make_worker):
    """The default never widens `may_mark_self`: the exclusion still decides."""
    hr = await make_worker("hr", specialization="hr_manager", can_mark_self=True)

    assert self_attendance.self_mark_is_offered(hr) is False
    with pytest.raises(ForbiddenError):
        await self_attendance.mark_own_attendance(db, hr, mark())


async def _post_bundle(db, code: str, rank: int) -> str:
    """A post's own hidden bundle, the way «Довідник посад» seeds one."""
    from core.role_registry import refresh_roles
    from database.models import Role

    db.add(
        Role(
            code=code,
            label_uk="HR-менеджер",
            rank=rank,
            display_order=900,
            is_builtin=False,
            is_management=True,
            long_session=True,
            is_post_base=True,
        )
    )
    await db.flush()
    await refresh_roles(db)
    return code


async def test_hr_on_her_posts_own_bundle_is_refused_with_the_switch_on(db, make_worker):
    """The owner, 16.10.2026 («Никогда сам»): HR never marks herself, by post too.

    The «HR-менеджер» post points at a hidden bundle of its own (`post_31` on
    the plant), which the roles set cannot see — so a new HR registered on the
    post sat at rank 4 above the floor and followed her switch. The post code
    is what excludes her now; a senior on the very same bundle stays offered.
    """
    from services.admin_leaderboard import get_leaderboard_data

    bundle = await _post_bundle(db, "post_931", rank=4)
    hr = await make_worker(bundle, specialization="hr_manager", can_mark_self=True)
    control = await make_worker(bundle, specialization="senior_solderer", can_mark_self=True)

    assert self_attendance.self_mark_is_offered(hr) is False
    assert self_attendance.may_mark_self(hr) is False
    with pytest.raises(ForbiddenError):
        await self_attendance.mark_own_attendance(db, hr, mark())
    assert await own_row(db, hr) is None
    assert self_attendance.self_mark_is_offered(control) is True

    # The card reads the same predicate: no switch is drawn on hers.
    rows = {row["id"]: row for row in await get_leaderboard_data(db)}
    assert rows[hr.id]["marks_own_hours"] is False
    assert rows[control.id]["marks_own_hours"] is True


async def test_the_post_exclusion_and_the_default_posts_never_meet():
    """A post whose switch starts on cannot be a post that never marks itself."""
    assert frozenset({"hr_manager", "accountant"}) == self_attendance.SELF_MARK_EXCLUDED_POSTS
    assert not self_attendance.SELF_MARK_DEFAULT_POSTS & self_attendance.SELF_MARK_EXCLUDED_POSTS
    assert self_attendance.default_can_mark_self("hr_manager") is False


async def test_a_trainee_promoted_onto_a_senior_post_gets_the_switch(db, make_worker):
    """`apply_post_rights` moves the bundle only, so the promotion sets the switch itself."""
    from types import SimpleNamespace

    from services import trainee_promotions

    boss = await make_worker("super_admin")
    trainee = await make_worker("worker", specialization="trainee", can_mark_self=False)
    promotion = SimpleNamespace(
        worker_id=trainee.id,
        qualifying_days=5,
        ended_on=today_kyiv(),
        resolved_at=None,
        resolved_by_id=None,
        resolved_by_name=None,
        chosen_spec=None,
        outcome=None,
    )

    await trainee_promotions._apply_promotion(
        db, promotion, "senior_solderer", actor=boss, actor_name=boss.full_name
    )

    assert trainee.specialization == "senior_solderer"
    assert trainee.can_mark_self is True
    lines = (
        (
            await db.execute(
                select(AdminActionLog.description).where(AdminActionLog.action_type == "Посади")
            )
        )
        .scalars()
        .all()
    )
    assert any(
        trainee.full_name in line and line.endswith("може відмічати себе: Так") for line in lines
    )


def _load_script():
    import importlib.util
    from pathlib import Path

    path = Path(__file__).resolve().parents[2] / "scripts" / "apply_self_mark_defaults.py"
    if not path.exists():
        pytest.skip("the repo's scripts/ is not here (the image carries Backend/ alone)")
    spec = importlib.util.spec_from_file_location("apply_self_mark_defaults", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


async def _seeded_cards(make_worker):
    """One row the script must flip and five it must leave exactly as they are."""
    return {
        "flip": await make_worker(
            "senior",
            specialization="senior_solderer",
            can_mark_self=False,
            full_name="Сеньйор Вимкнений",
        ),
        "already_on": await make_worker(
            "senior", specialization="senior_welder", can_mark_self=True
        ),
        "archived": await make_worker(
            "senior",
            specialization="group_leader",
            can_mark_self=False,
            archived_at=now_kyiv(),
        ),
        # The live management of «Х-M» keeps true; the script never reads another post.
        "shift_lead": await make_worker(
            "shift_lead", specialization="shift_supervisor", can_mark_self=True
        ),
        "hr": await make_worker("hr", specialization="hr_manager", can_mark_self=True),
        "solderer": await make_worker("worker", specialization="solderer", can_mark_self=False),
    }


async def test_the_defaults_script_dry_run_names_the_row_and_writes_nothing(db, make_worker):
    cards = await _seeded_cards(make_worker)
    script = _load_script()

    found = await self_attendance.cards_below_post_default(db)

    ids = {w.id for w in found}
    assert cards["flip"].id in ids
    assert ids.isdisjoint({c.id for k, c in cards.items() if k != "flip"})
    await db.refresh(cards["flip"])
    assert cards["flip"].can_mark_self is False
    line = script.report_line(cards["flip"].id, cards["flip"].unique_code, "senior_solderer")
    assert "<ПІБ>" in line and "Сеньйор" not in line and "Ні → Так" in line


async def test_the_defaults_script_apply_flips_only_that_row_and_journals_it(db, make_worker):
    cards = await _seeded_cards(make_worker)

    flipped = await self_attendance.apply_post_defaults(db)

    assert cards["flip"].id in {w.id for w in flipped}
    for card in cards.values():
        await db.refresh(card)
    assert cards["flip"].can_mark_self is True
    assert cards["already_on"].can_mark_self is True
    assert cards["archived"].can_mark_self is False
    assert cards["shift_lead"].can_mark_self is True
    assert cards["hr"].can_mark_self is True
    assert cards["solderer"].can_mark_self is False

    journal = (
        (
            await db.execute(
                select(WorkerJournalEntry.details).where(
                    WorkerJournalEntry.worker_id == cards["flip"].id
                )
            )
        )
        .scalars()
        .all()
    )
    assert journal == ["Змінено профіль 'Сеньйор Вимкнений': може відмічати себе: Так"]
    # A second run finds nothing: the script is safe to run twice.
    assert cards["flip"].id not in {w.id for w in await self_attendance.apply_post_defaults(db)}
