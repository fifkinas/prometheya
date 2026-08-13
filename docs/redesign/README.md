# UI Redesign pack

The complete, prescriptive spec for the Prometheya UI redesign. Eight phases,
one Claude Code session each, strictly in order. Every phase file is
self-contained: verbatim edits, full component listings, exact Ukrainian
strings, and a Definition of Done with expected grep counts.

Supersedes `docs/redesign-plan.md` and `docs/redesign-prompt.md` (now stubs).

## Map

| File | Role |
|---|---|
| `conventions.md` | Loaded by **every** session: edit-table legend, test tripwires, motion rules, frozen strings, exceptions |
| `reference/icons.md` | Canonical lucide icon table |
| `reference/strings.md` | Shared Ukrainian glossary + frozen-RU registry |
| `phase-0-foundation.md` | Font, tokens, primitive restyles, sliding Tabs, repo-wide sweep |
| `phase-1-access-model.md` | «Панель керування»: permission, `is_elite`, session permissions, route rename |
| `phase-2-app-shell.md` | Sidebar/TopBar shell; `features/control-panel/` moves |
| `phase-3-control-panel.md` | StatCards, count-up, ConnectionBadge, section restyles |
| `phase-4-foreman.md` | Sticky action bar, Tabs adoption, attendance rows, sheets |
| `phase-5-worker-kiosk-tv.md` | Cabinet, kiosk QR ring, confirm screens, true-black TV |
| `phase-6-motion-polish.md` | Stagger, row flash, final sweeps, Lighthouse re-baseline |
| `phase-7-language-data.md` | RU jargon → Ukrainian: labels, payroll classifier, data migration |

Session load contract: a phase session reads `conventions.md` + its phase
file + the reference file(s) the phase header names. Never other phase
files, never the stubs.

## Universal execution prompt (paste as-is, one phase per session)

The same prompt runs every phase: it locates the repo, picks the first
unchecked phase from the Status list below, resumes a half-finished phase
if the previous session died, executes, verifies, ticks, commits, stops.

```text
You are executing the Prometheya UI redesign spec pack. One phase per
session; this prompt is identical for every phase — the pack tells you
which one is next.

ORIENT (no edits until step 5)
1. Locate the repo root: the directory containing docs/redesign/README.md
   and docker-compose.yml (if you started one level up, it is the
   prometheya/ subfolder). All paths below are relative to it.
2. Read docs/redesign/README.md. In its "## Status" checklist, the FIRST
   unchecked box is your phase. Execute exactly that one phase this
   session — never the next one, even if this one finishes quickly.
3. Read in full before editing: docs/redesign/conventions.md, your phase
   file docs/redesign/phase-N-<name>.md, and the reference files its
   header names (docs/redesign/reference/…). Do not read other phase
   files; docs/redesign-plan.md and docs/redesign-prompt.md are
   superseded stubs.
4. Resume check: the previous session may have died mid-phase. Probe each
   numbered work item (is its OLD anchor still present, or already the
   NEW state?) and check git log/status for a partial commit. List which
   items are already applied, start from the first unapplied one; if all
   are applied, jump to step 8. The working tree may carry unrelated
   pre-existing changes — ignore them, never revert or commit files
   outside this phase's touched list. If docs/redesign/ itself is
   untracked, first commit the whole pack alone as
   "docs: redesign spec pack".

EXECUTE
5. Keep a todo list of the phase's numbered work items; work strictly in
   order.
6. OLD strings are authoritative anchors. If one does not match the file
   exactly, do NOT approximate: skip that item, finish the items that do
   not depend on it, and report the mismatch precisely (file, expected,
   found) in your summary.
7. Scope: nothing from any other phase; no unrelated fixes (report
   findings instead); no new npm/pip dependencies; frozen strings from
   conventions §5 stay byte-identical; never weaken, skip, or delete a
   test to get green.

VERIFY & CLOSE
8. Run the phase's entire Definition of Done. Report actual numbers —
   grep counts, test totals, build output — not just "passed". If a bar
   fails, fix it within the phase's scope; never lower a bar, skip a
   check, or disable a test. If a DoD step needs infrastructure you do
   not have (dev DB, Lighthouse run, real device), do what is possible
   and list exactly what remains for the user.
9. Tick this phase's checkbox in docs/redesign/README.md §Status.
10. Commit ONLY the files this phase touched plus the README tick,
    message "redesign phase N: <short title>" — plus the separate second
    commit where the phase file mandates one (e.g. Phase 2's git mv).
    Pre-existing unrelated working-tree changes stay uncommitted.
11. Close with a summary: what changed, DoD numbers, every mismatch or
    finding flagged, and which phase is next. Then STOP — the next phase
    runs in a fresh session with this same prompt.
```

## Status

- [x] Phase 0 — Foundation
- [x] Phase 1 — Access model *(backend + migration)*
- [x] Phase 2 — App shell
- [x] Phase 3 — Control Panel content
- [x] Phase 4 — Foreman panel
- [ ] Phase 5 — Worker / kiosk / TV
- [ ] Phase 6 — Motion & polish *(re-baseline docs)*
- [ ] Phase 7 — Language data migration *(backend + migration, payroll check)*

## Decisions log (deviations from the superseded plan)

| Decision | Reason |
|---|---|
| Inter is **self-hosted** (`public/fonts/InterVariable.woff2` + `@font-face`) | It was never actually loaded — every device rendered its system font |
| Motion tokens realized as `duration-100/200/300` + one `ease-swift` utility | Zero-API-risk with Tailwind v4; avoids inventing a duration namespace |
| `Skeleton`/`EmptyState` are **restyled, not created** | They already exist in `components/ui/Feedback.tsx` |
| Elite toggle route is **PUT**, not PATCH | The admin router has no PATCH routes; house style wins |
| Permissions live in the session query only, never persisted in `useAuthStore` | A localStorage copy of an access list defeats revocation |
| Management routes gate via new `useManagementSession(permission)` (cookie/check-session), not `useProtectedRoute` role lists | Role lists on the frontend are the documented locked-out-director bug |
| RU jargon: **full data migration** (Phase 7), labels frozen in phases 0–6 | User decision; single-owner renames with expected counts |
| «Збірка» family not renamed | Defensible Ukrainian; halves the data-migration surface |
| Control Panel shell keeps `App.tsx`'s single `<main>` landmark | Lighthouse `landmark-one-main` |
| TV is single-theme true-black via `[data-screen="tv"]` token override | OLED shop display; `theme.test.ts`-safe placement |
| **Pack adapted to the post-audit codebase (2026-08-12)** — every OLD anchor, line ref and DoD grep re-verified | The 2026-08 audit landed after the pack was written: the kiosk split into `TabletApp/screens/` + `kioskStyles.ts` (`NAV_BUTTON` deleted), role labels consolidated into `lib/roles.ts` (A-34), `WorkLogsTab` split into `tabs/worklogs/`, specializations became a director-managed DB dictionary (D-5; migration head `c9d5e7f3a8b2`, new `SpecializationsPanel` widget), ForemanConfirm gained a `denied` state (F-9), and `stats_service`/`printer_service` turned out to read `ROLE_PERMISSIONS` directly (now named in Phase 1). Baselines at adaptation time: 198 backend / 153 frontend tests green |
