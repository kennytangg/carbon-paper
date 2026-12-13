#!/bin/bash
# How the experiments were run on the home PC (12 cores, Linux): three independent streams.
#   A: E1 then E2 (processes, coordinator restart, TTL sweep, docker)      trace workload
#   B: E3 scaling                                                           trace workload
#   C: E3 real-API confirmatory run                                         REAL workload (network bound)
# Every run inside a stream is sequential and starts fresh processes; loadmon.py records the machine load.
#   bash distributed/bench/run_pc_streams.sh A|B|C|load SCALE
set -u
cd "$(dirname "$0")/../.."
PY=${PY:-/home/etzalon/ds/venv/bin/python}
SCALE=${2:-0.002}
R=data/estimation/results/ds
mkdir -p "$R" logs
case "$1" in
  A)
    $PY distributed/bench/experiments.py e1 --trials 5 --scale "$SCALE" --run-root /tmp/ds-A
    $PY distributed/bench/e2_faults.py procs --trials 5 --workers 16 --scale "$SCALE" --run-root /tmp/ds-A
    $PY distributed/bench/e2_faults.py coord --trials 5 --workers 16 --scale "$SCALE" --run-root /tmp/ds-A
    $PY distributed/bench/e2_faults.py ttl --trials 5 --workers 16 --scale "$SCALE" --run-root /tmp/ds-A
    $PY distributed/bench/e2_faults.py fsync --trials 5 --workers 16 --scale "$SCALE" --run-root /tmp/ds-A
    docker build -q -f distributed/docker/Dockerfile -t ds-cluster .
    $PY distributed/bench/e2_faults.py docker --trials 5 --workers 16 --scale "$SCALE" --run-root /tmp/ds-A
    ;;
  B)
    $PY distributed/bench/experiments.py e3 --trials 5 --scale "$SCALE" --run-root /tmp/ds-B
    ;;
  C)
    $PY distributed/bench/experiments.py e3real --trials 3 --limit "${LIMIT:-100}" --workers "${REAL_WORKERS:-8,16,32}" --run-root /tmp/ds-C
    ;;
  load)
    $PY distributed/bench/loadmon.py --out "$R/pc_load.jsonl" --every 30
    ;;
esac
