# Replicated blind ledger (Raft + signed hash chain + cross-replica audit)

Course project COMP6705001 Distributed Systems. This package replaces the single local
`data/estimation/blind_ledger.jsonl` file with a ledger that is

* **replicated** on N replicas with a Raft implementation written here (`raft.py`),
* **signed**: every protocol step is an Ed25519-signed request from a registered party,
* **tamper-evident**: accepted entries form a SHA-256 hash chain, and an auditor compares the
  replicas' committed logs entry by entry and names the replica and index that differ.

The paper's existing local ledger (`estimation/ledger.py`, `BlindLedger`) is unchanged. A one-line
option (`estimation.ledger.open_ledger`) switches to the replicated ledger when the environment
variable `CARBON_LEDGER_CLUSTER` points at a cluster.

## 1. Why the old ledger is not enough

`BlindLedger` appends JSON lines whose `entry_hash` covers the previous hash. Anyone who can write
the file can edit an entry and recompute every hash from genesis; the chain then verifies again,
and there is no second copy to compare with. The parties of the blind protocol do not trust each
other (the ground-truth holder seals field data, model owners commit prediction digests before
the reveal, a verifier checks), so "whoever holds the file" must not be able to rewrite or reorder
history.

## 2. Two different guarantees, kept apart on purpose

| Mechanism | Fault model | What it guarantees | What it does NOT do |
|---|---|---|---|
| Raft (ordering, replication) | crash faults (CFT): replicas stop and restart, messages are lost or delayed, never forged | every replica applies the same committed log in the same order; a committed entry survives any minority of crashes; with a majority down the ledger stops accepting writes instead of diverging | Raft's consistency check compares only `(index, term)`. It never looks at entry **content**, so an operator who edits an entry on their own replica's disk (keeping index and term) passes every AppendEntries check forever. A Byzantine replica can also lie in RPCs (claim terms, double-vote, send different entries to different followers). |
| Ed25519 signatures (`crypto.py`, `blind_sm.py`) | any party or operator may be dishonest | a request can only come from the party whose registered key signed it; nobody can forge or alter another party's step; a request signed for one genesis cannot be replayed into another; a (party, nonce) is applied once | a party can of course sign a *different* request of its own (e.g. a model owner who also runs a replica re-signs a new digest for its own entry) |
| SHA-256 hash chain + cross-replica audit (`audit.py`) | a minority of replica operators edit their own disks | any edit of committed content on a replica (even one with a valid signature, even a reorder of valid entries) shows up as a divergence from the other replicas, attributed to that replica and index; a forged edit of a signed field is caught even without comparison, because its signature fails on replay | it **detects**, it does not **prevent**. Attribution needs the honest copies to outnumber the tampered ones at that index (or the tampered copy to fail its signature). A colluding majority of operators can rewrite all their copies consistently; only receipts kept by clients or chain heads published outside the cluster would expose that. |

So the system is **crash-fault tolerant for ordering and availability, and tamper-evident for
content**. It is not Byzantine fault tolerant. Full BFT (for example PBFT, Castro and Liskov 1999)
needs `n = 3f + 1` replicas to tolerate `f` Byzantine replicas, so 4 replicas for one liar, with
quorums of `2f + 1` and signed or MAC-authenticated messages in every phase; Raft needs only
`2f + 1` replicas but only for crash faults. With 3 replicas, BFT would tolerate zero Byzantine
replicas. Concretely, what a Byzantine operator can still do here, and what the audit shows:

* edit, reorder or replace committed entries on their replica: **detected and attributed** (L4);
* as leader, inject a request with a forged signature: it is committed in the Raft log but every
  replica's state machine refuses it identically, so it never enters the chain (L4 part C);
* as leader, **delay or drop** a client's request (censorship), for example hold a model owner's
  commit until after the reveal so that it becomes a refused late commit: **not prevented** (BFT
  protocols bound this with request timeouts and view changes; here the client sees no answer and
  can retry at another replica after the leader changes);
* as a Byzantine Raft participant, break Raft safety (e.g. send different entries to different
  followers): not prevented; the resulting divergence of committed entries is what the audit
  reports.

## 3. Layout

