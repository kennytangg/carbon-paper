"""Log the machine's load average and CPU utilisation every N seconds while experiments run (Linux only).

  python distributed/bench/loadmon.py --out data/estimation/results/ds/pc_load.jsonl --every 30
"""

from __future__ import annotations

import argparse
import json
import os
import time


def cpu_times():
    with open("/proc/stat") as f:
        v = [int(x) for x in f.readline().split()[1:]]
    idle = v[3] + v[4]
    return sum(v), idle


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--every", type=float, default=30.0)
    a = ap.parse_args()
    tot0, idle0 = cpu_times()
    while True:
        time.sleep(a.every)
        tot, idle = cpu_times()
        util = 1 - (idle - idle0) / max(1, tot - tot0)
        tot0, idle0 = tot, idle
        rec = {"t": time.time(), "loadavg": os.getloadavg(), "cpu_util": round(util, 4), "cpus": os.cpu_count()}
        with open(a.out, "a") as f:
            f.write(json.dumps(rec) + "\n")


if __name__ == "__main__":
    main()
