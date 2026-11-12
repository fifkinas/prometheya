# Lighthouse baseline — 2026-08-08

Reproduce with:

```bash
cd Frontend
echo "VITE_API_BASE_URL=http://localhost:8000" > .env.production.local   # gitignored
npm run build
npm run preview -- --port 5173 &
node scripts/audit-lighthouse.mjs --cookie "<local dev session jwt>"
```

`.env.production.local` is not optional. The committed `.env.production` bakes in
the factory server's address, so a build without the override sends every audit
request at the live plant.

Port 5173 is required, not preferred: it is the origin the dev backend allows in
`CORS_ORIGINS`, so the management screens reach the API instead of failing
preflight and being scored as an error state.

Run: Edge headless, Lighthouse 13.4.1, default mobile emulation and throttling,
against `vite preview` on localhost. Absolute numbers are therefore not
comparable to the factory server — this is a baseline to regress against, not a
promise about the shop floor. Performance varies ±5 between runs on the same
build; accessibility and CLS do not.

**`/tv` is retired** (11.11.2026, «Р-27b»: the shop-floor TV is not used, and
the page went with its route and `ShopDashboard`). Its rows and paragraphs
below are kept as history and marked; `scripts/audit-lighthouse.mjs` no longer
audits it.

**`/tablet` is retired** (11.11.2026, «СК-9b»: the wall kiosk had no load since
the 09.11 deploy; the login code is on every table's screen). The route is now
a redirect to `/`, its rows below are kept as history and marked, and
`scripts/audit-lighthouse.mjs` no longer audits it (`tablet-kiosk` is gone from
its list), so the next run has seven routes. No `.lighthouse/` report was ever
committed, so there is no stored file to remove.

## Current

| Route | Perf | A11y | LCP | CLS | TBT |
|---|---|---|---|---|---|
| `/` | 95 | **100** | 2.6 s | 0 | 30 ms |
| `/tablet` (retired 11.11.2026) | 95 | **100** | 2.6 s | 0 | 0 ms |
| `/foreman-confirm` | 97 | **100** | 2.4 s | 0 | 20 ms |
| `/read-only-shift/1` | 95 | **100** | 2.6 s | 0 | 0 ms |
| `/foreman-dashboard` | 92 | **100** | 3.0 s | 0 | 90 ms |
| `/director` | 94 | **100** | 2.7 s | 0 | 10 ms |
| `/warehouse` | 95 | **100** | 2.5 s | 0 | 10 ms |
| `/tv` (retired 11.11.2026) | 91 | **100** | 3.1 s | 0 | 120 ms |
| `/hr-dashboard` | 96 | **100** | 2.5 s | 0 | 20 ms |

Accessibility 100 and CLS 0 on all nine routes, no failing audits.

## Where it started

| Route | Perf | A11y | CLS |
|---|---|---|---|
| `/` | 90 | 100 | 0 |
| `/tablet` (retired 11.11.2026) | 90 | **89** | 0 |
| `/foreman-confirm` | **0 (NO_FCP)** | — | — |
| `/read-only-shift/1` | 90 | 100 | 0 |
| `/foreman-dashboard` | 89 | 100 | 0 |
| `/director` | 90 | 100 | 0 |
| `/warehouse` | 90 | 100 | 0 |
| `/tv` (retired 11.11.2026) | **75** | 100 | **0.248** |
| `/hr-dashboard` | 90 | 100 | 0 |

## What the audits found

**`/tablet` and `/foreman-confirm` scored 0 with `NO_FCP`** — the browser
reported no First Contentful Paint at all, four runs running. Both routes put
every pixel of content inside `.animate-fade-in` / `.animate-fade-in-up`, whose
keyframes start at `opacity: 0`. Chrome runs opacity animations on the
compositor, so nothing repaints on the main thread and FCP is never recorded.
Confirmed by disabling the animation in the built CSS: the same page went from
`NO_FCP` to 90 / 97.

The score was the symptom. The defect was that those wrappers held the entire
screen blank for the first 350–500 ms — on a wall-mounted kiosk, a black panel
after every reset — and no monitoring could see it, because the browser was not
reporting a paint either. Page-level wrappers now use `.animate-rise`, which
slides without fading, so text is legible on the first frame. Overlays keep
`.animate-fade-in-up`: a modal fading in over already-painted content is correct
and does not gate first paint.

**`landmark-one-main` failed on all nine routes.** There was no `<main>` element
anywhere, so screen reader users had no way to skip to the primary content. One
wrapper in `App/App.tsx` fixed every route.

**`color-contrast` on `/foreman-dashboard`**: white on `--p-danger` `#ef4444`
measured 3.76 against the 4.5 that 14 px text requires. `--p-danger` is tuned for
red *text* on a dark background, which is a different job. Added
`--p-danger-solid` (`#dc2626` dark / `#b91c1c` light) for filled red surfaces
carrying white text, and moved the six sites that were doing this — including the
`Button` primitive's `danger` variant — onto it.

**One chunk held every screen.** 157 KiB of the 187 KiB main chunk was unused on
`/tv`: the shop-floor TV downloaded and parsed the director dashboard, HR, the
warehouse and the kiosk in order to show a leaderboard. Routes are now lazy, and
recharts is split out of the director dashboard behind a fixed-height box.

| chunk | before | after |
|---|---|---|
| entry | 187 KiB | 39 KiB |
| director dashboard | 406 KiB | 57 KiB (+ 350 KiB recharts, deferred) |
| unused JS on `/tv` (retired) | 206 KiB | 45 KiB |

**`/tv` had CLS 0.248** (retired 11.11.2026 — history), almost all of it one element: the status banner. `ЗМІНУ
ЗАКРИТО` became `ВИРОБНИЦТВО АКТИВНЕ` when the first poll landed, a ~200 px
horizontal jump of a 96 px-tall banner. It now renders every candidate label in
one grid cell and shows one, so the box is as wide as the longest and cannot
resize — and adding a fourth status cannot reintroduce the shift. The clock and
countdown gained `tabular-nums`, which stops a 72 px readout changing width as
its digits change.

## Two defects the screenshots found that Lighthouse did not

**The `/tv` status banner was invisible** (retired 11.11.2026 — history). The pill was `bg-success` and its
heading took the same token with `bg-` replaced by `text-` through string
surgery — green text on a green pill. The largest element on the wall display,
the one that says whether the shop is running, was a blank coloured bar in
production. axe's contrast rule passed it. Fixed by giving each state an explicit
foreground.

**The `/tv` layout overflowed the screen** (retired 11.11.2026 — history). `min-h-screen` let the content grow
past the viewport, and flex items default to `min-height: auto` so they refuse to
shrink below their content: the page scrolled, and the "Кінець зміни через" panel
sat permanently half off the bottom of a screen nobody can scroll. Now
`h-screen` with `min-h-0` on the flex children.

Neither is visible in a Lighthouse score. Both were obvious in a screenshot.

## The kiosk zoom lock, and why it is gone

`/tablet` sat at 89 because the kiosk pinned `maximum-scale=1.0,
user-scalable=no`. The reasoning was real — the tablet is shared, and an
accidental pinch left it zoomed for the next worker — but the trade was the wrong
way round. WCAG 1.4.4 exists for exactly the people standing at that tablet: it
is on a wall, at a fixed distance, and someone who needs larger text has no other
way to get it.

Locking a shared device between users is a *device* responsibility, and the
platforms do it properly: an Android kiosk launcher, iPadOS Guided Access, or
Chrome with `--kiosk`. Spending an accessibility requirement to buy a weaker
version of what the OS already provides is a bad deal.

Zoom is now allowed, and the kiosk asks the browser to return to 1x when it
resets for the next worker (`kioskViewport.ts`). That reset is best-effort: there
is no API for it, so it briefly declares `maximum-scale=1` and takes it straight
back off, with two independent idempotent restores. If a browser ignores the
clamp, the tablet stays at whatever zoom the worker chose — the accessible
default. The enhancement may fail; the accessible behaviour does not depend on
it. `kioskViewport.test.ts` covers the invariant that a lock can never persist.

**Reversed by «СК-17» (29.10.2026, the owner).** The station monitor and the
tablet now lock zoom again, on those two routes only: both are fixed physical
screens whose content is sized to the screen through the `--text-st-*` clamps,
and a pinch there only pushed the action buttons off the glass. The lock is
three layers — the viewport meta, `touch-action: none` on `html.kiosk`, and
`overscroll-behavior: none` — and `kioskViewport.ts` restores `index.html`'s
tag on leave, so `/`, `/w` and the office keep zoom. The Lighthouse number for
`/tablet` dropped back accordingly; that was the accepted cost (the route is
retired since 11.11.2026; the station keeps the lock). The best-effort
zoom reset described above is gone with it. See `docs/stations.md` «One
screen».

## Not covered by this audit

Lighthouse is not a substitute for the passes that still need a person: a
keyboard-only walk of each route, a screen-reader pass, both themes checked by
eye, and a run on the real shop tablet, a phone, and the TV. In particular, that
zoom reset has never run on a touch device.