| File | Role |
|---|---|
| `raft.py` | Raft node: election, AppendEntries, commit, apply, persistence, CheckQuorum, group commit |
| `storage.py` | `meta.json` (currentTerm, votedFor) and `log.jsonl` with fsync; torn-tail recovery |
| `blind_sm.py` | deterministic blind-protocol state machine, signature checks, hash chain |
| `crypto.py` | canonical JSON, SHA-256, Ed25519 keys, request signing and verification |
| `cluster.py` | cluster.json (replicas, timing profile, genesis registry), key generation |
| `server.py` | one replica: HTTP API, SSE events, audit endpoints, admin hooks |
| `audit.py` | cross-replica audit (online over HTTP, or offline from data directories), CLI |
| `tamper.py` | demo-only disk edits an operator could make (flip, set, swap, insider re-sign) |
| `client.py` | signing parties, async and blocking clients with leader discovery, client CLI |
| `launcher.py` | N local processes + control API; docker-compose generator |
| `adapter.py` | `ReplicatedBlindLedger`, same method names as `BlindLedger` |
| `Dockerfile`, `docker-entrypoint.sh` | container image; optional `tc netem` delay |
| `tests/` | pytest suite (33 tests) |
| `bench/` | experiment drivers L1 to L5 and `summarize.py` |

## 4. Raft as implemented

Implemented: randomized election timeouts; one vote per term, persisted before the reply; the
up-to-date-log vote restriction (section 5.4.1 of the Raft paper); AppendEntries with the
`(prevLogIndex, prevLogTerm)` consistency check, truncation of a conflicting suffix, and the
conflict-term hint for fast `nextIndex` backoff; commit when a majority has persisted an entry
of the current term (older-term entries are committed indirectly; a no-op is appended when a
leader takes office, section 5.4.2); in-order apply; persistence of `currentTerm`, `votedFor` and
the log with `fsync` before any reply that depends on them (the leader writes its own copy in
parallel with replication and counts itself only once its fsync returns); recovery from disk on
restart (a torn last line is dropped); redirection of clients to the leader; CheckQuorum (a leader
that has not heard from a majority within one maximum election timeout steps down, so a minority
answers "no leader" instead of hanging); group commit (requests that arrive during an fsync are
written together).

**Not implemented: snapshots / log compaction, membership changes, pre-vote, leader leases or
linearizable reads.** Reads (`/ledger/entries`, `/status`) return the replica's applied state,
which on a follower can lag the leader by about one heartbeat.

Concurrency: one asyncio loop per replica; disk writes on one worker thread (so they reach disk
in order); every handler that can change the term, the vote or the log (RequestVote, AppendEntries,
election start, leader flush) holds one lock across its disk writes, so a vote is never granted
on a log that an in-flight AppendEntries is about to change.

Timing profiles (`cluster.py`, chosen at `init`, overridable per key):

| profile | heartbeat | election timeout | RPC timeout |
|---|---|---|---|
| `lan` (default) | 50 ms | 300 to 600 ms | 250 ms |
| `wan` | 200 ms | 1500 to 3000 ms | 1000 ms |
| `test` | 30 ms | 250 to 500 ms | 200 ms |

On-disk formats (per replica `data/<id>/`): `meta.json` `{"current_term","voted_for"}`;
`log.jsonl` one canonical JSON line per entry `{"e": <entry>, "i": <index>, "t": <term>}` where an
entry is `{"type":"noop","leader":id}` or `{"type":"req","req":<signed request>,"leader_ts_ms":int}`;
`genesis_hash` (a replica refuses to start on a data directory of another genesis);
`commit_hint.json` (commitIndex, written about once a second; only used by offline audits).

## 5. The blind protocol state machine

Genesis (in `cluster.json`) lists the parties: `{"gt": {"pubkey": hex, "roles": ["ground_truth"]},
"ev": {... ["evaluator"]}, "m01": {... ["model_owner"]}, ...}`. The SHA-256 of the canonical
genesis is the cluster id; requests sign over it, and it is the `prev_hash` of the first chain entry.

Signed request (what a client POSTs):

```json
{"v": 1, "cluster": "<genesis sha256>", "party": "m01", "kind": "commit_left_grid",
 "body": {"epoch": 0, "model_id": "E2_loro_lightgbm", "predictions_sha256": "<64 hex>"},
 "nonce": "<8..64 chars>", "client_ts_ms": 1797184082319, "sig": "<ed25519 over canonical(all fields but sig)>"}
```

