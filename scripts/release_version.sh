#!/usr/bin/env bash
# The release number `1.MM.NN` for a deploy run (docs/ci.md, "The site's
# version"). `line` (1.MM) is raised by hand in VERSION.json when a letter batch
# closes, together with `base_run` = the run number of the last deploy on the
# old line; NN = run_number - base_run, two digits at least.
#
#   scripts/release_version.sh <github.run_number> [path/to/VERSION.json]
#
# Plain bash and sed: the plant runner's host has no jq or python to rely on.
set -euo pipefail

run="${1:?usage: release_version.sh <run_number> [VERSION.json]}"
file="${2:-VERSION.json}"

line=$(sed -n 's/.*"line"[[:space:]]*:[[:space:]]*"\([0-9]\{1,\}\.[0-9]\{2\}\)".*/\1/p' "$file")
base=$(sed -n 's/.*"base_run"[[:space:]]*:[[:space:]]*\([0-9]\{1,\}\).*/\1/p' "$file")
if [ -z "$line" ] || [ -z "$base" ]; then
  echo "release_version.sh: $file needs \"line\": \"1.MM\" and \"base_run\": N" >&2
  exit 1
fi
if ! [[ "$run" =~ ^[0-9]+$ ]] || [ "$run" -le "$base" ]; then
  echo "release_version.sh: run $run is not after base_run $base" >&2
  exit 1
fi
printf '%s.%02d\n' "$line" "$((run - base))"
