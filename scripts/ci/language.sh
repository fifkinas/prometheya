#!/usr/bin/env bash
# Comments English, UI Ukrainian (CLAUDE.md, first section). Runs inside a
# throwaway python:3.11 container from a fresh clone; run from the repo root.
set -euo pipefail

printf '\n==> %s\n' "Comments English, UI Ukrainian"
python scripts/check_comment_language.py

printf '\n==> %s\n' "language gate passed"
