"""«Оформлення» by date: the one writer, the one reader, «Діє з» («Ж-9», P-138 D3, D6).

A list by «Оформлення» for a past day is only right while the kind is read
from the dated table and never from today's card: on 02.11.2026 four people of
108 were already filed differently from their cards (P-138). These tests pin
the rule of the rates («the greatest `valid_from` not after the day; the
earliest row when the day precedes them all; «не вказано» with no row»), the
two writers in `admin_people`, the card's «Діє з» with its refusals, and that
nothing else reads or writes the table.

Since «Ж-11b» a date more than a week back is the director's or the
programmer's, so the acts that reach that far are walked by the director here;
who may reach how far is `test_employment_backdate.py`.
"""

import importlib.util
import random
import re
from collections import Counter
from datetime import date, timedelta
from pathlib import Path

import pytest
import pytest_asyncio
from fastapi import HTTPException
from sqlalchemy import delete, select

from api.routers.admin import SpecUpdate
from core.security import VIEW_AS_WRITE_REFUSAL
from core.timeutils import now_kyiv, to_kyiv, today_kyiv
from database.models import (
    AdminActionLog,
    Attendance,
    Shift,
    Worker,
    WorkerEmploymentKind,
    WorkerJournalEntry,
)
from services import admin_service, employment_history
from services.admin_people import EMPLOYMENT_KIND_REFUSAL
from services.employment_history import Entry, KindOnDay, kinds_on, resolve

pytestmark = pytest.mark.db

REGISTER = "/api/v1/admin/workers"
EXPORT_DAY = "/api/v1/director/export/attendance-by-employment"
CARD = "/api/v1/admin/worker/{id}/specialization"
BACKEND = Path(__file__).resolve().parents[1]
TABLE = re.compile(r"WorkerEmploymentKind|(?<![a-z_])worker_employment_kinds(?![a-z_])")


async def rows_of(db, worker_id: int) -> list[tuple[date, str | None]]:
    found = await db.execute(
        select(WorkerEmploymentKind.valid_from, WorkerEmploymentKind.kind)
        .where(WorkerEmploymentKind.worker_id == worker_id)
        .order_by(WorkerEmploymentKind.valid_from)
    )
    return [tuple(row) for row in found.all()]


@pytest_asyncio.fixture
async def fresh_redis_connections():
    """The session and the view-as mode live in Redis; a pooled connection must
    not outlive this test's event loop (`test_view_as.py`)."""
    from core.redis_client import redis_client

    await redis_client.connection_pool.disconnect()
    yield
    await redis_client.connection_pool.disconnect()


async def office_lines(db, worker_id: int) -> list[str]:
    found = await db.execute(
        select(WorkerJournalEntry.details)
        .where(
            WorkerJournalEntry.worker_id == worker_id, WorkerJournalEntry.action_type == "profile"
        )
        .order_by(WorkerJournalEntry.id)
    )
    return list(found.scalars().all())


def before_the_run(started: date) -> str:
    """P-154 B2 act 1, D < S, word for word."""
    return (
        f"Нинішнє оформлення діє з {started:%d.%m.%Y} - зміна не може бути раніше. "
        "Якщо помилкова сама ця дата, спершу виправте дату оформлення або скасуйте "
        "останню зміну."
    )


# --- the rule -----------------------------------------------------------------


class TestTheRule:
    async def test_the_greatest_valid_from_not_after_the_day(self):
        rows = [
            Entry(date(2026, 9, 5), "trainee"),
            Entry(date(2026, 9, 24), "unofficial"),
            Entry(date(2026, 10, 8), "official"),
        ]

        assert resolve(rows, date(2026, 9, 24)).kind == "unofficial"
        assert resolve(rows, date(2026, 10, 7)).kind == "unofficial"
        assert resolve(rows, date(2026, 11, 2)) == KindOnDay("official", None)

    async def test_a_day_before_every_row_takes_the_earliest(self):
        rows = [Entry(date(2026, 9, 5), "trainee"), Entry(date(2026, 9, 24), "official")]

        assert resolve(rows, date(2026, 8, 1)) == KindOnDay(
            "trainee", Entry(date(2026, 9, 24), "official")
        )

    async def test_nobody_with_no_row_is_not_given_one(self):
        assert resolve([], date(2026, 11, 2)) == KindOnDay(None, None)

    async def test_the_next_change_skips_a_row_that_repeats_the_kind(self):
        """A date correction adds a row of the same kind: it is not a change."""
        rows = [
            Entry(date(2026, 10, 1), "unofficial"),
            Entry(date(2026, 11, 1), "official"),
            Entry(date(2026, 11, 14), "official"),
            Entry(date(2026, 11, 15), None),
        ]

        assert resolve(rows, date(2026, 10, 20)).next_change == Entry(date(2026, 11, 1), "official")
        assert resolve(rows, date(2026, 11, 2)).next_change == Entry(date(2026, 11, 15), None)

    async def test_kinds_on_answers_every_pair_in_one_read(self, db, make_worker):
        changed = await make_worker("worker")
        never = await make_worker("worker")
        actor = await make_worker("hr")
        await employment_history.record(db, changed, "unofficial", date(2026, 9, 1), actor)
        await employment_history.record(db, changed, "official", date(2026, 11, 14), actor)
        days = [date(2026, 11, 2), date(2026, 11, 14)]

        held = await kinds_on(db, [changed.id, never.id, 0], days)

        assert held[(changed.id, days[0])] == KindOnDay(
            "unofficial", Entry(date(2026, 11, 14), "official")
        )
        assert held[(changed.id, days[1])] == KindOnDay("official", None)
        assert held[(never.id, days[0])] == KindOnDay(None, None)
        assert (0, days[0]) not in held

    async def test_a_second_write_on_one_date_replaces_the_first(self, db, make_worker):
        person = await make_worker("worker")
        actor = await make_worker("hr", full_name="Кадри Друга")
        await employment_history.record(db, person, "official", date(2026, 10, 21), None)
        await employment_history.record(db, person, "unofficial", date(2026, 10, 21), actor)

        found = (
            await db.execute(
                select(WorkerEmploymentKind).where(WorkerEmploymentKind.worker_id == person.id)
            )
        ).scalar_one()
        await db.refresh(found)
        assert (found.kind, found.set_by_name) == ("unofficial", "Кадри Друга")


