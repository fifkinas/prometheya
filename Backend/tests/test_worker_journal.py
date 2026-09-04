"""The dossier's «Журнал»: one line per decision, keyed by the person it is about.

Batch E7. Until now the tab filtered the plant-wide action log by surname in
the browser — five hundred rows of everything fetched to draw thirty about one
person, «Іваненко» matching every line that named any «Іваненко», and nothing
at all for somebody whose name never reached a description. `worker_journal`
is the table that replaces it, and this file pins the four things about it
that are decisions rather than plumbing:

- **the dual write is a copy, never a move.** Every call site still writes its
  AdminActionLog line; the journal line is added beside it, in the same
  transaction, so the two land or fail together. The plant-wide journal keeps
  the payout forever, this table forgets it at sixty days.
- **the vocabulary lives in the database.** `ck_worker_journal_action` is what
  a typo'd writer meets, and `JOURNAL_ACTION_TYPES` has to say the same thing
  the constraint does or the tab renders an English token.
- **what is deliberately NOT copied here.** Stealth, because the tab sits
  behind VIEW_ALL_LOGS which foremen hold and the stealth papers are
  director-only (audit 26.08.2026, H-3); photographs and passwords, because
  the plant-wide journal purges them at thirty days and a sixty-day copy would
  invert that; attendance edits, because they already have a per-person table
  and the read merges it rather than duplicating it.
- **one day on the attendance card, the rest here** (owner, 03.09.2026).
"""

import io
import re
from datetime import timedelta
from decimal import Decimal

import pytest
import pytest_asyncio
from PIL import Image
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError

from core.journal_policy import WORKER_JOURNAL_RETENTION_DAYS
from core.redis_client import redis_client
from core.timeutils import now_kyiv, today_kyiv
from database.models import (
    AttendanceHistory,
    Specialization,
    Worker,
    WorkerJournalEntry,
)
from services import payments, photo_service, worker_journal
from services.director_attendance import get_worker_attendance_history
from services.worker_journal import (
    JOURNAL_ACTION_TYPES,
    purge_worker_journal,
)

pytestmark = [pytest.mark.asyncio, pytest.mark.db]

REGISTER = "/api/v1/admin/workers"
CARD = "/api/v1/admin/worker/{id}/specialization"
REMOVE = "/api/v1/admin/worker/{id}"
JOURNAL = "/api/v1/admin/worker/{id}/journal"


class _Handle:
    """Hands the nightly job the test's session instead of opening its own."""

    def __init__(self, session):
        self._session = session

    async def __aenter__(self):
        return self._session

    async def __aexit__(self, *exc):
        return False


@pytest.fixture
def job_session(db, monkeypatch):
    monkeypatch.setattr(worker_journal, "AsyncSessionLocal", lambda: _Handle(db))


@pytest.fixture
def make_post(db):
    """A row in «Довідник посад» with a code no other test can be holding."""

    made: list[str] = []

    async def _make(code: str, **kwargs) -> Specialization:
        spec = Specialization(
            code=code,
            label_uk=kwargs.pop("label_uk", f"Посада {code}"),
            display_order=kwargs.pop("display_order", 800 + len(made)),
            **kwargs,
        )
        db.add(spec)
        await db.flush()
        made.append(code)
        return spec

    return _make


@pytest.fixture(autouse=True)
def no_real_segmentation(monkeypatch):
    """The cut-out model, replaced. The real one downloads 176 MB on first use."""

    def fake(image):
        return image.convert("RGBA")

    monkeypatch.setattr(photo_service, "_remove_background", fake)


@pytest_asyncio.fixture(autouse=True)
async def leave_redis_disconnected():
    """Hand the next file a pool with nothing live in it.

    `core/redis_client` is module-level and every test here runs on its own
    event loop, so a connection left open in the pool is one bound to a loop
    that closes with the test. `test_worker_passwords.py` opens by calling
    `connection_pool.disconnect()` on that pool, and a stale entry makes that
    raise «Event loop is closed» — a clean file erroring in its own fixture
    over something this one left behind. Same remedy as there, on the way out.
    """
    yield
    await redis_client.connection_pool.disconnect()


