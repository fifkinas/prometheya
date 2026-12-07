"""«ДЛ-1b» (P-159 D6–D8, D10, D11): two cards of one person become one; an empty card is removed.

One test per rule kind, each with the conflict that kind exists for; the
refusals (a blocker, a stale digest, the cards that are never merged); the
tombstone that keeps a number from being issued again; the empty card; and
the right. Every person here is invented.
"""

import json
import uuid
from datetime import datetime, time, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import delete, func, select

from core.errors import ConflictError, NotFoundError
from core.timeutils import KYIV_TZ, now_kyiv, today_kyiv
from database.models import (
    AdminActionLog,
    Attendance,
    AttendanceReset,
    DoorEvent,
    HikPerson,
    Offboarding,
    OffboardingStep,
    PaidDay,
    Payout,
    PremiumPaidDay,
    PremiumPayout,
    PresenceDay,
    Shift,
    TraineePromotion,
    VoidedAttendance,
    Worker,
    WorkerDistinctPair,
    WorkerEmploymentKind,
    WorkerJournalEntry,
    WorkerPayRate,
    WorkerRemoval,
    WorkerSession,
    WorkerUiSettings,
    WorkLog,
)
from services import similar_people, worker_merge
from services.admin_people import code_conflict_detail
from services.auth_service import get_next_worker_code_async
from services.foreman_service import on_the_floor_today
from services.removed_numbers import resolve_typed_number

pytestmark = pytest.mark.db

ADMIN = "/api/v1/admin"
SECRET_HASH = "$2b$12$" + "s" * 53


def day(n: int):
    return today_kyiv() - timedelta(days=n)


async def merged(db, removed: Worker, kept: Worker, actor: Worker) -> dict:
    """Preview, then merge with the preview's digest — the screen's two steps."""
    seen = await worker_merge.preview(db, removed.id, kept.id, actor)
    assert seen["blockers"] == [], seen["blockers"]
    return await worker_merge.merge(db, removed.id, kept.id, seen["digest"], actor)


async def tombstone(db, code: str) -> WorkerRemoval:
    return (
        await db.execute(select(WorkerRemoval).where(WorkerRemoval.unique_code == code))
    ).scalar_one()


async def gone(db, worker_id: int) -> bool:
    found = await db.execute(select(func.count()).select_from(Worker).where(Worker.id == worker_id))
    return found.scalar_one() == 0


async def counts(db, *ids: int) -> dict:
    """Rows per foreign key per card — what a refused merge may not change."""
    out = {}
    for key in worker_merge.MERGE_RULES:
        table, column = worker_merge._split(key)
        for worker_id in ids:
            found = await db.execute(
                select(func.count()).select_from(table).where(table.c[column] == worker_id)
            )
            out[(key, worker_id)] = found.scalar_one()
    return out


@pytest.fixture
def people(make_worker):
    async def _make():
        actor = await make_worker("programmer")
        foreman = await make_worker("sub_admin")
        kept = await make_worker(full_name="Ковальчук Остап Ілліч")
        removed = await make_worker(full_name="Ковальчук Остап")
        return actor, foreman, kept, removed

    return _make


# -- MARKS -------------------------------------------------------------------


async def test_marks_a_real_mark_beats_a_prefill_and_the_loser_is_voided_beside_the_kept_card(
    db, people, make_shift
):
    actor, foreman, kept, removed = await people()
    s1 = await make_shift(foreman, date=day(3))
    s2 = await make_shift(foreman, date=day(2))
    s3 = await make_shift(foreman, date=day(1))
    kept_prefill = Attendance(shift_id=s1.id, worker_id=kept.id, is_present=True, hours=9)
    removed_real = Attendance(
        shift_id=s1.id, worker_id=removed.id, is_present=True, hours=6, edited_by_id=foreman.id
    )
    removed_only = Attendance(
        shift_id=s2.id, worker_id=removed.id, is_present=True, hours=8, edited_by_id=foreman.id
    )
    kept_real = Attendance(
        shift_id=s3.id, worker_id=kept.id, is_present=True, hours=9, edited_by_id=foreman.id
    )
    removed_loser = Attendance(
        shift_id=s3.id, worker_id=removed.id, is_present=True, hours=4, edited_by_id=foreman.id
    )
    db.add_all([kept_prefill, removed_real, removed_only, kept_real, removed_loser])
    await db.flush()

    result = await merged(db, removed, kept, actor)

    marks = (
        await db.execute(
            select(Attendance.shift_id, Attendance.hours)
            .where(Attendance.worker_id == kept.id)
            .order_by(Attendance.shift_id)
        )
    ).all()
    assert [tuple(m) for m in marks] == [(s1.id, 6), (s2.id, 8), (s3.id, 9)]
    voided = (
        await db.execute(
            select(
                VoidedAttendance.original_id, VoidedAttendance.worker_id, VoidedAttendance.reason
            )
            .where(VoidedAttendance.original_id.in_([kept_prefill.id, removed_loser.id]))
            .order_by(VoidedAttendance.original_id)
        )
    ).all()
    assert [tuple(v) for v in voided] == sorted(
        [(kept_prefill.id, kept.id, "merge"), (removed_loser.id, kept.id, "merge")]
    )
    assert result["voided"] == 2
    assert await gone(db, removed.id)


