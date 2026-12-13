"""
Launcher CLI.

  python -m distributed.cluster coordinator --host 0.0.0.0 --port 8700 --data-dir runs/coord [--token T]
  python -m distributed.cluster worker --coordinator http://HOST:8700 [--id w01] [--capacity 1] [--token T]
  python -m distributed.cluster local --workers 4 [--port 8700]          coordinator + N worker processes here
  python -m distributed.cluster submit --coordinator URL --policy affinity --workload trace --scale 0.01 [--wait]
  python -m distributed.cluster status --coordinator URL
  python -m distributed.cluster make-tasks --out distributed/bench/tasks_win90.json   (needs pandas)

The token can also come from the DS_TOKEN environment variable.
"""

from __future__ import annotations

import argparse
import json
import os
import random
import signal
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_TASKS = ROOT / "distributed" / "bench" / "tasks_win90.json"
DEFAULT_MODEL = ROOT / "data" / "estimation" / "results" / "ds" / "trace_model.json"


def _token(a) -> str | None:
    return a.token or os.environ.get("DS_TOKEN") or None


def cmd_coordinator(a) -> None:
    from .coordinator import serve
    serve(a.host, a.port, Path(a.data_dir), lease_ttl=a.lease_ttl, heartbeat_s=a.heartbeat, sweep_s=a.sweep,
          dead_after=a.dead_after, fsync=a.fsync, token=_token(a), max_attempts=a.max_attempts)


def cmd_worker(a) -> None:
    from .worker import run_worker
    run_worker(url=a.coordinator, worker_id=a.id, capacity=a.capacity, token=_token(a), scene_cache=a.scene_cache,
               local_retries=a.retries, verbose=a.verbose)


def load_tasks(path: Path, limit: int = 0, seed: int = 7) -> list:
    tasks = json.loads(Path(path).read_text())
    if limit and limit < len(tasks):
        # sample whole plots so a plot's sensors stay together, then cut to the limit
        plots = sorted({t["plot_id"] for t in tasks})
        random.Random(seed).shuffle(plots)
        out = []
        by_plot = {}
        for t in tasks:
            by_plot.setdefault(t["plot_id"], []).append(t)
        for p in plots:
            if len(out) >= limit:
                break
            out.extend(by_plot[p])
        tasks = out
    return tasks


def workload_spec(a) -> dict:
    if a.workload == "real":
        return {"kind": "real"}
    model = json.loads(Path(a.trace_model).read_text())
    return {"kind": "trace", "seed": a.seed, "scale": a.scale, "model": model["model"], "fail_rate": a.fail_rate}


def cmd_submit(a) -> None:
    from .client import Client
    c = Client(a.coordinator, _token(a))
    tasks = load_tasks(Path(a.tasks), a.limit, a.sample_seed)
    params = {"steal": a.steal}
    if a.cost_model and Path(a.trace_model).exists():
        params["cost_model"] = json.loads(Path(a.trace_model).read_text()).get("cost_model", {})
    r = c.submit(tasks, a.policy, workload_spec(a), **params)
    print(json.dumps(r))
    if a.wait:
        j = c.wait_job(r["job_id"])
        print(json.dumps({k: j[k] for k in ("makespan_s", "throughput_tasks_per_s", "lambda_busy", "scene_hit_rate",
                                            "steal_events", "done", "failed", "counters")}, indent=1))


def cmd_status(a) -> None:
    from .client import Client
    st = Client(a.coordinator, _token(a)).get("/api/state")
    print(json.dumps({"workers": [(w["id"], w["alive"], w["last_heartbeat_age_s"]) for w in st["workers"]],
                      "jobs": [{k: j[k] for k in ("id", "policy", "state", "n_tasks", "done", "failed", "elapsed_s")}
                               for j in st["jobs"]]}, indent=1))


def cmd_local(a) -> None:
    py = sys.executable
    data = Path(a.data_dir)
    data.mkdir(parents=True, exist_ok=True)
    env = {**os.environ, "PYTHONPATH": str(ROOT)}
    tok = ["--token", _token(a)] if _token(a) else []
    procs = [subprocess.Popen([py, "-m", "distributed.cluster", "coordinator", "--host", a.host, "--port", str(a.port),
                               "--data-dir", str(data)] + tok, env=env, cwd=str(ROOT))]
    url = f"http://{'127.0.0.1' if a.host in ('0.0.0.0', '') else a.host}:{a.port}"
    for i in range(a.workers):
        procs.append(subprocess.Popen([py, "-m", "distributed.cluster", "worker", "--coordinator", url,
                                       "--id", f"w{i:02d}", "--capacity", str(a.capacity)] + tok, env=env, cwd=str(ROOT)))
    print(f"coordinator {url} pid {procs[0].pid}; {a.workers} workers; Ctrl-C stops all", flush=True)
    try:
        while all(p.poll() is None for p in procs[:1]):
            time.sleep(0.5)
    except KeyboardInterrupt:
        pass
    finally:
        for p in procs:
            if p.poll() is None:
                p.terminate()


