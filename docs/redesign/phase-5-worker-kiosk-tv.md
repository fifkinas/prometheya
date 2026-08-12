# Phase 5 — Worker cabinet, kiosk, confirm screens, TV

**Goal:** the four "device" surfaces get their final look: phone cabinet on
StatCards, kiosk with a QR refresh ring, confirm/read-only screens on
primitives, and a true-black TV leaderboard. The NO_FCP rule rules this
phase: `/tablet` and `/foreman-confirm` must paint content on frame one.

Load: `conventions.md`, this file, `reference/icons.md`,
`reference/strings.md`.

Files touched — edited: `MobileAuth/MobileAuth.tsx`,
`MobileAuth/components/{Dashboard,AdminDashboard,PrintModal,StaffCard}.tsx`,
`TabletApp/screens/{QrScreen,RoleSelectScreen,PrintOptionsScreen,PrintStatusScreen}.tsx`,
`TabletApp/screens/kioskStyles.ts`,
`TabletApp/components/{ForemanLogin,ForemanConfirm,ReadOnlyShift,ShopDashboard}.tsx`,
`Frontend/src/index.css` (TV override + ring keyframe only).
**Do not touch:** `useTabletCore.ts` logic, `useKioskSocket.ts`, QR/WS flow,
`kioskViewport.ts`. (`TabletApp.tsx` is a thin state router since the audit's
kiosk rework — it should need no edits; the kiosk UI lives in `screens/`.)

---

## 1. Worker cabinet (`Dashboard.tsx`)

Replace the local `Stat` component with the barrel `StatCard`:
big stat «Етикеток за сьогодні» → StatCard with a local override
`value` class `text-5xl` (add `size?: 'md' | 'lg'` prop to StatCard: `lg` →
`text-5xl`; update the Phase-3 listing accordingly — sanctioned extension);
the two small cards «Минула зміна» / «Середнє (7 днів)» → StatCard `md` with
the trend Badge (`▲/▼` glyphs stay) rendered in the `hint` slot as a Badge.
`"-"`-string values from the API render as «—» (StatCard accepts strings).
Greeting block: «З поверненням,» `overline`; name `text-2xl font-semibold
tracking-tight`; keep Badge «Табельний № …» accent tone. Buttons: print
`Button size="xl"` with `Printer size={20}`; logout `ghost`.

`MobileAuth.tsx`: sub_admin panel-link button gets
`ClipboardCheck size={16}` + «Відкрити панель бригадира» (emoji died in
Phase 0). Error state: keep `EmptyState` + «Спробувати ще раз».

`AdminDashboard.tsx`: header pill → Badge accent («SUB ADMIN…» →
«Бригадир · ID {n}» / «Керівник»); worker cards (extracted to
`components/StaffCard.tsx`) → `Card padding="md"` (`rounded-lg` via
primitive); rates block labels frozen (Phase-7 words — «Пайка (1 шт)» /
«Сварка (1 шт)» sit in `StaffCard.tsx:8-9`); analytics card accent border
dies (`border-line`, `CardHeader` with `TrendingUp`); «Завантажити EXCEL» →
«Завантажити Excel» `variant="primary"`. The staff dropdown keeps
`ASSIGNABLE_SPECIALIZATIONS` from `@/lib/roles` (static by owner decision —
see the audit ledger; a 422 on a retired post is the accepted UX there).

## 2. Kiosk (`TabletApp/screens/`)

The const class strings in `screens/kioskStyles.ts` stay hand-rolled
(conventions §6) — Phase 0 already normalized weight/radius/transition
inside them. This phase edits the screen components:

1. **Layout** (`screens/QrScreen.tsx`): on `lg:` the QR screen becomes a
   two-panel grid (`lg:grid lg:grid-cols-[2fr_3fr] lg:items-center
   lg:gap-10`): left — the QR card; right — three numbered steps. Below `lg`
   the current centered column stays. Steps markup (right panel), Ukrainian
   verbatim:

