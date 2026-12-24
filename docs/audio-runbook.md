# The shop floor's sound — runbook

Everything the workshop hears comes from one screen: **«Звук»** in the control
panel (`manage_system`). Three things live there, and they fail independently
on purpose.

| What | Where it runs | What happens if it breaks |
|---|---|---|
| The 24/7 radio | **MPD, on the host** — a system service, with a watchdog cron | The music keeps playing through any deploy; the panel can just no longer switch it |
| The daily announcements | ERP: `announcement_slots` + an APScheduler job every minute | Nothing is said; the radio is untouched |
| «Колонки» / `/shout` | ERP, on demand | One announcement fails, with the reason on screen |

The split is deliberate. MPD on the host means the plant does not go silent
because a container is restarting. The ERP owning the schedule means adding a
break is a form, not an SSH session.

### The order of the cards on «Звук»

«Разове оголошення» → «Розклад оголошень» → «Налаштування звуку» → «Радіо» →
«Гучномовець у цеху» (owner, 28.08.2026). Whoever opens this screen in a hurry
is there to announce something, not to change the station, so the two ways of
saying something come first and the settings that govern them sit directly
below. The radio is fourth because it is set once and left alone.

The first card is the one that used to be «Розсилка цеху» on «Огляд». It was
renamed on the way over: it is now sitting above a card that is also about
announcements, and «разове» is the whole difference between them — this one
happens when the button is pressed and is never heard again, the one below
happens at 10:20 every day. It keeps both of its channels: Telegram to every
phone, «Колонки» to the speakers. `AudioTab.test.tsx` pins the five headings in
order.

## The chain, end to end

1. **Text** — typed into «Розклад оголошень», or into «Разове оголошення» for a
   one-off.
2. **Voice** — ElevenLabs (`eleven_multilingual_v2`), keyed by
   `ELEVENLABS_API_KEY`. A scheduled slot is synthesised **once, when it is
   saved**, and the mp3 is stored in the row: 10:20 is not the moment to
   discover the synthesiser is unreachable. `/broadcast` falls back to gTTS
   when ElevenLabs is unavailable, because the director pressing the button
   wants the shop floor told.
3. **Loudness** — two-pass `ffmpeg loudnorm` to **−14 LUFS / −1.5 dBTP**
   (EBU R128, `linear=true`). This is the audibility fix; see below. The second
   pass is also where `audio_settings.speech_tempo` is applied, as an `atempo`
   stage in front of the loudness filter.
4. **Ducking** — every PulseAudio sink-input that was already playing drops to
   `audio_settings.duck_percent` (default 10%), and is restored to its exact
   previous volume afterwards, including when playback failed half way.
5. **Playback** — `ffmpeg` decodes to WAV applying
   `audio_settings.announce_gain` (default 250%) behind a limiter, and `paplay`
   sends the WAV over the host's PulseAudio socket at `--volume=65536`.

The radio is ducked through **PulseAudio, not MPD**, which is why
announcements work even when the panel cannot reach MPD at all.

## Why announcements used to be inaudible

Measured on the server, 25.08.2026:

- The ElevenLabs originals sat at **−13.4 LUFS**. Broadcast radio is heavily
  compressed and sits far louder, so a correctly-made announcement was buried
  under it even with the radio ducked to 35%.
- The workaround was to multiply the files by ten. That produced **+29 LUFS
  and +51 dBTP** — clipped into a square wave, which is the «звук как из
  бочки» the owner heard.

An equaliser would not have helped either case: the problem was level, not
tone. `loudnorm` fixes both, and a clipped input is handled by a single-pass
fallback because ffmpeg refuses a `measured_I` above 0 — which is exactly the
file that most needs fixing.

## «Гучність оголошень» — the second half of that

Normalising the recordings was correct and was not enough: the owner stood on
the shop floor on 28.08.2026 and asked for two to two and a half times what
came out. −14 LUFS is a broadcast target for a living room, and the workshop
is machines and hard walls.

So there is a second gain, `audio_settings.announce_gain` (100–300%, default
**250**), applied at **playback** rather than at synthesis:

- **The stored mp3 stays the honest −14 LUFS master.** Turning the slider down
  next month costs nothing. Synthesising louder instead would mean re-recording
  seventeen slots through a paid API every time the number moves, and leaving
  them permanently clipped for anyone who later wanted them quieter.
