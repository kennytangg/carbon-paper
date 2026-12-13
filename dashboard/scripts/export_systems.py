"""Export the distributed systems benchmark results into one JSON file for the /systems/ page.

Run from the repo root (standard library only):

    python dashboard/scripts/export_systems.py

Reads the raw per-trial JSON under data/estimation/results/ds/ (job engine) and the ledger summary under
data/estimation/results/ds/ledger/summary.json. Writes dashboard/data/systems.json. Experiments whose files are
not there yet are written as null, and the page says so; nothing is extrapolated or typed in by hand.
"""
from __future__ import annotations

import json
import math
import statistics as st
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

ROOT = Path(__file__).resolve().parents[2]
DS = ROOT / "data" / "estimation" / "results" / "ds"
OUT = ROOT / "dashboard" / "data" / "systems.json"


def load(path: Path) -> Optional[Any]:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def r(x: Any, nd: int = 3) -> Any:
    if x is None or isinstance(x, bool):
        return x
    try:
        f = float(x)
    except (TypeError, ValueError):
        return x
    if math.isnan(f) or math.isinf(f):
        return None
    return round(f, nd)


def ms(xs: Iterable[Any], nd: int = 3) -> Dict[str, Any]:
    v = [float(x) for x in xs if isinstance(x, (int, float)) and not isinstance(x, bool)]
    if not v:
        return {"mean": None, "sd": None, "n": 0}
    return {"mean": r(st.mean(v), nd), "sd": r(st.stdev(v), nd) if len(v) > 1 else 0.0, "n": len(v),
            "min": r(min(v), nd), "max": r(max(v), nd)}


def section(fn, *args) -> Any:
    try:
        return fn(*args)
    except Exception as ex:  # a file in a shape this script does not know: report, do not guess
        return {"error": f"{type(ex).__name__}: {ex}"[:200]}


# ------------------------------------------------------------------ job engine

def calibration() -> Optional[Dict[str, Any]]:
    cal, tm = load(DS / "calibration_real.json"), load(DS / "trace_model.json")
    if not cal or not tm:
        return None
    job = cal.get("job") or {}
    per = []
    for s, v in (tm.get("summary") or {}).items():
        per.append({"sensor": s, "n": v.get("n"), "mean_s": r(v.get("mean_s"), 2), "median_s": r(v.get("median_s"), 2),
                    "p90_s": r(v.get("p90_s"), 2), "max_s": r(v.get("max_s"), 2),
                    "median_warm_s": r(v.get("median_warm_s"), 2), "median_cold_s": r(v.get("median_cold_s"), 2),
                    "n_warm": v.get("n_warm_measured"), "n_cold": v.get("n_cold_measured")})
    ex = cal.get("executions") or []
    return {"kind": "real", "n_tasks": (cal.get("config") or {}).get("n_tasks"), "workers": (cal.get("config") or {}).get("workers"),
            "makespan_s": r(job.get("makespan_s") or job.get("elapsed_s"), 1), "done": job.get("done"), "failed": job.get("failed"),
            "scene_hit_rate": r(job.get("scene_hit_rate")), "pooled": {k: r(v, 2) for k, v in (tm.get("pooled") or {}).items()
                                                                     if not isinstance(v, dict)},
            "per_sensor": per, "executions": len(ex), "env": {k: (cal.get("env") or {}).get(k) for k in ("platform", "python", "cpus")}}


