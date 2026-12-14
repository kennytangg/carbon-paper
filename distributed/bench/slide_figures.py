"""Charts for the presentation decks, one chart per file, in a light and a dark (Carbon Gray 100) theme.

Reads the same summaries as the paper figure plus the raw ledger runs, and writes
docs/figures/slides/<chart>_<theme>.pdf. Run from the repository root:

    python distributed/bench/slide_figures.py [--fonts DIR]

--fonts points at a folder with IBM Plex OTF files (IBMPlexSans-*.otf, IBMPlexMono-Regular.otf); without it the
charts fall back to the default sans serif.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib import font_manager  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
DS = ROOT / "data" / "estimation" / "results" / "ds"
OUT = ROOT / "docs" / "figures" / "slides"

THEMES = {
    "light": {"bg": "#ffffff", "ink": "#161616", "ink2": "#525252", "grid": "#e0e0e0", "band": "#f4f4f4",
              "blue": "#0f62fe", "teal": "#007d79", "magenta": "#d02670", "red": "#da1e28", "muted": "#a8a8a8"},
    "dark": {"bg": "#161616", "ink": "#f4f4f4", "ink2": "#c6c6c6", "grid": "#393939", "band": "#262626",
             "blue": "#4589ff", "teal": "#08bdba", "magenta": "#ff7eb6", "red": "#fa4d56", "muted": "#6f6f6f"},
}


def setup_fonts(folder: str | None) -> None:
    family = "sans-serif"
    if folder:
        for f in Path(folder).glob("*.otf"):
            font_manager.fontManager.addfont(str(f))
        family = "IBM Plex Sans"
    plt.rcParams.update({"font.family": family, "font.size": 10, "axes.titlesize": 10,
                         "pdf.fonttype": 42})


def frame(t: dict, size=(4.6, 2.9)):
    fig, ax = plt.subplots(figsize=size)
    fig.patch.set_facecolor(t["bg"])
    ax.set_facecolor(t["bg"])
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    for side in ("left", "bottom"):
        ax.spines[side].set_color(t["grid"])
    ax.tick_params(colors=t["ink2"], labelsize=9, length=0)
    ax.xaxis.label.set_color(t["ink2"])
    ax.yaxis.label.set_color(t["ink2"])
    ax.grid(True, color=t["grid"], linewidth=0.6)
    ax.set_axisbelow(True)
    return fig, ax


def save(fig, name: str, theme: str) -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    fig.tight_layout(pad=0.4)
    fig.savefig(OUT / f"{name}_{theme}.pdf", facecolor=fig.get_facecolor())
    fig.savefig(OUT / f"{name}_{theme}.png", facecolor=fig.get_facecolor(), dpi=220)
    plt.close(fig)


def policy(t: dict, theme: str, e1: dict) -> None:
    order = [("affinity", "affinity + steal"), ("queue", "shared queue"), ("lpt", "LPT"),
             ("ring", "hash ring"), ("tile", "whole tiles")]
    fig, ax = frame(t)
    ys = list(range(len(order)))[::-1]
    for y, (key, label) in zip(ys, order):
        r = e1[f"{key}|16"]
        m = r["makespan_s"]["mean"]
        ax.barh(y, m, height=0.6, color=t["blue"] if key == "affinity" else t["muted"])
        ax.text(m + 1.2, y, f"{m:.1f} s", va="center", fontsize=9.5, color=t["ink"])
    ax.set_yticks(ys, [lab for _, lab in order])
    ax.tick_params(axis="y", labelsize=9.5, labelcolor=t["ink"])
    ax.set_xlim(0, 80)
    ax.set_xlabel("makespan, 2,052 tasks on 16 workers (s)")
    ax.grid(False, axis="y")
    save(fig, "policy", theme)


def efficiency(t: dict, theme: str, e3: dict) -> None:
    ws = [1, 2, 4, 8, 16, 32]
    fig, ax = frame(t)
    ax.axhline(1.0, color=t["ink2"], linewidth=0.8, linestyle=(0, (3, 2)))
    for key, col, lab in [("affinity", t["blue"], "affinity"), ("queue", t["teal"], "queue"),
                          ("lpt", t["magenta"], "LPT")]:
        pts = e3[key]["points"]
        eff = [pts[str(w)]["efficiency"] for w in ws]
        ax.plot(ws, eff, color=col, linewidth=2.2, marker="o", markersize=4)
        ax.text(40, eff[-1], f"{lab}  {pts['32']['speedup']:.1f}x", va="center", fontsize=9.5, color=t["ink"])
    ax.set_xscale("log", base=2)
    ax.set_xticks(ws, [str(w) for w in ws])
    ax.set_xlim(0.85, 150)
    ax.set_ylim(0.55, 1.05)
    ax.set_xlabel("workers")
    ax.set_ylabel("efficiency")
    save(fig, "efficiency", theme)


def detection(t: dict, theme: str, ttl: dict) -> None:
    ts = [0.5, 1.0, 2.0, 4.0]
    fig, ax = frame(t)
    g = [0.4 + i * 0.01 for i in range(381)]
    ax.fill_between(g, [0.75 * x for x in g], [x + 0.05 for x in g], color=t["band"], linewidth=0)
    dm = [ttl[f"affinity|kill1|{x}|batch"]["detect_s"]["mean"] for x in ts]
    ax.plot(ts, dm, "o", color=t["blue"], markersize=7)
    for x, m in zip(ts, dm):
        ax.text(x + 0.15, m - 0.15, f"{m:.2f} s", fontsize=9.5, color=t["ink"], va="center")
    ax.set_xticks(ts, ["0.5", "1", "2", "4"])
    ax.set_xlim(0.3, 4.8)
    ax.set_ylim(0, 4.4)
    ax.set_xlabel("lease TTL (s)")
    ax.set_ylabel("detected after (s)")
    ax.text(0.45, 4.05, "shaded: proven bound", fontsize=9, color=t["ink2"], va="top")
    save(fig, "detection", theme)


def failover(t: dict, theme: str) -> None:
    fig, ax = frame(t)
    ax.axvspan(300, 600, color=t["band"], linewidth=0)
    ax.text(450, 0.97, "election timeout", transform=ax.get_xaxis_transform(), ha="center", va="top",
            fontsize=9, color=t["ink2"])
    bins = list(range(250, 925, 25))
    for n, col in [("n3", t["blue"]), ("n5", t["teal"])]:
        d = json.loads((DS / "ledger" / "l2_lan_r2" / f"{n}.json").read_text())
        xs = [r["time_to_leader_ms"] for r in d["trials_raw"]]
        ax.hist(xs, bins=bins, histtype="step", linewidth=2, color=col)
        med = sorted(xs)[len(xs) // 2]
        ax.text(0.99, 0.82 if n == "n3" else 0.70, f"{n[1]} replicas, median {med:.0f} ms", ha="right",
                transform=ax.transAxes, fontsize=9.5, color=col)
    ax.set_xlabel("SIGKILL of leader to new leader (ms)")
    ax.set_ylabel("trials")
    ax.grid(False, axis="x")
    save(fig, "failover", theme)


def chaos(t: dict, theme: str) -> None:
    d = json.loads((DS / "ledger" / "l3_chaos" / "n5.json").read_text())
    tl = json.loads((DS / "ledger" / "l3_chaos" / "n5_timeline.json").read_text())
    t0 = d["phases"]["chaos"][0]
    xs = [p["t"] - t0 for p in tl]
    ys = [max(v[2] for v in p["nodes"].values() if v) for p in tl]
    fig, ax = frame(t, size=(6.2, 2.6))
    md = d["phases"]["majority_down"]
    ax.axvspan(md[0] - t0, md[1] - t0, color=t["band"], linewidth=0)
    ax.text((md[0] + md[1]) / 2 - t0, max(ys) * 0.45, "3 of 5\ndown", ha="center", fontsize=9, color=t["ink2"])
    ax.plot(xs, ys, color=t["blue"], linewidth=2.2)
    top = max(ys) * 1.06
    for a in d["actions"]:
        if a.get("action") == "kill" and a.get("phase") is None:
            ax.plot([a["t"] - t0] * 2, [top, top * 1.04], color=t["red"] if a.get("was_leader") else t["muted"],
                    linewidth=1)
    ax.set_ylim(0, top * 1.06)
    ax.set_xlabel("seconds")
    ax.set_ylabel("committed entries")
    ax.text(0.0, 1.0, "ticks: kills (red = leader)", transform=ax.transAxes, fontsize=9, color=t["ink2"],
            va="bottom")
    save(fig, "chaos", theme)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--fonts")
    a = ap.parse_args()
    setup_fonts(a.fonts)
    s = json.loads((DS / "summary.json").read_text())
    for theme, t in THEMES.items():
        policy(t, theme, s["e1_scheduling"]["rows"])
        efficiency(t, theme, s["e3_scaling"]["scaling"])
        detection(t, theme, s["e2_faults_ttl"]["rows"])
        failover(t, theme)
        chaos(t, theme)
    print("wrote", sorted(p.name for p in OUT.glob("*.*")))


if __name__ == "__main__":
    main()
