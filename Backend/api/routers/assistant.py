"""The panel's assistant over HTTP («ПМ-1a»), under /api/v1/assistant.

* `GET /status` -- whether a key is mounted, whether this person may set
  the assistant up, and whether the internet search is switched on
  (`web_search`, «ПМ-2b»: the page shows «Де шукати» only then); the panel
  hides the section from everybody but the holders of MANAGE_ASSISTANT while
  there is no key. `presets` («ПМ-3», P-214 A1, A2) are the composer's three
  choices, each with the model it runs on now and the medians of its last
  answers' price and time.
* `GET /threads`, `GET /threads/{id}` -- the person's own conversations; any
  other id is the same 404 as a missing one.
* `POST /questions` -- store a question (in a new thread, or `thread_id`'s)
  and answer at once; the answer is made in the background and the page
  polls the thread. `source` is «Де шукати»: "panel" (the default) or "web";
  `preset` the composer's choice, required («ПМ-3»): an unknown or missing
  one is refused with a sentence, and a `model` or `effort` sent beside it
  is ignored.
* `DELETE /threads/{id}` -- «Видалити розмову».
* `GET /settings`, `PUT /settings` -- the «Система» card, MANAGE_ASSISTANT.
* `POST /models/{id}/switch` -- «Перевірити і перейти» («ПМ-3d»): the prices
  confirmed, one trial request, the preset moved only if it was answered.

Every route needs USE_ASSISTANT except the card's, which needs MANAGE_ASSISTANT
on its own: whoever configures it need not use it. The card's own right since
10.12.2026 («ПМ-1a» S3): it sat on MANAGE_SYSTEM, which «Керівник зміни» holds,
so he could raise his own daily limit, the plant's money and the model. The
assistant's screen reads nothing of the card: its GET is the same right.

Asking is limited twice: 12 questions per 10 minutes per PERSON (the cookie's
payroll number), and the old per-address ceiling as the outer bound -- the
plant is one address behind NAT, so that one alone was everybody's at once.
"""

from decimal import Decimal
from typing import Any

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession

from core import assistant_models
from core.permissions import Permission
from core.ratelimit import RateLimit, client_ip
from core.security import RequirePermission, verify_token_safe
from core.timeutils import today_kyiv
from database.config import get_db
from database.models import Worker
from services import (
    assistant,
    assistant_catalog,
    assistant_settings,
    assistant_tools,
    assistant_upgrade,
)

router = APIRouter(prefix="/api/v1/assistant", tags=["assistant"])

_user = RequirePermission(Permission.USE_ASSISTANT)
_admin = RequirePermission(Permission.MANAGE_ASSISTANT)


def _asker_subject(request: Request) -> str:
    """The person asking, by the cookie's payroll number; no cookie -- the address.

    `verify_token_safe`: the limiter runs before `get_current_user`, which
    answers a bad cookie better (the shape of `auth.cookie_worker_subject`).
    """
    claims = verify_token_safe(request.cookies.get("worker_code"))
    return f"worker:{claims.code}" if claims else client_ip(request)


# «ПМ-1a» note b: each person's own 12 per 10 minutes, and the address ceiling
# outside it -- the plant is one address behind NAT, so that one stays loose.
_ask_rate_person = Depends(
    RateLimit("assistant_ask_person", limit=12, window=600, key_by=_asker_subject)
)
_ask_rate = Depends(RateLimit("assistant_ask", limit=120, window=600))


_SOURCE_PATTERN = "^(" + "|".join(assistant_tools.SOURCES) + ")$"


class Question(BaseModel):
    # A `model` or an `effort` in the body (a tab opened before «ПМ-3») is
    # dropped here and never reaches the service: the preset alone decides.
    model_config = ConfigDict(extra="ignore")

    text: str = Field(min_length=1, max_length=assistant.MAX_QUESTION)
    thread_id: int | None = None
    source: str = Field(default=assistant_tools.SOURCE_PANEL, pattern=_SOURCE_PATTERN)
    # «ПМ-3»: the composer's preset, required. Checked by the service, which
    # refuses an unknown or missing one with its own sentence.
    preset: str | None = None


class SettingsIn(BaseModel):
    """The «Система» card (A9); a field it does not send is kept as it is."""

    monthly_usd_limit: float | None = None
    questions_per_day: int | None = None
    hardest_per_day: int | None = None
    keep_days: int | None = None
    web_search_enabled: bool | None = None
    web_searches_per_day: int | None = None


class PricesIn(BaseModel):
    """«Перевірити і перейти» («ПМ-3d»): dollars per million tokens, as confirmed."""

    input: float
    output: float
    cache_write: float
    cache_read: float


def _decimal(value: float) -> Decimal:
    return Decimal(str(value))


