"""
E2 fault tolerance with REAL kills on the TRACE workload (durations sampled from measured real latencies).

  procs   coordinator + workers as OS processes; workers SIGKILLed. Per trial and policy: a fault-free baseline,
          one worker killed, and 25% of the workers killed, each kill at its own random progress point in [0.2, 0.6].
  coord   the coordinator SIGKILLed at a random progress point and restarted at once from its write-ahead log.
  docker  the same as procs and coord with Docker containers and `docker kill` (SIGKILL) / `docker start`.
  ttl     detection time against the lease TTL (heartbeat = TTL / 4), one worker killed.
  fsync   cost of the write-ahead log fsync policy (always / batch / none) on a fault-free run.

Every result of every run is compared with the fault-free run of the same trial and with the deterministic
reference digest of the trace result (TraceWorkload.result), so bit-identity is checked on all 2,052 tasks.

  python distributed/bench/e2_faults.py procs --trials 5 --workers 16 --scale 0.002
"""

from __future__ import annotations

import argparse
import json
import random
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from distributed.bench.experiments import TRACE_COORD  # noqa: E402
from distributed.bench.harness import (MODEL, RESULTS, DockerCluster, ProcCluster, compare_digests, cost_model,  # noqa: E402
                                       env_info, load_tasks, run_job, save, trace_spec)
from distributed.cluster.common import canonical, digest_of, task_key  # noqa: E402
from distributed.cluster.workloads import TraceWorkload  # noqa: E402


def reference_digests(tasks: List[Dict[str, Any]]) -> Dict[str, str]:
    out = {}
    for t in tasks:
        k = task_key(t)
        out[k] = digest_of(canonical(TraceWorkload.result(t, k)))
    return out