# --- one writer, one reader ---------------------------------------------------


def test_nothing_but_employment_history_reads_or_writes_the_table():
    """D3: a second reader would be a second answer to which kind held on a day
    — the very thing a misfiled list comes from."""
    allowed = {
        BACKEND / "database" / "models.py",
        BACKEND / "services" / "employment_history.py",
        # «ДЛ-1b» (P-159 D6): the merge names the table only as rule keys and
        # moves a duplicate's rows by key when the kept card has none
        # (FILL_GAP) — it never reads which kind held on a day.
        BACKEND / "services" / "worker_merge.py",
    }
    offenders = []
    for path in BACKEND.rglob("*.py"):
        parts = path.relative_to(BACKEND).parts
        if parts[0] in {"tests", "alembic"} or path in allowed:
            continue
        code = [
            line
            for line in path.read_text(encoding="utf-8").splitlines()
            if not line.lstrip().startswith("#")
        ]
        # Constraint names («fk_worker_employment_kinds_…») are messages, not reads.
        if any(TABLE.search(line) for line in code):
            offenders.append(str(path.relative_to(BACKEND)))
    assert offenders == []


# --- the two writers ----------------------------------------------------------


class TestTheWriters:
    async def test_registration_writes_the_row_beside_the_column(
        self, client, db, make_worker, auth_cookie
    ):
        hr = await make_worker("hr")
        await db.commit()

        res = await client.post(
            REGISTER,
            json={"full_name": "Новенька Оформлена", "employment_kind": "trainee"},
            headers=auth_cookie(hr),
        )

        assert res.status_code in (200, 201), res.text
        person = (
            await db.execute(select(Worker).where(Worker.full_name == "Новенька Оформлена"))
        ).scalar_one()
        assert await rows_of(db, person.id) == [(today_kyiv(), "trainee")]

    async def test_a_hire_entered_ahead_is_filed_from_the_first_day(
        self, client, db, make_worker, auth_cookie
    ):
        hr = await make_worker("hr")
        await db.commit()
        monday = today_kyiv() + timedelta(days=5)

        res = await client.post(
            REGISTER,
            json={
                "full_name": "Майбутня Оформлена",
                "employment_kind": "official",
                "starts_on": monday.isoformat(),
            },
            headers=auth_cookie(hr),
        )

        assert res.status_code in (200, 201), res.text
        person = (
            await db.execute(select(Worker).where(Worker.full_name == "Майбутня Оформлена"))
        ).scalar_one()
        assert await rows_of(db, person.id) == [(monday, "official")]

    async def test_registration_without_a_kind_writes_nothing(
        self, client, db, make_worker, auth_cookie
    ):
        hr = await make_worker("hr")
        await db.commit()

        res = await client.post(
            REGISTER, json={"full_name": "Без Оформлення Тест"}, headers=auth_cookie(hr)
        )

        assert res.status_code in (200, 201), res.text
        person = (
            await db.execute(select(Worker).where(Worker.full_name == "Без Оформлення Тест"))
        ).scalar_one()
        assert await rows_of(db, person.id) == []

    async def test_a_change_without_a_date_counts_from_today(
        self, client, db, make_worker, auth_cookie
    ):
        hr = await make_worker("hr")
        person = await make_worker("worker", specialization="solderer")
        await db.commit()

        res = await client.put(
            CARD.format(id=person.id),
            json={"specialization": "solderer", "employment_kind": "official"},
            headers=auth_cookie(hr),
        )

        assert res.status_code == 200, res.text
        await db.refresh(person)
        assert (person.employment_kind, person.employment_kind_since) == ("official", today_kyiv())
        assert await rows_of(db, person.id) == [(today_kyiv(), "official")]
        assert any(
            f"оформлення: 'не вказано' на 'Офіційно' з {today_kyiv():%d.%m.%Y}" in line
            for line in await office_lines(db, person.id)
        )


# --- «Діє з», pass «Ж-9b» -----------------------------------------------------


