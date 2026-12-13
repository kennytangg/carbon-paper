"""
Build data/estimation/results/ds/ledger/summary.json and figures/ from the raw per-trial JSON.
Every number in the summary is computed here from files written by the experiment drivers.

  python -m distributed.ledger.bench.summarize
"""

from __future__ import annotations

import json
import math
import sys
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from distributed.ledger.bench.common import RESULTS, stats  # noqa: E402

BLUE, ORANGE, AQUA = "#257de0", "#f47230", "#00b894"   # validated categorical slots 1-3 (light)
INK, INK2, GRID, BAND = "#191919", "#666666", "#e6e6e6", "#d9d9d9"
FIG = RESULTS / "figures"


def r(x, nd=2):
    return None if x is None or (isinstance(x, float) and math.isnan(x)) else round(x, nd)


def compact(st, nd=2):
    return {k: (r(v, nd) if isinstance(v, float) else v) for k, v in st.items()}


# L1 ------------------------------------------------------------------------------------------------

def l1(dirname):
    d = RESULTS / dirname
    if not d.exists():
        return None
    groups = defaultdict(list)
    for f in sorted(d.glob("n*_c*_trial*.json")):
        rec = json.loads(f.read_text())
        groups[(rec["nodes"], rec["clients"])].append(rec)
    rows = []
    for (n, c), recs in sorted(groups.items()):
        pooled = [x for rec in recs for x in rec["latencies_ms"]]
        tp = [rec["throughput_ops_s"] for rec in recs]
        trial_means = [rec["latency_ms"]["mean"] for rec in recs]
        ps = stats(pooled)
        rows.append({
            "nodes": n, "clients": c, "trials": len(recs), "requests_measured": len(pooled),
            "failed_requests": sum(rec["failed"] for rec in recs),
            "trials_with_leader_change": sum(1 for rec in recs if rec["leader_changed_during_run"]),
            "throughput_ops_s_mean": r(stats(tp)["mean"], 1), "throughput_ops_s_sd": r(stats(tp)["sd"], 1),
            "latency_ms_mean": r(ps["mean"]), "latency_ms_sd": r(ps["sd"]), "latency_ms_p50": r(ps["p50"]),
            "latency_ms_p95": r(ps["p95"]), "latency_ms_p99": r(ps["p99"]),
            "latency_trial_mean_sd_ms": r(stats(trial_means)["sd"], 3),
            "other_cpu_cores_mean": _cpu(recs, "other_cores_mean", "mean"),
            "other_cpu_cores_max": _cpu(recs, "other_cores_max", "max"),
            "first_trial_start_utc": datetime.fromtimestamp(min(rec["per_client"][0]["window"][0] for rec in recs), timezone.utc).isoformat(timespec="seconds"),
            "backend": recs[0]["backend"].get("backend"), "netem_delay_ms": recs[0]["backend"].get("netem_delay_ms"),
            "duration_s_per_trial": recs[0]["duration_s"], "host": recs[0]["host"].get("hostname"),
            "cpu": recs[0]["host"].get("cpu_model"), "cpus": recs[0]["host"].get("cpus"),
        })
    return rows


def _cpu(recs, key, how):
    vals = [rec.get("host_cpu_during_trial", {}).get(key) for rec in recs]
    vals = [v for v in vals if v is not None]
    if not vals:
        return None
    return r(sum(vals) / len(vals) if how == "mean" else max(vals), 2)


