"""
Experiments E1 to E3 on the TRACE workload (synthetic durations sampled from the measured real latencies), plus
the real-API confirmatory part of E3. Every run starts a fresh coordinator and fresh worker processes (cold scene
caches, empty result store); raw per-trial records are appended to the output JSON as they finish.

  python distributed/bench/experiments.py e1 --trials 5 --scale 0.002
  python distributed/bench/experiments.py e3 --trials 5 --scale 0.002
  python distributed/bench/experiments.py e3real --trials 3 --limit 200
"""

from __future__ import annotations

import argparse
import json
import random
import sys
import time
from pathlib import Path
from typing import Any, Dict, List

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from distributed.bench.harness import (MODEL, RESULTS, ProcCluster, cost_model, env_info, load_tasks, run_job,  # noqa: E402
                                       save, slim, trace_spec)

TRACE_COORD = ["--lease-ttl", "1.0", "--heartbeat", "0.25", "--sweep", "0.05"]


def one_run(run_dir: Path, n_workers: int, tasks: List[Dict[str, Any]], policy: str, workload: Dict[str, Any],
            params: Dict[str, Any], coord_args: List[str], worker_args: List[str], timeout: float,
            collect_executions: bool = False) -> Dict[str, Any]:
    cl = ProcCluster(run_dir, coord_args=coord_args, worker_args=worker_args)
    t0 = time.time()
    try:
        cl.start_coordinator()
        cl.client.wait_ready(timeout=60)
        cl.start_workers(n_workers)
        r = run_job(cl, n_workers, tasks, policy, workload, params=params, timeout=timeout,
                    collect_executions=collect_executions)
    finally:
        cl.stop()
    r["wall_s"] = round(time.time() - t0, 3)
    return r


def record(r: Dict[str, Any], **cfg: Any) -> Dict[str, Any]:
    j = r["job"]
    ex = r.get("executions")
    rec = {**cfg, "makespan_s": j["makespan_s"], "throughput_tasks_per_s": j["throughput_tasks_per_s"],
           "lambda_busy": j["lambda_busy"], "lambda_tasks": j["lambda_tasks"], "scene_hit_rate": j["scene_hit_rate"],
           "steal_events": j["steal_events"], "stolen_tasks": j["stolen_tasks"], "busy_total_s": j["busy_total_s"],
           "exec_mean_s": j["exec_mean_s"], "max_exec_s": j["max_exec_s"], "done": j["done"], "failed": j["failed"],
           "counters": j["counters"], "per_worker": j["per_worker"], "wall_s": r["wall_s"]}
    if ex is not None:
        rec["executions"] = [{k: e.get(k) for k in ("key", "worker", "sensor", "tile", "exec_s", "hit", "status",
                                                    "attempts", "error", "started", "ended", "t")} for e in ex]
    return rec


def run_grid(name: str, out: Path, workers: List[int], policies: List[str], trials: int, scale: float,
             tasks: List[Dict[str, Any]], seed0: int, run_root: Path, real: bool = False,
             coord_args: List[str] = TRACE_COORD, collect_executions: bool = False) -> None:
    doc = json.loads(out.read_text()) if out.exists() else None
    if not doc:
        doc = {"experiment": name, "workload": "real" if real else "trace", "env": env_info(), "n_tasks": len(tasks),
               "scale": None if real else scale, "trace_model": None if real else str(MODEL.name),
               "coordinator_args": coord_args, "trials": []}
    done = {(t["trial"], t["workers"], t["policy"]) for t in doc["trials"]}
    cm = cost_model() if MODEL.exists() else {}
    for trial in range(trials):
        seed = seed0 + trial
        combos = [(w, p) for w in workers for p in policies]
        random.Random(seed).shuffle(combos)  # interleave configurations so drift hits all of them alike
        for w, p in combos:
            if (trial, w, p) in done:
                continue
            workload = {"kind": "real"} if real else trace_spec(seed, scale)
            policy, _, steal = p.partition(":")  # "affinity:bucket" = affinity stealing one bucket at a time
            params = {"cost_model": cm, "label": f"{name} t{trial} w{w} {p}", "steal": steal or "half"}
            t0 = time.time()
            r = one_run(run_root / f"{name}_t{trial}_w{w}_{p.replace(':', '-')}", w, tasks, policy, workload, params, coord_args,
                        ["--scene-cache", "32"], timeout=4 * 3600 if real else 1800,
                        collect_executions=collect_executions)
            rec = record(r, trial=trial, seed=seed, workers=w, policy=p)
            doc["trials"].append(rec)
            save(out, doc)
            print(f"[{name}] trial {trial} w={w:2d} {p:8s} makespan {rec['makespan_s']:8.2f}s "
                  f"lambda {rec['lambda_busy']} hit {rec['scene_hit_rate']} steals {rec['steal_events']} "
                  f"done {rec['done']} failed {rec['failed']} ({time.time() - t0:.0f}s)", flush=True)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("exp", choices=["e1", "e3", "e3real"])
    ap.add_argument("--trials", type=int, default=5)
    ap.add_argument("--scale", type=float, default=0.002)
    ap.add_argument("--workers", default=None)
    ap.add_argument("--policies", default=None)
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--sample-seed", type=int, default=23)
    ap.add_argument("--out", default=None)
    ap.add_argument("--run-root", default="/tmp/ds-runs")
    a = ap.parse_args()
    root = Path(a.run_root)
    if a.exp == "e1":
        run_grid("e1_scheduling", Path(a.out or RESULTS / "e1_scheduling.json"),
                 [int(x) for x in (a.workers or "4,8,16").split(",")],
                 (a.policies or "tile,ring,lpt,queue,affinity").split(","), a.trials, a.scale, load_tasks(), 1000, root)
    elif a.exp == "e3":
        run_grid("e3_scaling", Path(a.out or RESULTS / "e3_scaling.json"),
                 [int(x) for x in (a.workers or "1,2,4,8,16,32").split(",")],
                 (a.policies or "lpt,queue,affinity").split(","), a.trials, a.scale, load_tasks(), 3000, root)
    else:
        tasks = load_tasks(a.limit or 200, a.sample_seed)
        run_grid("e3_real", Path(a.out or RESULTS / "e3_real.json"),
                 [int(x) for x in (a.workers or "4,8,16,32").split(",")],
                 (a.policies or "lpt,affinity").split(","), a.trials, 1.0, tasks, 5000, root, real=True,
                 coord_args=["--lease-ttl", "20", "--heartbeat", "2", "--max-attempts", "2"], collect_executions=True)


if __name__ == "__main__":
    main()
