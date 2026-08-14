# Phase 0 — Foundation: font, tokens, primitives, sweep

**Goal:** the entire visual vocabulary changes in one phase — self-hosted
Inter, radius/shadow/easing tokens, restyled primitives (no more
`font-black uppercase`, no `transition-all`), a sliding Tabs indicator, and a
mechanical repo-wide sweep of emoji-icons, arbitrary radii/sizes and ad-hoc
uppercase. **No layout changes, no route changes, no backend.**

Load: `conventions.md`, this file, `reference/icons.md`.
Part A (items 1–10) and Part B (the sweep) may be split into two sessions at
the marked boundary — Part A must be committed and green first.

Files touched — created: `Frontend/public/fonts/InterVariable.woff2`.
Edited: `Frontend/src/index.css`, all files in `Frontend/src/components/ui/`,
plus every file named in Part B tables. Untouched (verify at the end):
`Frontend/src/api/*`, `Frontend/src/store/*`, all of `Backend/`.

---

## Part A — foundation

### A1. Self-host Inter

Inter is referenced in `index.css` but never loaded — every device currently
renders its system font. Fix:

1. Download Inter v4.x from https://github.com/rsms/inter/releases (the
   release zip), extract **`InterVariable.woff2`** only, place it at
   `Frontend/public/fonts/InterVariable.woff2`. Do not add the italic file or
   any npm package.
2. In `Frontend/src/index.css`, immediately **after** the line
   `@import "tailwindcss";` insert:

```css
/* Self-hosted variable Inter. Before this @font-face existed, 'Inter' in the
   font stack silently fell back to the device font (Segoe UI / Roboto), so
   the app looked different on every screen in the plant. The PWA workbox
   glob already precaches woff2, so this loads from the service worker after
   the first visit. */
@font-face {
  font-family: 'Inter';
  src: url('/fonts/InterVariable.woff2') format('woff2');
  font-weight: 100 900;
  font-style: normal;
  font-display: swap;
}
```

3. Verify: DevTools → Network shows `InterVariable.woff2` loaded on `/`;
   `document.fonts.check('16px Inter')` → `true`.

### A2. Tokens in `@theme inline`

In the `@theme inline` block, find:

```css
  /* Шрифт */
  --font-sans: 'Inter', system-ui, -apple-system, 'Segoe UI', sans-serif;
```

and insert **before** that comment:

```css
  /* Radius scale — the only three radii components may use (+ rounded-full).
     Overrides Tailwind's defaults for these names on purpose. */
  --radius-sm: 8px;   /* chips, badges, small inner elements */
  --radius-md: 12px;  /* buttons, inputs, segmented controls */
  --radius-lg: 16px;  /* cards, modals, sheets */

  /* House easing (ease-swift utility). Same curve the entry animations use. */
  --ease-swift: cubic-bezier(0.16, 1, 0.3, 1);

  /* Elevation, themed via --p-* (parity-checked by theme.test.ts). */
  --shadow-1: var(--p-shadow-1);
  --shadow-2: var(--p-shadow-2);
  --shadow-3: var(--p-shadow-3);
```

Constraint (conventions §2): this stays inside the region between
`@theme inline` and the next `/* ====` comment; do not touch that comment.

### A3. Shadow tokens in both theme blocks

In the `:root, [data-theme="dark"]` block, directly **before** the line
`--p-overlay: rgb(0 0 0 / 0.78);` insert:

```css
  --p-shadow-1: 0 1px 2px rgb(0 0 0 / 0.4);
  --p-shadow-2: 0 4px 16px rgb(0 0 0 / 0.35);
  --p-shadow-3: 0 16px 48px rgb(0 0 0 / 0.5);
```

In the `[data-theme="light"]` block, directly **before** the line
`--p-overlay: rgb(24 24 27 / 0.45);` insert:

```css
  --p-shadow-1: 0 1px 2px rgb(24 24 27 / 0.06);
  --p-shadow-2: 0 4px 16px rgb(24 24 27 / 0.08);
  --p-shadow-3: 0 16px 48px rgb(24 24 27 / 0.16);
```