| kind | role | body | rules |
|---|---|---|---|
| `seal_right_grid` | ground_truth | `sealed_sha256`, `public_manifest_sha256` | opens epoch `e` (0, 1, ...) |
| `commit_left_grid` | model_owner | `epoch`, `model_id`, `predictions_sha256` | epoch sealed; refused once revealed (`late_commit`); one commit per model_id per epoch |
| `release_training_labels` | evaluator or ground_truth | `epoch`, `fold_target_region`, `n_labels`, `labels_sha256`, `target_region_released` | refused once revealed |
| `reveal_right_grid` | ground_truth | `epoch`, `sealed_sha256` | only the sealer; digest must equal the seal (`reveal_mismatch`); once |

All kinds accept an optional `note` string. Refusal codes: `malformed`, `bad_version`,
`wrong_cluster`, `unknown_party`, `unknown_kind`, `role_not_allowed`, `bad_signature`,
`unknown_epoch`, `late_commit`, `duplicate_model`, `late_release`, `already_revealed`,
`not_sealer`, `reveal_mismatch`. A repeated `(party, nonce)` returns the first result with
`"duplicate": true` and changes nothing, so clients retry safely after a leader crash.

The leader runs the stateless checks (shape, registry, role, signature) before proposing, so
forged requests sent through the API are refused with 403 and never logged. The state machine
repeats every check on apply, on every replica, because the leader is not trusted either.
Protocol refusals (late commit, wrong reveal) are logged in Raft and visible at
`/ledger/rejections`: the attempt itself is on record, but it never enters the chain.

Chain record (identical on every replica):

```json
{"seq": 5, "raft_index": 7, "raft_term": 2, "kind": "commit_left_grid", "party": "m01", "epoch": 0,
 "body": {...}, "nonce": "...", "client_ts_ms": 1797184082319, "leader_ts_ms": 1797184082321,
 "sig": "...", "prev_hash": "<entry_hash of seq 4, or genesis hash>", "entry_hash": "<sha256 of canonical(record without entry_hash)>"}
```

## 6. The audit

`GET /audit` on any replica, `GET /cluster/audit` on the launcher, or the CLI
`python -m distributed.ledger.audit --cluster C [--offline]`:

1. Every replica reports the SHA-256 of each committed log line **as it is on disk** and, if it
   is running, of the same entry **as held in memory**. A difference means the file was edited
   after the replica loaded it (`disk_differs_from_memory`).
2. For each index, the versions held by the replicas that have it committed are compared. Raft
   guarantees committed entries are identical, so any difference is tampering (or a bug). The
   version held by more replicas, preferring a version whose signature verifies, is the
   reference; every other holder is reported (`content_divergence`, with the changed fields and
   whether its signature verifies). Two equally supported valid versions are reported as
   `unresolved` rather than guessed.
3. The reference log is replayed through a fresh state machine: every signature, every protocol
   rule and the hash chain are rechecked, and each running replica's in-memory chain head is
   compared with the replayed head at the same index (`memory_chain_mismatch`).

Report: `{"ok", "duration_ms", "replicas": {id: {"reachable", "commit_index", "first_divergence",
"divergent_indices", "disk_matches_memory", "memory_chain_ok", ...}}, "reference": {"replica",
"entries_checked", "chain_length", "chain_ok", "refused_by_state_machine", "accepted", ...},
"findings": [{"replica", "index", "kind", "signature_ok", "fields_changed", ...}],
"unresolved": [...], "tampered_replicas": [...]}`. `--audit-interval S` makes a replica run it in the
background and publish an `audit` SSE event.

## 7. HTTP API (for the dashboard)

All JSON, CORS open. Replica `http://host:port`:

