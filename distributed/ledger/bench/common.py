"""Shared helpers for the ledger experiments (L1 to L5)."""

from __future__ import annotations

import asyncio
import json
import math
import os
import platform
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

REPO = Path(__file__).resolve().parents[3]
RESULTS = REPO / "data" / "estimation" / "results" / "ds" / "ledger"


def stats(values: Iterable[float]) -> Dict[str, Any]:
    v = sorted(float(x) for x in values)
    n = len(v)
    if n == 0:
        return {"n": 0}

    def pct(p: float) -> float:
        # linear interpolation between closest ranks (numpy's default)
        k = (n - 1) * p
        lo, hi = math.floor(k), math.ceil(k)
        return v[lo] + (v[hi] - v[lo]) * (k - lo)

    mean = sum(v) / n
    sd = math.sqrt(sum((x - mean) ** 2 for x in v) / (n - 1)) if n > 1 else 0.0
    return {"n": n, "mean": mean, "sd": sd, "min": v[0], "p50": pct(0.5), "p95": pct(0.95), "p99": pct(0.99), "max": v[-1]}


def host_info() -> Dict[str, Any]:
    info = {"hostname": socket.gethostname(), "platform": platform.platform(), "python": sys.version.split()[0],
            "cpus": os.cpu_count(), "machine": platform.machine()}
    try:
        info["git_commit"] = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=REPO, text=True,
                                                     stderr=subprocess.DEVNULL).strip()
    except Exception:
        info["git_commit"] = os.environ.get("LEDGER_GIT_COMMIT")
    try:
        import aiohttp
        import cryptography
        info["aiohttp"] = aiohttp.__version__
        info["cryptography"] = cryptography.__version__
    except Exception:
        pass
    if sys.platform.startswith("linux"):
        try:
            info["cpu_model"] = next(l.split(":", 1)[1].strip() for l in open("/proc/cpuinfo") if l.startswith("model name"))
            info["loadavg_at_start"] = open("/proc/loadavg").read().split()[:3]
        except Exception:
            pass
    return info


def save_json(path: Path, obj: Any) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, indent=1, default=str), encoding="utf-8")


def fresh_dir(path: Path) -> Path:
    shutil.rmtree(path, ignore_errors=True)
    path.mkdir(parents=True, exist_ok=True)
    return path


async def statuses(session, urls: Dict[str, str], timeout: float = 0.5) -> Dict[str, Optional[Dict[str, Any]]]:
    import aiohttp

    async def one(nid, url):
        try:
            async with session.get(f"{url}/status", timeout=aiohttp.ClientTimeout(total=timeout)) as r:
                return nid, await r.json()
        except Exception:
            return nid, None
    return dict(await asyncio.gather(*(one(n, u) for n, u in urls.items())))


async def wait_converged(session, urls: Dict[str, str], timeout: float = 60.0, need: Optional[List[str]] = None) -> Dict:
    """Wait until every node in `need` (default all) answers, one leader exists, and all have the
    leader's last index committed and applied."""
    need = need or list(urls)
    deadline = time.monotonic() + timeout
    last = {}
    while time.monotonic() < deadline:
        sts = await statuses(session, {n: urls[n] for n in need})
        last = sts
        if all(sts.values()):
            leaders = [s for s in sts.values() if s["role"] == "leader"]
            if len(leaders) == 1:
                li = leaders[0]["log_length"]
                if all(s["commit_index"] == li and s["last_applied"] == li and s["log_length"] == li for s in sts.values()):
                    return sts
        await asyncio.sleep(0.05)
    raise TimeoutError(f"cluster did not converge: {json.dumps(last, default=str)[:2000]}")


async def current_leader(session, urls: Dict[str, str], timeout: float = 20.0, exclude=()) -> Dict[str, Any]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        sts = {n: s for n, s in (await statuses(session, urls)).items() if s and n not in exclude}
        leaders = [s for s in sts.values() if s["role"] == "leader"]
        if leaders:
            top = max(leaders, key=lambda s: s["term"])
            if all(s["term"] <= top["term"] for s in sts.values()):
                return top
        await asyncio.sleep(0.01)
    raise TimeoutError("no leader")


async def wait_caught_up(session, urls: Dict[str, str], timeout: float = 120.0) -> Dict:
    """Under load: wait until every node answers, a leader exists, and every node has applied at least
    the commitIndex the leader had when this call started."""
    deadline = time.monotonic() + timeout
    target = None
    last = {}
    while time.monotonic() < deadline:
        sts = await statuses(session, urls)
        last = sts
        leaders = [st for st in sts.values() if st and st["role"] == "leader"]
        if leaders and target is None:
            target = max(leaders, key=lambda st: st["term"])["commit_index"]
        if target is not None and all(sts.values()) and leaders and all(st["last_applied"] >= target for st in sts.values()):
            return sts
        await asyncio.sleep(0.05)
    raise TimeoutError(f"cluster did not catch up: {json.dumps(last, default=str)[:2000]}")


class CpuSampler:
    """Linux only (no-op elsewhere): once a second, CPU used by this experiment's processes (command line
    contains 'distributed.ledger') and by everything else on the host, in cores. Lets each trial state
    how busy the shared machine was with other work while it ran. Approximate: ticks of a process that
    exits between two samples are lost."""

    def __init__(self, period: float = 1.0) -> None:
        import threading
        self.period = period
        self.samples: List[Dict[str, float]] = []
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self.enabled = sys.platform.startswith("linux")

    @staticmethod
    def _procs() -> Dict[int, tuple]:
        out = {}
        for d in os.listdir("/proc"):
            if not d.isdigit():
                continue
            try:
                with open(f"/proc/{d}/stat", "rb") as f:
                    parts = f.read().rsplit(b")", 1)[1].split()
                ticks = int(parts[11]) + int(parts[12])
                with open(f"/proc/{d}/cmdline", "rb") as f:
                    cmd = f.read()
                # this experiment: replicas, clients, drivers, and docker's port proxies for ports 74xx
                mine = b"distributed.ledger" in cmd or (b"docker-proxy" in cmd and b"-host-port\x0074" in cmd)
                out[int(d)] = (ticks, mine)
            except (OSError, IndexError, ValueError):
                continue
        return out

    def _run(self) -> None:
        hz = os.sysconf("SC_CLK_TCK")
        prev, t_prev = self._procs(), time.monotonic()
        while not self._stop.wait(self.period):
            cur, t = self._procs(), time.monotonic()
            dt = t - t_prev
            mine = other = 0.0
            for pid, (ticks, is_mine) in cur.items():
                # a process born during the interval spent all its ticks inside it
                d = ticks - prev[pid][0] if pid in prev else ticks
                if is_mine:
                    mine += d
                else:
                    other += d
            self.samples.append({"t": time.time(), "ledger_cores": mine / hz / dt, "other_cores": other / hz / dt,
                                 "loadavg1": float(open("/proc/loadavg").read().split()[0])})
            prev, t_prev = cur, t

    def start(self) -> "CpuSampler":
        if self.enabled:
            self._thread.start()
        return self

    def stop(self) -> Dict[str, Any]:
        if not self.enabled:
            return {"enabled": False}
        self._stop.set()
        self._thread.join(timeout=5)
        oth = [s["other_cores"] for s in self.samples]
        led = [s["ledger_cores"] for s in self.samples]
        return {"enabled": True, "period_s": self.period, "n": len(self.samples),
                "other_cores_mean": (sum(oth) / len(oth)) if oth else None, "other_cores_max": max(oth) if oth else None,
                "ledger_cores_mean": (sum(led) / len(led)) if led else None, "samples": self.samples}
