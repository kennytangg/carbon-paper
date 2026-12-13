"""
Aggregate the raw per-trial JSON under data/estimation/results/ds/ into summary.json (mean, SD, n per
configuration) and print the tables as Markdown. Only files that exist are summarized; nothing is extrapolated.

  python distributed/bench/summarize.py
"""

from __future__ import annotations

import json
import math
import statistics as st
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from distributed.bench.harness import RESULTS, save  # noqa: E402


def ms(xs: Iterable[Optional[float]]) -> Dict[str, Any]:
    v = [float(x) for x in xs if x is not None]
    if not v:
        return {"mean": None, "sd": None, "n": 0}
    return {"mean": round(st.mean(v), 4), "sd": round(st.stdev(v), 4) if len(v) > 1 else 0.0, "n": len(v),
            "min": round(min(v), 4), "max": round(max(v), 4)}


def fmt(d: Dict[str, Any], nd: int = 2) -> str:
    if not d or d.get("mean") is None:
        return "n/a"
    return f"{d['mean']:.{nd}f} +/- {d['sd']:.{nd}f}"


def load(name: str) -> Optional[Dict[str, Any]]:
    p = RESULTS / name
    return json.loads(p.read_text()) if p.exists() else None


def amdahl_fit(points: List[tuple]) -> Dict[str, Any]:
    """Least-squares serial fraction s for S(m) = 1 / (s + (1 - s) / m) over (m, S) points."""
    best = None
    for i in range(0, 100001):
        s = i / 100000
        err = sum((S - 1 / (s + (1 - s) / m)) ** 2 for m, S in points)
        if best is None or err < best[1]:
            best = (s, err)
    s = best[0]
    return {"serial_fraction": round(s, 5), "rmse": round(math.sqrt(best[1] / len(points)), 4),
            "predicted": {str(m): round(1 / (s + (1 - s) / m), 3) for m, _ in points}}


def summarize_grid(doc: Dict[str, Any]) -> Dict[str, Any]:
    g = defaultdict(list)
    for t in doc["trials"]:
        g[(t["policy"], t["workers"])].append(t)
    rows = {}
    for (p, w), ts in sorted(g.items(), key=lambda kv: (kv[0][1], kv[0][0])):
        lb_ratio = []
        for t in ts:
            lb = max(t["busy_total_s"] / w, t["max_exec_s"])
            lb_ratio.append(t["makespan_s"] / lb if lb else None)
        rows[f"{p}|{w}"] = {
            "policy": p, "workers": w, "trials": len(ts),
            "makespan_s": ms(t["makespan_s"] for t in ts),
            "throughput_tasks_per_s": ms(t["throughput_tasks_per_s"] for t in ts),
            "lambda_busy": ms(t["lambda_busy"] for t in ts),
            "scene_hit_rate": ms(t["scene_hit_rate"] for t in ts),
            "steal_events": ms(t["steal_events"] for t in ts),
            "stolen_tasks": ms(t["stolen_tasks"] for t in ts),
            "busy_total_s": ms(t["busy_total_s"] for t in ts),
            "exec_mean_s": ms(t["exec_mean_s"] for t in ts),
            "max_exec_s": ms(t["max_exec_s"] for t in ts),
            "makespan_over_lower_bound": ms(lb_ratio),
            "failed": ms(t["failed"] for t in ts),
        }
    return rows


def paired_vs(doc: Dict[str, Any], ref: str) -> Dict[str, Any]:
    by = {(t["trial"], t["workers"], t["policy"]): t["makespan_s"] for t in doc["trials"]}
    out = {}
    for (trial, w, p), m in sorted(by.items(), key=lambda kv: (kv[0][1], kv[0][2], kv[0][0])):
        if p == ref or (trial, w, ref) not in by:
            continue
        out.setdefault(f"{p}|{w}", {"policy": p, "workers": w, "_r": []})["_r"].append(m / by[(trial, w, ref)])
    for v in out.values():
        v["ratio"] = ms(v.pop("_r"))
    return out


