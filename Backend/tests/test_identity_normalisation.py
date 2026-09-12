"""
What the plant does with a number and a name somebody typed, and how it refuses.

Four helpers in `admin_service` that two writers each depend on and no test had
ever named. Every one of them exists because the two writers disagreed once:

- `normalized_worker_code` — registration normalised the payroll number and the
  dossier did not, so «7» typed onto a card already holding «007» produced a
  second row that the unique index accepted and nobody on the floor could tell
  apart.
- `normalized_full_name` — the form asked for two words and the service asked
  for three characters, so «Іван» was refused on screen and accepted through
  the API, and the row it made has no surname on any timesheet the plant prints.
- `code_conflict_detail` / `contact_conflict_detail` — both refusals used to
  stop at «вже зайнятий», which is unanswerable when the holder has left the
  plant and is on no roster the person doing the typing can see.

They are pinned here as behaviour rather than left to the callers' tests,
because the callers are what keeps drifting apart.
"""

import pytest

from core.errors import ValidationError
from services.admin_service import (
    code_conflict_detail,
    contact_conflict_detail,
    normalized_full_name,
    normalized_worker_code,
)

pytestmark = pytest.mark.db


class TestPayrollNumber:
    """`unique_code` is the JWT `sub` and the number on somebody's locker."""

    @pytest.mark.parametrize(
        ("typed", "stored"),
        [("7", "007"), ("07", "007"), ("0012", "012"), ("  42  ", "042"), ("1234", "1234")],
    )
    def test_a_number_is_stored_the_one_way(self, typed, stored):
        # Four digits pass through unpadded: the padding is a floor, not a
        # width, and a plant that outgrows 999 people must not start colliding.
        assert normalized_worker_code(typed) == stored

    @pytest.mark.parametrize("typed", ["", "  ", "abc", "12a", "1 2", "-5", "1.0"])
    def test_anything_that_is_not_digits_is_refused(self, typed):
        with pytest.raises(ValidationError):
            normalized_worker_code(typed)

    @pytest.mark.parametrize("typed", ["0", "00", "000"])
    def test_zero_is_not_a_payroll_number(self, typed):
        # Not pedantry: "000" would format back to itself and read as a real
        # locker, and `int(code)` is what the auto-allocator counts up from.
        with pytest.raises(ValidationError) as refusal:
            normalized_worker_code(typed)
        assert "більшим за нуль" in refusal.value.detail


class TestFullName:
    def test_inner_whitespace_collapses_so_one_person_is_one_person(self):
        assert normalized_full_name("Іван  Петренко") == "Іван Петренко"
        assert normalized_full_name("  Петренко   Іван Іванович  ") == "Петренко Іван Іванович"

    @pytest.mark.parametrize("typed", [None, "", "   ", "Іван", "Петренко"])
    def test_one_word_is_not_a_name_the_plant_can_print(self, typed):
        with pytest.raises(ValidationError) as refusal:
            normalized_full_name(typed)
        assert "прізвище" in refusal.value.detail

    def test_the_floor_is_two_words_and_three_characters(self):
        """Pinned as it stands: «І П» passes. Two words is the rule that
        matters, and a tighter length test would refuse real short surnames."""
        assert normalized_full_name("І П") == "І П"


class TestWhoHoldsThisNumber:
    async def test_an_unused_number_has_no_conflict_to_report(self, db):
        assert await code_conflict_detail(db, "999999") is None

    async def test_the_holder_is_named_rather_than_just_counted(self, db, make_worker):
        holder = await make_worker("worker", full_name="Іваненко Іван", unique_code="901")

        detail = await code_conflict_detail(db, "901")

        assert detail is not None
        assert holder.full_name in detail
        assert "901" in detail

    async def test_an_archived_holder_says_where_they_went_and_that_the_number_stays(
        self, db, make_worker
    ):
        # The unanswerable case: the number is on no roster, because the person
        # holding it left. Saying only «зайнятий» sends somebody hunting.
        from core.timeutils import now_kyiv

        gone = await make_worker("worker", full_name="Петренко Петро", unique_code="902")
        gone.archived_at = now_kyiv()
        await db.flush()

        detail = await code_conflict_detail(db, "902")

        assert detail is not None
        assert "архів" in detail
        assert "Номер не звільняється" in detail
        assert gone.full_name in detail

    async def test_a_failed_trainee_holds_the_number_without_the_word_archive(
        self, db, make_worker
    ):
        # «К-N16b», owner 12.09.2026: somebody whose trial ended badly is not
        # «в архіві» on any screen, and this refusal was one of the two places
        # that still said so. The other half of the sentence is unchanged,
        # because it is the half the person typing needs: the number is held.
        from core.timeutils import now_kyiv

        gone = await make_worker("worker", full_name="Стажер Степан", unique_code="903")
        gone.archived_at = now_kyiv()
        gone.archive_reason = "internship_failed"
        await db.flush()

        detail = await code_conflict_detail(db, "903")

        assert detail is not None
        assert "не пройшла стажування" in detail
        assert "архів" not in detail
        assert "Номер не звільняється" in detail
        assert gone.full_name in detail


class TestWhoSignsInWithThisContact:
    async def test_a_free_contact_reports_nothing(self, db, make_worker):
        mine = await make_worker("worker")

        assert await contact_conflict_detail(db, "phone", "+380000000000", mine.id) is None

    async def test_the_person_editing_their_own_card_is_not_their_own_conflict(
        self, db, make_worker
    ):
        mine = await make_worker("worker", phone="+380501112233")
        await db.flush()

        assert await contact_conflict_detail(db, "phone", "+380501112233", mine.id) is None

    async def test_a_phone_and_an_email_are_refused_in_their_own_words(self, db, make_worker):
        # Two sentences, not one with a shared tail: «номер» and «пошта» take
        # different endings, and a message built by concatenation gets one wrong.
        holder = await make_worker(
            "worker", full_name="Коваленко Сергій", phone="+380502223344", email="s@k.ua"
        )
        editing = await make_worker("worker")
        await db.flush()

        by_phone = await contact_conflict_detail(db, "phone", "+380502223344", editing.id)
        by_email = await contact_conflict_detail(db, "email", "s@k.ua", editing.id)

        assert by_phone == f"Цей номер телефону вже використовує: {holder.full_name}"
        assert by_email == f"Цю пошту вже використовує: {holder.full_name}"

    async def test_an_archived_holder_is_said_to_be_archived(self, db, make_worker):
        from core.timeutils import now_kyiv

        gone = await make_worker("worker", full_name="Сидоренко Ігор", phone="+380503334455")
        gone.archived_at = now_kyiv()
        editing = await make_worker("worker")
        await db.flush()

        detail = await contact_conflict_detail(db, "phone", "+380503334455", editing.id)

        assert detail is not None
        assert "архіву" in detail
        assert gone.full_name in detail

    async def test_a_failed_trainees_contact_is_not_called_an_archive(self, db, make_worker):
        # The second of the two places, and the same rule («К-N16b»). A third
        # set of sentences rather than a filter over the archived pair: the
        # endings differ in Ukrainian, which is why there were two to begin with.
        from core.timeutils import now_kyiv

        gone = await make_worker("worker", full_name="Стажер Степан", phone="+380504445566")
        gone.archived_at = now_kyiv()
        gone.archive_reason = "internship_failed"
        editing = await make_worker("worker")
        await db.flush()

        detail = await contact_conflict_detail(db, "phone", "+380504445566", editing.id)

        assert detail == (
            "Цей номер телефону закріплений за людиною, "
            f"яка не пройшла стажування: {gone.full_name}"
        )