class TestTheDateItCountsFrom:
    async def test_a_change_takes_an_earlier_day(self, client, db, make_worker, auth_cookie):
        boss = await make_worker("super_admin")
        person = await make_worker("worker", specialization="solderer")
        earlier = today_kyiv() - timedelta(days=13)
        await employment_history.record(
            db, person, "unofficial", earlier - timedelta(days=30), boss
        )
        person.employment_kind = "unofficial"
        person.employment_kind_since = earlier - timedelta(days=30)
        await db.commit()

        res = await client.put(
            CARD.format(id=person.id),
            json={
                "specialization": "solderer",
                "employment_kind": "official",
                "employment_kind_since": earlier.isoformat(),
            },
            headers=auth_cookie(boss),
        )

        assert res.status_code == 200, res.text
        await db.refresh(person)
        assert person.employment_kind_since == earlier
        assert (await rows_of(db, person.id))[-1] == (earlier, "official")
        assert any(
            f"оформлення: 'Неофіційно' на 'Офіційно' з {earlier:%d.%m.%Y}" in line
            for line in await office_lines(db, person.id)
        )

    async def test_never_a_later_day(self, client, db, make_worker, auth_cookie):
        hr = await make_worker("hr")
        person = await make_worker("worker", specialization="solderer")
        await db.commit()

        res = await client.put(
            CARD.format(id=person.id),
            json={
                "specialization": "solderer",
                "employment_kind": "official",
                "employment_kind_since": (today_kyiv() + timedelta(days=1)).isoformat(),
            },
            headers=auth_cookie(hr),
        )

        assert res.status_code == 422
        assert res.json()["detail"] == "Дата оформлення не може бути пізніше за сьогодні"
        assert await rows_of(db, person.id) == []

    async def test_not_before_the_current_run_starts(self, client, db, make_worker, auth_cookie):
        """P-154 B2 act 1: S ≤ D — the sentence names S and both ways out."""
        boss = await make_worker("super_admin")
        person = await make_worker("worker", specialization="solderer")
        previous = today_kyiv() - timedelta(days=11)
        await employment_history.record(db, person, "unofficial", previous, boss)
        person.employment_kind = "unofficial"
        person.employment_kind_since = previous
        await db.commit()

        res = await client.put(
            CARD.format(id=person.id),
            json={
                "specialization": "solderer",
                "employment_kind": "official",
                "employment_kind_since": (previous - timedelta(days=1)).isoformat(),
            },
            headers=auth_cookie(boss),
        )

        assert res.status_code == 422
        assert res.json()["detail"] == before_the_run(previous)
        await db.refresh(person)
        assert person.employment_kind == "unofficial"
        assert await rows_of(db, person.id) == [(previous, "unofficial")]

    async def test_a_date_alone_adds_a_row_and_a_line_and_edits_nothing(
        self, client, db, make_worker, auth_cookie
    ):
        boss = await make_worker("super_admin")
        person = await make_worker("worker", specialization="solderer")
        clicked = today_kyiv() - timedelta(days=2)
        paperwork = today_kyiv() - timedelta(days=15)
        await employment_history.record(db, person, "unofficial", date(2026, 1, 5), boss)
        await employment_history.record(db, person, "official", clicked, boss)
        person.employment_kind = "official"
        person.employment_kind_since = clicked
        await db.commit()

        res = await client.put(
            CARD.format(id=person.id),
            json={"specialization": "solderer", "employment_kind_since": paperwork.isoformat()},
            headers=auth_cookie(boss),
        )

        assert res.status_code == 200, res.text
        await db.refresh(person)
        assert person.employment_kind_since == paperwork
        assert await rows_of(db, person.id) == [
            (date(2026, 1, 5), "unofficial"),
            (paperwork, "official"),
            (clicked, "official"),
        ]
        assert (
            f"оформлення 'Офіційно': діє з {paperwork:%d.%m.%Y} (було з {clicked:%d.%m.%Y})"
            in (await office_lines(db, person.id))[-1]
        )
        held = await kinds_on(db, [person.id], [paperwork])
        assert held[(person.id, paperwork)].kind == "official"

    async def test_a_date_moves_later_with_no_run_before(
        self, client, db, make_worker, auth_cookie
    ):
        """Act 2 with no previous run: the earlier rows stay, because every earlier
        day already resolves to the kind; the built refusal is gone."""
        boss = await make_worker("super_admin")
        person = await make_worker("worker", specialization="solderer")
        since = today_kyiv() - timedelta(days=15)
        await employment_history.record(db, person, "official", since, boss)
        person.employment_kind = "official"
        person.employment_kind_since = since
        await db.commit()

        res = await client.put(
            CARD.format(id=person.id),
            json={
                "specialization": "solderer",
                "employment_kind_since": (since + timedelta(days=3)).isoformat(),
            },
            headers=auth_cookie(boss),
        )

        assert res.status_code == 200, res.text
        later = since + timedelta(days=3)
        await db.refresh(person)
        assert person.employment_kind_since == later
        assert await rows_of(db, person.id) == [(since, "official"), (later, "official")]
        assert (
            f"оформлення 'Офіційно': діє з {later:%d.%m.%Y} (було з {since:%d.%m.%Y})"
            in (await office_lines(db, person.id))[-1]
        )

    async def test_a_corrected_date_may_not_cross_the_change_before(
        self, client, db, make_worker, auth_cookie
    ):
        boss = await make_worker("super_admin")
        person = await make_worker("worker", specialization="solderer")
        before = today_kyiv() - timedelta(days=20)
        since = today_kyiv() - timedelta(days=5)
        await employment_history.record(db, person, "trainee", before, boss)
        await employment_history.record(db, person, "official", since, boss)
        person.employment_kind = "official"
        person.employment_kind_since = since
        await db.commit()

        res = await client.put(
            CARD.format(id=person.id),
            json={
                "specialization": "solderer",
                "employment_kind_since": (before - timedelta(days=1)).isoformat(),
            },
            headers=auth_cookie(boss),
        )

        assert res.status_code == 422
        assert res.json()["detail"] == (
            f"Раніше, {before:%d.%m.%Y}, оформлення вже змінювали - дата має бути пізнішою"
        )

    async def test_a_save_that_does_not_send_it_leaves_everything_alone(
        self, client, db, make_worker, auth_cookie
    ):
        hr = await make_worker("hr")
        person = await make_worker("worker", specialization="solderer")
        since = today_kyiv() - timedelta(days=4)
        await employment_history.record(db, person, "official", since, hr)
        person.employment_kind = "official"
        person.employment_kind_since = since
        await db.commit()

        res = await client.put(
            CARD.format(id=person.id),
            json={"specialization": "solderer", "employment_kind": "official"},
            headers=auth_cookie(hr),
        )

        assert res.status_code == 200, res.text
        await db.refresh(person)
        assert person.employment_kind_since == since
        assert await rows_of(db, person.id) == [(since, "official")]

    async def test_a_change_after_a_correction_counts_from_the_corrected_start(
        self, client, db, make_worker, auth_cookie
    ):
        """Review probe 2: the correction leaves the old start behind as a repeat;
        a change dated between the two is judged by the run's start, and the
        repeat takes the new kind, so no day after it hands the old kind back."""
        boss = await make_worker("super_admin")
        person = await make_worker("worker", specialization="solderer")
        t = today_kyiv()
        await employment_history.record(db, person, "unofficial", t - timedelta(days=60), boss)
        await employment_history.record(db, person, "official", t - timedelta(days=3), boss)
        person.employment_kind = "official"
        person.employment_kind_since = t - timedelta(days=3)
        await db.commit()
        headers = auth_cookie(boss)

        corrected = await client.put(
            CARD.format(id=person.id),
            json={
                "specialization": "solderer",
                "employment_kind_since": (t - timedelta(days=20)).isoformat(),
            },
            headers=headers,
        )
        changed = await client.put(
            CARD.format(id=person.id),
            json={
                "specialization": "solderer",
                "employment_kind": "trainee",
                "employment_kind_since": (t - timedelta(days=10)).isoformat(),
            },
            headers=headers,
        )

        assert corrected.status_code == 200, corrected.text
        assert changed.status_code == 200, changed.text
        await db.refresh(person)
        assert (person.employment_kind, person.employment_kind_since) == (
            "trainee",
            t - timedelta(days=10),
        )
        assert await rows_of(db, person.id) == [
            (t - timedelta(days=60), "unofficial"),
            (t - timedelta(days=20), "official"),
            (t - timedelta(days=10), "trainee"),
            (t - timedelta(days=3), "trainee"),
        ]
        days = [t - timedelta(days=15), t - timedelta(days=3), t]
        held = await kinds_on(db, [person.id], days)
        assert [held[(person.id, when)].kind for when in days] == [
            "official",
            "trainee",
            "trainee",
        ]

    async def test_a_change_before_the_corrected_start_is_refused(
        self, client, db, make_worker, auth_cookie
    ):
        boss = await make_worker("super_admin")
        person = await make_worker("worker", specialization="solderer")
        t = today_kyiv()
        await employment_history.record(db, person, "unofficial", t - timedelta(days=60), boss)
        await employment_history.record(db, person, "official", t - timedelta(days=20), boss)
        await employment_history.record(db, person, "official", t - timedelta(days=3), boss)
        person.employment_kind = "official"
        person.employment_kind_since = t - timedelta(days=20)
        await db.commit()

        res = await client.put(
            CARD.format(id=person.id),
            json={
                "specialization": "solderer",
                "employment_kind": "trainee",
                "employment_kind_since": (t - timedelta(days=25)).isoformat(),
            },
            headers=auth_cookie(boss),
        )

        assert res.status_code == 422
        assert res.json()["detail"] == before_the_run(t - timedelta(days=20))
        assert len(await rows_of(db, person.id)) == 3

    async def test_a_hire_who_has_not_started_is_not_refiled_before_the_first_day(
        self, client, db, make_worker, auth_cookie
    ):
        """Review probe 2b: the first day is the run's start; today is before it,
        and the sentence names the first day, not an «earlier change»."""
        hr = await make_worker("hr")
        person = await make_worker("worker", specialization="solderer")
        first_day = today_kyiv() + timedelta(days=4)
        person.starts_on = first_day
        await employment_history.record(db, person, "trainee", first_day, hr)
        person.employment_kind = "trainee"
        person.employment_kind_since = first_day
        await db.commit()
        headers = auth_cookie(hr)

        today = await client.put(
            CARD.format(id=person.id),
            json={
                "specialization": "solderer",
                "employment_kind": "official",
                "employment_kind_since": today_kyiv().isoformat(),
            },
            headers=headers,
        )
        undated = await client.put(
            CARD.format(id=person.id),
            json={"specialization": "solderer", "employment_kind": "official"},
            headers=headers,
        )

        assert today.status_code == 422
        assert today.json()["detail"] == (
            f"Перший робочий день - {first_day:%d.%m.%Y}: оформлення не може змінитися раніше"
        )
        assert undated.status_code == 200, undated.text
        assert await rows_of(db, person.id) == [(first_day, "official")]

    async def test_the_journal_rebuilds_the_rows_the_card_wrote(
        self, client, db, make_worker, auth_cookie
    ):
        """Review probe 4: the card's own lines, re-read by the migration's fill,
        give back the rows the card wrote -- the change inside a corrected run
        included."""
        boss = await make_worker("super_admin")
        person = await make_worker("worker", specialization="solderer")
        await db.commit()
        t = today_kyiv()
        steps = [
            {"employment_kind": "trainee", "employment_kind_since": t - timedelta(days=50)},
            {"employment_kind": "unofficial", "employment_kind_since": t - timedelta(days=30)},
            {"employment_kind_since": t - timedelta(days=35)},
            {"employment_kind": "official", "employment_kind_since": t - timedelta(days=32)},
            {"employment_kind": "trainee"},
            {"employment_kind": None},
            {"employment_kind": "official", "employment_kind_since": t - timedelta(days=1)},
        ]
        codes = []
        for step in steps:
            body = {
                key: value.isoformat() if isinstance(value, date) else value
                for key, value in step.items()
            }
            res = await client.put(
                CARD.format(id=person.id),
                json={"specialization": "solderer", **body},
                headers=auth_cookie(boss),
            )
            codes.append(res.status_code)
        live = await rows_of(db, person.id)
        spec = importlib.util.spec_from_file_location(
            "zh9_fill",
            BACKEND / "alembic" / "versions" / "f1c7a3e9b258_employment_kinds_by_date.py",
        )
        migration = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(migration)

        await db.execute(delete(WorkerEmploymentKind))
        connection = await db.connection()
        await connection.run_sync(migration._fill)

        assert codes == [200, 200, 200, 200, 200, 200, 422]
        assert live == [
            (t - timedelta(days=50), "trainee"),
            (t - timedelta(days=35), "unofficial"),
            (t - timedelta(days=32), "official"),
            (t - timedelta(days=30), "official"),
            (t, None),
        ]
        assert await rows_of(db, person.id) == live