def fig_l1(rows_by_name):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    name = "l1_proc_r2" if rows_by_name.get("l1_proc_r2") else "l1_proc"
    rows = rows_by_name.get(name)
    if not rows:
        return
    fig, axes = plt.subplots(1, 2, figsize=(8.6, 3.3), dpi=200)
    for ax in axes:
        ax.spines[["top", "right"]].set_visible(False)
        ax.spines[["left", "bottom"]].set_color(INK2)
        ax.tick_params(colors=INK2, labelsize=8)
        ax.grid(axis="y", color=GRID, linewidth=0.6)
        ax.set_axisbelow(True)
        ax.set_xscale("log", base=2)
        ax.set_xticks([1, 4, 16], ["1", "4", "16"])
        ax.set_xlabel("concurrent signed clients", color=INK2, fontsize=8)
    for n, col in ((3, BLUE), (5, ORANGE)):
        rs = [x for x in rows if x["nodes"] == n]
        cs = [x["clients"] for x in rs]
        axes[0].errorbar(cs, [x["throughput_ops_s_mean"] for x in rs], yerr=[x["throughput_ops_s_sd"] for x in rs],
                         color=col, lw=2, marker="o", ms=5, capsize=3, mec="white", mew=1.5)
        axes[0].annotate(f"N = {n}", (cs[-1], rs[-1]["throughput_ops_s_mean"]), xytext=(6, 0), textcoords="offset points",
                         va="center", fontsize=8, color=INK)
        p50 = [x["latency_ms_p50"] for x in rs]
        p95 = [x["latency_ms_p95"] for x in rs]
        axes[1].plot(cs, p50, color=col, lw=2, marker="o", ms=5, mec="white", mew=1.5)
        axes[1].plot(cs, p95, color=col, lw=1.2, ls=(0, (3, 2)), marker="^", ms=4)
        axes[1].annotate(f"N = {n}", (cs[-1], p50[-1]), xytext=(6, -2), textcoords="offset points", va="center",
                         fontsize=8, color=INK)
    axes[0].set_ylabel("committed requests / s", color=INK2, fontsize=8)
    axes[0].set_title("Throughput (mean and SD over trials)", fontsize=9, color=INK, loc="left")
    axes[1].set_ylabel("commit latency (ms)", color=INK2, fontsize=8)
    axes[1].set_title("Latency: p50 solid, p95 dashed", fontsize=9, color=INK, loc="left")
    axes[0].set_xlim(0.8, 26)
    axes[1].set_xlim(0.8, 26)
    axes[0].set_ylim(bottom=0)
    axes[1].set_ylim(bottom=0)
    t = rows[0]["trials"]
    oc = [x["other_cpu_cores_mean"] for x in rows if x.get("other_cpu_cores_mean") is not None]
    ext = f" Other work on the host: {min(oc):.1f} to {max(oc):.1f} cores (trial means)." if oc else ""
    fig.text(0.01, 0.01, f"Run {name}: fresh cluster per trial, {t} trials per point, processes on one Linux host "
             f"({rows[0]['cpus']} threads), fsync on, Ed25519 verify on every replica.{ext}", fontsize=6.5, color=INK2)
    fig.tight_layout(rect=(0, 0.04, 1, 1))
    FIG.mkdir(parents=True, exist_ok=True)
    fig.savefig(FIG / "l1_latency_throughput.png")
    plt.close(fig)


def fig_l1_docker(rows_by_name):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    a, b = rows_by_name.get("l1_docker_netem0"), rows_by_name.get("l1_docker_netem10")
    if not a or not b:
        return
    fig, axes = plt.subplots(1, 2, figsize=(8.6, 3.2), dpi=200, sharey=True)
    for ax, n in zip(axes, (3, 5)):
        for rows, col, lab in ((a, BLUE, "netem 0 ms"), (b, ORANGE, "netem 10 ms")):
            rs = [x for x in rows if x["nodes"] == n]
            cs = [x["clients"] for x in rs]
            ax.plot(cs, [x["latency_ms_p50"] for x in rs], color=col, lw=2, marker="o", ms=5, mec="white", mew=1.5)
            ax.plot(cs, [x["latency_ms_p95"] for x in rs], color=col, lw=1.2, ls=(0, (3, 2)), marker="^", ms=4)
            ax.annotate(lab, (cs[-1], rs[-1]["latency_ms_p50"]), xytext=(6, 0), textcoords="offset points", va="center",
                        fontsize=8, color=INK)
        ax.set_xscale("log", base=2)
        ax.set_xticks([1, 4, 16], ["1", "4", "16"])
        ax.set_xlim(0.8, 40)
        ax.spines[["top", "right"]].set_visible(False)
        ax.spines[["left", "bottom"]].set_color(INK2)
        ax.tick_params(colors=INK2, labelsize=8)
        ax.grid(axis="y", color=GRID, linewidth=0.6)
        ax.set_axisbelow(True)
        ax.set_xlabel("concurrent signed clients", color=INK2, fontsize=8)
        ax.set_title(f"N = {n} containers: p50 solid, p95 dashed", fontsize=9, color=INK, loc="left")
    axes[0].set_ylabel("commit latency (ms)", color=INK2, fontsize=8)
    axes[0].set_ylim(bottom=0)
    fig.text(0.01, 0.01, f"Docker bridge network, tc netem delay on every container's egress; {a[0]['trials']} trials per point.",
             fontsize=6.5, color=INK2)
    fig.tight_layout(rect=(0, 0.04, 1, 1))
    FIG.mkdir(parents=True, exist_ok=True)
    fig.savefig(FIG / "l1_docker_netem.png")
    plt.close(fig)


