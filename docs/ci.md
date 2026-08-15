# CI, type-checking, Node version, deploy pipeline

## Branches (owner rule)

Exactly two long-lived branches: `main` (production — `deploy.yml` fires on every push, no path filter; the owner decides when) and `dev` (all work happens here). Task sub-branches fork off `dev` and are deleted right after their merge. Dependabot version PRs are disabled (`.github/dependabot.yml`, `open-pull-requests-limit: 0`) to stop `dependabot/*` branch spam — do not re-enable. Full statement: CLAUDE.md «Git workflow».

## Type-checking

Use `tsc -b`, never bare `tsc --noEmit`. `Frontend/tsconfig.json` is a solution file (`"files": []` plus `references`), so `tsc --noEmit` compiles **zero files** and exits 0. CI carried that mistake for months: the "strict type check" gate that `deploy` depended on could never fail. There are three referenced projects — `tsconfig.app.json` (the app), `tsconfig.node.json` (build configs), `tsconfig.test.json` (tests, the only one with node types).

## CI jobs

`.github/workflows/deploy.yml` runs two jobs before `deploy`, which `needs` both:

- `quality-control` — `tsc -b --force`, eslint at `--max-warnings=0`, the comment language guard (`scripts/check_comment_language.py`), vitest, production build.
- `backend-tests` — postgres + redis service containers, `alembic upgrade head` from empty, pytest, `scripts/check_migration_repairs.py` (migrating a deliberately damaged database), and `scripts/check_backup_restore.py` (restoring the nightly backup, which needs a Postgres client whose major matches the service container's).

## Node version

**`Frontend/.nvmrc` is the one place that says it, and `Frontend/.npmrc` sets `engine-strict=true` so a wrong one fails at install.** CI reads `.nvmrc` through `node-version-file`, and `Frontend/Dockerfile` pins the same major. The workflow used to hardcode `20` while `package.json` requires Node 22+: `npm ci` installed jsdom 30 and undici 8 anyway — an engine mismatch is only a warning by default — and the run then died eight times over with

    TypeError: webidl.util.markAsUncloneable is not a function

which names neither Node nor the version. undici reads that symbol from `node:worker_threads`, where it does not exist before Node 22. Nothing about it was reproducible locally, because local was Node 26.

So: **"green on my machine" says nothing about CI unless the Node major matches.** To check a change against the version CI actually runs, without installing it, use the `/ci-parity` skill (or `docker run … node:24` — the full command is in `.claude/skills/ci-parity/SKILL.md`).

## Line endings

`.gitattributes` pins `*.sh` to LF. Development is on Windows with `core.autocrlf=true` and there was no `.gitattributes`, so a checkout would have handed `prestart.sh` CRLF endings, and the container would have died with `exec /app/prestart.sh: no such file or directory` — a message that names the file it just found. It had never happened only because the server and the CI runner are Linux.

## Secrets never enter the image

**Google keys are mounted, never baked in.** `Backend/secrets/{token,credentials}.json` is bind-mounted read-only at `/app/secrets`; `Backend/.dockerignore` keeps them, `.env` and `venv/` out of the image. Docker ignores `.gitignore`, so **anything you add to `Backend/` ships inside the image unless `.dockerignore` says otherwise** — this is how a non-expiring Drive refresh token and the DB password used to sit in a public image layer. CI writes these files into `Backend/secrets/`, and a deploy step fails the build if they reappear at `/app`.

`deploy.yml` also checks `BACKUP_ENCRYPTION_KEY` alongside `JWT_SECRET_KEY`, so a missing secret fails the deploy instead of the 04:00 backup job.
