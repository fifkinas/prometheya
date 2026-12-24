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
  screen, and which of the three it was is nobody's business there. The one
  exception is a dead phone code («Т-11»): it says the phone's own sentence,
  because the person holding it makes a new one on the phone, not at HR.
- **The code is never read back.** Not in an answer, a journal line or a log:
  the row holds its sha256, and a lost code is replaced, not looked up.

The A4 sheet («Т-8», 31.10.2026) is the one exception to «printed, then
written»: the office printer is the browser's, so the server cannot wait for
the paper. `issue_sheet` writes every badge first and hands the plain codes to
the one answer that draws the sheet; a sheet that never reached paper is
issued again, which kills the codes nobody holds.
"""

import asyncio
from collections.abc import Sequence
from typing import Any, NamedTuple, TypedDict, cast

from fastapi import HTTPException
from sqlalchemy import CursorResult, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from core.badges import badge_code_from_scan, badge_hash, new_badge_code
from core.errors import ConflictError
from core.printer_registry import BADGE_KIND, printer_for_kind
from core.schemas import post_label
from core.stealth import is_unknown_to
from core.timeutils import now_kyiv
from database.models import AdminActionLog, Worker, WorkerBadge
from services import phone_badges, printer_service, worker_journal
from services.admin_authority import assert_can_manage, can_manage
from services.foreman_service import on_the_floor_today
from services.label_render import LabelOverflowError
from services.spec_order import sort_workers

# «СК-55» E3: names who helps and promises nothing. «Новий видає…» was said to
# an archived owner too, who gets no new badge.
BADGE_REFUSED = "Бейдж не діє. Зверніться до бригадира."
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
        AdminActionLog(
            admin_name=actor.full_name,
            action_type=JOURNAL_ACTION,
            description=sentence,
            subject_worker_id=target.id,
        )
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
        # Drawn when the badge kind is («НЛ-1b»), else the text path.
        job = await asyncio.to_thread(printer_service.badge_job, code, target.full_name, printer)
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
        sentence = f"Видав новий бейдж: {subject} - попередній більше не діє"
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
            f"Вимкнув бейдж: {target.full_name} (№{target.unique_code}) - загублено",
        )
    return bool(revoked)


class BadgeHolder(NamedTuple):
    """Whose badge was read, and the phone code it was if a phone showed it («Т-7»).

    `phone_code` is what the route spends or hands back once the seat is
    decided («Т-9»); None for a printed badge.
    """

    worker: Worker
    phone_code: str | None

    @property
    def from_phone(self) -> bool:
        return self.phone_code is not None


async def authenticate_badge(db: AsyncSession, scanned: str | None, holder: str) -> BadgeHolder:
    """The person whose badge this is, or BADGE_REFUSED -- the same for every miss.

    The phone's one-time code first, claimed for `holder` by the read
    (`phone_badges.claim_holder`: the kiosk that read it, «Т-10»; good there for
    the rest of its 90 s, dead on any other kiosk); then the printed badge. An
    archived person's unspent code is refused as a printed one is.

    «Т-11»: when neither lookup finds anybody and the code was minted for a
    phone in the last fifteen minutes (expired, spent, or claimed on another
    kiosk), the refusal is the phone's sentence, `phone_badges.PHONE_CODE_DEAD`.
    """
    code = badge_code_from_scan(scanned)
    if code is None:
        raise HTTPException(status_code=401, detail=BADGE_REFUSED)
    minted_for = await phone_badges.claim(code, holder)
    if minted_for is not None:
        statement = select(Worker).where(Worker.id == minted_for)
    else:
        statement = (
            select(Worker)
            .join(WorkerBadge, WorkerBadge.worker_id == Worker.id)
            .where(WorkerBadge.token_hash == badge_hash(code), WorkerBadge.revoked_at.is_(None))
        )
    worker = (await db.execute(statement)).scalar_one_or_none()
    if worker is None and minted_for is None and await phone_badges.was_minted(code):
        raise HTTPException(status_code=401, detail=phone_badges.PHONE_CODE_DEAD)
    if worker is None or worker.archived_at is not None:
        raise HTTPException(status_code=401, detail=BADGE_REFUSED)
    return BadgeHolder(worker, code if minted_for is not None else None)


# --------------------------------------------------------------------------
# The A4 sheet («Т-8»)
# --------------------------------------------------------------------------

# The journal sentence that opens a sheet. Its count is the sheet number, so
# the prefix is a contract with `_next_sheet_no`: change one, change both.
SHEET_LINE_PREFIX = "Видано бейджі на A4: "
SHEET_MAX = 300
# Serialises two sheets issued at the same moment, so they cannot read the
# same count and print the same «аркуш №». Held to the end of the transaction.
_SHEET_LOCK_KEY = "worker_badges.sheet"


class SheetItem(TypedDict):
    worker_id: int
    full_name: str
    post_label: str
    code: str


class Sheet(TypedDict):
    sheet_no: int
    items: list[SheetItem]


def _names(people: Sequence[Worker], limit: int = 5) -> str:
    shown = ", ".join(person.full_name for person in people[:limit])
    rest = len(people) - limit
    return f"{shown} та ще {rest}" if rest > 0 else shown


def sheet_refusal(
    missing: int, unmanageable: Sequence[Worker], archived: Sequence[Worker]
) -> HTTPException | None:
    """One answer for the whole list, naming how many and why — None when it is clean.

    The status follows the gravest reason: the rank ladder first (403), then an
    id nobody holds (404), then the archive (409, the dossier's own refusal).
    """
    reasons: list[str] = []
    if unmanageable:
        reasons.append(
            f"{len(unmanageable)} - рівні або вищі за вас рангом ({_names(unmanageable)})"
        )
    if missing:
        reasons.append(f"{missing} - таких співробітників не знайдено")
    if archived:
        reasons.append(f"{len(archived)} - в архіві ({_names(archived)})")
    if not reasons:
        return None
    status = 403 if unmanageable else 404 if missing else 409
    detail = (
        "Аркуш не видано, жодного бейджа не створено: "
        + "; ".join(reasons)
        + ". Приберіть їх зі списку й надрукуйте ще раз."
    )
    return HTTPException(status_code=status, detail=detail)


async def _next_sheet_no(db: AsyncSession) -> int:
    """1 + the sheets the journal already holds: «Бейджі» lines are kept forever."""
    await db.execute(select(func.pg_advisory_xact_lock(func.hashtext(_SHEET_LOCK_KEY))))
    earlier = (
        await db.execute(
            select(func.count())
            .select_from(AdminActionLog)
            .where(
                AdminActionLog.action_type == JOURNAL_ACTION,
                AdminActionLog.description.startswith(SHEET_LINE_PREFIX, autoescape=True),
            )
        )
    ).scalar_one()
    return int(earlier) + 1


async def sheet_people(db: AsyncSession, actor: Worker) -> list[dict[str, Any]]:
    """Whom the sheet's picker offers: everybody not archived the actor may manage.

    The same ladder `issue_sheet` asks, answered in advance, so the picker
    never offers a person the print would refuse. Never a code: `has_badge`
    is whether one is in force, for the confirm that says it will stop working.
    «Ж-15c»: hidden people are not offered below the stealth gate.
    """
    people = (await db.execute(select(Worker).where(Worker.archived_at.is_(None)))).scalars().all()
    managed = [
        person
        for person in people
        if not is_unknown_to(actor, person) and can_manage(actor, person)
    ]
    holders = set(
        (
            await db.execute(
                select(WorkerBadge.worker_id).where(
                    WorkerBadge.revoked_at.is_(None),
                    WorkerBadge.worker_id.in_([person.id for person in managed]),
                )
            )
        )
        .scalars()
        .all()
    )
    return [
        {
            "id": person.id,
            "full_name": person.full_name,
            "post": person.specialization or "",
            "post_label": post_label(person.specialization),
            "has_badge": person.id in holders,
        }
        for person in await sort_workers(db, managed)
    ]


async def issue_sheet(db: AsyncSession, actor: Worker, worker_ids: Sequence[int]) -> Sheet:
    """A new badge for every person on the list, in one transaction («Т-8»).

    Fails closed: every id is checked before anything is written — unknown,
    above the actor on the ladder, or in the archive — and one bad id refuses
    the whole sheet. Each badge in force is revoked `reissued`, as a print from
    the dossier does. The plain codes leave in the return value and nowhere
    else: the journal gets a line per person and one for the sheet, all
    without a code.
    """
    ids = list(dict.fromkeys(worker_ids))
    if not ids or len(ids) > SHEET_MAX:
        raise HTTPException(status_code=422, detail=f"На аркуш - від 1 до {SHEET_MAX} людей.")
    found = {
        person.id: person
        for person in (await db.execute(select(Worker).where(Worker.id.in_(ids)))).scalars().all()
        # A hidden person is an id nobody holds: counted as missing, never named.
        if not is_unknown_to(actor, person)
    }
    people = [found[i] for i in ids if i in found]
    refusal = sheet_refusal(
        len(ids) - len(people),
        [person for person in people if not can_manage(actor, person)],
        [person for person in people if person.archived_at is not None],
    )
    if refusal is not None:
        raise refusal
    for person in people:
        # The refusal above already answered both; asked again here so the
        # writer itself carries the sibling route's gate, not only its caller.
        assert_can_manage(actor, person)
        if person.archived_at is not None:
            raise ConflictError(ARCHIVED_NO_BADGE)

    sheet_no = await _next_sheet_no(db)
    now = now_kyiv()
    items: list[SheetItem] = []
    for person in await sort_workers(db, people):
        code = new_badge_code()
        replaced = cast(
            "CursorResult[Any]",
            await db.execute(
                update(WorkerBadge)
                .where(WorkerBadge.worker_id == person.id, WorkerBadge.revoked_at.is_(None))
                .values(revoked_at=now, revoked_reason=REASON_REISSUED)
                .execution_options(synchronize_session=False)
            ),
        ).rowcount
        db.add(
            WorkerBadge(
                worker_id=person.id,
                token_hash=badge_hash(code),
                issued_at=now,
                issued_by_name=actor.full_name[:120],
            )
        )
        subject = f"{person.full_name} (№{person.unique_code})"
        channel = f"на A4 (аркуш №{sheet_no})"
        if replaced:
            sentence = f"Видав новий бейдж {channel}: {subject} - попередній більше не діє"
        else:
            sentence = f"Видав бейдж {channel}: {subject}"
        _journal(db, actor, person, sentence)
        items.append(
            {
                "worker_id": person.id,
                "full_name": person.full_name,
                "post_label": post_label(person.specialization),
                "code": code,
            }
        )
    db.add(
        AdminActionLog(
            admin_name=actor.full_name,
            action_type=JOURNAL_ACTION,
            description=f"{SHEET_LINE_PREFIX}{len(items)} (аркуш №{sheet_no})",
        )
    )
    await db.commit()
    return {"sheet_no": sheet_no, "items": items}
