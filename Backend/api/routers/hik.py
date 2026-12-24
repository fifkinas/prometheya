"""The «Hik-Connect» card in «Система»: the routes behind it («ХК-3»).

Every route is behind MANAGE_SYSTEM, the right every card in «Система» sits
behind (design §6: no right of its own), and behind the shift lead's rank beside
it («Ж-15c», 24.12.2026): the counts, the lists and the dry run name everybody
the door should know, the people hidden below that rank too, so a personal grant
of the right must not open them. The work is the reconciler's (`services/hik_sync.py`); the
card's questions are `services/hik_card.py`; this file only opens the doors and
commits.

  * `GET /state` -- the card's payload. Never a key's value: only whether both
    are present in the environment.
  * `PUT /settings` -- the switch and the two department picks, journaled
    under the person who saved them. No level: the level is the department's,
    read by every run (amendment I). Switching the sync on starts a run.
  * `GET /catalog` -- the portal's departments and their levels, read live; a portal
    that cannot answer is a 503 with the sentence the card shows.
  * `GET /preview` -- «Що буде зроблено», the dry run: the portal read, nothing
    written anywhere.
  * `POST /sync` -- one run now, in the background; refused while the switch is
    off or without keys, answered «вже виконується» while a run holds the lock.
  * `POST /persons/{id}/link`, `/ignore`, `/retry` -- the acts on one row of the
    two lists. Link and ignore are journaled under the actor inside `hik_sync`.
  * `POST /retry-all` -- «Повторити всіх» under the plan's cap: the listed rows
    retried in one request, one rate-limit hit and one run woken; a row that
    cannot be retried is named with its reason, the rest go on.

The portal is reached only through `hik_sync.gateway_factory()`, which the
suite replaces with an in-memory portal (`conftest.no_outbound_hik`).
"""

from fastapi import APIRouter, BackgroundTasks, Depends
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from core.errors import DomainError, ValidationError
from core.ratelimit import RateLimit
from core.redis_client import redis_client
from core.role_registry import SUPERVISOR_RANK
from core.security import Permission, RequirePermission, RequireRank
from database.config import get_db
from database.models import HikPerson, Worker
from services import hik_card, hik_settings, hik_sync

HIK_REFUSAL = "Hik-Connect відкривають лише керівник зміни, директор і програміст."

router = APIRouter(
    prefix="/api/v1/director/hik",
    tags=["hik-connect"],
    dependencies=[Depends(RequireRank(SUPERVISOR_RANK, HIK_REFUSAL))],
)

_may_run = RequirePermission(Permission.MANAGE_SYSTEM)

# The widths of `hik_settings` (migration d7c3a9e5f182): a longer value would
# be a 500 from the database instead of a sentence.
ID_MAX = 64
NAME_MAX = 120
ARCHIVE_NAME_MAX = 200

SYNC_STARTED = "Звірку запущено - результат з'явиться в рядку «Остання звірка»"
SYNC_OFF = "Синхронізацію вимкнено - увімкніть перемикач, щоб звірити"


class SettingsBody(BaseModel):
    """The card's settings as saved. Plain fields: the checks are below, in Ukrainian."""

    enabled: bool
    department_id: str | None = None
    department_name: str | None = None
    archive_department_id: str | None = None
    archive_department_name: str | None = None


class LinkBody(BaseModel):
    worker_id: int


# The cap refuses every staff member above the plan's 100 persons, so the
# refused list has no upper bound. 500 bounds one request's work (a retry
# write per id); the card sends a longer list in chunks of this size.
RETRY_ALL_MAX = 500
NOT_FOUND = "Запис Hik-Connect не знайдено"


class RetryAllBody(BaseModel):
    ids: list[int] = Field(min_length=1, max_length=RETRY_ALL_MAX)


def _clean(value: str | None, limit: int, what: str) -> str | None:
    """An empty pick is no pick; an over-long one is refused, naming the field."""
    if value is None:
        return None
    value = value.strip()
    if not value:
        return None
    if len(value) > limit:
        raise ValidationError(f"{what}: не довше {limit} символів")
    return value


@router.get("/state")
async def get_state(
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(_may_run),
) -> dict:
    """Everything the card draws: settings, keys present, last run, counts, lists."""
    return {"status": "success", "data": await hik_card.state(db)}


@router.put(
    "/settings",
    dependencies=[Depends(RateLimit("hik_settings", limit=30, window=600))],
)
async def put_settings(
    body: SettingsBody,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(_may_run),
) -> dict:
    """Save the switch and the picks; the journal line names who and what."""
    department_id = _clean(body.department_id, ID_MAX, "Ідентифікатор департаменту")
    archive_id = _clean(body.archive_department_id, ID_MAX, "Ідентифікатор підрозділу «Архів»")
    answer = await hik_settings.set_settings(
        db,
        enabled=body.enabled,
        department_id=department_id,
        department_name=(
            _clean(body.department_name, NAME_MAX, "Назва департаменту") if department_id else None
        ),
        archive_department_id=archive_id,
        archive_department_name=(
            _clean(body.archive_department_name, ARCHIVE_NAME_MAX, "Назва підрозділу «Архів»")
            if archive_id
            else None
        ),
        actor=current_user,
    )
    await db.commit()
    if answer["changed"] and body.enabled:
        # Switched on, or the picks of a running sync changed: the first run
        # should not wait for the ten-minute pass.
        hik_sync.wake(background_tasks)
    return {
        "status": "success",
        "data": {**await hik_card.state(db), "changed": bool(answer["changed"])},
    }


