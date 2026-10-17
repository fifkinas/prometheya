#!/usr/bin/env bash
# The frontend gate. Runs inside a throwaway node:24 container on the plant's
# self-hosted runner, from a fresh clone of the commit (docs/ci.md, «The gates
# on the plant runner»). Run from the repository root.
#
# CI_STRICT=1 (every ref but main) makes the coverage floor and npm audit
# blocking; on main they are not, because a deploy is an emergency button and
# whatever is being deployed has already passed the strict copy on `dev`.
set -euo pipefail

step() { printf '\n==> %s\n' "$*"; }

# Every Node step, not only the build: under a container limit Node sizes its
# heap from it (≈ 1,3 GB at 2,5 GB), and typed ESLint ran out there.
export NODE_OPTIONS=--max-old-space-size=2560

cd Frontend

step "Node $(node --version), npm $(npm --version), TZ=${TZ:-unset} ($(date +%Z))"

step "npm ci"
npm ci --no-audit --no-fund

# tsc -b, never bare tsc --noEmit: the solution-style tsconfig compiles zero
# files under --noEmit and exits 0. --force: no incremental cache to trust.
step "TypeScript (tsc -b --force)"
npx tsc -b --force

step "ESLint (0 warnings)"
npm run lint -- --max-warnings=0

step "Prettier"
npm run format:check

# Two workers: the container has two CPUs, and the backend and the plant's own
# containers share the box.
if [ "${CI_STRICT:-1}" = "1" ]; then
    step "Vitest (with the coverage floor)"
    npm run test:coverage -- --maxWorkers=2
else
    step "Vitest"
    npm test -- --maxWorkers=2
fi

step "Production build"
npm run build

if [ "${CI_STRICT:-1}" = "1" ]; then
    step "npm audit (blocking)"
    npm audit --omit=dev --audit-level=high
else
    step "npm audit (advisory)"
    npm audit --omit=dev --audit-level=high || echo "npm audit reported findings (advisory on main)"
fi

step "frontend gate passed"
