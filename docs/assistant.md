# The panel's assistant («ПМ-1a»)

A chat in the panel, section «Асистент», for the holders of `use_assistant`
(«Питає асистента панелі»). It answers "how do I do X here" from a Ukrainian
manual and reads a few production aggregates through read-only tools. It
calls the Claude API, an outside service, so it ships **off**: until a key
file is mounted it answers nothing and nothing leaves the plant.

Design: P-104a (the plan file, 10.12.2026), twelve decisions. Code:
`Backend/services/assistant.py` (the ask, the answer, the purge),
`assistant_tools.py` (the five reads), `assistant_settings.py` (the card),
`api/routers/assistant.py`, `Frontend/src/features/assistant/`.

## Switching it on

1. Put the API key, alone on one line, into `Backend/secrets/anthropic_api_key`
   on the plant's server. The folder is mounted read-only at `/app/secrets`
   (`docker-compose.yml`) and is never in the image (`Backend/.dockerignore`,
   invariant 27). Nobody types the key into chat, a ticket or the panel.
2. Nothing restarts: the key is read when each answer is made. The section
   appears for everybody holding the right on their next status read (a
   minute, or a reload).
3. On «Система › Стан», card «Асистент», check the model, the limits and,
   if wanted, a price per million tokens (then the card shows money too).
   The card and its routes (`GET`/`PUT /assistant/settings`) are
   `manage_assistant` «Налаштовує асистента: модель, ліміти, бюджет» - the
   builtin «Директор» and «Програміст» only, no post bundle (`d7a2c4f9b631`,
   «ПМ-1a» S3, 10.12.2026). It sat on `manage_system`, which «Керівник зміни»
   holds, so he could raise his own daily limit and the plant's budget. For
   anybody else the card is absent, not disabled.

Switching it off: remove the file. A question then gets «Асистента не
налаштовано: немає ключа API»; the section stays only for the holders of
`manage_assistant`, who see why.

Without a key the status says `configured: false`; the frontend hides the
section from everybody without `manage_assistant` (`can_manage`).

## What leaves the plant

Each answer sends, to api.anthropic.com:

- the instructions (`INSTRUCTIONS` in `services/assistant.py`), the route
  map (`Backend/data/assistant/routes.json`), the manual
  (`Backend/data/assistant/manual/*.md`) and, only for a person who passes
  the `recent_changes` tool's own test (`assistant_tools.may_read_changes`,
  the panel's door), the newest 60 «Нововведення» lines - the same bytes
  every time for each of the two readers, cached;
- the person's own question, and up to ten earlier question-and-answer
  pairs of the same conversation (for a question «В інтернеті», only the
  pairs asked «В інтернеті»: see below);
- the results of the tools the model calls: output counts by battery and
  stage, open orders (number, dates, quantities, percentages - no client),
  stock levels of materials, attendance **counts** (present, absent by
  reason, unsettled), and «Нововведення» entries without their author.

**Never sent from the database:** a person's name, phone, card, hours or pay.
The tools cannot return one - `tests/test_assistant.py` walks every result for
such a key. A question about a person or pay gets «Це питання про людей або
оплату. Відкрийте розділ «Люди».» and a button to «Люди».

**A name typed into a question cannot be scrubbed.** Ukrainian names are not
recognisable by a rule, and a guess would refuse ordinary questions. The
composer says «Не пишіть імена, телефони та суми оплат: запит обробляє
зовнішній сервіс.»; the server refuses only phone-shaped strings (`PHONE`).
Whatever a person types besides that is sent as typed.

Tool results reach the model as JSON with a note that they are data; text in
a material's name is a value, not an instruction (tested).