async def test_a_locked_mark_beats_an_edited_one_both_ways_round_and_moves_with_its_lock(
    db, people, make_shift
):
    """A3: locked beats edited beats a prefill; a moved mark keeps lock, author and time."""
    actor, foreman, kept, removed = await people()
    s1 = await make_shift(foreman, date=day(4))
    s2 = await make_shift(foreman, date=day(3))
    locked_at, marked_at = now_kyiv() - timedelta(hours=5), now_kyiv() - timedelta(hours=6)
    # Shift 1: the duplicate's mark is locked, the kept card's only edited.
    removed_locked = Attendance(
        shift_id=s1.id,
        worker_id=removed.id,
        hours=7,
        edited_by_id=foreman.id,
        marked_at=marked_at,
        locked_at=locked_at,
        locked_by_id=actor.id,
    )
    kept_edited = Attendance(shift_id=s1.id, worker_id=kept.id, hours=9, edited_by_id=foreman.id)
    # Shift 2: the other way round.
    kept_locked = Attendance(
        shift_id=s2.id,
        worker_id=kept.id,
        hours=5,
        edited_by_id=foreman.id,
        locked_at=locked_at,
        locked_by_id=actor.id,
    )
    removed_edited = Attendance(
        shift_id=s2.id, worker_id=removed.id, hours=8, edited_by_id=foreman.id
    )
    db.add_all([removed_locked, kept_edited, kept_locked, removed_edited])
    await db.flush()

    await merged(db, removed, kept, actor)

    stayed = (
        await db.execute(
            select(
                Attendance.id,
                Attendance.hours,
                Attendance.edited_by_id,
                Attendance.marked_at,
                Attendance.locked_at,
                Attendance.locked_by_id,
            )
            .where(Attendance.worker_id == kept.id)
            .order_by(Attendance.shift_id)
        )
    ).all()
    assert [r.id for r in stayed] == [removed_locked.id, kept_locked.id]
    moved = stayed[0]
    assert (moved.hours, moved.edited_by_id, moved.locked_by_id) == (7, foreman.id, actor.id)
    assert (moved.marked_at, moved.locked_at) == (marked_at, locked_at)
    voided = await db.execute(
        select(VoidedAttendance.original_id, VoidedAttendance.reason)
        .where(VoidedAttendance.original_id.in_([kept_edited.id, removed_edited.id]))
        .order_by(VoidedAttendance.original_id)
    )
    assert [tuple(v) for v in voided] == sorted(
        [(kept_edited.id, "merge"), (removed_edited.id, "merge")]
    )


# -- the director's resets (A4) ----------------------------------------------


async def test_the_duplicates_resets_are_set_aside_never_moved(db, people, make_shift):
    """A moved reset would stop the kept card's prefill and drop its synced marks."""
    actor, foreman, kept, removed = await people()
    code = removed.unique_code
    shift = await make_shift(foreman, date=day(4))
    kept_mark = Attendance(shift_id=shift.id, worker_id=kept.id, hours=9, edited_by_id=foreman.id)
    db.add_all(
        [
            kept_mark,
            AttendanceReset(worker_id=removed.id, work_date=day(4), reset_by_name="Директор"),
            AttendanceReset(worker_id=removed.id, work_date=day(5), reset_by_name="Директор"),
        ]
    )
    await db.flush()

    seen = await worker_merge.preview(db, removed.id, kept.id, actor)
    days = f"{day(5).strftime('%d.%m.%Y')}, {day(4).strftime('%d.%m.%Y')}"
    assert seen["warnings"] == [worker_merge.RESETS_ASIDE_WARNING.format(dates=days)]
    assert seen["blockers"] == []
    await worker_merge.merge(db, removed.id, kept.id, seen["digest"], actor)

    resets = await db.execute(
        select(func.count())
        .select_from(AttendanceReset)
        .where(AttendanceReset.worker_id == kept.id)
    )
    assert resets.scalar_one() == 0
    assert (await db.get(Attendance, kept_mark.id)) is not None, "the kept card's mark stays"
    filed = (await tombstone(db, code)).plan["tables"]["attendance_resets.worker_id"]
    assert sorted(r["work_date"] for r in filed["aside"]) == [
        day(5).isoformat(),
        day(4).isoformat(),
    ]
    assert "moved" not in filed


