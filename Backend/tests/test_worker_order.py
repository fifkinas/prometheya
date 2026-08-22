"""The canonical order of people: «посада → прізвище → id».

The owner, 22.08.2026: «ЛЮДИ НЕ ДОЛЖНЫ ПЕРЕМЕЩАТЬСЯ В СПИСКЕ».

Four separate mechanisms used to move them. Two of them are the backend's:
`get_allowed_workers` had no ORDER BY at all, so the roster arrived in
whatever order Postgres produced that second; and every name comparison ran on
Python's code-point ordering, in which «Іваненко» sits below «Яременко»
because the Cyrillic block was laid out for Russian.

These tests pin what replaced them. The rule they enforce is not «this exact
sequence» but «the same sequence twice», which is the only thing a foreman
tapping down a list actually needs.
"""

import pytest

from core.timeutils import today_kyiv
from database.models import Attendance, Shift
from services.foreman_service import get_allowed_workers
from services.spec_order import name_sort_key, spec_priority_map, worker_sort_key

pytestmark = pytest.mark.db


def test_the_ukrainian_alphabet_decides_the_order_of_names():
    """«і», «ї», «є» and «ґ» live above «я» in Unicode and below it in Ukrainian."""
    names = ["Яременко", "Іваненко", "Ґудзь", "Євтух", "Абрамчук"]

    assert sorted(names, key=name_sort_key) == [
        "Абрамчук",
        "Ґудзь",
        "Євтух",
        "Іваненко",
        "Яременко",
    ]
    # What it used to do, kept as the reason this helper exists.
    assert sorted(names) != sorted(names, key=name_sort_key)


def test_case_and_separators_do_not_decide_the_order_of_names():
    """A name is compared as letters: not as capitals, not as punctuation."""
    assert name_sort_key("ПЕТРЕНКО") == name_sort_key("петренко")
    assert name_sort_key("Кузьмич-Оврам") == name_sort_key("Кузьмич Оврам")
    assert name_sort_key(None) == ""


async def test_the_roster_comes_back_in_the_same_order_every_time(db, make_worker):
    """No ORDER BY meant no order: two reads of the same roster could differ,
    and did — which is «людина телепортується» seen from the server side."""
    foreman = await make_worker("sub_admin", specialization="sub_admin")
    for name in ("Яременко Іван", "Іваненко Петро", "Абрамчук Ольга", "Іваненко Ганна"):
        await make_worker("worker", full_name=name)

    first = [w.id for w in await get_allowed_workers(db, foreman)]
    second = [w.id for w in await get_allowed_workers(db, foreman)]

    assert first == second, "два поспіль читання ростера дали різний порядок"
    assert len(first) == len(set(first))


async def test_the_roster_is_ordered_by_post_then_surname_then_id(db, make_worker):
    foreman = await make_worker("sub_admin", specialization="sub_admin")
    await make_worker("worker", full_name="Яременко Іван", specialization="programmer")
    await make_worker("worker", full_name="Іваненко Петро", specialization="solderer")
    await make_worker("worker", full_name="Абрамчук Ольга", specialization="welder")

    roster = await get_allowed_workers(db, foreman)
    ranks = await spec_priority_map(db)

    keys = [worker_sort_key(ranks, w) for w in roster]
    assert keys == sorted(keys), "ростер не відсортовано за посадою, прізвищем та id"

    # «Програміст» is pinned first even though his surname is last of the three.
    assert roster[0].specialization == "programmer"


async def test_marking_attendance_does_not_move_anybody(db, make_worker):
    """The complaint itself: «отмечаешь что есть — человек телепортируется».

    The roster is read, half of it is marked present, and the roster is read
    again. Attendance is not a sort key, so the sequence has to be identical.
    """
    foreman = await make_worker("sub_admin", specialization="sub_admin")
    crew = [
        await make_worker("worker", full_name=name)
        for name in ("Яременко Іван", "Іваненко Петро", "Абрамчук Ольга", "Ґудзь Тарас")
    ]

    before = [w.id for w in await get_allowed_workers(db, foreman)]

    shift = Shift(date=today_kyiv(), foreman_id=foreman.id, status="draft")
    db.add(shift)
    await db.flush()
    for worker in crew[::2]:
        db.add(
            Attendance(shift_id=shift.id, worker_id=worker.id, is_present=True, hours=8, minutes=0)
        )
    await db.flush()

    after = [w.id for w in await get_allowed_workers(db, foreman)]

    assert before == after, "відмітка явки не сміє переставляти людей у списку"


async def test_a_shared_name_still_has_one_fixed_order(db, make_worker):
    """ix_workers_full_name_lower is deliberately not unique — two people
    really do share a name — and without the id tiebreak those two rows swap
    places on whatever order the query happened to return."""
    foreman = await make_worker("sub_admin", specialization="sub_admin")
    twins = [
        await make_worker("worker", full_name="Петренко Іван", specialization="welder")
        for _ in range(2)
    ]

    order = [w.id for w in await get_allowed_workers(db, foreman) if w.id in {t.id for t in twins}]

    assert order == sorted(order), "тезки мають стояти за табельним порядком id"
    assert order == [w.id for w in await get_allowed_workers(db, foreman) if w.id in set(order)]