# L2 ------------------------------------------------------------------------------------------------

def l2(dirname):
    d = RESULTS / dirname
    if not d.exists():
        return None
    out = {}
    for f in sorted(d.glob("n*.json")):
        rec = json.loads(f.read_text())
        trials = rec["trials_raw"]
        within = sum(1 for t in trials if rec["timing"]["election_min_ms"] <= t["time_to_leader_ms"] <= rec["timing"]["election_max_ms"])
        out[f"N{rec['nodes']}"] = {
            "trials": rec["trials"], "timing": rec["timing"],
            "time_to_leader_ms": compact(rec["time_to_leader_ms"], 1),
            "time_to_leader_polled_ms": compact(rec["time_to_leader_seen_ms"], 1),
            "time_to_commit_ms": compact(rec["time_to_commit_ms"], 1),
            "commits_failed": rec["commits_failed"], "term_gap_counts": rec["term_gap_counts"],
            "leader_times_inside_timeout_range": within,
            "above_range": sum(1 for t in trials if t["time_to_leader_ms"] > rec["timing"]["election_max_ms"]),
            "above_range_with_split_vote": sum(1 for t in trials if t["time_to_leader_ms"] > rec["timing"]["election_max_ms"] and t["term_gap"] > 1),
            "below_range": sum(1 for t in trials if t["time_to_leader_ms"] < rec["timing"]["election_min_ms"]),
            "other_cpu_cores_mean": r((rec.get("host_cpu_during_run") or {}).get("other_cores_mean"), 2),
            "other_cpu_cores_max": r((rec.get("host_cpu_during_run") or {}).get("other_cores_max"), 2),
            "_raw_leader": [t["time_to_leader_ms"] for t in trials],
            "_raw_commit": [t["time_to_commit_ms"] for t in trials if t["time_to_commit_ms"] is not None],
        }
    return out


def fig_l2(l2s):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    cfgs = [(k, v) for k, v in l2s.items() if v]
    if not cfgs:
        return
    fig, axes = plt.subplots(1, len(cfgs), figsize=(4.4 * len(cfgs), 3.2), dpi=200, squeeze=False)
    for ax, (name, data) in zip(axes[0], cfgs):
        tm = next(iter(data.values()))["timing"]
        lo, hi = tm["election_min_ms"], tm["election_max_ms"]
        allv = [x for v in data.values() for x in v["_raw_leader"]]
        top = max(allv + [hi]) * 1.1
        bins = list(range(0, int(top) + 25, 25))
        ax.axvspan(lo, hi, color=BAND, alpha=0.6, lw=0)
        ax.text((lo + hi) / 2, 0.98, f"election timeout\n{lo} to {hi} ms", transform=ax.get_xaxis_transform(),
                ha="center", va="top", fontsize=7, color=INK2)
        ymax = 0
        for (key, v), col in zip(sorted(data.items()), (BLUE, ORANGE)):
            cnt, _, _ = ax.hist(v["_raw_leader"], bins=bins, histtype="step", lw=2, color=col,
                                label=f"{key[0]} = {key[1:]}  (n = {v['trials']}, median {v['time_to_leader_ms']['p50']:.0f} ms)")
            ymax = max(ymax, max(cnt))
        ax.set_ylim(0, ymax * 1.45)
        above = sum(v["above_range"] for v in data.values())
        above_split = sum(v["above_range_with_split_vote"] for v in data.values())
        ax.text(0.98, 0.52, f"{above_split} of the {above} trials above the range\nhad a split vote (term +2 or +3)",
                transform=ax.transAxes, ha="right", va="top", fontsize=7, color=INK2)
        ax.spines[["top", "right"]].set_visible(False)
        ax.spines[["left", "bottom"]].set_color(INK2)
        ax.tick_params(colors=INK2, labelsize=8)
        ax.set_xlabel("SIGKILL of leader to new leader elected (ms)", color=INK2, fontsize=8)
        ax.set_ylabel("trials", color=INK2, fontsize=8)
        ax.set_title(f"Failover, heartbeat {tm['heartbeat_ms']} ms", fontsize=9, color=INK, loc="left")
        ax.legend(frameon=False, fontsize=7, loc="upper right", bbox_to_anchor=(1.0, 0.78), labelcolor=INK)
        ax.set_xlim(0, top)
    fig.tight_layout()
    FIG.mkdir(parents=True, exist_ok=True)
    fig.savefig(FIG / "l2_failover_vs_timeout.png")
    plt.close(fig)