Both blocks or neither — `theme.test.ts` enforces parity. Usage contract:
`shadow-1` resting cards (optional), `shadow-2` hover/dropdown/toast,
`shadow-3` modals only.

### A4. Typography utilities

In the `@layer utilities` block of `index.css`, after the `.scrollbar-hide`
rules, insert:

```css
  /* Overline: the only sanctioned uppercase. Write sentence case in JSX —
     CSS uppercases it. Grep-enforced: no new ALL-CAPS string literals. */
  .overline {
    font-size: 11px;
    line-height: 1.2;
    font-weight: 600;
    letter-spacing: 0.08em;
    text-transform: uppercase;
    color: var(--p-ink-subtle);
  }

  .tnum {
    font-variant-numeric: tabular-nums;
  }
```

### A5. Type scale contract (applied throughout Parts A–B and all later phases)

| Role | Classes |
|---|---|
| Page title | `text-2xl font-semibold tracking-tight text-ink` |
| Section title | `text-base font-semibold text-ink` |
| Overline label | `overline` (+ `text-accent-text`/tone class when needed) |
| Body (management) | `text-sm text-ink` |
| Body (kiosk/phone) | `text-base text-ink` |
| Secondary | `text-sm text-ink-muted` |
| Caption | `text-xs text-ink-subtle` |
| Stat number | `text-3xl font-semibold tracking-tight tnum` |
| Big stat (cabinet) | `text-5xl font-semibold tracking-tight tnum` |

`font-black` (900) is retired entirely; the app uses 400/500/600 only.
The TV keeps its own scale (conventions §6) but still swaps
`font-black → font-semibold` and `font-bold → font-semibold`.

### A6. Button restyle

`components/ui/Button.tsx`. Replace the three constants:

OLD `baseStyles`:

```ts
        const baseStyles =
            'inline-flex items-center justify-center gap-2 font-black uppercase tracking-wider transition-all duration-200 cursor-pointer disabled:opacity-50 disabled:cursor-not-allowed';
```

NEW:

```ts
        const baseStyles =
            'inline-flex items-center justify-center gap-2 font-semibold transition-[background-color,border-color,color,transform,opacity,box-shadow] duration-200 ease-swift cursor-pointer disabled:opacity-50 disabled:cursor-not-allowed';
```

`variants` — replace the whole object:

```ts
        const variants = {
            primary: 'bg-accent text-on-accent hover:bg-accent-hover active:scale-[0.98]',
            success: 'bg-success text-on-accent hover:opacity-90 active:scale-[0.98]',
            danger: 'bg-danger-solid text-white hover:opacity-90 active:scale-[0.98]',
            secondary: 'bg-surface-hover text-ink border border-line hover:border-line-strong active:scale-[0.98]',
            outline:
                'bg-transparent text-ink-muted border border-line hover:border-line-strong hover:text-ink active:scale-[0.98]',
            ghost: 'bg-transparent text-ink-muted hover:text-ink hover:bg-surface-hover active:scale-[0.98]',
        };
```

(Only `outline` changed: it no longer turns amber on hover — outline is
always neutral. Amber = primary, one accent per screen.)

`sizes` — replace the whole object:

```ts
        const sizes = {
            sm: 'px-4 h-9 text-sm rounded-md',
            md: 'px-6 h-11 text-sm rounded-md',
            lg: 'px-8 h-14 text-base rounded-lg w-full',
            // Kiosk buttons: a gloved finger has to hit them without aiming.
            xl: 'px-10 h-[72px] text-lg rounded-lg w-full',
            icon: 'w-11 h-11 rounded-full text-lg',
        };
```

Do **not** add `focus:outline-none` anywhere (tripwire, conventions §2.3).
Button labels across the app become sentence case in Part B (the primitive no
longer uppercases, so «Друкувати батареї» renders as written).

### A7. Card, Badge, Input, Select, Switch restyles

