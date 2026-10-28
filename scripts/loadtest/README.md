# Load test: virtual station PCs against staging

What it answers and what it cannot: `docs/network-100.md`, «Load test of the
server and its uplink». This file is the procedure.

| File | Runs on | Does |
|---|---|---|
| `setup.sh` | the plant server | `up`: a fresh staging copy of the live data, the plant's backend in QUARANTINE and the plant's nginx on `192.168.0.109:8180`, the `lt_*` tables, the kiosk cookie. `status`. `down`: all of it removed, volumes and secrets included |
| `docker-compose.loadtest.yml` | the plant server | the stack `setup.sh` starts (project `prometheya-loadtest`); the header says why each wall is there |
| `stations_load.py` | the load PC (station-1) | `unlock` mints the kiosk cookie; `run` drives N virtual stations and writes a JSON report and a one-screen summary |
| `server_probe.sh` | the plant server | every 10 s: `docker stats`, load, memory, swap, Postgres connections, the Wi-Fi link and its byte rates, into a CSV |
| `report.py` | anywhere | the JSON and the CSV folded into one Markdown report |

Standard library only: station-1 has Python 3.13 and no pip, and nothing is
installed anywhere.

## Never production

- The generator has no default target: `--base` is required, and the only
  value this procedure ever gives it is the staging port `http://192.168.0.109:8180`.
  Production is 80/443/3000 and loopback 8000; nothing here binds or calls them.
- The staging backend reads no `.env`, runs with `QUARANTINE=1`, signs with a
  JWT key minted for the run, and sits on an `internal: true` Docker network:
  it can reach the staging Postgres, its own Redis and its nginx, nothing else
  (no printer on 9100, no Telegram, no Drive). Checked on 28.10.2026 from inside
  the container: `192.168.0.1:80`, `1.1.1.1:443`, `api.telegram.org`,
  `192.168.0.245:22` all refused.
- Every write goes to the staging copy. The only thing production shares is
  the server's CPU, disk and Wi-Fi while the test runs.

## The run

On the plant server, from an unpacked copy of `dev` (the scripts; the backend under test is the plant's own image whatever the copy holds) — **never** the runner's
workspace (`~/actions-runner/_work/...` is production; `setup.sh` refuses it):

```bash
mkdir -p ~/loadtest/repo
# from a checkout: git archive origin/dev | ssh svob@plant 'tar -x -C ~/loadtest/repo'
cd ~/loadtest/repo
scripts/loadtest/setup.sh up        # ~1 min; prints the containers and the cookie path
```

Copy the generator and the cookie to the load PC (the cookie is a staging
cookie: worthless against production, still not for printing):

```bash
scp -o ProxyJump=svob@plant scripts/loadtest/stations_load.py svob@station-1:loadtest/
ssh svob@plant 'cat ~/loadtest/run/kiosk_cookie' | \
  ssh -J svob@plant svob@station-1 'umask 077; cat > ~/loadtest/kiosk_cookie'
```

Start the probe two minutes before the generator, so the report has a baseline:

```bash
# server
nohup ~/loadtest/repo/scripts/loadtest/server_probe.sh ~/loadtest/run/probe.csv 1500 10 >/dev/null 2>&1 &
# station-1, two minutes later
cd ~/loadtest && python3 stations_load.py run --base http://192.168.0.109:8180 \
  --cookie-file kiosk_cookie --stations 200 --duration 900 --phase both --report full.json
```

Then fold the two:

```bash
python3 report.py --load full.json --probe probe.csv --out full.md
```

And put it away the same evening — the staging volume is a full copy of every
wage and name in the plant:

```bash
cd ~/loadtest/repo && scripts/loadtest/setup.sh down
```

## The knobs

| Flag | Default | Meaning |
|---|---|---|
| `--stations` | 200 | split by `--mix` (largest remainder, at least one of each kind) |
| `--mix` | `assembly=60,welding=60,soldering=60,testing=20` | also the ceiling: `setup.sh up` creates exactly these tables (`LT_ASSEMBLY` & co.) |
| `--phase` | `both` | `burst`: every page loads within `--burst-window` and the assembly benches print their first run, then the test ends one poll later. `steady`: the pages are already up (no page load), work from the first minute. `both`: the burst, then work until `--duration` |
| `--burst-window` | 120 s | the morning: all pages load within it, uniformly spread |
| `--duration` | 900 s | the measured window, burst included |
| `--speed` | 1 | divides every work interval (scans, verdicts, runs); never the 30 s poll, the 60 s beat or the socket timers |
| `--run-size` | 20 | labels per assembly run |
| `--cold-assets` | off | every script and stylesheet `index.html` names, per station — the first boot of a new PC, not a morning (the service worker serves those from cache) |
| `--no-prime` | off | skip the unmeasured priming: a run and eight scans per assembly table, four welds per welding table, two solders per soldering table, so no table starts with nothing to scan |

The rhythm at `--speed 1`: welding one pack per 4.5 min per table, assembly
the same, soldering a burst of seven every 31.5 min per table (2–6 s apart),
testing one verdict per 1.5 min per table, every interval with ±30 % jitter.

## Reading the summary

`p50/p95/p99` are per route, over answered requests; status `0` is no answer
at all (refused, reset, timeout — the kind is under «network errors»). «ws
drops» is a socket the server or the network ended mid-run; «refused» is a
handshake answered with anything but 101. A scan «refused» is a 4xx from the
route with its sentence under «refusals» — `starved_*` in the pipeline line is
a table that found no pack to scan, which is the harness, not the server.
