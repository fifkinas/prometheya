"""What the «Hik-Connect» card in «Система» and the «Прохід» line read («ХК-3»).

The reconciler (`services/hik_sync.py`) does the work; this module only
answers questions about where it stands, so the screens never re-derive a rule
of the sync on their own:

  * `state(db)` -- the card's whole payload: the settings, whether the keys are
    present (never what they are), the last run's report, the counts, the
    strangers in the portal («Невідомі в Hik»), the refused people
    («Помилки»), the people a stranger may be linked to, and the plan's cap.
  * `catalog(gateway)` -- the portal's departments and access levels for the
    two pickers, read live. Every failure becomes `PortalUnavailable` (503)
    with the sentence the card shows.
  * `doors(db, worker_ids)` -- the roster's `door` field for the person card's
    «Прохід» line, one query for the whole roster.

Nothing here writes to the portal and nothing here commits.

**The plan's cap** (amendments B–C, 17.10.2026). The free plan holds 100
persons and the portal refuses the 101st with its own sentence; the API is not
known to expose the counter. So the card counts the refused rows whose
`last_error` carries that sentence and shows the sentence verbatim under the
count. `CAP_PHRASES` is the list of wordings the portal is known to use -- the
one observed by the Excel bridge; «ХК-2b» adds the API's own when the guide
names it.
"""

from dataclasses import fields
from datetime import datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from core.errors import DomainError
from core.quarantine import QuarantineRefusalError, is_quarantined
from database.models import HikPerson, Worker
from services import hik_api, hik_settings, hik_sync
from services.employment_dates import hik_desired, on_the_staff
from services.hik_gateway import (
    HikAuthError,
    HikCatalogItem,
    HikContractPending,
    HikGateway,
    HikOutage,
    HikRefused,
)
from services.spec_order import name_sort_key, spec_priority_map, spec_rank, worker_sort_key

# The sentence the card shows where the switch would need keys -- one sentence,
# the repair named, no wizard.
NO_KEYS_SENTENCE = (
    "Ключі HIK_APP_KEY / HIK_SECRET_KEY не задані — додайте їх у GitHub Secrets і зробіть деплой"
)
QUARANTINE_SENTENCE = hik_sync.MESSAGES[hik_sync.QUARANTINE]
AUTH_SENTENCE = hik_sync.MESSAGES[hik_sync.AUTH_ERROR]

# How the portal words «the plan is full». Matched case-insensitively inside
# `last_error`; the Excel import's sentence of 17.10.2026 is the one observed.
CAP_PHRASES: tuple[str, ...] = ("максимальное количество людей",)
CAP_POINTER = "Ліцензія або звільнене місце в порталі — див. docs/hik-connect.md"
# The person card's words for the same refusal (design C3): the portal's own
# sentence is Russian and long; the card names the cause in one clause.
CAP_DOOR_ERROR = "портал відхилив: ліміт плану"

# The roster's `door.status`: a row's own state, folded to the five sentences
# of the person card («ХК» design §4). `off` is the integration switched off.
DOOR_ACTIVE = "active"
DOOR_REVOKED = "revoked"
DOOR_PENDING = "pending"
DOOR_FAILED = "failed"
DOOR_OFF = "off"
_DOOR_OF_STATUS = {
    hik_sync.ACTIVE: DOOR_ACTIVE,
    hik_sync.REVOKED: DOOR_REVOKED,
    hik_sync.FAILED: DOOR_FAILED,
    hik_sync.PENDING: DOOR_PENDING,
    # Known to the ERP, gone from the portal: the next run adds a staff worker
    # back, so for the card it is a change still owed.
    hik_sync.ABSENT: DOOR_PENDING,
}


class PortalUnavailable(DomainError):  # noqa: N818 — reads as the state it names
    """The portal could not answer the card's live read; `detail` says why, in Ukrainian."""

    status_code = 503


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


def _is_cap(error: str | None) -> bool:
    text = (error or "").lower()
    return any(phrase in text for phrase in CAP_PHRASES)


def _stranger(row: HikPerson) -> dict[str, Any]:
    """A portal person no ERP card stands for, as «Невідомі в Hik» lists them.

    `code` may be None (amendment B): the list then shows the platform's id.
    """
    return {
        "id": row.id,
        "code": row.hik_code,
        "person_id": row.hik_person_id,
        "name": row.synced_name or "",
        "face": row.face_seen,
    }