`Card.tsx` — frame string: replace `rounded-3xl` with `rounded-lg`; in the
`interactive` branch replace
`'transition-colors hover:border-line-strong hover:bg-surface-hover'` with
`'transition-[border-color,transform,box-shadow] duration-100 ease-swift hover:border-line-strong hover:-translate-y-px hover:shadow-2'`.
`CardHeader` title: `"truncate text-base font-black tracking-tight text-ink"`
→ `"truncate text-base font-semibold tracking-tight text-ink"`.

`Badge.tsx` — base: replace
`'inline-flex items-center gap-1.5 rounded-full border font-bold uppercase tracking-wide whitespace-nowrap'`
with
`'inline-flex items-center gap-1.5 rounded-full border font-semibold whitespace-nowrap'`.
Size sm: `'px-2 py-0.5 text-[10px]'` → `'px-2 py-0.5 text-xs'`. Tones stay.

`Input.tsx` — sizes: `sm … rounded-xl` → `rounded-md`; `md … rounded-2xl` →
`rounded-md`; `lg … text-[17px] rounded-[20px]` → `text-lg rounded-lg`;
`xl … text-[19px] rounded-[24px]` → `text-lg rounded-lg`. Label class
`"pl-2 text-xs font-black uppercase tracking-wider text-ink-muted"` →
`"pl-2 overline"` (`.overline` already carries size/weight/spacing/color).

`Select.tsx` — same size substitutions as Input; same label change.

`Switch.tsx` — unchanged (already token-clean).

### A8. Modal, Toast, Feedback, ThemeToggle restyles

`Modal.tsx` — panel chrome string: `rounded-3xl` → `rounded-lg`,
`shadow-2xl` → `shadow-3`. Title `text-lg font-black tracking-tight text-ink`
→ `text-lg font-semibold tracking-tight text-ink`. Keep `z-[999999]`,
`items-end`, the focus/portal logic, and `animate-fade-in-up` (overlay-level
fade is allowed).

`Toast.tsx` — item class: `rounded-2xl` → `rounded-lg`, `shadow-2xl` →
`shadow-2`; icon chip `font-black` → `font-semibold`. Container position and
z-index stay.

`Feedback.tsx` — `FullScreenLoader` caption
`"text-sm font-semibold uppercase tracking-widest text-ink-muted"` →
`"overline"`. `Skeleton` row: `rounded-lg` stays (now 16 px — acceptable) —
change to `rounded-md`. `EmptyState` frame `rounded-3xl` → `rounded-lg`.

`ThemeToggle.tsx` — both components: `rounded-2xl` → `rounded-md`,
`rounded-xl` → `rounded-sm`, `font-bold` → `font-semibold`.

### A9. Tabs — sliding indicator (full component replacement)

Replace the **entire contents** of `components/ui/Tabs.tsx` with the listing
below. The ARIA contract is byte-compatible (`tab-${id}` / `panel-${id}` ids,
roving tabindex, ArrowLeft/Right wrap, Home/End) — existing Tabs tests must
pass unchanged. Geometry lives in state, measured in `useLayoutEffect`
(conventions §4).