| Method, path | Request | Response |
|---|---|---|
| `GET /status` | | `id, node, url, role (follower/candidate/leader), term, leader, voted_for, commit_index, last_applied, log_length, last_log_term, persisted_index, last_heartbeat (unix s: follower, last AppendEntries it accepted; leader, last AppendEntries a follower answered), role_since, cluster_size, chain_length, chain_head, genesis_hash, epochs, state_machine {counts}, stats {elections_started, votes_granted, append_rpcs, append_failures, entries_appended_as_follower, truncations, safety_violations}, peers (leader only) {id: {next_index, match_index, last_ack_ms_ago}}, timing, started_at, now, admin, last_audit {ok, checked_at, duration_ms, tampered_replicas, n_findings} or null` |
| `GET /ledger/entries?from=0&limit=500` | | `node, commit_index, last_applied, chain_length, chain_head, genesis_hash, entries: [chain record]` (limit at most 5000) |
| `GET /ledger/epochs` | | `node, epochs: [{epoch, sealed_by, sealed_sha256, public_manifest_sha256, seal_seq, revealed, reveal_seq, n_commits, releases}], commits: {"<epoch>": {model_id: predictions_sha256}}` |
| `GET /ledger/rejections?from=0` | | `node, total, rejections: [{index, party, kind, error, detail}]` |
| `POST /ledger/submit` | signed request (section 5) | `200 {ok: true, index, seq, entry_hash, epoch, node, term, commit_index, chain_head[, duplicate, duplicate_index]}`; `409 {ok: false, index, error, detail, ...}` refused by protocol rules (logged); `403 {ok: false, error: bad_signature or unknown_party or role_not_allowed or wrong_cluster, detail, logged: false}`; `400 {..., error: malformed or bad_version or unknown_kind, logged: false}`; `307 {error: not_leader, leader, leader_url, retry: true}` with `Location`; `503 {error: no_leader or lost_leadership, retry: true}`; `504 {error: commit_timeout, retry: true}`. For 503/504 the outcome is unknown: resend the same signed request. |
| `GET /events` | | Server-Sent Events. `event: hello` (data = /status). `role {role, term, leader}`, `leader {leader, term}`, `term {term, role, leader}`, `commit {term, commit_index, last_applied, chain_length, chain_head}` (at most every 100 ms), `audit {ok, tampered_replicas, n_findings, duration_ms, first_findings}`, `tamper {index, op, path, at}`. Every event also has `node` and `ts`. Keep-alive comment every 15 s. |
| `GET /audit` | | audit report (section 6), run by this replica over all replicas |
| `GET /audit/log?full=0` | | `node, genesis_hash, commit_index, last_applied, chain_head, chain_applied_index, chain_length, disk_hashes[], memory_hashes[]` |
| `GET /audit/log?full=1&from=&to=` | | `node, from, to, records: [{i, t, e}]` read from disk (committed range only) |
| `GET /genesis` | | `genesis_hash, genesis, nodes` |
| `POST /raft/vote` | `{term, candidate, last_log_index, last_log_term}` | `{term, granted}` |
| `POST /raft/append` | `{term, leader, prev_index, prev_term, entries: [[term, entry], ...], commit}` | `{term, success, match_index}` or `{term, success: false, conflict_index, conflict_term}` |

Admin hooks (replica started with `--admin`; tamper and inject also need `--allow-tamper`, demo only):
`POST /admin/crash` (exit 137 after 50 ms, no cleanup), `POST /admin/stop` (graceful),
`POST /admin/partition {"peers": [ids] (default all), "ms": optional}` (drop Raft RPCs to and from
them), `POST /admin/heal`, `POST /admin/tamper {"op": "flip", "index": i, "path": "req.body.predictions_sha256"}`
or `{"op": "set", "index", "path", "value"}` or `{"op": "swap", "i", "j"}` (edits this replica's disk
only), `POST /admin/inject {"request": <any request>}` (leader only: puts it in the Raft log without
the signature precheck, to show the state machine refusing it).

Launcher control API (`launcher up`, default `http://127.0.0.1:7100`; kills are real process kills):
`GET /cluster` (nodes with url, pid, alive; recent actions), `GET /cluster/status` (every node's
/status or null), `POST /cluster/nodes/{id}/kill` (SIGKILL; TerminateProcess on Windows),
`POST /cluster/nodes/{id}/start`, `POST /cluster/nodes/{id}/restart`,
`POST /cluster/nodes/{id}/tamper` (same body as /admin/tamper; works on stopped replicas; needs
`--allow-tamper`), `GET /cluster/audit[?offline=1]`.

## 8. Running it

```sh
pip install -r distributed/ledger/requirements.txt     # aiohttp, cryptography (+ pytest, matplotlib)

# local cluster of 3 processes, control API on :7100
python -m distributed.ledger.launcher init --dir distributed/ledger/runs/demo --nodes 3
python -m distributed.ledger.launcher up --dir distributed/ledger/runs/demo --admin --allow-tamper

# client (keys are in runs/demo/keys/<party>.key)
C=distributed/ledger/runs/demo/cluster.json
python -m distributed.ledger.client --cluster $C status
python -m distributed.ledger.client --cluster $C --party gt seal --sealed-file S.parquet --manifest-file M.parquet
python -m distributed.ledger.client --cluster $C --party m01 commit --model-id E2 --predictions-file P.parquet
python -m distributed.ledger.client --cluster $C --party gt reveal --sealed-file S.parquet
python -m distributed.ledger.client --cluster $C entries
python -m distributed.ledger.audit --cluster $C

# demo of what Raft misses and the audit catches
curl -X POST localhost:7100/cluster/nodes/n2/kill
curl -X POST localhost:7100/cluster/nodes/n2/tamper -H 'Content-Type: application/json' -d '{"op":"flip","index":3}'
curl -X POST localhost:7100/cluster/nodes/n2/start
curl localhost:7100/cluster/audit

# docker: N containers, optional egress delay with tc netem
python -m distributed.ledger.launcher compose --dir distributed/ledger/runs/docker3 --nodes 3
cd distributed/ledger/runs/docker3 && NETEM_DELAY_MS=10 docker compose up -d --build
# clients on the host use cluster.host.json (published ports)
```

