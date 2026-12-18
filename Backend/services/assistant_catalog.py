"""The models behind the assistant's presets, their prices, and what an answer costs.

«ПМ-3a», plan P-214 A1-A4. A preset names a model family
(`core/assistant_models.PRESETS`); the family's current row of
`assistant_models` is the model id a question goes to, resolved when the
question is accepted. The rows carry four prices per million tokens, the
`claude-api` skill's figures for the seeded three; a newer model gets its
prices from the person who moves a preset to it («Система», «ПМ-3d»,
`services/assistant_upgrade.py`).

The cost of an answer (A3) is reckoned once, when it is answered, from the
usage the service reported for every request of it, and stored on the row:

  * a request answered after a server-side fallback reports each attempt in
    `usage.iterations` (the `claude-api` skill: "the per-attempt source of
    truth; top-level `usage` covers only the attempt that produced the
    returned message", and "fallback attempts bill at the fallback model's
    rates"), so each attempt is priced by its own model;
  * any other request is its top-level usage, priced by the model that
    produced it (`response.model`, else the one asked for);
  * every internet search adds `SEARCH_PRICE` ($10 per 1 000, the skill).

A model that is not a row is priced from `OTHER_PRICES` (the fallbacks the
service may route to), else at the asked model's prices. A fallback credit
the service may grant is not subtracted: the stored price errs high.
"""

from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from sqlalchemy import Integer, and_, cast, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from core import assistant_models
from core.timeutils import start_of_day_kyiv
from database.models import AssistantMessage, AssistantModel

SEARCH_PRICE = Decimal("0.01")
MILLION = Decimal(1_000_000)
PLACES = Decimal("0.000001")
# The answers a preset's price line is the median of, and the fewest it needs (A2).
SAMPLE = 20
FEWEST = 3


@dataclass(frozen=True)
class Prices:
    """Dollars per million tokens."""

    input: Decimal
    output: Decimal
    cache_write: Decimal
    cache_read: Decimal


# The models a server-side fallback may answer with that are not rows of the
# table, at the `claude-api` skill's prices (its model table, cached
# 2026-11-03; a cache write 1,25 times the input, a cache read as the skill
# gives it for each model).
OTHER_PRICES: dict[str, Prices] = {
    "claude-fable-5-1": Prices(Decimal("10"), Decimal("50"), Decimal("12.50"), Decimal("0.25")),
    "claude-opus-5": Prices(Decimal("5"), Decimal("25"), Decimal("6.25"), Decimal("0.50")),
    "claude-opus-4-8": Prices(Decimal("5"), Decimal("25"), Decimal("6.25"), Decimal("0.50")),
    "claude-sonnet-5": Prices(Decimal("2"), Decimal("10"), Decimal("2.50"), Decimal("0.20")),
}


@dataclass(frozen=True)
class Current:
    """The model a family's preset runs on now."""

    id: str
    name: str
    family: str
    prices: Prices


@dataclass(frozen=True)
class Attempt:
    """One billed attempt of a request: the model that ran it and its tokens."""

    model: str
    input: int = 0
    output: int = 0
    cache_write: int = 0
    cache_read: int = 0


def prices_of(row: AssistantModel) -> Prices | None:
    if (
        row.price_input is None
        or row.price_output is None
        or row.price_cache_write is None
        or row.price_cache_read is None
    ):
        return None
    return Prices(row.price_input, row.price_output, row.price_cache_write, row.price_cache_read)


async def current_models(db: AsyncSession) -> dict[str, Current]:
    """Family -> the model its preset runs on now; a family without one is absent."""
    rows = (
        (await db.execute(select(AssistantModel).where(AssistantModel.is_current.is_(True))))
        .scalars()
        .all()
    )
    found: dict[str, Current] = {}
    for row in rows:
        prices = prices_of(row)
        if prices is not None:
            found[row.family] = Current(row.id, row.name, row.family, prices)
    return found


async def known_prices(db: AsyncSession, model_ids: set[str]) -> dict[str, Prices]:
    """The table's prices of these models; one without prices or not a row is absent."""
    if not model_ids:
        return {}
    rows = (
        (await db.execute(select(AssistantModel).where(AssistantModel.id.in_(model_ids))))
        .scalars()
        .all()
    )
    found: dict[str, Prices] = {}
    for row in rows:
        prices = prices_of(row)
        if prices is not None:
            found[row.id] = prices
    return found


def _field(item: Any, name: str) -> Any:
    return item.get(name) if isinstance(item, dict) else getattr(item, name, None)


def _tokens(item: Any, name: str) -> int:
    return int(_field(item, name) or 0)


