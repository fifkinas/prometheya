"""
The 17:00 conflict detector: the last warning before payroll disagreements harden.

Several foremen mark the same people independently; at 17:40 the export merges
those marks by a fixed rule (core/timesheet). This job runs every 10 minutes
inside the 17:00 hour and messages the involved foremen while a human can
still fix the disagreement. These tests pin who gets warned, when the job
stays silent, and that the warning names both versions of the truth.
"""

from datetime import datetime, time

import pytest

from core.timeutils import now_kyiv, today_kyiv
from database.models import Attendance
from services import conflict_watch

pytestmark = [pytest.mark.asyncio, pytest.mark.db]


class _Handle:
    """Hands the job the test's session instead of opening its own."""

    def __init__(self, session):
        self._session = session

    async def __aenter__(self):
        return self._session

    async def __aexit__(self, *exc):
        return False


class _FrozenDatetime(datetime):
    """datetime whose now() is pinned; everything else behaves normally."""

    frozen: datetime

    @classmethod
    def now(cls, tz=None):
        return cls.frozen


def _freeze_at(monkeypatch, hour: int, minute: int = 15) -> None:
    _FrozenDatetime.frozen = datetime.combine(
        today_kyiv(), time(hour, minute), tzinfo=conflict_watch.KYIV_TZ
    )
    monkeypatch.setattr(conflict_watch, "datetime", _FrozenDatetime)


@pytest.fixture
def captured(db, monkeypatch):
    """Wire the job to the test's session and capture what it sends."""
    calls = []

    async def capture(chat_ids, text, document=None):
        calls.append((set(chat_ids), text))

    monkeypatch.setattr(conflict_watch, "AsyncSessionLocal", lambda: _Handle(db))
    monkeypatch.setattr(conflict_watch, "notify_chats", capture)
    return calls


async def _two_shifts_about_one_worker(db, make_worker, make_shift, *, second_mark):
    """Two foremen, two closed shifts for today, one shared worker."""
    first_foreman = await make_worker(
        role="sub_admin", full_name="Бригадир Перший", tg_chat_id="111"
    )
    second_foreman = await make_worker(
        role="sub_admin", full_name="Бригадир Другий", tg_chat_id="222"
    )
    worker = await make_worker(role="worker", full_name="Спірний Працівник")
    shift_a = await make_shift(first_foreman, status="closed")
    shift_b = await make_shift(second_foreman, status="closed")

    db.add(
        Attendance(shift_id=shift_a.id, worker_id=worker.id, is_present=True, hours=9, minutes=0)
    )
    db.add(Attendance(shift_id=shift_b.id, worker_id=worker.id, **second_mark))
    await db.flush()
    return worker


async def test_silent_outside_the_1700_hour(db, make_worker, make_shift, captured, monkeypatch):
    await _two_shifts_about_one_worker(
        db,
        make_worker,
        make_shift,
        second_mark={"is_present": False, "hours": 0, "minutes": 0, "absence_reason": "sick"},
    )
    _freeze_at(monkeypatch, hour=12)

    await conflict_watch.check_and_spam_conflicts()

    assert captured == [], "outside 17:00-18:00 the detector must not spam anyone"


async def test_disagreeing_foremen_both_get_the_warning(
    db, make_worker, make_shift, captured, monkeypatch
):
    await _two_shifts_about_one_worker(
        db,
        make_worker,
        make_shift,
        second_mark={"is_present": False, "hours": 0, "minutes": 0, "absence_reason": "sick"},
    )
    _freeze_at(monkeypatch, hour=17)

    await conflict_watch.check_and_spam_conflicts()

    assert len(captured) == 1, "one conflict must produce exactly one message"
    chat_ids, text = captured[0]
    assert chat_ids == {"111", "222"}, "both involved foremen must be warned, nobody else"
    assert "Спірний Працівник" in text
    # The message must show both versions of the truth, attributed by name —
    # a foreman must see WHO disagrees with them and about what.
    assert "Присутній (9г 0хв)" in text and "Бригадир Перший" in text
    assert "Лікарняний" in text and "Бригадир Другий" in text


async def test_agreement_stays_silent(db, make_worker, make_shift, captured, monkeypatch):
    await _two_shifts_about_one_worker(
        db,
        make_worker,
        make_shift,
        second_mark={"is_present": True, "hours": 9, "minutes": 0},
    )
    _freeze_at(monkeypatch, hour=17)

    await conflict_watch.check_and_spam_conflicts()

    assert captured == [], "identical marks are not a conflict"


async def test_an_archived_person_stops_spamming_the_foremen(
    db, make_worker, make_shift, captured, monkeypatch
):
    """A disagreement about somebody who has left is nobody's to settle.

    The message says «НЕГАЙНО узгодьте дані до 18:00», and to obey it a foreman
    opens the tablet and re-marks the person. An archived person is on no
    roster, so there is no such row to touch — the alert arrived every evening
    asking for something the plant could not do, about four people who had left
    (owner, 27.08.2026). Their hours are untouched; only the demand stops.
    """
    worker = await _two_shifts_about_one_worker(
        db,
        make_worker,
        make_shift,
        second_mark={"is_present": False, "hours": 0, "minutes": 0, "absence_reason": "truancy"},
    )
    worker.archived_at = now_kyiv()
    await db.flush()
    _freeze_at(monkeypatch, hour=17)

    await conflict_watch.check_and_spam_conflicts()

    assert captured == [], "a conflict about an archived person cannot be acted on"


async def test_a_working_person_with_the_same_conflict_still_alerts(
    db, make_worker, make_shift, captured, monkeypatch
):
    """The control for the test above: the filter must not silence the job."""
    await _two_shifts_about_one_worker(
        db,
        make_worker,
        make_shift,
        second_mark={"is_present": False, "hours": 0, "minutes": 0, "absence_reason": "truancy"},
    )
    _freeze_at(monkeypatch, hour=17)

    await conflict_watch.check_and_spam_conflicts()

    assert len(captured) == 1, "an unarchived person's conflict must still be reported"
    assert "Спірний Працівник" in captured[0][1]


async def test_a_single_closed_shift_never_alerts(
    db, make_worker, make_shift, captured, monkeypatch
):
    foreman = await make_worker(role="sub_admin", tg_chat_id="111")
    worker = await make_worker(role="worker")
    shift = await make_shift(foreman, status="closed")
    db.add(Attendance(shift_id=shift.id, worker_id=worker.id, is_present=True, hours=9, minutes=0))
    await db.flush()
    _freeze_at(monkeypatch, hour=17)

    await conflict_watch.check_and_spam_conflicts()

    assert captured == [], "one foreman cannot disagree with themselves"
