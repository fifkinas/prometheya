"""Every reader of a person's marks or journal lines asks who is reading («Ж-15b», 24.12.2026).

«Ж-15» gave the dossier's journal one rule about hidden people, and the block
beside it on the same card went on answering without it: whoever was refused
the journal could read the attendance history. The rule holds only while every
door asks it, so this reads the source, lists the functions that touch
`attendances`, `attendance_history` or `worker_journal`, and fails on one that
neither asks the stealth gate nor stands on the list below with its reason.

What counts as asking: the function's own code names `JournalSubjects`, a
`subjects` argument or `stealth_mask`. The list is a claim about each of the
others, and the claim is one of a few: it only writes, it only counts, it
answers a person about themselves, it computes under a gate of its own (pay,
the workbooks, the door behind the supervisor's rank), or the caller masks.

The second half holds that last claim: a route that calls a reader of the last
kind must mask what it got (`UNMASKED_READS`).
"""

import ast
import re
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent
TABLES = frozenset(
    {"Attendance", "AttendanceHistory", "WorkerJournalEntry", "VoidedAttendance", "AttendanceAudit"}
)
ASKS = frozenset({"JournalSubjects", "subjects", "stealth_mask"})
RAW_SQL = re.compile(
    r"\b(?:from|join)\s+(?:attendances|attendance_history|worker_journal|voided_attendances)\b",
    re.IGNORECASE,
)

WRITES = "writes, locks or removes marks and lines; hands nobody a row to read"
COUNTS = "answers a number or a set of ids to its caller, never a person's row"
OWN = "reads the caller's own marks"
PAY = "pay keeps its own gate, export_salary; the marker's name is masked by the routes"
WORKBOOK = "the plant's timesheet file, behind its own gate (download_excel or the 17:40 job)"
DOOR = "the door reads, behind the supervisor's rank; the day strip asks the mask above it"
JOB = "a background job; no reader asks it"
SQL = "a condition or a column for the callers' queries"
MERGE = "a merge refuses a hidden card for a reader below the gate before it plans"

