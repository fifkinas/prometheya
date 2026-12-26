"""Trial periods that have run their course, and the one question they raise.

The plant hires people onto trainee posts and, until 27.08.2026, took them off
one by name and by memory. Nobody's job was to notice, so the noticing happened
when payroll did — a trainee is paid the low rate, and the post is what prices
the day (H-2). «Стажер зварник» is the clearest case: after five days there is
nothing left to decide, and the plant went on paying trainee money because no
screen ever said so.

Four parts, in the order they run:

- `open_promotions` — the nightly pass. Counts the qualifying days
  (`core/trainee_policy.py` holds the rule), opens a row per person whose trial
  is over, and tells the foremen over Telegram. It never answers for anybody:
  until 03.09.2026 a single-choice trial was applied automatically, and the
  owner ended that — «день 6 всегда спрашивает». A machine may notice that
  five days have passed; only a person says what somebody now is.
- `list_open_promotions` — what the tablet asks for. Every open row, to every
  foreman: whoever answers first answers for all of them.
- `resolve_promotion` — the answer. Changes the post through the same kind of
  journal line an ordinary post change writes, and stamps the row closed.
- `note_post_change` — the other direction. When a dossier save moves somebody
  onto or off the trainee post, this stamps `internship_started_on` /
  `internship_ended_on` on the card and closes any open question the move has
  already answered. Assigning a real post to a trainee from the dossier IS the
  force-complete the owner asked for (B3) — no separate button, because the
  action already exists and this makes it mean what it plainly says.

Since D1 a promotion moves the rights along with the post: every post owns
its base bundle, and `apply_post_rights` resets the person to the new post's
base exactly as a dossier post change would. That cannot smuggle authority
through a tablet — `_choices_for` filters every offer through
`promotion_refusal`, which refuses any post whose base outranks «Працівник».
"""

from typing import Any

from sqlalchemy import Row, Select, delete, or_, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from core.errors import ConflictError, ForbiddenError, NotFoundError, ValidationError
from core.logger import logger
from core.permissions import Permission
from core.plural import plural
from core.post_groups import MANAGEMENT_GROUP, NON_FLOOR_GROUPS, POST_GROUP_LABELS, group_label
from core.role_registry import (
    FOREMAN_RANK,
    FULL_AUTHORITY_RANK,
    management_roles,
    role_rank,
)
from core.schemas import post_label
from core.security import permissions_for
from core.stealth import is_unknown_to, stealth_mask
from core.timeutils import now_kyiv, today_kyiv
from core.trainee_policy import promotion_refusal
from core.worker_status import INTERNSHIP_FAILED, INTERNSHIP_FAILED_LABEL
from database.config import AsyncSessionLocal
from database.models import (
    AdminActionLog,
    Specialization,
    TraineePromotion,
    Worker,
)
from services import worker_journal
from services.admin_archive import archive as archive_worker
from services.admin_authority import (
    assert_can_manage,
    has_supervisor_authority,
    holds_office_key,
    is_plain_bundle,
    refresh_post_facts,
)
from services.admin_rights import apply_post_rights
from services.notification_prefs import filter_chats
from services.role_service import workers_with_permission
from services.self_attendance import follow_post_default
from services.telegram_service import escape_html, notify_chats
from services.trainee_stage import OUTCOME_EXTENDED, finished_stages_query, trial_progress
from services.ws_manager import manager

# The two ways a trial period ends, as `ck_trainee_promotions_outcome` spells
# them. Until «К-N16» there was only one: a foreman who had watched somebody
# fail had no answer to give the tablet, so the question stayed open forever
# and the person stayed on the trainee rate.
OUTCOME_PROMOTED = "promoted"
OUTCOME_FAILED = "failed"
# The third, since «Э-2» (owner, 17.10.2026): «Продовжити стажування» closes
# the question and opens a counted extension. `OUTCOME_EXTENDED` itself lives
# in `services/trainee_stage.py`, which reads it to find the next stage's length.

# «на скільки робочих днів» on both screens -- the plan's 1…30; the column
# allows 60 (`ck_trainee_promotions_extended_days`) so a later widening of the
# form is not a migration.
EXTENSION_MIN_DAYS = 1
EXTENSION_MAX_DAYS = 30
# «причина» on the extension and on the early end -- the column's width.
REASON_MAX_LENGTH = 120

EXTENSION_TABLET_REFUSAL = (
    "Відмова: продовжити стажування на планшеті може груп лідер або керівник зміни. "
    "У панелі керування - той, хто реєструє працівників."
)

# «Р-17», owner 20.09.2026: the end of a trial belongs to «Груп лідер»
# (rank 4) and «Керівник зміни» (rank 5) — one step above the foreman, who
# answered it from 12.09.2026 until then.
TRIAL_ANSWER_RANK = FOREMAN_RANK + 1

TRIAL_ENDING_REFUSAL = (
    "Відмова: позначити «Не пройшов стажування» може груп лідер або вище. "
    "Питання вже чекає на груп лідера й керівника зміни."
)


def may_end_a_trial(actor: Worker) -> bool:
    """Whether this person may answer that a trial period was not passed.

    The owner, 12.09.2026: «бригадир и выше» — a senior may not. Moved one
    step up on 20.09.2026 («Р-17»), in one sentence:
    «не старшие, не директор и не программист — только груп лидер и керівник зміни».
    That sentence is two rules, and this function is the second of them —
    who MAY answer. Who is ASKED is `asked_about_trials` below. The top of the
    ladder keeps this one:
    the director is excused from the question, not refused it, and may still
    close a trial by hand from «Люди → Стажування».

    What this guards is not a status word: the card is archived, every
    session is revoked and the account stops signing in, so it is the one
    answer on the tablet that pressing the other one cannot undo.

    It lives in the service rather than on either route so that the tablet's
    door (SUBMIT_REPORTS, which a senior holds) and the office's door
    (REGISTER_WORKERS) cannot come to disagree about who may act, and
    `/foreman/check-session` ships the same answer to the screen so the button
    is never drawn for somebody the server would refuse.

    Two alternatives were weighed, and are named here rather than forgotten:
    `return True` — the rank ladder in `assert_can_manage` alone, which is
    what let a senior end a trainee's employment until today; and
    `Permission.ARCHIVE_WORKERS in permissions_for(actor)` — a right instead
    of a rank, refused because that right is about the archive and the owner
    asked that this ending never be called archiving.
    """
    return role_rank(actor.system_role) >= TRIAL_ANSWER_RANK