```tsx
import { useLayoutEffect, useRef, useState, type KeyboardEvent, type ReactNode } from 'react';

export interface TabItem {
    id: string;
    label: ReactNode;
    badge?: ReactNode;
}

export interface TabsProps {
    tabs: TabItem[];
    active: string;
    onChange: (id: string) => void;
    className?: string;
}

/**
 * One sliding thumb instead of per-tab background swaps: the active pill is a
 * single absolutely positioned element translated to the active tab's box.
 * Width/left are measured, not animated as layout properties — the element
 * moves with transform only, so the animation runs on the compositor.
 */
export function Tabs({ tabs, active, onChange, className = '' }: TabsProps) {
    const listRef = useRef<HTMLDivElement>(null);
    const [thumb, setThumb] = useState<{ left: number; width: number } | null>(null);

    useLayoutEffect(() => {
        const list = listRef.current;
        if (!list) return;

        const measure = () => {
            const el = list.querySelector<HTMLButtonElement>(`#tab-${CSS.escape(active)}`);
            if (el) setThumb({ left: el.offsetLeft, width: el.offsetWidth });
        };

        measure();
        const ro = new ResizeObserver(measure);
        ro.observe(list);
        return () => ro.disconnect();
    }, [active, tabs.length]);

    const onKeyDown = (e: KeyboardEvent<HTMLDivElement>) => {
        const idx = tabs.findIndex((t) => t.id === active);
        let next = -1;
        if (e.key === 'ArrowRight') next = (idx + 1) % tabs.length;
        else if (e.key === 'ArrowLeft') next = (idx - 1 + tabs.length) % tabs.length;
        else if (e.key === 'Home') next = 0;
        else if (e.key === 'End') next = tabs.length - 1;
        if (next === -1) return;
        e.preventDefault();
        onChange(tabs[next].id);
        listRef.current?.querySelector<HTMLButtonElement>(`#tab-${CSS.escape(tabs[next].id)}`)?.focus();
    };

    return (
        <div
            ref={listRef}
            role="tablist"
            onKeyDown={onKeyDown}
            className={`relative flex gap-1 overflow-x-auto scrollbar-hide rounded-md border border-line bg-surface p-1 ${className}`}
        >
            {thumb && (
                <span
                    aria-hidden="true"
                    className="absolute top-1 bottom-1 left-0 rounded-sm bg-surface-raised shadow-1 transition-transform duration-200 ease-swift"
                    style={{ width: thumb.width, transform: `translateX(${thumb.left}px)` }}
                />
            )}
            {tabs.map((tab) => {
                const selected = tab.id === active;
                return (
                    <button
                        key={tab.id}
                        role="tab"
                        id={`tab-${tab.id}`}
                        aria-selected={selected}
                        aria-controls={`panel-${tab.id}`}
                        tabIndex={selected ? 0 : -1}
                        onClick={() => onChange(tab.id)}
                        className={`relative z-[1] flex shrink-0 items-center gap-2 rounded-sm px-4 py-2.5 text-sm font-semibold whitespace-nowrap transition-colors duration-100 ${
                            selected ? 'text-ink' : 'text-ink-muted hover:text-ink'
                        }`}
                    >
                        {tab.label}
                        {tab.badge}
                    </button>
                );
            })}
        </div>
    );
}