- **It is applied where the decode already happens.** `_play_mp3` runs
  `ffmpeg -af "volume=+XdB,alimiter=limit=0.97"`, where X = 20·log₁₀(gain/100)
  — 250% is +8 dB. This is why the decoder is ffmpeg and no longer mpg123, and
  why the self-check's «Декодер» row probes `ffmpeg -version`: a row that
  probes the binary playback does not use is a row that lies in both
  directions. mpg123 is still in the image so the change is one line to
  revert.
- **The limiter is what makes it safe.** +8 dB on a file mastered to −1.5 dBTP
  is a square wave without it, and that square wave is «звук как из бочки»
  again. Above roughly 120% the limiter is doing real work, so the extra
  decibels arrive as a flatter, harder voice rather than more headroom — the
  slider's hint says exactly that.
- **The chime is boosted with the words.** A ding-dong quieter than the
  announcement it introduces is one nobody looks up at.

## «Темп мовлення» — the knob that is NOT applied at playback

The owner, 29.08.2026: «очень бистро читает». `audio_settings.speech_tempo`
(60–110%, default **100**) is the answer, and it is the one setting on the card
that works the opposite way to the two above.

- **ElevenLabs has no tempo control.** The request carries `stability` and
  `similarity_boost` and nothing else that touches pace. So the tempo is an
  ffmpeg `atempo={tempo/100}` stage prepended to the loudnorm filter in
  `normalize_loudness`'s second pass — which means it applies to the gTTS
  fallback as well, for free, and costs nothing to buy.
- **It is baked into the mp3 at synthesis**, unlike `announce_gain` and
  `duck_percent`. Stretching a recording at playback would mean a decode per
  announcement, and the tempo is a decision made once. The consequence is the
  important part: **moving this slider does not change how tonight sounds.** It
  changes what «Озвучити» produces from now on, and the card says so.
- **`audio_hash` covers it**: `sha256(f"{voice}\n{text}\n{tempo}")`. That is
  what makes an existing recording read «Запис застарів» after the tempo moves,
  which is honest — the row no longer matches the settings it was made under.
  Migration `c3f8b1d64a29` rewrites every existing hash to the new formula at
  tempo 100, or all sixteen of the plant's slots would have gone stale on
  deploy day over a number nobody changed.
- **At exactly 100 the filter string is byte-for-byte what it was.** No
  `atempo` stage is emitted, so the default path is unchanged and a tempo
  nobody touched cannot introduce an artefact.
- **Uploaded recordings are never stretched.** The setting is about how a
  machine reads; applying it to a file a person recorded would be the panel
  editing their voice.
- **`voice_previews` are not keyed by tempo.** An audition answers «is this
  voice intelligible over a machine», not «how fast is it», and re-keying the
  cache would re-buy every clip the first time the slider moved.

### One announcement read slower than the rest («К-N12»)

The owner, 11.09.2026: the safety notice is not read at the speed of the lunch
call, and until this the only way to slow one down was to slow the whole plant
down. `announcement_slots.tempo` (migration `c7e9b1d3f479`, 60–110) is that
row's own speed; NULL is «як загальний» — it follows `speech_tempo` and keeps
following it when that knob moves. The shape is `gain`'s exactly, one screen up.

`announce_service.effective_tempo(slot, settings)` is the only place that
decides, and three callers have to agree with it: the `atempo` stage at
synthesis, the `audio_hash` stored beside the mp3, and the `is_stale` the
panel's badge is drawn from. Two of them disagreeing is a recording that reads
as fresh and sounds wrong.

- **The behaviour change to know about: moving the global slider now marks
  stale only the slots with `tempo IS NULL`** (question 15a, 11.09.2026). Before
  this, one move re-voiced all sixteen. A slot with a speed of its own has an
  unchanged effective tempo, so its hash does not move and the panel does not
  offer to re-record what is already right.
- **Nothing went stale on the deploy.** Every existing row arrived NULL, so
  every effective tempo was the number it had been the day before.
- **Saving a changed per-slot speed re-records that slot**, which a changed
  `gain` does not: the loudness is applied at playback and the speed is baked
  in, so a row saved without the synthesis would carry «Запис застарів» over an
  edit somebody had just made deliberately. It is still one of the two things
  the editor's «Озвучити після збереження» switch can overrule, and still
  exempt for a slot holding an uploaded recording.
- **The panel stops 59 and 111 inline**, in its own words: «Від 60 до 110»
  beside the field and «Зберегти» disabled, so an out-of-range number normally
  never leaves the desk. That sentence is the panel's, not the CHECK's.
