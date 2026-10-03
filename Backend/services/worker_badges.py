"""The badge («Т-1», 03.10.2026): issuing it, and reading it at a table.

A badge is a 30 x 20 sticker with a QR of a random code and the name under
it. Scanned at a table, it does what the table PIN («З-5b») does without the
typing: the person is seated and, unless their post signs in with a password
and Telegram, the table's screen gets their session for twelve hours. The
code is the credential; what it is and why it is digits is `core/badges.py`.

Three rules the routes lean on:

- **A badge exists once it is on paper.** The sticker is printed first and
  the row written after the machine took it; a printer that fails leaves the
  old badge in force and writes nothing. A new badge revokes the old one in
  the same transaction, so a lost badge is dead the moment its replacement
  prints.
- **One refusal for every failure at the table.** An unknown code, a revoked
  badge and an archived person all hear BADGE_REFUSED: a table is a shared
  screen, and which of the three it was is nobody's business there.
- **The code is never read back.** Not in an answer, a journal line or a log:
  the row holds its sha256, and a lost code is replaced, not looked up.
"""

from typing import Any, cast

from fastapi import HTTPException
from sqlalchemy import CursorResult, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from core.badges import badge_code_from_scan, badge_hash, new_badge_code
from core.errors import ConflictError
from core.printer_registry import BADGE_KIND, printer_for_kind
from core.timeutils import now_kyiv
from database.models import AdminActionLog, Worker, WorkerBadge
from services import printer_service, worker_journal
from services.admin_authority import assert_can_manage
from services.foreman_service import on_the_floor_today
from services.label_render import LabelOverflowError, badge_items, ezpl_items

BADGE_REFUSED = "Бейдж не діє. Новий видає бригадир або відділ кадрів."
ARCHIVED_NO_BADGE = "Людині в архіві бейдж не видається."
NOT_FOUND = "Співробітника не знайдено"

# Kept forever: a credential issued is not a cosmetic change
# (core/journal_policy.py names the types that are purged).
JOURNAL_ACTION = "Бейджі"

REASON_REISSUED = "reissued"
REASON_LOST = "lost"
REASON_ARCHIVED = "archived"


async def open_badge(db: AsyncSession, worker_id: int) -> WorkerBadge | None:
    """The badge in force for this person, if one is."""
    return (
        await db.execute(
            select(WorkerBadge).where(
                WorkerBadge.worker_id == worker_id, WorkerBadge.revoked_at.is_(None)
            )
        )
    ).scalar_one_or_none()


def badge_state(badge: WorkerBadge | None) -> dict[str, Any]:
    """What a screen may know about somebody's badge: whether, since when, from whom."""
    if badge is None:
        return {"issued": False, "issued_at": None, "issued_by_name": None}
    return {
        "issued": True,
        "issued_at": badge.issued_at.isoformat() if badge.issued_at else None,
        "issued_by_name": badge.issued_by_name or None,
    }


def _journal(db: AsyncSession, actor: Worker, target: Worker, sentence: str) -> None:
    db.add(
        AdminActionLog(admin_name=actor.full_name, action_type=JOURNAL_ACTION, description=sentence)
    )
    worker_journal.record(
        db, worker_id=target.id, actor_name=actor.full_name, action_type="other", details=sentence
    )


async def issue_badge(db: AsyncSession, target: Worker, actor: Worker) -> dict[str, Any]:
    """Print a new badge for `target` and put it in force; the old one stops working.

    The caller has decided who may (the rank ladder on the dossier, the roster
    on the foreman's phone). The machine is the one the `badge` label kind
    points at, checked before anything is printed, and the request is held
    until the sticker has left the queue: a badge whose paper never came out
    would be a code nobody holds.
    """
    if target.archived_at is not None:
        raise ConflictError(ARCHIVED_NO_BADGE)

    printer = printer_for_kind(BADGE_KIND)
    probe = await printer_service.refuse_unless_ready(db, printer)

    code = new_badge_code()
    try:
        job = ezpl_items([badge_items(code, target.full_name, printer)], printer)
    except LabelOverflowError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    await printer_service.print_and_wait(
        printer, job, f"Бейдж: {target.full_name}", BADGE_KIND, probe
    )

    now = now_kyiv()
    replaced = cast(
        "CursorResult[Any]",
        await db.execute(
            update(WorkerBadge)
            .where(WorkerBadge.worker_id == target.id, WorkerBadge.revoked_at.is_(None))
            .values(revoked_at=now, revoked_reason=REASON_REISSUED)
            .execution_options(synchronize_session=False)
        ),
    ).rowcount
    badge = WorkerBadge(
        worker_id=target.id,
        token_hash=badge_hash(code),
        issued_at=now,
        issued_by_name=actor.full_name[:120],
    )
    db.add(badge)
    subject = f"{target.full_name} (№{target.unique_code})"
    if replaced:
        sentence = f"Видав новий бейдж: {subject} — попередній більше не діє"
    else:
        sentence = f"Видав бейдж: {subject}"
    _journal(db, actor, target, sentence)
    await db.commit()
    return {**badge_state(badge), "printer": printer.label_uk}


async def issue_for_own_people(db: AsyncSession, actor: Worker, worker_id: int) -> dict[str, Any]:
    """A badge from the phone: for oneself, or for one's own people («Т-1»).

    Only somebody a roster can hold at all is found (`on_the_floor_today` —
    a hidden, archived or not-yet-started card answers the 404 a wrong id
    does); then the print-for-others gate, the one the label print reads; then
    the rank ladder, because a badge is a way into a table under the target's
    name and a foreman issues none for the director.
    """
    target = (
        await db.execute(select(Worker).where(Worker.id == worker_id, *on_the_floor_today()))
    ).scalar_one_or_none()
    if target is None:
        raise HTTPException(status_code=404, detail=NOT_FOUND)
    await printer_service.assert_may_print_for(db, actor, target)
    assert_can_manage(actor, target)
    return await issue_badge(db, target, actor)


async def revoke_badge(db: AsyncSession, target: Worker, actor: Worker | None, reason: str) -> bool:
    """Switch off the badge in force without a new one. False when there was none.

    `lost` from the dossier («Бейдж загублено»), `archived` when the person
    leaves (`actor` None — the archive writes its own journal line). The
    caller commits.
    """
    revoked = cast(
        "CursorResult[Any]",
        await db.execute(
            update(WorkerBadge)
            .where(WorkerBadge.worker_id == target.id, WorkerBadge.revoked_at.is_(None))
            .values(revoked_at=now_kyiv(), revoked_reason=reason)
            .execution_options(synchronize_session=False)
        ),
    ).rowcount
    if revoked and actor is not None:
        _journal(
            db,
            actor,
            target,
            f"Вимкнув бейдж: {target.full_name} (№{target.unique_code}) — загублено",
        )
    return bool(revoked)


async def authenticate_badge(db: AsyncSession, scanned: str | None) -> Worker:
    """The person whose badge this is, or BADGE_REFUSED -- the same for every miss."""
    code = badge_code_from_scan(scanned)
    if code is None:
        raise HTTPException(status_code=401, detail=BADGE_REFUSED)
    worker = (
        await db.execute(
            select(Worker)
            .join(WorkerBadge, WorkerBadge.worker_id == Worker.id)
            .where(WorkerBadge.token_hash == badge_hash(code), WorkerBadge.revoked_at.is_(None))
        )
    ).scalar_one_or_none()
    if worker is None or worker.archived_at is not None:
        raise HTTPException(status_code=401, detail=BADGE_REFUSED)
    return worker
