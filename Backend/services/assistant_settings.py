"""The assistant's one settings row and the plant's use of it («ПМ-1a» D6, D7, D8; «ПМ-3»).

The `hik_settings` shape: `assistant_settings`, one row, `id = 1`, not seeded.
A database without the row reads the defaults below -- the same numbers as the
columns' server defaults -- and the first save creates it.

  * `load` is one SELECT and never writes: the ask path and the purge read it.
  * `save` is the «Система» card's write, journalled under the person who saved,
    committed by the route so the change and its line land together.

The usage half is the money guard. `assistant_usage_days` holds the plant's
questions, tokens, searches and money per Kyiv day. Since «ПМ-3» (P-214 A3,
A5) the money is the sum of the answers' own prices, each reckoned from the
usage the service reported (`services/assistant_catalog.py`), and the month
has a limit in dollars, «Ліміт на місяць» ($60 by default): at 80 % the
holders of `manage_assistant` get one Telegram line (`warned_month` keeps it
to one a month), at 100 % «Інженерні рішення» and «Найскладніші задачі» stop,
and «Повсякденні задачі» answer on to 120 % (`services/assistant.ask`).

The internet search («ПМ-2b», P-195.5) ships off. Its searches are counted per
day beside the tokens, `web_searches`, from the API's own usage counter; the
plant-wide cap «Пошуків на день» is reckoned against today's count and the web
answers still being made before a question «В інтернеті» is stored
(`assistant._search_allowance`, P-197 D3).

The columns of «ПМ-2e» and before that the card no longer edits (`model`,
`public_models`, `public_max_effort`, `monthly_token_budget`,
`price_per_million`, `price_per_thousand_searches`) stay in the table until the
next migration and are neither read nor written here.
"""

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from core.timeutils import now_kyiv, today_kyiv
from database.models import (
    AdminActionLog,
    AssistantSettings,
    AssistantUsageDay,
    Worker,
)

JOURNAL_ACTION = "Асистент"

DEFAULT_QUESTIONS_PER_DAY = 40
DEFAULT_KEEP_DAYS = 90
DEFAULT_WEB_SEARCHES_PER_DAY = 30
DEFAULT_MONTHLY_USD_LIMIT = Decimal("60.00")
DEFAULT_HARDEST_PER_DAY = 10
# The share of the month's limit at which the holders of `manage_assistant`
# are told, and the share up to which «Повсякденні задачі» still answer (A5).
WARN_SHARE = Decimal("0.8")
EVERYDAY_SHARE = Decimal("1.2")


class _Keep:
    """A save's «leave this value as it is»: a field the card did not send."""


KEEP = _Keep()


@dataclass(frozen=True)
class Settings:
    """The row as the ask path reads it; a missing row is these defaults."""

    questions_per_day: int = DEFAULT_QUESTIONS_PER_DAY
    keep_days: int = DEFAULT_KEEP_DAYS
    updated_at: str | None = None
    updated_by: str | None = None
    web_search_enabled: bool = False
    web_searches_per_day: int = DEFAULT_WEB_SEARCHES_PER_DAY
    # «ПМ-3»: the month's limit in dollars and «Найскладніших задач за день».
    monthly_usd_limit: Decimal = DEFAULT_MONTHLY_USD_LIMIT
    hardest_per_day: int = DEFAULT_HARDEST_PER_DAY


FIELD_WORDS = {
    "monthly_usd_limit": "ліміт на місяць, $",
    "questions_per_day": "питань на людину за день",
    "hardest_per_day": "найскладніших задач за день",
    "keep_days": "зберігати розмови, днів",
    "web_search_enabled": "пошук в інтернеті",
    "web_searches_per_day": "пошуків на день",
}


async def load(db: AsyncSession) -> Settings:
    """The settings as they stand; the defaults when nobody has saved any."""
    row = (
        await db.execute(select(AssistantSettings).where(AssistantSettings.id == 1))
    ).scalar_one_or_none()
    if row is None:
        return Settings()
    return Settings(
        questions_per_day=row.questions_per_day,
        keep_days=row.keep_days,
        updated_at=row.updated_at.isoformat() if row.updated_at else None,
        updated_by=row.updated_by,
        web_search_enabled=row.web_search_enabled,
        web_searches_per_day=row.web_searches_per_day,
        monthly_usd_limit=row.monthly_usd_limit,
        hardest_per_day=row.hardest_per_day,
    )


def _word(value: Any) -> str:
    """A value as the journal line writes it."""
    if isinstance(value, bool):
        return "увімкнено" if value else "вимкнено"
    if isinstance(value, Decimal):
        return f"{value.normalize():f}".replace(".", ",")
    return "-" if value is None else str(value)