def a_photograph() -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (48, 48), "red").save(buffer, format="PNG")
    return buffer.getvalue()


async def lines_for(db, worker_id: int) -> list[WorkerJournalEntry]:
    return list(
        (
            await db.execute(
                select(WorkerJournalEntry)
                .where(WorkerJournalEntry.worker_id == worker_id)
                .order_by(WorkerJournalEntry.id)
            )
        )
        .scalars()
        .all()
    )


async def unkeyed_lines(db) -> list[WorkerJournalEntry]:
    return list(
        (await db.execute(select(WorkerJournalEntry).where(WorkerJournalEntry.worker_id.is_(None))))
        .scalars()
        .all()
    )


# --- writing one line --------------------------------------------------------


class TestWritingOneLine:
    async def test_the_callers_commit_is_what_saves_it(self, db, make_worker):
        person = await make_worker()

        worker_journal.record(
            db,
            worker_id=person.id,
            actor_name="Директор Іванов",
            action_type="other",
            details="Щось зробили з карткою",
        )
        await db.commit()

        written = await lines_for(db, person.id)
        assert [row.details for row in written] == ["Щось зробили з карткою"]
        assert written[0].actor_name == "Директор Іванов"
        assert written[0].created_at is not None

    async def test_a_rolled_back_change_takes_its_line_with_it(self, db, make_worker):
        """The whole reason `record` does not commit: the change and the record
        of it are one transaction, so a refusal further down cannot leave a
        journal line about something that never happened."""
        person = await make_worker()
        await db.flush()

        # A savepoint rather than `session.rollback()`: the whole suite already
        # runs inside one transaction (conftest), so unwinding the session
        # itself would unwind the fixtures with it. What is being shown is the
        # line's fate when the caller's change is undone, and a savepoint is
        # exactly that fate.
        savepoint = await db.begin_nested()
        worker_journal.record(
            db,
            worker_id=person.id,
            actor_name="Директор Іванов",
            action_type="other",
            details="Те, чого не сталося",
        )
        await db.flush()
        assert len(await lines_for(db, person.id)) == 1

        await savepoint.rollback()

        assert await lines_for(db, person.id) == []


# --- the vocabulary the database owns ----------------------------------------


class TestTheVocabulary:
    async def test_a_code_nobody_agreed_on_is_refused_by_the_database(self, db, make_worker):
        """Invariant 9: the rule about what the data may be lives in the schema.
        A writer that invents a code fails here rather than on the tab, where
        it would be an English token on a director's screen."""
        person = await make_worker()
        db.add(
            WorkerJournalEntry(
                worker_id=person.id,
                actor_name="Директор",
                action_type="transport",
                details="Невідомий код дії",
            )
        )

        with pytest.raises(IntegrityError) as raised:
            await db.flush()

        assert "ck_worker_journal_action" in str(raised.value)
        await db.rollback()

    async def test_the_module_and_the_constraint_say_the_same_thing(self, db):
        """`JOURNAL_ACTION_TYPES` is what writers import and tests assert on;
        the CHECK is what actually refuses. Nothing keeps them in step but
        this — and the comparison is against what PostgreSQL stored, not
        against the migration file, which could be edited after it ran."""
        stored = (
            await db.execute(
                text(
                    "SELECT pg_get_expr(c.conbin, c.conrelid) FROM pg_constraint c "
                    "WHERE c.conname = 'ck_worker_journal_action'"
                )
            )
        ).scalar_one()

        # PostgreSQL rewrites `IN (…)` as `= ANY (ARRAY[…])` and casts every
        # literal, so the two are compared by the codes they mention rather
        # than character by character.
        in_the_database = set(re.findall(r"'([a-z_]+)'::", stored))
        assert in_the_database == set(JOURNAL_ACTION_TYPES)


# --- the merged read ---------------------------------------------------------


