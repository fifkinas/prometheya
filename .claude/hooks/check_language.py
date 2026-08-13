"""PostToolUse hook: instant language check on the file Claude just edited.

Reuses scripts/check_comment_language.py (the CI rule) and reports only the
offenders in the edited file, so pre-existing debt elsewhere never blocks an
unrelated edit. Exit code 2 feeds the message back to Claude.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

import check_comment_language as checker  # type: ignore[import-not-found]  # resolved via sys.path above


def main() -> int:
    # Windows pipes default to the ANSI codepage; the feedback quotes Ukrainian.
    sys.stderr.reconfigure(encoding="utf-8")
    try:
        data = json.load(sys.stdin)
    except (json.JSONDecodeError, ValueError):
        return 0

    file_path = (data.get("tool_input") or {}).get("file_path")
    if not file_path:
        return 0

    try:
        rel = Path(file_path).resolve().relative_to(ROOT).as_posix()
    except (ValueError, OSError):
        # The edited file is outside the repo -- nothing to check.
        return 0

    found = [item for item in checker.offenders() if item[1] == rel]
    if not found:
        return 0

    lines = [
        "Language policy violation (CLAUDE.md): developer-facing text must be English.",
        'Ukrainian belongs in what a worker sees; to name a UI string in a comment, quote it: # Fallback for a plain "Ні"',
    ]
    for kind, path, line_no, text in found:
        lines.append(f"  {path}:{line_no}: [{kind}] {text[:100]}")
    sys.stderr.write("\n".join(lines) + "\n")
    return 2


if __name__ == "__main__":
    sys.exit(main())
