"""Taking somebody off the roster without taking their work off the reports.

Archiving and deleting are two different answers to "this person has left".
The archive keeps the row, so their output still has a name on every report
already printed and their payroll number never comes back round to somebody
else. Deleting outright is for a card typed by mistake.

Archiving also ENDS ACCESS, and it is worth saying out loud because for a long
while it did not: `archived_at` filtered every roster in the plant and no
authentication path read it, so somebody the plant had parted with kept a
working account. Three things now stand between them and the system — the
`token_version` bump and the session revoke below, and the refusal in
`get_current_user` — and the two login doors answer an archived account exactly
as they answer an unknown one.
"""

from fastapi import HTTPException
from sqlalchemy import delete, desc, not_
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select
from sqlalchemy.orm import aliased

from core.plural import plural
from core.role_registry import (
    management_roles,
)
from core.sessions import revoke_all
from core.timeutils import now_kyiv
from core.worker_status import DISMISSED, INTERNSHIP_FAILED
from database.models import (
    AdminActionLog,
    TraineePromotion,
    Worker,
)
from services import payments, worker_journal
from services.admin_authority import assert_can_manage, has_full_authority
from services.employment_dates import not_yet_started
from services.photo_service import photo_versions


async def _close_open_promotion(db: AsyncSession, worker: Worker, actor: Worker) -> bool:
    """Answer the tablets' open question about somebody leaving. No commit.

    Bug 1 of «К-N16»: archiving a person left their open `TraineePromotion`
    alone, so every foreman's tablet went on blocking with the question
    «ким тепер буде ця людина?» about somebody who had left the plant. It was
    unanswerable — the resolve path promotes a person, and there was nobody to
    promote — so it sat on every tablet until somebody deleted the card.

    Closed with `outcome = 'failed'`, whatever put the person in the archive,
    and that is forced rather than chosen: `ck_trainee_promotions_resolved`
    lets a closed row omit `chosen_spec` only when the outcome is `failed`, and
    there is no post to name here. `'promoted'` would be a plain lie, and
    deleting the row would erase that a trial period ever ran. The journal line
    the caller writes is what says whether the person was dismissed or did not
    pass — the row records only that the question is no longer open.

    Locked, like `resolve_promotion` locks it: a foreman answering on a tablet
    while HR archives the same person in the dossier must serialise, or both
    would write the close. The partial unique index allows one open row per
    person, so this finds exactly the row the tablets are showing.
    """
    open_row = (
        await db.execute(
            select(TraineePromotion)
            .where(
                TraineePromotion.worker_id == worker.id,
                TraineePromotion.resolved_at.is_(None),
            )
            .with_for_update()
        )
    ).scalar_one_or_none()
    if open_row is None:
        return False

    open_row.resolved_at = now_kyiv()
    open_row.resolved_by_id = actor.id
    open_row.resolved_by_name = actor.full_name
    open_row.outcome = "failed"
    return True


async def archive(
    db: AsyncSession,
    worker: Worker,
    *,
    actor: Worker,
    reason: str = DISMISSED,
) -> str:
    """Put somebody in the archive and say why. No commit; returns the sentence.

    Split out of `remove_worker` for «К-N16», because a trial period resolved
    as failed archives the person too (owner, 11.09.2026) and the two paths
    must not each grow their own idea of what archiving does. Everything that
    made archiving mean something — the payroll number staying reserved, the
    `token_version` bump, the session revoke, both journals — happens here once.

    `reason` is stored, never the word a screen prints: `core/worker_status.py`
    derives that from this column and `archived_at` together, so no screen has
    to invent a third word. It is one of the two codes
    `ck_workers_archive_reason` allows.

    The caller commits. A failed trial period stamps the card, closes the
    question and archives the person in ONE transaction, and half of that
    landing would leave a trainee archived with their trial still open on every
    tablet.
    """
    name = str(worker.full_name)
    code = str(worker.unique_code)

    worker.archived_at = now_kyiv()
    worker.archived_by_id = actor.id
    worker.archive_reason = reason
    # Archiving is the end of somebody's access, and until this line it was
    # not: the column filtered every roster in the plant and no auth path
    # read it, so an archived manager went on signing in with their password
    # and their Telegram — from anywhere, because the geo-split exempts
    # management from the LAN check. Both halves are needed. The bump kills the
    # cookies minted before `sid` existed; the revoke is what stops «Пристрої»
    # insisting four phones are still signed in. `get_current_user` refuses
    # `archived_at` outright as the third layer.
    worker.token_version = (worker.token_version or 0) + 1
    await revoke_all(db, worker.id, "Переведено в архів")

    closed = await _close_open_promotion(db, worker, actor)

    if reason == INTERNSHIP_FAILED:
        archived = (
            f"Не пройшов стажування: '{name}' (№{code}) переведений(-а) в архів. "
            f"Табельний номер {code} закріплено за ним назавжди."
        )
    else:
        # Word for word what this line has said since the archive shipped: it
        # is read back in «Журнал» on everybody who has ever left, and a
        # reworded copy would split one event into two phrasings.
        archived = (
            f"Переведено в архів '{name}' (№{code}). "
            f"Табельний номер {code} закріплено за ним назавжди."
        )
    if closed:
        archived += " Питання про стажування знято з планшетів."

    db.add(
        AdminActionLog(
            admin_name=actor.full_name,
            action_type="Архів",
            description=archived,
        )
    )
    # The row survives the archive, so the line is keyed by it and the tab
    # still answers for somebody the plant has parted with.
    worker_journal.record(
        db,
        worker_id=worker.id,
        actor_name=actor.full_name,
        action_type="archive",
        details=archived,
    )
    return archived


