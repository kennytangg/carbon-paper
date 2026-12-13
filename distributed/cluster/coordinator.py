"""
Coordinator service (asyncio + aiohttp).

State machine per task:  pending --lease--> leased --upload--> done
                                         \--expiry/fail--> pending (requeued)   --max attempts--> failed

* Workers register (id, host, capacity, incarnation) and heartbeat on their own coroutine. A heartbeat lists
  the leases the worker holds and renews exactly those for lease_ttl seconds.
* A sweeper runs every sweep_s. A worker whose last heartbeat is older than dead_after is declared dead (failure
  detection) and its queued work is re-placed by the job's policy; any lease past its expiry is requeued.
* Delivery is at-least-once (an expired lease is handed out again even if the old holder is merely slow), and
  results are idempotent: the result store is content-addressed by the SHA-256 task key, uploads carry the SHA-256
  of the canonical result bytes which the coordinator verifies before an atomic write, and the first verified
  upload wins. A later upload of the same task is counted as a duplicate and compared digest-to-digest. The
  combination gives an exactly-once EFFECT on the store.
* Every transition is appended to the write-ahead log (wal.py) before the request that caused it is answered.
  On start the log is replayed, the store is reconciled, and outstanding leases get a fresh TTL so live workers
  can finish and upload.
"""

from __future__ import annotations

import asyncio
import functools
import json
import os
import socket
import time
import uuid
from collections import deque
from pathlib import Path
from typing import Any, Dict, List, Optional, Set

from aiohttp import web

from .common import canonical, digest_of, scene_of, task_key, tile_of
from .scheduler import POLICIES, Scheduler
from .store import ResultStore
from .wal import WAL

_dumps = functools.partial(json.dumps, default=str)


def jresp(obj: Any, status: int = 200) -> web.Response:
    return web.json_response(obj, status=status, dumps=_dumps)


class Lease:
    __slots__ = ("worker", "lease_id", "granted", "expires")

    def __init__(self, worker: str, lease_id: str, granted: float, expires: float) -> None:
        self.worker, self.lease_id, self.granted, self.expires = worker, lease_id, granted, expires


class WorkerInfo:
    def __init__(self, wid: str, host: str, capacity: int, pid: Any, incarnation: str, now: float) -> None:
        self.id, self.host, self.capacity, self.pid, self.incarnation = wid, host, capacity, pid, incarnation
        self.registered_at = now
        self.last_hb = now
        self.alive = True
        self.dead_at: Optional[float] = None
        self.deaths = 0
        self.running: Set[str] = set()  # keys the worker reported as executing in its last heartbeat

    def view(self, now: float) -> Dict[str, Any]:
        return {"id": self.id, "host": self.host, "capacity": self.capacity, "pid": self.pid, "alive": self.alive,
                "incarnation": self.incarnation, "registered_at": self.registered_at,
                "last_heartbeat": self.last_hb, "last_heartbeat_age_s": round(now - self.last_hb, 3),
                "dead_at": self.dead_at, "deaths": self.deaths, "running": len(self.running)}


def _new_stats() -> Dict[str, float]:
    return {"busy_s": 0.0, "done": 0, "hits": 0, "misses": 0, "duplicates": 0, "failures": 0}


class Job:
    def __init__(self, job_id: str, policy: str, workload: Dict[str, Any], params: Dict[str, Any],
                 tasks: List[Dict[str, Any]], workers: List[str], created_at: float) -> None:
        self.id = job_id
        self.policy = policy
        self.workload = workload
        self.params = params
        self.tasks: Dict[str, Dict[str, Any]] = {}
        self.order: List[str] = []
        for t in tasks:
            k = task_key(t)
            if k not in self.tasks:
                self.tasks[k] = t
                self.order.append(k)
        self.state: Dict[str, str] = {k: "pending" for k in self.order}
        self.attempts: Dict[str, int] = {k: 0 for k in self.order}
        self.lease_count: Dict[str, int] = {k: 0 for k in self.order}
        self.leases: Dict[str, Lease] = {}
        self.digests: Dict[str, str] = {}
        self.done_by: Dict[str, str] = {}
        self.created_at = created_at
        self.finished_at: Optional[float] = None
        self.initial_workers = sorted(workers)
        self.n_done = 0
        self.n_failed = 0
        self.per_worker: Dict[str, Dict[str, float]] = {w: _new_stats() for w in self.initial_workers}
        self.executions: List[Dict[str, Any]] = []
        self.relet: List[Dict[str, Any]] = []
        self._open_relet: Dict[str, int] = {}
        self.kills: List[Dict[str, Any]] = []
        self.deaths: List[Dict[str, Any]] = []
        self.c = {"leases": 0, "reissued_leases": 0, "reissued_started": 0, "requeued_expired": 0,
                  "requeued_failed": 0, "requeued_restart": 0, "duplicate_uploads": 0, "duplicate_conflicts": 0,
                  "steal_events": 0, "stolen_tasks": 0, "reconciled_done": 0, "reconciled_lost": 0,
                  "reused_results": 0, "orphaned_requeued": 0}
        self.sched: Optional[Scheduler] = None
        cm = params.get("cost_model") or {}
        self._cost_by_sensor = {str(k): float(v) for k, v in cm.items()}

    def cost(self, key: str) -> float:
        if not self._cost_by_sensor:
            return 1.0
        return self._cost_by_sensor.get(str(self.tasks[key].get("sensor")), 1.0)

    def build_scheduler(self, live: List[str]) -> None:
        include = {k for k in self.order if self.state[k] == "pending"}
        self.sched = Scheduler(self.policy, self.tasks, self.order, live, cost=self.cost,
                               steal=self.params.get("steal", "half"), include=include)

    @property
    def active(self) -> bool:
        return self.finished_at is None

    def stats_for(self, wid: str) -> Dict[str, float]:
        return self.per_worker.setdefault(wid, _new_stats())