def grid(trials: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    g = defaultdict(list)
    for t in trials:
        g[(t.get("policy"), t.get("workers"))].append(t)
    rows = []
    for (p, w), ts in sorted(g.items(), key=lambda kv: (kv[0][1] or 0, str(kv[0][0]))):
        lb = []
        for t in ts:
            bound = max((t.get("busy_total_s") or 0) / (w or 1), t.get("max_exec_s") or 0)
            lb.append(t["makespan_s"] / bound if bound else None)
        rows.append({"policy": p, "workers": w, "trials": len(ts),
                     "makespan_s": ms((t.get("makespan_s") for t in ts), 2),
                     "throughput": ms((t.get("throughput_tasks_per_s") for t in ts), 1),
                     "lambda_busy": ms((t.get("lambda_busy") for t in ts), 3),
                     "scene_hit_rate": ms((t.get("scene_hit_rate") for t in ts), 3),
                     "steal_events": ms((t.get("steal_events") for t in ts), 1),
                     "stolen_tasks": ms((t.get("stolen_tasks") for t in ts), 0),
                     "makespan_over_lower_bound": ms(lb, 3),
                     "failed": ms((t.get("failed") for t in ts), 1)})
    return rows


def paired(trials: List[Dict[str, Any]], ref: str = "affinity") -> List[Dict[str, Any]]:
    by = {(t.get("trial"), t.get("workers"), t.get("policy")): t.get("makespan_s") for t in trials}
    out: Dict[tuple, List[float]] = defaultdict(list)
    for (trial, w, p), m in by.items():
        base = by.get((trial, w, ref))
        if p != ref and base and m:
            out[(p, w)].append(m / base)
    return [{"policy": p, "workers": w, "ratio": ms(v, 3)} for (p, w), v in sorted(out.items(), key=lambda kv: (kv[0][1], kv[0][0]))]


def e1() -> Optional[Dict[str, Any]]:
    doc = load(DS / "e1_scheduling.json")
    if not doc:
        return None
    t = doc.get("trials") or []
    return {"kind": doc.get("workload", "trace"), "scale": doc.get("scale"), "n_tasks": doc.get("n_tasks"),
            "rows": grid(t), "paired_vs_affinity": paired(t)}


def e3() -> Optional[Dict[str, Any]]:
    doc = load(DS / "e3_scaling.json")
    if not doc:
        return None
    rows = grid(doc.get("trials") or [])
    by_p: Dict[str, Dict[int, Dict[str, Any]]] = defaultdict(dict)
    for row in rows:
        by_p[row["policy"]][row["workers"]] = row
    scaling = []
    for p, d in sorted(by_p.items()):
        if 1 not in d or not d[1]["makespan_s"]["mean"]:
            continue
        t1 = d[1]["makespan_s"]["mean"]
        for m in sorted(d):
            tm = d[m]["makespan_s"]["mean"]
            if not tm:
                continue
            s = t1 / tm
            kf = ((1 / s) - (1 / m)) / (1 - 1 / m) if m > 1 else None
            scaling.append({"policy": p, "workers": m, "speedup": r(s, 3), "efficiency": r(s / m, 3), "karp_flatt": r(kf, 4)})
    return {"kind": doc.get("workload", "trace"), "scale": doc.get("scale"), "n_tasks": doc.get("n_tasks"), "rows": rows,
            "scaling": scaling}


def e3_real() -> Optional[Dict[str, Any]]:
    doc = load(DS / "e3_real.json")
    if not doc:
        return None
    return {"kind": "real", "n_tasks": doc.get("n_tasks"), "rows": grid(doc.get("trials") or [])}


def e2() -> Optional[Dict[str, Any]]:
    parts = {}
    for part in ("procs", "docker", "coord", "ttl", "fsync"):
        doc = load(DS / f"e2_faults_{part}.json")
        if not doc:
            continue
        g = defaultdict(list)
        for t in doc.get("trials") or []:
            g[(t.get("policy"), t.get("scenario"), t.get("ttl"), t.get("fsync", "batch"))].append(t)
        rows = []
        for (p, sc, ttl, fs), ts in sorted(g.items(), key=lambda kv: tuple(str(x) for x in kv[0])):
            kills = [k for t in ts for k in (t.get("kills") or [])]
            wk = [k for k in kills if k.get("target") != "coordinator"]
            ck = [k for k in kills if k.get("target") == "coordinator"]
            vs = [t.get("vs_reference") or {} for t in ts]
            rows.append({"policy": p, "scenario": sc, "ttl": ttl, "fsync": fs, "trials": len(ts), "kills": len(kills),
                         "makespan_s": ms((t.get("makespan_s") for t in ts), 2),
                         "extra_makespan_pct": ms((t.get("extra_makespan_pct") for t in ts), 1),
                         "detect_s": ms((k.get("detect_s") for k in wk), 3),
                         "first_relet_s": ms((k.get("first_relet_s") for k in wk), 3),
                         "downtime_s": ms((k.get("downtime_s") for k in ck), 3),
                         "replay_s": ms((k.get("replay_s") for k in ck), 4),
                         "replayed_records": ms((k.get("replayed_records") for k in ck), 0),
                         "duplicate_executions": ms((t.get("duplicate_executions") for t in ts), 1),
                         "duplicate_completions": ms((t.get("duplicate_completions") for t in ts), 1),
                         "bit_identical": all(v.get("identical", False) for v in vs) if vs else None,
                         "tasks_compared": sum(int(v.get("n_common") or 0) for v in vs)})
        parts[part] = {"scale": doc.get("scale"), "kill_method": doc.get("kill_method"), "workers": doc.get("n_workers"),
                       "rows": rows}
    return parts or None


def e4() -> Optional[Dict[str, Any]]:
    out = {}
    for kind in ("trace", "real"):
        doc = load(DS / f"e4_multinode_{kind}.json")
        if not doc:
            continue
        g = defaultdict(list)
        for t in doc.get("trials") or []:
            g[t.get("policy")].append(t)
        rows = []
        for p, ts in sorted(g.items()):
            rows.append({"policy": p, "trials": len(ts), "n_tasks": ts[0].get("n_tasks"),
                         "makespan_s": ms((t.get("makespan_s") for t in ts), 2),
                         "throughput": ms((t.get("throughput_tasks_per_s") for t in ts), 1),
                         "lambda_busy": ms((t.get("lambda_busy") for t in ts), 3),
                         "done_pc": ms(((t.get("by_node") or {}).get("pc", {}).get("done") for t in ts), 0),
                         "done_laptop": ms(((t.get("by_node") or {}).get("laptop", {}).get("done") for t in ts), 0),
                         "failed": ms((t.get("failed") for t in ts), 0),
                         "auth_enforced": all(t.get("auth_enforced") for t in ts)})
        out[kind] = {"scale": doc.get("scale"), "nodes": doc.get("nodes"), "rows": rows}
    return out or None


# ------------------------------------------------------------------ ledger

def stat(d: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    if not d:
        return None
    return {k: r(d.get(k), 1) for k in ("n", "mean", "sd", "p50", "p95", "max") if k in d}


def ledger() -> Optional[Dict[str, Any]]:
    s = load(DS / "ledger" / "summary.json")
    if not s:
        return None
    out: Dict[str, Any] = {"generated_utc": s.get("generated_utc")}
    l1 = s.get("L1_commit_latency_throughput") or {}
    keep1 = ("nodes", "clients", "trials", "requests_measured", "failed_requests", "trials_with_leader_change",
             "throughput_ops_s_mean", "throughput_ops_s_sd", "latency_ms_mean", "latency_ms_sd", "latency_ms_p50",
             "latency_ms_p95", "latency_ms_p99", "other_cpu_cores_mean", "netem_delay_ms", "backend")
    out["l1"] = {run: [{k: rec.get(k) for k in keep1} for rec in rows] for run, rows in l1.items()}
    l2 = []
    for run, by_n in (s.get("L2_leader_failover") or {}).items():
        for n_key, v in by_n.items():
            tm = v.get("timing") or {}
            l2.append({"run": run, "nodes": int(n_key.lstrip("N")), "trials": v.get("trials"),
                       "heartbeat_ms": tm.get("heartbeat_ms"), "election_min_ms": tm.get("election_min_ms"),
                       "election_max_ms": tm.get("election_max_ms"), "time_to_leader_ms": stat(v.get("time_to_leader_ms")),
                       "time_to_commit_ms": stat(v.get("time_to_commit_ms")), "commits_failed": v.get("commits_failed"),
                       "term_gap_counts": v.get("term_gap_counts"), "inside_range": v.get("leader_times_inside_timeout_range"),
                       "above_range": v.get("above_range"), "below_range": v.get("below_range")})
    out["l2"] = l2
    l3 = {}
    for n_key, v in (s.get("L3_chaos_safety") or {}).items():
        c = v.get("counts") or {}
        l3[n_key] = {"chaos_s": v.get("chaos_s"), "majority_down_s": v.get("majority_down_s"), "clients": v.get("clients"),
                     "counts": c, "ack_latency_ms": stat(v.get("ack_latency_ms_during_chaos")),
                     "audit_ok": v.get("audit_online_ok"), "audit_findings": v.get("audit_online_findings"),
                     "audit_entries": v.get("audit_online_entries_replayed"), "audit_offline_ok": v.get("audit_offline_ok")}
    out["l3"] = l3
    l4 = s.get("L4_tamper_and_forgery") or {}
    a = []
    for attack, v in (l4.get("A_restart_attacks") or {}).items():
        a.append({"attack": attack, "trials": v.get("trials"), "raft_noticed": v.get("raft_noticed"),
                  "commits_continued": v.get("raft_accepted_new_commits_with_tampered_replica"),
                  "attributed": v.get("audit_flagged_exactly_the_tampered_replica_and_indices"),
                  "signature_valid": v.get("signature_of_tampered_version_valid"), "audit_ms": stat(v.get("audit_wall_ms"))})
    b = l4.get("B_running_edit_detection") or {}
    c_trials = (l4.get("C_forgery_and_rules") or {}).get("per_trial") or []
    d = l4.get("D_audit_cost_r2") or l4.get("D_audit_cost") or []
    out["l4"] = {"A": a,
                 "B": {"trials": b.get("trials"), "attributed": b.get("correctly_attributed"), "period_s": b.get("audit_period_s"),
                       "detection_ms": stat(b.get("detection_latency_ms")), "single_audit_ms": stat(b.get("single_audit_duration_ms"))},
                 "C": c_trials[0] if c_trials else None, "C_trials": len(c_trials),
                 "D": [{"log_entries": x.get("log_entries"), "online_ms": r(x.get("online_ms_mean"), 1),
                        "online_sd": r(x.get("online_ms_sd"), 1), "offline_ms": r(x.get("offline_ms_mean"), 1),
                        "offline_sd": r(x.get("offline_ms_sd"), 1)} for x in d]}
    l5 = s.get("L5_cross_machine_r2") or s.get("L5_cross_machine") or {}
    out["l5"] = {"run": "L5_cross_machine_r2" if s.get("L5_cross_machine_r2") else "L5_cross_machine",
                 "latency": [{k: x.get(k) for k in ("leader", "leader_on", "clients", "trials", "trials_with_leader_change",
                                                    "throughput_ops_s_mean", "throughput_ops_s_sd", "latency_ms_mean",
                                                    "latency_ms_p50", "latency_ms_p95")} for x in l5.get("latency") or []],
                 "failover_trials": l5.get("failover_trials"),
                 "failover_leader_ms": stat(l5.get("failover_time_to_leader_polled_ms")),
                 "failover_commit_ms": stat(l5.get("failover_time_to_commit_ms")),
                 "by_location": {k: stat((v or {}).get("time_to_commit_ms")) for k, v in (l5.get("failover_by_killed_location") or {}).items()},
                 "final_audit": l5.get("final_cross_machine_audit"),
                 "ping_ms": (l5.get("ping_pc_to_laptop") or [None])[-1]}
    return out


def main() -> None:
    files = sorted(p.name for p in DS.glob("*.json"))
    data = {
        "generated_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "files": files + (["ledger/summary.json"] if (DS / "ledger" / "summary.json").exists() else []),
        "jobs": {"calibration": section(calibration), "e1": section(e1), "e2": section(e2), "e3": section(e3),
                 "e3_real": section(e3_real), "e4": section(e4)},
        "ledger": section(ledger),
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(data, separators=(",", ":")) + "\n", encoding="utf-8", newline="\n")
    present = [k for k, v in data["jobs"].items() if v and "error" not in v]
    missing = [k for k, v in data["jobs"].items() if not v]
    errors = [k for k, v in data["jobs"].items() if isinstance(v, dict) and "error" in v]
    print(f"wrote {OUT} ({OUT.stat().st_size // 1024} KB): job engine present {present}, missing {missing}, "
          f"unreadable {errors}; ledger {'present' if data['ledger'] else 'missing'}")


if __name__ == "__main__":
    main()
