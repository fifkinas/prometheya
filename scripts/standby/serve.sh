#!/bin/bash
# serve.sh -- what the primary answers the warm standby, and nothing else («И-2»).
#
# Lives on the PRIMARY as ~/standby/serve.sh and is named by one line in the
# plant user's ~/.ssh/authorized_keys (install-primary.md):
#
#   command="/home/<user>/standby/serve.sh",from="<standby address>",no-pty,
#   no-port-forwarding,no-agent-forwarding,no-X11-forwarding ssh-ed25519 ...
#
# so the standby's key runs exactly this file, and this file answers five
# verbs. Every verb only reads: none can stop, change or delete anything here.
# Anything else -- an unknown word, two words, an empty command -- is refused,
# and every call, answered or refused, goes to syslog as `standby-serve`.
#
#   dump       pg_dump of the plant's database to stdout, over the db
#              container's own socket (no password, no published port)
#   counts     rows per public table, one "table|count" line each, read right
#              after the dump so the standby can check its restore against it
#   bundle     a tar of what compose needs to start the stack and nothing of
#              what it builds: docker-compose.yml, the .env files (the vault's
#              too), the Drive keys, db_roles.sql, the project's name, the
#              certificate volume, the password vault's copy without its files,
#              SEALED to the standby's key (the rehearsal's override is the
#              standby's own -- «И-2d»; the standby's check_bundle.py refuses
#              any other member)
#   image-ids  "image id" per image the stack runs, so images cross the wire
#              only when they changed
#   images     docker save of those images to stdout
#
# Over SSH the verb comes from SSH_ORIGINAL_COMMAND and only from there: the
# forced command line passes no argument. On a standby whose PRIMARY_SSH is
# empty, pull.sh calls this file directly with the verb as $1 -- that is how
# the whole chain is rehearsed on one machine.
#
# Self-contained on purpose: it is the one file of the standby that the primary
# runs, and the whole of what the standby's key can do is readable here.
set -euo pipefail
# Bash clears -e inside $( ... ) unless told otherwise: without this, a failed
# `docker inspect` in project_dir would run on into `cd ""` and the standby would
# read that instead of the real cause.
shopt -s inherit_errexit

# The nightly backup's four flags (services/backup_job.PG_DUMP_FLAGS), so a
# standby copy restores exactly as a Drive copy does. test_standby_scripts.py
# reads this line and compares it with the Python tuple.
PG_DUMP_FLAGS=(--clean --if-exists --no-owner --no-privileges)

DB_CONTAINER=prometheya_postgres
BACKEND_CONTAINER=prometheya_backend
# The one container that reads the vault's data («В-32»); it answers with a
# copy sealed to the standby's public key, which nothing here can open.
VAULT_BACKUP_CONTAINER=prometheya_vault_backup
# The nightly backup's own role since «И-8»; the superuser until it exists.
BACKUP_ROLE=prometheya_backup

# The row count of every public table in one statement, so `counts` is one
# docker exec. Same tables as backup_job._table_counts; lib.sh carries the same
# text for the standby's side, and a test keeps the two equal.
COUNTS_SQL="SELECT table_name || '|' || (xpath('/row/c/text()', query_to_xml(format('SELECT count(*) AS c FROM public.%I', table_name), false, true, '')))[1]::text FROM information_schema.tables WHERE table_schema = 'public' AND table_type = 'BASE TABLE' ORDER BY table_name"

# Git Bash on the dev machine turns "/v" into a Windows path; docker needs it raw.
case "$(uname -s)" in MINGW*|MSYS*) export MSYS_NO_PATHCONV=1 ;; esac

if [ "${SSH_ORIGINAL_COMMAND+set}" = set ]; then
    verb="$SSH_ORIGINAL_COMMAND"
    from="${SSH_CLIENT:-?}"
    from="${from%% *}"
else
    verb="${1:-}"
    from="local"
fi

note() {
    if command -v logger >/dev/null 2>&1; then
        logger -t standby-serve -- "$*" || true
    fi
}