async def test_a_merge_never_brings_a_mark_back_onto_a_day_the_director_reset(
    db, people, make_shift
):
    actor, foreman, kept, removed = await people()
    erased_day = await make_shift(foreman, date=day(6))
    other_day = await make_shift(foreman, date=day(5))
    db.add(AttendanceReset(worker_id=kept.id, work_date=day(6), reset_by_name="Директор"))
    on_erased = Attendance(
        shift_id=erased_day.id,
        worker_id=removed.id,
        hours=8,
        edited_by_id=foreman.id,
        locked_at=now_kyiv(),
        locked_by_id=actor.id,
    )
    elsewhere = Attendance(
        shift_id=other_day.id, worker_id=removed.id, hours=8, edited_by_id=foreman.id
    )
    db.add_all([on_erased, elsewhere])
    await db.flush()

    seen = await worker_merge.preview(db, removed.id, kept.id, actor)
    assert seen["warnings"] == [
        worker_merge.KEPT_RESET_WARNING.format(dates=day(6).strftime("%d.%m.%Y"))
    ]
    await worker_merge.merge(db, removed.id, kept.id, seen["digest"], actor)

    kept_marks = await db.execute(
        select(Attendance.id).where(Attendance.worker_id == kept.id).order_by(Attendance.id)
    )
    assert list(kept_marks.scalars()) == [elsewhere.id], "even a locked mark stays off that day"
    voided = await db.execute(
        select(VoidedAttendance.worker_id, VoidedAttendance.reason).where(
            VoidedAttendance.original_id == on_erased.id
        )
    )
    assert [tuple(v) for v in voided] == [(kept.id, "merge")]


# -- MOVE_KEEP_KEPT: the open trainee question (A8) --------------------------


def _promotion(worker: Worker, *, open_: bool) -> TraineePromotion:
    closed = (
        {}
        if open_
        else {
            "resolved_at": now_kyiv(),
            "resolved_by_name": "Директор",
            "outcome": "failed",
        }
    )
    return TraineePromotion(
        worker_id=worker.id,
        worker_name=worker.full_name,
        spec_code="trainee",
        qualifying_days=5,
        ended_on=day(2),
        **closed,
    )


async def test_an_open_trainee_question_moves_only_to_a_trainee_and_history_always_moves(
    db, people
):
    actor, _foreman, kept, removed = await people()
    code = removed.unique_code
    finished = _promotion(removed, open_=False)
    open_one = _promotion(removed, open_=True)
    db.add_all([finished, open_one])
    await db.flush()

    await merged(db, removed, kept, actor)  # the kept card is no trainee

    moved = await db.execute(
        select(TraineePromotion.id).where(TraineePromotion.worker_id == kept.id)
    )
    assert list(moved.scalars()) == [finished.id]
    filed = (await tombstone(db, code)).plan["tables"]["trainee_promotions.worker_id"]
    assert [row["id"] for row in filed["aside"]] == [open_one.id]


async def test_an_open_trainee_question_moves_to_a_kept_trainee_without_one(
    db, people, make_worker
):
    actor, _foreman, _kept, removed = await people()
    kept = await make_worker(specialization="trainee")
    open_one = _promotion(removed, open_=True)
    db.add(open_one)
    await db.flush()

    await merged(db, removed, kept, actor)

    owner = select(TraineePromotion.worker_id).where(TraineePromotion.id == open_one.id)
    assert (await db.execute(owner)).scalar_one() == kept.id


# -- FILL_GAP ----------------------------------------------------------------


async def test_fill_gap_never_changes_the_kept_cards_pay_or_employment_and_fills_what_it_lacks(
    db, people
):
    actor, _foreman, kept, removed = await people()
    phone = f"+38099{uuid.uuid4().int % 10**7:07d}"
    kept.email = f"kept-{uuid.uuid4().hex[:6]}@example.test"
    removed.email = f"dup-{uuid.uuid4().hex[:6]}@example.test"
    removed.phone = phone
    db.add_all(
        [
            WorkerPayRate(worker_id=kept.id, amount=Decimal("150"), valid_from=day(90)),
            WorkerPayRate(worker_id=removed.id, amount=Decimal("200"), valid_from=day(30)),
            WorkerEmploymentKind(worker_id=kept.id, kind="official", valid_from=day(90)),
            WorkerEmploymentKind(worker_id=removed.id, kind="trainee", valid_from=day(30)),
            WorkerUiSettings(worker_id=removed.id),
        ]
    )
    await db.flush()
    kept_email = kept.email

    result = await merged(db, removed, kept, actor)
    await db.refresh(kept)

    rates = (
        await db.execute(select(WorkerPayRate.amount).where(WorkerPayRate.worker_id == kept.id))
    ).scalars()
    assert list(rates) == [Decimal("150")]
    kinds = (
        await db.execute(
            select(WorkerEmploymentKind.kind).where(WorkerEmploymentKind.worker_id == kept.id)
        )
    ).scalars()
    assert list(kinds) == ["official"]
    settings = await db.get(WorkerUiSettings, kept.id)
    assert settings is not None, "a gap is filled: the kept card had no screen settings"
    assert kept.phone == phone
    assert kept.email == kept_email
    assert result["gained"] == ["Телефон"]


# -- REFUSE_ON_CONFLICT ------------------------------------------------------


async def _paid_day(db, worker: Worker, on) -> None:
    payout = Payout(
        worker_id=worker.id,
        worker_name=worker.full_name,
        rate_high=Decimal(200),
        rate_low=Decimal(160),
        total_amount=Decimal(1280),
    )
    db.add(payout)
    await db.flush()
    db.add(
        PaidDay(
            payout_id=payout.id,
            worker_id=worker.id,
            work_date=on,
            hours=Decimal(8),
            spec_code="solderer",
            amount=Decimal(1280),
        )
    )


