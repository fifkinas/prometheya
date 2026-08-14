# Phase 4 — Foreman panel

**Goal:** the tablet workflow gets its final shape — sticky bottom action
bar (thumb reach), the real `Tabs` primitive instead of two hand-rolled
strips, 56 px attendance rows with a `Switch`, and bottom-sheet modals.
Offline queue and shift logic untouched.

Load: `conventions.md`, this file, `reference/icons.md`,
`reference/strings.md`.

Files touched — edited: `TabletApp/components/ForemanDashboard.tsx`,
`tabs/AttendanceTab.tsx`, `tabs/WorkLogsTab.tsx`,
`tabs/worklogs/{WorkerPicker,BatteryPicker,HistoryList}.tsx`,
`modals/{ConfirmModal,AbsenceModal,AdvancedFiltersModal,WorkerInfoModal,WorkLogHistoryModal}.tsx`,
`store/useForemanStore.ts` (only if a type needs export). **Do not touch:**
`useForemanDashboard.ts` logic, `useTabletCore.ts`, IndexedDB queue, WS code.

---

## 1. ForemanDashboard shell (replace the render, keep the hooks)

Structure top-to-bottom (inside the existing `max-w-[900px]` column):

```tsx
return (
    <div className="flex min-h-screen w-full justify-center overflow-x-hidden bg-canvas font-sans">
        <div className="box-border flex w-full max-w-[900px] flex-col gap-4 px-3 pt-4 sm:px-6 sm:pt-6 animate-rise pb-24">

            <ConfirmModal ... />       {/* unchanged wiring */}
            <AbsenceModal ... />       {/* unchanged wiring */}

            <PageHeader
                title="Панель бригадира"
                actions={
                    <>
                        {permissions.includes('access_control_panel') && (
                            <Button variant="ghost" size="sm" onClick={() => navigate('/control-panel')}>
                                <SlidersHorizontal size={16} aria-hidden="true" />
                                Панель керування
                            </Button>
                        )}
                        <Button variant="ghost" size="icon" aria-label="Вийти" onClick={onLogout}>
                            <LogOut size={20} aria-hidden="true" />
                        </Button>
                    </>
                }
            />

            <Tabs
                tabs={TABS}
                active={foremanStep}
                onChange={(id) => setForemanStep(id as ForemanStep)}
            />

            <TabPanel id="ATTENDANCE" active={foremanStep}><AttendanceTab ... /></TabPanel>
            <TabPanel id="WORK_LOGS" active={foremanStep}><WorkLogsTab /></TabPanel>
            <TabPanel id="PRINT" active={foremanStep}><PrintPanel foremanCode={foremanCode} /></TabPanel>
            <TabPanel id="STAFF" active={foremanStep}><RegisterWorkerPanel /></TabPanel>
        </div>

        {/* Sticky action bar — state + action as one unit, in thumb reach. */}
        <div className="fixed inset-x-0 bottom-0 z-20 border-t border-line bg-surface/90 backdrop-blur pb-[env(safe-area-inset-bottom)]">
            <div className="mx-auto flex h-16 w-full max-w-[900px] items-center justify-between gap-3 px-3 sm:px-6">
                <span className="flex items-center gap-1.5 text-sm font-semibold text-ink-muted">
                    <span
                        aria-hidden="true"
                        className={`h-1.5 w-1.5 rounded-full ${state.shiftStatus === 'closed' ? 'bg-success' : 'bg-accent'}`}
                    />
                    {state.shiftStatus === 'closed' ? 'Зміна: закрита' : 'Зміна: чернетка'}
                </span>
                <Button
                    variant={state.shiftStatus === 'closed' ? 'danger' : 'primary'}
                    size="sm"
                    className="px-6"
                    onClick={() => setModalConfig({ show: true, type: state.shiftStatus === 'closed' ? 'overwrite' : 'initial' })}
                >
                    <Save size={16} aria-hidden="true" />
                    {state.shiftStatus === 'closed' ? 'Перезаписати зміну' : 'Зберегти зміну'}
                </Button>
            </div>
        </div>
    </div>
);
```

`TABS` becomes (icons inline in the label node; wording unchanged):

```tsx
const TABS = [
    { id: 'ATTENDANCE', label: <><ClipboardCheck size={16} aria-hidden="true" />Явка</> },
    { id: 'WORK_LOGS', label: <><Hammer size={16} aria-hidden="true" />Виробіток</> },
    { id: 'PRINT', label: <><Printer size={16} aria-hidden="true" />Друк</> },
    { id: 'STAFF', label: <><Users size={16} aria-hidden="true" />Штат</> },
];
```

Notes: `pb-24` on the column keeps content clear of the fixed bar (CLS 0);
`fixed` + `env(safe-area-inset-bottom)` handles tablet home bars. On-screen
keyboard: the bar stays fixed; the focused input scrolls into view above it —
verify on the real tablet, and if the keyboard overlaps the focused hours
input, add `scroll-mb-24` to the row container (that is the prescribed fix).

