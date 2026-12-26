"""Every line of the plant's journal says whom it is about, or why nobody («Ж-15c», 24.12.2026).

`admin_action_logs.subject_worker_id` is the one person a line concerns, and
`core.stealth.journal_clauses` hides the line by it from a reader below the
stealth gate. The words alone cannot carry that: a line about a hidden person
may name them by a code, by an old name or not at all. The column protects
only while every writer fills it, so this reads the source, finds each
`AdminActionLog(...)` that is built, and fails on one that neither passes
`subject_worker_id` nor stands on a list below with its reason.

Two lists, two claims. `MODULES` writes about things, and never about one
person, anywhere in the file. `FUNCTIONS` is for a module that does write about
people: this one function has a table, a setting or several people in its line.
A line about one person goes on neither: it passes the id.
"""

import ast
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent
LINE = "AdminActionLog"
KEYWORD = "subject_worker_id"
# Tests build lines to read them back, and a migration writes no journal.
SKIPPED = frozenset({"tests", "alembic"})

SETTING = "a setting of the plant"
EVERYBODY = "a line about several people at once; nobody is its one subject"
TABLET = "a tablet at a table, whoever sits there"
DAY = "the plant's timesheet of a day"
CATALOGUE = "the battery catalogue"

MODULES: dict[str, str] = {
    "api/routers/audio.py": "the radio, the announcements and the gong",
    "services/admin_posts.py": "posts and their groups",
    "services/agent_release.py": "the PC agent's releases",
    "services/assistant_settings.py": SETTING,
    "services/assistant_upgrade.py": "the assistant's model",
    "services/battery_color_service.py": CATALOGUE,
    "services/battery_import.py": CATALOGUE,
    "services/canvas_service.py": "the hall's plan and its tables",
    "services/catalog_media_service.py": CATALOGUE,
    "services/catalog_tuning_service.py": CATALOGUE,
    "services/changes.py": "a release of the site",
    "services/defect_service.py": "the list of defect reasons",
    "services/device_admin.py": "the PCs of the plant",
    "services/director_batteries.py": CATALOGUE,
    "services/director_cells.py": CATALOGUE,
    "services/director_day_export.py": DAY,
    "services/door_ingest.py": "a file of the door's events",
    "services/export_settings.py": SETTING,
    "services/exported_day.py": DAY,
    "services/hik_settings.py": SETTING,
    "services/instruction_service.py": "instructions for the work",
    "services/journal_export.py": "a download of the journal itself",
    "services/kiosk_service.py": "the one password of all the tablets",
    "services/label_layout_admin.py": "label layouts",
    "services/merge_settings.py": SETTING,
    "services/model_jobs.py": CATALOGUE,
    "services/order_service.py": "production orders",
    "services/pc_sticker.py": "a sticker for a PC",
    "services/pc_wake.py": "the PCs of the plant",
    "services/post_requests.py": "a request to retire a post; its author is named by the words",
    "services/printer_admin_service.py": "printers and formats",
    "services/printer_service.py": "a test label",
    "services/retention_job.py": "how long each kind of record is kept",
    "services/retention_windows.py": SETTING,
    "services/role_service.py": "bundles of rights",
    "services/scan_write_off.py": "the switch of the write-off by scan",
    "services/seat_notice.py": SETTING,
    "services/station_commands.py": "a command to a PC",
    "services/station_tablets.py": TABLET,
    "services/tablet_screen.py": TABLET,
    "services/tablet_shell.py": SETTING,
    "services/warehouse_service.py": "warehouses; a keeper is named by the words",
    "services/work_breaks.py": "the breaks of the working day",
}

