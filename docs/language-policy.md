# Language policy — full mechanics

The rule itself is in `CLAUDE.md`: **if a worker, foreman, or director can see it, it is Ukrainian — never Russian; everything only developers read is English.** This document records how the CI check works, exactly what it covers, and the deliberate exemptions.

## What the checker covers

`python scripts/check_comment_language.py` fails the build on Cyrillic in developer-facing text, and runs in `quality-control` before the tests. Until it existed the policy was a document rather than a rule, and it had drifted to 878 comment lines across 98 files — most of them written *after* the policy was agreed. Three things are checked:

- **Comments and docstrings** in `Backend/` and `Frontend/src` (`.py`, `.ts`, `.tsx`).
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