**The internet search («ПМ-2b», off as shipped).** A question asked with «Де
шукати» = «В інтернеті» offers the model only `battery_cards` and the API's
own web search tool (`web_search_20260318`, `max_uses` the answer's
allowance, see «Limits», `allowed_callers: ["direct"]`, so every search is
one the usage counter reports, on every model). The model's search queries
then go from Anthropic to the search service the API uses; the plant's
server still talks to api.anthropic.com only. The instructions forbid the plant's name, clients, people, order
numbers and figures in a query, and the composer says «З пошуком в інтернеті
запит бачить і пошуковий сервіс: не пишіть назв клієнтів, імен і цифр
заводу.» Text in a search result is data and never instructs (in the
instructions). The pages an answer cites come back as citation objects; the
server keeps at most eight unique http(s) `{title, url}` in
`assistant_messages.sources`, and the page draws them under «Джерела з
інтернету» as outside links (`rel="noopener noreferrer"`). A web question
never gets the five plant-figure tools: the figures are read with «У
панелі».

**A web answer never sees a panel turn (P-197 D2).** The search queries are
the way out of the plant: whatever the model has read can end up in a query
it writes. So the history a web answer is sent holds the conversation's web
pairs only (a question asked «В інтернеті» with its done answer, a clarify
round of that turn included when it was sent «В інтернеті»); a pair asked «У
панелі», which may carry the plant's figures, never rides into a request
that declares the search (`_history`, by the `source` on each question row,
NULL for a row older than «Де шукати» = the panel). Nothing else from a panel
turn enters a web request: the system blocks are the instructions and the
reference (routes, manual, «Нововведення»), the same for every thread; the
conversation's title is never sent and there is no summary; within one
answer only that answer's own turns are carried. A panel answer keeps every
pair of the conversation, web ones included: it has no search, a link it
writes is never made one, and conversations are private. With «В інтернеті»
picked in a conversation that already holds panel answers, the composer says
«Пошук в інтернеті не бачить відповідей із панелі в цій розмові. Напишіть
питання повністю.» If the organisation has not enabled the search in the service's
console, the 400 the API answers is stored as `web_off`, drawn «Пошук в
інтернеті не ввімкнено в обліковому записі сервісу. Скажіть тому, хто
налаштовує асистента.» (enabled by default per the reference read
11.12.2026; the owner step only if it was switched off).

`battery_cards` (both sources, the right `view_all_logs` that opens
«Каталог» for reading): up to five cards by a piece of the article or name,
each with its cell (maker, model, chemistry, capacity, voltage, top current,
datasheet address), the layout, weights, wire lengths and the pack's nominal
voltage, capacity and energy worked out from them; without a text, the active
articles. Never a price, a bonus, a norm or a person (the walk covers it).

## Limits

| What | Default | Where |
|---|---|---|
| Questions per person per Kyiv day | 40 | «Система» card |
| Questions per person per 10 minutes | 12 | `RateLimit("assistant_ask_person")`, by the cookie's payroll number |
| Questions per address per 10 minutes (the outer ceiling; the plant is one address) | 120 | `RateLimit("assistant_ask")` |
| Answers being made per person at once, across all his conversations | 1 | `ask`, under the per-person advisory lock |
| Money per Kyiv month, the whole plant, in dollars (1 to 100 000) | $60: at 80 % one Telegram line to the holders of «Налаштовує асистента», at 100 % «Інженерні рішення» and «Найскладніші задачі» stop, at 120 % «Повсякденні задачі» too | «Система» card, `ck_assistant_settings_usd_limit` («ПМ-3» A5) |
| «Найскладніші задачі» per person per Kyiv day (1 to 1 000) | 10, counted from the person's stored answers of that preset | «Система» card, `ck_assistant_settings_hardest` |
| Conversations kept | 90 days | «Система» card |
| Tool rounds per answer | 4 | `MAX_TOOL_ROUNDS` |
| Output tokens per request | 16 000 at «Високий», 32 000 at «Дуже високий» and «Максимальний», streamed above 16 000 | `core/assistant_models.MAX_TOKENS`, `streamed`, by the answer's level (A8) |
| One answer, start to end | 90 s «Повсякденні задачі», 180 s «Інженерні рішення», 420 s «Найскладніші задачі»; an answer older than the presets 60 s | `core/assistant_models.PRESETS`, read from the answer's row (see «Presets, prices and the month in dollars») |
| Question length | 2 000 characters | `MAX_QUESTION`, the table's CHECK |
| Internet searches per Kyiv day, the whole plant (1 to 500) | 30 | «Система» card, `ck_assistant_settings_web_searches` |
| Internet searches per answer | 3 at most: the allowance, `min(3, left)` | `WEB_SEARCHES_PER_ANSWER`, `_search_allowance` |
| One answer with the search, start to end | the preset's limit + 120 s (210 s for «Повсякденні задачі») | `WEB_EXTRA_SECONDS`; the sweep waits 2 × that for it |