async def _premium_day(db, worker: Worker, on) -> None:
    payout = PremiumPayout(
        worker_id=worker.id,
        date_from=on,
        date_to=on,
        base_amount=Decimal("120"),
        coefficient=Decimal("1.30"),
        amount=Decimal("156"),
        percent=Decimal("110.0"),
        days_count=1,
    )
    db.add(payout)
    await db.flush()
    db.add(
        PremiumPaidDay(
            payout_id=payout.id,
            worker_id=worker.id,
            day=on,
            percent=Decimal("110.0"),
            hours=Decimal("8"),
            rate_amount=Decimal("150"),
            delta_amount=Decimal("120"),
        )
    )


async def _led_shift(db, worker: Worker, on) -> None:
    db.add(Shift(foreman_id=worker.id, date=on, status="draft"))


async def _door_identity(db, worker: Worker, on) -> None:
    db.add(
        HikPerson(
            worker_id=worker.id,
            hik_code=f"E{uuid.uuid4().int % 10**7:07d}",
            status="active",
            attempts=0,
        )
    )


FAMILIES = {
    "paid_days": (_paid_day, "виплату за"),
    "premium_paid_days": (_premium_day, "премію за"),
    "shifts": (_led_shift, "зміну бригадира за"),
    "hik_persons": (_door_identity, "особу на дверях"),
}


@pytest.mark.parametrize("family", sorted(FAMILIES))
async def test_refuse_on_conflict_blocks_both_cards_holding_one_key(db, people, family):
    actor, _foreman, kept, removed = await people()
    plant, words = FAMILIES[family]
    await plant(db, kept, day(6))
    await plant(db, removed, day(6))
    await db.flush()

    seen = await worker_merge.preview(db, removed.id, kept.id, actor)
    assert any(words in blocker for blocker in seen["blockers"]), seen["blockers"]
    if family != "hik_persons":
        assert any(day(6).strftime("%d.%m.%Y") in b for b in seen["blockers"])
    with pytest.raises(ConflictError) as refused:
        await worker_merge.merge(db, removed.id, kept.id, seen["digest"], actor)
    assert refused.value.code == "merge_blocked"
    assert not await gone(db, removed.id)


async def test_refuse_on_conflict_moves_the_rows_when_nothing_clashes(db, people):
    actor, _foreman, kept, removed = await people()
    await _led_shift(db, kept, day(8))
    await _led_shift(db, removed, day(7))
    await _paid_day(db, removed, day(7))
    await db.flush()

    await merged(db, removed, kept, actor)

    shifts = (
        await db.execute(select(Shift.date).where(Shift.foreman_id == kept.id).order_by(Shift.date))
    ).scalars()
    assert list(shifts) == [day(8), day(7)]
    paid = await db.execute(
        select(func.count()).select_from(PaidDay).where(PaidDay.worker_id == kept.id)
    )
    assert paid.scalar_one() == 1


async def test_a_refused_merge_leaves_both_cards_untouched(db, people, make_shift):
    actor, foreman, kept, removed = await people()
    await _led_shift(db, kept, day(9))
    await _led_shift(db, removed, day(9))
    shift = await make_shift(foreman, date=day(10))
    db.add(Attendance(shift_id=shift.id, worker_id=removed.id, hours=8, edited_by_id=foreman.id))
    db.add(AttendanceReset(worker_id=removed.id, work_date=day(10), reset_by_name="Директор"))
    await db.flush()
    before = await counts(db, kept.id, removed.id)

    seen = await worker_merge.preview(db, removed.id, kept.id, actor)
    with pytest.raises(ConflictError):
        await worker_merge.merge(db, removed.id, kept.id, seen["digest"], actor)

    assert await counts(db, kept.id, removed.id) == before
    assert not await gone(db, removed.id)


# -- DROP --------------------------------------------------------------------


async def test_drop_ends_the_duplicates_sessions_and_keeps_the_kept_cards(db, people):
    actor, _foreman, kept, removed = await people()

    def session_of(worker: Worker) -> WorkerSession:
        return WorkerSession(
            worker_id=worker.id,
            jti=uuid.uuid4().hex,
            device_label="Телефон",
            created_at=now_kyiv(),
            last_seen_at=now_kyiv(),
            expires_at=now_kyiv() + timedelta(days=1),
        )

    db.add_all([session_of(removed), session_of(kept)])
    await db.flush()

    await merged(db, removed, kept, actor)

    sessions = await db.execute(
        select(WorkerSession.worker_id).where(WorkerSession.worker_id.in_([kept.id, removed.id]))
    )
    assert list(sessions.scalars()) == [kept.id]


# -- PAIRS: «Це інша людина» (A5) --------------------------------------------


def _pair(x: int, y: int, by: str = "Директор") -> WorkerDistinctPair:
    a, b = sorted((x, y))
    return WorkerDistinctPair(worker_a_id=a, worker_b_id=b, created_by_name=by)


