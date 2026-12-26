"""What the plant looks like right now: who is on shift, who is on the floor.

The two panels the director watches during the day. Nothing here writes;
everything here is read again every couple of minutes by every management
screen, which is why the queries are shaped the way they are.
"""

from datetime import date, datetime
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from core.permissions import Permission
from core.schemas import post_label
from core.stealth import NO_MASK, StealthMask, mask_authors
from core.timesheet import (
    consolidate_attendance,
    locked_record,
    manual_records,
    records_disagree,
)
from core.timeutils import KYIV_TZ, now_kyiv, to_kyiv, today_kyiv
from database.models import (
    Attendance,
    Shift,
    Worker,
)
from services import merge_settings
from services.director_common import MANAGEMENT_SHIFT_LABEL, is_own_mark
from services.own_shift import _touched as decided_row
from services.production_service import ensure_settings
from services.role_service import permission_predicate
from services.spec_order import UNKNOWN_ORDER, name_sort_key, spec_priority_map


async def get_live_shifts_status(
    db: AsyncSession, target_date: date | None = None, mask: StealthMask = NO_MASK
):
    # None means today — what the panel's default view asks (and the /tv
    # screen did until it was retired, 11.11.2026, «Р-27b»).
    # The panel can now also ask about any past day (owner, 03.09.2026):
    # «хто здав зміну і коли» has to follow the date picker, not the wall clock.
    if target_date is None:
        target_date = today_kyiv()

    # Who belongs on this board: whoever may SUBMIT a shift, by capability
    # rather than by a list of bundle codes. The old hand-written
    # `system_role IN ('sub_admin', 'super_admin')` predates posts-as-data:
    # once post assignment started repointing system_role to `post_{id}`
    # bundles, a senior welder with tablet rights stopped matching and fell
    # off the board while her shifts kept landing (the Ulinets bug,
    # 03.09.2026). permission_predicate is the same overlay-aware SQL the
    # Telegram audiences use.
    #
    # It is the whole test now. A second arm used to sit beside it, matching
    # the job titles «director» and «shift_supervisor» in the post column,
    # because those two codes predated «Довідник посад» and their holders
    # belonged on this board with no bundle saying so. «Ж-1b» (05.09.2026) made
    # both real dictionary rows, and since D1 a post always hands out a bundle
    # — so the right the person actually holds now answers the question that
    # the post string was standing in for.
    #
    # is_hidden.isnot(True) rather than == False: in SQL `NULL = false` yields NULL,
    # so rows with is_hidden unset (the column is in no migration, and old rows leave
    # it empty) silently dropped out of the foreman list.
    res_admins = await db.execute(
        select(Worker).where(
            permission_predicate(Permission.SUBMIT_REPORTS),
            # Stealth level 2 is the single carve-out from is_hidden: hidden
            # everywhere else, but still on THIS board. `.is_(True)` on the new
            # flag is deliberate — only an explicit True un-hides. The board is
            # a list of people, so a reader `mask` hides them from still gets
            # no row («Ж-15c»): the carve-out is for whoever may know of them.
            or_(
                Worker.is_hidden.isnot(True),
                Worker.show_in_status_when_hidden.is_(True),
            ),
            # Stealth level 1: hidden from this board only, still present in
            # rosters and reports. Same NULL-safe idiom as is_hidden.
            Worker.is_hidden_from_status.isnot(True),
            # A foreman who no longer works here has no shift to be in the
            # middle of. Unlike the stealth flags, there is no carve-out: the
            # archive is a fact about employment, not a visibility setting.
            Worker.archived_at.is_(None),
        )
    )
    admins = [admin for admin in res_admins.scalars() if not mask.hides(admin.id)]

    res_shifts = await db.execute(select(Shift).where(Shift.date == target_date))
    shifts = res_shifts.scalars().all()
    shift_map = {s.foreman_id: s for s in shifts}

    result: list[dict[str, Any]] = []
    for admin in admins:
        s = shift_map.get(admin.id)
        status = s.status if s else "not_started"
        time_str = "-"
        activity_str = "-"

        if s and s.submitted_at:
            local_time = to_kyiv(s.submitted_at)
            time_str = local_time.strftime("%H:%M")
        # The autosave stamp: lets the panel say «Бригадир в процесі» with the
        # time of the last tablet edit, instead of just «Відкрито».
        if s and s.last_activity_at:
            activity_str = to_kyiv(s.last_activity_at).strftime("%H:%M")

        result.append(
            {
                "foreman_id": admin.id,
                "foreman_name": admin.full_name,
                "shift_id": s.id if s else None,
                "status": status,
                "submitted_at": time_str,
                "last_activity": activity_str,
            }
        )

    # name_sort_key, not the bare string: Python orders Cyrillic by code point,
    # which put «Іваненко» after «Яременко» — same fix the attendance board got.
    result.sort(key=lambda x: name_sort_key(x["foreman_name"]))
    return result


