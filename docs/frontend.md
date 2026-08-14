# Frontend: design system, state, API layer, live updates, offline

## Design system

`src/index.css` is the single source of truth for colour, and the only stylesheet — there is no `.scss` left in `src/`. It replaced three competing `:root` blocks (a dead light palette in `App.scss`, a dark one in `TabletApp.scss`, and `--dir-*` in `DirectorDashboard.scss`) that all shipped together, with the cascade deciding the winner. The Sass toolchain (`sass-embedded`, `sass-loader`, `scss`) and `autoprefixer` are gone with them; Tailwind v4 prefixes on its own.

Tokens are **semantic, not colour-named** — write `bg-surface`, never `bg-zinc-900`. The `@theme inline` block maps Tailwind utilities onto `var(--p-*)`; `inline` is what makes runtime theme switching possible, since without it Tailwind bakes literal colours into the utilities. Themes are `[data-theme="dark"]` (default) and `[data-theme="light"]`, set on `<html>`.

Available tokens: `canvas`, `surface`, `surface-raised`, `surface-hover`, `ink`, `ink-muted`, `ink-subtle`, `line`, `line-strong`, `accent`, `accent-hover`, `accent-text`, `on-accent`, `success`, `danger`, `warning`, `info`. Note `accent` vs `accent-text` — amber is fine as a background in both themes but unreadable as text on white, so the text role has its own darker value.

Beyond colour, `@theme` carries the rest of the visual grammar. Radius is a three-step scale: `--radius-sm` 8 px (chips, badges, small inner elements), `--radius-md` 12 px (buttons, inputs, segmented controls), `--radius-lg` 16 px (cards, modals, sheets). Elevation is `shadow-1/2/3`, backed by per-theme `--p-shadow-1..3` tokens — a shadow tuned for dark canvas smears on light, so the values differ per theme and `theme.test.ts` holds them to parity like any other token. The house easing is `ease-swift` (`cubic-bezier(0.16, 1, 0.3, 1)`), the same curve the entry animations use. Type is **self-hosted variable Inter** (`public/fonts/InterVariable.woff2` + `@font-face`) — before that file existed, `'Inter'` was named in CSS but never loaded, and every device rendered its system font. Two text utilities: `.overline` — the only sanctioned uppercase; write sentence case in JSX and let `text-transform` do it — and `.tnum` for tabular figures wherever digits change width (clocks, counters, money).

Motion rules: animate `transform` and `opacity` only — the sanctioned exceptions are interactive colour transitions at ≤200 ms and the one-shot `row-flash` background highlight — with durations from `duration-100/200/300` and `ease-swift`; `transition-all` is banned (grep-enforced). `prefers-reduced-motion` is killed globally in `index.css`, and JS-driven animation checks `matchMedia` itself (`useCountUp` snaps to the target). Page-level entrances use `.animate-rise`, which slides without fading: a wrapper starting at `opacity: 0` composites off the main thread and produces no First Contentful Paint at all, which is how two routes scored 0 with `NO_FCP` — the full story is in `docs/lighthouse-baseline.md`, and the rule stands. List entrances stagger once via `.stagger-item` (first mount only, gated in the component so a refetch never replays it), and dashboard rows flash once via `[data-flash="true"]` when live data changes them. CLS stays 0: lazy content lands in fixed-height boxes, changing readouts get `.tnum`.

Theme state lives in `src/theme/useTheme.ts`, outside React (localStorage + an attribute on `<html>`) because it must apply before first paint; `applyThemeEarly()` runs in `main.tsx` before render. Choices are `dark` / `light` / `system`.

Primitives are in `src/components/ui` (barrel export). **Every** modal in the app goes through `Modal` — it owns the portal, the backdrop, Escape, the focus trap and focus restore. Do not hand-roll `fixed inset-0 z-[999999]`; the primitive existed for a phase while twelve components ignored it, and none of those twelve closed on Escape. Two props exist so the awkward cases don't become exceptions: `placement="bottom"` for thumb-reachable sheets on the tablet, and `chrome={false}` when the content draws its own card. `Tabs` + `TabPanel` always ship together — a tab's `aria-controls` points at the panel's id, so `Tabs` alone is a dangling ARIA reference. `useToast()` and `useConfirm()` replace `alert()`/`confirm()`; both providers wrap the app in `main.tsx`. `useConfirm` is promise-based: `if (await confirm({ title, danger: true })) …`. The dashboard vocabulary is shared too: `AppShell` (sidebar + top bar) frames the management screens, `StatCard` renders a metric — numbers animate through `useCountUp`, strings render as-is — `ConnectionBadge` shows the live-socket state, and a status chip is a **dot + label** (the 1.5 dot carries the tone token; the label is plain sentence-case text), never a coloured pill of uppercase text.

