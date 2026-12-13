"""
Worker process: registers, heartbeats on its own coroutine, runs `capacity` slots that each pull a lease,
execute it, and upload the result to the coordinator's content-addressed store over HTTP.

* Heartbeats list every lease the worker holds (pulled, executing, or waiting to upload); the coordinator renews
  exactly those. If the coordinator is unreachable (killed, restarting) the worker keeps executing and keeps its
  finished results in memory, retrying the upload with capped backoff until the coordinator is back.
* An upload carries the canonical result bytes and their SHA-256; the coordinator re-hashes before writing.
* A scene cache (LRU over tile|sensor keys) records locality. For the trace workload a miss means the cold
  duration distribution is used; for the real workload it only labels the measurement.
* Transient errors are retried locally (backoff with jitter, as in estimation.runner); a task that still fails is
  reported, and the coordinator decides whether another attempt is made.
"""

from __future__ import annotations

import asyncio
import os
import random
import socket
import sys
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Dict, List, Optional, Tuple

import aiohttp

from . import workloads
from .common import canonical, digest_of, scene_of


class CoordinatorGone(Exception):
    pass


class Worker:
    def __init__(self, url: str, worker_id: Optional[str] = None, capacity: int = 1, token: Optional[str] = None,
                 scene_cache: int = 32, local_retries: int = 2, upload_deadline_s: float = 900.0,
                 lease_wait_s: float = 2.0, verbose: bool = False) -> None:
        self.url = url.rstrip("/")
        self.host = socket.gethostname()
        self.id = worker_id or f"{self.host}-{os.getpid()}"
        self.capacity = max(1, capacity)
        self.token = token
        self.cache = workloads.SceneCache(scene_cache)
        self.local_retries = local_retries
        self.upload_deadline_s = upload_deadline_s
        self.lease_wait_s = lease_wait_s
        self.verbose = verbose
        self.incarnation = uuid.uuid4().hex
        self.heartbeat_s = 1.0
        self.held: Dict[Tuple[str, str], Dict[str, Any]] = {}
        self.running: Dict[Tuple[str, str], float] = {}
        self.workloads: Dict[str, Any] = {}
        self.pool = ThreadPoolExecutor(max_workers=self.capacity)
        self.stop = asyncio.Event()
        self.rng = random.Random(self.incarnation)
        self.n_done = 0
        self._registering: Optional[asyncio.Task] = None

    def log(self, *a: Any) -> None:
        if self.verbose:
            print(f"[{self.id} {time.strftime('%H:%M:%S')}]", *a, file=sys.stderr, flush=True)

    # ------------------------------------------------------------------ http
    async def _call(self, method: str, path: str, body: Optional[Dict[str, Any]] = None) -> Tuple[int, Any]:
        try:
            async with self.session.request(method, self.url + path, json=body) as r:
                data = await r.json(content_type=None)
                return r.status, data
        except (aiohttp.ClientError, asyncio.TimeoutError, ConnectionError, OSError) as e:
            raise CoordinatorGone(str(e)) from e

    async def _backoff(self, attempt: int, cap: float = 2.0) -> None:
        await asyncio.sleep(min(cap, 0.1 * 2 ** attempt) * (0.5 + self.rng.random()))

    async def register(self) -> None:
        a = 0
        while not self.stop.is_set():
            try:
                st, d = await self._call("POST", "/api/workers/register", {
                    "worker_id": self.id, "host": self.host, "capacity": self.capacity, "pid": os.getpid(),
                    "incarnation": self.incarnation})
                if st == 200:
                    self.heartbeat_s = float(d.get("heartbeat_s", 1.0))
                    self.log("registered", d)
                    return
            except CoordinatorGone:
                pass
            await self._backoff(a)
            a += 1

    async def ensure_registered(self) -> None:
        if self._registering is None or self._registering.done():
            self._registering = asyncio.get_running_loop().create_task(self.register())
        await self._registering

    # ------------------------------------------------------------------ loops
    async def heartbeat_loop(self) -> None:
        while not self.stop.is_set():
            await asyncio.sleep(self.heartbeat_s)
            try:
                st, d = await self._call("POST", f"/api/workers/{self.id}/heartbeat", {
                    "incarnation": self.incarnation, "held": [list(k) for k in self.held],
                    "running": [list(k) for k in self.running], "done": self.n_done})
            except CoordinatorGone:
                continue
            if st in (404, 409):
                await self.ensure_registered()
            elif st == 200 and d.get("shutdown"):
                self.stop.set()

    async def pull(self) -> Optional[Dict[str, Any]]:
        a = 0
        while not self.stop.is_set():
            try:
                st, d = await self._call("POST", "/api/lease", {"worker_id": self.id, "max": 1, "wait_s": self.lease_wait_s})
            except CoordinatorGone:
                await self._backoff(a)
                a += 1
                continue
            if st == 409:
                await self.ensure_registered()
                continue
            if d.get("shutdown"):
                self.stop.set()
            leases = d.get("leases") or []
            if leases:
                return leases[0]
            if st != 200:
                await self._backoff(a)
                a += 1
        return None

    async def workload_for(self, job_id: str):
        wl = self.workloads.get(job_id)
        a = 0
        while wl is None:
            try:
                st, spec = await self._call("GET", f"/api/jobs/{job_id}/workload")
                if st == 200:
                    wl = workloads.build(spec, self.pool)
                    self.workloads[job_id] = wl
                    break
            except CoordinatorGone:
                pass
            await self._backoff(a)
            a += 1
        return wl

    async def execute(self, lease: Dict[str, Any]) -> Dict[str, Any]:
        jid, key, task = lease["job_id"], lease["key"], lease["task"]
        wl = await self.workload_for(jid)
        scene = scene_of(task)
        hit = self.cache.touch(scene)
        self.running[(jid, key)] = time.time()
        started = time.time()
        t0 = time.perf_counter()
        err = None
        result = None
        attempts = 0
        try:
            for attempt in range(self.local_retries + 1):
                attempts += 1
                try:
                    result, _ = await wl.run(task, key, hit, attempt)
                    err = None
                    break
                except Exception as e:  # transient API errors, timeouts, bad scenes
                    err = f"{type(e).__name__}: {e}"[:300]
                    if attempt < self.local_retries:
                        await asyncio.sleep(min(8.0, 0.25 * 2 ** attempt) * (0.5 + self.rng.random()))
        finally:
            self.running.pop((jid, key), None)
        exec_s = time.perf_counter() - t0
        meta = {"exec_s": round(exec_s, 6), "hit": hit, "scene": scene, "started": started, "ended": time.time(),
                "attempts": attempts, "host": self.host, "pid": os.getpid(), "lease_attempt": lease.get("attempt", 0)}
        if err is not None:
            return {"ok": False, "error": err, "exec": meta}
        rj = canonical(result)
        return {"ok": True, "result_json": rj, "digest": digest_of(rj), "exec": meta}

    async def report(self, lease: Dict[str, Any], res: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        jid, key = lease["job_id"], lease["key"]
        body: Dict[str, Any] = {"job_id": jid, "worker_id": self.id, "lease_id": lease["lease_id"], "exec": res["exec"]}
        if res["ok"]:
            body.update(result_json=res["result_json"], digest=res["digest"], want=0 if self.stop.is_set() else 1)
            method, path = "PUT", f"/api/results/{key}"
        else:
            body.update(error=res["error"])
            method, path = "POST", f"/api/results/{key}/fail"
        deadline = time.monotonic() + self.upload_deadline_s
        a = 0
        try:
            while time.monotonic() < deadline:
                try:
                    st, d = await self._call(method, path, body)
                except CoordinatorGone:
                    await self._backoff(a)
                    a += 1
                    continue
                if st == 200:
                    if res["ok"]:
                        self.n_done += 1
                    if d.get("shutdown"):
                        self.stop.set()
                    nxt = (d.get("leases") or [None])[0]
                    if nxt:
                        self.held[(nxt["job_id"], nxt["key"])] = nxt
                    return nxt
                if st in (404, 422):
                    self.log("upload rejected", st, d)
                    return None
                await self._backoff(a)
                a += 1
            self.log("upload deadline passed for", key[:12])
            return None
        finally:
            self.held.pop((jid, key), None)

    async def slot(self, i: int) -> None:
        nxt: Optional[Dict[str, Any]] = None
        while not self.stop.is_set():
            lease = nxt or await self.pull()
            nxt = None
            if lease is None:
                continue
            self.held[(lease["job_id"], lease["key"])] = lease
            res = await self.execute(lease)
            nxt = await self.report(lease, res)

    async def run(self) -> None:
        headers = {"Authorization": f"Bearer {self.token}"} if self.token else {}
        timeout = aiohttp.ClientTimeout(total=None, sock_connect=5, sock_read=max(30.0, self.lease_wait_s + 10))
        self.session = aiohttp.ClientSession(headers=headers, timeout=timeout,
                                             connector=aiohttp.TCPConnector(limit=self.capacity + 4))
        try:
            await self.register()
            loops = [asyncio.create_task(self.heartbeat_loop())] + \
                    [asyncio.create_task(self.slot(i)) for i in range(self.capacity)]
            await self.stop.wait()
            for t in loops:
                t.cancel()
            await asyncio.gather(*loops, return_exceptions=True)
        finally:
            await self.session.close()
            self.pool.shutdown(wait=False, cancel_futures=True)


def run_worker(**kw: Any) -> None:
    w = Worker(**kw)
    try:
        asyncio.run(w.run())
    except KeyboardInterrupt:
        pass
