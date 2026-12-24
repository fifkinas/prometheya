# Frontend: design system, state, API layer, live updates, offline

## Design system

`src/index.css` is the single source of truth for colour, and the only stylesheet — there is no `.scss` left in `src/`. It replaced three competing `:root` blocks (a dead light palette in `App.scss`, a dark one in `TabletApp.scss`, and `--dir-*` in `DirectorDashboard.scss`) that all shipped together, with the cascade deciding the winner. The Sass toolchain (`sass-embedded`, `sass-loader`, `scss`) and `autoprefixer` are gone with them; Tailwind v4 prefixes on its own.

Tokens are **semantic, not colour-named** — write `bg-surface`, never `bg-zinc-900`. The `@theme inline` block maps Tailwind utilities onto `var(--p-*)`; `inline` is what makes runtime theme switching possible, since without it Tailwind bakes literal colours into the utilities. Themes are `[data-theme="dark"]` (default) and `[data-theme="light"]`, set on `<html>`.

Available tokens: `canvas`, `surface`, `surface-raised`, `surface-hover`, `ink`, `ink-muted`, `ink-subtle`, `line`, `line-strong`, `accent`, `accent-hover`, `accent-text`, `on-accent`, `success`, `danger`, `warning`, `info`, `on-status`, `on-warning`. Note `accent` vs `accent-text` — the orange is fine as a background in both themes but too weak as text on the light canvas (3,0 : 1), so the text role has its own value. `warning` has the same split without a second class (04.11.2026): `--text-color-warning` in `@theme inline` points `text-warning` at `--p-warning-text`, since Tailwind looks a text colour up under `--text-color-*` before `--color-*`, and `bg-`, `border-`, `ring-` and `stroke-warning` stay on the amber `--p-warning`. So nobody can write a failing `text-warning`, and the hundred call sites kept their class. The light theme's words are `#8a4a0a`: 5,2 at worst on a `bg-warning/15` tint over `surface-hover`, where the yellow itself would be 2,0 on canvas. `theme.test.ts` measures every ground in both themes and holds Tailwind to the lookup.

Beyond colour, `@theme` carries the rest of the visual grammar. Radius is a three-step scale: `--radius-sm` 8 px (chips, badges, small inner elements), `--radius-md` 12 px (buttons, inputs, segmented controls), `--radius-lg` 16 px (cards, modals, sheets). Elevation is `shadow-1/2/3`, backed by per-theme `--p-shadow-1..3` tokens — a shadow tuned for dark canvas smears on light, so the values differ per theme and `theme.test.ts` holds them to parity like any other token. The house easing is `ease-swift` (`cubic-bezier(0.16, 1, 0.3, 1)`), the same curve the entry animations use. Type is **self-hosted IBM Plex** («Р-27f», below) — never a font CDN: the plant's LAN may have no internet. Two text utilities: `.overline` — the only sanctioned uppercase; write sentence case in JSX and let `text-transform` do it — and `.tnum` for tabular figures wherever digits change width (clocks, counters, money).

