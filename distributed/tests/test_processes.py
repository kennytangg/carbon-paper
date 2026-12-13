"""Multi-process tests: real coordinator and worker processes talking HTTP, real kills."""

import json
import time
from pathlib import Path

import pytest

from conftest import TEST_MODEL, make_tasks
from distributed.bench.harness import ProcCluster, run_job
from distributed.cluster.common import canonical, digest_of, task_key
from distributed.cluster.workloads import TraceWorkload


def expected_digests(tasks):
    out = {}
    for t in tasks:
        k = task_key(t)
        out[k] = digest_of(canonical(TraceWorkload.result(t, k)))
    return out


def spec(scale=1.0):
    return {"kind": "trace", "seed": 5, "scale": scale, "model": TEST_MODEL}


@pytest.mark.parametrize("policy", ["affinity", "lpt"])
def test_sigkilled_worker_tasks_finish_elsewhere_bit_identical(tmp_path: Path, policy):
    tasks = make_tasks(40)  # 160 tasks, about 25 ms each
    cl = ProcCluster(tmp_path / "c", coord_args=["--lease-ttl", "1.0", "--heartbeat", "0.25", "--sweep", "0.05"])
    try:
        cl.start_coordinator()
        cl.client.wait_ready()
        cl.start_workers(3)
        r = run_job(cl, 3, tasks, policy, spec(), kills=[{"target": "w01", "at": 0.25}], timeout=120)
        j = r["job"]
        assert j["done"] == len(tasks) and j["failed"] == 0
        assert r["digests"] == expected_digests(tasks), "every result bit-identical to the deterministic reference"
        k = j["kills"][0]
        assert k["target"] == "w01" and k["declared_dead_s"] is not None and k["declared_dead_s"] < 3.0
        # w01's work was finished by the survivors
        done_by_dead = j["per_worker"]["w01"]["done"]
        assert done_by_dead < len(tasks)
        assert j["counters"]["duplicate_conflicts"] == 0
        assert (tmp_path / "c" / "coord" / "results").exists()
    finally:
        cl.stop()


def test_coordinator_sigkill_and_wal_restart(tmp_path: Path):
    tasks = make_tasks(40)
    cl = ProcCluster(tmp_path / "c", coord_args=["--lease-ttl", "1.0", "--heartbeat", "0.25", "--sweep", "0.05"])
    try:
        cl.start_coordinator()
        cl.client.wait_ready()
        cl.start_workers(3)
        r = run_job(cl, 3, tasks, "affinity", spec(), kills=[{"target": "coordinator", "at": 0.4}], timeout=120)
        j = r["job"]
        assert j["done"] == len(tasks)
        assert r["digests"] == expected_digests(tasks)
        k = j["kills"][0]
        assert k["target"] == "coordinator" and k["replayed_records"] > 0 and k["downtime_s"] < 30
    finally:
        cl.stop()
