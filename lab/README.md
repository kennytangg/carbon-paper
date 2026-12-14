# lab/: the live map lab and distributed systems demo (lab.nusacarbon.com)

A public, hands-on demo for two courses. The **map lab** (`/`) runs the paper's frozen estimation method on real
satellite data for any box drawn on the map (Research Methodology), and that scan is computed by the job cluster
in `distributed/` with leases, failure detection and a content-addressed result store (Distributed Systems). The
**live page** (`/lab/`) runs the fixed benchmark job: visitors SIGKILL workers, the coordinator and Raft replicas,
tamper with a replica's disk, and watch detection, re-leasing, WAL recovery, leader election and the audit.

It is separate from NusaCarbon production (www.nusacarbon.com): its own container and processes, no shared
database or network path. It shares one thing: the read-only Earth Engine service account key (see Deploy). The
only external services are Earth Engine (the workers, during a scan) and the EOX satellite tiles (the browser).

## How it works

```
 browser ──HTTPS──> Caddy (polynusa-edge) ──> 127.0.0.1:3185 ──> container nusacarbon-lab
                                                                   python -m lab.controller   (port 8080)
                                                                   ├─ static dashboard (dashboard/out): / (map), /lab/ (live), /systems/, /research/
                                                                   ├─ /lab-api/*  (JSON + Server-Sent Events)
                                                                   ├─ coordinator    127.0.0.1:18700  (distributed.cluster)
                                                                   ├─ workers w00..w03                 (distributed.cluster)
                                                                   ├─ ledger launcher 127.0.0.1:18710 (distributed.ledger.launcher up --admin --allow-tamper)
                                                                   └─ replicas n1..n3 127.0.0.1:18711..18713
```

* **One controller, real processes.** `lab/controller` starts every piece as a child OS process and supervises it.
  Kills are real SIGKILLs. The coordinator runs with a 3 s lease TTL, 1 s heartbeats and a 0.1 s sweep, so a
  dead worker is declared dead 2 to 3.1 s after the kill. The ledger uses the `lan` timing profile (election
  timeout 300 to 600 ms).
* **Jobs.** A fixed list of 203 tasks (whole plots from `distributed/bench/tasks_win90.json`, sample seed 7),
  trace workload with the measured Planetary Computer durations x 0.017 and a fixed seed, so every job has the
  same task sizes and the policies compare directly (about 45 s for affinity, 75 s for tile and ring). Each job
  gets fresh worker processes (cold scene caches), as in the benchmarks. One job at a time.
* **Map scans.** `POST /lab-api/scan {"bbox"}` snaps the box to a global grid of 0.0009 degree cells (about
  100 m; the model reads a 1 ha circle at each centre), checks it (Indo-Malaya only, lon 94 to 141.5 and lat -11.5
  to 7.5, where mu is calibrated; 2 x 2 to 10 x 10 cells) and submits one task per aligned 2 x 2 block with the
  `frozen` workload (`estimation/frozen_cells.py`, model in `lab/frozen_model/`), policy affinity and
  `reuse_results`. Task ids are deterministic (and name the model and the year), so the same box gives the same
  task keys and a second scan is served from the store with no Earth Engine call. Workers are not refreshed for
  scans: the model loads once per worker process. Scan results are also copied to `<data>/scan-store`, which
  survives coordinator generations and container restarts and seeds every new generation's store.
  `GET /lab-api/scan/{job}/cells` gives each block's status (pending, leased by wXX, done by wXX in N s, from store)
  and each cell's values; the page follows the same SSE stream for leases, re-issues and deaths.
* **Kills are not reported to the scheduler.** As in the benchmark harness, a worker or coordinator kill is
  posted to `/api/admin/kills` for the measurement view only (`detect_s`, `first_relet_s`, `downtime_s`); the
  coordinator's failure detector has to notice the silence itself. A killed coordinator is restarted after 2 s on
  the same data directory and replays its write-ahead log.
* **Ledger writes.** "Write N" signs a real protocol epoch with the cluster's demo keys (seal, N - 2 commits,
  reveal) through `distributed.ledger.client.LedgerClient`. The keys live in the controller's data directory and
  are never served.
