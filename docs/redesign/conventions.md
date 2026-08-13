# Redesign pack — conventions

Loaded by **every** phase session, before the phase file. Rules here exist
because a test, an invariant, or a shipped bug enforces them — none are
stylistic preferences. When a phase file conflicts with `CLAUDE.md` or
`docs/*.md`, those win; stop and report instead of guessing.

## 1. How to read a phase file

- **Full listing** — a complete file to create or a complete component/block
  to replace. Replace the entire named unit; do not merge line-by-line.
- **Edit** — `OLD` (verbatim) → `NEW` (verbatim). The OLD text is the anchor
  and must match exactly once in the named file. Line numbers, when given, are
  advisory (they were recorded before earlier phases ran); the string wins.
  If OLD does not match: stop, report, do not approximate.
- **Rule sweep** — a mechanical substitution from the dictionary in
  `phase-0-foundation.md` Part B, verified by a grep with an expected count.
- Work items run **in the numbered order**. Every phase ends with its
  Definition of Done block executed and the actual numbers reported.

## 2. Test tripwires (verbatim constraints)

1. `Frontend/src/test/theme.test.ts` parses `index.css` **as text**:
   - it slices each of `[data-theme="dark"]` / `[data-theme="light"]` from the
     selector to the **first `}`** — new `--p-*` tokens must go inside those
     existing blocks, never as a new block, never nested;
   - token parity is checked for `--p-*` names only; both themes must declare
     the identical set;
   - the `@theme inline` region is sliced from `@theme inline` to the next
     `/* ====` comment — do not remove or move that separator comment;
   - at most **one** `^:root` block may exist in the file (the current
     `:root, [data-theme="dark"]` is it). Never add another `:root`.
2. `Modal.test.tsx` asserts the overlay className contains `items-end` when
   `placement="bottom"` — keep that literal class in any Modal restyle.
3. `primitives.test.tsx` asserts Button's className does **not** contain
   `focus:outline-none` or `focus:ring-0`. The focus ring lives in
   `index.css` `:focus-visible` — never re-add outline suppression.
4. `Backend/tests/test_permissions.py` asserts the holders of
   `MANAGE_SYSTEM` are exactly `{"super_admin", "director"}` — the new
   `ACCESS_CONTROL_PANEL` permission must not change that set.
5. `tests/test_schema.py` / `test_schema_contract.py` structurally compare
   models to migrations — a model column change and its migration land in the
   same commit, and every named constraint needs a Ukrainian message in
   `CONSTRAINT_MESSAGES` (`Backend/main.py`, currently ~line 85).

## 3. Motion constraints

- Animate only `transform` and `opacity`. Exceptions, closed list:
  interactive color transitions ≤200 ms; the one-shot row flash (Phase 6).
- **Page-level entry animations must never start at `opacity: 0`** — use
  `animate-rise` (transform only). Overlays (modals, toasts, tab panels) may
  fade. Reason: the NO_FCP incident — see the comment above `@keyframes rise`
  in `index.css`; `/tablet` and `/foreman-confirm` scored Lighthouse 0.
- `prefers-reduced-motion` is killed globally in `index.css`; JS-driven
  animation (count-up) must check
  `matchMedia('(prefers-reduced-motion: reduce)')` itself.
- Durations: use only `duration-100` (hover/fades), `duration-200`
  (indicators, modals), `duration-300` (page rise, sheets), plus the
  `ease-swift` utility (added in Phase 0). No `transition-all` anywhere when
  the pack is done.
- Nothing may animate into occupied space — CLS stays 0 on all nine routes.

## 4. React Compiler rules

The React Compiler is enabled (`vite.config.ts`, `@rolldown/plugin-babel`).
Concretely for this pack: the Tabs sliding indicator and any measurement code
must never read or write a ref during render — measure in `useLayoutEffect`,
hold geometry in **state**, attach `ResizeObserver` in an effect. ESLint fails
the build on violations; do not suppress it.

## 5. Language rules during the redesign

- All new UI strings are Ukrainian, exactly as written in the phase file or
  `reference/strings.md`. Apostrophe is the ASCII `'` (house style).
