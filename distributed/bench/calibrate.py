"""
REAL calibration run: the distributed system itself executes a sample of the real workload against Microsoft
Planetary Computer (estimation.backends.pc.extract) and records, per task: duration, sensor, tile, worker,
scene-cache hit/miss, attempts and errors. trace_model.py fits the trace workload from this file.

  python distributed/bench/calibrate.py --plots 72 --workers 8 --out data/estimation/results/ds/calibration_real.json
"""

from __future__ import annotations

import argparse
import random
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from distributed.bench.harness import RESULTS, ProcCluster, env_info, load_tasks, run_job, save, slim  # noqa: E402


def sample_plots(n_plots: int, seed: int):
    tasks = load_tasks()
    plots = sorted({t["plot_id"] for t in tasks})
    keep = set(random.Random(seed).sample(plots, n_plots))
    return [t for t in tasks if t["plot_id"] in keep]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--plots", type=int, default=72)
    ap.add_argument("--seed", type=int, default=11)
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--policy", default="affinity")
    ap.add_argument("--out", default=str(RESULTS / "calibration_real.json"))
    ap.add_argument("--run-dir", default="/tmp/ds-calibration")
    a = ap.parse_args()
    tasks = sample_plots(a.plots, a.seed)
    cl = ProcCluster(Path(a.run_dir), coord_args=["--lease-ttl", "20", "--heartbeat", "2", "--max-attempts", "2"])
    t0 = time.time()
    try:
        cl.start_coordinator()
        cl.client.wait_ready()
        cl.start_workers(a.workers)
        r = run_job(cl, a.workers, tasks, a.policy, {"kind": "real"}, params={"label": "calibration"},
                    collect_executions=True, timeout=4 * 3600)
    finally:
        cl.stop()
    out = {"kind": "real", "what": "calibration run of the real workload (Planetary Computer STAC + COG reads)",
           "env": env_info(), "wall_s": round(time.time() - t0, 2),
           "config": {"plots": a.plots, "seed": a.seed, "workers": a.workers, "capacity": 1, "policy": a.policy,
                      "n_tasks": len(tasks), "scene_cache": 32},
           "job": slim(r["job"]), "executions": r["executions"], "failed_keys": r["failed_keys"]}
    save(Path(a.out), out)
    j = r["job"]
    print({k: j[k] for k in ("makespan_s", "done", "failed", "scene_hit_rate", "exec_mean_s", "max_exec_s")})


if __name__ == "__main__":
    main()