async def _counts(db: AsyncSession) -> dict[str, int]:
    grouped = await db.execute(select(HikPerson.status, func.count()).group_by(HikPerson.status))
    by_status: dict[str, int] = {str(status): int(count) for status, count in grouped.all()}
    # In the portal: written there (or read from it), and not since lost.
    in_portal = (
        await db.execute(
            select(func.count()).where(
                HikPerson.synced_name.isnot(None), HikPerson.status != hik_sync.ABSENT
            )
        )
    ).scalar_one()
    staff = (await db.execute(select(func.count()).where(hik_desired()))).scalar_one()
    return {
        "staff": int(staff),
        "rows": int(sum(by_status.values())),
        "in_portal": int(in_portal),
        "active": int(by_status.get(hik_sync.ACTIVE, 0)),
        "revoked": int(by_status.get(hik_sync.REVOKED, 0)),
        "foreign": int(by_status.get(hik_sync.FOREIGN, 0)),
        "ignored": int(by_status.get(hik_sync.IGNORED, 0)),
        "pending": int(by_status.get(hik_sync.PENDING, 0)),
        "failed": int(by_status.get(hik_sync.FAILED, 0)),
        "absent": int(by_status.get(hik_sync.ABSENT, 0)),
    }


async def _failed(db: AsyncSession, ranks: dict[str, int]) -> list[dict[str, Any]]:
    rows = (
        await db.execute(
            select(HikPerson, Worker)
            # A refused row may have no worker (a stranger's refusal is not
            # possible today, but the list must not lose one if it happens).
            .outerjoin(Worker, Worker.id == HikPerson.worker_id)
            .where(HikPerson.status == hik_sync.FAILED)
        )
    ).all()

    def order(pair: Any) -> tuple[int, str, int]:
        row, worker = pair
        if worker is None:
            return (10**6, row.synced_name or "", row.id)
        return worker_sort_key(ranks, worker)

    return [
        {
            "id": row.id,
            "worker_id": row.worker_id,
            "full_name": worker.full_name if worker is not None else (row.synced_name or ""),
            "code": row.hik_code,
            "person_id": row.hik_person_id,
            "error": row.last_error or "",
            "attempts": row.attempts,
            "next_attempt_at": _iso(row.next_attempt_at),
        }
        for row, worker in sorted(rows, key=order)
    ]


async def _candidates(db: AsyncSession, ranks: dict[str, int]) -> list[dict[str, Any]]:
    """Whom a stranger may be linked to: the staff with no record the portal holds.

    The same test `hik_sync.link` refuses by -- a worker whose row was pushed
    (and not since lost) already is somebody in the portal.
    """
    pushed = select(HikPerson.worker_id).where(
        HikPerson.worker_id.isnot(None),
        HikPerson.synced_name.isnot(None),
        HikPerson.status != hik_sync.ABSENT,
    )
    workers = (
        (
            await db.execute(
                select(Worker).where(
                    Worker.archived_at.is_(None),
                    on_the_staff(),
                    Worker.id.not_in(pushed),
                )
            )
        )
        .scalars()
        .all()
    )
    return [
        {
            "id": w.id,
            "full_name": w.full_name,
            "unique_code": w.unique_code,
            "specialization": w.specialization or "",
            "spec_order": spec_rank(ranks, w),
        }
        for w in sorted(workers, key=lambda w: worker_sort_key(ranks, w))
    ]


def _cap(failed: list[dict[str, Any]]) -> dict[str, Any] | None:
    refused = [entry for entry in failed if _is_cap(entry["error"])]
    if not refused:
        return None
    return {"count": len(refused), "sentence": refused[0]["error"], "pointer": CAP_POINTER}


async def state(db: AsyncSession) -> dict[str, Any]:
    """Everything the card draws, in one answer (`GET /director/hik/state`)."""
    settings = hik_settings.as_dict(await hik_settings.load(db))
    keys = bool(settings.pop("keys_configured"))
    ranks = await spec_priority_map(db)
    strangers = sorted(
        (
            await db.execute(
                select(HikPerson).where(HikPerson.status.in_((hik_sync.FOREIGN, hik_sync.IGNORED)))
            )
        )
        .scalars()
        .all(),
        # Ukrainian collation, not the database's code points (invariant 28).
        key=lambda r: (name_sort_key(r.synced_name), r.id),
    )
    failed = await _failed(db, ranks)
    # TODO(«ХК-6»): two lines from `presence.door_summary()` once `services/presence.py`
    # exists (absent at this card's branch point):
    # «Подій з прохідної сьогодні: N · не розібрано: K»
    # «Вебхук: налаштовано / секрет не заданий»
    return {
        "keys_configured": keys,
        "quarantine": is_quarantined(),
        "settings": settings,
        "last_report": await hik_sync.last_report(),
        "counts": await _counts(db),
        "foreign": [_stranger(r) for r in strangers if r.status == hik_sync.FOREIGN],
        "ignored": [_stranger(r) for r in strangers if r.status == hik_sync.IGNORED],
        "failed": failed,
        "cap": _cap(failed),
        "candidates": await _candidates(db, ranks),
        # Until the read side has told whether a person carries an effective
        # period, a revoke in «Що буде зроблено» says «спосіб визначить проба».
        "revoke_way_known": bool(hik_api.REVOKE_WAY_KNOWN),
    }