- **Existing Russian-jargon words are frozen until Phase 7** («Пайщик»,
  «Сварщик», «Зварщик», «Упаковщик», «Пайка», «Сварка», «Старший
  пайщик/сварщик», «Ст. пайщик/сварщик», «Пайщики», «Сварщики», «ПАЙКА»).
  Phases 0–6 must carry them **byte-identical** when restyling or moving the
  code that contains them. Phase 7 owns every wording change plus the data
  migration — fixing one ad hoc in an earlier phase breaks Phase 7's
  expected-count verification. This deliberately overrides the CLAUDE.md
  "replace Russian when you touch it" rule for the duration of the pack; the
  pack ends with zero Russian.
- Specialization **values** are English slugs (`solderer`, `welder`,
  `packer`, `senior_solderer`, `senior_welder`, …) — slugs never change, in
  any phase. Only display labels change, and only in Phase 7.

## 6. Intentional exceptions (do not "fix")

| What | Where | Why |
|---|---|---|
| Hand-rolled kiosk buttons (const class strings `KIOSK_INPUT`, `ROUND_BUTTON`, `PRIMARY`, `SECONDARY`, `SQUARE_BASE`) | `TabletApp/screens/kioskStyles.ts` | Kiosk sizing is deliberate; Phase 5 restyles the constants in place, never converts them to `Button`. (The audit's kiosk rework moved these out of `TabletApp.tsx` and deleted `NAV_BUTTON`) |
| TV type sizes (`text-5xl` and larger) | `ShopDashboard.tsx` | Read from 5 m; exempt from the type-scale sweep |
| `z-[999999]` on Modal, `z-[1000000]` on Toast, `z-[999998]` on UpdateBanner | `components/ui` | Stacking contract; keep |
| `bg-white` behind the QR code | `TabletApp/screens/QrScreen.tsx:18` | Scanner contrast; keep |
| Toast `error` duration `0` (never auto-hides) | `Toast.tsx` | Deliberate; keep |
| 120 s `refetchInterval` in `useDirectorData` | invariant 24 | Keep exactly |
| `directorKeys` / `director.api.ts` names and backend `/api/v1/director/*` paths | invariant 16 / architecture | UI is renamed, APIs are not |
| Text glyphs `☀ ☾` (ThemeToggle) and `✓ ✕` (Toast) | `components/ui` | Single-codepoint text characters used as icons, not emoji (icons.md); they land in the Phase 6 emoji grep's U+2600–27BF range but stay |

## 7. House-style anchors

Backend: admin router uses **PUT**, not PATCH (no `@router.patch` exists —
follow suit). New boolean columns copy the `is_hidden` pattern:
`Column(Boolean, default=False, server_default="false", nullable=False)`.
Audit entries are inline `db.add(AdminActionLog(admin_name=…,
action_type=…, description=…))` immediately before the service's commit.
Migrations copy the style of
`7cb62549afdc_add_password_hash_is_hidden_not_null.py` (IF NOT EXISTS for
columns, repair before constrain, downgrade included) and must pass
`python scripts/check_migration_repairs.py`.

Frontend: query keys only in `src/api/queryKeys.ts`. Every modal through the
`Modal` primitive; `Tabs` + `TabPanel` ship together; `useToast()` /
`useConfirm()`, never `alert()`/`confirm()`. zod response schemas extend with
`.optional()` fields so an old backend never blanks a screen (`validate.ts`
reports and passes through). New components ship through the
`components/ui/index.ts` barrel.

## 8. Definition of Done house style

Every phase's DoD is a copy-pasteable block. Frontend gates always:

```bash
cd Frontend && npm run lint && npm test && npm run build
```

Backend phases add:

```bash
cd Backend && python -m pytest          # db + redis must be up; /backend-tests skill if dockered
python scripts/check_migration_repairs.py   # only when a migration was added
```

Grep checks state their expected count; "0" means zero matches outside the
§6 exemption list. Lighthouse (procedure: `docs/lighthouse-baseline.md`) runs
for the routes the phase touched: bars are A11y **100**, CLS **0**, Perf
within −2 of the baseline table, and no NO_FCP. Visual check: every touched
screen in **both themes** at **390 / 820 / 1440 px**.