- **The router refuses anything that still arrives**, in a 422 carrying the
  CHECK's own sentence — `SLOT_TEMPO_MESSAGE` in `api/routers/audio.py`, a
  deliberate copy of the `ck_announcement_slots_tempo` line in
  `CONSTRAINT_MESSAGES` because main.py imports the router and not the other
  way round. `test_the_routers_refusal_is_the_constraints_own_sentence` pins
  the copy to the original.

## A recording of one's own, and the gong

Two ways the owner asked (29.08.2026) to put audio in that the synthesiser did
not make. Both go through `_accept_audio_upload`: read capped at 10 MB
(`UploadFile` spools to disk, so an unbounded read is a way to fill it),
validated by **decoding** with `ffprobe` rather than by trusting a filename,
then through the same loudnorm as everything else so one loudness slider means
one thing. A file that is not audio is a 422 in words; an image without
`ffprobe` in it is a **503**, because that is the server's fault and not the
file's, and the repairs are different.

- **`announcement_slots.audio_source`** — `'tts'` or `'upload'`, CHECK
  `ck_announcement_slots_audio_source`. `POST /audio/slots/{id}/audio` (field
  `recording`) sets the bytes and the flag, and clears `audio_hash` and
  `voice_id`: neither means anything for a file nobody synthesised, and leaving
  them would have the panel claim a recording is in a voice it has never been
  in. `is_stale` answers False for an upload unconditionally — **the row's text
  is a caption, not a script** — and for the same reason `edit_slot` does not
  apply its «record when the words changed» rule to one. «Озвучити» is the
  deliberate, pressed way back to the machine voice, and the panel asks first,
  because the uploaded bytes are the only copy there is.
- **`audio_settings.gong_audio`** — NULL means the `ding_dong.mp3` baked into
  the image, which is what the plant has always heard. `GET /audio/gong`
  answers whichever one is in force (so the preview button is «what the shop
  floor hears», not «what is in the database»), `PUT` replaces it, `DELETE`
  goes back to the packaged one. `announce_service` reads the bytes and hands
  them to `broadcast_service` as a parameter — the service that plays sound has
  no database session, and that is deliberate.

## Did it play: the journal and the line under each slot («ОГ-1», 24.12.2026)

The owner: the site must show that an announcement played. Until then the only
proof was the backend container's log, which goes with the container at every
deploy.