ALLOWED: dict[tuple[str, str], str] = {
    ("api/routers/director.py", "override_attendance"): (
        "looks up whose mark is rewritten, to refuse one's own hours; answers no row"
    ),
    ("services/admin_incomplete.py", "finished_paper_trainees"): (
        "leaves hidden cards off for everybody in its own query"
    ),
    ("services/admin_reports.py", "_gather_consolidated_attendance"): WORKBOOK,
    ("services/conflict_watch.py", "_collect_worker_marks"): JOB,
    ("services/day_post.py", "_stamped"): SQL,
    ("services/day_post.py", "_winner_first"): SQL,
    ("services/day_post.py", "_one_mark_each"): "answers a post code by worker id",
    ("services/director_attendance.py", "<module>"): "the list of the columns a reset copies",
    ("services/director_attendance.py", "_audit_of_row"): SQL,
    ("services/director_attendance.py", "_void_marks"): WRITES,
    ("services/director_attendance.py", "void_marks_by_id"): WRITES,
    ("services/director_attendance.py", "override_day_attendance"): WRITES,
    ("services/director_attendance.py", "override_attendance"): WRITES,
    ("services/director_attendance.py", "reset_worker_attendance"): WRITES,
    ("services/director_attendance.py", "reset_day_attendance"): WRITES,
    ("services/director_live.py", "get_live_attendance_board"): (
        "the route masks it (`board_as_read`); the assistant and the digest count it, and "
        "the partner's floor has its own mask"
    ),
    ("services/employment_dates.py", "stamp_employed_since"): JOB,
    ("services/export_job.py", "_consolidate_shift_attendance"): WORKBOOK,
    ("services/forecast.py", "_today_marks"): (
        "says when, and whether the person marked themselves, for the reader's own roster "
        "(which holds no hidden people) and the person card, whose door is `subject_for`"
    ),
    ("services/foreman_service.py", "_ensure_self_attendance"): WRITES,
    ("services/foreman_service.py", "_assert_marked_self"): OWN,
    ("services/foreman_service.py", "get_or_create_shift"): WRITES,
    ("services/foreman_service.py", "_own_entry_into_management"): WRITES,
    ("services/foreman_service.py", "_delete_rows_the_payload_left_out"): WRITES,
    ("services/foreman_service.py", "mark_everybody_present"): WRITES,
    ("services/foreman_service.py", "clear_attendance"): WRITES,
    ("services/foreman_service.py", "write_attendance_row"): WRITES,
    ("services/offboarding.py", "_email_provenance"): (
        "masks the actor itself by `visible`, the card's own answer of the stealth gate"
    ),
    ("services/own_shift.py", "_touched"): SQL,
    ("services/own_shift.py", "_others"): SQL,
    ("services/own_shift.py", "crew_count"): COUNTS,
    ("services/own_shift.py", "_collapse"): WRITES,
    ("services/own_shift.py", "undecided_prefill_count"): COUNTS,
    ("services/own_shift.py", "others_rows_count"): COUNTS,
    ("services/own_shift.py", "OwnRow"): OWN,
    ("services/own_shift.py", "own_row_home"): OWN,
    ("services/own_shift.py", "management_row"): OWN,
    ("services/own_shift.py", "take_own_rows_out"): WRITES,
    ("services/own_shift.py", "move_own_row_on_reopen"): WRITES,
    ("services/own_shift.py", "undecided_default_lines"): COUNTS,
    ("services/own_shift.py", "drop_untouched_prefills"): WRITES,
    ("services/people_journal.py", "_after"): SQL,
    ("services/power_watch.py", "_attribution"): JOB,
    ("services/presence.py", "marks_of"): DOOR,
    ("services/presence.py", "present_today"): OWN,
    ("services/retention_windows.py", "<module>"): "names the tables a retention window counts",
    ("services/retention_windows.py", "_purge_exported"): WRITES,
    ("services/seat_notice.py", "_absent_today"): COUNTS,
    ("services/self_attendance.py", "_own_row"): OWN,
    ("services/self_attendance.py", "_state"): OWN,
    ("services/self_mark_repair.py", "_mark_words"): "one repair command's own words",
    ("services/self_mark_repair.py", "plan_repair"): "a repair command run by hand on the server",
    ("services/self_mark_repair.py", "apply_repair"): WRITES,
    ("services/stats_service.py", "get_work_summary"): (
        "one person's figures for `get_worker_stats_data`, which asks the mask first"
    ),
    ("services/trainee_stage.py", "stage_days"): COUNTS,
    ("services/worked_days.py", "_marks_query"): PAY,
    ("services/worked_days.py", "load_worked_days"): PAY,
    ("services/worked_days.py", "load_absent_days"): PAY,
    ("services/worker_duplicates.py", "_registered"): "the roster's mask names the actor",
    ("services/worker_duplicates.py", "open_pairs"): "asks its roster, built through the mask",
    ("services/worker_journal.py", "JournalReach"): SQL,
    ("services/worker_journal.py", "record"): WRITES,
    ("services/worker_merge.py", "_plan_marks"): MERGE,
    ("services/worker_merge.py", "lock_cards"): MERGE,
    ("services/worker_merge.py", "_apply_rule"): MERGE,
    ("services/worker_merge.py", "empty_card_holds"): COUNTS,
    ("services/worker_merge.py", "empty_preview"): MERGE,
    ("services/worker_merge.py", "_remove_empty"): WRITES,
}

# Services that answer people's marks, or the names of who made them, whole: a
# route handing one of them out masks it for its reader.
UNMASKED_READS = frozenset(
    {
        "get_live_attendance_board",
        "month_grid",
        "own_payments",
        "period_grid",
        "worker_payments",
    }
)


# What a route masks such an answer with; `authors_for` asks `stealth_mask` itself.
MASKS = frozenset({"stealth_mask", "authors_for"})


def _names(node: ast.AST) -> set[str]:
    found = {n.id for n in ast.walk(node) if isinstance(n, ast.Name)}
    found |= {n.attr for n in ast.walk(node) if isinstance(n, ast.Attribute)}
    return found | {n.arg for n in ast.walk(node) if isinstance(n, ast.arg)}


def _docstrings(tree: ast.AST) -> set[int]:
    return {
        id(node.body[0].value)
        for node in ast.walk(tree)
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef | ast.Module)
        and node.body
        and isinstance(node.body[0], ast.Expr)
        and isinstance(node.body[0].value, ast.Constant)
    }


