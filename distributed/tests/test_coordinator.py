"""In-process coordinator tests: leases, idempotent completion, WAL replay."""

import asyncio
import json
import time
from pathlib import Path

from aiohttp.test_utils import TestClient, TestServer

from conftest import make_tasks, trace_workload
from distributed.cluster.common import canonical, digest_of, task_key
from distributed.cluster.coordinator import Coordinator
from distributed.cluster.wal import WAL
from distributed.cluster.workloads import TraceWorkload


def run(coro):
    return asyncio.run(coro)


async def _client(coord: Coordinator) -> TestClient:
    c = TestClient(TestServer(coord.app()))
    await c.start_server()
    return c


async def _register(c: TestClient, wid: str, inc: str = "i1"):
    r = await c.post("/api/workers/register", json={"worker_id": wid, "host": "test", "capacity": 1, "incarnation": inc})
    assert r.status == 200


async def _job(c: TestClient, tasks, policy="queue"):
    r = await c.post("/api/admin/jobs", json={"tasks": tasks, "policy": policy, "workload": trace_workload()})
    assert r.status == 200
    return (await r.json())["job_id"]


async def _lease(c: TestClient, wid: str, wait=0.0):
    r = await c.post("/api/lease", json={"worker_id": wid, "max": 1, "wait_s": wait})
    assert r.status == 200
    return (await r.json())["leases"]


def _result_for(lease):
    rj = canonical(TraceWorkload.result(lease["task"], lease["key"]))
    return rj, digest_of(rj)


async def _upload(c: TestClient, wid: str, lease, rj=None, dg=None):
    if rj is None:
        rj, dg = _result_for(lease)
    r = await c.put(f"/api/results/{lease['key']}", json={"job_id": lease["job_id"], "worker_id": wid,
                                                         "lease_id": lease["lease_id"], "result_json": rj,
                                                         "digest": dg, "exec": {"exec_s": 0.01, "hit": False}})
    return r.status, await r.json()


def test_lease_expiry_requeues(tmp_path: Path):
    async def go():
        coord = Coordinator(tmp_path, lease_ttl=0.3, heartbeat_s=0.1, sweep_s=0.02)
        c = await _client(coord)
        try:
            await _register(c, "A")
            await _register(c, "B")
            jid = await _job(c, make_tasks(2, sensors=("s1",)))
            la = (await _lease(c, "A"))[0]
            t_lease = time.time()
            # B keeps heartbeating; A goes silent (as if SIGKILLed while holding the lease)
            for _ in range(10):
                await asyncio.sleep(0.05)
                await c.post("/api/workers/B/heartbeat", json={"incarnation": "i1", "held": [], "running": []})
            assert coord.workers["A"].alive is False
            job = coord.jobs[jid]
            assert job.state[la["key"]] == "pending" or job.leases[la["key"]].worker == "B"
            got = []
            for _ in range(2):
                got += [l["key"] for l in await _lease(c, "B")]
            assert la["key"] in got, "the expired task must be handed to the survivor"
            assert job.c["requeued_expired"] == 1 and job.c["reissued_leases"] == 1
            relet = [r for r in job.relet if r["key"] == la["key"]][0]
            assert relet["from"] == "A" and relet["to"] == "B"
            assert relet["t_expired"] - t_lease >= 0.25
        finally:
            await c.close()
    run(go())


def test_heartbeat_renews_leases(tmp_path: Path):
    async def go():
        coord = Coordinator(tmp_path, lease_ttl=0.3, heartbeat_s=0.1, sweep_s=0.02)
        c = await _client(coord)
        try:
            await _register(c, "A")
            jid = await _job(c, make_tasks(1, sensors=("s1",)))
            la = (await _lease(c, "A"))[0]
            for _ in range(12):  # 0.6 s, twice the TTL, with renewals
                await asyncio.sleep(0.05)
                r = await c.post("/api/workers/A/heartbeat", json={"incarnation": "i1", "held": [[jid, la["key"]]],
                                                                   "running": [[jid, la["key"]]]})
                assert (await r.json())["renewed"] == 1
            assert coord.jobs[jid].state[la["key"]] == "leased"
            assert coord.jobs[jid].c["requeued_expired"] == 0
        finally:
            await c.close()
    run(go())


def test_duplicate_completion_is_idempotent(tmp_path: Path):
    async def go():
        coord = Coordinator(tmp_path, lease_ttl=5, sweep_s=0.05)
        c = await _client(coord)
        try:
            await _register(c, "A")
            await _register(c, "B")
            jid = await _job(c, make_tasks(1, sensors=("s1", "palsar")))
            la = (await _lease(c, "A"))[0]
            st, body = await _upload(c, "A", la)
            assert st == 200 and body["status"] == "stored"
            path = coord.store.path(la["key"])
            before = path.read_bytes()
            mtime = path.stat().st_mtime_ns
            st, body = await _upload(c, "B", la)  # same task completed again elsewhere
            assert st == 200 and body["status"] == "duplicate"
            assert path.read_bytes() == before and path.stat().st_mtime_ns == mtime
            job = coord.jobs[jid]
            assert job.n_done == 1 and job.c["duplicate_uploads"] == 1 and job.c["duplicate_conflicts"] == 0
            # a corrupted upload is rejected before anything is written
            lb = (await _lease(c, "B"))[0]
            rj, dg = _result_for(lb)
            st, body = await _upload(c, "B", lb, rj.replace("0", "1", 1), dg)
            assert st == 422
            assert not coord.store.exists(lb["key"])
            # the stored file is what ShardedRunner.collect expects
            rec = json.loads(before)
            assert set(rec) == {"task", "result"} and task_key(rec["task"]) == la["key"]
        finally:
            await c.close()
    run(go())