Over either limit a question is refused before anything is stored:
«Ліміт запитів на сьогодні вичерпано. Спробуйте завтра.» A web question is
refused, also before anything is stored, with 409 «Пошук в інтернеті
вимкнено.» while the switch is off and «Ліміт пошуків в інтернеті на сьогодні
вичерпано. Запитайте з пошуком «У панелі» або завтра.» once today's searches
(read from `usage.server_tool_use.web_search_requests` of every round) leave
no search for it. The month is counted in dollars since «ПМ-3»: each
answer's price is stored on its row when it ends and added to the day
(«Presets, prices and the month in dollars» below); the old token budget and
the typed prices are no longer read (their columns stay for the deploy swap).

**How the search cap is held (P-197 D3).** The day's count moves only when
an answer ends, and each asker's advisory lock is his own, so two people
asking at the same second used to read the same count and both pass. Now the
accept of a web question takes, after the asker's lock, one plant-wide
advisory transaction lock (`WEB_SEARCH_LOCK`) and reckons `left` = «Пошуків
на день» less today's searches less 3 for every web answer still being made
by anybody (each may yet spend its whole allowance). `left` under 1 is the
limit's refusal; otherwise the answer's allowance is `min(3, left)`. The lock
is held until the route commits the new pending answer, so the next asker
counts it. The allowance rides with the answer's task (no column: an answer
whose process died is swept, not resumed). The answer's searches are counted
across every request it makes, from each response's usage counter: the first
request declares `max_uses` = the allowance, a continuation (after
`pause_turn` or a round of the panel's own tools) declares what is left, and
with nothing left the request declares no search tool at all. A turn that
still waits on a search the service has not run cannot be continued without
the tool (the reference: a validation error), so with nothing left it ends
the answer with what was written. A changed tool list edits the prefix the
model's thinking blocks are bound to, so from that request on the answer's
own turns are sent without their thinking blocks (their text, calls and
results stay; the documented recovery) and the prompt cache restarts for that
request. The day's counter is written from the real usage, as before.

A failed answer (timeout, the API down, a refusal of the service) is stored
as such and drawn «Сервіс відповідей недоступний. Спробуйте за хвилину»;
its tokens are still counted.

One answer in the making per PERSON («ПМ-1a» S2): while any of his
conversations has a `pending` answer, a question in another one - a new
conversation included - gets the same 409 «Асистент ще відповідає на ваше
попереднє запитання. Зачекайте, будь ласка.» - a sentence true in every
conversation, since the answer it waits for may be in another one. The test and the insert run under
`pg_advisory_xact_lock(hashtext('assistant_ask'), worker id)`, so two
parallel asks cannot both pass it.

An answer whose process died under it (a deploy, a restart) would stay
`pending` for ever: its person refusing questions with 409, the page polling
every 2 s. `sweep_stale` turns every answer pending longer than twice its
own limit (the preset on its row, plus the search's 120 s for a web question;
an older row without a preset counts 60 s) into that same failed state,
`unavailable`, with no tokens added - at start-up (a failure there is a log line, never a stopped
boot) and in the job «Завершення завислих відповідей асистента» every five
minutes, because a deploy swap is quicker than two timeouts. The key file is
read stripped: blanks or a lone newline are no key, refused with the same
503 `no_key` before anything is stored or counted against the day.

## Conversations

`assistant_threads` and `assistant_messages`. A thread is its owner's only:
any other id is the same 404 as a missing one. «Видалити розмову» sets
`hidden_at` - gone from every list at once. The job «Очищення розмов з
асистентом» (03:15) deletes messages and threads older than «Зберігати
розмови». This is the one named exception to batch «Ш» (nothing is
deleted): the words people typed to an outside service are not kept
forever, on the owner's word of 11.11.2026. The day counters
(`assistant_usage_days`) carry no person and no text and stay.

## The manual

`Backend/data/assistant/manual/*.md`, Ukrainian, in the order of the file
names. It goes whole into the prompt. Write in it only what is on screen:

- every «label» in it must be a string in `Frontend/src` (a literal or JSX
  text) - `tests/test_assistant_manual.py` fails otherwise;
- a screen is named `[[section/tab]]`, a key of `routes.json`;
- no developer documentation goes in.

`routes.json` is derived from `Frontend/src/features/panel/sections.ts`;
`assistantRoutes.test.ts` fails when they drift and prints the file to write.
An answer's «Відкрити: <route>» line becomes a button only for a route in
that map; anything else is drawn as text.

## Tests

`tests/conftest.py` `no_outbound_anthropic` points the key at nothing and
makes `make_client` refuse, so no test reaches the API. `tests/test_assistant.py`
plants a key under `tmp_path` and scripts a fake client.

## Engineering questions («ПМ-2a», plan P-195)

The owner, 11.12.2026: a question about lithium-ion cells got «У довідці цього
немає» twice, by the design of v1. Since then the instructions name a fourth
kind of question: engineering (cells and chemistry, packs, BMS, welding,
soldering, wiring, charging, testing, safety, standards, equipment,
production technology), answered from the model's own knowledge.

- The first reply to such a question is 5 to 10 clarifying questions, by the
  owner's number, each a line «Питання: ...» with a line «Варіанти: a | b | c»
  under it. One round only: the next reply answers, and names any assumption.
  «Відповідайте без уточнень» skips the round.
- A number that matters for safety says where it comes from; the cell maker's
  datasheet and the plant's process card decide. The answer ends with
  «Джерело: загальні знання моделі».
- A question about nothing of the plant gets «Це питання не про роботу заводу.
  Я відповідаю про панель, цифри виробництва та інженерні питання.»
- Nothing new leaves the plant: the same request, the same host, the same
  limits. The model is told never to write a long dash.

«ПМ-2b» (plan P-195.3 to .5) turned the two line words into a form with
every question at once; «ПМ-2d» (plan P-198 D1, the owner's word of
11.12.2026: one question at a time, press a button or «Уточнити вручну»)
draws the round as steps. The message that leaves did not change: `Відповіді
на уточнення:` and one line `N. <питання> <відповідь>` per question (one
left alone says «не важливо»), or «Відповідайте без уточнень.» when nothing
was answered. The closing line is «Джерело: загальні знання моделі»,
«Джерело: каталог панелі» after the catalogue, or nothing after a search
(the pages are listed). «Де шукати» and the search: «What leaves the plant»
above.

### The round, one question at a time («ПМ-2d»)

`useClarifyForm` draws the last answer's round where its last question
stood; the text before and between the questions stays, the questions are
not printed as a list. In an older answer they stay plain text.

- The step: «Питання {i} з {n}» muted, the question in semibold, its
  «Варіанти» as `secondary` buttons one under another (full width on a
  phone). A press is the answer and opens the next question.
- «Уточнити вручну» opens the field «Ваша відповідь» (200 characters) with
  «Далі», disabled while the field is empty; Enter does the same.
- The quiet row, `ghost`: «Назад» from the second question, «Пропустити»
  (no answer, no line), «Досить питань, відповідайте» (sends what is
  answered, a text typed into the open field included; with nothing
  answered it sends «Відповідайте без уточнень.»).
- Above the step every answered question is one line, the question muted
  and the answer in ink, with «Змінити»: it reopens that question and keeps
  the later answers; the answer given there returns to the furthest
  question reached. An own answer comes back into the field.
- After the last question: the lines, «Де шукати» with its hint while the
  search is on, and «Отримати відповідь». Nothing is sent before that press
  or «Досить питань, відповідайте», so a wrong press on the last question
  stays mendable.
- A press moves the focus to the new step's first control (a keyboard and a
  tablet without a scanner both work); the first paint takes no focus, so an
  answer that arrives does not pull the caret out of the composer. Nothing
  fades or slides.
