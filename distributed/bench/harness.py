"""
Experiment harness: start a coordinator and N workers as separate OS processes (or as Docker containers),
submit one job, optionally kill things at chosen progress points, and return the coordinator's measurements.

Kills are real: SIGKILL on POSIX (Popen.kill), TerminateProcess on Windows, or `docker kill` (SIGKILL by
default) for containers. The harness reports each kill time to the coordinator's admin endpoint for
measurement only; the coordinator still has to detect the failure through missed heartbeats.
"""

from __future__ import annotations

import json
import os
import random
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from distributed.cluster.client import Client  # noqa: E402

RESULTS = ROOT / "data" / "estimation" / "results" / "ds"
TASKS = ROOT / "distributed" / "bench" / "tasks_win90.json"
MODEL = Path(os.environ.get("DS_TRACE_MODEL", RESULTS / "trace_model.json"))


def free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def load_tasks(limit: int = 0, seed: int = 7) -> List[Dict[str, Any]]:
    from distributed.cluster.__main__ import load_tasks as lt
    return lt(TASKS, limit, seed)


def trace_spec(seed: int, scale: float, model_path: Path = MODEL, fail_rate: float = 0.0) -> Dict[str, Any]:
    m = json.loads(Path(model_path).read_text())
    return {"kind": "trace", "seed": seed, "scale": scale, "model": m["model"], "fail_rate": fail_rate}


def cost_model(model_path: Path = MODEL) -> Dict[str, float]:
    return json.loads(Path(model_path).read_text()).get("cost_model", {})


class ProcCluster:
    """Coordinator and workers as local OS processes."""

    def __init__(self, data_dir: Path, port: Optional[int] = None, host: str = "127.0.0.1",
                 coord_args: Optional[List[str]] = None, worker_args: Optional[List[str]] = None,
                 python: str = sys.executable, token: Optional[str] = None, advertise: Optional[str] = None) -> None:
        self.data_dir = Path(data_dir)
        shutil.rmtree(self.data_dir, ignore_errors=True)
        (self.data_dir / "logs").mkdir(parents=True, exist_ok=True)
        self.host = host
        self.port = port or free_port()
        self.url = f"http://{advertise or ('127.0.0.1' if host in ('0.0.0.0', '') else host)}:{self.port}"
        self.coord_args = coord_args or []
        self.worker_args = worker_args or []
        self.python = python
        self.token = token
        self.client = Client(self.url, token)
        self.coord: Optional[subprocess.Popen] = None
        self.workers: Dict[str, subprocess.Popen] = {}
        self.env = {**os.environ, "PYTHONPATH": str(ROOT), "PYTHONUNBUFFERED": "1"}
        self._n_coord = 0
        self._logs: List[Any] = []

    def _tok(self) -> List[str]:
        return ["--token", self.token] if self.token else []

    def start_coordinator(self) -> float:
        self._n_coord += 1
        log = open(self.data_dir / "logs" / f"coordinator.{self._n_coord}.log", "w")
        self._logs.append(log)
        self.coord = subprocess.Popen(
            [self.python, "-m", "distributed.cluster", "coordinator", "--host", self.host, "--port", str(self.port),
             "--data-dir", str(self.data_dir / "coord")] + self.coord_args + self._tok(),
            env=self.env, cwd=str(ROOT), stdout=log, stderr=subprocess.STDOUT)
        return time.time()

    def start_workers(self, n: int, prefix: str = "w", start_index: int = 0, url: Optional[str] = None) -> List[str]:
        ids = []
        for i in range(start_index, start_index + n):
            wid = f"{prefix}{i:02d}"
            log = open(self.data_dir / "logs" / f"{wid}.log", "w")
            self._logs.append(log)
            self.workers[wid] = subprocess.Popen(
                [self.python, "-m", "distributed.cluster", "worker", "--coordinator", url or self.url, "--id", wid]
                + self.worker_args + self._tok(), env=self.env, cwd=str(ROOT), stdout=log, stderr=subprocess.STDOUT)
            ids.append(wid)
        return ids

    def kill_worker(self, wid: str) -> float:
        t = time.time()
        self.workers[wid].kill()  # SIGKILL on POSIX, TerminateProcess on Windows
        self.workers[wid].wait()
        return t

    def kill_coordinator(self) -> float:
        t = time.time()
        self.coord.kill()
        self.coord.wait()
        return t

    def stop(self) -> None:
        for p in list(self.workers.values()) + ([self.coord] if self.coord else []):
            if p.poll() is None:
                p.kill()
        for p in list(self.workers.values()) + ([self.coord] if self.coord else []):
            try:
                p.wait(timeout=10)
            except Exception:
                pass
        for f in self._logs:
            f.close()