def asked_about_trials(actor: Worker) -> bool:
    """Whether the end of somebody's trial is put to this person unprompted.

    «Р-17», owner 20.09.2026: «Груп лідер» and «Керівник зміни» — on the
    tablet, in the control panel and by Telegram — and not a senior, a
    foreman, the director or the programmer. Read as the ranks between the
    foreman and full authority among people who stand at a tablet
    (SUBMIT_REPORTS): that last half is what keeps «HR-Менеджер», also rank
    4, off the list. She registers trainees from her own calendar and was
    never in front of the tablet's question.

    Everybody asked may answer (`may_end_a_trial`); the reverse is not true,
    and that gap is the director's.
    """
    rank = role_rank(actor.system_role)
    return (
        TRIAL_ANSWER_RANK <= rank < FULL_AUTHORITY_RANK
        and Permission.SUBMIT_REPORTS in permissions_for(actor)
    )


def _finished_trials_query() -> Select[Any]:
    """Whose trial period has ended, and on which day it ended.

    Since «Э-4» (17.10.2026) the count itself lives in `services/trainee_stage.py`,
    because three screens print «день N з M» off it and a second copy of the
    rule there would one day disagree with the night. What the night adds is
    only the ranking: the stage ends on its `required`-th counted day, not the
    latest one, and that day is `ended_on` -- somebody with twenty qualifying
    days on a five-day post finished their trial fifteen days ago, and a row
    written tonight has to say so, because that is how long the plant has been
    paying the low rate to somebody who stopped being a trainee.

    The conditions on a day are the ones that always held -- a trial post by
    `specializations.is_trainee`, the day worked IN that post (a NULL stamp
    falls back to the live post), at least the hour, DISTINCT dates, only days
    since the previous trial period -- and the length is the post's own
    `trainee_days` («Э-1») or, after «Продовжити стажування», the extension's
    `extended_days` («Э-2»).
    """
    return finished_stages_query()


async def finished_trials(db: AsyncSession) -> list[Row[Any]]:
    """Everyone whose trial period is over, whether or not a row exists yet."""
    return list((await db.execute(_finished_trials_query())).all())


# The bucket for posts nobody has filed under a group yet. They stay on
# offer — dropping them would narrow an internship's end behind the back of
# whoever set `trainee_next_posts` — but no group means no default post, so a
# post has to be picked inside this one.
UNGROUPED_LABEL = "Інші посади"


async def _choices_for(
    db: AsyncSession, trial_code: str, viewer: Worker | None = None
) -> list[dict[str, Any]]:
    """What this trial period may end in, as the tablet will offer it.

    The dictionary's `trainee_next_posts` narrows the list and never widens it:

    - **one post** — that one, offered alone. Still offered, not applied: the
      owner's rule since 03.09.2026 is that day six always asks.
    - **several** — exactly those, in dictionary order.
    - **NULL or empty** — every ordinary post.

    Everything then goes through the same `promotion_refusal` the request path
    uses, so a code that has since been retired, renamed or turned into a trial
    post of its own drops out of the list instead of reaching a screen. That is
    the whole answer to the array carrying no foreign key on its elements: the
    dictionary is read at the moment of asking, not at the moment of writing.

    Posts filed under «Керівництво» never reach the list («Р-20», 24.09.2026):
    the refusal above already keeps a post whose bundle hands out authority
    off it, and the group says the same thing one step earlier, for a
    management post a director cloned from «Працівник». Each row carries its
    group so the screen can ask for the group first.

    «Ж-13» (P-239): for a `viewer` without the key `assign_office_posts` the
    list holds plain posts only (`admin_authority.is_plain_bundle`), the ones
    `apply_post_rights` lets him give; a holder of the key, and the old
    callers that name no viewer, read it as before.
    """
    narrow = viewer is not None and not holds_office_key(viewer)
    if narrow:
        await refresh_post_facts(db)
    posts = list(
        (
            await db.execute(
                select(Specialization).order_by(Specialization.display_order, Specialization.id)
            )
        )
        .scalars()
        .all()
    )

    trial = next((p for p in posts if p.code == trial_code), None)
    named = set(trial.trainee_next_posts or []) if trial else set()
    # In the order the director drag-ordered the dictionary into, not the order
    # somebody typed into the array — the tablet lists posts one way everywhere.
    candidates = [p for p in posts if p.code in named] if named else posts

    return [
        {
            "code": p.code,
            "label": post_label(p.code),
            "group_code": p.group_code,
            "is_group_default": bool(p.is_group_default),
        }
        for p in candidates
        # «БХ-1»: «Інше» is the office, and no internship ends in it either.
        if p.group_code not in NON_FLOOR_GROUPS
        and not (narrow and not is_plain_bundle(p.default_role_code))
        and promotion_refusal(
            p.code,
            is_trainee_post=bool(p.is_trainee),
            is_retired=bool(p.is_retired),
            default_role_code=p.default_role_code,
        )
        is None
    ]