FUNCTIONS: dict[tuple[str, str], str] = {
    ("api/routers/auth.py", "unlock_kiosk"): TABLET,
    ("api/routers/director.py", "run_backup_now"): "a backup of the database",
    ("api/routers/director.py", "seal_backup_for_download"): "a backup of the database",
    ("api/routers/director.py", "run_daily_export_now"): DAY,
    ("services/director_attendance.py", "reset_day_attendance"): EVERYBODY,
    ("services/foreman_service.py", "_delete_rows_the_payload_left_out"): EVERYBODY,
    ("services/foreman_service.py", "mark_everybody_present"): EVERYBODY,
    ("services/hik_sync.py", "_link_pass"): EVERYBODY,
    ("services/hik_sync.py", "ignore"): "a person of the portal who is nobody's card here",
    ("services/home_login.py", "set_switch"): SETTING,
    ("services/payments.py", "set_payouts_from"): SETTING,
    ("services/worker_badges.py", "issue_sheet"): (
        "counts a printed sheet; each badge on it writes its own line with its person"
    ),
    ("services/worker_duplicates.py", "_journal"): (
        "always a pair of cards; both are named by the words"
    ),
    ("services/worker_merge.py", "_remove_empty"): (
        "the card is deleted in the same transaction, so there is no id to keep"
    ),
}


def _is_line(node: ast.AST) -> bool:
    if not isinstance(node, ast.Call):
        return False
    if isinstance(node.func, ast.Attribute):
        return node.func.attr == LINE
    return isinstance(node.func, ast.Name) and node.func.id == LINE


def lines_in(source: str) -> list[tuple[str, int, bool]]:
    """Each line built in a module: its top-level name, its row, whether it passes the person."""
    return [
        (
            getattr(top, "name", "<module>"),
            node.lineno,
            any(keyword.arg == KEYWORD for keyword in node.keywords),
        )
        for top in ast.parse(source).body
        for node in ast.walk(top)
        if _is_line(node)
    ]


def _all_lines() -> list[tuple[str, str, int, bool]]:
    return [
        (path.relative_to(BACKEND).as_posix(), *line)
        for path in sorted(BACKEND.rglob("*.py"))
        if path.relative_to(BACKEND).parts[0] not in SKIPPED
        for line in lines_in(path.read_text(encoding="utf-8"))
    ]


def test_every_journal_line_passes_its_person_or_has_a_reason():
    lines = _all_lines()
    assert any(passes for *_, passes in lines), "the scan went blind: no line passes a person"
    bare = [
        f"{path}:{row} {name}"
        for path, name, row, passes in lines
        if not passes and path not in MODULES and (path, name) not in FUNCTIONS
    ]
    assert bare == [], (
        f"a journal line about one person passes `{KEYWORD}`; a line about a thing or about "
        "several people is written into MODULES or FUNCTIONS with its reason"
    )


def test_the_lists_name_only_what_is_there_without_a_person():
    lines = _all_lines()
    bare_modules = {path for path, _, _, passes in lines if not passes}
    bare_functions = {(path, name) for path, name, _, passes in lines if not passes}
    # A module that passes a person somewhere writes about people after all, so
    # its other lines answer one by one.
    about_people = {path for path, _, _, passes in lines if passes}
    stale = [path for path in MODULES if path not in bare_modules or path in about_people]
    stale += [
        f"{path}: {name}"
        for path, name in FUNCTIONS
        if (path, name) not in bare_functions or path in MODULES
    ]
    assert sorted(stale) == [], "gone, or passes the person now: take it off the list"


def test_the_scan_sees_a_line_in_every_shape():
    """The probe that keeps the test honest: a line without its person is found."""
    bare = "def f(db):\n    db.add(AdminActionLog(admin_name='a', description='b'))\n"
    through_module = "async def f(db):\n    db.add(models.AdminActionLog(admin_name='a'))\n"
    in_a_method = "class C:\n    def f(self):\n        return AdminActionLog(admin_name='a')\n"
    at_import = "LINE = AdminActionLog(admin_name='a')\n"
    passing = "def f(db, w):\n    db.add(models.AdminActionLog(subject_worker_id=w.id))\n"
    only_reads = "def f():\n    return select(AdminActionLog).where(AdminActionLog.id == 1)\n"
    assert lines_in(bare) == [("f", 2, False)]
    assert lines_in(through_module) == [("f", 2, False)]
    assert lines_in(in_a_method) == [("C", 3, False)]
    assert lines_in(at_import) == [("<module>", 1, False)]
    assert lines_in(passing) == [("f", 2, True)]
    assert lines_in(only_reads) == []
