#!/bin/sh
# The exact sequences used for the reported runs (home PC: Linux, 12 threads). Run from the repo root.
# Raw JSON lands in data/estimation/results/ds/ledger/<out>/; then run
#   python -m distributed.ledger.bench.summarize
set -e
PY=${PY:-python}

# First runs (overlapped another project's workload on the PC; host CPU not recorded).
$PY -m distributed.ledger.bench.l1_latency --out l1_proc --nodes 3 5 --clients 1 4 16 --trials 5
$PY -m distributed.ledger.bench.l2_failover --out l2_lan --nodes 3 5 --trials 35
$PY -m distributed.ledger.bench.l2_failover --out l2_fast --nodes 3 5 --trials 30 --election-min 150 --election-max 300 --heartbeat 30
$PY -m distributed.ledger.bench.l3_chaos --out l3_chaos --nodes 5 --chaos-s 300 --majority-s 30 --seed 7
$PY -m distributed.ledger.bench.l3_chaos --out l3_chaos --nodes 3 --chaos-s 180 --majority-s 30 --seed 8
$PY -m distributed.ledger.bench.l4_tamper --out l4_tamper

# Re-runs with the host CPU sampler (CPU used by other processes recorded every second).
$PY -m distributed.ledger.bench.l1_latency --out l1_proc_r2 --nodes 3 5 --clients 1 4 16 --trials 5
$PY -m distributed.ledger.bench.l2_failover --out l2_lan_r2 --nodes 3 5 --trials 35
$PY -m distributed.ledger.bench.l2_failover --out l2_fast_r2 --nodes 3 5 --trials 30 --election-min 150 --election-max 300 --heartbeat 30
$PY -m distributed.ledger.bench.l1_latency --out l1_docker_netem0 --backend docker --netem-ms 0 --nodes 3 5 --clients 1 4 16 --trials 3
$PY -m distributed.ledger.bench.l1_latency --out l1_docker_netem10 --backend docker --netem-ms 10 --nodes 3 5 --clients 1 4 16 --trials 3
$PY -m distributed.ledger.bench.l4_tamper --out l4_tamper --parts d --suffix _r2
