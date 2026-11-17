"""The card on the panel's chosen day («Р-27m», P-156).

The panel's date became a control, and the person card follows it. Two reads
learned an optional `day`:

- **the attendance history** answers every change whose `work_date` is that
  day, whenever it was made — a correction typed today about last week's day
  belongs to last week's card, not to today's;
- **the journal** answers the lines written within that Kyiv day, cut at the
  Kyiv midnight on both sides.

Both refuse a day still ahead in one Ukrainian sentence, and both answer
exactly as before without the parameter.
"""

from datetime import timedelta

import pytest

from core.timeutils import now_kyiv, start_of_day_kyiv, today_kyiv
from database.models import AttendanceHistory, WorkerJournalEntry
from services.director_attendance import DAY_AHEAD_REFUSAL

pytestmark = [pytest.mark.asyncio, pytest.mark.db]

HISTORY = "/api/v1/director/worker/{id}/attendance-history"
JOURNAL = "/api/v1/admin/worker/{id}/journal"


def _change(worker_id: int, work_date, created_at, details: str) -> AttendanceHistory:
    return AttendanceHistory(
        worker_id=worker_id,
        work_date=work_date,
        actor_name="Директор Іванов",
        action="override_all",
        details=details,
        created_at=created_at,
    )


def _line(worker_id: int, created_at, details: str) -> WorkerJournalEntry:
    return WorkerJournalEntry(
        worker_id=worker_id,
        actor_name="Кадровик Ольга",
        action_type="post",
        details=details,
        created_at=created_at,
    )


class TestTheHistoryByDay:
    async def test_a_change_made_today_about_last_week_answers_last_week(
        self, client, db, make_worker, auth_cookie
    ):
        foreman = await make_worker(role="sub_admin")
        person = await make_worker(role="worker")
        last_week = today_kyiv() - timedelta(days=7)
        db.add(_change(person.id, last_week, now_kyiv() - timedelta(hours=1), "про минулий"))
        db.add(_change(person.id, today_kyiv(), now_kyiv() - timedelta(hours=2), "про сьогодні"))
        await db.commit()

        then = await client.get(
            HISTORY.format(id=person.id),
            params={"day": last_week.isoformat()},
            headers=auth_cookie(foreman),
        )
        today = await client.get(
            HISTORY.format(id=person.id),
            params={"day": today_kyiv().isoformat()},
            headers=auth_cookie(foreman),
        )

        assert then.status_code == 200, then.text
        assert [row["details"] for row in then.json()["data"]] == ["про минулий"]
        assert [row["details"] for row in today.json()["data"]] == ["про сьогодні"]

    async def test_an_old_change_about_the_day_is_still_on_it(
        self, client, db, make_worker, auth_cookie
    ):
        """The 24-hour window is today's rule only: a chosen day shows every
        change about it, however long ago it was typed."""
        foreman = await make_worker(role="sub_admin")
        person = await make_worker(role="worker")
        day = today_kyiv() - timedelta(days=10)
        db.add(_change(person.id, day, now_kyiv() - timedelta(days=9), "давня корекція"))
        await db.commit()

        res = await client.get(
            HISTORY.format(id=person.id),
            params={"day": day.isoformat()},
            headers=auth_cookie(foreman),
        )

        assert [row["details"] for row in res.json()["data"]] == ["давня корекція"]

    async def test_without_the_day_it_is_still_the_last_24_hours(
        self, client, db, make_worker, auth_cookie
    ):
        foreman = await make_worker(role="sub_admin")
        person = await make_worker(role="worker")
        last_week = today_kyiv() - timedelta(days=7)
        db.add(_change(person.id, last_week, now_kyiv() - timedelta(hours=1), "щойно"))
        db.add(_change(person.id, last_week, now_kyiv() - timedelta(days=2), "позавчора"))
        await db.commit()

        res = await client.get(HISTORY.format(id=person.id), headers=auth_cookie(foreman))

        assert res.status_code == 200, res.text
        assert [row["details"] for row in res.json()["data"]] == ["щойно"]

    async def test_a_day_ahead_is_refused_in_words(self, client, db, make_worker, auth_cookie):
        foreman = await make_worker(role="sub_admin")
        person = await make_worker(role="worker")
        await db.commit()

        res = await client.get(
            HISTORY.format(id=person.id),
            params={"day": (today_kyiv() + timedelta(days=1)).isoformat()},
            headers=auth_cookie(foreman),
        )

        assert res.status_code == 422, res.text
        assert res.json()["detail"] == DAY_AHEAD_REFUSAL


class TestTheJournalByDay:
    async def test_the_day_is_cut_at_the_kyiv_midnight_on_both_sides(
        self, client, db, make_worker, auth_cookie
    ):
        director = await make_worker(role="super_admin")
        person = await make_worker(role="worker")
        day = today_kyiv() - timedelta(days=3)
        start = start_of_day_kyiv(day)
        end = start_of_day_kyiv(day + timedelta(days=1))
        second = timedelta(seconds=1)
        db.add(_line(person.id, start - second, "напередодні"))
        db.add(_line(person.id, start, "опівночі"))
        db.add(_line(person.id, end - second, "перед північчю"))
        db.add(_line(person.id, end, "наступного дня"))
        db.add(_change(person.id, day, start - second, "явка напередодні"))
        db.add(_change(person.id, day, start + timedelta(hours=9), "явка вдень"))
        db.add(_change(person.id, day, end, "явка наступного дня"))
        await db.commit()

        res = await client.get(
            JOURNAL.format(id=person.id),
            params={"day": day.isoformat()},
            headers=auth_cookie(director),
        )

        assert res.status_code == 200, res.text
        assert [row["details"] for row in res.json()["data"]] == [
            "перед північчю",
            "явка вдень",
            "опівночі",
        ]

    async def test_without_the_day_it_is_the_whole_journal(
        self, client, db, make_worker, auth_cookie
    ):
        director = await make_worker(role="super_admin")
        person = await make_worker(role="worker")
        db.add(_line(person.id, now_kyiv() - timedelta(days=40), "давно"))
        db.add(_line(person.id, now_kyiv() - timedelta(minutes=5), "щойно"))
        await db.commit()

        res = await client.get(JOURNAL.format(id=person.id), headers=auth_cookie(director))

        assert res.status_code == 200, res.text
        assert [row["details"] for row in res.json()["data"]] == ["щойно", "давно"]

    async def test_a_day_ahead_is_refused_in_words(self, client, db, make_worker, auth_cookie):
        director = await make_worker(role="super_admin")
        person = await make_worker(role="worker")
        await db.commit()

        res = await client.get(
            JOURNAL.format(id=person.id),
            params={"day": (today_kyiv() + timedelta(days=1)).isoformat()},
            headers=auth_cookie(director),
        )

        assert res.status_code == 422, res.text
        assert res.json()["detail"] == DAY_AHEAD_REFUSAL