async def save(
    db: AsyncSession,
    *,
    actor: Worker,
    monthly_usd_limit: Decimal | _Keep = KEEP,
    questions_per_day: int | _Keep = KEEP,
    hardest_per_day: int | _Keep = KEEP,
    keep_days: int | _Keep = KEEP,
    web_search_enabled: bool | _Keep = KEEP,
    web_searches_per_day: int | _Keep = KEEP,
) -> Settings:
    """Write the card's values and journal what changed. No commit.

    The values are checked by the table's constraints (invariant 9), whose
    Ukrainian sentences reach the card through `CONSTRAINT_MESSAGES`. An
    unchanged save writes nothing. A field left `KEEP` stays as it is.
    """
    before = await load(db)
    after: dict[str, Any] = {
        "monthly_usd_limit": monthly_usd_limit,
        "questions_per_day": questions_per_day,
        "hardest_per_day": hardest_per_day,
        "keep_days": keep_days,
        "web_search_enabled": web_search_enabled,
        "web_searches_per_day": web_searches_per_day,
    }
    after = {
        name: getattr(before, name) if isinstance(value, _Keep) else value
        for name, value in after.items()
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
            description="Асистент, налаштування: "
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
    web_searches: int = 0,
    cost_usd: Decimal = Decimal(0),
) -> None:
    """Add to today's row, created on first use (invariant 8). No commit."""
    values: dict[str, Any] = {
        "questions": questions,
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "cache_read_tokens": cache_read_tokens,
        "cache_write_tokens": cache_write_tokens,
        "web_searches": web_searches,
        "cost_usd": cost_usd,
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


async def searches_today(db: AsyncSession) -> int:
    """The plant's internet searches today: what «Пошуків на день» is checked against."""
    count = (
        await db.execute(
            select(AssistantUsageDay.web_searches).where(AssistantUsageDay.day == today_kyiv())
        )
    ).scalar_one_or_none()
    return int(count or 0)


async def month_usage(db: AsyncSession, day: date | None = None) -> dict[str, Any]:
    """The month to date: questions, the four token counts, the searches and the money."""
    today = day or today_kyiv()
    row = (
        await db.execute(
            select(
                func.coalesce(func.sum(AssistantUsageDay.questions), 0),
                func.coalesce(func.sum(AssistantUsageDay.input_tokens), 0),
                func.coalesce(func.sum(AssistantUsageDay.output_tokens), 0),
                func.coalesce(func.sum(AssistantUsageDay.cache_read_tokens), 0),
                func.coalesce(func.sum(AssistantUsageDay.cache_write_tokens), 0),
                func.coalesce(func.sum(AssistantUsageDay.web_searches), 0),
                func.coalesce(func.sum(AssistantUsageDay.cost_usd), 0),
            ).where(AssistantUsageDay.day >= month_start(today), AssistantUsageDay.day <= today)
        )
    ).one()
    questions, input_tokens, output_tokens, cache_read, cache_write, searches, money = row
    return {
        "questions": int(questions),
        "input_tokens": int(input_tokens),
        "output_tokens": int(output_tokens),
        "cache_read_tokens": int(cache_read),
        "cache_write_tokens": int(cache_write),
        "web_searches": int(searches),
        "cost_usd": Decimal(money),
    }


async def month_cost(db: AsyncSession, day: date | None = None) -> Decimal:
    """The month's money to date, what «Ліміт на місяць» is checked against."""
    today = day or today_kyiv()
    total = await db.scalar(
        select(func.coalesce(func.sum(AssistantUsageDay.cost_usd), 0)).where(
            AssistantUsageDay.day >= month_start(today), AssistantUsageDay.day <= today
        )
    )
    return Decimal(total or 0)


async def claim_warning(db: AsyncSession, month: date) -> bool:
    """Mark this month's 80 % notice as sent; True only for the one call that marked it.

    One statement, so two answers finishing together cannot both send it. A
    database without the settings row gets the row, with the defaults. No commit.
    """
    stamp = (
        await db.execute(
            pg_insert(AssistantSettings)
            .values(id=1, warned_month=month)
            .on_conflict_do_update(
                index_elements=["id"],
                set_={"warned_month": month},
                where=AssistantSettings.warned_month.is_distinct_from(month),
            )
            .returning(AssistantSettings.id)
        )
    ).scalar_one_or_none()
    return stamp is not None


def as_dict(settings: Settings) -> dict[str, Any]:
    """The card's settings, the limit as a JSON number (invariant 5 is about stock)."""
    return {
        "monthly_usd_limit": float(settings.monthly_usd_limit),
        "questions_per_day": settings.questions_per_day,
        "hardest_per_day": settings.hardest_per_day,
        "keep_days": settings.keep_days,
        "updated_at": settings.updated_at,
        "updated_by": settings.updated_by,
        "web_search_enabled": settings.web_search_enabled,
        "web_searches_per_day": settings.web_searches_per_day,
    }