def cmd_make_tasks(a) -> None:
    sys.path.insert(0, str(ROOT))
    import pandas as pd
    from estimation.extract_left import build_tasks
    m = pd.read_parquet(ROOT / "data" / "estimation" / "plot_manifest.parquet")
    tasks = build_tasks(m, a.window)
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    body = "[\n" + ",\n".join(json.dumps(t, default=str) for t in tasks) + "\n]\n"
    Path(a.out).write_text(body, encoding="utf-8", newline="\n")
    print(f"{len(tasks)} tasks -> {a.out}")


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(prog="python -m distributed.cluster")
    sub = ap.add_subparsers(dest="cmd", required=True)

    c = sub.add_parser("coordinator")
    c.add_argument("--host", default="127.0.0.1")
    c.add_argument("--port", type=int, default=8700)
    c.add_argument("--data-dir", default="runs/coordinator")
    c.add_argument("--lease-ttl", type=float, default=3.0)
    c.add_argument("--heartbeat", type=float, default=1.0)
    c.add_argument("--sweep", type=float, default=0.1)
    c.add_argument("--dead-after", type=float, default=None)
    c.add_argument("--fsync", choices=["always", "batch", "none"], default="batch")
    c.add_argument("--max-attempts", type=int, default=3)
    c.add_argument("--token", default=None)
    c.set_defaults(fn=cmd_coordinator)

    w = sub.add_parser("worker")
    w.add_argument("--coordinator", default="http://127.0.0.1:8700")
    w.add_argument("--id", default=None)
    w.add_argument("--capacity", type=int, default=1)
    w.add_argument("--scene-cache", type=int, default=32)
    w.add_argument("--retries", type=int, default=2)
    w.add_argument("--token", default=None)
    w.add_argument("-v", "--verbose", action="store_true")
    w.set_defaults(fn=cmd_worker)

    lo = sub.add_parser("local")
    lo.add_argument("--workers", type=int, default=4)
    lo.add_argument("--capacity", type=int, default=1)
    lo.add_argument("--host", default="127.0.0.1")
    lo.add_argument("--port", type=int, default=8700)
    lo.add_argument("--data-dir", default="runs/local")
    lo.add_argument("--token", default=None)
    lo.set_defaults(fn=cmd_local)

    s = sub.add_parser("submit")
    s.add_argument("--coordinator", default="http://127.0.0.1:8700")
    s.add_argument("--tasks", default=str(DEFAULT_TASKS))
    s.add_argument("--limit", type=int, default=0, help="take whole plots until this many tasks")
    s.add_argument("--sample-seed", type=int, default=7)
    s.add_argument("--policy", default="affinity", choices=["tile", "ring", "lpt", "queue", "affinity"])
    s.add_argument("--steal", default="half", choices=["half", "bucket"])
    s.add_argument("--workload", default="trace", choices=["trace", "real"])
    s.add_argument("--trace-model", default=str(DEFAULT_MODEL))
    s.add_argument("--scale", type=float, default=0.01)
    s.add_argument("--seed", type=int, default=1)
    s.add_argument("--fail-rate", type=float, default=0.0)
    s.add_argument("--cost-model", action="store_true", help="give lpt/affinity the per-sensor mean cost")
    s.add_argument("--token", default=None)
    s.add_argument("--wait", action="store_true")
    s.set_defaults(fn=cmd_submit)

    st = sub.add_parser("status")
    st.add_argument("--coordinator", default="http://127.0.0.1:8700")
    st.add_argument("--token", default=None)
    st.set_defaults(fn=cmd_status)

    mt = sub.add_parser("make-tasks")
    mt.add_argument("--window", type=int, default=90)
    mt.add_argument("--out", default=str(DEFAULT_TASKS))
    mt.set_defaults(fn=cmd_make_tasks)

    a = ap.parse_args(argv)
    a.fn(a)


if __name__ == "__main__":
    main()
