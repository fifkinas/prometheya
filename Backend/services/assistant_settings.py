"""The assistant's one settings row and the plant's use of it («ПМ-1a» D6, D7, D8).

The `hik_settings` shape: `assistant_settings`, one row, `id = 1`, not seeded.
A database without the row reads the defaults below -- the same numbers as the
columns' server defaults -- and the first save creates it.

  * `load` is one SELECT and never writes: the ask path and the purge read it.
  * `save` is the «Система» card's write, journalled under the person who saved,
    committed by the route so the change and its line land together.

The usage half is the money guard. `assistant_usage_days` holds the plant's
questions and tokens per Kyiv day; the month on «Система» and the monthly budget
are both read from it. The budget counts what is billed at the full input or
output rate -- input, cache writes and output -- and not cache reads, which are
shown beside it: a cached manual read a thousand times is the cheap part, and
counting it would exhaust the budget on the thing caching exists to make cheap.
The money line is that count times the typed price per million: an
approximation (input and output are priced differently), said so in
`docs/assistant.md`, and absent until a price is typed.
"""

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from core.timeutils import now_kyiv, today_kyiv
from database.models import AdminActionLog, AssistantSettings, AssistantUsageDay, Worker

JOURNAL_ACTION = "Асистент"

DEFAULT_MODEL = "claude-sonnet-5-5"
DEFAULT_QUESTIONS_PER_DAY = 40
DEFAULT_MONTHLY_TOKEN_BUDGET = 2_000_000
DEFAULT_KEEP_DAYS = 90


@dataclass(frozen=True)
class Settings:
    """The row as the ask path reads it; a missing row is these defaults."""

    model: str = DEFAULT_MODEL
    questions_per_day: int = DEFAULT_QUESTIONS_PER_DAY
    monthly_token_budget: int = DEFAULT_MONTHLY_TOKEN_BUDGET
    keep_days: int = DEFAULT_KEEP_DAYS
    price_per_million: Decimal | None = None
    updated_at: str | None = None
    updated_by: str | None = None


FIELD_WORDS = {
    "model": "модель",
    "questions_per_day": "питань на людину за день",
    "monthly_token_budget": "токенів на місяць",
    "keep_days": "зберігати розмови, днів",
    "price_per_million": "ціна за мільйон токенів",
}


async def load(db: AsyncSession) -> Settings:
    """The settings as they stand; the defaults when nobody has saved any."""
    row = (
        await db.execute(select(AssistantSettings).where(AssistantSettings.id == 1))
    ).scalar_one_or_none()
    if row is None:
        return Settings()
    return Settings(
        model=row.model,
        questions_per_day=row.questions_per_day,
        monthly_token_budget=int(row.monthly_token_budget),
        keep_days=row.keep_days,
        price_per_million=row.price_per_million,
        updated_at=row.updated_at.isoformat() if row.updated_at else None,
        updated_by=row.updated_by,
    )


def _word(value: Any) -> str:
    return "—" if value is None else str(value)


async def save(
    db: AsyncSession,
    *,
    model: str,
    questions_per_day: int,
    monthly_token_budget: int,
    keep_days: int,
    price_per_million: Decimal | None,
    actor: Worker,
) -> Settings:
    """Write the card's five values and journal what changed. No commit.

    The values are checked by the table's constraints (invariant 9), whose
    Ukrainian sentences reach the card through `CONSTRAINT_MESSAGES`. An
    unchanged save writes nothing.
    """
    before = await load(db)
    after = {
        "model": model,
        "questions_per_day": questions_per_day,
        "monthly_token_budget": monthly_token_budget,
        "keep_days": keep_days,
        "price_per_million": price_per_million,
    }
    changed = [name for name, value in after.items() if getattr(before, name) != value]
    if not changed:
        return before
    stamp = now_kyiv()
    values = {**after, "updated_at": stamp, "updated_by": actor.full_name}
    await db.execute(
        pg_insert(AssistantSettings)
        .values(id=1, **values)
        .on_conflict_do_update(index_elements=["id"], set_=values)
    )
    db.add(
        AdminActionLog(
            admin_name=actor.full_name,
            action_type=JOURNAL_ACTION,
            description="Асистент: налаштування — "
            + "; ".join(
                f"{FIELD_WORDS[name]}: {_word(getattr(before, name))} → {_word(after[name])}"
                for name in changed
            ),
        )
    )
    await db.flush()
    return await load(db)


# --- usage ------------------------------------------------------------------


def month_start(day: date) -> date:
    return day.replace(day=1)


async def add_usage(
    db: AsyncSession,
    *,
    questions: int = 0,
    input_tokens: int = 0,
    output_tokens: int = 0,
    cache_read_tokens: int = 0,
    cache_write_tokens: int = 0,
) -> None:
    """Add to today's row, created on first use (invariant 8). No commit."""
    values = {
        "questions": questions,
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "cache_read_tokens": cache_read_tokens,
        "cache_write_tokens": cache_write_tokens,
    }
    table = AssistantUsageDay.__table__
    await db.execute(
        pg_insert(AssistantUsageDay)
        .values(day=today_kyiv(), **values)
        .on_conflict_do_update(
            index_elements=["day"],
            set_={name: table.c[name] + value for name, value in values.items()},
        )
    )


async def month_usage(db: AsyncSession, day: date | None = None) -> dict[str, int]:
    """The month to date: questions and the four token counts, summed."""
    today = day or today_kyiv()
    row = (
        await db.execute(
            select(
                func.coalesce(func.sum(AssistantUsageDay.questions), 0),
                func.coalesce(func.sum(AssistantUsageDay.input_tokens), 0),
                func.coalesce(func.sum(AssistantUsageDay.output_tokens), 0),
                func.coalesce(func.sum(AssistantUsageDay.cache_read_tokens), 0),
                func.coalesce(func.sum(AssistantUsageDay.cache_write_tokens), 0),
            ).where(AssistantUsageDay.day >= month_start(today), AssistantUsageDay.day <= today)
        )
    ).one()
    questions, input_tokens, output_tokens, cache_read, cache_write = (int(v) for v in row)
    return {
        "questions": questions,
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "cache_read_tokens": cache_read,
        "cache_write_tokens": cache_write,
        # What the budget is checked against (the module docstring).
        "billed_tokens": input_tokens + cache_write + output_tokens,
    }


def money(billed_tokens: int, price_per_million: Decimal | None) -> float | None:
    """The approximate cost in the typed price's currency, or None without a price."""
    if price_per_million is None:
        return None
    return float(
        (Decimal(billed_tokens) * price_per_million / Decimal(1_000_000)).quantize(Decimal("0.01"))
    )


def as_dict(settings: Settings) -> dict[str, Any]:
    """The card's settings, the price as a JSON number (invariant 5 is about stock)."""
    return {
        "model": settings.model,
        "questions_per_day": settings.questions_per_day,
        "monthly_token_budget": settings.monthly_token_budget,
        "keep_days": settings.keep_days,
        "price_per_million": (
            float(settings.price_per_million) if settings.price_per_million is not None else None
        ),
        "updated_at": settings.updated_at,
        "updated_by": settings.updated_by,
    }
