"""
Structural pin: the models stay annotated, and mypy stays switched on (4.4).

`database/models.py` used plain `Column()` with no `Mapped[]` annotation, so a
type checker read every loaded attribute as the column descriptor rather than
its value. That produced a flood of false errors in anything that touched a
row, and the answer at the time was to switch mypy off for twenty-eight
service and router modules with `ignore_errors = true`.

Both halves are gone now. What the exemption had been covering was a handful
of real defects, pinned in `test_nullable_columns_are_not_assumed.py` -- and
the way they stayed invisible for a year is the thing worth preventing, not
the defects themselves.

So two rules, both readable off the source:

  * a new column is declared the way the others are, or the annotations stop
    being the whole picture and `cast()` starts creeping back;
  * `ignore_errors` never returns to pyproject.toml. Relaxing one rule for a
    named module (`disallow_untyped_defs`) is a different thing from turning
    the checker off, and only the second is refused here.
"""

import re
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent
MODELS = BACKEND / "database" / "models.py"
PYPROJECT = BACKEND / "pyproject.toml"

BARE_COLUMN = re.compile(r"^\s+\w+ = Column\(", re.M)
MAPPED = re.compile(r"^\s+\w+: Mapped\[[^\]]+\] = (mapped_column|relationship)\(", re.M)


def test_every_model_attribute_carries_its_type():
    source = MODELS.read_text(encoding="utf-8")

    stragglers = BARE_COLUMN.findall(source)
    assert not stragglers, (
        f"{len(stragglers)} attribute(s) still declared with a bare Column(). "
        "Write `name: Mapped[T] = mapped_column(...)` -- the annotation is what "
        "lets a caller be checked, and `T | None` is what says the column is nullable."
    )
    assert len(MAPPED.findall(source)) > 150, "the models file suddenly has almost no columns"


def test_a_nullable_column_says_so_in_its_annotation():
    """
    Not a spot check: SQLAlchemy derives nullability from the annotation when
    the call does not state it, so a `Mapped[str]` over a column the database
    lets be NULL would quietly propose a schema change on the next
    `alembic check`. The DDL is the authority, and it agrees with these.
    """
    source = MODELS.read_text(encoding="utf-8")

    declared_optional = re.findall(r"^\s+(\w+): Mapped\[[^\]]*\| None\]", source, re.M)
    assert "phone" in declared_optional
    assert "unique_code" in declared_optional, (
        "workers.unique_code is nullable in the schema; saying otherwise here is how "
        "`Worker.unique_code == None` rendering as IS NULL stayed invisible"
    )

    non_optional = re.findall(r"^\s+(\w+): Mapped\[(?!.*\| None)[^\]]+\]", source, re.M)
    assert "full_name" in non_optional
    assert "system_role" in non_optional


def test_mypy_is_not_switched_off_for_anybody():
    # Settings only: the comment above the surviving override says the word, and
    # a rule that its own explanation trips is a rule nobody keeps.
    settings = [
        line
        for line in PYPROJECT.read_text(encoding="utf-8").splitlines()
        if not line.lstrip().startswith("#")
    ]

    assert not [line for line in settings if "ignore_errors" in line], (
        "`ignore_errors = true` is back in pyproject.toml. It hid the nullable-column "
        "defects for a year; if a module cannot be checked, fix the module."
    )
