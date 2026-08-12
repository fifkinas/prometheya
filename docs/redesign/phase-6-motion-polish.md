# Phase 6 — Motion & polish pass

**Goal:** finish the motion catalog (stagger, WS row flash), sweep the last
mechanical debt, re-run the full Lighthouse audit, and update the docs so the
repo describes the system that now exists.

Load: `conventions.md`, this file.

Files touched — edited: `Frontend/src/index.css`,
`features/control-panel/sections/widgets/{LiveShiftsPanel,MainTab}.tsx`,
`docs/lighthouse-baseline.md`, `docs/frontend.md`. Verified-only: everything
else.

---

## 1. List stagger (first mount only)

`index.css`, animations section — add:

```css
/* List entrance: items 1–8 rise with a 25 ms step; anything later appears
   instantly. First mount only — a refetch must never replay the entrance. */
.stagger-item {
  animation: rise 0.2s cubic-bezier(0.16, 1, 0.3, 1) backwards;
}
```

Apply in exactly two lists (more is noise): the Control Panel worker-card
grid (MainTab roster) and the LiveShiftsPanel rows:

```tsx
className={`stagger-item ...existing`}
style={{ animationDelay: `${Math.min(index, 8) * 25}ms` }}
```

First-mount guard: compute `const entranceRef = useRef(true)` →
`useEffect(() => { entranceRef.current = false }, [])`, and only attach
`stagger-item` while `entranceRef.current` is true on the initial render
(state-based: `const [entrance] = useState(true)` pattern is unnecessary —
simplest compliant form: `const [entrance, setEntrance] = useState(true);
useEffect(() => setEntrance(false), []);` and gate the class on `entrance`).
Reduced motion: the global kill freezes `rise` — no JS needed.

## 2. WS row flash

`index.css`:

```css
/* One-shot highlight when a dashboard row changes under live updates. */
@keyframes row-flash {
  0% { background-color: color-mix(in srgb, var(--p-accent) 8%, transparent); }
  100% { background-color: transparent; }
}
[data-flash="true"] {
  animation: row-flash 0.6s ease-out;
}
```

Wiring (LiveShiftsPanel only — the roster's identity is not cheaply
derivable; skip it per conventions):

```tsx
// submitted_at is the row's own change marker; remember the previous value
// and flash for one render cycle when it moves.
const prevRef = useRef<Record<number, string>>({});
useEffect(() => {
    const next: Record<number, string> = {};
    for (const s of liveShifts) next[s.foreman_id] = s.submitted_at;
    prevRef.current = next;
}, [liveShifts]);
// per row:
const flashed = prevRef.current[s.foreman_id] !== undefined
    && prevRef.current[s.foreman_id] !== s.submitted_at;
<div data-flash={flashed || undefined} ...>
```

(background-color animation — the sanctioned exception, conventions §3.)

## 3. Final sweeps (expected 0 unless noted)

```bash
cd Frontend
grep -rn "transition-all" src/
grep -rnE "font-black|font-bold" src/
grep -rnE "rounded-\[" src/                        # kiosk consts exempt if any remain
grep -rnE "duration-(75|150|500|700|1000)" src/
grep -rnP "[\x{1F300}-\x{1FAFF}\x{2600}-\x{27BF}]" src/
grep -rn "uppercase" src/ | grep -v "text-transform"  # only .overline in index.css + TV headings
grep -rn "alert(\|confirm(" src/ --include="*.tsx"     # 0 — useToast/useConfirm only
```

Fix every hit or add it to conventions §6 with a reason (adding requires the
reason to survive review — prefer fixing).

## 4. Reduced-motion manual pass

OS setting on (Windows: Settings → Accessibility → Visual effects →
Animation off), then per route: `/` `/tablet` `/foreman-dashboard`
`/control-panel` `/warehouse` `/hr-dashboard` `/tv` — no movement anywhere;
count-up snaps; ring/pulse dots static; sheets appear in place. Then OS
setting off — everything animates once, nothing loops except the three
sanctioned infinites.

## 5. Re-baseline + docs

1. Full Lighthouse audit, all nine routes, per `docs/lighthouse-baseline.md`
   procedure. Bars: A11y 100 and CLS 0 everywhere, Perf within −2 of the
   old table (better is expected — the font is now local and the emoji
   glyph fallbacks are gone).
2. Rewrite the **Current** table in `docs/lighthouse-baseline.md` with the
   new numbers and today's date; keep the history section.
3. `docs/frontend.md` — update the *Design system* section: add the radius
   scale (8/12/16), `ease-swift`, `shadow-1..3` (+ their `--p-shadow-*`
   parity tokens), `.overline`/`.tnum`, the self-hosted Inter note, the
   dot+label status-chip pattern, StatCard/useCountUp/ConnectionBadge/
   AppShell in the primitives paragraph, and the motion rules summary
   (transform/opacity only, duration-100/200/300, NO_FCP rule unchanged).
4. Tick the final checkbox in `docs/redesign/README.md`.

## 6. Definition of Done

```bash
cd Frontend && npm run lint && npm test && npm run build
```

plus the §3 grep block clean, the §4 manual pass done, the new baseline
committed, and `docs/frontend.md` updated in the same change.

### Handoff

Phase 7 (language data migration) is independent of this phase's changes and
runs last.
