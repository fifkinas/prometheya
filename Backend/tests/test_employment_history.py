"""«Оформлення» by date: the one writer, the one reader, «Діє з» («Ж-9», P-138 D3, D6).

A list by «Оформлення» for a past day is only right while the kind is read
from the dated table and never from today's card: on 02.11.2026 four people of
108 were already filed differently from their cards (P-138). These tests pin
the rule of the rates («the greatest `valid_from` not after the day; the
earliest row when the day precedes them all; «не вказано» with no row»), the
two writers in `admin_people`, the card's «Діє з» with its refusals, and that
nothing else reads or writes the table.
"""

import re
from datetime import date, timedelta
from pathlib import Path

import pytest
from sqlalchemy import select

from core.timeutils import today_kyiv
from database.models import Worker, WorkerEmploymentKind, WorkerJournalEntry
from services import employment_history
from services.employment_history import Entry, KindOnDay, kinds_on, resolve

pytestmark = pytest.mark.db

REGISTER = "/api/v1/admin/workers"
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


async def office_lines(db, worker_id: int) -> list[str]:
    found = await db.execute(
        select(WorkerJournalEntry.details)
        .where(
            WorkerJournalEntry.worker_id == worker_id, WorkerJournalEntry.action_type == "profile"
        )
        .order_by(WorkerJournalEntry.id)
    )
    return list(found.scalars().all())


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
        hr = await make_worker("hr")
        person = await make_worker("worker", specialization="solderer")
        earlier = today_kyiv() - timedelta(days=13)
        await employment_history.record(db, person, "unofficial", earlier - timedelta(days=30), hr)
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
            headers=auth_cookie(hr),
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
        assert res.json()["detail"] == "«Діє з» не може бути пізніше за сьогодні"
        assert await rows_of(db, person.id) == []

    async def test_not_before_the_previous_change(self, client, db, make_worker, auth_cookie):
        """D6's sentence, word for word, with the previous change's date in it."""
        hr = await make_worker("hr")
        person = await make_worker("worker", specialization="solderer")
        previous = today_kyiv() - timedelta(days=11)
        await employment_history.record(db, person, "unofficial", previous, hr)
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
            headers=auth_cookie(hr),
        )

        assert res.status_code == 422
        assert res.json()["detail"] == (
            f"Раніше, {previous:%d.%m.%Y}, оформлення вже змінювали — дата має бути пізнішою"
        )
        await db.refresh(person)
        assert person.employment_kind == "unofficial"
        assert await rows_of(db, person.id) == [(previous, "unofficial")]

    async def test_a_date_alone_adds_a_row_and_a_line_and_edits_nothing(
        self, client, db, make_worker, auth_cookie
    ):
        hr = await make_worker("hr")
        person = await make_worker("worker", specialization="solderer")
        clicked = today_kyiv() - timedelta(days=2)
        paperwork = today_kyiv() - timedelta(days=15)
        await employment_history.record(db, person, "unofficial", date(2026, 1, 5), hr)
        await employment_history.record(db, person, "official", clicked, hr)
        person.employment_kind = "official"
        person.employment_kind_since = clicked
        await db.commit()

        res = await client.put(
            CARD.format(id=person.id),
            json={"specialization": "solderer", "employment_kind_since": paperwork.isoformat()},
            headers=auth_cookie(hr),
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

    async def test_a_date_may_not_move_later(self, client, db, make_worker, auth_cookie):
        """A later day would leave the older row saying the kind held all along."""
        hr = await make_worker("hr")
        person = await make_worker("worker", specialization="solderer")
        since = today_kyiv() - timedelta(days=15)
        await employment_history.record(db, person, "official", since, hr)
        person.employment_kind = "official"
        person.employment_kind_since = since
        await db.commit()

        res = await client.put(
            CARD.format(id=person.id),
            json={
                "specialization": "solderer",
                "employment_kind_since": (since + timedelta(days=3)).isoformat(),
            },
            headers=auth_cookie(hr),
        )

        assert res.status_code == 422
        assert res.json()["detail"] == (
            f"Оформлення «Офіційно» уже діє з {since:%d.%m.%Y} — "
            "дату можна перенести лише на раніше"
        )
        assert await rows_of(db, person.id) == [(since, "official")]

    async def test_a_corrected_date_may_not_cross_the_change_before(
        self, client, db, make_worker, auth_cookie
    ):
        hr = await make_worker("hr")
        person = await make_worker("worker", specialization="solderer")
        before = today_kyiv() - timedelta(days=20)
        since = today_kyiv() - timedelta(days=5)
        await employment_history.record(db, person, "trainee", before, hr)
        await employment_history.record(db, person, "official", since, hr)
        person.employment_kind = "official"
        person.employment_kind_since = since
        await db.commit()

        res = await client.put(
            CARD.format(id=person.id),
            json={
                "specialization": "solderer",
                "employment_kind_since": (before - timedelta(days=1)).isoformat(),
            },
            headers=auth_cookie(hr),
        )

        assert res.status_code == 422
        assert res.json()["detail"] == (
            f"Раніше, {before:%d.%m.%Y}, оформлення вже змінювали — дата має бути пізнішою"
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
