# Hik-Connect

How the plant's staff is mirrored into the Hik-Connect for Teams portal that runs the face
terminal at the door. The ERP holds who works here. Every ten minutes, and right after an HR
save, a role change or a photo save, the reconciler (`Backend/services/hik_sync.py`) brings the portal into line:

- a person who should be able to walk in is added, or adopted when the Excel bridge already put
  them there with the ERP's own code `E%07d`;
- their name is kept as surname + given name, with no patronymic;
- they are put into the department picked on the card, and that is the grant: the access level
  sits on the department (amendment I, H-1), and the run reads which one before anybody is added;
- their face follows the ERP photo;
- a person who should not walk in any more loses the door, and nobody is ever deleted.

The API contract lives in `Backend/services/hik_api.py` alone. The token call and the three
lists are wired (the lists unverified, below); until «ХК-2b» fills the rest from the guide, every
write and the face read raise `HikContractPending`. Written for «ХК-1»
(17.10.2026); «ХК-5» completes this page: the setup, the card, the bulk import by Excel + ZIP,
the faults.

## «Що ніколи не робиться» — what the sync never does

The design's §8. Each rule is held in the code, and a test shows it.

- **It never deletes a Hik person.** Only the access goes, by one of two ways: the effective
  period ending yesterday when the person carries one, else a move to the «Архів» department
  picked on the card. With neither, the person fails with «немає способу зняти доступ: потрібен
  підрозділ «Архів» або термін дії особи» and is never recorded as revoked. The person and the
  face stay in the portal. The gateway's vocabulary has no delete at all
  (`test_the_vocabulary_has_no_delete_and_no_apply`).
- **It never grants a level to a person.** The level is the department's; a person-level grant
  would outlive the move to «Архів» and keep a leaver's door open. Unassigning a personal level is
  not a way either: under a department's level it takes nothing away
  (`test_a_personal_level_is_never_a_way_to_take_the_door`). A personal level the list shows on
  somebody is recorded on the row (`hik_persons.access_level_id`, observed, never set).
- **It never calls a door taken before it knows how.** Until the person list says whether a
  person carries an effective period (`PortalPerson.has_validity`), a leaver's row stays `pending`
  with «спосіб визначить проба» and the card counts them — never `revoked` on a guess, never
  `failed` for a way nobody looked for.
- **Every taken door is checked again.** Each run reads the list and puts a `revoked` person found
  back in a level-bearing department with an open period to `pending`, with «Hik-Connect: доступ
  знову відкрито порталом — знімаю (ПІБ)», and takes the door again in the same run. A door the
  ERP took by the period counts as closed while its end falls on or before today's Kyiv date
  (`PortalPerson.validity_taken`): the ERP writes yesterday, and a portal that keeps
  «yesterday 23:59:59Z» shows today in Kyiv. An end that is there but is not a day is skipped with
  one log line, never read as open.
- **It never creates, renames or deletes departments or access levels.** It changes only a
  person's membership and period. The owner creates «Архів» by hand, and the ERP only reads its
  id. In the portal, deleting a department deletes its persons.
- **It never calls anything like «Apply (Initial)».** That wipes a terminal.
- **It never overwrites a face it did not upload while the ERP photo is unchanged.** A face
  enrolled at the terminal or imported by the bridge stays until HR saves a newer photo. A photo
  removed on the site takes nothing from the portal.
- **It refuses under `QUARANTINE=1`.** The standby box sends nothing.
- **A second run cannot start while one holds the lock.** A wake that finds the lock asks the
  running one to go round once more.
- **Every act is idempotent, and committed as it lands.** Each write that reached the portal is
  committed with its journal line before the next is sent, so a refusal further down undoes
  nothing the portal already did, and a re-run never does it twice.
- **A write whose answer never came is never resent blind.** A timeout after the request left, or
  a 5xx on a write, may mean it was done: the person fails with «портал не відповів; наступна
  звірка спочатку прочитає список», off the ladder, and the next list decides — found by code, or
  by the name it sent on a platform that keeps its own codes, else added again. A connect that
  never left is retried as before.
- **A list that lost too many people is not believed.** More than max(5, 10 %) of the persons
  known to be in the portal missing from one list is a fault: nobody is marked absent, nobody is
  added from it, and the run ends `outage` with the count. At or under the line the usual
  `absent` → re-add path runs.
- **A refusal never delays taking a door away.** The retry ladder holds back adds and renames,
  but a revoke is tried on every run. A person one list missed keeps their platform id, so the
  door is taken the run they reappear, and they are never recorded as a stranger.
- **Doors are taken before anybody is added.** The revoke walk runs before the desired walk, so
  an outage or a pending operation while adding or renaming cannot leave a leaver's door open. A
  way of taking a door that is still pending stops only the revocations, the hires still get in
  (`test_an_add_still_pending_never_keeps_a_leavers_door_open`).
- **It never guesses an endpoint.** An operation the guide has not been read for raises
  `HikContractPending` by its name, and the run stops on it without failing anybody.
- **No secret leaves in a portal sentence.** The keys and every token are replaced by «***» in a
  refusal's message before it reaches the card, the journal or the log; an `areaDomain` without
  `https://` is refused before the token is sent there.