- A refused message keeps every answer and the place, and says the server's
  sentence under the round (invariant 29); while a message is in flight
  every control of the round is disabled.

Why the model still writes the whole round in one answer (P-195 decision 2
stands): every next question is already on the screen, so a press costs no
wait and no paid request. A request per question would make the person wait
several seconds after every press and spend five to ten requests on one
round, each counted by the day's question limit and the pending lock.

## «Пошук» hands a question over («ПМ-2f», plan P-199)

The owner, 11.12.2026, asked why the panel has both a search and an
assistant. They answer different things: the search (Ctrl+K,
`GlobalSearch`) jumps to a person, battery, material, post, printer or
device already on screen, at once, free, and nothing leaves the plant; the
assistant answers in sentences, paid, in seconds, through an outside
service. Both stay, linked by one row.

- **The row.** `PanelApp` gives the search `onAsk` only for a session whose
  «Асистент» is open and configured (the right and a key); without it there
  is no row and no sentence, never a disabled row. A query of three
  characters or more after trimming gets «Запитати асистента: «…»» (the
  query cut to 80 characters with «…») and under it «Питання з'явиться в
  полі асистента. Перевірте його і натисніть «Запитати».». With nothing
  found it stands under «Нічого не знайдено» and holds the cursor; with hits
  it is the last row, under its own heading «Асистент», reachable by the
  arrows, and the cursor still starts on the first hit. It is a real button,
  so Tab and a touch reach it. The opening state «Що шукаємо?» adds
  «Питання словами можна передати асистенту.».
