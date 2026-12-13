"""
Fit the trace workload from a REAL calibration run.

For each sensor the model keeps the measured per-task durations (seconds, successful executions only) split by
the worker's scene-cache state at the time: `warm` (scene key tile|sensor already in the worker's LRU) and `cold`
(miss). The trace workload draws a task's quantile u from hash(seed, task key) and sleeps Q_cold(u) on a miss or
Q_warm(u) on a hit, times a documented scale factor. When a sensor has fewer than MIN_CLASS samples in one class,
that class is built from the other class shifted by the pooled (all-sensor) median cold-minus-warm difference,
and the model records that it did so.

The cost model (per-sensor mean duration) is what static LPT and affinity may know a priori.

  python distributed/bench/trace_model.py --calibration data/estimation/results/ds/calibration_real.json
"""

from __future__ import annotations

import argparse
import json
import random
import statistics as st
import sys
from pathlib import Path
from typing import Dict, List

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from distributed.bench.harness import RESULTS, save  # noqa: E402

MIN_CLASS = 8


def _q(xs: List[float], p: float) -> float:
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(p * len(xs)))]


def boot_median_diff(cold: List[float], warm: List[float], n: int = 2000, seed: int = 0) -> Dict[str, float]:
    """Bootstrap 95% CI of median(cold) - median(warm)."""
    rng = random.Random(seed)
    ds = []
    for _ in range(n):
        c = [rng.choice(cold) for _ in cold]
        w = [rng.choice(warm) for _ in warm]
        ds.append(st.median(c) - st.median(w))
    ds.sort()
    return {"diff": st.median(cold) - st.median(warm), "ci95": [ds[int(0.025 * n)], ds[int(0.975 * n)]]}


def fit(cal: Dict) -> Dict:
    ex = [e for e in cal["executions"] if e.get("status") == "stored" and e.get("exec_s") is not None]
    failed = [e for e in cal["executions"] if e.get("status") == "failed"]
    sensors = sorted({e["sensor"] for e in ex})
    pooled_w = [e["exec_s"] for e in ex if e.get("hit")]
    pooled_c = [e["exec_s"] for e in ex if not e.get("hit")]
    pooled_shift = (st.median(pooled_c) - st.median(pooled_w)) if pooled_c and pooled_w else 0.0
    model, summary, cost = {}, {}, {}
    for s in sensors:
        w = sorted(e["exec_s"] for e in ex if e["sensor"] == s and e.get("hit"))
        c = sorted(e["exec_s"] for e in ex if e["sensor"] == s and not e.get("hit"))
        allx = w + c
        notes = []
        if len(w) < MIN_CLASS and len(c) >= MIN_CLASS:
            w = sorted(max(0.0, x - pooled_shift) for x in c)
            notes.append(f"warm built from cold minus pooled median shift {pooled_shift:.3f}s")
        if len(c) < MIN_CLASS and len(w) >= MIN_CLASS:
            c = sorted(x + max(0.0, pooled_shift) for x in w)
            notes.append(f"cold built from warm plus pooled median shift {pooled_shift:.3f}s")
        model[s] = {"warm": [round(x, 4) for x in w], "cold": [round(x, 4) for x in c]}
        cost[s] = round(st.mean(allx), 4)
        summary[s] = {"n": len(allx), "n_warm_measured": sum(1 for e in ex if e["sensor"] == s and e.get("hit")),
                      "n_cold_measured": sum(1 for e in ex if e["sensor"] == s and not e.get("hit")),
                      "mean_s": round(st.mean(allx), 3), "median_s": round(st.median(allx), 3),
                      "p90_s": round(_q(allx, 0.9), 3), "p99_s": round(_q(allx, 0.99), 3), "max_s": round(max(allx), 3),
                      "median_warm_s": round(st.median(w), 3), "median_cold_s": round(st.median(c), 3), "notes": notes}
        mw = [e["exec_s"] for e in ex if e["sensor"] == s and e.get("hit")]
        mc = [e["exec_s"] for e in ex if e["sensor"] == s and not e.get("hit")]
        if len(mw) >= 3 and len(mc) >= 3:
            b = boot_median_diff(mc, mw)
            summary[s]["cold_minus_warm_median_s"] = round(b["diff"], 3)
            summary[s]["cold_minus_warm_ci95"] = [round(x, 3) for x in b["ci95"]]
    allx = [e["exec_s"] for e in ex]
    retried = sum(1 for e in ex if (e.get("attempts") or 1) > 1)
    out = {
        "source": "calibration_real.json (REAL run against Microsoft Planetary Computer)",
        "n_executions": len(ex), "n_failed_attempts": len(failed),
        "pooled": {"mean_s": round(st.mean(allx), 3), "median_s": round(st.median(allx), 3),
                   "p90_s": round(_q(allx, 0.9), 3), "p99_s": round(_q(allx, 0.99), 3), "max_s": round(max(allx), 3),
                   "n_warm": len(pooled_w), "n_cold": len(pooled_c),
                   "median_warm_s": round(st.median(pooled_w), 3) if pooled_w else None,
                   "median_cold_s": round(st.median(pooled_c), 3) if pooled_c else None,
                   **({"cold_minus_warm": boot_median_diff(pooled_c, pooled_w)} if len(pooled_c) >= 3 and len(pooled_w) >= 3 else {})},
        "tasks_needing_local_retry": retried,
        "transient_failure_rate_per_task": round(retried / max(1, len(ex)), 4),
        "cost_model": cost, "summary": summary, "model": model,
    }
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--calibration", default=str(RESULTS / "calibration_real.json"))
    ap.add_argument("--out", default=str(RESULTS / "trace_model.json"))
    a = ap.parse_args()
    cal = json.loads(Path(a.calibration).read_text())
    m = fit(cal)
    save(Path(a.out), m)
    print(json.dumps({k: v for k, v in m.items() if k != "model"}, indent=1))


if __name__ == "__main__":
    main()