class TestTheMergedRead:
    async def test_two_tables_come_back_as_one_list_newest_first(self, db, make_worker):
        person = await make_worker()
        db.add(
            WorkerJournalEntry(
                worker_id=person.id,
                actor_name="Кадровик Ольга",
                action_type="payout",
                details="Оплачено 2 дн.",
                created_at=now_kyiv() - timedelta(hours=1),
            )
        )
        db.add(
            AttendanceHistory(
                worker_id=person.id,
                work_date=today_kyiv() - timedelta(days=1),
                actor_name="Директор Іванов",
                action="override_all",
                details="перезаписав явку всіх бригадирів: відсутній (Прогул)",
                created_at=now_kyiv() - timedelta(hours=5),
            )
        )
        await db.flush()

        rows = await worker_journal.worker_journal(db, person.id, include_sensitive=True)

        assert [row["kind"] for row in rows] == ["journal", "attendance"]
        assert rows[0]["action_type"] == "payout"
        # The attendance half carries the day it corrected; the journal half
        # has no such thing and must not pretend to.
        assert rows[1]["work_date"] == (today_kyiv() - timedelta(days=1)).isoformat()
        assert "work_date" not in rows[0]
        # Kyiv, and stamped: the tab prints these without touching them.
        assert rows[0]["created_at"] is not None
        assert rows[0]["created_at"].endswith(("+03:00", "+02:00"))

    async def test_it_answers_about_one_person_and_nobody_else(self, db, make_worker):
        person = await make_worker()
        stranger = await make_worker()
        worker_journal.record(
            db,
            worker_id=stranger.id,
            actor_name="Директор",
            action_type="other",
            details="Не про нашу людину",
        )
        await db.flush()

        assert await worker_journal.worker_journal(db, person.id, include_sensitive=True) == []


# --- forgetting at sixty days ------------------------------------------------


class TestForgettingAtSixtyDays:
    async def test_both_tables_age_out_on_the_same_clock(self, db, make_worker, job_session):
        """One screen, one retention. A tab whose two halves forget at
        different ages cannot answer «чому цього немає»."""
        person = await make_worker()
        old_age = WORKER_JOURNAL_RETENTION_DAYS + 5
        db.add(
            WorkerJournalEntry(
                worker_id=person.id,
                actor_name="Директор",
                action_type="other",
                details="Старий запис",
                created_at=now_kyiv() - timedelta(days=old_age),
            )
        )
        db.add(
            AttendanceHistory(
                worker_id=person.id,
                work_date=today_kyiv() - timedelta(days=old_age),
                actor_name="Директор",
                action="reset",
                details="скинув явку",
                created_at=now_kyiv() - timedelta(days=old_age),
            )
        )
        await db.flush()

        removed = await purge_worker_journal()

        assert removed >= 2
        assert await lines_for(db, person.id) == []
        assert await worker_journal.worker_journal(db, person.id, include_sensitive=True) == []

    async def test_what_is_still_inside_the_two_months_stays(self, db, make_worker, job_session):
        person = await make_worker()
        young = WORKER_JOURNAL_RETENTION_DAYS - 1
        db.add(
            WorkerJournalEntry(
                worker_id=person.id,
                actor_name="Директор",
                action_type="other",
                details="Ще не забуто",
                created_at=now_kyiv() - timedelta(days=young),
            )
        )
        db.add(
            AttendanceHistory(
                worker_id=person.id,
                work_date=today_kyiv() - timedelta(days=young),
                actor_name="Директор",
                action="reset",
                details="скинув явку",
                created_at=now_kyiv() - timedelta(days=young),
            )
        )
        await db.flush()

        await purge_worker_journal()

        assert len(await worker_journal.worker_journal(db, person.id, include_sensitive=True)) == 2

    async def test_a_row_exactly_60_days_old_is_kept_and_one_second_older_is_not(
        self, db, make_worker, job_session, monkeypatch
    ):
        """Where the edge actually sits, which nothing pinned before.

        The comparison is `created_at < now - 60 days`, strictly, so a row
        stamped exactly sixty days ago is the youngest thing the cutoff can
        reach and survives the pass. The job's clock is frozen for the same
        reason the boundary is worth a test at all: with the real one, the
        instant the job reads is a few milliseconds later than the instant the
        rows were stamped against, and «exactly sixty days» would land on
        whichever side the scheduler happened to fall.
        """
        person = await make_worker()
        frozen = now_kyiv()
        monkeypatch.setattr(worker_journal, "now_kyiv", lambda: frozen)
        exactly = frozen - timedelta(days=WORKER_JOURNAL_RETENTION_DAYS)
        for details, stamp in (
            ("Рівно шістдесят днів", exactly),
            ("На секунду старше", exactly - timedelta(seconds=1)),
        ):
            db.add(
                WorkerJournalEntry(
                    worker_id=person.id,
                    actor_name="Директор",
                    action_type="other",
                    details=details,
                    created_at=stamp,
                )
            )
        await db.flush()

        await purge_worker_journal()

        assert [row.details for row in await lines_for(db, person.id)] == ["Рівно шістдесят днів"]

    async def test_the_count_it_returns_is_what_it_deleted(self, db, make_worker, job_session):
        # Whatever the database arrived with goes first, so the number below
        # is this test's own rows and nothing else.
        await purge_worker_journal()
        person = await make_worker()
        for n in range(3):
            db.add(
                WorkerJournalEntry(
                    worker_id=person.id,
                    actor_name="Директор",
                    action_type="other",
                    details=f"Старий запис {n}",
                    created_at=now_kyiv() - timedelta(days=WORKER_JOURNAL_RETENTION_DAYS + 1),
                )
            )
        await db.flush()

        assert await purge_worker_journal() == 3


