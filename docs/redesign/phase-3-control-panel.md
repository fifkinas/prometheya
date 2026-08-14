# Phase 3 — Control Panel content

**Goal:** the Огляд section becomes the quiet instrument panel — StatCards
with count-up, restyled live-shifts and roster, token-clean tables in Склад
and HR, EmptyState in the Журнал. All data comes from the existing
`DashboardData` fields — **no new endpoints, no invented numbers**.

Load: `conventions.md`, this file, `reference/icons.md`,
`reference/strings.md`.

Files touched — created: `Frontend/src/components/ui/StatCard.tsx`,
`Frontend/src/hooks/useCountUp.ts`, `Frontend/src/hooks/useCountUp.test.ts`.
Edited: `components/ui/index.ts`, everything under
`features/control-panel/sections/` (`widgets/StatsRow.tsx`,
`widgets/LiveShiftsPanel.tsx`, `widgets/MainTab.tsx`,
`widgets/SpecializationsPanel.tsx`, `widgets/PhasesChart.tsx`,
`WarehouseTab.tsx`, `HRTab.tsx`, `BatteriesTab.tsx`,
`WorkerDossierModal.tsx`, `director.utils.ts`),
`ControlPanel.tsx` (AuditTab).

---

## 1. `useCountUp` (full listing)

`Frontend/src/hooks/useCountUp.ts`:

```ts
import { useEffect, useRef, useState } from 'react';

const DURATION_MS = 600;
/** Same curve as --ease-swift, evaluated numerically. */
const easeSwift = (t: number) => 1 - Math.pow(1 - t, 3);

const prefersReducedMotion = () =>
    typeof window !== 'undefined' &&
    window.matchMedia('(prefers-reduced-motion: reduce)').matches;

/**
 * Animates toward `target` from the previously rendered value, so a refetch
 * ticks (47 → 49) instead of replaying from zero. Returns `target`
 * immediately under reduced motion or in a hidden tab.
 */
export function useCountUp(target: number): number {
    const [value, setValue] = useState(target);
    const fromRef = useRef(target);
    const frameRef = useRef(0);

    useEffect(() => {
        if (target === fromRef.current) return;
        if (prefersReducedMotion() || document.hidden) {
            fromRef.current = target;
            setValue(target);
            return;
        }

        const from = fromRef.current;
        const start = performance.now();

        const tick = (now: number) => {
            const t = Math.min((now - start) / DURATION_MS, 1);
            const next = Math.round(from + (target - from) * easeSwift(t));
            setValue(next);
            if (t < 1) frameRef.current = requestAnimationFrame(tick);
            else fromRef.current = target;
        };

        frameRef.current = requestAnimationFrame(tick);
        return () => cancelAnimationFrame(frameRef.current);
    }, [target]);

    return value;
}
```

`useCountUp.test.ts` — required cases: returns target immediately when
`matchMedia` reports reduced motion (mock); animates monotonically toward a
larger target under fake rAF; starts from the previous value on a second
change; cancels on unmount (no act warnings). Model the rAF/matchMedia mocks
on `usePersistentState.test.ts` house style.

## 2. `StatCard` (full listing, barrel-exported)

```tsx
import type { ReactNode } from 'react';

import { Card } from './Card';
import { useCountUp } from '@/hooks/useCountUp';

export interface StatCardProps {
    label: string;                 // sentence case; .overline uppercases
    value: number | string;        // numbers animate; strings render as-is
    hint?: string;
    live?: boolean;
    tone?: 'default' | 'success' | 'danger';
    icon?: ReactNode;              // 16px lucide, optional
}

const toneClass = {
    default: 'text-ink',
    success: 'text-success',
    danger: 'text-danger',
} as const;

export function StatCard({ label, value, hint, live = false, tone = 'default', icon }: StatCardProps) {
    const numeric = typeof value === 'number';
    const animated = useCountUp(numeric ? value : 0);

    return (
        <Card padding="md" className="flex flex-col gap-1">
            <div className="flex items-center justify-between gap-2">
                <span className="overline">{label}</span>
                {live && <span aria-hidden="true" className="h-1.5 w-1.5 animate-pulse rounded-full bg-success" />}
                {icon}
            </div>
            <span className={`text-3xl font-semibold tracking-tight tnum ${toneClass[tone]}`}>
                {numeric ? animated.toLocaleString('uk-UA') : value}
            </span>
            {hint && <span className="text-sm text-ink-muted">{hint}</span>}
        </Card>
    );
}
```

