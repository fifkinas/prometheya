"""A newer model for a preset, found once a day and moved to with one press.

«ПМ-3d», plan P-214 A4. Two halves:

* `check_new_models` -- the scheduler's job, once a day under `job_guard`. One
  request to the Models API (`GET /v1/models`, free of charge). A model newer
  than its family's current one is added to `assistant_models` without prices
  and not current, and the programmer gets one Telegram line. Nothing moves:
  the presets keep answering on the model they had.
* `try_and_switch` -- «Перевірити і перейти» on the «Система» card. The prices
  the person confirmed (prefilled from the current model) are stored, ONE trial
  request goes out in the shape a real question has (the system blocks, the
  panel's tools, the preset's level and length, streamed where the preset
  streams), and the family's current model moves only when the trial was
  answered. Otherwise the row keeps why, and the card says it; the preset stays.

Newer is read from the model name: `claude-<family>-<major>[-<minor>]`, each
part one or two digits. A name with a date suffix or any other shape is never
taken for a newer model; a model the service lists as deprecated or retired
neither. The trial is one short question, billed like any answer; its price is
added to the day, so the month's money counts it.

The module imports `services.assistant` for the client, the key and the
request; `services.assistant` never imports this one.
"""

import asyncio
import html
import re
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any

import anthropic
from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from core import assistant_models
from core.errors import ConflictError, NotFoundError, ValidationError
from core.logger import logger
from core.timeutils import now_kyiv
from database.models import AdminActionLog, AssistantModel, Worker
from services import (
    assistant,
    assistant_catalog,
    assistant_settings,
    assistant_tools,
    telegram_service,
)
from services.admin_authority import PROGRAMMER_ROLE_CODE

# The Models API answers in a second; the job never waits longer than this.
LIST_SECONDS = 30
# The trial's own limit: the preset's, never more than two minutes, so the
# press is answered well inside nginx's 300 s.
TRIAL_SECONDS = 120
TRIAL_QUESTION = "Як відкрити розділ «Склад»?"
NAME_LENGTH = 60
ERROR_LENGTH = 400

_VERSION = re.compile(r"^claude-(sonnet|opus|fable)-(\d{1,2})(?:-(\d{1,2}))?$")

# Ukrainian: the card and Telegram show these.
FOUND = (
    "Асистент: вийшла модель {name} ({model_id}) для набору «{preset}». Перевірити і "
    "перейти можна на «Система», картка «Асистент»."
)
NOT_A_CANDIDATE = "Цієї моделі немає серед нових для асистента."
ALREADY_CURRENT = "Модель {name} уже працює в наборі «{preset}»."
SWITCHED = "Набір «{preset}» тепер працює на {name}."
NO_KEY = "Немає ключа API: пробний запит не відправлено. Лишається {current}."
TIMED_OUT = "Модель не відповіла на пробне питання за {seconds} с. Лишається {current}."
REFUSED = "Модель відмовилась відповідати на пробне питання. Лишається {current}."
NO_CONNECTION = "Немає зв'язку з сервісом моделей. Лишається {current}."
REJECTED = "Сервіс не прийняв пробний запит ({status}): {message} Лишається {current}."
FAILED = "Пробний запит не вдався: {message} Лишається {current}."
JOURNAL = "Асистент, набір «{preset}»: модель {before} → {after}"
BAD_PRICES = (
    "Ціни моделі - долари за мільйон токенів: вхід і вихід більші за нуль, запис і читання "
    "кешу не менші за нуль, кожна не більша за 1000."
)
TOP_PRICE = Decimal(1000)


@dataclass(frozen=True)
class Found:
    """A model of a family, as the Models API lists it."""

    id: str
    family: str
    name: str
    version: tuple[int, ...]
    released_at: datetime | None


def version_of(model_id: str) -> tuple[str, tuple[int, ...]] | None:
    """The family and the version a model name carries; None for any other shape."""
    matched = _VERSION.match(model_id)
    if matched is None:
        return None
    family, major, minor = matched.groups()
    return family, (int(major), int(minor)) if minor is not None else (int(major),)


def _name_of(info: Any, model_id: str, family: str, version: tuple[int, ...]) -> str:
    shown = str(getattr(info, "display_name", "") or "").strip()
    if shown.lower().startswith("claude "):
        shown = shown[len("claude ") :].strip()
    if not shown:
        shown = f"{family.capitalize()} {'.'.join(str(part) for part in version)}"
    return shown[:NAME_LENGTH]


def _listed(info: Any) -> Found | None:
    """A listed model this check may consider; None for one it never takes."""
    model_id = str(getattr(info, "id", "") or "")
    parsed = version_of(model_id)
    if parsed is None:
        return None
    family, version = parsed
    if family not in assistant_models.FAMILIES:
        return None
    line = getattr(info, "line", None)
    if line is not None and line != family:
        return None
    lifecycle = getattr(info, "lifecycle", None)
    if lifecycle is not None and lifecycle != "active":
        return None
    released = getattr(info, "created_at", None)
    return Found(
        id=model_id,
        family=family,
        name=_name_of(info, model_id, family, version),
        version=version,
        released_at=released if isinstance(released, datetime) else None,
    )


