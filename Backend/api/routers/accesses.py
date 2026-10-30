"""«Доступи та офбординг»: the routes behind the card on «Система» («И-5b»).

Every route is behind MANAGE_ACCESSES (decision 8: «Директор» and
«Програміст»; the shift lead's MANAGE_SYSTEM is not the door to the map of the
plant's keys), with two exceptions that decision 6 names:

  * `POST /steps/{id}/done` and `/skip` — the step's own assignee may close it
    without the right; the service checks who is asking (403 for a stranger).
  * `GET /offboardings/worker/{id}` — the person's card asks for every person
    it opens; a holder of the right reads the checklist whole, anybody else
    only the steps assigned to them (an empty list when none).

«И-5c» adds two doors, both behind MANAGE_ACCESSES: `PATCH /{id}` (the edit
«И-5b» left out) and `POST /{id}/rotate` (a Workspace mailbox's new password,
from its offboarding step, returned in that one response with
`Cache-Control: no-store` and never again). The third, `POST
/steps/{id}/suspend`, left with «И-5c-fix»: the leaver's own account is a hand
step suspended in the admin console.

«И-5f» (decision «В-45» ★ a): `POST /steps/{id}/password` — a shared mailbox's
new password generated for the hand rotation, for the same two people as
`/done`, with `Cache-Control: no-store`, written nowhere. «Пароль змінено» is
`/done` itself: it records when, by whom and `manual`.

The work and the commits are the services' (`services/shared_accesses.py`,
`services/offboarding.py`, Google in `services/workspace_admin.py`); this file
only opens the doors. Every write is journaled «Доступи» there, in the
plant-wide journal and the person's own.
"""

from fastapi import APIRouter, Depends, Response
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from core.security import Permission, RequirePermission, get_current_user
from database.config import get_db
from database.models import Worker
from services import offboarding, shared_accesses

router = APIRouter(prefix="/api/v1/accesses", tags=["accesses"])

_may_manage = RequirePermission(Permission.MANAGE_ACCESSES)


class AccessBody(BaseModel):
    """«Додати доступ». Plain fields: the checks are the service's, in Ukrainian."""

    name: str = ""
    kind: str = ""
    rotation: str = ""
    owner_worker_id: int | None = None
    vault_item_hint: str | None = None
    notes: str | None = None
    account_address: str | None = None


class AccessPatch(BaseModel):
    """«Змінити»: only the fields sent are changed (`model_fields_set`)."""

    name: str | None = None
    kind: str | None = None
    rotation: str | None = None
    account_address: str | None = None
    owner_worker_id: int | None = None
    vault_item_hint: str | None = None
    notes: str | None = None


class RotateBody(BaseModel):
    """The offboarding step the rotation closes: it runs only from a step."""

    step_id: int


class HolderBody(BaseModel):
    worker_id: int


class SkipBody(BaseModel):
    note: str | None = None


@router.get("")
async def get_registry(
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(_may_manage),
) -> dict:
    """The card: every access, its owner, its open holders, and the pickers' people."""
    return {"status": "success", "data": await shared_accesses.registry(db, current_user)}


@router.post("")
async def create_access(
    body: AccessBody,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(_may_manage),
) -> dict:
    """«Додати доступ»."""
    new_id = await shared_accesses.create_access(
        db,
        current_user,
        name=body.name,
        kind=body.kind,
        rotation=body.rotation,
        owner_worker_id=body.owner_worker_id,
        vault_item_hint=body.vault_item_hint,
        notes=body.notes,
        account_address=body.account_address,
    )
    return {"status": "success", "data": {"id": new_id}}


@router.patch("/{access_id}")
async def update_access(
    access_id: int,
    body: AccessPatch,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(_may_manage),
) -> dict:
    """«Змінити» — name, kind, rotation, address, owner, vault item, note."""
    changes = {name: getattr(body, name) for name in body.model_fields_set}
    changed = await shared_accesses.update_access(db, current_user, access_id, changes)
    return {"status": "success", "data": {"changed": changed}}


@router.post("/{access_id}/rotate")
async def rotate_access(
    access_id: int,
    body: RotateBody,
    response: Response,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(_may_manage),
) -> dict:
    """«Змінити автоматично» — the new password, this once, and never cached."""
    response.headers["Cache-Control"] = "no-store"
    data = await offboarding.rotate_access(db, current_user, access_id, body.step_id)
    return {"status": "success", "data": data}


@router.post("/{access_id}/holders")
async def add_holder(
    access_id: int,
    body: HolderBody,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(_may_manage),
) -> dict:
    """«Додати тримача»."""
    holder_id = await shared_accesses.add_holder(db, current_user, access_id, body.worker_id)
    return {"status": "success", "data": {"holder_id": holder_id}}


@router.post("/holders/{holder_id}/close")
async def close_holder(
    holder_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(_may_manage),
) -> dict:
    """«Закрити тримача»: the row gets its end and stays."""
    await shared_accesses.close_holder(db, current_user, holder_id)
    return {"status": "success"}


@router.post("/{access_id}/rotated")
async def mark_rotated(
    access_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(_may_manage),
) -> dict:
    """«Відмічено: пароль змінено» — the date, never the password."""
    at = await shared_accesses.mark_rotated(db, current_user, access_id)
    return {"status": "success", "data": {"last_rotated_at": at}}


@router.get("/offboardings")
async def get_open_checklists(
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(_may_manage),
) -> dict:
    """Every open checklist, people in «посада → прізвище → id»."""
    return {"status": "success", "data": await offboarding.checklists(db, current_user)}


@router.get("/offboardings/worker/{worker_id}")
async def get_worker_checklists(
    worker_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(get_current_user),
) -> dict:
    """One person's checklists for their card — whole for MANAGE_ACCESSES, else
    only the reader's own steps (decision 6's exception)."""
    data = await offboarding.worker_checklists(db, current_user, worker_id)
    return {"status": "success", "data": data}


@router.post("/steps/{step_id}/done")
async def complete_step(
    step_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(get_current_user),
) -> dict:
    """«Виконано» — by the step's assignee or a MANAGE_ACCESSES holder."""
    data = await offboarding.complete_step(db, current_user, step_id, skip=False, note=None)
    return {"status": "success", "data": data}


@router.post("/steps/{step_id}/password")
async def mailbox_password(
    step_id: int,
    response: Response,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(get_current_user),
) -> dict:
    """«Згенерувати пароль» — a shared mailbox's new password, this once, never cached."""
    response.headers["Cache-Control"] = "no-store"
    data = await offboarding.mailbox_password(db, current_user, step_id)
    return {"status": "success", "data": data}


@router.post("/steps/{step_id}/skip")
async def skip_step(
    step_id: int,
    body: SkipBody,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(get_current_user),
) -> dict:
    """«Пропустити — чому?» — the same two people, and never without the reason (422)."""
    data = await offboarding.complete_step(db, current_user, step_id, skip=True, note=body.note)
    return {"status": "success", "data": data}
