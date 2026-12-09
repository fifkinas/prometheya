"""The panel's assistant over HTTP («ПМ-1a»), under /api/v1/assistant.

* `GET /status` -- whether a key is mounted and whether this person may set
  the assistant up; the panel hides the section from everybody but the
  holders of MANAGE_SYSTEM while there is no key.
* `GET /threads`, `GET /threads/{id}` -- the person's own conversations; any
  other id is the same 404 as a missing one.
* `POST /questions` -- store a question (in a new thread, or `thread_id`'s)
  and answer at once; the answer is made in the background and the page
  polls the thread.
* `DELETE /threads/{id}` -- «Видалити розмову».
* `GET /settings`, `PUT /settings` -- the «Система» card, MANAGE_SYSTEM.

Every route needs USE_ASSISTANT except the card's, which needs MANAGE_SYSTEM
on its own: whoever configures it need not use it.
"""

from decimal import Decimal
from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from core.permissions import Permission
from core.ratelimit import RateLimit
from core.security import RequirePermission, permissions_for
from database.config import get_db
from database.models import ASSISTANT_MODEL_PATTERN, Worker
from services import assistant, assistant_settings

router = APIRouter(prefix="/api/v1/assistant", tags=["assistant"])

_user = RequirePermission(Permission.USE_ASSISTANT)
_admin = RequirePermission(Permission.MANAGE_SYSTEM)
# The plant is one address behind NAT: loose, the day's limit is the real one.
_ask_rate = Depends(RateLimit("assistant_ask", limit=120, window=600))


class Question(BaseModel):
    text: str = Field(min_length=1, max_length=assistant.MAX_QUESTION)
    thread_id: int | None = None


class SettingsIn(BaseModel):
    model: str = Field(pattern=ASSISTANT_MODEL_PATTERN)
    questions_per_day: int
    monthly_token_budget: int
    keep_days: int
    price_per_million: float | None = None


@router.get("/status")
async def status(user: Worker = Depends(_user)) -> dict[str, Any]:
    return {
        "status": "success",
        "configured": assistant.is_configured(),
        "can_manage": Permission.MANAGE_SYSTEM in permissions_for(user),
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


@router.post("/questions", status_code=201, dependencies=[_ask_rate])
async def ask(
    payload: Question, user: Worker = Depends(_user), db: AsyncSession = Depends(get_db)
) -> dict[str, Any]:
    thread, asked, answer = await assistant.ask(db, user, payload.text, payload.thread_id)
    await db.commit()
    assistant.start(answer.id)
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
    return {
        "configured": assistant.is_configured(),
        "settings": assistant_settings.as_dict(settings),
        "month": month,
        "money": assistant_settings.money(month["billed_tokens"], settings.price_per_million),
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
    await assistant_settings.save(
        db,
        model=payload.model,
        questions_per_day=payload.questions_per_day,
        monthly_token_budget=payload.monthly_token_budget,
        keep_days=payload.keep_days,
        price_per_million=(
            Decimal(str(payload.price_per_million))
            if payload.price_per_million is not None
            else None
        ),
        actor=user,
    )
    await db.commit()
    return {"status": "success", "data": await _card(db)}