def test_wal_replay_restores_state(tmp_path: Path):
    tasks = make_tasks(10)

    async def first():
        coord = Coordinator(tmp_path, lease_ttl=30, sweep_s=0.05, fsync="always")
        c = await _client(coord)
        await _register(c, "A")
        await _register(c, "B")
        jid = await _job(c, tasks, policy="affinity")
        for i in range(12):
            wid = "AB"[i % 2]
            l = (await _lease(c, wid))[0]
            if i < 9:
                await _upload(c, wid, l)
        snap = {k: s for k, s in coord.jobs[jid].state.items()}
        digests = dict(coord.jobs[jid].digests)
        holders = {k: l.worker for k, l in coord.jobs[jid].leases.items()}
        # no clean shutdown: the process "dies" here (the WAL is flushed per record)
        await c.close()
        return jid, snap, digests, holders

    jid, snap, digests, holders = run(first())
    # simulate a torn final write by a crash mid-append
    with open(tmp_path / "wal.jsonl", "a", encoding="utf-8") as f:
        f.write('{"t": 1, "op": "done", "job": "x"')

    async def second():
        coord = Coordinator(tmp_path, lease_ttl=30, sweep_s=0.05)
        assert coord.boot["torn_lines"] == 1
        c = await _client(coord)
        try:
            job = coord.jobs[jid]
            assert {k: s for k, s in job.state.items()} == snap
            assert job.digests == digests
            assert {k: l.worker for k, l in job.leases.items()} == holders
            assert job.n_done == 9 and len(job.leases) == 3
            # the restored job keeps running: finish everything
            pend = [k for k, s in job.state.items() if s == "pending"]
            assert job.sched.pending() == len(pend)
            for k, l in list(job.leases.items()):
                lease = {"job_id": jid, "key": k, "task": job.tasks[k], "lease_id": l.lease_id}
                await _upload(c, l.worker, lease)
            for _ in range(len(pend) + 2):
                for wid in "AB":
                    for l in await _lease(c, wid):
                        await _upload(c, wid, l)
            assert job.n_done == len(job.order) and not job.active
            # the log written after the torn line is intact
            recs, bad = WAL.read(tmp_path / "wal.jsonl")
            assert bad == 1 and recs[-1]["op"] in ("done", "job_done")
        finally:
            await c.close()
    run(second())


def test_replay_reconciles_with_store(tmp_path: Path):
    """A result that reached the store without its log record counts as done after restart."""
    tasks = make_tasks(2, sensors=("s1",))

    async def first():
        coord = Coordinator(tmp_path, lease_ttl=30)
        c = await _client(coord)
        await _register(c, "A")
        jid = await _job(c, tasks)
        l = (await _lease(c, "A"))[0]
        rj, dg = _result_for(l)
        coord.store.put(l["key"], l["task"], rj)  # crash between the store write and the log append
        await c.close()
        return jid, l["key"], dg

    jid, key, dg = run(first())
    coord = Coordinator(tmp_path, lease_ttl=30)
    assert coord.jobs[jid].state[key] == "done" and coord.jobs[jid].digests[key] == dg
    assert coord.boot["reconcile"]["found"] == 1


def test_dashboard_state_events_and_token(tmp_path: Path):
    async def go():
        coord = Coordinator(tmp_path, lease_ttl=5, token="s3cret")
        c = await _client(coord)
        auth = {"Authorization": "Bearer s3cret"}
        try:
            assert (await c.get("/api/state")).status == 401
            assert (await c.get("/healthz")).status == 200
            resp = await c.get("/api/events?token=s3cret")  # EventSource cannot set headers
            assert resp.status == 200 and resp.headers["Content-Type"].startswith("text/event-stream")
            r = await c.post("/api/workers/register", headers=auth,
                             json={"worker_id": "A", "host": "t", "capacity": 2, "incarnation": "i"})
            assert r.status == 200
            buf = b""
            while b"worker_registered" not in buf:
                buf += await asyncio.wait_for(resp.content.readany(), 5)
            frame = buf.decode().split("event: worker_registered\n", 1)[1]
            ev = json.loads(frame.split("data: ", 1)[1].split("\n", 1)[0])
            assert ev["worker"] == "A" and ev["capacity"] == 2 and "seq" in ev and "t" in ev
            resp.close()
            await c.post("/api/admin/jobs", headers=auth, json={"tasks": make_tasks(3), "policy": "affinity",
                                                                "workload": trace_workload()})
            st = await (await c.get("/api/state", headers=auth)).json()
            assert st["coordinator"]["auth"] is True and st["active_job"]
            assert st["workers"][0]["id"] == "A" and st["workers"][0]["alive"]
            job = st["jobs"][0]
            assert job["n_tasks"] == 12 and job["pending"] == 12 and job["queues"] == {"A": 12}
        finally:
            await c.close()
    run(go())
