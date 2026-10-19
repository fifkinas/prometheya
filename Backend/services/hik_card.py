"""What the «Hik-Connect» card in «Система» and the «Прохід» line read («ХК-3»).

The reconciler (`services/hik_sync.py`) does the work; this module only
answers questions about where it stands, so the screens never re-derive a rule
of the sync on their own:

  * `state(db)` -- the card's whole payload: the settings, whether the keys are
    present (never what they are), the last run's report, the counts, the
    strangers in the portal («Невідомі в Hik»), the refused people
    («Помилки»), the people a stranger may be linked to, and the plan's cap.
  * `catalog(gateway)` -- the portal's departments, each with the level it
    carries, read live for the two department pickers (the level is never
    picked, amendment I). Every failure becomes `PortalUnavailable` (503)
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

from datetime import datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from core.errors import DomainError
from core.quarantine import QuarantineRefusalError, is_quarantined
from database.models import HikPerson, Worker
from services import hik_settings, hik_sync
from services.employment_dates import hik_desired, on_the_staff
from services.hik_gateway import (
    HikAuthError,
    HikContractPending,
    HikGateway,
    HikOutage,
    HikRefused,
    PortalDepartment,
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
CAP_POINTER = (
    "Ліцензія або звільнене місце в порталі — див. docs/hik-connect.md, «Ліцензія і ліміт»"
)
# The person card's words for the same refusal (design C3): the portal's own
# sentence is Russian and long; the card names the cause in one clause.
CAP_DOOR_ERROR = "портал відхилив: ліміт плану"

# The roster's `door.status`: a row's own state, folded to the sentences of
# the person card («ХК» design §4). `off` is the integration switched off.
DOOR_ACTIVE = "active"
DOOR_REVOKED = "revoked"
DOOR_PENDING = "pending"
DOOR_FAILED = "failed"
DOOR_OFF = "off"
# A leaver whose door is owed a revoke nobody can yet word («ХК-1b»: the way is
# per person, «спосіб визначить проба»): still open, said so.
DOOR_REVOKE_WAITING = "revoke_waiting"
# A leaver the portal no longer holds (deleted there, amendment C1's way of
# freeing a slot): nothing is owed and nobody opens the door with it.
DOOR_GONE = "gone"
_DOOR_OF_STATUS = {
    hik_sync.ACTIVE: DOOR_ACTIVE,
    hik_sync.REVOKED: DOOR_REVOKED,
    hik_sync.FAILED: DOOR_FAILED,
    hik_sync.PENDING: DOOR_PENDING,
    # Known to the ERP, gone from the portal: the next run adds a staff worker
    # back, so for the card it is a change still owed -- for a staff worker
    # only; a leaver's `absent` is `DOOR_GONE` (see `doors`).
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
    # A row the portal lost is owed an add only for somebody still on the staff;
    # a leaver the portal deleted owes nothing and must not wait forever.
    owed_absent = (
        await db.execute(
            select(func.count())
            .select_from(HikPerson)
            .join(Worker, Worker.id == HikPerson.worker_id)
            .where(HikPerson.status == hik_sync.ABSENT, hik_desired())
        )
    ).scalar_one()
    return {
        "staff": int(staff),
        "rows": int(sum(by_status.values())),
        "in_portal": int(in_portal),
        "active": int(by_status.get(hik_sync.ACTIVE, 0)),
        "revoked": int(by_status.get(hik_sync.REVOKED, 0)),
        "foreign": int(by_status.get(hik_sync.FOREIGN, 0)),
        "ignored": int(by_status.get(hik_sync.IGNORED, 0)),
        # «очікують»: owed a write, and the staff the last run found missing
        # from the portal. Folded here once; the card shows it as it comes.
        "pending": int(by_status.get(hik_sync.PENDING, 0)) + int(owed_absent),
        "failed": int(by_status.get(hik_sync.FAILED, 0)),
        # The staff the portal lost, the same people folded into «очікують»:
        # a leaver or a stranger gone from the portal owes nothing.
        "absent": int(owed_absent),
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
            # Refused by the plan's cap: the card folds these into the cap's
            # block as names with one «Повторити всіх», not a row each.
            "cap": _is_cap(row.last_error),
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
    refused = [entry for entry in failed if entry["cap"]]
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
    counts = await _counts(db)
    # «помилки» counts what «Помилки» lists: the cap's refusals have their own
    # block and its own number, so the two lines never disagree.
    counts["failed"] = sum(1 for entry in failed if not entry["cap"])
    # TODO(«ХК-6»): two lines from `presence.door_summary()` once `services/presence.py`
    # exists (absent at this card's branch point):
    # «Подій з прохідної сьогодні: N · не розібрано: K»
    # «Вебхук: налаштовано / секрет не заданий»
    return {
        "keys_configured": keys,
        "quarantine": is_quarantined(),
        "settings": settings,
        "last_report": await hik_sync.last_report(),
        "counts": counts,
        "foreign": [_stranger(r) for r in strangers if r.status == hik_sync.FOREIGN],
        "ignored": [_stranger(r) for r in strangers if r.status == hik_sync.IGNORED],
        "failed": failed,
        "cap": _cap(failed),
        "candidates": await _candidates(db, ranks),
        # The department's level as the last run read it, and the line the
        # card shows when it carries none (amendment I: never picked here).
        "no_level_line": hik_sync.NO_LEVEL_LINE,
    }


def _department(item: PortalDepartment, level_names: dict[str, str]) -> dict[str, Any]:
    """A department and the level the portal shows on it (amendment I).

    `level_known` False means the list did not say -- distinct from a
    department the list shows without a level.
    """
    level_id = item.access_level_id if item.carries_level else None
    return {
        "id": item.id,
        "name": item.name,
        "level_known": item.level_known,
        "level_id": level_id,
        "level_name": (
            (item.access_level_name or level_names.get(level_id)) if level_id is not None else None
        ),
    }


async def _level_names(gateway: HikGateway) -> dict[str, str]:
    """The levels' names, to word a department's level the list gave only by id.
    A level list still pending is no names, not a failed card."""
    try:
        return {level.id: level.name for level in await gateway.list_access_levels()}
    except HikContractPending:
        return {}


async def catalog(gateway: HikGateway | None) -> dict[str, Any]:
    """The portal's departments, each with its level, live, for «Оновити з Hik».

    No level picker: the level is the department's (amendment I). Raises
    `PortalUnavailable` with the card's sentence for every way the read can
    fail -- no keys, the standby's quarantine, a refused key, a contract still
    pending, the portal down or refusing.
    """
    if gateway is None:
        raise PortalUnavailable(NO_KEYS_SENTENCE, code="hik_no_keys")
    try:
        departments = await gateway.list_departments()
        names = await _level_names(gateway)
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
    return {"departments": [_department(d, names) for d in departments]}


def _door_error(error: str | None) -> str:
    return CAP_DOOR_ERROR if _is_cap(error) else (error or "")


async def doors(db: AsyncSession, worker_ids: list[int]) -> dict[int, dict[str, Any]]:
    """The «Прохід» line's facts per worker who has a row; absent means «no line».

    `status` is one of the sentences the card words (`DOOR_*`); `since` the moment
    the row last settled, for «активний з …» / «доступ знято …»; `face` what
    the portal said about a face (None when it cannot say); `error` the
    portal's sentence when refused. With the switch off every row reads `off`
    -- «Прохід: синхронізацію вимкнено» -- whatever it was when the switch
    went off: the portal still opens the door, the ERP only stopped writing.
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
                hik_desired().label("desired"),
            )
            .join(Worker, Worker.id == HikPerson.worker_id)
            .where(HikPerson.worker_id.in_(worker_ids))
        )
    ).all()
    answer: dict[int, dict[str, Any]] = {}
    for row in rows:
        status = _DOOR_OF_STATUS.get(row.status)
        if status is None:
            continue
        if row.status == hik_sync.PENDING and row.last_error == hik_sync.WAY_UNKNOWN:
            status = DOOR_REVOKE_WAITING
        elif row.status == hik_sync.ABSENT and not row.desired:
            status = DOOR_GONE
        if not enabled:
            status = DOOR_OFF
        answer[int(row.worker_id)] = {
            "status": status,
            "since": _iso(row.last_synced_at or row.updated_at),
            "face": row.face_seen,
            "error": _door_error(row.last_error) if status == DOOR_FAILED else None,
        }
    return answer
