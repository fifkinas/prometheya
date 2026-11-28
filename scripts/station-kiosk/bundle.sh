#!/bin/bash
# bundle.sh -- the folder setup.sh runs from (item «СК-11», 24.10.2026), built
# on a developer machine from a checkout of this repository.
#
#     bash scripts/station-kiosk/bundle.sh [--tar] [OUT_DIR]     # from the repo root
#     scp -r OUT_DIR/prometheya-station svob@192.168.0.<n>:~/
#     ssh -t svob@192.168.0.<n> 'sudo bash ~/prometheya-station/setup.sh'
#
# OUT_DIR defaults to $TMPDIR (or /tmp); the folder is OUT_DIR/prometheya-station,
# and --tar also writes OUT_DIR/prometheya-station.tar.gz beside it.
#
# The list below is the whole bundle, file by file -- nothing is picked up by a
# glob, so nothing from Backend/secrets or an .env can ride along. Every file is
# copied with its carriage returns stripped: a Windows checkout hands the
# working tree CRLF, and a CR after `#!/bin/bash` or at the end of a unit line
# is a PC that does not start (.gitattributes says why).
set -euo pipefail

die() { printf 'STOPPED: %s\n' "$*" >&2; exit 1; }

TAR=0
OUT_BASE=""
while [ $# -gt 0 ]; do
    case "$1" in
        --tar)     TAR=1 ;;
        -h|--help) sed -n '2,16p' "$0"; exit 0 ;;
        -*)        die "unknown option $1" ;;
        *)         OUT_BASE="$1" ;;
    esac
    shift
done
OUT_BASE="${OUT_BASE:-${TMPDIR:-/tmp}}"

ROOT="$(git rev-parse --show-toplevel 2>/dev/null || pwd)"
[ -f "$ROOT/docker-compose.yml" ] || die "run it from a checkout of the repository (no docker-compose.yml under $ROOT)"

# published path : source path, relative to the repo root
FILES=(
    "setup.sh:scripts/station-kiosk/setup.sh"
    "station-kiosk.service:scripts/station-kiosk/station-kiosk.service"
    "robustness.sh:scripts/station-kiosk/robustness.sh"
    "touch-egalax.sh:scripts/station-kiosk/touch-egalax.sh"
    "install.md:scripts/station-kiosk/install.md"
    "station-agent/bootstrap.sh:scripts/station-agent/bootstrap.sh"
    "station-agent/agent.py:Backend/station_agent/agent.py"
    "station-agent/release_signers:Backend/station_agent/release_signers"
    "station-agent/prometheya-agent:scripts/station-agent/prometheya-agent"
    "station-agent/prometheya-print-agent.service:scripts/station-agent/prometheya-print-agent.service"
    "station-agent/agent.toml.example:scripts/station-agent/agent.toml.example"
    "station-agent/99-godex.rules:scripts/station-agent/99-godex.rules"
    "station-agent/50-prometheya-agent.rules:scripts/station-agent/50-prometheya-agent.rules"
    "station-agent/install.md:scripts/station-agent/install.md"
)

OUT="$OUT_BASE/prometheya-station"
MARK="$OUT/BUNDLE.txt"
if [ -e "$OUT" ] && [ ! -f "$MARK" ] && [ -n "$(ls -A "$OUT" 2>/dev/null)" ]; then
    die "$OUT exists and is not a bundle this script made -- name another OUT_DIR"
fi
mkdir -p "$OUT/station-agent"

for entry in "${FILES[@]}"; do
    dst="${entry%%:*}"
    src="${entry#*:}"
    [ -f "$ROOT/$src" ] || die "$src is missing from the checkout"
    tr -d '\r' < "$ROOT/$src" > "$OUT/$dst"
    case "$dst" in
        *.sh|station-agent/prometheya-agent) chmod 0755 "$OUT/$dst" ;;
        *)                                   chmod 0644 "$OUT/$dst" ;;
    esac
done

{
    printf 'prometheya-station, built by scripts/station-kiosk/bundle.sh\n'
    printf 'commit %s\n' "$(git -C "$ROOT" rev-parse --short HEAD 2>/dev/null || printf unknown)"
    printf 'built  %s\n' "$(date '+%Y-%m-%d %H:%M %z')"
    dirty="$(git -C "$ROOT" status --porcelain -- scripts/station-kiosk scripts/station-agent Backend/station_agent 2>/dev/null || true)"
    if [ -n "$dirty" ]; then
        printf 'uncommitted changes were bundled:\n%s\n' "$dirty"
    fi
    printf '\nOn the PC: sudo bash ~/prometheya-station/setup.sh [--enrol] [--dry-run] [--reboot]\n'
} > "$MARK"

printf 'Bundle: %s (%s files)\n' "$OUT" "${#FILES[@]}"
if [ "$TAR" = 1 ]; then
    # Relative names from inside OUT_DIR: GNU tar reads `C:/...` as host:path.
    (cd "$OUT_BASE" && tar -czf prometheya-station.tar.gz prometheya-station)
    printf 'Tar:    %s\n' "$OUT_BASE/prometheya-station.tar.gz"
fi
printf 'Next:   scp -r %s svob@192.168.0.<n>:~/\n' "$OUT"
printf "        ssh -t svob@192.168.0.<n> 'sudo bash ~/prometheya-station/setup.sh'\n"