@router.get("/status")
async def status(
    user: Worker = Depends(_user), db: AsyncSession = Depends(get_db)
) -> dict[str, Any]:
    settings = await assistant_settings.load(db)
    return {
        "status": "success",
        "configured": assistant.is_configured(),
        "can_manage": assistant.can_manage(user),
        "web_search": settings.web_search_enabled,
        "presets": await assistant.presets_view(db, settings),
        "default_preset": assistant_models.DEFAULT_PRESET,
    }


@router.get("/threads")
async def threads(
    user: Worker = Depends(_user), db: AsyncSession = Depends(get_db)
) -> dict[str, Any]:
    return {"status": "success", "data": await assistant.list_threads(db, user.id)}


@router.get("/threads/{thread_id}")
async def thread(
    thread_id: int, user: Worker = Depends(_user), db: AsyncSession = Depends(get_db)
) -> dict[str, Any]:
    return {"status": "success", "data": await assistant.get_thread(db, user.id, thread_id)}


@router.post("/questions", status_code=201, dependencies=[_ask_rate, _ask_rate_person])
async def ask(
    payload: Question, user: Worker = Depends(_user), db: AsyncSession = Depends(get_db)
) -> dict[str, Any]:
    thread, asked, answer, searches = await assistant.ask(
        db, user, payload.text, payload.thread_id, payload.source, payload.preset
    )
    await db.commit()
    assistant.start(answer.id, searches)
    return {
        "status": "success",
        "thread_id": thread.id,
        "question": assistant.message_view(asked),
        "answer": assistant.message_view(answer),
    }


@router.delete("/threads/{thread_id}")
async def hide(
    thread_id: int, user: Worker = Depends(_user), db: AsyncSession = Depends(get_db)
) -> dict[str, Any]:
    await assistant.hide_thread(db, user.id, thread_id)
    await db.commit()
    return {"status": "success"}


async def _card(db: AsyncSession) -> dict[str, Any]:
    """The «Система» card (A9): the three presets, the month's money, the settings."""
    settings = await assistant_settings.load(db)
    month = await assistant_settings.month_usage(db)
    current = await assistant_catalog.current_models(db)
    by_preset = await assistant_catalog.month_by_preset(
        db, assistant_settings.month_start(today_kyiv())
    )
    return {
        "configured": assistant.is_configured(),
        "settings": assistant_settings.as_dict(settings),
        "month": {**month, "cost_usd": float(month["cost_usd"])},
        "today_searches": await assistant_settings.searches_today(db),
        "presets": [
            {
                "id": preset.id,
                "name": preset.name,
                "model": (current[preset.family].name if preset.family in current else None),
                "answers": by_preset.get(preset.id, {}).get("answers", 0),
                "usd": by_preset.get(preset.id, {}).get("usd", 0.0),
            }
            for preset in assistant_models.PRESETS
        ],
        # «ПМ-3d»: «Вийшла … Перевірити і перейти», with the prices to confirm.
        "candidates": await assistant_upgrade.candidates(db),
    }


@router.get("/settings")
async def get_settings(
    user: Worker = Depends(_admin), db: AsyncSession = Depends(get_db)
) -> dict[str, Any]:
    return {"status": "success", "data": await _card(db)}


@router.put("/settings")
async def put_settings(
    payload: SettingsIn, user: Worker = Depends(_admin), db: AsyncSession = Depends(get_db)
) -> dict[str, Any]:
    keep = assistant_settings.KEEP
    await assistant_settings.save(
        db,
        actor=user,
        monthly_usd_limit=(
            _decimal(payload.monthly_usd_limit) if payload.monthly_usd_limit is not None else keep
        ),
        questions_per_day=(
            payload.questions_per_day if payload.questions_per_day is not None else keep
        ),
        hardest_per_day=payload.hardest_per_day if payload.hardest_per_day is not None else keep,
        keep_days=payload.keep_days if payload.keep_days is not None else keep,
        web_search_enabled=(
            payload.web_search_enabled if payload.web_search_enabled is not None else keep
        ),
        web_searches_per_day=(
            payload.web_searches_per_day if payload.web_searches_per_day is not None else keep
        ),
    )
    await db.commit()
    return {"status": "success", "data": await _card(db)}


@router.post("/models/{model_id}/switch")
async def switch_model(
    model_id: str,
    payload: PricesIn,
    user: Worker = Depends(_admin),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """«Перевірити і перейти»: one trial request, then the preset moves only if it was answered."""
    prices = assistant_catalog.Prices(
        input=_decimal(payload.input),
        output=_decimal(payload.output),
        cache_write=_decimal(payload.cache_write),
        cache_read=_decimal(payload.cache_read),
    )
    result = await assistant_upgrade.try_and_switch(db, model_id, prices, user)
    return {"status": "success", **result, "data": await _card(db)}
