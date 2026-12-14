# Can Satellites Replace the Field Plot?

A blind benchmark of satellite forest carbon against standard-formula field ground truth, conformal crediting
with a calibrated over-crediting risk, and the distributed system that runs the protocol: a fault-tolerant job
system for satellite feature extraction and a Raft-replicated, signed, tamper-evident ledger for the blind
seal, commit, and reveal steps.

Research project of the NusaCarbon team, Computer Science Department, Bina Nusantara University, for
Research Methodology and Distributed Systems (COMP6705001).

| What | Where |
|---|---|
| Conference paper (IEEE, 7 pages) | [`docs/carbon_paper.pdf`](docs/carbon_paper.pdf) (source `docs/carbon_paper.tex`) |
| Extended version (all tables, full distributed design) | [`docs/carbon_paper_extended.pdf`](docs/carbon_paper_extended.pdf) |
| Presentation (16 slides, Beamer) | [`docs/carbon_slides.pdf`](docs/carbon_slides.pdf) (source `docs/carbon_slides.tex`) |
| Map lab: draw a box on satellite imagery, the frozen method scans it on the job cluster | https://lab.nusacarbon.com/ |
| Live distributed systems lab: kill workers, the coordinator, Raft leaders; tamper with a replica | https://lab.nusacarbon.com/lab/ |
| Measured distributed systems results | https://lab.nusacarbon.com/systems/ |
| Research results dashboard | https://lab.nusacarbon.com/research/ |

## The question and the design

A carbon credit is issued on a number computed by a fixed chain: field crews measure every stem, a pantropical
allometric equation turns diameter, height, and wood density into biomass, and fixed factors turn biomass into
carbon and CO2e. Satellite platforms promise to replace the field visit. We test, blind, how close they get.

* The **right grid** computes field ground truth to SNI 7724, IPCC, CDM, Verra, and Gold Standard rules and is
  **sealed** before any estimate is made.
* The **left grid** sees only plot coordinates and dates and estimates carbon from time-matched Sentinel-1/2,
  Landsat, PALSAR, canopy height, and GEDI.
* A **ledger** records seal, commit (digest of every prediction file), and reveal, so the order of events can be
  checked by a third party.

| RQ | Question | Headline answer |
|---|---|---|
| RQ1 | How far is a blind satellite estimate from the field answer? | 21% rRMSE on 1 ha plots, 7 to 9% on project totals outside Indonesia, about 100% on small Indonesian plots |
| RQ2 | Which inputs and learners close the gap; can trees be counted from space? | Canopy height and GEDI cut 9 points; counting trees on a 1 m map finds 25% of the carbon |
| RQ3 | How often do clouds hide a plot; can uncertainty stay honest? | 21.5% of Sentinel-2 looks are clear in Indonesia; cloud-aware CQR keeps 90% coverage |
| RQ4 | Can a credit be issued at a stated risk? | Conformal crediting meets a 10% over-crediting target for five maps, invariant to map inflation |
| RQ5 | Can the protocol run as a distributed system that survives crashes and a dishonest operator? | Every killed worker detected within 1.04 s with bit-identical results; no acknowledged ledger write lost under 210 kills; every tampered replica named by the audit |

## Distributed system

```
            dashboard / lab controller                      workers: OS processes, containers, other machines
   POST /api/admin/jobs  GET /api/state  GET /api/events (SSE)      |  register, heartbeat (own coroutine)
                    \           |           /                       |  POST /api/lease (long poll)
                     +--------------------------+  HTTP (aiohttp)   |  PUT /api/results/{key} (+ next lease)
                     |       coordinator        | <-----------------+
                     | jobs, task state machine |
                     | leases + failure sweeper |  ---> results/<key>.json   content-addressed store
                     | scheduler per job        |  ---> wal.jsonl            write-ahead log, replayed on restart
                     +--------------------------+

   right grid (seal, reveal)   left grid (commit)            auditor
              \                    /                            |  compares every replica, index by index
               v  Ed25519-signed  v                             v
        +-------------+  AppendEntries  +-------------+  +-------------+
        | n1  leader  | --------------> | n2 follower |  | n3 follower |   Raft: an entry commits on a majority
        | log + chain |  -------------------------------> | log + chain |   each replica re-checks signatures,
        +-------------+                 +-------------+  +-------------+   roles, protocol order; hash chain
```