# Whether the portal's department carries the level it grants (amendment I):
# a department item that says so. «ХК-2a»'s catalog read decides it; until then
# the card picks the level by hand and says which one the department must carry.
_DEPARTMENT_LEVEL_FIELDS = ("access_level_id", "access_level_name")


def _department(item: HikCatalogItem) -> dict[str, Any]:
    return {
        "id": item.id,
        "name": item.name,
        "level_id": getattr(item, "access_level_id", None),
        "level_name": getattr(item, "access_level_name", None),
    }


def _item(item: HikCatalogItem) -> dict[str, Any]:
    return {"id": item.id, "name": item.name}


async def catalog(gateway: HikGateway | None) -> dict[str, Any]:
    """The portal's departments and access levels, live, for «Оновити з Hik».

    Raises `PortalUnavailable` with the card's sentence for every way the read
    can fail -- no keys, the standby's quarantine, a refused key, a contract
    still pending, the portal down or refusing.
    """
    if gateway is None:
        raise PortalUnavailable(NO_KEYS_SENTENCE, code="hik_no_keys")
    try:
        departments = await gateway.list_departments()
        levels = await gateway.list_access_levels()
    except QuarantineRefusalError as e:
        raise PortalUnavailable(QUARANTINE_SENTENCE, code="hik_quarantine") from e
    except HikContractPending as e:
        raise PortalUnavailable(str(e), code="hik_contract_pending") from e
    except HikAuthError as e:
        raise PortalUnavailable(AUTH_SENTENCE, code="hik_auth") from e
    except HikOutage as e:
        raise PortalUnavailable(f"Hik-Connect не відповідає: {e}", code="hik_outage") from e
    except HikRefused as e:
        raise PortalUnavailable(f"Hik-Connect відмовив: {e.message}", code="hik_refused") from e
    known = {f.name for f in fields(HikCatalogItem)}
    return {
        "departments": [_department(d) for d in departments],
        "levels": [_item(level) for level in levels],
        "department_levels_known": all(name in known for name in _DEPARTMENT_LEVEL_FIELDS),
    }


def _door_error(error: str | None) -> str:
    return CAP_DOOR_ERROR if _is_cap(error) else (error or "")


async def doors(db: AsyncSession, worker_ids: list[int]) -> dict[int, dict[str, Any]]:
    """The «Прохід» line's facts per worker who has a row; absent means «no line».

    `status` is one of the five the card words (`DOOR_*`); `since` the moment
    the row last settled, for «активний з …» / «доступ знято …»; `face` what
    the portal said about a face (None when it cannot say); `error` the
    portal's sentence when refused. With the switch off every row reads `off`
    -- «Прохід: не налаштовано» -- whatever it was when the switch went off.
    """
    if not worker_ids:
        return {}
    settings = await hik_settings.load(db)
    enabled = bool(settings is not None and settings.enabled)
    rows = (
        await db.execute(
            select(
                HikPerson.worker_id,
                HikPerson.status,
                HikPerson.last_synced_at,
                HikPerson.updated_at,
                HikPerson.face_seen,
                HikPerson.last_error,
            ).where(HikPerson.worker_id.in_(worker_ids))
        )
    ).all()
    answer: dict[int, dict[str, Any]] = {}
    for row in rows:
        status = _DOOR_OF_STATUS.get(row.status)
        if status is None:
            continue
        if not enabled:
            status = DOOR_OFF
        answer[int(row.worker_id)] = {
            "status": status,
            "since": _iso(row.last_synced_at or row.updated_at),
            "face": row.face_seen,
            "error": _door_error(row.last_error) if status == DOOR_FAILED else None,
        }
    return answer
