"""The roster every management screen draws, and the board on the wall.

Two counts of one person's day sit side by side here and they are not the same
question: `today_total` is labels PRINTED, `today_output` is work RECORDED.
They disagree all day by design — the label goes on before the battery is
built, the work is written up after it — and one number quietly meaning the
first while the plant read it as the second is what putting both here settled.
"""

from fastapi import HTTPException
from sqlalchemy import func
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select

from core.logger import logger
from core.role_registry import is_external_role, role_rank
from core.timeutils import start_of_day_kyiv, today_kyiv
from database.models import (
    PrintLog,
    Worker,
)
from services import hik_card, self_attendance, trainee_stage
from services.director_analytics import worker_output_totals
from services.employment_dates import on_the_books, on_the_staff
from services.photo_service import photo_versions
from services.role_service import (
    is_management_worker,
    runs_a_brigade,
)
from services.spec_order import spec_priority_map, spec_rank, worker_sort_key


async def get_public_leaderboard(db: AsyncSession) -> list[dict]:
    """
    A reduced leaderboard for the shop-floor screen (route /api/v1/public/leaderboard).

    The TV hangs in a public place, so we return only the name and today's counter --
    no payroll numbers and no hourly rates.

    This is the only reader of is_hidden_from_rating, and that is the whole
    point of the column: «поза рейтингом» is not a fourth stealth level but a
    separate axis. The person stays in every roster, timesheet and export --
    they are merely not on the board the entire shop can see from the floor.

    Two counts of the same day leave here, and they are meant to disagree
    (owner decision, 22.08.2026: «оба числа рядом»). `today_total` is labels
    PRINTED — the live figure, because the label is printed before the work.
    `today_output` is work RECORDED, which is what payroll is computed from and
    what arrives only when a foreman writes the shift up. The board draws both
    with their names on them; one number that quietly meant the first while
    everybody read it as the second is what this replaces.

    The order is still the printed figure. The shop watches this all day, and
    for most of the day the recorded column is honestly empty — ranking by it
    would leave the board looking broken until the evening.
    """
    today_start = start_of_day_kyiv()

    res = await db.execute(
        select(
            Worker.id,
            Worker.full_name,
            func.coalesce(func.sum(PrintLog.amount), 0).label("today_total"),
        )
        .outerjoin(
            PrintLog, (PrintLog.worker_id == Worker.id) & (PrintLog.timestamp >= today_start)
        )
        .where(
            Worker.is_hidden.isnot(True),
            Worker.is_hidden_from_rating.isnot(True),
            # Somebody who no longer works here cannot be on today's board.
            Worker.archived_at.is_(None),
            # Nor somebody who never did: the order partner («У-1»).
            on_the_staff(),
        )
        .group_by(Worker.id, Worker.full_name)
    )
    # The id is used to look the output up and then dropped: the row that leaves
    # this function carries a name and two counts and nothing else, which is the
    # rule for the one payload a screen in a public place can read.
    made = await worker_output_totals(db, today_kyiv())
    rows = [
        {
            "full_name": name,
            "today_total": int(total or 0),
            "today_output": made.get(wid, {}).get("good", 0),
        }
        for wid, name, total in res.all()
    ]
    rows.sort(key=lambda x: (-x["today_total"], x["full_name"]))
    return rows


