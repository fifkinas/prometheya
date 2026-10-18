#!/usr/bin/env bash
# Comments English, UI Ukrainian (CLAUDE.md, first section). Runs inside a
# throwaway python:3.11 container from a fresh clone; run from the repo root.
set -euo pipefail

printf '\n==> %s\n' "Comments English, UI Ukrainian"
python scripts/check_comment_language.py

# On a main push only (pr.yml passes the commit before it): one warning line
# when the deploy carries code without a changes.json entry. Never a failure.
if [ -n "${CHANGES_BEFORE:-}" ]; then
  printf '\n==> %s\n' "A changes.json entry for this deploy (a warning, never a failure)"
  python scripts/check_changes_entry.py --before "$CHANGES_BEFORE"
fi

printf '\n==> %s\n' "language gate passed"
