"""Fold the generator's JSON and the server probe's CSV into one Markdown report.

    python3 scripts/loadtest/report.py --load run.json --probe probe.csv --out report.md

Numbers only. The probe rows are split by the generator's measured window
(`measured_from_utc` + `duration_s`): «before» is the baseline the probe took
before the first virtual station started, «during» is the window itself.
Standard library only, so it runs on the server, the load PC or a laptop.
"""

from __future__ import annotations

import argparse
import csv
import json
import statistics
import sys
from collections import defaultdict
from datetime import datetime, timedelta
from pathlib import Path

# Everything else on the box is the plant's own (backend, Postgres, Redis,
# nginx, bot, vault, certbot, the model worker) -- or another project's.
UNDER_TEST = ("prometheya_lt_", "prometheya_staging_")
NOT_CONTAINERS = ("host", "wifi", "prod_pg", "staging_pg")


def when(text: str) -> datetime:
    return datetime.fromisoformat(text.replace("Z", "+00:00"))


def fmt(value: float | None, digits: int = 1) -> str:
    return "–" if value is None else f"{value:.{digits}f}"


def stats_of(values: list[float]) -> tuple[float | None, float | None, float | None]:
    """(mean, max, min) of the values, or Nones."""
    if not values:
        return None, None, None
    return statistics.fmean(values), max(values), min(values)


def load_probe(path: Path) -> list[dict]:
    with path.open(encoding="utf-8", newline="") as handle:
        rows = []
        for row in csv.DictReader(handle):
            try:
                row["value"] = float(row["value"])
            except (TypeError, ValueError):
                continue
            row["at"] = when(row["ts"])
            rows.append(row)
    return rows


def route_lines(routes: dict[str, dict]) -> list[str]:
    lines = [
        "| route | n | p50 ms | p95 ms | p99 ms | max ms | statuses | KiB |",
        "|---|---:|---:|---:|---:|---:|---|---:|",
    ]
    for route, row in routes.items():
        statuses = " ".join(f"{k}:{v}" for k, v in sorted(row["status"].items()))
        lines.append(
            f"| `{route}` | {row['count']} | {fmt(row['p50_ms'])} | {fmt(row['p95_ms'])} "
            f"| {fmt(row['p99_ms'])} | {fmt(row['max_ms'])} | {statuses} "
            f"| {row['bytes'] / 1024:.0f} |"
        )
    return lines