```tsx
<ol className="flex flex-col gap-5" aria-label="Як увійти">
    {[
        ['1', 'Відскануйте QR-код камерою телефона'],
        ['2', 'Підтвердіть імʼя у застосунку'],
        ['3', 'Друкуйте етикетки з планшета'],
    ].map(([n, text]) => (
        <li key={n} className="flex items-center gap-4">
            <span aria-hidden="true" className="flex h-10 w-10 shrink-0 items-center justify-center rounded-full bg-surface-raised text-base font-semibold text-accent-text">{n}</span>
            <span className="text-xl text-ink">{text}</span>
        </li>
    ))}
</ol>
```

2. **QR refresh ring** — an SVG ring around the QR card showing time until
   the 90 s reissue. Purely presentational, driven by CSS animation restarted
   when the `wsSessionId` prop changes (no new timers, no touching
   `useTabletCore`/`useKioskSocket`):

```tsx
{/* key restarts the CSS animation on each new QR session */}
<svg key={wsSessionId} viewBox="0 0 100 100" aria-hidden="true"
     className="pointer-events-none absolute -inset-3 h-auto w-auto">
    <circle cx="50" cy="50" r="48" fill="none" stroke="var(--p-line)" strokeWidth="1.5" />
    <circle cx="50" cy="50" r="48" fill="none" stroke="var(--p-accent)" strokeWidth="1.5"
            strokeLinecap="round" strokeDasharray="301.6"
            className="qr-ring" transform="rotate(-90 50 50)" />
</svg>
```

   In `index.css` (inside the animations section at the end, **not** inside
   any theme block):

```css
/* Kiosk QR ring: drains over the QR reissue interval. Duration must equal
   QR_REFRESH_MS in useKioskSocket.ts (90 s) — change both or neither. */
@keyframes qr-ring-drain {
  from { stroke-dashoffset: 0; }
  to { stroke-dashoffset: 301.6; }
}
.qr-ring {
  animation: qr-ring-drain 90s linear forwards;
}
```

   (Global reduced-motion kill freezes it — acceptable; the ring is
   decorative.) The QR wrapper (`QrScreen.tsx:18`, `rounded-3xl bg-white`
   pre-sweep) gains `relative` and keeps `bg-white`.

3. Headings (`QrScreen.tsx`): «Відскануйте QR-код з телефона» → `text-2xl
   font-semibold tracking-tight`; the offline banner «Очікування сервера…»
   (currently `text-6xl font-black uppercase` + `animate-pulse`) → `text-2xl
   font-semibold text-danger` with a `Spinner size="sm"`.
4. **Entry animation:** every kiosk screen keeps `animate-rise` only. Grep
   `TabletApp/screens/` for `animate-fade-in` → must be 0.

## 3. ForemanLogin + ForemanConfirm

`ForemanLogin.tsx`: **entry animation first** — the page wrapper (line ~36)
uses `animate-fade-in-up`, which is the NO_FCP pattern on a page-level
entry (conventions §3): change it to `animate-rise`. The two raw binding
`<a>` Telegram links (`tg://resolve…` and `telegram.me/…`, lines ~117/123)
→ `Button` visuals via `asChild`-style: keep `<a>` but give it exactly the
primary/secondary `lg` class recipe (copy from Button.tsx — do not nest a
button in a link); icons `Smartphone`/`Globe` 16, replacing the 📱/🌐
emoji. The third `<a>` (WAITING state, `t.me/…` with the inline Telegram
SVG) keeps its SVG — restyle its classes to the neutral outline recipe
only. PIN inputs keep their `tracking-[0.3em]/[0.5em]` (deliberate PIN
spacing — exempt). Headings sentence case.

`ForemanConfirm.tsx`: **four** emoji states → icon circles (the audit's F-9
added a `denied` state): 🔐 prompt → `ShieldQuestion`, ✅ success →
`CheckCircle2`, 🚫 denied → `Ban`, ❌ error → `XCircle`, each at
`size={40}` in the Phase-0 circle pattern, tone-colored; status-tinted
`border-2` stays (it already covers `denied`); «Так, це я — дозволити»
`variant="success" size="lg"`, «Ні, заблокувати» `variant="danger"
size="lg"` (the `text-danger`-override secondary dies). Wording of all four
states stays byte-identical. Entry stays `animate-rise`.

