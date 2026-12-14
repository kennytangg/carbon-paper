"""Paper figure for the job system: scheduling, scaling, and failure detection.

Reads data/estimation/results/ds/summary.json (written by summarize.py from the raw per-trial files) and writes
docs/figures/fig_ds_jobs.pdf and .png. Run from the repository root:

    python distributed/bench/paper_figures.py
"""
from __future__ import annotations

import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
SUMMARY = ROOT / "data" / "estimation" / "results" / "ds" / "summary.json"
OUT = ROOT / "docs" / "figures" / "fig_ds_jobs"

# Categorical slots 1 to 3 of the validated default palette (light surface), in fixed order.
BLUE, ORANGE, AQUA = "#257de0", "#f47230", "#00b894"
INK, INK2, GRID, BAND = "#191919", "#666666", "#e6e6e6", "#ececec"


def style(ax) -> None:
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    for side in ("left", "bottom"):
        ax.spines[side].set_color(INK2)
        ax.spines[side].set_linewidth(0.6)
    ax.tick_params(colors=INK2, labelsize=7, width=0.6, length=2.5)
    ax.grid(True, axis="y", color=GRID, linewidth=0.6)
    ax.set_axisbelow(True)


def main() -> None:
    s = json.loads(SUMMARY.read_text())
    e1 = s["e1_scheduling"]["rows"]
    e3 = s["e3_scaling"]["scaling"]
    ttl = s["e2_faults_ttl"]["rows"]

    plt.rcParams.update({"font.size": 7.5, "axes.titlesize": 8, "axes.titleweight": "bold",
                         "axes.labelcolor": INK2, "text.color": INK})
    fig, axes = plt.subplots(1, 3, figsize=(7.16, 2.35), gridspec_kw={"width_ratios": [1.15, 1.0, 1.0]})

    # (a) Makespan by policy, 16 workers, mean and SD over 5 trials. One series, one color.
    ax = axes[0]
    order = ["affinity", "queue", "lpt", "ring", "tile"]
    names = {"affinity": "affinity + steal", "queue": "shared queue", "lpt": "LPT", "ring": "hash ring",
             "tile": "whole tiles"}
    rows = [e1[f"{p}|16"] for p in order]
    y = list(range(len(order)))[::-1]
    means = [r["makespan_s"]["mean"] for r in rows]
    sds = [r["makespan_s"]["sd"] for r in rows]
    ax.barh(y, means, height=0.62, color=BLUE, xerr=sds, error_kw={"elinewidth": 0.7, "ecolor": INK2,
                                                                       "capsize": 1.5})
    for yi, r, m, sd in zip(y, rows, means, sds):
        ax.text(m + sd + max(means) * 0.03, yi, f"{m:.1f} s, λ {r['lambda_busy']['mean']:.2f}",
                va="center", fontsize=6.5, color=INK)
    ax.set_yticks(y, [names[p] for p in order])
    ax.set_xlim(0, max(means) * 1.55)
    ax.set_xlabel("makespan (s), 2,052 tasks, 16 workers")
    ax.set_title("(a) Placement policy", loc="left")
    style(ax)
    ax.grid(True, axis="x", color=GRID, linewidth=0.6)
    ax.grid(False, axis="y")

    # (b) Parallel efficiency (speed-up / workers) against workers. Lines named at their ends.
    ax = axes[1]
    ws = [1, 2, 4, 8, 16, 32]
    ax.axhline(1.0, color=INK2, linewidth=0.9, linestyle=(0, (3, 2)))
    ax.text(1.0, 1.012, "ideal", fontsize=6.5, color=INK2, ha="left", va="bottom")
    for pol, col, mk, lab in [("affinity", BLUE, "o", "affinity"), ("queue", AQUA, "s", "queue"),
                              ("lpt", ORANGE, "^", "LPT")]:
        pts = e3[pol]["points"]
        eff = [pts[str(w)]["efficiency"] for w in ws]
        ax.plot(ws, eff, color=col, linewidth=2, marker=mk, markersize=4, markeredgecolor="white",
                markeredgewidth=0.6)
        ax.text(38, eff[-1], f"{lab}\n{pts['32']['speedup']:.1f}\u00d7 on 32", fontsize=6.3, color=INK,
                va="center", linespacing=0.95)
    ax.set_xscale("log", base=2)
    ax.set_xticks(ws, [str(w) for w in ws])
    ax.set_xlim(0.85, 120)
    ax.set_ylim(0.55, 1.05)
    ax.set_xlabel("workers")
    ax.set_ylabel("efficiency (speed-up / workers)")
    ax.set_title("(b) Scaling (trace)", loc="left")
    style(ax)

    # (c) Detection time against lease TTL, with the bound of Proposition 1 (heartbeat T/4, sweep 0.05 s).
    ax = axes[2]
    ts = [0.5, 1.0, 2.0, 4.0]
    grid = [0.4 + i * 0.01 for i in range(0, 381)]
    ax.fill_between(grid, [0.75 * t for t in grid], [t + 0.05 for t in grid], color=BAND, linewidth=0)
    ax.text(0.45, 4.05, "shaded: bound of Prop. 1,\n(0.75T, T+0.05]", fontsize=6.3, color=INK2, ha="left", va="top")
    dm = [ttl[f"affinity|kill1|{t}|batch"]["detect_s"]["mean"] for t in ts]
    dsd = [ttl[f"affinity|kill1|{t}|batch"]["detect_s"]["sd"] for t in ts]
    ax.errorbar(ts, dm, yerr=dsd, fmt="o", color=BLUE, markersize=4.5, markeredgecolor="white",
                markeredgewidth=0.6, elinewidth=0.8, capsize=1.5)
    for t, m in zip(ts, dm):
        ax.text(t + 0.14, m - 0.12, f"{m:.2f}", fontsize=6.5, color=INK, ha="left", va="center")
    ax.set_xlim(0.3, 4.75)
    ax.set_ylim(0, 4.4)
    ax.set_xticks(ts, ["0.5", "1", "2", "4"])
    ax.set_xlabel("lease TTL T (s)")
    ax.set_ylabel("kill to declared dead (s)")
    ax.set_title("(c) Failure detection", loc="left")
    style(ax)

    fig.tight_layout(pad=0.4, w_pad=1.2)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(OUT.with_suffix(".pdf"))
    fig.savefig(OUT.with_suffix(".png"), dpi=220)
    print("wrote", OUT.with_suffix(".pdf"), OUT.with_suffix(".png"))


if __name__ == "__main__":
    main()
