"""The panel's assistant over HTTP («ПМ-1a»), under /api/v1/assistant.

* `GET /status` -- whether a key is mounted, whether this person may set
  the assistant up, and whether the internet search is switched on
  (`web_search`, «ПМ-2b»: the page shows «Де шукати» only then); the panel
  hides the section from everybody but the holders of MANAGE_ASSISTANT while
  there is no key. `choices` («ПМ-2e») is what THIS person may pick for
  «Модель» and «Рівень роздумів», and the pair the composer starts on.
* `GET /threads`, `GET /threads/{id}` -- the person's own conversations; any
  other id is the same 404 as a missing one.
* `POST /questions` -- store a question (in a new thread, or `thread_id`'s)
  and answer at once; the answer is made in the background and the page
  polls the thread. `source` is «Де шукати»: "panel" (the default) or "web";
  `model` and `effort` the composer's pick, both optional and checked by the
  service against the table and the asker's allowance («ПМ-2e»).
* `DELETE /threads/{id}` -- «Видалити розмову».
* `GET /settings`, `PUT /settings` -- the «Система» card, MANAGE_ASSISTANT.

Every route needs USE_ASSISTANT except the card's, which needs MANAGE_ASSISTANT
on its own: whoever configures it need not use it. The card's own right since
10.12.2026 («ПМ-1a» S3): it sat on MANAGE_SYSTEM, which «Керівник зміни» holds,
so he could raise his own daily limit, the plant's budget and the model. The
assistant's screen reads nothing of the card: its GET is the same right.

Asking is limited twice: 12 questions per 10 minutes per PERSON (the cookie's
payroll number), and the old per-address ceiling as the outer bound -- the
plant is one address behind NAT, so that one alone was everybody's at once.
"""

from decimal import Decimal
from typing import Any

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from core import assistant_models
from core.permissions import Permission
from core.ratelimit import RateLimit, client_ip
from core.security import RequirePermission, verify_token_safe
from database.config import get_db
from database.models import Worker
from services import assistant, assistant_settings, assistant_tools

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
    text: str = Field(min_length=1, max_length=assistant.MAX_QUESTION)
    thread_id: int | None = None
    source: str = Field(default=assistant_tools.SOURCE_PANEL, pattern=_SOURCE_PATTERN)
    # «ПМ-2e»: the composer's pick; absent, the card's model at «Середній».
    model: str | None = Field(default=None, max_length=80)
    effort: str | None = Field(default=None, max_length=20)


class SettingsIn(BaseModel):
    # One of the code's table, checked in the route with its own sentence.
    model: str = Field(max_length=80)
    questions_per_day: int
    monthly_token_budget: int
    keep_days: int
    price_per_million: float | None = None
    # «ПМ-2b»: absent from a save that does not send them, which leaves them
    # as they are (`assistant_settings.KEEP`).
    web_search_enabled: bool | None = None
    web_searches_per_day: int | None = None
    price_per_thousand_searches: float | None = None
    # «ПМ-2e»: «Моделі для всіх» and «Найвищий рівень для всіх»; absent, kept.
    public_models: list[str] | None = Field(default=None, max_length=10)
    public_max_effort: str | None = Field(default=None, max_length=20)


def _decimal(value: float | None) -> Decimal | None:
    return Decimal(str(value)) if value is not None else None


@router.get("/status")
async def status(
    user: Worker = Depends(_user), db: AsyncSession = Depends(get_db)
) -> dict[str, Any]:
    settings = await assistant_settings.load(db)
    manager = assistant.can_manage(user)
    return {
        "status": "success",
        "configured": assistant.is_configured(),
        "can_manage": manager,
        "web_search": settings.web_search_enabled,
        "choices": assistant.choices(settings, manager),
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
        db, user, payload.text, payload.thread_id, payload.source, payload.model, payload.effort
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
    settings = await assistant_settings.load(db)
    month = await assistant_settings.month_usage(db)
    # «ПМ-2e»: the price is the card's model's; a month answered by several
    # models has no money line, and the card says where to read the sum.
    mixed = await assistant_settings.mixed_models(db, settings.model)
    money = assistant_settings.money(
        month["billed_tokens"],
        settings.price_per_million,
        month["web_searches"],
        settings.price_per_thousand_searches,
    )
    return {
        "configured": assistant.is_configured(),
        "settings": assistant_settings.as_dict(settings),
        "month": month,
        "today_searches": await assistant_settings.searches_today(db),
        "money": None if mixed else money,
        "mixed_models": mixed,
        "table": assistant.table_view(),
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
    sent = payload.model_fields_set
    keep = assistant_settings.KEEP
    assistant_models.check_card(payload.model, payload.public_models, payload.public_max_effort)
    await assistant_settings.save(
        db,
        model=payload.model,
        questions_per_day=payload.questions_per_day,
        monthly_token_budget=payload.monthly_token_budget,
        keep_days=payload.keep_days,
        price_per_million=_decimal(payload.price_per_million),
        actor=user,
        web_search_enabled=(
            payload.web_search_enabled if payload.web_search_enabled is not None else keep
        ),
        web_searches_per_day=(
            payload.web_searches_per_day if payload.web_searches_per_day is not None else keep
        ),
        price_per_thousand_searches=(
            _decimal(payload.price_per_thousand_searches)
            if "price_per_thousand_searches" in sent
            else keep
        ),
        public_models=payload.public_models if payload.public_models is not None else keep,
        public_max_effort=(
            payload.public_max_effort if payload.public_max_effort is not None else keep
        ),
    )
    await db.commit()
    return {"status": "success", "data": await _card(db)}
