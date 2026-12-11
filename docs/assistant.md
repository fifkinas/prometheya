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
  pairs of the same conversation;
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

## Limits

| What | Default | Where |
|---|---|---|
| Questions per person per Kyiv day | 40 | «Система» card |
| Questions per person per 10 minutes | 12 | `RateLimit("assistant_ask_person")`, by the cookie's payroll number |
| Questions per address per 10 minutes (the outer ceiling; the plant is one address) | 120 | `RateLimit("assistant_ask")` |
| Answers being made per person at once, across all his conversations | 1 | `ask`, under the per-person advisory lock |
| Tokens per month, the whole plant (input + cache writes + output) | 2 000 000 | «Система» card |
| Conversations kept | 90 days | «Система» card |
| Tool rounds per answer | 4 | `MAX_TOOL_ROUNDS` |
| Output tokens per request | 8 000 | `MAX_TOKENS` |
| One answer, start to end | 60 s | `TIMEOUT_SECONDS` |
| Question length | 2 000 characters | `MAX_QUESTION`, the table's CHECK |

Over either limit a question is refused before anything is stored:
«Ліміт запитів на сьогодні вичерпано. Спробуйте завтра.» Cache reads are
shown on the card but not counted against the budget. The money line is the
billed tokens times the typed price - an approximation, in whatever currency
the price was typed in.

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
every 2 s. `sweep_stale` turns every answer pending longer than `STALE_AFTER`
(2 × `TIMEOUT_SECONDS`) into that same failed state, `unavailable`, with no
tokens added - at start-up (a failure there is a log line, never a stopped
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

«ПМ-2b» (designed, not built) turns the two line words into a form with
ready answers, adds «Де шукати» («У панелі» | «В інтернеті»), the internet
search behind its own switch and daily cap, its sources and the catalogue
tool. The write-out: plan P-195.

## Not in v1

Export of an answer, a button that focuses a field, workers and tablets,
names and pay, streaming.
