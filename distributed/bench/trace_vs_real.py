"""
Check the trace model against the REAL runs: replay the exact task sets of the real runs (the calibration set and
the E3 real set) on the TRACE workload with the same worker counts and policies, and compare the makespan
(divided by the time scale) with the measured real makespan. Durations are scaled by 0.002 to run fast; the
comparison is made in unscaled seconds.

  python distributed/bench/trace_vs_real.py --trials 5
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from distributed.bench.calibrate import sample_plots  # noqa: E402
from distributed.bench.experiments import TRACE_COORD, one_run  # noqa: E402
from distributed.bench.harness import MODEL, RESULTS, cost_model, env_info, load_tasks, save, trace_spec  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--trials", type=int, default=5)
    ap.add_argument("--scale", type=float, default=0.002)
    ap.add_argument("--run-root", default="/tmp/ds-E")
    a = ap.parse_args()
    out = RESULTS / "trace_vs_real.json"
    doc = {"experiment": "trace model replayed on the task sets of the real runs", "workload": "trace",
           "scale": a.scale, "trace_model": MODEL.name, "env": env_info(), "trials": []}
    sets = {"calibration": sample_plots(72, 11), "e3_real": load_tasks(100, 23)}
    configs = [("calibration", 8, "affinity"), ("e3_real", 8, "lpt"), ("e3_real", 8, "affinity"),
               ("e3_real", 32, "lpt"), ("e3_real", 32, "affinity")]
    cm = cost_model()
    for trial in range(a.trials):
        for name, w, policy in configs:
            t0 = time.time()
            r = one_run(Path(a.run_root) / f"{name}_w{w}_{policy}_t{trial}", w, sets[name], policy,
                        trace_spec(7000 + trial, a.scale), {"cost_model": cm, "label": f"tvr {name}"}, TRACE_COORD,
                        ["--scene-cache", "32"], timeout=1800)
            j = r["job"]
            doc["trials"].append({"set": name, "n_tasks": len(sets[name]), "workers": w, "policy": policy,
                                  "trial": trial, "seed": 7000 + trial, "makespan_trace_s": j["makespan_s"],
                                  "makespan_unscaled_s": round(j["makespan_s"] / a.scale, 1),
                                  "scene_hit_rate": j["scene_hit_rate"], "lambda_busy": j["lambda_busy"],
                                  "exec_mean_unscaled_s": round(j["exec_mean_s"] / a.scale, 2)})
            save(out, doc)
            print(f"[tvr] {name} w={w} {policy} t{trial}: {j['makespan_s'] / a.scale:.0f} s unscaled "
                  f"({time.time() - t0:.0f}s)", flush=True)


if __name__ == "__main__":
    main()
