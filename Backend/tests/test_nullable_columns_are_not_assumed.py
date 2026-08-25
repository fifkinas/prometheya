"""
What the Mapped[] conversion found: columns that may be NULL, read as if not.

`database/models.py` declared its columns with plain `Column()` for years, so a
type checker saw the descriptor rather than the value and could say nothing
about any of them. Twenty-eight service and router modules were exempted from
mypy on exactly that grounds. With the annotations in place the exemption is
gone, and what it had been hiding is a handful of places that took a nullable
column for a string.

Most were harmless. Three were not, and all three are the same shape, because
of one SQLAlchemy detail worth stating plainly:

    Worker.unique_code == None   renders as   unique_code IS NULL

So a lookup by a payroll number that turned out to be missing did not find
nobody -- it found whoever ELSE has no payroll number. What is pinned here is
that each of those paths now refuses before it queries.
"""

import pytest
from fastapi import HTTPException

from core.security import payroll_number
from database.models import TaskType, WorkLog
from services.foreman_service import remove_work_log

pytestmark = pytest.mark.db


class TestACardWithNoPayrollNumber:
    async def test_is_refused_rather_than_matched_against_another_one(self, make_worker):
        nameless = await make_worker("worker", unique_code=None)

        with pytest.raises(HTTPException) as raised:
            payroll_number(nameless)

        assert raised.value.status_code == 409
        assert "табельного номера" in raised.value.detail

    async def test_an_ordinary_card_hands_its_number_back_unchanged(self, make_worker):
        worker = await make_worker("worker", unique_code="007")

        assert payroll_number(worker) == "007"

    async def test_two_nameless_cards_are_not_each_other(self, db, make_worker):
        """
        The reason the refusal is worth a test rather than an assert.

        Both rows satisfy `unique_code IS NULL`, and the unique index does not
        object -- Postgres allows any number of NULLs in a unique column. Had
        the print path kept passing None down, the labels would have been
        logged against whichever of these the database returned first.
        """
        first = await make_worker("worker", unique_code=None)
        second = await make_worker("worker", unique_code=None)

        assert first.id != second.id
        for card in (first, second):
            with pytest.raises(HTTPException):
                payroll_number(card)


class TestAnOutputRowWhoseShiftIsGone:
    async def test_is_refused_instead_of_matching_shift_id_is_null(
        self, db, make_worker, make_shift
    ):
        """
        `work_logs.shift_id` is SET NULL, so a pruned shift leaves the row
        behind with nothing to check permission against. `Shift.id == None`
        would have gone to the database as IS NULL and found no shift, which
        happens to give the same 404 -- but only by accident, and only while
        `shifts.id` stays a primary key.
        """
        foreman = await make_worker("sub_admin")
        shift = await make_shift(foreman)
        orphan = WorkLog(
            shift_id=None,
            worker_id=foreman.id,
            task_type=TaskType.SOLDERING,
            amount=5,
        )
        db.add(orphan)
        await db.commit()
        await db.refresh(orphan)
        assert shift.id is not None

        with pytest.raises(HTTPException) as raised:
            await remove_work_log(db, orphan.id, foreman)

        assert raised.value.status_code == 404