async def _pairs_of(db, worker_id: int) -> set[tuple[int, int]]:
    rows = await db.execute(
        select(WorkerDistinctPair.worker_a_id, WorkerDistinctPair.worker_b_id).where(
            (WorkerDistinctPair.worker_a_id == worker_id)
            | (WorkerDistinctPair.worker_b_id == worker_id)
        )
    )
    return {tuple(r) for r in rows}


async def test_a_pair_is_repointed_to_the_kept_card_and_one_already_standing_is_not_doubled(
    db, people, make_worker
):
    actor, _foreman, kept, removed = await people()
    x, y = await make_worker(), await make_worker()
    db.add_all([_pair(removed.id, x.id), _pair(removed.id, y.id), _pair(kept.id, y.id)])
    await db.flush()

    seen = await worker_merge.preview(db, removed.id, kept.id, actor)
    assert seen["warnings"] == [] and seen["blockers"] == []
    await worker_merge.merge(db, removed.id, kept.id, seen["digest"], actor)

    assert await _pairs_of(db, kept.id) == {
        tuple(sorted((kept.id, x.id))),
        tuple(sorted((kept.id, y.id))),
    }
    assert await _pairs_of(db, removed.id) == set()


async def test_the_pair_of_the_two_cards_is_a_warning_and_goes_into_the_tombstone(db, people):
    actor, _foreman, kept, removed = await people()
    code = removed.unique_code
    pair = _pair(removed.id, kept.id, by="Кадровик Тест")
    db.add(pair)
    await db.flush()
    await db.refresh(pair)
    when = pair.created_at.strftime("%d.%m.%Y")

    seen = await worker_merge.preview(db, removed.id, kept.id, actor)
    assert seen["blockers"] == []
    assert seen["warnings"] == [worker_merge.PAIR_WARNING.format(who="Кадровик Тест", when=when)]
    await worker_merge.merge(db, removed.id, kept.id, seen["digest"], actor)

    assert await _pairs_of(db, kept.id) == set()
    tables = (await tombstone(db, code)).plan["tables"]
    filed = [
        row
        for key in tables
        if key.startswith("worker_distinct_pairs.worker_")
        for row in tables[key].get("aside", [])
    ]
    assert [row["id"] for row in filed] == [pair.id]


# -- OFFBOARDINGS ------------------------------------------------------------


async def test_an_open_checklist_blocks_and_a_finished_one_goes_into_the_tombstone(db, people):
    actor, _foreman, kept, removed = await people()
    open_one = Offboarding(worker_id=removed.id, archived_at=now_kyiv())
    db.add(open_one)
    await db.flush()

    seen = await worker_merge.preview(db, removed.id, kept.id, actor)
    assert any("відкритий лист звільнення" in b for b in seen["blockers"])

    open_one.status = "done"
    open_one.closed_at = now_kyiv()
    db.add(
        OffboardingStep(
            offboarding_id=open_one.id,
            title="Сесії завершено",
            kind="sessions",
            assignee_worker_id=actor.id,
            status="done",
            due_at=now_kyiv(),
            done_by_id=actor.id,
            done_at=now_kyiv(),
        )
    )
    await db.flush()
    code = removed.unique_code

    await merged(db, removed, kept, actor)

    left = await db.execute(
        select(func.count()).select_from(Offboarding).where(Offboarding.id == open_one.id)
    )
    assert left.scalar_one() == 0
    filed = (await tombstone(db, code)).plan["tables"]["offboardings.worker_id"]
    assert [row["status"] for row in filed["aside"]] == ["done"]
    assert [step["kind"] for step in filed["steps"]] == ["sessions"]


# -- the digest and the cards that are never merged --------------------------


async def test_a_mark_saved_between_the_preview_and_the_press_refuses_the_merge(
    db, people, make_shift
):
    actor, foreman, kept, removed = await people()
    shift = await make_shift(foreman, date=day(2))
    mark = Attendance(shift_id=shift.id, worker_id=removed.id, hours=8, edited_by_id=foreman.id)
    db.add(mark)
    await db.flush()
    seen = await worker_merge.preview(db, removed.id, kept.id, actor)

    mark.hours = 5
    await db.flush()

    with pytest.raises(ConflictError) as refused:
        await worker_merge.merge(db, removed.id, kept.id, seen["digest"], actor)
    assert refused.value.detail == "Дані змінилися — перегляньте ще раз"
    assert not await gone(db, removed.id)


async def test_the_creators_card_is_never_merged(db, people, monkeypatch):
    actor, _foreman, kept, removed = await people()
    monkeypatch.setattr(worker_merge, "FIRST_CREATOR_ID", removed.id)
    seen = await worker_merge.preview(db, removed.id, kept.id, actor)
    assert any("Творця" in b for b in seen["blockers"])


async def test_a_hidden_card_is_refused_and_unnamed_to_who_may_not_see_it(db, people, make_worker):
    actor, _foreman, kept, removed = await people()
    removed.is_hidden = True
    await db.flush()
    seen = await worker_merge.preview(db, removed.id, kept.id, actor)
    assert any("Прихована" in b for b in seen["blockers"])

    nobody = await make_worker()
    with pytest.raises(NotFoundError):
        await worker_merge.preview(db, removed.id, kept.id, nobody)