## 4. ReadOnlyShift

Document layout: `PageHeader` with «Звіт № {id}» + close `ghost icon` X;
author bar → `Card` with `FileText size={16}`; sections «Явка» /
«Виробіток» get `overline` headers with `ClipboardCheck`/`Hammer` 16;
attendance rows keep the `border-l-4` presence coloring but `rounded-md
bg-surface`; complaint sheet: textarea via a labeled `<textarea>` styled
`w-full rounded-md border border-line bg-surface-raised p-3 text-base`,
buttons «Відправити скаргу» `variant="danger" size="lg"` /
«Скасувати» `secondary size="lg"` (raw buttons die). All caps died in
Phase 0.

## 5. TV (`ShopDashboard.tsx`)

1. **True black, one theme.** In `index.css`, after the light-theme block
   (outside both theme blocks — `theme.test.ts` slices stop at each block's
   first `}`, and this adds no `:root`):

```css
/* The shop-floor TV: OLED true black, always dark regardless of the theme
   toggle. Scoped by the route root's data attribute, not a theme. */
[data-screen="tv"] {
  --p-canvas: #000000;
  --p-surface: #0a0a0c;
  --p-surface-raised: #121216;
  --p-line: #1f1f26;
}
```

   Root div of ShopDashboard gains `data-screen="tv"`.
2. Layout order unchanged (header / leaderboard / crew+countdown). Type
   scale (exempt from the sweep, restated): clock `text-7xl font-semibold
   tnum`; page title `text-2xl font-semibold tracking-tight` («Прометея —
   дашборд цеху»); status pill: dot (12 px) + label `text-3xl font-semibold`
   — strings become sentence case: «Оновлення даних…» / «Виробництво
   активне» / «Зміну закрито». The three labels live in the status map at
   `ShopDashboard.tsx:20-22`, which feeds both the visible pill and the
   invisible width-reserving sizer (see the comment above it) — rename in
   the map only, keep the sizer mechanism; section headings `overline` scaled up
   (`text-base` + `tracking-[0.08em] uppercase font-semibold
   text-ink-subtle` written literally — `.overline` is 11 px, too small
   here); leader totals `text-6xl font-semibold tnum`; countdown card keeps
   the gradient but `rounded-lg`.
3. 🏆/👷 → `Trophy`/`Users` `size={28}` beside the headings; rank badges
   keep `h-16 w-16` circles (`bg-surface-raised`, top-3 get
   `text-accent-text`); «ПРАЦЮЄ» chip → dot + «Працює».
4. **Crossfade on data change:** wrap the leaderboard list in a keyed
   container `key={leaders.map(l => l.full_name + l.today_total).join('|')}`
   with `animate-fade-in-up` (overlay-level fade allowed — the page painted
   long ago). 15 s polling stays.

## 6. Definition of Done

```bash
cd Frontend && npm run lint && npm test && npm run build
grep -rn "animate-fade-in" src/TabletApp/screens/ src/TabletApp/components/ForemanConfirm.tsx src/TabletApp/components/ForemanLogin.tsx  # 0
grep -rnP "[\x{1F300}-\x{1FAFF}\x{2600}-\x{27BF}]" src/MobileAuth/ src/TabletApp/  # 0
```

Lighthouse `/`, `/tablet`, `/foreman-confirm`, `/tv`: **no NO_FCP**, A11y
100, CLS 0. Manual: kiosk ring drains and resets with each QR; TV readable
at distance (leader rows ≥64 px tall at 1080p); worker cabinet count-up on
refresh; both themes on `/` (TV is single-theme by design).

### Handoff

Phase 6 assumes: all nine routes are on the new system; only motion polish,
sweeps, and re-baselining remain.
