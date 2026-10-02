"""
Structural pin: no user-reachable raw SQL (hardening pass, audit 2026-08).

The audit walked every query in api/, services/, core/ and database/ and
found them all built from SQLAlchemy expressions with bound parameters; the
only two `text()` sites are the advisory locks, whose SQL is a constant with
a bound key. This test keeps that true structurally: the next `text(f"...")`
or `execute(f"...")` fails CI before a reviewer has to spot it in a diff.

Deliberately source-level, not runtime: an injection surface is a property of
the code that exists, not of the paths a test suite happens to execute.
"""

import ast
import re
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent
SCAN_DIRS = ("api", "services", "core", "database")

# The only files allowed to call sqlalchemy.text(): both use a constant SQL
# string with a bound :key parameter for the shared advisory lock.
TEXT_ALLOWED = {
    # admin_service was cut into topic modules (4.3); the advisory lock went
    # with the manual-registration branch that takes it.
    "services/admin_people.py",
    "services/auth_service.py",
}

# A bare text( call — not read_text(, receive_text( and friends.
TEXT_CALL = re.compile(r"(?<![\w.])text\(")
# SQL assembled with an f-string handed straight to the engine or to text().
FSTRING_SQL = re.compile(r"(?<![\w.])(?:text|execute)\(\s*f['\"]")


# «M2-20l» (03.10.2026): the migrations, which the app scan above never read.
# They run once, at container start, with no request in reach -- but they are
# copied from one another, and an f-string that takes a value out of a fetched
# row is the shape an injection grows from. In a migration, SQL built with an
# f-string may interpolate constants only: an UPPER_CASE name, `_quoted(NAME)`
# or `", ".join(NAME)`. The files below were written before the rule; each
# interpolates loop variables over literal tuples (table and column names,
# CHECK definitions) and was read on 03.10.2026. A new migration does not join
# this list -- it hoists its names into constants or binds its values.
MIGRATIONS_BEFORE_THE_RULE = {
    "a006a978024a_foreign_keys_and_ondelete_for_work_logs_.py",
    "a1e5c93b7d40_payroll_rates_in_the_database.py",
    "a3f7d1c5e982_production_floor.py",
    "a4c6e8f1d257_retention_settings.py",
    "a7d2e9c4b163_posts_and_sections.py",
    "a7e2c9f4d6b1_add_specializations_display_order.py",
    "b5d7f9a2c368_worker_ui_toggles.py",
    "b5d9a2c7e134_table_access.py",
    "b6d3f8c04e17_attendance_history_override.py",
    "b7e3f9a2c4d1_shifts_foreman_id_set_null.py",
    "b8c2f47e91d3_per_account_screen_settings.py",
    "b8e2d4a7c951_post_bundles_and_personal_rights.py",
    "b8e4f1a6c357_canvas_documents.py",
    "c3f8b1d64a29_audio_tempo_gong_and_own_recordings.py",
    "c3f8b1d6e295_floor_extras.py",
    "c6e2a8d4f175_instructions.py",
    "c6e2a9d4f871_station_devices.py",
    "c7a4e18b6f92_when_reports_reach_the_drive.py",
    "d4f8b2c6e910_station_printers.py",
    "d8f1a3c5e580_archive_reason.py",
    "d9a4c7e2f318_merge_settings.py",
    "e4c9a7b2f150_printed_before_assembled.py",
    "e5b8c2f7a931_orders.py",
    "e7a91b3c5d20_client_only_defaults_become_schema.py",
    "e8b3d5f2a7c4_battery_constructor.py",
    "f1b6d3e9c257_self_mark_for_management.py",
    "f2c6a4e8b1d3_printer_condition.py",
    "f3b8d2c6a917_english_spec_codes_and_trainee_merge.py",
    "f8c2d4a1b9e3_attendances_worker_id_set_null.py",
}
SQL_CALLS = {"execute", "text", "exec_driver_sql"}
CONSTANT = re.compile(r"^[A-Z][A-Z0-9_]*$")


def _is_constant(expr: ast.expr) -> bool:
    if isinstance(expr, ast.Name):
        return bool(CONSTANT.match(expr.id))
    if (
        isinstance(expr, ast.Call)
        and len(expr.args) == 1
        and not expr.keywords
        and isinstance(expr.args[0], ast.Name)
        and CONSTANT.match(expr.args[0].id)
    ):
        func = expr.func
        if isinstance(func, ast.Name) and func.id == "_quoted":
            return True
        return (
            isinstance(func, ast.Attribute)
            and func.attr == "join"
            and isinstance(func.value, ast.Constant)
        )
    return False


def _migration_interpolations() -> dict[str, list[str]]:
    """Every f-string SQL placeholder that is not a constant, by migration file."""
    found: dict[str, list[str]] = {}
    for path in sorted((BACKEND / "alembic").rglob("*.py")):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if not (isinstance(node, ast.Call) and node.args):
                continue
            func = node.func
            name = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", None)
            if name not in SQL_CALLS or not isinstance(node.args[0], ast.JoinedStr):
                continue
            for part in node.args[0].values:
                if isinstance(part, ast.FormattedValue) and not _is_constant(part.value):
                    found.setdefault(path.name, []).append(
                        f"{node.lineno}: {{{ast.unparse(part.value)}}}"
                    )
    return found


def _sources():
    for d in SCAN_DIRS:
        for path in sorted((BACKEND / d).rglob("*.py")):
            yield path.relative_to(BACKEND).as_posix(), path.read_text(encoding="utf-8")


def test_no_fstring_sql_reaches_the_engine():
    offenders = [rel for rel, src in _sources() if FSTRING_SQL.search(src)]
    assert offenders == [], f"f-string SQL found in: {offenders} — use bound parameters"


def test_raw_text_sql_exists_only_in_the_advisory_locks():
    offenders = [
        rel for rel, src in _sources() if TEXT_CALL.search(src) and rel not in TEXT_ALLOWED
    ]
    assert offenders == [], (
        f"new text() usage in: {offenders} — if it is truly needed, the SQL must be "
        "a constant with bound parameters, and adding the file to TEXT_ALLOWED is a "
        "deliberate code-review decision"
    )


def test_a_migration_interpolates_constants_only():
    found = _migration_interpolations()
    offenders = {
        name: sites for name, sites in found.items() if name not in MIGRATIONS_BEFORE_THE_RULE
    }
    assert offenders == {}, (
        f"f-string SQL interpolating a non-constant in {offenders} -- hoist the name into "
        "an UPPER_CASE constant, or pass the value as a bound parameter"
    )


def test_the_list_of_older_migrations_names_files_that_still_need_it():
    """A file that no longer interpolates anything but constants leaves the list."""
    found = _migration_interpolations()
    stale = sorted(MIGRATIONS_BEFORE_THE_RULE - set(found))
    assert stale == [], f"take these off MIGRATIONS_BEFORE_THE_RULE: {stale}"