* **Tamper.** Flips one hex digit of a committed `commit_left_grid` entry's prediction digest on a follower's
  disk through the replica's `/admin/tamper` (index and term unchanged), then runs the launcher's online audit.
* **Events.** The controller holds one SSE connection to the coordinator and one to each replica, merges them with
  its own action events into one numbered stream (`/lab-api/events`, resumable with `Last-Event-ID`) and pushes a
  state snapshot every second, so a viewer needs exactly one connection.
* **Secrets.** The coordinator runs with a random bearer token generated at start (`DS_TOKEN`), held only by the
  controller and the workers. Replica admin endpoints are reachable only inside the container.

## Safety of the public demo

| Guard | Value |
|---|---|
| per-address rate limit on actions | burst 8, then 12 a minute (X-Real-IP from Caddy) |
| per-address rate limit on reads | burst 120, 5 a second |
| shared cooldown on destructive actions (kills, restarts, tamper) | 3 s for everybody |
| ledger writes | N from 1 to 50, one batch at a time, 2 s shared cooldown |
| reset demo | at most once a minute |
| jobs | one at a time (scans and trace jobs together), fixed task list, dropped after 300 s; fresh coordinator data directory every 20 jobs |
| map scans | Indo-Malaya only, 2 x 2 to 10 x 10 cells; per address one scan every 20 s and 20 an hour; at most 400 freshly computed cells an hour for everybody (store hits are free) |
| auto-heal | a killed worker or replica restarts after 20 s; with most replicas down the oldest one after 10 s; a coordinator that exits by itself after 3 s |
| refusals | the last running worker or replica cannot be killed |
| tamper | once per ledger; the ledger resets itself 180 s later |
| growth | ledger reset past 20,000 log entries; full reset past 400 MB of data; child logs truncated at 2 MB |
| live connections | 150 SSE streams in total, 4 per address; slow readers are dropped (they resume from the buffer) |
| input | POST bodies must be JSON, at most 16 KB, not cross-site; every id and policy is checked against a fixed set |
| reach | the controller only talks to its own children on 127.0.0.1, at fixed ports; no endpoint takes a URL, a path or code; workers call Earth Engine only for scan tasks the controller built |
| container | `--memory 2g --cpus 1.5 --pids-limit 256 --read-only --cap-drop ALL --security-opt no-new-privileges`, non-root user, published on 127.0.0.1 only |
| page CSP | same origin, plus `https://tiles.maps.eox.at` for the basemap tiles (img, connect) and a same-origin module worker |

## API

All under the same origin. Reads: `GET /lab-api/health`, `/lab-api/state`, `/lab-api/events` (SSE), `/lab-api/cluster/tasks` (per-task state of the active job, for the task grid),
`/lab-api/cluster/state`, `/lab-api/cluster/events`, `/lab-api/cluster/jobs/{id}`, `/lab-api/ledger/state`,
`/lab-api/ledger/events`, `/lab-api/ledger/entries?limit=1..50`, `/lab-api/ledger/audit`.
Map scans: `POST /lab-api/scan {"bbox": [west, south, east, north]}` (errors carry `code`: `bad_bbox`,
`outside_realm`, `too_big`, `busy`, `rate_limited`, `budget`) and `GET /lab-api/scan/{job}/cells`.
Actions (`POST`, `Content-Type: application/json`): `/lab-api/cluster/jobs {"policy"}`,
`/lab-api/cluster/workers/{w00..w03}/kill|restart`, `/lab-api/cluster/coordinator/kill`,
`/lab-api/ledger/nodes/{n1..n3}/kill|start|restart`, `/lab-api/ledger/write {"n"}`, `/lab-api/ledger/tamper
{"node"?}`, `/lab-api/ledger/audit`, `/lab-api/reset`. Errors are `{"ok": false, "error": "..."}` with 400, 404,
409 (refused in the current state), 415, 429 (`retry_after_s`) or 503.

## Run it locally

```bash
pip install -r lab/requirements.txt          # or use the repo's .venv, which has aiohttp and cryptography
(cd dashboard && npm run build)              # dashboard/out: / (map), /lab/ (live), /systems/, /research/
EE_KEY_FILE=../service-account-key.json python -m lab.controller --port 8080   # http://127.0.0.1:8080/
```

