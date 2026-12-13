"""
Cross-platform host CPU sampler (psutil): once a second, cores used by this experiment's processes
(command line contains 'distributed.ledger') and by everything else. Used on the laptop during L5,
where the /proc sampler in common.py is not available.

  python -m distributed.ledger.bench.hostcpu --out laptop_cpu.json --seconds 900
"""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path


def main() -> None:
    import psutil
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--seconds", type=float, required=True)
    ap.add_argument("--period", type=float, default=1.0)
    args = ap.parse_args()

    procs = {}

    def snapshot():
        out = {}
        for pid in psutil.pids():
            if pid == 0:                      # Windows "System Idle Process"
                continue
            try:
                if pid not in procs:
                    pr = psutil.Process(pid)
                    procs[pid] = (pr, "distributed.ledger" in " ".join(pr.cmdline() or []))
                pr, mine = procs[pid]
                ct = pr.cpu_times()
                out[pid] = (ct.user + ct.system, mine)
            except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess, OSError):
                continue
        return out

    def busy():
        c = psutil.cpu_times()
        return c.user + c.system + getattr(c, "interrupt", 0.0) + getattr(c, "dpc", 0.0)

    samples = []
    prev, b_prev, t_prev = snapshot(), busy(), time.monotonic()
    t_end = t_prev + args.seconds
    while time.monotonic() < t_end:
        time.sleep(args.period)
        cur, b, t = snapshot(), busy(), time.monotonic()
        dt = t - t_prev
        mine = sum(cpu - prev[pid][0] for pid, (cpu, m) in cur.items() if m and pid in prev)
        samples.append({"t": time.time(), "ledger_cores": mine / dt, "host_busy_cores": (b - b_prev) / dt,
                        "other_cores": max(0.0, (b - b_prev) / dt - mine / dt)})
        prev, b_prev, t_prev = cur, b, t
        Path(args.out).write_text(json.dumps({"cpus": psutil.cpu_count(), "samples": samples}), encoding="utf-8")


if __name__ == "__main__":
    main()
