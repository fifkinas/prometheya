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

The internet search («ПМ-2b», P-195.5) ships off. Its searches are counted per
day beside the tokens, `web_searches`, from the API's own usage counter; the
plant-wide cap «Пошуків на день» is reckoned against today's count and the web
answers still being made before a question «В інтернеті» is stored
(`assistant._search_allowance`, P-197 D3). With «Ціна за 1000 пошуків» typed, the money
line adds the month's searches at that price.

The model and the level («ПМ-2e», P-198 D2): «Модель» is one of the code's
table (`core/assistant_models.py`); «Моделі для всіх» and
«Найвищий рівень для всіх» are what everybody but the card's managers may
pick. The price is one
number for the card's model, so the money line is drawn only while every
answer of the month was made with that model (`mixed_models`); otherwise the
card says to read the sum in the service's console.
"""

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Any

from sqlalchemy import exists, func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from core import assistant_models
from core.timeutils import now_kyiv, start_of_day_kyiv, today_kyiv
from database.models import (
    AdminActionLog,
    AssistantMessage,
    AssistantSettings,
    AssistantUsageDay,
    Worker,
)

JOURNAL_ACTION = "Асистент"

DEFAULT_MODEL = assistant_models.DEFAULT_MODEL
DEFAULT_QUESTIONS_PER_DAY = 40
DEFAULT_MONTHLY_TOKEN_BUDGET = 2_000_000
DEFAULT_KEEP_DAYS = 90
DEFAULT_WEB_SEARCHES_PER_DAY = 30


class _Keep:
    """A save's «leave this value as it is»: an older card sends no search or pick fields."""


KEEP = _Keep()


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
    web_search_enabled: bool = False
    web_searches_per_day: int = DEFAULT_WEB_SEARCHES_PER_DAY
    price_per_thousand_searches: Decimal | None = None
    # «ПМ-2e»: the models everybody may pick besides `model`, in the table's
    # order, and the highest level everybody may pick.
    public_models: tuple[str, ...] = ()
    public_max_effort: str = assistant_models.DEFAULT_LEVEL


FIELD_WORDS = {
    "model": "модель",
    "questions_per_day": "питань на людину за день",
    "monthly_token_budget": "токенів на місяць",
    "keep_days": "зберігати розмови, днів",
    "price_per_million": "ціна за мільйон токенів",
    "web_search_enabled": "пошук в інтернеті",
    "web_searches_per_day": "пошуків на день",
    "price_per_thousand_searches": "ціна за 1000 пошуків",
    "public_models": "моделі для всіх",
    "public_max_effort": "найвищий рівень для всіх",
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
        web_search_enabled=row.web_search_enabled,
        web_searches_per_day=row.web_searches_per_day,
        price_per_thousand_searches=row.price_per_thousand_searches,
        public_models=tuple(row.public_models or ()),
        public_max_effort=row.public_max_effort,
    )


def _model_name(model_id: str) -> str:
    known = assistant_models.BY_ID.get(model_id)
    return known.name if known is not None else model_id


def _word(name: str, value: Any) -> str:
    """A value as the journal line writes it: models and levels by the names people read."""
    if name == "public_models":
        return ", ".join(_model_name(model_id) for model_id in value) or "-"
    if name == "public_max_effort":
        return assistant_models.LEVEL_NAMES.get(value, str(value))
    if name == "model":
        return _model_name(value)
    if isinstance(value, bool):
        return "увімкнено" if value else "вимкнено"
    return "-" if value is None else str(value)


def ordered_models(models: list[str] | tuple[str, ...]) -> tuple[str, ...]:
    """Each model once, the table's first in its order; one it does not know last.

    The route refuses an unknown model with its own sentence; one that slips
    past it is kept, for the table's CHECK to refuse rather than to vanish.
    """
    unique = list(dict.fromkeys(models))
    known = [model_id for model_id in assistant_models.MODEL_IDS if model_id in unique]
    return (*known, *(model_id for model_id in unique if model_id not in known))