async def remove_worker(
    db: AsyncSession, worker_id: int, current_user: Worker, mode: str = "delete"
) -> dict:
    """Take a person off the roster — into the archive, or out of the database.

    The owner, 20.08.2026: «или удалить человека полностью, или в архив».
    The two are genuinely different, and the difference is the payroll number.

    `archive` keeps the row. Every roster stops showing them, reports and
    payroll do not (invariant 3 — a person who left in March is still owed for
    March), and `unique_code` stays theirs for good: the unique index on that
    column reserves it, and `get_next_worker_code_async` reads the table
    unfiltered, so the gap is never offered to a new hire.

    `delete` is what this function always did. The number goes back into
    circulation with the row — the code allocator fills gaps from below — so
    the confirmation on the screen has to say so.
    """
    if mode not in ("archive", "delete"):
        raise HTTPException(status_code=422, detail="Невідома дія над працівником")

    res = await db.execute(select(Worker).where(Worker.id == worker_id))
    worker = res.scalar_one_or_none()
    if not worker:
        raise HTTPException(status_code=404, detail="Співробітника не знайдено")
    if worker.id == current_user.id:
        raise HTTPException(status_code=400, detail="Не можна видалити самого себе")
    assert_can_manage(current_user, worker)

    # Management leaves the roster only from the top tier, whichever door it
    # is. assert_can_manage stops peers and superiors, but `hr` ranked BELOW a
    # foreman for a long while — without this line a foreman could delete the
    # HR manager's account outright, and since ARCHIVE_WORKERS reached HR the
    # archive half genuinely fires: she archives workers, not foremen. The
    # message names the bundle rather than a job title, and the verb names the
    # mode that was refused.
    if worker.system_role in management_roles() and not has_full_authority(current_user):
        verb = "архівувати" if mode == "archive" else "видаляти"
        raise HTTPException(
            status_code=403, detail=f"Відмова: {verb} керівництво може лише «Директор»!"
        )
    if worker.system_role == "super_admin" and worker.id == 1:
        raise HTTPException(status_code=403, detail="Неможливо видалити найпершого Творця!")

    # No manual child deletes, and no except-everything (A-30: the old handler
    # turned every failure into an anonymous 500 with nothing in the log). The
    # schema owns what deletion means now: attendances and work_logs keep their
    # rows with worker_id = NULL (D-3), shifts they ran are orphaned with the
    # whole crew's data intact (D-4), print_logs cascade. An IntegrityError
    # reaches the central CONSTRAINT_MESSAGES handler; anything else reaches
    # the log as itself, with its traceback, and get_db rolls the session back.
    name = str(worker.full_name)
    code = str(worker.unique_code)

    if mode == "archive":
        if worker.archived_at is not None:
            raise HTTPException(status_code=409, detail=f"{name} вже в архіві")
        # «Звільнений» is what this door means and the only reason it writes.
        # A failed trial period is the other door (`resolve_promotion`), and it
        # is a foreman's judgement rather than a button in the dossier — HR
        # archiving somebody must not silently file them as having failed.
        await archive(db, worker, actor=current_user, reason=DISMISSED)
        await db.commit()
        return {"mode": "archive", "full_name": name, "unique_code": code}

    # Money still owed is not a card typed by mistake, which is the only thing
    # `delete` is for. The attendance survives the delete (D-3) but pools under
    # the DELETED bucket, and «Оплати» cannot reach it there — `month_grid`
    # skips every non-int worker_id and `worker_payments` has no id left to be
    # asked about — so the debt column, the totals and the dossier all lose
    # their one actionable record that somebody is owed a fortnight. Refused in
    # this branch only: the archive keeps the row, and settling the last
    # fortnight of somebody who has left is the payments module's MAIN case.
    unpaid = await payments.unpaid_worked_days(db, worker.id)
    if unpaid:
        days = plural(unpaid, "день", "дні", "днів")
        worked = plural(unpaid, "відпрацьований", "відпрацьовані", "відпрацьованих")
        unpaid_uk = plural(unpaid, "неоплачений", "неоплачені", "неоплачених")
        raise HTTPException(
            status_code=409,
            detail=(
                f"Не можна видалити назавжди: у {name} є {unpaid} {worked} "
                f"{unpaid_uk} {days}. Спершу закрийте виплату на вкладці «Оплати»."
            ),
        )

    deleted = f"Видалено співробітника '{name}' (№{code}). Табельний номер {code} звільнено."
    db.add(
        AdminActionLog(
            admin_name=current_user.full_name,
            action_type="Видалення",
            description=deleted,
        )
    )
    # worker_id=None deliberately, and not because the id is unknown: the card
    # is deleted three lines below, in this same transaction, and the FK would
    # blank the key a moment later anyway. A NULL-keyed line is the honest
    # shape — the name is inside the sentence, and this person's story stays
    # readable in the plant-wide journal, which is where a deleted card is
    # looked for.
    worker_journal.record(
        db,
        worker_id=None,
        actor_name=current_user.full_name,
        action_type="archive",
        details=deleted,
    )
    # The one manual child delete, and only because the schema cannot say it:
    # `trainee_promotions.worker_id` is SET NULL so a RESOLVED row survives as
    # history, but an OPEN row is a question on every tablet, and orphaned it
    # would ask about nobody forever — one FK cannot carry two ondeletes.
    await db.execute(
        delete(TraineePromotion).where(
            TraineePromotion.worker_id == worker.id,
            TraineePromotion.resolved_at.is_(None),
        )
    )
    await db.delete(worker)
    await db.commit()
    return {"mode": "delete", "full_name": name, "unique_code": code}


