"""«ДЛ-1b»'s schema (c8e3f1a7d529): the tombstone, the pairs, and the back-fill of 18.11.2026.

The shape of `test_sh_schema.py`: the migration's own `apply(conn)` and
`revert(conn)` run on the test's connection inside the test's transaction —
down, then up, then down and up again — over notes planted first. DDL is
transactional in PostgreSQL, so the fixture's rollback puts head back.
"""

import importlib.util
from pathlib import Path
from types import ModuleType

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from main import CONSTRAINT_MESSAGES

pytestmark = pytest.mark.db

VERSIONS = Path(__file__).resolve().parent.parent / "alembic" / "versions"
STEM = "c8e3f1a7d529_worker_removals_and_distinct_pairs"
NOTE = "Стас, програміст - дубль картки № {code}, видалено вручну 18.11.2026"


def load() -> ModuleType:
    spec = importlib.util.spec_from_file_location(STEM, VERSIONS / f"{STEM}.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


async def run(db, step: str) -> None:
    module = load()
    await db.run_sync(lambda session: getattr(module, step)(session.connection()))


async def rows(db, sql: str, **params) -> list[tuple]:
    return [tuple(r) for r in (await db.execute(text(sql), params)).all()]


async def refusal(db, sql: str, params: dict | None = None) -> str | None:
    bound = {key: value for key, value in (params or {}).items() if f":{key}" in sql}
    with pytest.raises(IntegrityError) as caught:
        async with db.begin_nested():
            await db.execute(text(sql), bound)
    return getattr(getattr(caught.value.orig, "diag", None), "constraint_name", None)


async def plant_notes(db, make_worker) -> tuple[int, int]:
    """Number D01 noted twice beside one card and once beside another; D02 beside nobody."""
    first = await make_worker()
    second = await make_worker()
    for worker_id, code in (
        (first.id, "D01"),
        (first.id, "D01"),
        (second.id, "D01"),
        (None, "D02"),
    ):
        await db.execute(
            text(
                "INSERT INTO voided_attendances (worker_id, is_present, hours, minutes, "
                "is_auto_self, original_id, work_date, shift_foreman_name, audit, "
                "voided_by_name, reason) VALUES (:w, false, 0, 0, false, 0, DATE '2026-11-17', "
                "'', '[]'::jsonb, :note, 'reset_worker')"
            ),
            {"w": worker_id, "note": NOTE.format(code=code)},
        )
    return first.id, second.id


FILED = (
    "SELECT unique_code, kind, kept_worker_id, removed_worker_id, plan->>'source', "
    "(plan->>'marks')::int FROM worker_removals WHERE unique_code IN ('D01', 'D02') "
    "ORDER BY unique_code"
)
REASONS = (
    "SELECT reason, count(*) FROM voided_attendances WHERE voided_by_name LIKE :like "
    "GROUP BY reason"
)


async def test_up_down_up_files_the_notes_once_each_way(db, make_worker, capsys):
    await run(db, "revert")
    first, _second = await plant_notes(db, make_worker)

    await run(db, "apply")
    expected = [
        ("D01", "merged", first, None, "manual 18.11.2026", 3),
        ("D02", "merged", None, None, "manual 18.11.2026", 1),
    ]
    assert await rows(db, FILED) == expected
    assert await rows(db, REASONS, like="%видалено вручну 18.11.2026") == [("merge", 4)]
    out = capsys.readouterr().out
    assert "номер D01 — відмітки біля кількох карток" in out
    assert "номер D02 — картки, біля якої лишилися відмітки, уже немає" in out

    await run(db, "revert")
    assert await rows(db, REASONS, like="%видалено вручну 18.11.2026") == [("reset_worker", 4)]
    said = "«merge» → «reset_worker»: 4, «empty_card» → «reset_worker»: 0"
    assert said in capsys.readouterr().out
    assert await rows(db, "SELECT to_regclass('public.worker_removals') IS NULL") == [(True,)]

    await run(db, "apply")
    assert await rows(db, FILED) == expected


BY_NUMBER = (
    "SELECT plan->>'number', unique_code, kept_worker_id FROM worker_removals "
    "WHERE plan->>'source' = 'manual 18.11.2026' AND plan->>'number' IN ('D03', 'D04') "
    "ORDER BY plan->>'number'"
)


async def test_a_number_a_card_holds_is_filed_without_a_code_and_a_second_run_files_nothing(
    db, make_worker, capsys
):
    """A6: on the plant all four numbers of 18.11 are held by other live cards today."""
    await run(db, "revert")
    kept = await make_worker()
    await make_worker(unique_code="D03")  # the allocator gave the number out again
    for code in ("D03", "D04"):
        await db.execute(
            text(
                "INSERT INTO voided_attendances (worker_id, is_present, hours, minutes, "
                "is_auto_self, original_id, work_date, shift_foreman_name, audit, "
                "voided_by_name, reason) VALUES (:w, false, 0, 0, false, 0, DATE '2026-11-17', "
                "'', '[]'::jsonb, :note, 'reset_worker')"
            ),
            {"w": kept.id, "note": NOTE.format(code=code)},
        )

    await run(db, "apply")
    assert await rows(db, BY_NUMBER) == [("D03", None, kept.id), ("D04", "D04", kept.id)]
    assert "номер D03 уже має інша картка — записано без номера" in capsys.readouterr().out

    # The back-fill on its own, a second time over the same notes put back:
    # idempotent by the record, since NULL codes are not held by the unique.
    await db.execute(
        text("UPDATE voided_attendances SET reason = 'reset_worker' WHERE voided_by_name LIKE :n"),
        {"n": "%№ D0_, видалено вручну 18.11.2026"},
    )
    module = load()
    filed = await db.run_sync(lambda session: module.backfill(session.connection()))
    assert filed == 0
    assert await rows(db, BY_NUMBER) == [("D03", None, kept.id), ("D04", "D04", kept.id)]


async def test_without_notes_the_backfill_files_nothing(db, capsys):
    await run(db, "revert")
    await db.execute(
        text("DELETE FROM voided_attendances WHERE voided_by_name LIKE '%видалено вручну%'")
    )
    await run(db, "apply")
    assert await rows(db, "SELECT count(*) FROM worker_removals") == [(0,)]
    assert "записано 0 (номери: немає)" in capsys.readouterr().out


async def test_a_hand_made_table_goes_aside_and_comes_back(db, capsys):
    await run(db, "revert")
    await db.execute(text("CREATE TABLE worker_removals (id serial PRIMARY KEY, note text)"))
    await db.execute(text("INSERT INTO worker_removals (note) VALUES ('вручну')"))

    await run(db, "apply")
    assert await rows(db, "SELECT note FROM worker_removals_hand_made") == [("вручну",)]
    assert "відкладено як worker_removals_hand_made (рядків: 1)" in capsys.readouterr().out

    await run(db, "revert")
    assert await rows(db, "SELECT note FROM worker_removals") == [("вручну",)]


async def test_the_new_checks_bite_and_each_has_its_sentence(db, make_worker):
    a = await make_worker()
    b = await make_worker()
    low, high = sorted([a.id, b.id])
    cases = {
        "ck_worker_removals_kind": (
            "INSERT INTO worker_removals (kind, unique_code) VALUES ('gone', 'X1')"
        ),
        "ck_worker_removals_code": (
            "INSERT INTO worker_removals (kind, unique_code) VALUES ('empty', '  ')"
        ),
        # NULL is not blank: a removal that keeps no number (A6) is legal.
        "ck_worker_removals_kept": (
            "INSERT INTO worker_removals (kind, unique_code, kept_worker_id) "
            "VALUES ('empty', 'X2', :low)"
        ),
        "ck_worker_distinct_pairs_order": (
            "INSERT INTO worker_distinct_pairs (worker_a_id, worker_b_id) VALUES (:high, :low)"
        ),
        "ck_voided_attendances_reason": (
            "INSERT INTO voided_attendances (is_present, hours, minutes, is_auto_self, "
            "original_id, work_date, shift_foreman_name, audit, voided_by_name, reason) "
            "VALUES (false, 0, 0, false, 0, DATE '2026-11-17', '', '[]'::jsonb, 'x', 'oops')"
        ),
    }
    ids = {"low": low, "high": high}
    for name, sql in cases.items():
        assert await refusal(db, sql, ids) == name
        assert CONSTRAINT_MESSAGES[name]
    for _ in range(2):  # several removals without a number stand side by side
        await db.execute(text("INSERT INTO worker_removals (kind) VALUES ('empty')"))
    await db.execute(text("INSERT INTO worker_removals (kind, unique_code) VALUES ('empty', 'X3')"))
    duplicate = "INSERT INTO worker_removals (kind, unique_code) VALUES ('merged', 'X3')"
    assert await refusal(db, duplicate) == "uq_worker_removals_code"
