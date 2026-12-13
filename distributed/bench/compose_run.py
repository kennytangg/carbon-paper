"""
One job on the docker-compose deployment (distributed/docker/docker-compose.yml): coordinator + N worker
containers started by `docker compose up --scale worker=N`, the full 2,052-task TRACE workload, trials in a row.

  python distributed/bench/compose_run.py --workers 16 --trials 3 --scale 0.002
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from distributed.bench.harness import (MODEL, RESULTS, ROOT, cost_model, env_info, load_tasks, run_job, save,  # noqa: E402
                                       slim, trace_spec)
from distributed.cluster.client import Client  # noqa: E402

COMPOSE = ROOT / "distributed" / "docker" / "docker-compose.yml"


class Compose:
    def __init__(self, data: Path, n: int) -> None:
        self.data, self.n = data, n
        self.client = Client("http://127.0.0.1:8700")
        self.env = {**os.environ, "DS_DATA": str(data), "DS_LEASE_TTL": "1", "DS_HEARTBEAT": "0.25",
                    "DS_USER": f"{os.getuid()}:{os.getgid()}" if hasattr(os, "getuid") else "root"}

    def dc(self, *args: str) -> None:
        subprocess.run(["docker", "compose", "-f", str(COMPOSE)] + list(args), env=self.env, check=True,
                       capture_output=True)

    def up(self) -> None:
        subprocess.run(["rm", "-rf", str(self.data)], check=False)
        self.data.mkdir(parents=True, exist_ok=True)
        self.dc("up", "-d", "--scale", f"worker={self.n}")

    def down(self) -> None:
        self.dc("down")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--workers", type=int, default=16)
    ap.add_argument("--trials", type=int, default=3)
    ap.add_argument("--scale", type=float, default=0.002)
    ap.add_argument("--policy", default="affinity")
    a = ap.parse_args()
    out = RESULTS / "compose_run.json"
    doc = {"experiment": "docker-compose deployment", "workload": "trace", "scale": a.scale, "trace_model": MODEL.name,
           "env": env_info(), "workers": a.workers, "policy": a.policy,
           "note": "coordinator and workers are containers started by docker compose; worker ids are container hostnames",
           "trials": []}
    tasks = load_tasks()
    for trial in range(a.trials):
        c = Compose(Path("/tmp/ds-compose") / f"t{trial}", a.workers)
        try:
            c.up()
            c.client.wait_ready(timeout=60)
            r = run_job(c, a.workers, tasks, a.policy, trace_spec(6000 + trial, a.scale),
                        params={"cost_model": cost_model(), "label": f"compose t{trial}"}, timeout=1800)
            state = c.client.get("/api/state")
        finally:
            c.down()
        j = slim(r["job"])
        doc["trials"].append({"trial": trial, "seed": 6000 + trial, "makespan_s": j["makespan_s"], "done": j["done"],
                              "failed": j["failed"], "lambda_busy": j["lambda_busy"], "scene_hit_rate": j["scene_hit_rate"],
                              "steal_events": j["steal_events"], "counters": j["counters"],
                              "worker_hosts": sorted(w["host"] for w in state["workers"])})
        save(out, doc)
        print(f"[compose] t{trial} makespan {j['makespan_s']}s done {j['done']} hit {j['scene_hit_rate']}", flush=True)


if __name__ == "__main__":
    main()