async def _listing(client: Any) -> list[Any]:
    found: list[Any] = []
    async for info in client.models.list():
        found.append(info)
    return found


async def find_new_models(db: AsyncSession, client: Any) -> list[AssistantModel]:
    """Add every listed model newer than its family's current one; the rows added.

    No commit. A model already a row is left as it is, whatever it holds
    (invariant 8: the insert is keyed on the name and does nothing twice).
    """
    current = await assistant_catalog.current_models(db)
    newest: dict[str, tuple[int, ...]] = {}
    for family, model in current.items():
        parsed = version_of(model.id)
        if parsed is not None:
            newest[family] = parsed[1]
    added: list[AssistantModel] = []
    for info in await _listing(client):
        found = _listed(info)
        if found is None or found.family not in newest:
            continue
        if found.version <= newest[found.family]:
            continue
        inserted = (
            await db.execute(
                pg_insert(AssistantModel)
                .values(
                    id=found.id,
                    family=found.family,
                    name=found.name,
                    released_at=found.released_at,
                    is_current=False,
                )
                .on_conflict_do_nothing(index_elements=["id"])
                .returning(AssistantModel.id)
            )
        ).scalar_one_or_none()
        if inserted is not None:
            row = await db.get(AssistantModel, inserted)
            if row is not None:
                added.append(row)
    return added


async def _programmers(db: AsyncSession) -> set[str]:
    rows = (
        await db.execute(
            select(Worker.tg_chat_id).where(
                Worker.system_role == PROGRAMMER_ROLE_CODE,
                Worker.tg_chat_id.isnot(None),
                Worker.archived_at.is_(None),
            )
        )
    ).scalars()
    return {str(chat) for chat in rows if chat}


async def announce(db: AsyncSession, rows: list[AssistantModel]) -> None:
    """One Telegram line per new model to the programmer."""
    if not rows:
        return
    chats = await _programmers(db)
    for row in rows:
        preset = assistant_catalog.family_preset(row.family)
        text = FOUND.format(
            name=row.name, model_id=row.id, preset=preset.name if preset else row.family
        )
        await telegram_service.notify_chats(chats, html.escape(text, quote=False))


async def check_new_models() -> None:
    """The daily job (under `job_guard`); it re-raises, invariant 22.

    Without a key there is nothing to ask with, and nothing to report.
    """
    key = assistant._read_key()
    if key is None:
        return
    # The assistant's own session factory: the suite swaps it for the test's.
    async with assistant.open_session() as db:
        try:
            client = assistant.make_client(key, timeout=LIST_SECONDS)
            added = await find_new_models(db, client)
            await db.commit()
            if added:
                logger.info("[ASSISTANT] New models found: %s", ", ".join(row.id for row in added))
            await announce(db, added)
        except Exception:
            await db.rollback()
            logger.exception("[ASSISTANT] The daily look for new models failed")
            raise


# --- «Перевірити і перейти» ------------------------------------------------------


async def candidates(db: AsyncSession) -> list[dict[str, Any]]:
    """The card's «Вийшла … Перевірити і перейти»: every row newer than its family's current.

    The prices are the row's own when it has them, else the current model's,
    for the person to confirm or correct.
    """
    current = await assistant_catalog.current_models(db)
    rows = (
        (
            await db.execute(
                select(AssistantModel)
                .where(AssistantModel.is_current.is_(False))
                .order_by(AssistantModel.family, AssistantModel.id)
            )
        )
        .scalars()
        .all()
    )
    views: list[dict[str, Any]] = []
    for row in rows:
        now = current.get(row.family)
        parsed, base = version_of(row.id), version_of(now.id) if now else None
        if now is None or parsed is None or base is None or parsed[1] <= base[1]:
            continue
        preset = assistant_catalog.family_preset(row.family)
        prices = assistant_catalog.prices_of(row) or now.prices
        views.append(
            {
                "id": row.id,
                "name": row.name,
                "family": row.family,
                "preset": preset.id if preset else None,
                "preset_name": preset.name if preset else None,
                "current": now.name,
                "released_at": row.released_at.isoformat() if row.released_at else None,
                "trial_at": row.trial_at.isoformat() if row.trial_at else None,
                "trial_error": row.trial_error,
                "prices": {
                    "input": float(prices.input),
                    "output": float(prices.output),
                    "cache_write": float(prices.cache_write),
                    "cache_read": float(prices.cache_read),
                },
            }
        )
    return views


def _reason(error: BaseException, current: str, seconds: int) -> str:
    """Why the trial failed, in a sentence for the card."""
    if isinstance(error, TimeoutError | anthropic.APITimeoutError):
        return TIMED_OUT.format(seconds=seconds, current=current)
    if isinstance(error, anthropic.APIConnectionError):
        return NO_CONNECTION.format(current=current)
    if isinstance(error, anthropic.APIStatusError):
        message = str(getattr(error, "message", "") or error).strip()[:200]
        return REJECTED.format(status=error.status_code, message=message, current=current)
    return FAILED.format(message=type(error).__name__, current=current)


