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
   (EBU R128, `linear=true`). This is the audibility fix; see below.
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
     hear it where it lands, then switch it on.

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
  `new Audio(url)` — not an object URL, because the CSP in `nginx-ssl.conf` has
  no `media-src` and `blob:` would be refused under `default-src 'self'`.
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
- **One announcement at a time.** Two overlapping ones would each duck the
  radio, and the first to finish would restore a snapshot taken while the
  other was already playing. A lock in `announce_service` prevents it.
