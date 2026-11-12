"""The tuning routes of a card's model («Р-25g-a»): drafts, publish, the plant's dictionary.

A sibling of `catalog_media.py` under the same prefix, and included BEFORE it
in `main.py` on purpose: `POST /api/v1/catalog/part-rules/{id}/retire` has the
shape of that router's `POST /{owner_kind}/{owner_id}/{kind}`, and FastAPI
answers the first route whose path matches — a 422 about an unknown owner
kind, not this route — if the general one is registered first.

Every write is behind a right: a card's rules behind the card's own write
right (`_assert_may_write`; a battery is MANAGE_SYSTEM), the plant's
dictionary and the layer labels behind MANAGE_SYSTEM. The station reads
nothing here; it gets the names inside the file, at the next `?v=`.
"""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from api.routers.catalog_media import OwnerKind, _assert_may_write
from core.ratelimit import RateLimit
from core.security import Permission, RequirePermission, get_current_user
from database.config import get_db
from database.models import Worker
from services import catalog_tuning_service as tuning
from services import model_jobs

router = APIRouter(prefix="/api/v1/catalog", tags=["catalog"])

_WRITES = [Depends(RateLimit("catalog_tuning", limit=300, window=600))]

# «Р-25g-b»: which file the screen tunes — the confirmed one, or the card's
# ready job before «Підтвердити».
Subject = Literal["live", "pending"]


class RuleBody(BaseModel):
    match_kind: str = Field(max_length=20)
    match_key: str = Field(max_length=300)
    media_sha: str | None = Field(default=None, max_length=64)
    layer_code: str | None = Field(default=None, max_length=20)
    # Not capped here: the 61st character is the service's Ukrainian sentence,
    # not pydantic's English one.
    name_uk: str | None = Field(default=None, max_length=2000)
    card_only: bool = False
    subject: Subject = "live"


class PublishBody(BaseModel):
    base_v: str = Field(max_length=64)


class StageViewBody(BaseModel):
    # Values checked by the service, so a wrong one is a Ukrainian sentence
    # naming the layer rather than pydantic's English.
    layers: dict[str, Any]


class LabelBody(BaseModel):
    # Required, and null on purpose: «Повернути типову назву» («Р-25g-d») sends
    # `label_uk: null`, so an empty body must not mean the same thing.
    label_uk: str | None = Field(max_length=2000)


class RefreshBody(BaseModel):
    base_v: str = Field(max_length=64)


def _writer(user: Worker, owner_kind: str) -> None:
    _assert_may_write(user, owner_kind)
    tuning.require_battery(owner_kind)


async def _pending(db: AsyncSession, owner_id: int, subject: Subject) -> tuning.PendingFile | None:
    """The ready job for the subject «pending» — a 404 «оновіть сторінку» without one."""
    if subject != "pending":
        return None
    return await model_jobs.pending_file(db, owner_id)


@router.get("/{owner_kind}/{owner_id}/model3d/tuning")
async def get_model_tuning(
    owner_kind: OwnerKind,
    owner_id: int,
    subject: Subject = Query("live"),
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(get_current_user),
) -> dict[str, Any]:
    """The version, the drafted groups of parts, the drafts and their diffs.

    `subject=pending` («Р-25g-b») tunes the ready job before «Підтвердити».
    """
    _writer(current_user, owner_kind)
    pending = await _pending(db, owner_id, subject)
    return {"status": "success", "data": await tuning.tuning_state(db, owner_id, pending=pending)}


@router.put("/{owner_kind}/{owner_id}/model3d/tuning/rules", dependencies=_WRITES)
async def put_model_rule(
    owner_kind: OwnerKind,
    owner_id: int,
    body: RuleBody,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(get_current_user),
) -> dict[str, Any]:
    """Create or replace one draft rule; journaled at once, «було → стало».

    The part is looked up in the file of `subject` — the confirmed model or the
    ready job; the draft belongs to the card either way.
    """
    _writer(current_user, owner_kind)
    pending = await _pending(db, owner_id, body.subject)
    rule = await tuning.put_rule(
        db,
        owner_id,
        tuning.RuleInput(
            match_kind=body.match_kind,
            match_key=body.match_key,
            media_sha=body.media_sha,
            layer_code=body.layer_code,
            name_uk=body.name_uk,
            card_only=body.card_only,
        ),
        actor_name=current_user.full_name,
        pending=pending,
    )
    return {"status": "success", "data": rule}


