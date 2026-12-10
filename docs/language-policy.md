# Language policy — full mechanics

The rule itself is in `CLAUDE.md`: **if a worker, foreman, or director can see it, it is Ukrainian — never Russian; everything only developers read is English.** This document records how the CI check works, exactly what it covers, and the deliberate exemptions.

## What the checker covers

`python scripts/check_comment_language.py` fails the build on Cyrillic in developer-facing text, and runs as its own gate (`scripts/ci/language.sh`, in `pr.yml`) before every deploy. Until it existed the policy was a document rather than a rule, and it had drifted to 878 comment lines across 98 files — most of them written *after* the policy was agreed. Three things are checked:

- **Comments and docstrings** in `Backend/` and `Frontend/src` (`.py`, `.ts`, `.tsx`), and in the tablet shell `kiosk-android/` since 16.11.2026: `.kt` and `.kts` with the C-style scanner, `.xml` by its `<!-- -->` comments only, so the Ukrainian of `res/values/strings.xml` stays unread. The scanner reads one line at a time: a Kotlin raw string (`"""`) that spans lines, or a quote nested inside a `${…}` template, can mislead it, and none of the shell's do today. Its CI job `.github/workflows/kiosk-android.yml` and `kiosk-android/.gitignore`, `.gitattributes` and `gradle.properties` are in `INFRA_FILES`.
- **Test names** — the description passed to `describe`/`it`/`test` in a `*.test.ts(x)` file. Those are string literals, so the comment rule cannot see them, and 76 of them were Ukrainian while the check reported everything clean. A test name is read by whoever is looking at a failing CI run and by nobody else, which makes it developer-facing text like any comment.
- **Comments in the infrastructure files** — `docker-compose.yml`, both Dockerfiles, `prestart.sh`, `nginx.conf`, `.dockerignore`, `.npmrc`, the tsconfigs, `.gitattributes`, the three `.gitignore` files, both `requirements` files and `.github/workflows/deploy.yml`, listed explicitly in `INFRA_FILES`. The first sweep covered only source files, which left the ones somebody reads at three in the morning when a deploy has failed — and several of those were in *Russian*.

## Deliberate exemptions — Ukrainian on purpose

- `Frontend/index.html` and `public/manifest.json` — page title and app name, which a worker sees.
- The `.md` documents — prose, where the quoting convention already covers naming a UI string.
- The `echo` lines in `deploy.sh` and `deploy.yml` — progress output for whoever is deploying the factory and watching it happen. Only the `#` comments in those two files are checked.

## Ukrainian in quotes is allowed and encouraged

Naming the string a worker actually sees is the clearest way to describe it. Text inside `'…'`, `"…"`, `` `…` `` or `«…»` is exempt, so both of these pass:

```python
# Fallback for a plain "Ні"
# A single shared string put "Оберіть посаду" under the name field.
```

Outside test names, the checker never reads a string literal: those are the UI and are supposed to be Ukrainian. Ukrainian *inside* a test stays Ukrainian too — `getByText('ЗМІНУ ЗАКРИТО')` is asserting real UI text.

## House style for the Ukrainian itself

The checker only decides *which* language a line is in. These are the rules for
what the Ukrainian says, kept from the redesign's shared glossary because the
wording is the plant's, not a translator's, and re-deciding it per screen is how
one panel ends up called three things.

**Sentence case, never caps.** `.overline` in `index.css` is the only sanctioned
uppercase, and it does it in CSS — write «Присутній» in JSX, never «ПРИСУТНІЙ».
A screaming string literal is a bug the sweep looks for.

| Where | The string | Not |
|---|---|---|
| The management screen | Панель керування | «КОМАНДНИЙ ЦЕНТР» |
| Its brand block | Прометея | |
| The foreman's screen | Панель бригадира | |
| Navigation | Огляд · Склад · HR-календар · Батареї · Штат · Друк · Журнал | «Головна»; the audit section's own heading is the full «Журнал дій» |
| Actions | Зарплата · Вийти · Зберегти зміну · Перезаписати зміну | any of them with a leading emoji |
| Live state | Наживо · Оновлено {HH:MM} · Немає зв'язку | «⚠️ Втрачено зв'язок із сервером.» |
| A refused permission | Недостатньо прав | — the backend says exactly this, and the toast must match it word for word |
| Empty states | Даних поки немає · Журнал порожній | «Історія порожня» |
| Absence reasons | Лікарняний · Відпустка · Відгул · Прогул | the same words with 🏥 🌴 🚫 in front — the chips carry tone tokens instead |
| Attendance | Присутній · Відсутній | the uppercase pair |

Job titles and task types were Russian jargon until the language migration
(«Пайщик» → «Паяльник», «Сварка» → «Зварювання»); the live spellings are in
`core/schemas.py` (`ROLE_TRANSLATIONS`) and `lib/roles.ts`. Those two files are
the dictionary — a screen that needs a job title reads it from there rather than
writing its own copy, which is what left four different spellings of the same
post on four different screens.

**A job title is the official one** (owner, 10.12.2026: «должно быть все
официально»). The person who solders is «Паяльщик» since P-192 («Л-4»): that
is how the national classifier of professions — ДК 003:2010 «Класифікатор
професій», code 7212 — writes the profession, read twice on 10.12.2026. Every
form follows it: «Паяльщик конекторів», «Старший паяльщик», the group
«Паяльщики», паяльщика, паяльщику, паяльщиком, паяльщиків. The tool keeps its
own word — «паяльник» is the soldering iron, as in the instruction «Перевірка
паяльника». Migration `c9f4e2a7b318` rewrote the stored labels; the action
journal, past exports and the requests' copies of a post stay as written.

## Where the line runs

**English** — everything only developers ever read:

- code comments and docstrings
- variable, function, class, file, and branch names
- commit messages, PR descriptions, the repo documentation
- migration docstrings
- log messages — but keep them greppable against the Ukrainian UI they describe
- conversation with the user

**Ukrainian — and only Ukrainian** — everything a human at the factory can see:

- every UI string: buttons, labels, placeholders, headings, menus, tooltips
- validation messages, toasts, confirmation dialogs, empty states
- API error text in `HTTPException(detail=...)` — it is rendered straight to the user
- Telegram bot messages
- Excel report headers and sheet names (`Виробіток`, `Явка`, …)
- printed label text
- anything stored in the database that a person reads

Older files still contain Russian comments and a few Russian UI strings — replace them with Ukrainian (UI) or English (comments) when you touch that code, don't add more.