async def test_a_duplicate_with_manager_rights_the_kept_card_lacks_is_refused(
    db, people, make_worker
):
    actor, _foreman, kept, _removed = await people()
    manager = await make_worker("sub_admin")
    seen = await worker_merge.preview(db, manager.id, kept.id, actor)
    assert any("права керівника" in b for b in seen["blockers"])


async def test_an_archived_kept_card_is_restored_first(db, people):
    actor, _foreman, kept, removed = await people()
    kept.archived_at = now_kyiv()
    kept.archive_reason = "dismissed"
    await db.flush()
    seen = await worker_merge.preview(db, removed.id, kept.id, actor)
    assert seen["kept_archived"] is True
    assert any("спершу відновіть картку з архіву" in b for b in seen["blockers"])


# -- the tombstone -----------------------------------------------------------


async def test_the_number_is_never_issued_again_and_names_the_kept_card(db, people, make_worker):
    actor, _foreman, kept, _ = await people()
    code = await get_next_worker_code_async(db)
    removed = await make_worker(
        unique_code=code,
        full_name="Ковальчук О.",
        password_hash=SECRET_HASH,
        station_pin_hash=SECRET_HASH,
        station_pin_set_at=now_kyiv(),
        tg_chat_id="777000123",
    )

    result = await merged(db, removed, kept, actor)

    assert result["removed_code"] == code
    assert await get_next_worker_code_async(db) != code
    assert "більше не видається" in (await code_conflict_detail(db, code) or "")
    found = await resolve_typed_number(db, code)
    assert found is not None and found.id == kept.id
    filed = await tombstone(db, code)
    assert (filed.kind, filed.kept_worker_id, filed.removed_by_id) == ("merged", kept.id, actor.id)
    raw = json.dumps(filed.plan, ensure_ascii=False)
    for secret in (SECRET_HASH, "777000123", "password_hash", "station_pin_hash"):
        assert secret not in raw
    line = await db.execute(
        select(WorkerJournalEntry.details).where(WorkerJournalEntry.worker_id == kept.id)
    )
    assert any(f"№ {code}" in d for d in line.scalars())
    logged = await db.execute(
        select(func.count())
        .select_from(AdminActionLog)
        .where(AdminActionLog.description.contains(f"№ {code}"))
    )
    assert logged.scalar_one() == 1


async def test_the_tombstone_keeps_the_phone_and_the_email(db, people):
    """A7: personal, not secret — next to the card's other columns."""
    actor, _foreman, kept, removed = await people()
    code = removed.unique_code
    kept.phone = f"+38067{uuid.uuid4().int % 10**7:07d}"
    kept.email = f"kept-{uuid.uuid4().hex[:6]}@example.test"
    removed.phone = f"+38063{uuid.uuid4().int % 10**7:07d}"
    removed.email = f"dup-{uuid.uuid4().hex[:6]}@example.test"
    phone, email = removed.phone, removed.email
    await db.flush()

    await merged(db, removed, kept, actor)

    card = (await tombstone(db, code)).plan["card"]
    assert (card["phone"], card["email"]) == (phone, email)


async def test_an_archived_cards_number_never_resolves_to_somebody_elses_card(
    db, people, make_worker
):
    """A6: the tombstone is read only when NO card at all — archived, hidden — holds the number.

    Otherwise a station PIN typed with the archived person's number would sign
    in the card a tombstone of the same number points at.
    """
    _actor, _foreman, kept, _removed = await people()
    archived = await make_worker(archived_at=now_kyiv(), archive_reason="dismissed")
    hidden = await make_worker(is_hidden=True)
    for holder in (archived, hidden):
        db.add(WorkerRemoval(kind="merged", unique_code=holder.unique_code, kept_worker_id=kept.id))
    await db.flush()

    for holder in (archived, hidden):
        found = await resolve_typed_number(db, holder.unique_code)
        assert found is not None and found.id == holder.id
        # The print target's «on the floor today» filter misses the holder,
        # and still never falls through to the tombstone's kept card.
        assert await resolve_typed_number(db, holder.unique_code, *on_the_floor_today()) is None


async def test_a_card_without_a_number_files_no_code(db, people, make_worker):
    actor, _foreman, kept, _ = await people()
    removed = await make_worker(unique_code=None)

    result = await merged(db, removed, kept, actor)

    assert (result["removed_code"], result["claimed"]) == (None, None)
    filed = (
        await db.execute(select(WorkerRemoval).where(WorkerRemoval.removed_worker_id == removed.id))
    ).scalar_one()
    assert filed.unique_code is None and filed.plan["number"] is None