Estimation code: `estimation.ledger.open_ledger(path)` returns the old local `BlindLedger(path)`
unless `CARBON_LEDGER_CLUSTER=<cluster.json>` is set; then it returns `ReplicatedBlindLedger` with
the same methods (`seal_ground_truth`, `commit_predictions`, `reveal_ground_truth`, `append`,
`entries`, `current_epoch`, `committed_models`, `verify`). Party ids default to `gt`, `m01`, `ev`
(`CARBON_LEDGER_GT`, `CARBON_LEDGER_MODEL`, `CARBON_LEDGER_EVAL`). The existing scripts still call
`BlindLedger(...)` directly; switching one of them is a one-line change.

Tests: `cd distributed/ledger && python -m pytest tests -q`. They cover election safety (at most
one leader per term over many leader crashes), log matching, leader completeness and durability of
acknowledged writes across crashes and restarts, a committed entry surviving a leader crash,
unavailability without a majority, redirection, the vote and AppendEntries rules, torn-write
recovery, every protocol refusal, signature forgery, replay, and audit detection of content
edits, reorders, insider re-signing, edits made while running, and forged entries injected by a
leader.

## 9. Reproducing the experiments

All drivers write raw per-trial JSON to `data/estimation/results/ds/ledger/<out>/`; then
`python -m distributed.ledger.bench.summarize` recomputes `summary.json` and `figures/` from those
files. `bench/run_all.sh` is the exact sequence used for L1 to L4. Run from the repo root with the
packages in `requirements.txt` installed. The reported runs used the home PC (Linux, Intel
i5-10400F, 6 cores / 12 threads, NVMe, Python 3.14.4, aiohttp 3.14.5, cryptography 51.0.1); every
replica and every client was a separate OS process on that one host unless stated otherwise, so
clients and replicas share the CPU.

| Exp | Command | What a trial is |
|---|---|---|
| L1 processes | `python -m distributed.ledger.bench.l1_latency --out l1_proc --nodes 3 5 --clients 1 4 16 --trials 5` | fresh cluster, seal, then c client processes in closed loop for 2 s warm-up + 15 s measured |
| L1 docker | `python -m distributed.ledger.bench.l1_latency --out l1_docker_netem0 --backend docker --netem-ms 0 --trials 3` and `--out l1_docker_netem10 --netem-ms 10` | same, replicas in containers on one bridge network, `tc netem delay` on each container's egress (node-to-node RTT + 2 x delay, client RTT + 1 x delay) |
| L2 | `python -m distributed.ledger.bench.l2_failover --out l2_lan --nodes 3 5 --trials 35` and `--out l2_fast --trials 30 --election-min 150 --election-max 300 --heartbeat 30` | converge, wait U(0.5, 1.5) s, SIGKILL the leader process, measure new leader and first commit, restart it |
| L3 | `python -m distributed.ledger.bench.l3_chaos --out l3_chaos --nodes 5 --chaos-s 300 --majority-s 30 --seed 7` and `--nodes 3 --chaos-s 180 --seed 8` | one long run per N |
| L4 | `python -m distributed.ledger.bench.l4_tamper --out l4_tamper` | parts A (8 trials per attack), B (20), C (3), D (3 per size) |
| L5 | see below | one cluster across two machines |

L5 (replicas on two machines over Tailscale): create the cluster once and copy the run directory
(cluster.json and keys) to both machines, then start each machine's replicas and run the driver on
the PC:

```sh
python -c "from distributed.ledger.cluster import make_cluster; make_cluster('distributed/ledger/runs/l5', 3, base_port=7811, node_hosts=['<PC tailscale ip>', '<PC tailscale ip>', '<laptop tailscale ip>'], name='carbon-blind-ledger-l5')"
# on the PC
python -m distributed.ledger.launcher up --dir distributed/ledger/runs/l5 --nodes n1,n2 --control-host <PC ip> --control-port 7810
# on the laptop
python -m distributed.ledger.launcher up --dir distributed/ledger/runs/l5 --nodes n3 --control-host <laptop ip> --control-port 7810
# on the PC
python -m distributed.ledger.bench.l5_cross_machine --cluster distributed/ledger/runs/l5/cluster.json \
  --control n1=http://<PC ip>:7810,n2=http://<PC ip>:7810,n3=http://<laptop ip>:7810 --ping-host <laptop ip>
```

## 10. Results (all measured; raw JSON next to `summary.json`)

Means are given as mean +/- SD. Latency statistics pool every measured request of every trial;
throughput mean and SD are across trials. Unless stated, all replicas and clients ran as separate
processes on the one PC described in section 9 (so at c = 16 and N = 5, 21 Python processes share
12 hardware threads; how much of the latency growth with c is CPU contention was not separated).

### L1 commit latency and throughput (processes, `l1_proc`, fsync on, fresh cluster per trial)

Latency = POST to committed-and-applied answer at the client (HTTP, replication to a majority with
fsync, Ed25519 verification and state machine on the leader). Signing is excluded (measured
0.091 ms on average per request, over 210 client processes).

| N | clients | trials | requests | throughput (req/s) | latency mean (ms) | p50 | p95 | failed |
|---|---|---|---|---|---|---|---|---|
| 3 | 1 | 5 | 23963 | 319.5 +/- 7.2 | 3.06 +/- 0.63 | 2.95 | 3.91 | 0 |
| 3 | 4 | 5 | 68628 | 915.0 +/- 44.1 | 4.29 +/- 0.80 | 3.99 | 5.76 | 0 |
| 3 | 16 | 5 | 117874 | 1571.7 +/- 53.8 | 10.08 +/- 1.67 | 9.82 | 12.68 | 0 |
| 5 | 1 | 5 | 19690 | 262.5 +/- 7.4 | 3.74 +/- 0.41 | 3.64 | 4.32 | 0 |
| 5 | 4 | 5 | 55394 | 738.6 +/- 30.4 | 5.33 +/- 0.95 | 5.18 | 6.92 | 0 |
| 5 | 16 | 5 | 98584 | 1314.5 +/- 50.8 | 12.07 +/- 1.62 | 11.90 | 14.69 | 0 |

No trial had a leader change. Figure: `figures/l1_latency_throughput.png`.

DOCKER_L1_PLACEHOLDER

### L2 leader failover (SIGKILL of the leader process, `l2_lan` and `l2_fast`)

time to leader = the new leader's own clock reading of when it won minus the moment the leader was
killed (same host, same clock). time to commit = when a client that still believed in the old
leader got its next append committed (it retries every 10 ms, skips a node for 1 s after a
connection failure).

| heartbeat / election timeout (ms) | N | trials | time to leader (ms) | p50 | p95 | time to commit (ms) | p50 | p95 | terms used (1 = no split vote) | inside / below / above the timeout range |
|---|---|---|---|---|---|---|---|---|---|---|
| 50 / 300 to 600 | 3 | 35 | 493.5 +/- 224.0 | 432.7 | 927.9 | 505.3 +/- 224.3 | 438.9 | 940.1 | 1: 29, 2: 5, 3: 1 | 29 / 0 / 6 |
| 50 / 300 to 600 | 5 | 35 | 379.9 +/- 85.7 | 363.5 | 484.8 | 391.7 +/- 85.6 | 377.1 | 494.8 | 1: 34, 2: 1 | 32 / 2 / 1 |
| 30 / 150 to 300 | 3 | 30 | 252.9 +/- 117.7 | 219.0 | 463.7 | 264.6 +/- 117.6 | 228.1 | 476.3 | 1: 24, 2: 5, 3: 1 | 24 / 0 / 6 |
| 30 / 150 to 300 | 5 | 30 | 188.0 +/- 24.0 | 184.4 | 226.7 | 200.5 +/- 22.6 | 196.5 | 234.4 | 1: 30 | 27 / 3 / 0 |

Every client append after a failover committed (0 failures in 130 trials). Every trial that took
longer than the maximum election timeout used more than one term (a split vote), and every split
vote landed above the range; trials slightly below the range happen because a follower's timer
starts at the last heartbeat it received before the kill, up to one heartbeat earlier. With N = 3
only two candidates remain, and when their timers fire within one vote round trip they split the
vote (6 of 35 and 6 of 30 trials); with N = 5 the earliest of four timers usually wins alone.
Figure: `figures/l2_failover_vs_timeout.png`.