# --- the office right -----------------------------------------------------------


class TestOnlyTheOfficeFilesPeople:
    """Review item 1: REGISTER_WORKERS without EXPORT_SALARY (a foreman) may not
    write «Оформлення» or «Діє з», nor read either out of a refusal."""

    async def filed_person(self, db, make_worker):
        person = await make_worker("worker", specialization="solderer")
        since = today_kyiv() - timedelta(days=10)
        await employment_history.record(db, person, "unofficial", date(2026, 1, 5), None)
        await employment_history.record(db, person, "official", since, None)
        person.employment_kind = "official"
        person.employment_kind_since = since
        await db.commit()
        return person, since

    @pytest.mark.parametrize(
        "sent",
        [
            {"employment_kind_since": 5},
            {"employment_kind_since": 30},
            {"employment_kind": "trainee"},
            {"employment_kind": "trainee", "employment_kind_since": 2},
            {"employment_kind": "official"},
        ],
    )
    async def test_a_foreman_is_refused_before_anything_is_read_or_written(
        self, client, db, make_worker, auth_cookie, sent
    ):
        foreman = await make_worker("sub_admin")
        person, since = await self.filed_person(db, make_worker)
        before = await rows_of(db, person.id)
        body = {
            key: (today_kyiv() - timedelta(days=value)).isoformat()
            if key.endswith("since")
            else value
            for key, value in sent.items()
        }

        res = await client.put(
            CARD.format(id=person.id),
            json={"specialization": "solderer", **body},
            headers=auth_cookie(foreman),
        )

        assert res.status_code == 403
        detail = res.json()["detail"]
        assert detail == EMPLOYMENT_KIND_REFUSAL
        for leak in ("Офіційно", "Неофіційно", f"{since:%d.%m.%Y}", "2026", "Раніше"):
            assert leak not in detail
        await db.refresh(person)
        assert (person.employment_kind, person.employment_kind_since) == ("official", since)
        assert await rows_of(db, person.id) == before
        assert await office_lines(db, person.id) == []

    async def test_a_foreman_still_saves_the_rest_of_the_card(
        self, client, db, make_worker, auth_cookie
    ):
        foreman = await make_worker("sub_admin")
        person, since = await self.filed_person(db, make_worker)

        res = await client.put(
            CARD.format(id=person.id),
            json={"specialization": "welder"},
            headers=auth_cookie(foreman),
        )

        assert res.status_code == 200, res.text
        await db.refresh(person)
        assert person.specialization == "welder"
        assert (person.employment_kind, person.employment_kind_since) == ("official", since)

    async def test_hr_holds_the_right(self, client, db, make_worker, auth_cookie):
        """Within the week «Ж-11b» leaves her; further back is the director's."""
        hr = await make_worker("hr")
        person = await make_worker("worker", specialization="solderer")
        since = today_kyiv() - timedelta(days=3)
        await employment_history.record(db, person, "official", since, None)
        person.employment_kind = "official"
        person.employment_kind_since = since
        await db.commit()
        earlier = since - timedelta(days=3)

        res = await client.put(
            CARD.format(id=person.id),
            json={"specialization": "solderer", "employment_kind_since": earlier.isoformat()},
            headers=auth_cookie(hr),
        )

        assert res.status_code == 200, res.text
        await db.refresh(person)
        assert person.employment_kind_since == earlier