# The names a mark carries beside the person it is about («Ж-15b»).
MARK_AUTHOR_KEYS = frozenset({"foreman", "corrected_by_name", "locked_by_name"})


def board_as_read(rows: list[dict[str, Any]], mask: StealthMask) -> list[dict[str, Any]]:
    """The attendance board as one reader may read it («Ж-15b»).

    Below the stealth gate a hidden person has no row and a hidden author of
    a visible person's mark reads «приховано», by the rule the dossier's
    history follows. The reader's own row and own name stay (`stealth_mask`
    never masks a reader from himself). The route asks this; the callers that
    only count the board, and the partner's floor with its own mask, read it
    whole.
    """
    kept = [row for row in rows if not mask.hides(row["worker_id"])]
    for row in kept:
        for mark in row["marks"]:
            if mask.hides(mark["locked_by_id"]):
                mark["locked_by_id"] = None
    return [mask_authors(row, mask, MARK_AUTHOR_KEYS) for row in kept]


async def get_live_attendance_board(
    db: AsyncSession, target_date: date, include_drafts: bool = False
):
    """The management board for one day. Submitted statements only, by default.

    Drafts used to be included unconditionally, so the board showed a foreman's
    marks as he typed them, badged «Попередньо». The owner reversed that: a
    draft belongs to the foreman until he presses «Зберегти зміну», and until
    then management has no business reading it - the numbers moved under the
    director's eyes and the submit button decided nothing. Do not restore the
    old default; `include_drafts` is how someone asks for the draft on purpose,
    and the UI exposes it as «Показати чернетки».

    **Even then, a draft's row nobody touched is not a mark** («ДФ-6», plan
    P-200, D1). A draft is born full: every person of the roster «був», 9
    hours, with no author. Read as a mark, that prefill stood as a «був»
    beside every absence of the submitted statements: on 11.12.2026 the owner
    turned «Показати чернетки» on and «Відсутні» read 0 while the submitted
    statements held ten absences, because three accounts that lead no crew had
    each opened a draft holding the whole plant as present, and each of those
    people read «Бригадири не згодні» besides. So a draft's row counts only
    when somebody decided it, by the repo's one test for that,
    `own_shift._touched()` (imported here as `decided_row`): the prefill is the
    row that is present, 9 hours, 0 minutes, with no reason, no note, no
    author, no lock and no automatic self-mark, of a person who still exists.
    The foreman's save stamps every row of his statement («Х-10»),
    «Перезаписати явку» stamps and locks the row it writes, and any other
    value is somebody's answer, stamped or not. The board is the one place
    «На зміні», «Відсутні», the roster's filter, the disagreement,
    «У звіт піде» and the person's card all read, so they agree with the
    panel's own hand-in prune. A person whose only rows are prefills is not on the board
    that day, and a day of drafts that hold nothing else reads empty, as it
    does without the drafts. Without the drafts nothing changes.

    The same split already governs the day merge (admin_service._day_shifts)
    and the salary report - both read `closed`/`exported` only.

    Note what falls out with the drafts: a director override on a draft row
    used to lose a race against the foreman's very next autosave PUT. By
    default that row is no longer visible to override in the first place.
    """
    statuses = ["draft", "closed", "exported"] if include_drafts else ["closed", "exported"]
    res_shifts = await db.execute(
        select(Shift).where(Shift.date == target_date, Shift.status.in_(statuses))
    )
    day_shifts = res_shifts.scalars().all()
    if not day_shifts:
        return True, []

    shift_ids = [s.id for s in day_shifts]
    shift_map = {s.id: s for s in day_shifts}
    draft_ids = [s.id for s in day_shifts if s.status == "draft"]

    res_foremen = await db.execute(select(Worker.id, Worker.full_name))
    foremen_dict = {f.id: f.full_name for f in res_foremen.all()}

    # «ДФ-6»: a draft's row nobody decided is the panel's prefill and stays
    # out (the docstring's second paragraph). Added only when the day holds a
    # draft, so the board without the drafts runs the query it always ran.
    decided_only = [or_(Attendance.shift_id.notin_(draft_ids), decided_row())] if draft_ids else []

    res_att = await db.execute(
        select(Attendance, Worker)
        # Deliberately an INNER join, unlike the exports: worker_id goes
        # SET NULL on deletion (D-3), and the live board keys its cards by a
        # numeric worker_id the frontend contract requires. A just-deleted
        # worker has nothing actionable on a LIVE board; their hours still
        # reach payroll through the export's outer join.
        .join(Worker, Attendance.worker_id == Worker.id)
        .where(
            Attendance.shift_id.in_(shift_ids),
            # And the same for somebody archived after the morning marks
            # («Р-8», owner 20.09.2026). His card was a tile on the conflict
            # board that opened an archived dossier — a disagreement nobody
            # could act on, about a person who no longer works here. The rule
            # matches the foremen filter above, word for word: the archive is
            # a fact about employment, not a visibility setting.
            #
            # **The hours of that morning are still exported and still paid.**
            # `had_left_before` excludes only `archived_at.date() < work_date`,
            # so a person marked at nine and archived at noon keeps that day's
            # rows in the day merge and in the workbook; from the next day they
            # are gone. This board is management's live view, not the record.
            Worker.archived_at.is_(None),
            *decided_only,
        )
    )
    attendances = res_att.all()
    # Drafts only, and not one row of them anybody decided: the drafts were
    # only opened, so the day reads as it does without them.
    if not attendances and len(draft_ids) == len(day_shifts):
        return True, []

    worker_data = {}
    now = now_kyiv()
    is_today = target_date == now.date()
    # Today's hours are capped by the time elapsed since the shift began, so a
    # nine-hour mark made at ten reads as one hour so far. The start is the
    # plant's setting on «Система» (`production_settings.shift_start`, 08:45
    # by the migration's default), read through the same `ensure_settings` the
    # idle watch and the seat notice use -- not a constant: a plant that moves
    # its start to 08:00 would otherwise see every present person at zero
    # hours until 08:45.
    settings = await ensure_settings(db)
    shift_start = datetime.combine(now.date(), settings.shift_start, tzinfo=KYIV_TZ)

    # Board order follows the director's drag-order of «Довідник посад».
    spec_priority = await spec_priority_map(db)

    for att, worker in attendances:
        shift = shift_map.get(att.shift_id)
        if not shift:
            continue

        if worker.id not in worker_data:
            spec_ua = post_label(worker.specialization) or "Різноробочий"
            worker_data[worker.id] = {
                # The id is what the dashboard keys its maps by — matching on
                # full_name collapsed two same-named workers into one card.
                "worker_id": worker.id,
                "worker_name": worker.full_name,
                "specialization": spec_ua,
                "marks": [],
                "has_conflict": False,
                "_priority": spec_priority.get(spec_ua, UNKNOWN_ORDER),
            }

        foreman_name = (
            MANAGEMENT_SHIFT_LABEL
            if shift.is_management
            else foremen_dict.get(shift.foreman_id, "Невідомий адміністратор")
        )
        # Ordering stamp for the marks: a closed statement carries submitted_at;
        # a draft falls back to its last autosave. Closed statements therefore
        # always outrank drafts only via the merge's pool rule, not this sort --
        # this is purely "which mark is freshest" for the board.
        stamp = shift.submitted_at or shift.last_activity_at
        submitted_timestamp = stamp.timestamp() if stamp else 0

        live_hours = att.hours
        live_minutes = getattr(att, "minutes", 0)

        if is_today and att.is_present:
            if now < shift_start:
                live_hours, live_minutes = 0, 0
            else:
                elapsed_seconds = (now - shift_start).total_seconds()
                elapsed_h = int(elapsed_seconds // 3600)
                if att.hours > elapsed_h or (att.hours == elapsed_h and live_minutes > 0):
                    live_hours = elapsed_h
                    live_minutes = 0

        worker_data[worker.id]["marks"].append(
            {
                "att_id": att.id,
                "foreman": foreman_name,
                "is_present": att.is_present,
                "hours": att.hours,
                "minutes": getattr(att, "minutes", 0),
                "live_hours": live_hours,
                "live_minutes": live_minutes,
                "absence_reason": getattr(att, "absence_reason", None),
                "comment": getattr(att, "comment", None),
                "submitted_at": submitted_timestamp,
                # When this person was decided about, as opposed to when the
                # statement holding them was handed in. The HR calendar reports
                # it as «Відмітив: Бражник С. · 09:14»; NULL for the rows that
                # predate the column, and the card then simply says who.
                "marked_at": to_kyiv(att.marked_at).isoformat() if att.marked_at else None,
                # A foreman's own auto row (written by his submit) -- shown with
                # an «Авто» badge, and outranked by manual marks in the merge.
                "is_auto": att.is_auto_self,
                # The mark sits in this person's OWN shift. Together with
                # is_auto that separates the two ways that happens: the submit
                # wrote it (auto), or they said so themselves in «Моя явка» --
                # badged «Сам про себе», because a day nobody else witnessed is
                # worth reading differently from one a foreman recorded.
                "is_self": shift.foreman_id == worker.id,
                # From a shift still in draft: the foreman has not submitted,
                # so the mark is a work in progress, badged «Попередньо».
                "is_preliminary": shift.status == "draft",
                # Set by «Перезаписати явку», which since «Х-8» (07.10.2026)
                # writes only where the person already is, else into the
                # actor's own shift. The dossier draws one line naming who
                # overwrote it, so the director can see the button took,
                # which is the whole complaint it was written to answer.
                "locked_at": to_kyiv(att.locked_at) if att.locked_at else None,
                # «Х-10»: the date's management correction, drawn as such with
                # its author (the row's `edited_by_id`) instead of a foreman.
                "is_management": shift.is_management,
                # «ДФ-3»: the person's own mark kept in the management shift --
                # the board prints «власна відмітка» for it (`markAuthor`).
                "is_own": is_own_mark(
                    is_management=shift.is_management,
                    worker_id=att.worker_id,
                    edited_by_id=att.edited_by_id,
                    locked_at=att.locked_at,
                ),
                "corrected_by_name": (
                    foremen_dict.get(att.edited_by_id)
                    if shift.is_management and att.edited_by_id
                    else None
                ),
                "locked_by_id": att.locked_by_id,
                "locked_by_name": (
                    foremen_dict.get(att.locked_by_id) if att.locked_by_id else None
                ),
            }
        )

    # The director's rule («Р-22»), read once for the board.
    rule = await merge_settings.load_rule(db)

    for w_info in worker_data.values():
        w_info["marks"].sort(key=lambda x: x["submitted_at"], reverse=True)
        # core.timesheet.records_disagree, not a fourth hand-rolled copy of the
        # same set-of-tuples comparison. This one had already drifted: it did
        # not know about the director's lock, so a day he had settled kept
        # showing «Бригадири не згодні» on his own board.
        w_info["has_conflict"] = records_disagree(w_info["marks"])
        # «Р-22». What the day settles to by that rule -- the figure the export
        # would pay if these marks stood. The dossier marks the variant that
        # matches it «У звіт піде» rather than describing the rule in words it
        # cannot check against the marks it draws.
        w_info["merged"] = consolidate_attendance(w_info["marks"], rule)
        # The badge and the read-only marks on the foreman's tablet both hang
        # off this one flag, so it is computed where the marks are.
        w_info["is_locked"] = locked_record(manual_records(w_info["marks"])) is not None

    # name_sort_key, not the bare name: Python compares strings by code point,
    # so «Іваненко» sorted below «Яременко» on the board the whole plant reads.
    sorted_data = sorted(
        worker_data.values(), key=lambda x: (x["_priority"], name_sort_key(x["worker_name"]))
    )
    for item in sorted_data:
        del item["_priority"]

    return False, sorted_data
