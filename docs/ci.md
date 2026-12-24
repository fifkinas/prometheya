# CI, type-checking, Node version, deploy pipeline

## Branches (owner rule)

Exactly two long-lived branches: `main` (production — `deploy.yml` fires on every push, no path filter; pushed once a batch is ready, under the conditions in CLAUDE.md «Git workflow», 07.11.2026) and `dev` (all work happens here). Task sub-branches fork off `dev` and are deleted right after their merge. Dependabot version PRs are disabled (`.github/dependabot.yml`, `open-pull-requests-limit: 0`) to stop `dependabot/*` branch spam — do not re-enable. Full statement: CLAUDE.md «Git workflow».

## Type-checking

Use `tsc -b`, never bare `tsc --noEmit`. `Frontend/tsconfig.json` is a solution file (`"files": []` plus `references`), so `tsc --noEmit` compiles **zero files** and exits 0. CI carried that mistake for months: the "strict type check" gate that `deploy` depended on could never fail. There are three referenced projects — `tsconfig.app.json` (the app), `tsconfig.node.json` (build configs), `tsconfig.test.json` (tests, the only one with node types).

## CI jobs

**One definition:** `.github/workflows/pr.yml` («🔍 Gates») runs on every push to `dev` and is called by `deploy.yml` (`gates: uses: ./.github/workflows/pr.yml`) before `deploy`, which `needs` it — so a green `dev` run has proved exactly the jobs a `main` push runs. Four gates, each a script in `scripts/ci/`:

