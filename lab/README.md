# lab/: the live distributed systems demo (lab.nusacarbon.com)

A public, hands-on demo of the two distributed systems in `distributed/` for the Distributed Systems course
(COMP6705001). Visitors run jobs, SIGKILL workers, the coordinator and Raft replicas, tamper with a replica's disk,
and watch detection, re-leasing, WAL recovery, leader election and the audit happen live.

It is separate from NusaCarbon production (www.nusacarbon.com): its own container, no shared process, database,
secret or network path. Nothing in it calls an external service.

## How it works

```
 browser ──HTTPS──> Caddy (polynusa-edge) ──> 127.0.0.1:3185 ──> container nusacarbon-lab
                                                                   python -m lab.controller   (port 8080)
                                                                   ├─ static dashboard (dashboard/out): / and /lab/ (live), /systems/, /research/, /map/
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
| jobs | one at a time, fixed task list, dropped after 300 s; fresh coordinator data directory every 20 jobs |
| auto-heal | a killed worker or replica restarts after 20 s; with most replicas down the oldest one after 10 s; a coordinator that exits by itself after 3 s |
| refusals | the last running worker or replica cannot be killed |
| tamper | once per ledger; the ledger resets itself 180 s later |
| growth | ledger reset past 20,000 log entries; full reset past 400 MB of data; child logs truncated at 2 MB |
| live connections | 150 SSE streams in total, 4 per address; slow readers are dropped (they resume from the buffer) |
| input | POST bodies must be JSON, at most 16 KB, not cross-site; every id and policy is checked against a fixed set |
| reach | the controller only talks to its own children on 127.0.0.1, at fixed ports; no endpoint takes a URL, a path or code |
| container | `--memory 1g --cpus 1.5 --pids-limit 256 --read-only --cap-drop ALL --security-opt no-new-privileges`, non-root user, published on 127.0.0.1 only |

## API

All under the same origin. Reads: `GET /lab-api/health`, `/lab-api/state`, `/lab-api/events` (SSE), `/lab-api/cluster/tasks` (per-task state of the active job, for the task grid),
`/lab-api/cluster/state`, `/lab-api/cluster/events`, `/lab-api/cluster/jobs/{id}`, `/lab-api/ledger/state`,
`/lab-api/ledger/events`, `/lab-api/ledger/entries?limit=1..50`, `/lab-api/ledger/audit`.
Actions (`POST`, `Content-Type: application/json`): `/lab-api/cluster/jobs {"policy"}`,
`/lab-api/cluster/workers/{w00..w03}/kill|restart`, `/lab-api/cluster/coordinator/kill`,
`/lab-api/ledger/nodes/{n1..n3}/kill|start|restart`, `/lab-api/ledger/write {"n"}`, `/lab-api/ledger/tamper
{"node"?}`, `/lab-api/ledger/audit`, `/lab-api/reset`. Errors are `{"ok": false, "error": "..."}` with 400, 404,
409 (refused in the current state), 415, 429 (`retry_after_s`) or 503.

## Run it locally

```bash
pip install -r lab/requirements.txt          # or use the repo's .venv, which has aiohttp and cryptography
(cd dashboard && npm run build)              # dashboard/out: / (= /lab/), /systems/, /research/, /map/
python -m lab.controller --port 8080         # http://127.0.0.1:8080/
```

Data goes to `lab/runs/` (ignored by git, wiped on every start). Settings can be changed with `LAB_*`
environment variables (see `lab/controller/config.py`), for example `LAB_HEAL_AFTER=8 LAB_COORD_PORT=18720`.
On Windows the controller starts children with the base interpreter (a venv's `python.exe` is a redirector whose
kill would leave the real process running).

Tests (about 30 s; the supervision tests start real processes on free ports):

```bash
python -m pytest lab/tests -q
```

## Deploy

```bash
bash lab/deploy.sh            # builds the dashboard, ships a ~3 MB context to mydebian:~/nusacarbon-lab,
                              # docker build there, replaces the container, waits for /lab-api/health
```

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
| `controller/jobcluster.py` | coordinator and workers: start, kill, restart, auto-heal, WAL restart, job submission |
| `controller/ledger.py` | ledger launcher and replicas: kill, start, auto-heal, failover timing, signed writes, tamper, audit |
| `controller/hub.py` | merged event stream, bounded subscribers, SSE parsing |
| `controller/guards.py` | token buckets, cooldowns, input bounds, client address |
| `controller/procs.py` | a supervised child process (SIGKILL, process group, log cap) |
| `controller/static.py` | serves `dashboard/out` (trailing-slash pages, Next prefetch files, never outside the root) |
| `Dockerfile`, `deploy.sh`, `requirements.txt` | packaging and deployment |
| `tests/` | guards and bounds, static serving, and supervision with real processes |