class DockerCluster:
    """Coordinator and workers as Docker containers from distributed/docker (image ds-cluster)."""

    def __init__(self, data_dir: Path, port: int = 8700, image: str = "ds-cluster", network: str = "ds-net",
                 coord_args: Optional[List[str]] = None, worker_args: Optional[List[str]] = None, tag: str = "ds") -> None:
        self.data_dir = Path(data_dir)
        shutil.rmtree(self.data_dir, ignore_errors=True)
        (self.data_dir / "logs").mkdir(parents=True, exist_ok=True)
        self.port, self.image, self.network, self.tag = port, image, network, tag
        self.coord_args = coord_args or []
        self.worker_args = worker_args or []
        self.url = f"http://127.0.0.1:{port}"
        self.client = Client(self.url)
        self.workers: Dict[str, str] = {}
        subprocess.run(["docker", "network", "create", network], capture_output=True)

    def _rm(self, name: str) -> None:
        subprocess.run(["docker", "rm", "-f", name], capture_output=True)

    def start_coordinator(self) -> float:
        name = f"{self.tag}-coordinator"
        self._rm(name)
        user = [f"--user={os.getuid()}:{os.getgid()}"] if hasattr(os, "getuid") else []  # files stay removable
        subprocess.run(["docker", "run", "-d", "--name", name, "--network", self.network, "-p", f"127.0.0.1:{self.port}:8700",
                        "-v", f"{self.data_dir.resolve()}:/data"] + user + [self.image, "coordinator", "--host", "0.0.0.0", "--port", "8700",
                        "--data-dir", "/data/coord"] + self.coord_args, check=True, capture_output=True)
        return time.time()

    def restart_coordinator(self) -> float:
        name = f"{self.tag}-coordinator"
        subprocess.run(["docker", "start", name], check=True, capture_output=True)
        return time.time()

    def start_workers(self, n: int, prefix: str = "w", start_index: int = 0) -> List[str]:
        ids = []
        for i in range(start_index, start_index + n):
            wid = f"{prefix}{i:02d}"
            name = f"{self.tag}-{wid}"
            self._rm(name)
            subprocess.run(["docker", "run", "-d", "--name", name, "--network", self.network, self.image, "worker",
                            "--coordinator", f"http://{self.tag}-coordinator:8700", "--id", wid] + self.worker_args,
                           check=True, capture_output=True)
            self.workers[wid] = name
            ids.append(wid)
        return ids

    def kill_worker(self, wid: str) -> float:
        t = time.time()
        subprocess.run(["docker", "kill", self.workers[wid]], check=True, capture_output=True)
        return t

    def kill_coordinator(self) -> float:
        t = time.time()
        subprocess.run(["docker", "kill", f"{self.tag}-coordinator"], check=True, capture_output=True)
        return t

    def stop(self) -> None:
        names = list(self.workers.values()) + [f"{self.tag}-coordinator"]
        subprocess.run(["docker", "rm", "-f"] + names, capture_output=True)


def run_job(cluster, n_workers: int, tasks: List[Dict[str, Any]], policy: str, workload: Dict[str, Any],
            params: Optional[Dict[str, Any]] = None, kills: Optional[List[Dict[str, Any]]] = None,
            timeout: float = 7200.0, restart_delay_s: float = 0.0, collect_executions: bool = False,
            worker_timeout: float = 120.0) -> Dict[str, Any]:
    """Submit one job on a running cluster and wait for it. kills: [{"target": wid|"coordinator", "at": fraction}]."""
    c = cluster.client
    c.wait_workers(n_workers, timeout=worker_timeout)
    sub = c.submit(tasks, policy, workload, **(params or {}))
    jid = sub["job_id"]
    plan = sorted(kills or [], key=lambda k: k["at"])
    done_kills: List[Dict[str, Any]] = []
    t_end = time.time() + timeout
    while time.time() < t_end:
        try:
            j = c.get(f"/api/jobs/{jid}?detail=0")
        except Exception:
            time.sleep(0.05)
            continue
        if plan and j["progress"] >= plan[0]["at"]:
            k = plan.pop(0)
            if k["target"] == "coordinator":
                t_kill = cluster.kill_coordinator()
                if restart_delay_s:
                    time.sleep(restart_delay_s)
                t_spawn = cluster.restart_coordinator() if hasattr(cluster, "restart_coordinator") else cluster.start_coordinator()
                t_ready = c.wait_ready(timeout=120)
                rec = {"target": "coordinator", "t_kill": t_kill, "t_spawn": t_spawn, "t_ready_harness": t_ready,
                       "at": k["at"], "progress_at_kill": j["progress"]}
            else:
                t_kill = cluster.kill_worker(k["target"])
                rec = {"target": k["target"], "t_kill": t_kill, "at": k["at"], "progress_at_kill": j["progress"]}
            rec["method"] = k.get("method", "SIGKILL")
            c.post("/api/admin/kills", {"job_id": jid, **rec})
            done_kills.append(rec)
            continue
        if j["state"] == "finished":
            break
        time.sleep(0.05)
    else:
        raise TimeoutError(f"job {jid} did not finish")
    out = c.get(f"/api/jobs/{jid}")
    dg = c.get(f"/api/jobs/{jid}/digests")
    try:
        coord_state = c.get("/api/state")["coordinator"]
    except Exception:
        coord_state = {}
    res = {"job": out, "digests": dg["digests"], "failed_keys": dg["failed"], "kills_harness": done_kills,
           "submitted": sub, "coordinator": {"wal": coord_state.get("wal"), "boot": coord_state.get("boot")}}
    if collect_executions:
        res["executions"] = c.get(f"/api/jobs/{jid}/executions")
    return res


def compare_digests(d: Dict[str, str], ref: Dict[str, str]) -> Dict[str, Any]:
    common = d.keys() & ref.keys()
    mism = sum(d[k] != ref[k] for k in common)
    return {"n_common": len(common), "n_mismatch": mism, "only_here": len(d.keys() - ref.keys()),
            "only_in_ref": len(ref.keys() - d.keys()), "identical": mism == 0 and d.keys() == ref.keys()}


def save(path: Path, obj: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, indent=1, default=str), encoding="utf-8", newline="\n")
    os.replace(tmp, path)


def slim(job: Dict[str, Any]) -> Dict[str, Any]:
    """Per-trial record without the per-lease relet list (kept only as counts)."""
    j = dict(job)
    rel = j.pop("relet", [])
    j["relet_count"] = len(rel)
    return j


def env_info() -> Dict[str, Any]:
    import platform
    return {"host": socket.gethostname(), "platform": platform.platform(), "python": sys.version.split()[0],
            "cpus": os.cpu_count(), "time": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            "code_rev": os.environ.get("DS_CODE_REV")}