- **One row per play** in `announcement_plays` (`docs/database.md`), written by
  `announce_service.play_audio` and nowhere else, after the play ended, also
  when it failed. All three ways in pass through it: the schedule
  (`source='schedule'`), «У цех» on a slot and free text (`'manual'`, free text
  without a slot; the bot's `/shout` and «Перевірка звуку» are free text). The
  row has a session of its own, so a play whose request failed is recorded too.
  A row that cannot be written logs `[ОГОЛОШЕННЯ] журнал не записано: …` at
  ERROR and costs the shop nothing.
- **What counts as played.** Every step came back with 0 and there was a real
  device. `paplay` into PipeWire's stand-in exits 0 while the shop hears
  nothing, so `broadcast_service.default_sink` asks first: no answer, an empty
  name, `auto_null` or `@DEFAULT_SINK@` fails the play with «Немає пристрою
  звуку - колонка не підключена.» before the radio is ducked. The device's own
  Description («Sync Speaker») is kept with the row. **What the server cannot
  know, and the panel does not claim:** whether the speaker is switched on and
  loud. When the Bluetooth speaker drops, the plant's PipeWire most likely
  falls back to the built-in sound card, a real device: the play is then ok and
  the line ends with «інший пристрій, ніж раніше (було: Sync Speaker)». That
  note is the sign to look for.
- **Nothing hangs for good.** Each command has a limit: 30 s for `pactl` and
  the decoding, the recording's own length plus 20 s for `paplay`. At the limit
  the process is killed and the play fails with «Відтворення зависло - програвач
  зупинено через N с.»; the radio is restored either way.
- **The line under a slot** (`sections/audio/slotPlays.ts`, every wording in
  its tests): played today, last played on another day, failed with the cause,
  «не відтворено: сервер у цю хвилину не працював», never played. The last one
  but one is `missed_today`, answered by `announce_service.missed_today`: due
  today, the recording's length plus two minutes ago, and no row from the
  schedule. Not a miss: a slot edited or switched on after its minute, a slot
  with no recording (the badge says that), a minute from before the journal's
  first row. A slot for one day is a miss even when it changed since: its
  recording came too late, and it has no tomorrow. The tab reads the list again
  every minute.
- **The «Звук» self-check** is red without a device too, not only without the
  socket: with no speaker every announcement fails.
- **«Журнал відтворень»**, the fold under the list: `GET /audio/plays`, fifty
  rows at a time by `id`, a hundred at most. Kept forever («Ш»).
- **Reading it by hand** (SELECT only): `SELECT started_at, source, ok, error,
  sink, text FROM announcement_plays ORDER BY id DESC LIMIT 20;`

## A slot for one day («ОГ-2», 24.12.2026)

`announcement_slots.play_on` is the one Kyiv date a slot plays on; NULL is every
day. A greeting recorded for one day used to need a hand to switch its row off
afterwards, or it played again tomorrow.

- The dispatcher plays a dated slot on its date alone, and an ok play switches
  it off in the same commit as its journal row. A failed one leaves it on, so
  the row stays red and «У цех» can still say it that day.
- «У цех» before its moment is a trial and does not use it up.
- The routes refuse a moment that has gone by (422 «Цей час уже минув - оберіть
  пізніший час або іншу дату.») unless the row is saved switched off, or a
  one-day slot that failed could never be switched off.
- Every editor sends `play_on` back, the enable switch included. A PUT without
  the field keeps the day (a tab opened before the deploy sends none); an
  explicit `null` makes the row daily.
- Picking the day in the form switches the row on: a new row opens switched
  off, and one that has played is off as well.

## Hearing a sentence before it becomes a slot

`POST /audio/preview-text` reads one wording in the house voice and stores
**nothing** — not the slot, not the mp3, not a preview cache row. Writing an
announcement is a matter of hearing how the synthesiser reads a particular
sentence, and until 29.08.2026 the only way to find out was to save the slot,
which recorded it and made it a thing to undo.

**At which speed** (owner, 12.09.2026): the one showing in the editor. The
request carries `tempo`, so a slot's own speed is used even before the row is
saved; `null` means «як загальний» and reads at the plant-wide `speech_tempo`.
The caption under the button says which of the two it will be, and names the
plant-wide number only once the settings have loaded. The bounds are the slot
CHECK's own 60–110, refused with the CHECK's sentence before anything is
synthesised, and the button is disabled on a value outside them.

The speed is an ffmpeg `atempo` stage applied locally **after** the synthesis,
so it costs nothing extra and the preview and the saved recording are the same
filter string for the same number. What it does not do is save money: trying
three speeds is three paid calls, exactly as trying three wordings is. What it
saves is the round trip through saving, recording and un-recording a slot.

It shares the `audio_synthesis` bucket with «Озвучити»: it is the same paid
call to the same account, and unlike a voice audition it cannot be cached,
because the text is different every time.

It is also **the reason `media-src 'self' blob:` is in the CSP**. Every other
audio on this screen is a GET the browser can fetch from an `<audio src>`; this
one is a POST, so its answer arrives as a response body and can only be played
through `createObjectURL`. Under `default-src 'self'` alone the browser refuses
that outright, and the failure looks like a button that does nothing.

## Owner's setup, in order

1. **Create the GitHub Secret `ELEVENLABS_API_KEY`** (Settings → Secrets and
   variables → Actions → *New repository secret*). A **Secret**, not a
   Variable. `deploy.yml` writes it into `Backend/.env` on every deploy;
   without it the panel says so and announcements fall back to gTTS.

2. **Open MPD's port to the containers** (needs sudo, on the server):

   ```bash
   docker network inspect prometheya_prometeya-network \
     --format '{{range .IPAM.Config}}{{.Subnet}}{{end}}'   # confirm the subnet
   sudo ufw allow from 172.19.0.0/16 to any port 6600 proto tcp comment 'ERP -> MPD'
   ```

   Until this is done the «Радіо» card shows a yellow line explaining itself
   and the «Грати» buttons are disabled. Nothing else on the screen is
   affected.

3. **Deploy** (`dev` → `main`, when you decide).

4. **In the panel → «Звук»:**
   - «Налаштування»: pick a voice, leave ducking at 10% and the announcement
     loudness at 250% until you have heard one in the workshop.
   - «Розклад оголошень»: the seventeen times from the old `schedule.json` are
     already there, **switched off and unvoiced**, with draft wording. For
     each: correct the text, «Озвучити», ▶ to hear it at your desk, «У цех» to
     hear it where it lands, then switch it on. (The plant has run sixteen
     since the cutover of 29.08.2026; «sixteen» elsewhere in this file is that
     count.)

5. **Only once the new schedule has been heard working**, retire the old
   announcer:

   ```bash
   sudo systemctl disable --now factory-announcer.service
   ```

   Leave `/opt/factory_audio` in place as an archive. **Do not touch MPD, the
   watchdog or the crontab** — they are what keeps the radio playing.

Until step 5 both systems would announce, which is why the seeded slots ship
disabled.

## The PulseAudio bridge (one-time, already done on this server)

The speakers are on the **analog jack** of the factory server and belong to
the host's audio session (PipeWire, uid 1000). A container cannot see them; the
bridge is the host's socket, mounted into `backend` and `bot` by
`docker-compose.yml` — the bot needs it too, for `/shout`.

```bash
pactl info                            # works for PulseAudio and PipeWire alike
id -u                                 # the uid — 1000 here
ls /run/user/$(id -u)/pulse/native    # the socket must exist
```

If the uid is not 1000, tell compose where to look. This goes in the **root**
`.env`, not `Backend/.env` — deploys regenerate that one, and compose reads
the root file itself:

```bash
echo "PULSE_SOCKET_DIR=/run/user/1000/pulse" >> .env
docker compose up -d backend bot
```

Since «M2-20i» (03.10.2026) the backend and the bot run as uid 1000 as well, and the socket's
directory is 0700: the path alone is not enough on a host whose session runs as another uid --
build the image with that uid too (`--build-arg APP_UID=<uid>`, `Backend/Dockerfile`). The cookie,
when one is used, is mounted at `/run/pulse-cookie`: uid 1000 cannot enter `/root`.

Then check from inside the container:

```bash
docker compose exec backend pactl info
```

- `Server Name: ...` → the bridge works.
- `Connection refused` / `No such file` → wrong socket path, or the desktop
  session is not running.
- `Access denied` → classic PulseAudio wants cookie auth:

  ```bash
  echo "PULSE_COOKIE_FILE=/home/<user>/.config/pulse/cookie" >> .env
  docker compose up -d backend bot
  ```

Smoke test the whole path:

```bash
docker compose exec backend sh -c \
  "ffmpeg -hide_banner -nostdin -y -i /app/public/sounds/ding_dong.mp3 \
     -af 'volume=+8.0dB,alimiter=limit=0.97' /tmp/t.wav && paplay /tmp/t.wav"
```

## Diagnosing on the screen instead of over SSH

«Звук» ends with **«Гучномовець у цеху»** — four checks, each naming its own
repair: the PulseAudio socket, `ffmpeg`, `paplay`, and speech synthesis. This
panel exists because `/broadcast` deliberately hides its failure text (it
carries paths and socket details), so for a while the entire diagnosis
available to the owner was one red toast.

## Choosing the house voice by listening (`voice_previews`)

The voice was picked from a dropdown of names. The account carries dozens of
them, several plausible Ukrainian women among them, and the only way to hear one
was to make it the house voice, re-record a slot and play that — a paid call and
a change to what the workshop hears, per candidate. Since 27.08.2026 every voice
has a ▶ beside it.

- **One fixed sentence, `audio_pipeline.PREVIEW_TEXT`.** «Увага. Це перевірка
  голосу оголошень.» It is read to answer «чи розбірливо це буде за верстатом»,
  and a longer sample would only make the list slower to work through.
- **Bought once.** The clip is cached in `voice_previews`, keyed by the voice id
  alone — the row IS «this voice reading that line». So the first audition of a
  voice costs an ElevenLabs call and every later one costs nothing. Change the
  sentence and every cached clip becomes a lie about itself, so do not.
- **It plays in the browser of whoever pressed it, never in the workshop.** The
  slot test button is the one that goes out loud, and says so. The response is
  `audio/mpeg` off `GET /audio/voices/{id}/preview` and the panel plays it with
  `new Audio(url)` — a path, not an object URL: it is a GET the browser can
  fetch itself, and there is then nothing to revoke. (`blob:` is allowed in the
  CSP since 29.08.2026, but only `preview-text` needs it.)
- **A refusal is words next to the row.** An `<audio>` element cannot read a 503
  body, so `VoicePicker` re-asks for the same URL through the API client to find
  out what the server said. «Не налаштовано ключ ElevenLabs» is a setting
  somebody can go and fix; a button that does nothing is not.
- **Its own rate-limit bucket** (`voice_preview`, 30 per 10 min) rather than
  sharing `audio_test`: nothing here reaches the shop floor, so the limit is
  there to bound spend, not noise.
- **Gender comes from ElevenLabs' own `labels`**, translated to
  «чоловічий»/«жіночий» and simply absent when the account does not state it.
  It is a filter, not decoration: it narrows dozens of names before a single
  audition is paid for.

## The ElevenLabs character quota («К-N14», 11.09.2026)

ElevenLabs bills synthesis in characters against a monthly allowance, and when
the allowance runs out every «Озвучити», every new or edited slot and every
uncached audition fails until the reset. «Налаштування звуку» carries a meter
for it, above the voice picker:

- **Where the figure comes from.** `audio_pipeline.subscription()` →
  `GET https://api.elevenlabs.io/v1/user/subscription` with the house key →
  `character_count`, `character_limit`, `next_character_count_reset_unix`. The
  panel reads it through `GET /api/v1/audio/quota` (MANAGE_SYSTEM, its own
  rate-limit bucket `audio_quota`, 30 per 10 min).
- **Cached five minutes** in Redis under `elevenlabs:quota` (TTL 300 s), and
  never served older than that. The panel's own query cache is held to 60 s on
  purpose: the two windows add up rather than overlap, and a longer one there
  would put a figure approaching ten minutes old under a five-minute promise.
- **Fail-open to unknown, never to a figure.** No answer, a refused or
  restricted key, a missing field, a limit of zero — the panel says «Немає
  зв'язку з ElevenLabs — залишок невідомий». A failure is not cached (the next
  visit asks again) and no earlier figure stands in for the missing one. Redis
  being down only means no cache. With no key at all the meter is absent: the
  card's own sentence about the missing key already covers it.
