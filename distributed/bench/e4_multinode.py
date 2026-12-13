"""
E4 genuinely multi-node run: the coordinator runs on the home PC bound to its Tailscale IP (token required),
workers run on the PC and on this laptop and reach it over Tailscale. Run from the laptop:

  python distributed/bench/e4_multinode.py --pc-ip 100.65.63.83 --pc-workers 4 --laptop-workers 4 --trials 5
  python distributed/bench/e4_multinode.py --workload real --limit 100 --pc-workers 4 --laptop-workers 2 --trials 1

Assumes `ssh pc` works and the repository code is at ~/ds/carbon-paper with a venv at ~/ds/venv on the PC.
"""

from __future__ import annotations

import argparse
import json
import secrets
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Dict, List

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from distributed.bench.experiments import TRACE_COORD  # noqa: E402
from distributed.bench.harness import (MODEL, RESULTS, ROOT, cost_model, env_info, load_tasks, run_job,  # noqa: E402
                                       save, trace_spec)
from distributed.cluster.client import Client  # noqa: E402

PC_DIR = "~/ds/carbon-paper"
PC_PY = "/home/etzalon/ds/venv/bin/python"


def ssh(cmd: str, timeout: float = 60) -> str:
    r = subprocess.run(["ssh", "pc", cmd], capture_output=True, text=True, timeout=timeout)
    return r.stdout + r.stderr