def e3_scaling(rows: Dict[str, Any]) -> Dict[str, Any]:
    out = {}
    by_p = defaultdict(dict)
    for r in rows.values():
        by_p[r["policy"]][r["workers"]] = r
    for p, d in by_p.items():
        if 1 not in d:
            continue
        t1 = d[1]["makespan_s"]["mean"]
        pts = []
        tab = {}
        for m in sorted(d):
            tm = d[m]["makespan_s"]["mean"]
            S = t1 / tm
            pts.append((m, S))
            kf = ((1 / S) - (1 / m)) / (1 - 1 / m) if m > 1 else None
            tab[str(m)] = {"speedup": round(S, 3), "efficiency": round(S / m, 3),
                           "karp_flatt": round(kf, 4) if kf is not None else None,
                           "makespan_over_lower_bound": d[m]["makespan_over_lower_bound"],
                           "graham_lpt_bound": round(4 / 3 - 1 / (3 * m), 4), "list_bound": round(2 - 1 / m, 4)}
        out[p] = {"t1_s": t1, "points": tab, "amdahl": amdahl_fit([x for x in pts if x[0] > 1])}
    return out


def main() -> None:
    summary: Dict[str, Any] = {"note": "mean +/- SD over trials; every number comes from the raw JSON files named here",
                               "files": {}}
    md: List[str] = []

    tm = load("trace_model.json")
    cal = load("calibration_real.json")
    if cal and tm:
        summary["files"]["calibration"] = "calibration_real.json (REAL)"
        summary["calibration_real"] = {"n_tasks": cal["config"]["n_tasks"], "workers": cal["config"]["workers"],
                                       "makespan_s": cal["job"]["makespan_s"], "done": cal["job"]["done"],
                                       "failed": cal["job"]["failed"], "scene_hit_rate": cal["job"]["scene_hit_rate"],
                                       "pooled": tm["pooled"], "per_sensor": tm["summary"],
                                       "transient_failure_rate_per_task": tm["transient_failure_rate_per_task"]}
        md.append("## Calibration (REAL, Planetary Computer)\n")
        md.append(f"{cal['config']['n_tasks']} tasks, {cal['config']['workers']} workers, makespan "
                  f"{cal['job']['makespan_s']:.1f} s, done {cal['job']['done']}, failed {cal['job']['failed']}\n")
        md.append("| sensor | n | mean s | median s | p90 s | max s | median warm | median cold | cold-warm (95% CI) |")
        md.append("|---|---|---|---|---|---|---|---|---|")
        for s, v in tm["summary"].items():
            md.append(f"| {s} | {v['n']} | {v['mean_s']} | {v['median_s']} | {v['p90_s']} | {v['max_s']} | "
                      f"{v['median_warm_s']} ({v['n_warm_measured']}) | {v['median_cold_s']} ({v['n_cold_measured']}) | "
                      f"{v.get('cold_minus_warm_median_s')} {v.get('cold_minus_warm_ci95')} |")

    e1 = load("e1_scheduling.json")
    if e1:
        rows = summarize_grid(e1)
        paired = paired_vs(e1, "affinity")
        summary["files"]["e1"] = f"e1_scheduling.json (TRACE, scale {e1['scale']})"
        summary["e1_scheduling"] = {"workload": "trace", "scale": e1["scale"], "rows": rows,
                                    "paired_makespan_ratio_vs_affinity": paired}
        md.append(f"\n## E1 scheduling (TRACE, durations x{e1['scale']})\n")
        md.append("| workers | policy | n | makespan s | throughput t/s | lambda busy | scene hit | steals | stolen tasks |")
        md.append("|---|---|---|---|---|---|---|---|---|")
        for r in rows.values():
            md.append(f"| {r['workers']} | {r['policy']} | {r['trials']} | {fmt(r['makespan_s'])} | "
                      f"{fmt(r['throughput_tasks_per_s'], 1)} | {fmt(r['lambda_busy'], 3)} | {fmt(r['scene_hit_rate'], 3)} | "
                      f"{fmt(r['steal_events'], 1)} | {fmt(r['stolen_tasks'], 0)} |")
        md.append("\nPaired by trial (same seed, same task sizes): makespan(policy) / makespan(affinity)\n")
        md.append("| workers | policy | n | ratio |")
        md.append("|---|---|---|---|")
        for k, v in paired.items():
            md.append(f"| {v['workers']} | {v['policy']} | {v['ratio']['n']} | {fmt(v['ratio'], 3)} |")

    e3 = load("e3_scaling.json")
    if e3:
        rows = summarize_grid(e3)
        sc = e3_scaling(rows)
        summary["files"]["e3"] = f"e3_scaling.json (TRACE, scale {e3['scale']})"
        summary["e3_scaling"] = {"workload": "trace", "scale": e3["scale"], "rows": rows, "scaling": sc}
        md.append(f"\n## E3 scaling (TRACE, durations x{e3['scale']})\n")
        md.append("| policy | workers | n | makespan s | speedup | efficiency | Karp-Flatt | makespan/LB | LPT bound | list bound |")
        md.append("|---|---|---|---|---|---|---|---|---|---|")
        for p, d in sc.items():
            for m, v in d["points"].items():
                r = rows[f"{p}|{m}"]
                md.append(f"| {p} | {m} | {r['trials']} | {fmt(r['makespan_s'])} | {v['speedup']} | {v['efficiency']} | "
                          f"{v['karp_flatt']} | {fmt(v['makespan_over_lower_bound'], 3)} | {v['graham_lpt_bound']} | {v['list_bound']} |")
            md.append(f"| {p} | Amdahl fit | | serial fraction {d['amdahl']['serial_fraction']} | rmse {d['amdahl']['rmse']} | | | | | |")

    e3r = load("e3_real.json")
    if e3r:
        rows = summarize_grid(e3r)
        summary["files"]["e3_real"] = "e3_real.json (REAL)"
        summary["e3_real"] = {"workload": "real", "n_tasks": e3r["n_tasks"], "rows": rows}
        md.append(f"\n## E3 confirmatory (REAL API, {e3r['n_tasks']} tasks)\n")
        md.append("| workers | policy | n | makespan s | throughput t/s | mean task s | longest task s | lambda busy | "
                  "scene hit | failed |")
        md.append("|---|---|---|---|---|---|---|---|---|---|")
        for r in rows.values():
            md.append(f"| {r['workers']} | {r['policy']} | {r['trials']} | {fmt(r['makespan_s'], 1)} | "
                      f"{fmt(r['throughput_tasks_per_s'], 3)} | {fmt(r['exec_mean_s'], 1)} | {fmt(r['max_exec_s'], 1)} | "
                      f"{fmt(r['lambda_busy'], 3)} | {fmt(r['scene_hit_rate'], 3)} | {fmt(r['failed'], 1)} |")

    for part in ("procs", "docker", "coord", "ttl", "fsync"):
        doc = load(f"e2_faults_{part}.json")
        if not doc:
            continue
        g = defaultdict(list)
        for t in doc["trials"]:
            g[(t["policy"], t["scenario"], t.get("ttl"), t.get("fsync", "batch"))].append(t)
        rows = {}
        for (p, sc, ttl, fs), ts in sorted(g.items(), key=lambda kv: (str(kv[0][2]), str(kv[0][3]), kv[0][0], kv[0][1])):
            kills = [k for t in ts for k in t["kills"]]
            rows[f"{p}|{sc}|{ttl}|{fs}"] = {
                "policy": p, "scenario": sc, "ttl": ttl, "fsync": fs, "trials": len(ts),
                "wal_fsyncs": ms((t.get("wal") or {}).get("fsyncs") for t in ts),
                "wal_records": ms((t.get("wal") or {}).get("records") for t in ts),
                "makespan_s": ms(t["makespan_s"] for t in ts),
                "extra_makespan_s": ms(t.get("extra_makespan_s") for t in ts),
                "extra_makespan_pct": ms(t.get("extra_makespan_pct") for t in ts),
                "detect_s": ms(k.get("detect_s") for k in kills if k.get("target") != "coordinator"),
                "first_relet_s": ms(k.get("first_relet_s") for k in kills if k.get("target") != "coordinator"),
                "downtime_s": ms(k.get("downtime_s") for k in kills if k.get("target") == "coordinator"),
                "replay_s": ms(k.get("replay_s") for k in kills if k.get("target") == "coordinator"),
                "replayed_records": ms(k.get("replayed_records") for k in kills if k.get("target") == "coordinator"),
                "first_done_after_restart_s": ms(k.get("first_done_after_restart_s") for k in kills if k.get("target") == "coordinator"),
                "duplicate_executions": ms(t["duplicate_executions"] for t in ts),
                "duplicate_completions": ms(t["duplicate_completions"] for t in ts),
                "kills": len(kills),
                "all_bit_identical_vs_reference": all(t["vs_reference"]["identical"] for t in ts),
                "all_bit_identical_vs_fault_free": all(t.get("vs_fault_free", {"identical": True})["identical"] for t in ts),
                "tasks_compared": sum(t["vs_reference"]["n_common"] for t in ts),
                "mismatches": sum(t["vs_reference"]["n_mismatch"] + t["vs_reference"]["only_in_ref"] for t in ts),
            }
        summary["files"][f"e2_{part}"] = f"e2_faults_{part}.json (TRACE, scale {doc['scale']}, {doc['kill_method']})"
        summary[f"e2_faults_{part}"] = {"workload": "trace", "scale": doc["scale"], "kill_method": doc["kill_method"],
                                        "workers": doc["n_workers"], "rows": rows}
        md.append(f"\n## E2 faults: {part} (TRACE x{doc['scale']}, {doc['kill_method']}, {doc['n_workers']} workers)\n")
        md.append("| policy | scenario | ttl | fsync | n | makespan s | extra s | extra % | detect s | first re-lease s | "
                  "coord downtime s | replay s | dup exec | dup done | bit-identical |")
        md.append("|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|")
        for r in rows.values():
            md.append(f"| {r['policy']} | {r['scenario']} | {r['ttl']} | {r['fsync']} | {r['trials']} | {fmt(r['makespan_s'])} | "
                      f"{fmt(r['extra_makespan_s'])} | {fmt(r['extra_makespan_pct'], 1)} | {fmt(r['detect_s'], 3)} | "
                      f"{fmt(r['first_relet_s'], 3)} | {fmt(r['downtime_s'], 3)} | {fmt(r['replay_s'], 3)} | "
                      f"{fmt(r['duplicate_executions'], 1)} | {fmt(r['duplicate_completions'], 1)} | "
                      f"{r['all_bit_identical_vs_reference']} ({r['tasks_compared']} tasks, {r['mismatches']} mismatches) |")

    for kind in ("trace", "real"):
        doc = load(f"e4_multinode_{kind}.json")
        if not doc:
            continue
        g = defaultdict(list)
        for t in doc["trials"]:
            g[t["policy"]].append(t)
        rows = {}
        for p, ts in g.items():
            rows[p] = {"policy": p, "trials": len(ts), "n_tasks": ts[0]["n_tasks"],
                       "makespan_s": ms(t["makespan_s"] for t in ts),
                       "throughput_tasks_per_s": ms(t["throughput_tasks_per_s"] for t in ts),
                       "lambda_busy": ms(t["lambda_busy"] for t in ts),
                       "done_pc": ms(t["by_node"].get("pc", {}).get("done") for t in ts),
                       "done_laptop": ms(t["by_node"].get("laptop", {}).get("done") for t in ts),
                       "failed": ms(t["failed"] for t in ts),
                       "auth_enforced": all(t["auth_enforced"] for t in ts)}
        summary["files"][f"e4_{kind}"] = f"e4_multinode_{kind}.json (MULTI-NODE, {kind.upper()})"
        summary[f"e4_multinode_{kind}"] = {"workload": kind, "nodes": doc["nodes"], "rows": rows}
        md.append(f"\n## E4 multi-node (PC + laptop over Tailscale, {kind.upper()})\n")
        md.append("| policy | n | tasks | makespan s | throughput t/s | lambda | done on PC | done on laptop | failed |")
        md.append("|---|---|---|---|---|---|---|---|---|")
        for r in rows.values():
            md.append(f"| {r['policy']} | {r['trials']} | {r['n_tasks']} | {fmt(r['makespan_s'])} | "
                      f"{fmt(r['throughput_tasks_per_s'], 2)} | {fmt(r['lambda_busy'], 3)} | {fmt(r['done_pc'], 0)} | "
                      f"{fmt(r['done_laptop'], 0)} | {fmt(r['failed'], 0)} |")

    tvr = load("trace_vs_real.json")
    if tvr:
        g = defaultdict(list)
        for t in tvr["trials"]:
            g[(t["set"], t["workers"], t["policy"])].append(t["makespan_unscaled_s"])
        real_rows = summary.get("e3_real", {}).get("rows", {})
        rows = {}
        for (name, w, p), v in g.items():
            if name == "calibration":
                real = ms([cal["job"]["makespan_s"]]) if cal else None
            else:
                real = real_rows.get(f"{p}|{w}", {}).get("makespan_s")
            pred = ms(v)
            rows[f"{name}|{p}|{w}"] = {"set": name, "workers": w, "policy": p, "trace_prediction_s": pred,
                                       "real_s": real,
                                       "ratio_trace_over_real": round(pred["mean"] / real["mean"], 3) if real and real.get("mean") else None}
        summary["files"]["trace_vs_real"] = "trace_vs_real.json (TRACE replay of the real task sets, unscaled seconds)"
        summary["trace_vs_real"] = rows
        md.append("\n## Trace model against the real runs (same task sets, makespan in unscaled seconds)\n")
        md.append("| task set | workers | policy | trace prediction (n=5) | real measured | trace / real |")
        md.append("|---|---|---|---|---|---|")
        for r in rows.values():
            md.append(f"| {r['set']} | {r['workers']} | {r['policy']} | {fmt(r['trace_prediction_s'], 0)} | "
                      f"{fmt(r['real_s'], 0) if r['real_s'] else 'n/a'} (n={r['real_s']['n'] if r['real_s'] else 0}) | "
                      f"{r['ratio_trace_over_real']} |")

    comp = load("compose_run.json")
    if comp:
        ts = comp["trials"]
        summary["files"]["compose"] = "compose_run.json (TRACE, docker compose deployment)"
        summary["compose_run"] = {"workload": "trace", "scale": comp["scale"], "workers": comp["workers"],
                                  "policy": comp["policy"], "trials": len(ts),
                                  "makespan_s": ms(t["makespan_s"] for t in ts),
                                  "done": ms(t["done"] for t in ts), "failed": ms(t["failed"] for t in ts),
                                  "scene_hit_rate": ms(t["scene_hit_rate"] for t in ts)}
        md.append(f"\n## docker compose deployment (TRACE x{comp['scale']}, {comp['workers']} worker containers, "
                  f"{comp['policy']})\n")
        md.append(f"{len(ts)} runs: makespan {fmt(summary['compose_run']['makespan_s'])} s, "
                  f"done {fmt(summary['compose_run']['done'], 0)}, failed {fmt(summary['compose_run']['failed'], 0)}")

    lp = RESULTS / "pc_load.jsonl"
    if lp.exists():
        recs = [json.loads(x) for x in lp.read_text().splitlines() if x.strip()]
        if recs:
            summary["pc_load_during_runs"] = {"samples": len(recs), "every_s": 30,
                                              "cpu_util": ms(r["cpu_util"] for r in recs),
                                              "loadavg_1m": ms(r["loadavg"][0] for r in recs), "cpus": recs[0]["cpus"]}
            md.append(f"\nPC load while the experiments ran ({len(recs)} samples, 12 CPUs): CPU utilisation "
                      f"{fmt(summary['pc_load_during_runs']['cpu_util'], 3)} (max "
                      f"{summary['pc_load_during_runs']['cpu_util']['max']}), 1-min load average "
                      f"{fmt(summary['pc_load_during_runs']['loadavg_1m'], 2)}")

    save(RESULTS / "summary.json", summary)
    (RESULTS / "summary.md").write_text("\n".join(md) + "\n", encoding="utf-8", newline="\n")
    print("\n".join(md))


if __name__ == "__main__":
    main()