def probe_section(rows: list[dict], start: datetime, end: datetime) -> list[str]:
    split: dict[tuple[str, str], dict[str, list[float]]] = defaultdict(
        lambda: {"before": [], "during": []}
    )
    for row in rows:
        if row["at"] < start:
            split[(row["source"], row["key"])]["before"].append(row["value"])
        elif row["at"] <= end:
            split[(row["source"], row["key"])]["during"].append(row["value"])

    def line(source: str, key: str, label: str) -> str | None:
        data = split.get((source, key))
        if data is None:
            return None
        b_mean, b_max, _ = stats_of(data["before"])
        d_mean, d_max, d_min = stats_of(data["during"])
        return (
            f"| {label} | {fmt(b_mean, 2)} | {fmt(b_max, 2)} | {fmt(d_mean, 2)} "
            f"| {fmt(d_max, 2)} | {fmt(d_min, 2)} | {len(data['during'])} |"
        )

    head = [
        "| measure | before mean | before max | during mean | during max | during min | samples |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    out = ["## The server", "", *head]
    for key, label in (
        ("load1", "load average (1 min), 4 threads"),
        ("mem_used_mib", "memory used, MiB"),
        ("mem_avail_mib", "memory available, MiB"),
        ("swap_used_mib", "swap used, MiB"),
    ):
        if (row := line("host", key, label)) is not None:
            out.append(row)

    containers = sorted({s for s, _k in split if s not in NOT_CONTAINERS})
    under_test = [c for c in containers if c.startswith(UNDER_TEST)]
    for title, names in (
        (
            "Every other container (production, not under test)",
            [c for c in containers if c not in under_test],
        ),
        ("Load-test and staging containers", under_test),
    ):
        out += ["", f"### {title}", "", *head]
        for name in names:
            for key, unit in (("cpu_pct", "CPU %"), ("mem_mib", "memory MiB")):
                if (row := line(name, key, f"`{name}` {unit}")) is not None:
                    out.append(row)

    out += ["", "### Postgres connections (client backends, by state)", "", *head]
    for source in ("prod_pg", "staging_pg"):
        for (src, key), _data in sorted(split.items()):
            if src == source and (row := line(src, key, f"{source} {key}")) is not None:
                out.append(row)

    out += ["", "### The server's uplink (`wifi`)", "", *head]
    for key, label in (
        ("signal_dbm", "signal, dBm"),
        ("link_quality", "link quality (of 70)"),
        ("tx_bitrate_mbit", "tx bit rate, Mbit/s"),
        ("rx_bitrate_mbit", "rx bit rate, Mbit/s"),
        ("rx_kbit_s", "received, kbit/s"),
        ("tx_kbit_s", "sent, kbit/s"),
    ):
        if (row := line("wifi", key, label)) is not None:
            out.append(row)
    return out


def build(load: dict, probe_rows: list[dict] | None) -> str:
    cfg = load["config"]
    start = when(cfg["measured_from_utc"])
    end = start + timedelta(seconds=float(cfg["duration_s"]))
    out = [
        "# Load test of the server and its uplink",
        "",
        f"- target: `{cfg['base']}` (staging), load PC `{cfg.get('load_host', '')}`",
        f"- measured window: {start:%Y-%m-%d %H:%M:%S} UTC, {cfg['duration_s']:.0f} s, "
        f"phase `{cfg['phase']}` (burst window {cfg['burst_window_s']:.0f} s)",
        f"- stations: {cfg['stations']} — {cfg['by_kind']}; work speed x{cfg['speed']}, "
        f"label run {cfg['run_size']}, cold assets {cfg['cold_assets']}",
        "",
        "## Requests, whole window",
        "",
        *route_lines(load["routes"]),
    ]
    for phase, routes in load.get("routes_by_phase", {}).items():
        out += ["", f"### Phase `{phase}`", "", *route_lines(routes)]

    ws = load["ws"]
    scans = load["scans"]
    accepted = scans.get("accepted", 0)
    refused = sum(v for k, v in scans.items() if k != "accepted")
    out += [
        "",
        "## WebSocket",
        "",
        f"- connects {ws['connects']}, refused handshakes {ws['refused']}, "
        f"failed handshakes {ws['handshake_failed']}, drops {ws['drops']}, "
        f"most open at once {ws['open_max']}",
        f"- close codes: {ws['close_codes'] or 'none'}",
        f"- messages received by type: {ws['messages']}",
        "",
        "## Scans and verdicts",
        "",
        f"- accepted {accepted}, refused {refused} ({scans})",
        f"- pipeline: {load['pipeline']}",
        f"- network errors (no HTTP answer): {load['net_errors'] or 'none'}",
    ]
    if load["refusals"]:
        out += ["", "| refusals | n |", "|---|---:|"]
        out += [f"| {text} | {n} |" for text, n in load["refusals"].items()]

    timeline = load.get("timeline") or []
    if timeline:
        p95s = [row["p95_ms"] for row in timeline if row["p95_ms"] is not None]
        worst = max(timeline, key=lambda row: row["p95_ms"] or 0)
        out += [
            "",
            "## Every 10 s",
            "",
            f"- requests per second: mean {statistics.fmean(r['rps'] for r in timeline):.1f}, "
            f"max {max(r['rps'] for r in timeline):.1f}",
            f"- p95 per window: median {fmt(statistics.median(p95s) if p95s else None)} ms, "
            f"worst {fmt(worst['p95_ms'])} ms at t={worst['t']} s",
            f"- windows with errors: {sum(1 for r in timeline if r['errors'])} of {len(timeline)}",
            "",
            "| t s | phase | rps | p50 ms | p95 ms | errors | ws open | scans | KiB |",
            "|---:|---|---:|---:|---:|---:|---:|---:|---:|",
        ]
        out += [
            f"| {r['t']} | {r['phase']} | {r['rps']} | {fmt(r['p50_ms'])} | {fmt(r['p95_ms'])} "
            f"| {r['errors']} | {r['ws_open']} | {r['scans_accepted']} | {r['kbytes']} |"
            for r in timeline
        ]

    if load.get("prime_routes"):
        out += ["", "## Priming (before the window, not in the numbers above)", ""]
        out += route_lines(load["prime_routes"])

    if probe_rows is not None:
        out += ["", *probe_section(probe_rows, start, end)]
    return "\n".join(out) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--load", required=True, help="the generator's JSON report")
    parser.add_argument("--probe", help="server_probe.sh's CSV")
    parser.add_argument("--out", help="the Markdown file; stdout when left out")
    args = parser.parse_args()

    load = json.loads(Path(args.load).read_text(encoding="utf-8"))
    probe_rows = load_probe(Path(args.probe)) if args.probe else None
    text = build(load, probe_rows)
    if args.out:
        Path(args.out).write_text(text, encoding="utf-8")
    else:
        sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