def _groups_of(choices: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The first step of the pick: the groups this offer holds, in the house order.

    Only groups with at least one post on offer — a group the foreman may pick
    and then find empty is a dead end on a screen nothing else can close.
    `default_code` is the group's «типова посада» when that post is itself on
    offer, else None: a default the narrowing took away cannot be the answer,
    and the screen then asks for a post inside the group.
    """
    present = {c["group_code"] for c in choices}
    groups: list[dict[str, Any]] = [
        {
            "code": code,
            "label": label,
            "default_code": next(
                (c["code"] for c in choices if c["group_code"] == code and c["is_group_default"]),
                None,
            ),
        }
        for code, label in POST_GROUP_LABELS.items()
        if code not in NON_FLOOR_GROUPS and code in present
    ]
    if None in present:
        groups.append({"code": None, "label": UNGROUPED_LABEL, "default_code": None})
    return groups


async def _apply_promotion(
    db: AsyncSession,
    promotion: TraineePromotion,
    chosen: str,
    *,
    actor: Worker,
    actor_name: str,
) -> None:
    """Move the person onto the new post and close the row. No commit.

    Only a person lands here since 03.09.2026 — the nightly job used to come
    through for single-choice trials, and the owner ended that (always ask).
    The signature keeps `actor` mandatory so the next automatic writer has to
    argue with this line first.

    The rights move with the post (D1): `apply_post_rights` repoints the
    bundle and wipes any personal deviations, in this same transaction. Its
    guards run against the foreman; the offers were already filtered through
    `promotion_refusal`, so a refusal here means the dictionary changed
    between the screen and the press — aborting is right.
    """
    worker = None
    if promotion.worker_id is not None:
        worker = (
            await db.execute(select(Worker).where(Worker.id == promotion.worker_id))
        ).scalar_one_or_none()
    if worker is None:
        # The card was deleted between the night and the morning. There is
        # nobody to promote, and the caller decides what to do with the row —
        # a question about a person who no longer exists blocks a tablet.
        raise NotFoundError("Картку працівника видалено - підвищувати нікого")

    old = worker.specialization or "Без посади"
    # Rights first, post second: the reset's guards decide the whole move,
    # and a refusal must leave the row untouched (see apply_post_rights).
    await apply_post_rights(
        db,
        worker,
        new_spec=chosen,
        old_spec_label=post_label(old),
        new_spec_label=post_label(chosen),
        actor=actor,
    )
    worker.specialization = chosen
    # «Ч-1»: `apply_post_rights` moves the bundle and nothing on the row, so the
    # self-mark switch follows the new post here — a trainee promoted to senior
    # solderer has his own row the next morning, without a hand on the card.
    self_mark_note = follow_post_default(worker, chosen)
    # The internship is over the day a person said so, not the day the fifth
    # qualifying shift fell — the gap between those two is real time the card
    # should not erase. The start is left alone: evidence stamped it (or
    # honestly did not), and a resolution is not evidence about beginnings.
    worker.internship_ended_on = today_kyiv()

    promotion.resolved_at = now_kyiv()
    promotion.resolved_by_id = actor.id
    promotion.resolved_by_name = actor_name
    promotion.chosen_spec = chosen
    # Since «К-N16» a closed row says HOW it closed, and this is the half that
    # ends in a post. The repair in d8f1a3c5e580 stamped every row resolved
    # before the column existed with this same value, for the same reason: a
    # trial that ended in a post is a trial somebody passed.
    promotion.outcome = OUTCOME_PROMOTED

    # The count agrees with the number since force-completing an internship
    # landed: the trial no longer always ends on its fifth qualifying day, so
    # «1 робочих днів» became reachable the moment somebody was promoted early.
    # Whole forms, because the number declines the adjective too.
    worked_days = plural(promotion.qualifying_days, "робочий день", "робочі дні", "робочих днів")
    promoted = (
        f"Стажування закінчено: '{worker.full_name}' - посада з "
        f"'{post_label(old)}' на '{post_label(chosen)}' "
        f"({promotion.qualifying_days} {worked_days}, "
        f"з {promotion.ended_on.strftime('%d.%m.%Y')})"
        + (f", {self_mark_note}" if self_mark_note else "")
    )
    db.add(
        AdminActionLog(
            admin_name=actor_name,
            action_type="Посади",
            description=promoted,
            subject_worker_id=worker.id,
        )
    )
    worker_journal.record(
        db,
        worker_id=worker.id,
        actor_name=actor_name,
        action_type="post",
        details=promoted,
    )


async def open_promotions() -> int:
    """The nightly pass. Returns how many rows it opened.

    Runs at 00:15, after the archive release and the «Працює з» stamp, and for
    the same reason those run at night: the answer changes with the calendar,
    and the sixth day should already be the sixth day when the first foreman
    unlocks a tablet.

    Re-raises after logging (invariant 22).
    """
    async with AsyncSessionLocal() as db:
        try:
            finished = await finished_trials(db)
            if not finished:
                return 0

            # ON CONFLICT DO NOTHING against the partial unique index rather
            # than select-then-insert (invariant 8). The index says «one OPEN
            # row per person», so a night this job runs twice — a restart, an
            # overlapping catch-up — cannot put the same question on a tablet
            # twice, and what comes back is the rows it really opened.
            opened = (
                await db.execute(
                    pg_insert(TraineePromotion)
                    .values(
                        [
                            {
                                "worker_id": row.worker_id,
                                "worker_name": row.full_name,
                                "spec_code": row.specialization,
                                "qualifying_days": row.required,
                                "ended_on": row.ended_on,
                            }
                            for row in finished
                        ]
                    )
                    .on_conflict_do_nothing(
                        index_elements=["worker_id"],
                        index_where=TraineePromotion.resolved_at.is_(None),
                    )
                    .returning(TraineePromotion.id)
                )
            ).scalars()
            new_ids = list(opened)
            if not new_ids:
                return 0

            # Every row opens as a question and stays one. The auto-apply that
            # used to live here — one possible post, so the job promoted the
            # person itself — was removed on the owner's decision (03.09.2026,
            # «день 6 всегда спрашивает»): even a trial with a single exit is
            # answered by whoever watched the person work, not by a scheduler.
            to_ask = list(
                (await db.execute(select(TraineePromotion).where(TraineePromotion.id.in_(new_ids))))
                .scalars()
                .all()
            )

            await db.commit()
            logger.info("[СТАЖУВАННЯ] Opened %d promotion(s), all awaiting an answer", len(new_ids))

            await _tell_the_foremen(db, to_ask)
            # «Р-17»: an open control panel counts the questions on «Люди».
            # A signal and not the rows — each panel refetches what it may read.
            await manager.notify_dashboard("trainees")
            return len(new_ids)
        except Exception:
            await db.rollback()
            logger.exception("[СТАЖУВАННЯ] Nightly promotion pass failed")
            raise


async def _tell_the_foremen(db: AsyncSession, to_ask: list[TraineePromotion]) -> None:
    """One message per night, to whoever the question is put to.

    Derived from the right, like every audience since the audit of
    26.08.2026 — whoever may submit a report stands in front of a tablet —
    and narrowed here to the people `asked_about_trials` names («Р-17», owner
    20.09.2026). Every foreman, senior and director used to be told about a
    question only two ranks now see.
    """
    if not to_ask:
        return
    chat_ids = await _trial_audience(db)
    if not chat_ids:
        return

    # Both halves are typed: the name by whoever entered the person, and the
    # post label by the director who invented the post — `post_label` resolves
    # the slug to `Specialization.label_uk`, which holds exactly what was typed.
    listed = "\n".join(
        f"• {escape_html(p.worker_name)} («{escape_html(post_label(p.spec_code))}»)" for p in to_ask
    )
    await notify_chats(
        chat_ids,
        "🎓 <b>ЗАКІНЧИЛОСЬ СТАЖУВАННЯ</b>\n\n"
        f"Треба обрати посаду - питання чекає на планшеті:\n{listed}\n\n"
        "Хто відповість першим, той відповість за всіх.",
    )


async def list_open_promotions(
    db: AsyncSession, viewer: Worker | None = None
) -> list[dict[str, Any]]:
    """Every unanswered question, oldest first — the tablet's blocking list.

    Not filtered to the asking foreman's own roster, and that is the point: a
    trainee is watched by whoever is on the floor, brigades swap, and a
    question only one tablet could answer would wait for that tablet. The first
    foreman to answer closes it for everybody, which is why the tablet's
    existing poll is enough to clear the modal on the others.

    «Ж-15c»: a hidden trainee's question is absent for a reader below the
    stealth gate, and `resolve_promotion` answers it as a question nobody asked.
    """
    mask = await stealth_mask(db, viewer)
    rows = list(
        (
            await db.execute(
                select(TraineePromotion)
                .outerjoin(Worker, Worker.id == TraineePromotion.worker_id)
                .where(
                    TraineePromotion.resolved_at.is_(None),
                    # Bug 2 of «К-N16»: somebody archived while their question
                    # was open went on blocking every tablet in the plant, and
                    # the question could not be answered — the resolve path
                    # promotes a person, and there was nobody left to promote.
                    # Archiving now closes the row itself, so this filter is
                    # the belt to that braces: rows archived before «К-N16»
                    # shipped are still out there, and they must not block a
                    # morning shift.
                    #
                    # A NULL `worker_id` deliberately still shows. That is a
                    # card deleted before the delete path learned to remove
                    # open rows, and the answer path knows what to do with it:
                    # it takes the row away and says «питання знято».
                    or_(TraineePromotion.worker_id.is_(None), Worker.archived_at.is_(None)),
                )
                .order_by(TraineePromotion.ended_on, TraineePromotion.id)
            )
        )
        .scalars()
        .all()
    )
    # «Э-2»: what «на скільки робочих днів» starts on -- the post's own length,
    # within the form's 1…30.
    post_days = dict(
        (
            await db.execute(
                select(Specialization.code, Specialization.trainee_days).where(
                    Specialization.code.in_({p.spec_code for p in rows})
                )
            )
        )
        .tuples()
        .all()
    )
    result: list[dict[str, Any]] = []
    for promotion in rows:
        if mask.hides(promotion.worker_id):
            continue
        choices = await _choices_for(db, promotion.spec_code, viewer)
        result.append(
            {
                "id": promotion.id,
                "worker_id": promotion.worker_id,
                "worker_name": promotion.worker_name,
                "spec_code": promotion.spec_code,
                "spec_label": post_label(promotion.spec_code),
                "qualifying_days": promotion.qualifying_days,
                "ended_on": promotion.ended_on.isoformat(),
                "choices": choices,
                "groups": _groups_of(choices),
                "extension_default_days": _extension_default(post_days.get(promotion.spec_code)),
            }
        )
    return result


async def _fail_promotion(
    db: AsyncSession, promotion: TraineePromotion, *, actor: Worker
) -> Worker:
    """«Не пройшов стажування»: the trial ends, and so does the job. No commit.

    The owner, 11.09.2026 (question 19, option (a)): a trial period that ended
    badly takes the person off the roster then and there, with the reason
    stored on them. The alternative was considered and refused: leaving the
    person active with a status on their card would mean the status is the only
    thing saying they have gone, while every tablet went on offering them to
    tomorrow's crew.

    What changed on 12.09.2026 («К-N16b», the owner's question 5): the storage
    is the same — `archived_at` with the reason beside it is what takes
    somebody off the attendance, off the tablets and out of the QR login — but
    the screen is not. These people have a tab, a count and a restore of their
    own, «Архів» never lists them, and the word «архів» is never written about
    them.

    The archive itself is `admin_archive.archive` rather than a second copy of
    it here. The payroll number staying reserved, the `token_version` bump, the
    session revoke and both journal lines are what archiving MEANS, and a path
    that reimplemented half of them would leave an account that still logs in.
    That call is also what closes THIS row — one open question per person, and
    the partial unique index says so — which is why nothing below stamps
    `resolved_at` a second time.
    """
    worker = None
    if promotion.worker_id is not None:
        worker = (
            await db.execute(select(Worker).where(Worker.id == promotion.worker_id))
        ).scalar_one_or_none()
    if worker is None:
        # The same shape as the promoted path: the caller takes an
        # unanswerable question off the tablets instead of leaving it there.
        raise NotFoundError("Картку працівника видалено - архівувати нікого")
    if worker.archived_at is not None:
        # Not the failed-trial ending, despite this being the path that writes
        # it, so the word below is allowed to stand: `archive` closes the open
        # question itself and the partial unique index allows one per person,
        # so by the time anybody carries `internship_failed` there is no open
        # row left to press. What reaches this line is a row left open before
        # «К-N16» taught archiving to close it — a dismissed leaver, about whom
        # «архів» is the true word.
        raise ConflictError(f"{worker.full_name} вже в архіві")

    # The three refusals `remove_worker` runs before the identical write, and
    # they belong here because this IS the identical write: `archive_worker`
    # below bumps `token_version`, revokes every device and shuts the person
    # out of the system. Until this block only the dossier door asked who the
    # actor was. This one is reached with SUBMIT_REPORTS — which «Старший»
    # holds, rank 1, deliberately not management — and the list of open
    # questions is plant-wide rather than the answering foreman's own roster,
    # so any open row was archivable by anybody who can mark attendance. The
    # promoted ending already runs this ladder inside `apply_post_rights`; two
    # endings of one question must not disagree about who may act.
    if worker.id == actor.id:
        raise ForbiddenError("Не можна архівувати самого себе")
    assert_can_manage(actor, worker)
    # Word for word the dossier's refusal, with the verb that door uses for
    # this mode: a foreman finding a manager on the list is refused in the
    # sentence he would read in «Люди».
    if worker.system_role in management_roles() and not has_supervisor_authority(actor):
        raise ForbiddenError(
            "Відмова: архівувати керівництво можуть лише керівник зміни, директор і програміст!"
        )
    # Fourth and last, and deliberately after the three above: those answer
    # about the person on the screen, this one answers about the actor. A
    # senior alone on a shift still sees the question and may still promote —
    # what he may no longer do is end somebody's employment («К-N16b», owner
    # 12.09.2026, question 5-b).
    if not may_end_a_trial(actor):
        raise ForbiddenError(TRIAL_ENDING_REFUSAL)

    # Stamped exactly as a promotion stamps it: the internship ended the day
    # somebody said so, not the day the fifth qualifying shift fell. The gap
    # between those two is real time and the card should not erase it.
    worker.internship_ended_on = today_kyiv()
    closed = await archive_worker(db, worker, actor=actor, reason=INTERNSHIP_FAILED)

    worked_days = plural(promotion.qualifying_days, "робочий день", "робочі дні", "робочих днів")
    failed = (
        f"Стажування не пройдено: '{worker.full_name}' (№{worker.unique_code}) - посада "
        f"'{post_label(promotion.spec_code)}' "
        f"({promotion.qualifying_days} {worked_days}, "
        f"з {promotion.ended_on.strftime('%d.%m.%Y')}). "
        f"Людину знято з явки та з планшетів, сеанси завершено, вхід закрито. "
        f"Табельний номер {worker.unique_code} закріплено за нею назавжди."
    )
    if closed:
        failed += " Питання про стажування знято з планшетів."
    # One line in each journal, and this is now the only writer of it
    # («К-N16b», owner 12.09.2026). `archive_worker` writes nothing at all for
    # this reason, so this sentence has to carry everything archiving did —
    # the person off the attendance and the tablets, the sessions ended, the
    # number reserved — and it carries it without the word «архів», which the
    # owner asked never be written about somebody who did not pass a trial.
    db.add(
        AdminActionLog(
            admin_name=actor.full_name,
            action_type="Посади",
            description=failed,
            subject_worker_id=worker.id,
        )
    )
    worker_journal.record(
        db,
        worker_id=worker.id,
        actor_name=actor.full_name,
        action_type="post",
        details=failed,
    )
    return worker


def _days_word(n: int) -> str:
    """«день» / «дні» / «днів» after a number -- «продовжено на 3 дні»."""
    return plural(n, "день", "дні", "днів")


def _extended_label(days: int) -> str:
    return f"продовжено на {days} {_days_word(days)}"


def _extension_default(post_days: int | None) -> int:
    """The post's own length, clamped into the form's 1…30 -- the field's starting value."""
    return min(max(int(post_days or 5), EXTENSION_MIN_DAYS), EXTENSION_MAX_DAYS)


def _clean_reason(reason: str | None) -> str:
    """The one line both «Продовжити» and «Завершити зараз» require; Ukrainian refusals."""
    text = " ".join((reason or "").split())
    if not text:
        raise ValidationError("Вкажіть причину - вона піде в журнал і в повідомлення")
    if len(text) > REASON_MAX_LENGTH:
        raise ValidationError(f"Причина - не довше {REASON_MAX_LENGTH} символів")
    return text


def _clean_extension(days: int | None, reason: str | None) -> tuple[int, str]:
    if days is None or not EXTENSION_MIN_DAYS <= days <= EXTENSION_MAX_DAYS:
        raise ValidationError(
            f"Продовжити можна на {EXTENSION_MIN_DAYS}-{EXTENSION_MAX_DAYS} робочих днів"
        )
    return days, _clean_reason(reason)


def may_extend_on_tablet(actor: Worker) -> bool:
    """Whether the TABLET's door may extend a trial («Э-2», decision 7).

    Exactly the people the tablet's question is put to and up --
    `may_end_a_trial`'s rank -- because the modal is the only place the tablet
    offers the answer. The office door is REGISTER_WORKERS and needs no rank:
    whoever answers the question in «Люди» today may extend it there.
    """
    return may_end_a_trial(actor)


async def _extend_promotion(
    db: AsyncSession,
    promotion: TraineePromotion,
    days: int,
    reason: str,
    *,
    actor: Worker,
) -> Worker:
    """«Продовжити стажування»: the question closes, the person stays a trainee. No commit.

    The row closes like the other two answers -- `resolved_at`,
    `resolved_by_id`, `resolved_by_name` -- with `outcome = 'extended'`, the
    number of days and the reason, and nothing about the person changes: the
    post, the rate and the internship dates stay. The next stage is counted by
    `services/trainee_stage.py` after this row's `ended_on` against
    `extended_days`, and when it is reached the night opens a new row -- the
    same question again, which may be extended again (owner, 17.10.2026: no
    limit; each extension is a row and a journal line).
    """
    worker = None
    if promotion.worker_id is not None:
        worker = (
            await db.execute(select(Worker).where(Worker.id == promotion.worker_id))
        ).scalar_one_or_none()
    if worker is None:
        raise NotFoundError("Картку працівника видалено - продовжувати нікому")
    if worker.archived_at is not None:
        raise ConflictError(f"{worker.full_name} вже не працює - продовжувати нічого")

    # The same three refusals `_fail_promotion` runs, on both doors (the «Э»
    # review): an extension keeps somebody on a trainee rate for N more days,
    # so it is no smaller a decision about the person than the other two
    # endings, and one question must not have answers that disagree about who
    # may give them. Without these a group leader extended his own stage.
    if worker.id == actor.id:
        raise ForbiddenError("Не можна продовжити стажування самому собі")
    assert_can_manage(actor, worker)
    if worker.system_role in management_roles() and not has_supervisor_authority(actor):
        raise ForbiddenError(
            "Відмова: продовжити стажування керівництву можуть лише керівник зміни, "
            "директор і програміст!"
        )

    promotion.resolved_at = now_kyiv()
    promotion.resolved_by_id = actor.id
    promotion.resolved_by_name = actor.full_name
    promotion.outcome = OUTCOME_EXTENDED
    promotion.extended_days = days
    promotion.extension_reason = reason

    line = f"Стажування {worker.full_name} продовжено на {days} {_days_word(days)}: {reason}"
    db.add(
        AdminActionLog(
            admin_name=actor.full_name,
            action_type="Посади",
            description=line,
            subject_worker_id=worker.id,
        )
    )
    worker_journal.record(
        db,
        worker_id=worker.id,
        actor_name=actor.full_name,
        action_type="post",
        details=line,
    )
    return worker


async def _trial_audience(db: AsyncSession) -> set:
    """The chats the end of a stage is told to -- the night's own audience («Р-17»)."""
    recipients = [
        person
        for person in await workers_with_permission(db, Permission.SUBMIT_REPORTS)
        if asked_about_trials(person)
    ]
    return await filter_chats(db, "trainee_prompt", recipients)


async def _tell_about_extension(
    db: AsyncSession, name: str, days: int, who: str, reason: str
) -> None:
    """One Telegram line to whoever the question is put to: who extended, by how much, why."""
    chat_ids = await _trial_audience(db)
    if not chat_ids:
        return
    await notify_chats(
        chat_ids,
        f"Стажування {escape_html(name)} продовжено на {days} {_days_word(days)} "
        f"({escape_html(who)}): {escape_html(reason)}",
    )


async def end_stage_now(
    db: AsyncSession, worker_id: int, reason: str | None, actor: Worker
) -> dict[str, Any]:
    """«Завершити стажування зараз» («Э-3»): the question opens today, by hand.

    Office only (REGISTER_WORKERS -- the owner's «в крайних случаях, если HR»):
    a row with `ended_on` = today and the marked days so far -- zero is allowed,
    and the screens say «жодного відміченого дня» -- journaled with its reason,
    told by Telegram and signalled to the tablets exactly as the night's are.
    Refused while a question is already open: there is one to answer.
    """
    clean = _clean_reason(reason)
    worker = (await db.execute(select(Worker).where(Worker.id == worker_id))).scalar_one_or_none()
    if worker is None or is_unknown_to(actor, worker):
        raise NotFoundError("Працівника не знайдено")
    # The ladder first: every refusal below it names the person.
    assert_can_manage(actor, worker)
    if worker.archived_at is not None:
        raise ConflictError(f"{worker.full_name} вже не працює - завершувати нічого")
    progress = await trial_progress(db, worker.id)
    if progress is None:
        raise ConflictError(f"{worker.full_name} не на стажерській посаді - завершувати нічого")
    if progress.waiting:
        raise ConflictError(
            f"Стажування {worker.full_name} вже закінчилось і чекає на рішення - "
            "оберіть відповідь у списку «Стажування закінчилось»"
        )

    # ON CONFLICT against the one-open-row index (invariant 8): the night or a
    # second office tab opening the same question a moment earlier is a 409,
    # not a second row.
    opened = (
        await db.execute(
            pg_insert(TraineePromotion)
            .values(
                worker_id=worker.id,
                worker_name=worker.full_name,
                spec_code=worker.specialization,
                qualifying_days=progress.days,
                ended_on=today_kyiv(),
            )
            .on_conflict_do_nothing(
                index_elements=["worker_id"],
                index_where=TraineePromotion.resolved_at.is_(None),
            )
            .returning(TraineePromotion.id)
        )
    ).scalar_one_or_none()
    if opened is None:
        await db.rollback()
        raise ConflictError(
            f"Стажування {worker.full_name} вже чекає на рішення - оновіть сторінку"
        )

    line = f"Стажування {worker.full_name} завершено достроково ({actor.full_name}): {clean}"
    db.add(
        AdminActionLog(
            admin_name=actor.full_name,
            action_type="Посади",
            description=line,
            subject_worker_id=worker.id,
        )
    )
    worker_journal.record(
        db,
        worker_id=worker.id,
        actor_name=actor.full_name,
        action_type="post",
        details=line,
    )
    await db.commit()
    logger.info(
        "[СТАЖУВАННЯ] %s ended %s's stage early after %d day(s)",
        actor.full_name,
        worker.full_name,
        progress.days,
    )

    row = (
        await db.execute(select(TraineePromotion).where(TraineePromotion.id == opened))
    ).scalar_one()
    await _tell_the_foremen(db, [row])
    await manager.notify_dashboard("trainees")
    return {
        "status": "success",
        "promotion_id": opened,
        "worker_name": worker.full_name,
        "qualifying_days": progress.days,
    }


async def resolve_promotion(
    db: AsyncSession,
    promotion_id: int,
    chosen_spec: str | None,
    actor: Worker,
    *,
    outcome: str = OUTCOME_PROMOTED,
    chosen_group: str | None = None,
    extended_days: int | None = None,
    extension_reason: str | None = None,
) -> dict[str, Any]:
    """A foreman's answer: this trainee is now that — or did not pass — or needs longer.

    The third ending since «Э-2»: `extended` closes the row with the number of
    days and the reason, and the person stays a trainee (`_extend_promotion`).

    Two endings since «К-N16», and the second one is why the column exists: a
    foreman who had watched somebody fail had nothing to press, so the question
    stayed open on every tablet and the plant went on paying the trainee rate.
    `promoted` takes a post and changes it; `failed` takes none and archives
    the person with `internship_failed` on them.

    Since «Р-20» (24.09.2026) the screen asks for the group first and the post
    second, and the post may be left empty: `chosen_group` alone ends the trial
    on that group's «типова посада». A post with a group must be one of that
    group's. A post alone is still accepted — a tablet that has not reloaded
    since the deploy sends exactly that, and the offer check below holds it to
    the same list.
    """
    promotion = (
        await db.execute(
            select(TraineePromotion).where(TraineePromotion.id == promotion_id).with_for_update()
        )
    ).scalar_one_or_none()
    mask = await stealth_mask(db, actor)
    if promotion is None or mask.hides(promotion.worker_id):
        raise NotFoundError("Запис про стажування не знайдено")
    # Locked above, so the second of two foremen pressing at the same moment
    # waits here and then reads the first one's answer instead of both writing.
    if promotion.resolved_at is not None:
        # A row closed as failed carries no post, so the sentence names the
        # ending instead of printing «» where a post would have been.
        if promotion.outcome == OUTCOME_FAILED:
            already = INTERNSHIP_FAILED_LABEL
        elif promotion.outcome == OUTCOME_EXTENDED:
            already = _extended_label(promotion.extended_days or 0)
        else:
            already = post_label(promotion.chosen_spec or "")
        first = mask.author(promotion.resolved_by_name, promotion.resolved_by_id)
        raise ConflictError(f"Це вже вирішив(ла) {first}: «{already}»")

    if outcome == OUTCOME_EXTENDED:
        days, reason = _clean_extension(extended_days, extension_reason)
        try:
            worker = await _extend_promotion(db, promotion, days, reason, actor=actor)
            await db.commit()
        except NotFoundError:
            # The same shape as the other two endings: an unanswerable question
            # must not block a tablet forever.
            await db.rollback()
            await db.execute(delete(TraineePromotion).where(TraineePromotion.id == promotion_id))
            await db.commit()
            raise NotFoundError("Картку працівника видалено - питання знято") from None
        except Exception:
            await db.rollback()
            raise

        logger.info(
            "[СТАЖУВАННЯ] %s extended %s by %d day(s)",
            actor.full_name,
            promotion.worker_name,
            days,
        )
        await _tell_about_extension(db, worker.full_name, days, actor.full_name, reason)
        await manager.notify_dashboard("trainees")
        return {
            "status": "success",
            "worker_name": promotion.worker_name,
            "outcome": OUTCOME_EXTENDED,
            "chosen_spec": None,
            "chosen_label": _extended_label(days),
            "extended_days": days,
        }

    if outcome == OUTCOME_FAILED:
        try:
            await _fail_promotion(db, promotion, actor=actor)
            await db.commit()
        except NotFoundError:
            # The card was deleted while the question sat open. An
            # unanswerable question must not block a tablet forever — the row
            # goes, and the refusal says why.
            await db.rollback()
            await db.execute(delete(TraineePromotion).where(TraineePromotion.id == promotion_id))
            await db.commit()
            raise NotFoundError("Картку працівника видалено - питання знято") from None
        except Exception:
            await db.rollback()
            raise

        logger.info(
            "[СТАЖУВАННЯ] %s failed %s - archived",
            actor.full_name,
            promotion.worker_name,
        )
        return {
            "status": "success",
            "worker_name": promotion.worker_name,
            "outcome": OUTCOME_FAILED,
            "chosen_spec": None,
            "chosen_label": INTERNSHIP_FAILED_LABEL,
        }

    choices = await _choices_for(db, promotion.spec_code, actor)
    if chosen_group is not None:
        if chosen_group not in POST_GROUP_LABELS:
            raise ValidationError(f"Невідома група посади: {chosen_group}")
        in_group = [c for c in choices if c["group_code"] == chosen_group]
        if not in_group:
            # Management lands here too: its posts are never on offer.
            raise ValidationError(
                f"У групі «{group_label(chosen_group)}» немає посади для цього "
                "стажування - оберіть іншу групу"
            )
        if not chosen_spec:
            chosen_spec = next((c["code"] for c in in_group if c["is_group_default"]), None)
            if chosen_spec is None:
                raise ValidationError(
                    f"У групі «{group_label(chosen_group)}» немає типової посади - "
                    "оберіть посаду зі списку"
                )
        elif chosen_spec in {c["code"] for c in choices} and chosen_spec not in {
            c["code"] for c in in_group
        }:
            raise ValidationError(
                f"Посада «{post_label(chosen_spec)}» не з групи "
                f"«{group_label(chosen_group)}» - оберіть посаду цієї групи"
            )

    if not chosen_spec:
        # Only the failed ending may arrive without a post. Saying which of the
        # two is missing beats a 422 about a field the screen never showed.
        raise ValidationError("Оберіть групу посади або позначте, що стажування не пройдено")

    allowed = {c["code"] for c in choices}
    if chosen_spec not in allowed:
        # The list on the screen is the list that may be chosen. A code outside
        # it is either a stale tablet or a hand-made request, and the refusal
        # names the rule it broke rather than saying «невідома посада» to
        # somebody who picked a real one.
        spec = (
            await db.execute(select(Specialization).where(Specialization.code == chosen_spec))
        ).scalar_one_or_none()
        if spec is None:
            raise ValidationError("Невідома посада")
        if spec.group_code == MANAGEMENT_GROUP:
            raise ValidationError(
                "Посади керівництва не призначають на виході зі стажування - "
                "їх змінюють у картці працівника"
            )
        if spec.group_code in NON_FLOOR_GROUPS:
            raise ValidationError(
                f"Посади групи «{group_label(spec.group_code)}» не призначають на виході "
                "зі стажування - їх змінюють у картці працівника"
            )
        raise ValidationError(
            promotion_refusal(
                spec.code,
                is_trainee_post=bool(spec.is_trainee),
                is_retired=bool(spec.is_retired),
                default_role_code=spec.default_role_code,
            )
            or "Ця посада не входить до переліку для цього стажування"
        )

    try:
        await _apply_promotion(db, promotion, chosen_spec, actor=actor, actor_name=actor.full_name)
        await db.commit()
    except NotFoundError:
        # The card was deleted while the question sat open (the delete path
        # now removes open rows itself, but rows orphaned before it shipped
        # are still out there). An unanswerable question must not block a
        # tablet forever — the row goes, and the refusal says why.
        await db.rollback()
        await db.execute(delete(TraineePromotion).where(TraineePromotion.id == promotion_id))
        await db.commit()
        raise NotFoundError("Картку працівника видалено - питання знято") from None
    except Exception:
        await db.rollback()
        raise

    logger.info(
        "[СТАЖУВАННЯ] %s promoted %s to %s",
        actor.full_name,
        promotion.worker_name,
        chosen_spec,
    )
    return {
        "status": "success",
        "worker_name": promotion.worker_name,
        "outcome": OUTCOME_PROMOTED,
        "chosen_spec": chosen_spec,
        "chosen_label": post_label(chosen_spec),
    }


async def note_post_change(
    db: AsyncSession,
    worker: Worker,
    *,
    old_spec: str | None,
    new_spec: str | None,
    actor: Worker,
) -> str | None:
    """What a dossier post change means for the internship. No commit.

    Called by `update_worker_profile` inside its transaction, after the change
    passed every guard, and returns a Ukrainian fragment for the same journal
    line the change itself writes — one line in the journal per decision,
    however many columns it touched.

    Three moves matter, judged by `specializations.is_trainee` on both ends:

    - **onto the trainee post** — the internship starts today; a leftover end
      date from a previous internship is cleared, because the pair describes
      the current one.
    - **off it, onto a real post** — the internship ends today, and any open
      TraineePromotion is closed with this very post as the answer. This IS
      the force-complete the owner asked for (B3): the dossier action already
      says «ця людина тепер X», and a question left open after that would be
      asking the tablets something the plant has answered. No refusal rules
      run here beyond the dossier's own — the tablet's floor
      (`promotion_refusal`) exists to keep a TABLET from minting authority,
      and this path's authority was just checked by `apply_post_rights`.
    - **off it, onto no post at all** — the internship still ends, and an open
      question is deleted rather than resolved: there is no post to answer
      with, and a row cannot close without one (ck_trainee_promotions_resolved).

    The one exception: a future hire (starts_on ahead) taken off the trainee
    post before their first day never had an internship — the pair is cleared,
    not closed, because an end date before the start date is nonsense and a
    backdated start would be an invented fact.

    The counter itself is attendance-derived (`_finished_trials_query`), so
    nothing here — and no post edit anywhere — can reset somebody's qualifying
    days (B2). The five days belong to the person.
    """
    if old_spec == new_spec:
        return None

    trainee_flags = {
        row.code: bool(row.is_trainee)
        for row in (
            await db.execute(
                select(Specialization.code, Specialization.is_trainee).where(
                    Specialization.code.in_([c for c in (old_spec, new_spec) if c])
                )
            )
        ).all()
    }
    was_trainee = bool(old_spec) and trainee_flags.get(old_spec, False)
    now_trainee = bool(new_spec) and trainee_flags.get(new_spec, False)

    if now_trainee and not was_trainee:
        worker.internship_started_on = today_kyiv()
        worker.internship_ended_on = None
        return "початок стажування"

    if was_trainee and not now_trainee:
        today = today_kyiv()
        if worker.internship_started_on is not None and worker.internship_started_on > today:
            # Registered as a future hire onto the trainee post, moved off it
            # before day one: nothing began, so nothing ended.
            worker.internship_started_on = None
            worker.internship_ended_on = None
        else:
            worker.internship_ended_on = today

        # Locked like resolve_promotion locks it: a foreman answering on a
        # tablet and HR moving the post in the dossier at the same moment must
        # serialise, or both would write the close.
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
            return "стажування закінчено"
        if new_spec is not None:
            open_row.resolved_at = now_kyiv()
            open_row.resolved_by_id = actor.id
            open_row.resolved_by_name = actor.full_name
            open_row.chosen_spec = new_spec
            return "стажування закінчено, відкрите питання на планшетах закрито цим призначенням"
        await db.delete(open_row)
        return "стажування закінчено, питання з планшетів знято - посади не лишилось"

    return None
