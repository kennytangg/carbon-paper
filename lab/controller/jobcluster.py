"""
The demo job cluster: one coordinator and N workers from distributed/cluster, as real OS processes on
127.0.0.1, supervised by the controller.

Kills are real SIGKILLs. The coordinator is never told who was killed in a way that affects scheduling: the
kill is reported to /api/admin/kills only for the measurement view (detect_s, first_relet_s), exactly as the
benchmark harness does, and the coordinator's own failure detector has to notice the silence.

Two kinds of job share the cluster, one at a time: the fixed trace job of the Live page (fresh workers each time)
and map scans (the paper's frozen method on 1 ha cells, see scan.py), which keep the workers warm so the model
loads once per worker process. Scan results are also copied to <run_dir>/scan-store, which survives coordinator
generations and container restarts and seeds every new generation's result store, so a box scanned once is
served from the store from then on.
"""

from __future__ import annotations

import asyncio
import json
import os
import secrets
import shutil
import time
from collections import OrderedDict, deque
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

import aiohttp

from .config import Config
from .errors import Busy, NotFound, Refused, Unavailable, UpstreamError
from .hub import EventHub, read_sse
from .procs import ManagedProcess
from .scan import Plan, ScanRecord, Scans, model_tag

POLICIES = ("affinity", "queue", "lpt", "ring", "tile")
STEAL = ("half", "bucket")
GRID_MAX = 1000          # the task grid endpoint never describes more tasks than this
GRID_CACHE_S = 0.75      # one coordinator read serves every viewer for this long
RESULT_CACHE = 4000      # stored scan results kept in memory (they never change: the store is content-addressed)


def load_demo_tasks(root: Path, limit: int, seed: int = 7) -> List[Dict[str, Any]]:
    from distributed.cluster.__main__ import load_tasks
    return load_tasks(root / "distributed" / "bench" / "tasks_win90.json", limit, seed)


def grid_order(tasks: List[Dict[str, Any]]) -> List[str]:
    """Short task keys (the 12 characters the coordinator's events carry) in the order the page draws them: by tile,
    then scene, then plot, so tasks that share a scene sit next to each other and locality shows up as runs of
    one worker's colour."""
    from distributed.cluster.common import scene_of, task_key, tile_of
    seen, rows = set(), []
    for t in tasks:
        t = json.loads(json.dumps(t))          # the coordinator hashes the task as it arrives over JSON
        k = task_key(t)
        if k in seen:
            continue
        seen.add(k)
        rows.append((tile_of(t), str(scene_of(t)), str(t.get("plot_id")), k[:12]))
    rows.sort()
    return [r[3] for r in rows][:GRID_MAX]


