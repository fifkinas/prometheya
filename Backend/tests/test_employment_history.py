"""«Оформлення» by date: the one writer, the one reader, «Діє з» («Ж-9», P-138 D3, D6).

A list by «Оформлення» for a past day is only right while the kind is read
from the dated table and never from today's card: on 02.11.2026 four people of
108 were already filed differently from their cards (P-138). These tests pin
the rule of the rates («the greatest `valid_from` not after the day; the
earliest row when the day precedes them all; «не вказано» with no row»), the
two writers in `admin_people`, the card's «Діє з» with its refusals, and that
nothing else reads or writes the table.
"""

import importlib.util
import re
from datetime import date, timedelta
from pathlib import Path

import pytest
from sqlalchemy import delete, select

from core.timeutils import today_kyiv
from database.models import Worker, WorkerEmploymentKind, WorkerJournalEntry
from services import employment_history
from services.admin_people import EMPLOYMENT_KIND_REFUSAL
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

    async def test_a_change_after_a_correction_counts_from_the_corrected_start(
        self, client, db, make_worker, auth_cookie
    ):
        """Review probe 2: the correction leaves the old start behind as a repeat;
        a change dated between the two is judged by the run's start, and the
        repeat takes the new kind, so no day after it hands the old kind back."""
        hr = await make_worker("hr")
        person = await make_worker("worker", specialization="solderer")
        t = today_kyiv()
        await employment_history.record(db, person, "unofficial", t - timedelta(days=60), hr)
        await employment_history.record(db, person, "official", t - timedelta(days=3), hr)
        person.employment_kind = "official"
        person.employment_kind_since = t - timedelta(days=3)
        await db.commit()
        headers = auth_cookie(hr)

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
        hr = await make_worker("hr")
        person = await make_worker("worker", specialization="solderer")
        t = today_kyiv()
        await employment_history.record(db, person, "unofficial", t - timedelta(days=60), hr)
        await employment_history.record(db, person, "official", t - timedelta(days=20), hr)
        await employment_history.record(db, person, "official", t - timedelta(days=3), hr)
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
            headers=auth_cookie(hr),
        )

        assert res.status_code == 422
        assert res.json()["detail"] == (
            f"Раніше, {t - timedelta(days=20):%d.%m.%Y}, оформлення вже змінювали — "
            "дата має бути пізнішою"
        )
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
            f"Перший робочий день — {first_day:%d.%m.%Y}: оформлення не може змінитися раніше"
        )
        assert undated.status_code == 200, undated.text
        assert await rows_of(db, person.id) == [(first_day, "official")]

    async def test_the_journal_rebuilds_the_rows_the_card_wrote(
        self, client, db, make_worker, auth_cookie
    ):
        """Review probe 4: the card's own lines, re-read by the migration's fill,
        give back the rows the card wrote -- the change inside a corrected run
        included."""
        hr = await make_worker("hr")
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
                headers=auth_cookie(hr),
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
        hr = await make_worker("hr")
        person, since = await self.filed_person(db, make_worker)
        earlier = since - timedelta(days=3)

        res = await client.put(
            CARD.format(id=person.id),
            json={"specialization": "solderer", "employment_kind_since": earlier.isoformat()},
            headers=auth_cookie(hr),
        )

        assert res.status_code == 200, res.text
        await db.refresh(person)
        assert person.employment_kind_since == earlier