class MultiNode:
    def __init__(self, pc_ip: str, port: int, token: str, coord_args: List[str]) -> None:
        self.pc_ip, self.port, self.token = pc_ip, port, token
        self.url = f"http://{pc_ip}:{port}"
        self.client = Client(self.url, token)
        self.coord_args = coord_args
        self.local: Dict[str, subprocess.Popen] = {}
        self.remote: List[str] = []
        self.run_dir = f"/tmp/ds-e4-{port}"

    def start_coordinator(self) -> None:
        args = " ".join(self.coord_args)
        ssh(f"rm -rf {self.run_dir} && mkdir -p {self.run_dir} && cd {PC_DIR} && "
            f"(nohup {PC_PY} -m distributed.cluster coordinator --host {self.pc_ip} --port {self.port} "
            f"--data-dir {self.run_dir}/coord --token {self.token} {args} > {self.run_dir}/coordinator.log 2>&1 < /dev/null &)")

    def start_pc_workers(self, n: int) -> None:
        cmds = []
        for i in range(n):
            wid = f"pc{i:02d}"
            cmds.append(f"(nohup {PC_PY} -m distributed.cluster worker --coordinator {self.url} --id {wid} "
                        f"--token {self.token} > {self.run_dir}/{wid}.log 2>&1 < /dev/null &)")
            self.remote.append(wid)
        ssh(f"cd {PC_DIR} && " + " && ".join(cmds))

    def start_laptop_workers(self, n: int, log_dir: Path) -> None:
        import os
        env = {**os.environ, "PYTHONPATH": str(ROOT), "PYTHONUNBUFFERED": "1"}
        log_dir.mkdir(parents=True, exist_ok=True)
        for i in range(n):
            wid = f"lap{i:02d}"
            self.local[wid] = subprocess.Popen(
                [sys.executable, "-m", "distributed.cluster", "worker", "--coordinator", self.url, "--id", wid,
                 "--token", self.token], env=env, cwd=str(ROOT), stdout=open(log_dir / f"{wid}.log", "w"),
                stderr=subprocess.STDOUT)

    def stop(self) -> None:
        for p in self.local.values():
            if p.poll() is None:
                p.kill()
        ip_re = self.pc_ip.replace(".", "[.]")
        # bracketed first character so the pattern never matches the ssh shell running pkill
        ssh(f"pkill -9 -f '[-]-coordinator http://{ip_re}:{self.port}'; pkill -9 -f '[-]-port {self.port} --data-dir {self.run_dir}'")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--pc-ip", default="100.65.63.83")
    ap.add_argument("--port", type=int, default=8711)
    ap.add_argument("--pc-workers", type=int, default=4)
    ap.add_argument("--laptop-workers", type=int, default=4)
    ap.add_argument("--trials", type=int, default=5)
    ap.add_argument("--policies", default="affinity,queue")
    ap.add_argument("--workload", choices=["trace", "real"], default="trace")
    ap.add_argument("--scale", type=float, default=0.002)
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--out", default=None)
    a = ap.parse_args()
    real = a.workload == "real"
    out = Path(a.out or RESULTS / f"e4_multinode_{a.workload}.json")
    doc = json.loads(out.read_text()) if out.exists() else {
        "experiment": f"e4_multinode_{a.workload}", "workload": a.workload, "scale": None if real else a.scale,
        "trace_model": None if real else MODEL.name, "multi_node": True,
        "nodes": {"coordinator": f"home PC over Tailscale {a.pc_ip}:{a.port}",
                  "pc_workers": a.pc_workers, "laptop_workers": a.laptop_workers},
        "env_laptop": env_info(), "trials": []}
    tasks = load_tasks(a.limit, 29) if a.limit else load_tasks()
    cm = cost_model() if MODEL.exists() else {}
    coord_args = ["--lease-ttl", "20", "--heartbeat", "2", "--max-attempts", "2"] if real else TRACE_COORD
    n = a.pc_workers + a.laptop_workers
    for trial in range(a.trials):
        seed = 4000 + trial
        for policy in a.policies.split(","):
            token = secrets.token_hex(16)
            mn = MultiNode(a.pc_ip, a.port, token, coord_args)
            t0 = time.time()
            try:
                mn.start_coordinator()
                mn.client.wait_ready(timeout=60)
                # unauthenticated requests must be refused
                try:
                    Client(mn.url).get("/api/state")
                    auth_enforced = False
                except RuntimeError as e:
                    auth_enforced = "401" in str(e)
                mn.start_pc_workers(a.pc_workers)
                mn.start_laptop_workers(a.laptop_workers, Path("C:/") / "Temp" / "ds-e4" if sys.platform == "win32" else Path("/tmp/ds-e4"))
                wl = {"kind": "real"} if real else trace_spec(seed, a.scale)
                r = run_job(mn, n, tasks, policy, wl, params={"cost_model": cm, "label": f"e4 t{trial} {policy}"},
                            timeout=4 * 3600 if real else 1800, collect_executions=real)
                state = mn.client.get("/api/state")
            finally:
                mn.stop()
            j = r["job"]
            hosts = {w["id"]: w["host"] for w in state["workers"]}
            by_node: Dict[str, Dict[str, Any]] = {}
            for wid, s in j["per_worker"].items():
                node = "pc" if wid.startswith("pc") else "laptop"
                b = by_node.setdefault(node, {"workers": 0, "done": 0, "busy_s": 0.0, "hosts": set()})
                b["workers"] += 1
                b["done"] += s["done"]
                b["busy_s"] += s["busy_s"]
                b["hosts"].add(hosts.get(wid, "?"))
            for b in by_node.values():
                b["hosts"] = sorted(b["hosts"])
                b["busy_s"] = round(b["busy_s"], 3)
            rec = {"trial": trial, "seed": seed, "policy": policy, "n_tasks": len(tasks), "auth_enforced": auth_enforced,
                   "makespan_s": j["makespan_s"], "throughput_tasks_per_s": j["throughput_tasks_per_s"],
                   "lambda_busy": j["lambda_busy"], "scene_hit_rate": j["scene_hit_rate"], "steal_events": j["steal_events"],
                   "done": j["done"], "failed": j["failed"], "by_node": by_node, "per_worker": j["per_worker"],
                   "worker_hosts": hosts, "counters": j["counters"], "wall_s": round(time.time() - t0, 2)}
            if real:
                rec["executions"] = [{k: e.get(k) for k in ("key", "worker", "sensor", "tile", "exec_s", "hit", "status",
                                                            "attempts", "error")} for e in r["executions"]]
            doc["trials"].append(rec)
            save(out, doc)
            print(f"[e4] t{trial} {policy} makespan {rec['makespan_s']}s done {rec['done']} failed {rec['failed']} "
                  f"by node { {k: (v['done'], v['hosts']) for k, v in by_node.items()} } auth {auth_enforced}", flush=True)


if __name__ == "__main__":
    main()
