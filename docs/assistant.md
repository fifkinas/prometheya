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

Switching it off: remove the file. A question then gets «Асистента не
налаштовано: немає ключа API»; the section stays only for the holders of
`manage_system`, who see why.

Without a key the status says `configured: false`; the frontend hides the
section from everybody without `manage_system`.

## What leaves the plant

Each answer sends, to api.anthropic.com:

- the instructions (`INSTRUCTIONS` in `services/assistant.py`), the route
  map (`Backend/data/assistant/routes.json`), the manual
  (`Backend/data/assistant/manual/*.md`) and the newest 60 «Нововведення»
  lines — the same bytes every time, cached;
- the person's own question, and up to ten earlier question-and-answer
  pairs of the same conversation;
- the results of the tools the model calls: output counts by battery and
  stage, open orders (number, dates, quantities, percentages — no client),
  stock levels of materials, attendance **counts** (present, absent by
  reason, unsettled), and «Нововведення» entries without their author.

**Never sent from the database:** a person's name, phone, card, hours or pay.
The tools cannot return one — `tests/test_assistant.py` walks every result for
such a key. A question about a person or pay gets «Це питання про людей або
оплату — відкрийте розділ «Люди».» and a button to «Люди».

**A name typed into a question cannot be scrubbed.** Ukrainian names are not
recognisable by a rule, and a guess would refuse ordinary questions. The
composer says «Не пишіть імена, телефони та суми оплат — запит обробляє
зовнішній сервіс.»; the server refuses only phone-shaped strings (`PHONE`).
Whatever a person types besides that is sent as typed.

Tool results reach the model as JSON with a note that they are data; text in
a material's name is a value, not an instruction (tested).

## Limits

| What | Default | Where |
|---|---|---|
| Questions per person per Kyiv day | 40 | «Система» card |
| Tokens per month, the whole plant (input + cache writes + output) | 2 000 000 | «Система» card |
| Conversations kept | 90 days | «Система» card |
| Tool rounds per answer | 4 | `MAX_TOOL_ROUNDS` |
| Output tokens per request | 8 000 | `MAX_TOKENS` |
| One answer, start to end | 60 s | `TIMEOUT_SECONDS` |
| Question length | 2 000 characters | `MAX_QUESTION`, the table's CHECK |

Over either limit a question is refused before anything is stored:
«Ліміт запитів на сьогодні вичерпано — спробуйте завтра.» Cache reads are
shown on the card but not counted against the budget. The money line is the
billed tokens times the typed price — an approximation, in whatever currency
the price was typed in.

A failed answer (timeout, the API down, a refusal of the service) is stored
as such and drawn «Сервіс відповідей недоступний — спробуйте за хвилину»;
its tokens are still counted.

An answer whose process died under it (a deploy, a restart) would stay
`pending` for ever: its thread refusing questions with 409, the page polling
every 2 s. `sweep_stale` turns every answer pending longer than `STALE_AFTER`
(2 × `TIMEOUT_SECONDS`) into that same failed state, `unavailable`, with no
tokens added — at start-up (a failure there is a log line, never a stopped
boot) and in the job «Завершення завислих відповідей асистента» every five
minutes, because a deploy swap is quicker than two timeouts. The key file is
read stripped: blanks or a lone newline are no key, refused with the same
503 `no_key` before anything is stored or counted against the day.

## Conversations

`assistant_threads` and `assistant_messages`. A thread is its owner's only:
any other id is the same 404 as a missing one. «Видалити розмову» sets
`hidden_at` — gone from every list at once. The job «Очищення розмов з
асистентом» (03:15) deletes messages and threads older than «Зберігати
розмови». This is the one named exception to batch «Ш» (nothing is
deleted): the words people typed to an outside service are not kept
forever, on the owner's word of 11.11.2026. The day counters
(`assistant_usage_days`) carry no person and no text and stay.

## The manual

`Backend/data/assistant/manual/*.md`, Ukrainian, in the order of the file
names. It goes whole into the prompt. Write in it only what is on screen:

- every «label» in it must be a string in `Frontend/src` (a literal or JSX
  text) — `tests/test_assistant_manual.py` fails otherwise;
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

## Not in v1

Export of an answer, a button that focuses a field, workers and tablets,
names and pay, streaming.
