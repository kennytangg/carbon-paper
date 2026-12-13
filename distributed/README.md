# distributed/: the distributed systems core

Two independent pieces live here:

* `distributed/cluster/` (this document): a multi-process, multi-node job system that runs the satellite
  feature extraction. A coordinator hands out task **leases**, workers pull them over HTTP, a failure detector
  re-queues the work of silent workers, a **write-ahead log** lets a killed coordinator resume, and five
  **scheduling policies** (three static, two dynamic) can be chosen per job. `distributed/bench/` holds the
  experiment harness and `distributed/tests/` the pytest suite.
* `distributed/ledger/`: the Raft-replicated blind ledger (separate work, documented in that folder).

`estimation/runner.py` (the single-process `ShardedRunner` the paper's pipeline uses) is unchanged. The new
store uses the same task key and the same on-disk layout, so `ShardedRunner.collect()` can read it.

## Architecture

```
            admin / dashboard                                  workers (OS processes, containers, other hosts)
   POST /api/admin/jobs   GET /api/state   GET /api/events (SSE)        |  register, heartbeat (own coroutine)
                  \             |             /                          |  POST /api/lease   (long poll)
                   +---------------------------+   HTTP (aiohttp)        |  PUT  /api/results/{key} (+ next lease)
                   |        coordinator         | <----------------------+
                   |  jobs, task state machine  |
                   |  leases + sweeper (TTL)    |      results/<k[:2]>/<k>.json   content-addressed store
                   |  scheduler per job         | ---> wal.jsonl                  append-only write-ahead log
                   +---------------------------+
```

**Task state machine.** `pending -> leased -> done`; an expired lease or a failed attempt sends the task back
to `pending`; after `max_attempts` failed attempts it is `failed`. A task is one (plot, date, sensor) request;
its key is SHA-256 of its canonical JSON (identical to `estimation.runner.task_key`).

**Leases and failure detection.** A lease is granted for `lease_ttl` seconds. Each worker heartbeats every
`heartbeat` seconds on a separate coroutine and lists the leases it holds; the coordinator renews exactly those.
A sweeper runs every `sweep` seconds: a worker silent for longer than `dead_after` (default = `lease_ttl`) is
declared dead, its queued work is re-placed and its leases are voided at once; any other lease past its expiry is
re-queued. Detection time is therefore bounded by `dead_after + sweep` after the last heartbeat, i.e. between
`lease_ttl - heartbeat` and `lease_ttl + sweep` after a kill.

**Exactly-once effect.** Delivery is at-least-once: an expired lease is handed out again even if its holder was
only slow. Results are idempotent: a worker uploads the canonical result bytes and their SHA-256; the coordinator
re-hashes them (a mismatch is rejected with 422 before anything is written), writes
`results/<key[:2]>/<key>.json` through a temporary file and an atomic rename, and only then logs `done`. The first
verified upload wins. A later upload of the same task is counted (`duplicate_uploads`) and compared digest to
digest (`duplicate_conflicts`, which must stay 0). Re-issued leases are counted as `reissued_leases` (an
execution that was started and then started again elsewhere: workers do not prefetch, so a leased task is
executing). The store therefore receives each task's result exactly once in effect.

**Write-ahead log.** `wal.jsonl`, one JSON record per transition: `job` (with its task list), `worker`,
`worker_dead`, `lease`, `requeue`, `done` (with digest and execution metadata), `dup`, `fail`, `steal`,
`job_done`, `kill`, `boot`. A record is appended before the HTTP request that caused it is answered.
Fsync policy (`--fsync`):

| policy | write path | survives |
|---|---|---|
| `always` | write + flush + fsync per record | process kill and machine crash |
| `batch` (default) | write + flush per record; fsync every 50 ms when dirty | process kill; machine crash loses at most 50 ms |
| `none` | write + flush per record | process kill only |

A SIGKILL never loses a record under any policy because `flush()` has already handed the bytes to the kernel.
On start the coordinator replays the log (a torn final line is detected and skipped, and terminated so the next
record starts cleanly), then **reconciles with the result store**, which is the ground truth for completion: a
`done` whose file is missing goes back to `pending`; a result file without a `done` record is verified and marked
done. Queue contents are soft state: pending tasks are re-placed with the job's own policy over the workers alive
at replay. Outstanding leases get a fresh TTL plus one grace window so live workers can reconnect and upload, which
they do because a worker keeps a finished result in memory and retries the upload with capped backoff while the
coordinator is down.

**Workers.** `capacity` slots, each a loop of pull, execute, upload. The upload response piggybacks the next
lease (one HTTP round trip per task in steady state). An LRU **scene cache** of `tile|sensor` keys (default 32
entries) records locality: for the trace workload a miss selects the cold duration distribution; for the real
workload it only labels the measurement (the real backend's own GDAL/HTTP caches are per process). Transient
errors are retried locally (backoff with jitter, as in `estimation/runner.py`) before the attempt is reported
as failed.

### Scheduling policies (`policy` per job)

Tasks are grouped into buckets by 0.5 degree tile; hot tiles are split into sub-buckets by plot id (target
ceil(n/m) tasks), with all sensors of a plot in one bucket (the `ShardedRunner.place` rule).

| policy | kind | placement | when a queue runs dry |
|---|---|---|---|
| `tile` | static | whole tiles (never split), consistent hashing | worker idles |
| `ring` | static | split buckets, consistent hashing (64 virtual nodes) | worker idles |
| `lpt` | static | split buckets, Graham LPT on expected cost (per-sensor mean from calibration) | worker idles |
| `queue` | dynamic | one shared FIFO in submission order | n/a |
| `affinity` | dynamic | home queues = `ring` placement (scene locality) | steal from the most loaded other queue, from its tail: half its tasks (`steal=half`, default) or one bucket (`steal=bucket`) |

**Worker death under static policies.** When the failure detector declares a worker dead, its queue is orphaned
and each orphaned bucket is re-placed over the live workers with the policy's own rule: consistent hashing over
the surviving ring (only the dead worker's buckets move) for `tile`, `ring` and `affinity`, and LPT onto the least
loaded survivor for `lpt`. Its leased tasks go through the same rule. Under `queue` they go to the head of the
shared FIFO. Workers that join after a job started receive no static work (only re-placed orphans); under `queue`
and `affinity` they start pulling or stealing immediately.

## HTTP API

All bodies are JSON. If the coordinator runs with `--token T` (or `DS_TOKEN`), every endpoint except `/healthz`
requires `Authorization: Bearer T` (or `?token=T`, for `EventSource`). CORS is open (`*`) for a dashboard.

### Dashboard (read)

`GET /api/state`
```
{ "now": 1797184648.27,
  "coordinator": {"started_at", "uptime_s", "host", "pid", "lease_ttl_s", "heartbeat_s", "dead_after_s", "sweep_s",
                  "auth": bool, "boot": {"replayed_records", "torn_lines", "replay_s", "reconcile": {"lost", "found"},
                  "t_ready", "fsync", "pid"},
                  "wal": {"path", "records", "bytes", "fsync", "fsyncs"},
                  "events": {"seq", "subscribers", "dropped"}},
  "workers": [{"id", "host", "capacity", "pid", "alive", "incarnation", "registered_at", "last_heartbeat",
               "last_heartbeat_age_s", "dead_at", "deaths", "running"}],
  "active_job": "job-001-ab12cd" | null,
  "jobs": [{"id", "policy", "workload": "trace"|"real", "label", "state": "running"|"finished", "n_tasks",
            "pending", "leased", "done", "failed", "progress", "created_at", "finished_at", "elapsed_s",
            "queues": {"<worker id>": n, ...} | {"shared": n},
            "counters": {"leases", "reissued_leases", "reissued_started", "requeued_expired", "requeued_failed",
                         "requeued_restart", "duplicate_uploads", "duplicate_conflicts", "steal_events",
                         "stolen_tasks", "reconciled_done", "reconciled_lost", "reused_results", "orphaned_requeued"}}],
  "leases": [{"job", "key" (12 hex), "worker", "age_s", "expires_in_s"}],   (active jobs, at most 500 per job)
  "shutdown_workers": bool }
```

`GET /api/events` Server-Sent Events. Each event is `id: <seq>`, `event: <type>`, `data: <json>` where the
JSON always has `seq`, `t` (epoch seconds) and `type`, plus:

| type | fields |
|---|---|
| `worker_registered` | `worker, host, capacity, restarted` |
| `worker_dead` | `worker, moved {job: tasks re-placed}, silent_s` |
| `job_created` | `job, policy, n, workers, kind` |
| `lease` | `job, key, worker, reissue` |
| `done` | `job, key, worker, exec_s, hit, done, n` |
| `duplicate` | `job, key, worker, identical` |
| `requeue` | `job, key, worker, reason (expired / restart)` |
| `retry`, `failed` | `job, key, worker, attempts` / `error` |
| `steal` | `job, thief, n` |
| `job_done` | `job, makespan_s, done, failed` |
| `kill_reported` | `job, target, t_kill, method, ...` |
| `coordinator_ready` | the `boot` record |
| `shutdown_workers` | |

`?since=<seq>` first replays buffered events (last 2,000) with a larger `seq`. A comment line `: keepalive` is
sent every 15 s.

`GET /api/jobs` list of job views (as in `/api/state`). `GET /api/jobs/{id}` the job view plus metrics:
`makespan_s, throughput_tasks_per_s, participants, per_worker {id: {busy_s, done, hits, misses, duplicates,
failures}}, busy_total_s, lambda_busy (max/mean busy time), lambda_tasks, scene_hits, scene_misses,
scene_hit_rate, exec_mean_s, max_exec_s, steal_events, stolen_tasks, kills [...], worker_deaths [...], relet
[...]`. Each worker kill in `kills` carries `detect_s, declared_dead_s, first_lease_expiry_s, first_relet_s,
last_relet_s, orphaned_leases, orphaned_queued_moved`; a coordinator kill carries `t_ready, downtime_s,
replay_s, replayed_records, first_done_after_restart_s`.
`GET /api/jobs/{id}/executions` every execution record (`key, worker, sensor, tile, plot_id, exec_s, hit, scene,
started, ended, attempts, status stored|duplicate|failed, error, t`). `GET /api/jobs/{id}/digests` `{digests:
{key: sha256}, failed: [key]}`. `GET /api/results/{key}` the stored `{task, result}`. `GET /healthz` `{ok, pid,
ready}` (no token).

### Admin

`POST /api/admin/jobs`
```
{"tasks": [{"plot_id", "lat", "lon", "date", "radius_m", "window_days", "sensor"}, ...] | "tasks_file": "<path on coordinator>",
 "policy": "tile|ring|lpt|queue|affinity", "steal": "half|bucket",
 "workload": {"kind": "real"} | {"kind": "trace", "seed": 1, "scale": 0.01, "model": {...}, "fail_rate": 0.0},
 "cost_model": {"landsat": 41.2, ...}, "max_attempts": 3, "reuse_results": false, "label": "...", "job_id": "optional"}
-> {"job_id", "n_tasks", "n_submitted", "workers", "policy", "created_at"}
```
`POST /api/admin/kills` `{"target": "<worker id>|coordinator", "t_kill": epoch, "method": "SIGKILL", "job_id"?}`
records a kill for measurement and the dashboard only; scheduling never reads it (the coordinator must detect
the failure itself). `POST /api/admin/shutdown-workers` tells workers to exit at their next heartbeat.

### Worker protocol

`POST /api/workers/register {worker_id, host, capacity, pid, incarnation}` -> `{worker_id, heartbeat_s,
lease_ttl_s}`. A new `incarnation` under a known id means the old process died: its leases are re-queued.
`POST /api/workers/{id}/heartbeat {incarnation, held: [[job, key]], running: [[job, key]]}` -> `{renewed,
revoked, shutdown}` (404/409 = register again). `POST /api/lease {worker_id, max, wait_s}` -> `{leases: [{job_id,
key, task, lease_id, ttl_s, attempt}]}` (long poll up to `wait_s`). `GET /api/jobs/{id}/workload` -> the job's
workload spec. `PUT /api/results/{key} {job_id, worker_id, lease_id, result_json, digest, exec, want}` ->
`{status: stored|duplicate, digest, leases}`. `POST /api/results/{key}/fail {job_id, worker_id, lease_id, error,
exec}` -> `{status: requeued|failed, attempts}`.

## Running it

Python 3.10+; `pip install -r distributed/requirements.txt` (aiohttp and pytest are enough for the trace
workload; numpy, rasterio, pystac-client and planetary-computer are for the real one).

**One machine, separate OS processes**
```
python -m distributed.cluster local --workers 4 --port 8700            # coordinator + 4 workers
python -m distributed.cluster submit --policy affinity --workload trace --scale 0.01 --cost-model --wait
python -m distributed.cluster submit --policy lpt --workload real --limit 50 --wait     # hits Planetary Computer
python -m distributed.cluster status
```
or start the pieces yourself:
```
python -m distributed.cluster coordinator --host 127.0.0.1 --port 8700 --data-dir runs/coord --lease-ttl 3 --heartbeat 1 --fsync batch
python -m distributed.cluster worker --coordinator http://127.0.0.1:8700 --id w00 --capacity 1
```

**Docker (coordinator + N worker containers on one host)**
```
docker build -f distributed/docker/Dockerfile -t ds-cluster .
docker compose -f distributed/docker/docker-compose.yml up -d --scale worker=8
python -m distributed.cluster submit --coordinator http://127.0.0.1:8700 --policy affinity --wait
docker compose -f distributed/docker/docker-compose.yml down
```

**Several machines (coordinator on the PC's Tailscale IP, workers anywhere on the tailnet)**
```
# PC
python -m distributed.cluster coordinator --host 100.65.63.83 --port 8711 --data-dir runs/coord --token $DS_TOKEN
python -m distributed.cluster worker --coordinator http://100.65.63.83:8711 --id pc00 --token $DS_TOKEN
# laptop
python -m distributed.cluster worker --coordinator http://100.65.63.83:8711 --id lap00 --token %DS_TOKEN%
```
or with compose: `DS_BIND=100.65.63.83 DS_TOKEN=... docker compose ... up`.

**Tests**: `python -m pytest distributed/tests -q` (in-process coordinator tests, scheduler invariants, and
multi-process tests that SIGKILL a worker and the coordinator).

## Reproducing the experiments

All raw outputs go to `data/estimation/results/ds/`. Trace runs are labelled `"workload": "trace"`; runs that
called the external API are `"workload": "real"` / `"kind": "real"`.

```
# 0. task list (2,052 tasks from data/estimation/plot_manifest.parquet, window 90 d; needs pandas)
python -m distributed.cluster make-tasks --out distributed/bench/tasks_win90.json
# 1. REAL calibration and the trace model fitted from it
python distributed/bench/calibrate.py --plots 72 --workers 8
python distributed/bench/trace_model.py
# 2. E1 scheduling, E3 scaling (trace) and the E3 real-API confirmatory run
python distributed/bench/experiments.py e1 --trials 5 --scale SCALE
python distributed/bench/experiments.py e3 --trials 5 --scale SCALE
python distributed/bench/experiments.py e3real --trials 3 --limit 200
# 3. E2 faults (trace): process SIGKILLs, coordinator SIGKILL + WAL restart, docker kill, TTL sweep
python distributed/bench/e2_faults.py procs  --trials 5 --workers 16 --scale SCALE
python distributed/bench/e2_faults.py coord  --trials 5 --workers 16 --scale SCALE
python distributed/bench/e2_faults.py docker --trials 5 --workers 16 --scale SCALE     # needs the ds-cluster image
python distributed/bench/e2_faults.py ttl    --trials 5 --workers 16 --scale SCALE
# 4. E4 multi-node (run on the laptop; coordinator and PC workers are started over ssh)
python distributed/bench/e4_multinode.py --pc-workers 4 --laptop-workers 4 --trials 5
# 5. tables
python distributed/bench/summarize.py        # writes summary.json and summary.md
```

## How the measurements were made

* **Labels.** `trace` = synthetic durations sampled from the measured real latencies (no network calls);
  `real` = every task called Microsoft Planetary Computer through `estimation.backends.pc.extract`;
  `multi-node` = coordinator and workers on different machines over Tailscale. Every file under
  `data/estimation/results/ds/` states its workload, and every number in `summary.json` and `summary.md` is
  computed from those raw per-trial records by `summarize.py`.
* **Calibration (real).** `calibration_real.json`: 309 real tasks (72 plots drawn with seed 11, all sensors),
  8 worker processes of capacity 1 on the PC, policy `affinity`. A task is `warm` when its `tile|sensor` key was
  already in the executing worker's scene LRU, `cold` otherwise. The latencies were measured with 8 tasks in
  flight on the PC's home connection (USB WiFi, round trip about 180 to 280 ms to the Azure blob hosts).
* **Trace model.** `trace_model.json` keeps the measured durations per sensor and cache state. A task's quantile
  `u` comes from SHA-256(seed, task key), so in one trial every policy sees the same task sizes; a hit sleeps
  `Q_warm(u)`, a miss `Q_cold(u)`. Durations are multiplied by **0.002** (500 times faster than measured) so
  that a 2,052-task run takes seconds to minutes; lease TTL (1 s), heartbeat (0.25 s) and sweep (0.05 s) are NOT
  scaled. Consequences: the coordination overhead per task (one HTTP round trip on localhost, about 1 to 2 ms)
  is a far larger share of a scaled task (mean about 0.1 s) than of a real one (mean 52 s), and the trace assumes
  task durations do not grow with the number of concurrent workers, which the real run shows is false once the
  external API or the link saturates (see E3 real).
* **Fresh state per run.** Each run starts a new coordinator (empty store, new WAL) and new worker processes
  (cold scene caches). Configurations are interleaved in a seeded random order within each trial.
* **Shared machine.** The trace experiments ran on the PC in two sequential streams (E1 then E2; E3) at the same
  time as the network-bound real-API stream (E3 real) and the PC's own background services.
  `pc_load.jsonl` logs the PC's load average and CPU utilisation every 30 s during the runs.

## Results (headline; full tables in `data/estimation/results/ds/summary.md`)

All values are mean +/- SD over the stated number of trials. Trace = durations measured on the real API x0.002.

* **Calibration (REAL).** 309 tasks, 8 workers: makespan 2,041 s, 0 failures, mean task 52.1 s (median 22.8 s,
  p99 292 s, max 364 s). Scene locality is real for three sensors: cold minus warm median latency
  landsat +23.9 s (95% CI 7.0 to 32.8), palsar +12.6 s (6.9 to 18.9), static +48.8 s (16.5 to 53.0); not
  significant for s1 (CI -126 to 157) and s2 (CI -68 to 114), whose cost is dominated by a heavy tail.
* **E1 scheduling (TRACE, 5 trials per cell).** Affinity has the lowest makespan at 4, 8 and 16 workers
  (51.3 +/- 1.6, 25.9 +/- 0.8, 13.2 +/- 0.3 s) with lambda 1.004 to 1.018 and scene-hit rate 0.83 to 0.86. Paired by
  trial, LPT (the best static policy) takes 1.05, 1.07, 1.14 times as long and the shared queue 1.05, 1.07, 1.11
  times (its hit rate falls to 0.69, 0.57, 0.44); consistent hashing (`ring`) 1.7 to 2.5 times and whole-tile
  placement up to 5.1 times (lambda 5.2 at 16 workers). Stealing one bucket instead of half a queue
  (`affinity:bucket`, run separately afterwards) is 1.01 times affinity.
* **E2 faults (TRACE, 16 workers, 5 trials each).** Killed workers (SIGKILL, 75 kills in total) were declared
  dead 0.78 to 1.04 s after the kill with lease TTL 1 s; a killed worker cost exactly one re-executed task and no
  duplicate completion; extra makespan for one kill was 0.47 +/- 0.14 s (affinity), 0.55 +/- 0.12 s (queue),
  1.89 +/- 2.53 s (lpt); for 25% killed 2.31, 2.03, 5.08 s. Every result of every run (92,340 in the process
  part) was bit-identical to the deterministic reference. Coordinator SIGKILL and restart from the WAL: 0.21 +/-
  0.02 s from kill to ready (WAL replay 0.041 s), +0.20 +/- 0.10 s makespan, no duplicate execution; with
  `docker kill` / `docker start` 0.95 +/- 0.02 s. Detection time tracks the TTL: 0.44, 0.97, 1.83, 3.87 s for TTL
  0.5, 1, 2, 4 s. The fsync policy made no measurable difference on the PC's NVMe disk (13.49, 13.49, 13.40 s for
  always / batch / none; always = one fsync per record, about 4,155 per job).
* **E3 scaling (TRACE, 5 trials per cell).** Speedup on 32 workers: affinity 29.8 (efficiency 0.93), queue 27.1,
  LPT 20.2. Least-squares Amdahl serial fraction: 0.0024 (affinity, rmse 0.016), 0.0060 (queue), 0.018 (LPT, poor
  fit: its loss is imbalance, not serial work). Makespan over the lower bound max(sum p / m, max p): affinity 1.02
  to 1.07 and queue 1.01 to 1.06, inside both Graham bounds; static LPT on estimated per-sensor costs and bucket
  granularity reaches 1.23 at 16 and 1.60 at 32 workers, above the 4/3 - 1/(3m) LPT bound (which assumes exact
  task times) and below the 2 - 1/m list bound.
* **E3 real (REAL API, 101 tasks, 3 trials per cell, workers 8 and 32).** More workers did not help: affinity
  684.6 +/- 80.5 s on 8 and 709.9 +/- 89.8 s on 32 workers, LPT 1119.6 +/- 339.9 s and 1300.3 +/- 369.2 s. The mean
  task latency grew from 41.7 +/- 9.5 s to 159.0 +/- 3.7 s (affinity) as 32 requests shared the external API and the
  PC's home link: that is the plateau. Affinity finished 1.6 times (8 workers) and 1.8 times (32 workers) sooner than
  LPT, whose static queues left stragglers (lambda 1.6 and 3.9). One Sentinel-2 task fails in every run (the API
  refuses one SCL asset read, RasterioIOError, both attempts); one LPT run lost 5 more tasks and one affinity run 1
  more to read failures. In the LPT run the retry went back to the same worker and failed again within 2 to 3 s;
  after these runs a failed attempt is retried on a different worker (`requeue_elsewhere`, commit 10bfcef).
* **Trace model against the real runs.** Replaying the real task sets on the trace model (5 trials each), the
  prediction is within 11% of the real makespan with 8 workers (trace / real 1.09 calibration, 0.89 LPT, 1.08
  affinity) but about half the real makespan with 32 workers (0.47 LPT, 0.45 affinity): the trace assumes task
  durations do not depend on how many tasks run at once, so its 32-worker speedups (E1, E3) are upper bounds for this
  API and link.
* **E4 multi-node (TRACE, 5 trials).** Coordinator on the PC's Tailscale address with a token (unauthenticated
  requests refused), 4 workers on the PC and 4 on the laptop: affinity 28.7 +/- 0.7 s, queue 30.6 +/- 0.8 s for
  2,052 tasks; the laptop's workers completed 994 +/- 26 (affinity) and 920 +/- 37 (queue) of them.
  One REAL multi-node run (1 trial, affinity, 104 tasks, 4 PC workers + 2 laptop workers, both calling Planetary
  Computer): makespan 659.7 s, 103 done, 1 failed (the same Sentinel-2 asset as in E3 real, now retried on a second
  PC worker and refused again); the 2 laptop workers completed 54 tasks (mean task 17.4 s) and the 4 PC workers 49
  (mean task 36.3 s).
* **docker compose.** 16 worker containers + coordinator container: 13.48 +/- 0.21 s (3 runs), 0 failures.

## Limitations and what was not done

* **Trace durations are independent of load.** The trace model reproduces the real makespan with 8 workers but not
  with 32 (see above); its high-worker speedups are upper bounds for this API and link.
* **Calibration conditions.** Latencies were measured with 8 tasks in flight from one home connection; a different
  link or region would give a different distribution. The scene key is `tile|sensor` (0.5 degree tile), a proxy for
  "same COG blocks"; the warm effect is significant for landsat, palsar and static but not for s1 and s2.
* **E3 real is smaller than planned.** 101 tasks (not 200) and 8 and 32 workers (16 was dropped after the first
  32-worker run took 17 minutes) to fit in about 3 hours; there is no single-worker real baseline, so real results
  are reported as makespan and throughput, not speedup.
* **Shared machine.** Trace streams ran next to the real-API stream on the same 12-core PC (CPU utilisation logged in
  `pc_load.jsonl`); the `affinity:bucket` ablation and the compose runs ran after the main grids.
* **Coordinator availability.** The coordinator is a single process made durable by its WAL and restartable in
  about 0.2 s; it is not replicated (the Raft work lives in `distributed/ledger/`). The WAL is never compacted.
* **Failure handling found by the real runs.** Retrying a failed attempt on the same worker repeated GDAL read
  failures; fixed after the E3 real runs (commit 10bfcef), so those runs show the old behaviour.