async def save(
    db: AsyncSession,
    *,
    model: str,
    questions_per_day: int,
    monthly_token_budget: int,
    keep_days: int,
    price_per_million: Decimal | None,
    actor: Worker,
    web_search_enabled: bool | _Keep = KEEP,
    web_searches_per_day: int | _Keep = KEEP,
    price_per_thousand_searches: Decimal | _Keep | None = KEEP,
    public_models: list[str] | _Keep = KEEP,
    public_max_effort: str | _Keep = KEEP,
) -> Settings:
    """Write the card's values and journal what changed. No commit.

    The values are checked by the table's constraints (invariant 9), whose
    Ukrainian sentences reach the card through `CONSTRAINT_MESSAGES`. An
    unchanged save writes nothing. A search or pick field left `KEEP` stays
    as it is.
    """
    before = await load(db)
    after: dict[str, Any] = {
        "model": model,
        "questions_per_day": questions_per_day,
        "monthly_token_budget": monthly_token_budget,
        "keep_days": keep_days,
        "price_per_million": price_per_million,
        "web_search_enabled": web_search_enabled,
        "web_searches_per_day": web_searches_per_day,
        "price_per_thousand_searches": price_per_thousand_searches,
        "public_models": (
            public_models if isinstance(public_models, _Keep) else ordered_models(public_models)
        ),
        "public_max_effort": public_max_effort,
    }
    after = {
        name: getattr(before, name) if isinstance(value, _Keep) else value
        for name, value in after.items()
    }
    changed = [name for name, value in after.items() if getattr(before, name) != value]
    if not changed:
        return before
    stamp = now_kyiv()
    values = {
        **after,
        "public_models": list(after["public_models"]),
        "updated_at": stamp,
        "updated_by": actor.full_name,
    }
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
                f"{FIELD_WORDS[name]}: {_word(name, getattr(before, name))} → "
                f"{_word(name, after[name])}"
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
) -> None:
    """Add to today's row, created on first use (invariant 8). No commit."""
    values = {
        "questions": questions,
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "cache_read_tokens": cache_read_tokens,
        "cache_write_tokens": cache_write_tokens,
        "web_searches": web_searches,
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


async def month_usage(db: AsyncSession, day: date | None = None) -> dict[str, int]:
    """The month to date: questions, the four token counts and the searches, summed."""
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
            ).where(AssistantUsageDay.day >= month_start(today), AssistantUsageDay.day <= today)
        )
    ).one()
    questions, input_tokens, output_tokens, cache_read, cache_write, searches = (
        int(v) for v in row
    )
    return {
        "questions": questions,
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "cache_read_tokens": cache_read,
        "cache_write_tokens": cache_write,
        # What the budget is checked against (the module docstring).
        "billed_tokens": input_tokens + cache_write + output_tokens,
        "web_searches": searches,
    }


async def mixed_models(db: AsyncSession, model: str, day: date | None = None) -> bool:
    """Whether an answer of the month was made with a model other than `model`.

    The price per million is the card's model's, so its money line holds only
    while every answer was made with it. Read from the answers themselves
    (`assistant_messages.model`): a conversation purged by
    «Зберігати розмови» before the month ends takes its answers out of this
    check.
    """
    since = start_of_day_kyiv(month_start(day or today_kyiv()))
    other = await db.scalar(
        select(
            exists().where(
                AssistantMessage.role == "assistant",
                AssistantMessage.created_at >= since,
                AssistantMessage.model.isnot(None),
                AssistantMessage.model != model,
            )
        )
    )
    return bool(other)


def money(
    billed_tokens: int,
    price_per_million: Decimal | None,
    web_searches: int = 0,
    price_per_thousand_searches: Decimal | None = None,
) -> float | None:
    """The approximate cost in the typed price's currency, or None without a token price.

    The searches are added only beside the tokens: a money line of searches
    alone would read as the whole bill and be most of it missing.
    """
    if price_per_million is None:
        return None
    total = Decimal(billed_tokens) * price_per_million / Decimal(1_000_000)
    if price_per_thousand_searches is not None:
        total += Decimal(web_searches) * price_per_thousand_searches / Decimal(1000)
    return float(total.quantize(Decimal("0.01")))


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
        "web_search_enabled": settings.web_search_enabled,
        "web_searches_per_day": settings.web_searches_per_day,
        "price_per_thousand_searches": (
            float(settings.price_per_thousand_searches)
            if settings.price_per_thousand_searches is not None
            else None
        ),
        "public_models": list(settings.public_models),
        "public_max_effort": settings.public_max_effort,
    }