# --- the dual writes ---------------------------------------------------------


class TestRegistrationWritesItsOwnLine:
    async def test_a_new_card_opens_its_journal_with_the_registration(
        self, client, db, make_worker, auth_cookie
    ):
        hr = await make_worker(role="hr", full_name="Кадровик Ольга")
        await db.commit()

        res = await client.post(
            REGISTER,
            json={"full_name": "Петренко Іван", "unique_code": "7101"},
            headers=auth_cookie(hr),
        )

        assert res.status_code == 201, res.text
        person = (await db.execute(select(Worker).where(Worker.unique_code == "7101"))).scalar_one()
        written = await lines_for(db, person.id)
        assert [row.action_type for row in written] == ["registration"]
        assert "Петренко Іван" in written[0].details
        assert written[0].actor_name == "Кадровик Ольга"


class TestPayingSomebodyWritesOne:
    async def test_a_receipt_lands_on_the_persons_own_tab(self, db, make_worker, make_post):
        from datetime import timedelta as _td

        from database.models import Attendance, Shift

        await make_post("journal_solderer", is_high_rate=True)
        foreman = await make_worker("sub_admin")
        person = await make_worker("worker", specialization="journal_solderer")
        day = today_kyiv() - _td(days=2)
        shift = Shift(foreman_id=foreman.id, date=day, status="closed", submitted_at=now_kyiv())
        db.add(shift)
        await db.flush()
        db.add(
            Attendance(
                shift_id=shift.id,
                worker_id=person.id,
                is_present=True,
                hours=8,
                minutes=0,
                spec_code="journal_solderer",
            )
        )
        await db.flush()
        actor = await make_worker("super_admin", full_name="Керівник Сидоров")

        await payments.pay_days(db, person.id, [day], Decimal(180), Decimal(150), actor)

        written = await lines_for(db, person.id)
        assert [row.action_type for row in written] == ["payout"]
        assert "Оплачено" in written[0].details
        assert written[0].actor_name == "Керівник Сидоров"