- **Thresholds** (the owner's question 17): amber from 80 % used, red from
  95 %, and at red «Символи ElevenLabs майже вичерпані. Синтез нових оголошень
  зупиниться після вичерпання.» Judged on the server (`audio_pipeline.quota_level`);
  the panel only paints the verdict.
- **Per slot**, the schedule prints the characters one «Озвучити» of that text
  spends — «28 символів», the slot text's length in code points, as the
  server's `len(slot.text)` counts it. Characters, not money: nothing in the
  repo knows a price per character. A slot holding an uploaded recording shows
  no count; it spent none.
- **The suite never reaches the API.** `tests/test_audio_quota.py` replaces the
  shared HTTP client with one that refuses every request unless a test installs
  an answer, and swaps the Redis cache for an in-memory one.

## Known behaviour

- **The sink's master volume is never touched.** It used to be: the
  announcement ducked `@DEFAULT_SINK@` to 20% and restored a flat 100%. The
  announcement goes out of that same sink, so it was ducked too — the radio
  went quiet and nothing audible was said — and the restore overwrote whatever
  the server had been left at. What is ducked now is each **sink-input** that
  was playing before the announcement started; the announcement's own stream is
  created after that snapshot and so is never in it.
- **A stream that ends mid-announcement** is restored by an id that no longer
  exists; `pactl` returns non-zero and it is ignored. The radio being back is
  what matters, not the bookkeeping.
- **The hourly `mpc` restart at :59** re-buffers the stream, so a slot at :00
  plays while the radio is mid-reconnect. Harmless — the radio is ducked at
  that moment anyway.
- **ElevenLabs needs outbound internet.** No internet: a scheduled slot cannot
  be recorded (the words still save, and the slot is marked «Немає запису»),
  and «Колонки» falls back to gTTS, which needs the internet too.
- **A slot switched on with no recording** is skipped with a warning in the
  log rather than an exception. That is a row somebody saved while the
  synthesiser was down; the panel shows it in yellow with the retry button.
- **The default sink is whatever the host says it is**
  (`pactl get-default-sink`). If sound comes out of the wrong device, fix the
  host default, not the containers.
- **A slot due while a long recording still plays is skipped.** The dispatcher
  is one job with `max_instances=1`: while it is speaking the 13:45 slot, the
  13:46 run does not start, and a slot set for 13:46 is lost (the line then
  says «не відтворено»). Leave a long recording its own minutes.
- **One announcement at a time.** Two overlapping ones would each duck the
  radio, and the first to finish would restore a snapshot taken while the
  other was already playing. A lock in `announce_service` prevents it.
