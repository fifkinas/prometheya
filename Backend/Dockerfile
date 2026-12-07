# The 3D-model compression tool («Р-25»), built in a stage of its own and
# copied into the Python image below. The worker (`services/model_worker.py`)
# runs the same seven `gltf-transform` passes as scripts/model-pipeline/prepare.sh,
# pinned to the same version (`core/model_passes.CLI_VERSION`), so a model the
# server compresses is the model the owner's PC would have made.
#
# Installed here, at build, and never at run time: no `npx`, no registry and no
# download on the plant. sharp (the resize and WebP passes) brings its own
# prebuilt libvips for linux-x64 glibc, so nothing else is needed beside node.
#
# Node 24 on trixie, not the 20 on bookworm the design named (04.10.2026): 20
# reached end of life on 30.04.2026, and the Python image below is Debian trixie
# (glibc 2.41) -- the binary and its native modules are copied across, so the
# two stages share one Debian release. The CLI asks for node >= 20.
FROM node:24-trixie-slim AS gltf
RUN npm install --global --no-audit --no-fund @gltf-transform/cli@4.5.0

# The official slim Python image
FROM python:3.11-slim

# The Postgres client major MUST match the server major in docker-compose.yml
# (postgres:15-alpine). This used to be an unpinned `postgresql-client`, which
# resolves to whatever the base image's Debian ships -- 17 today. A newer client
# dumps an older server perfectly well, so nothing ever looked wrong; but
# pg_dump 17 writes `SET transaction_timeout = 0;` into the prologue, that
# parameter does not exist before PostgreSQL 17, and the nightly backup was
# therefore unrestorable into the database it came from. The restore is the half
# nobody runs, so it went unnoticed until it was tested.
#
# Pin to the server, not to the base image: a dump taken by the older client
# restores into that version AND into any later one, which is the direction a
# recovery actually needs.
ARG PG_MAJOR=15
RUN apt-get update && apt-get install -y --no-install-recommends curl gnupg \
    && curl -fsSL https://www.postgresql.org/media/keys/ACCC4CF8.asc \
       | gpg --dearmor -o /usr/share/keyrings/pgdg.gpg \
    && echo "deb [signed-by=/usr/share/keyrings/pgdg.gpg] https://apt.postgresql.org/pub/repos/apt $(. /etc/os-release && echo $VERSION_CODENAME)-pgdg main" \
       > /etc/apt/sources.list.d/pgdg.list \
    && apt-get update \
    && apt-get install -y --no-install-recommends "postgresql-client-${PG_MAJOR}" \
    && apt-get purge -y gnupg && apt-get autoremove -y \
    && rm -rf /var/lib/apt/lists/*

# System dependencies (tzdata is what makes ZoneInfo and local time work).
# pulseaudio-utils serves the shop-floor announcements: paplay/pactl talk to
# the HOST's PulseAudio over the socket mounted in docker-compose.yml — the
# speakers belong to the host's audio session and are unreachable any other way
# (docs/audio-runbook.md).
#
# mpg123 used to be the decoder in front of paplay. ffmpeg took that over on
# 28.08.2026, because the decode is where the announcement is made louder than
# its recording and mpg123 has no limiter to do it safely. mpg123 is still
# installed so the change is one line to revert; drop it once the loudness has
# lived on the plant's speakers for a while.
#
# fonts-dejavu-core is what the big labels are drawn with (services/label_render.py).
# It is here rather than vendored into the repo because DejaVu Sans is the one
# font in Debian's base set that carries «і», «ї», «є» and «ґ» — and a label
# missing a glyph does not fail, it prints a box.
#
# ffmpeg is the loudness stage, and the reason announcements can be heard at
# all. A synthesised phrase arrives at about -13 LUFS; the radio it has to
# carry over is broadcast-compressed and sits ten decibels louder, so the words
# were lost — and multiplying the file's volume by ten, which is what was tried
# instead, clipped it to +51 dBTP («звук как из бочки», owner, 25.08.2026).
# `loudnorm` is EBU R128 done properly: measure the file, then apply one gain
# behind a true-peak limiter (services/audio_pipeline.py). The same binary then
# applies `audio_settings.announce_gain` on the way to the speaker, behind a
# limiter of its own (services/broadcast_service.py).
RUN apt-get update \
    && apt-get install -y --no-install-recommends tzdata mpg123 pulseaudio-utils \
       ffmpeg fonts-dejavu-core \
    && rm -rf /var/lib/apt/lists/*
ENV TZ=Europe/Kyiv

# Working directory
WORKDIR /app

# PYTHONPATH is what keeps `from core...` and `from api...` resolving
ENV PYTHONPATH=/app

# Dependencies first, so a code change does not rebuild this layer
COPY requirements.txt .
# rembg 2.0.86 (21.10.2026) declares pillow<14; the override and --no-deps of 22.10.2026 are gone.
RUN pip install --no-cache-dir -r requirements.txt

# The background-removal weights, downloaded ONCE, here, into the image.
#
# rembg fetches its model on first use and caches it under $U2NET_HOME. Left to
# do that at runtime it would mean the first photograph an HR manager uploads
# hangs for a minute while a container on factory Wi-Fi pulls 176 MB — and
# fails outright the day the plant's uplink is down, which is a day the rest of
# the system keeps working. Baked in, the cut-out is offline: a worker's
# photograph never leaves the building and neither does a request about it.
#
# U2NET_HOME is set rather than left to default to ~/.u2net so the path did not
# move when the image stopped running as root (below): the weights stay where
# root downloaded them, and the process only reads them.
#
# `u2net_human_seg` and not the general `u2net`: it is trained on people, and
# the subject here is always a person against a workshop wall.
#
# The chmod is in the same layer on purpose. The download lands as root with
# mode 0600, and the process is not root (below): on the bench of 03.10.2026
# the model failed to load with errno 13, and the upload carried on WITHOUT the
# cut-out -- «зберігаємо як є», a warning in the log and nothing on screen. A
# chmod in a later layer would copy the 176 MB file into the image a second time.
ENV U2NET_HOME=/opt/u2net
RUN python -c "from rembg import new_session; new_session('u2net_human_seg')" \
    && chmod -R a+rX "${U2NET_HOME}"

# node and the pinned gltf-transform from the stage at the top («Р-25»), ≈ 200 MB
# on the image and nothing at run time. Only `model_worker` ever calls it; the
# API and the bot share the image and never start it. After the two heavy layers
# above, so a new CLI version does not re-download the weights.
#
# The bin link is made here rather than copied: it is a relative symlink into
# node_modules in the stage, and `--version` below is what proves the copy runs
# -- a node binary or a sharp module that cannot load fails the build, not the
# first upload on the plant.
COPY --from=gltf /usr/local/bin/node /usr/local/bin/node
COPY --from=gltf /usr/local/lib/node_modules /usr/local/lib/node_modules
RUN ln -s /usr/local/lib/node_modules/@gltf-transform/cli/bin/cli.js /usr/local/bin/gltf-transform \
    && gltf-transform --version

# The process user («M2-20i», 03.10.2026). As root, anything that reached this
# process was root on the host too: /dev is mounted (read-only, yet the
# printers are written through it), and an RCE in the API would have run as
# the machine's owner.
#
# uid 1000 is not a free choice. It is the plant's own login, whose PipeWire
# socket the announcements play through, and the socket's directory
# /run/user/1000/pulse is 0700 -- no other uid reaches it (docs/audio-runbook.md).
# Group `lp` is gid 7 here and on the plant's Ubuntu alike: the printer nodes
# are crw-rw-rw- by the udev rule today, and the group keeps them writable if a
# node is ever created with the kernel's default 0660 instead.
#
# Created after the two heavy layers above, so a change here does not
# re-download the weights or reinstall the dependencies.
ARG APP_UID=1000
ARG APP_GID=1000
RUN groupadd --gid "${APP_GID}" app \
    && useradd --uid "${APP_UID}" --gid "${APP_GID}" --groups lp \
       --create-home --shell /usr/sbin/nologin app
ENV HOME=/home/app

# numba (pymatting, under rembg) writes its compiled functions beside the
# package source unless told otherwise, and site-packages belong to root. The
# cache is a speed-up and was lost with every recreated container before too.
ENV NUMBA_CACHE_DIR=/tmp/numba-cache

# Then the backend source -- owned by root and only readable by the process,
# which therefore cannot rewrite its own code.
COPY . .

# The migration script has to be executable (git does not keep +x on Windows).
# logs/ is excluded from the build context (.dockerignore) and arrives as a
# volume; the directory exists in the image so a container started without the
# volume still has somewhere to write.
#
# The model spool («Р-25») is created here, owned by the process user, because
# a named volume mounted over an existing directory starts with that
# directory's owner: the `model_spool` volume then belongs to `app` from its
# first mount, with no root-owned directory and no deploy step to chown it.
# /vault-backups («В-32») the same way: the `vault_backups` volume the sidecar
# writes and the backend reads starts as `app`'s, and /sign («И-5a-fix-2») too:
# the `vault_sign` volume where the sidecar keeps its signing key, closed to
# everyone else. /run/waker («ПГ-3a») the same way: the `waker_sock` volume
# holds the one socket the backend asks `waker` through, owned by `app` and
# shut to every other user. /var/spool/prometheya/backups («И-13») is the model
# spool's twin: the `backup_spool` volume where a sealed copy Drive did not take
# waits is `app`'s from its first mount, and shut to everyone else.
# /var/lib/prometheya/request_media («ЗК-1») the same way: the `request_media`
# volume holding the photos and videos of workers' «Звернення».
RUN chmod +x /app/prestart.sh \
    && install -d -o app -g app /app/logs \
    && install -d -o app -g app /var/spool/prometheya/models \
    && install -d -o app -g app -m 700 /var/spool/prometheya/backups \
    && install -d -o app -g app -m 700 /var/lib/prometheya/request_media \
    && install -d -o app -g app /vault-backups \
    && install -d -o app -g app -m 700 /sign \
    && install -d -o app -g app -m 750 /run/waker

# The site's version (docs/ci.md, "The site's version"), last so a new number
# rebuilds only these two thin layers. The deploy job passes both; a local build
# says `dev`. /app/VERSION is the same number for whoever opens a shell here.
ARG APP_VERSION=dev
ARG APP_BUILT_AT=
ENV APP_VERSION=${APP_VERSION} APP_BUILT_AT=${APP_BUILT_AT}
RUN printf '%s\n' "$APP_VERSION" > /app/VERSION

USER app

# The port FastAPI listens on
EXPOSE 8000

# Migrations are applied before the server starts.
# NO --workers: APScheduler runs in-process — N workers would run N
# schedulers and every scheduled job (17:40 export, backups) N times.
#
# --ws-max-size: uvicorn's default is 16 MB per websocket frame, and /ws is
# open to anything on the plant LAN before any cookie is checked, so a single
# machine could hand the process 16 MB at a time for as long as it liked. The
# value sits ABOVE the application's own WS_MAX_MESSAGE_BYTES (64 KiB) on
# purpose: a frame between the two is refused by the endpoint, where the reason
# reaches the log, instead of being dropped silently by the protocol layer.
ENTRYPOINT ["/app/prestart.sh"]
CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000", "--ws-max-size", "262144"]