# L3 ------------------------------------------------------------------------------------------------

def l3():
    d = RESULTS / "l3_chaos"
    if not d.exists():
        return None
    out = {}
    for f in sorted(d.glob("n[0-9].json")):
        rec = json.loads(f.read_text())
        out[f"N{rec['nodes']}"] = {
            "chaos_s": rec["chaos_s"], "majority_down_s": rec["majority_down_s"], "clients": rec["clients"],
            "counts": rec["counts"], "ack_latency_ms_during_chaos": compact(rec["ack_latency_ms_chaos"], 2),
            "unacknowledged_errors": rec["errors"],
            "audit_online_ok": rec["audit_online"]["ok"], "audit_online_findings": rec["audit_online"]["n_findings"],
            "audit_online_entries_replayed": rec["audit_online"]["reference"].get("entries_checked"),
            "audit_online_chain_ok": rec["audit_online"]["reference"].get("chain_ok"),
            "audit_online_bad_signatures": len(rec["audit_online"]["reference"].get("bad_signature_indices", [])),
            "audit_online_refused_by_state_machine": rec["audit_online"]["reference"].get("refused_by_state_machine"),
            "audit_online_wall_ms": r(rec["audit_online_wall_ms"], 1),
            "audit_offline_ok": rec["audit_offline"]["ok"], "audit_offline_findings": rec["audit_offline"]["n_findings"],
            "majority_down_survivor_commit_index_values": {
                k: sorted({row["commit"][k] for row in rec["majority_down_trace"] if row["commit"][k] is not None})
                for k in rec["majority_down_trace"][0]["commit"]},
            "majority_down_samples": len(rec["majority_down_trace"]),
        }
    return out


def fig_l3():
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    f = RESULTS / "l3_chaos" / "n5.json"
    if not f.exists():
        return
    rec = json.loads(f.read_text())
    tl = json.loads((RESULTS / "l3_chaos" / "n5_timeline.json").read_text())
    t0 = rec["phases"]["chaos"][0]
    ts = [row["t"] - t0 for row in tl]
    ci = [max((v[2] for v in row["nodes"].values() if v), default=float("nan")) for row in tl]
    fig, ax = plt.subplots(figsize=(8.6, 3.0), dpi=200)
    m0, m1 = (x - t0 for x in rec["phases"]["majority_down"])
    ax.axvspan(m0, m1, color=BAND, alpha=0.6, lw=0)
    ax.text((m0 + m1) / 2, 0.5, "3 of 5\ndown", transform=ax.get_xaxis_transform(), ha="center", va="center",
            fontsize=7, color=INK2)
    ax.plot(ts, ci, color=BLUE, lw=2)
    for a in rec["actions"]:
        if a["action"] == "kill":
            ax.plot([a["t"] - t0] * 2, [0.97, 1.0], transform=ax.get_xaxis_transform(), color=ORANGE if a.get("was_leader") else INK2, lw=1)
    ax.text(0.0, 1.02, "ticks: SIGKILL of the leader (orange) or of a follower (gray)", transform=ax.transAxes,
            fontsize=7, color=INK2)
    ax.spines[["top", "right"]].set_visible(False)
    ax.spines[["left", "bottom"]].set_color(INK2)
    ax.tick_params(colors=INK2, labelsize=8)
    ax.grid(axis="y", color=GRID, linewidth=0.6)
    ax.set_xlabel("seconds since chaos start", color=INK2, fontsize=8)
    ax.set_ylabel("highest commitIndex", color=INK2, fontsize=8)
    ax.set_ylim(bottom=0)
    fig.tight_layout()
    FIG.mkdir(parents=True, exist_ok=True)
    fig.savefig(FIG / "l3_chaos_timeline_n5.png")
    plt.close(fig)


# L4 ------------------------------------------------------------------------------------------------