# --- the three acts of P-154 B2 ---------------------------------------------------

UNDO = "/api/v1/admin/workers/{id}/employment-kind/undo"


async def filed(db, person, *rows: tuple[date, str | None], since: date | None = None) -> None:
    """Rows as given, oldest first; the card carries the newest, from `since` or its date."""
    for valid_from, kind in rows:
        await employment_history.record(db, person, kind, valid_from, None)
    person.employment_kind = rows[-1][1]
    person.employment_kind_since = (since or rows[-1][0]) if rows[-1][1] else None
    await db.commit()


class TestTheThreeActs:
    async def test_the_same_date_with_another_kind_names_the_right_kind(
        self, client, db, make_worker, auth_cookie
    ):
        """Act 1 with D = S: «the last change named the wrong kind»."""
        boss = await make_worker("super_admin")
        person = await make_worker("worker", specialization="solderer")
        t = today_kyiv()
        await filed(
            db, person, (t - timedelta(days=30), "unofficial"), (t - timedelta(days=10), "official")
        )

        res = await client.put(
            CARD.format(id=person.id),
            json={
                "specialization": "solderer",
                "employment_kind": "trainee",
                "employment_kind_since": (t - timedelta(days=10)).isoformat(),
            },
            headers=auth_cookie(boss),
        )

        assert res.status_code == 200, res.text
        await db.refresh(person)
        assert (person.employment_kind, person.employment_kind_since) == (
            "trainee",
            t - timedelta(days=10),
        )
        assert await rows_of(db, person.id) == [
            (t - timedelta(days=30), "unofficial"),
            (t - timedelta(days=10), "trainee"),
        ]
        assert res.json()["data"]["employment"] == {
            "employment_kind": "trainee",
            "employment_kind_since": (t - timedelta(days=10)).isoformat(),
            "employment_previous": {
                "kind": "unofficial",
                "since": (t - timedelta(days=30)).isoformat(),
            },
            # «Ж-11b»: the director has no floor, and this is not his own card.
            "employment_earliest_since": None,
            "employment_locked_reason": None,
        }

    async def test_the_previous_kind_on_the_same_date_is_a_cancel(
        self, client, db, make_worker, auth_cookie
    ):
        """K = prevK and D = S runs act 3, so the card's date comes out right."""
        hr = await make_worker("hr")
        person = await make_worker("worker", specialization="solderer")
        t = today_kyiv()
        await filed(db, person, (t - timedelta(days=30), "unofficial"), (t, "official"))

        res = await client.put(
            CARD.format(id=person.id),
            json={"specialization": "solderer", "employment_kind": "unofficial"},
            headers=auth_cookie(hr),
        )

        assert res.status_code == 200, res.text
        await db.refresh(person)
        assert (person.employment_kind, person.employment_kind_since) == (
            "unofficial",
            t - timedelta(days=30),
        )
        assert await rows_of(db, person.id) == [
            (t - timedelta(days=30), "unofficial"),
            (t, "unofficial"),
        ]
        assert (await office_lines(db, person.id))[-1].endswith(
            f"оформлення: скасовано зміну на 'Офіційно' з {t:%d.%m.%Y} - "
            f"знову 'Неофіційно' з {t - timedelta(days=30):%d.%m.%Y}"
        )

    async def test_a_date_typed_too_early_is_moved_later(
        self, client, db, make_worker, auth_cookie
    ):
        """Review probe 1, repaired: 07.10 typed for 06.11 — act 2 hands the days
        in between back to the previous kind."""
        boss = await make_worker("super_admin")
        person = await make_worker("worker", specialization="solderer")
        t = today_kyiv()
        typo, meant = t - timedelta(days=40), t - timedelta(days=10)
        await filed(db, person, (t - timedelta(days=60), "unofficial"), (typo, "official"))

        res = await client.put(
            CARD.format(id=person.id),
            json={"specialization": "solderer", "employment_kind_since": meant.isoformat()},
            headers=auth_cookie(boss),
        )

        assert res.status_code == 200, res.text
        await db.refresh(person)
        assert person.employment_kind_since == meant
        assert await rows_of(db, person.id) == [
            (t - timedelta(days=60), "unofficial"),
            (typo, "unofficial"),
            (meant, "official"),
        ]
        assert (
            f"оформлення 'Офіційно': діє з {meant:%d.%m.%Y} (було з {typo:%d.%m.%Y})"
            in (await office_lines(db, person.id))[-1]
        )
        days = [typo, meant - timedelta(days=1), meant]
        held = await kinds_on(db, [person.id], days)
        assert [held[(person.id, when)].kind for when in days] == [
            "unofficial",
            "unofficial",
            "official",
        ]

    async def test_an_earlier_date_takes_the_previous_runs_repeat_with_it(
        self, client, db, make_worker, auth_cookie
    ):
        """A previous run with a repeat (left by an earlier move later): moving
        «Діє з» before the repeat must not let the repeat hand the old kind back."""
        boss = await make_worker("super_admin")
        person = await make_worker("worker", specialization="solderer")
        t = today_kyiv()
        await filed(
            db,
            person,
            (t - timedelta(days=60), "unofficial"),
            (t - timedelta(days=40), "unofficial"),
            (t - timedelta(days=10), "official"),
        )

        res = await client.put(
            CARD.format(id=person.id),
            json={
                "specialization": "solderer",
                "employment_kind_since": (t - timedelta(days=50)).isoformat(),
            },
            headers=auth_cookie(boss),
        )

        assert res.status_code == 200, res.text
        assert await rows_of(db, person.id) == [
            (t - timedelta(days=60), "unofficial"),
            (t - timedelta(days=50), "official"),
            (t - timedelta(days=40), "official"),
            (t - timedelta(days=10), "official"),
        ]
        held = await kinds_on(db, [person.id], [t - timedelta(days=45)])
        assert held[(person.id, t - timedelta(days=45))].kind == "official"

    async def test_a_date_may_not_reach_the_previous_run(
        self, client, db, make_worker, auth_cookie
    ):
        """P < D′: the previous run's own first day is refused too."""
        boss = await make_worker("super_admin")
        person = await make_worker("worker", specialization="solderer")
        t = today_kyiv()
        await filed(
            db, person, (t - timedelta(days=20), "trainee"), (t - timedelta(days=5), "official")
        )

        res = await client.put(
            CARD.format(id=person.id),
            json={
                "specialization": "solderer",
                "employment_kind_since": (t - timedelta(days=20)).isoformat(),
            },
            headers=auth_cookie(boss),
        )

        assert res.status_code == 422
        assert res.json()["detail"] == (
            f"Раніше, {t - timedelta(days=20):%d.%m.%Y}, оформлення вже змінювали - "
            "дата має бути пізнішою"
        )

    async def test_a_correction_is_not_held_back_by_a_list_already_taken(
        self, client, db, make_worker, auth_cookie
    ):
        """P-154 B4: the day's list was downloaded; the correction still lands, and
        the next download files the person by it."""
        boss = await make_worker("super_admin")
        foreman = await make_worker("sub_admin")
        person = await make_worker("worker", specialization="solderer")
        t = today_kyiv()
        when = t - timedelta(days=20)
        await filed(
            db, person, (t - timedelta(days=60), "unofficial"), (t - timedelta(days=30), "official")
        )
        shift = Shift(foreman_id=foreman.id, date=when, status="closed", submitted_at=now_kyiv())
        db.add(shift)
        await db.flush()
        db.add(
            Attendance(shift_id=shift.id, worker_id=person.id, is_present=True, hours=9, minutes=0)
        )
        await db.commit()
        headers = auth_cookie(boss)
        params = [("date", str(when)), ("mode", "final"), ("employment", "official")]

        taken = await client.get(EXPORT_DAY, params=params, headers=headers)
        corrected = await client.put(
            CARD.format(id=person.id),
            json={
                "specialization": "solderer",
                "employment_kind_since": (t - timedelta(days=10)).isoformat(),
            },
            headers=headers,
        )
        again = await client.get(EXPORT_DAY, params=params, headers=headers)

        assert taken.status_code == 200, taken.text
        assert corrected.status_code == 200, corrected.text
        assert again.status_code == 404