### L3 safety under chaos (`l3_chaos`)

| | N = 5 | N = 3 |
|---|---|---|
| chaos phase (at most f replicas down at once) | 300 s, f = 2 | 180 s, f = 1 |
| SIGKILLs (of which the leader) / restarts | 134 (91) / 134 | 76 (47) / 76 |
| max replicas down during chaos | 2 | 1 |
| client requests / acknowledged / not acknowledged | 31133 / 31121 / 12 | 21533 / 21521 / 12 |
| acknowledged writes missing or changed afterwards | **0** | **0** |
| (party, nonce) appearing twice in the chain | 0 | 0 |
| retries answered as duplicates (applied once) | 88 | 22 |
| Raft log length / chain length at the end | 31258 / 31122 | 21573 / 21522 |
| replicas with an identical chain head | 5 of 5 | 3 of 3 |
| majority down (30 s): requests sent / acknowledged before recovery | 12 / **0** | 16 / **0** |
| survivors' commitIndex during the majority-down phase (min, max over samples) | 30430, 30440 (n1 and n2 differed by 10 and neither moved) | 20754, 20754 |
| first acknowledgement after the majority returned | 0.77 s | 0.88 s |
| online audit (all replicas): findings / entries replayed / chain ok / bad signatures | 0 / 31258 / yes / 0 | 0 / 21573 / yes / 0 |
| offline audit of the data directories | ok, 0 findings | ok, 0 findings |
| ack latency during chaos (ms): mean +/- SD, p50, p95 | 19.37 +/- 100.95, 4.52, 15.04 | 14.65 +/- 88.57, 4.14, 8.21 |

The 12 unacknowledged requests in each run are exactly the ones sent while the majority was down
that gave up after their 10 s retry budget (errors: `no_leader`, plus 3 connection errors at N = 5);
none of them was committed later. In the N = 3 run, 4 more requests sent during that phase were
still retrying when the majority returned and were acknowledged after recovery. Terms grew to 215
and 151 because candidates without a majority keep timing out and incrementing the term (there is
no pre-vote). Figure: `figures/l3_chaos_timeline_n5.png` (the commit rate falls during the run; a
plausible cause, not measured, is that every restarted replica replays and re-verifies its whole
log because there are no snapshots).

### L4 tampering and forgery (`l4_tamper`, 3 replicas, about 52 log entries per trial)

Part A, a follower's disk edited while it is stopped, then restarted (8 trials per attack, fresh
cluster each):

| attack | Raft noticed | 10 new commits accepted with the tampered replica in the cluster | audit named exactly that replica and those indices | tampered copy's signature | audit wall time (ms) |
|---|---|---|---|---|---|
| flip one hex digit of a signed digest | 0 of 8 | 8 of 8 | 8 of 8 | invalid | 20.9 +/- 14.8 (p50 13.3) |
| swap two validly signed entries (reorder) | 0 of 8 | 8 of 8 | 8 of 8 | valid | 22.7 +/- 8.2 (p50 24.3) |
| operator who is that model owner re-signs a new digest | 0 of 8 | 8 of 8 | 8 of 8 | valid | 21.4 +/- 16.7 (p50 12.8) |

"Raft noticed" means any of: a commit failed, the replica did not reach the leader's commitIndex, a
safety-violation counter, or an error in the replica's log. Swap and re-sign pass signature checks;
only the comparison with the other replicas exposes them.

Part B, a follower's disk edited while it runs, external auditor every 1 s: 20 of 20 detected and
attributed to the right replica (findings `content_divergence` and `disk_differs_from_memory`);
detection latency 557.4 +/- 267.7 ms (p50 586.4, p95 867.4, min 18.1, max 886.0), consistent with
the 1 s polling period plus one audit (single audit 18.2 +/- 13.2 ms over 69 audits).

Part C, forgery and protocol rules (3 trials, identical outcome in each):

| attempt | outcome |
|---|---|
| request signed with an unregistered key, claiming to be m01, via the API | 403 `bad_signature`, not logged, log and chain unchanged |
| valid request whose body was edited after signing | 403 `bad_signature` |
| the same forged request injected into the Raft log by the leader (`/admin/inject`) | committed at Raft index 8, refused with `bad_signature` by the state machine on all 3 replicas, chain unchanged; audit ok with `refused_by_state_machine: {bad_signature: 1}` |
| replay of an accepted request (same nonce) | 200 with `duplicate: true` and the original seq; chain grew by 1 in total, not 2 |
| reveal with a wrong digest | 409 `reveal_mismatch` |
| reveal with the right digest, then a model owner commits | 200, then 409 `late_commit` |
| model owner tries to seal | 403 `role_not_allowed` |