def kill_plan(kind: str, n_workers: int, rng: random.Random) -> List[Dict[str, Any]]:
    ids = [f"w{i:02d}" for i in range(n_workers)]
    if kind == "none":
        return []
    if kind == "kill1":
        return [{"target": rng.choice(ids), "at": round(rng.uniform(0.2, 0.6), 3)}]
    if kind == "kill25":
        return [{"target": w, "at": round(rng.uniform(0.2, 0.6), 3)} for w in rng.sample(ids, max(1, n_workers // 4))]
    if kind == "coord":
        return [{"target": "coordinator", "at": round(rng.uniform(0.2, 0.6), 3)}]
    raise ValueError(kind)


def run_once(mode: str, run_dir: Path, n_workers: int, tasks, policy: str, workload, params, kills,
             coord_args: List[str], method: str) -> Dict[str, Any]:
    if mode == "docker":
        cl = DockerCluster(run_dir, port=8790, coord_args=coord_args, worker_args=["--scene-cache", "32"], tag="dse2")
    else:
        cl = ProcCluster(run_dir, coord_args=coord_args, worker_args=["--scene-cache", "32"])
    for k in kills:
        k["method"] = method
    t0 = time.time()
    try:
        cl.start_coordinator()
        cl.client.wait_ready(timeout=60)
        cl.start_workers(n_workers)
        r = run_job(cl, n_workers, tasks, policy, workload, params=params, kills=kills, timeout=1800)
    finally:
        cl.stop()
    r["wall_s"] = round(time.time() - t0, 3)
    return r


def summarize_run(r: Dict[str, Any], ref: Dict[str, str], base: Optional[Dict[str, Any]], **cfg: Any) -> Dict[str, Any]:
    j = r["job"]
    rec = {**cfg, "makespan_s": j["makespan_s"], "done": j["done"], "failed": j["failed"],
           "throughput_tasks_per_s": j["throughput_tasks_per_s"], "lambda_busy": j["lambda_busy"],
           "scene_hit_rate": j["scene_hit_rate"], "steal_events": j["steal_events"], "counters": j["counters"],
           "duplicate_executions": j["counters"]["reissued_leases"],
           "duplicate_completions": j["counters"]["duplicate_uploads"],
           "kills": j["kills"], "kills_harness": r["kills_harness"], "worker_deaths": j["worker_deaths"],
           "vs_reference": compare_digests(r["digests"], ref), "wall_s": r["wall_s"],
           "wal": (r.get("coordinator") or {}).get("wal")}
    if base is not None:
        rec["baseline_makespan_s"] = base["makespan_s"]
        rec["extra_makespan_s"] = round(j["makespan_s"] - base["makespan_s"], 4)
        rec["extra_makespan_pct"] = round(100 * (j["makespan_s"] / base["makespan_s"] - 1), 3)
        rec["vs_fault_free"] = compare_digests(r["digests"], base["_digests"])
    return rec


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("part", choices=["procs", "coord", "docker", "ttl", "fsync"])
    ap.add_argument("--trials", type=int, default=5)
    ap.add_argument("--workers", type=int, default=16)
    ap.add_argument("--scale", type=float, default=0.002)
    ap.add_argument("--policies", default="lpt,queue,affinity")
    ap.add_argument("--ttls", default="0.5,1,2,4")
    ap.add_argument("--out", default=None)
    ap.add_argument("--run-root", default="/tmp/ds-e2")
    a = ap.parse_args()
    out = Path(a.out or RESULTS / f"e2_faults_{a.part}.json")
    doc = json.loads(out.read_text()) if out.exists() else None
    if not doc:
        doc = {"experiment": f"e2_faults_{a.part}", "workload": "trace", "scale": a.scale, "trace_model": MODEL.name,
               "env": env_info(), "n_workers": a.workers, "coordinator_args": TRACE_COORD,
               "kill_method": "docker kill (SIGKILL)" if a.part == "docker" else "SIGKILL (Popen.kill)",
               "trials": []}
    seen = {(t["trial"], t["policy"], t["scenario"], t.get("ttl") if a.part != "fsync" else t.get("fsync"))
            for t in doc["trials"]}
    tasks = load_tasks()
    ref = reference_digests(tasks)
    cm = cost_model()
    root = Path(a.run_root)
    policies = a.policies.split(",") if a.part == "procs" else ["affinity"]
    scenarios = {"procs": ["none", "kill1", "kill25"], "coord": ["none", "coord"],
                 "docker": ["none", "kill1", "kill25", "coord"], "ttl": ["none", "kill1"], "fsync": ["none"]}[a.part]
    ttls = [float(x) for x in a.ttls.split(",")] if a.part == "ttl" else (
        ["none", "batch", "always"] if a.part == "fsync" else [None])
    method = "docker kill" if a.part == "docker" else "SIGKILL"
    mode = "docker" if a.part == "docker" else "procs"
    for trial in range(a.trials):
        seed = 2000 + trial
        for ttl in ttls:
            if a.part == "fsync":
                coord_args = TRACE_COORD + ["--fsync", ttl]
            else:
                coord_args = TRACE_COORD if ttl is None else ["--lease-ttl", str(ttl), "--heartbeat", str(ttl / 4), "--sweep", "0.05"]
            for policy in policies:
                base = None
                for sc in scenarios:
                    if (trial, policy, sc, ttl) in seen and sc != "none":
                        continue
                    rng = random.Random(f"{seed}-{policy}-{sc}-{ttl}")
                    kills = kill_plan(sc, a.workers, rng)
                    wl = trace_spec(seed, a.scale)
                    t0 = time.time()
                    r = run_once(mode, root / f"{a.part}_t{trial}_{policy}_{sc}_{ttl}", a.workers, tasks, policy, wl,
                                 {"cost_model": cm, "label": f"e2 {a.part} t{trial} {policy} {sc}"}, kills, coord_args, method)
                    rec = summarize_run(r, ref, base if a.part != "fsync" else None, trial=trial, seed=seed, policy=policy,
                                        scenario=sc, ttl=ttl if a.part != "fsync" else None,
                                        fsync=ttl if a.part == "fsync" else "batch", plan=kills)
                    if sc == "none":
                        base = {"makespan_s": rec["makespan_s"], "_digests": r["digests"]}
                        if (trial, policy, sc, ttl) in seen:
                            continue  # baseline re-run only to pair a resumed scenario; keep the first record
                    doc["trials"].append(rec)
                    save(out, doc)
                    k = rec["kills"]
                    print(f"[e2 {a.part}] t{trial} {policy:8s} {sc:6s} ttl={ttl} makespan {rec['makespan_s']:.2f}s "
                          f"extra {rec.get('extra_makespan_s')} dupl {rec['duplicate_executions']}/{rec['duplicate_completions']} "
                          f"identical {rec['vs_reference']['identical']} "
                          f"detect {[x.get('detect_s', x.get('downtime_s')) for x in k]} ({time.time() - t0:.0f}s)", flush=True)


if __name__ == "__main__":
    main()