class TestLeavingThePlant:
    async def test_the_archive_keeps_the_line_keyed_to_the_person(
        self, client, db, make_worker, auth_cookie
    ):
        hr = await make_worker(role="hr")
        person = await make_worker(role="worker", full_name="Коваль Петро")
        await db.commit()

        res = await client.delete(
            REMOVE.format(id=person.id), params={"mode": "archive"}, headers=auth_cookie(hr)
        )

        assert res.status_code == 200, res.text
        written = await lines_for(db, person.id)
        assert [row.action_type for row in written] == ["archive"]
        assert "в архів" in written[0].details

    async def test_a_deleted_card_leaves_an_unkeyed_line_naming_the_person(
        self, client, db, make_worker, auth_cookie
    ):
        """worker_id NULL on purpose: the row is deleted in the same
        transaction and the FK would blank the key a moment later anyway. The
        name is inside the sentence, and the plant-wide journal is where a
        deleted card's story stays readable."""
        owner = await make_worker(role="super_admin")
        person = await make_worker(role="worker", full_name="Помилковий Пилип")
        await db.commit()
        before = {row.id for row in await unkeyed_lines(db)}

        res = await client.delete(
            REMOVE.format(id=person.id), params={"mode": "delete"}, headers=auth_cookie(owner)
        )

        assert res.status_code == 200, res.text
        db.expunge_all()
        fresh = [row for row in await unkeyed_lines(db) if row.id not in before]
        assert [row.action_type for row in fresh] == ["archive"]
        assert "Помилковий Пилип" in fresh[0].details


class TestSavingTheCard:
    async def test_a_post_change_is_journalled_as_a_post_change(
        self, client, db, make_worker, make_post, auth_cookie
    ):
        """«Профіль» over a post move would hide it behind whatever telephone
        number was corrected in the same save."""
        await make_post("journal_packer")
        await make_post("journal_feeder")
        hr = await make_worker(role="hr")
        person = await make_worker(specialization="journal_packer", full_name="Коваль Петро")
        await db.commit()

        res = await client.put(
            CARD.format(id=person.id),
            json={"specialization": "journal_feeder"},
            headers=auth_cookie(hr),
        )

        assert res.status_code == 200, res.text
        db.expunge_all()
        written = await lines_for(db, person.id)
        assert "post" in [row.action_type for row in written]
        moved = next(row for row in written if row.action_type == "post")
        assert "journal_feeder" in moved.details

    async def test_an_office_correction_is_journalled_as_a_profile_edit(
        self, client, db, make_worker, auth_cookie
    ):
        """«оформлення» is the office half of the card, so its row takes the
        code the read filter drops — the post the payload carries back
        unchanged does not make it a foreman's line."""
        hr = await make_worker(role="hr")
        person = await make_worker(specialization="solderer")
        await db.commit()

        res = await client.put(
            CARD.format(id=person.id),
            json={"specialization": "solderer", "employment_kind": "official"},
            headers=auth_cookie(hr),
        )

        assert res.status_code == 200, res.text
        db.expunge_all()
        written = await lines_for(db, person.id)
        assert [row.action_type for row in written] == ["profile"]
        assert "оформлення" in written[0].details

    async def test_an_operational_correction_alone_is_journalled_as_other(
        self, client, db, make_worker, auth_cookie
    ):
        """The other side of the split. A corrected name is the foreman's to
        read, and with no post move to name the row it is «other»: «profile»
        now means «the office half of a save» and nothing else."""
        hr = await make_worker(role="hr")
        person = await make_worker(specialization="solderer", full_name="Коваль Петро")
        await db.commit()

        res = await client.put(
            CARD.format(id=person.id),
            json={"specialization": "solderer", "full_name": "Коваль Петрович"},
            headers=auth_cookie(hr),
        )

        assert res.status_code == 200, res.text
        db.expunge_all()
        written = await lines_for(db, person.id)
        assert [row.action_type for row in written] == ["other"]
        assert "Коваль Петрович" in written[0].details


