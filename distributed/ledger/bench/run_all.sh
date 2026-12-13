#!/bin/sh
# The exact sequence used for the reported runs (home PC: Linux, 12 cores). Run from the repo root.
# Raw JSON lands in data/estimation/results/ds/ledger/<out>/.
set -e
PY=${PY:-python}
$PY -m distributed.ledger.bench.l1_latency --out l1_proc --nodes 3 5 --clients 1 4 16 --trials 5
$PY -m distributed.ledger.bench.l2_failover --out l2_lan --nodes 3 5 --trials 35
$PY -m distributed.ledger.bench.l2_failover --out l2_fast --nodes 3 5 --trials 30 --election-min 150 --election-max 300 --heartbeat 30
$PY -m distributed.ledger.bench.l3_chaos --out l3_chaos --nodes 5 --chaos-s 300 --majority-s 30 --seed 7
$PY -m distributed.ledger.bench.l3_chaos --out l3_chaos --nodes 3 --chaos-s 180 --majority-s 30 --seed 8
$PY -m distributed.ledger.bench.l4_tamper --out l4_tamper
$PY -m distributed.ledger.bench.l1_latency --out l1_docker_netem0 --backend docker --netem-ms 0 --nodes 3 5 --clients 1 4 16 --trials 3
$PY -m distributed.ledger.bench.l1_latency --out l1_docker_netem10 --backend docker --netem-ms 10 --nodes 3 5 --clients 1 4 16 --trials 3