**Job system** (`distributed/cluster/`, [README](distributed/README.md)):
* **Leases and failure detection.** Workers pull time-boxed leases and heartbeat on a separate coroutine. A
  sweeper declares a silent worker dead within `(T - h, T + s]` of its crash and re-places its work.
* **Exactly-once effect.** Delivery is at-least-once; the effect is exactly-once because results are stored
  under the SHA-256 task key after a digest check, written atomically, and the first upload wins.
* **Write-ahead log.** Every transition is logged before it is acknowledged; a killed coordinator replays the
  log and reconciles with the result store.
* **Five placement policies.** `tile` and `ring` (consistent hashing), `lpt` (Graham), `queue` (shared FIFO),
  and `affinity` (hashed home queues plus work stealing).

**Replicated ledger** (`distributed/ledger/`, [README](distributed/ledger/README.md)):
* **Raft.** Our own implementation: elections, log replication, and fsync before any reply that depends on it.
  A leader that loses its majority steps down.
* **Blind-protocol state machine.** Requests are Ed25519-signed, and every replica checks party, role, and
  protocol order. No commit is accepted after a reveal, and a reveal must match its seal.
* **Hash chain and audit.** Accepted entries form a SHA-256 hash chain. The cross-replica audit names any
  replica whose disk was edited, which Raft itself never notices.
* **Trust model.** It tolerates crashes, and detects (does not prevent) one dishonest operator. Byzantine
  tolerance would need 3f+1 replicas.

### Measured results

All failures are real (SIGKILL or `docker kill`). Machines: a desktop PC (i5-10400F, 12 threads, Ubuntu) and
a laptop (Ryzen 9 7940HS, 16 threads, Windows), joined over Tailscale. Every number below comes from the raw
per-trial JSON in [`data/estimation/results/ds/`](data/estimation/results/ds/) (see `summary.md` and
`ledger/summary.json`).

| Experiment | Result |
|---|---|
| E1 placement, 2,052 tasks, 16 workers | `affinity` 13.2 s (load factor 1.02, 83% scene reuse); `queue` 14.6 s (44% reuse); `lpt` 15.0 s; `ring` 33.0 s; `tile` 66.9 s (load factor 5.2) |
| E3 scaling, 1 to 32 workers | speed-up 29.8 (`affinity`), 27.1 (`queue`), 20.2 (`lpt`) on 32 workers (trace); on the real API 32 workers were no faster than 8, because the external service is the bottleneck |
| E2 faults | 75 worker kills detected in 0.78 to 1.04 s (bound 0.75 to 1.05 s); one re-executed task per kill; coordinator back in 0.21 s; results bit-identical in all 130 fault runs |
| E4 two machines | 4 PC + 4 laptop workers: 28.7 s, laptop did 48% of the tasks |
| L1 ledger commit | 3 replicas: 321 entries/s at p50 2.9 ms (1 client), 1,557/s (16 clients) |
| L2 leader failover | new leader 0.40 s after SIGKILL of the leader (35 trials); every slower trial was a split vote |
| L3 chaos | 134 kills in 300 s on 5 replicas: 0 of 31,121 acknowledged writes lost; no writes with a majority down |
| L4 tampering | Raft noticed 0 of 24 edited replicas; the audit named 24 of 24, and 20 of 20 live edits within 0.56 s |
| L5 two machines | leader beside the majority 3.3 ms per commit, leader across Tailscale 17 ms |

## Team and contributions

Every author contributed to the research; the code was written by Riki Awal Syahputra and Kenny Tang. Roles
follow the CRediT taxonomy.