class TestWhatIsDeliberatelyNotCopiedHere:
    async def test_hiding_somebody_writes_no_line_at_all(
        self, client, db, make_worker, auth_cookie
    ):
        """The security rule. This tab is read behind VIEW_ALL_LOGS, which
        foremen hold; the stealth paperwork is director-only by the audit of
        26.08.2026 (H-3). A line saying somebody was hidden would leak it
        through the weaker gate, so it stays in the plant-wide journal."""
        owner = await make_worker(role="super_admin")
        person = await make_worker(specialization="solderer")
        await db.commit()

        hidden = await client.put(
            CARD.format(id=person.id),
            json={"specialization": "solderer", "is_hidden": True},
            headers=auth_cookie(owner),
        )
        assert hidden.status_code == 200, hidden.text
        shown = await client.put(
            CARD.format(id=person.id),
            json={"specialization": "solderer", "is_hidden": False},
            headers=auth_cookie(owner),
        )
        assert shown.status_code == 200, shown.text

        db.expunge_all()
        assert await lines_for(db, person.id) == []

    async def test_a_stealth_toggle_beside_a_real_edit_leaves_only_the_real_edit(
        self, client, db, make_worker, auth_cookie
    ):
        owner = await make_worker(role="super_admin")
        person = await make_worker(specialization="solderer")
        await db.commit()

        res = await client.put(
            CARD.format(id=person.id),
            json={
                "specialization": "solderer",
                "employment_kind": "official",
                "is_hidden": True,
            },
            headers=auth_cookie(owner),
        )

        assert res.status_code == 200, res.text
        db.expunge_all()
        written = await lines_for(db, person.id)
        # The real edit here is «оформлення», the office half of the save, so
        # it lands on the row EXPORT_SALARY gates. What this pins is that the
        # stealth toggle rode along on no row at all.
        assert [row.action_type for row in written] == ["profile"]
        assert "оформлення" in written[0].details
        assert "стелс" not in written[0].details

    async def test_a_new_photograph_writes_no_line(self, client, db, make_worker, auth_cookie):
        """Cosmetic: the plant-wide journal purges «Фото» at thirty days, and
        a sixty-day copy of it here would invert that decision."""
        hr = await make_worker(role="hr")
        person = await make_worker(role="worker", full_name="Фотогенічний Федір")
        await db.commit()

        res = await client.post(
            f"/api/v1/admin/workers/{person.id}/photo",
            headers=auth_cookie(hr),
            files={"photo": ("face.png", a_photograph(), "image/png")},
        )

        assert res.status_code == 200, res.text
        db.expunge_all()
        assert await lines_for(db, person.id) == []


# --- the route ---------------------------------------------------------------


class TestTheRoute:
    async def test_a_holder_of_view_all_logs_gets_the_merged_list(
        self, client, db, make_worker, auth_cookie
    ):
        foreman = await make_worker(role="sub_admin")
        person = await make_worker(role="worker")
        # A «post» line rather than the «registration» one this test used to
        # write: registration is one of the three codes a foreman no longer
        # receives, and what is pinned here is the merge, not the code.
        db.add(
            WorkerJournalEntry(
                worker_id=person.id,
                actor_name="Кадровик Ольга",
                action_type="post",
                details="Посада: solderer → packer",
                created_at=now_kyiv() - timedelta(minutes=10),
            )
        )
        db.add(
            AttendanceHistory(
                worker_id=person.id,
                work_date=today_kyiv(),
                actor_name="Директор Іванов",
                action="reset",
                details="скинув явку",
                created_at=now_kyiv() - timedelta(hours=2),
            )
        )
        await db.commit()

        res = await client.get(JOURNAL.format(id=person.id), headers=auth_cookie(foreman))

        assert res.status_code == 200, res.text
        rows = res.json()["data"]
        assert [row["kind"] for row in rows] == ["journal", "attendance"]
        assert rows[1]["work_date"] == today_kyiv().isoformat()

    async def test_a_line_worker_may_not_read_anybodys_dossier(
        self, client, make_worker, auth_cookie
    ):
        line_worker = await make_worker(role="worker")
        person = await make_worker(role="worker")

        res = await client.get(JOURNAL.format(id=person.id), headers=auth_cookie(line_worker))

        assert res.status_code == 403, res.text

    async def test_an_empty_journal_answers_rather_than_404s(
        self, client, db, make_worker, auth_cookie
    ):
        # A person nothing has been done to and a person who does not exist
        # look the same here on purpose — the tab only opens from a card.
        foreman = await make_worker(role="sub_admin")
        person = await make_worker(role="worker")
        await db.commit()

        res = await client.get(JOURNAL.format(id=person.id), headers=auth_cookie(foreman))

        assert res.status_code == 200, res.text
        assert res.json()["data"] == []


# --- who sees the money lines ------------------------------------------------