async def restore_worker(db: AsyncSession, worker_id: int, current_user: Worker) -> dict:
    """Bring somebody back out of the archive.

    Without this the archive is a trap: a seasonal hand who comes back in
    spring could not be re-employed under their own number, because the number
    is reserved by the very row that has to be revived to release it.

    Only `archived_at` and its author are cleared. Stealth flags are a separate
    decision and stay exactly as they were — that is the whole reason the
    archive is not another stealth level.

    Nothing is un-revoked, and nothing should be. Archiving ended the person's
    sessions and bumped their `token_version`; coming back means logging in
    again, which is one QR scan for a worker and the ordinary password plus
    Telegram for a manager. Reviving a cookie that has been dead for a season
    would be the strange choice here.
    """
    res = await db.execute(select(Worker).where(Worker.id == worker_id))
    worker = res.scalar_one_or_none()
    if not worker:
        raise HTTPException(status_code=404, detail="Співробітника не знайдено")
    assert_can_manage(current_user, worker)
    # The mirror of the guard in remove_worker, added when ARCHIVE_WORKERS
    # reached HR: restoring re-arms an account, and whoever may not put a
    # foreman INTO the archive must not be able to bring one OUT of it either
    # — that would be handing back the password login she cannot take away.
    if worker.system_role in management_roles() and not has_full_authority(current_user):
        raise HTTPException(
            status_code=403,
            detail="Відмова: повертати керівництво з архіву може лише «Директор»!",
        )
    if worker.archived_at is None:
        raise HTTPException(status_code=409, detail=f"{worker.full_name} не в архіві")

    worker.archived_at = None
    worker.archived_by_id = None
    # The reason goes with the archive it explains. Leaving it behind would
    # break `ck_workers_archive_reason_archived` outright, and the rule in
    # `core/worker_status.py` would read the stale code off somebody standing
    # in the shop — «Не пройшов стажування» beside a person at work. A second
    # trial period, if there is one, writes its own ending.
    worker.archive_reason = None
    restored = f"Повернено з архіву '{worker.full_name}' (№{worker.unique_code})"
    db.add(
        AdminActionLog(
            admin_name=current_user.full_name,
            action_type="Архів",
            description=restored,
        )
    )
    worker_journal.record(
        db,
        worker_id=worker.id,
        actor_name=current_user.full_name,
        action_type="archive",
        details=restored,
    )
    await db.commit()
    return {"full_name": str(worker.full_name), "unique_code": str(worker.unique_code)}