- `secrets.sh` («🔑 No credential in the tree») — `scripts/check_committed_secrets.py` on a depth-1 clone: what is tracked at this commit, not history.
- `language.sh` («🗣️ Comment language») — `scripts/check_comment_language.py`, then `scripts/check_worker_guide.py` («ПГ-5b»: a screen sentence «Допомога за столом» quotes is gone from its file, a card passed its word budget or names a phone or an address, a picture is missing, or a «Що робити?» names no card — reword the card, rebuild the paper; `docs/stations.md`, «Допомога за столом»); on a `main` push also `scripts/check_changes_entry.py` against `github.event.before` (`CHANGES_BEFORE`, fetched one deep after the checkout): one `::warning::` line when the push touches `Backend/` or `Frontend/src/` (tests, docs and the list itself excluded) without a new entry in `Backend/data/changes.json`. Never a failure — a hotfix must not wait for a sentence.
- `frontend.sh` («🛡️ Frontend gate») — `npm ci`, `tsc -b --force`, eslint at `--max-warnings=0`, prettier, vitest with the coverage floor (plain `vitest run` on `main`), the production build, `npm audit --omit=dev --audit-level=high`.
- `backend.sh` («🧪 Backend gate») — the union of what the two hosted backend jobs ran: `check_requirements_sync.py`, DejaVu Sans, `postgresql-client-15`, `openssh-client` and `ffmpeg` from bookworm (ffmpeg since «ЗК-4», 07.12.2026: `tests/test_staff_requests.py` and `tests/test_instructions.py` prove on real bytes that a stored video carries no place, phone or date and keeps its rotation, and without ffmpeg they skip; bookworm's 5.1 passes them, at about 27 s more of apt per run), `pip install -r requirements-dev.txt`, ruff check, ruff format --check, mypy, `alembic upgrade head` from empty, pytest, `scripts/check_migration_repairs.py` (migrating a deliberately damaged database), `scripts/check_prestart_states.py` (the container's start script on the twelve states a database can be in, «И-19», 96 s on a quiet laptop and 204 s on a loaded one; below, «A rollback after a migration»), `scripts/check_backup_restore.py` (restoring the nightly backup with a client whose major matches the server's), `scripts/check_db_roles.py` (И-8, `docs/database.md`, «Database roles (И-8)»), pip-audit. The install and the audit are plain again: on the morning of 22.10.2026 pillow 13.0.0 reached the freeze through a uv override (`Backend/overrides.txt`) with `--no-deps` installs and a `--no-deps --disable-pip` audit, because rembg ≤ 2.0.85 declared `pillow<13`; that evening rembg 2.0.86 (21.10.2026, declares `pillow<14`) let the plain resolver keep 13.0.0, and the override file, every `--no-deps` and the `--disable-pip` went.

`CI_STRICT` is `1` on every ref but `main`: there the coverage floor, npm audit and pip-audit block. On `main` (the deploy) they are advisory, because a deploy is an emergency button and whatever is being deployed already passed their blocking copy on `dev`. The blocking pip-audit ignores two ids and audits `requirements.txt`: PYSEC-2026-2132 (click), and since 24.12.2026 CVE-2026-137940 (Pillow's `ImageMath`, no fixed release yet; `tests/test_image_math_unused.py` holds that nothing here calls it, and both go the day a fixed Pillow is out); the fifteen pillow 12.3.0 ignores of 21–22.10.2026 went when pillow moved to 13.0.0. `pull_request` is not a trigger: a pull request's code would run on the production host.

## The gates on the plant runner

Since 17.10.2026 (CI-1) every gate runs on the plant's self-hosted runner `prometheya-prod-linux-01`; GitHub's hosted runners stopped starting jobs on 16.10.2026 (billing). Two facts of that runner decide how a gate job is written:

- **Its workspace is production.** `_work/prometheya/prometheya`, the `GITHUB_WORKSPACE` of every job of this repository, is the compose checkout the plant runs from: `Backend/.env`, `Backend/secrets/` (the Drive token of the nightly backup, and since «И-7a» the service account's key), `Backend/logs/` and `factory.db` live there, ignored by git. `actions/checkout` there wipes them and moves production to the pushed commit; only the deploy job may do that, because its next steps regenerate what it wiped. **No gate job uses `actions/checkout`, `actions/setup-*` or `actions/cache`.**
- **`container:` mounts the Docker socket and the whole `_work`** into the job container, and the runner cannot be told not to. Dev code would run as root with Docker and the production secrets. **Never use `container:` on this runner.**

So a gate job is one host step of inline bash, `working-directory: ${{ runner.temp }}`, whose only work is `docker`:

1. a per-run bridge network `ci-<run_id>-<attempt>-<gate>`;
2. for the backend gate, `postgres:15-alpine` (a random throwaway password, data on `--tmpfs`) and `redis:7-alpine` on that network, **no `-p`** — 5432 and 6379 on the host are production's;
3. the gate container (`node:24-bookworm` for the frontend, `python:3.11-bookworm` for the rest — `.nvmrc` and `Backend/Dockerfile`'s Python), which `git init`s, fetches `$GITHUB_SHA` at depth 1 with the job's read-only token (`permissions: contents: read`, gone with the job), unsets it and runs `scripts/ci/<gate>.sh` under `timeout 40m`. No host path, no socket, no `--privileged`, no host network; `--cpus 2 --memory 2560m --pids-limit 4096 --security-opt no-new-privileges`; postgres `--cpus 1 --memory 1g`, redis `--cpus 0.5 --memory 128m`. Only two named volumes persist between runs, `ci_npm_cache` and `ci_pip_cache`;
4. `docker logs -f`, then `docker wait`, and the job fails with the gate's exit code.

An `if: always()` step then removes the run's containers by name and its network, after a failure, a cancel or the 45-minute job timeout, and fails if anything labelled with the run's name is left.

**Order and cost.** The runner runs one job at a time, so the four gates run in sequence (`max-parallel: 1`, `fail-fast: false`: each one reports; ≈ 20 min a push, measured on run 289: secrets 11 s, language 10 s, frontend 11 min — vitest 7½ of it on two workers — backend 7½ min; by run 478, 24.12.2026, the two had grown to 20 and 25 min, so with «И-19» the gate's own limit went from 28 to 40 min and the job's from 30 to 45: a limit that is reached stops a deploy with nothing wrong in it), and they queue with the deploy and with each other's pushes; a newer `dev` push cancels the older run (`concurrency: ci-<ref>`, never on `main`). The cost is zero minutes; the price is the plant's CPU — two cores for the gate container while the plant runs on the other two.

**Trust.** Dev code runs in unprivileged containers on production's Docker, with outbound internet and the plant LAN reachable, but without the host's files, socket or secrets. The workflow YAML of a dev push runs on the host as the runner user — inherent to a self-hosted runner, acceptable while only the owner and his agents push. The structural fix, for later and with the owner's hands on the plant: a second runner instance with its own workspace, so the gates never share one with production.

**The build cache (CI-3, «И-10», 30.10.2026).** Every deploy builds its images on this runner, and nothing ever pruned the build cache: on 30.10.2026 it held 49 GB in 1 096 layers. Pruned by hand that day at the owner's word (`docker builder prune -f --keep-storage 10GB` reclaimed 38.8 GB, the disk went from 74 to 40 GB of 109). Since then the deploy job's last step «Clean up Docker space» runs the same command after `docker image prune -f`. 10 GB is kept so the next build still finds the recent layers and stays fast; only the older ones go. `image prune -f` takes dangling images only, so the `:previous` rollback tags survive.

**Adding a gate:** a script in `scripts/ci/` (`set -euo pipefail`, run from the repo root, one `==> step` line per step) and one `include:` entry in `pr.yml`'s matrix with its image; a gate that needs a service starts it in the host step, on the run's network, without `-p`.

## The tablet shell's job («Т-14a», 16.11.2026)

`.github/workflows/kiosk-android.yml` («📱 Tablet shell») builds `kiosk-android/`, the tablet's own kiosk shell (`docs/stations.md`, «The tablet's own shell»). It is the one job of this repository that runs on a **GitHub-hosted runner** (`ubuntu-latest`), never the plant's: it needs a JDK and the Android SDK, which the hosted image carries and the plant runner's docker-only gates must never install. Its first run (16.11.2026, on `t14a-shell`) started on a hosted runner, so the billing stop of 16.10.2026 no longer blocks one; if hosted jobs stop starting again, this job waits in the queue and nothing else is affected.

- **Trigger.** A push to `dev` or to a `t14a*` task branch (`t14a-shell`, `t14a2-shell`) that touches `kiosk-android/**`, `scripts/station-tablet/**` or the workflow file itself; `workflow_dispatch`. The release job below runs only by hand, from `dev`. No `pull_request`, as everywhere here. `permissions: contents: read`; a newer push cancels the older run (`kiosk-android-<ref>`).
- **Steps.** `actions/checkout` (`persist-credentials: false`), `actions/setup-java` (Temurin 17), `actions/upload-artifact` — each pinned to a full commit sha with its tag in a comment, the way certbot's image is pinned by digest. **Gradle is not committed** (no wrapper jar — no binary in the tree): the job downloads one pinned version (`GRADLE_VERSION`, today 8.10.2), refuses it unless its sha256 matches `GRADLE_SHA256` (the value services.gradle.org publishes beside the zip), and calls `gradle` directly. A local build uses the same version. Then the Android platform 34 and build-tools 34.0.0 through the image's `sdkmanager`, `gradle :core:test :app:testDebugUnitTest` (the JVM tests of the core and of the app — the latter holds the restriction strings equal to the platform's `UserManager` constants; a `::notice` and the step summary give the count of both), the unit tests of `scripts/station-tablet/` (`python3 -m unittest`, counted the same way), `gradle :app:assembleDebug`, then two checks against the APK just built: the plain-Python signing-block reader (`scripts/station-tablet/apk_signing.py`) must print the same certificate SHA-256 as `apksigner verify --print-certs`, and `check_release.py` must refuse it while `kiosk-android/release-cert.sha256` is absent.
- **The artifact.** `prometheya-kiosk-debug` — `app-debug.apk`, signed with the committed debug key (`kiosk-android/app/debug.keystore`, not a secret), kept 30 days. A failed run keeps the test report for 7.
- **The release variant ignores the smoke's properties** («Т-14e»). The same job runs `gradle :app:testReleaseUnitTest :app:assembleRelease -PkioskOrigin=http://10.0.2.2:8765 -PkioskVersionCode=7`: `ReleaseOriginTest` holds `BuildConfig.ORIGIN` to `https://svarog.net.ua`, and `aapt2` reads the unsigned release APK — its versionCode must be the build file's, its manifest must name `xml/network_security`, and its code must not carry `http://10.0.2.2`.
- **The emulator smoke** («Т-14e», job `smoke`, `needs: shell`, a matrix over API 34 and 35, 40 minutes). The emulator 37.3.10 and the `default` x86_64 system images (`x86_64-34_r04.zip`, `x86_64-35_r02.zip`) are downloaded from `dl.google.com` and refused unless their sha1 matches the one in Google's repository index (`repository2-3.xml`, `sys-img2-3.xml`) — the same pinning as Gradle's; KVM by GitHub's documented udev rule; no third-party action. Two debug APKs are built with `-PkioskOrigin=http://10.0.2.2:8765` (the second with `-PkioskVersionCode=1000`, above any real version, so a release never has to touch the smoke) and the restriction list with `gradle -q :core:printRestrictions`; then `scripts/station-tablet/emulator_smoke.sh` prints PASS or FAIL for S1–S11 and fails the job on any FAIL. The artifact `emulator-smoke-api-<n>` keeps logcat, the stub's log, its state and the dumps for 14 days. Raising the emulator or an image: the new file name and its `<checksum type="sha1">` from the same index, both together. What it proves: `docs/stations.md` «The emulator smoke («Т-14e»)».
- **The release job** (P-154 D4, «📦 The release APK, unsigned»). By `workflow_dispatch` on `dev` only (`needs: shell`, so never before the tests pass). `gradle :app:assembleRelease` with no signing config, then an explicit `zipalign -p -f 4` (Android's page does not promise the plugin aligns an unsigned build) checked by `zipalign -c -p 4`; the file's size and SHA-256 go into a `::notice` and the job summary, and the file is kept as the artifact `prometheya-kiosk-unsigned` for 30 days. The owner signs it with `apksigner` on his own laptop — `scripts/station-tablet/release.md` carries his steps.
- **No secret is read.** The release keystore never leaves the owner's disk and is not part of any CI run; a GitHub secret holding it was refused (P-154 D4: anybody who can edit a workflow could print it).
- **The one binary the repository carries.** `Frontend/public/kiosk/prometheya-kiosk.apk`, the signed release APK, with `version.json` beside it (`{version_code, sha256}`, written by `scripts/station-tablet/check_release.py`, which refuses an APK signed by any key but the one in `kiosk-android/release-cert.sha256` and a changed APK whose version code is not higher than the committed one). The file is public by its nature, Android checks its signature on every tablet, and it rides the ordinary deploy and its rollback. Nothing else binary enters the tree — no Gradle wrapper jar, no test APK.
- **Raising Gradle or AGP.** AGP 8.7 needs Gradle 8.9 or newer and JDK 17. Change `GRADLE_VERSION` and `GRADLE_SHA256` together (the sha from `https://services.gradle.org/distributions/gradle-<v>-bin.zip.sha256`), and the plugin versions in `kiosk-android/build.gradle.kts`.

## The site's version («Ю», 17.10.2026)

Every deploy is a release number `1.MM.NN`, two digits each, as the owner writes it (`1.02.07`, `1.02.52`, `1.03.01`). `NN` counts deploys by itself; `MM` is the line, raised **by hand** when a letter batch is closed and the owner says so; `1` stays until the redesign.

- **`VERSION.json`** at the repo root: `{"line": "1.02", "base_run": 396}`. `base_run` is the `github.run_number` of `deploy.yml` of the last deploy on the previous line (396 = the deploy of 17.10.2026), so the first deploy after «Ю» is `1.02.01`.
- **Raising the line** (a batch closed): one commit to `VERSION.json` — `line` to the next number (`"1.03"`), `base_run` to the run number of the LAST deploy on the old line (the Actions page of `deploy.yml` shows it). The next deploy is then `1.03.01`. Nothing else changes.
- **`scripts/release_version.sh <run_number> [VERSION.json]`** prints the number — bash and sed, because the plant runner's host is not promised python or jq — and refuses a run that is not after `base_run`. `tests/test_changes.py` pins `1.02.07`, `1.02.52`, `1.03.01`.
- **The build step** of `deploy.yml` computes `APP_VERSION` from it and `APP_BUILT_AT` (`date -u`, shown in Kyiv), exports both and runs `docker compose build`; `docker-compose.yml` hands them to the images as build `args:` (`APP_VERSION` / `APP_BUILT_AT` to backend, bot and model_worker; `VITE_APP_VERSION` / `VITE_APP_BUILT_AT` to the frontend). The backend Dockerfile turns them into `ENV` and `/app/VERSION`; the frontend Dockerfile into the bundle's `import.meta.env`. A local build has neither and says `dev`.
- **Never through `Backend/.env`.** One `env_file` feeds db, backend and bot, and a changed value there recreates all three — Postgres down ≈ 13 s on every deploy. Build args change only the images, which the deploy rebuilds anyway.
- **Where it shows:** check-session and `GET /api/v1/changes` (`version`, `built_at`); the panel's bottom line «Версія …»; the header of «Нововведення»; the stale line when the open tab's bundle is older than the server (`docs/frontend.md`, «Нововведення»). `/health` does not carry it — a public page should not date the build.
- **The release line:** at boot, once per version, «Система» writes «Сайт оновлено до версії …» into the admin journal (`services/changes.record_release`, action type «Випуск», kept for all time); a restart of the same image writes nothing, a rollback writes the older number again.

## Deploying without taking the plant down

**A push to `main` lands about forty minutes later, so the clock rule is about the swap, not the push** (09.12.2026, run 455). One runner does every job one after another: the deploy re-runs the frontend gate (≈ 20 min) and the backend gate (≈ 19 min) before its own steps, and waits longer still when a dev gate is already on the runner. A push at 16:50 would have swapped the containers at ≈ 17:35, inside the 17:40 export; the run was cancelled while it was still in its gates (nothing on the plant had changed) and pushed again after 18:20. Push to `main` before ≈ 16:30, or after 18:20; before ≈ 02:00, or after 03:45 — and look at the runner first (`ci_runs.sh` on the dev sha: a queued gate is the runner busy).

The deploy job runs on the self-hosted runner **at the factory**, and its order matters:

1. **tag** the running images as `<repo>:previous`;
2. **build** the new ones — the old containers are still serving the shop floor;
3. **check the new image for baked-in secrets** — before anything runs it;
4. **hand `Backend/logs` to uid 1000** -- once, then a no-op (below, «M2-20i»);
5. **swap** (`docker compose up -d --remove-orphans`, which recreates only what changed);
6. **gate on `/health`**, and on failure retag `:previous` back to `:latest`, bring the previous containers up, and say so in Telegram. The database stays as it is: when the failed build's migration has committed, the previous image does not have that revision and starts in `state=unknown-revision`, the old code on the new schema (below, «A rollback after a migration»).

Three things about this are load-bearing and easy to undo by accident:

- **Never `docker compose down` here.** That is what this replaced. It stopped every container, Postgres included, and only then began to build — so a slow build meant the plant stared at a dead site for however long it took (~3.5 minutes on a good day), and a failed one left nothing to go back to. `db` and `redis` are never named and are recreated only when their own configuration changes -- «M2-20i» did, once.
- **The rollback point is a tag, not an image id.** A rehearsal of the id version failed at the one moment it mattered — `No such image: sha256:…` — because an image that has lost its tag is garbage and Docker's housekeeping may collect it between the build and the rollback. `docker image prune -f` at the end of a successful deploy leaves `:previous` alone, so exactly one version back is always on disk.
- **The gate asks `/health`, not `/`.** `GET /` answers `{"status":"online"}` without touching anything, so the old gate counted a deploy successful against a dead database. `/health` asks Postgres, Redis and the scheduler, each with its own three-second deadline, and answers 503 naming whichever is missing. See `docs/monitoring.md`.

**`waker` is outside both the gate and the rollback** («ПГ-3a», P-168 D6.4). The PC-wake sidecar is a compose service on the backend image with `network_mode: host`, the app user, `read_only`, `cap_drop: [ALL]`, `no-new-privileges`, no `env_file` and no ports; the backend reaches it through the Unix socket in the named volume `waker_sock`. The ordinary swap creates it; the gate reads only the backend's `/health` and the rollback recreates `backend frontend bot` (+ `model_worker`), so a rolled-back deploy leaves `waker` on the newer code — harmless, it speaks the same `v:1` — and a `waker` that is down is a yellow line on «Пристрої», never a failed deploy. The standby judge (`scripts/standby/check_compose.py`) allows host networking to `waker` alone and only with every lock above. **On a desktop Docker** (Docker Desktop on Windows or macOS) host networking is the VM's own network, not the laptop's: a local `waker` finds no hall broadcast and idles — `ping` answers with whatever networks the VM has, a wake reaches nobody. Harmless; the real proof is the bench in `docs/stations.md` «Wake».

Changing any of these? Rehearse it against a deliberately broken build first, the way this one was: the site must keep answering through the build, the bad image must fail the gate, the rollback must restore health, and `db` and `redis` must come out with the container ids they went in with.

**A build that cannot reach Docker Hub fails at step 2 and leaves the plant as it was.** Run 430 (17.11.2026 22:18) died in «Build new images» on `lookup registry-1.docker.io on 127.0.0.53:53: … i/o timeout`: the server's resolver dropped out for a moment while the gates had passed. Nothing was tagged or swapped, so the plant kept the previous version, and two minutes later `getent hosts registry-1.docker.io` answered from the same box. The repair is a second attempt of the same job, not a code change. The owner presses «Re-run failed jobs», which repeats only «Build & Deploy» because the gates already passed. Without that click, the next push to `main` carries the batch. The session never re-runs or dispatches `deploy.yml` itself.

### A rollback after a migration

«И-19» (25.12.2026, plan P-252). The migrations are inside the image, and a rollback changes only the image. So when a deploy's migration committed and its `/health` then failed, the previous code comes back onto the new schema. Until «И-19» `Backend/prestart.sh` took the revision it did not know for a leftover, stamped the first revision over it and replayed the whole chain; the replay died on a column that already existed and the container restarted for ever. Now every start prints one line, `[PRESTART] state=<state> db=<the rows of alembic_version, or ->`, and the state decides:

| State | What it means | What the script does |
|---|---|---|
| `empty` | no schema yet | `alembic upgrade head` |
| `known` | the database is at a revision of this image | `alembic upgrade head`: nothing at head, the missing migrations behind it |
| `unstamped` | a schema from before Alembic, with no version row | stamps `c5e4c87f84ab`, then `alembic upgrade head` |
| `unknown-revision` | the database is at a revision this image does not have | stamps nothing, runs no migration, starts the application |
| `stamp-lost` | a modern schema whose version row is gone or names the first revision | the same, and prints the repair (`docs/database.md`, «When the stamp is lost») |

A migration that fails still keeps the application from starting, on purpose: the upgrade is one transaction, nothing of it is applied, the previous image knows the revision, and the deploy's rollback is clean.

**A deploy is finished only when its state line says `known`.** Read it after every deploy: `docker logs prometheya_backend 2>&1 | grep -F '[PRESTART] state=' | tail -1`. A green run whose line says `unknown-revision` or `stamp-lost` is not finished, and two roads lead there:

- «Re-run all jobs» on an older run whose image already carries this script. The old code starts on the newer schema, `/health` answers, the run ends green and nothing is written to Telegram.
- A build with a new migration on a database whose stamp is lost. It starts green with that migration skipped.

The rules that follow:

- **The database does not go back with the image.** After a rolled-back deploy that carried a migration the plant runs the old code on the new schema (`state=unknown-revision`), and the way out is forward: a push to `main` that contains the revision and the cure. Until then a route that needs what the migration changed answers 500; what the old code may write wrong in silence is the rollback line of that migration (`docs/database.md`, «Migrations», rule 5).
- **Never re-run an older run and never push an older commit.** Neither is a rollback; the deploy's own step 6 is the only one.
- **Never delete a migration that reached `main`.** A build without the file starts in `unknown-revision`, green, and skips its own new migrations with it.
- «Re-run failed jobs» only on the newest run of `main`, and only when nothing was swapped (run 430, above).
- The manual retag of `:previous` (below, «The window», step 6) only when no migration separates the two images.
- **A stamp written by hand is an entry of the deploy log**: who, when, which revision, where it was read. After it the state line says `known` whatever the truth is.

**A loop made by a script from before «И-19».** The backend restarts, the stamp is now `c5e4c87f84ab` and wrong, and the schema is whole. Two signs, and the first is often gone: `re-stamping baseline` is printed by the first start only, and a container recreated since then has a fresh log. The one that stays is a log with no `[PRESTART] state=` line that ends every start in `column "shift_id" of relation "material_transactions" already exists`.

- **The cure that needs no judgment is forward.** Any build that carries the new script starts in `state=stamp-lost` with the plant working, and its log names the repair and the one case it is exact in.
- **Faster, with ssh, in one case only:** an older run was re-run, and no deploy that carried a migration had been rolled back before that. Then the image that ran before is tagged `:previous`, and its head is the last revision the database reached.
  1. `docker run --rm --entrypoint alembic prometheya-backend:previous heads` - the revision is the first word of the line, without the ` (head)` after it.
  2. `docker tag prometheya-backend:previous prometheya-backend:latest`, and the same for `prometheya-frontend` and `prometheya-bot`; the failed rollback has usually done it.
  3. `docker compose run --rm --no-deps --entrypoint alembic backend stamp --purge <that revision>`
  4. `docker compose up -d --no-deps --force-recreate backend frontend bot`
- **After a failed deploy that carried a migration** no tagged image knows the real revision: it is the head of the build that failed. Only the forward build cures that one.

What is proven and what is not:

- **In the backend gate, on every push:** `scripts/check_prestart_states.py` runs the start script on twelve states of a real Postgres and the printed stamp command with it; in state 3 another session holds the lock of a table, the way a migration cut off by the rollback does, and the script must not wait for it. The check starts the script by its path, and "the application starts" means there that a stand-in ran after it, not the backend.
- **Once, by hand, on a laptop on 25.12.2026, and by no gate:** the backend image of 11.12.2026 with this script put into it as its entrypoint, on a database nine migrations newer. It said `state=unknown-revision`, the real backend started and `/health` answered 200 within ten seconds. The same image with its old script died on that database with the signs above, and the four `docker` steps cured such a loop (a compose file with the backend alone). So an older backend is known to boot on those nine migrations, not on the next one: that is what the rollback line of a migration answers.
- **Not run:** a real deploy whose rollback has a migration behind it. The deploy that carries the script has none, and the state line read after that deploy is the proof that the plant's own image starts with it.

## The containers run as uid 1000 («M2-20i»)

Since «M2-20i» (on dev 03.10.2026, the window owner-gated) the backend image -- and the bot, which is the same image -- runs as `app`, uid 1000 in group `lp` (gid 7), not as root. The frontend keeps nginx's own split, by decision (owner, 03.10.2026: «как лучше, стабильнее и профессиональнее»): the master runs as root only to bind 80/443 and read the TLS key, and every request is served by workers that run as `nginx` (`user nginx;` in the image's own `/etc/nginx/nginx.conf`, which `Frontend/Dockerfile` never replaces -- our files go to `conf.d/`). Read on the plant the same day: one root master, four `nginx` workers, `privkey1.pem` 0600 root. The unprivileged image was weighed and not taken: it cannot bind below 1024 or read that key, so it needs a port remap and a certbot deploy hook that loosens the key after every renewal -- and the day that hook fails, nginx cannot start and the whole site is down. That trades a process that serves no request for an outage the plant has never had.

- **Why 1000.** It is the plant's own login. The announcements reach the speakers through the host's PipeWire socket, and its directory `/run/user/1000/pulse` is mode 0700 -- no other uid gets in (read 03.10.2026). A host whose audio session runs as another uid builds the image with `--build-arg APP_UID=<uid>`; see `docs/audio-runbook.md`.
- **The printers.** The plant's `/dev/usb/lp*` read `crw-rw-rw- root:lp` (03.10.2026), writable by any uid through the read-only `/dev` mount; the `lp` group keeps them writable if a node is ever created 0660.
- **What the image does for it.** The rembg weights are made world-readable in the layer that downloads them -- the bench caught them 0600: the model failed to load with errno 13 and the upload went on without the cut-out, a warning in the log and nothing on screen. `NUMBA_CACHE_DIR=/tmp/numba-cache`, `HOME=/home/app`, `/app/logs` owned by the app; the code itself is root's and read-only to the process.
- **The logs folder.** On the plant `Backend/logs` was made by root. The deploy step «📁 The logs folder belongs to the process user» renames it to `Backend/logs-root-<stamp>` (a directory renamed inside its own parent needs no sudo) and creates a fresh one, once; `Backend/.dockerignore` keeps the old one out of the image. If the folder is ever unwritable anyway, `core/logger.py` logs to stdout only and says so on stderr -- the plant starts either way. Locally on Windows the bind-mounted folder reads root 0755, so a local backend logs to `docker logs` only.
- **Health and memory.** db (`pg_isready`), redis (`ping`) and backend (`/health`) carry healthchecks: `docker ps` shows them, nothing restarts on them. `mem_limit`: db 1g, redis 256m, backend 3g, bot 512m -- several times the plant's peaks (cgroup `memory.peak`, 03.10.2026: 218, 13, 269 and 108 MiB) and the bench's cut-out (1.55 GiB for two 4000 x 3000 photos). The ceiling guards the host and never squeezes: an out-of-memory kill restarts the container.
- **certbot** is pinned to `v5.7.0@sha256:34ee91…`, the image the plant already runs; `latest` had moved on by September.
- **Exec into the container** runs as uid 1000 too. Scripts copied in with `docker compose cp` and run from there work as before; `pip install` and pytest inside take `-u 0`.

### The window (its own 06:30, Monday–Thursday)

This deploy is the one that recreates `db` and `redis`: a healthcheck and a memory limit are configuration, so compose recreates them once -- Postgres stops cleanly (`stop_grace_period: 60s`) and is back within seconds.

1. Push `main` as usual. The deploy moves the logs folder aside, swaps, and gates on `/health`.
2. «Принтери» → the people printer → «Тестовий друк»: paper must come out.
3. The speakers: `docker compose exec backend pactl info` answers `Server Name: …` (as uid 1000, through the 0700 socket directory).
4. A photo on a test card: the background is gone. The first cut-out after a start takes about a minute and a half while numba compiles, as it did as root.
5. `docker ps` shows db, redis and backend `healthy`; `docker exec prometheya_backend id` reads `uid=1000(app) … 7(lp)`.
6. If 2, 3 or 4 fails: `docker tag prometheya-backend:previous prometheya-backend:latest && docker tag prometheya-bot:previous prometheya-bot:latest && docker compose up -d --no-deps --force-recreate backend bot`. The previous image runs as root and writes the new logs folder as well. By hand like this only when no migration separates the two images (above, «A rollback after a migration»): `git diff --name-only <the sha of the previous image> <the sha that runs> -- Backend/alembic` prints nothing.

## Node version

**`Frontend/.nvmrc` is the one place that says it, and `Frontend/.npmrc` sets `engine-strict=true` so a wrong one fails at install.** CI reads `.nvmrc` through `node-version-file`, and `Frontend/Dockerfile` pins the same major. The workflow used to hardcode `20` while `package.json` requires Node 22+: `npm ci` installed jsdom 30 and undici 8 anyway — an engine mismatch is only a warning by default — and the run then died eight times over with

    TypeError: webidl.util.markAsUncloneable is not a function

which names neither Node nor the version. undici reads that symbol from `node:worker_threads`, where it does not exist before Node 22. Nothing about it was reproducible locally, because local was Node 26.

So: **"green on my machine" says nothing about CI unless the Node major matches.** To check a change against the version CI actually runs, without installing it, use the `/ci-parity` skill (or `docker run … node:24` — the full command is in `.claude/skills/ci-parity/SKILL.md`).

## Line endings

`.gitattributes` pins `*.sh` to LF. Development is on Windows with `core.autocrlf=true` and there was no `.gitattributes`, so a checkout would have handed `prestart.sh` CRLF endings, and the container would have died with `exec /app/prestart.sh: no such file or directory` — a message that names the file it just found. It had never happened only because the server and the CI runner are Linux.

## Secrets never enter the image

**Google keys are mounted, never baked in.** `Backend/secrets/` — `token.json`, and since «И-7a» `service-account.json` — is bind-mounted read-only at `/app/secrets`; `Backend/.dockerignore` keeps them, `.env` and `venv/` out of the image. Docker ignores `.gitignore`, so **anything you add to `Backend/` ships inside the image unless `.dockerignore` says otherwise** — this is how a non-expiring Drive refresh token and the DB password used to sit in a public image layer. CI writes these files into `Backend/secrets/`, and a deploy step fails the build if they reappear at `/app`.

**The inject step** («🔑 Inject the Google Drive token») writes `token.json` from `GDRIVE_TOKEN_JSON` and `service-account.json` from `GDRIVE_SERVICE_ACCOUNT_JSON`, each by a quoted heredoc with mode 600. An empty `GDRIVE_SERVICE_ACCOUNT_JSON` leaves no `service-account.json` — the file is removed, since `clean: false` would keep a previous deploy's copy — so a deploy before the owner's key changes nothing, and deleting the secret is the rollback. The leak guard («🔍 Verify no secrets baked into the image») checks `/app/secrets/service-account.json` beside the token's paths. Neither file is an `.env` line, so neither recreates the database (`docs/backups.md`, «The Drive credential»).

**The Workspace key** («И-5c»): the same step writes `workspace.json` from `GOOGLE_WORKSPACE_SA_JSON` the same way — quoted heredoc, mode 600, removed when blank — and the leak guard checks `/app/secrets/workspace.json` too; `Backend/.dockerignore` names it beside `service-account.json`. It is a separate service account from the Drive one. The variable `GOOGLE_WORKSPACE_ADMIN_SUBJECT` (the Variables tab, not a secret: an address) is written into `Backend/.env` only when set, like `MIGRATION_DATABASE_URL` — the first deploy that sets it recreates db, backend and bot once (`docs/backups.md`). Either one missing leaves every Google step manual (`docs/auth.md`, «Workspace rotation»).

`deploy.yml` also checks `BACKUP_ENCRYPTION_KEY` alongside `JWT_SECRET_KEY`, so a missing secret fails the deploy instead of the 04:00 backup job.

### The vault's file («И-5a»)

«Сховище паролів (Vaultwarden)» reads its secrets from **its own** env_file, `./vault/.env` at the repository root — never `Backend/.env`, where a new line recreates db, backend and bot (`docs/backups.md`). The step «🔐 Write the password vault's environment» writes it on every deploy, before the build, mode 600, from:

| Secret | Line | Without it |
|---|---|---|
| `VAULTWARDEN_ADMIN_TOKEN_HASH` | `ADMIN_TOKEN` | `ADMIN_TOKEN=''`: no `/vault/admin` page at all — the inert state |
| `VAULTWARDEN_SMTP_HOST`, `_FROM`, `_USERNAME`, `_PASSWORD`; `_PORT` and `_SECURITY` as a variable or a secret | `SMTP_*` | no line; the vault sends no mail, and an invited person signs up at `/vault/#/signup` |

**The `$` rule.** The admin token is an argon2id PHC string — `$argon2id$v=19$m=65540,t=3,p=4$<salt>$<hash>`, five dollar signs. Spliced into a `run:` script as `"${{ secrets.X }}"`, bash expands `$v`, `$m` and the rest to nothing and writes a different token without a word; in a compose `environment:` line compose does the same, which is why the wiki says `$$` there. So: the value arrives through the step's `env:` mapping, is written with `printf '%s'`, and lands **single-quoted** (`ADMIN_TOKEN='$argon2id$…'`) — compose reads a single-quoted env_file value literally. CR and LF are dropped (a pasted secret often ends with one); a value holding a single quote cannot be written that way and fails the step by name. `tests/test_vault_stack.py` runs the step's own script with a sample hash and reads the file back through `docker compose config`; the live check (23.10.2026, 1.37.4) signed in on `/vault/admin` with the password the hash was made from. Never put a `secrets.VAULTWARDEN_*` expression inside double quotes in this workflow — the test refuses it.

The non-secret settings (`DOMAIN`, signups off, invitations, events, emergency access) are in `docker-compose.yml`, where a review sees them. `vault/.env` is git-ignored; `vault/.env.example` lists the names. The image is pinned by tag and digest like certbot's, and the build step pulls it (`docker compose pull --quiet vault`) while the old containers still serve, so a registry that does not answer fails the deploy before the swap. The vault is not in the health gate: a vault that does not start is a Telegram line (`docs/monitoring.md`), never a rollback of the ERP.

The env_file entry is `required: false`, which needs Docker Compose 2.24 or newer; an older compose fails `docker compose build` with a parse error — before the swap, so the plant keeps the old containers.

### The vault copies' public key («В-32»)

The `vault_backup` sidecar seals every copy of the vault to the standby's X25519 key (`docs/backups.md`, «The sidecar»). The **public** half is the GitHub **Variable** `VAULT_BACKUP_PUBLIC_KEY` — a Variable, not a Secret: it opens nothing, and a review should see which key the plant seals to. The step «🔑 Write the vault copies' public key» strips spaces and line ends, refuses anything but 44 base64 characters (exit 1 — before the build, so the plant keeps the old containers), and writes `./vault/backup.pub` (`0644`, git-ignored). It then sets `VAULT_BACKUP=on` and `COMPOSE_PROFILES=vault-backup` in `GITHUB_ENV`, so every later `docker compose` call of the job builds and sees the sidecar. A blank Variable removes the file, sets `VAULT_BACKUP=off` and warns: the deploy goes on, and the nightly message says the copy is missing.

The swap recreates the sidecar when on (`--force-recreate`, so it reads the key this deploy wrote) and stops it when off, so a sidecar from an earlier deploy never goes on sealing to a key the owner withdrew. Neither is fatal: a failed step there would skip the health check and its rollback. **The rollback trap:** like `model_worker`, the sidecar is not part of the rollback — a rolled-back deploy leaves it on the new image. Its code reads only its two volumes and the key file, so that is harmless, but a change to `services/vault_backup.py` or `core/vault_seal.py` is live on the plant even when the deploy that carried it was rolled back.

The private half never touches GitHub or the plant: it is made on the standby (`scripts/standby/install.md`, «Ключ копій сховища») and kept there and on the owner's offline copy.