def l4():
    d = RESULTS / "l4_tamper"
    if not d.exists():
        return None
    out = {}
    fa = d / "part_a_restart_attacks.json"
    if fa.exists():
        A = json.loads(fa.read_text())
        out["A_restart_attacks"] = {}
        for attack in ("flip", "swap", "resign"):
            rs = [x for x in A if x["attack"] == attack]
            out["A_restart_attacks"][attack] = {
                "trials": len(rs), "raft_noticed": sum(1 for x in rs if x["raft_noticed"]),
                "raft_accepted_new_commits_with_tampered_replica": sum(1 for x in rs if x["raft"]["new_commits_ok"] == 10),
                "audit_flagged_exactly_the_tampered_replica_and_indices": sum(1 for x in rs if x["pinpointed"]),
                "signature_of_tampered_version_valid": sorted({s for x in rs for s in x["signature_ok_of_tampered"]}),
                "audit_wall_ms": compact(stats(x["audit_ms_wall"] for x in rs), 1),
                "log_length": sorted({x["log_length"] for x in rs}),
            }
    fb = d / "part_b_running_edit_detection.json"
    if fb.exists():
        B = json.loads(fb.read_text())
        out["B_running_edit_detection"] = {
            "trials": len(B), "audit_period_s": B[0]["period_s"] if B else None,
            "correctly_attributed": sum(1 for x in B if x["correct"]),
            "detection_latency_ms": compact(stats(x["detection_latency_ms"] for x in B), 1),
            "single_audit_duration_ms": compact(stats(v for x in B for v in x["audit_durations_ms"]), 1),
        }
    fc = d / "part_c_forgery_and_rules.json"
    if fc.exists():
        C = json.loads(fc.read_text())
        out["C_forgery_and_rules"] = {"trials": len(C), "per_trial": C}
    for key, fn in (("D_audit_cost", "part_d_audit_cost.json"), ("D_audit_cost_r2", "part_d_audit_cost_r2.json")):
        fd = d / fn
        if fd.exists():
            D = json.loads(fd.read_text())
            out[key] = [{"log_entries": x["log_length"], "trials": len(x["online_audit_ms"]),
                         "online_ms_mean": r(x["online"]["mean"], 1), "online_ms_sd": r(x["online"]["sd"], 1),
                         "offline_ms_mean": r(x["offline"]["mean"], 1), "offline_ms_sd": r(x["offline"]["sd"], 1),
                         "other_cpu_cores_mean": r(x.get("other_cpu_cores_mean"), 2)} for x in D]
    return out


# L5 ------------------------------------------------------------------------------------------------

