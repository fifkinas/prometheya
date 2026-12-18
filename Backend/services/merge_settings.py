"""How a day two foremen marked differently is settled, and who may change it.

«Р-22» (owner #32, 20.09.2026). `core/timesheet.consolidate_attendance` paid
the lowest figure and let the most recent statement choose an absence's
reason, and both were code. The owner fixed the order of the reasons and asked
for the rule as a setting: `merge_settings`, one row, `id = 1`, seeded by
`d9a4c7e2f318` with `lowest` and «Лікарняний, Відпустка, Відгул, Прогул».

Two readers, deliberately different -- the shape `retention_settings.py` had
until «Ш-5» (16.10.2026) replaced it with `retention_windows.py`:

  * `get_settings` is get-or-seed, for the two routes. It may write, so it
    belongs inside a request's transaction.
  * `load_rule` is what every payer and reporter calls: one SELECT, no write,
    and `core.timesheet.DEFAULT_RULE` when there is no row. That default IS
    the seed, so a database without the row pays exactly as the plant does
    until somebody changes the card -- no warning is logged for it, because
    the export, the grid and the live board read it on every request and a
    warning on each would bury the one that matters.
"""

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from core.errors import ValidationError
from core.timesheet import ABSENCE_LABELS, ABSENCE_REASONS, DEFAULT_RULE, HOURS_RULES, MergeRule
from database.models import AdminActionLog, MergeSettings, Worker

# The action type the journal line is written under. Not in COSMETIC_ACTIONS,
# so a change to how pay is settled outlives every retention window.
JOURNAL_ACTION = "Система"

# The sentences `main.CONSTRAINT_MESSAGES` carries for the two CHECKs a person
# can reach, repeated here rather than imported because `main` imports the
# routers and the routers import this module. A test asserts the copies match.
HOURS_RULE_MESSAGE = "Правило годин при розбіжності - менше або більше"
ORDER_MESSAGE = "Порядок відсутностей має містити всі чотири причини по одному разу"

# How each hours rule reads inside the journal sentence.
HOURS_RULE_LABELS: dict[str, str] = {
    "lowest": "менше",
    "highest": "більше",
}


async def get_settings(db: AsyncSession) -> MergeSettings:
    """The single merge row, created if this database has never had one.

    The migration seeds it, so in the plant it always exists; the upsert is for
    a schema built straight from the models -- a test database, an empty stack.
    The seeded values are the column defaults, the same the migration wrote.
    """
    await db.execute(
        pg_insert(MergeSettings).values(id=1).on_conflict_do_nothing(index_elements=["id"])
    )
    settings = await db.get(MergeSettings, 1)
    assert settings is not None  # noqa: S101 — just inserted if it was missing
    return settings


def _rule_of(row: MergeSettings) -> MergeRule:
    return MergeRule(hours_rule=row.hours_rule, absence_order=tuple(row.absence_order))


async def load_rule(db: AsyncSession) -> MergeRule:
    """The rule every payer and reporter settles a disputed day by.

    A plain SELECT: this runs inside exports, the payments grid and the live
    board, none of which may create a settings row nobody set. A missing row is
    the default rule, which is the seed.
    """
    row = (
        await db.execute(select(MergeSettings).where(MergeSettings.id == 1))
    ).scalar_one_or_none()
    if row is None:
        return DEFAULT_RULE
    return _rule_of(row)


def _validate(hours_rule: str | None, absence_order: list[str] | None) -> None:
    if hours_rule is not None and hours_rule not in HOURS_RULES:
        raise ValidationError(HOURS_RULE_MESSAGE)
    if absence_order is not None and sorted(absence_order) != sorted(ABSENCE_REASONS):
        raise ValidationError(ORDER_MESSAGE)


def _order_words(order: list[str] | tuple[str, ...]) -> str:
    return ", ".join(ABSENCE_LABELS.get(code, code) for code in order)


async def set_rule(
    db: AsyncSession,
    hours_rule: str | None,
    absence_order: list[str] | None,
    actor: Worker,
) -> dict:
    """Change the hours rule, the order of the reasons, or both.

    Both halves are checked before either is written, so a refused order cannot
    leave a changed hours rule behind it. The journal line says what each half
    was and what it became: a pay rule is read months later by somebody asking
    why a disputed day paid what it did.
    """
    _validate(hours_rule, absence_order)

    settings = await get_settings(db)
    parts: list[str] = []

    if hours_rule is not None and hours_rule != settings.hours_rule:
        parts.append(
            f"години - {HOURS_RULE_LABELS[settings.hours_rule]} → {HOURS_RULE_LABELS[hours_rule]}"
        )
        settings.hours_rule = hours_rule

    if absence_order is not None and list(absence_order) != list(settings.absence_order):
        parts.append(
            f"порядок відсутностей - {_order_words(settings.absence_order)} → "
            f"{_order_words(absence_order)}"
        )
        settings.absence_order = list(absence_order)

    if not parts:
        return _answer(settings, changed=False)

    db.add(
        AdminActionLog(
            admin_name=actor.full_name,
            action_type=JOURNAL_ACTION,
            description=f"Правила злиття явки: {'; '.join(parts)}",
        )
    )
    return _answer(settings, changed=True)


def as_dict(settings: MergeSettings) -> dict:
    """The shape both routes answer with, and the card draws from."""
    return {
        "hours_rule": settings.hours_rule,
        "absence_order": list(settings.absence_order),
    }


def _answer(settings: MergeSettings, changed: bool) -> dict:
    return {**as_dict(settings), "changed": changed}