export function TabPanel({ id, active, children }: { id: string; active: string; children: ReactNode }) {
    if (id !== active) return null;
    return (
        <div role="tabpanel" id={`panel-${id}`} aria-labelledby={`tab-${id}`} tabIndex={0}>
            {children}
        </div>
    );
}
```

Note the active-tab look changed: neutral raised thumb, not an amber fill —
the accent is reserved for primary actions (§ direction). If any Tabs test
asserts the amber class, update the assertion, not the component.

### A10. Part A gate

```bash
cd Frontend && npm run lint && npm test && npm run build
```

All green before starting Part B. Commit Part A separately.

---

## Part B — mechanical sweep (may be a second session)

### B1. Substitution dictionary

Apply file-by-file (list in B3). Substitutions are context-free unless a row
says otherwise; conventions §6 exemptions override everything.

| # | OLD (regex or literal) | NEW |
|---|---|---|
| 1 | `font-black` | `font-semibold` |
| 2 | `font-bold` | `font-semibold` |
| 3 | `uppercase tracking-widest`, `uppercase tracking-wider`, `uppercase tracking-wide`, standalone `uppercase` | delete; if the element is a label ≤12 px (`text-[11px]`/`text-xs` family), replace the whole label class group with `overline` |
| 4 | `rounded-\[(28|30|32)px\]`, `rounded-3xl`, `rounded-\[24px\]`, `rounded-\[20px]`, `rounded-2xl` | `rounded-lg` |
| 5 | `rounded-\[(14|16)px\]`, `rounded-xl`, `rounded-\[12px\]` | `rounded-md` |
| 6 | `rounded-\[10px\]`, `rounded-\[8px\]` | `rounded-sm` |
| 7 | `text-[10px]`, `text-[11px]` | `text-xs` (or the whole group → `overline` per row 3) |
| 8 | `text-[12px]`, `text-[13px]` | `text-sm` |
| 9 | `text-[14px]`, `text-[15px]` | `text-sm` on management screens, `text-base` on touch screens (`/`, `/tablet`, foreman) |
| 10 | `text-[16px]`, `text-[17px]` | `text-base` |
| 11 | `text-[19px]`, `text-[20px]`, `text-[22px]` | `text-xl` |
| 12 | `text-[1.7rem]` | `text-2xl` |
| 13 | `transition-all` | `transition-colors duration-100` (add `,transform` bracket form only where the element scales/translates on hover/active) |
| 14 | `tabular-nums` | `tnum` (keep behavior, one utility) |
| 15 | ALL-CAPS Ukrainian string literals that are labels (e.g. `ЗАВАНТАЖИТИ EXCEL`, `ГОТОВО`, `ЗАКРИТИ`, `ВІДПРАВИТИ СКАРГУ`, `СКЛАД 2.0`, `HR-ПАНЕЛЬ`) | sentence case: «Завантажити Excel», «Готово», «Закрити», «Відправити скаргу», «Склад», «HR-панель». **Frozen Phase-7 words and `WORKER_TAGS`/`BAT_TAGS`/period tags (`УСІ`, `РАНОК`, `ДЕНЬ`, `ВЕЧІР`, `EVE`…) are exempt** — tags are compared as values (`WORKER_TAGS` + its tag→slug map in `tabs/worklogs/WorkerPicker.tsx:5,21`; period tags in `WorkLogsTab.tsx:21`) |
| 16 | Emoji used as icon | lucide per `reference/icons.md`; emoji inside a Ukrainian sentence (e.g. «…Усі на заводі! 🎉») is simply deleted |
| 17 | Per-callsite Button color overrides (`className="border-info text-info…"`, `!bg-danger/15 !text-danger…`, `border-success text-success…`, `border-transparent bg-surface-raised…`) | delete the override; pick the variant that matches intent (`outline`→neutral outline, danger intent→`variant="danger"` or `ghost` + `text-danger` for text-only) |

**Do not change literal strings that are compared somewhere.** Before
renaming any string literal, grep it; if it appears in a comparison, a map
key, or a store, it is data — leave it (the known cases are the frozen
registry and the WorkLogsTab tags).

### B2. Emoji-removal notes beyond straight icon swaps

- `DirectorDashboard.tsx` `TABS` labels (`📊 Головна` …): drop emoji now,
  keep wording; Phase 2 replaces this strip with the sidebar.
- `ForemanDashboard.tsx` `TABS` (`📋 Явка` …): drop emoji; icons return as
  lucide in Phase 4's rebuild.
- `LiveShiftsPanel.tsx` status chips (`✅ ЗБЕРЕЖЕНО` …): text-only chips now
  («Збережено», «Відкрито», «Не починав») with existing tone classes; dots
  arrive in Phase 3.
- Status/step icons that were giant emoji (`ForemanConfirm` 🔐✅❌,
  `WorkerInfoModal` 👤): lucide at `size={40}` inside a
  `flex h-16 w-16 items-center justify-center rounded-full bg-surface-raised`
  circle.
- `WarehouseApp.tsx:103` placeholder `"🔍 Пошук матеріалів..."` → plain
  `"Пошук матеріалів..."` (decorative Search icon appears in Phase 2's shell
  adoption, not inside a placeholder string).
- `director/widgets/SpecializationsPanel.tsx` (the audit-added dictionary
  panel): header `🧰 Довідник посад` → «Довідник посад» (emoji dropped;
  CardHeader treatment lands in Phase 3), button `➕ Додати` → «Додати».
- `director.utils.ts` `REASON_LABELS` emoji: **leave in Part B** (data-borne;
  Phase 3 owns that change — see icons.md footnote).

### B3. Sweep checklist (every file, in this order)

For each file: apply B1/B2, then run the file-local grep
`grep -nE "font-black|font-bold|transition-all|rounded-\[|text-\[1?[0-9]px\]|text-\[2[0-2]px\]" <file>`
→ expected 0 (exceptions marked).

1. `components/ui/*` — done in Part A; re-grep only.
2. `MobileAuth/MobileAuth.tsx`, `MobileAuth/components/Dashboard.tsx`,
   `AdminDashboard.tsx`, `PrintModal.tsx`
3. `features/auth/components/AuthForms.tsx` (ALL-CAPS ghost labels →
   sentence case: «Увійти за допомогою email», «Новий співробітник?
   Реєстрація», «Повернутися до телефону», «Вже реєструвались? Вхід»)
4. `features/staff/PrintPanel.tsx`, `RegisterWorkerPanel.tsx` (already clean;
   grep-verify)
5. `TabletApp/screens/kioskStyles.ts` — **only inside the const class
   strings** (rows 1–3, 13); sizes/arbitrary widths exempt (conventions §6).
   Then `TabletApp/screens/*.tsx` (QrScreen, RoleSelectScreen,
   PrintOptionsScreen, PrintStatusScreen) — rows 1–3, 13; kiosk type sizes
   (`text-4xl`+) and the `bg-white` QR wrapper exempt. `TabletApp.tsx`
   itself is a thin state router now — grep-verify only.
6. `TabletApp/components/ForemanLogin.tsx`, `ForemanConfirm.tsx`,
   `ReadOnlyShift.tsx`
7. `TabletApp/components/ForemanDashboard.tsx`, `tabs/AttendanceTab.tsx`,
   `tabs/WorkLogsTab.tsx`, `tabs/worklogs/*.tsx` (tags exempt per row 15)
8. `TabletApp/components/modals/*.tsx` (7 files; `WorkerInfoModal` loses its
   `!important` overrides per row 17)
9. `TabletApp/components/DirectorDashboard.tsx`, `director/*.tsx`,
   `director/widgets/*.tsx`
10. `TabletApp/components/WarehouseApp.tsx`, `HRDashboardDirect.tsx`
11. `TabletApp/components/ShopDashboard.tsx` — rows 1–3 and 16 only (type
    sizes exempt); the ALL-CAPS status strings
    `ОНОВЛЕННЯ ДАНИХ / ВИРОБНИЦТВО АКТИВНЕ / ЗМІНУ ЗАКРИТО` become sentence
    case + CSS `overline`-style treatment in Phase 5, **not here** (they are
    compared nowhere — verify with grep, then still leave to Phase 5 which
    owns that screen's rebuild).

### B4. Definition of Done (whole phase)

```bash
cd Frontend
npm run lint && npm test && npm run build

# All expected 0 (excluding conventions §6 exemption files/lines):
grep -rnE "font-black|font-bold" src/ | grep -v node_modules | wc -l
grep -rn "transition-all" src/ | wc -l
grep -rnE "rounded-\[" src/ | wc -l
grep -rnE "text-\[1?[0-9]px\]|text-\[2[0-2]px\]" src/ | grep -v ShopDashboard | wc -l
grep -rnE "rounded-(xl|2xl|3xl)\b" src/ | wc -l
# Emoji as icons (management + foreman screens; REASON_LABELS excluded):
grep -rnP "[\x{1F300}-\x{1FAFF}\x{2600}-\x{27BF}]" src/ | grep -v "director.utils" | wc -l
```

Lighthouse: all nine routes (this phase touches everything) — A11y 100,
CLS 0, Perf ≥ baseline−2, no NO_FCP. Both themes, three widths, with special
attention to: the foreman segmented control (now the sliding Tabs), every
modal, the worker cabinet.

### Handoff

Phase 1 assumes: `ease-swift`, `shadow-1..3`, `rounded-sm/md/lg`, `.overline`,
`.tnum` exist; Button/Input/Select/Modal restyled; no emoji in management
JSX; Inter loads.
