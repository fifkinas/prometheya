#!/usr/bin/env bash
# The server's side of a load test: one row group every INTERVAL seconds.
#
#   scripts/loadtest/server_probe.sh probe.csv            # until Ctrl-C
#   scripts/loadtest/server_probe.sh probe.csv 1200 10    # 20 min, every 10 s
#
# Run on the plant server, started a minute or two BEFORE the generator so the
# report has a baseline to compare against. Read-only everywhere: `docker
# stats`, /proc, `iw`/`iwconfig`, and a SELECT on pg_stat_activity in both
# Postgres containers (the plant's own reads its credentials from its own
# environment, inside the container). Long format, one value per line:
#
#   ts,t,source,key,value
#   2026-10-28T15:30:10Z,10,prometheya_backend,cpu_pct,3.21
#
# Sources: `host` (load, memory, swap), every running container (cpu_pct,
# mem_mib), `staging_pg` / `prod_pg` (connections by state), `wifi` (signal,
# bit rates, link quality, rx/tx kbit/s from /proc/net/dev). scripts/loadtest/
# report.py folds it with the generator's JSON.
set -uo pipefail

OUT="${1:?usage: server_probe.sh OUT.csv [seconds, 0 = until Ctrl-C] [interval]}"
DURATION="${2:-0}"
INTERVAL="${3:-10}"
IFACE="${LT_IFACE:-wlp1s0}"
STAGING_PG=prometheya_staging_postgres
PROD_PG=prometheya_postgres

printf 'ts,t,source,key,value\n' > "$OUT"
START=$(date +%s)

net_bytes() { awk -v dev="$IFACE:" '$1 == dev { print $2, $10 }' /proc/net/dev; }

to_mib() {
    # docker's "298.8MiB" / "1.2GiB" / "512KiB" / "12B" into MiB.
    awk -v v="$1" 'BEGIN {
        n = v + 0; u = v; sub(/^[0-9.]+/, "", u)
        if (u == "GiB") n *= 1024; else if (u == "KiB") n /= 1024; else if (u == "B") n /= 1048576
        printf "%.1f", n }'
}

read -r PREV_RX PREV_TX <<< "$(net_bytes)"
PREV_T=$START

while :; do
    NOW=$(date +%s)
    T=$((NOW - START))
    TS=$(date -u +%Y-%m-%dT%H:%M:%SZ)
    emit() { printf '%s,%s,%s,%s,%s\n' "$TS" "$T" "$1" "$2" "$3" >> "$OUT"; }

    read -r L1 _ < /proc/loadavg
    emit host load1 "$L1"
    read -r MEM_USED MEM_AVAIL <<< "$(free -m | awk '/^Mem:/ { print $3, $7 }')"
    emit host mem_used_mib "$MEM_USED"
    emit host mem_avail_mib "$MEM_AVAIL"
    emit host swap_used_mib "$(free -m | awk '/^Swap:/ { print $3 }')"

    while IFS='|' read -r NAME CPU MEM; do
        [ -n "$NAME" ] || continue
        emit "$NAME" cpu_pct "${CPU%\%}"
        emit "$NAME" mem_mib "$(to_mib "${MEM%% /*}")"
    done < <(docker stats --no-stream --format '{{.Name}}|{{.CPUPerc}}|{{.MemUsage}}' 2>/dev/null)

    QUERY="SELECT coalesce(state, 'none'), count(*) FROM pg_stat_activity WHERE backend_type = 'client backend' GROUP BY 1"
    if docker inspect "$STAGING_PG" >/dev/null 2>&1; then
        while IFS='|' read -r STATE COUNT; do
            [ -n "$STATE" ] && emit staging_pg "conn_${STATE// /_}" "$COUNT"
        done < <(docker exec "$STAGING_PG" psql -U staging -d prometheya_staging -tA -c "$QUERY" 2>/dev/null)
    fi
    while IFS='|' read -r STATE COUNT; do
        [ -n "$STATE" ] && emit prod_pg "conn_${STATE// /_}" "$COUNT"
    done < <(docker exec "$PROD_PG" sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -tA -c "$1"' sh "$QUERY" 2>/dev/null)

    if command -v iw >/dev/null 2>&1; then
        LINK=$(iw dev "$IFACE" link 2>/dev/null)
        emit wifi signal_dbm "$(awk '/signal:/ { print $2 }' <<< "$LINK")"
        emit wifi tx_bitrate_mbit "$(awk '/tx bitrate:/ { print $3 }' <<< "$LINK")"
        emit wifi rx_bitrate_mbit "$(awk '/rx bitrate:/ { print $3 }' <<< "$LINK")"
    elif command -v iwconfig >/dev/null 2>&1; then
        LINK=$(iwconfig "$IFACE" 2>/dev/null)
        emit wifi signal_dbm "$(sed -n 's/.*Signal level=\(-\?[0-9]*\).*/\1/p' <<< "$LINK")"
        emit wifi tx_bitrate_mbit "$(sed -n 's/.*Bit Rate=\([0-9.]*\).*/\1/p' <<< "$LINK")"
        emit wifi link_quality "$(sed -n 's/.*Link Quality=\([0-9]*\)\/\([0-9]*\).*/\1/p' <<< "$LINK")"
    fi
    read -r RX TX <<< "$(net_bytes)"
    DT=$((NOW - PREV_T))
    if [ "$DT" -gt 0 ] && [ -n "${RX:-}" ]; then
        emit wifi rx_kbit_s "$(( (RX - PREV_RX) * 8 / 1000 / DT ))"
        emit wifi tx_kbit_s "$(( (TX - PREV_TX) * 8 / 1000 / DT ))"
    fi
    PREV_RX=$RX PREV_TX=$TX PREV_T=$NOW

    if [ "$DURATION" -gt 0 ] && [ "$T" -ge "$DURATION" ]; then break; fi
    SPENT=$(( $(date +%s) - NOW ))
    [ "$SPENT" -lt "$INTERVAL" ] && sleep $((INTERVAL - SPENT))
done