- **The suite never reaches the Hik cloud.** The plant's keys are in the container's `.env`.
  `conftest.no_outbound_hik` hands every test the in-memory portal `tests/hik_fake.py`.

## The read side — unverified until the probe

«ХК-2a» (18.10.2026) wired the three lists the reconciler reads, from a third-party reference
that answered 403 at census time (`hcc_openapi_sketch_1018.md`). **None of it is read from the
guide**; every docstring in `hik_api.py` says `[third-party, unverified — confirm against the
guide]`, and the tests on these shapes are marked `hk2b`.

| Operation | Request | What the reconciler needs from the answer |
|---|---|---|
| `list_departments` | `POST /api/hccgw/person/v1/groups/search`, `{pageNo, pageSize}` | each department's id, name and the access level it carries — the gate before any add |
| `list_access_levels` | `POST /api/hccgw/acspm/v1/accesslevel/list`, `{pageNo, pageSize}` | the level's name for the card and the journal |
| `list_persons` | `POST /api/hccgw/person/v1/persons/search`, `{pageNo, pageSize}`, paged | id, code, name, face, department, and whether the record carries period fields |

- The answer is read defensively: rows under `data.list` / `data.records` / `data.persons` and
  alike, ids as `personId` / `personCode` / `groupId` and alike. The key sets are logged at
  DEBUG — keys only, never a value.
- A shape none of the readers knows is `HikContractPending("list_persons: keys seen […]")`. A
  refused path is the portal's refusal, «path unknown» — never a guessed variant.
- Pages go by the answer's total, else until a short page; a portal that pages by fewer rows than
  asked, or more than 50 pages, stops as pending rather than come back short.
- A period field present on a person record (`beginTime` / `endTime` or alike) makes the
  period the first way to take that person's door. Absent, `has_validity` is None, not False:
  until «ХК-2b» confirms the key names a missing key may be a name not guessed, so the leaver
  waits `pending` («спосіб визначить проба») rather than go to «Архів» or `failed` on a guess.
- A portal sentence is scrubbed of the keys and tokens first and only then cut to 300 characters
  (`hik_api.MESSAGE_WIDTH`), so a key straddling the cut leaves no prefix behind.

**The probe**, read-only, at the owner's hand on the plant (the keys are in the plant's `.env`):

```
docker compose cp scripts/hik_probe.py backend:/app/
docker compose exec -T -w /app backend python hik_probe.py
```

It prints the token line («token: ok, areaDomain: …, expires in …», never the token), the
departments with their level, the levels, the persons count with how many carry period fields
and a department, the first five persons, and that access events have no known read-only path.
After each list it prints the key sets of the answer, of `data` and of the first row — names
only, never a value — so «validity: absent» can be told from a key named otherwise. A refused
path prints «path unknown: <op>», a key refused mid-probe «token refused: <op>», and the next
step runs. It takes the run's lock (`hik:lock`) and never replaces the cached token, so a sync is
never cut off by it; while a run holds the lock it prints
«звірка виконується — спробуйте пізніше» and sends nothing. Exit 0 when every step answered, 1 when any failed, 2 without keys,
3 while a run holds the lock. Its paste decides whether the read side is confirmed — the dry run from the card
(«ХК-3») over the real portal comes after it.

## The door's events — «Прохідна» («ХК-6», 18.10.2026)

Every pass through the terminal is kept on our server in `door_events`, never deleted. Each
person's day is computed from them into `presence_days`. The foreman's mark is never touched:
the door's net time is shown beside it (decision D6), on the «Прохідна» tab, on the person's card
on the board, in the dossier and in the Excel.