Part D, audit wall time vs log length (3 replicas, 3 runs each): 1002 entries 179.7 +/- 19.9 ms
online, 159.0 +/- 3.2 ms offline; 5002 entries 839.7 +/- 24.8 / 800.4 +/- 11.0 ms; 20002 entries
3330.8 +/- 112.9 / 3181.5 +/- 16.5 ms. Roughly linear, about 0.17 ms per entry. The offline audit
(no HTTP) is within 5 % of the online one, so the time is local work (hashing every line, replaying
the reference log with signature verification); the split between those was not profiled.

### L5 one cluster across two machines (`l5_cross_machine`)

n1 and n2 on the PC, n3 on the laptop (Windows 11), connected over Tailscale; ping PC to laptop
4.6 / 12.1 / 38.4 ms (min / avg / max, 50 packets). Clients on the PC, 15 s windows, LAN timing
profile. With 2 of 3 replicas on the PC, where the leader sits decides what a commit costs:

| leader on | clients | windows | windows with a leader change | throughput (req/s) | latency mean (ms) | p50 | p95 |
|---|---|---|---|---|---|---|---|
| PC (n1) | 1 | 3 | 1 | 292.9 +/- 6.0 | 3.35 +/- 4.67 | 3.28 | 3.58 |
| PC (n1) | 4 | 3 | 0 | 768.0 +/- 0.3 | 5.13 +/- 1.12 | 5.12 | 6.17 |
| laptop (n3) | 1 | 3 | 1 | 46.4 +/- 10.8 | 21.42 +/- 24.31 | 19.68 | 42.17 |
| laptop (n3) | 4 | 3 | 0 | 138.1 +/- 5.9 | 28.87 +/- 11.26 | 26.23 | 45.40 |

In one laptop-leader window with 1 client the leadership moved to the PC mid-window (its p50 fell
to 3.6 ms), so that row mixes placements; without that window: 2 windows, 1204 requests,
24.73 +/- 14.72 ms, p50 21.44, p95 40.67, 40.1 +/- 0.8 req/s. The cause of the two mid-window
leader changes was not instrumented. Failover across machines (20 SIGKILLs of the leader through
the machines' control APIs, 14 on the PC, 6 on the laptop): time until the driver saw a new leader
554.6 +/- 372.5 ms (p50 409.9, p95 1042.1), until the next commit 617.0 +/- 355.1 ms (p50 525.6,
p95 1061.2); all 20 commits succeeded. Times start just before the kill request to the machine's
control API (that request took 17 to 32 ms to the laptop). In 5 of the 6 laptop-leader kills the
client needed 2 attempts and committed at 534 to 547 ms although a new leader existed after 310 to
433 ms: its first attempt went to the dead laptop replica and ended only at the client's 0.5 s
connect timeout (consistent with the Windows firewall dropping, rather than refusing, connections to
a closed port; not verified separately). After the run the
cross-machine audit replayed 63090 entries with 0 findings, chain ok, all 3 replicas identical
(10.8 s, including transfer from the laptop).

## 11. What was not done, and known limitations

* Byzantine fault tolerance: not implemented (section 2). Censorship by a leader is not prevented.
* Snapshots, log compaction, membership changes, pre-vote, read leases: not implemented. Without
  pre-vote, a replica that was partitioned or restarted can raise the term and depose a healthy
  leader; terms also inflate while a majority is down.
* The ledger keeps every applied result for deduplication and replays the whole log after every
  restart; both grow without bound.
* Raft RPCs are JSON over HTTP/1.1 with one outstanding AppendEntries per follower (no pipelining);
  throughput numbers are for this Python implementation, not for Raft in general.
* Clients and replicas shared one machine in L1 to L4; no measurement isolates their CPU contention.
* The audit trusts that each replica serves its own disk honestly; a replica that runs modified code
  can lie in its answers. Its value is that honest replicas cannot be silently outvoted on content
  they hold, and that forged content fails its signature anywhere it is replayed.
* Only one cross-machine topology (2 + 1 over Tailscale) was run; the third machine available (the
  production VPS) was deliberately not used for benchmarks.