refuse() {
    note "refused verb='${verb:0:40}' from=$from"
    printf '[РЕЗЕРВ] Відмовлено: %s. Дозволено: dump, counts, bundle, image-ids, images.\n' "$1" >&2
    exit 2
}

case "$verb" in
    dump|counts|bundle|image-ids|images) ;;
    "") refuse "порожня команда" ;;
    *)  refuse "невідома команда" ;;
esac
note "verb=$verb from=$from"

db_env() { docker exec "$DB_CONTAINER" printenv "$1"; }

# The role to read as: the backup role when «И-8» has created it and it may
# log in, the image's superuser otherwise. Both over the container's socket,
# which the official image trusts -- no password crosses anything.
read_role() {
    local super="$1" db="$2" has
    has="$(docker exec "$DB_CONTAINER" psql -U "$super" -d "$db" -tAc \
        "SELECT 1 FROM pg_roles WHERE rolname = '$BACKUP_ROLE' AND rolcanlogin")"
    if [ "$has" = 1 ]; then echo "$BACKUP_ROLE"; else echo "$super"; fi
}

# Where the plant's compose project lives and what it is called, read off the
# running backend's own labels -- the deploy's checkout, wherever the runner
# put it. Hardcoding either would break on the day the runner moves.
project_dir() {
    docker inspect --format '{{ index .Config.Labels "com.docker.compose.project.working_dir" }}' \
        "$BACKEND_CONTAINER"
}
project_name() {
    docker inspect --format '{{ index .Config.Labels "com.docker.compose.project" }}' \
        "$BACKEND_CONTAINER"
}

# Every image the base file runs: the four the deploy builds and the three it
# pulls. A digest-pinned one (certbot) is fetched by the standby from the
# registry instead -- `docker load` does not restore a registry digest.
stack_images() {
    local dir project
    dir="$(project_dir)"
    project="$(project_name)"
    (cd "$dir" && docker compose -p "$project" -f docker-compose.yml config --images) \
        | grep -v '@sha256:' | sort -u
}

do_dump() {
    local super db role
    super="$(db_env POSTGRES_USER)"
    db="$(db_env POSTGRES_DB)"
    role="$(read_role "$super" "$db")"
    exec docker exec "$DB_CONTAINER" pg_dump -U "$role" "${PG_DUMP_FLAGS[@]}" "$db"
}

do_counts() {
    local super db role
    super="$(db_env POSTGRES_USER)"
    db="$(db_env POSTGRES_DB)"
    role="$(read_role "$super" "$db")"
    exec docker exec "$DB_CONTAINER" psql -U "$role" -d "$db" -v ON_ERROR_STOP=1 -tAc "$COUNTS_SQL"
}