class TestCancelTheLastChange:
    async def test_the_run_goes_back_and_the_card_is_answered(
        self, client, db, make_worker, auth_cookie
    ):
        boss = await make_worker("super_admin")
        person = await make_worker("worker", specialization="solderer")
        t = today_kyiv()
        await filed(
            db,
            person,
            (t - timedelta(days=60), "unofficial"),
            (t - timedelta(days=40), "official"),
            (t - timedelta(days=12), "official"),
            since=t - timedelta(days=40),
        )

        res = await client.post(UNDO.format(id=person.id), headers=auth_cookie(boss))

        assert res.status_code == 200, res.text
        assert res.json()["data"] == {
            "employment_kind": "unofficial",
            "employment_kind_since": (t - timedelta(days=60)).isoformat(),
            "employment_previous": None,
            "employment_earliest_since": None,
            "employment_locked_reason": None,
        }
        await db.refresh(person)
        assert (person.employment_kind, person.employment_kind_since) == (
            "unofficial",
            t - timedelta(days=60),
        )
        assert await rows_of(db, person.id) == [
            (t - timedelta(days=60), "unofficial"),
            (t - timedelta(days=40), "unofficial"),
            (t - timedelta(days=12), "unofficial"),
        ]
        line = (await office_lines(db, person.id))[-1]
        assert line == (
            f"Змінено профіль '{person.full_name}': оформлення: скасовано зміну на "
            f"'Офіційно' з {t - timedelta(days=40):%d.%m.%Y} - знову 'Неофіційно' з "
            f"{t - timedelta(days=60):%d.%m.%Y}"
        )
        logged = (
            await db.execute(
                select(AdminActionLog.description).where(AdminActionLog.description == line)
            )
        ).scalar_one_or_none()
        assert logged == line

    async def test_a_previous_run_before_the_records_is_named_without_a_date(
        self, client, db, make_worker, auth_cookie
    ):
        hr = await make_worker("hr")
        person = await make_worker("worker", specialization="solderer")
        t = today_kyiv()
        await filed(
            db,
            person,
            (employment_history.SINCE_BEFORE_RECORDS, "trainee"),
            (t - timedelta(days=3), "official"),
        )

        res = await client.post(UNDO.format(id=person.id), headers=auth_cookie(hr))

        assert res.status_code == 200, res.text
        assert res.json()["data"]["employment_kind_since"] is None
        assert (await office_lines(db, person.id))[-1].endswith(
            f"скасовано зміну на 'Офіційно' з {t - timedelta(days=3):%d.%m.%Y} - знову 'Стажер'"
        )

    async def test_the_first_kind_in_the_history_has_nothing_to_cancel(
        self, client, db, make_worker, auth_cookie
    ):
        hr = await make_worker("hr")
        person = await make_worker("worker", specialization="solderer")
        await filed(db, person, (today_kyiv() - timedelta(days=9), "official"))

        res = await client.post(UNDO.format(id=person.id), headers=auth_cookie(hr))

        assert res.status_code == 409
        assert res.json()["detail"] == (
            "Скасовувати нічого: це перше оформлення в історії. "
            "Щоб прибрати його, оберіть «не вказано»."
        )
        assert await office_lines(db, person.id) == []

    async def test_undo_then_redo_comes_back_to_the_same_rows(
        self, client, db, make_worker, auth_cookie
    ):
        boss = await make_worker("super_admin")
        person = await make_worker("worker", specialization="solderer")
        t = today_kyiv()
        await filed(
            db, person, (t - timedelta(days=30), "unofficial"), (t - timedelta(days=8), "official")
        )
        before = await rows_of(db, person.id)

        undone = await client.post(UNDO.format(id=person.id), headers=auth_cookie(boss))
        redone = await client.put(
            CARD.format(id=person.id),
            json={
                "specialization": "solderer",
                "employment_kind": "official",
                "employment_kind_since": (t - timedelta(days=8)).isoformat(),
            },
            headers=auth_cookie(boss),
        )

        assert undone.status_code == 200, undone.text
        assert redone.status_code == 200, redone.text
        assert await rows_of(db, person.id) == before

    @pytest.mark.parametrize(
        ("role", "detail"),
        [
            # REGISTER_WORKERS without EXPORT_SALARY: the save's own refusal,
            # raised before the row or its history is read.
            ("sub_admin", EMPLOYMENT_KIND_REFUSAL),
            # EXPORT_SALARY without REGISTER_WORKERS: the card's save gate stops
            # her at the route -- she may not undo what she may not set.
            ("accountant", None),
        ],
    )
    async def test_only_who_may_save_the_field_may_cancel(
        self, client, db, make_worker, auth_cookie, role, detail
    ):
        caller = await make_worker(role)
        person = await make_worker("worker", specialization="solderer")
        t = today_kyiv()
        await filed(
            db, person, (t - timedelta(days=30), "unofficial"), (t - timedelta(days=8), "official")
        )
        before = await rows_of(db, person.id)

        res = await client.post(UNDO.format(id=person.id), headers=auth_cookie(caller))

        assert res.status_code == 403, res.text
        if detail is not None:
            assert res.json()["detail"] == detail
        await db.refresh(person)
        assert person.employment_kind == "official"
        assert await rows_of(db, person.id) == before
        assert await office_lines(db, person.id) == []

    async def test_a_stranger_is_404(self, client, db, make_worker, auth_cookie):
        hr = await make_worker("hr")
        await db.commit()

        res = await client.post(UNDO.format(id=987654321), headers=auth_cookie(hr))

        assert res.status_code == 404

    async def test_refused_under_view_as(
        self, client, db, make_worker, device_cookie, fresh_redis_connections
    ):
        """A POST: the view-as mode refuses it before the route, so a cancel never
        names the viewed person as its author."""
        actor = await make_worker("programmer", full_name="Петренко Петро")
        hr = await make_worker("hr", full_name="Кадри Чужі")
        person = await make_worker("worker", specialization="solderer")
        t = today_kyiv()
        await filed(
            db, person, (t - timedelta(days=30), "unofficial"), (t - timedelta(days=8), "official")
        )
        headers = await device_cookie(actor)
        entered = await client.post(f"/api/v1/admin/view-as/{hr.id}", headers=headers)
        assert entered.status_code == 200, entered.text
        worn = {"Cookie": f"{headers['Cookie']}; view_as={entered.cookies.get('view_as')}"}

        res = await client.post(UNDO.format(id=person.id), headers=worn)

        assert res.status_code == 403
        assert res.json()["detail"] == VIEW_AS_WRITE_REFUSAL
        await db.refresh(person)
        assert person.employment_kind == "official"