async def test_a_number_a_tombstone_already_claims_refuses_with_its_repair(db, people):
    """Unreachable through the allocator and the card form; the last guard stays."""
    actor, _foreman, kept, removed = await people()
    code = removed.unique_code
    db.add(WorkerRemoval(kind="empty", unique_code=code))
    await db.flush()
    sentence = worker_merge.NUMBER_CLAIMED.format(number=code)

    seen = await worker_merge.preview(db, removed.id, kept.id, actor)
    assert sentence in seen["blockers"]
    with pytest.raises(ConflictError) as refused:
        await worker_merge.remove_empty(db, removed.id, actor)
    assert refused.value.detail == sentence
    assert not await gone(db, removed.id)


async def test_the_kept_cards_presence_days_are_rebuilt_from_the_moved_door_events(db, people):
    """A8: `presence_days` are derived — set aside, then rebuilt by `presence.recompute_days`."""
    actor, _foreman, kept, removed = await people()
    code = removed.unique_code
    on = day(3)
    came = datetime.combine(on, time(8, 0), tzinfo=KYIV_TZ)
    went = datetime.combine(on, time(17, 0), tzinfo=KYIV_TZ)
    for moment, direction in ((came, "in"), (went, "out")):
        db.add(
            DoorEvent(
                source="manual",
                external_id=f"dl1b-{uuid.uuid4().hex[:12]}",
                occurred_at=moment,
                worker_id=removed.id,
                direction=direction,
                parsed=True,
            )
        )
    stale = PresenceDay(
        worker_id=removed.id, day=on, first_in=came, events_count=1, status="at_work"
    )
    db.add(stale)
    await db.flush()

    await merged(db, removed, kept, actor)

    rebuilt = (
        await db.execute(select(PresenceDay).where(PresenceDay.worker_id == kept.id))
    ).scalar_one()
    assert (rebuilt.day, rebuilt.events_count, rebuilt.status) == (on, 2, "closed")
    plan = (await tombstone(db, code)).plan
    assert [r["id"] for r in plan["tables"]["presence_days.worker_id"]["aside"]] == [stale.id]
    assert plan["presence_days_rebuilt"] == [on.isoformat()]


async def test_an_override_files_its_pair_once(db, make_worker):
    actor = await make_worker("programmer")
    first = await make_worker(full_name="Мельник Ірина")
    second = await make_worker(full_name="Мельник Ірина")
    other = similar_people.SimilarPerson(
        worker_id=first.id,
        full_name=first.full_name,
        unique_code=first.unique_code,
        specialization=None,
        archived=False,
        archive_reason=None,
        hidden=False,
        kind="same",
    )
    for _ in range(2):
        await similar_people.record_distinct_pair(
            db, worker_id=second.id, others=[other], actor=actor, act="create"
        )
    pairs = (
        await db.execute(
            select(WorkerDistinctPair.worker_a_id, WorkerDistinctPair.worker_b_id).where(
                WorkerDistinctPair.worker_b_id == max(first.id, second.id)
            )
        )
    ).all()
    assert [tuple(p) for p in pairs] == [(min(first.id, second.id), max(first.id, second.id))]


# -- the empty card ----------------------------------------------------------


async def test_an_empty_card_goes_with_its_absence_marks_and_prefills_voided(
    db, people, make_shift
):
    actor, foreman, _kept, removed = await people()
    code = removed.unique_code
    s1 = await make_shift(foreman, date=day(2))
    s2 = await make_shift(foreman, date=day(1))
    absent = Attendance(
        shift_id=s1.id, worker_id=removed.id, is_present=False, hours=0, edited_by_id=foreman.id
    )
    prefill = Attendance(shift_id=s2.id, worker_id=removed.id, is_present=True, hours=9)
    db.add_all(
        [absent, prefill, WorkerPayRate(worker_id=removed.id, amount=Decimal(1), valid_from=day(1))]
    )
    await db.flush()

    result = await worker_merge.remove_empty(db, removed.id, actor)

    assert result == {"removed_code": code, "claimed": code, "voided": 2}
    assert await gone(db, removed.id)
    voided = await db.execute(
        select(VoidedAttendance.reason).where(
            VoidedAttendance.original_id.in_([absent.id, prefill.id])
        )
    )
    assert list(voided.scalars()) == ["empty_card", "empty_card"]
    filed = await tombstone(db, code)
    assert (filed.kind, filed.kept_worker_id) == ("empty", None)


async def test_a_mark_without_a_shift_is_copied_to_the_voided_table_before_it_goes(db, people):
    """A8: `void_marks_by_id` joins the shift OUTER — never a delete without a copy."""
    actor, foreman, _kept, removed = await people()
    marked = now_kyiv() - timedelta(days=2)
    orphan = Attendance(
        shift_id=None,
        worker_id=removed.id,
        is_present=False,
        hours=0,
        edited_by_id=foreman.id,
        marked_at=marked,
    )
    db.add(orphan)
    await db.flush()

    await worker_merge.remove_empty(db, removed.id, actor)

    copy = (
        await db.execute(
            select(
                VoidedAttendance.shift_id, VoidedAttendance.work_date, VoidedAttendance.reason
            ).where(VoidedAttendance.original_id == orphan.id)
        )
    ).one()
    assert tuple(copy) == (None, marked.astimezone(KYIV_TZ).date(), "empty_card")
    assert await db.get(Attendance, orphan.id) is None