async def _trial(
    model_id: str, preset: assistant_models.Preset, actor: Worker
) -> tuple[Any | None, BaseException | None]:
    """The one trial request: the response, or why there is none."""
    key = assistant._read_key()
    if key is None:
        return None, None
    seconds = min(preset.seconds, TRIAL_SECONDS)
    client = assistant.make_client(key, timeout=seconds)
    try:
        response = await asyncio.wait_for(
            assistant._create(
                client,
                model_id,
                actor,
                [{"role": "user", "content": TRIAL_QUESTION}],
                assistant_tools.declarations(assistant_tools.SOURCE_PANEL, 0),
                preset.effort,
            ),
            timeout=seconds,
        )
    except Exception as error:
        return None, error
    return response, None


def _sane(prices: assistant_catalog.Prices) -> bool:
    """Finite, input and output above nothing, the cache's not below, none above 1000."""
    values = (prices.input, prices.output, prices.cache_write, prices.cache_read)
    if not all(value.is_finite() and value <= TOP_PRICE for value in values):
        return False
    return prices.input > 0 and prices.output > 0 and min(values) >= 0


async def try_and_switch(
    db: AsyncSession,
    model_id: str,
    prices: assistant_catalog.Prices,
    actor: Worker,
) -> dict[str, Any]:
    """«Перевірити і перейти»: store the prices, send one trial, move the preset if answered.

    Commits twice: the prices before the trial, which may take two minutes,
    so no transaction is held open over it; the move, or why it did not
    happen, after. Returns `{switched, message}`.
    """
    if not _sane(prices):
        raise ValidationError(BAD_PRICES, code="prices")
    row = await db.get(AssistantModel, model_id)
    if row is None:
        raise NotFoundError(NOT_A_CANDIDATE)
    preset = assistant_catalog.family_preset(row.family)
    current = (await assistant_catalog.current_models(db)).get(row.family)
    if preset is None or current is None:
        raise NotFoundError(NOT_A_CANDIDATE)
    if row.is_current:
        raise ConflictError(ALREADY_CURRENT.format(name=row.name, preset=preset.name))
    stamp = now_kyiv()
    await db.execute(
        update(AssistantModel)
        .where(AssistantModel.id == model_id)
        .values(
            price_input=prices.input,
            price_output=prices.output,
            price_cache_write=prices.cache_write,
            price_cache_read=prices.cache_read,
            updated_at=stamp,
            updated_by=actor.full_name,
        )
    )
    await db.commit()

    response, error = await _trial(model_id, preset, actor)
    seconds = min(preset.seconds, TRIAL_SECONDS)
    reason: str | None = None
    if response is None and error is None:
        reason = NO_KEY.format(current=current.name)
    elif error is not None:
        reason = _reason(error, current.name, seconds)
        logger.warning("[ASSISTANT] The trial of %s failed: %r", model_id, error)
    elif getattr(response, "stop_reason", None) == "refusal":
        reason = REFUSED.format(current=current.name)

    if response is not None:
        await _count_trial(db, response, model_id, prices)

    if reason is not None:
        await db.execute(
            update(AssistantModel)
            .where(AssistantModel.id == model_id)
            .values(trial_at=now_kyiv(), trial_error=reason[:ERROR_LENGTH])
        )
        await db.commit()
        return {"switched": False, "message": reason}

    await db.execute(
        update(AssistantModel)
        .where(AssistantModel.family == row.family, AssistantModel.is_current.is_(True))
        .values(is_current=False)
    )
    await db.execute(
        update(AssistantModel)
        .where(AssistantModel.id == model_id)
        .values(
            is_current=True,
            trial_at=now_kyiv(),
            trial_error=None,
            updated_at=now_kyiv(),
            updated_by=actor.full_name,
        )
    )
    db.add(
        AdminActionLog(
            admin_name=actor.full_name,
            action_type=assistant_settings.JOURNAL_ACTION,
            description=JOURNAL.format(preset=preset.name, before=current.name, after=row.name),
        )
    )
    await db.commit()
    return {"switched": True, "message": SWITCHED.format(preset=preset.name, name=row.name)}


async def _count_trial(
    db: AsyncSession, response: Any, model_id: str, prices: assistant_catalog.Prices
) -> None:
    """The trial's price goes into the day like any answer's; never fails the press."""
    try:
        attempts = assistant_catalog.attempts_of(response, model_id)
        known = await assistant_catalog.known_prices(db, {a.model for a in attempts})
        price = assistant_catalog.cost(attempts, 0, known, prices) or Decimal(0)
        await assistant_settings.add_usage(
            db,
            input_tokens=sum(a.input for a in attempts),
            output_tokens=sum(a.output for a in attempts),
            cache_read_tokens=sum(a.cache_read for a in attempts),
            cache_write_tokens=sum(a.cache_write for a in attempts),
            cost_usd=price,
        )
        await db.commit()
    except Exception:
        # The prices were committed before the trial; only the count is lost.
        await db.rollback()
        logger.exception("[ASSISTANT] The trial's price was not counted")