class TestTheCardSaysWhatTheBaseHolds:
    async def test_the_roster_carries_the_previous_run_for_the_office_only(
        self, client, db, make_worker, auth_cookie
    ):
        hr = await make_worker("hr")
        foreman = await make_worker("sub_admin")
        person = await make_worker("worker", specialization="solderer")
        t = today_kyiv()
        await filed(
            db, person, (t - timedelta(days=30), "unofficial"), (t - timedelta(days=8), "official")
        )

        office = await client.get("/api/v1/admin/leaderboard", headers=auth_cookie(hr))
        floor = await client.get("/api/v1/admin/leaderboard", headers=auth_cookie(foreman))

        assert office.status_code == 200 and floor.status_code == 200
        mine = next(row for row in office.json()["data"] if row["id"] == person.id)
        assert mine["employment_previous"] == {
            "kind": "unofficial",
            "since": (t - timedelta(days=30)).isoformat(),
        }
        theirs = next(row for row in floor.json()["data"] if row["id"] == person.id)
        assert "employment_previous" not in theirs

    async def test_a_foremans_save_answers_no_office_block(
        self, client, db, make_worker, auth_cookie
    ):
        foreman = await make_worker("sub_admin")
        person = await make_worker("worker", specialization="solderer")
        await filed(db, person, (today_kyiv() - timedelta(days=8), "official"))

        res = await client.put(
            CARD.format(id=person.id),
            json={"specialization": "welder"},
            headers=auth_cookie(foreman),
        )

        assert res.status_code == 200, res.text
        assert "employment" not in res.json()["data"]