class EventBus:
    def __init__(self, keep: int = 2000) -> None:
        self.seq = 0
        self.buffer: deque = deque(maxlen=keep)
        self.subs: Set[asyncio.Queue] = set()
        self.dropped = 0

    def publish(self, typ: str, **data: Any) -> None:
        self.seq += 1
        ev = {"seq": self.seq, "t": time.time(), "type": typ, **data}
        self.buffer.append(ev)
        for q in list(self.subs):
            try:
                q.put_nowait(ev)
            except asyncio.QueueFull:
                self.dropped += 1


class Coordinator:
    def __init__(self, data_dir: Path, lease_ttl: float = 3.0, heartbeat_s: float = 1.0, sweep_s: float = 0.1,
                 dead_after: Optional[float] = None, fsync: str = "batch", store_fsync: bool = False,
                 token: Optional[str] = None, max_attempts: int = 3, cors: bool = True) -> None:
        self.data_dir = Path(data_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.lease_ttl = lease_ttl
        self.heartbeat_s = heartbeat_s
        self.sweep_s = sweep_s
        self.dead_after = dead_after if dead_after is not None else lease_ttl
        self.token = token or None
        self.max_attempts = max_attempts
        self.cors = cors
        self.store = ResultStore(self.data_dir / "results", fsync=store_fsync or fsync == "always")
        self.workers: Dict[str, WorkerInfo] = {}
        self.jobs: Dict[str, Job] = {}
        self.events = EventBus()
        self.shutdown_workers = False
        self.started_at = time.time()
        self.boot: Dict[str, Any] = {}
        self.boots: List[Dict[str, Any]] = []
        self._work = asyncio.Event()
        wal_path = self.data_dir / "wal.jsonl"
        t0 = time.perf_counter()
        recs, bad = WAL.read(wal_path)
        self._replay(recs)
        reconcile = self._reconcile()
        replay_s = time.perf_counter() - t0
        self.wal = WAL(wal_path, fsync=fsync)
        self.boot = {"replayed_records": len(recs), "torn_lines": bad, "replay_s": round(replay_s, 4),
                     "reconcile": reconcile, "t_ready": None, "fsync": fsync, "pid": os.getpid()}

    # ================================================================ replay
    def _replay(self, recs: List[Dict[str, Any]]) -> None:
        for r in recs:
            op, t = r.get("op"), r.get("t", 0.0)
            if op == "worker":
                w = self.workers.get(r["worker"])
                if w is None or w.incarnation != r.get("incarnation"):
                    w = WorkerInfo(r["worker"], r.get("host", "?"), int(r.get("capacity", 1)), r.get("pid"),
                                   r.get("incarnation", ""), t)
                    self.workers[w.id] = w
                w.alive = True
            elif op == "worker_dead":
                w = self.workers.get(r["worker"])
                if w:
                    w.alive, w.dead_at = False, t
                    w.deaths += 1
                for jid in r.get("jobs", []):
                    if jid in self.jobs:
                        self.jobs[jid].deaths.append({"worker": r["worker"], "t": t, "moved": r.get("moved", {}).get(jid, 0)})
            elif op == "job":
                job = Job(r["job"], r["policy"], r["workload"], r.get("params", {}), r["tasks"], r.get("workers", []), t)
                self.jobs[job.id] = job
            elif op == "lease":
                job = self.jobs.get(r["job"])
                if not job:
                    continue
                k = r["key"]
                job.state[k] = "leased"
                job.leases[k] = Lease(r["worker"], r["lease"], t, t + self.lease_ttl)
                job.lease_count[k] += 1
                job.c["leases"] += 1
                if job.lease_count[k] > 1:
                    job.c["reissued_leases"] += 1
                    if r.get("was_running"):
                        job.c["reissued_started"] += 1
                i = job._open_relet.pop(k, None)
                if i is not None:
                    job.relet[i].update(t_relet=t, to=r["worker"])
            elif op == "requeue":
                job = self.jobs.get(r["job"])
                if not job:
                    continue
                k = r["key"]
                if job.state.get(k) == "leased":
                    job.state[k] = "pending"
                lease = job.leases.pop(k, None)
                reason = r.get("reason", "expired")
                job.c["requeued_" + reason] = job.c.get("requeued_" + reason, 0) + 1
                if reason == "expired":
                    job._open_relet[k] = len(job.relet)
                    job.relet.append({"key": k, "from": r.get("worker"), "t_expired": t, "t_relet": None, "to": None,
                                      "was_running": r.get("was_running", False)})
            elif op == "done":
                job = self.jobs.get(r["job"])
                if not job:
                    continue
                self._apply_done(job, r["key"], r["worker"], r["digest"], r.get("exec") or {}, t)
            elif op == "dup":
                job = self.jobs.get(r["job"])
                if not job:
                    continue
                job.c["duplicate_uploads"] += 1
                if not r.get("identical", True):
                    job.c["duplicate_conflicts"] += 1
                job.stats_for(r["worker"])["duplicates"] += 1
                job.executions.append({**(r.get("exec") or {}), "key": r["key"], "worker": r["worker"], "status": "duplicate", "t": t})
            elif op == "fail":
                job = self.jobs.get(r["job"])
                if not job:
                    continue
                k = r["key"]
                job.attempts[k] = r.get("attempts", job.attempts[k] + 1)
                job.leases.pop(k, None)
                job.stats_for(r["worker"])["failures"] += 1
                job.stats_for(r["worker"])["busy_s"] += float((r.get("exec") or {}).get("exec_s", 0.0) or 0.0)
                job.executions.append({**(r.get("exec") or {}), "key": k, "worker": r["worker"], "status": "failed",
                                       "error": r.get("error"), "t": t})
                if r.get("final"):
                    if job.state[k] != "failed":
                        job.n_failed += 1
                    job.state[k] = "failed"
                else:
                    job.state[k] = "pending"
                    job.c["requeued_failed"] += 1
            elif op == "steal":
                job = self.jobs.get(r["job"])
                if job:
                    job.c["steal_events"] += 1
                    job.c["stolen_tasks"] += int(r.get("n", 0))
            elif op == "job_done":
                job = self.jobs.get(r["job"])
                if job:
                    job.finished_at = r.get("finished_at", t)
            elif op == "kill":
                job = self.jobs.get(r.get("job", ""))
                if job:
                    job.kills.append({k: v for k, v in r.items() if k not in ("op", "t", "job")})
            elif op == "boot":
                self.boots.append(r)

    def _reconcile(self) -> Dict[str, int]:
        """The result store is the ground truth for completion."""
        lost = found = 0
        for job in self.jobs.values():
            for k in job.order:
                st = job.state[k]
                if st == "done" and not self.store.exists(k):
                    job.state[k] = "pending"  # a done record outlived its result (machine crash): run it again
                    job.n_done -= 1
                    job.digests.pop(k, None)
                    job.c["reconciled_lost"] += 1
                    lost += 1
                    if job.finished_at is not None:
                        job.finished_at = None
                elif st in ("pending", "leased") and self.store.exists(k):
                    d = self.store.digest(k)
                    if d:  # the result reached the store but its done record did not reach the log
                        job.leases.pop(k, None)
                        self._apply_done(job, k, "reconcile", d, {}, time.time())
                        job.c["reconciled_done"] += 1
                        found += 1
        return {"lost": lost, "found": found}

    # ================================================================ helpers
    def _notify_work(self) -> None:
        self._work.set()
        self._work = asyncio.Event()

    def _live(self) -> List[str]:
        return sorted(w.id for w in self.workers.values() if w.alive)

    def _active_jobs(self) -> List[Job]:
        return [j for j in self.jobs.values() if j.active]

    def _apply_done(self, job: Job, k: str, wid: str, digest: str, ex: Dict[str, Any], t: float) -> None:
        if job.state.get(k) != "done":
            if job.state.get(k) == "failed":
                job.n_failed -= 1
            job.state[k] = "done"
            job.n_done += 1
        job.digests[k] = digest
        job.done_by[k] = wid
        job.leases.pop(k, None)
        job._open_relet.pop(k, None)
        s = job.stats_for(wid)
        s["done"] += 1
        s["busy_s"] += float(ex.get("exec_s", 0.0) or 0.0)
        if "hit" in ex:
            s["hits" if ex["hit"] else "misses"] += 1
        job.executions.append({**ex, "key": k, "worker": wid, "status": "stored", "t": t})

    def _maybe_finish(self, job: Job) -> None:
        if job.active and job.n_done + job.n_failed >= len(job.order):
            job.finished_at = max([e["t"] for e in job.executions if e.get("status") in ("stored", "failed")]
                                  or [time.time()])
            self.wal.append("job_done", job=job.id, finished_at=job.finished_at)
            self.events.publish("job_done", job=job.id, makespan_s=round(job.finished_at - job.created_at, 4),
                                done=job.n_done, failed=job.n_failed)

    def _grant(self, wid: str, n: int) -> List[Dict[str, Any]]:
        out: List[Dict[str, Any]] = []
        now = time.time()
        w = self.workers[wid]
        for job in self._active_jobs():
            if len(out) >= n:
                break
            if job.sched is None:
                continue
            if wid not in job.sched.live:
                job.sched.worker_joined(wid)
            before = (job.sched.steal_events, job.sched.stolen_tasks)
            keys = job.sched.take(wid, n - len(out))
            if job.sched.steal_events != before[0]:
                n_st = job.sched.stolen_tasks - before[1]
                job.c["steal_events"] += job.sched.steal_events - before[0]
                job.c["stolen_tasks"] += n_st
                self.wal.append("steal", job=job.id, thief=wid, n=n_st)
                self.events.publish("steal", job=job.id, thief=wid, n=n_st)
            for k in keys:
                if job.state[k] != "pending":
                    continue  # finished while queued (e.g. a late upload from an expired lease)
                lease_id = uuid.uuid4().hex[:12]
                job.state[k] = "leased"
                job.leases[k] = Lease(wid, lease_id, now, now + self.lease_ttl)
                job.lease_count[k] += 1
                job.c["leases"] += 1
                was_running = False
                relet_i = job._open_relet.pop(k, None)
                if relet_i is not None:
                    job.relet[relet_i].update(t_relet=now, to=wid)
                    was_running = job.relet[relet_i].get("was_running", False)
                if job.lease_count[k] > 1:
                    job.c["reissued_leases"] += 1
                    if was_running:
                        job.c["reissued_started"] += 1
                self.wal.append("lease", job=job.id, key=k, worker=wid, lease=lease_id, was_running=was_running)
                self.events.publish("lease", job=job.id, key=k[:12], worker=wid, reissue=job.lease_count[k] > 1)
                out.append({"job_id": job.id, "key": k, "task": job.tasks[k], "lease_id": lease_id,
                            "ttl_s": self.lease_ttl, "attempt": job.attempts[k]})
        return out

    def _requeue(self, job: Job, k: str, reason: str) -> None:
        lease = job.leases.pop(k, None)
        holder = lease.worker if lease else None
        was_running = bool(holder and holder in self.workers and k in self.workers[holder].running)
        job.state[k] = "pending"
        job.c["requeued_" + reason] = job.c.get("requeued_" + reason, 0) + 1
        if reason == "expired":
            job._open_relet[k] = len(job.relet)
            job.relet.append({"key": k, "from": holder, "t_expired": time.time(), "t_relet": None, "to": None,
                              "was_running": was_running})
        if job.sched:
            job.sched.requeue(k, holder)
        self.wal.append("requeue", job=job.id, key=k, worker=holder, reason=reason, was_running=was_running)
        self.events.publish("requeue", job=job.id, key=k[:12], worker=holder, reason=reason)

    def _declare_dead(self, w: WorkerInfo, now: float) -> None:
        w.alive = False
        w.dead_at = now
        w.deaths += 1
        moved: Dict[str, int] = {}
        for job in self._active_jobs():
            n = job.sched.worker_left(w.id) if job.sched else 0
            moved[job.id] = n
            job.c["orphaned_requeued"] += n
            job.deaths.append({"worker": w.id, "t": now, "moved": n})
        self.wal.append("worker_dead", worker=w.id, jobs=list(moved), moved=moved)
        for job in self._active_jobs():  # a dead worker's leases are void now, not at their own expiry
            for k in [k for k, l in job.leases.items() if l.worker == w.id]:
                self._requeue(job, k, "expired")
        self.events.publish("worker_dead", worker=w.id, moved=moved,
                            silent_s=round(now - w.last_hb, 3))

    async def _sweeper(self) -> None:
        while True:
            await asyncio.sleep(self.sweep_s)
            now = time.time()
            changed = False
            for w in list(self.workers.values()):
                if w.alive and now - w.last_hb > self.dead_after:
                    self._declare_dead(w, now)
                    changed = True
            for job in self._active_jobs():
                expired = [k for k, l in job.leases.items() if l.expires < now]
                for k in expired:
                    self._requeue(job, k, "expired")
                    changed = True
            if changed:
                self._notify_work()

    # ================================================================ worker API
    async def h_register(self, req: web.Request) -> web.Response:
        b = await req.json()
        wid = str(b.get("worker_id") or f"{b.get('host', 'w')}-{b.get('pid', uuid.uuid4().hex[:6])}")
        inc = str(b.get("incarnation", ""))
        now = time.time()
        w = self.workers.get(wid)
        restarted = w is not None and w.incarnation != inc
        if w is None or restarted:
            if restarted:  # a new process under an old name: whatever the old one held is lost
                for job in self._active_jobs():
                    for k in [k for k, l in job.leases.items() if l.worker == wid]:
                        self._requeue(job, k, "restart")
            w = WorkerInfo(wid, str(b.get("host", "?")), int(b.get("capacity", 1)), b.get("pid"), inc, now)
            w.deaths = self.workers[wid].deaths if wid in self.workers else 0
            self.workers[wid] = w
        w.alive = True
        w.last_hb = now
        w.capacity = int(b.get("capacity", w.capacity))
        self.wal.append("worker", worker=wid, host=w.host, capacity=w.capacity, pid=w.pid, incarnation=inc)
        for job in self._active_jobs():
            if job.sched and wid not in job.sched.live:
                job.sched.worker_joined(wid)
        self.events.publish("worker_registered", worker=wid, host=w.host, capacity=w.capacity, restarted=restarted)
        self._notify_work()
        return jresp({"worker_id": wid, "heartbeat_s": self.heartbeat_s, "lease_ttl_s": self.lease_ttl})

    async def h_heartbeat(self, req: web.Request) -> web.Response:
        wid = req.match_info["wid"]
        w = self.workers.get(wid)
        if w is None:
            return jresp({"known": False, "must_register": True}, status=404)
        b = await req.json()
        if not w.alive or b.get("incarnation", w.incarnation) != w.incarnation:
            return jresp({"known": True, "alive": False, "must_register": True}, status=409)
        now = time.time()
        w.last_hb = now
        w.running = {k for _, k in b.get("running", [])}
        renewed, revoked = 0, []
        for jid, k in b.get("held", []):
            job = self.jobs.get(jid)
            lease = job.leases.get(k) if job else None
            if lease is not None and lease.worker == wid:
                lease.expires = now + self.lease_ttl
                renewed += 1
            else:
                revoked.append([jid, k])
        return jresp({"known": True, "alive": True, "renewed": renewed, "revoked": revoked,
                      "shutdown": self.shutdown_workers})

    async def h_lease(self, req: web.Request) -> web.Response:
        b = await req.json()
        wid = str(b.get("worker_id"))
        w = self.workers.get(wid)
        if w is None or not w.alive:
            return jresp({"must_register": True, "leases": []}, status=409)
        n = max(1, int(b.get("max", 1)))
        wait_s = min(10.0, float(b.get("wait_s", 0.0)))
        deadline = time.monotonic() + wait_s
        while True:
            leases = self._grant(wid, n)
            remaining = deadline - time.monotonic()
            if leases or remaining <= 0 or not self.workers[wid].alive:
                break
            evt = self._work
            try:
                await asyncio.wait_for(evt.wait(), remaining)
            except asyncio.TimeoutError:
                pass
        return jresp({"leases": leases, "retry_after_s": 0.0 if leases else 0.05,
                      "shutdown": self.shutdown_workers})

    async def h_workload(self, req: web.Request) -> web.Response:
        job = self.jobs.get(req.match_info["jid"])
        if job is None:
            return jresp({"error": "no such job"}, status=404)
        return jresp(job.workload)

    async def h_upload(self, req: web.Request) -> web.Response:
        key = req.match_info["key"]
        b = await req.json()
        result_json, digest = b.get("result_json"), b.get("digest")
        if not isinstance(result_json, str) or digest_of(result_json) != digest:
            return jresp({"error": "digest mismatch: result rejected"}, status=422)
        job = self.jobs.get(str(b.get("job_id")))
        if job is None or key not in job.tasks:
            return jresp({"error": "unknown job or task"}, status=404)
        wid = str(b.get("worker_id"))
        w = self.workers.get(wid)
        if w is not None:
            w.last_hb = time.time()  # an upload is proof of life
        ex = dict(b.get("exec") or {})
        cur = job.leases.get(key)
        ex["lease_current"] = bool(cur and cur.lease_id == b.get("lease_id"))
        if job.state[key] == "done":
            identical = job.digests.get(key) == digest
            job.c["duplicate_uploads"] += 1
            if not identical:
                job.c["duplicate_conflicts"] += 1
            job.stats_for(wid)["duplicates"] += 1
            job.executions.append({**ex, "key": key, "worker": wid, "status": "duplicate", "t": time.time()})
            self.wal.append("dup", job=job.id, key=key, worker=wid, identical=identical, exec=ex)
            self.events.publish("duplicate", job=job.id, key=key[:12], worker=wid, identical=identical)
            status = "duplicate"
        else:
            self.store.put(key, job.tasks[key], result_json)  # atomic; before the log record
            now = time.time()
            self._apply_done(job, key, wid, digest, ex, now)
            self.wal.append("done", job=job.id, key=key, worker=wid, digest=digest, exec=ex)
            self.events.publish("done", job=job.id, key=key[:12], worker=wid, exec_s=ex.get("exec_s"),
                                hit=ex.get("hit"), done=job.n_done, n=len(job.order))
            self._maybe_finish(job)
            status = "stored"
        want = int(b.get("want", 0))
        leases = self._grant(wid, want) if want > 0 and w is not None and w.alive else []
        return jresp({"status": status, "digest": digest, "leases": leases, "shutdown": self.shutdown_workers})

    async def h_fail(self, req: web.Request) -> web.Response:
        key = req.match_info["key"]
        b = await req.json()
        job = self.jobs.get(str(b.get("job_id")))
        if job is None or key not in job.tasks:
            return jresp({"error": "unknown job or task"}, status=404)
        wid = str(b.get("worker_id"))
        if job.state[key] in ("done", "failed"):
            return jresp({"status": job.state[key]})
        job.attempts[key] += 1
        final = job.attempts[key] >= int(job.params.get("max_attempts", self.max_attempts))
        ex = dict(b.get("exec") or {})
        err = str(b.get("error", ""))[:300]
        job.stats_for(wid)["failures"] += 1
        job.stats_for(wid)["busy_s"] += float(ex.get("exec_s", 0.0) or 0.0)
        job.executions.append({**ex, "key": key, "worker": wid, "status": "failed", "error": err, "t": time.time()})
        self.wal.append("fail", job=job.id, key=key, worker=wid, error=err, attempts=job.attempts[key], final=final, exec=ex)
        if final:
            job.leases.pop(key, None)
            job.state[key] = "failed"
            job.n_failed += 1
            self.events.publish("failed", job=job.id, key=key[:12], worker=wid, error=err[:80])
            self._maybe_finish(job)
        else:
            job.leases.pop(key, None)
            job.state[key] = "pending"
            job.c["requeued_failed"] += 1
            if job.sched:
                job.sched.requeue_elsewhere(key, wid)
            self.events.publish("retry", job=job.id, key=key[:12], worker=wid, attempts=job.attempts[key])
            self._notify_work()
        return jresp({"status": "failed" if final else "requeued", "attempts": job.attempts[key]})

    # ================================================================ admin API
    async def h_create_job(self, req: web.Request) -> web.Response:
        b = await req.json()
        tasks = b.get("tasks")
        if tasks is None and b.get("tasks_file"):
            tasks = json.loads(Path(b["tasks_file"]).read_text())
        if not tasks:
            return jresp({"error": "tasks required"}, status=400)
        policy = b.get("policy", "affinity")
        if policy not in POLICIES:
            return jresp({"error": f"policy must be one of {POLICIES}"}, status=400)
        workload = b.get("workload") or {"kind": "trace"}
        params = {k: b[k] for k in ("steal", "cost_model", "max_attempts", "reuse_results", "label") if k in b}
        jid = str(b.get("job_id") or f"job-{len(self.jobs) + 1:03d}-{uuid.uuid4().hex[:6]}")
        if jid in self.jobs:
            return jresp({"error": "job id exists"}, status=409)
        live = self._live()
        now = time.time()
        job = Job(jid, policy, workload, params, tasks, live, now)
        self.wal.append("job", job=jid, policy=policy, workload=workload, params=params, tasks=tasks, workers=live)
        if params.get("reuse_results"):
            for k in job.order:
                d = self.store.digest(k) if self.store.exists(k) else None
                if d:
                    self._apply_done(job, k, "store", d, {}, now)
                    job.c["reused_results"] += 1
                    self.wal.append("done", job=jid, key=k, worker="store", digest=d, exec={})
        job.build_scheduler(live)
        self.jobs[jid] = job
        self.events.publish("job_created", job=jid, policy=policy, n=len(job.order), workers=live, kind=workload.get("kind"))
        self._maybe_finish(job)
        self._notify_work()
        return jresp({"job_id": jid, "n_tasks": len(job.order), "n_submitted": len(tasks), "workers": live,
                      "policy": policy, "created_at": now})

    async def h_kill(self, req: web.Request) -> web.Response:
        """Measurement only: the harness says when it killed something. Scheduling never reads this."""
        b = await req.json()
        jid = b.get("job_id") or next((j.id for j in reversed(list(self.jobs.values())) if j.active), None) \
            or (list(self.jobs)[-1] if self.jobs else None)
        rec = {"target": b.get("target"), "t_kill": float(b.get("t_kill", time.time())), "method": b.get("method", "?")}
        if jid in self.jobs:
            self.jobs[jid].kills.append(rec)
        self.wal.append("kill", job=jid, **rec)
        self.events.publish("kill_reported", job=jid, **rec)
        return jresp({"ok": True, "job_id": jid})

    async def h_shutdown_workers(self, req: web.Request) -> web.Response:
        self.shutdown_workers = True
        self.events.publish("shutdown_workers")
        return jresp({"ok": True})

    # ================================================================ read API
    def job_view(self, job: Job, detail: bool = False) -> Dict[str, Any]:
        now = time.time()
        counts = {"pending": 0, "leased": 0, "done": 0, "failed": 0}
        for s in job.state.values():
            counts[s] += 1
        end = job.finished_at if job.finished_at is not None else now
        v: Dict[str, Any] = {"id": job.id, "policy": job.policy, "workload": job.workload.get("kind"),
                             "label": job.params.get("label"), "state": "running" if job.active else "finished",
                             "n_tasks": len(job.order), **counts,
                             "progress": round((counts["done"] + counts["failed"]) / max(1, len(job.order)), 4),
                             "created_at": job.created_at, "finished_at": job.finished_at,
                             "elapsed_s": round(end - job.created_at, 4),
                             "queues": job.sched.queue_lengths() if job.sched else {},
                             "counters": dict(job.c)}
        if detail:
            v.update(self.job_metrics(job))
        return v

    def job_metrics(self, job: Job) -> Dict[str, Any]:
        end = job.finished_at if job.finished_at is not None else time.time()
        makespan = end - job.created_at
        part = sorted(set(job.initial_workers) | {w for w, s in job.per_worker.items() if s["done"] or s["failures"]}
                      - {"store", "reconcile"})
        busy = [job.per_worker.get(w, _new_stats())["busy_s"] for w in part]
        mean_busy = sum(busy) / len(busy) if busy else 0.0
        hits = sum(job.per_worker[w]["hits"] for w in job.per_worker)
        misses = sum(job.per_worker[w]["misses"] for w in job.per_worker)
        stored = [e for e in job.executions if e.get("status") == "stored" and e.get("exec_s") is not None]
        kills = []
        for kill in job.kills:
            tk, tgt = kill["t_kill"], kill.get("target")
            rec = dict(kill)
            if tgt == "coordinator":
                boots = [b for b in self.boots if b["t_ready"] and b["t_ready"] >= tk]
                if boots:
                    rec["t_ready"] = boots[0]["t_ready"]
                    rec["downtime_s"] = round(boots[0]["t_ready"] - tk, 4)
                    rec["replay_s"] = boots[0]["replay_s"]
                    rec["replayed_records"] = boots[0]["replayed_records"]
                    after = [e["t"] for e in job.executions if e.get("status") == "stored" and e["t"] >= boots[0]["t_ready"]]
                    if after:
                        rec["first_done_after_restart_s"] = round(min(after) - tk, 4)
            else:
                dead = [d for d in job.deaths if d["worker"] == tgt and d["t"] >= tk]
                rel = [r for r in job.relet if r["from"] == tgt and r["t_expired"] >= tk]
                t_dead = dead[0]["t"] if dead else None
                t_exp = min((r["t_expired"] for r in rel), default=None)
                relet_t = [r["t_relet"] for r in rel if r["t_relet"] is not None]
                cands = [x for x in (t_dead, t_exp) if x is not None]
                rec.update({
                    "detect_s": round(min(cands) - tk, 4) if cands else None,
                    "declared_dead_s": round(t_dead - tk, 4) if t_dead else None,
                    "first_lease_expiry_s": round(t_exp - tk, 4) if t_exp else None,
                    "first_relet_s": round(min(relet_t) - tk, 4) if relet_t else None,
                    "last_relet_s": round(max(relet_t) - tk, 4) if relet_t else None,
                    "orphaned_leases": len(rel),
                    "orphaned_queued_moved": dead[0]["moved"] if dead else 0,
                })
            kills.append(rec)
        return {
            "makespan_s": round(makespan, 4),
            "throughput_tasks_per_s": round(job.n_done / makespan, 4) if makespan > 0 else None,
            "participants": part,
            "per_worker": {w: {k: (round(v, 4) if isinstance(v, float) else v) for k, v in job.per_worker.get(w, _new_stats()).items()}
                           for w in part},
            "busy_total_s": round(sum(busy), 4),
            "lambda_busy": round(max(busy) / mean_busy, 4) if mean_busy > 0 else None,
            "lambda_tasks": (lambda d: round(max(d) / (sum(d) / len(d)), 4) if d and sum(d) else None)(
                [job.per_worker.get(w, _new_stats())["done"] for w in part]),
            "scene_hits": hits, "scene_misses": misses,
            "scene_hit_rate": round(hits / (hits + misses), 4) if hits + misses else None,
            "exec_mean_s": round(sum(e["exec_s"] for e in stored) / len(stored), 5) if stored else None,
            "max_exec_s": round(max((e["exec_s"] for e in stored), default=0.0), 5),
            "steal_events": job.c["steal_events"], "stolen_tasks": job.c["stolen_tasks"],
            "kills": kills, "worker_deaths": job.deaths,
            "relet": [{**r, "key": r["key"][:12]} for r in job.relet],
        }

    async def h_state(self, req: web.Request) -> web.Response:
        now = time.time()
        leases = []
        for job in self._active_jobs():
            for k, l in list(job.leases.items())[:500]:
                leases.append({"job": job.id, "key": k[:12], "worker": l.worker, "age_s": round(now - l.granted, 3),
                               "expires_in_s": round(l.expires - now, 3)})
        active = self._active_jobs()
        return jresp({
            "now": now,
            "coordinator": {"started_at": self.started_at, "uptime_s": round(now - self.started_at, 3),
                            "host": socket.gethostname(), "pid": os.getpid(), "lease_ttl_s": self.lease_ttl,
                            "heartbeat_s": self.heartbeat_s, "dead_after_s": self.dead_after, "sweep_s": self.sweep_s,
                            "auth": self.token is not None, "boot": self.boot,
                            "wal": {"path": str(self.wal.path), "records": self.wal.records, "bytes": self.wal.size_bytes(),
                                    "fsync": self.wal.fsync, "fsyncs": self.wal.fsyncs},
                            "events": {"seq": self.events.seq, "subscribers": len(self.events.subs),
                                       "dropped": self.events.dropped}},
            "workers": [w.view(now) for w in sorted(self.workers.values(), key=lambda x: x.id)],
            "active_job": active[0].id if active else None,
            "jobs": [self.job_view(j) for j in self.jobs.values()],
            "leases": leases,
            "shutdown_workers": self.shutdown_workers,
        })

    async def h_jobs(self, req: web.Request) -> web.Response:
        return jresp([self.job_view(j) for j in self.jobs.values()])

    async def h_job(self, req: web.Request) -> web.Response:
        job = self.jobs.get(req.match_info["jid"])
        if job is None:
            return jresp({"error": "no such job"}, status=404)
        return jresp(self.job_view(job, detail=req.query.get("detail", "1") != "0"))

    async def h_executions(self, req: web.Request) -> web.Response:
        job = self.jobs.get(req.match_info["jid"])
        if job is None:
            return jresp({"error": "no such job"}, status=404)
        out = []
        for e in job.executions:
            t = job.tasks.get(e["key"], {})
            out.append({**e, "sensor": t.get("sensor"), "tile": tile_of(t) if t else None,
                        "plot_id": t.get("plot_id")})
        return jresp(out)

    async def h_digests(self, req: web.Request) -> web.Response:
        job = self.jobs.get(req.match_info["jid"])
        if job is None:
            return jresp({"error": "no such job"}, status=404)
        return jresp({"digests": job.digests, "failed": [k for k, s in job.state.items() if s == "failed"],
                      "store_digests": {k: self.store.digest(k) for k in job.digests} if req.query.get("verify") else None})

    async def h_result(self, req: web.Request) -> web.Response:
        rec = self.store.get(req.match_info["key"])
        return jresp(rec if rec is not None else {"error": "not found"}, status=200 if rec is not None else 404)

    async def h_events(self, req: web.Request) -> web.StreamResponse:
        resp = web.StreamResponse(headers={"Content-Type": "text/event-stream", "Cache-Control": "no-cache",
                                           "X-Accel-Buffering": "no"})
        if self.cors:
            resp.headers["Access-Control-Allow-Origin"] = "*"
        await resp.prepare(req)
        q: asyncio.Queue = asyncio.Queue(maxsize=10000)
        self.events.subs.add(q)
        try:
            since = req.query.get("since")
            if since is not None:
                for ev in list(self.events.buffer):
                    if ev["seq"] > int(since):
                        await resp.write(self._sse(ev))
            while True:
                try:
                    ev = await asyncio.wait_for(q.get(), 15.0)
                    await resp.write(self._sse(ev))
                except asyncio.TimeoutError:
                    await resp.write(b": keepalive\n\n")
        except (ConnectionResetError, asyncio.CancelledError):
            pass
        finally:
            self.events.subs.discard(q)
        return resp

    @staticmethod
    def _sse(ev: Dict[str, Any]) -> bytes:
        return f"id: {ev['seq']}\nevent: {ev['type']}\ndata: {_dumps(ev)}\n\n".encode()

    async def h_health(self, req: web.Request) -> web.Response:
        return jresp({"ok": True, "pid": os.getpid(), "ready": self.boot.get("t_ready") is not None})

    # ================================================================ app
    def app(self) -> web.Application:
        @web.middleware
        async def mw(req: web.Request, handler):
            if req.method == "OPTIONS" and self.cors:
                return web.Response(headers={"Access-Control-Allow-Origin": "*",
                                             "Access-Control-Allow-Headers": "Authorization, Content-Type",
                                             "Access-Control-Allow-Methods": "GET, POST, PUT, OPTIONS"})
            if self.token and req.path != "/healthz":
                auth = req.headers.get("Authorization", "")
                if auth != f"Bearer {self.token}" and req.query.get("token") != self.token:
                    return jresp({"error": "unauthorized"}, status=401)
            resp = await handler(req)
            if self.cors and not resp.prepared:
                resp.headers.setdefault("Access-Control-Allow-Origin", "*")
            return resp

        app = web.Application(middlewares=[mw], client_max_size=256 * 1024 ** 2)
        r = app.router
        r.add_get("/healthz", self.h_health)
        r.add_post("/api/workers/register", self.h_register)
        r.add_post("/api/workers/{wid}/heartbeat", self.h_heartbeat)
        r.add_post("/api/lease", self.h_lease)
        r.add_get("/api/jobs/{jid}/workload", self.h_workload)
        r.add_put("/api/results/{key}", self.h_upload)
        r.add_post("/api/results/{key}/fail", self.h_fail)
        r.add_post("/api/admin/jobs", self.h_create_job)
        r.add_post("/api/admin/kills", self.h_kill)
        r.add_post("/api/admin/shutdown-workers", self.h_shutdown_workers)
        r.add_get("/api/state", self.h_state)
        r.add_get("/api/events", self.h_events)
        r.add_get("/api/jobs", self.h_jobs)
        r.add_get("/api/jobs/{jid}", self.h_job)
        r.add_get("/api/jobs/{jid}/executions", self.h_executions)
        r.add_get("/api/jobs/{jid}/digests", self.h_digests)
        r.add_get("/api/results/{key}", self.h_result)
        app.on_startup.append(self._on_startup)
        app.on_cleanup.append(self._on_cleanup)
        return app

    async def _on_startup(self, app: web.Application) -> None:
        live = self._live()
        now = time.time()
        for w in self.workers.values():
            if w.alive:
                w.last_hb = now  # grace: give live workers a full dead_after window to reach the new process
        for job in self._active_jobs():
            for l in job.leases.values():
                l.expires = now + self.lease_ttl + self.dead_after
            job.build_scheduler(live)
            self._maybe_finish(job)
        self.wal.start()
        self.boot["t_ready"] = time.time()
        self.wal.append("boot", **self.boot)
        self.boots.append(dict(self.boot))
        self.events.publish("coordinator_ready", **self.boot)
        self._sweep_task = asyncio.get_running_loop().create_task(self._sweeper())

    async def _on_cleanup(self, app: web.Application) -> None:
        self._sweep_task.cancel()
        self.wal.close()


def serve(host: str, port: int, data_dir: Path, **kw: Any) -> None:
    coord = Coordinator(data_dir, **kw)
    web.run_app(coord.app(), host=host, port=port, access_log=None, print=None, handle_signals=True)