@router.get(
    "/catalog",
    dependencies=[Depends(RateLimit("hik_catalog", limit=30, window=600))],
)
async def get_catalog(current_user: Worker = Depends(_may_run)) -> dict:
    """The portal's departments with their levels, read now, for the pickers."""
    return {"status": "success", "data": await hik_card.catalog(hik_sync.gateway_factory())}


@router.get(
    "/preview",
    dependencies=[Depends(RateLimit("hik_preview", limit=20, window=600))],
)
async def get_preview(
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(_may_run),
) -> dict:
    """«Що буде зроблено»: the real walk over a recording gateway, rolled back."""
    result = await hik_sync.preview(db, hik_sync.gateway_factory())
    return {"status": "success", "data": result.as_dict()}


@router.post(
    "/sync",
    dependencies=[Depends(RateLimit("hik_sync_now", limit=20, window=600))],
)
async def post_sync(
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(_may_run),
) -> dict:
    """One run now, after the answer. A run already holding the lock is said, not queued twice."""
    settings = await hik_settings.load(db)
    if settings is None or not settings.enabled:
        raise ValidationError(SYNC_OFF)
    if not hik_settings.keys_configured():
        raise ValidationError(hik_card.NO_KEYS_SENTENCE)
    if await redis_client.exists(hik_sync.LOCK_KEY):
        return {
            "status": "success",
            "data": {"started": False, "message": hik_sync.MESSAGES[hik_sync.BUSY]},
        }
    background_tasks.add_task(hik_sync.wake_now)
    return {"status": "success", "data": {"started": True, "message": SYNC_STARTED}}


def _row_answer(row: HikPerson) -> dict:
    return {
        "id": row.id,
        "worker_id": row.worker_id,
        "status": row.status,
        "code": row.hik_code,
        "person_id": row.hik_person_id,
    }


@router.post(
    "/persons/{row_id}/link",
    dependencies=[Depends(RateLimit("hik_person_act", limit=60, window=600))],
)
async def link_person(
    row_id: int,
    body: LinkBody,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(_may_run),
) -> dict:
    """«Зв'язати з …»: a stranger in the portal is this worker; their face stays."""
    row = await hik_sync.link(db, row_id, body.worker_id, current_user)
    data = _row_answer(row)
    await db.commit()
    hik_sync.wake(background_tasks)
    return {"status": "success", "data": data}


@router.post(
    "/persons/{row_id}/ignore",
    dependencies=[Depends(RateLimit("hik_person_act", limit=60, window=600))],
)
async def ignore_person(
    row_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(_may_run),
) -> dict:
    """«Ігнорувати»: a portal person who is nobody's card. Never touched by the sync."""
    row = await hik_sync.ignore(db, row_id, current_user)
    data = _row_answer(row)
    await db.commit()
    return {"status": "success", "data": data}


@router.post(
    "/persons/{row_id}/retry",
    dependencies=[Depends(RateLimit("hik_person_act", limit=60, window=600))],
)
async def retry_person(
    row_id: int,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(_may_run),
) -> dict:
    """«Повторити»: the refused person goes into a run that starts now."""
    row = await hik_sync.retry(db, row_id)
    data = _row_answer(row)
    await db.commit()
    hik_sync.wake(background_tasks)
    return {"status": "success", "data": data}


@router.post(
    "/retry-all",
    dependencies=[Depends(RateLimit("hik_person_act", limit=60, window=600))],
)
async def retry_all(
    body: RetryAllBody,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(_may_run),
) -> dict:
    """«Повторити всіх»: every listed refused row into one run that starts now.

    Each row is `hik_sync.retry`'s own act; one that is gone or no longer
    refused is named with the reason and the others are still retried, so a
    list read a minute ago never fails as a whole.
    """
    ids = list(dict.fromkeys(body.ids))
    found = (
        await db.execute(
            select(HikPerson, Worker.full_name)
            .outerjoin(Worker, Worker.id == HikPerson.worker_id)
            .where(HikPerson.id.in_(ids))
        )
    ).all()
    names = {row.id: (name or row.synced_name or row.hik_code or "-") for row, name in found}
    retried = 0
    refused: list[dict] = []
    for row_id in ids:
        if row_id not in names:
            refused.append({"id": row_id, "name": "-", "reason": NOT_FOUND})
            continue
        try:
            await hik_sync.retry(db, row_id)
        except DomainError as e:
            refused.append({"id": row_id, "name": names[row_id], "reason": e.detail})
            continue
        retried += 1
    await db.commit()
    if retried:
        hik_sync.wake(background_tasks)
    return {"status": "success", "data": {"retried": retried, "refused": refused}}