**Three doors in, one insert.** `services/door_ingest.insert_events` writes with
`INSERT … ON CONFLICT (source, external_id) DO NOTHING` (`uq_door_events_source_external`, partial
on a present key). Each door can deliver the same pass any number of times and it is stored once
for that door. A pass the webhook and the poll both bring is two rows (the plan's key). The
arithmetic takes them once: `presence.dedupe_points` folds a row within 1 s (to the second) of the
previous kept pass into it, a known direction beating `unknown`, in `compute_day` and in the tab's
event list alike, so a doubled single pass stays `no_exit`, the tab shows the direction the day
counted, and «Подій» counts passes, not rows (the «ХК-6/7» review and re-review, 18.10.2026). The
stored rows stay as they came: each door's provenance under its own key.

- **The webhook.** `POST /api/v1/hik/events/webhook` is public: no cookie, signed instead.
  - **Signature.** The `X-Hook-Signature` header is HMAC-SHA256 of
    `X-Hook-Timestamp` + `.` + the raw body under `HIK_WEBHOOK_SECRET`, sent as `sha256=<hex>` or
    as bare hex, and compared in constant time. The timestamp is digits only (seconds, or
    milliseconds past `10**11`) and must lie within ±5 minutes of `now_kyiv()`, so a captured push
    cannot be replayed later.
  - **Answers.** 503 while the secret is unset or the box is the standby (`QUARANTINE=1`, so the
    portal retries against the live server), 401 on a bad, stale or malformed signature (anything
    but 64 hex digits is refused before the comparison), 413 past 64 KB.
    Otherwise 202, with the day recomputed in a background task.
  - **Verification.** `GET` on the same path answers the portal's check by signing
    `timestamp.batch_id` from the `X-Hook-Timestamp` and `X-Hook-Batch-Id` headers — under a
    **derived** key, `HMAC(secret, "verify")`, never the secret itself. The timestamp must be fresh
    digits and the batch id `^[A-Za-z0-9_-]{1,64}$`, else 401; 503 under `QUARANTINE=1`, so the
    standby is never registered. Before the review the GET signed any
    pair with the push key: a JSON body split at a `.` was a signing oracle for forged passes.
  - **Rate.** Limited to 600 requests a minute.
  - The header names, the signed string and `FIELD_MAP` in `core/door_events.py` are the guide's
    sketch, marked «за довідником — не підтверджено» there. «ХК-2» confirms them against the guide.
- **The poll.** `run_door_events_poll` runs every 5 minutes through
  `services/door_event_source.py`.
  - **Until «ХК-2».** `HikDoorEventSource` raises `HikContractPending`. The poll records a
    `pending` state in Redis (`hik:events:poll`) and logs one line a day, so it is silent rather
    than red.
  - **The watermark.** It moves only past records actually received, and re-reads the last
    10 minutes.
  - **Failures.** A Hik error is recorded as the `error` state. A database error re-raises into
    `job_guard`.
- **The import.** «Імпортувати вивантаження порталу», under `MANAGE_SYSTEM`, reads the portal's
  xlsx or csv export, up to 5 MB.
  - **Two presses.** The first is a dry run that only counts. The second writes, journals
    `Прохідна` and relinks.
  - **Keys.** A row without the portal's id gets a `sha1:` key over person · time · device, so the
    same file imported twice adds nothing.

**Unparsed is kept, not dropped.** A record the parser cannot read is stored with `parsed = false`,
with a `raw:` key and its payload bounded to 4 KB, images stripped. A signed non-JSON body is kept
this way too. It is counted on «Система» and never enters a day.

**Matching a person.** The portal's id is matched against `hik_persons.hik_person_id`, then
`hik_code`, then an ERP code naming an existing worker, then (import only) the name; a match by
name is reported in the import's line, to be checked. A name two synced people share links
neither: those rows stay unlinked and the line says «однакові імена: N рядків не пов'язано».

- A pass nobody matches is kept with `worker_id` NULL and listed under «Невідомі особи».
- After every «ХК-1» reconcile and every import, `relink_door_events` fills `worker_id` where the
  person has since become known, and recomputes those days.

**The day.** `presence.compute_day`, for one person and one Kyiv day:

| Field | Value |
|---|---|
| first pass | `first_in` |
| last pass | `last_out` |
| `span_minutes` | the minutes between `first_in` and `last_out` |
| `break_minutes` | the overlap of the span with the deducted breaks in force that day, overlapping or duplicate rows merged first (`merged_spans`) |
| `net_minutes` | `span_minutes − break_minutes`, never below zero |

The column for `last_out` on the «Прохідна» tab and in its Excel is «Останній прохід», not
«Пішов» (07.11.2026). The plant has one terminal and it reads entries only, so no exit is ever
seen: the last pass of the day is the person's last entry, and a header naming a departure said
something the door never recorded.

The day's status:

- one pass today, or a last pass `in` today: `at_work`;
- one pass on a past day: `no_exit`;
- otherwise: `closed`.

A recompute is a target, not an increment. `nightly_recompute` (00:25) redoes the last three days,
so a pass that arrived late is counted.

**Breaks («ХК-7»).** `work_breaks` holds dated rows: a time span, a weekday mask and whether the
break is deducted.

- **Dated, never edited.** A change is made from today on. «Зняти з …» sets `retired_on`, and a
  new row starts the same day.
- **The past stays.** A past day keeps the breaks it was computed with, and the server refuses a
  date before today.
- **Seed.** The migration seeded the plant's six breaks, 70 minutes a day.
- **Where.** The card is «Перерви на заводі» in «Система». The announcements of the breaks stay on
  «Звук».

## «Ліцензія і ліміт»

The card's cap pointer (`hik_card.CAP_POINTER`) sends the reader here. A stub; «ХК-5» fills the
rest.

- **The free plan holds 100 persons.** The Excel bridge of 17.10.2026 put 94 of 105 in; the next
  add is refused with «Достигнуто максимальное количество людей» and nothing is locked out. The
  card's reader marks such a row `cap` (`hik_card._is_cap`); the card folds them into one block
  with «Повторити всіх» (`POST /hik/retry-all`, one request, one run) and leaves them out of the
  «помилки» count.
- **Any door licence lifts persons to unlimited** [official]. The owner's choice (17.10.2026): one
  lifetime licence for the door «Основний вхід», SKU 99-10024472.
- A slot freed in the portal by deleting a leaver works too; such a leaver reads
  «Прохід: у порталі запису немає — доступу немає» (`door.status = gone`) and owes nothing.