## 3. Огляд — StatsRow rebuild

`sections/widgets/StatsRow.tsx` — replace the component body with four
StatCards in `grid grid-cols-2 gap-3 lg:grid-cols-4 lg:gap-4`, bound to
existing fields only:

| label | value | hint | tone |
|---|---|---|---|
| На зміні | `liveAttendance.filter(r => r.marks.some(m => m.is_present)).length` | `з ${workers.filter(w => !w.is_hidden).length} за списком` | default |
| Друк сьогодні | `analytics.global_trends.today` | «шт.» | default |
| Відсутні | `liveAttendance.filter(r => r.marks.length > 0 && !r.marks.some(m => m.is_present)).length` | — | `danger` when > 0 |
| Активні зміни | `liveShifts.filter(s => s.status === 'draft').length` | `з ${liveShifts.length} бригад` | default |

Props change from the old three-trend shape to
`{ data: DashboardData; live: boolean }` (pass `isLive` for the first card's
dot). The old «Останні 3 дні / За тиждень» trends move into the phases-chart
card header as two quiet `text-sm text-ink-muted` figures — they remain
visible, just not as top-level cards.

## 4. LiveShiftsPanel restyle

Card chrome per phase-0 tokens; each row `min-h-[56px]` flex with:
foreman name (`text-sm font-semibold text-ink`), «Оновлено: {t}» /
«Оновлень немає» (`text-xs text-ink-subtle`), status chip = dot + label
(strings from the Part-B change: «Збережено» success / «Відкрито» accent /
«Не починав» ink-subtle), and the existing eye-link to
`/read-only-shift/{id}` as a `ghost` icon Button with
`aria-label="Переглянути звіт"`. No emoji, no ALL-CAPS, `rounded-lg` card,
`rounded-md` rows.

## 5. MainTab layout + roster

Keep the data flow (`attendanceByName`, filters, memos) — re-skin only:

- Section order unchanged: StatsRow → chart card → [LiveShiftsPanel |
  print-matrix] grid → staff card → dictionary card (SpecializationsPanel,
  audit D-5) → rates card → broadcast card.
- Every section card: `Card` primitive, `CardHeader` with lucide icon per
  icons.md (`TrendingUp` Динаміка, `Printer` Матриця друку, `Users`
  Персонал, `Wallet` Ставки, `Megaphone` Розсилка) — sentence-case titles:
  «Динаміка по фазах (сьогодні)», «Матриця друку», «Персонал та явка»,
  «Ставки зарплати», «Розсилка цеху».
- Worker cards: `Card interactive` (hover raise comes from the primitive),
  name `text-sm font-semibold`, attendance badge → dot+label chip, conflict
  flag `AlertTriangle size={14}` + «Конфлікт даних» in `text-danger text-xs`,
  «Відмітив: {name}» stays `text-xs text-ink-subtle`.
- Absence filter chips: keep the four-filter model, restyle to
  `rounded-full border px-3 py-1 text-sm font-semibold` with the existing
  tone classes; `aria-pressed` on each.
- Stealth section: `EyeOff size={16}` + «Стелс-відділ» section title
  (current text «🕵️‍♂️ Стелс Відділ», `widgets/RosterPanel.tsx:316`).
- `widgets/SpecializationsPanel.tsx` (director-managed posts dictionary,
  audit D-5): header → `CardHeader` with `Briefcase size={16}` +
  «Довідник посад» (Phase 0 already dropped the 🧰/➕ emoji); rows
  `rounded-md border border-line bg-canvas`; name `font-semibold`
  (`line-through` when retired stays); Badge tones and «Повернути»/«Вивести»
  buttons stay. **Keep the query/mutation wiring untouched** — the
  `staffKeys.specializations()` prefix invalidation is what refreshes the
  assignable dropdowns everywhere.