**Palette A and IBM Plex («Р-27f», the owner's pick of 13.11.2026).** The `--p-*` values are palette A of the Р-27 rounds — warm graphite (`#121110` / `#1a1917` / `#23211e`, ink `#f3f0ea`) with the plant's orange `#e9631c` — dark and light, copied from the measured look contract (`p27_r4/look/tokens.css`); the token names did not change, so no component was recoloured by hand. Three rules came with it:

- **A label on the orange is at least 16 px and 600.** White on `#e9631c` is 3,35 : 1, under 4,5. `Button`'s primary is `text-base` at every size (the other variants keep 14 px); the phone's and the card's «Мій бейдж» set their helper line at 16 px / 600 with no opacity. A small selected chip or segment (`ThemeToggle`, the hours rule, the weekday picker, the notification mode, the tuning tree, the personnel board's day strip and mode switch) does not fill with the orange: it takes `bg-accent/10 text-accent-text ring-1 ring-accent ring-inset` — accent-text on that tint is 6,2–7,4 : 1 dark, 4,7–5,2 light on canvas, surface and raised.
- **A warning is told from the accent, and never by colour alone.** A's warning moved towards yellow — dark `#f6c431` (OKLCH hue 81 → 88), light `#dea514` (78 → 83) — so accent and warning stand 2,05 : 1 apart in dark (was 1,82) and 1,52 in light (was 1,38; the floor is 1,4). Every warning still carries a word or an icon beside it.
- **Ink on a status fill is `on-status` / `on-warning`**, not `on-accent`: the dark theme's status fills are all light (dark ink, 6,6–11,6 : 1), the light theme's are dark except the yellow (white 5,0–5,8; ink on the yellow). `Button`'s and `StationButton`'s `success` and the toast's glyph use them.
- **A neutral button is a tint, a text button is ink («Р-27u», the owner's pick «A» of 11.12.2026, plan P-196).** `secondary` and `outline` are one look: `bg-ink/8 text-ink` with a transparent border, `hover:bg-ink/12`. The old outline, grey ink in a hairline of 1,25 : 1 on the surface, read as a disabled field and looked like the inputs beside it. A tint of the ink works on canvas, surface and raised in both themes; the transparent border keeps every button exactly as wide as before, so no row reflows. `ghost` is full `text-ink` with `hover:bg-ink/8`: a tablet has no hover, and a grey label there is a caption, not an action. `primary`, `success` and `danger` did not change. Pictures of the four looks on the real «Замовлення» screen: `session-tools/pages/buttons1112/`.

Fonts are two woff2 files in `public/fonts/` with the SIL OFL 1.1 beside them (`OFL.txt`): **IBM Plex Sans** variable (wght 100–700, wdth 75–100, 230 KB) for all text — its digits are tabular by default, so tables and big figures line up without `tnum` — and **IBM Plex Mono** 600 (41 KB) behind `font-mono` for article numbers, serials and codes, never for big figures (P-110). Headings `h1`–`h3` take Plex Sans's condensed width (`font-stretch: 80%`) everywhere but the kiosk (`html.kiosk`), whose screens are measured at the normal width. Both files carry every Ukrainian letter, `’` U+2019, `ʼ` U+02BC, `₴` and `№` (fontTools); Plex Mono lacks U+2009 / U+202F, which fall back down the stack. Plex Sans draws `ʼ` U+02BC — the apostrophe the UI writes, «пʼятниця» — as a 600-unit glyph with the ink in its right half, so the word read «п ʼятниця»; a third file, `PrometheyaApostrophe-Variable.woff2` (3 KB), is Plex Sans's own `’` outline under U+02BC with the variations kept, named apart because the OFL reserves «Plex» for unmodified fonts, and leads `--font-sans` with `unicode-range: U+02BC` so it touches no other character. `font-display: swap` with the system UI faces behind.

**Glass** is one recipe, `--glass-bg` (the theme's surface at 80 %) + `--glass-filter` (blur 14 px, saturate 1.15) + `--glass-line`, painted by the `glass` utility with `border-glass-edge` as its hairline. It is for a layer content moves under: the panel's top bar (`PanelHeader`, `data-under` once the window has scrolled), and — pass 3d-5 — the phone's dock and its sheet «Ще». Never a card, tile, button, drawer or the sidebar: text over moving content loses contrast. The cabinet's dock, `SubScreen`'s header and «Явка»'s selection bar keep round 2's `bg-glass` (`--p-glass`, 72 / 78 %).

**The correction round of Р-27f (13.11.2026).** `font-mono` (Plex Mono 600) is applied where a code is read, not promised in general: the order number and its articles on «Замовлення в роботі», the order list and the order page, the battery names on the catalogue grid, the serials in a unit's history and modals, and the table code in the station's corner; a big figure stays Plex Sans (P-110), and a code inside a journal sentence stays in the sentence. «Журнал дій» is plain rows under one divider - a coloured left strip on a card is a banned pattern, and a deletion says so in its word, in danger. An initials circle is the accent at two strengths or palette A's warm neutral at two (`bg-line-strong/60`, `bg-ink/10`); info blue is for genuine info only. A disabled `Button`: a fill or a tint fades to half, a text button drops to subtle ink, so its label still reads. On «Огляд» the window's height is a floor (`minHeight`), a card no longer takes `min-h-0`, and below 800 px of height the rows are `minmax(min-content, 1fr)` (the foremen's card and the changes' column are `contain: size`, so their lists do not set the floor): on a short window the cards grow and the page scrolls rather than slicing a chip or an order at a card's edge; the foremen's list (tight mode) and «Нововведення» still give way inside.

Motion rules: animate `transform` and `opacity` only — the sanctioned exceptions are interactive colour transitions at ≤200 ms and the one-shot `row-flash` background highlight — with durations from `duration-100/200/300` and `ease-swift`; `transition-all` is banned (grep-enforced). `prefers-reduced-motion` is killed globally in `index.css`, and every entry the panel's motion adds is gated by `useMotionAllowed()` so it is not played at all («Рух» below). Page-level entrances use `.animate-rise`, which slides without fading: a wrapper starting at `opacity: 0` composites off the main thread and produces no First Contentful Paint at all, which is how two routes scored 0 with `NO_FCP` — the full story is in `docs/lighthouse-baseline.md`, and the rule stands. A list does not stagger in (a panel screen enters as a whole; a row that arrives live enters on its own, «Рух» m5), and dashboard rows flash once via `[data-flash="true"]` when live data changes them. CLS stays 0: lazy content lands in fixed-height boxes, changing readouts get `.tnum`.

The station has a **scale of its own** («СК-17», 29.10.2026), in the same `@theme inline` block: `--text-st-serial` `clamp(40px, 9vmin, 112px)`, `--text-st-battery` `clamp(28px, 6vmin, 72px)`, `--text-st-title` `clamp(22px, 4vmin, 48px)`, `--text-st-header` `clamp(18px, 2.6vmin, 28px)`, `--text-st-body` `clamp(16px, 2.2vmin, 24px)` (each with its own line height) and `--spacing-st-action` `clamp(64px, 12vmin, 128px)` — utilities `text-st-*`, `min-h-st-action`, `size-st-action`. They follow the screen's shorter side between a floor and a ceiling, so a kiosk screen fits a 1024×768 panel and fills a 1920×1080 monitor without a breakpoint. One more sizes against its box instead («Р-27g», 13.11.2026): `--text-st-charge`, the day's percent beside the «Заряд» gauge, is `min(40cqi, …vmin)` — the width of «112 %» in the gauge's text column, which is a size container (`@container`), and the 27vmin block less the caption, the gaps and the tallest pair of lines — so the figure is the largest that fits at one size in every state, with no script measuring it. The person column is a container too: under 520 px its runs take two lines (`@max-[520px]:` classes, written out literally — Tailwind generates only class names it finds in the source text). The rules are in `docs/stations.md` «Заряд». Nothing outside `features/stations` uses them (the wall kiosk in `TabletApp` did until it was retired, 11.11.2026, «СК-9b»).

Theme state lives in `src/theme/useTheme.ts`, outside React (localStorage + an attribute on `<html>`) because it must apply before first paint; `applyThemeEarly()` runs in `main.tsx` before render. Choices are `dark` / `light` / `system`, and nothing stored means `system`: dark is only the CSS fallback for the moment before the attribute lands. That decides who meets the light theme. The station mounts no toggle and the kiosk unit's flags name no scheme, so they take what the browser reports; Chromium under the kiosk's bare Openbox has no dark setting to read, which makes that light (from the code, not read off a running PC). A phone and an office panel follow the OS until the person presses the toggle in the header or the sidebar.

Primitives are in `src/components/ui` (barrel export). **Every** modal in the app goes through `Modal` — it owns the portal, the backdrop, Escape, the focus trap and focus restore. Do not hand-roll `fixed inset-0 z-[999999]`; the primitive existed for a phase while twelve components ignored it, and none of those twelve closed on Escape. Three props exist so the awkward cases don't become exceptions: `placement="bottom"` for thumb-reachable sheets on the tablet, `placement="fullscreen"` when the view is the only thing on the screen («Мій бейдж»), and `chrome={false}` when the content draws its own card (it draws no title either, so such a dialog names itself with `ariaLabel`). `Tabs` + `TabPanel` always ship together — a tab's `aria-controls` points at the panel's id, so `Tabs` alone is a dangling ARIA reference. `useToast()` and `useConfirm()` replace `alert()`/`confirm()`; both providers wrap the app in `main.tsx`. `useConfirm` is promise-based: `if (await confirm({ title, danger: true })) …`. A date a person types is a `DateField`, never a bare `<input type="date">`: the native field draws the browser's locale («mm/dd/yyyy» in an English Chrome), not «дд.мм.рррр» (see «`DateField`» under the order form). The dashboard vocabulary is shared too: `AppShell` (sidebar + top bar) frames the management screens, `StatCard` renders a metric — a number rolls its changed digits through `RollingFigure`, a string renders as-is — `ConnectionBadge` says when the data is stale or the link is lost and renders nothing while it is live («Р-27e»), and a status chip is a **dot + label** (the 1.5 dot carries the tone token; the label is plain sentence-case text), never a coloured pill of uppercase text.

Icons come from `lucide-react` and nowhere else — the emoji that used to stand in for them are gone, and an emoji next to a lucide glyph on one screen is the one combination that always looks broken. `size={16}` inline with text, `size={20}` for navigation and standalone actions; leave `strokeWidth` at its default. Every icon is decoration: `aria-hidden="true"` and a visible Ukrainian label beside it, or `aria-label` on the button when there is no room for text. Status is the exception that proves it — «Немає зв'язку», a shift's state, ПРАЦЮЄ and the rest render a 6 px `rounded-full` dot in the tone token plus a sentence-case label, never a glyph and never ✅. Typographic characters are not emoji and stay: the `▲`/`▼` trend arrows in the worker cabinet and the `☀ ☾ ⌾` in `ThemeToggle`. Which icon means what is settled by what the code already uses — `Printer` for print, `ClipboardCheck` for the foreman panel, `Package` for the warehouse — so grep for the meaning before inventing a second glyph for it.

`eslint-plugin-jsx-a11y` is on. `jsx-a11y/no-autofocus` is deliberately disabled — every `autoFocus` here is inside a just-opened dialog or the first step of the shop-floor kiosk, where focusing the field is the point.

Two traps specific to Tailwind v4 here: `tailwind.config.js` is **not read** (no `@config` directive) and has been deleted — configure via `@theme` in CSS. And bare numeric classes use the spacing scale, so `mt-30` means `30 × 0.25rem = 120px`, not 30px; several screens silently rendered 4× too large. Use `mt-[30px]` when you mean pixels.

Hardcoded hex is gone from components: the only literals left in `src/` are the token definitions in `index.css` itself. `src/test/theme.test.ts` asserts the two themes declare an identical set of tokens — a token present in one theme and missing in the other leaves text with no colour, which breaks nothing at build time and everything on screen.

## «Колір батареї» — a colour that is data, not style («Ж-8», 29.10.2026)

The owner, 29.10.2026: wherever a battery is picked, Samsung is green, EVE grey, and two revisions of one model can be told apart at a glance. A director sets that in «Батареї → Кольори»: a **group** is a name and a `#rrggbb` (`battery_color_groups`), a card joins one group and may carry its own colour on top (`battery_configs.color_group_id`, `color_override`; the schema is in `docs/database.md`).

- **The server computes, the screen paints.** Every battery payload a screen renders carries `color: {bg, fg} | null` — `BatteryCard`, `StationBattery`, the current battery, the catalogue list and detail, the orders' article picker, the foreman book's `/batteries/active`. `core/battery_colors.py` derives it: the card's own colour wins; otherwise the group colour, HSL lightness −0.08 per revision step above 01 (at most three steps, floor 0.16); `fg` is white under luminance 0.35, `#111111` above. `null` means no group and no own colour. `src/lib/batteryColor.ts` mirrors the arithmetic only so the editors can preview a draft before it is saved — a picker never recomputes, it draws what the server sent. Both sides read one fixture, `Backend/tests/fixtures/battery_colors.json` = `Frontend/src/lib/battery_colors.fixture.json`, held byte-identical by `test_battery_colors.py` (the `battery_articles.fixture.json` pattern); change the rule in both files and the fixture together.
- **One component.** `src/components/BatteryName.tsx` is how a battery name is drawn in a colour — `variant="dot"` (a 12 px swatch before the name, for a list scanned by colour: «Батареї» → «Моделі», the orders' article picker, the foreman book and the station's «За виробом» list through `BatteryPicker`) and `variant="pill"` (the name on the colour, for the one battery a screen is about: the current battery, the editors' previews), with an optional `revision` written «рев. 02». Never hand-roll a coloured name elsewhere.
- **The one exception to invariant 17.** `BatteryName` paints `{bg, fg}` with an inline `style` — a value that arrives at runtime cannot be a token. The exception is for that value only: the neutral state (`null`) is drawn with tokens (an outlined dot in `line-strong`, a pill on `surface-raised`), so a list where some cards are coloured and some are not keeps every name on the same line. The editors' only literals are a new group's starting colour and the `#000000` an `<input type="color">` needs while the hex field holds a half-typed value.
- **The contract is the pair.** `bg` never travels without its `fg`; a screen that draws text on the colour uses `fg` and nothing else. The zod field is `.nullable().optional()` everywhere, so an older server that sends no `color` still parses and draws neutral.
- **Writes.** `api/batteryColors.api.ts` (`/api/v1/director/battery-colors`: read with `view_all_logs`, every write `manage_system`, each journaled). The card's colour is its own write from `ColorField` in the battery card — choosing a group saves at once, it is reversible — not a field of the card's «Зберегти». After any colour write `refreshBatteryColors()` invalidates every list the colour is painted from. Deleting a group asks first and names the card count; its cards fall back to neutral (`ON DELETE SET NULL`), no card is deleted.

## Кольори етапів — one colour per production stage («ЗВ-2a», 15.11.2026)

The owner, 11.11.2026: «На заказ можно визуализировать % выполнения и цветами каждого этапа»; his marks of 12.11.2026 picked one segmented bar (P-99, P-99a). A stage is one colour on every screen that draws it.

- **The map.** `src/features/production/stageColors.ts` is the only place a stage becomes a colour, a row word and a waiting word (`STAGE_LOOK`, keyed by the route's stage names — `ready` is «ВТК»): assembled «Холдер» violet `--p-stage-assembled`, welded «Зварено» blue `--p-stage-welded`, soldered «Спаяно» amber `--p-stage-soldered`, ready «ВТК» / done green `--p-stage-ready`; utilities `bg-stage-*` / `text-stage-*` through `@theme inline`. Dark `#834bb9` · `#288ded` · `#c8830b` · `#14ae7a`, light (and the print «paper» block) `#a975e0` · `#1d5fb5` · `#d39a25` · `#059669`; `theme.test.ts` holds the four in every block and refuses an alias of `--p-chart-*`. Readers: the order's bar and its rows (`orders/OrderProgress`, `orders/stageBar`), «Огляд»'s four stage icons (`OutputCards`), the ETA table's stage keys, «Графіки»'s output-by-stage series (`chartSeries.OUTPUT_STAGE`) and a person's day strip (`DayTimeline`, through `familyColor`). Packing is the fifth (`packed` «Упаковано», «ЗВ-3») on a neutral `--p-stage-packed` — one line in the `BarStage` union and one in the map, no fifth hue.
- **The packing neutral** («ЗВ-3», P-127 §1). The bar's packed part sits between the sent part and the done green: «відправлено» is the muted neutral `--color-ink-subtle` on its left, «упаковано» the neutral at the ink end, and the two are told apart by lightness and the 2 px gap, never by a hue. Dark `#d4cec4`, light `#3a3631`, print «paper» `#222222`. `theme.test.ts` («the packing part of the bar») holds, in each of the three blocks: contrast ≥ 3 against `surface` and `surface-hover`, an OKLab lightness step of ≥ 0.15 from `ink-subtle` toward `ink`, and contrast ≥ 2 against the sent part. Measured: dark L 0.853 against 0.646, 11.2 : 1 on the surface, 9.3 : 1 on the track; light L 0.335 against 0.517, 11.5 : 1 and 9.9 : 1; paper L 0.252 against 0.450, 15.9 : 1. The dataviz palette validator, run on the sequence shipped · packed · ready · soldered · welded · assembled, passes colour-vision and contrast in all three and flags only the lightness band and chroma floor of the two neutrals — by design: the decision is no fifth hue, and the sent neutral of «ЗВ-1» fails the same two checks. The key piece is the same 14 × 8 with the word «Упаковано». The bar's ceiling is seven parts: sent, packed, done, three boundaries, idle with packing unticked; sent, packed, four boundaries, idle with it ticked (done is then all packed).
- **Why these hues.** Amber and sky are the hall plan's soldering and welding zones (`--p-zone-amber`, `--p-zone-sky`), so a stage reads the colour of its bench; green is done everywhere in the product; violet is the one family left for the holder. All six pairs were validated for colour-blind separation on the surface and on the bar's track in both themes (the director's sample 4 500 · 3 450 · 3 300 · 3 200 · 3 000). Amber and blue are also `--p-warning` / `--p-info`, so in an order view a warning or an info mark keeps its icon and its words and never stands as a bare chip beside the bar (P-99a §10).
- **The key** (`StageKey.tsx`) is a piece of the bar: 14 × 8 px, fully rounded — never a dot (that is the article's «Ж-8» colour) and never a square. It is decorative (`aria-hidden`); the word beside it carries the meaning. `tone="idle"` draws «Не розпочато» on the track's colour, `tone="danger"` the swatch before «брак / списано».
- **The 3 px floor** (P-99a §11, `stageBar.segmentWidths`): on a measured bar a segment holding at least one pack is never narrower than 3 px; the widest segment gives up the difference, so the total and the numbers beside the bar stay exact (1 pack of 4 500 on a 160 px bar is 3 px). Unmeasured (a first paint, jsdom) the segments share the track by flex.
- **A chart of stages, a chart of anything else.** A series that IS a stage leaves the `--p-chart-*` slots for its stage token; a chart whose series are people, causes, refusal reasons or article × stage tempo lines keeps its slots («КЯ-6»).

## Responsive contract

One codebase serves five very different pieces of glass, so "responsive" here is a fixed contract rather than a judgement call per screen. The breakpoints are Tailwind's defaults, read as devices: below `sm` (640) is a phone in a hand — the foreman's and the worker's (`/`); `md` (768) is the wall-mounted tablet, where `AppShell` drops the sidebar to an icon rail; `lg` (1024) is a desktop with the full sidebar; 1920 and up was the shop-floor display (`/tv`), retired 11.11.2026 («Р-27b»).

**Text outranks controls.** A row of "some text plus some controls" splits into two storeys below `sm` — text on top, controls underneath — instead of letting the controls squeeze the text. This is not a stylistic preference: the foreman's attendance row packed five zones (info button, name, comment button, hours, switch) onto one line, which needed about 330px of a 390px phone, and the surnames the screen exists to show rendered as «Кв…», «Па…», «Ш…». `AttendanceTab`, `SpecializationsPanel` and `CardHeader` are the worked examples.

**A new thing in a full row goes inside something already there.** The attendance row is at its limit — the five zones need about 330px of the ~366px a 360px phone gives them — so when the worker photographs landed (25.08.2026) the avatar did not become a sixth zone. It replaced the ⓘ glyph inside the card button, which costs no width at all, keeps the 44px tap target, and makes the obvious gesture the right one: tapping somebody's face opens that person's card. `Avatar` falls back to initials, so a row looks the same whether or not there is a picture.

**Two zones that do the same thing are one zone.** In that same row the face and the name said the same thing and opened the same card, but only the 44px face was tappable and the name — the part a foreman actually aims at — did nothing (owner, 28.08.2026). They are now a single `<button>` running from the avatar through the post badge, 287px wide on a 390px phone; the note button is a separate neighbour behind a hairline seam, because it has its own action and its own accent. The merged button carries an `aria-label`, which replaces the content it wraps, so that label has to name the post and the lock as well or they are said nowhere. Where a control has no visible label at all — the row's switch — `Switch` takes `hitArea`, which pads the tap target to 44px and cancels the padding with an equal negative margin so no row moves.

**`min-w-0` on the text block, `shrink-0 whitespace-nowrap` on every badge and chip.** A flex item defaults to `min-width: auto`, so without `min-w-0` it refuses to shrink below its content and pushes its neighbours out; without `shrink-0` a badge is squeezed to a box narrower than itself, wraps inside it, and paints over whatever sits next to it — which is precisely how the post badge ended up on top of the comment button. The same applies to `<input>` and `<select>`: an input carries an intrinsic width from its `size` attribute and a select from its widest option, so both need a `min-w-0 flex-1` wrapper to shrink at all. `Input` and `Select` carry `min-w-0` on their own wrappers for this reason.

**Fixed width only as `max-w-*`, or behind a breakpoint.** `w-[180px]` breaks a 360px screen; `w-full max-w-[180px]` does not, and `w-full sm:w-[200px]` is fine because the fixed value only applies where there is room. `src/test/responsive.test.ts` fails the build on an unprefixed `w-[…px]`.

**A row of chips wraps, it does not scroll sideways.** The one exception is `Tabs`, where a horizontal scroller is an understood pattern — but «understood» is not «visible», and the control panel's twelve sections proved it: at 360px «Оплати», the last of them, was reachable only by guessing that a swipe would move something. So a scrolling tablist a phone meets takes `scrollHint`, which puts an opaque 44px chevron at each edge that still has tabs behind it. A chevron and not a fade, because a fade says there is more and cannot be pressed; and not a wrap, because three lines of tabs cost a 640px screen more than they are worth. The cost is named rather than hidden: two chevrons leave about 248px of a 336px strip visible, and «Оплати» is three presses from «Огляд» at 360px. Everywhere else a horizontal scrollbar is invisible on a phone, so the last chip merely looks cut in half and nobody learns there is more past the edge.

**A resize never scrolls the strip («Р-28», P-19, 29.10.2026).** `Tabs` scrolls the active tab into view from `measure()`, and `measure()` also runs from the ResizeObserver — which a swipe itself trips, because a chevron appearing or going adds or drops `pl-11` / `pr-11` and changes the row's content box. Until 29.10 that pulled the strip back to the active tab: swiped to the far end, the right chevron went and the strip was thrown 1 671 px back to «Огляд» (390 px, CPU ×4, the e2e stack; the address bar collapsing mid-flick changed nothing). So `measure()` remembers the tab it last revealed (`revealed`) and moves `scrollLeft` only when `active` changed; a resize moves the pill and leaves the scroll position to the person. The scroll listener already sets state only on an edge flip, and the pill's state bails out when its box is unchanged — keep both.

**Tap targets are at least 44px** on the kiosk and on a phone. Where the icon is smaller, give it a 44px box and pull the box back with a negative margin so nothing moves visually.

**A strip that moves to the thumb moves by CSS, not by being drawn twice.** The foreman panel's tabs are `fixed inset-x-0 bottom-0` below `md` and an ordinary row from `md` up — one `Tabs` element, in one place in the DOM, inside a box that changes position at the breakpoint. Two copies behind `md:hidden` and `hidden md:block` would be two tablists: a screen reader would read the panel as having eight sections, and both copies would mint the same `id`s. Three things follow from a dock, and each of them shipped as a bug somewhere before:

- **Its height is a custom property** (`--dock-h`), set on the outermost element rather than on the content column. The save bar stands on top of the dock and is the column's *sibling*, and a custom property only reaches what is inside the element that sets it. One number then decides two things: the room the column leaves under itself, and where the save bar sits. Since «В-27» that number is measured, not declared: six tabs at 360px break «Виробі-ток» onto two lines at its soft hyphen and the dock grows from 72 to 87px, four tabs stay one line at 72px, so a `ResizeObserver` on the dock writes its height (less the safe-area padding) into `--dock-h`. The dock's own floor is the constant 4.5rem, never the variable, or a dock that grew once could never shrink back. The soft hyphen is written into the word (`Tabs` `wrap` lets a `fill` label take a second line instead of an ellipsis) because `hyphens: auto` needs a Ukrainian dictionary some Android WebViews lack; the screen reader gets the plain word from an `sr-only` twin.
- **Nothing above it may carry a transform.** `animate-rise` moved off the content column onto the panels inside it for this reason alone: a transformed element is the containing block of every `fixed` descendant, so the dock would have been positioned against the column and would have scrolled away with the page. `forwards` does not save it — `translateY(0)` is still a transform.
- **It draws only the tabs this session's rights open.** Four tabs share the width of a phone, and one that answers 403 costs each of the others a quarter of the screen. A remembered tab the person may not open falls back for that render only and the store keeps it: the remembered tab belongs to the tablet and to whoever stood there last, and a senior walking past must not erase the foreman's place.

**A control that will not fit goes into the sheet that is already there, and every state it leaves behind offers the way back.** The attendance filters are a 240px sticky rail from `lg` up and a full-width block at `md`; below `md` the rail is `hidden` and its two halves — the presence switches with their counts, and the post-group chips — become two `md:hidden` sections at the top of `AdvancedFiltersModal`, the bottom sheet that tab already opened for the per-post list. Both sides read one module, `tabs/rosterFilters.ts`: a rail and a sheet that disagree about who counts as management are two answers to one question. The search row gains a `md:hidden` «Всі фільтри» button whose badge counts what is hiding people right now — each post group fully switched off, and each presence list switched off — so the button says how much is on before it is pressed, and carries no badge at zero. Two states had no way back once the rail went behind a breakpoint, and both were repaired in the same commit: «Обидва списки вимкнено» now offers «Відкрити фільтри» (the comment beside it read «no button: the switches are right beside», which stopped being true), and «Показати всіх» turns both presence switches on as well as clearing the chips — those two are account state since К-N11, so the store's `clearRosterFilters` cannot reach them and the tab writes them through `useAttendanceVisibility`. The counter names the cause instead of moving the number: its denominator is the roster the switches admit, so the honest line is «Показано 12 з 12 · список «Відсутні» вимкнено», not a figure that silently shrank.

**A write says who it is about before it happens, not after.** `WorkLogsTab` is four controls tall, and the one that decides whose month the row counts into — the worker's card — is the furthest from «Додати»: on a phone it is off the top of the screen by the time the quantity is typed, and half the shop shares a surname. Directly above the button there is now one sentence in an `aria-live="polite"` line: «Записуємо: Тесленко Іван · PRO-6S3P-EVE50E · Паяння» when the row is complete, and one named gap at a time while it is not — «Оберіть батарею, щоб записати виробіток.» The quantity stands beside that line and deliberately outside the live region, because a region that re-announces «1», «12», «120» is noise and a digit changes neither who is being recorded nor what for. «Додати» is disabled off the same lookup rather than off the four ids, so a battery retired between the pick and the tap disables the button instead of being refused by a toast after it. The picker under it is one column below `sm`, the payroll number first and the name on `break-words`: two cards across a phone rendered every surname as «Кравченк…», and the half that is cut off is the half that tells two people of one surname apart.

**A table that cannot be narrowed is replaced, not shrunk.** «Оплати» is a month of thirty-one day columns; there is no width at which it fits a phone and no useful way to scroll it there. Below `sm` the grid is `hidden` and the same `data.people` is drawn as one `min-h-11` button per person carrying the two figures that are actually read — «За місяць 12 400 ₴» and, only when there is one, «Борг 3 200 ₴ за 4 дн.» in `text-warning` — each captioned, because two bare sums stacked are one number read twice. The `aria-label` spells the whole row and not only the name, and the tap opens the same `WorkerPaymentsPanel` the table opened, so the calendar is one tap away rather than gone. The card's subtitle changes with it: the sentence about green and yellow describes a grid that is not on screen, so below `sm` it reads «Торкніться прізвища — відкриється календар людини» instead.

**A poll that fails keeps what it had.** `useQuery` keeps `data` after a failed refetch, and a screen that branches on `isError` first throws it away: on «Пристрої» one 502 inside the 30-second poll took the list of phones, the PCs and the tablets off the screen («СК-33» walk, 04.11.2026). Branch on `data` first and `isError` second, and say above the rows that they are the last ones read (`LoadFailed` in `components/ui`). `isSuccess` goes false on the same failed refetch, so a line gated on it vanishes the same way (the marks on the personnel board's cards did). The same holds for a refetch on focus with no poll at all: a phone that wakes on bad Wi-Fi refetches first (`TableTab.tsx`). On a screen a worker is picking from, pass `quiet`: a status with an amber edge and ink words, since red at a table means a refused scan, and the list stays pressable. The rows kept must belong to whoever is looking: logging out clears the cache, but a table's screen passes between people with no logout, so a person's own read there is keyed by the person the station draws (`myProductionAtStation`, `myTableAtStation`). Older screens that do not poll still branch the other way; change them when you touch them. One line goes on purpose: `door.isSuccess` on the board's cards, where «ХК-6» prefers no door line to a stale one.

**The page has exactly one scroll container, and it is `<html>`.** Never put `overflow` on `body`, on `#root`, or on a wrapper above `AppShell`. An element with `overflow-y: scroll` becomes a scroll container, and `position: sticky` inside it resolves against that box rather than the window — so on `#root`, which grows with its content and therefore never scrolls itself, every sticky child sticks to nothing. That is what quietly disabled the sidebar footer after it had been written, tested and shipped (owner, 21.08.2026); the classes on `<aside>` were right the whole time. The scrollbar gutter that rule existed for is `overflow-y: scroll` on `<html>` alone, and `src/test/scroll-container.test.ts` fails the build if it spreads again.

**The one exception is the kiosk** («СК-17», 29.10.2026): `/station*` adds the class `kiosk` to `<html>` (`/tablet` did too until «СК-9b», 11.11.2026) (`applyKioskViewport`, removed on leave), and `html.kiosk` is `overflow: hidden; overscroll-behavior: none; touch-action: none` — those screens are exactly one viewport and must not scroll or zoom at all, so there is no page scroll for a sticky child to need. Their lists scroll inside their own boxes (`touch-pan-y overscroll-contain`), and `html.kiosk [role='dialog']` gives a modal's body `pan-y` back. `scroll-container.test.ts` pins the exception to that one selector. `docs/stations.md` «One screen» has the rest.

**A management screen is a phone screen too.** The panel, the HR dashboard, the warehouse and every dialog they open were walked at 390px on 27.08.2026 and four rules came out of what was broken:

- **The bar carries the title first.** `TopBar` used to put the rail's whole footer beside it as four bare 44px icons; with the panel's own «Пошук», the connection state and «Зарплата» next to them the header measured 544px on a 390px phone and the title — and the «хто ви» line under it — were squeezed to nothing. Below `md` those four are one «Меню» button, and they get their labels back inside it. A control is never dropped to make room; its label may be (`ConnectionBadge` is a coloured dot below `sm`, with the sentence still in the accessibility tree, and «Пошук»/«Зарплата» are their icons).
- **A badge takes its own line rather than eating the name.** «Не потребує відмітки» is two thirds of a phone's card width, and beside it every name in the plant rendered as «Керівник…». The roster row and the HR calendar card are `flex-col` below `sm` and `flex-row` above it.
- **`min-w-0` belongs on a grid item holding a scrolling tablist.** A `Tabs` strip scrolls, but its width still counts towards the automatic minimum of the grid item around it — the person's own «Дані Явка Виробіток…» is 509px of `shrink-0` buttons, and it dragged the whole «Люди» grid out to 567px. The strip scrolls; the card has to be *allowed* to be narrow.
- **A tap target is 44px below `md` and the desktop's own size above it.** `Button` size `sm` is `h-11 md:h-9`, `Tabs` tabs are `min-h-11 md:min-h-0`, and the `sm` variants of `Input`/`Select` carry `min-h-11 md:min-h-0`. One edit each, and every management screen picked it up at once.
- **Padding on a shared primitive is charged to every screen that uses it, twice per side.** «Та панель не адаптирована под телефон» (owner, 29.08.2026) was aimed at the trainee prompt, whose own content is a name, a sentence and two buttons — the width it was losing came from `Modal`. The backdrop's `p-5` plus the chrome's `px-6` spent 88 of a 390px phone's pixels before any content began; both step down below `sm` (`p-3 sm:p-5`, `px-4 sm:px-6`) and nothing above it moves, so a desktop dossier looks exactly as it did. The bottom sheet keeps its own `p-4 pb-8`: that gap is thumb reach on a wall tablet, not decoration. `Modal.test.tsx` pins all three bands and the sheet's exemption.

**Directions are not layout-independent.** «Знайдіть її у списку зліва» is false on a phone, where that list is above and the card opens under it. An empty state says what to look for, not which way to look.

Component tests cannot check any of this — jsdom does no layout, so "it fits" is not a thing it can answer. The structural test covers the one mechanically checkable rule; the rest is verified in a real browser at 360 / 390 / 768 / 1280, watching for a horizontal scrollbar on `body`, which is the fastest sign a rule has been broken. A Playwright pass is the quick way to do it over many screens at once: compare `documentElement.scrollWidth` with `clientWidth`, then hide children one level at a time until the page fits — the last element you hid is the one setting the width, which is faster than reading the classes of anything.

## Long lists must admit what they are hiding

«Список не відображається повністю, половина не показується» arrived three
times, and the first three answers all went after the rendering. It was not the
rendering. Two rules came out of the fourth look (19.08.2026):

- **A height-capped list keeps its scrollbar.** `.scrollbar-hide` removes it
  outright (`scrollbar-width: none` plus the `::-webkit-scrollbar` rule), so a
  grid under `max-h-[65vh]` looks exactly like a complete one: the block fills
  its space and the rest of the cards are simply not there. It was on «Кадри»,
  «Батареї», «Статуси бригадирів» and the print matrix; it is now only on the
  `Tabs` strip, which is deliberately chromeless and scrolls sideways. Cap a
  list if you must, but let the scrollbar say there is more.
- **A filtered list states its own arithmetic.** `RosterPanel` prints «Показано
  N з M», names the stealth section's count, and offers «Показати всіх» whenever
  a filter narrows it. Its status filter is set from the counters *above* the
  card (`MainTab.focusRoster`), so a director can land in a narrowed roster
  without having chosen one — the active chip therefore carries an accent
  border, not a background shade a monitor washes out. `RosterPanel.test.tsx`
  renders sixty workers and counts sixty cards, so «half the list» can never
  again be diagnosed by guesswork.
- **A filter that outlives the session must be reversible from the screen it
  narrows.** The foreman tablet's `activeFilters` is a *block* list persisted to
  localStorage, and `toggleCategory` writes `false` for a whole group of posts
  in one tap. So one stray tap on «Групи посад» removed people from that
  tablet's attendance list permanently, with nothing on screen saying so — a
  second, independent road to «директора нет в списке» (19.08.2026). The
  attendance tab now prints «Показано N з M · увімкнено фільтр» and offers
  «Показати всіх», which clears the post filter and the search box together
  (`useForemanStore.clearRosterFilters`). `AttendanceTab.test.tsx`.

## A face is a control

Photographs landed on 25.08.2026, were finished on the 27th when the owner
reported that faces were off centre, could not be fixed by hand and sometimes
did not save at all, and were spread across the rest of the app on the 28th.
Five rules came out of it.

**A face opens the person it belongs to, unless something around it is already
a button.** `Avatar` takes a `fullSrc`, and passing it turns the picture into a
real `<button>` that opens the large copy over the screen. The owner asked for
it everywhere an avatar is drawn (28.08.2026), and «everywhere» has one
exception with no way round it: where the whole row or card is itself a button,
a nested one is markup the keyboard cannot resolve. So it is passed on
`WorkerInfoModal`, «Моя явка», the dossier's own photograph (through
`AvatarPicker`, which forwards it), the HR «Картка працівника», the archived
card, «Додані щойно», and the HR calendar's non-editable cards; it is left off
in `RosterPanel`, `PeopleList`, `IncompleteWorkersPanel`, the foreman's
attendance row and the editable HR cards, each of which says so in a comment.

**The exception is a shape, not a verdict, and «Р-11» (20.09.2026) is where one
row changed shape rather than going without.** The print picker
(`features/staff/PrintTargetList.tsx`) drew its whole row as one button, so the
face could not open — and that face is the only thing on a picker row that tells
two Петренки apart before a sticker is printed under the wrong payroll number.
The repair is the row losing its outer button: the `li` carries the border and
the hover, the face is one button and the name-and-number block is the other,
and they are siblings. What that costs is stated because it is real — the
selecting target is now the text block rather than the whole 56px row — and it
is the price of the picture being reachable at all. Anywhere else the same
change would be worth making, this is the pattern; a row that keeps its outer
button keeps its comment saying why.
`fullSrc` is a URL and not a boolean because the avatar is the 96px thumbnail:
enlarging that fills a monitor with four pixels.

**`className` lands on the outermost element `Avatar` draws.** That is the
button in `fullSrc` mode and the picture or the initials circle otherwise. It
used to go on the `<img>` in every case, so a card that centred its face was
correct for most of the plant and shifted the moment somebody was photographed
— the `<img>` was already filling a button the caller's margin never reached.
The sizes are `sm`/`md`/`lg` plus `xl` (96px), which exists for the one place
the face is the subject rather than a marker beside a name: the card a foreman
opens off a roster row, on a wall tablet at arm's length.

**Initials are a state, not a placeholder for a missing feature.** Most of the
plant has no photograph, `Avatar` falls back to a tinted circle of initials
computed from the name, and a broken image falls back the same way rather than
to the browser's torn-page glyph — a 404 is the normal answer for a picture
deleted on another screen while this roster was a couple of minutes stale. The
tint comes from the name so it does not move when a list is re-sorted, and the
palette is accent and info only: green and red already mean «відмічений» and
«не відмічений» two centimetres away. **An empty name gets no tint at all** —
a neutral surface and a «?». An empty name is not a person, and a coloured one
there reads as somebody whose photograph failed to load.

**A preview drawn FROM live input waits for the typing to stop.** The
registration form's circle takes both its letters and its colour from the name,
so «Петренко Іван» repainted it twelve times on the way in, a few centimetres
from the field being typed in (owner, 28.08.2026). `hooks/useIdleValue` holds
the value until it has been still for 1.2 s, trailing edge only — a leading one
would put «П» on screen instantly and then change it, which is the flicker with
an extra step in it. The call site clears it immediately when the field goes
empty, because a form that has just saved is not «still typing» and holding the
last person's initials over a blank form is the thing the pause was added to
prevent. Do not reach for this hook to debounce a request: `useLabelPreview`
does that, with a generation counter, because a stale answer arriving late is a
different problem from a stale one sitting on screen.

**A crop is offered back before it is accepted.** The server centres the face
itself — the cut-out's alpha channel is a person-shaped mask, and the crown,
the neck and the step at the shoulders are enough to put the eye line at 41% of
the frame's height, which is where portraits have put it since before
photography. It is still a reading, and hair, hats and a raised hand all move
it. So the upload answers with the picture and «Кадр правильний?» — «Так», or
«Змінити кадрування», which opens `PhotoCropEditor`: a square window dragged
and zoomed over the source frame with pointer events and no third-party
library. Afterwards the same editor stays available from the card as
«Кадрування», and only for photographs that have a source frame to re-cut.

**A failed upload is a line on the row, not a toast.** Registration used to
fire the photograph and invalidate the roster in the same breath, so the
refetch asked about the new hire while their picture was still going up and
drew the answer from a moment earlier: initials for somebody HR had just
photographed, and nothing on screen saying a photograph had been sent. The
refetch now waits for the upload to finish either way, and a real failure shows
on that person's own row in «Додані щойно» with the button that retries it,
holding the file so there is something to retry with. It is still not the
registration's failure (invariant 29) — the person is in the system, and saying
otherwise sends HR to add them twice.

## Порядок людей

> «ЛЮДИ НЕ ДОЛЖНЫ ПЕРЕМЕЩАТЬСЯ В СПИСКЕ НИ ПРИ КАКИХ ОБСТОЯТЕЛЬСТВАХ»
> — the owner, 22.08.2026

A foreman works down a list of fifty people with his finger. If a row moves
because he touched it, he loses his place — and four separate mechanisms were
moving rows. The rule that replaced all four is one sentence: **the comparison
of two people may not depend on anything that changes during the day.**

- **One comparator, everywhere: «посада → прізвище → id».** `compareWorkers` in
  `lib/roles.ts` is the ONLY way a list of people may be ordered on the
  frontend; `services/spec_order.py` (`worker_sort_key`, `sort_workers`) is its
  backend half, so a roster arrives already in that order and the client only
  confirms it. `useForemanDashboard`, `HRTab`, `RosterPanel`, `WorkerPicker` and
  `HRDashboardDirect` each used to sort their own way — three of them keyed on
  attendance first, which is «людина телепортується» stated as code.
- **Attendance, conflicts and output are never sort keys.** They are
  *properties*: a border, a chip, a counter on the tab. Whoever still needs
  deciding is found by colour, not by position — and, since 27.08.2026, by a
  band of its own above the list. `ConflictBand` draws the day's open
  disagreements over both «Персонал та явка» and the HR calendar, sharpest
  first: «був чи не був» is an argument about whether the day is paid at all,
  «різні години» about how much, «різні причини» about the paperwork. It is a
  second, short list — not a reordering of the long one, which is the whole
  point. It reads the WHOLE board rather than what the chips left, because a
  filtered roster hiding a disagreement is how one reaches 17:40 with it
  unresolved; it counts nothing the list below counts, so the two numbers
  cannot contradict each other. `has_conflict` from the server stays the
  authority on whether there IS a conflict — it also knows about the
  director's lock — and `conflictKind` only names which kind, off the same
  pool `core.timesheet.records_disagree` uses (a foreman's own auto row is the
  submit button, not a second opinion). `ConflictBand.test.tsx`, and
  `attendance-visibility.test.tsx` pins the grid staying put underneath.
- **Ukrainian collation is not cosmetic.** Python and JS both compare Cyrillic
  by code point, and «і», «ї», «є», «ґ» sit ABOVE «я» in that block — so every
  surname carrying one sank below every other name, in every roster, the live
  board and the salary sheet. The frontend uses `localeCompare(_, 'uk')`; the
  backend uses `name_sort_key`, which returns a string so pandas can sort a
  DataFrame column by it.
- **`spec_order` is the post's rank and comes from the server** — the director's
  drag-order of «Довідник посад», with the management head pinned above it
  (`_MANAGEMENT_HEAD` in `services/spec_order.py`, «Програміст» at its head).
  Three of the codes in that head are ordinary dictionary rows — «Програміст»
  always was, «Директор» and «Керівник зміни» since `b6e4d9a2c751` — and what
  is pinned for them is only their RANK, by a `setdefault` that runs after the
  dictionary has been read. That is what «завжди на самому верху» means in
  practice: the drag handle moves such a row inside «Довідник посад» and
  nowhere else, while every roster, timesheet and sheet goes on reading them at
  the top, in the order the head fixes rather than the order they were dragged
  into. A missing rank means `UNORDERED_SPEC`, one exported constant: the three
  call sites that each wrote `?? 9999` were sorting an unranked person ABOVE a
  post at the end of the dictionary.
- **«Не потребує відмітки» is decided on the server.** `is_management` ships on
  the roster from `role_service.is_management_worker`, which reads the bundle
  the person wears and nothing else. It used to read a list of job-title
  strings beside it; since 05.09.2026 the two titles on that list are posts
  like any other, and a post makes its holder management the only way a post
  can — by handing out a bundle marked `is_management`. A hardcoded list on the
  tablet can only ever know the posts that shipped with the build, and the
  director invents new ones at runtime. Management is drawn neutrally when
  unmarked — the warning treatment fired on the same six rows every morning and
  stopped being read.
- **Nobody is in their own attendance list** unless `workers.can_mark_self` says
  so (the dossier switch). A foreman's presence is written when he submits the
  shift; `get_allowed_workers` is the whole guard, so a forged `worker_id` meets
  the same rule. Read the SWITCH, never the attendance — a row that appeared or
  vanished when somebody was marked would be this bug again.
- **And whoever IS in their own list must answer before the shift goes in.**
  From 28.08.2026 «Зберегти зміну» opens a refusal instead of the confirmation
  when `computed.me` has no row in `state.attendance`, and «Моя явка» draws
  itself unanswered rather than switched on with nine hours. The server refuses
  the same submit; the panel asks first because the tablet is regularly offline,
  and a refusal that only existed on the server would let the queue swallow the
  shift and report it saved. Both sides, and the deadlock the trade filter used
  to create for a «Старший зварник», are in `docs/shifts-and-exports.md`.
- **The one place a row is allowed to move: the presence tabs, late.** Keeping
  «Присутні / Відсутні» means a marked row belongs on the other tab, so it used
  to vanish from under the finger that marked it. `LINGER_MS` (1.2 s) holds it
  where it stands, highlighted, and only then lets it move; the tab counters do
  not wait. This is a delay, not a second ordering rule.

Pinned by `roles.test.ts`, `useForemanLinger.test.tsx`,
`AttendanceTab.test.tsx`, `attendance-visibility.test.tsx` and, on the backend,
`test_worker_order.py` and `test_marking_rules.py`.

## The office columns on a screen the shop floor also opens

Three surfaces landed together on 27.08.2026 and they share one decision: how
the plant employs somebody is office information, gated on `EXPORT_SALARY`, and
a foreman's copy of the roster simply does not carry the keys. The card decides
by absence — `worker.employed_since !== undefined`, or the dossier's own
`employmentKnown` on the sibling column — because `null` is a real answer
meaning «не вказано», so it cannot double as «you were not sent this».

The axis itself — the three labels, the wash, the Badge tones, the Select
options — lives in `src/lib/employment.ts` and nowhere else. It started as one
`EMPLOYMENT_TINT` in `director.utils.ts` plus a private label map in
`ArchivedWorkerCard`, and adding «Стажер» in batch «Д2» meant editing both plus
four literal option lists. «Штат» and «Архів» read the axis as much as the
director's screens do, so it belongs beside `lib/roles.ts` rather than inside
one feature.

- **The employment tint is a wash, not a badge.** «Офіційно» is `bg-success/8`,
  «неофіційно» `bg-danger/8` and «стажер» `bg-warning/8` on the HR calendar
  card; no tint means nobody has said. Amber for the third because the paper
  trainee status is neither settled nor wrong: it is expected to end, and HR is
  reminded about it by name in «До заповнення» when it should have
  (`TraineeEmploymentPanel`). It says nothing about the person's POST — a
  «Стажер паяльщик» filed as «офіційно» washes green, and that is correct;
  `docs/database.md` §«The two office columns» has why the axes are separate. A badge on sixty cards would bury the one thing the calendar is
  for, which is who is here today. It is drawn as its **own layer** —
  `pointer-events-none absolute inset-0 -z-10` inside a `relative isolate`
  Card — and not as a second `bg-*` utility on the card itself: `Card` applies
  `bg-surface-raised` *before* the caller's `className`, so two backgrounds on
  one element race on stylesheet order. `isolate` is what makes `-z-10` mean
  «behind the content» rather than behind the card's own background.
- **A wash on the attendance screens, a badge in «Люди»** (batch «Д8», the
  owner: «почему в панели управления нет офіційно/неофіційно»). The two screens
  answer different questions, so the same fact is drawn at two strengths: the
  calendar and the «Огляд» roster are about TODAY and get the /8 wash, while
  «Люди» is about the person — a row there has three facts on it and this is
  one, and the open card repeats it in the header because «Явка», «Оплати» and
  «Журнал» are read with «Дані» closed. `EMPLOYMENT_TONE` is the same three
  colours as the wash: success, danger, warning. No badge where the key is
  absent and none where it is `null` — «не вказано» is a worklist entry in
  «До заповнення», not a label to repeat sixty times.
- **The dossier's «Оформлення» Select is `employmentKnown`, and the save is
  guarded twice.** `useWorkerDossier` sends `employment_kind` only when the
  column arrived AND the value differs from what the server sent, so a save by
  somebody who never saw the field cannot carry an opinion about it — the
  endpoint reads `model_fields_set`, where an absent key means «не чіпати» and
  `null` means «стерти». There is no way back to «не вказано» from any screen:
  the placeholder option is disabled, because mis-picking a dropdown must not
  erase what the office filed.
- **The «Оформлення» filter appears only once the column has been filled in for
  somebody** — `RosterPanel` and `HRTab` both check that before rendering the
  control. Nothing is backfilled, so on the day this ships the whole roster is
  NULL, and a filter whose every choice empties the screen is worse than no
  filter. It is cleared by «Показати всіх» along with the others.
- **The wash is drawn only if the person looking asked for it** (batch «Д7»).
  `RosterPanel` and `HRTab` gate both tint layers on `show_employment_tint`; the
  «Оформлення» filter is deliberately not gated, because the colours and the
  question are two different things and somebody who stopped wanting the board
  painted still has to be able to ask who is unofficial.
- **`highlight` on `Input` and `Select`** rings a field in `border-warning`
  with a soft ring. It means «this is the field you were sent here to fill in»,
  it is set only by a card opened from «До заповнення», and it **yields to
  `error`**: a server refusal is about what you just did, a highlight about
  what you have not done yet.
- **`NavItem.badge`** puts a count on a sidebar item or a top-bar tab. Zero and
  `undefined` both draw nothing — a badge reading «0» is a screen asking to be
  visited about nothing — and the accessible name carries the number, since the
  pill itself is `aria-hidden`.
- **`NavItem.minRank`** («И-6e», 16.10.2026) hides a section below a rung of the
  ladder, whatever is ticked: «Розподіл», the personnel board, opens from
  `SUPERVISOR_RANK` the way its routes do (`RequireRank(5)`). One predicate,
  `nav.opensSection(item, permissions, allowed, rank)`, decides for the panel
  (`ControlPanel`'s `visibleNav`, the rank from `rankOf(viewerRank, role)`) and
  for the dossier (`sectionsFor(…, rights.rank)`); without a rank a rank-gated
  section is left out, never named for somebody it would refuse. A remembered
  `director_active_tab` of `personnel` below rank 5 falls back to the first
  visible section like any other hidden tab, and `PanelSectionsField` never
  offers it — a bundle's list exists only below rank 5.

## What belongs to the account and what belongs to the browser

«Налаштування», the third tab of `MyProfileModal` (batch «Д7»,
`features/profile/SettingsPanel.tsx`). The owner asked for it «и в панели
бригадира и в панели управления»; the dialog is already mounted in all three
shells, so a tab here is a settings screen in the control panel, in HR and in
the foreman's panel at once, with nothing routed and nothing duplicated.
The dialog takes `onClose` and nothing else: the door to «Розподіл персоналу»
that ended the «me» tab from rank 5 (И-6, 09.10.2026) left with its `rank`
prop in «И-6e» (16.10.2026) and is the panel's section «Розподіл» now.

The tab holds two sections and the split between them is the point.

- **«Тема» is per browser.** `ThemeToggle` writes `localStorage` through
  `theme/useTheme.ts`, and the panel says so on screen: «Зберігається в цьому
  браузері — на планшеті в цеху може бути інша.» That is the correct behaviour
  and not a shortcut — the wall tablet in the shop and the office PC are lit
  differently and are signed in as the same people. The toggle was written for
  a settings screen months before there was one and had never been mounted.
- **«Підсвічувати оформлення» is per account.** It rides the session answer, so
  the same board is painted for one person in the office and plain for another
  on the next desk, on whatever computer either of them sits at. `useUiSettings()`
  reads it off the `check-session` query every panel already holds, which is why
  the roster never paints once in the shipped state and again a moment later.
- **The switch follows the server, not the click** (invariant 29). It is drawn
  from the query, the mutation invalidates `foremanKeys.session()`, and a refusal
  leaves the switch where it was with `error.message` in the toast. The toast
  names which way it went — «Підсвічування оформлення увімкнено» — because
  «Збережено» on a screen of switches does not say what was saved.

`RosterPanel` takes `showTint` as a **required prop** rather than calling the
hook, and the two reasons are worth keeping: it renders fifty memoized cards off
one boolean, and three test files mount it bare with no `QueryClientProvider`. A
hook inside it would put a network read behind every one of those. `MainTab` and
`HRTab` call `useUiSettings()` — both always sit inside a provider — and pass it
down.

## A card whose subject is «what changed» draws nothing when nothing did

`ChangeFeed` («Що змінилося», the top of «Огляд») sits directly under the live
shifts, and it used to render eight rows of the action journal unconditionally.
On the ordinary morning when nothing had happened since yesterday, that was a
hundred pixels of yesterday's news between the director and the roster — and an
empty state saying «Поки без змін» is the same hundred pixels with fewer words
in it. Since 27.08.2026 the card **returns `null` unless something is new**: it
is a notification, not a fixture, and pressing «Переглянуто» closes it.

New is measured against a watermark — the highest journal id this browser has
acknowledged, in `localStorage`. Per browser rather than per account on purpose:
it records that THIS screen has been read, which is the question a director asks
of the machine in front of them. A glance is not an acknowledgement, so the mark
is never cleared on render.

The card shows three lines. «Показати всі» appears only when there are more than
three, and opens a `Modal` paging five at a time through **the new ones only** —
that is what the card counts and what «всі» means on it. Anything older is a
different question with a screen of its own, so the footer carries «Перейти в
журнал» instead of the window quietly becoming a second, worse journal. The tab
switch arrives as a `goToJournal` callback threaded down from `ControlPanel`,
the same way `goToHit` moves the global search between sections: the panel's
sections are tab state, not URLs.

## «Нововведення»: a section for the director, a mark for everybody else («Ю»)

The list of what changed on the site lives on the server since «Ю»
(17.10.2026): `Backend/data/changes.json`, read by `services/changes.py` and
served whole by `GET /api/v1/changes` (anybody with the panel). One read,
`useChanges` (`features/control-panel/changes/`), polled every five minutes,
feeds three things and the update detector:

- **The section «Нововведення»** (`sections/ChangesTab.tsx`), after «Система»,
  `minRank: FULL_AUTHORITY_RANK` — the director and the programmer. On top
  «Версія 1.02.07 · збірка Пт 16.10.2026 17:58» and «Остання зміна …»; a filter
  row «Період: від … до …» (the last thirty days by default, «весь час» clears
  both ends), «Тип», «Розділ»; the list newest first, grouped under «П'ятниця, 16
  жовтня 2026», each row the time, a kind chip (Нове `success`, Виправлено
  `info`, Змінено `warning`, Прибрано `neutral` — muted tones, never the accent),
  the section's name, the sentence and the signature. «Завантажити Excel» asks
  `GET /director/changes/export.xlsx` with the same filter (rank 6 on the
  server too). Zero state: «За цей період змін не було». Nothing is marked read
  here — it is the whole list, not a notice.
- **The «нове» mark on a section's tab** (`NavItem.dot`, drawn by `Sidebar` as
  the word on the wide rail and a dot on the narrow one, by `TopBar` as the
  tab's badge; a count wins over it): an entry about that section newer than
  BOTH the person's «Прочитано» (`seen_at`) and seven days ago
  (`freshBySection`, `FRESH_DAYS`). An entry about a place outside the panel
  (`station`, `cabinet`, `phone`, `tablet`, `bot`, `site`) marks nothing — there
  is no tab for it — and the «Нововведення» tab never marks itself.
- **The same «нове» for an unread «Звернення»** («ЗК-4», P-180 D8): the office
  card (`WorkerRequestsPanel`) has ONE home per reader, `requestsHome` — the
  first of its three mounts that renders for him, in the order «Люди › Оплати»,
  «Люди › Список» (the foreman's «Штат»), «Система › Стан»; each mount's
  condition lives in that module once and `PanelItemBody` reads it from there.
  A reader who holds `export_salary`, `answer_staff_requests` or
  `answer_bug_reports` and whom none of the three reaches (a bundle narrowed
  past them, a bug reader without «Стан») gets the **fallback**: the card above
  the first tab of his first open section, once, never beside a mount of its
  own. Without any of the three rights there is no home and nothing is asked.
  While an open written request (`pay`, `other`, `bug`) has no `seen_at`, the
  home tab and its section carry «нове», OR-ed with the change marks; a count
  still wins. The count (`useUnreadRequestCount`) is the card's own read
  (`queries/director.workerRequestsQuery`: one key, one 120 s poll, the same
  dashboard signal) and counts exactly the rows the card marks «Прочитано» when
  opened — the old `payout` / `raise` / `dispute` rows are never opened, so
  never counted. It is state, not a visit stamp: the mark goes out when the
  last unread row is opened, never by visiting the section.
- **One line inside that section** (`ChangesStrip`): «Нове у цьому розділі: {the
  newest sentence}», «ще N» opens the rest, «Прочитано» sends the newest entry
  of the WHOLE list (as the «Р-24» card did) and clears every mark at once. The
  card above every section (`ChangesCard`) is gone.
- **No version line at the bottom of the panel** («Р-27e», the owner
  11.11.2026: «в нововведениях … этого с головой хватит»). The site's
  version is told once, on top of «Нововведення»; `VersionLine` is gone.
  **No stale line and no «Оновити зараз»** (the owner,
  31.10.2026, «Ю-7b»): the server's version from this read goes to
  `noteServerBuild`, so the panel is the worker's second detector beside its
  own five-minute look, and the build is applied by the PWA rule below at the
  first safe moment, with nothing on screen. `StaleVersionLine`,
  `UpdateBanner` and `hooks/useAppUpdate.ts` are gone — never bring a button
  back: whoever would press it is served by the rule within a minute of
  leaving the screen.

**The rule for writing an entry** is unchanged from «Р-24»: **it lands in the
same commit as the change it describes**, so it reaches the plant with the
build that carries it. One object appended at the END of `changes.json`:
`at` — when the sentence was written, read from the clock, with its offset,
never ahead of it and never earlier than the entry before it; `kind` — `new` /
`fixed` / `changed` / `removed`; `section` — a panel section id
(`core/role_registry.PANEL_SECTIONS`) or one of the places outside it
(`services/changes.OUTSIDE_AREAS`); `text` — ONE short Ukrainian sentence of at
most 120 characters (`MAX_TEXT`), in the words of the person it changed things
for, saying what changed and where — no cause, no history; `details` —
optional, only when the person needs more: one to four lines joined by `\n`,
at most 600 characters, each a plain fact (what was before, what to do now,
where to click), none repeating the sentence; neither the sentence nor a line
opens with «Тепер», «Відтепер», «У цьому оновленні», «Зверніть увагу» or «Ми »;
`by` — «Стас, програміст». The list shows the sentence and a «Докладніше»
button that folds the lines out in place; the Excel has them in «Докладніше».
Every entry keeps this shape, the history included — «Ю-8» (30.10.2026)
rewrote all 126 older entries into it with every fact kept.
`tests/test_changes.py` checks all of it.
A change nobody on the floor or in the office would notice gets no entry. A
`main` push that touches the product without an entry gets one warning line
from the language gate (`scripts/check_changes_entry.py`), never a failure.

«Прочитано» sends the newest entry shown, not the time of the press — the
reason is in `docs/auth.md` («Нововведення» — what this person has already read).
Its pre-«Ю» path `PUT /auth/changes-seen` was removed on 21.10.2026 (Ю-6):
the deploy of 07:41 that day shipped the «Ю» bundle, which posts only to
`POST /changes/seen`, and nothing else called the old one.

## A measured indicator needs re-measuring for reasons React cannot see

The `Tabs` pill is one absolutely positioned element moved with a transform, so
its `left` and `width` come from `offsetLeft` / `offsetWidth` at the moment the
effect last ran. That effect was keyed on the active tab and the number of tabs,
with a `ResizeObserver` on the row.

None of those changes when a badge does. The journal's tabs carry counts, so
clearing the search box takes «Усі 12» to «Усі 139»; the buttons widen, the row
is full width and does not, the observer never fires — and the pill sits
visibly off the tab it belongs to (owner's screenshot, 27.08.2026). The fix is
both halves: the effect also depends on a string of the primitive badge values,
and **the observer watches every tab button**, not only the row around them.
Anything whose size is read rather than declared needs the same treatment — a
badge, a font arriving late, a container squeezed by a sibling.

Note what the bug was NOT: the active tab itself never moved. Search narrows
what a tab holds; it does not choose the tab, and
`AuditTab.test.tsx` pins that separately from the geometry.

## A closed day answers a different question than today

Clicking a person in the HR calendar opens their card — on **today**. On a date
that is already over it opens `DayMarksModal` instead: who marked them, at what
time, for how many hours, with the drafts and the overrides flagged.

The card has room for one marker and shows the one the merge would take, so on
an old day it answers the wrong question. «Чому стільки годин» is the only
question anybody opens an old date to ask, and the answer is usually two foremen
and two different numbers.

- **Every card is clickable on a past date**, including the ones the ladder puts
  out of reach: reading who marked somebody is not editing them.
- **The ladder decides the way out**, not the way in — «Відкрити картку
  працівника» is in the modal's footer only for a viewer who may actually open
  it. Nesting that button inside the card button would be a button inside a
  button, which this screen forbids elsewhere for the same reason.
- Nothing is fetched: every mark is already in `liveAttendance`.

## Two screens that answer the same question answer it with the same code

The HR calendar and the roster both say who was here today, and they used to
derive it separately — so they disagreed. `HRTab` walked `liveAttendance` and
skipped every row whose status came back unmarked, which meant a person nobody
had decided about was not merely unlabelled: they were absent from the screen.
«HR заходит, и у него есть сразу весь список всех» (owner, 19.08.2026) is a
description of `RosterPanel`, which has walked `workers` and looked attendance
up by id since batch 12.

The same rule closed the print picker in «Л-1» (12.09.2026). «Друк» exists in
two places — the foreman panel's tab and the worker cabinet's — and both ask
one question: for whom. `features/staff/PrintTargetList.tsx` is the single
answer, imported by both, and the two label roles, the run clamp and the
sentence under «Роль» travel with it rather than being written twice. Whether
either screen offers the list at all is decided by one server flag,
`print_for`, and not by a right the screen looks up: reach is a right AND a
post's ділянка, so a client that recomputed it would get it wrong for exactly
the person this batch was about.

**«Ч-4» (16.10.2026): the holder's own row is the first row of «Друк», always.**
`PrintPanel` takes `selfName` and `selfPrintRole` from the session (the control
panel's `useManagementSession`, the foreman panel's check-session answer through
`ForemanDashboardDirect` → `ForemanDashboard`) and hands `PrintTargetList` a
`self`, drawn above the search as «Я — {ПІБ}» with «№ {код}» under it. The
roster is the attendance list and drops the holder unless «Може відмічати себе»
is on, which left a senior with the switch off no row of his own; the row now
never depends on the switch or on `print_for`. With `print_for = 'nobody'` the
list is that row alone, chosen from the start, under the sentence that says why
nobody else is listed — `showRoster={false}` hides the search and the roster
states, and the roster is still not requested. The old pointer to the phone
(«Етикетку собі друкують у кабінеті…») is retired. Picking it prefills «Роль»
from `print_role` on check-session, the way a roster row's `print_role` does.
The cabinet's `CabinetPrintTargets` is unchanged.

**«Л-2d» (16.09.2026) finished that argument for the role code itself: no screen
works out a rank, a caption or a landing from `system_role` any more.** The code
is `post_{spec.id}` for most of the plant, and the client's own table of role
codes — `SYSTEM_ROLE_RANK` in `lib/roles.ts` — has a row for the seven builtins
and for nothing else, so every rank gate read a foreman as a line worker and
offered him buttons the server then answered 403 to. The answers now ride on the
wire: `rank`, `role_label`, `landing`, `admin_view` and `guards` on
check-session; `role_rank`, `runs_a_brigade` and `marks_own_hours` on every staff
row. Three rules hold the client side together.

- **`rankOf(serverRank, roleCode)` is the one reader**, and it falls back to the
  table only when the field is absent — an old bundle cached on a phone, never a
  present answer. It is written with `??`, not `||`: rank 0 is a real answer and
  `||` would push a line worker back onto the table that cannot name his bundle.
- **The warehouse's «кому видаємо» list is `runs_a_brigade` and no longer a set
  of literals.** `FOREMAN_ROLES = {'sub_admin'}` is gone; `selectForemen` filters
  the flag the server computed from the BUNDLE's rights, so a panel right ticked
  onto one person's card — which the plant's one foreman carries — changes what
  she may open and not who receives material.
- **A caption for a post bundle comes from the row, and says which kind it is.**
  `systemRoleLabel` still answers nothing for a `post_\d+` code, deliberately;
  the screens that draw a person print `role_label` beside a `Badge` reading
  «посада» or «набір прав», because «Директор» is both a post and a bundle and a
  card that shows the word alone cannot say which one somebody is wearing.

- **The roster is the list; attendance is a lookup.** Build a
  `Map<worker_id, LiveAttendanceRow>` and iterate `workers` — never the other
  way round, or the screen can only show people somebody has already touched.
  Key by `worker.id`: `ix_workers_full_name_lower` is deliberately not unique,
  and a list keyed by name silently collapses two namesakes into one card.
- **`director.utils.ts` owns the three states.** `resolveAttendanceStatus`,
  `matchesStatusFilter` and `ROSTER_STATE_FILTERS` are the single source for
  `present | absent | unmarked`, and `ABSENCE_REASONS` carries both visual
  dialects (chip classes and `BadgeTone`) so the two screens cannot drift on
  what «Лікарняний» looks like. `unmarked` is not a kind of absence — collapsing
  it into «Прогул» is what made the panel read as a list of absentees.
- **A counter nobody can open is a complaint waiting to happen.** Every StatCard
  on the calendar is a filter button, the same move as `MainTab.focusRoster`,
  and the counters keep describing the whole day while the list below narrows.
- **«Відмітив: Бражник С. · 09:14».** The hour comes from
  `attendances.marked_at` via `formatMarkClock`, which reads `HH:MM` out of the
  ISO text rather than re-parsing it — the backend has already converted to
  Europe/Kyiv, and `new Date()` would re-render it in the viewer's own zone. No
  stamp means no hour: the card names the foreman and stops, because a marked
  row whose minute is unknown is not the same as one nobody touched.

`attendance-visibility.test.tsx` pins all of it, including the empty board — a
day with no marks is a roster waiting to be marked, not «сьогодні всі присутні».

## Two counts of one day, and neither of them is «скільки зробив»

`today_total` is labels **printed** (`print_logs`). `today_output` is work
**recorded** (`work_logs`, net of scrap, merged by the same `core/output.py`
the evening export uses). They are two answers to two different questions and
they disagree all day by design: the label goes on before the battery is built,
the work is written up after it. For years the shop board and every roster
showed only the first one, under a heading the plant read as the second.

Owner decision, 22.08.2026: **«оба числа рядом»** — both, side by side, each
under its own word. It applied to the TV board (`ShopDashboard`, retired
11.11.2026, «Р-27b») and applies to the director's roster (`RosterPanel`), the mobile staff card (`StaffCard`) and the
«Виробіток» tab of «Люди» (`PersonOutput`).

- **Never show one without naming it.** «Друк» and «Записано», not «шт».
  A bare number on a wall is what created the confusion in the first place.
- **«Записано: 0» is the truth, not a gap.** Nothing is recorded until a
  foreman writes the shift up, so the column is honestly empty for most of the
  day. Do not fall back to the printed figure to make it look populated.
- **The board is still ordered by what was printed**, and says so under the
  heading. Ranking by the recorded column would leave the wall looking broken
  until the evening.
- **Neither figure is computed on the client.** Both arrive on the payload;
  every screen that summed rows its own way is how a doubled total stayed
  invisible for months. `RosterPanel.test.tsx` pins the pair.
- **A line nobody can fill is not reserved, it is not drawn.** «Відмітив: …»
  used to be present on all fifty cards and merely `invisible` where no foreman
  had marked anybody, so the footers of a row would line up. `mt-auto` on the
  footer already lines them up, and the reservation cost a blank line on every
  card of a morning roster — half of «карточки очень большие, много пустого
  пространства» (owner, 29.08.2026, batch «Д10»). The other half was padding:
  the card is `p-4` with `gap-2`/`gap-1`, the density of the HR card. The
  employment badge stays on its own line regardless — putting it back beside
  the name reopens the «Керівн…» defect closed in «Г6», because `sm` measures
  the viewport while the card lives in a three-column grid. **The stealth card
  below the divider is a second copy of this markup and changes mirror-image.**

## Dialogs, and what an open one costs

«Модалки страдают, лагают» (19.08.2026) was three separate things, and none of
them was the dialog's own content.

- **No `backdrop-blur` anywhere.** A full-screen blur re-composites the entire
  page beneath it every frame — on «Персонал та явка», that is fifty cards, on a
  shop tablet. Worse, the layers underneath were blurring their own backgrounds
  too (`TopBar`, the foreman's bottom bar, `AbsenceModal`, `ReadOnlyShift`, the
  attendance tab's sticky header), so it was blur over blur. All of them are
  opaque now; `--p-overlay` in the light theme went 0.45 → 0.62 to keep headings
  from reading through the dim without it. If frosted glass is ever wanted back,
  it is a per-surface decision, never on a full-screen backdrop.
- **The page beneath an open dialog is `inert`.** `Modal` sets the attribute on
  `#root` (the dialog is portalled into `<body>`, beside it) and removes it when
  the last dialog closes — a module-level counter, because dialogs nest and a
  confirm closing over the dossier must not hand the page back. That is a
  correctness fix as much as a speed one: the fifty cards behind the dossier
  were in the accessibility tree and a screen reader read them as part of it.
- **The page beneath an open dialog is locked by `html.dialog-open`, never by an overflow on `<body>`.** `Modal` adds the class with the first dialog and removes it with the last, beside `inert`; the rule (`overflow-y: hidden`, inside `@media screen` so a page printed with a dialog open prints whole) sits on `<html>`, where the page scrolls, and `html { scrollbar-gutter: stable }` keeps the scrollbar's room so nothing shifts sideways (`html.kiosk` keeps no gutter). Until 16.12.2026 every dialog wrote `body.style.overflow = 'hidden'`: `<body>` became a scroll container that never scrolls, every sticky bar resolved against it, and on a scrolled page the panel's header and side menu flew off the screen while the page under the dialog still moved with the wheel. `src/test/scroll-container.test.ts` refuses the inline style anywhere in `src/`; `e2e/dialog-lock.spec.ts` (`npm run e2e:fit`) measures it in a browser.
- **`BlockingOverlay` is the curtain for a gap between two valid states**, not a
  loading spinner — `Spinner`, `Skeleton` and `FullScreenLoader` cover waiting.
  It sits above the modal layer (`z-[1000001]`) because it is normally raised
  from inside a dialog, and it paints `--p-overlay` with no blur like everything
  else here. Two users today: the seconds after you change your own role, while
  the panel re-reads itself under the replacement cookie, and `SessionExpiredGate`
  announcing a session that really did end. The spinner inside it is
  `aria-hidden` — the overlay already carries the same sentence as its accessible
  name, and without that a screen reader read it twice.
- **A card that stays open does not take live props.** The person page
  (`PersonPageBody`, through `useWorkerDossier`) snapshots its subject, exactly as it already snapshotted the attendance marks.
  `useDirectorData` refetches every 120 s (invariant 24) *and* on every
  `notify_dashboard("attendance")` — that is, on every mark any foreman in the
  shop makes — and each push handed the dossier a newly built object,
  re-rendering a thousand-line card. «Оновити» is the way to fresh data; the
  one control that must not wait for it, the panel-access switch, settles on the
  value the server confirmed (`PersonPageBody.test.tsx`).
- **One person is one place: «Люди».** Dealing with somebody used to mean
  knowing which of three sections they lived in — «Штат» registered them,
  «HR-календар» marked them, «Журнал» recorded what was done to them — and
  their rights were behind a full-screen blur opened from a roster in a
  fourth. «Люди › Список» is ONE searchable list (surname **or** payroll
  number: «хто такий 014» is asked as often as «де Петренко»), and a person is
  ONE card — see «Люди: один список, одна картка» below. «Явка» stays where it
  is — it answers a different question, a whole day rather than a whole
  person. `PersonPageBody` gets a `key` of the worker id, because the hook
  below snapshots on mount.
- **The dossier is a folder, not a file.** `useWorkerDossier` keeps every
  query, mutation and rule — who may hand out which bundle, what a save
  actually sends, which snapshot is being shown — and renders the sections
  from `sections/dossier/`: `DossierAttendance`, `DossierFinances`,
  `DossierVisibility`, `DossierRights`, `DossierPanelAccess` and the
  `DossierPasswordStep` screen. Since «Ч-2» (16.10.2026) `DossierVisibility`
  («Видимість» on «Дані») holds the stealth level and its paperwork and nothing
  else: «Може відмічати себе» moved to «Права» (below); «Поза рейтингом»,
  which moved with it, went with the shop-floor TV board («M2-31», 11.11.2026).
  Under «Може відмічати себе» the tab says where the switch starts on the
  person's post — «За посадою: увімкнено» or «За посадою: вимкнено», from
  `self_mark_default` on the staff row («Ч-1») — so a hand-set deviation reads
  at a glance; absent on an older server, it says nothing. They are
  presentational and take answers,
  not the data to work them out from, so a second opinion about the ladder
  cannot grow in one of them. It was one 1380-line file where a change to
  the pay rates sat forty lines from a change to somebody's rights. The
  rules themselves live in `useWorkerDossier`, which is what let three cards
  (the «Люди» card, «Огляд»'s dialog, HR's «Картка працівника») fold into one
  page in 3d-1 without a rule moving.

## The trial question: put to two ranks, closed for an hour

`TraineePromotionModal` was the product's one `dismissible={false}` dialog from
03.09.2026 until 20.09.2026: the plant pays a trainee rate to somebody who
stopped being a trainee since the sixth day, and a question that goes unanswered
costs money every day, silently. **The owner withdrew the blocking rule on
20.09.2026 («Р-17»)** and narrowed the question in the same sentence: «не
старшие, не директор и не программист — только груп лидер и керівник зміни».

- **Who is asked comes from the server.** `GET /foreman/check-session` ships
  `asked_about_trials` («Груп лідер» and «Керівник зміни» — rank 4 and 5 with
  `submit_reports`); the tablet does not even request the list without it, and
  the control panel counts the open questions on «Люди» from the same flag
  (`useOpenTrialCount`, the section's own query key, a dashboard signal from the
  night that opens a question). `may_end_trial` («Груп лідер» and above) is a
  separate answer — the panel's «Стажування» list draws «Не пройшов стажування»
  from it and shows HR, who promotes but may not end a trial, the rank instead.
- **The cross is «Пізніше, через годину».** Escape, the backdrop and the cross
  all hand the close to `useTraineeSnooze`, which hides every question on the
  list for an hour in `sessionStorage['trainee_prompt_snooze']` — every one, not
  the one on screen, because hiding only that one opens the next at once, the
  same lock with an extra tap. A 60-s tick brings them back; a question that
  arrives after the close is shown at once; a new browser session asks again.

Four more things about it are worth keeping if it is ever touched:

- **The choices are the server's, never the screen's.** `choices` arrives in the
  payload, already filtered against the live dictionary and against the posts
  that hand out authority. The screen renders that array and composes nothing;
  the same filter runs again on the way back in, so a stale tablet is refused
  rather than obeyed.
- **The next question opens with nothing selected.** The body is a child
  component keyed by the promotion's id, so React resets the choice — an effect
  clearing it would be a cascading render, and carrying it over would be one tap
  from promoting somebody into a trade nobody picked for them.
- **The counter counts up.** `«Питання 2 з 3»` is derived from how many this
  tablet has answered in this sitting plus how many are left, because the list
  shrinks as they are answered: reading it from the list alone gives «1 з 3»,
  «1 з 2», «1 з 1», three questions that never appear to advance.
- **It is polled, not pushed.** `useTraineePromotionsQuery` refetches every 30 s
  with `staleTime: 0`, because whoever answers first answers for every brigade
  and the other tablets are standing in front of a modal with no reason left to
  be there. A cached «yes, still open» is the one answer this query must not
  give. `TraineePromotionModal.test.tsx`.

### Three answers and «день N з M» (batch «Э», 17.10.2026)

- **The third answer is one component behind both doors.** «Продовжити
  стажування» opens `components/trainee/ExtendTrialForm` in place of the pick
  on the tablet (the footer's buttons step aside, so the dialog never shows
  five answers) and under the row on «Люди». Days 1…30, starting at the post's
  own (`extension_default_days` in the payload), and a required reason ≤ 120;
  the submit stays grey until both are right and the hint under the fields
  says which one is missing (`lib/trialProgress.readExtension`). Inline, not a
  dialog, and no confirmation: the extension changes nothing about the person
  and the question comes back by itself — it is its own undo. A refusal keeps
  the fields as typed (invariant 29).
- **Nothing on a screen counts days.** `lib/trialProgress` only prints what
  the server counted with the night's own query (`services/trainee_stage.py`):
  the card's line («Стажування: день 3 з 5 — відмічені 13.10, 14.10, 16.10»,
  «· продовжено 20.10.2026: …» after an extension, «жодного відміченого дня» —
  never «день 0»), the «3 з 5» badge on the tablet's attendance row (also in
  the row button's aria-label, which replaces its content), and «Люди →
  Стажування» (`TraineeStagesPanel`), the list of running stages with
  «Завершити стажування зараз» per row. HR works from her own shell
  (`HRDashboardDirect`), so its «Штат» mounts the same two components — the
  question list and `TraineeStagesPanel` — behind `register_workers`, never
  copies. On the person's card a running internship's start folds into the
  trial's line («Стажування: з 14.10.2026, день 3 з 3 — …»): one line opening
  «Стажування:», not two.
- **«Днів стажування» in «Довідник посад»** is drawn on trainee posts only and
  saves on blur or Enter, like the rate Select beside it; a number outside
  1…60 is named under the field («Від 1 до 60») and never sent. The unit
  («днів стажування») stands beside the number, because once a value is in the
  field its placeholder is gone.

## Window-virtualized lists

**Nothing is virtualized today.** Batch 10 removed the virtualizer from both rosters: with the viewport not overlapping the measured span, `calculateRange` collapses to `startIndex = endIndex = 0` and renders `overscan` rows into a container sized for all of them — which is what the owner saw as twelve cards above an empty band. Two attempts at keeping the offset honest (`0a03caf`, `3d9364b`) did not settle it, and at fifty workers there is nothing worth virtualizing: the re-render cost that justified it is paid by `memo` on the card instead. `useWindowListOffset` and `useVirtualScaleReset` stay in the tree with their tests — they are correct, and past roughly 300 workers the lists will want them again. Everything below is what to do when that day comes.

Two long rosters used to scroll with the page rather than in a box of their own: «Персонал та явка» (`RosterPanel`) and the phone admin roster (`AdminDashboard`). `useWindowVirtualizer` positions every row absolutely inside a container and learns where that container begins from a single number, `scrollMargin`. **When that number disagrees with the container's real position, every row is displaced by exactly the difference** — the card reads as empty with the people far above or below it.

**Get the offset from `useWindowListOffset` (`src/hooks/useWindowListOffset.ts`), never by hand.** Both screens rolled their own and both were wrong the same two ways:

- **`offsetTop` is not a document position.** It is measured from `offsetParent` — the nearest positioned ancestor — and rounded to an integer. Nothing above these lists is positioned today, so it happens to agree; adding `relative` to a Card or a layout wrapper would break the roster while looking innocent. The hook uses `getBoundingClientRect().top + window.scrollY`.
- **One `resize` listener is not enough.** The panels above the roster change height when text rewraps, when a dashboard push lands and when the column count flips, none of which fires `resize`. Browser zoom does fire it, but the handler measures synchronously, before the re-layout it triggered has settled. The hook uses a `ResizeObserver` on `document.body`, which is level-triggered and reports the value once the layout is at rest. **Its equality guard is a correctness requirement, not an optimization:** the list's own container grows as rows are measured, which changes body's height, which wakes the observer — without the guard that is an endless render loop.

**Measured row heights must be dropped when the layout changes scale — use `useVirtualScaleReset` (`src/hooks/useVirtualScaleReset.ts`).** A virtualizer remembers how tall each row turned out to be in `itemSizeCache`, and that cache is cleared in exactly three places (verified in `@tanstack/virtual-core/dist/esm/index.js`): `measure()`, `enabled: false`, and a change of lane count. **A change of layout clears nothing.** Narrow the window and the cards start wrapping: the rows on screen re-measure themselves while every row below the fold keeps its old height, so `getTotalSize()` adds up numbers from two different layouts and the list ends somewhere its rows do not. The hook watches the list's own **width** — which moves under zoom, on a resize, when the sidebar folds and when the grid drops a column, so one rule covers all four — and calls `virtualizer.measure()`. Its width guard is a correctness requirement for the same reason the offset hook's is: the container's height changes constantly as rows are measured, and that wakes the same observer.

Its `onRescale` argument carries the size estimate across the change. That matters because `measure()` leaves every row unmeasured, and the estimate is what places all of them until they are looked at — an estimate left at the old scale puts the total right back where it was. `RosterPanel` samples the estimate from the last measured row, and a ref callback only fires when a row mounts, so after a reflow that keeps the same rows on screen nothing else would ever refresh it.

**Do not fold the column count into `getItemKey` instead.** That was tried: it keeps the old layout's heights alive on purpose, hoping the user zooms back — precisely the stale data the reset exists to drop. A column change cannot happen without a width change, so the reset already covers it.

jsdom reports zero geometry, so none of the placement can be tested there; `attendance-visibility.test.tsx` pins the re-chunking contract, `useWindowListOffset.test.tsx` pins the measurement and the loop guard, and `useVirtualScaleReset.test.tsx` pins the invalidation (it turns on a width comparison, not on real geometry, so it is fully testable). The placement itself is verified by hand: zoom from 50% to 200% and back, slowly, through every step, watching that the cards stay under the filter row and that the list ends at its last row.

## State and API layer

- Server state: TanStack Query, 30 s `staleTime`, `refetchOnWindowFocus`.
- **A refusal is not retried** (`retryUnlessRefused`, `main.tsx`): the default client retries three times on a network failure or a 5xx and never on a 4xx, because a 403 or a 404 says the same thing 7 s later and the screen that should show its sentence waits for it. A 429 is a 4xx and is not retried either. A query that wants another rule sets its own `retry`; the auth queries already say `false`, so the 401 road (`sessionFailure`) is unchanged, and a failed poll's «не оновився» line appears at once on a 4xx.
- Client state: zustand + `persist` → localStorage keys `auth-storage`, `foreman-ui-storage`.
- **A persisted map that decides what is VISIBLE must be a block list, not an admit list.** `useForemanStore.activeFilters` was the second half of «50 за списком, показано 12»: a post appeared on «Явка» only if its key was explicitly `true`, nothing ever seeded it from the roster, and the map survives in localStorage — so a fresh tablet showed nobody, and a tablet where a foreman once tapped one chip never showed a post added afterwards. It is now `false` hides / absent shows, keyed through `normalizeRoleKey`, with `version: 1` + a `migrate` that throws the old map away — the same stored `true` means the opposite thing under the new rule.
- **A backend rule mirrored on the client is a fallback, never the truth.** `src/lib/roles.ts` still ships `SYSTEM_ROLE_RANK` / `SYSTEM_ROLE_ORDER` / `SYSTEM_ROLE_LABELS`, but since batch 10 the bundles are rows the director edits, so any screen that can reach `GET /admin/roles` renders from that answer and keeps the static maps only for the login gate and the frame before the query resolves. The same goes for *which* rights may be handed out: the panel greys a checkbox out from the server's `viewer_permissions`, never from a guess based on the viewer's role code — a guess produces a 403 after the click instead of a disabled control before it.
- HTTP: `src/api/client.ts` is the **only** place that calls `fetch`. It always sends `credentials: 'include'`, and `ApiError` unwraps FastAPI's `detail` (including Pydantic validation arrays), so a caller can show `error.message` directly — it is already Ukrainian. Base URL from `VITE_API_BASE_URL`. `api.download()` handles the two Excel routes, which answer with a file on success and JSON on failure.
- **A dead session is reported once, centrally.** `client.ts` calls the handler registered through `setSessionExpiredHandler()` whenever an answer is 401, and `SessionExpiredGate` (mounted in `App.tsx`, outside `<Routes>`) turns that into «Сесію завершено» and a trip back to `/`. Two exemptions are load-bearing: paths under `/api/v1/auth/` and `/api/v1/foreman/auth` answer 401 for a stale QR code or a wrong password, and signing somebody out there would break the flow trying to sign them in; and the unattended route — the production stations under `/station/` (`/tv` and `/tablet` were the others until they were retired on 11.11.2026, «Р-27b» and «СК-9b»; both are now redirects to `/`) — is never redirected at all, because nobody is standing at any of them to log back in and a kiosk pushed off its screen stops the line. Before this each caller was left to notice a 401 on its own and none of them did — the panels simply kept their empty tables (owner report, 19.08.2026). Batch «З» added the phone's three table routes to the exempt prefixes (`/api/v1/production/workplace/`, `/api/v1/production/bind`, `/api/v1/production/release`). `/w/:code` is an **ordinary signed-in route**, not an unattended one — the worker's own session on the worker's own phone — but a phone that opens a table's QR while signed out is answered by that screen's own sign-in prompt («Увійдіть, щоб зайняти стіл …»), not by a trip to `/`.
- **Three app-wide overlays live beside `SessionExpiredGate` in `App.tsx`**, outside `<Routes>` so each survives navigation, and all three skip `/station/*` through the shared `isUnattendedRoute()` (`/tv` and `/tablet` left the list when they were retired, 11.11.2026, «Р-27b» and «СК-9b») (`src/App/unattendedRoutes.ts` — one list, because a fourth overlay that forgot one path would take a station off its table code; matched by whole path segment, so a future `/stations` is not waved through).
  - `PasswordChangeGate` — while `/foreman/check-session` says `must_change_password`, a full-screen «Придумайте свій пароль» form replaces everything, with no «Пізніше» and no way round it: a password a director issued was spoken out loud and is known to two people, which is acceptable for exactly one login. It is the only caller of `POST /foreman/change-pin` in the product.
  - `RoleChangeNotice` — «Вашу роль змінено: Працівник → HR-Менеджер», read once from `GET /auth/role-notice` and cleared with its `ack`. It cannot be a toast: the role change bumped `token_version` and killed the session any toast would have been drawn in. One component for both directions — a promotion is read by somebody who now signs in with a password, a demotion by somebody back on the QR code.
  - Both read the session through `authKeys.managementSession()`, **not** `foremanKeys.session()`, and the split is deliberate. The panels tuned theirs to `gcTime: 0` so a kiosk cannot cache its way into looking signed in; an overlay mounted for the life of the application is an observer that never unmounts, and `gcTime` never fires for one of those — sharing the key would have quietly retired that setting product-wide. Logins that happen without a page load (`MobileAuth.finishManagementLogin`, `ForemanDashboardDirect`'s `onLogin`) seed or invalidate the overlay key explicitly, because nothing else would tell it a session had appeared.
- **Branching on a server error message goes through `src/features/auth/serverMarkers.ts`.** These routes answer with a bare Ukrainian `detail` string and the screens have to react to three of them — the management door, an unlinked Telegram, an undeliverable one. Matching on text is the compromise; the same literal copied into three files is what the compromise cannot survive, since the strings are UI text and will be reworded.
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

The production screens (batch З) use named topics on the same socket. `{"action":"subscribe","topic":"station:<code>"|"production"}` is answered `{"type":"subscribed","topic"}` or `{"type":"subscribe_error","topic","message"}` — never a close — and thereafter `{"type":"topic_update","topic","reason"}`. `station:*` needs the factory LAN and a valid kiosk cookie, and is refused with the station's own HTTP sentences; `production` accepts that or the dashboard's management check. One socket may hold at most `WS_MAX_TOPICS_PER_SOCKET` (4) topics; the hook opens one socket per topic, so a screen never reaches the cap. `manager.notify_topic(topic, reason)` coalesces per topic: the first change in a quiet 2 s window is pushed at once, later ones collapse into one trailing push carrying the latest reason. `useStationChannel(topic, keys, enabled)` invalidates every key on its own topic's update, reports live only after the ack for that topic, and reconnects after 3 s ± 500 ms so stations that lost the network together do not come back in lockstep. The same safety net applies: stations keep a 30 s `refetchInterval`, the production dashboard 120 s.

## «Виробництво» in the control panel

The floor as the scans describe it («З-8») lives in `src/features/control-panel/sections/production/`. `ProductionPanel.tsx` is mounted by `MainTab.tsx` («Огляд») under the phase chart, and only for `view_production` holders: a reader with `view_all_logs` alone (HR) sees the chart and not the panel. It has four tabs:

- «Потік»: `FindUnitCard`, `StageWipCard`, `TempoByArticleCard` («П-6»), `ReadyTodayCard`, `DefectShelfCard`.
- «Люди»: `PeopleBoard`. Its «Перевірено» is a tester's two verdicts together, and «Брак» is `defects_made` — the defects found in the person's own work («П-5»); `defects_unattributed` is the line under it. The cabinet's `MyProductionBlock` reads the same rule from `own_production.defects_made` and lists them. «Темп» is `people[i].tempo` («П-6»); every screen reads a tempo through `features/production/tempo.ts` (`perPack`, `tempoText`, `spanText`), so the board, `PersonScans` and the cabinet say one figure one way. «До норми» («У-5») is `people[i].norm.clock`, and every screen words it through `features/production/normClock.ts` (`clockLines`, `boardCell`, `segmentText`): the board's cell is the time, «N шт», «виконано» or «—», with the headline as its title; the cabinet mounts `NormClockLines` in its «Норма» card (the segments only when there are two); the station header draws the headline alone. `clockLines(clock, own)` adds the premium line only when `own` is true — the wall's copy carries no money to begin with.
- «Люди» → «За період» («У-3», «У-3b»): `ProductivityView` — the range (this month so far by default, the server holds it to 92 days), a surname search, `ProductivityTable` (a person × a stage, the name spanning the trades they worked; since «У-3b», P-202, the tempo column «За годину роботи» reads packs an hour of work, `3600 / median`, whole from ten up and one decimal below, with `tempoText`'s «18 с на штуку» on a muted line under it, and «мало даних» where a stage has under two intervals; «Виробів» and «За день» go through the same `plainNumber`, and the xlsx column is «За годину роботи, шт»); a name opens `PersonProductivity`, the person's card with the days and the defects traced back; a masked row («приховано», `worker_id: null`, M2-21a) stays a row with its figures and opens nothing. «За день» is the board above. `ProductivityTable` is also «Хто робив» on an order page, without the norm column.
- Orders («Замовлення», `sections/orders/OrderProgress.tsx`): `OrderProgress` is the order's bar — `role="progressbar"`, not `Meter`, because an order is on its way to finishing; spans throughout, because the list draws it inside the row's button. `etaSentence` / `EtaBlock` draw the server's date and never recompute it: `unknown` says no date, «На чому базується» opens the per-stage basis and the minutes per article.
- Orders since «ЗВ-8…ЗВ-14» (14.12.2026). One switch over the lists, `orders/Segmented` («У роботі», «Відвантажено», «Скасовано», «Архів», «Чернетки», the counts from `/orders/counts`). What may be done to an order is the server's `acts`, read on its detail and nowhere else: a list row of a closed order posts «В архів» and says the server's refusal in its own words. The board is a table where its container is wide enough for its columns and cards under that (`board/boardLook`): nothing scrolls sideways at 375. «Сьогодні» stands against the last day the plant worked up to the same minute; `insight/dayAgainst.DAY_AGAINST` is the one line that turns it into the calendar's yesterday. The date is said once, in «Завод сьогодні» over the table; a cell names the weekday alone. A percent never stands over a zero: that is said in words.
- The battery's page («ЗВ-14») lives in the address, `?battery=7` (and `&order=4` for the order it was opened from), over the list it was opened from: `orders/battery/BatteryPages` keeps the list mounted under `hidden`, so its search, its open rows and its scroll are there on the way back. An article opens it through `OpenBatteryContext`; where the context is null (a window, another section) the article is plain text. A block the server sends empty says why (`insight/whyWords`).
- «Звірка»: `ReconciliationView` and its `ReconciliationDrilldown`; above the day's table, `ReconciliationExit` — the five-day exit read («З-10»), its own query (`productionKeys.reconcileExit()`, 5 min stale), independent of the date picker.
- «Склад» (`WarehouseTab`) opens with `warehouse/ScanWriteOffCard` («У-7»): the switch «Списання за скануванням на збиранні» for `manage_warehouse` holders (read-only for the rest, with who flips it), its condition or its cost as the switch's description, no confirm — the same switch undoes it — and «Списано за сканами» by day when the ledger has any. A refused save is named in place.
- The battery card (`BatteryCardModal`) keeps two norms, «Норма паяння» and «Норма зварювання» («У-5b», 13.11.2026: the owner removed the assembly and ВТК norms, «у нас на этапе сборки нормы нет … лучше полностью убрать норму для сборки … только у пайки и сварки»). `BatteryConfigSchema` no longer names `norm_assemble` / `norm_test`, and an older reply that still carries them parses — `z.object` drops unknown keys; `NormTaskSchema` is `soldering` / `welding`. `normClock.ts` says «Для збирання норми немає — рахуються вироби» (or «ВТК») instead of «Норму … не задано», and a run at those tasks reads «без норми»: nothing is missing there, so nothing invites a norm to be typed.
- The norms are dated («КЯ-18», 31.10.2026; `NormDates.tsx`). Under each norm of a stored card: «діє з 15.10.2026», the date the row in force today runs from — «від початку обліку» for the seed, whose row runs from the floor of the record and comes as `valid_from: null` («КЯ-18b») (`GET /director/batteries/{id}/norms`, `directorKeys.batteryNorms` — under `batteries()`, so a save refreshes it; `view_all_logs`, the `/details` gate). The moment a norm's number differs from the stored one, «Нова норма … діє з» replaces it inline — a date field, today by default, `max` today; a past date is the correction and the hint says the days from it are re-priced and the earlier ones are not. The draft carries `norm*_valid_from` ('' = today, sent as null), and the server writes a date only beside a norm that moved. A new card shows no date field: its norms run from the floor of the record, «від початку обліку» («КЯ-18c»), so a correction typed later the same week reaches today. Under «діє з …», in the same small print, «виправлено: 20 з 29.10 по 31.10» when the change saved last for that norm is a correction a newer dated row ends before today (`correction` in `in_force`; a floor `from` is «від початку обліку»; dates `dd.mm`) — the number above did not move, and this line says why; nothing when `correction` is null. The modal closes on save and `onChanged` invalidates `batteries()`, which holds `batteryNorms`, so the reopened card re-reads it: the line is the durable sign the save landed, no toast of its own. «Історія норм (N)» folds out under the norms: from which date, which norm, what number or «не задана», who, when — the latest «діє з» first, the seed «від початку обліку». A refused save keeps the card open with the server's sentence (invariant 29).
- The battery card's article («Ж-1e», 28.10.2026): `ArticleBuilder` keeps the four part fields (S, P, «Елемент», «Ревізія») and under them one free-text «Артикул» field. Untouched, it shows what the parts compose; typed into, it is any one line up to 48 (`article.ts` `normaliseName` / `nameProblem`, the server's rule word for word through the shared fixture), and a typed name spelled by the scheme fills the four fields as it is typed. Under it: «N / 48», the badge «За схемою» or «Не за схемою — дозволено» (a note, never a refusal), «Скласти за схемою» to put the name back in step with the parts, and `TitleFitNotes` — the server's `GET /director/batteries/title-fit` answer, one line per sticker («Характеристики 58×40: 2 рядки, …»), debounced 300 ms. Nothing on the frontend counts label characters any more: `TITLE_MAX` is gone, and the parts travel in the create payload (`buildPayload(…, parts)`) so a card named off the scheme keeps them. The clash check ignores case, as the server does. `RenameBatteryModal` takes the same free text, counter and notes.
- «Столи»: `CurrentBatteryCard` (the assembly station's default article), `WorkplacesCard` (since «Я-20» the list of every table in the scheme's order — zone, code, name, stage, state, devices, who sits — with a search by code or name, «Додати стіл» through the picker's quick form, a «Прибрані» group with «Повернути на схему», and the QR sheet links; a row opens the table's card; under it the idle threshold and `PickModeForm`, the switch «Друк на збиранні лише за замовленням» of «У-4») and `PrintedLabelsCard`. The tab exists only for `manage_production` holders; the same `canManage` prop also gates the defect shelf's exits.

**One table card, three homes («Я-20», plan P-161 D3, 26.11.2026).** `features/hall/TableInspector.tsx` is the card of one table wherever a table is opened: the scheme of «Розподіл» (it replaced the scheme's own table section), a table card on the board's «Люди», and a row of «Столи» (in a `Modal`). It reads the table itself — the row from `getWorkplaces`, what stands on it from `getTableDevices` (`GET /production/workplaces/devices`) — so the three homes cannot say different things. On it: the name, and the code only while `first_on_at` is empty («Код можна змінити, доки стіл не працював»); «Етап»; «Хто може сісти» (the table's `allowed_posts`; on the board the day plan's rule takes that slot through the `rule` prop); the state with «Вимкнути стіл» / «Увімкнути стіл» (a busy table asks first, naming the person); «Пристрої на столі», each with its state and a tablet's charge, and «Поставити пристрій…» (`DevicePicker`); on an assembly table «Принтер», said honestly by `printerState` — a printer on a revoked PC reads «ПК відкликано, принтер недоступний» whatever its own card says; the sticker («Увімкнути стіл і надрукувати наклейку» on a table that is off); who sits there now, with «Посадити» / «Звільнити» on «Столи»; and «Видалити стіл» or «Прибрати зі схеми», chosen by the server's `can_delete`. Rights, nothing else, decide what may change: `manage_production` for the table's fields, `manage_devices` for the devices; without either the same card is read. A device's `id` in that read is answered only to a holder of `manage_devices` and is `null` for every other reader (the P-161 amendment, 27.11.2026): it is what a screen presents to be its table, and a reader of the hall has no errand with it — so the card keys its device list by position, never by id, and every control that sends an id is drawn behind `manage_devices`. Every change is the server's at once; on the scheme a removal hands the answer's hall version back so the draft is rebased, never overwritten. Taking a tablet or a PC off a table («Зняти» on a device) is not built: the server has no such act yet.

**«Поставити на стіл…» («Я-21», plan P-161 D6).** `features/hall/TablePicker.tsx` is the `Combobox` a tablet or a PC is put on a table with, on «Пристрої» (`TabletGroup`, `PageMove`). Every table is offered, a switched-off one too with «вимкнено» (putting a device on it turns it on — the server does that); rows are grouped by zone in the scheme's order and say what stands there; a table the device may not go to is greyed with the server's own sentence (`refusals` / `here` of the devices read). The search folds case, spaces, hyphens and underscores (`tableWords.foldForMatch`), so «пайка13» and «s13» both find `s1_3`. The last row, «Створити стіл…», opens `QuickTableForm` in place — zone, the code and name the zone suggests, stage — and its one button «Створити стіл і поставити сюди {пристрій}» makes the table and sends the move; when the table is made and the move refused, the toast says both. Without `manage_production` that row stays, inactive, with the reason. A pick is the press. While the tables read is refused, the tables «Пристрої» already knows are offered ungrouped. No string a person sees says «робоче місце» or «станція» for a table (`src/test/table-words.test.ts`, `Backend/tests/test_table_words.py`); the radio keeps its station.

**День людини** («КЯ-15», 31.10.2026; owner 28.10.2026: any person's tempo for any day, the whole day drawn). A person's «Сканування» tab — on «Люди» and in `WorkerDossierModal` alike — opens with «День» (`people/PersonDayTimeline`) above the scan list, and the phone's «Огляд» has a collapsible «Мій день» (`MobileAuth/components/MyDayTimeline`); the board is untouched. Both draw `features/production/DayTimeline` from one model, `dayStrip.buildDay`, over the same read their list already makes (`GET /production/worker/{id}`, `GET /profile/production`), so the strip costs no second request. The drawing is hand-written SVG, `viewBox` + `width: 100%`: the axis runs from the first scan − 15 min (or the door's first entry when earlier — sent only to a reader at `SUPERVISOR_RANK` or above, the door reads' own rule, and to the person about their own day) to the last + 15 min; one lane per table, labelled «Зварка 1_0» at the left (under 560 px the table code alone, above its lane); a tick per scan in its stage's `--p-stage-*` colour — the colour «Графіки» and the order's bar give the stage (since «ЗВ-2a», «Кольори етапів» above; the `--p-chart-*` slots until then) — red for a defect, with a «Ж-8» colour underline only when the day holds more than one article; a «КЯ-11» pile is ONE bracket «7 шт · 35 хв · 5,0 хв/шт» (`batch_head` from the server, so the 60 s rule lives in `core/tempo.py` alone); a gap the tempo called a break is hatched with «перерва 38 хв»; the scheduled breaks the tempo deducts are grey named bands behind everything, and a deducted break inside a gap is a band, never a break; above the lanes a cumulative step line per family against «норма N» — drawn only when every article of that family shares the norm, otherwise a sentence lists each article's norm. Under the strip: units, the median, breaks in total, the day's % and the balance Δ, each from the server (`breaks_schedule`, `family_norms`, `norm_articles`, `day_norm`, `attendance`; no migration). A tap or a hover on a tick says its time, serial, stage, article and interval in an `aria-live` line; the ticks are buttons for the keyboard too. A new day fades in over 200 ms (`animate-day-fade`), and not at all under reduced motion — the component checks `matchMedia` itself. The picker (`DayPicker`) is ‹ date ›: the arrows skip to the previous or next day WITH scans from `GET /production/worker/{id}/days` (or `/profile/production/days`), 45 days either way, and an arrow with nowhere to go is disabled with its reason as its name. On the panel the picker drives the list under the strip as well, so one tab never shows two days. A day without scans is one sentence, «Сканів за 07.09.2026 немає · явка: 9 год», never empty axes or zeros. Both reads carry the stealth mask: below the stealth rank a hidden person is the same 404 «картку не знайдено» a missing card gives.

**The station after «У-4»** (02.10.2026; the rules in `docs/orders.md`, the floor in `docs/stations.md`). `AssemblyStation` picks a run in two `Tabs` («За замовленням» / «За виробом», the second hidden in order mode) and both open `RunConfirmCard`, keyed by the pick and a run counter so its ticks start empty on every open and after every run; the rows are `runSubject.checkRows`, one per fact the card has. `BatteryPreview` is the lazy `ModelViewer` in its `compact` form with `autoRotate` (twelve seconds, none under reduced motion), else the photo. `LastScanFeedback` draws the scan answer's `battery` under the result line at every station, the change band from `scanWatch.useArticleWatch` (the previous accepted article in this session, else today's `last_scan`) and the first-pack line the assembly page sets after a printed run. The phone's «Стіл» tab mounts `LatestScanCard` over `own_production.latest`, polling every 10 s; React Query stops the interval while the page is hidden.

**Printed is the stage before work; assembled is a scan** («П-1», 20.09.2026). A minted serial stands at `printed`: a label came off the roll and nobody has put it on a filled holder yet. The pack begins when somebody sticks that label on, scans it at the assembly bench and the bench writes an `assembled` event — so the first column of `StageWipCard` is `assembled` again, and this time it counts packs waiting for the welder rather than paper waiting for a person. Between «П-0» (19.09.2026) and «П-1» the column was gone altogether, because `create_units` stamped a unit `assembled` at the mint and the owner read «ЗІБРАНО 13» over thirteen printed stickers; the repair then was to take the word off, and the repair now is that the word is true. Three things hold it that way: `STAGES` in `StageWipCard` lists only stages a bench put a unit into (`assembled`, `welded`, `soldered`, `ready`, `defect`), and never `printed` or `discarded`; `stageLabels.ts` reads `printed` as «Надруковано», `discarded` as «Викинуто» and `assembled` as «Зібрано», one word per code and nowhere else; and the printed count keeps the card of its own on «Столи», with its own period picker and the two figures «П-8» put beside it — how many of those labels nobody scanned, and how many were thrown away — off the board the floor reads (and was off `/tv` until that page was retired, 11.11.2026). A new surface that shows the printed number names it «надруковано» and says what it counts.

The panel subscribes to the `production` topic with the dashboard, the reconciliation and the table list as its keys, so a phone taking a table moves «За столом» on «Столи» without waiting for the poll. The shop-floor side of «Столи» (codes, the QR sheet, what a switched-off table says) is in `docs/stations.md`.

## «Система» in the control panel

The server itself, as a section of the control panel («К-N13», 11.09.2026).
Gated like the rest: `access_control_panel` opens the panel, `manage_system`
shows the section (`nav.ts`), and the route behind each card checks
MANAGE_SYSTEM again. `SystemTab.tsx` holds the cards. The first is
`HostLoadPanel`: CPU, memory and disk as three `Meter`s, polled every 10 s from
`GET /director/host-load`, with the thresholds (CPU and memory 75/90 %, disk
80/90 %) and the worst-of verdict judged on the server in
`services/host_metrics.py`. At critical it says «Сервер працює на межі. Час
планувати другий сервер.» and nothing louder. CPU and memory are the whole
server's only because compose sets no cgroup limits on the backend; the disk is
the container's filesystem and is labelled «Диск контейнера» until compose
mounts the host root (the owner's question 16: `- /:/hostfs:ro` in the backend's
volumes together with `DISK_METRICS_PATH=/hostfs`, the variable
`Backend/.env.example` documents) — read that module's docstring before changing
either. Because those two are set by hand in two different files, the disk is
read on its own: a path that is not there leaves the CPU and memory meters
standing, replaces the third with the path that was tried and the mount to
repair, and the verdict is the worst of what was measured. Since «И-1»
(18.10.2026) the order is: the server's load, the copies (the programmer
only), «Доступи та офбординг» (`manage_accesses` only, «И-5b»), the retention
windows, «Hik-Connect», the merge rules, the breaks, and the tablet password
last — the ordinals below count the cards everybody with the section sees.

The second card is `RetentionPanel` («К-N5», 12.09.2026; a window per kind since «Ш-5»,
16.10.2026), over `GET/PUT /director/retention-windows`, and **only at rank 5 and up**:
`ControlPanel` passes `viewerRole` / `viewerRank` to `SystemTab`, which draws the card when
`rankOf(viewerRank, viewerRole) >= SUPERVISOR_RANK` and, below it, one line in its place: «Вікна
зберігання даних змінюють керівник зміни, директор і програміст» (the route is behind
`RequireRank`, and a card that answers 403 is worse than none). Under view-as the rank is the viewed
person's.

The card draws what the server sends and names no kind itself: the kinds, their labels and
explanations, bounds, defaults, who chose the window and when, and `tonight` (what the 03:10 pass
would remove) all come down with the GET. Two groups with their sentence — «Ділові записи» (forever
by the owner's rule until somebody picks a window) and «Технічні записи» — and a kind of a group the
card does not know lands under «Інше». Per kind: a `Select` «Зберігати» with «Назавжди», the presets
that fit the kind's bounds (30 / 60 / 90 / 180 днів, 1 рік, 3 роки) and «Інший строк…» (a number
field, «від {floor} до {ceiling}»); the state line («Зараз: назавжди — ніхто не змінював», «Зараз:
60 днів — встановив {ПІБ} 19.10.2026 09:12»); and under a window the tonight line. A draft that
**shortens** a window fetches `GET …/retention-windows/preview` once it has been still for 400 ms
and says how many records fall under it now; «Зберегти вікна» then asks («Видалити назавжди N … до
{дата} — цієї ночі о 03:10?», button «Встановити вікно і видаляти») when the new window reaches any
record, and saves without a question when it widens a window or picks «Назавжди». The PUT carries
only the kinds that moved.

**Version tolerance, two layers** (the crash of 16.10.2026 ≈ 12:20: the card of the morning, opened
before a deploy and refetched after it, read a field the new server no longer sent and took the panel
down). The card parses with `validateStrict` (`api/validate.ts`: reported like `validate`, then
`ContractMismatchError` is thrown instead of the foreign shape passing through) and a mismatch — or a
404 from a server that has no such route — is its own state: «Картка отримала відповідь іншої версії
сайту — перезавантажте сторінку». And `SystemTab` wraps every card in `CardBoundary`
(`TabletApp/components/CardBoundary.tsx`, a small boundary beside the root `ErrorBoundary`):
a card that throws in render shows «Картка «{назва}» не відкрилася — перезавантажте сторінку» and
the button, and the other cards keep working. The dossier's «Журнал» tab says in its empty state
that its lines are kept for all time (`PersonJournal`).

### «Доступи та офбординг» («И-5b», 23.10.2026)

`system/AccessesCard.tsx`, drawn when the viewer's permissions hold
`manage_accesses` — «Директор» and «Програміст»; `ControlPanel` passes
`canManageAccesses` from the same `permissions` the nav reads, so view-as shows
the viewed person's. Everybody else with the section (the shift lead) reads one
line in its place: «Реєстр спільних доступів і списки офбордингу веде директор
і програміст» — the retention card's pattern, never a card that answers 403.

Two blocks, the open lists first because they are the work: **«Хто пішов: що ще
закрити»** — one region per open list (`OffboardingSteps`, «Офбординг: {ПІБ}»),
«Відкритих кроків: N з M», each step with its due time, «прострочено» as a
`danger` badge, the assignee, and for a closed step who closed it and when
(«звірка Hik-Connect» when the 09:00 job did); then **«Реєстр доступів»** — one
row per access: name, kind and how it closes, the person responsible, the vault
item's name, «Пароль змінено {дата}» or «ще не відмічали» («пароля немає —
забирають» for a key or a device), the holders as names in «посада → прізвище»
order (`compareWorkers`, invariant 28) each with «Закрити», «Додати тримача»,
and «Відмічено: пароль змінено» (not on a retrieve row). Zero states say what
to do: «Відкритих списків немає. Список з’являється сам, коли людину
звільняють або вона не проходить стажування», «Реєстр порожній. Додайте
спільну пошту, кабінет чи ключ і запишіть, у кого він є, — …».

Four dialogs, all on `Modal`: «Додати доступ» (Назва, Вид, «Як закривати, коли
людина йде», Відповідальний — the picker sorted by `compareWorkers`, «Запис у
сховищі паролів», Примітка; the submit stays disabled and a line names the
missing field), «Додати тримача» (only people who do not hold it yet),
«Закрити тримача» (`danger`, names the person and the access — the one
irreversible act here) and «Відмічено: пароль змінено» (today's date on the
row). Every dialog keeps its fields and says the server's sentence in a
`role="alert"` line when the write is refused, and closes only in `onSuccess`
(invariant 29); no success toast — the row that changed is the result.

A step is closed in place: «Виконано» asks nothing (the server refuses a second
press, and the step's own line changes), «Пропустити — чому?» opens one reason
field under the step, not a modal — «Пропустити крок» stays disabled until
there is a reason, as the schema demands. The one toast is `info`, and only
when a step closed the whole list («Список офбордингу «…» закрито: відкритих
кроків не лишилося»), because the region then leaves the screen. A step's
buttons are drawn only when the server says `can_act` — its assignee or a
holder of the right. The archived person's card («Люди» → «Архів») asks
`GET /accesses/offboardings/worker/{id}` for everybody and draws «Офбординг: що
закрити після людини» only when the answer is not empty: the whole list for
the right, the reader's own steps otherwise. Query keys `accessKeys`
(invariant 16); dates through `features/staff/offboardingDates.ts`.

«Журнал» (`AuditTab`) files «Доступи» under «Люди» only when `ControlPanel`
passes `canManageAccesses`: the server sends nobody else those lines
(`director_journal.visible_to`, docs/auth.md), and a tab never names a kind of
line its reader can never have. `AuditTab.test.tsx` holds both readers.


**Workspace rotation («И-5c», 24.10.2026).** «Як закривати» reads «Закривати
через Google Workspace» for `api_google`, and choosing it brings in the field
«Адреса акаунта Google» (`type="email"`, the hint names the domain from
`registry.workspace`, and says when the key is not installed yet); the submit
waits for it and a manual access sends no address. The registry prints the
address under the access name. «Змінити» on every row opens the same form
filled in, sends only the fields that differ (`PATCH`), keeps an archived or
masked owner unless a new one is chosen, and stays disabled with «Поля такі
самі, як були» until something changes. A step the server marks `auto`
(`rotate`, the only value since «И-5c-fix») gains «Змінити автоматично», opening
a `Modal` that says what Google will do before anything is sent. The leaver's
own account («Призупинити акаунт Google: …») is a hand step since «И-5c-fix»:
under the open step `GoogleAccountFacts` prints the address, «Адресу в картці
востаннє змінив(ла) {who} {when}» from `google_account` (or «Змін цієї адреси в
журналі немає») and the link «Знайти акаунт у консолі Google» (a new tab, the
console's search for the address); there is no automatic button, and the step
closes with «Виконано» like any manual one. **The new password is shown
once**: in `RotateDialog`'s state only, in a selectable `output` with
«Копіювати пароль» (a refused clipboard says to copy by hand) and «Скопіюйте у
сховище паролів зараз — більше його ніхто не покаже»; the dialog is not
dismissible by Escape or the backdrop while it is shown, and the checklists are
re-read only when «Пароль у сховищі — закрити» is pressed. The dialog state lives
in `OffboardingSteps` above the rows, and `AccessesCard` keeps `OffboardingSteps`
mounted when the list of open checklists is empty, because the registry's card
lists open checklists only: a re-read on window focus — the director switching
to the vault to paste — would otherwise unmount the row and the one copy of the
password with it. A refusal stays in the dialog as the server's sentence.
### Hik-Connect in «Система» and the «Прохід» line

The third card is `HikConnectPanel` («ХК-3», 18.10.2026) over `/api/v1/director/hik/*`
(`api/routers/hik.py`; the card's questions are `services/hik_card.py`, the work is
`services/hik_sync.py`). Every route checks the section's MANAGE_SYSTEM (design §6) and the shift
lead's rank beside it («Ж-15c», 24.12.2026): the lists name everybody the door should know, the
people hidden below that rank too, so `SecurityTab` draws the card on both. It is `validateStrict` like the retention card, with the same version state.
The card computes no figure: the counts, both lists, the plan's cap and the link candidates all
come down with `GET /state`, which says whether the two keys are present and never what they are.

- **State.** Without keys one sentence names both variables and the repair («… додайте їх у GitHub
  Secrets і зробіть деплой»), and «Синхронізувати зараз» stays disabled with the reason printed
  beside it. The switch's «Без ключів увімкнути не можна» shows only while the switch is off — a
  switch already on reads «Увімкнено, але без ключів звірка не виконується». The switch is never
  held for a level: only a run reads the department's level, so a gate on it could never open.
  «Остання звірка: 18.10 12:03 — …» is the run's own message, in the warning colour for a stop and
  the danger colour for a fault.
- **Settings** are a dialog with two pickers, the department and «Підрозділ для архівованих» (the
  hint of amendment D). Amendment I: the site never grants or picks a level — `PUT /settings` sends
  none, and ХК-1b's `_read_departments` writes the level the portal shows on the department every
  run. «Рівень доступу» is read-only: on the card, what the last run stored, else the run's own
  `NO_LEVEL_LINE` with the department's name («підрозділ «…» не має рівня доступу — призначте його в
  порталі») when the last run stopped on it, else «прочитає найближча звірка»; in the dialog, after
  «Оновити з Hik» (`GET /catalog`, a 503 says why in the portal's terms), each department's own
  level or that sentence. A refused save keeps the dialog open with the server's sentence
  (invariant 29).
- **Counts** are a wrapped definition list, not one run of middle dots; every figure is the
  server's as it comes. «очікують» is `pending`, which the server already folds the staff the
  portal lost into (a leaver it lost owes nothing and is not counted); «помилки» is the refusals
  «Помилки» lists, without the cap's («ХК-3b»). The cap's block («Не синхронізовано через ліміт плану: N», the portal's
  sentence verbatim, the pointer to `docs/hik-connect.md`) appears when refused rows carry the cap
  sentence (`hik_card.CAP_PHRASES`, each failed row's `cap`). The capped people are names inside
  that block with one «Повторити всіх» (`POST /retry-all` with the block's ids: one request per 500 ids —
  the cap has no upper bound, the server takes 500 at most — each one rate-limit hit and one run
  woken, the counts summed; a chunk the server did not take names its rows as refused; the answer `{retried, refused: [{id, name, reason}]}` — the success toast
  counts the retried, the error toast names each refused with its reason), not a row each —
  eleven identical rows were a screen and a half at 375 px. Laid out for the first run on the plant,
  not for zeros: 94 adopted, the `Prs…` strangers, 11 capped.
- **«Невідомі в Hik»**: name, the code or the platform's id when there is none (amendment B), the
  face; «Зв'язати з …» opens a picker over `candidates` (the staff the portal does not hold), sorted
  by `compareWorkers`, with a search field; «Ігнорувати» is not confirmed — a link undoes it, so
  the ignored rows are listed under it with «Зв'язати з …» alone. A link leaves the row `pending`;
  the run it wakes settles the door. **«Помилки»**: the refusals other than the cap — the person, the
  portal's sentence, attempts and the next attempt, «Повторити». A link's or a retry's toast says
  «звірку запущено» only when the sync is on and the keys are present; otherwise it names the cause.
- **«Що буде зроблено»** fetches `GET /preview` on every opening (`gcTime: 0`) and groups the lines by
  act («Портал знову відкрив доступ — зняти» for `reopened`). «Зняти доступ» lists only doors the
  run would shut; a revoke it will not perform has its own heading («ХК-3b»): `revoke_waiting`
  «Доступ ще не знято — спосіб визначить проба», `revoke_no_way` «Немає способу зняти доступ: …»,
  `revoke_refused` «Портал відмовив зняти доступ»; a revoke line carries its way per
  person as the server words it — «термін дії», «переміщення в «Архів»», «спосіб визначить проба», or
  `NO_WAY` («немає способу зняти доступ: …», noted by the revoke walk's refusal branch). No acts
  reads «Нових дій немає; N осіб чекають наступної спроби» while refused rows wait, «Все збігається,
  робити нічого» otherwise, unless the dry run itself stopped — then its reason.
- **After an act that starts a run** (the switch on, «Синхронізувати зараз», a link, a retry) the
  card refetches every 2 s for up to two minutes until `last_report.finished_at` changes, then says
  what the run did in a toast. The watch is a ref read by the query's own callbacks, never in render.

The person card's line is `features/staff/doorLine.ts`, drawn by `PersonPageBody` (the header,
beside «Стажування»). The roster row
carries `door: {status, since, face, error} | null` from `hik_card.doors` (one query for the whole
roster): «Прохід: активний з 17.10.2026 · обличчя є», «… доступ знято 16.10.2026», «… очікує
синхронізації», «… помилка — {sentence}» (the cap in the card's own words, «портал відхилив: ліміт
плану»), «… доступ ще не знято — спосіб визначить проба» for a leaver whose way is not yet known
(`revoke_waiting`), «… у порталі запису немає — доступу немає» for a leaver the portal deleted
(`gone`), «… синхронізацію вимкнено» while the switch is off (the portal still opens the
door). The archive list (`GET /admin/workers/archived`) carries the same `door` (`DoorSchema`), and
`ArchivedWorkersPanel` draws the line on each leaver's row — whether the door was taken is the
question asked of that list («ХК-3b»). Null — an outside partner, or nobody in the
mirror — draws no line, and so does a status this version does not know: `status` is a string in
zod, so a state a newer server adds cannot fail the whole roster. The «Прохідна» day line belongs to
«ХК-6» and goes after this one.

The fourth card is `MergeRulesPanel` («Р-22», 25.09.2026) over `GET/PUT
/director/merge-settings`: how a day two foremen marked differently is paid. A
two-option radiogroup for the hours rule («Менше» pays the smaller claim, so one
absence settles the day; «Більше» the larger, so any presence does), each with
its meaning printed under the heading, and the four absence reasons as an
ordered list moved with «Підняти» / «Опустити» buttons rather than a drag — four
rows need no drag library, and a button is reachable from the keyboard and a
phone. As on the retention card, «Зберегти» is disabled until something moved
and the PUT carries only the half that did; a save invalidates the whole
`directorKeys.all` prefix, because the live board and the payments grid are
settled by this rule. The server's refusal reaches the toast in the CHECK's own
words (`services/merge_settings.py` keeps copies of them, pinned equal to
`main.CONSTRAINT_MESSAGES` by a test).

**«Резервна копія»** (`system/BackupPanel.tsx`, «И-1», 18.10.2026) is drawn for
`viewerRole === 'programmer'` alone, between the server's load and the retention
windows: its three routes are behind `RequireProgrammer`, and nobody else is
told the card exists, since there is nothing they could do with it. Four states
and no spinner, from `GET /director/backup` (`directorKeys.backup()`,
`validateStrict`): nothing remembered («Остання копія невідома: у Redis немає
запису про жодну копію…», the times from the server's `schedule`), the last copy good
(stamp in Kyiv time, megabytes, the restore-verification sentence, «Почав …»
when pressed, «Відкрити на Диску»), the last copy failed in the job's own words,
and a copy being made — a `role="status"` line, polled every 5 s while it lasts
and not at all between runs. «Зробити копію зараз» is disabled with the reason
under it while a copy is being made; a 409 reaches the toast in the server's
sentence (invariant 29). «Завантажити копію (.sql.enc)» is two steps:
`directorApi.sealBackupCopy()` (a POST that dumps and seals and answers a
token), then an `<a download>` click on `directorApi.sealedBackupUrl(token)` —
the browser's own download, with the cookie, no new tab and no blob of the
whole plant in the page. A refusal of the POST (the door, the bucket, a failed
pg_dump) stays on the card as a `role="alert"` line in the server's sentence
until the next press; a new tab used to show raw JSON instead (the review of
19.10.2026). With `key_set` false both buttons are off and the job's own
no-key sentence stands under them (a backend test pins the copy). The rules in
words under the buttons come from the GET too (`keep_days`, `keep_minimum`).
The backend half: `docs/backups.md`, «From the panel (И-1)».

**«Пароль планшетів»** (`system/KioskPasswordCard.tsx`) moved here from
«Принтери та формати» with «И-1», word for word and with its gates unchanged:
the section's own `manage_system` for the change, the emergency reset
«Не знаю поточного пароля» from rank 5 (`canEmergencyReset={rank >=
SUPERVISOR_RANK}`). Its tests moved with it into `SystemTab.test.tsx`;
`PrintersTab` takes no props any more, and one test there pins that it never
asks for the password.

The same rule decides what the dossier marks. `DossierAttendance` draws one row
per distinct value, not per foreman (`attendance.utils.groupMarks`: «Шпак Ж. І.,
Бражник С. О.» over «9 год», each foreman's comment kept and named inside the
shared row), and the row matching the live board's `merged` — the server's own
`consolidate_attendance` under the setting — carries the badge «У звіт піде».
Nothing is marked when every foreman agrees, or when the backend sent no
`merged`: a mark the screen cannot check against the rule is worse than none,
and the conflict sentence then names the rule instead of pointing at a badge.

While the foremen disagree, a viewer holding `override_attendance` gets
«Закріпити цей варіант» in every row. The button is the director's lock, not a
second mechanism (owner, 25.09.2026): it writes `PUT
/director/attendance/override-day` with that row's values
(`attendance.utils.draftFromMark`) into every foreman's row, so the pick stands
above the rule the way every lock does and the tablets stop overwriting the day.
The other variants are overwritten, not kept beside it: a wrong pick is corrected
with the form «Перезаписати явку» under the rows, and «Скинути явку» erases the
day for the foremen to mark again. The draft travels as the mutation's variable rather than through the
form's state, because the form is set and written in the same tap. A viewer
without the right reads who may pick instead of a button that would 403, and a
day already locked has no conflict, so it offers no pick.

`ShiftScheduleCard` («ТГ-1», 05.11.2026), «Початок зміни», stands above it, over
`GET/PUT /admin/shift-schedule`: two fields and «Зберегти час». The line above the fields is the
server's own `notice_at`, so what a save changed stays on screen after the toast. The ranges are
not repeated in the browser: a refused pair stays typed with the server's sentence under it
(invariant 29). There is no switch: the message cannot be turned off, on the owner's word.

The fourth card is `WorkBreaksCard` («ХК-7», 18.10.2026), «Перерви на заводі», over
`GET/POST /director/work-breaks` and `POST /director/work-breaks/{id}/retire`. It is the
dictionary the door's net time subtracts.

- **The list.** The current breaks are sorted by start, one line each: «10:20–10:25 · Перерва ·
  щодня · віднімається». Under them is the server's total: «Перерв на день: 70 хв, з них
  віднімається 70 хв» — in minutes exactly, never «1 г 10 хв»; overlapping rows count once.
- **The add form.** A name, from and to (`type="time"`), seven weekday toggles (`aria-pressed`,
  Mon = bit 0 of `days_mask`) and the switch «Віднімається з робочого часу».
  - The button «Додати з {сьогодні}» is disabled with its reason printed beside it.
  - A refusal keeps the form filled and says the server's sentence.
- **«Зняти з {сьогодні}».** The button on each row asks nothing. It is undone by adding the break
  again, and the closed row stays under the folded «Колишні перерви».
- **The past.** No date in the past can be picked: the server refuses one, because a past day
  keeps the breaks it was computed with.
- **After a write.** It sets `doorKeys.breaks()` from the answer and invalidates `doorKeys.all`,
  because today's door figures were recomputed.
- The card ends with «Оголошення перерв — на вкладці «Звук»».

`Meter` (`components/ui/Meter.tsx`) is the kit's primitive for a measured
amount against a known range: label, printed value, a `success|warning|danger`
fill, `role="meter"` with `aria-valuenow/min/max/valuetext`. It is not a
progress bar — nothing on it is on its way to finishing. The map from a
server-judged `ok|warning|critical` to a tone is `lib/levelTone.ts`, shared by
the server load and the ElevenLabs quota.

## «Прохідна» — the door's time beside the mark («ХК-6», 18.10.2026)

The terminal's day is said in one module, `sections/door/doorLine.ts`, because four places say it.

| Day | The line |
|---|---|
| a closed day | «07:52 → 17:48 · 9 г 56 хв · перерви 1 г 10 хв · чисто 8 г 46 хв» |
| still inside | «прийшов 07:52, ще на заводі» |
| a past day with one pass | «07:52, виходу немає» |
| no passes | «подій немає» |

The clock is read in `Europe/Kyiv` whatever the browser's zone. `markWords` says the foreman's mark
beside it: «відм. 9 г», the absence's label, or «—».

- **The tab.** «Прохідна» (`door`, after «Розподіл персоналу», `view_all_logs` and rank 5,
  `PANEL_SECTIONS` mirrored).
  - **The table.** A date, then one row per person sorted by `compareWorkers`: the times, the net
    in bold, the passes folded in a `<details>`, and «Відмічено».
  - **The state.** A badge for «на заводі» and «без виходу», and a warning «подій немає» when the
    person is marked present but never passed the door.
  - **Around it.** «Невідомі особи» lists the portal ids nobody matched. «Excel за період» is
    refused past 92 days in words. Today refetches every 60 s.
  - **The import.** «Імпортувати вивантаження порталу» (`manage_system`) is a dry run first. Its
    line has «Записати нових подій: N» and «Не записувати». The result stays on the tab as
    «Останній імпорт: …», not only in a toast.
- **The board.** `PersonnelBoard` reads `doorApi.getDay` for the plan's day under the same right
  as the marks. `BoardItemView` takes `door`: a line under the mark on the full card, the `title`
  on the small 2 × 1 card. A refused or failed read draws no line rather than a wrong «подій
  немає».
- **The dossier.** `dossier/DossierDoorLine` is passed into `DossierAttendance` as its `door`
  slot, above the marks. It is drawn the same way, by both `WorkerDossierModal` and `PersonCard`.

## «Пристрої» in the control panel

Every station PC and what hangs on it («С-3», 27.09.2026), the owner's panel of
19.09. `nav.ts` shows the section on `manage_devices` — the director and the
programmer — and `sections/DevicesTab.tsx` draws it from `GET /admin/devices`
(`api/devices.api.ts`). A list, not a grid of cards: the data is «PC → what is
plugged into it», and a grid says «pick one» where the owner asked to see
everything. The server comes first (its printers with their probe word, and a
Godex on its USB that no card describes, pointed at «Принтери»), then one
`devices/PcGroup` per PC: the name renamed in place (`devices/InlineName` — Enter
saves, Escape puts the old name back, the server's sentence stays under the
field), the state badge, the facts the PC reported as labelled pairs
(`devices/PcFacts`), the printer cards with «Тестовий друк» (`printers/TestPrintControl`
— the list «Що надрукує тест» beside it sends `unit_qr_mode` for the printer day, «З-0»;
the server-room card on «Принтери» uses the same control), and the devices.
A device row is its kind as a word in a fixed column («принтер», «сканер»,
«клавіатура або сканер», «монітор», «пристрій»), its name, the ids and the
serial or the port, the absence («відсутній з …», red only for a printer or a
scanner), and the one action its kind has: «Прикріпити», «Це сканер» /
«Це не сканер», or «Забути» for an absent row no card holds. «Забути» asks first
only when a given name would be lost. An agent 1.0 draws a warning in place of
the device list, because an empty list would read as «nothing is plugged in».
A PC that is polling and runs agent 1.1 also carries «Перезапустити екран» (only
with a kiosk unit) and «Перезавантажити ПК» («С-4»): each behind a danger
confirm that names the table and what stops, both disabled while a command is on
its way, and no toast on success — the line under the PC (`role="status"`,
`commandLine` in `devices/words.ts`) turns to «надіслано», then to the PC's own
answer, which stays until the next command.

An enrolled PC's row also names the table its station page shows («О-4b» door 2,
`devices/PageMove`): «Сторінка: стіл «…», бачили N с тому», or that the page has
not been seen for three minutes — or, while «Сторінки без ПК у списку» holds pages no
address matched, that this PC's page was not recognised and is to be moved from that card —
then «Перенести на стіл…» — a `Select` of the
active tables from the same answer (`tables`; the current one left out) and
«Перенести». Two fields, so no modal. The press only sends: the line turns to
«Перенесення надіслано — сторінка перейде за хвилину» (`role="status"`) and the
field locks until the page's next beat reports the new table, while
`hasPendingMove` turns the 30-second poll into a 10-second one. A refusal is the
server's sentence in `useToast()` and the choice stays (invariant 29). Redis that
cannot say where the pages are (`pages.available: false`) draws «Стіл сторінки
невідомий — Redis недоступний» and disables the move. Pages whose address
matches no PC are a card of their own, «Сторінки без ПК у списку», each with the
same control. The station side is `features/stations/useStationBeat.ts`: one
hook, the tablet's beat (`useTabletBeat`, unchanged) on a tablet and the page's
`pc-beat` on a PC, which executes `move_to` exactly as a sticker does
(`writeHomedCode` + navigate).

The pilot's touches («Т-6a»): the tablet row and the PC row say «Дотиків за
зміну: N · з телефона: M» for the device's table today (`touches_today`,
`touchesLine` in `devices/words.ts`) — zeros included, because a zero is the
pilot's answer there, not an empty state — and «— (Redis недоступний)» when the
server could not count. Below the tablets, `devices/TouchesTable.tsx` draws
«Дотики за 14 днів» from `GET /admin/devices/touches?days=14` as one plain
table, a row per day and a column per table a device stands at, each cell
«дотики / з телефона»; its own key `staffKeys.deviceTouches(14)`, outside
`devices()` so the device pushes of a morning do not refetch a fortnight, and a
five-minute poll. The count itself is `features/stations/touchCounter.ts`:
`pointerdown` on the document in the capture phase, never `pointermove` or a
key (so never the wedge), taken by each beat and not handed back when the beat
fails.

«Принтери → Принтери столів» (`printers/StationPrintersCard.tsx`) is the same
PCs cut to their printers, from `GET /admin/printers/agents`, for a
`manage_printers` holder without «Пристрої»: the band «Новий принтер» with
«Прикріпити» for every Godex a PC reported that no card holds, and the cards
with their state, `agent_mock` in red. Both screens share one set of words
(`devices/words.ts`) so a PC is never «не на зв'язку» on one and «офлайн» on
the other, one set of PC actions (`devices/usePcActions`: «Новий код»,
«Відкликати», «Повернути ПК», «Забути ПК», «Тестовий друк»), «Додати ПК» as an inline form (one
optional field, so no dialog) and «Прикріпити» as `devices/AttachPrinterDialog`
— the switched-on assembly tables, free ones first and busy ones named with
their printer, and the three rolls; a bottom sheet on a phone. Every write
invalidates `staffKeys.printers()`, the prefix both lists sit under.

Live: the page refetches on a `dashboard_update` whose reason is `devices`
(`useDashboardChannel`'s third argument) and polls every 30 s as the fallback;
the attendance and scan pushes of a working day do not reload it.

«Принтери → Макети наклейок» (`printers/LabelLayoutsCard.tsx`, «П-9») lists the
three editable labels — the unit label, the small battery sticker, the box —
one row per kind and roll from `GET /admin/label-layouts`: the machines holding
that roll, then «Версія N — who, when» or «Як у коді». «Редагувати» replaces the
list with `printers/LabelLayoutEditor.tsx` in place (a canvas, a field column
and a version table are a screen of their own, not a dialog). The picture is
always the server's: every committed change — a drag released, a switch
flipped, a size stepped — asks `POST …/preview` for the PNG of the draft
(debounced 150 ms, a counter drops late answers), and a refused draft keeps the
last good picture with the server's sentence in red under it (`role="alert"`).
Over the picture each element has a transparent handle sized to its widest
value (`printers/labelLayout.ts`, pure: the boxes, the quiet band, the first
free spot for a field switched on, the draft stack); a drag is the pointer's
travel divided by the scale, rounded to whole dots, committed on release;
arrows move one dot, Shift + arrows eight. «Повернути» / «Повторити» (and
Ctrl+Z / Ctrl+Y outside text fields) walk the local stack. «Зберегти» is
disabled with its reason (a refusal, no change, a picture still drawing) and
sends `over_version`; a 409 `stale_version` shows who saved first with
«Відкрити заново». «Скасувати» asks only when the draft differs from what
prints. Under the canvas, the versions: the printing one marked «друкується»,
every other with «Повернути цю версію», and «Як у коді» last. «Надрукувати
пробну» sends the unsaved draft with the sample data to a machine holding the
roll. Font G is not offered until it is measured; the note under the fields
says why.

Under the list, «Додати макет для іншого рулону» (`printers/AddRollLayoutForm.tsx`,
«П-9b») opens the same editor on a roll the list does not show — inline, the
«Додати ПК» pattern, never a dialog. A Select of the kind (the kinds the list
names), a Select of the roll — `rolls` from the same list answer, every roll the
plant's cards hold named by its machines («58 × 40 — Великі наклейки») — and
«Інший розмір», which shows «Ширина, мм» and «Висота, мм» side by side (whole
millimetres 10–300, refused under the fields before any request). «Відкрити
редактор» asks for the editor's start through `fetchQuery` on the editor's own
key and opens it only on an answer: a 422 (a roll the kind cannot be laid out
on) stays under the fields in the server's words and the list stays put. The
printer card's «Зберегти» on «Принтери» reads `layouts_on_roll` from the save's
answer (`savedRollLayouts`) and names in its toast the layouts already saved
for the card's roll — on an edit only when the roll itself moved and only for
the kinds the card prints, on a new card all of them. A 422 on a size typed
under «Інший розмір» adds «Оберіть більший розмір.», since there is no card to
check. On a roll no card holds the editor's save says «Збережено.
Друкуватиметься, коли рулон з'явиться на принтері» and the saved version reads
«збережено, принтера з цим рулоном ще немає» instead of «друкується».

## The order form («У-9a», P-167, 25.11.2026)

`sections/orders/form/`, layout A «Рядки», the one the owner marked. The page
is one tree chosen by `useMedia`, not two trees hidden by CSS: two columns
from 1 280 px (the lines with the note and the files on the left; «Кому і
коли», «Завод відповідає» and the press on the right), one column below it
with the press as a bar stuck above the panel dock and the safe-area inset,
and under 640 px a line is a card and the shelf is blocks. The shelf is blocks
in any box narrower than 480 px as well — the right column at 1 280 px and up
is one: `OrderStockLines` watches its own width (`ResizeObserver`), since five
numeric columns there pushed «Не вистачає» out of sight. jsdom has no
layout, so the tests choose a layout by stubbing `matchMedia`.

- **The entry is the keyboard.** The search takes the focus on open only where
  `(pointer: fine)` matches — on a tablet the keyboard would cover the page
  before it is read. Enter on a match adds it and focuses its quantity; Enter in
  a quantity returns to the search, cleared. An article already in the order is
  not a dead end: «уже в замовленні · Enter — до кількості».
- **The quantity is digits only**, grouped as typed through `pieces` (the
  no-break space of `uk-UA`), the caret kept after the same count of digits,
  `inputMode="numeric"`, right-aligned and tabular. The form keeps no copy of
  the range: zero or a million is the server's sentence at the line.
- **The plant is asked, not computed.** `orderKeys.check(question)` is read 600
  ms after the last change (`CHECK_DELAY_MS`) and at once on leaving a field; a
  newer question aborts the older request through the query's `signal`. While
  it waits the block says «Очікуйте — рахуємо комплектуючі й перевіряємо
  склад…» — the owner's own word for the wait. Every figure in the block is the
  server's.
- **The press says what it places** — «Розмістити замовлення: 2 700 шт до
  12.12»; a short shelf turns it into the danger «Розмістити попри нестачу», the
  only press that sends `acknowledge_short`; with no line it is inactive and
  says why under itself. No confirm dialog: the label is the summary and the
  order is cancelled on its page.
- **The press is in reach on a wide screen** (corrections after the first look,
  25.11.2026). In two columns its card is `position: sticky` to the bottom of
  the viewport inside the right column, opaque, its own border, no shadow.
  `useStuckOffset` (`PlaceBar.tsx`) sets the offset from two rules, the second
  winning: the press itself — not the card — stands 16 px above the edge, so
  the Telegram sentence and «До списку» may run past the fold while stuck; and
  the card never rises over the words of the first line of «Завод відповідає»
  (`PLANT_FIRST_LINE`) as the first screen draws them. On 1440 x 900 the press
  is in the first screen for a clean, short or late answer; a three-line
  «unknown» sentence or the edit page's explanation pushes it below the fold,
  because covering the answer is the worse fault. At the column's end the card
  rests whole.
- **The press never hides a term warning.** When the date part of «Завод
  відповідає» warns, the card (wide) or the bar (narrow) carries one line above
  the button in the warning tone, `role="status"`, built from the same answer
  by `termWarning` (`press.ts`): «До {due} завод не встигне.», else «Через цей
  термін запізниться замовлення № {id}.» / «… запізняться замовлення: № {id},
  № {id}.». Nothing for a short shelf, a pending or failed answer, or no term;
  after «Поставити термін …» it is gone with the warning. On 1440 x 900 the
  line is in the first screen and the press 29 px under it in the late case:
  the card stays clear of the answer's first line, and the line is what must be
  seen before the press is reached.
- **No term is not a warning.** Without «Термін» the date is the plain form of
  the clean case — the semibold «Без терміну замовлення стає в кінець черги: ≈
  10.12», the muted slowest stage, the outline «Поставити термін 10.12». The
  warning tone is kept for the three real warnings: a term the plant cannot
  make, another order pushed past its own term, «Найближчий термін без
  запізнень — …».
- **A number never parts from its unit, and a «·» never starts or ends a
  line.** The shelf blocks and the draft line are a `DotRow`
  (`components/ui/DotRow`): each group is one unbreakable box with its «·» in
  front, so the line wraps between groups and never ends on a separator; the
  row starts 1em left of its box and clips that strip, so the «·» of a group
  that opens a line is cut off — no script measures anything. The separators
  are `aria-hidden`. The table's cells do not wrap either. The fit run counts,
  on every shot, the lines that open or end with a drawn «·» and the two
  groups on one line with none between them — all three must be 0.
- **A file's name is read whole on a phone.** Under 640 px the name in
  «Файли» wraps anywhere and the row grows; the size, the kind and
  «Прибрати» stay in view at their touch height (the fit run checks both). At
  640 px and up it is one line with «…».
- **Codes are the sans face at 600 here**, as the approved `bn()` draws them —
  no `font-mono` in the form: one line in the table and the list of matches
  (`truncate`), wrapping anywhere on a phone card. Under 480 px a match row
  wraps its code anywhere too and grows, instead of the «…» cut (wave 2); at
  480 px and up it is one line as before. «Без фото» in the form's
  56 x 40 tile is two centred lines at the 12/13 px floor (`THUMB` in
  `entry.ts`); the shared tile draws it at 10 px, where one line fits, and is
  unchanged. A line being corrected takes its colour mark and photo from the
  catalogue once it has loaded.
- **One form, one token.** `client_token` is minted when the form opens
  (`crypto.randomUUID`, or a version-4 UUID from `getRandomValues` where the
  page is not a secure context), kept across a retry and a reload (it lives in
  the draft), and replaced only after a success or «Почати з чистого».
- **Nothing typed is lost** (wave 2, D7, `useOrderDraft.ts`). Every change of
  a new order is written to `localStorage` under `orders:draft:{worker_pk}` —
  the signed-in card read from the `foremanKeys.session()` cache; with no card
  known there is no draft. Every read and write is in `try/catch`: a store that
  refuses leaves the form working, a muted line says «Браузер не дає зберегти
  чернетку: якщо закрити сторінку, набране зникне.», and the second button
  drops its promise to «До списку». Otherwise it reads «До списку — чернетка
  збережеться». On open a kept draft fills the form and one line says
  «Чернетка від 25.11 14:05 · Почати з чистого», plus «Файли доведеться
  вибрати знову» when it had files (a `File` cannot be stored). The draft is
  cleared by a placed order and by «Почати з чистого» (which remounts the form
  with a new token), never by a refusal; one older than 14 days is dropped on
  read, and so is one that fails its zod shape. A line whose card has been
  retired is skipped and named: «{article} більше не замовляється — рядок
  пропущено». «Виправити» keeps no draft.
- **«Повторити замовлення»** (D8) stands on the order page in any status and
  needs no right beyond the one that opens «Нове замовлення». It opens the new
  form with that order's customer and lines; the term, their number and the
  note start empty, a retired card is skipped with the same sentence. With a
  draft kept the page asks in place, not in a dialog: «Є чернетка від …» with
  «Замінити її цим замовленням» and «Відкрити чернетку».
- **Files** (D6, `OrderFiles.tsx`): a dashed drop area with «Вибрати файли»
  over a real `<input type="file" multiple>`; one row per file with its own
  «Що це за файл» select — the first PDF or image is «Накладна», the rest
  «Інший документ» — its size and «Прибрати». The note shows two rows and grows
  as typed (`field-sizing: content`).
- **«Термін» is a `DateField`** (D14, below): typed as «дд.мм.рррр» whatever
  the browser's language. A press while the typed term cannot be read places
  nothing and puts the focus in the field with its sentence.
- **A refusal stands where the server says.** `where: {field, battery_id}` puts
  the sentence under that field or line and scrolls there with
  `scrollIntoView({block: 'center'})` — never smooth; without `where` it stands
  above the press.

### `Combobox` and the search key

`components/ui/Combobox` is the WAI-ARIA combobox the form's search is built
on: the field keeps the focus and `aria-activedescendant` names the active
option, so options have no tab stop and no key handler of their own; groups are
`role="group"` with a heading; an inactive option says why under it and cannot
be picked; one trailing action row; the matcher and the renderer are the
caller's; `inline` puts the list in the page's flow (the phone). The arrows
open the list, then walk every row with wrap; Escape and Tab close it.

`lib/searchKey` is the one place that says what a typed key matches: case,
spaces, hyphens and underscores are dropped (`searchKey`); rank 0 is a key that
starts a hyphen part of the article, rank 1 any other match in the article,
the plain name or the cell code (`matchRank`); natural order inside a rank
(`rankMatches`). A second search box that needs «3s» to find «PRO-3S4P» first
uses it rather than its own `includes`.

The customers' suggestions are a native `<datalist>`, not this combobox: the
customer is free text and a suggestion is only a shortcut, and the browser's
own list costs no keyboard model of its own.

### `DateField` — one date format whatever the browser's language

`components/ui/DateField` (wave 2, D14) exists because `<input type="date">`
draws the browser's locale, not the plant's: an English-language Chrome draws
«mm/dd/yyyy» there. It is a text field (`inputMode="numeric"`,
placeholder «дд.мм.рррр») whose value is ISO or `null`. Dots come as the
digits are typed (`typeDay` in `lib/dayText.ts`); on leaving the field or Enter
`readDay` reads «дд.мм.рррр», «дд.мм.рр» (20xx) and «дд.мм» (this year, next
year if that day is before `min`), and «12122026» without dots. A day that
does not exist or a shape it cannot read gets «Дата — день.місяць.рік,
наприклад 12.12.2026» under the field and `onValidityChange(false)`; the
caller decides what that blocks. A calendar button opens the browser's picker
through a hidden date input only where `showPicker` exists. The field's own
sentence wins over the server's `error`; both are tied by
`aria-describedby`.

Since «Р-27q» (26.11.2026) every date field of the app is a `DateField` — the
filters and report periods, «Діє з», «Дата виходу», the worker cabinet's day;
only `type="time"` fields stay native. It takes `max` (to the picker, as
`min`; a typed day past it is the caller's to judge), `aria-label` for a
filter bar with no visible label, `disabled`, `required`, `highlight` (the
`Input` warning ring), a `ReactNode` label (an icon before the words) and
`inputSize` `sm` / `md` / `lg`. `''` reads as an empty field, so a caller that
keeps an empty date as `''` passes it straight in and writes `iso ?? ''` back.
Timing is the native field's: a whole «дд.мм.рррр» is reported as its last
digit is typed, anything shorter on leaving or Enter. A caller may refuse a day
(a day picker that keeps an empty field or a future day out simply does not
set it): the field draws the value the caller kept back into the text.

### `OrderNo` — an order's number as a sign

`sections/orders/OrderNo.tsx`: «№» in the interface sans face, a no-break
space, the digits in mono with tabular figures. Set whole in mono, «№» is
squeezed into one mono cell and reads as a glyph from another font. `OrderNos`
joins several with «, » for the queue sentences. It is used by the orders list,
the order page, the overview's «Замовлення» card, the form's queue and late
sentences, the press's warning line and the station's order picker. Tests read
such a sentence with `sentence('…')` from `src/test/text.ts`, which matches the
innermost element whose whole text is the sentence. Pack serials
(`serialForPeople`) and a worker's «№ {code}» elsewhere are still set whole in
mono; they are not orders and were left as they are.

## A write that was refused is never reported as done

Three screens told the foreman his work was saved when it was not, each in its
own way. One rule replaced all three: **nothing on screen may claim a write
happened until the server says it did.**

- **The field is cleared in `onSuccess`, never beside `mutate`.** `WorkLogsTab`
  emptied the amount box the moment the request left, with no handler on either
  side of it — a 422, a 500 or a dead network took the number away in silence,
  on the screen the whole plant's output is typed into. A refusal leaves the
  number where it was typed: whoever has to try again should not have to
  remember it.
- **A modal closes on success only.** Its contents are a snapshot, so closing
  the list an entry lives in is a statement that the entry is gone.
- **The offline queue is for a network that is not there, and for nothing
  else.** `executeCloseShift` caught every failure with a bare `catch`, queued
  it, said «Збережено локально» and optimistically marked the shift closed — so
  a 409 «зміну вже здано» looked exactly like a report that went in, and the
  queue then replayed the same refusal at the server for ever. An `ApiError`
  means the server ANSWERED, and is told to the person holding the tablet; only
  a failure with no answer (`client.ts`'s `NetworkError`) is offline. The queued
  report is written through
  `features/foreman/offlineShiftQueue.ts` and replayed from the book itself
  («СК-43»): `useOfflineShiftReplay`, mounted by `ForemanDashboard`, sends only
  the signed-in foreman's own reports, and `OfflineShiftNotice` at the top of
  the book says each queued report — «збережено на цьому пристрої й ще не
  надіслано», «Сервер не прийняв … : {sentence}» with «Надіслати ще раз» and a
  confirmed «Прибрати з пристрою», or another foreman's report, unnamed. The
  close says «Немає мережі: звіт збережено на цьому пристрої». The rules are in
  `docs/shifts-and-exports.md`, «The offline report».
- **Staying silent is a decision and needs its own reason.** A refused
  attendance mark is spoken (`reportMarkError`), because the switch springs back
  on its own and a switch that flips itself back with nothing said reads as a
  broken tablet. A network failure on that same mark stays silent, because
  working offline is a supported state here and a message per tap teaches the
  foreman to ignore messages.

- **A scan kept on the station is amber, not green** («СК-20», 31.10.2026).
  A station scan the server did not answer (`isRetriable`: a `NetworkError`
  or a 5xx) goes into the page's outbox and is shown as its own state —
  «Збережено на цьому пристрої — сервер не відповідає…» — never as a
  credit. The line turns green with «Записано о …» only when the flush is
  answered, and red with the server's sentence when it refuses. A 4xx is
  never kept. `docs/stations.md` «The station's outbox».
- **A mutation whose function stores on the device names
  `networkMode: 'always'`** («АУ-1», 24.12.2026). React Query's default,
  `'online'`, holds a mutation while the browser says it is offline and never
  calls its function, so the code that keeps a failed write does not run in the
  one case it was written for. The scans of all four benches were lost that way
  from 31.10.2026: no row on the device, no line on the screen, and what was
  paused went with the next reload. With `'always'` the request fails at once,
  the function sees the `NetworkError` and keeps the row. The default in
  `main.tsx` stays `'online'`. `offlinePresses.test.ts` holds the rule for
  every `deliver(`. «Зберегти зміну» is the second such mutation
  (`useSyncShiftMutation`: its failure is what queues the report). The
  attendance marks are the deliberate exception and say so in code: they store
  nothing, wait in the open page (a reload loses them) and go out by themselves
  when the link is back.
- **A press that would be wrong an hour later names it too** («АУ-1», the
  second half of the same rule). A paused badge took the table when the link
  came back, for somebody who may have gone home, and `isPending` blocked every
  badge after it; a paused stock movement or print came out on top of the one
  repeated by hand. The badge seat (`useBadgeSeat`), both movements of
  `useStockActions`, the foreman's own take and return
  (`useRecordWarehouseMoveMutation`), the recall of a handed-in shift
  (`useReopenShiftMutation`) and every mutation that puts a sticker out of a
  printer (the stations, the phone, the panel, the test prints) run at once,
  fail at once, and are made again by a person. `offlinePresses.test.ts` lists
  the calls: a new print button adds its line there. The sentence is `client.ts`'s
  `NOT_SENT_OFFLINE`, «Немає мережі: нічого не надіслано. Спробуйте ще раз,
  коли зв'язок повернеться.», for a write that STARTED with the device
  offline. A link lost on the way keeps «Помилка з'єднання з сервером»: the
  server may have that request already, and «nothing was sent» would be a lie
  that prints twice. So does a write that ran out its deadline, whatever the
  browser said as it started. The sentence asks for a second press, so a caller
  that sends again by itself does not show it: the line of an order's draft
  (`draftWords.ts`) and a tablet with no table (`useTabletHome.ts`) have their
  own.

- **A sentence a hook writes has to be drawn by a screen** («АУ-1»,
  24.12.2026). `useForemanDashboard` keeps `statusMsg`: the server's refusal
  of «Зберегти зміну», «Сервер не відповів…», «Немає мережі…», a mark refused
  or locked, a shift that did not load. The line that drew it left
  `ForemanDashboard.tsx` on 30.07.2026, the hook's tests went on reading the
  state, and for five months a refused close looked like a button that did
  nothing. The save bar draws it now: `role="alert"` for an error, `status`
  otherwise, on its own row above the button below `md` and beside it from
  `md` up, wrapped, never cut; an error is bold and a warning carries an icon,
  so neither is told by colour alone. It stays only while it is true: a line
  about a mark goes with the next tap, a refusal goes when the shift is recalled,
  both go with a warning when the book becomes another day's, «Немає мережі…»
  goes when the report has left the device or was refused, and «Зміну не
  завантажено…» is said only while there is no book on the screen, not when a
  later refresh of one failed. A refusal that came with no sentence (nginx's 502
  during a deploy) goes through `stationErrorText`, or the bar reads «API Error:
  502». A test of such a sentence looks for it on the rendered screen.
- **A recall that did not go takes its edit back** («АУ-1»). An edit on a
  handed-in shift is drawn before the recall is asked for. Declined or failed,
  the book as it stood before the edit is put back from the page's own memory:
  offline the refetch waits, and until it ran the screen showed hours that the
  report on the device does not hold.

Pinned by `WorkLogsTab.test.tsx`, `useForemanCloseShift.test.tsx`,
`useForemanBookSays.test.tsx` and `ForemanDashboard.test.tsx`; the bar's layout by `e2e/p27-panel.spec.ts`.

**A refusal that carries its consequences is answered where it was made**
(«Х-9», 29.10.2026). A write on a day already on Drive comes back 409 with
`code: day_exported` and the facts of the press that would get past it;
`dayExportedFrom(error)` (`director.api.ts`) reads them through zod, and
`PayDayModal` swaps its button for `ExportedDayConfirm`: when the day was
shipped and as which file, «Що станеться:», a required «Причина», and one
danger button that names the correction it will make. No `useConfirm` after
it, no toast — the block is the confirmation, and the owner's screenshot was
four toasts saying the same refusal once per shift. Any other refusal is one
sentence inside the modal; the server's answer to the confirmed press stays on
screen as a state, because «файл з’явиться за хвилину» is not over when a
toast would fade. A changed field clears all three, since the money line was
the server's answer about the previous values. A mark from the management
shift («Х-10») is named by `markAuthor` — «корекція керівництва (ПІБ)» —
never shortened like a foreman's name. `PayDayModal.test.tsx`,
`MyAttendanceCard.test.tsx`.

**The pay calendar's hours: the sum before the press («Р-27y», P-228,
17.12.2026).** A press on a calendar day keeps picking it (D1), and the last
pressed day gets one line right under the calendar, between it and the bar:
«середа, 2 грудня · 9 год × 150 ₴ = 1 350 ₴ · Явка: {ПІБ}» and, for
`override_attendance`, «Змінити години» on the right (`data-testid
pressed-day`). The line follows the last press, also the press that took the
tick away; a paid day's press opens its receipt and moves the line too.
`PayDayModal` (D2): title «Середа, 2 грудня» (`payments.utils.weekdayDate`),
the name under it, «Паяльщик · 9 год, 1 350 ₴», the box «Присутній /
Відсутній» with «Годин:» and «Хвилин:», then «Було 9 год, 1 350 ₴. Стане 8 год
× 150 ₴ = 1 200 ₴.» (hours × the rate the day's row already carries; a day
without a row says «Стане 9 год.» and no money until saved) and a button that
names the act, «Зберегти 8 год» or «Зберегти: відсутній», with the quiet line
«Відмітки бригадирів за цей день буде замінено.» under it. «Корекція явки (всі
бригадири)» and «Перезаписати явку в усіх бригадирів» are gone from this
window (the dossier's «Явка» keeps its own). A day on Drive (D3): the pay read
says so per day (`exported`) and names the facts (`shipped_days`, with
`may_correct_exported` for the reader), so `ExportedDayConfirm` stands open
inline from the start with «Причина», and the one press, red, writes and starts
the correction; without the right the window says who may instead. A paid day
(D4) opens its receipt as before, with «Змінити години» inside it, and the form
says «Цей день уже оплачено чеком №…: чек не зміниться, різниця 150 ₴
залишиться видимою.» (the accounting's answer P-223 may change it). No
multi-day act (D6). On a phone the person's card drops its frame below 640 px
so the cells reach about 45 px, and the tick sits on the cell's corner, off
the day's number. Tests: `PayDayModal.test.tsx`, `WorkerPaymentsPanel.test.tsx`.

## «Огляд» is five sections, not a page with a cellar

Everything below the roster used to live in a `Collapsible` footer — «Виробіток»,
«Друк», «Вивантаження», «Довідник посад», «Ставки», «Оголошення» — so reaching
the rates meant scrolling past the whole plant and opening a drawer. It is a
`Tabs` strip at the top of «Огляд» now, with the sections as `TabPanel`s
(owner, 27.08.2026).

The order is `today → hall → export → output → specs → print`: the owner's of
28.08.2026 (today's picture, the paperwork with a deadline on it, what was
built, the dictionary, the print matrix last) with «Хто де сидить» added second
by «Р-27» pass 3b (08.11.2026). Nothing pins the order but `MainTab.test.tsx`,
which reads the strip and compares the labels.

**Two sections left the strip the same day, each to the screen that already
answers its question.** Neither is a copy: a second rate editor would be two
controls writing one setting.

- «Ставки» → «Оплати». Batch «Д6» put the pair on the server, and the header's
  «Зарплата» button — which was drawn on `main || payments` and nowhere else —
  became «Розрахунок ЗП» inside «Оплати», beside the rates it prices with.
  Since batch «Щ» (16.10.2026) `SalaryRatesPanel` is the **list of rates**
  (`GET /director/pay-rates`): from `md:` a grid «Назва · Зараз, ₴/год · Діє з ·
  Посади · Людей», below it a card per rate with each figure labelled (no
  sideways scroll at 375 px), the default marked «типова», a not-yet-started
  amount under the current one («з 01.11.2026 — 190 ₴/год», with «скасувати»,
  whose accessible name is «Скасувати суму 190 ₴/год з 01.11.2026»). Row actions are
  inline, never a dialog: «Змінити суму» (amount + «Діє з», today by default),
  «Перейменувати», «Зробити типовою», «Списати». A refusal — a post is on the
  rate, or it is the default — is the server's sentence under the row
  (`role="alert"`), not a toast, because the row stays as it was. «Списані
  ставки» is a collapsed `<details>` with «Повернути»; «Видалити» does not
  exist (the Ш rule: days were priced by it). Under the table, «Особисті ставки
  зараз»: each name opens that person's `WorkerPaymentsPanel` in the payments
  dialog — the same panel the card's «Оплати» tab draws, so the jump keeps the
  director on the rates screen. The `StatCard` «Ставки останнього розрахунку»
  went: one pair no longer describes the plant, and `SalaryRunsList` shows a
  new run's `pricing_note` (the old pair for an old run).
  In «Довідник посад» the «Висока ставка» switch became a Select «Ставка
  посади: …» over the live rates (`pay_rates` on `/admin/specializations/manage`,
  `setSpecializationRate`), the create form has a «Ставка» Select defaulting to
  «Звичайна — 150 ₴/год (типова)» (the name first, so a narrow Select still
  shows it), and the info dialog names the rate and its amount.
- «Оголошення» → «Звук», where the schedule and the volume already are. See
  the card order in that tab below.

**The «Огляд» and «Хто де сидить» tabs fit the window («Р-27», pass 3b).** From 1024 px
`features/panel-overview` takes the window's height less what sits below it
(`useFitHeight`); a long list scrolls inside its card, never the page (a phone:
one column, «ще N»). The day's people are counters with a «Табель» link; the
roster, «Дані за день» and the export moved to «Вивантаження й табель», and the
date and «Моя явка сьогодні» draw only on sections that do not fit the window.
`focusRoster` — the jump from the global search — sets the section to `export`
before scrolling, or it would scroll to a roster that is not rendered. A card
whose read the viewer may not make is absent (orders without `manage_orders`,
the hall without `view_production`, «очікуються» below rank 5).
Below 780 px of window height the section title gives way on every tab
(«Р-27l», 17.11.2026): `[@media(max-height:779px)]:md:sr-only` on the shell's
`h1` — the lit section in the rail and the tab row name the place, and the h1
stays the page's one heading, visually hidden, never `display: none` (below
768 px of width the phone bar's own h1 says the title). The 44 px it frees is
what makes «Огляд» one screen at 1024×768; `e2e/p27-overview.spec.ts` asserts
it from 768 px of height. Next to give way, if a card ever grows: the gap under
the tab row, then the gap between the rows, each down to 8 px — never a chip,
a font size, the tab row or a card's padding.

«Показати чернетки» moved into the roster's own `CardHeader` action, beside
«Показати всіх». It is a property of that list, and as a card of its own above
the list it read as a setting for the screen.

### «Моя явка сьогодні»

`sections/widgets/MyAttendanceCard.tsx`, and the tablet's
`tabs/MyAttendanceBlock.tsx`. Three things worth keeping:

- **The card is absent, not disabled, for somebody who may not mark
  themselves.** `allowed: false` with no mark at all renders `null`. A greyed
  control that will never be usable is a permanent question on the screen. A
  mark already made stays visible even if the switch is later turned off —
  hiding a day somebody recorded would be hiding a fact.
- **No `setState` in an effect.** The draft is keyed on `marked_at`: the local
  edit counts only while the answer it was typed against is still the current
  one, and a fresh answer supersedes it without an effect resetting anything.
- **The tablet block shares the crew's handlers.** `useForemanDashboard` splits
  `me` out of `safeWorkers` and hands the rest on as `crew`, so the block above
  the list and the rows in it write through the same path — one set of rules
  about hours, the switch and the lock.
- **«Saved» is not «on the board» when the mark sits in a draft («ДФ-1b»).**
  The read carries `shift_status`; under a saved mark in a `draft` the card
  says the mark reaches the board and the export only after the crew's shift
  is handed in. The foreman panel's `ShiftStatusBar` has a fourth look for the
  other half — `closed` with `submittedAt === null` (the self-mark closed it,
  nobody handed it in): «Зміна: відмічено лише вас» and «Відкрити зміну для
  бригади», which is `reopen_shift` behind a non-danger confirmation. `null`
  there is the server's answer; an omitted `submittedAt` keeps the plain
  «здана» look.

`Tabs` items take an optional `emphasis` (one per strip): filled in the
accent and, under `fill`, twice the share of the row. The cabinet uses it for
«Стіл · {table}» while the person is seated («У-0b»); under `fill` every label
truncates with an ellipsis instead of running under its neighbour.

## Four fields, and the same sentence on both sides of the wire

`lib/validators.ts` — phone, email, full name, payroll number. There was no
validation anywhere: `+380666600007a` was typed into a phone field and stored
as typed, which is a number nobody can dial and a row nothing can repair
afterwards (owner, 27.08.2026).

- **A refusal names its repair.** «Введіть 9 цифр після +380 — зараз 5» tells
  somebody what to do; «Невірний формат» tells them they are wrong.
- **Word for word what the server answers.** `services/admin_people.py` holds
  the rules — `normalized_phone`, `normalized_email`, `normalized_full_name`,
  `normalized_worker_code` — and every message here is a copy of the sentence
  it raises. Two wordings for one rule is how somebody comes to wonder whether
  they broke a second thing while fixing the first.
- **Count the digits typed, not the digits kept.** `normalizePhone` truncates
  to nine; `phoneError` must not ask it how long the number is, or a tenth
  digit is dropped on screen and then refused by the save. Both sides count the
  same way now.
- **It validates a WRITE, never a read.** The plant has years of numbers typed
  before any of this existed. A card that refuses to open because the phone in
  it is malformed helps nobody, and `unchanged_contact` keeps «Зберегти» on an
  untouched card from rewriting a legacy row — otherwise every save wrote a
  journal line saying somebody changed their phone to the number it already
  was. `/auth/identify` already searched every shape a number could be written
  in, so normalising on write locks nobody out.

## The table's one code on the phone («СК-23», «СК-25», 01.11.2026)

The scan of a station screen's code is a sign-in and a seat at once, so the phone's login page owns the seat's answer: `useWorkerAuth` returns `seat` (the login's, else the check's) and `qrRefusal` (the server's sentence for a code it will not take, said over the form rather than as a toast), and `MobileAuth` draws `features/workplace/TableSeatScreen.tsx` before its usual landing. The stations doc, «One code at the table», has every sentence.

- **The position is asked once and never waited on.** `lib/position.ts` is the only file that touches `navigator.geolocation` and the only one that knows how a reading travels (`X-Geo` on `/auth/check` since «СК-33», `geo` in the body of `/auth/login` and `/production/bind`): one reading per scanned code (`positionFor`), cut at 5 s whatever the prompt does, a refusal or a timeout is a state sent like a coordinate. It rides the check's query and the login's and the bind's body; nginx's `Permissions-Policy` says `geolocation=(self)` for it. The cabinet's «Стіл» tab carries «Позиція записується лише в момент, коли ви берете стіл.»
- **The device list shows the server's words.** «Пристрої» in «Мій профіль» puts «вхід не з заводу» and the server's `place_line` («(≈ 3,2 км)», «геопозиція: відмовлено») under a row; the screen never measures a distance.
- **From home** the cabinet reads; anything that acts (the seat, the print) answers the floor-proof 403, and the tab says that sentence in place with «Спробувати ще раз».

## A new phone on the screen («СК-30», 02.11.2026)

The server's half is `docs/auth.md` «A worker signs in from a known phone». Three screens draw it, and one vocabulary serves them all: `api/phones.schema.ts`.

- **The phone's wait.** `/auth/login` answering `confirm_device` puts `newPhone` in `useWorkerAuth`, and `MobileAuth` draws `features/auth/NewPhoneScreen.tsx` in place of the form. It polls `/auth/device-status/{id}` every 3 s and keeps polling in the background, because the usual path leaves the page for Telegram and each poll keeps the held code alive. Four screens, each sending the person somewhere else: waiting (the server's title and the line naming the channel), «Вхід відхилено», the code dead («Відскануйте код ще раз», with «Телефон підтверджено» on top when `trusted`), and «Немає відповіді від сервера». That last one says «Це не відмова»: a failed poll says nothing about the request, and the wait resumes by itself. The poll and the answers carry `networkMode: 'always'`: TanStack's default pauses both while the browser says it is offline, so a paused poll never reached this screen (found on the browser walk), and an answer pressed offline would have fired by itself on reconnect. The poll stops on the first settled answer, since a second poll after a yes hears `expired`.
- **The wait lives in memory.** A reload lands on the form, and the next login either goes straight in or asks again. A request nobody answered costs one of the ten per person per ten minutes.
- **429 and 503 on the login** say the server's sentence over the form and leave the code alive: «спробуйте за 10 хвилин» in a toast is gone before anybody reads the number.
- **The cabinet.** `features/profile/KnownPhones.tsx` stands above the sessions in «Пристрої», because a phone outlives every session opened on it. The buttons mirror the two gates of the route: the question and another phone's «Забути пристрій» need `can_answer`, the phone in hand may always be forgotten. On probation («СК-35») the server sends `can_answer_at` as well, and the question becomes a waiting row with the time and no buttons, because a button that fails teaches nothing; the 30 s poll brings the buttons back. It draws nothing for an account with no phones, and on a table session's 403. `telegram_lost_with_phone` (the chat went with the phone that bound it, `docs/auth.md`) draws «Telegram відв'язано разом із телефоном — підключіть знову» on the cabinet's first screen with a button that opens «Мій профіль», and in `TelegramLinkBlock`: not one-shot, it stays until the person binds again. «Замінити телефон» from the old phone ends that very phone, so it is the one answer here with a confirm, and `ended_self` leaves through `useLeaveSession`.
- **The chief and the foreman.** `features/auth/NewPhoneRequests.tsx` behind two routes: `PhonesCard` on the panel, `ForemanNewPhones` above the foreman's tabs. «Це він/вона» opens the choice and trusts nothing, as the bot's «Так, це я» does, with «Замінити телефон» primary. The screen filters nothing: each route's gate decides the list, and the foreman asks for requests only, never for the list of phones. The answers carry no post, so `compareWorkers` orders them by surname and id.
- **Forgetting says what ends,** and on a person's only phone it also says the next phone is trusted with no question, which is what that press really does.
- **The chat goes along, and the screen says so before and after** («СК-39», «СК-40»). `binds_telegram` on a row of `GET /auth/devices` adds «Разом із ним відв'яжеться Telegram…» to the forget confirm of that phone and to the replace confirm when the anchor is another phone; from the anchor itself a replace moves the chat, so that confirm stays silent. `chat_gone` on the answer goes into the toast, and `refresh` reads `authKeys.myProfile()` beside `myPhones()`, so «Мої дані» says it at once.
- **A refetch that fails keeps the list.** The 30 s poll losing one answer draws «Список не оновився: {message}» and «Оновити» above the rows it had; only a list that never came is the empty-and-failed state. A refused forget reads the list again, as a refused answer does.
- **Leaving says why.** `useLeaveSession(notice?)` carries one sentence in router state to `/`; `useLeaveNotice` reads it off the location for `UnifiedLogin`, which draws it above the field as a status, not a refusal. Derived and never copied, so the next navigation takes it; the browser's own `history.state.usr` is emptied by `replaceState` as soon as it is read, so a reload does not say it again.

## «Вхід з дому» on three screens («СК-45», P-125, P-151 A1)

The backend's half is `docs/auth.md` «Вхід з дому». Every call is in
`src/api/home.api.ts`; the keys are `homeKeys` and `authKeys.myHomeLogin`.

- **The block** — `features/profile/HomeLoginBlock.tsx`, in `MyProfileModal`
  under «Підключити Telegram», hidden for a password post. It draws the
  server's `reason` («Спочатку підключіть Telegram», «Відскануйте код зі столу»,
  «Telegram змінився — задайте пароль ще раз», the switch off) instead of a
  button, never its own guess. A refused PUT keeps the field and says
  `error.message`; a taken one clears it and says «Вхід з дому увімкнено. Цей
  телефон пам'ятає вас до {DD.MM.YYYY}.» from the answer's `expires_at`. No
  modal for one field.
- **The door** — `features/auth/HomeLoginDoor.tsx`, the step `HOME` of
  `UnifiedLogin`, offered under the Telegram instruction only when
  `/auth/identify` says `home_login`. One pending login per browser: the form
  is gone while the wait screen polls, «Скасувати» and every final answer drop
  the token, and a new password is a new token. Confirmed invalidates
  `homeKeys.session()`, which opens the cabinet.
- **The cabinet** — `MobileAuth/components/HomeCabinet.tsx`, rendered by
  `MobileAuth` at `/` when the floor check said «no session» and `/home/check`
  answered. Its three screens are the floor cabinet's own `WorkerPayTab` and
  `MyProductionBlock`, read through `CabinetReadsContext` = `HOME_READS`
  (`MobileAuth/cabinetReads.ts`) — the figures cannot drift from the phone at
  the plant. What writes (asks, «Оскаржити день», «Мої запити») is not drawn
  when `reads.home`. A 401 on any home read asks `/home/check` again; the
  session query clears a dead cookie and hands the server's sentence to the
  login page (`homeNotice`).

## A refusal the person can act on

### A screen that may print for nobody says so instead of offering names

`/foreman/workers` is gated on `SUBMIT_REPORTS`, and every bundle that may print
for other people already holds it — but the reverse is not true. So the panel's
«Працівники» tab could fetch the plant's names and payroll numbers, draw them as
cards, and have the print route refuse every single one. Since «Л-1» the tab
stays in the strip — it is the tab the screen is named after, and a hole in a
strip reads as a broken build — but with `print_for` at «nobody» its body is the
server's own refusal, word for word, and one line saying where a person prints
their own labels. No roster request is made at all: `useWorkersQuery` is handed
`null`. A refusal said before the request beats the same refusal four taps later.

### «Права»: grouped by what a right opens, and what it still lacks

The owner's voice note of 15.10.2026 — «сейчас всё вразброс», and «если
включил это, нужно включить ещё панель управления, чтобы отображалось то-то».
Built as «Ч-2» and «Ч-3» on 16.10.2026.

- **One matrix, grouped by the server.** `widgets/PermissionMatrix` takes
  `groups` and draws each row under the heading its `group` names, in the
  server's order (`PERMISSION_GROUPS`, `core/permissions.py`): «Явка і
  кабінет», «Панель бригадира», «Панель керування» (the door first, then the
  sections in `nav.ts` order, and «Розподіл» as an information row — the
  section of that name opens by post, from «Керівник зміни» up, not by a
  switch), «Дії над людьми», «Лише
  програміст». Each heading says in one sentence what its rights open. The
  person's card, «Системні ролі» (`RoleBundleModal`) and «Права посади»
  (`PostRightsModal`) all read `all_permissions` / `permission_groups` from
  their payloads (`api/permissions.schema.ts`); `PanelSectionsField` uses the
  same component flat. The search box filters inside the groups and keeps the
  heading of every group that still has a match.
- **The card switch lives in «Права».** «Може відмічати себе» (with its
  «За посадою» line and the sentence where it acts) is drawn first, in
  «Явка і кабінет», for the same `manage_system` reader «Дані» drew it for. It
  is still the card's field: `useWorkerDossier().flags` writes it into the edit
  buffer, and the card's own save sends it — the diff that sends a flag only
  when it moved, the same route, the same server gates. While it is unsaved the
  tab shows «… ще не збережено» with «Зберегти»; «Зберегти» on «Дані» carries
  it too. A card keeper without `assign_roles` gets the switch under the
  refusal (`DossierFlagsBlock`, nothing where the switch means nothing on the
  card), since the rights payload is not theirs to read. «Поза рейтингом» stood
  beside it until «M2-31» (11.11.2026): it hid a person from the shop-floor TV
  board only, and went with the board — the column stays, nothing reads it.
- **Greyed with the server's reason.** The rank-5 keys (`view_as_other`,
  `erase_labels`) below rank 5 and the programmer's pair on anybody but a
  programmer are grey before the click: on a card from the payload's `blocked`
  (the server's own sentences), in a bundle editor from `min_rank` /
  `programmer_only` against the form's rank (`permissionHints.bundleBlock`).
- **A right says what it lacks** (`permissionHints.hintsFor`). A row that is on
  while a right it `requires` is off shows «Увімкнено, але не діє: потрібно
  «…»» under its switch, and the row it waits for is outlined; a partial
  requirement says «Діє не повністю: для вкладки «Журнал» у картці людини
  потрібно ще «…»». The door turned off while section rights stay on says once,
  under itself, «Без панелі не діятимуть: …». Computed from the rows as they
  stand — on the card from the asked-for state of a click still in flight — so
  the hint appears the moment the switch is flipped and goes when the
  requirement is met or the switch is off. The save is never refused for it.
  `print_for_others` and `assign_trade_posts` carry their post condition under
  the switch (`condition_uk`). The empty-panel `EmptyState`, the door's
  «Відкриє розділи: …» and `PanelSectionsField`'s «Потрібне право «X»» keep
  their sentences.

### A tab that vanishes, a panel that opens empty, a switch that does nothing

Three ways a screen used to answer «you may not» by saying nothing at all, all
closed in «Л-2d» (16.09.2026). The owner's complaint was one sentence — rights
«behave strangely» — and every instance of it was a screen that knew the rule
and drew a hole instead of saying it.

- **The «Права» tab is always built.** `WorkerDossierModal` used to leave it out
  of the strip without `assign_roles`, so a foreman opening a card saw four tabs
  where the office sees five and had nothing to ask about. It is drawn for
  everybody now; without the right its body is an `EmptyState` carrying the
  server's own rule — «Права змінює той, хто має право «Призначає ролі».» A
  refusal names a right and the person to ask; an absence names nothing.
- **«Права посади» opens read-only rather than not at all.** Its GET asks for
  `MANAGE_POSTS` or `MANAGE_SYSTEM` and answers `editable` with the sentence for
  the other case, so whoever keeps the dictionary sees what a post hands out and
  the screen says who changes it. The PUT is unmoved.
- **The `access_control_panel` row prints the sections it would open for THIS
  person**, computed from NAV against their effective rights — «Відкриє розділи:
  Огляд, Якість, Батареї, Люди», or «Жодного розділу» beside the right that
  would open the first one. Ticking a panel right that opens nothing was the
  purest form of the complaint: the save succeeded, the person signed in, and
  the panel was blank. `ControlPanel` no longer falls back to `'main'` on an
  empty `visibleNav` either — it draws an `EmptyState` listing which right opens
  which section.
- **A greyed stealth switch carries the sentence the save would have answered
  with.** `guards.stealth` ships `{editable, refusal}` from the very call the
  save makes, so the dossier greys the switches with the server's own words
  instead of drawing live controls that refuse on press. The save asks the same
  question first, before a single field is staged — and asks it about a switch
  that MOVES, not about a payload that merely carries the card's current
  visibility back, or a foreman's real refusal (the rank ladder) would come back
  wearing the stealth sentence.

Every branch above has a test, which is where this item's coverage budget went:
`WorkerDossierModal.test.tsx`, `DossierRights.test.tsx`, `ControlPanel.test.tsx`.

### A post change asks about the rights that come with it

«Довідник посад» stores a default bundle per post, and until 26.08.2026 exactly
one caller read it: registration. Move somebody from «Пакувальник» to
«Бригадир» afterwards and the dictionary said they get a foreman's rights while
the account kept the packer's — the screen states a rule that held for new
people only (audit M-3).

- **Neither silently, nor not at all.** Applying the bundle on a post edit
  would make a post edit a rights edit, and those are two decisions. So the
  save answers with the question: `updateWorkerProfile` returns
  `role_suggestion` when the post CHANGED and its default is not what the
  person holds, and the client asks through `useConfirm()`. Nothing is granted
  unless it is answered — and the card is already saved by then, which the
  dialog says out loud («Посаду вже збережено, це окрема дія»).
- **One builder, three screens.** `features/staff/postRolePrompt.ts` returns
  the `ConfirmOptions`, because the dossier, the worker card and the mobile
  roster all change posts and a rule the plant learns on one screen has to read
  the same on the other two. The mobile roster is the sharpest case: its post
  picker saves on change, so a post change there is a single tap.
- **Yes goes through the ordinary role change.** `updateWorkerRole`, with its
  ladder checks, its session revocation and its journal line — not a second
  path that happens to write the same column. The server never offers a
  suggestion the asker could not carry out, so the button cannot produce a 403.

Some refusals are correct, useful and impossible to do anything about. The
registration form had one: two Петренки on the floor is ordinary, the index on
the name is deliberately not unique, and the service refused the second one
anyway with ««Петренко Іван» вже є в системі — табельний номер 014». The message
named the person, and the screen ended there.

- **Ask before the button, not after it («ДЛ-1a», P-159, 25.11.2026).** The
  exact `lower(full_name)` check let all four of P-158's duplicates through —
  each was «two words» against «three words» with the given name spelt
  differently. One matcher now decides who is similar, `core/person_match.py`
  (`same`: one set of words in any order; `likely`: the surname, or one letter
  off at five letters and up, the given initial, and the patronymic initial or
  none; apostrophes, hyphens and Latin look-alikes folded), and one service
  asks it, `services/similar_people.py`. The form calls
  `GET /admin/workers/similar?name=` 400 ms after the name has two words
  (`staffKeys.similar`) — the SAME gate as the create route, held equal by
  `test_route_gates` — and draws «Схожі люди вже є в системі» under the field:
  a row per card with its number, post, «в архіві» and who registered it,
  «Відкрити картку», and for an archived one «Відновити з архіву» to a holder
  of `archive_workers` (otherwise it says who may restore). The tick «Це інша
  людина» is what lets the button send `allow_duplicate_name`; without it the
  form refuses to send while similar cards stand. The `askAboutNamesake` dialog
  is retired: the 409 still answers `code: "duplicate_name"`, now with
  `matches`, and the form draws those into the same block. A hidden card is
  never listed — the sentence «Схожа людина вже є в системі» names nobody.
  Two registrars at the same second are serialised by the surname's advisory
  lock. An override writes «Додано попри схожість із карткою № …» to the new
  card's journal and, since «ДЛ-1b», one `worker_distinct_pairs` row per pair
  (`record_distinct_pair`). The card's rename («Картка працівника») is
  asked the same way, with its own tick, whenever the folded name moves.
  The flag lifts the NAME check alone: the payroll number, the phone and the
  email are still refused, because a namesake is a second person, not a second
  card for one phone.
- **Branch on a tag, never on the sentence.** `ApiError.code` carries the
  backend's `DomainError.code` — `duplicate_name` and its like — beside the
  Ukrainian `detail`, never instead of it. The form used to search the message
  for a substring, so rewording it changed which field the error landed under.
- **Name the other person.** «Такий телефон або пошта вже зайняті» sends
  somebody hunting through the staff list; `contact_conflict_detail` was already
  in the same module naming the holder, and registration was the one caller not
  reaching for it.
- **Say what the form is about to do.** A post hands out a «набір прав», and no
  screen mentioned it: picking a supervisor-like post from a dropdown gave the
  new hire that post's rights silently. `default_role_label` now rides with
  every option and the form says it out loud under the Select. Nothing is
  forbidden — it is said.

Pinned by `RegisterWorkerPanel.test.tsx`, `test_registration_namesake.py`,
`test_person_match.py`, `test_similar_people.py` and the race in
`test_concurrency.py`.

### Two cards of one person become one («ДЛ-1b», P-159 D6–D8, D10, D11, 25.11.2026)

The server side; the screens are «ДЛ-1c» (below). Three routes under `/api/v1/admin`,
each behind `merge_workers` alone («Об'єднує дублі карток і видаляє порожні
картки»; programmer-only until «ДЛ-2», 06.12.2026 — since then the director, the
shift lead, HR and the four management posts hold it, `docs/auth.md` «Who merges
duplicate cards»): `GET /workers/{id}/merge-preview?into=`,
`POST /workers/{id}/merge {into, digest}` and `POST /workers/{id}/remove-empty`.
`{id}` is the card that goes, `into` the card that stays. The service is
`services/worker_merge.py`.

- **Every foreign key to `workers.id` has a named rule** (`MERGE_RULES`,
  85 keys on 25.11.2026); `test_worker_merge_rules.py` fails on a key without
  one and on a rule whose unique index is not the table's real one, both ways.
  `REPOINT` (62) — actors and facts with no unique index: output, money already
  recorded, journals, door events, every `*_by_id`. `MARKS` (1) —
  `attendances.worker_id`: per shift a mark only the duplicate has moves with
  its lock, author and time; where both have one, a locked mark beats an
  unlocked one, then a real mark (`edited_by_id` set) beats an untouched
  prefill, otherwise the kept card's stays (A3); the loser is copied to
  `voided_attendances` beside the kept card with reason `merge` and deleted —
  a mark without a shift too. A duplicate's mark on a date the kept card was
  reset is voided, never moved (A4). `MOVE_KEEP_KEPT` (4) — trainee
  questions, requests, shared-access holders, table seats: rows move, a row
  whose key the kept card already holds goes into the tombstone; an open
  trainee question moves only to a kept card that is still a trainee and has
  none open (A8). `SET_ASIDE` (1) — the duplicate's `attendance_resets` go
  into the tombstone and are deleted, never moved (A4). `DERIVED` (1) —
  `presence_days`: the duplicate's rows go into the tombstone and the kept
  card's days are rebuilt from the moved door events by
  `presence.recompute_days` (A8). `PAIRS` (2) — a «Це інша людина» pair
  (R,X) becomes (K,X) in normal form, one already standing is not doubled,
  and the pair of the two cards themselves is a warning, not a blocker:
  «Ці дві картки позначено як різних людей: …. Об’єднання скасує цю
  позначку.» — its row goes into the tombstone (A5). `FILL_GAP` (5) — photo, notification
  and screen settings, `worker_employment_kinds`, `worker_pay_rates`: taken
  over only when the kept card has none, so a merge never changes the kept
  card's pay or «Оформлення»; the same for phone and e-mail, and for nothing
  else of the card (`CARD_FATES`). `REFUSE_ON_CONFLICT` (4) — `paid_days`, `premium_paid_days`,
  `shifts.foreman_id`, `hik_persons`: a clash is a blocker naming the days and
  the repair. `DROP` (4) — sessions, home sessions, trusted phones and badges:
  a merge never moves a way to sign in («В-131», `docs/auth.md`). `OFFBOARDINGS` (1) — an open checklist blocks, a
  finished one goes into the tombstone with its steps.
- **What refuses a merge.** The preview lists blockers as sentences with the
  repair, and the merge refuses while one stands (409, `merge_blocked`): the
  creator's card; one's own card — on either side since «ДЛ-2», «Власну картку
  об'єднує інший керівник.», which the press answers by itself (409,
  `merge_own_card`), the programmer exempt but for his card as the duplicate; a hidden card (to somebody who may not see
  hidden people the pair answers the same 404 as a card that does not exist);
  an archived kept card («спершу відновіть картку з архіву» — the preview says
  `kept_archived`); a duplicate carrying manager rights the kept card lacks;
  the four conflicts above; an open offboarding; a number a tombstone already
  claims («Табельний номер N уже записано за видаленою карткою — змініть номер
  цієї картки й повторіть»). Warnings (`warnings`) do not stop the press: the
  pair of the two cards, the duplicate's resets set aside, the days a kept
  card's reset voids — one line per direction, with dates. The preview's `digest` is a
  hash of the whole plan, the marks of both cards included: a mark saved
  between the preview and the press refuses with «Дані змінилися — перегляньте
  ще раз» (409, `merge_stale`).
- **One transaction.** Both card rows, then every mark of both cards, locked
  `FOR UPDATE NOWAIT` in id order (`lock_cards`, A1), and every later statement
  under a 500 ms `lock_timeout` (`never_waits`, R1): a save in flight refuses
  the press at once with «Зараз хтось зберігає явку однієї з цих карток —
  повторіть за хвилину», nothing written; a save that comes after waits, then
  applies to the kept card or answers 409 «Картку цієї людини щойно об’єднано
  з іншою — оновіть сторінку» for the removed one (the windows in
  `test_concurrency.py`); the plan rebuilt and its
  digest compared; the archive's own cleanup reused (`revoke_all`,
  `release_for_worker`); the rules in one fixed order; the tombstone; a line in
  the kept card's journal and in the plant-wide one; the card deleted.
- **The tombstone, `worker_removals`.** One row per removed card: the number
  it claims (unique, never issued again — the allocator skips it and the
  create/profile refusal names it; claimed only when no card at all holds it,
  NULL otherwise, the number itself always in the plan — A6), its name, the kept card, who and when, and the plan: the
  card's own non-secret fields (phone and e-mail included, A7 — read only
  behind `merge_workers`) and per key what moved, what was voided and
  every row kept aside, without a credential or a binary column. A typed
  number of a merged card — the table's number + PIN, the management door,
  the bot's number step, print-for-somebody — names the kept card
  (`services/removed_numbers.py`); any card holding the number — archived and
  hidden included — always wins, and the tombstone is consulted only when none does.
- **The empty card.** `remove-empty` locks the card and its marks the same
  way first, then removes it only while it holds
  nothing a person did: no worked hour (a present mark somebody saved), no
  output, no pay, no door event, nothing it is the author of. Its absence marks
  and untouched prefills are copied to `voided_attendances` with reason
  `empty_card`; the tombstone is kind `empty`. Otherwise 409 `empty_refused`
  with `holds` — each thing and its count — and a sentence pointing at the
  merge or the archive.

Pinned by `test_worker_merge.py`, `test_worker_merge_rules.py`,
`test_worker_removals_schema.py`, the route-gate test and the race in
`test_concurrency.py`.

### The screens of duplicates («ДЛ-1c», P-159 amendment 2 S1–S3, 28.11.2026)

Everything here is behind `merge_workers`, and every list goes through the
reader's stealth mask: a pair with a hidden card is not shown to a reader who
may not see it, a hidden registrar or remover reads «приховано».

- **S1 — «Можливі дублі»**, a filter of «Люди › Список» beside «Архів»
  (`staff/DuplicatesPanel`, `canMerge` on `PeopleRoster`), its chip carrying
  the count of open pairs. `GET /admin/workers/duplicates` answers `open` —
  every pair `similarity` finds among live cards minus `worker_distinct_pairs`,
  plus each card archived as «Дубль реєстрації» with its best live match (or
  alone) — and `distinct`. The matcher (`services/worker_duplicates.similar_pairs`)
  buckets the cards by surname or its one-letter deletions and the given-name
  initial, in both word orders, and confirms each candidate with `similarity`;
  it runs through `asyncio.to_thread`, and 1 000 invented cards take well under
  two seconds (`test_worker_duplicates.py`). `cards[0]` is the card offered to
  stay: the live one beside an archived one, else the one with more marks and
  output rows, the older on a tie. «Це різні люди» (`POST
  /admin/workers/distinct-pairs {a, b}`, ON CONFLICT) asks nothing — the pair
  moves to the fold «Позначено як різних людей · {n}», where «Зняти позначку»
  (`DELETE ?a=&b=`) brings it back. The fold «Об’єднані та видалені картки ·
  {n}» reads `GET /admin/workers/removals`, newest first; a row opens to the
  removed card's phone and e-mail (A7) and links to the kept card. Since
  «ДЛ-2» the list offers only pairs the viewer may merge (both cards within
  his ladder), and a removed card's phone and e-mail come as null — drawn
  «не вказано» — to a viewer below its stored role (docs/auth.md «Who
  merges duplicate cards»).
- **S2 — «Об’єднання карток»** (`staff/MergeWorkersModal`, the `Modal` at
  `xl`): the two columns with the row «Вхід» (E4, `mergeWords.signInLines`),
  «Поміняти місцями», the gains in sentences, «Що буде з записами», the fixed
  sign-in sentence, E5's warning with «Залишити № {dup}», the blockers with
  «Відновити з архіву № {kept}». The preview is the confirmation; the danger
  button says «Об’єднати: видалити № {dup}, залишити № {kept}» and is
  disabled under a blocker. A refusal stays at the top and nothing closes;
  `merge_stale` reads the preview again by itself.
- **S3 — on the person page** beside «Архівувати»: «Об’єднати з іншою
  карткою…» (`staff/MergePickerModal`: the matcher's candidates, then a search
  over the roster), then S2, and the merge lands on the kept card's page.
  «Видалити порожню картку» (`staff/RemoveEmptyDialog`) reads
  `GET /admin/workers/{id}/remove-empty-preview` first: empty — the server's
  sentence with the absence marks and «Видалити картку № {n} назавжди»; not
  empty — the list, with «Об’єднати з іншою карткою…» and «Архівувати».

## A person leaves the roster one way: «Архівувати» («Ш-3», 16.10.2026)

The owner: «ничего не удаляется». No screen offers the hard delete of a person any more. Every door
that took somebody off the roster — the dossier (`WorkerDossierModal` and «Люди» → `PersonCard`,
both through `useWorkerDossier`), HR's `WorkerCardModal`, and the foreman's `WorkerInfoModal` on the
tablet — draws one button, **«Архівувати»** (it read «В архів»; the red «Видалити» / «Видалити
працівника» beside it is gone), and the button opens `features/staff/ArchiveWorkerDialog`: the
screen's own sentence about what the archive keeps, and the reason as a choice — **«Звільнений»**
(the default) or **«Дубль реєстрації»** for a card typed twice. The button is «Архівувати», not
red: the archive is reversible from «Штат» → «Архів». Where the hard delete was the only action — an
already archived card in `ArchivedWorkersPanel`, a failed trainee in `FailedTraineesPanel` — the
button went and nothing replaced it; `removeForeverDialog.ts` went with them. The client calls
`foremanApi.archiveWorker(id, reason)`, which sends `mode=archive` explicitly; the `canDelete` prop
and its `delete_workers` reading left every host.

## «Оформлення» on the export panel and «Діє з» on the card («Ж-9», 16.11.2026)

- **Four toggles, twice.** `ExportPanel` draws «Офіційні», «Неофіційні»,
  «Стажери», «Не вказано» in the day row (only while «Явка» is the chosen kind
  — «Виробіток» has no such column) and in the period row, each group its own
  `aria-label`. They are the kind switch's own look, `aria-pressed` buttons,
  because several may be on at once; drawn only for an `export_salary` holder
  (`canExportSalary`, passed down from `PanelItemBody` through `MainTab`).
  None on is the plain file by the plain route; any on calls
  `directorApi.downloadAttendanceByEmployment` /
  `downloadDayBookByEmployment`. The period button names its file («Явка за
  період: офіційні + стажери»), and once a toggle is on the hint says what the
  file holds. A refusal is the server's sentence — a toast for the day, the
  line under the button for the period.
- **The words live in `lib/employment.ts`**: `EMPLOYMENT_FILTERS` (the card's
  order), the plural `EMPLOYMENT_FILTER_LABELS`, `employmentFilePart`,
  `periodButtonLabel`, `EMPLOYMENT_FILTER_HINT`. A repeatable query parameter is
  an array in `params` — `api/client.ts`'s `queryString` repeats the key.
- **The kind's date** (called «Діє з» until «Ж-11», P-233, 17.12.2026) sits
  beside «Оформлення» on one row of the person card while a kind is filed,
  named by the kind: «Офіційно з», «Неофіційно з», «Стажується з»
  (`EMPLOYMENT_SINCE_LABELS` in `lib/employment.ts`, the one map the card and
  the registration form read), hint `EMPLOYMENT_SINCE_HINT`. It shows
  the stored date, or today once the kind is changed; never later than today
  (a hire entered ahead: their first day). Only a date somebody typed is sent
  (`employment_kind_since`) — untouched, the server counts a change from today.
  A date typed for an unchanged kind is a correction of the date alone,
  earlier or later; the server refuses a date that reaches the previous run in
  its own words. While the typed date differs from the saved one, the hint
  under the field says how far it moves (`sinceShiftHint`: «Було з … — стане
  з …: на N днів раніше/пізніше»).
- **The quiet line and «Скасувати останню зміну»** (P-154 B3), only for an
  `export_salary` holder: under the two fields one muted line says what the
  base holds — «Офіційно з 07.10.2026 · до того Неофіційно з 17.09.2026»
  (`employmentHistoryLine`, from `employment_previous` in the staff payload;
  no «до того» for a first run, no date for a run before the records). Beside
  it, only for who may also save the card (`canEditContacts`, else hidden, not
  disabled), a ghost text button cancels the last change by `POST
  …/employment-kind/undo` with no confirmation — the cancel is itself
  reversible by a change back, and the journal keeps both. The answer is the
  card's block (`EmploymentBlockSchema`): the fields and the line are redrawn
  from it, never from what the client guessed, and the toast names what holds
  again (`undoneLine`: «Зміну скасовано: знову «Неофіційно» з 17.09.2026»). A
  refusal (409 for a first run) is the server's sentence in a toast and
  nothing moves (invariant 29). The profile save answers the same block under
  `employment` for an office reader, so the line follows a save too; a block
  that does not parse is dropped and the next load redraws it.
- **The same date at registration and on «До заповнення»** («Ж-11»). The
  registration form draws it under «Оформлення» once a kind is picked, today
  by default, and not at all with a «Дата виходу» ahead (that day is the
  kind's day then); only a typed date is sent, and a later day than today is
  refused under the field in the server's sentence (`EMPLOYMENT_SINCE_AHEAD`
  = `admin_people.KIND_SINCE_AHEAD`). The worklist's key
  `employment_kind_since` («дата оформлення»: a kind without its date, office
  only) rings the field on the card. «Працює з» on the card is «Перший
  робочий день»; the list sentence «Працює з 01.04.2019» stays. The server
  answers a non-null kind or date at registration from a caller without
  `export_salary` with the card's own 403 (`EMPLOYMENT_KIND_REFUSAL`), asked
  before any lock or number; the foreman's tablet sends `employment_kind:
  null` and no date.
- **A week back at most, and never one's own** («Ж-11b», P-239 D3,
  18.12.2026; the server's side in `docs/auth.md`). The registration form takes
  the floor from check-session's `guards.employment.earliest_since`
  (`PanelItemBody` → `PeopleRoster` / `ForemanDashboard` →
  `RegisterWorkerPanel`'s `earliestKindSince`); the card from the row's
  `employment_earliest_since`. Both date fields pass it as `min` and add
  `employmentFloorLine` to the hint (`withFloorLine`: «Не раніше ніж
  11.12.2026. Давнішу дату ставить директор або програміст.»); null at full
  authority, no line. A day the server still refuses stays in the field: under
  it on the registration form (the existing «дат[аиу] оформлення» routing),
  in the card's error line on the card. `employment_locked_reason` (one's own
  card) disables «Оформлення», its date and «Скасувати останню зміну» and
  draws the sentence under them; never hidden. A post picked on a locked card
  suggests no «Стажер». `readDay` keeps «дд.мм» in this year when next year's
  day would pass `max`, so «05.12» under a floor of 11.12 is 05.12 of this
  year, refused by the server in words, not read as next December.

## A month is for reading; the debt is not a month

«Оплати» is drawn twice from one component — `WorkerPaymentsPanel`, as a tab of
the dossier and as a dialog opened out of the payments grid — because «скільки
ми йому винні» is asked from both directions and the owner's «в досьє натиснути
оплатити зараз» has to work wherever the card is already open.

- **The calendar shows a month and the debt figure beside it does not.** An
  unpaid fortnight from March is invisible in a September calendar, and it is
  precisely what somebody opening this screen is looking for. The month is the
  thing you page through; the line under it is the answer. Same in the grid: the
  «Борг» column reaches back past the month on screen, and the month total sits
  in its own column so the two are never read as one number.
- **Nothing in the browser computes a price.** Every amount arrives from the
  server, which reprices each unsettled day from the attendance and reads the
  frozen figure for a settled one. The total under the day list is a sum of what
  the server sent, so a stale screen shows a stale total rather than an invented
  one — and the POST carries dates, never an amount.
- **Nothing is typed by default («Щ», 16.10.2026).** The two rate inputs went:
  each day carries `rate` (amount, label, source) from the server, the debt
  carries `by_rate`, and under «Розрахувати зараз» the panel draws one line per rate
  in the selection — «Висока 180 ₴/год × 56 год = 10 080 ₴» — grouped from the
  ticked days (`rateLines`), then «Разом». An unpaid row reads «8 год × 180
  ₴/год (Висока)» and wraps rather than truncates at 375 px. The one field left
  is the owner's answer (B): «Інша сума для цих днів, ₴/год», empty by default;
  filled, the POST sends `rate_override`, the preview «Попередньо: 16 год ×
  200 ₴/год = 3 200 ₴ — сервер перерахує» is the only arithmetic in the
  browser, the bar over the picked days names the same figure («Оплатити
  2 дн. · попередньо 4 500 ₴»), and the receipt line is frozen
  «вручну». Nothing typed is ignored (`readOverride`): empty, a number > 0 with
  at most two decimals, or the line under the field «Введіть суму більшу за
  нуль (не більше двох знаків після коми) або залиште поле порожнім» with
  «Оплатити» disabled. The toast repeats the receipt's header (`rates`).
  Calendar cells print the day's sum through `money()`.
- **The calendar is the picker («Щ-7», P-162, 26.11.2026).** The owner pressed
  a day on the calendar and got the day's correction: the picker stood below,
  where he did not look. Now, for whoever pays, an owed cell is a toggle
  (`aria-pressed`, «Обрати день … до оплати»): a press puts the day into the
  payment — `ring-2 ring-accent` and a tick in the corner, never colour alone —
  and the next takes it out. A paid day still opens its receipt; an absent or
  blank day still opens the correction for `override_attendance`; an owed
  day's correction moved to its row under the calendar, «Змінити». The tick
  list and the calendar are one `selected` set. **Mouse and pen sweep:** press
  and drag, and every owed day the pointer crosses (`onPointerEnter`) takes the
  state the first one got; a released pen capture lets the cells hear it, a
  `pointerup` anywhere ends it, and the click after the same press is not
  counted twice (`detail` 0 is a keyboard press and always toggles). Shift +
  press extends from the last pressed day over the owed days between, paid ones
  passed over. **A finger only taps** — a calendar that swallowed the finger
  would stop a phone from scrolling, so `pointerType === 'touch'` starts
  nothing and the range on a phone is «З дати» / «По дату» (a long-press
  sweep on the phone is a named follow-up, not built). **The bar** under the
  calendar: «До оплати: 3 дн. · 3 600 ₴» and «Оплатити 3 дн. · 3 600 ₴», the
  sum of the picked days' `amount` from the same read (a backend test holds it
  equal to the receipt's total); nothing picked — the button is inactive and
  the line reads «Оберіть дні в календарі або нижче». There is no «pay the
  whole debt» default any more: «Обрати всі» is that. «Розрахувати зараз»
  folds the rate lines, «Разом» and «Інша сума для цих днів», and never folds a
  typed amount out of sight. **The days are named as they are:**
  `core/days_phrase.days_phrase` and its twin `daysPhrase` — one day
  «14.11.2026», a run «03.11–07.11.2026», runs with gaps «03.11–05.11, 10.11,
  14.11–15.11.2026» (the year once when one year, every date with its year
  otherwise), more than six runs the first six and «… і ще N дн. (усього n дн.
  з … по …)»; calendar runs, never working days. It is in the journal line
  and the person's journal («Оплачено «…»: 3 дн. за 17.11–18.11, 20.11.2026,
  …»), the toast (`days_phrase` from the route, which keeps `period`), the
  confirm («{ПІБ}: 3 дн. — 17.11–18.11, 20.11.2026», then «До оплати: …») and
  the receipt of a paid day (`receipt.days_phrase`, `days`, `total` — «Чек №…:
  3 дн. — … · 3 600 ₴»). The Excel sheets name a report period and did not
  change.
- **«Ставка» on top (`PersonPayRate`, behind `canPay`).** «За посадою: Висока
  180 ₴/год» or «Особиста: 200 ₴/год з 01.10.2026», the next entry if one is
  dated later, and two inline forms: «Задати особисту ставку» (amount, «Діє з»
  = the plant's today, a note) and «Повернути ставку посади з …» (an entry «за
  посадою»). Under a personal rate two sentences: the post's rate as a fact,
  then the personal entry with its amount, date, author and note. The history
  is a collapsed `<details>`, newest first, with who set each entry; an entry
  not started yet reads «з 01.11.2026 — 200 ₴/год · ще не діє» beside a text
  button «Скасувати запис» (`DELETE …/pay-rate/{valid_from}`, no confirm — it
  priced nothing and can be set again). A refusal is the server's sentence; success invalidates
  `directorKeys.payRates()` (the person's key sits under it) and
  `allPayments`.
- **The refusal is the invalidation.** A 409 means somebody else settled those
  days, so the list on screen is the thing that is wrong: the mutation
  invalidates `directorKeys.allPayments` in `onSettled`, on failure as well as
  success, and reports `error.message` (invariant 29 — «Ці дні вже оплачені:
  04.08.2026» names the day).
- **The grid is a period, and a month is only its ordinary case («Р-21»,
  24.09.2026).** `GET /director/payments` takes `?month=` or `?start=&end=` (up
  to 92 days, `payments.MAX_PERIOD_DAYS`); the server draws both through one
  `period_grid`, so a month and the same dates asked as a period are the same
  answer, and cells are keyed by ISO date because a period may cross the end
  of a month. The screen mirrors the two refusals (`periodProblem`) and asks
  for nothing it knows will be refused. The arrows step months only; «Період»
  opens on «this month so far».
- **Filters narrow rows; they never re-price anything.** Surname search, one
  «Посада» select (a whole group, «Без групи», or a single post — only the
  groups and posts somebody in the grid holds) and «Оформлення» are client-side
  over the rows the server sent. Each row carries its post's name, its group and
  the person's «Оформлення» from the server, because the viewer holds
  `export_salary`, which does not open the post dictionary. The foot of the
  table («Усього до виплати») adds up the **visible** rows — narrowed to the
  welders it is what the welders are owed — while «Борг заводу» above stays the
  whole plant. A post picked in one month that nobody holds in the next stands
  aside rather than answer «нікого» under a dropdown that no longer offers it.
- **Both screens are behind `export_salary`**, the same right as the payroll
  workbook, because this is salary information. The nav entry, the «Оплати» tab
  in the dossier and on a «Люди» card, and the bar's «Оплатити» are all
  gated on it; a holder of the right minus the button does not exist, but a
  reader who can see a debt and not settle it does — `canPay` draws the panel
  without the rate fields.

## Offline support

The frontend is a PWA (`vite-plugin-pwa`). **The site updates itself at a safe moment («Ю-7», 23.10.2026).** `registerType: 'prompt'` stays — the new worker waits for the app's word — but the word is the app's own now (`src/lib/appUpdate.ts`, started once from `main.tsx`): a waiting build is applied at the first moment that is safe by `isSafeToReload` — the tab is hidden, or nobody has touched it (`pointerdown`, `touchstart`, `keydown`, `wheel`, `input`) for `UPDATE_IDLE_MS` = 60 s (`UPDATE_IDLE_UNATTENDED_MS` = 10 s on `/station/*` — `isUnattendedRoute()`; scanner keystrokes count as input, so a station never reloads mid-scan) **and** the `Modal` dialog stack is empty (`components/ui/dialogStack.ts`), `queryClient.isMutating()` is 0 (on a hidden tab too since 24.12.2026, «АУ-1»: an open or paused write lives in the page's memory only, and the reload of a hidden station dropped the scans it held) and the focused field holds no typed text, **and the station's scan outbox is empty** («СК-20»: `noteOutbox(count)`; a held scan blocks the reload even on a hidden tab, and the outbox reaching 0 re-reads the rule), **and no file transfer is in flight** («Ю-7c», 14.12.2026: `xhrUpload` and `api.upload` count themselves in `src/lib/transfers.ts`, and an open transfer holds the reload on a hidden tab too, as the outbox does, and for two seconds after the last one, so a form that sends its files one by one is not cut between two of them, because a deploy that day reloaded a hidden control panel in the middle of a 3D model upload and the model never arrived; the last transfer ending re-reads the rule). The station channel also tells the page the server's build («СК-21»): `noteServerBuild(build_id)` from `useStationChannel` asks the worker to look for the update at once when it differs from `bundleVersion()` (at most every `SERVER_BUILD_CHECK_MS` = 10 s), so a station learns of a deploy within seconds rather than at the 5-min poll. The rule is re-read on every one of those signals and on a 5-second tick while a build waits. The worker looks for a new build every `UPDATE_CHECK_MS` = 5 min while the tab is visible, on returning to the tab and on `online`, besides the navigation check. **The worker is registered by hand** with `workbox-window` (`injectRegister: null` in `vite.config.ts`): the plugin's `virtual:pwa-register` reloads every tab on `controlling` and that listener cannot be switched off — `autoUpdate` reloading every screen on activation was the "the page reloads twice on its own" of 28.08.2026, under a half-filled form. Here each tab decides for itself: the tab that applied the build (`messageSkipWaiting`) reloads when the new worker takes over; every other tab the worker takes over is marked stale and reloads at its own safe moment; a page loaded before any worker existed reloads on `activated` (the worker has no `clientsClaim`, so it never takes such a page over). `vite:preloadError` (a lazy chunk the deploy removed) is prevented and reloaded at once, at most once per 10 s so a chunk missing on the server ends on the error screen, not in a loop. **There is no fallback banner since 31.10.2026 («Ю-7b», the owner: «оставить 60 секунд»):** the rule above is the only way a build gets in, so a dialog kept open holds it back until it is closed, and then the first quiet minute applies it. **The production stations' chunk (`StationApp-*.js`, the lazy chunk of `/station/:code`) must stay in the precache** (`workbox.globPatterns` in `vite.config.ts`): a wall PC has to repaint its station from the service worker after a Chromium restart while the backend is still booting. Never widen `globIgnores` to it, and never give it a `manualChunks` group — a manual chunk pulls in the shared modules it imports, and the entry then loaded the station code on every route (measured 11.09.2026). The station PC itself is in `docs/stations.md`. `/api/` is `NetworkOnly` with no cache: `NetworkFirst` kept payroll numbers readable in DevTools on the shared wall tablets and served week-old answers as live ones. **That rule does not cover a link, and `navigateFallbackDenylist: [/^\/api\//]` is what does.** The navigation fallback is registered ahead of every `runtimeCaching` route, so a top-level request wins there first, and a link opened with `target="_blank"` is a navigation: the QR sheet (`WorkplacesCard`), a table's sticker and the Excel exports all point at `/api` and were answered with the precached `index.html`, after which the app booted on a URL no route matches and painted its dark background - the black screen the owner met on the sheet until `Ctrl+Shift+R` bypassed the worker (19.09.2026). The denylist is matched against `pathname + search`, so it must stay anchored at `/api/`. Its second entry, `/^\/vault(?:\/|\?|$)/` («И-5a», 23.10.2026), keeps the password vault — another application on this origin behind the same nginx (`docs/backups.md`, «The password vault») — out of the fallback: without it a phone with this worker installed would be handed the ERP's `index.html` on every visit to `/vault/`. A device kept the old worker until it accepted the update banner, so that repair reached each screen on its own next update, not at the deploy; since «Ю-7» such a repair reaches every screen within minutes of the deploy, at its first safe moment. The foreman's offline shift reports wait in IndexedDB under `pending_shifts` (`features/foreman/offlineShiftQueue.ts`, `idb-keyval`) and are replayed by the book, every 30 s and on the `online` event («СК-43»; until 11.11.2026 by `useTabletCore.ts`, on a page nobody opened). UI state that must outlive a reload uses `usePersistentState`.

On the wall kiosk (retired 11.11.2026, «СК-9b») three steps were the exception and were sanitized back to `QR_SCAN` on load; `usePersistentState.test.ts` keeps that filter as its example. `PRINTING` and `RESULT` belong to a print job the reload killed — restored, they froze the wall tablet on a progress screen that would never finish, and the only way out was rebooting it. `KIOSK_LOCKED` is different: only the server knows whether the device still holds a kiosk cookie, and it says so on the next connection, so restoring the lock would park an already-unlocked tablet on the password screen with nothing able to move it off.

**The instructions knowledge base («З-11») is left out of the precache, on the three.js precedent.** `globIgnores` names `MarkdownRenderer-*.js` (react-markdown, remark-gfm and their parser, imported lazily by `InstructionBody`) and `InstructionsViewer-*.js` (the lazy `/instructions` route and the cabinet's tab), because the station screens install the precache and open an instruction rarely (the wall tablet and the TV, which never opened one, were retired on 11.11.2026). Both chunks are named after the module a dynamic import points at, so no `manualChunks` group is needed, and one would repeat the station-chunk mistake above.

**`/instructions` and `/instructions/:id` are ordinary signed-in routes**: any signed-in reader, not in `UNATTENDED_ROUTES`, so a 401 there goes through `SessionExpiredGate` like any other page. The cabinet embeds the same viewer as a tab (`EmbeddedInstructions`, lazily, in `MobileAuth/components/Dashboard.tsx`); the director's side is `features/control-panel/sections/InstructionsTab.tsx`, behind `manage_system`.

**`/hall` («О-5», 26.09.2026) redirects to `/personnel?mode=scheme` since «Я» (17.10.2026)** (`features/personnel/HallRedirect.tsx`): the hall is drawn in «Розподіл», in its «Схема» mode, and `HallPlan.tsx` and `HallInspector.tsx` are gone — the hall's inspector sections live in `PersonnelInspector` now, and a table on the scheme opens the one table card, `TableInspector` («Я-20»). «Схема залу» on «Виробництво» is a router `Link` to `/personnel?mode=scheme`: a plain click switches the panel to «Розподіл» in «Схема» in place (`PanelApp`'s `openScheme`, no page load), a middle or modified click opens the board's own route in a tab. The panel hands the link only to whoever has «Розподіл» among their sections; otherwise it is not drawn. The phone's «Стіл» tab still draws the hall read-only with the same canvas (`hall_for_phone`, `TakeTableTab`, `tableGroups` unchanged). The plan is SVG with pointer events, not dnd-kit: it is a camera over coordinates, and a kit that moves DOM boxes would have to be told the zoom at every step (`features/hall/HallCanvas.tsx`); the arithmetic — snap, codes, fit, stacking — is `features/hall/hallCodes.ts` with no React in it. What the page does is in `docs/stations.md`, «The hall plan».

**`/personnel` («И-6», 09.10.2026) is the hall's canvas with another document on it.** The page (`features/personnel/PersonnelBoard.tsx`) gates itself on the session's rank — below `SUPERVISOR_RANK` it says the server's own sentence and asks nothing. Since «И-6e» (16.10.2026) it is a section of the control panel, «Розподіл», right after «Люди» (`NavItem.minRank`): `<PersonnelBoard embedded onOpenCard>` drops the page's top bar and its link back, says the save line at the end of the tools, and fills what the panel's chrome leaves of the screen by layout (since «И-6i», see below); «Відкрити картку» there is a button that opens «Люди» on the person in place, and the tab's unmount flushes the autosave. The route `/personnel` stays, unchanged, for a link straight to the board; the profile no longer links it. It draws through `HallCanvas`, generic over `CanvasItem` since И-6b: `renderItem` draws a kind as HTML in a `<foreignObject>` under a transparent grab rectangle, so pan, pinch, drag and resize stay one piece of code; `label` and `idPrefix` keep two canvases' SVG ids apart; `onRemove` is Delete or Backspace while the plan has the focus. A frame is drawn under every card whatever its `z` (`hallCodes.drawingOrder`, `BACKGROUND_KINDS`): a frame brought forward would lay its grab area over the cards inside it. Words and cells are edited in the inspector beside the plan (under it on a phone), never on the canvas — a tap on a card is a selection and a drag a move on every device. **The board saves itself, the first canvas here that does:** `boardAutosave.ts` is a plain controller with no React in it — 1,5 s after the last change, at least 3 s between saves, one request on the wire and one queued; a 409 (`stale_version`) stops it until «Завантажити нову версію»; a hidden tab and leaving the page flush. While nothing waits, the screen shows the server's board, so another keeper's save arrives on the next 30-second poll. «У рамці: N» and each card's mark for today are computed on the client and never stored — `personnelCodes.frameCounts` counts the person cards whose centre lies inside, `attendanceLine` words `resolveAttendanceStatus` the way the roster does, with the roster's own «Показати чернетки»; the marks are read again once a minute. `?worker=<id>` on `/control-panel` opens that person in «Люди» once, read from `window.location` as the panel mounts — the panel's tests render it without a router.

**Days and table cards («И-6d», 16.10.2026).** A strip above the tools picks the plan on screen: «Типовий план», today (the board opens on it), the next seven days, a date field for farther; a dot marks a day with a plan of its own (`GET /personnel/days`). Each day is its own document, so `BoardScreen` is keyed by the day and mounted afresh — the autosave of the day being left flushes what waits for that day. A day without a document shows the default's items and says «Цей день іде за типовим планом — перша зміна збереже його окремо»; «Скинути день до типового» (the day's items become the default's, through the autosave) and «Зберегти як типовий» (a PUT of the day's items over the default's current version) both go through `useConfirm`, because the board keeps no history. A `workplace` card (`BoardItemView`) reads its table live from `GET /personnel/tables` (label, code, on or off), states its rule in a chip (`personnelCodes.ruleChip`: «Будь-хто» / «Лише: …» / «Закріплено: …») and is edited in the inspector («Хто може сісти: Будь-хто / Посади… / Люди…», the note — its hint «Видно на екрані столу та в телефоні» says who reads it, since the note is drawn on the wall screen as written; the «И-6» review of 18.10.2026). A person card let go on a table card snaps into its next slot and joins its `people` (`dropPerson`, up to three, the card grows to fit); dragged off, he leaves it — the rule is the card's data, and moving the table card never changes it. Since «Я-1» there is no «Взяти столи з плану залу»: the scheme lies under every plan and every table on it is a card (see «The scheme under the board» below). «Додати людину» counts «Розставлено N з M; без стола: K» and greys a planned person with his table's name. Today's marks are read only on today and on the default. The station and the phone draw the plan through `features/workplace/PlanLine`.

**The wheel only zooms, and «Розподіл» has nothing to scroll («И-6i», 24.10.2026).** `HallCanvas` listens for `wheel` natively on its `<svg>` (`addEventListener(..., { passive: false })` in an effect, removed on unmount, the camera read through refs): React attaches its `onWheel` prop as a passive listener, where `preventDefault()` is ignored, so every turn zoomed the plan and scrolled the page under it at once. The handler cancels the scroll and zooms about the cursor; a trackpad pinch (`ctrlKey` + wheel) and a two-finger swipe zoom by the same rule. Every caller gets it — the board in both modes, its print sheet, the phone's «Стіл». From `lg` up the section fills the panel by layout, not by a guessed `calc(100dvh - Nrem)`: `<AppShell fill>` (only while «Розподіл» is open) makes the shell the viewport's height and its content area a flex column, the section's `TabPanel` is `flex-1 min-h-0`, and the board's frame `flex-1` — toolbars that wrap shrink the plan, the page does not grow; the inspector scrolls inside itself. Below `lg` the plan and the inspector stack, so the page still scrolls there (the owner, 24.10.2026), but never under the wheel or a finger on the plan (`touch-none`). The view-as banner (`ViewAsBanner`), when shown, stands above the shell and adds its own height.

**The scheme under the board («Я-1», «Я-2», «Я-5a», 17.10.2026).** `GET /personnel/board` answers the plan with `scheme: {version, items}` (the `hall` document) and, on today's plan only, `live: {workplace_id: {full_name, since}}` from the open bindings. The board draws the scheme under its own items in the hall's unit (`HallCanvas`'s `under` layer: zones, feeders, racks, walls, doors, texts, untouchable), and `schemeCodes.overScheme` turns every hall `workplace` item into a card at the hall box: a stored card takes the box from the scheme (the server writes it too, `canvas_service._pin_cards`), a table nobody has touched gets a card that is not stored (`table-{id}` / `stub-{code}`) until a drop or an inspector edit gives it a rule — `toStored` drops a card on the scheme that names nobody, no post and no note. Such a card is picked but never dragged or resized (`HallCanvas`'s `locked`); «Прибрати» on it reads «Очистити стіл» and clears the rule. A person seated on a card on the scheme is centred on it (`slotFor` on a table smaller than a slot) and drawn on the table, not as a card of his own; a card smaller than 120 × 100 draws its code and one short line. A stored card whose table has left the scheme keeps its box and its people and is listed in «Поза схемою: N — …» under the tools. A table still on paper (`planned_code`) is a dashed card «ще немає в книзі залу» that accepts a person card; the plan's `workplace` payload then carries `planned_code` instead of `workplace_id`, and the scheme save that gives the stub its row, or a refill, re-keys it on the server in the typical plan and in every day (`canvas_service._rekey_plans`: versions bumped, the seat cache dropped); a board save never re-keys. The toolbar starts with «Люди | Схема» (remembered in `personnel_board_mode`; `?mode=scheme` and the panel's `initialMode` win on load). «Схема» needs `manage_production` (the rank is the board's own); without it the button is greyed out and «Схему залу змінює керівник зміни і вище» is said under the tools. «Схема» is the hall editor on the same canvas: the hall's items selectable, draggable, resizable; «Додати: Стіл · Зона · Приміщення · Стіна · Двері · Вікно · Фідер · Стелаж · Тунель · Стрічка · Верстат · Колона · Шафа · Інше · Напис» («Зона» on the screen, the kind stays `zone`); «Поставити» for the tables that are on and stand nowhere on the scheme; «Створити стіл» and «Вимкнути стіл» in the inspector; «Заповнити з книги залу» on an empty scheme, «Перезаповнити зі схеми заводу» on a non-empty one — behind a confirm, `POST /production/hall/seed {replace, version}` replaces the drawing whole, nothing merged; an explicit «Зберегти схему» (`PUT /production/hall` with the version; a 409 names who saved and «Оновити» reloads), «Скасувати зміни» behind a confirm, and leaving the mode with changes asks. The scheme being drawn lives above the day (`DayBoard`) and, since the review, in a module store (`schemeCodes.keepScheme` / `keptScheme`, with the hall version it was drawn over), so a change of day and a trip to another section of the panel both keep it; the board's own items are drawn over it at half opacity and take no pointer (`over` layer). A saved scheme is written into every cached day's board (`personnelKeys.boards()`). The inspector is one component with sections by mode: in «Схема» the zone (назва, літера, «Посади за замовчуванням» — the same post picker as a card's «Посади…»), the table (the row's state and sticker, or the stub's code, name, stage and «Створити стіл»), the furniture and the text. «Очистити план» (typical plan or a day, a confirm «Очистити {типовий план | план на DD.MM.YYYY}? Люди, примітки й правила столів зникнуть; схема залу лишиться.») saves `items: []` through the autosave.

**Since «Я-19» (26.11.2026) there is no table on paper.** «Стіл» in «Схема» asks the server for the table (`productionApi.createWorkplace({zone_item_id, x, y, version})`): the zone under the click must be on the saved scheme («Спершу збережіть схему з цією зоною…»), the answer carries the row, its box and the saved scheme, and the board rebases its draft on that version with the new box selected; a notice (a full zone, off the scheme) is said under the tools. `makeItem` no longer makes tables. «Створити стіл», «Створити всі заготовки», `paperTables` and `mintedLine` are gone; a stub drawn by a page older than this is named in the inspector as something to remove. The inspector's sticker is a button: on an off table it reads «Увімкнути й надрукувати наклейку», opens the tab inside the press, sends `POST /workplaces/{id}/switch-on-for-sticker`, then points the tab at the card (the card's GET changes nothing). Lists of tables sort with `features/hall/tableOrder.ts` (the scheme's order), never by `display_order`, which left the types.

**The floor plan («Я-3», 17.10.2026).** `HallCanvas` draws the hall as a floor plan, so «Схема», the board under it, the phone's «Стіл» tab and the print show one picture. New kinds: `room` (a floor fill inside four wall bands, picked only by its walls so a press on its floor still pans, points and adds), `window` (a line: the glass between two hairlines), `fixture` with `kind` tunnel, belt, machine, column, cabinet or other (chevrons along a tunnel, a dashed centre line on a belt, a corner mark on a machine, a solid column, a split cabinet). A wall and a room carry `material` (concrete, brick — a hatch, partition, glass) and `thickness` (thick 12 px, thin 6 px); a door carries `swing` (left / right of the line's start), drawn as a gap in the floor colour, the leaf and a quarter arc. A zone carries `color`, one of eight named tints (`hallCodes.ZONE_TINTS`: Бурштин, Блакить, Зелень, Пісок, Лаванда, Графіт, Корал, М'ята; tokens `--p-zone-*` with a dark and a light value), filled at 18 %, edged at full, its name and letter in the corner in small caps and «лише: …» under it when it names posts. A table is 2 × 1 cells (80 × 40, `TABLE_W` × `TABLE_H`; «Повернути стіл» swaps them) drawn by one HTML face, `TableFace`, for every screen: the code in tabular figures, a monitor mark when a station stands on it, one or two small lines (the seated surname with its photo dot, the rule, the state, the name) and «зараз: {прізвище}» from the open binding; off — a grey hatch and «вимкнено»; on paper — dashed, «ще немає в книзі залу»; reserved for the day — the zone's tint at full with `--p-on-zone` ink (contrast 6,2–11,2 : 1 across both themes). A feeder is a square with «Ф», a rack a hatch; a free person card is 2 × 1 too (photo dot, surname, post, mark). The grid is 40 px with every fifth line darker, and «1 клітинка = 0,5 м» sits in the bottom-left corner. The inspector gains «Матеріал», «Товщина», «Куди відчиняються», «Що це» and the eight «Колір» swatches. A press inside a zone or a room reports its point too (`onPoint`), so «Стіл» lands where the person pointed. Items drawn before «Я-3» read as the defaults (concrete, thick, left, graphite).

**Review fixes («Я», 17.10.2026).** A table switched off in `/hall` but standing on the scheme takes a plan: the board save refuses `BOARD_TABLE_OFF` only for a table off the scheme, and the Excel names it «{код} (вимкнено)». A day that runs on «Типовий план» (`from_default`) saves nothing by itself. Inside a zone that names posts the card's rule has four choices — «За зоною «…»: …», «Будь-хто (замість зони)», «Посади…», «Люди…» — and «Будь-хто» there is written as `open_to_all: true`, which `day_plan.rules_of` reads as no posts and no people over the zone's; the chip reads «Будь-хто (замість зони)». `settleTable` moves a person out of the table card he left whatever the geometry.

**The plan as a file («И-6f», 16.10.2026).** Two buttons end the tools. «Друкувати» calls `window.print()`; the board listens for `beforeprint` (so Ctrl+P takes the same road) and, synchronously through `flushSync`, portals `PrintSheet` into `body`: the day in a header line with «Розставлено N з M; без стола: K», a non-editable `HallCanvas` fitted to 277 × 150 mm (`PRINT_WIDTH` × `PRINT_HEIGHT` in CSS pixels), and a legend. Since «Я-6» (17.10.2026) «Друкувати» is a menu — «Вся схема» (one page fitted to everything) or «Кожна зона на окремій сторінці» (`schemeCodes.printPages`: a page per zone, fitted to it) — and every page's header reads «Розподіл персоналу — Четвер, 16.10.2026» (`printDayWords`) or «Типовий план», the zone's name on a zone page, the counts and «1 клітинка = 0,5 м»; the legend lists «Зони» (only those on the page, each with its tint) and «Позначки» (table on, off, on paper, reserved, feeder, rack, wall, door, window). The print's colours are the light tokens under `@media print` in `index.css`. `PRINT_CSS`, a `<style>` rendered with the board, sets `@page` to A4 landscape, takes every other child of `body` out of the layout (one page, the panel's chrome and any dialog gone) and redefines the `--p-*` tokens black on white on the sheet; `afterprint` removes it. The owner saves the PDF from the browser's dialog — there is no server-side PDF. «Завантажити Excel» flushes the autosave and opens `personnelApi.exportUrl(day)` in a new tab: the session cookie travels and the server names the file `План_YYYY-MM-DD.xlsx` («План_типовий.xlsx» for the default).

**«Потік» reads the racks by age and finds a pack («П-2», 26.09.2026).** `StageWipCard` names the three rack columns by what they wait for (`rackWords.ts`) and makes each count a button into `RackSheet` (one `Modal`, bottom sheet on a phone, the list and a pack's history in the same sheet with «До стелажа» — never a dialog on a dialog). `FindUnitCard` sits above the board's own loading and error states, so a pack can be looked up while the board fails; text becomes a serial only through `readSerial` (`features/workplace/scannedCode.ts`). `UnitTimeline` is the one drawing of a pack's history, used by both. Ages are words, not durations (`rackAge.ts`: «менше години», «5 год», «3 дн»).

**The cabinet's «Стіл» is always a tab («П-10», 26.09.2026).** `MobileAuth/components/Dashboard.tsx` draws it second in the strip for everybody; with a binding it renders `TableTab`, without one `TakeTableTab`. The camera is `features/workplace/QrScanner.tsx`, a lazy chunk that ends in `ChunkUnavailable`, and `jsqr` behind it is a second lazy chunk loaded only where `BarcodeDetector` is missing (`qrDecode.ts`) — main thread, no worker, no WASM, so the CSP is untouched. The plan door is «О-5»'s `HallCanvas` with `editable=false`; two-finger zoom lives in the canvas itself, its arithmetic `pinchView` in `hallCodes.ts`. Every door, and the sticker page, takes a table through `features/workplace/useTakeTable.ts`: the re-read before the dialog, the dialog naming the occupant, the re-read before `displace` with the shown person's id. Scanned or typed text becomes a code only through `readTableCode` (`scannedCode.ts`), and nothing navigates to a scanned URL. The list's grouping and order are `tableGroups.ts`, with no React in it. What the tab does on the floor is in `docs/stations.md`, «Taking a table from the cabinet».

**A lazy import that failed is never retried, so the fallback is a reload (`ChunkUnavailable`).** A phone or a station that has lost its server cannot fetch a chunk that is not precached, and React.lazy caches that failure for the life of the page: opening the same thing again renders the same fallback, never a second import. So each of these imports ends in `.catch()` with a fallback, and the fallback's one button reloads the page (`features/instructions/ChunkUnavailable.tsx`: «Немає зв'язку із сервером. Перевірте мережу та спробуйте ще раз.», «Спробувати ще раз»). The route renders it inside the page's own frame (`InstructionsPageUnavailable`), the cabinet in place of the tab, the media viewer in place of the three.js model, and `InstructionBody` below the text shown unformatted, except in the editor's preview, where a reload would throw away the text being typed. `ChunkUnavailable` is its own small module, imported statically by all four, so it always lands in precached code.

**The station reads an instruction on a surface of its own.** `MarkdownRenderer` takes `surface`: `page` (the viewer and the cabinet, where a link opens in a new tab), `station` (a link is plain words, because a new window would open full-screen over the kiosk with no keyboard to close it) or `editor` (the admin's preview, which names a picture from another site and its repair). A picture whose address is not this server's is never drawn, since the CSP's `img-src` allows only `'self'` and it would be a silently broken picture; the reading surfaces show its `alt` text instead.

**The station never imports `features/instructions/InstructionsViewer`.** Its drawer (`features/stations/StationInstructions.tsx`) imports `InstructionRows` and `InstructionDetail`, which land in the station's precached code. A station that imported an ignored chunk statically would need the network to repaint after a Chromium restart, the one thing the station chunk's precache exists to avoid. Only the markdown renderer and the 3D viewer are fetched when first opened there, and each falls back to words.

## «Телефон і явка після Р-27, прохід 2» (07.11.2026)

**The phone cabinet is four screens under a glass dock.** `MobileAuth/components/Dashboard.tsx` draws «Сьогодні · Друк · Табель · Профіль» in `CabinetDock` — the `Tabs` semantics (`tab-{id}` controlling `panel-{id}`, arrows, Home, End) styled as the approved dock. The dock is glass because the screen scrolls under it; nothing else on the phone is. «Сьогодні» carries the person, «Мій бейдж» and three cards — `TodayCard`, `TableCard`, `PayCard` — and each card opens its full page as a `SubScreen` (a fullscreen `Modal` with «Назад»), so a card is a door, never a copy of the page. The day picker lives on «Табель» (the first screen is always today), the label counters on «Друк», the account on «Профіль». `?from=table` opens the table page once and leaves the address. Words the cards share live in `cabinetWords.ts`, the task participles in `lib/doneWords.ts` — impersonal («зварено»), because nothing in the data says whether a name is a man's or a woman's.

**The badge is the whole white screen.** `MyBadge` paints `bg-scan-ground` edge to edge with the `--p-badge-*` tokens, the symbol at `min(100vw − 32px, 60dvh)`, and three lines: «Покажіть сканеру на столі», «Код живе 90 секунд і оновлюється сам.», «Сканер не читає — додайте яскравості екрана.»

**«Явка» is one full-width list.** The 240px rail is gone. Over the list, at every width, one row of chips (`role="group"`, «Фільтр»): «Усі N», a chip per trade on the roster («Зварка», «Пайка», «Збірка» — `trade_group` first, management under none), «Без відмітки N», and «Всі фільтри» last with the count of what is holding people back. The trade and «Без відмітки» chips are the screen's own; the presence switches (`role="switch"`, the account's, «К-N11») and the post groups live only in the sheet. The summary line is «N з M відмічені · K без відмітки · J відсутні · посада → прізвище»; «Показано N з M» joins it only while something narrows the list, and names every narrowing. The minutes are a second 48 px box beside the hours — a native select drawn as the box, the set still 00/15/30/45. The selection bar is portalled to `body`: the tab enters with `animate-fade-in`, whose kept `transform` would make it the containing block of anything `fixed`. Rows are grouped by post as runs of the roster's own order (invariant 28 — grouping never re-sorts). Under each name, from `GET /foreman/shift/current/day` (`useShiftDayQuery`, a minute): the table or the post with who marked and when, «сьогодні зварено N шт», and «за темпом норма о HH:MM · з поправкою на вечір ≈ HH:MM» (warning colour past 17:00). A line with nothing to say is not drawn — no «0 шт» under the director. The state chip *is* the presence switch («Присутність: {ПІБ}»), and every chip and hours field sits on one right edge.

**Several people at once, and the truth about each.** Ticked rows raise `SelectionBar`; «Змінити явку N людей» opens `BatchPopup` (six states; hours only for «Присутні»). `applyToMany` in `useForemanDashboard` writes each person through the single-mark mutation, drawn optimistically, skips a mark the director settled, and resolves once every write has an answer: an `ApiError` comes back in the server's words and the popup stays open (invariant 29); a network failure is no refusal, and the popup closes. With the device offline the writes wait in the open page, as a single mark does: a reload loses them, and they go out by themselves when the link is back. A handed-in shift is refused before anything is drawn. The shift strip above is a card — «Зміна», the state chip, «пт 06.11 · N людей» — and «Відкликати» stays in it, away from the sticky «Зберегти зміну».

<!-- «Р-27», pass 3a: the one panel. -->
## Одна «Панель» (Р-27, прохід 3)

The owner, 06.11.2026 (P-79): the control panel, the foreman's panel and the HR page are one application with sections by rights. `features/panel/` at `/panel/*`.

**The registry** is `features/panel/sections.ts`: ten sections and 43 tabs (42 since «Р-27d» 3d-3 and 3d-2, 13.11.2026, P-105b; «Відвантаження» since «ЗВ-10», 14.12.2026) — the key table below. **Two levels (R1):** the sidebar, and ONE row of tabs under the section's title; a screen that drew its own inner row lost it — the active tab is passed down as a prop (`MainTab view`, `ProductionSection tab`, `PrintPanel tab`, `BatteriesTab section`, `WarehouseTab section`, `QualityTab part`, `SystemTab part`, `PeopleTab only`, `HRDashboardBody only`, `ForemanDashboard tab`), and its panels go `nested` so the tab row above names them. **A section this session opens with one tab draws no row, and its title is that tab's name (R6):** the partner from Dnipro read «Замовлення», not «Виробництво», until «ЗВ-10» gave him the second tab, «Відвантаження». A tab is a list of **parts**: each names its `source` — one of the 21 items of the eight-section panel (the seventeen ids of `NAV`, which stays the literal in `control-panel/nav.ts`: `Backend/tests/test_panel_sections_edit.py` parses it against `PANEL_SECTIONS`, plus `shift`, the foreman's panel; `staff`, the HR page's body; `security`, the access cards) — the extra rights the part needs, and an alternative it yields to (`unless`). A source opens exactly as its item did: its right, the bundle's narrowed list (bundles still list the old ids; `shift` is on no list, `staff` answers to `people`, `security` to `system`), its rank, and — for every former control-panel item — the door, `access_control_panel`. A tab opens when one of its parts does, and draws only the open parts, one under another (R1's «a block lower on the same screen»): «Явка» is the day's roster, the HR calendar and, below, «Прохідна»; «Пристрої» is the devices and «Пароль планшетів»; «Принтери» the printers and the print matrix. `sectionsFor` names what the door would open — a section that opens whole by its name, any other tab as «Section › Tab»; `sectionLabel(id)` names where an old item lives now («Люди › Список»).

**R8, the parity test** (`sections.parity.test.ts`) froze, before anything moved, every screen each shape opened — programmer, director, shift lead, HR, group leader, senior, worker, the empty order-manager post, plus a foreman with the door and a storekeeper — section + item + inner tab, by component, computed from `nav.ts`'s own rule and the inner rows' own conditions; after the move each shape opens exactly the same screens and nothing else. The trap it holds: «Друк» is `print_labels` AND (`access_control_panel` OR `submit_reports`) — 129 workers hold `print_labels`, and a worker opens nothing. A tab that left «Зміна» keeps the foreman's rule: a senior or a group leader without the door now finds «Друк», «Склад › Рухи» (his own «Взяв / Повернув / Мої рухи») and, with `manage_production`, «Виробництво › Столи» as sections of their own — the same screens his page carried as tabs.

| Section | Key | Tabs: key — label — what it mounts |
|---|---|---|
| «Огляд» | `overview` | `today` «Сьогодні» — `MainTab view="today"`; `hall` «Зал» — `MainTab view="hall"` |
| «Зміна» | `shift` | `hours` «Люди і години» — `ForemanDashboard tab="ATTENDANCE"`; `output` «Виробіток» — `ForemanDashboard tab="WORK_LOGS"`; `defects` «Брак» — `ForemanDashboard tab="DEFECTS"` (`DefectsTab`, 3d-2); `day` «День» — `MainTab view="export"`, for whoever closes the day (the rule of «Вивантаження й табель», `main`) |
| «Люди» | `people` | `list` «Список» — `PeopleRoster`, one list with the chips «Працюють · Стажери · Архів · Можливі дублі · До заповнення» and the sheet «Новий працівник» (3d-1); `attendance` «Явка» — `MainTab view="roster"` (by `main`) + HR calendar + `DoorTab`; `board` «Розподіл» — `PersonnelBoard`; `trainees` «Стажування»; `payments` «Оплати»; `posts` «Посади» — `SpecializationsPanel`, once |
| «Виробництво» | `production` | `flow` «Потік»; `output` «Виробіток»; `orders` «Замовлення»; `shipments` «Відвантаження» - `ShipmentsTab`, the source `orders` («ЗВ-10»); `reconcile` «Звірка»; `charts` «Графіки» — `PhaseDynamics` + the production charts; `tables` «Столи» |
| «Друк» | `print` | `workers` «Працівники»; `trainees` «Стажери»; `batteries` «Батареї»; `boxes` «Коробки» — `PrintPanel tab`, one copy for the panel and the foreman |
| «Каталог» | `catalog` | `batteries` «Батареї»; `cells` «Елементи»; `colors` «Кольори»; `instructions` «Інструкції»; `parts` «Назви деталей» (out of «Система»); `import` «Імпорт» |
| «Якість» | `quality` | `figures` «Показники»; `settings` «Налаштування» |
| «Склад» | `warehouse` | `stock` «Залишки»; `moves` «Рухи» (+ the foreman's own); `places` «Склади»; `auto` «Авто-списання» |
| «Система» | `system` | `state` «Стан»; `workday` «Робочий день»; `devices` «Пристрої»; `printers` «Принтери» (+ the print matrix); `sound` «Звук»; `changes` «Нововведення» |
| «Безпека» | `security` | `access` «Доступи й ключі»; `journal` «Журнал» (`AuditTab`; its four groups «Усі · Люди · Явка · Виробництво» are filter chips of one list since 3d-4) |

**«Зміна» after 3d-2** (13.11.2026). The foreman's book is drawn only inside the panel, one tab at a time: «Люди і години», «Виробіток», «Брак» — the shift's status bar, the new-phone requests and «Зберегти зміну» stand over all three — and «День» for whoever closes the day. P-105b fork 4 ★: «Друк», «Штат», «Столи» and «Склад» are not tabs of «Зміна»; the same people find them in «Друк», «Люди › Список», «Виробництво › Столи» and «Склад › Рухи» (the parity test holds it). **«Брак»** (`TabletApp/components/tabs/DefectsTab.tsx`) is the defect form that sat inside «Виробіток»'s history modal, moved out: a phase switch, the phase's output rows (worker × battery × process, ordered «посада → прізвище → id») to write against, the amount and the optional reason and stage, and «Брак сьогодні» — every defect of the day by person, deleted without a question with the way back (`worklogs/useWorkLogRemoval.ts`, shared with «Виробіток»). The write is the one the modal made (`addWorkLog` with `isDefect`), the field is emptied only on success, and a phase with no output says so and offers «Відкрити «Виробіток»». The history modal still lists defect rows and deletes them; it no longer writes one. **«День»**: «Статуси бригадирів», then «Зведення та вивантаження» with «Закриття дня» and «Фінальне зведення» under its header — draft → closed → exported, one block under another. The counters and «Персонал та явка» moved on 13.11.2026 to «Люди › Явка», its first part (`roster`, source `main`, `MainTab view="roster"`) above the HR calendar and the door, so whoever saw them on «День» sees them there and HR and the group leader see their «Явка» unchanged; «Табель» of «Люди сьогодні» leads there. Every act is the one «Вивантаження й табель» had, against the same endpoints; the jump from a counter to the roster is instant, never animated.

Inner rows after 3d-3: «Список»'s «Штат · Новий працівник · Архів» went with 3d-1; «Журнал»'s went in 3d-4 — the four groups are chips over one list.

**«Система» and «Безпека» after 3d-4.** «Система» is «Стан» (load, backup, retention) · «Робочий день» (the merge rules, the shift's start, the breaks) · «Пристрої» (the devices, then «Пароль планшетів») · «Принтери» (the printers with «Принтери столів», then the print matrix) · «Звук» · «Нововведення». **«Додати ПК» and the card for a «Принтер без картки» live on «Принтери» alone (R3)** — both are `MANAGE_PRINTERS` acts on the server (`devices.py`'s `create_pc`, the printer card routes), so «Пристрої» carries no form of its own: its header and the bare printer's row offer «Відкрити «Принтери»», drawn only for a session that opens «Принтери» (`PanelItemContext.opens`), since without it the server refuses both acts anyway. «Нововведення» keeps its item's rule — rank 6 (`FULL_AUTHORITY_RANK`) behind the door: the director and the programmer see it, the shift lead (rank 5) does not. «Безпека» is «Доступи й ключі» · «Журнал»; «Прохідна» is in «Люди › Явка». `sections.system.test.ts` holds which tab and which part each right opens.

**The address is the state.** `/panel/<section>/<tab>`; `resolvePanelPlace` (`panelLanding.ts`) reads it: `/panel` → the landing's first tab, `/panel/<section>` → its first open tab, an address of the eight-section panel → where its item lives now (`LEGACY_ADDRESSES` → `SOURCE_HOME`), anything unknown or shut → the landing. **A redirect never takes the shell down** («Р-27e», 11.11.2026): `PanelApp` draws the place a redirect leads to, inside the shell, and puts `<Navigate replace>` beside it. It used to return `<Navigate>` instead of the shell, and the sidebar linked the bare `/panel/<section>` — so every section click unmounted the sidebar, the bar and the item for a commit and mounted them again: the black flash and «page refresh» the owner saw, 10 of 10 switches and 3 of 3 clicks on the open section in `e2e/panel-nav.spec.ts` before the fix, 0 after. Now each sidebar and phone-strip entry links its first open tab's whole address (`tabPath`), and a plain click on the section or the item already open does nothing — no navigation, no history entry, nothing drawn anew. The content area has its own `Suspense` (`data-testid="panel-content-loading"`), keyed by the item, so a screen that suspends (the lazy person page, a chunk without a nearer boundary) shows a skeleton there and never reaches `App.tsx`'s route fallback. The landing: a finger (`pointer: coarse`) → «Зміна» if it opens, a mouse → «Огляд» if it opens, else the first section. `director_active_tab` is deleted on load and never read. `?worker=<id>` opens «Люди» on that person, `?mode=scheme` opens «Розподіл» in «Схема», once.

**The door.** When no item opens the panel says so in words — «Панель відкрито, але жоден розділ вам не доступний» and which rights open what — and offers «До кабінету». Never a blank screen, never `?? 'main'`.

**The shell.** A desktop with a mouse: the 224 px sidebar (S8a). A finger up to 1280 px, or any screen 768–1023 px: the 96 px rail, icon over label, 68 px targets — the `rail:` variant in `index.css`. Below 768: `TopBar` (the title, who is signed in, «Меню») and **the dock** (`PanelDock`, 3d-5, P-105b fork 5 ★): the bottom of the phone is always SECTIONS — the first four this person opens, then «Ще», a sheet with the rest in the picture's three groups («Друк» · «Каталог, Якість, Склад» · «Система, Безпека»); a person with four or fewer has no «Ще» (the senior has four: «Зміна», «Виробництво», «Друк», «Склад»). The open section's tabs are the one `Tabs variant="line"` strip under the title, scrolling sideways with `scrollHint`, never wrapping. The old top strip of sections and the dock of «Зміна»'s tabs are gone: one place, one meaning. The dock and the sheet are glass (`glass`, the only two places besides the desktop bar); the sheet is `Modal placement="dock"` — Escape, focus trap, inert page — standing on the dock and leaving it in view with «Ще» lit. **One height, `--panel-dock-h` (68 px) plus `env(safe-area-inset-bottom)`**, read in four places: the dock, the content's bottom room, the sheet's floor, and `ForemanDashboard` embedded (`--dock-h: var(--panel-dock-h)`), so the shift's save bar and «Явка»'s selection bar stand on the dock instead of under it. The bar above every section: «Прометея · цех батарей · weekday, date · HH:MM» from the device clock (`panelDate.ts`), the viewer's name and post, «Вийти» — one line at 1280 and 1440, nothing in it cut. Search (Ctrl+K) heads the sidebar, the connection line sits at its foot (the rail's too); the phone's bar keeps both. The rail draws the connection line too since 3d-5 (`ConnectionBadge rail`: under the `rail:` variant the dot stands over the words, which may wrap in 96 px); before, a wall tablet never said its link was down. The connection line speaks only when something is wrong — «Немає зв'язку» or «Оновлено HH:MM»; live data draws nothing («Р-27e», the owner 11.11.2026: no «Наживо»). The flame beside «Прометея» is the S8 mark (`PanelMark.tsx`, the `flame` token). A section with more than one open tab draws them as a row of `Tabs variant="line"`.

**Redirects, for one release** (row «Р-27c» deletes them). `/panel/<old section>/<old item>` → the tab its item lives in now (`/panel/overview/audit` → `/panel/security/journal`, `/panel/people/staff` → `/panel/people/list`, `/panel/production/batteries?model=` → `/panel/catalog/batteries?model=`), and to the landing when that tab is shut; the query travels along every redirect. `/control-panel/<item>` → the same place (`?worker=` → «Люди › Список», `?mode=scheme` → «Розподіл»); `/director` → `/panel`; `/hr-dashboard` → `/panel/people/list`; `/foreman-dashboard` stays the management sign-in (D-2) and sends a session that is in on to `/panel/shift/hours`, the query along. The four addresses both maps know — `people/payments`, `production/orders`, `system/printers`, `system/devices` — mean the same place in both. The bot's link to «Налаштування моделі» (`services/model_worker.TUNING_PATH`) says the new address, `/panel/catalog/batteries?model=`; a message already sent rides the redirect.

**What row «Р-27c» removes:** every redirect above once nobody's bookmark holds them, `ForemanDashboardDirect`'s book, and `HRDashboardDirect.tsx`'s old name.

## Рух — motion in the panel («Р-27i», P-126)

The owner, 14.11.2026: switching tabs «все не красиво». Designed in P-126, every scene of the page «Рух у панелі» marked 16.11.2026 (m1 А «З напрямком», m7 «Помітно»). Built in three passes: i-1 (the content entry, the three marks, the shaped skeleton, prefetch), i-2 (layers), i-3 (data and the press). **Four sentences, and nothing moves that they do not cover:**

1. A screen comes from where you pressed: a tab to the right brings its screen from the right, a section lower in the rail brings its screen from below.
2. A mark travels, it never jumps: the tab underline, the rail, the dock.
3. A layer comes from its edge or its button and leaves faster than it came (i-2).
4. A figure that changed shows that it changed; a figure that did not change does not move (i-3).

**Tokens** (`index.css`). `--dur-1` 120 ms, `--dur-2` 200 ms, `--dur-3` 320 ms and `--ease-swift` stay; new are `--ease-exit` (`cubic-bezier(0.4, 0, 1, 1)`, a layer leaving), `--shift-1` 8 px (a row, a layer), `--shift-2` 16 px (a screen) and `--dur-enter` 220 ms (a screen's entry). The strength «Помітно» is those values; «Стримано» or «Виразно» would be one edit of `--shift-2` and `--dur-enter`. Nothing that moves runs longer than 320 ms; the 600 ms `row-flash` is a colour that decays, not a travel.

**The guards.** `transform` and `opacity` only — no blur, no shadow, no layout property animated. No animation library and no View Transitions (the snapshot freezes input for its length, which a foreman's tablet feels). Nothing on scroll, scrolling stays native — the `Tabs` chevrons jump a row's width too —, nothing loops (the panel's skeleton does not pulse), no hover lift. A first paint never starts transparent and never enters. A refetch never replays an entry: the entry is a class on an element keyed by the tab, and an animation plays on mount only. Two screens are never mounted together — the old one leaves at once, the new one enters.

**Reduced motion: an entry is not played.** A duration collapsed to 0.01 ms still paints the first keyframe — one frame of the screen 16 px off at 0.35 — so the global collapse in `index.css` is only the net under what this batch does not touch. `usePrefersReducedMotion()` (`hooks/`) gates every entry: under it the entry class is never set, and the marks carry no `mark-travel` (and `transition: none` in the stylesheet besides), so they jump to the new place in the same frame.

**The content entry (m1).** `PanelApp` keeps the last address it drew (`motion.drawn`) and computes the direction against the new one with `panelMotion.entryDirection`: within a section, the tab's index in `sections.ts` — right or left; another section, the section's index — down or up; a first paint, the same tab, a person's card or the door — none. The keyed `TabPanel` gets `panel-enter-<dir>`: from `opacity: 0.35` and 16 px off, 220 ms, `--ease-swift`, fill mode `backwards` — nothing is held after the end, because a held `transform` would become the containing block of the screen's `fixed` bars (the foreman's save bar). During those 220 ms such a bar rides with the panel; that is the one visible cost. The title and the tab row are outside the keyed element and never move: the section's boundary is keyed by the section, the tab's own boundary by the tab.

**The three marks (m1, m3).** One shared mark per strip, placed by `transform` from a measured box: the `line` underline of `Tabs` (`translateX` plus `scaleX` from a 1 px base, `transform-origin: left`, so position and width both run on the compositor — the segmented thumb's width snaps, this one must not), the rail's `PanelNav` mark and the dock's `PanelDock` mark (`useTravellingMark`, one `ResizeObserver` per strip). Each tab keeps its `border-b-2` as a transparent spacer, so the row's height holds, and draws its own coloured border only until the first measure. The first placement has no transition: `mark-travel` (200 ms) is added only after the first switch since mount.

**Loading (m2).** No skeleton under 180 ms of waiting; once shown it stays at least 320 ms — `useDelayedFlag(active, 180, 320)` for a data wait (`PanelWait`), and for a lazy chunk `PanelSuspense`, whose fallback holds the boundary until those 320 ms are spent (`SkeletonHold`). The skeleton is the screen's own shape — `table`, `cards` or `form`, the registry's `skeleton` field on every tab — so the height holds; under 180 ms it holds the box and paints nothing. The panel's shapes are static; the shared `Skeleton`'s pulse outside the panel is untouched.

**Prefetch (m2).** `pointerenter`, `focus` and `touchstart` on a tab, a rail item or a dock item call `usePanelPrefetch` (`panelPrefetch.ts`): «Розподіл»'s chunk (`loadPersonnelBoard` — the very promise its `lazy()` waits on) and the main read of the tabs whose read has one fixed shape, built once in `features/panel/queries/` (one module per API) and spread by the screen itself, so the prefetch fills the very cache entry the screen reads. `prefetchQuery` asks only past the client's 30 s `staleTime`; a part of a tab this session does not open asks nothing; tabs drawn from the director's read, or read by a date the screen picks, are not prefetched.

**The same list under another filter (m2).** «Замовлення» (the closed lists), «Відвантаження», «Журнал» (the group chips and the period) and «Рухи» keep the previous rows (`placeholderData: keepPreviousData`) and dim them to 0.6 (`is-stale`, `aria-busy`) while the new ones load — never an empty table between two filters.

**Layers (m4, pass i-2).** Sentence 3, everywhere a layer is drawn — not only in the panel, since `Modal` and `Toast` are app-wide. Every layer keeps the short travel `--shift-1` at every strength. The classes live in `index.css` beside the tokens `--dur-leave` 140 ms and `--dur-leave-toast` 160 ms; an entry is `backwards` (nothing stays transformed once it landed), an exit `forwards` on `--ease-exit`.

| Layer | In | Out |
|---|---|---|
| `Modal` backdrop | opacity, 200 ms (`backdrop-in`) | with its dialog (`backdrop-out` 140 ms, the drawer's 200 ms) |
| `Modal` dialog — centre, bottom, dock, full screen | from 0.98 and 8 px below, opacity 0, 200 ms (`dialog-in`) | 140 ms (`dialog-out`) |
| The drawer (`placement="side"`) | 32 px from the right, 320 ms (`animate-drawer-in`, S8c) | by the same edge, 200 ms (`drawer-out`) |
| A menu (`role="menu"`: the panel header's, the phone top bar's, «Друкувати» of «Розподіл») | from its button, 120 ms (`menu-in`, `origin-top-right` / `origin-top-left`) | at once — the next press is already elsewhere |
| `Toast` | 8 px from below, 200 ms (`toast-in`) | 160 ms (`toast-out`); the ones that stay move into the gap (FLIP, `transform` over `--dur-2`) |
| The theme | colours, background, border, fill and stroke cross-fade over `--dur-2` (`html.theme-transition`, set by `applyTheme` for the switch alone) | — |

**The closing state — closing is closed.** When `isOpen` turns false a `Modal` stays drawn for its exit, `inert`, `aria-hidden` and without the pointer, and is unmounted after `LAYER_EXIT_MS` (`components/ui/layerMotion.ts` — the same numbers as the stylesheet, `layerMotion.test.tsx` reads `index.css` to hold them equal). Everything else is handed back at once, because the dialog's effect is keyed on `isOpen` and its cleanup runs before the exit begins: it leaves `dialogStack`, the page loses `inert` and gets its scroll back, focus returns to the opener, the dialog beneath answers Escape and the self-update stops waiting. A closing dialog shows the content of its last open render (`HeldContent`, a `memo` that skips while held), so a caller that closes by clearing what it shows — `isOpen={rack !== null}` — never draws an empty card for 140 ms. Opening it again while it leaves brings it back live. A dialog the parent unmounts outright (`{x && <Modal isOpen …/>}`) has no exit; the person drawer is kept mounted closed by `ProfileDrawerProvider` until `Modal`'s `onExited`. A dismissed `Toast` is marked `closing` the same way — hidden from the reader and the pointer, not counted against the five — and removed after 160 ms.

**Reduced motion, for layers.** No class at all: neither an entry's from-state nor a closing frame is ever painted — a closed dialog or notification is gone in the same frame, the stack does not travel, `applyTheme` sets no `theme-transition`. The old `animate-fade-in-up` (20 px, 350 ms) is no longer used by `Modal` or `Toast`.

**Data (m5, pass i-3) — sentence 4.** A figure that changed shows that it changed; one that did not change does not move. Every class below is set by its component only after a change on screen — never on a first paint, never by a refetch that brought the same thing — and is gone once it has run.

| What | How | Where |
|---|---|---|
| A large figure | `RollingFigure` (`components/ui/`): each digit that changed rolls in its own clipped column (`clip-path: inset(0)`, so the baseline holds), 320 ms on `--ease-swift`, the new digit from below when the figure grew, from above when it fell; separators stand. The value is the new one from the first frame — it never counts up (the old `useCountUp`, 600 ms and from 0 after a «…», is removed). Settled it is the bare text; while it rolls the reader hears the figure once (`sr-only`) and the columns are `aria-hidden`. Not in a hidden tab. | «Огляд»: the four stages (`OutputCards`), «Брак сьогодні» (`DefectCard`), «Люди сьогодні» (`PeopleTodayCard`); every `StatCard` |
| A new live row | `useEnteringRows(keys)` (`hooks/`) names the keys that arrived while the list is open — compared during render, so the class is on the row's first frame; `null` while the list is read, so its first read is a load. `row-enter`: from 0.35 and `--shift-1` above, 200 ms, together with the existing `row-flash`; dropped after 700 ms so a later change flashes the row again through `data-flash`. | «Зміни бригадирів», «Замовлення в роботі», «Статуси бригадирів» |
| A status chip | `ChipSwap` (`components/ui/`): keyed by what the chip says; the new one fades in over the old fading out in one grid cell, 120 ms (`chip-in` / `chip-out`), the old one `aria-hidden` and gone after 120 ms. | «Зміни бригадирів», «Статуси бригадирів» |
| A meter or a progress bar | `meter-fill`: a full-width fill scaled by `scaleX` from the left, `transition: transform` 320 ms — a transition, so the first paint stands at its value and never grows from 0. The fill is square at its moving end (a scaled radius squashes); the track rounds the left. | `Meter`, `OrderProgress`, `ModelQueue`, the bars of «Замовлення в роботі» |
| `Collapsible` | opened by its header: `collapsible-opening` unfolds the body's one grid row from `0fr`, 200 ms, clipped only while it runs. A section remembered open stands open; folding is at once (the body leaves the tree, as it always did). | every fold |

The per-row entrance stagger (`.stagger-item`) is gone from «Статуси бригадирів» and the roster: it replayed on every switch (the screen enters as a whole now), which P-126 rules out. The screens' own `animate-fade-in` (20 px from opacity 0, 500 ms, a kept transform) is gone from «Огляд», «Кадри», «Принтери», «Склад», «Моделі», «Люди і години» and «Виробіток» for the same reason: it played a second, slower entry from transparent under the panel's.

**The press (m6).** Every touch target — `button`, `a[href]`, `summary` and the `button`/`tab`/`link`/`menuitem`/`option`/`switch`/`checkbox`/`radio` roles, unless disabled — goes to `scale: 0.98` in 120 ms while a finger is down: one unlayered rule in `index.css` under `(pointer: coarse) and (prefers-reduced-motion: no-preference)`. The `scale` property, so a target's own translate stays; unlayered, so it wins over a utility's `transition` while pressed (a target whose transition lacks `scale` comes back in one frame — 1 px at each edge). Under a mouse a hover changes colour and nothing else: `Button` lost its `active:scale-[0.98]`, and `Card interactive`, `StatCard` and the roster's cards lost their 1 px lift and shadow. Focus rings stay instant.

**Stations and kiosks (m8).** A station's screen (`html.kiosk`, `kioskViewport.ts`) keeps the press, the scan flash, the batch fill and the figure's tick and nothing else. `useMotionAllowed()` (`hooks/`) is false under reduced motion **and** on a kiosk (it watches the class), and every entry, exit and travel reads it: `Modal` and `Toast` open and close in the same frame there, menus open without `menu-in`, the `Tabs` underline jumps, the theme does not cross-fade (`motionAllowedNow()` in `applyTheme`), and nothing rolls, enters or fades. Under it, `index.css` stops every shared entry class (`html.kiosk :is(…) { animation: none }`) and the marks' and meters' transitions; exits are not in that net, since a closing layer must be removed by its component, never left standing for its exit's length.

**The one exception to m8 («Р-27z-5», the owner 19.12.2026).** The windows that change who holds the table move on a station too: «QR входу» and «Увійти паролем» (`Modal` with `stationMotion`) and the desk's pane «Змінити людину» (`panel-enter-right`), with the same classes and tokens as the panel's. `stationMotion` makes the dialog read `usePrefersReducedMotion()` instead of `useMotionAllowed()` and puts `data-station-motion` on the backdrop and the panel; the kiosk's net in `index.css` lets through only what carries that mark. Reduced motion still means no motion, and every other dialog on a station still opens in one frame. `kioskMotion.test.tsx` holds both halves.

## Картка людини — одна (Р-27, прохід 3)

**One person, one card, three frames.** `features/people/PersonProfile.tsx` is the only card: `drawer` (a tap on a name in «Явка»), `page` (`/panel/people/<id>`, the card beside today's dossier from 1024 px, over it below) and `self` (the phone's «Профіль»). All three read one route — `GET /api/v1/people/{id}/profile`, or `/people/me/profile` for yourself — and the server fills only the keys the viewer may read: a key that arrives `null` draws no section, so a foreman's card has no «Ставки» and nobody reads a dash as «0 ₴». Nothing is computed on the client but the wording; money is a JSON number (invariant 5), the photograph is `workerPhotoUrl(id, size, photo_version)`.

**Who may open whose card** is the server's (`services/person_profile.py`, `docs/auth.md` «Whose card a viewer may open»): yourself always; anybody else only with `submit_reports`, and then when the person is on your roster (`get_allowed_workers`) or off the floor for a reason whose list you already read — archived with `archive_workers`, hidden with `view_all_logs` at supervisor rank, a first day ahead or an outside partner with `view_all_logs` («Р-27k»). Such a card arrives with `off_roster` and `today: null`, and draws one line under the name in place of the day block: «В архіві з 12.11.2026» · «Прихована у списках» · «Перший день — 20.11.2026» · «Партнер, не у штаті»; a failed trainee (`off_roster.archive_reason` = `internship_failed`) reads «Не пройшов стажування, 12.11.2026», never «архів» («К-N16b»). Anything else is a 403 with one sentence for every cause («Цієї людини немає у вашому списку явки, …»). `ProfileLoadError` draws a failed read in all three frames: a 4xx (the server decided) gets its sentence and no button — asking again would get the same answer, and the drawer's «Закрити» stays; a network failure or a 5xx (`isRetriable`: nginx during a deploy swap, the application falling) gets «Спробувати ще раз», a 5xx in the session screen's words («Сервер тимчасово не відповідає. Спробуйте ще раз.», `describeSessionFailure`) rather than «API Error: 502». The drawer does not offer «Відкрити сторінку» for an archived person: the page builds its tabs from the floor read (`useDirectorData` → the leaderboard, `on_the_books`), which carries hidden people, partners and future hires but not leavers, so it would show the same card and nothing more. Rates need `export_salary` (or are your own); the month is your own only; the journal needs `view_action_logs`, its sensitive lines `export_salary`, its access lines `manage_accesses`, and on your own card it leaves payouts, registrations, profile and access lines out. The badge button is offered only on your own card (`badge.available`): nothing in the product shows another person's code.

**The URL rule.** The drawer's state is the address: `?person=<id>` on whatever screen is open. `ProfileDrawerProvider` is mounted once in `App.tsx` beside the other app-wide overlays and draws the drawer for whatever the parameter says; `useOpenProfile()` adds it as a new history entry (the back button closes the card, a reload or a pasted link reopens it) and `useCloseProfile()` removes it in place. The screen's own parameters survive both ways; anything but digits opens nothing. The page lives inside the one panel: 3a's `PanelApp` calls `renderPerson(workerId)` for `/panel/people/<id>` and draws `<PersonPage workerId inPanel />` in its own frame, with «Люди» (`/panel/people/list`) as the way back — never a route of its own, which would capture `/panel/people/staff`. «Відкрити сторінку» appears when the server says `page: true` or the panel lends it (`personPageLink.useLendPersonPage`, while «Люди» opens for the session — the group leader and HR have no door), and the panel's search sends a person hit straight there.

**The drawer is a `Modal`** (`placement="side"`, `chrome={false}`): 480 px from the right on a desktop with a fine pointer (`lg:pointer-fine:`), the whole screen on a touch panel or under 1024 px, so a tablet never gets a narrow strip. It inherits Escape, the focus trap and its return, the locked page and `inert`; `animate-drawer-in` and its exit `drawer-out` are left off under reduced motion (`usePrefersReducedMotion`, «Рух» above), and the provider keeps a closed card mounted until it has left. A screen under the drawer may lend one act to its footer with `useLendFooterAction` — «Явка» lends «Архівувати» («Ш-3»), which the removed `WorkerInfoModal` carried, because a foreman at the tablet may have no panel and so no page to archive from; the act is offered only while that screen is mounted and the person is in its list. It sits at the left end of the footer as a quiet danger-outlined button, apart from S8c's pair «Відкрити сторінку» · «Закрити» on the right.

**Люди: один список, одна картка («Р-27d» 3d-1, 13.11.2026; P-105b R1, R4, R5).**

- **One list.** «Люди › Список» is `sections/people/PeopleRoster`: the chips «Працюють · Стажери · Архів · Можливі дублі · До заповнення» are filters of the same list, not tabs (R1: no third level) — the frame, «Бейджі на A4…», «Новий працівник» and the trade chips («Усі цехи · Паяльщики · Зварники · Комплектувальники», `tradeGroupOf` on the post) stay put while they change. «Архів» is behind `archive_workers`, «Можливі дублі» behind `merge_workers` («ДЛ-1c»), «До заповнення» behind the HR worklist (`view_all_logs`, the `todo` part); its rows open the page with the blanks ringed. The order is `PeopleList`'s, «посада → прізвище → id» (invariant 28). It replaced two lists and two inner rows: «Люди › Люди» with its five inner tabs and the HR page's «Штат» with its five.
- **One form.** «Новий працівник» opens `RegisterWorkerPanel inSheet` in the `Modal` primitive — from the list and from nowhere else (R5). The foreman's «Штат» (no list) is the button alone.
- **One card (R4).** A tap on a person anywhere - the list, «Явка», «Огляд»'s roster, «Хто де сидить», «Розподіл» - goes through `usePersonOpener`: the drawer for a reader with `submit_reports`, the page for everybody else (HR: the server's `submit_reports` gate would answer its refusal in the drawer) and for every «До заповнення» row. The page `/panel/people/<id>` draws `PersonPageBody`: the name as its one `h1`, then ONE tab row «Дані · Явка · Виробіток · Сканування · Оплати · Права · Журнал» in place of the section's. `PersonCard` (the «Люди» card), `WorkerDossierModal` (the dialog of «Огляд») and `WorkerCardModal` (HR's «Картка працівника») folded into it; HR's three fields came along into «Дані» through `useWorkerDossier` - «Прізвище, ім’я, по батькові» (spaces collapsed, only a changed name checked; «Прізвище та ім’я» until «Ж-11»), «Перший робочий день» (when the office column arrived; «Працює з» until «Ж-11») and «Дата виходу» (only for somebody who has not started). Every act keeps its right and its server refusal.
- **What stayed elsewhere.** «Стажування» behind the door is `PeopleTab` (the decisions due, the stages, «Не пройшли»); without the door it is the HR body's `hr-trainees`. «Оплати» and «Посади» are one copy each, the section's own tabs; the HR body (`HRDashboardDirect`) keeps only «Календар» and the trainees.

## Дата панелі («Р-27m», P-156, 17.11.2026)

The owner opened his own card on «Явка» and wanted to see another day there, by changing the date in the top bar. The panel had one date all along (`attDate`: the dashboard read, «Люди», «Виробництво»), hidden, moved only by «Явка за день» on «Люди»; the person page ignored it and was nailed to today.

- **D1. The date is the panel's, and the top bar is where it changes.** Not a picker inside the card: the moment he goes back to «Люди» there would be two dates on one screen.
- **D2. Nothing chosen means today** (`features/panel/panelDay.ts`). `PanelApp` holds `ChosenDay | null`; the day is `resolveDay(chosen, today)`, with today read off the minute clock (`useMinuteClock`, lifted out of the header), so a panel left open overnight is on the new day — the latent defect of the old `useState(todayLocalISO())`. A choice remembers the day it was made on and drops when the calendar turns; picking today (or a day after it) stores `null` (`storeDay`). It survives moving between sections and between people, and is not in the address: a link must not open somebody on last Thursday. `ctx.attDate` / `ctx.setAttDate` are unchanged for their readers; the bar and the person page read `PanelDayContext` through `usePanelDay()`, which outside the panel is today with a no-op `setDay`.
- **D3. The control** (`PanelDayControl`). On today the bar reads as it always did — the day, then the clock — and the day is a button («День панелі: вівторок, 17 листопада. Змінити»). It opens a small panel in the bar's menu pattern (outside press and Escape close it): ‹ «Попередній день», the native date field with `max` today (a typed day after today is ignored), › «Наступний день» shut on today, «Сьогодні». On a chosen day the button reads that day (the year only when it is not this year), the clock gives way to «не сьогодні» on the warning tokens — the words and the colour together, never the colour alone — and «Сьогодні» stands in the bar, one press back. Between 768 and 1023 px the day is the short «пн, 16.11» where the bar used to drop it — and on a chosen day up to 1279 px, with « · цех батарей» dropped too, because at 1024 beside the sidebar the long form, «не сьогодні» and «Сьогодні» overflowed the bar by 117 px (measured on the stand); the control never shrinks, the viewer's name truncates; below `md` there is no bar, so the person page draws the same control as a row under its back link (`md:hidden`).
- **D4. Every dated screen says its day in words.** A heading or a button that names the day prints `dd.mm.yyyy` (`formatFullDate`), never the ISO string; a block that says «сьогодні» while it shows another day is a defect. On the card: «Відмітки за сьогодні» / «Відмітки за 16.11.2026», «Зміни явки за 16.11.2026», «Записати явку за …», «Скинути явку за …» and its confirmation, «Перезаписати явку за … в усіх бригадирів»; after a write «Явку за 16.11.2026 записано», and the page stays on the person while the marks list catches up. The change history on a chosen day is every change whose `work_date` is that day (`attendance-history?day=`), not the last 24 hours; «Журнал» on a chosen day opens that day's lines (`journal?day=`, cut at the Kyiv midnights) with «Показати весь журнал» — today opens the whole journal, or it would be almost empty every morning. «Сканування»'s own ‹ date › moves the panel's day, so the card has one date; «Оплати» opens the month the day is in, the day outlined.
- **«Огляд › Сьогодні» stays today** (review 17.11.2026). Its floor, scrap and hall were today's reads already, but its people and foremen came from the panel's read, which follows the chosen day — «сьогодні» over 16.11's marks. On a chosen day the tab reads today's dashboard of its own (`PanelItemBody` `TodayDashboard`); on today it uses the panel's read, so no second socket opens.
- **D7. A day with nothing says so, in that tab's words** — «За 16.11.2026 відміток немає.», «За 16.11.2026 виробітку не записано.», «За 16.11.2026 записів у журналі немає.» — never a table of zeros.

Writing on a chosen day adds no rule (D6): the server's gates for `override-day` and the reset stand, and an exported day goes through «Х-9» — «Явка»'s form now reads the `day_exported` 409 and draws `ExportedDayConfirm`, as «Оплати» does (`docs/shifts-and-exports.md`). A future day is refused by both reads with 422 «Цей день ще не настав — оберіть сьогодні або раніший день.» Tests: `panelDay.test.ts`, `PanelDayControl.test.tsx`, `PersonPage.test.tsx`, `PersonPageBody.test.tsx` («override-all»), `PersonJournal.test.tsx`, `tests/test_panel_day_reads.py`.