# --- the journal rebuilds the rows: generated sequences (P-154 B6) -----------------


def _the_fill():
    spec = importlib.util.spec_from_file_location(
        "zh9_fill_replay",
        BACKEND / "alembic" / "versions" / "f1c7a3e9b258_employment_kinds_by_date.py",
    )
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    return migration


async def test_generated_sequences_of_the_three_acts_rebuild_from_the_journal(db, make_worker):
    """For 200 sequences of the card's three acts on one person each (a fixed
    seed), the rows the migration's fill rebuilds from that person's journal
    lines equal the live rows as (valid_from, kind), and `kinds_on` agrees with
    them on every day from the first row to today. Refusals are part of the
    sequences: they write nothing, journal nothing, and must leave both alike.
    HR and the director take turns, so the week's floor («Ж-11b») refuses
    some acts and the director still reaches every date."""
    migration = _the_fill()
    hr = await make_worker("hr")
    boss = await make_worker("super_admin")
    await db.commit()
    rng = random.Random(154)  # noqa: S311 -- a fixed seed for a test, not a secret
    t = today_kyiv()
    choices = [t - timedelta(days=k) for k in (0, 1, 3, 7, 10, 14, 20, 30)]
    kinds = ["official", "unofficial", "trainee", None]
    outcomes: Counter[str] = Counter()

    for _ in range(200):
        person = await make_worker("worker", specialization="solderer")
        await db.commit()
        # A refusal rolls back and expires `person`; its id must not be lazy-loaded.
        person_id = person.id
        for _ in range(rng.randint(3, 7)):
            act = rng.choice(["change", "change", "move", "undo"])
            actor = rng.choice([hr, boss])
            try:
                if act == "undo":
                    await admin_service.undo_employment_change(db, person_id, actor)
                else:
                    body: dict = {"specialization": "solderer"}
                    if act == "change":
                        body["employment_kind"] = rng.choice(kinds)
                    if act == "move" or rng.random() < 0.7:
                        body["employment_kind_since"] = rng.choice(choices)
                    await admin_service.update_worker_profile(
                        db, person_id, SpecUpdate(**body), actor
                    )
                outcomes[f"{act} ok"] += 1
            except HTTPException as refused:
                await db.rollback()
                await db.refresh(hr)
                await db.refresh(boss)
                outcomes[f"{act} {refused.status_code}"] += 1
        await db.refresh(person)

        live = await rows_of(db, person.id)
        lines = (
            await db.execute(
                select(
                    WorkerJournalEntry.action_type,
                    WorkerJournalEntry.details,
                    WorkerJournalEntry.created_at,
                    WorkerJournalEntry.actor_name,
                )
                .where(WorkerJournalEntry.worker_id == person.id)
                .order_by(WorkerJournalEntry.created_at, WorkerJournalEntry.id)
            )
        ).all()
        rebuilt = migration._Person()
        for action_type, details, created_at, actor in lines:
            day = to_kyiv(created_at).date()
            assert migration._apply_line(rebuilt, action_type, details, day, (created_at, actor))
        replayed = [(valid_from, kind) for valid_from, (kind, *_) in sorted(rebuilt.rows.items())]
        assert replayed == live, (lines, live)
        if live:
            assert live[-1][1] == person.employment_kind
            entries = [Entry(valid_from, kind) for valid_from, kind in replayed]
            days = [live[0][0] + timedelta(days=n) for n in range((t - live[0][0]).days + 1)]
            held = await kinds_on(db, [person.id], days)
            assert [held[(person.id, when)].kind for when in days] == [
                resolve(entries, when).kind for when in days
            ]

    # The sequences reach every act and every refusal, not only the easy path.
    for seen in (
        "change ok",
        "move ok",
        "undo ok",
        "change 422",
        "move 422",
        "undo 409",
        "change 403",
        "move 403",
    ):
        assert outcomes[seen] > 0, outcomes
