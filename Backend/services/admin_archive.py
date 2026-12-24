"""Taking somebody off the roster without taking their work off the reports.

A person is archived, never deleted («Ш-3», the owner's rule of 16.10.2026:
«ничего не удаляется; вся информация за всё время»). The archive keeps the
row, so their output still has a name on every report already printed, their
print journal and photographs stay theirs, and their payroll number never comes
back round to somebody else. Until «Ш-3» a second answer existed — the hard
delete, «для картки, набраної помилково» — and it cascaded the print journal,
the photographs and the badges away with the row. That answer is gone: the
route refuses it by name and this module no longer holds the code. A card typed
twice by mistake is archived as well, with the reason «Дубль реєстрації».

Archiving also ENDS ACCESS, and it is worth saying out loud because for a long
while it did not: `archived_at` filtered every roster in the plant and no
authentication path read it, so somebody the plant had parted with kept a
working account. Three things now stand between them and the system — the
`token_version` bump and the session revoke below, and the refusal in
`get_current_user` — and the two login doors answer an archived account exactly
as they answer an unknown one.
"""

from fastapi import HTTPException
from sqlalchemy import desc, not_
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select
from sqlalchemy.orm import aliased

from core.permissions import Permission
from core.role_registry import management_roles
from core.schemas import post_label
from core.security import permissions_for
from core.sessions import revoke_all
from core.stealth import is_unknown_to, stealth_mask
from core.timeutils import now_kyiv, today_kyiv
from core.worker_status import DISMISSED, DUPLICATE, INTERNSHIP_FAILED
from database.models import (
    AdminActionLog,
    Specialization,
    TraineePromotion,
    Worker,
)
from services import hik_card, offboarding, worker_badges, worker_journal
from services.admin_authority import (
    assert_can_manage,
    has_supervisor_authority,
    plain_person_refusal,
    refresh_post_facts,
)
from services.employment_dates import not_yet_started
from services.photo_service import photo_versions
from services.production_service import release_for_worker

# «К-N16b»: the two guards that use this may not write the word «архів». Both
# can fire about somebody who did not pass a trial, and the owner's rule of
# 12.09.2026 is that the word is never written about those people. Neither can
# branch on the reason the way `remove_worker` does: both fire exactly when
# `archived_at` is NULL, which is also the moment `archive_reason` has been
# cleared, so one sentence has to be true of a leaver, of a restored trainee
# and of a future hire alike. It names the state and the repair — «не в архіві»
# named neither, and left the reader with nothing to do about it.
STALE_ROW = "{name} вже в списку працівників - цей запис застарів. Оновіть сторінку."

# «Ш-3»: what `mode=delete` answers now, word for word the owner's rule. A
# stale tab or an old tablet bundle still sends it, and the sentence names the
# one way that is left.
PEOPLE_ARE_NOT_DELETED = (
    "Людей не видаляють - архівуйте з причиною. Архівна картка зберігає всю історію людини"
)

# The journal line of a card archived as a duplicate registration. Until
# «Ш-6» the stored reason was NULL and this sentence was the only place the
# plant kept WHY the card went; f3a8c6d2e914 backfilled the reason from it.
DUPLICATE_LINE = "Архівовано як дубль реєстрації"