async def get_leaderboard_data(
    db: AsyncSession, full_authority: bool = False, office: bool = False
):
    """The roster every management screen is built from.

    `full_authority` is not a display preference — it decides what leaves the
    server at all. Everyone holding VIEW_ALL_LOGS reads this route: «Директор»,
    «Програміст», «Керівник зміни», «Бригадир» and the HR manager alike. A
    field the screen does not draw is still a field in the browser, and the
    network tab is one keystroke away.

    One group travels only at full authority, and it is a group rather than a
    list so that the next field added joins the right side by itself: the four
    **stealth papers** — `stealth_reason`, `stealth_set_by_id`,
    `stealth_set_at`, `stealth_until`. The reason is free text somebody in
    management typed about a named employee and the author is who typed it, so
    this was every foreman reading management's private notes about their
    colleagues and about themselves (audit 26.08.2026, finding H-3). «Full
    authority» here is rank 5 and up since «Х-2» (07.10.2026): whoever may
    switch stealth on is whoever may read why it is on.

    The four **pay rates** used to travel beside them and no longer travel at
    all: no calculation read them and no screen edits them any more (M-6).

    The four stealth **flags** stay for everybody, and the split is deliberate:
    `is_hidden` is what the HR calendar filters on (`HRTab.tsx`), so removing
    it would put a deliberately hidden person back on her screen. A boolean
    saying somebody is hidden is not the same disclosure as the paperwork
    saying why, by whom and until when.

    `office` is the second such gate, added 27.08.2026 for the employment kind
    («офіційно» or «неофіційно»). It is not a stealth paper and not a rate, so it needed
    a line of its own, and the line the owner drew is the office against the
    shop floor: how the plant employs somebody is the plant's tax exposure, and
    a foreman marking his crew present has no part in it. `EXPORT_SALARY` is
    the right that already draws exactly that line — «Директор», «Програміст»
    and the HR manager hold it, «Бригадир» was deliberately excluded from it
    (audit 26.08.2026, M-4) and «Керівник зміни» was never given it — so this
    rides on it rather than inventing a second vocabulary for the same
    distinction. «Працює з» travels beside it: it is
    innocuous by itself, but it is only ever drawn next to the other one, and
    two gates for one card is how a screen ends up half-populated.

    Both are defaulted to `False` — the safe side. A caller that forgets the
    argument then ships less than it could, rather than more than it should.
    """
    try:
        # Archived people are gone from every roster this feeds: the director's
        # panel, the HR calendar, the mobile admin panel. They are NOT gone
        # from reports or payroll — those read work_logs with an outer join
        # (invariant 3), which is what keeps a March leaver on March's payslip.
        #
        # `on_the_books`, not a plain archive filter: since 27.08.2026 a hire
        # entered for a future date waits IN the archive, and dropping them
        # here would take them out of «Штат» the moment HR saved the form. The
        # screens that must not show them yet — the foremen's rosters, the HR
        # calendar — already filter by `starts_on` and did so before this.
        w_res = await db.execute(select(Worker).where(on_the_books()))
        workers = w_res.scalars().all()
        # Aware midnight in Kyiv: a naive value was compared against timestamptz as if it
        # were UTC, which shifted the leaderboard window by 2-3 hours.
        today_start = start_of_day_kyiv()

        logs_res = await db.execute(
            select(PrintLog.worker_id, func.sum(PrintLog.amount).label("total"))
            .where(PrintLog.timestamp >= today_start)
            .group_by(PrintLog.worker_id)
        )
        today_logs = logs_res.all()
        logs_dict = {row.worker_id: row.total for row in today_logs}

        # The other count of the same day. One extra query per roster refresh,
        # deliberately reusing the reports' merge rather than adding a third
        # way to sum work_logs (see worker_output_totals).
        made = await worker_output_totals(db, today_kyiv())

        # Roster sort rank shipped with each worker: the frontend used to keep
        # its own ROLE_PRIORITY copy, which drifted from the report order.
        spec_priority = await spec_priority_map(db)

        # «Посада → прізвище → id», before the dicts are built. This list was
        # ordered by full_name alone, with Python's code-point comparison — so
        # posts were ignored entirely and every «Іваненко» sorted below every
        # «Яременко». worker_sort_key reuses the map already fetched above.
        workers = sorted(workers, key=lambda w: worker_sort_key(spec_priority, w))

        # Which of them have a face, and which version of it. Versions only —
        # the images live in their own table precisely so this query, refetched
        # every two minutes on every management screen, does not carry them.
        photos = await photo_versions(db, [w.id for w in workers])
        # «Э-4»: «день N з M» for everybody on a trainee post, by the night's
        # own count (`services/trainee_stage.py`) — two queries for the whole
        # roster, and the card and the «Стажування» list read it from here.
        stages = await trainee_stage.progress_of(db)
        # The person card's «Прохід» line («ХК-3»): one query over `hik_persons`
        # for the whole roster. None -- no line -- for anybody without a row.
        doors = await hik_card.doors(db, [w.id for w in workers])

        leaderboard = [
            {
                "id": w.id,
                "unique_code": w.unique_code,
                "full_name": w.full_name,
                "specialization": w.specialization if w.specialization else "",
                "system_role": w.system_role,
                # The rank of that bundle, computed here because the client
                # cannot («Л-2d», fix 8). `SYSTEM_ROLE_RANK` in the browser has
                # a row for each of the seven builtins and none for a post
                # bundle — which is what every foreman and senior on the plant
                # wears — so every rank gate on a management screen read them as
                # a line worker and offered buttons the server then refused.
                # Free per row: the snapshot is already in memory.
                "role_rank": role_rank(w.system_role),
                # Whether this person runs a brigade — the issue-to list of
                # «Видача матеріалу» (owner decision 28, amended 14.09.2026)
                # and the only thing the client's deleted `FOREMAN_ROLES` set
                # was ever used for. Foremen and seniors receive solder, strip
                # and connectors for their people; shift leads and the director,
                # whose bundles carry the control panel, do not.
                #
                # Read off the BUNDLE, never `permissions_for(w)`: the panel
                # right is handed out per person (decision 26), and the plant's
                # one foreman carries exactly such a hand tick — through the
                # effective set she would drop off the list the day somebody
                # ticked a box that has nothing to do with the warehouse.
                "runs_a_brigade": runs_a_brigade(w.system_role),
                "is_hidden": getattr(w, "is_hidden", False),
                "is_hidden_from_status": getattr(w, "is_hidden_from_status", False),
                "show_in_status_when_hidden": getattr(w, "show_in_status_when_hidden", False),
                "is_hidden_from_rating": getattr(w, "is_hidden_from_rating", False),
                # HR «Люди» groups him last as «Зовнішні партнери» («У-1»): the
                # programmer has to find the card, and nobody else should
                # mistake it for staff.
                "is_external": is_external_role(w.system_role),
                "can_mark_self": getattr(w, "can_mark_self", False),
                # Whether that switch means anything for this person: the rank
                # floor and the named exclusion, from `self_attendance` itself
                # («Л-2d», fix 4). The dossier used to answer it by role name —
                # «not `worker` and not `hr`» — which reads every post bundle as
                # management, so a welder on his post's own bundle was offered a
                # switch that saves and then does nothing.
                "marks_own_hours": self_attendance.self_mark_is_offered(w),
                # Where that switch starts on this person's post («Ч-1»), so the
                # dossier can say «За посадою: увімкнено / вимкнено» beside it
                # and a hand-set deviation is visible at a glance.
                "self_mark_default": self_attendance.default_can_mark_self(w.specialization),
                "starts_on": w.starts_on.isoformat() if w.starts_on else None,
                # Labels PRINTED today. Kept under its old name because every
                # roster in the panel reads it, and renamed nowhere on purpose:
                # what it needed was not a better name but a companion.
                "today_total": logs_dict.get(w.id, 0),
                # Work RECORDED today — the figure payroll is computed from,
                # merged by core/output.py exactly as the export merges it.
                # The two disagree during a shift by design (owner decision,
                # 22.08.2026), and every screen that shows one now shows both.
                "today_output": made.get(w.id, {}).get("good", 0),
                "spec_order": spec_rank(spec_priority, w),
                # Not a display preference: it decides whether a missing
                # attendance row reads as a warning or as the normal state
                # («Не потребує відмітки»), and every screen must agree.
                "is_management": is_management_worker(w),
                # None means «no photograph», which is what draws the initials
                # instead. Any number is also the cache key: the avatar's URL
                # carries it, so a replaced photo is a different URL.
                "photo_version": photos.get(w.id),
                # Null for everybody not on a trainee post. Not behind the
                # office gate: it is a count of attendance marks, which every
                # reader of this roster already sees day by day.
                "trial": stages[w.id].as_dict() if w.id in stages else None,
                # The door's state for «Прохід: …». Never for the order partner,
                # who signs in to the site and never walks through the door.
                "door": None if is_external_role(w.system_role) else doors.get(w.id),
                # Omitted entirely rather than zeroed or nulled: a null
                # stealth reason reads as «hidden, no paperwork», which is a
                # real state the dossier distinguishes. The zod block already
                # reads these as optional, so absence is the honest wire
                # answer.
                **(
                    {
                        # Dates as ISO strings, not objects: this dict is
                        # serialised by FastAPI's plain JSON encoder and read
                        # by a zod schema.
                        "stealth_until": w.stealth_until.isoformat() if w.stealth_until else None,
                        "stealth_reason": w.stealth_reason,
                        # The author is shipped as an id, not a name — they are
                        # in this very list, so the card resolves them without
                        # a join here.
                        "stealth_set_by_id": w.stealth_set_by_id,
                        "stealth_set_at": (
                            w.stealth_set_at.isoformat() if w.stealth_set_at else None
                        ),
                    }
                    if full_authority
                    else {}
                ),
                **(
                    {
                        "employment_kind": w.employment_kind,
                        "employed_since": (
                            w.employed_since.isoformat() if w.employed_since else None
                        ),
                        # The internship dates ride the same office gate:
                        # since when the paperwork holds, and the two ends.
                        "employment_kind_since": (
                            w.employment_kind_since.isoformat() if w.employment_kind_since else None
                        ),
                        "internship_started_on": (
                            w.internship_started_on.isoformat() if w.internship_started_on else None
                        ),
                        "internship_ended_on": (
                            w.internship_ended_on.isoformat() if w.internship_ended_on else None
                        ),
                    }
                    if office
                    else {}
                ),
            }
            for w in workers
        ]
        return leaderboard
    except Exception as e:
        # detail=str(e) handed the client raw SQLAlchemy/driver messages (table names,
        # fragments of queries), bypassing the global handler in main.py.
        logger.error(f"[РЕЙТИНГ] Помилка формування лідерборда: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail="Не вдалося сформувати рейтинг")