`eslint-plugin-jsx-a11y` is on. `jsx-a11y/no-autofocus` is deliberately disabled — every `autoFocus` here is inside a just-opened dialog or the first step of the shop-floor kiosk, where focusing the field is the point.

Two traps specific to Tailwind v4 here: `tailwind.config.js` is **not read** (no `@config` directive) and has been deleted — configure via `@theme` in CSS. And bare numeric classes use the spacing scale, so `mt-30` means `30 × 0.25rem = 120px`, not 30px; several screens silently rendered 4× too large. Use `mt-[30px]` when you mean pixels.

Hardcoded hex is gone from components: the only literals left in `src/` are the token definitions in `index.css` itself. `src/test/theme.test.ts` asserts the two themes declare an identical set of tokens — a token present in one theme and missing in the other leaves text with no colour, which breaks nothing at build time and everything on screen.

## State and API layer

- Server state: TanStack Query, 30 s `staleTime`, `refetchOnWindowFocus`.
- Client state: zustand + `persist` → localStorage keys `auth-storage`, `foreman-ui-storage`.
- HTTP: `src/api/client.ts` is the **only** place that calls `fetch`. It always sends `credentials: 'include'`, and `ApiError` unwraps FastAPI's `detail` (including Pydantic validation arrays), so a caller can show `error.message` directly — it is already Ukrainian. Base URL from `VITE_API_BASE_URL`. `api.download()` handles the two Excel routes, which answer with a file on success and JSON on failure.
- Endpoints live in `src/api/*.api.ts`, one module per backend router. Components never write a `/api/v1/...` path.
- **Query keys live in `src/api/queryKeys.ts`** and nowhere else. Writing a key literal at a call site is how `['director']` ended up not matching `['director_dashboard', date]`, so registering a worker refreshed everything except the dashboard.
- Responses are checked against zod schemas via `src/api/validate.ts`, which **reports and passes through** rather than throwing. A strict `schema.parse()` inside a query function turns a renamed backend field into a blank screen mid-shift; contract drift goes to the console and Sentry instead, with the field paths.
- Path alias `@/` → `Frontend/src`, declared in both `vite.config.ts` and `tsconfig.app.json`.
- `strict` is on in `tsconfig.app.json`. It only earns its keep where `any` isn't, so prefer a real type — the payload types are exported from the `.api.ts` modules.
- The React Compiler is enabled via `@rolldown/plugin-babel` — it will reject code that violates the Rules of React. In particular `eslint` here fails on writing a ref during render and on `setState` inside an effect; both have idiomatic replacements (`useId`, a lazy initializer, or adjusting state during render against a "previous value" state).

## Live dashboard updates

The management dashboards do **not** poll. `/ws` accepts `{"action":"subscribe_dashboard"}`, checks the same cookie and `VIEW_ALL_LOGS` permission as the HTTP routes, and thereafter receives `{"type":"dashboard_update","reason":…}` whenever attendance, output, a shift or the warehouse changes (`manager.notify_dashboard(...)`, fired from the routers after commit).

The socket carries a **signal, not data** — the dashboard is assembled from seven endpoints with different permissions, and pushing payloads would mean reimplementing that authorization inside the message bus. `useDashboardChannel` invalidates the query and lets the normal fetch path re-check who may see what.

`useDirectorData` keeps a slow `refetchInterval` (120 s) as a safety net: a socket can die quietly behind a proxy, and a dashboard that looks live while showing this morning's numbers is worse than a slow one. Do not remove it, and do not lower it back toward the old 15 s.

## Offline support

The frontend is a PWA (`vite-plugin-pwa`, `autoUpdate`, `NetworkFirst` for `/api/`). `useTabletCore.ts` keeps a `pending_shifts` queue in IndexedDB via `idb-keyval` and retries it every 30 s and on the `online` event. Kiosk UI state uses `usePersistentState` so a reload mid-shift loses nothing.