def l5(dirname="l5_cross_machine"):
    f = RESULTS / dirname / "l5.json"
    if not f.exists():
        return None
    rec = json.loads(f.read_text())
    lap = RESULTS / dirname / "laptop_cpu.json"
    lap_samples = json.loads(lap.read_text())["samples"] if lap.exists() else []
    for x in rec["latency"]:
        if "window" in x:
            w = [v["other_cores"] for v in lap_samples if x["window"][0] <= v["t"] <= x["window"][1]]
            x["laptop_other_cores_mean"] = (sum(w) / len(w)) if w else None
    groups = defaultdict(list)
    for x in rec["latency"]:
        groups[(x["leader"], x["clients"])].append(x)
    lat = []
    for (leader, c), rs in sorted(groups.items()):
        pooled = [v for x in rs for v in x["latencies_ms"]]
        ps = stats(pooled)
        tp = stats(x["throughput_ops_s"] for x in rs)
        clean = [x for x in rs if not x["leader_changed"]]
        pc_ = stats(v for x in clean for v in x["latencies_ms"])
        tc = stats(x["throughput_ops_s"] for x in clean)
        lat.append({"leader": leader, "leader_on": "laptop" if leader in rec["laptop_nodes"] else "pc", "clients": c,
                    "trials": len(rs), "requests_measured": len(pooled),
                    "trials_with_leader_change": sum(1 for x in rs if x["leader_changed"]),
                    "throughput_ops_s_mean": r(tp["mean"], 1), "throughput_ops_s_sd": r(tp["sd"], 1),
                    "latency_ms_mean": r(ps["mean"]), "latency_ms_sd": r(ps["sd"]), "latency_ms_p50": r(ps["p50"]),
                    "latency_ms_p95": r(ps["p95"]),
                    "pc_other_cpu_cores_mean": r(_mean([x.get("pc_other_cores_mean") for x in rs]), 2),
                    "laptop_other_cpu_cores_mean": r(_mean([x.get("laptop_other_cores_mean") for x in rs]), 2),
                    "without_leader_change": {"trials": len(clean), "requests_measured": pc_["n"],
                                              "throughput_ops_s_mean": r(tc.get("mean"), 1), "throughput_ops_s_sd": r(tc.get("sd"), 1),
                                              "latency_ms_mean": r(pc_.get("mean")), "latency_ms_sd": r(pc_.get("sd")),
                                              "latency_ms_p50": r(pc_.get("p50")), "latency_ms_p95": r(pc_.get("p95"))}})
    fs = rec.get("failover_summary", {})
    return {"topology": rec["topology"], "laptop_nodes": rec["laptop_nodes"], "timing": rec["timing"],
            "ping_pc_to_laptop": rec.get("ping_pc_to_laptop"), "latency": lat,
            "final_cross_machine_audit": _final_audit(dirname),
            "laptop_cpu": {"cpus": json.loads(lap.read_text())["cpus"] if lap.exists() else None,
                           "other_cores_mean": r(_mean([v["other_cores"] for v in lap_samples]), 2),
                           "other_cores_max": r(max((v["other_cores"] for v in lap_samples), default=None) or 0, 2) if lap_samples else None},
            "pc_other_cpu_cores_mean_whole_run": r((rec.get("pc_cpu") or {}).get("other_cores_mean"), 2),
            "failover_trials": len(rec.get("failover", [])),
            "failover_time_to_leader_polled_ms": compact(fs.get("time_to_leader_seen_ms", {}), 1),
            "failover_time_to_commit_ms": compact(fs.get("time_to_commit_ms", {}), 1),
            "failover_by_killed_location": {k: {"n": v["n"], "time_to_commit_ms": compact(v["time_to_commit_ms"], 1)}
                                            for k, v in fs.get("by_location", {}).items()}}


def _mean(vals):
    vals = [v for v in vals if v is not None]
    return (sum(vals) / len(vals)) if vals else None


def _final_audit(dirname="l5_cross_machine"):
    f = RESULTS / dirname / "final_audit.json"
    if not f.exists():
        return None
    a = json.loads(f.read_text())
    return {"ok": a["ok"], "replicas_reachable": a["replicas_reachable"], "entries_replayed": a["reference"]["entries_checked"],
            "chain_length": a["reference"]["chain_length"], "chain_ok": a["reference"]["chain_ok"],
            "n_findings": a["n_findings"], "duration_ms": r(a["duration_ms"], 1)}


def main() -> None:
    l1s = {name: l1(name) for name in ("l1_proc_r2", "l1_proc", "l1_docker_netem0", "l1_docker_netem10")}
    l2s = {name: l2(name) for name in ("l2_lan_r2", "l2_fast_r2", "l2_lan", "l2_fast")}
    summary = {
        "generated_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "note": "Computed by distributed/ledger/bench/summarize.py from the raw JSON in this directory. "
                "Latency stats pool every measured request of every trial; throughput mean and SD are across trials. "
                "Runs l1_proc, l2_lan, l2_fast, l3_chaos and l4_tamper (00:58 to 01:25 WIB, 14 Dec 2026) overlapped "
                "another project's 8-worker task run on the same PC and recorded no external CPU; the _r2 runs and the "
                "docker runs record the CPU used by other processes on the host during every trial.",
        "L1_commit_latency_throughput": {k: v for k, v in l1s.items() if v},
        "L2_leader_failover": {k: {n: {kk: vv for kk, vv in d.items() if not kk.startswith("_")} for n, d in v.items()}
                               for k, v in l2s.items() if v},
        "L3_chaos_safety": l3(),
        "L4_tamper_and_forgery": l4(),
        "L5_cross_machine": l5("l5_cross_machine"),
        "L5_cross_machine_r2": l5("l5_cross_machine_r2"),
    }
    (RESULTS / "summary.json").write_text(json.dumps(summary, indent=1), encoding="utf-8")
    fig_l1(l1s)
    fig_l1_docker(l1s)
    r2 = {k: v for k, v in l2s.items() if v and k.endswith("_r2")}
    fig_l2(r2 or {k: v for k, v in l2s.items() if v})
    fig_l3()
    print(json.dumps(summary, indent=1)[:6000])


if __name__ == "__main__":
    main()