@router.post("/{owner_kind}/{owner_id}/model3d/tuning/rules/{rule_id}/retire", dependencies=_WRITES)
async def retire_model_rule(
    owner_kind: OwnerKind,
    owner_id: int,
    rule_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(get_current_user),
) -> dict[str, Any]:
    """Withdraw a rule — never a DELETE; the row is retired and journaled."""
    _writer(current_user, owner_kind)
    rule = await tuning.retire_card_rule(db, owner_id, rule_id, actor_name=current_user.full_name)
    return {"status": "success", "data": rule}


@router.post("/{owner_kind}/{owner_id}/model3d/tuning/publish", dependencies=_WRITES)
async def publish_model_tuning(
    owner_kind: OwnerKind,
    owner_id: int,
    body: PublishBody,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(get_current_user),
) -> dict[str, Any]:
    """«Показувати на столах»: the drafts go live and the file is rewritten once.

    409 when `base_v` is not the version on the tables — somebody published or
    uploaded meanwhile; the drafts stay.
    """
    _writer(current_user, owner_kind)
    answer = await tuning.publish(
        db, owner_id, base_v=body.base_v, actor_name=current_user.full_name
    )
    return {"status": "success", "data": answer}


@router.put("/{owner_kind}/{owner_id}/model3d/stage-views/{stage}", dependencies=_WRITES)
async def put_stage_view(
    owner_kind: OwnerKind,
    owner_id: int,
    stage: str,
    body: StageViewBody,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(get_current_user),
) -> dict[str, Any]:
    """One stage's view of the card's model («Р-25g-c»): all nine layers, sparse in the table.

    The card's write right, like every tuning write. Saved, not published:
    the view reaches the tables with the next publish or confirm.
    """
    _writer(current_user, owner_kind)
    answer = await tuning.put_stage_view(
        db, owner_id, stage, body.layers, actor_name=current_user.full_name
    )
    return {"status": "success", "data": answer}


@router.post("/{owner_kind}/{owner_id}/model3d/refresh", dependencies=_WRITES)
async def refresh_model(
    owner_kind: OwnerKind,
    owner_id: int,
    body: RefreshBody,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(get_current_user),
) -> dict[str, Any]:
    """«Оновити» from «Назви деталей» («Р-25g-d»): restamp with the rules in force.

    Drafts stay drafts. The same 409 as a publish when `base_v` is not the
    version on the tables; a second call with nothing to change is
    `changed: false` and no journal line.
    """
    _writer(current_user, owner_kind)
    answer = await tuning.refresh(
        db, owner_id, base_v=body.base_v, actor_name=current_user.full_name
    )
    return {"status": "success", "data": answer}


@router.get("/models/lagging")
async def list_lagging_models(
    db: AsyncSession = Depends(get_db),
    _user: Worker = Depends(RequirePermission(Permission.MANAGE_SYSTEM)),
) -> dict[str, Any]:
    """The confirmed battery models whose file is behind the rules in force («Р-25g-d»).

    Bounded to `LAGGING_EXAMINE_MAX` models per call (`cut` when more exist);
    names and versions only, never bytes.
    """
    return {"status": "success", "data": await tuning.lagging_models(db)}


@router.get("/part-rules")
async def list_part_rules(
    limit: int = Query(tuning.LIST_LIMIT_DEFAULT, ge=1, le=tuning.LIST_LIMIT_MAX),
    db: AsyncSession = Depends(get_db),
    _user: Worker = Depends(RequirePermission(Permission.MANAGE_SYSTEM)),
) -> dict[str, Any]:
    """The plant's dictionary, live and retired, newest first."""
    return {"status": "success", "data": await tuning.plant_rules(db, limit=limit)}


@router.post("/part-rules/{rule_id}/retire", dependencies=_WRITES)
async def retire_part_rule(
    rule_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.MANAGE_SYSTEM)),
) -> dict[str, Any]:
    rule = await tuning.retire_plant_rule(db, rule_id, actor_name=current_user.full_name)
    return {"status": "success", "data": rule}


@router.get("/layer-labels")
async def list_layer_labels(
    db: AsyncSession = Depends(get_db),
    _user: Worker = Depends(RequirePermission(Permission.MANAGE_SYSTEM)),
) -> dict[str, Any]:
    return {"status": "success", "data": await tuning.layer_labels(db)}


@router.put("/layer-labels/{code}", dependencies=_WRITES)
async def put_layer_label(
    code: str,
    body: LabelBody,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.MANAGE_SYSTEM)),
) -> dict[str, Any]:
    """Rename one of the nine layers for the whole plant; journaled. Null is the default label."""
    label = await tuning.set_layer_label(db, code, body.label_uk, actor_name=current_user.full_name)
    return {"status": "success", "data": label}
