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