# «Ш-6»: a pre-registered card (archived until its `starts_on`) archived on
# purpose before that date. The date no longer releases it.
BEFORE_START = "до дати виходу"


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
) -> bool:
    """Put somebody in the archive and say why. No commit.

    Split out of `remove_worker` for «К-N16», because a trial period resolved
    as failed archives the person too (owner, 11.09.2026) and the two paths
    must not each grow their own idea of what archiving does. Everything that
    made archiving mean something — the payroll number staying reserved, the
    `token_version` bump, the session revoke, both journals — happens here once.

    `reason` is stored, never the word a screen prints: `core/worker_status.py`
    derives that from this column and `archived_at` together, so no screen has
    to invent a third word. It is one of the codes
    `ck_workers_archive_reason` allows — `DUPLICATE` («Ш-3») among them since
    «Ш-6» (f3a8c6d2e914); before that a duplicate was stored as NULL and only
    its journal line «Архівовано як дубль реєстрації» said why.

    The caller commits. A failed trial period stamps the card, closes the
    question and archives the person in ONE transaction, and half of that
    landing would leave a trainee archived with their trial still open on every
    tablet.

    Nothing is written to either journal when the reason is
    `internship_failed` («К-N16b», owner 12.09.2026). That ending has exactly
    one writer — `trainee_promotions._fail_promotion` — because the owner asked
    that the word «архів» never be written about somebody who did not pass a
    trial, and two writers would be two sentences to keep in step. What comes
    back is the one thing only this function knows: whether the tablets' open
    question was taken down, so that single writer can say so.
    """
    name = str(worker.full_name)
    code = str(worker.unique_code)

    archived_at = now_kyiv()
    worker.archived_at = archived_at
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
    sessions = await revoke_all(db, worker.id, "Переведено в архів")
    # Access ends above; the seat ends with it. `_credited_worker` reads the
    # table's open binding and never looks at `archived_at`, so without this
    # line every scan at that table is credited to somebody the plant has
    # parted with, until the 23:50 job closes the floor. `left` is the reason
    # the set already holds for a person's own departure, and that is what this
    # is.
    seat = await release_for_worker(db, worker.id, reason="left")
    # «Т-1»: the badge dies with the access. `authenticate_badge` already
    # refuses an archived person, so this is the record, not the lock: the
    # dossier then reads «бейджа немає» and a return from the archive starts
    # with a new badge, never the one the person walked out with.
    badge = await worker_badges.revoke_badge(db, worker, None, worker_badges.REASON_ARCHIVED)
    # «И-5b»: the checklist of what is left to close outside the site, with the
    # four acts above written into it as done. A person who leaves or did not
    # pass the trial gets one; a card typed twice is not a person leaving.
    if reason in (DISMISSED, INTERNSHIP_FAILED):
        await offboarding.open_checklist(
            db,
            worker,
            actor=actor,
            archived_at=archived_at,
            sessions=sessions,
            badge=badge,
            seat=seat,
        )

    closed = await _close_open_promotion(db, worker, actor)

    if reason == INTERNSHIP_FAILED:
        return closed

    # Word for word what this line has said since the archive shipped: it
    # is read back in «Журнал» on everybody who has ever left, and a
    # reworded copy would split one event into two phrasings.
    archived = (
        f"Переведено в архів '{name}' (№{code}). Табельний номер {code} закріплено за ним назавжди."
    )
    if reason == DUPLICATE:
        archived = (
            f"{DUPLICATE_LINE}: '{name}' (№{code}). "
            f"Табельний номер {code} закріплено за цією карткою назавжди."
        )
    if closed:
        archived += " Питання про стажування знято з планшетів."

    db.add(
        AdminActionLog(
            admin_name=actor.full_name,
            action_type="Архів",
            description=archived,
            subject_worker_id=worker.id,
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
    return closed


async def remove_worker(
    db: AsyncSession,
    worker_id: int,
    current_user: Worker,
    mode: str = "archive",
    *,
    reason: str = DISMISSED,
) -> dict:
    """Take a person off the roster — into the archive, which is the only way.

    The owner, 20.08.2026, offered two answers:
    «или удалить человека полностью, или в архив». The owner, 16.10.2026, took the first one back:
    nothing on the site is deleted, a person included («Ш-3»). `mode` stays as
    a parameter only so that the old word is refused by name — `delete` answers
    `PEOPLE_ARE_NOT_DELETED` and anything else «Невідома дія» — and the code
    that deleted the row, freed the payroll number and cascaded the print
    journal, the photographs and the badges is gone with it.

    The archive keeps the row. Every roster stops showing them, reports and
    payroll do not (invariant 3 — a person who left in March is still owed for
    March), and `unique_code` stays theirs for good: the unique index on that
    column reserves it, and `get_next_worker_code_async` reads the table
    unfiltered, so the gap is never offered to a new hire.

    `reason` is `dismissed` («Звільнений», the door's default) or `duplicate`
    («Дубль реєстрації» — a card typed twice, the case the hard delete used to
    answer). A failed trial period is never chosen here: that ending is a
    foreman's judgement and has its own door (`resolve_promotion`).
    """
    if mode == "delete":
        raise HTTPException(status_code=422, detail=PEOPLE_ARE_NOT_DELETED)
    if mode != "archive":
        raise HTTPException(status_code=422, detail="Невідома дія над працівником")
    if reason not in (DISMISSED, DUPLICATE):
        raise HTTPException(status_code=422, detail="Невідома причина архівування")

    # «Ж-15» D2: read afresh and held to the commit, so the plain-person test
    # below answers about the row the archive writes, not a minute-old copy.
    res = await db.execute(
        select(Worker)
        .where(Worker.id == worker_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    worker = res.scalar_one_or_none()
    if worker is None or is_unknown_to(current_user, worker):
        raise HTTPException(status_code=404, detail="Співробітника не знайдено")
    if worker.id == current_user.id:
        raise HTTPException(status_code=400, detail="Не можна архівувати самого себе")
    assert_can_manage(current_user, worker)

    # Management leaves the roster only from the top tier. assert_can_manage
    # stops peers and superiors, but `hr` ranked BELOW a foreman for a long
    # while, and since ARCHIVE_WORKERS reached HR she archives workers, not
    # foremen. «Керівник зміни» joined the top tier here with «Х-2»
    # (07.10.2026); the ladder above still keeps the target below him.
    if worker.system_role in management_roles() and not has_supervisor_authority(current_user):
        raise HTTPException(
            status_code=403,
            detail=(
                "Відмова: архівувати керівництво можуть лише керівник зміни, директор і програміст!"
            ),
        )
    if worker.system_role == "super_admin" and worker.id == 1:
        raise HTTPException(status_code=403, detail="Неможливо архівувати найпершого Творця!")
    # «Ж-15» D2: below the office key only a plain person (a plain post, a
    # plain bundle, no right granted alone) is archived; the key holders are
    # not touched, and the management refusal above stays.
    await refresh_post_facts(db)
    refusal = plain_person_refusal(current_user, worker)
    if refusal:
        raise HTTPException(status_code=403, detail=refusal)

    name = str(worker.full_name)
    code = str(worker.unique_code)

    if (
        worker.archived_at is not None
        and worker.archive_reason is None
        and worker.starts_on is not None
        and worker.starts_on > today_kyiv()
    ):
        # «Ш-6»: a hire entered before their first day waits in the archive
        # with no reason, and the 00:05 job would let them out on the date.
        # Archiving such a card on purpose — a duplicate, or a hire who will
        # not come — takes the reason instead of answering «вже в архіві», and
        # the reason is what keeps the date from releasing it.
        await _archive_before_start(db, worker, actor=current_user, reason=reason)
        await db.commit()
        return {"mode": "archive", "full_name": name, "unique_code": code}

    if worker.archived_at is not None:
        # Unlike the two guards that share `STALE_ROW`, this one fires while
        # the person is still off the roster, so the reason that put them
        # there is still readable — and for a failed trial it has to be
        # read, because the word «архів» is never written about them. The
        # door itself is a stale tab: neither ending is listed anywhere an
        # «Архівувати» button is drawn.
        if worker.archive_reason == INTERNSHIP_FAILED:
            raise HTTPException(
                status_code=409,
                detail=(
                    f"{name} - стажування не пройдено, "
                    "і з роботи цю людину вже знято. Оновіть сторінку."
                ),
            )
        raise HTTPException(status_code=409, detail=f"{name} вже в архіві")
    # «Звільнений» or «Дубль реєстрації» is what this door means. A failed
    # trial period is the other door (`resolve_promotion`), and it is a
    # foreman's judgement rather than a button in the dossier — HR archiving
    # somebody must not silently file them as having failed.
    await archive(db, worker, actor=current_user, reason=reason)
    await db.commit()
    return {"mode": "archive", "full_name": name, "unique_code": code}


async def _archive_before_start(
    db: AsyncSession, worker: Worker, *, actor: Worker, reason: str
) -> None:
    """Give a pre-registered card its archive reason before its first day. No commit.

    The card is already archived (that is how a future hire waits), so access,
    the seat and the badge are already shut; what changes is the reason and
    who decided it, and both journals say so.
    """
    name = str(worker.full_name)
    code = str(worker.unique_code)
    worker.archive_reason = reason
    worker.archived_by_id = actor.id
    if reason == DUPLICATE:
        line = (
            f"{DUPLICATE_LINE} ({BEFORE_START}): '{name}' (№{code}). "
            f"Табельний номер {code} закріплено за цією карткою назавжди."
        )
    else:
        line = (
            f"Переведено в архів ({BEFORE_START}) '{name}' (№{code}): дата виходу "
            "більше не поверне картку зі списку архіву."
        )
    db.add(
        AdminActionLog(
            admin_name=actor.full_name,
            action_type="Архів",
            description=line,
            subject_worker_id=worker.id,
        )
    )
    worker_journal.record(
        db,
        worker_id=worker.id,
        actor_name=actor.full_name,
        action_type="archive",
        details=line,
    )


async def _post_is_a_trial_post(db: AsyncSession, code: str | None) -> bool:
    """Whether the post somebody wears is a trainee post, per the dictionary.

    Read here rather than imported from `trainee_promotions`: that module
    imports this one, and the reverse import would close a cycle. One column
    of one row, and a post with no dictionary row — free text from before the
    dictionary existed — is not a trial post, which is the honest answer about
    a card nothing will ever raise a question over.
    """
    if not code:
        return False
    found = await db.execute(select(Specialization.is_trainee).where(Specialization.code == code))
    return bool(found.scalar_one_or_none())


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
    # «Ж-15» D2: read afresh and held to the commit, as `remove_worker` does.
    res = await db.execute(
        select(Worker)
        .where(Worker.id == worker_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    worker = res.scalar_one_or_none()
    if worker is None or is_unknown_to(current_user, worker):
        raise HTTPException(status_code=404, detail="Співробітника не знайдено")
    assert_can_manage(current_user, worker)
    # The mirror of the guard in remove_worker, added when ARCHIVE_WORKERS
    # reached HR: restoring re-arms an account, and whoever may not put a
    # foreman INTO the archive must not be able to bring one OUT of it either
    # — that would be handing back the password login she cannot take away.
    if worker.system_role in management_roles() and not has_supervisor_authority(current_user):
        raise HTTPException(
            status_code=403,
            detail="Відмова: повертати керівництво з архіву можуть лише керівник зміни, директор "
            "і програміст!",
        )
    # «Ж-15» D2: a restore brings back a post and rights; below the office key
    # only a plain person comes back.
    await refresh_post_facts(db)
    refusal = plain_person_refusal(current_user, worker)
    if refusal:
        raise HTTPException(status_code=403, detail=refusal)
    if worker.archived_at is None:
        raise HTTPException(status_code=409, detail=STALE_ROW.format(name=worker.full_name))

    name = str(worker.full_name)
    code = str(worker.unique_code)
    # «К-N16b»: one door, and the stored reason decides which restore this is.
    # A second route taking a `mode` would let a screen assert something the
    # column already knows, and the day a screen got it wrong somebody would
    # be standing on the shop floor with a trial period that never restarts.
    was_failed = worker.archive_reason == INTERNSHIP_FAILED

    worker.archived_at = None
    worker.archived_by_id = None
    # The reason goes with the archive it explains. Leaving it behind would
    # break `ck_workers_archive_reason_archived` outright, and the rule in
    # `core/worker_status.py` would read the stale code off somebody standing
    # in the shop — «Не пройшов стажування» beside a person at work. A second
    # trial period, if there is one, writes its own ending.
    worker.archive_reason = None

    post = post_label(worker.specialization)
    is_trial_post = await _post_is_a_trial_post(db, worker.specialization)
    if was_failed:
        # The trial is running again, so the stamp that says it ended comes
        # off. `internship_started_on` deliberately does not: the counter is
        # attendance-derived and floors on the previous trial's last day, so
        # the next question falls five qualifying days after THAT day — not
        # five days from today, and not from the beginning (B2).
        worker.internship_ended_on = None
        if is_trial_post:
            restored = (
                f"Повернено на стажування: '{name}' (№{code}) - посада '{post}'. "
                f"Наступне питання про посаду - після п’яти робочих днів "
                f"від кінця попереднього стажування."
            )
        else:
            restored = (
                f"Повернено у штат: '{name}' (№{code}). Посада '{post}' уже не "
                f"стажерська - нового стажування не буде."
            )
        # Under the category the trial's own endings are written: a reader
        # asking how somebody's internship went finds the whole story in one
        # place, and the word «архів» is never written about them.
        log_action, journal_action = "Посади", "post"
    else:
        restored = f"Повернено з архіву '{name}' (№{code})"
        log_action, journal_action = "Архів", "archive"

    # «И-5b»: the checklist the archive opened is not asked for any more.
    await offboarding.cancel_on_restore(db, worker, actor=current_user)

    db.add(
        AdminActionLog(
            admin_name=current_user.full_name,
            action_type=log_action,
            description=restored,
            subject_worker_id=worker.id,
        )
    )
    worker_journal.record(
        db,
        worker_id=worker.id,
        actor_name=current_user.full_name,
        action_type=journal_action,
        details=restored,
    )
    await db.commit()
    # The screen branches on these three, never on the sentence: a toast that
    # parsed the wording would break the first time somebody rephrased it.
    return {
        "full_name": name,
        "unique_code": code,
        "restored_to": "internship" if was_failed and is_trial_post else "staff",
        "post_label": post,
        "is_trial_post": is_trial_post,
    }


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
    if row is None or is_unknown_to(current_user, row[0]):
        raise HTTPException(status_code=404, detail="Співробітника не знайдено")

    worker, archived_by = row
    # The ladder first: the refusal below names a person who is not archived.
    assert_can_manage(current_user, worker)
    if worker.archived_at is None:
        raise HTTPException(status_code=404, detail=STALE_ROW.format(name=worker.full_name))

    versions = await photo_versions(db, [worker.id])
    # How a person is employed is the office's (`EXPORT_SALARY`), as on the
    # leaderboard and «До заповнення»: the rank ladder alone showed it to every
    # foreman who can open the archive (M2-21a, F14). Absent, not null: null is
    # a card with nothing filled in.
    office = (
        {
            "employment_kind": worker.employment_kind,
            "employed_since": worker.employed_since.isoformat() if worker.employed_since else None,
        }
        if Permission.EXPORT_SALARY in permissions_for(current_user)
        else {}
    )
    return {
        "id": worker.id,
        "unique_code": worker.unique_code,
        "full_name": worker.full_name,
        "specialization": worker.specialization or "",
        "system_role": worker.system_role,
        "phone": worker.phone,
        "email": worker.email,
        "photo_version": versions.get(worker.id),
        **office,
        "archived_at": worker.archived_at.isoformat(),
        "archived_by": archived_by or "",
        # Beside the stamp it qualifies, never instead of it: the screen reads
        # the pair through `lib/workerStatus.ts`, which is the same rule
        # `core/worker_status.py` holds here («К-N16»).
        "archive_reason": worker.archive_reason,
    }


async def _archived_rows(
    db: AsyncSession, viewer: Worker | None, *, reason_is_failed: bool
) -> list[dict]:
    """Both archive-shaped lists, from one predicate and one row shape.

    «К-N16b», owner 12.09.2026: a failed trainee is a category of its own
    everywhere, so «Архів» never lists one and the new tab lists nothing else.
    Two queries written side by side would be two places for the future-hire
    rule to be forgotten in, and the day one of them was, a person would be in
    both lists or in neither. `IS DISTINCT FROM` rather than `<>`, so everybody
    archived before the column existed — reason NULL — stays in «Архів», where
    the plant has always found them.

    «Ж-15c»: hidden people are absent for a reader below the stealth gate, and
    no reader at all is below it.
    """
    author = aliased(Worker)
    reason = (
        Worker.archive_reason == INTERNSHIP_FAILED
        if reason_is_failed
        else Worker.archive_reason.is_distinct_from(INTERNSHIP_FAILED)
    )
    res = await db.execute(
        select(Worker, author.full_name)
        .outerjoin(author, Worker.archived_by_id == author.id)
        # `not_(not_yet_started())`: a hire entered for next Monday is archived
        # by exactly the same two columns as somebody who left, and neither
        # list is about them. They stay in «Штат», badged with their date, and
        # the 00:05 job takes them out of the archive that morning.
        .where(Worker.archived_at.isnot(None), not_(not_yet_started()), reason)
        .order_by(desc(Worker.archived_at))
    )
    mask = await stealth_mask(db, viewer)
    rows = [row for row in res.all() if not mask.hides(row[0].id)]
    # The «Прохід» line for people who left (the «ХК-3» review): whether their
    # door was taken, is still waiting for a way, or has none. One query for
    # the listed ids, as the roster's.
    doors = await hik_card.doors(db, [w.id for w, _ in rows])
    return [
        {
            "id": w.id,
            "unique_code": w.unique_code,
            "full_name": w.full_name,
            "specialization": w.specialization or "",
            "system_role": w.system_role,
            "archived_at": w.archived_at.isoformat() if w.archived_at else None,
            "archived_by": archived_by or "",
            # Kept on the row although each list now holds one reason: the
            # badge is derived from the pair by one rule («К-N16»), and a row
            # that carried only a date would make the screen guess.
            "archive_reason": w.archive_reason,
            "door": doors.get(w.id),
        }
        for w, archived_by in rows
    ]


async def list_archived_workers(db: AsyncSession, viewer: Worker | None = None) -> list[dict]:
    """Everyone the plant has parted with, newest first.

    Failed trainees are not here — they have their own list below, their own
    tab and their own count, and the word «архів» is not written about them.

    The author is resolved here rather than shipped as an id: unlike the
    stealth card, this list is not rendered next to the roster it could look
    the name up in — archived people are exactly the ones the roster omits.
    """
    return await _archived_rows(db, viewer, reason_is_failed=False)


async def list_failed_trainees(db: AsyncSession, viewer: Worker | None = None) -> list[dict]:
    """Everyone whose trial period ended badly, newest first.

    The same row shape as «Архів» because the panel that draws it is the same
    panel minus the filters — but a separate list, a separate count and a
    separate tab, which is what the owner asked for on 12.09.2026: these people
    are not «в архіві», they did not pass a trial, and the two are read by
    different people for different reasons.
    """
    return await _archived_rows(db, viewer, reason_is_failed=True)