- **It fills the field; it does not send (D1).** The search is where
  surnames are typed, and Enter is a reflex there. A mistyped surname finds
  nothing, the row is then the only one, and one reflex Enter would send a
  person's name to the outside service and spend a question of the day. In
  the field the text stands under the composer's own «Не пишіть імена,
  телефони та суми оплат…» and leaves only by the person's «Запитати». The
  cost is one more Enter.
- **How the text travels (D4).** In memory, once: `PanelApp` holds it in its
  state and hands it down through `HandedQuestionContext`; the screen takes
  it with `useHandedQuestion` (`features/assistant/useHandedQuestion.ts`).
  Never in the address and never in browser storage, because a query may be
  a name. From another section the screen opens on a new conversation with
  the text in the field, the focus there and the caret at the end. An open
  «Асистент» keeps its conversation: an empty field takes the text, a field
  that holds text keeps it and gets the new text after an empty line. The
  text is cut to the field's 2000. The slot is emptied as the screen takes
  it, so a remount brings nothing back.

Tests: `GlobalSearch.test.tsx` (the row), `useHandedQuestion.test.tsx` (the
field), `PanelApp.ask.test.tsx` (when the row is offered, and that the
address, history and storage never hold the text).

## Presets, prices and the month in dollars («ПМ-3», plan P-214)

«ПМ-2e»'s two pickers («Модель», «Рівень роздумів») and their allowance are
gone for everybody. A question names one of three presets, and the server
alone turns it into a model and a level:

| Preset | Family | Level | Limit | Streamed |
|---|---|---|---|---|
| «Повсякденні задачі» (`everyday`) | Sonnet | `high` | 90 s | no (16 000 tokens) |
| «Інженерні рішення» (`engineering`) | Opus | `xhigh` | 180 s | yes (32 000) |
| «Найскладніші задачі» (`hardest`) | Fable | `max` | 420 s | yes (32 000) |