def attempts_of(response: Any, asked_model: str) -> list[Attempt]:
    """The billed attempts of one response (the module docstring)."""
    usage = _field(response, "usage")
    if usage is None:
        return []
    served = _field(response, "model") or asked_model
    iterations = _field(usage, "iterations") or []
    if iterations:
        attempts = []
        for entry in iterations:
            kind = _field(entry, "type")
            model = _field(entry, "model") or (
                served if kind == "fallback_message" else asked_model
            )
            attempts.append(
                Attempt(
                    model=str(model),
                    input=_tokens(entry, "input_tokens"),
                    output=_tokens(entry, "output_tokens"),
                    cache_write=_tokens(entry, "cache_creation_input_tokens"),
                    cache_read=_tokens(entry, "cache_read_input_tokens"),
                )
            )
        return attempts
    return [
        Attempt(
            model=str(served),
            input=_tokens(usage, "input_tokens"),
            output=_tokens(usage, "output_tokens"),
            cache_write=_tokens(usage, "cache_creation_input_tokens"),
            cache_read=_tokens(usage, "cache_read_input_tokens"),
        )
    ]


def cost(
    attempts: list[Attempt],
    searches: int,
    prices: dict[str, Prices],
    asked: Prices | None,
) -> Decimal | None:
    """The answer's price in dollars; None when a model of it has no price at all."""
    total = Decimal(0)
    for attempt in attempts:
        rate = prices.get(attempt.model) or OTHER_PRICES.get(attempt.model) or asked
        if rate is None:
            return None
        total += (
            attempt.input * rate.input
            + attempt.output * rate.output
            + attempt.cache_write * rate.cache_write
            + attempt.cache_read * rate.cache_read
        ) / MILLION
    total += searches * SEARCH_PRICE
    return total.quantize(PLACES, rounding=ROUND_HALF_UP)


# --- the composer's lines and the card's table ---------------------------------


async def preset_stats(db: AsyncSession) -> dict[str, dict[str, Any]]:
    """Per preset: its last `SAMPLE` priced answers, their median price and time (A2).

    A finished answer with a price counts; one of before «ПМ-3» counts when the
    migration gave it the preset its pair was. The seconds are from the
    question to the answer, as the person waited.
    """
    seconds = func.extract("epoch", AssistantMessage.answered_at - AssistantMessage.created_at)
    ranked = (
        select(
            AssistantMessage.preset.label("preset"),
            AssistantMessage.cost_usd.label("cost"),
            seconds.label("seconds"),
            func.row_number()
            .over(partition_by=AssistantMessage.preset, order_by=AssistantMessage.id.desc())
            .label("place"),
        )
        .where(
            AssistantMessage.preset.isnot(None),
            AssistantMessage.status == "done",
            AssistantMessage.cost_usd.isnot(None),
            AssistantMessage.answered_at.isnot(None),
        )
        .subquery()
    )
    rows = (
        await db.execute(
            select(
                ranked.c.preset,
                func.count(),
                func.percentile_cont(0.5).within_group(ranked.c.cost),
                func.percentile_cont(0.5).within_group(ranked.c.seconds),
            )
            .where(ranked.c.place <= SAMPLE)
            .group_by(ranked.c.preset)
        )
    ).all()
    found: dict[str, dict[str, Any]] = {}
    for preset, count, median_cost, median_seconds in rows:
        found[preset] = {
            "answers": int(count),
            "median_usd": float(median_cost) if median_cost is not None else None,
            "median_seconds": float(median_seconds) if median_seconds is not None else None,
        }
    return found


def times_dearer(median: float | None, base: float | None) -> int | None:
    """«у N разів дорожче» against the first preset: N rounded, shown from 2 up."""
    if median is None or base is None or base <= 0:
        return None
    times = int(Decimal(str(median / base)).quantize(Decimal(1), rounding=ROUND_HALF_UP))
    return times if times >= 2 else None


async def month_by_preset(db: AsyncSession, month_start: date) -> dict[str, dict[str, Any]]:
    """Per preset: this month's finished answers and their money (the card's table).

    Read from the answers themselves, so a conversation purged by
    «Зберігати розмови» takes its answers out; the month's total on the card
    is the usage days', which the purge leaves alone.
    """
    since = start_of_day_kyiv(month_start)
    rows = (
        await db.execute(
            select(
                AssistantMessage.preset,
                cast(func.count(), Integer),
                func.coalesce(func.sum(AssistantMessage.cost_usd), 0),
            )
            .where(
                and_(
                    AssistantMessage.preset.isnot(None),
                    AssistantMessage.status == "done",
                    AssistantMessage.created_at >= since,
                )
            )
            .group_by(AssistantMessage.preset)
        )
    ).all()
    return {preset: {"answers": int(count), "usd": float(total)} for preset, count, total in rows}


def family_preset(family: str) -> assistant_models.Preset | None:
    """The preset that runs on this family."""
    for preset in assistant_models.PRESETS:
        if preset.family == family:
            return preset
    return None