do_bundle() {
    local dir project work cert_image
    dir="$(project_dir)"
    project="$(project_name)"
    work="$(mktemp -d)"
    # Expanded now: the EXIT trap runs after this function's locals are gone,
    # and under `set -u` a name it cannot see turns a good answer into status 1.
    # shellcheck disable=SC2064
    trap "rm -rf '$work'" EXIT
    chmod 700 "$work"
    mkdir -p "$work/Backend" "$work/scripts"

    # -p keeps each file's mode: Backend/.env and the Drive keys stay as
    # closed on the standby as they are here.
    cp -p "$dir/docker-compose.yml" "$work/"
    # The repo-root .env: the audio socket's paths for compose, nothing secret.
    if [ -f "$dir/.env" ]; then cp -p "$dir/.env" "$work/.env"; fi
    cp -p "$dir/Backend/.env" "$work/Backend/.env"
    if [ -d "$dir/Backend/secrets" ]; then cp -Rp "$dir/Backend/secrets" "$work/Backend/secrets"; fi
    cp -p "$dir/scripts/db_roles.sql" "$work/scripts/"
    printf '%s\n' "$project" > "$work/STANDBY_PROJECT"

    # The certificate, out of its volume, with the db's own image (busybox tar,
    # always on this machine). Missing on a box that never issued one.
    if docker volume inspect "${project}_certbot-etc" >/dev/null 2>&1; then
        cert_image="$(docker inspect --format '{{.Config.Image}}' "$DB_CONTAINER")"
        docker run --rm --network none -v "${project}_certbot-etc:/v:ro" --entrypoint tar \
            "$cert_image" -c -C /v -f - . > "$work/certbot-etc.tar"
    fi

    # The password vault («И-5a», «В-32»): its env_file (the admin token's
    # hash, the SMTP password -- as closed as Backend/.env), and a copy of its
    # data made by the `vault_backup` sidecar -- sqlite's online backup, never
    # a file copy of a database being written -- SEALED to the standby's
    # public key (core/vault_seal.py), with the meta that names its sha256 and
    # its counts. `--core`: attachments are left to the nightly Drive copy, so
    # one attached scan can never push the bundle past its 64 MB cap. The
    # sidecar prints the meta's name under /vault-backups; anything but that
    # exact shape is not read. A vault that cannot be copied -- no sidecar, no
    # key yet -- costs the bundle its vault, never the pull: the dump matters
    # more. With the copy go its signature and the sidecar's signing key
    # («И-5a-fix-2», ./vault-data.sig and ./vault-sign.pub): the standby pins
    # that key the first time and refuses a copy signed by any other.
    if [ -f "$dir/vault/.env" ]; then
        mkdir -p "$work/vault"
        cp -p "$dir/vault/.env" "$work/vault/.env"
    fi
    local meta=""
    if meta="$(docker exec "$VAULT_BACKUP_CONTAINER" python -m services.vault_backup \
        --seal-now --core 2>/dev/null)"; then
        case "$meta" in
            "") ;;
            now/vault_[0-9][0-9][0-9][0-9][0-9][0-9][0-9][0-9]-[0-9][0-9][0-9][0-9][0-9][0-9].meta.json)
                if ! docker exec "$VAULT_BACKUP_CONTAINER" cat "/vault-backups/$meta" \
                        > "$work/vault-meta.json" \
                    || ! docker exec "$VAULT_BACKUP_CONTAINER" cat \
                        "/vault-backups/${meta%.meta.json}.core.enc" > "$work/vault-data.enc" \
                    || ! docker exec "$VAULT_BACKUP_CONTAINER" cat \
                        "/vault-backups/${meta%.meta.json}.core.enc.sig" > "$work/vault-data.sig" \
                    || ! docker exec "$VAULT_BACKUP_CONTAINER" cat \
                        /vault-backups/sign.pub > "$work/vault-sign.pub"; then
                    rm -f "$work/vault-meta.json" "$work/vault-data.enc" "$work/vault-data.sig" \
                        "$work/vault-sign.pub"
                    note "bundle: the vault's sealed copy could not be read; the bundle goes without it"
                fi
                ;;
            *) note "bundle: the vault's sidecar answered an unexpected name; the bundle goes without it" ;;
        esac
    else
        note "bundle: the vault's sealed copy failed; the bundle goes without it"
    fi

    tar -c -C "$work" -f - .
}

# The image list is captured before the loop: a failing substitution inside a
# `for` list is ignored by set -e, and an empty answer would read as «nothing
# to send» rather than as the failure it is.
do_image_ids() {
    local images image id
    images="$(stack_images)"
    for image in $images; do
        # A missing image prints an empty line before failing: without the strip
        # the answer would be "<image> \nmissing", two lines the standby misreads.
        id="$(docker image inspect --format '{{.Id}}' "$image" 2>/dev/null || true)"
        id="${id//[[:space:]]/}"
        printf '%s %s\n' "$image" "${id:-missing}"
    done
}

do_images() {
    local images present=() image
    images="$(stack_images)"
    for image in $images; do
        # `docker save` of a bare repository sends every tag it holds, the
        # deploy's :previous rollback images included; the standby runs :latest.
        case "${image##*/}" in *:*) ;; *) image="$image:latest" ;; esac
        if docker image inspect "$image" >/dev/null 2>&1; then present+=("$image"); fi
    done
    exec docker save "${present[@]}"
}

case "$verb" in
    dump)      do_dump ;;
    counts)    do_counts ;;
    bundle)    do_bundle ;;
    image-ids) do_image_ids ;;
    images)    do_images ;;
esac