- Broadcast buttons: `variant="secondary"` with `Megaphone`/`Volume2` icons —
  the info-blue filled button dies (one accent rule).
- `REASON_LABELS` in `sections/director.utils.ts:5-10`: strip the emoji —
  values become `'Лікарняний'`, `'Відпустка'`, `'Відгул'`, `'Прогул'`
  (keys `sick`/`vacation`/`personal`/`truancy` are stored values — never
  touch them; `personal` already carries no emoji).

## 6. PhasesChart

Keep recharts and the CSS-var reads. Set `animationDuration={400}` and
`isAnimationActive={!window.matchMedia('(prefers-reduced-motion: reduce)').matches}`
(compute once outside render). Bar fill `var(--p-accent)`, radius
`[6, 6, 0, 0]`, grid stroke `var(--p-line)`, tooltip inline styles → tokens
already; verify both themes.

## 7. Склад + HR tables, Батареї, Журнал

- `WarehouseTab.tsx`: header buttons become `Button` (`secondary sm` «Додати
  матеріал» + `ghost sm` «Перейти у WMS»); write actions («Прийом»,
  «Видача», edit pencil) render only when
  `permissions.includes('manage_warehouse')` (prop threaded from
  ControlPanel). Stock value `text-3xl font-semibold tnum`; low-stock =
  value in `text-danger` + dot, never a full red card.
- `HRTab.tsx`: five Metric cards → `StatCard` (tone via existing mapping);
  absentee cards keep layout, reason `Badge` tones unchanged; «…Усі на
  заводі! 🎉» → «Сьогодні відсутніх немає» via `EmptyState`.
- `BatteriesTab.tsx`: battery buttons → `Card interactive` inside buttons;
  Badge «Активна»/«Архів» sentence case.
- `AuditTab` (in `ControlPanel.tsx`): empty state →
  `<EmptyState icon={<ShieldCheck size={20} aria-hidden="true" />} title="Журнал порожній" />`;
  rows keep the `border-l-4` accent (danger for «Видалення», info otherwise),
  `User size={14}` replaces 👤, `rounded-md`.
- `WorkerDossierModal.tsx`: all raw inputs/selects/buttons → `Input`,
  `Select`, `Button` primitives (footer: `Button variant="primary"`
  «Зберегти» + `Button variant="danger"` «Видалити»); reason select options
  from the de-emoji'd `REASON_LABELS`; the Phase-1 elite Switch stays where
  Phase 1 put it. The specialization dropdown is **server-driven** (audit
  W-4: `useQuery(staffKeys.specializations())`, first option «Без посади»,
  plus the «(не активна)» fallback entry when the held value is absent from
  the dictionary) — restyle it to `Select`, keep that data flow, never
  reintroduce a static list. Sentence case everywhere; frozen Phase-7
  strings byte-identical («За 1 Пайку» etc. — only their casing context,
  not words).

## 8. Definition of Done

```bash
cd Frontend && npm run lint && npm test && npm run build
grep -rn "refetchInterval: 120_000" src/features/control-panel/  # exactly 1 (invariant 24)
grep -rnP "[\x{1F300}-\x{1FAFF}\x{2600}-\x{27BF}]" src/features/control-panel/ src/hooks/  # 0
```

`useCountUp` tests green. Lighthouse `/control-panel`: A11y 100, CLS 0 (fixed
chart-box height must survive the restyle). Manual: skeleton-free first paint
(FullScreenLoader only during auth), count-up ticks on a live update (open a
foreman tab, save a shift, watch «На зміні»/«Друк сьогодні» tick, row
updates), both themes, 390/820/1440.

### Handoff

Phase 4 assumes: StatCard + useCountUp exist and are barrel-exported;
dot+label chip pattern established; `REASON_LABELS` has no emoji.
