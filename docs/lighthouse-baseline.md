# Lighthouse baseline — 2026-08-08

First recorded audit of all nine routes. Reproduce with:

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

Run: Edge 3-something headless, Lighthouse 13.4.1, default mobile emulation and
throttling, against `vite preview` on localhost. Absolute performance numbers are
therefore not comparable to the factory server — they are a baseline to regress
against, not a promise about the shop floor.

## Scores

| Route | Perf | A11y | LCP | CLS | TBT |
|---|---|---|---|---|---|
| `/` | 90 | **100** | 2.9 s | 0 | 110 ms |
| `/tablet` | 90 | **89** | 2.9 s | 0 | 60 ms |
| `/foreman-confirm` | 90 | **100** | 2.9 s | 0 | 60 ms |
| `/read-only-shift/1` | 90 | **100** | 2.9 s | 0 | 90 ms |
| `/foreman-dashboard` | 89 | **100** | 2.9 s | 0 | 140 ms |
| `/director` | 90 | **100** | 2.9 s | 0 | 100 ms |
| `/warehouse` | 90 | **100** | 2.9 s | 0 | 90 ms |
| `/tv` | **75** | **100** | 3.1 s | **0.248** | 160 ms |
| `/hr-dashboard` | 90 | **100** | 2.9 s | 0 | 90 ms |

## What the first run found

**`/tablet` and `/foreman-confirm` scored 0, with `NO_FCP`** — the browser
reported no First Contentful Paint at all. Not a flake: four consecutive runs,
same result. Both routes put every pixel of content inside `.animate-fade-in` /
`.animate-fade-in-up`, whose keyframes start at `opacity: 0`. Chrome runs opacity
animations on the compositor, so nothing repaints on the main thread and FCP is
never recorded. Confirmed by disabling the animation in the built CSS: the same
page went from `NO_FCP` to 90 / 97.

The score was the symptom. The defect was that those wrappers held the entire
screen blank for the first 350–500 ms — on a wall-mounted kiosk, a black panel
after every reset — and no monitoring could see it, because the browser was not
reporting a paint either. Fixed by giving page-level wrappers `.animate-rise`,
which slides without fading, so text is legible on the first frame. Overlays keep
`.animate-fade-in-up`: a modal fading in over already-painted content is correct
and does not gate first paint.

**`landmark-one-main` failed on all nine routes.** There was no `<main>` element
anywhere in the app, so screen reader users had no way to skip to the primary
content. One wrapper in `App/App.tsx` fixed every route.

**`color-contrast` on `/foreman-dashboard`**: white on `--p-danger` `#ef4444`
measured 3.76 against the 4.5 that 14 px text requires. `--p-danger` is tuned for
red *text* on a dark background, which is a different job. Added
`--p-danger-solid` (`#dc2626` dark / `#b91c1c` light) for filled red surfaces
carrying white text, and moved the six sites that were doing this — including the
`Button` primitive's `danger` variant — onto it.

## Known deviations

**`/tablet` sits at 89 because of `meta-viewport`.** The kiosk sets
`user-scalable=no` deliberately (`useTabletCore.ts`): the wall tablet is shared,
and an accidental pinch left it zoomed for the next worker with no obvious way
back. This is a real accessibility trade-off against WCAG 1.4.4, taken knowingly
and scoped to that one route — `index.html` allows zoom everywhere else. Revisit
it if a way to reset zoom on the kiosk's existing inactivity timer can be tested
on the actual tablet; changing it blind risks leaving the tablet permanently
zoomed, which is worse than the current state.

## Open, not yet fixed

**`/tv` has CLS 0.248 and Perf 75** — by a wide margin the worst route, and the
one that runs unattended on a screen in the shop all day. The layout shifts as
data arrives. Reserving height for the leaderboard while it loads is the obvious
fix; it has not been done, so the number above is a baseline, not a result.

## Not covered by this audit

Lighthouse is not a substitute for the passes that still need a person: a
keyboard-only walk of each route, a screen-reader pass, both themes checked by
eye, and a run on the real shop tablet, a phone, and the TV.