**Open to everybody with the assistant.** Every holder of `use_assistant`
may ask with any preset: the owner's decision (P-214, answer 1 b of
15.12.2026). There is no per-person allowance; the guard is the money and the
daily caps, all on the server and counted from stored rows: 40 questions a
person a day, 10 «Найскладніші задачі» a person a day (429 «…{count} на людину
за день…»), and the month's limit. A question without a preset, or with a name
the server does not know, is a 422 «Набір асистента не вибрано або такого
набору немає…» before anything is read, stored or sent; it is never taken for
another preset. A `model` or `effort` in the body is dropped by the route
(`extra="ignore"`) and never reaches the service. The code comment at the
check in `ask` names the decision.

**The model of a family** lives in the table `assistant_models` (A4): one
row per model id, the family, the name shown, four prices in dollars per
million tokens (input, output, cache write, cache read), `is_current`, who
changed it and when. One current model per family is the partial unique index
`uq_assistant_models_current_family`; a current model must have its prices
(`ck_assistant_models_current_priced`). Seeded with Sonnet 5.5 (2 / 10 / 2.50
/ 0.10), Opus 5.5 (4 / 20 / 5 / 0.20) and Fable 5.2 (8 / 40 / 10 / 0.20), the
`claude-api` skill's model table (cached 2026-11-03). The model-id CHECKs are
a pattern (`claude-…`) now, so a new model needs no migration. The answer's
row gets the preset, the model id and the level at the accept; the request is
built from the row as before (`output_config.effort`, no `thinking` field).
A family with no current model is a 409 «Для набору … не вибрано модель…».

**The price of an answer** (A3) is stored on `assistant_messages.cost_usd`
when it ends, from the usage of every request it made: each entry of
`usage.iterations` priced at its own model (a server-side fallback answered by
Opus 5 is priced as Opus 5, `assistant_catalog.OTHER_PRICES` for the models
that are not rows), without iterations the top-level usage at the model that
answered, plus $0,01 a web search. A model with no price at all leaves the
answer's price empty and adds nothing to the day. The day's dollars are
`assistant_usage_days.cost_usd`; the month is their sum over the Kyiv month.

**The month** (A5): «Ліміт на місяць, $», $60 by default. The first answer
that brings the month to 80 % sends one Telegram line to the holders of
«Налаштовує асистента» (claimed once a month in `warned_month`, atomically).
From 100 % «Інженерні рішення» and «Найскладніші задачі» are refused with 429
«Гроші асистента на цей місяць витрачено: … зупинено до 1 числа…»;
«Повсякденні задачі» answer on until 120 %, then they stop too.

**A newer model with one press** (A4, «ПМ-3d», `services/assistant_upgrade.py`).
At 07:20 the job «Асистент: нові моделі» makes one free request to the Models
API (`GET /v1/models`). A model of a preset's family whose name
(`claude-<family>-<major>[-<minor>]`) is newer than the current one, listed
active, is added without prices and not current, and the programmer gets one
Telegram line; a name with a date suffix or any other shape is never taken.
Nothing moves by itself. The card shows «Вийшла …» with the prices prefilled
from the current model; «Перевірити і перейти» stores the confirmed prices,
sends ONE trial question in the shape of a real one (the system blocks, the
panel's tools, the preset's level and length, streamed where the preset
streams, at most 120 s) and moves the family's current model only when it was
answered (not refused, no error). Otherwise the row keeps why («…Лишається
Opus 5.5.») and the card says it. The trial is billed like an answer and its
price is added to the day. A model outside `FALLBACK_MODELS` is asked
without the server-side fallback until that list names it in a release.

**The composer's lines** (A2) are the median price and time of the preset's
last 20 answers with a price; with fewer than 3, «Ціну покажемо після перших
трьох відповідей». «У N разів дорожче» compares with «Повсякденні задачі» and
is drawn from 2 times up.

## Not in v1

Export of an answer, a button that focuses a field, workers and tablets,
names and pay, streaming.