class JobCluster:
    def __init__(self, cfg: Config, hub: EventHub) -> None:
        self.cfg = cfg
        self.hub = hub
        self.token = secrets.token_urlsafe(24)
        self.url = f"http://127.0.0.1:{cfg.coord_port}"
        self.ids = [f"w{i:02d}" for i in range(cfg.workers)]
        self.gen = 0
        self.coord: Optional[ManagedProcess] = None
        self.workers: Dict[str, ManagedProcess] = {}
        self.session: Optional[aiohttp.ClientSession] = None
        self.state: Optional[Dict[str, Any]] = None
        self.state_at = 0.0
        self.details: Dict[str, Dict[str, Any]] = {}
        self.series: Dict[str, List[List[float]]] = {}
        self.history: deque = deque(maxlen=10)
        self._finished_seen: set = set()
        self.coord_restart_at: Optional[float] = None
        self.jobs_in_gen = 0
        # Workers retired on purpose before a job (fresh scene caches): the coordinator still declares the old
        # incarnation dead after its lease TTL, which is correct, but the dashboard labels it as planned.
        self.retiring: Dict[str, float] = {}
        # Kills made through this controller, per worker: the only unplanned deaths in the demo.
        self.kills: Dict[str, int] = {w: 0 for w in self.ids}
        self.lock = asyncio.Lock()
        self._events_task: Optional[asyncio.Task] = None
        self._seen_pid: Optional[int] = None
        self._last_seq = 0
        self.tasks = load_demo_tasks(cfg.root, cfg.task_limit)
        self.grid_keys = grid_order(self.tasks)
        self._grid_cache: Optional[Dict[str, Any]] = None
        model = json.loads((cfg.root / "data" / "estimation" / "results" / "ds" / "trace_model.json").read_text())
        self.trace_model = model["model"]
        self.cost_model = model.get("cost_model") or {}
        self.scans = Scans()
        self.model_tag = model_tag(cfg.model_dir)
        self.results: "OrderedDict[str, Dict[str, Any]]" = OrderedDict()

    # ------------------------------------------------------------------ plumbing
    @property
    def data_dir(self) -> Path:
        return self.cfg.run_dir / "cluster" / f"gen-{self.gen:03d}"

    @property
    def log_dir(self) -> Path:
        return self.cfg.run_dir / "logs"

    @property
    def scan_store(self) -> Path:
        return self.cfg.run_dir / "scan-store"

    def _env(self) -> Dict[str, str]:
        env = {k: v for k, v in os.environ.items()
               if k in ("PATH", "SYSTEMROOT", "TEMP", "TMP", "HOME", "LANG", "EE_KEY_FILE", "EE_PROJECT")}
        env.update(PYTHONPATH=os.pathsep.join(x for x in (str(self.cfg.root), self.cfg.pythonpath_extra) if x), PYTHONUNBUFFERED="1", PYTHONDONTWRITEBYTECODE="1",
                   DS_TOKEN=self.token)
        env.setdefault("OMP_NUM_THREADS", os.environ.get("OMP_NUM_THREADS", "1"))   # LightGBM predicts 4 rows
        return env

    def _coord_proc(self) -> ManagedProcess:
        c = self.cfg
        argv = [c.python, "-m", "distributed.cluster", "coordinator", "--host", "127.0.0.1", "--port", str(c.coord_port),
                "--data-dir", str(self.data_dir), "--lease-ttl", str(c.lease_ttl), "--heartbeat", str(c.heartbeat),
                "--sweep", str(c.sweep), "--fsync", "batch"]
        return ManagedProcess("coordinator", argv, c.root, self._env(), self.log_dir / "coordinator.log")

    def _worker_proc(self, wid: str) -> ManagedProcess:
        c = self.cfg
        argv = [c.python, "-m", "distributed.cluster", "worker", "--coordinator", self.url, "--id", wid,
                "--capacity", "1", "--scene-cache", "32"]
        return ManagedProcess(wid, argv, c.root, self._env(), self.log_dir / f"{wid}.log")

    async def api(self, method: str, path: str, body: Any = None, timeout: float = 3.0) -> Any:
        async with self.session.request(method, self.url + path, json=body,
                                        headers={"Authorization": f"Bearer {self.token}"},
                                        timeout=aiohttp.ClientTimeout(total=timeout)) as r:
            data = await r.json(content_type=None)
            if r.status >= 400:
                raise UpstreamError(r.status, data)
            return data

    def publish(self, typ: str, **data: Any) -> None:
        self.hub.publish("lab", typ, area="cluster", **data)

    # ------------------------------------------------------------------ lifecycle
    async def start(self) -> None:
        self.session = aiohttp.ClientSession(connector=aiohttp.TCPConnector(limit=20))
        await self._start_generation()
        self._events_task = asyncio.create_task(self._events_loop())

    async def _start_generation(self) -> None:
        self.kills = {w: 0 for w in self.ids}
        self.retiring = {}
        self.data_dir.mkdir(parents=True, exist_ok=True)
        if self.scan_store.is_dir():   # scan results outlive generations: seed the new result store with them
            shutil.copytree(self.scan_store, self.data_dir / "results", dirs_exist_ok=True,
                            ignore=shutil.ignore_patterns("*.tmp"))
        self.coord = self._coord_proc()
        self.coord.start()
        await self._wait_ready(20.0)
        for wid in self.ids:
            self.workers[wid] = self._worker_proc(wid)
            self.workers[wid].start()
        self.jobs_in_gen = 0
        self.coord_restart_at = None

    async def _wait_ready(self, timeout: float) -> bool:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            try:
                h = await self.api("GET", "/healthz", timeout=1.0)
                if h.get("ready"):
                    return True
            except Exception:
                pass
            if self.coord and not self.coord.alive():
                return False
            await asyncio.sleep(0.1)
        return False

    def _stop_processes(self) -> None:
        for p in self.workers.values():
            p.kill()
        if self.coord:
            self.coord.kill()

    async def stop(self) -> None:
        if self._events_task:
            self._events_task.cancel()
            await asyncio.gather(self._events_task, return_exceptions=True)
        self._stop_processes()
        if self.session:
            await self.session.close()

    async def rotate(self, reason: str) -> None:
        """Fresh coordinator data directory (new WAL, empty result store) and fresh workers."""
        self._stop_processes()
        old = self.data_dir
        self.gen += 1
        shutil.rmtree(old, ignore_errors=True)
        self.state = None
        self.details.clear()
        self.series.clear()
        await self._start_generation()
        self.publish("cluster_rotated", generation=self.gen, reason=reason)

    # ------------------------------------------------------------------ actions
    def _alive_workers(self) -> List[str]:
        return [w for w in self.ids if self.workers.get(w) and self.workers[w].alive()]

    def active_job(self) -> Optional[str]:
        return (self.state or {}).get("active_job")

    async def submit(self, policy: str, steal: str = "half") -> Dict[str, Any]:
        if policy not in POLICIES or steal not in STEAL:
            raise NotFound("unknown policy")
        if self.lock.locked():
            raise Busy("a job is being set up right now")
        async with self.lock:
            if not (self.coord and self.coord.alive()) or self.coord_restart_at is not None:
                raise Unavailable("the coordinator is down; it restarts by itself in a few seconds")
            try:
                st = await self.api("GET", "/api/state", timeout=2.0)
            except Exception:
                raise Unavailable("the coordinator is not answering yet")
            self.state, self.state_at = st, time.time()
            if st.get("active_job"):
                raise Busy("a job is already running: one job at a time")
            if self.jobs_in_gen >= self.cfg.jobs_per_generation:
                await self.rotate(f"fresh data directory after {self.jobs_in_gen} jobs")
            if self.cfg.fresh_workers_per_job:
                await self._fresh_workers()
            body = {"tasks": self.tasks, "policy": policy, "steal": steal,
                    "workload": {"kind": "trace", "seed": self.cfg.trace_seed, "scale": self.cfg.time_scale,
                                 "model": self.trace_model, "fail_rate": 0.0},
                    "cost_model": self.cost_model, "label": "lab"}
            r = await self.api("POST", "/api/admin/jobs", body, timeout=10.0)
            self.jobs_in_gen += 1
            self.series[r["job_id"]] = [[0.0, 0]]
            self.publish("job_submitted", job=r["job_id"], policy=policy, steal=steal, n=r["n_tasks"],
                         workers=r["workers"], scale=self.cfg.time_scale)
            return {"ok": True, "job_id": r["job_id"], "n_tasks": r["n_tasks"], "policy": policy,
                    "workers": r["workers"], "message": f"{r['job_id']}: {r['n_tasks']} tasks, policy {policy}"}

    def store_has(self, key: str) -> bool:
        """True when the current generation's result store holds this task (so a scan reuses it)."""
        return (self.data_dir / "results" / key[:2] / f"{key}.json").exists()

    async def submit_scan(self, plan: Plan, admit: Callable[[int], None]) -> Dict[str, Any]:
        """Submit a map scan: one task per block, the frozen workload, results reused from the store. Workers are
        NOT refreshed (the model stays loaded). `admit(fresh_cells)` raises when the shared budget is spent."""
        if self.lock.locked():
            raise Busy("a job is being set up right now", code="busy")
        async with self.lock:
            if not (self.coord and self.coord.alive()) or self.coord_restart_at is not None:
                raise Unavailable("the coordinator is down; it restarts by itself in a few seconds")
            try:
                st = await self.api("GET", "/api/state", timeout=2.0)
            except Exception:
                raise Unavailable("the coordinator is not answering yet")
            self.state, self.state_at = st, time.time()
            if st.get("active_job"):
                raise Busy("a job is already running: one job at a time", code="busy")
            if self.jobs_in_gen >= self.cfg.jobs_per_generation:
                await self.rotate(f"fresh data directory after {self.jobs_in_gen} jobs")
            fresh = [b for b in plan.blocks if not self.store_has(b.key)]
            fresh_cells = sum(len(b.cells) for b in fresh)
            admit(fresh_cells)
            body = {"tasks": [b.task for b in plan.blocks], "policy": "affinity", "steal": "half",
                    "workload": {"kind": "frozen", "model_dir": str(self.cfg.model_dir), "year": self.cfg.scan_year},
                    "reuse_results": True, "label": "scan"}
            r = await self.api("POST", "/api/admin/jobs", body, timeout=10.0)
            jid = r["job_id"]
            self.jobs_in_gen += 1
            self.series[jid] = [[0.0, 0]]
            self.scans.add(jid, plan, len(fresh), now=r.get("created_at"))
            n_store = len(plan.blocks) - len(fresh)
            self.publish("scan_submitted", job=jid, blocks=len(plan.blocks), cells=plan.n_cells, fresh_cells=fresh_cells,
                         from_store=n_store, bbox=plan.bbox, workers=r["workers"])
            msg = (f"{jid}: {plan.nx} x {plan.ny} cells, {len(plan.blocks)} blocks"
                   + (f", all {n_store} from the store" if not fresh else f", {n_store} from the store" if n_store else ""))
            return {"ok": True, "job_id": jid, "fresh_cells": fresh_cells, "from_store_blocks": n_store,
                    "workers": r["workers"], "message": msg, **plan.geometry()}

    async def _fresh_workers(self) -> None:
        old = {w: (self.workers[w].pid if self.workers.get(w) else None) for w in self.ids}
        until = time.time() + self.cfg.lease_ttl + self.cfg.sweep + 10.0
        for wid in self.ids:
            if old.get(wid):
                self.retiring[wid] = until
        self.publish("workers_retiring", workers=self.ids, ttl_s=self.cfg.lease_ttl)
        for wid in self.ids:
            p = self.workers.get(wid) or self._worker_proc(wid)
            self.workers[wid] = p
            p.kill()
            p.start()
        want = {w: self.workers[w].pid for w in self.ids}
        deadline = time.monotonic() + 10.0
        while time.monotonic() < deadline:
            try:
                st = await self.api("GET", "/api/state", timeout=1.5)
                seen = {w["id"]: w for w in st.get("workers", [])}
                if all(seen.get(w, {}).get("alive") and seen[w].get("pid") == want[w] for w in self.ids):
                    self.state, self.state_at = st, time.time()
                    break
            except Exception:
                pass
            await asyncio.sleep(0.15)
        self.publish("workers_refreshed", workers=self.ids, old_pids=old, new_pids=want)

    async def kill_worker(self, wid: str) -> Dict[str, Any]:
        if wid not in self.ids:
            raise NotFound("unknown worker")
        if self.lock.locked():
            raise Busy("a job is being set up right now")
        p = self.workers[wid]
        if not p.alive():
            raise Refused(f"{wid} is already down")
        if len(self._alive_workers()) <= 1:
            raise Refused("refused: at least one worker stays up")
        pid = p.pid
        job = self.active_job()
        t = p.kill()
        self.kills[wid] = self.kills.get(wid, 0) + 1
        self.retiring.pop(wid, None)
        if job:
            try:
                await self.api("POST", "/api/admin/kills", {"target": wid, "t_kill": t, "method": "SIGKILL", "job_id": job})
            except Exception:
                pass
        self.publish("worker_killed", worker=wid, pid=pid, t_kill=t, job=job, heal_in_s=self.cfg.heal_after)
        return {"ok": True, "worker": wid, "pid": pid, "t_kill": t,
                "message": f"SIGKILL sent to {wid} (pid {pid}). The coordinator has not been told; it must notice "
                           f"the missing heartbeats (expect {self.cfg.lease_ttl - self.cfg.heartbeat:.0f} to "
                           f"{self.cfg.lease_ttl + self.cfg.sweep:.1f} s)."}

    async def restart_worker(self, wid: str) -> Dict[str, Any]:
        if wid not in self.ids:
            raise NotFound("unknown worker")
        if self.lock.locked():
            raise Busy("a job is being set up right now")
        p = self.workers[wid]
        was_alive = p.alive()
        old = p.pid
        if was_alive:
            p.kill()
        p.start()
        self.publish("worker_restarted", worker=wid, old_pid=old, pid=p.pid, was_alive=was_alive)
        return {"ok": True, "worker": wid, "pid": p.pid,
                "message": f"{wid} started as pid {p.pid}: a new incarnation that registers again"
                           + (" (the old process was killed first)" if was_alive else "")}

    async def kill_coordinator(self) -> Dict[str, Any]:
        if self.lock.locked():
            raise Busy("a job is being set up right now")
        if not (self.coord and self.coord.alive()) or self.coord_restart_at is not None:
            raise Refused("the coordinator is already down")
        job = self.active_job()
        t0 = time.time()
        if job:
            try:
                await self.api("POST", "/api/admin/kills", {"target": "coordinator", "t_kill": t0, "method": "SIGKILL",
                                                            "job_id": job}, timeout=2.0)
            except Exception:
                pass
        pid = self.coord.pid
        t = self.coord.kill() or t0
        self.coord_restart_at = t + self.cfg.coord_restart_delay
        self.publish("coordinator_killed", pid=pid, t_kill=t, job=job, restart_in_s=self.cfg.coord_restart_delay)
        return {"ok": True, "pid": pid, "t_kill": t,
                "message": f"SIGKILL sent to the coordinator (pid {pid}). It restarts in "
                           f"{self.cfg.coord_restart_delay:.0f} s on the same data directory and replays its "
                           f"write-ahead log; workers keep their finished results and retry the upload."}

    # ------------------------------------------------------------------ supervision
    def monitor(self, now: float) -> None:
        if self.lock.locked():
            return
        if self.coord is not None and not self.coord.observe(now):
            if self.coord_restart_at is None:
                self.coord_restart_at = now + 3.0
                self.publish("coordinator_exited", exit=self.coord.last_exit, restart_in_s=3.0)
            elif now >= self.coord_restart_at:
                self.coord.start()
                self.coord_restart_at = None
                self._seen_pid = None
                self.publish("coordinator_restarted", pid=self.coord.pid, generation=self.gen)
        for wid, p in self.workers.items():
            if p.observe(now):
                continue
            if p.dead_since is not None and now - p.dead_since >= self.cfg.heal_after:
                down_for = round(now - p.dead_since, 1)
                p.start()
                self.publish("auto_heal", worker=wid, pid=p.pid, after_s=down_for)
        for p in [self.coord, *self.workers.values()]:
            if p is not None:
                p.cap_log()

    async def maybe_abandon(self, now: float) -> None:
        """A job that runs far past its expected length (someone kept killing) is dropped with a fresh generation."""
        job = self.active_job()
        if not job or self.lock.locked():
            return
        d = self.details.get(job) or {}
        created = d.get("created_at")
        if created and now - created > self.cfg.job_timeout:
            async with self.lock:
                await self.rotate(f"{job} ran longer than {self.cfg.job_timeout:.0f} s and was dropped")

    async def refresh(self) -> None:
        if self.coord is None or not self.coord.alive():
            return
        try:
            st = await self.api("GET", "/api/state", timeout=1.5)
        except Exception:
            return
        self.state, self.state_at = st, time.time()
        ids = [j["id"] for j in st.get("jobs", [])]
        want = []
        if st.get("active_job"):
            want.append(st["active_job"])
        for j in st.get("jobs", []):
            if j["state"] == "finished" and j["id"] not in self._finished_seen:
                want.append(j["id"])
        if ids and ids[-1] not in self.details and ids[-1] not in want:
            want.append(ids[-1])
        for jid in want[:4]:
            try:
                d = await self.api("GET", f"/api/jobs/{jid}", timeout=2.0)
            except Exception:
                continue
            self.details[jid] = d
            s = self.series.setdefault(jid, [[0.0, 0]])
            point = [round(d["elapsed_s"], 2), d["done"]]
            if s[-1] != point:
                s.append(point)
                if len(s) > 400:
                    del s[1:len(s) // 2:2]
            if d["state"] == "finished" and jid not in self._finished_seen:
                self._finished_seen.add(jid)
                self.history.appendleft(self._summary(d))
                rec = self.scans.get(jid)
                if rec is not None and not rec.archived:
                    rec.archived = True
                    await asyncio.get_running_loop().run_in_executor(None, self._archive, [b.key for b in rec.plan.blocks])
        for jid in list(self.details):
            if jid not in ids:
                self.details.pop(jid, None)

    def _archive(self, keys: List[str]) -> int:
        """Copy stored scan results (exact bytes) into the scan store that outlives generations."""
        n = 0
        for k in keys:
            dst = self.scan_store / k[:2] / f"{k}.json"
            src = self.data_dir / "results" / k[:2] / f"{k}.json"
            if dst.exists() or not src.exists():
                continue
            dst.parent.mkdir(parents=True, exist_ok=True)
            tmp = dst.with_name(dst.name + ".tmp")
            shutil.copyfile(src, tmp)
            os.replace(tmp, dst)
            n += 1
        return n

    @staticmethod
    def _summary(d: Dict[str, Any]) -> Dict[str, Any]:
        kills = d.get("kills") or []
        c = d.get("counters") or {}
        return {"id": d["id"], "policy": d["policy"], "label": d.get("label"), "n_tasks": d["n_tasks"], "done": d["done"], "failed": d["failed"],
                "makespan_s": d.get("makespan_s"), "throughput": d.get("throughput_tasks_per_s"),
                "scene_hit_rate": d.get("scene_hit_rate"), "lambda_busy": d.get("lambda_busy"),
                "reissued_leases": c.get("reissued_leases"), "duplicate_uploads": c.get("duplicate_uploads"),
                "duplicate_conflicts": c.get("duplicate_conflicts"), "steal_events": c.get("steal_events"),
                "worker_kills": sum(1 for k in kills if k.get("target") != "coordinator"),
                "coordinator_kills": sum(1 for k in kills if k.get("target") == "coordinator"),
                "finished_at": d.get("finished_at")}

    # ------------------------------------------------------------------ upstream events
    async def _events_loop(self) -> None:
        while True:
            try:
                if self.coord is None or not self.coord.alive():
                    await asyncio.sleep(0.3)
                    continue
                h = await self.api("GET", "/healthz", timeout=1.0)
                pid = h.get("pid")
                since = self._last_seq if pid == self._seen_pid else 0
                self._seen_pid = pid
                async with self.session.get(f"{self.url}/api/events", params={"since": str(since)},
                                            headers={"Authorization": f"Bearer {self.token}"},
                                            timeout=aiohttp.ClientTimeout(total=None, sock_connect=2, sock_read=40)) as r:
                    if r.status != 200:
                        raise UpstreamError(r.status, None)
                    async for msg in read_sse(r.content):
                        try:
                            ev = json.loads(msg["data"])
                        except ValueError:
                            continue
                        try:
                            self._last_seq = int(ev.get("seq", self._last_seq))
                            typ = str(ev.pop("type", msg["event"]))
                            ev.pop("seq", None)
                            at = ev.pop("t", None)
                            w = ev.get("worker")
                            if typ in ("worker_dead", "worker_registered") and w in self.retiring:
                                if time.time() < self.retiring[w]:
                                    ev["planned"] = True
                                if typ == "worker_dead":
                                    self.retiring.pop(w, None)
                            self.hub.publish("cluster", typ, **{**ev, "at": at})
                        except Exception:   # one odd event must not drop the stream
                            pass
            except asyncio.CancelledError:
                raise
            except Exception:
                pass
            await asyncio.sleep(0.3)

    # ------------------------------------------------------------------ task grid
    async def task_grid(self, now: float) -> Dict[str, Any]:
        """Per-task state of the active (or latest) job, compact, for a page that opens mid-job: one character per
        task in `s` (p pending, l leased, d done, f failed), the index of its worker in `w` (-1 none), and the
        positions of re-issued tasks in `r`. Built from the coordinator's executions and the leases of the last
        state read; the page then follows the lease, done and requeue events."""
        st = self.state or {}
        jobs = st.get("jobs") or []
        jid = st.get("active_job") or (jobs[-1].get("id") if jobs else None)
        c = self._grid_cache
        if c is not None and c["job"] == jid and now - c["at"] < GRID_CACHE_S:
            return c
        keys = self.scans.keys_for(jid) or self.grid_keys
        pos = {k: i for i, k in enumerate(keys)}
        wix = {w: i for i, w in enumerate(self.ids)}
        states, owner, relet = ["p"] * len(keys), [-1] * len(keys), set()
        d = self.details.get(jid) if jid else None
        finished = (d or {}).get("state") == "finished"
        ex = None
        if jid and self.coord is not None and self.coord.alive() and self.coord_restart_at is None:
            try:
                ex = await self.api("GET", f"/api/jobs/{jid}/executions", timeout=2.0)
            except Exception:
                ex = None
        if ex is None and c is not None and c["job"] == jid:
            return c                               # coordinator down or slow: the last good picture of this job
        if isinstance(ex, list):
            for e in ex:
                i = pos.get(str(e.get("key", ""))[:12])
                if i is None or states[i] == "d":
                    continue
                if e.get("status") == "stored":
                    states[i], owner[i] = "d", wix.get(e.get("worker"), -1)
                elif e.get("status") == "failed" and finished:
                    states[i], owner[i] = "f", wix.get(e.get("worker"), -1)
        for lease in st.get("leases") or []:
            if lease.get("job") != jid:
                continue
            i = pos.get(str(lease.get("key", ""))[:12])
            if i is not None and states[i] == "p":
                states[i], owner[i] = "l", wix.get(lease.get("worker"), -1)
        for r in (d or {}).get("relet") or []:
            i = pos.get(str(r.get("key", ""))[:12])
            if i is not None:
                relet.add(i)
        out = {"job": jid, "state": (d or {}).get("state"), "policy": (d or {}).get("policy"), "workers": list(self.ids),
               "n": len(keys), "keys": keys, "s": "".join(states), "w": owner, "r": sorted(relet), "at": round(now, 3)}
        self._grid_cache = out
        return out

    # ------------------------------------------------------------------ scan picture
    async def _result(self, key: str) -> Optional[Dict[str, Any]]:
        """A stored scan result: memory, then the coordinator's store (/api/results), then the scan store on disk."""
        hit = self.results.get(key)
        if hit is not None:
            return hit
        res = None
        if self.coord is not None and self.coord.alive() and self.coord_restart_at is None:
            try:
                res = (await self.api("GET", f"/api/results/{key}", timeout=2.0)).get("result")
            except Exception:
                res = None
        if res is None:
            for p in (self.scan_store / key[:2] / f"{key}.json", self.data_dir / "results" / key[:2] / f"{key}.json"):
                try:
                    res = json.loads(p.read_text(encoding="utf-8"))["result"]
                    break
                except (OSError, ValueError, KeyError):
                    continue
        if isinstance(res, dict):
            self.results[key] = res
            while len(self.results) > RESULT_CACHE:
                self.results.popitem(last=False)
        return res if isinstance(res, dict) else None

    async def scan_cells(self, jid: str, now: float) -> Dict[str, Any]:
        """Per-block status and per-cell values of a scan: pending, leased by wXX, done by wXX in N s, or served
        from the store; built from the coordinator's executions, its leases and the result store. While the scan
        runs, elapsed_s is stamped at answer time (the picture itself may be cached for a moment), so a page adds
        only its own time since the answer and never compares clocks."""
        out = await self._scan_cells(jid, now)
        rec = self.scans.get(jid)
        if rec is not None and out.get("state") == "running":
            out = {**out, "elapsed_s": round(max(0.0, time.time() - rec.created_at), 2)}
        return out

    async def _scan_cells(self, jid: str, now: float) -> Dict[str, Any]:
        rec = self.scans.get(jid)
        if rec is None:
            raise NotFound("unknown scan (only the last 64 scans are kept)")
        if rec.final is not None:
            return rec.final
        if rec.last is not None and now - rec.last_at < GRID_CACHE_S:
            return rec.last
        ex = d = None
        gone = False
        if self.coord is not None and self.coord.alive() and self.coord_restart_at is None:
            try:
                ex, d = await asyncio.gather(self.api("GET", f"/api/jobs/{jid}/executions", timeout=2.0),
                                             self.api("GET", f"/api/jobs/{jid}", timeout=2.0))
            except UpstreamError as e:
                gone = e.status == 404
            except Exception:
                pass
        if ex is None or d is None:
            if rec.last is not None and not gone:
                return rec.last
            out = dict(rec.last) if rec.last is not None else self._scan_picture(rec, [], {}, now)
            out.pop("_status", None)
            if gone:   # the coordinator started a new generation: keep the last picture, frozen
                if out.get("state") != "finished":
                    out["state"] = "dropped"
                rec.final = out
            return out
        out = self._scan_picture(rec, ex, d, now)
        need = [b.key for b in rec.plan.blocks if out["_status"][b.key] in ("done", "store")]
        sem = asyncio.Semaphore(8)

        async def one(k):
            async with sem:
                return k, await self._result(k)
        values: Dict[str, Dict[str, Any]] = {}
        missing = 0
        for k, res in await asyncio.gather(*(one(k) for k in need)):
            if res is None:
                missing += 1
                continue
            for c in res.get("cells") or []:
                cid = c.get("id")
                if cid is not None:
                    values[str(cid)] = {kk: vv for kk, vv in c.items() if kk != "id"}
        out.pop("_status")
        for c in out["cells"]:
            c["v"] = values.get(c["id"])
        out["values"] = len(values)
        rec.last, rec.last_at = out, now
        if out["state"] == "finished" and not missing:
            rec.final = out
            if not rec.archived:
                rec.archived = True
                await asyncio.get_running_loop().run_in_executor(None, self._archive, [b.key for b in rec.plan.blocks])
        return out

    def _scan_picture(self, rec: ScanRecord, ex: List[Dict[str, Any]], d: Dict[str, Any], now: float) -> Dict[str, Any]:
        plan = rec.plan
        info: Dict[str, Dict[str, Any]] = {b.key: {"status": "pending", "worker": None, "exec_s": None, "t": None,
                                                    "dups": 0, "conflicts": 0, "attempts_failed": 0, "relet": []}
                                           for b in plan.blocks}
        by12 = {b.key12: b.key for b in plan.blocks}
        finished = d.get("state") == "finished"
        for e in ex or []:
            k = e.get("key")
            i = info.get(k)
            if i is None:
                continue
            st, w = e.get("status"), e.get("worker")
            if st == "stored":
                if w == "store":
                    i.update(status="store", worker=None)
                else:
                    x = e.get("exec_s")
                    i.update(status="done", worker=w, exec_s=round(float(x), 2) if x is not None else None, t=e.get("t"))
            elif st == "duplicate":
                i["dups"] += 1
            elif st == "failed":
                i["attempts_failed"] += 1
        if finished:
            for i in info.values():
                if i["status"] == "pending" and i["attempts_failed"]:
                    i["status"] = "failed"
        else:
            for lease in (self.state or {}).get("leases") or []:
                if lease.get("job") != rec.job:
                    continue
                k = by12.get(str(lease.get("key", ""))[:12])
                if k is not None and info[k]["status"] == "pending":
                    info[k].update(status="leased", worker=lease.get("worker"))
        for r in d.get("relet") or []:
            k = by12.get(str(r.get("key", ""))[:12])
            if k is not None:
                info[k]["relet"].append({"from": r.get("from"), "to": r.get("to")})
        counts = {"pending": 0, "leased": 0, "done": 0, "store": 0, "failed": 0}
        per_worker: Dict[str, int] = {}
        blocks = []
        for b in plan.blocks:
            i = info[b.key]
            counts[i["status"]] += 1
            if i["status"] == "done" and i["worker"]:
                per_worker[i["worker"]] = per_worker.get(i["worker"], 0) + 1
            blocks.append({"key": b.key12, "id": b.id, "bbox": b.bbox, "cells": b.cells, "status": i["status"],
                           "worker": i["worker"], "exec_s": i["exec_s"], "relet": i["relet"], "dups": i["dups"],
                           "failed_attempts": i["attempts_failed"]})
        c = d.get("counters") or {}
        kills = [{k: x.get(k) for k in ("target", "t_kill", "detect_s", "first_relet_s", "last_relet_s", "orphaned_leases")}
                 for x in d.get("kills") or [] if x.get("target") != "coordinator"]
        geo = plan.geometry()
        return {"ok": True, "job": rec.job, "state": d.get("state") or "running", "created_at": rec.created_at,
                "elapsed_s": d.get("elapsed_s", round(now - rec.created_at, 2)), "makespan_s": d.get("makespan_s"),
                "finished_at": d.get("finished_at"),
                **{k: geo[k] for k in ("bbox", "nx", "ny", "cell_deg", "cell_radius_m", "area_ha", "n_cells", "n_blocks")},
                "counts": counts, "per_worker": per_worker,
                "counters": {k: c.get(k, 0) for k in ("leases", "reissued_leases", "requeued_expired", "duplicate_uploads",
                                                      "duplicate_conflicts", "reused_results", "steal_events")},
                "kills": kills, "blocks": blocks, "cells": [dict(x) for x in plan.cells],
                "_status": {k: v["status"] for k, v in info.items()}}

    # ------------------------------------------------------------------ views
    def health(self) -> Dict[str, Any]:
        return {"coordinator_alive": bool(self.coord and self.coord.alive()),
                "workers_alive": len(self._alive_workers()), "workers": len(self.ids),
                "active_job": self.active_job(), "generation": self.gen}

    def snapshot(self, now: float) -> Dict[str, Any]:
        st = self.state or {}
        fresh = now - self.state_at < 3.0
        cs = st.get("coordinator") or {}
        coord_alive = bool(self.coord and self.coord.alive())
        coordinator = {
            "alive": coord_alive, "pid": self.coord.pid if self.coord else None,
            "reachable": fresh and coord_alive,
            "restart_in_s": round(max(0.0, self.coord_restart_at - now), 1) if self.coord_restart_at else None,
            "uptime_s": cs.get("uptime_s") if coord_alive else None,
            "lease_ttl_s": cs.get("lease_ttl_s", self.cfg.lease_ttl), "heartbeat_s": cs.get("heartbeat_s", self.cfg.heartbeat),
            "dead_after_s": cs.get("dead_after_s", self.cfg.lease_ttl), "sweep_s": cs.get("sweep_s", self.cfg.sweep),
            "boot": cs.get("boot"), "wal": {k: (cs.get("wal") or {}).get(k) for k in ("records", "bytes", "fsync", "fsyncs")},
            "generation": self.gen, "jobs_in_generation": self.jobs_in_gen, "restarts": max(0, (self.coord.starts - 1)) if self.coord else 0,
        }
        jid = st.get("active_job") or ((st.get("jobs") or [{}])[-1].get("id"))
        d = self.details.get(jid) if jid else None
        per = (d or {}).get("per_worker") or {}
        queues = (d or {}).get("queues") or {}
        leases = st.get("leases") or []
        views = {w["id"]: w for w in st.get("workers", [])}
        workers = []
        for wid in self.ids:
            p = self.workers.get(wid)
            v = views.get(wid, {})
            s = per.get(wid) or {}
            hits, misses = s.get("hits", 0), s.get("misses", 0)
            dead_for = (now - p.dead_since) if (p and not p.alive() and p.dead_since) else None
            workers.append({
                "id": wid, "process_alive": bool(p and p.alive()), "pid": p.pid if p else None,
                "coordinator_alive": v.get("alive"), "last_heartbeat_age_s": v.get("last_heartbeat_age_s") if fresh else None,
                "running": v.get("running"), "leases": sum(1 for l in leases if l.get("worker") == wid),
                "deaths": self.kills.get(wid, 0), "done": s.get("done", 0), "hits": hits, "misses": misses,
                "hit_rate": round(hits / (hits + misses), 3) if hits + misses else None,
                "busy_s": s.get("busy_s"), "queue": queues.get(wid),
                "heal_in_s": round(max(0.0, self.cfg.heal_after - dead_for), 1) if dead_for is not None else None,
            })
        job = None
        if d:
            c = d.get("counters") or {}
            job = {k: d.get(k) for k in ("id", "policy", "state", "n_tasks", "pending", "leased", "done", "failed",
                                         "progress", "elapsed_s", "created_at", "finished_at", "makespan_s",
                                         "throughput_tasks_per_s", "scene_hit_rate", "lambda_busy", "kills",
                                         "worker_deaths", "steal_events", "stolen_tasks")}
            job["queues"] = queues
            job["counters"] = {k: c.get(k) for k in ("leases", "reissued_leases", "reissued_started", "requeued_expired",
                                                     "requeued_restart", "duplicate_uploads", "duplicate_conflicts",
                                                     "steal_events", "stolen_tasks", "reconciled_done", "orphaned_requeued")}
            job["series"] = self.series.get(d["id"], [])
        latest = self.scans.latest()
        if job is not None:
            job["label"] = d.get("label")
        return {"coordinator": coordinator, "workers": workers, "job": job, "history": list(self.history),
                "scan": latest.summary() if latest else None,
                "leases": [{k: l.get(k) for k in ("key", "worker", "age_s", "expires_in_s")} for l in leases[:24]],
                "busy": self.lock.locked(), "policies": list(POLICIES),
                "settings": {"tasks": len(self.tasks), "time_scale": self.cfg.time_scale, "workers": len(self.ids),
                             "lease_ttl_s": self.cfg.lease_ttl, "heartbeat_s": self.cfg.heartbeat, "sweep_s": self.cfg.sweep,
                             "heal_after_s": self.cfg.heal_after, "coord_restart_delay_s": self.cfg.coord_restart_delay}}