## 2. AttendanceTab

Keep the filter/search logic and virtual structure; replace presentation:

- The «Статус» presence pair (`Присутні`/`Відсутні` raw buttons) becomes a
  two-item `Tabs` strip (id `present`/`absent`) — same handlers.
- Filter chips: `rounded-full border border-line px-3 py-1.5 text-sm
  font-semibold text-ink-muted aria-pressed:…` with selected state
  `border-accent/30 bg-accent/10 text-accent-text`; the «Всі фільтри» chip
  gets `SlidersHorizontal size={14}`.
- Search input → `Input` primitive with a `Search size={16}` icon rendered
  by a wrapping relative div (icon `absolute left-4`, input `pl-11`).
- Worker row (replace the row markup): container
  `flex min-h-[56px] items-center gap-3 rounded-md border border-line
  bg-surface px-3` —
  1. `Info` icon `ghost icon` Button (`aria-label` «Картка працівника: …»);
  2. name block: `text-base font-semibold text-ink` + spec chip
     `rounded-full bg-surface-raised px-2 py-0.5 text-xs text-ink-muted`;
  3. hours box (present only): the existing number input + minutes select,
     restyled `Input inputSize="sm"` / `Select selectSize="sm"` with
     `tnum text-center`, aria labels unchanged;
  4. right: **`Switch`** bound to `record.isPresent` →
     `toggleAttendance(worker.id)`; absent workers show the reason chip
     (tone mapping per strings.md absence.* rows) left of the switch.
- The 110×36 px status chip button is deleted — the Switch + chip replace it.
  «ПРИСУТНІЙ/ВІДСУТНІЙ» caps text dies with it (chips are «Присутній» /
  «Відсутній» or the concrete reason).

## 3. WorkLogsTab

The tab is split across `WorkLogsTab.tsx` + `tabs/worklogs/` subcomponents.
Keep the three-step flow, selection-by-Button-variant model, tags frozen
(conventions §5). Changes only: numbered section labels become `overline`
headers with the number — «1. Працівник» (`worklogs/WorkerPicker.tsx:35`) →
«1 · Працівник», «2. Батарея» (`worklogs/BatteryPicker.tsx:30`) →
«2 · Батарея», «3. Процес та Кількість» (`WorkLogsTab.tsx:224`) →
«3 · Процес та кількість»; the big amount input keeps `h-[64px]`
(touch, sanctioned) but `rounded-lg text-3xl tnum`; «ДОДАТИ»
(`WorkLogsTab.tsx:264`) → «Додати» (`variant="primary" size="lg"`); history
card (`worklogs/HistoryList.tsx`) via `Card` + `EmptyState`
(«Пусто» → «Записів ще немає»).

## 4. Modals → sheets

| Modal | Change |
|---|---|
| `AbsenceModal` | already `placement="bottom" chrome={false}` — restyle inner frame to `rounded-lg border border-line bg-surface/95 backdrop-blur-xl`, reason buttons `h-14 text-base font-semibold` with tone text classes, «Скасувати» separate `Button variant="secondary" size="lg"` |
| `ConfirmModal` (shift close) | add `placement="bottom"`; delete the giant `?`; title «Підтвердження» stays; body wording unchanged; raw buttons → `Button variant={overwrite ? 'danger' : 'primary'} size="lg"` «Так, відправити» / `Button variant="secondary" size="lg"` «Ні, скасувати» (fixes the `text-ink`-on-danger contrast bug) |
| `AdvancedFiltersModal` | add `placement="bottom"`; footer «ГОТОВО» → «Готово» `variant="secondary"`, override deleted |
| `WorkerInfoModal` | keep centered; 👤 → `User` in the icon circle (Phase 0 pattern); buttons «Закрити» `secondary` / «Видалити працівника» `danger` — the `!important` overrides died in Phase 0 |
| `WorkLogHistoryModal` | keep centered; Badge «БРАК» → «Брак»; delete Button stays `outline sm` |

Tripwire: `Modal.test` asserts `items-end` for bottom placement — the
primitive provides it; do not fork sheet styling.

## 5. Definition of Done

```bash
cd Frontend && npm run lint && npm test && npm run build
grep -n "role=\"tablist\"" src/TabletApp/components/ForemanDashboard.tsx src/TabletApp/components/tabs/AttendanceTab.tsx  # 0 (both use the Tabs primitive now)
grep -rn "ПРИСУТНІЙ\|ВІДСУТНІЙ" src/  # 0
```

Manual (tablet size 820×1180, both themes): sticky bar clears the home
indicator; keyboard does not cover the focused hours input; Switch toggles
mark attendance; absence flow (switch off → sheet → reason chip) works;
airplane-mode save still queues and retries (numbered check: devtools
offline → «Зберегти зміну» → toast «Збережено локально!» → online → auto
retry). Lighthouse `/foreman-dashboard`.

### Handoff

Phase 5 assumes: PageHeader in use; sticky-bar pattern established; all
foreman modals are sheets or primitive-clean.