| Author | Role | Main contribution |
|---|---|---|
| Riki Awal Syahputra | Lead | Two-grid blind protocol and conformal crediting; estimation pipeline (right grid, satellite extraction, models, evaluation); distributed job system and Raft-replicated ledger; all experiments and benchmarks; the live lab; writing of both papers and the slides |
| Kenny Tang | Software, research | First-stage ground-truth pipeline (registry and plot-inventory ingestion with formula verification); manuscript setup, figures, references |
| Richard Hans | Research | Satellite biomass products, cloud cover over Indonesia, distributed systems literature; checking results against published values |
| Evelyn Jane Sutjiadi | Research | Carbon standards (SNI 7724, IPCC, CDM AR-TOOL14, Verra VM0047, Gold Standard), allometry and crediting rules; checking the right grid against them |
| Yenny Chen | Supervision | Supervision, review of the methodology and the manuscript |
| Jude Joseph Lamug Martinez | Supervision | Supervision, review of the methodology and the manuscript |

The full CRediT matrix is in the extended paper (Author Contributions).

## Repository layout

```
docs/                       papers (LaTeX + PDF), figures, references
estimation/                 the research pipeline: right grid, left-grid extraction and models, evaluation,
                            conformal crediting, tree counting, simulations, the original single-host runner
                            and ledger (runner.py, ledger.py)
distributed/cluster/        job system: coordinator, workers, scheduler, write-ahead log, result store
distributed/ledger/         Raft-replicated signed ledger, audit, launcher, client
distributed/bench/          job system experiments (E1 to E4), summaries, paper figure
distributed/ledger/bench/   ledger experiments (L1 to L5), summaries, figures
distributed/docker/         Dockerfile and compose file for the job system
lab/                        live demo controller behind lab.nusacarbon.com (one container)
dashboard/                  static Next.js dashboard: map lab, live lab, systems, research
data/estimation/results/    every result file; ds/ holds the distributed system runs
src/, run_pipeline.py       earlier ground-truth dataset ingestion tools (see below)
```

## Running it

Python 3.10 or newer. `pip install -r distributed/requirements.txt -r distributed/ledger/requirements.txt`.

```sh
# job system: a coordinator and 4 worker processes on this machine, then a job on the trace workload
python -m distributed.cluster local --workers 4 --port 8700
python -m distributed.cluster submit --policy affinity --workload trace --scale 0.01 --cost-model --wait

# replicated ledger: 3 processes and a control API on :7100
python -m distributed.ledger.launcher init --dir distributed/ledger/runs/demo --nodes 3
python -m distributed.ledger.launcher up --dir distributed/ledger/runs/demo --admin --allow-tamper
python -m distributed.ledger.audit --cluster distributed/ledger/runs/demo/cluster.json

# the live lab locally (serves dashboard/out after `cd dashboard && npm run build`)
python -m lab.controller --port 8080          # http://127.0.0.1:8080/lab/

# tests
python -m pytest distributed/tests -q
cd distributed/ledger && python -m pytest tests -q && cd ../..
python -m pytest lab/tests -q
```

Reproducing the experiments, with the exact commands and the machines each ran on, is described in
[`distributed/README.md`](distributed/README.md) and [`distributed/ledger/README.md`](distributed/ledger/README.md).
`python distributed/bench/paper_figures.py` redraws the job-system figure of the extended paper.

## Earlier tooling: ground-truth dataset ingestion

`run_pipeline.py`, `compare_custom_algorithm.py`, and `src/` are the project's first stage. They are a
scraper and formula verifier that built standardized ground-truth tables from carbon registries (Verra VCS,
Gold Standard, ACR, CAR, ART-TREES, Cercarbono) and open plot inventories (Chave et al. 2014, allodb, USFS
FIA, TropiSAR and AfriSAR, FAO FRA). Each row has its input variables, the standard formula, the outcome, and
both the measurement and ingestion timestamps; the formulas are documented in
[`docs/METHODOLOGY_AND_FORMULAS.md`](docs/METHODOLOGY_AND_FORMULAS.md).

```sh
python3 run_pipeline.py                 # build the tables into data/processed and data/sqlite
python3 run_pipeline.py --force-refresh # download every raw source again
python3 compare_custom_algorithm.py     # score your own estimator against the ground truth
```