async def _worked_hour(db, worker, foreman, shift) -> None:
    db.add(Attendance(shift_id=shift.id, worker_id=worker.id, hours=1, edited_by_id=foreman.id))


async def _output(db, worker, foreman, shift) -> None:
    db.add(
        WorkLog(
            shift_id=shift.id,
            worker_id=worker.id,
            battery_name="PRO-1",
            amount=1,
            task_type="solder",
        )
    )


async def _pay(db, worker, foreman, shift) -> None:
    db.add(Payout(worker_id=worker.id, worker_name=worker.full_name, total_amount=Decimal(100)))


async def _door(db, worker, foreman, shift) -> None:
    db.add(
        DoorEvent(
            source="manual",
            external_id=f"dl1b-{uuid.uuid4().hex[:12]}",
            occurred_at=now_kyiv(),
            worker_id=worker.id,
            direction="in",
        )
    )


HOLDS = {
    "worked hour": (_worked_hour, "відпрацьовані години"),
    "output": (_output, "виробіток бригадирської книги"),
    "pay": (_pay, "виплати"),
    "door event": (_door, "події дверей"),
}


@pytest.mark.parametrize("what", sorted(HOLDS))
async def test_a_card_that_holds_what_a_person_did_is_refused_with_the_list(
    db, people, make_shift, what
):
    actor, foreman, _kept, removed = await people()
    shift = await make_shift(foreman, date=day(1))
    plant, label = HOLDS[what]
    await plant(db, removed, foreman, shift)
    await db.flush()

    with pytest.raises(ConflictError) as refused:
        await worker_merge.remove_empty(db, removed.id, actor)

    assert refused.value.code == "empty_refused"
    assert {"label": label, "count": 1} in refused.value.extra["holds"]
    assert "об'єднайте" in refused.value.detail and "архів" in refused.value.detail
    assert not await gone(db, removed.id)


# -- the routes and the right ------------------------------------------------


async def test_a_senior_is_refused_all_three_routes(client, make_worker, auth_cookie):
    """«ДЛ-2»: the director holds the right since 06.12.2026; a senior never
    does (the owner's «кроме старших»), so he is who meets the 403 now."""
    senior = await make_worker("senior")
    kept = await make_worker()
    removed = await make_worker()
    headers = auth_cookie(senior)

    preview = await client.get(
        f"{ADMIN}/workers/{removed.id}/merge-preview", params={"into": kept.id}, headers=headers
    )
    merge = await client.post(
        f"{ADMIN}/workers/{removed.id}/merge",
        json={"into": kept.id, "digest": "x"},
        headers=headers,
    )
    empty = await client.post(f"{ADMIN}/workers/{removed.id}/remove-empty", headers=headers)

    assert (preview.status_code, merge.status_code, empty.status_code) == (403, 403, 403)


async def test_the_programmer_previews_and_merges_through_the_routes(
    db, client, make_worker, auth_cookie
):
    programmer = await make_worker("programmer")
    kept = await make_worker()
    removed = await make_worker()
    headers = auth_cookie(programmer)

    preview = await client.get(
        f"{ADMIN}/workers/{removed.id}/merge-preview", params={"into": kept.id}, headers=headers
    )
    assert preview.status_code == 200, preview.text
    data = preview.json()["data"]
    assert data["removed"]["id"] == removed.id and data["blockers"] == []

    stale = await client.post(
        f"{ADMIN}/workers/{removed.id}/merge",
        json={"into": kept.id, "digest": "0" * 64},
        headers=headers,
    )
    assert stale.status_code == 409
    assert stale.json()["detail"] == "Дані змінилися — перегляньте ще раз"

    done = await client.post(
        f"{ADMIN}/workers/{removed.id}/merge",
        json={"into": kept.id, "digest": data["digest"]},
        headers=headers,
    )
    assert done.status_code == 200, done.text
    assert done.json()["data"]["kept_id"] == kept.id
    assert await gone(db, removed.id)


async def test_a_panel_opened_across_a_merge_answers_the_sentence_not_a_500(
    client, make_worker, auth_cookie, monkeypatch
):
    """P-159 R2: `get_or_create_shift` read the roster, then the act deleted a
    card on it before the default rows went in. The insert meets the card's
    foreign key; the panel answers A2's 409, never the generic 500."""
    from services import foreman_service

    foreman = await make_worker("sub_admin")
    gone = await make_worker("worker")
    real_roster = foreman_service.get_allowed_workers

    async def roster_then_the_merge_commits(session, reader):
        people = await real_roster(session, reader)
        assert any(w.id == gone.id for w in people)
        await session.execute(delete(Worker).where(Worker.id == gone.id))
        return people

    monkeypatch.setattr(foreman_service, "get_allowed_workers", roster_then_the_merge_commits)
    resp = await client.get("/api/v1/foreman/shift/current", headers=auth_cookie(foreman))

    assert resp.status_code == 409, resp.text
    assert resp.json() == {
        "detail": "Картку цієї людини щойно об’єднано з іншою або видалено — оновіть сторінку"
    }
