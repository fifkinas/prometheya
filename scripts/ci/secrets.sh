#!/usr/bin/env bash
# Nothing tracked that looks like a key. Runs inside a throwaway python:3.11
# container from a depth-1 clone; run from the repo root. Depth 1 on purpose:
# the gate is about what is tracked at this commit, not about history (history
# already carries two Google keys, and the answer to that is rotation).
set -euo pipefail

printf '\n==> %s\n' "Nothing tracked that looks like a key"
python scripts/check_committed_secrets.py

printf '\n==> %s\n' "secrets gate passed"
