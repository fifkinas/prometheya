# Shop-floor announcements — audio runbook

The «Колонки» button in the control panel (and the bot's `/shout`) synthesises
Ukrainian speech with gTTS and plays it on the speakers connected to the
factory server. The speakers are **Bluetooth** and belong to the **host's**
audio session (the same one playing the radio 24/7) — a Docker container
cannot see them directly. The bridge is the host's PulseAudio/PipeWire socket,
mounted into the `backend` and `bot` containers by `docker-compose.yml`.

Inside the containers: `mpg123` decodes the mp3 to WAV (no audio backend
needed), `paplay` sends the WAV over the socket at `--volume=65536` (full
scale for that stream), and `pactl` mutes the **streams** that were already
playing for the duration — the same bracket the scheduled break announcements
use.

## One-time setup on the server (in order)

1. **Find the audio session.** On the server, as the desktop user that owns
   the Bluetooth speakers:

   ```bash
   pactl info        # works for both PulseAudio and PipeWire ("... on PipeWire")
   id -u             # the uid — usually 1000
   ls /run/user/$(id -u)/pulse/native   # must exist — this is the socket
   ```

2. **Tell compose where the socket is.** In the repo root on the server
   (NOT `Backend/.env` — deploys regenerate that one; the root `.env` is
   read by docker-compose itself and survives deploys):

   ```bash
   echo "PULSE_SOCKET_DIR=/run/user/1000/pulse" >> .env   # your uid here
   ```

   Skip this if the uid really is 1000 — that's the built-in default.

3. **Recreate the containers** (a restart is enough — mounts changed, code
   didn't): `docker compose up -d backend bot`.

4. **Check from inside the container:**

   ```bash
   docker compose exec backend pactl info
   ```

   - `Server Name: ...` → the bridge works, go to step 5.
   - `Connection refused` / `No such file` → the socket path in step 2 is
     wrong, or the desktop session isn't running.
   - `Access denied` → the server demands cookie auth (classic PulseAudio).
     Point compose at the real cookie and repeat:

     ```bash
     echo "PULSE_COOKIE_FILE=/home/<user>/.config/pulse/cookie" >> .env
     docker compose up -d backend bot
     ```

5. **Smoke test the whole path:**

   ```bash
   docker compose exec backend sh -c \
     "mpg123 -q -w /tmp/t.wav /app/public/sounds/ding_dong.mp3 && paplay /tmp/t.wav"
   ```

   You should hear the chime on the shop-floor speakers. Then press
   «Колонки» in the control panel.

## Known behaviors

- **Bluetooth speaker dropped** → the sink disappears from
  `pactl list sinks short`; playback fails with the Ukrainian toast about the
  audio system. Re-pair/power the speaker; nothing needs restarting on our side.
- **gTTS needs outbound internet** (Google Translate TTS). No internet → the
  synthesis step fails; the toast says so.
- The default sink is whatever the host considers default
  (`pactl get-default-sink`). If announcements come out of the wrong device,
  fix the host default, not the containers.
- **The sink's volume is never touched.** It used to be: the announcement
  ducked `@DEFAULT_SINK@` to 20% and restored a flat 100%. The announcement
  goes out of that same sink, so it was ducked to 20% too — the radio went
  quiet and nothing audible was said — and the restore overwrote whatever
  volume the server had been left at. What is muted now is each `sink-input`
  that `pactl list short sink-inputs` reported **before** playback started;
  the announcement's own stream is created after that snapshot and so is never
  in it. Exactly those ids are unmuted afterwards, including when playback
  failed half way.
- **A stream that ends during an announcement** is unmuted by id that no longer
  exists; `pactl` returns non-zero and it is ignored, which is correct — the
  radio being back is what matters, not the bookkeeping.