Scans need an Earth Engine service account key (`EE_KEY_FILE`; project `nusacarbon`, `EE_PROJECT` overrides).
Data goes to `lab/runs/` (ignored by git; `cluster/`, `ledger/` and `logs/` are wiped on every start, `scan-store/`
is kept). Settings can be changed with `LAB_*`
environment variables (see `lab/controller/config.py`), for example `LAB_HEAL_AFTER=8 LAB_COORD_PORT=18720`.
On Windows the controller starts children with the base interpreter (a venv's `python.exe` is a redirector whose
kill would leave the real process running).

Tests (about 30 s; the supervision tests start real processes on free ports):

```bash
python -m pytest lab/tests -q
```

## Deploy

```bash
bash lab/deploy.sh            # builds the dashboard, ships a ~4 MB context to mydebian:~/nusacarbon-lab,
                              # docker build there, replaces the container, waits for /lab-api/health
```

The Earth Engine key: on the first deploy the VPS side writes the NusaCarbon app's service account
(`GOOGLE_SERVICE_ACCOUNT_KEY` in `~/nusacarbon-web/env/production.env`, a double-quoted dotenv value) to
`~/nusacarbon-lab/secrets/ee.json`, mode 600, owned by the container user (uid 10001), and mounts it read-only at
`/run/secrets/ee.json` (`EE_KEY_FILE`). The folder is carried over on every later deploy; delete it to re-read
the key. Nothing prints the key.

The edge is the Caddy container `polynusa-edge` (network host), with `~/polynusa/edge/Caddyfile` bind-mounted as
one file. The site block (added once, 14 Dec 2026):

```
lab.nusacarbon.com {
	request_header -X-Vercel-Forwarded-For
	request_header -X-Vercel-Ip-Country
	header {
		Strict-Transport-Security "max-age=31536000"
		X-Content-Type-Options nosniff
		Referrer-Policy strict-origin-when-cross-origin
		X-Frame-Options DENY
		Permissions-Policy "camera=(), microphone=(), geolocation=()"
		-Server
	}
	@pages not path /lab-api/*
	encode @pages zstd gzip
	reverse_proxy 127.0.0.1:3185 {
		flush_interval -1
		header_up X-Real-IP {remote_host}
		header_up X-Forwarded-Proto {scheme}
	}
}
```

To change it: copy the Caddyfile to a dated backup, edit it in place so the inode stays (`cat new > Caddyfile`,
never `mv` or `sed -i`, which break the single-file bind mount), then
`docker exec polynusa-edge caddy validate --config /etc/caddy/Caddyfile --adapter caddyfile` and
`docker exec polynusa-edge caddy reload --config /etc/caddy/Caddyfile --adapter caddyfile`.

Updating the /systems/ page when new benchmark files land in `data/estimation/results/ds/`:
`python dashboard/scripts/export_systems.py`, commit `dashboard/data/systems.json`, then `bash lab/deploy.sh`.

## Files

| File | Role |
|---|---|
| `controller/app.py` | HTTP API, guards, the 1 s supervision tick, snapshots |
| `controller/jobcluster.py` | coordinator and workers: start, kill, restart, auto-heal, WAL restart, job and scan submission, per-cell scan picture |
| `controller/scan.py` | the scan grid and blocks, box checks, scan rate limits and the shared cell budget |
| `frozen_model/` | the frozen production model (LightGBM booster and meta.json: features, mu, q) |
| `controller/ledger.py` | ledger launcher and replicas: kill, start, auto-heal, failover timing, signed writes, tamper, audit |
| `controller/hub.py` | merged event stream, bounded subscribers, SSE parsing |
| `controller/guards.py` | token buckets, cooldowns, input bounds, client address |
| `controller/procs.py` | a supervised child process (SIGKILL, process group, log cap) |
| `controller/static.py` | serves `dashboard/out` (trailing-slash pages, Next prefetch files, never outside the root) |
| `Dockerfile`, `deploy.sh`, `requirements.txt` | packaging and deployment |
| `tests/` | guards and bounds, static serving, scans (box checks, grid and blocks, rate limits, block status), and supervision with real processes |