def _touches(node: ast.AST, skipped: set[int]) -> bool:
    if any(isinstance(n, ast.Name) and n.id in TABLES for n in ast.walk(node)):
        return True
    if any(isinstance(n, ast.Attribute) and n.attr in TABLES for n in ast.walk(node)):
        return True
    return any(
        isinstance(n, ast.Constant)
        and isinstance(n.value, str)
        and id(n) not in skipped
        and RAW_SQL.search(n.value) is not None
        for n in ast.walk(node)
    )


def readers_in(source: str) -> dict[str, bool]:
    """The top-level names of a module that touch the tables -> whether each asks the gate."""
    tree = ast.parse(source)
    skipped = _docstrings(tree)
    found: dict[str, bool] = {}
    for node in tree.body:
        if isinstance(node, ast.Import | ast.ImportFrom) or not _touches(node, skipped):
            continue
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
            found[node.name] = bool(ASKS & _names(node))
        else:
            found["<module>"] = False
    return found


def _sources() -> list[Path]:
    files = [*(BACKEND / "services").rglob("*.py"), *(BACKEND / "api").rglob("*.py")]
    return sorted([*files, *(BACKEND / "core").rglob("*.py"), *BACKEND.glob("*.py")])


def _all_readers() -> dict[tuple[str, str], bool]:
    return {
        (path.relative_to(BACKEND).as_posix(), name): asks
        for path in _sources()
        for name, asks in readers_in(path.read_text(encoding="utf-8")).items()
    }


def test_every_reader_of_marks_and_journal_lines_asks_who_is_reading():
    unasked = sorted(
        f"{path}: {name}"
        for (path, name), asks in _all_readers().items()
        if not asks and (path, name) not in ALLOWED
    )
    assert unasked == [], (
        "a new reader of attendances / attendance_history / worker_journal: ask "
        "`JournalSubjects` or `stealth_mask`, or write its reason into ALLOWED"
    )


def test_the_list_names_only_what_is_there_and_does_not_ask():
    readers = _all_readers()
    stale = sorted(
        f"{path}: {name}" for (path, name) in ALLOWED if readers.get((path, name)) is not False
    )
    assert stale == [], "gone, or asks the gate now: take it off the list"


def test_the_reads_this_was_written_for_ask():
    readers = _all_readers()
    for door in (
        ("services/director_attendance.py", "get_worker_attendance_history"),
        ("services/foreman_service.py", "_shift_state"),
        ("services/foreman_service.py", "get_readonly_shift_data"),
        ("services/conflict_watch.py", "send_conflict_notice"),
        ("services/person_profile.py", "_foreman_today"),
        ("services/people_journal.py", "read"),
        ("services/worker_journal.py", "worker_journal"),
    ):
        assert readers.get(door) is True, door


def test_a_route_masks_what_an_unmasked_read_answers():
    bare: list[str] = []
    calls = 0
    for path in sorted((BACKEND / "api").rglob("*.py")):
        for node in ast.parse(path.read_text(encoding="utf-8")).body:
            if not isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
                continue
            called = {
                n.func.attr if isinstance(n.func, ast.Attribute) else getattr(n.func, "id", "")
                for n in ast.walk(node)
                if isinstance(n, ast.Call)
            }
            if called & UNMASKED_READS:
                calls += 1
                if not called & MASKS:
                    bare.append(f"{path.name}: {node.name}")
    assert calls >= 4, "the scan went blind: the routes that hand these reads out are gone"
    assert bare == []


def test_the_scan_sees_a_new_reader_in_every_shape():
    """The probe that keeps the test honest: a door without the predicate is found."""
    bare = "async def f(db):\n    return await db.execute(select(AttendanceHistory))\n"
    through_module = "async def f(db):\n    return await db.execute(select(models.Attendance))\n"
    raw = 'async def f(db):\n    return await db.execute(text("SELECT * FROM attendances"))\n'
    asking = (
        "async def f(db, viewer):\n"
        "    mask = await stealth_mask(db, viewer)\n"
        "    return await db.execute(select(Attendance))\n"
    )
    documented = 'def f():\n    """Reads nothing FROM attendances."""\n'
    assert readers_in(bare) == {"f": False}
    assert readers_in(through_module) == {"f": False}
    assert readers_in(raw) == {"f": False}
    assert readers_in(asking) == {"f": True}
    assert readers_in(documented) == {}