class TestTheOfficeLinesAreNotForForemen:
    """VIEW_ALL_LOGS opens the tab; EXPORT_SALARY opens the pay half of it.

    The lines here are verbatim copies of the plant-wide sentences, and since
    audit L-1 the plant-wide journal itself is MANAGE_SYSTEM — so «Бригадир»,
    who holds VIEW_ALL_LOGS and neither of the other two, would have read the
    payout sum with the plant's rate pair in it, «оформлення: неофіційно» and
    a colleague's old telephone number off this one route.
    """

    async def _a_journal_of_every_kind(self, db, person):
        for action_type, details in (
            ("payout", "Оплачено 3 дн., 4320 ₴ (ставки 180/150 ₴/год)"),
            ("registration", "Додано працівника, оформлення: неофіційно"),
            ("profile", "Телефон: +380501112233 → +380671112233"),
            ("post", "Посада: solderer → packer"),
            ("archive", "Переведено в архів"),
        ):
            db.add(
                WorkerJournalEntry(
                    worker_id=person.id,
                    actor_name="Кадровик Ольга",
                    action_type=action_type,
                    details=details,
                    created_at=now_kyiv() - timedelta(minutes=10),
                )
            )
        db.add(
            AttendanceHistory(
                worker_id=person.id,
                work_date=today_kyiv(),
                actor_name="Директор Іванов",
                action="reset",
                details="скинув явку",
                created_at=now_kyiv() - timedelta(hours=2),
            )
        )
        await db.commit()

    async def test_a_foreman_gets_the_post_line_and_not_the_payout(
        self, client, db, make_worker, auth_cookie
    ):
        foreman = await make_worker(role="sub_admin")
        person = await make_worker(role="worker")
        await self._a_journal_of_every_kind(db, person)

        res = await client.get(JOURNAL.format(id=person.id), headers=auth_cookie(foreman))

        assert res.status_code == 200, res.text
        rows = res.json()["data"]
        kinds = {row["action_type"] for row in rows}
        assert "post" in kinds, "зміна посади мала лишитися видимою бригадиру"
        assert kinds.isdisjoint({"payout", "registration", "profile"})
        # Not one word of the sums, the rates or the telephone numbers.
        every_word = " ".join(row["details"] for row in rows)
        assert "₴" not in every_word
        assert "неофіційно" not in every_word
        assert "+38050" not in every_word

    async def test_the_attendance_history_reaches_him_all_the_same(
        self, client, db, make_worker, auth_cookie
    ):
        """The filter is by row class, not a narrower tab: an attendance
        correction is the foreman's own work and is never withheld."""
        foreman = await make_worker(role="sub_admin")
        person = await make_worker(role="worker")
        await self._a_journal_of_every_kind(db, person)

        res = await client.get(JOURNAL.format(id=person.id), headers=auth_cookie(foreman))

        assert res.status_code == 200, res.text
        rows = res.json()["data"]
        assert [row["kind"] for row in rows].count("attendance") == 1

    async def test_a_holder_of_export_salary_gets_every_line(
        self, client, db, make_worker, auth_cookie
    ):
        hr = await make_worker(role="hr")
        person = await make_worker(role="worker")
        await self._a_journal_of_every_kind(db, person)

        res = await client.get(JOURNAL.format(id=person.id), headers=auth_cookie(hr))

        assert res.status_code == 200, res.text
        rows = res.json()["data"]
        assert {row["action_type"] for row in rows} >= {
            "payout",
            "registration",
            "profile",
            "post",
            "archive",
        }
        assert any("₴/год" in row["details"] for row in rows)

    async def test_a_granted_right_opens_them_for_a_foreman_too(
        self, client, db, make_worker, auth_cookie
    ):
        """Effective rights, not the bundle: a right handed out in the dossier
        opens the same lines a bundle row would."""
        foreman = await make_worker(role="sub_admin")
        foreman.granted_permissions = ["export_salary"]
        person = await make_worker(role="worker")
        await self._a_journal_of_every_kind(db, person)

        res = await client.get(JOURNAL.format(id=person.id), headers=auth_cookie(foreman))

        assert res.status_code == 200, res.text
        assert "payout" in {row["action_type"] for row in res.json()["data"]}

    async def test_a_post_move_saved_with_a_telephone_number_splits_into_two_rows(
        self, client, db, make_worker, make_post, auth_cookie
    ):
        """The half the read filter alone could not close.

        `WorkerCardModal` always sends `specialization` and puts the changed
        fields beside it, so moving somebody's post and correcting their
        telephone number is ONE ordinary PATCH from the plant's own screen.
        While that save wrote a single journal row, the row was typed by the
        post — a code the filter keeps — and the number and «оформлення» rode
        out to a foreman inside its details. Sensitivity is decided at write
        time now: the post reaches him, the office half does not, and both
        still reach a holder of EXPORT_SALARY.
        """
        await make_post("journal_split_from")
        await make_post("journal_split_to")
        hr = await make_worker(role="hr")
        foreman = await make_worker(role="sub_admin")
        person = await make_worker(
            role="worker", specialization="journal_split_from", full_name="Коваль Петро"
        )
        await db.commit()

        saved = await client.put(
            CARD.format(id=person.id),
            json={
                "specialization": "journal_split_to",
                "phone": "+380674455661",
                "employment_kind": "official",
            },
            headers=auth_cookie(hr),
        )
        assert saved.status_code == 200, saved.text

        seen = await client.get(JOURNAL.format(id=person.id), headers=auth_cookie(foreman))
        assert seen.status_code == 200, seen.text
        for_the_foreman = " ".join(row["details"] for row in seen.json()["data"])
        assert "journal_split_to" in for_the_foreman, "зміна посади мала лишитися видимою бригадиру"
        assert "674455661" not in for_the_foreman
        assert "оформлення" not in for_the_foreman

        seen = await client.get(JOURNAL.format(id=person.id), headers=auth_cookie(hr))
        assert seen.status_code == 200, seen.text
        for_the_office = " ".join(row["details"] for row in seen.json()["data"])
        assert "journal_split_to" in for_the_office
        assert "674455661" in for_the_office
        assert "оформлення" in for_the_office