async def archived_worker_card(db: AsyncSession, worker_id: int, current_user: Worker) -> dict:
    """Everything the plant still holds on one person it has parted with.

    The owner, 28.08.2026: an archived person cannot be tapped, so none of their
    details can be read. Nothing ever forbade it — the list simply drew rows and
    no card, so the archive was the one place in the product where a person had
    a name and nothing behind it.

    A separate route rather than more fields on the list. The list is fetched
    whole every time «Архів» is opened, and putting a phone number and an
    employment status on every row of it would ship the personal details of
    everybody who has ever left the plant to a browser that draws four of them.
    One card at a time, when somebody asks for that person.

    404 unless they really are archived, so this cannot become a second reader
    for the live roster with a different permission on it: the answer here
    carries contacts, and `assert_can_manage` is the same ladder that decides
    who may read them from the dossier.
    """
    author = aliased(Worker)
    row = (
        await db.execute(
            select(Worker, author.full_name)
            .outerjoin(author, Worker.archived_by_id == author.id)
            .where(Worker.id == worker_id)
        )
    ).first()
    if row is None:
        raise HTTPException(status_code=404, detail="Співробітника не знайдено")

    worker, archived_by = row
    if worker.archived_at is None:
        raise HTTPException(status_code=404, detail=f"{worker.full_name} не в архіві")
    assert_can_manage(current_user, worker)

    versions = await photo_versions(db, [worker.id])
    return {
        "id": worker.id,
        "unique_code": worker.unique_code,
        "full_name": worker.full_name,
        "specialization": worker.specialization or "",
        "system_role": worker.system_role,
        "phone": worker.phone,
        "email": worker.email,
        "photo_version": versions.get(worker.id),
        "employment_kind": worker.employment_kind,
        "employed_since": worker.employed_since.isoformat() if worker.employed_since else None,
        "archived_at": worker.archived_at.isoformat(),
        "archived_by": archived_by or "",
        # Beside the stamp it qualifies, never instead of it: the screen reads
        # the pair through `lib/workerStatus.ts`, which is the same rule
        # `core/worker_status.py` holds here («К-N16»).
        "archive_reason": worker.archive_reason,
    }


async def list_archived_workers(db: AsyncSession) -> list[dict]:
    """Everyone the plant has parted with, newest first.

    The author is resolved here rather than shipped as an id: unlike the
    stealth card, this list is not rendered next to the roster it could look
    the name up in — archived people are exactly the ones the roster omits.
    """
    author = aliased(Worker)
    res = await db.execute(
        select(Worker, author.full_name)
        .outerjoin(author, Worker.archived_by_id == author.id)
        # `not_(not_yet_started())`: a hire entered for next Monday is archived
        # by exactly the same two columns as somebody who left, and this list
        # is «з ким завод розпрощався». They stay in «Штат», badged with their
        # date, and the 00:05 job takes them out of the archive that morning.
        .where(Worker.archived_at.isnot(None), not_(not_yet_started()))
        .order_by(desc(Worker.archived_at))
    )
    return [
        {
            "id": w.id,
            "unique_code": w.unique_code,
            "full_name": w.full_name,
            "specialization": w.specialization or "",
            "system_role": w.system_role,
            "archived_at": w.archived_at.isoformat() if w.archived_at else None,
            "archived_by": archived_by or "",
            # The whole reason this list can be the «failed trainees» folder
            # rather than a screen of its own («К-N16»): the panel filters on
            # it, and the badge on every row is derived from the pair.
            "archive_reason": w.archive_reason,
        }
        for w, archived_by in res.all()
    ]