# --- one day on the card, the rest in the journal ----------------------------


class TestTheAttendanceCardShowsOneDay:
    """Owner rule C2, 03.09.2026. The block under today's marks answers
    «хто щойно це переписав»; a month of corrections turned it into a list to
    scroll past, and the older lines now live only in «Журнал»."""

    async def test_a_correction_from_this_morning_is_on_the_card(self, db, make_worker):
        person = await make_worker()
        db.add(
            AttendanceHistory(
                worker_id=person.id,
                work_date=today_kyiv(),
                actor_name="Директор Іванов",
                action="override_all",
                details="перезаписав явку всіх бригадирів: присутній 8 год",
                created_at=now_kyiv() - timedelta(hours=3),
            )
        )
        await db.flush()

        shown = await get_worker_attendance_history(db, person.id)

        assert [row["action"] for row in shown] == ["override_all"]

    async def test_one_from_two_days_ago_is_not(self, db, make_worker):
        person = await make_worker()
        db.add(
            AttendanceHistory(
                worker_id=person.id,
                work_date=today_kyiv() - timedelta(days=2),
                actor_name="Директор Іванов",
                action="reset",
                details="скинув явку",
                created_at=now_kyiv() - timedelta(days=2),
            )
        )
        await db.flush()

        assert await get_worker_attendance_history(db, person.id) == []

    async def test_but_the_journal_still_has_it(self, db, make_worker):
        """The half that makes the window safe: nothing was deleted, it moved
        to the tab that keeps two months of it."""
        person = await make_worker()
        db.add(
            AttendanceHistory(
                worker_id=person.id,
                work_date=today_kyiv() - timedelta(days=2),
                actor_name="Директор Іванов",
                action="reset",
                details="скинув явку",
                created_at=now_kyiv() - timedelta(days=2),
            )
        )
        await db.flush()

        rows = await worker_journal.worker_journal(db, person.id, include_sensitive=True)

        assert [row["kind"] for row in rows] == ["attendance"]
        assert rows[0]["details"] == "скинув явку"
